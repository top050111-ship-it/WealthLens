"""Owner-only, revision-bound transaction previews and immutable before-images."""

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, HTTPException
from pydantic import Field
from psycopg.types.json import Jsonb
from .hosted_auth import Input, Owner, Config, verify_account_password
from .workspace import archive_document, RawWorkspace
from .ledger_versions import read_document
from .transaction_model import TransactionPlan, Trade, MAX_TRANSACTION_BYTES
from .transaction_engine import replay, TransactionError, is_cash
from .transaction_apply import apply_ledger

router = APIRouter(prefix="/api/v1/transactions")
HISTORY_MAX_ENTRIES = 20
HISTORY_RETENTION_DAYS = 180


class Mutation(Input):
    revision: UUID | None
    ledger_revision: UUID
    plan: TransactionPlan
    expected_digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str
    )


def sources(db, owner, lock=False):
    if lock:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
    ledger = db.execute(
        "SELECT revision,document,updated_at FROM wealthlens.workspaces WHERE owner_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (owner,),
    ).fetchone()
    if ledger is None:
        raise HTTPException(404, "먼저 장부를 저장하세요.")
    current = db.execute(
        "SELECT * FROM wealthlens.transaction_books WHERE owner_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (owner,),
    ).fetchone()
    return ledger, current


def row_payload(value):
    try:
        return Trade.model_validate(value).model_dump(
            mode="json", exclude={"created_at", "updated_at"}
        )
    except ValueError:
        raise HTTPException(
            409,
            "보존 거래 형식을 읽을 수 없습니다. 원본을 내보내고 호환 버전을 확인하세요.",
        ) from None


def normalize(plan, current, stamp=False):
    if current and (
        not isinstance(current["document"], dict)
        or current["document"].get("version") != 1
        or not isinstance(current["document"].get("trades"), list)
    ):
        raise HTTPException(
            409,
            "거래 저장본 버전을 읽을 수 없습니다. 원본 내보내기 후 호환 버전을 확인하세요.",
        )
    plan = plan.model_copy(deep=True)
    old = {t["id"]: t for t in current["document"]["trades"]} if current else {}
    if set(old) - {str(t.id) for t in plan.trades}:
        raise HTTPException(
            422, "기존 거래를 지울 수 없습니다. voided=true 취소 표시로 남기세요."
        )
    now = datetime.now(timezone.utc)
    for t in plan.trades:
        before = old.get(str(t.id))
        if t.source == "system" and (not before or before.get("source") != "system"):
            raise HTTPException(422, "시스템 생성 출처는 직접 입력할 수 없습니다.")
        ignored = {"created_at", "updated_at"}
        changed = before is None or row_payload(before) != t.model_dump(
            mode="json", exclude=ignored
        )
        t.created_at = (
            datetime.fromisoformat(before["created_at"])
            if before and before.get("created_at")
            else now
            if stamp
            else None
        )
        t.updated_at = (
            now
            if stamp and changed
            else datetime.fromisoformat(before["updated_at"])
            if before and before.get("updated_at")
            else now
            if stamp
            else None
        )
    return plan


def prepare(data, ledger, current):
    if (
        ledger["revision"] != data.ledger_revision
        or (current["revision"] if current else None) != data.revision
    ):
        raise HTTPException(
            409, "장부 또는 거래 리비전이 바뀌었습니다. 다시 읽고 미리보기하세요."
        )
    book = read_document(ledger["document"])[0]
    plan = normalize(data.plan, current)
    try:
        result = replay(plan, book)
    except TransactionError as e:
        raise HTTPException(422, str(e)) from None
    result["last_applied"] = current["result"].get("last_applied") if current else None
    result["retired_deposit_contracts"] = (
        current["result"].get("retired_deposit_contracts", {}) if current else {}
    )
    if plan.valuation_choice == "transactions":
        try:
            _, effects, notes, retired = apply_ledger(plan, result, book)
            result["retired_deposit_contracts"] = retired
        except TransactionError as e:
            raise HTTPException(422, str(e)) from None
        result["ledger_effect"] = {
            "mode": "transactions",
            "changes": effects,
            "notes": notes,
            "cost_basis_to_p4": book.version == 2,
        }
    else:
        result["ledger_effect"] = {
            "mode": "manual",
            "changes": [],
            "notes": [
                "직접 평가액·장부 원가는 유지됩니다. 거래 계산값은 별도로 저장합니다."
            ],
            "cost_basis_to_p4": False,
        }
    digest_plan = plan.model_dump(mode="json")
    for t in digest_plan["trades"]:
        t.pop("created_at", None)
        t.pop("updated_at", None)
    input_bytes = len(
        json.dumps(
            digest_plan, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )
    if input_bytes > MAX_TRANSACTION_BYTES:
        raise HTTPException(
            413, "서버 관리 시각을 제외한 거래 입력은8MiB·5000건 이하여야 합니다."
        )
    digest = hashlib.sha256(
        canonical(
            [str(data.revision), str(data.ledger_revision), digest_plan, result]
        ).encode()
    ).hexdigest()
    previous = {t["id"]: t for t in current["document"]["trades"]} if current else {}
    counts = {
        "added": 0,
        "edited": 0,
        "voided": 0,
        "opening_changed": bool(
            current
            and {k: v for k, v in current["document"].items() if k != "trades"}
            != {k: v for k, v in plan.model_dump(mode="json").items() if k != "trades"}
        ),
    }
    for t in plan.trades:
        before = previous.get(str(t.id))
        if before is None:
            counts["added"] += 1
        elif not before.get("voided") and t.voided:
            counts["voided"] += 1
        elif row_payload(before) != t.model_dump(
            mode="json", exclude={"created_at", "updated_at"}
        ):
            counts["edited"] += 1
    return plan, result, digest, counts


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, owner)
    return {
        "revision": current["revision"] if current else None,
        "plan": current["document"] if current else None,
        "result": current["result"] if current else None,
        "ledger_revision": ledger["revision"],
        "ledger_changed": bool(
            current and current["ledger_revision"] != ledger["revision"]
        ),
        "pruned_count": current["pruned_count"] if current else 0,
        "history_max_entries": HISTORY_MAX_ENTRIES,
        "history_retention_days": HISTORY_RETENTION_DAYS,
    }


@router.get("/options")
def options(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, owner)
    book = read_document(ledger["document"])[0]
    tax_slots = []
    if book.version == 2:
        from .ledger_analysis import tax_slot
        from .tax_rules import read_rules

        rules = read_rules()
        accounts = {a.id: a for a in book.accounts}
        tax_slots = [
            {
                "asset_id": str(a.id),
                "tax": tax_slot(a, accounts[a.account_id], book.as_of, rules),
            }
            for a in book.assets
        ]
    return {
        "ledger_revision": ledger["revision"],
        "workspace": book,
        "cash_asset_ids": [str(a.id) for a in book.assets if is_cash(a)],
        "tax_slots": tax_slots,
        "recorded_income_tax_events": current["result"]["income_tax_events"]
        if current
        else [],
        "historical_income_forecast_note": "과거 소득·원천징수 참고 기록입니다. P4의 미래 소득으로 자동 가산하지 않으며 연중 누적 소득 완전성을 주장하지 않습니다.",
        "opening_note": "기존 평가액에서 수량을 추정하지 않습니다. 거래 시작 전 수량·현금·원가를 확인하세요. 직접 평가액 장부는 거래 없이 그대로 사용할 수 있습니다.",
        "limits": {"transactions": 5000, "bytes": MAX_TRANSACTION_BYTES},
        "p4_cost_basis_connection": current["result"].get("last_applied")
        if current
        else None,
    }


@router.post("/preview")
def preview(data: Mutation, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, owner)
        plan, result, digest, counts = prepare(data, ledger, current)
    return {
        "plan": plan,
        "result": result,
        "digest": digest,
        "change_counts": counts,
        "ledger_revision": ledger["revision"],
        "revision": current["revision"] if current else None,
        "requires_confirmation": True,
        "previous_result": current["result"] if current else None,
    }


@router.post("/commit")
def commit(data: Mutation, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, owner, True)
        plan, result, digest, counts = prepare(data, ledger, current)
        if data.expected_digest != digest:
            raise HTTPException(409, "미리보기한 정확한 입력·리비전으로 확정하세요.")
        if not plan.opening_balances_confirmed:
            raise HTTPException(422, "거래 시작 전 초기 잔액·수량을 확인해야 합니다.")
        if result["requires_valuation_choice"] and plan.valuation_choice is None:
            raise HTTPException(
                422, "직접 평가액과 거래 계산값의 차이를 확인하고 기준을 선택하세요."
            )
        backup_revision = ledger["revision"]
        current_hash = hashlib.sha256(
            canonical(ledger["document"]).encode("ascii")
        ).hexdigest()
        prior_backup = db.execute(
            "SELECT document_hash FROM wealthlens.workspace_history WHERE owner_id=%s AND revision=%s FOR UPDATE",
            (owner, ledger["revision"]),
        ).fetchone()
        if prior_backup and prior_backup["document_hash"] != current_hash:
            raise HTTPException(
                409, "동일 리비전 원본이 달라졌습니다. 원장 원본을 내려받고 복구하세요."
            )
        db.execute(
            "UPDATE wealthlens.workspace_history SET archived_at=clock_timestamp() WHERE owner_id=%s AND revision=%s",
            (owner, ledger["revision"]),
        )
        archive_document(db, owner, ledger)
        stamped = normalize(plan, current, True).model_dump(mode="json")
        new_revision = uuid4()
        if plan.valuation_choice == "transactions":
            proposed, _, _, _ = apply_ledger(
                plan,
                {
                    **result,
                    "retired_deposit_contracts": current["result"].get(
                        "retired_deposit_contracts", {}
                    )
                    if current
                    else {},
                },
                read_document(ledger["document"])[0],
            )
            applied = db.execute(
                "UPDATE wealthlens.workspaces SET document=%s,revision=gen_random_uuid(),updated_at=clock_timestamp() WHERE owner_id=%s AND revision=%s RETURNING revision",
                (Jsonb(proposed.model_dump(mode="json")), owner, ledger["revision"]),
            ).fetchone()
            ledger["revision"] = applied["revision"]
            result["last_applied"] = {
                "transaction_revision": str(new_revision),
                "workspace_revision": str(applied["revision"]),
                "as_of": plan.as_of.isoformat(),
                "document_hash": hashlib.sha256(
                    canonical(stamped).encode()
                ).hexdigest(),
                "cost_basis_to_p4": proposed.version == 2,
                "historical_income_added_to_forecast": False,
            }
        db.execute(
            "INSERT INTO wealthlens.transaction_books(owner_id,revision,document,result,ledger_revision) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(owner_id) DO UPDATE SET revision=excluded.revision,document=excluded.document,result=excluded.result,ledger_revision=excluded.ledger_revision,updated_at=clock_timestamp()",
            (owner, new_revision, Jsonb(stamped), Jsonb(result), ledger["revision"]),
        )
        db.execute(
            "INSERT INTO wealthlens.transaction_history(owner_id,before_revision,after_revision,workspace_revision,before_document,before_result,after_document,change_counts) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                owner,
                current["revision"] if current else None,
                new_revision,
                backup_revision,
                Jsonb(current["document"]) if current else None,
                Jsonb(current["result"]) if current else None,
                Jsonb(stamped),
                Jsonb(counts),
            ),
        )
        removed = db.execute(
            "DELETE FROM wealthlens.transaction_history WHERE owner_id=%s AND (created_at<now()-%s OR id NOT IN(SELECT id FROM wealthlens.transaction_history WHERE owner_id=%s ORDER BY created_at DESC,id DESC LIMIT %s)) RETURNING id",
            (owner, timedelta(days=HISTORY_RETENTION_DAYS), owner, HISTORY_MAX_ENTRIES),
        ).fetchall()
        if removed:
            db.execute(
                "UPDATE wealthlens.transaction_books SET pruned_count=pruned_count+%s WHERE owner_id=%s",
                (len(removed), owner),
            )
    return {
        "revision": new_revision,
        "ledger_revision": ledger["revision"],
        "plan": stamped,
        "result": result,
        "change_counts": counts,
        "ledger_applied": plan.valuation_choice == "transactions",
    }


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, owner)
    book = read_document(ledger["document"])[0]
    asset = next((a for a in book.assets if a.id == asset_id), None)
    if asset is None:
        raise HTTPException(404, "연결 자산이 현재 장부에 없습니다.")
    plan = TransactionPlan.model_validate(current["document"]) if current else None
    trades = (
        [
            t
            for t in plan.trades
            if asset_id in (t.asset_id, t.cash_asset_id, t.to_cash_asset_id)
        ]
        if plan
        else []
    )
    ids = {key for t in trades for key in t.journal_ids}
    if plan:
        ids.update(
            key
            for p in plan.positions
            if p.asset_id == asset_id
            for key in p.journal_ids
        )
    return {
        "asset": asset,
        "trades": trades,
        "journals": [j for j in book.journal if j.id in ids],
        "position": next(
            (
                r
                for r in current["result"]["positions"]
                if r["asset_id"] == str(asset_id)
            ),
            None,
        )
        if current
        else None,
        "as_of": book.as_of,
        "ledger_revision": ledger["revision"],
        "note": "확정된 거래 기준입니다. 연결 저널은 같은 ID의 보존된 버전을 함께 표시합니다.",
    }


@router.get("/history")
def history(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        rows = db.execute(
            "SELECT id,created_at,before_revision,after_revision,workspace_revision,change_counts FROM wealthlens.transaction_history WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
            (owner, timedelta(days=HISTORY_RETENTION_DAYS), HISTORY_MAX_ENTRIES),
        ).fetchall()
    return {
        "entries": rows,
        "max_entries": HISTORY_MAX_ENTRIES,
        "retention_days": HISTORY_RETENTION_DAYS,
    }


def purge_expired_transaction_history(db):
    db.execute(
        """WITH locked AS MATERIALIZED (
      SELECT owner_id FROM wealthlens.transaction_books WHERE owner_id IN (
       SELECT owner_id FROM wealthlens.transaction_history WHERE created_at<now()-%s)
      ORDER BY owner_id FOR UPDATE
    ), removed AS (
      DELETE FROM wealthlens.transaction_history h USING locked l
      WHERE h.owner_id=l.owner_id AND h.created_at<now()-%s RETURNING h.owner_id
    ), counts AS (SELECT owner_id,count(*) n FROM removed GROUP BY owner_id)
    UPDATE wealthlens.transaction_books b SET pruned_count=b.pruned_count+c.n FROM counts c WHERE b.owner_id=c.owner_id""",
        (
            timedelta(days=HISTORY_RETENTION_DAYS),
            timedelta(days=HISTORY_RETENTION_DAYS),
        ),
    )


class ExportRequest(RawWorkspace):
    basis: Literal["saved", "draft"] = "saved"
    draft: TransactionPlan | None = None
    include_history: bool = False


@router.post("/export")
def export(data: ExportRequest, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    if data.basis == "draft":
        if data.draft is None:
            raise HTTPException(422, "내보낼 초안이 없습니다.")
        return {
            "transactions": {"document": data.draft, "revision": None},
            "history": [],
            "metadata": {
                "schema_version": 1,
                "app_version": "0.1.0",
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "basis": "draft",
            },
        }
    with cfg.connect() as db:
        _, current = sources(db, owner)
        histories = (
            db.execute(
                "SELECT * FROM wealthlens.transaction_history WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
                (owner, timedelta(days=HISTORY_RETENTION_DAYS), HISTORY_MAX_ENTRIES),
            ).fetchall()
            if data.include_history
            else []
        )
    return {
        "transactions": current,
        "history": histories,
        "metadata": {
            "schema_version": 1,
            "app_version": "0.1.0",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "basis": "saved",
        },
    }
