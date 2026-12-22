"""Owner-only, revision-bound transaction previews and immutable before-images."""

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, HTTPException
from pydantic import Field, SecretStr
from psycopg.types.json import Jsonb
from .ledger_storage import HISTORY, digest as stored_digest, open_row, write_workspace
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


def sources(db, cfg, owner, lock=False):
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
    return open_row(cfg, owner, ledger), current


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
        ledger, current = sources(db, cfg, owner)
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
        ledger, current = sources(db, cfg, owner)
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
        ledger, current = sources(db, cfg, owner)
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
        ledger, current = sources(db, cfg, owner, True)
        plan, result, digest, counts = prepare(data, ledger, current)
        if data.expected_digest != digest:
            raise HTTPException(409, "미리보기한 정확한 입력·리비전으로 확정하세요.")
        if not plan.opening_balances_confirmed:
            raise HTTPException(422, "거래 시작 전 초기 잔액·수량을 확인해야 합니다.")
        if result["requires_valuation_choice"] and plan.valuation_choice is None:
            raise HTTPException(
                422, "직접 평가액과 거래 계산값의 차이를 확인하고 기준을 선택하세요."
            )
        return persist_prepared(db, cfg, owner, ledger, current, plan, result, counts)


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current = sources(db, cfg, owner)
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
        _, current = sources(db, cfg, owner)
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


def persist_prepared(db, cfg, owner, ledger, current, plan, result, counts):
    backup_revision = ledger["revision"]
    prior_backup = db.execute(
        "SELECT revision,document,document_hash FROM wealthlens.workspace_history WHERE owner_id=%s AND revision=%s FOR UPDATE",
        (owner, ledger["revision"]),
    ).fetchone()
    if prior_backup and (
        stored_digest(prior_backup["document"]) != prior_backup["document_hash"]
        or open_row(cfg, owner, prior_backup, HISTORY)["document"] != ledger["document"]
    ):
        raise HTTPException(
            409, "동일 리비전 원본이 달라졌습니다. 원장 원본을 내려받고 복구하세요."
        )
    db.execute(
        "UPDATE wealthlens.workspace_history SET archived_at=clock_timestamp() WHERE owner_id=%s AND revision=%s",
        (owner, ledger["revision"]),
    )
    archive_document(db, cfg, owner, ledger)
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
        applied = write_workspace(db, cfg, owner, proposed.model_dump(mode="json"), ledger["revision"], restore=True)
        if applied is None:
            raise HTTPException(409, "장부를 다시 읽은 후 저장하세요.")
        ledger["revision"] = applied["revision"]
        result["last_applied"] = {
            "transaction_revision": str(new_revision),
            "workspace_revision": str(applied["revision"]),
            "as_of": plan.as_of.isoformat(),
            "document_hash": hashlib.sha256(canonical(stamped).encode()).hexdigest(),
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


class CsvPreview(Mutation):
    csv_text: str


@router.get("/csv-template")
def csv_template(owner: Owner):
    from .transaction_csv import template, HEADERS

    return {
        "csv": template(),
        "headers": HEADERS,
        "encoding": "UTF-8",
        "limit": 5000,
        "units": "KRW 원 / USD 센트, unit_price는 KRW 원 / USD 달러",
    }


@router.post("/csv-preview")
def csv_preview(data: CsvPreview, owner: Owner, cfg: Config):
    from .transaction_csv import import_rows
    from .strict_csv import CsvError

    with cfg.connect() as db:
        ledger, current = sources(db, cfg, owner)
        # Validate the exact base revision/refs before considering imported rows.
        prepare(data, ledger, current)
        try:
            combined, report = import_rows(data.csv_text, data.plan)
        except CsvError as e:
            raise HTTPException(422, str(e)) from None
        lines = report.pop("_lines", {})
        preview_result = None
        if combined is not None and not report["errors"] and report["accepted"]:
            try:
                replay(combined, read_document(ledger["document"])[0])
                plan, result, digest, counts = prepare(
                    Mutation(
                        revision=data.revision,
                        ledger_revision=data.ledger_revision,
                        plan=combined,
                    ),
                    ledger,
                    current,
                )
                preview_result = {
                    "plan": plan,
                    "result": result,
                    "digest": digest,
                    "change_counts": counts,
                    "previous_result": current["result"] if current else None,
                }
            except TransactionError as e:
                report["errors"].append(
                    {"line": lines.get(getattr(e, "trade_id", None)), "reason": str(e)}
                )
            except HTTPException as e:
                report["errors"].append({"line": None, "reason": e.detail})
    return {
        "report": report,
        "preview": preview_result,
        "can_import": preview_result is not None,
        "backup_note": "확정 시 거래·장부 변경 전 서버 백업이 생성됩니다. 오류 행은 수정한 뒤 다시 가져오세요. 중복은 제외합니다.",
    }


class RestoreTransaction(Input):
    revision: UUID
    ledger_revision: UUID
    history_id: UUID
    expected_digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None


class RestoreTransactionCommit(RestoreTransaction):
    password: SecretStr


def restoration(db, cfg, data, owner, lock=False):
    from .workspace import (
        HISTORY_RETENTION_DAYS as LEDGER_DAYS,
        published_document,
    )
    from .ledger_versions import validate_document
    from pydantic import ValidationError

    ledger, current = sources(db, cfg, owner, lock)
    if (
        not current
        or current["revision"] != data.revision
        or ledger["revision"] != data.ledger_revision
    ):
        raise HTTPException(
            409, "거래·장부가 바뀌었습니다. 다시 읽고 복원 미리보기하세요."
        )
    entry = db.execute(
        "SELECT * FROM wealthlens.transaction_history WHERE id=%s AND owner_id=%s AND created_at>=now()-%s",
        (data.history_id, owner, timedelta(days=HISTORY_RETENTION_DAYS)),
    ).fetchone()
    if not entry:
        raise HTTPException(404, "복원할 거래 이력이 없거나 보존 기간이 지났습니다.")
    backup = db.execute(
        "SELECT revision,document,document_hash FROM wealthlens.workspace_history WHERE owner_id=%s AND revision=%s AND archived_at>=now()-%s",
        (owner, entry["workspace_revision"], timedelta(days=LEDGER_DAYS)),
    ).fetchone()
    if not backup:
        raise HTTPException(
            409,
            "연결 원장 백업이 정리되어 함께 복원할 수 없습니다. 보관한 JSON을 검증해 가져오세요.",
        )
    if (
        stored_digest(backup["document"])
        != backup["document_hash"]
    ):
        raise HTTPException(409, "백업 무결성을 확인할 수 없습니다.")
    previous = published_document(ledger["document"])
    backup = open_row(cfg, owner, backup, HISTORY)
    restored = read_document(backup["document"])[0].model_dump(mode="json")
    if restored["version"] < previous.version:
        raise HTTPException(
            409, "구버전으로 원장을 덮어쓰지 않습니다. 원본을 내려받아 변환하세요."
        )
    restored["journal"] = previous.model_dump(mode="json")["journal"]
    restored["as_of"] = max(
        [restored["as_of"], *(j["as_of"] for j in restored["journal"])]
    )
    target = entry["before_document"] or entry["after_document"]
    payload = TransactionPlan.model_validate(target).model_dump(mode="json")
    if entry["before_document"] is None:
        payload["trades"] = []
    ids = {t["id"] for t in payload["trades"]}
    payload["trades"].extend(
        dict(t, voided=True)
        for t in current["document"]["trades"]
        if t["id"] not in ids
    )
    dates = [t["traded_on"] for t in payload["trades"]]
    payload["opening_date"] = min([payload["opening_date"], *dates])
    payload["as_of"] = max([payload["as_of"], restored["as_of"], *dates])
    payload.update(valuation_choice="manual", opening_balances_confirmed=True)
    try:
        proposed = validate_document(restored)
        plan = normalize(TransactionPlan.model_validate(payload), current)
        result = replay(plan, proposed)
    except (ValidationError, TransactionError):
        raise HTTPException(
            422,
            "함께 복원할 초기값·날짜·현금·수량·참조가 유효하지 않습니다. 원본을 내보내 검증하세요.",
        ) from None
    result.update(
        retired_deposit_contracts=(entry["before_result"] or {}).get(
            "retired_deposit_contracts", {}
        ),
        last_applied=None,
        ledger_effect={
            "mode": "restore",
            "changes": [],
            "notes": [
                "선택 이력의 변경 전 거래·장부로 함께 복원합니다. 이후 거래 ID는 취소 표시로 보존하며 현재 저널은 유지합니다. 거래 기준일은 보존 행의 날짜를 포함합니다."
            ],
        },
    )
    digest = hashlib.sha256(
        canonical(
            [
                str(data.history_id),
                str(data.revision),
                str(data.ledger_revision),
                proposed.model_dump(mode="json"),
                plan.model_dump(mode="json"),
                result,
            ]
        ).encode()
    ).hexdigest()
    counts = {
        "restored": True,
        "source_history_id": str(data.history_id),
        "added": 0,
        "edited": 0,
        "voided": sum(t.voided for t in plan.trades),
        "opening_changed": True,
    }
    return ledger, current, proposed, plan, result, digest, counts


@router.post("/restore-preview")
def restore_preview(data: RestoreTransaction, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        ledger, current, proposed, plan, result, digest, counts = restoration(
            db, cfg, data, owner
        )
    return {
        "plan": plan,
        "result": result,
        "digest": digest,
        "change_counts": counts,
        "previous_result": current["result"],
        "workspace": proposed,
        "note": "원본 전체가 평문 복원됩니다. 장부 변경 전 상태·현재 저널 보존·이후 거래 취소를 확인하세요.",
    }


@router.post("/restore")
def restore_transactions(data: RestoreTransactionCommit, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        ledger, current, proposed, plan, result, digest, counts = restoration(
            db, cfg, data, owner, True
        )
        if data.expected_digest != digest:
            raise HTTPException(409, "정확한 복원 미리보기로 확정하세요.")
        response = persist_prepared(db, cfg, owner, ledger, current, plan, result, counts)
        row = write_workspace(db, cfg, owner, proposed.model_dump(mode="json"), ledger["revision"], restore=True)
        if row is None:
            raise HTTPException(409, "장부를 다시 읽은 후 저장하세요.")
        db.execute(
            "UPDATE wealthlens.transaction_books SET ledger_revision=%s WHERE owner_id=%s",
            (row["revision"], owner),
        )
        response.update(ledger_revision=row["revision"], ledger_applied=True)
    return response
