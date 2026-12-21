"""Owner-only, revision-bound transaction previews and immutable before-images."""

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Annotated
from uuid import UUID, uuid4
from fastapi import APIRouter, HTTPException
from pydantic import Field
from psycopg.types.json import Jsonb
from .hosted_auth import Input, Owner, Config, verify_account_password
from .workspace import archive_document, RawWorkspace
from .ledger_versions import read_document
from .transaction_model import TransactionPlan, MAX_TRANSACTION_BYTES
from .transaction_engine import replay, TransactionError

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
        changed = before is None or {
            k: v for k, v in before.items() if k not in ignored
        } != t.model_dump(mode="json", exclude=ignored)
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
        elif {
            k: v for k, v in before.items() if k not in ("created_at", "updated_at")
        } != t.model_dump(mode="json", exclude={"created_at", "updated_at"}):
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
    return {
        "ledger_revision": ledger["revision"],
        "workspace": book,
        "opening_note": "기존 평가액에서 수량을 추정하지 않습니다. 거래 시작 전 수량·현금·원가를 확인하세요. 직접 평가액 장부는 거래 없이 그대로 사용할 수 있습니다.",
        "limits": {"transactions": 5000, "bytes": MAX_TRANSACTION_BYTES},
        "p4_cost_basis_connection": "미반영: 단계1은 별도 거래 계산만 저장하며 장부 원가 적용은 다음 단계에서 연결합니다.",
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
        if plan.valuation_choice == "transactions":
            raise HTTPException(
                422,
                "단계1은 직접 평가액 유지(manual)만 지원합니다. 장부 반영은 후속 단계에서 연결합니다.",
            )
        archive_document(db, owner, ledger)
        stamped = normalize(plan, current, True).model_dump(mode="json")
        new_revision = uuid4()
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
                ledger["revision"],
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
        "ledger_applied": False,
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


@router.post("/export")
def export(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        _, current = sources(db, owner)
        histories = db.execute(
            "SELECT * FROM wealthlens.transaction_history WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
            (owner, timedelta(days=HISTORY_RETENTION_DAYS), HISTORY_MAX_ENTRIES),
        ).fetchall()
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
