"""Owner-only budget drafts, preview/confirm, bounded before-images and manual imports."""

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, HTTPException
from pydantic import Field, SecretStr, ValidationError
from psycopg.types.json import Jsonb
from .ledger_storage import open_row
from .hosted_auth import Owner, Config, Input, verify_account_password
from .budget_model import BudgetPlan, Actual
from .budget_engine import analyze_budget
from .ledger_versions import read_document
from .transaction_model import TransactionPlan
from .transactions import canonical
from .strict_csv import CsvError, parse_csv, csv_text

router = APIRouter(prefix="/api/v1/budgets")
MAX_BYTES = 4 * 1024 * 1024
HISTORY_LIMIT = 20
HISTORY_DAYS = 180
CSV_HEADERS = tuple(
    "id,day,flow,category_id,amount_krw,transaction_id,bucket_id,memo".split(",")
)


class Mutation(Input):
    revision: UUID | None
    ledger_revision: UUID | None
    transaction_revision: UUID | None
    plan: BudgetPlan
    expected_digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None


def sources(db, cfg, owner, lock=False):
    if lock:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
    rows = []
    for table in ("workspaces", "transaction_books", "budget_books"):
        rows.append(
            db.execute(
                f"SELECT * FROM wealthlens.{table} WHERE owner_id=%s"
                + (" FOR UPDATE" if lock else ""),
                (owner,),
            ).fetchone()
        )
    rows[0] = open_row(cfg, owner, rows[0])
    return rows


def saved_plan(document):
    try:
        return BudgetPlan.model_validate(document)
    except ValueError:
        raise HTTPException(
            409,
            "저장 예산 형식을 읽을 수 없습니다. 원본을 내보내 호환 버전으로 확인하세요.",
        ) from None


def prepare(data, rows):
    ledger, trades, current = rows
    if [data.ledger_revision, data.transaction_revision, data.revision] != [
        ledger["revision"] if ledger else None,
        trades["revision"] if trades else None,
        current["revision"] if current else None,
    ]:
        raise HTTPException(
            409, "예산·장부·거래 리비전이 바뀌었습니다. 다시 읽고 미리보기하세요."
        )
    if current:
        saved_plan(current["document"])
    plan = data.plan.model_dump(mode="json")
    if (
        len(json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode())
        > MAX_BYTES
    ):
        raise HTTPException(413, "예산 입력은4MiB 이하여야 합니다.")
    book = read_document(ledger["document"])[0] if ledger else None
    transactions = (
        TransactionPlan.model_validate(trades["document"]) if trades else None
    )
    analysis = analyze_budget(data.plan, book, transactions)
    if analysis["issues"]:
        raise HTTPException(
            422, "연결 거래·버킷이 바뀌었습니다. 날짜·유형·금액과 연결을 확인하세요."
        )
    digest = hashlib.sha256(
        canonical(
            [
                str(data.revision),
                str(data.ledger_revision),
                str(data.transaction_revision),
                plan,
                analysis,
            ]
        ).encode()
    ).hexdigest()
    return {
        "plan": data.plan,
        "analysis": analysis,
        "digest": digest,
        "revision": data.revision,
        "ledger_revision": data.ledger_revision,
        "transaction_revision": data.transaction_revision,
        "requires_confirmation": True,
    }


def view(rows):
    ledger, trades, current = rows
    plan = saved_plan(current["document"]) if current else None
    book = read_document(ledger["document"])[0] if ledger else None
    tx = TransactionPlan.model_validate(trades["document"]) if trades else None
    return {
        "revision": current["revision"] if current else None,
        "ledger_revision": ledger["revision"] if ledger else None,
        "transaction_revision": trades["revision"] if trades else None,
        "plan": plan,
        "analysis": analyze_budget(plan, book, tx) if plan else None,
        "pruned_count": current["pruned_count"] if current else 0,
    }


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        return view(sources(db, cfg, owner))


@router.get("/options")
def options(owner: Owner, cfg: Config):
    from .budget_engine import linked_amount
    from .budget_model import Actual

    with cfg.connect() as db:
        ledger, trades, _ = sources(db, cfg, owner)
    book = read_document(ledger["document"])[0] if ledger else None
    tx = TransactionPlan.model_validate(trades["document"]) if trades else None
    links = []
    for t in tx.trades if tx else []:
        if t.voided:
            continue
        amounts = {}
        for flow in ("income", "expense", "saving"):
            # Model construction is only an internal query of legal link types; no input is persisted.
            entry = Actual.model_construct(flow=flow, day=t.traded_on)
            value = linked_amount(entry, t)
            if value is not None:
                amounts[flow] = value
        if amounts:
            links.append(
                {
                    "id": str(t.id),
                    "day": t.traded_on.isoformat(),
                    "kind": t.kind,
                    "amounts_krw": amounts,
                }
            )
    return {
        "ledger_revision": ledger["revision"] if ledger else None,
        "transaction_revision": trades["revision"] if trades else None,
        "buckets": [{"id": b.id, "name": b.name} for b in book.buckets] if book else [],
        "transactions": links,
        "csv_headers": CSV_HEADERS,
        "budget_csv_headers": ("month", "category_id", "amount_krw"),
        "budget_csv_template": csv_text(("month", "category_id", "amount_krw"), []),
        "csv_template": csv_text(CSV_HEADERS, []),
        "limits": {"actuals": 5000, "months": 120, "bytes": MAX_BYTES},
        "notice": "연결은 거래를 복사 입력하지 않는 참조입니다. 매수·매도·투자 이체는 소비 지출/소득에 합산하지 않습니다. 고정비는 실제 기록에 자동 기입하지 않습니다.",
    }


@router.post("/preview")
def preview(data: Mutation, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        return prepare(data, sources(db, cfg, owner))


def persist(db, owner, rows, plan):
    current = rows[2]
    revision = uuid4()
    document = plan.model_dump(mode="json")
    db.execute(
        "INSERT INTO wealthlens.budget_books(owner_id,revision,document) VALUES(%s,%s,%s) ON CONFLICT(owner_id) DO UPDATE SET revision=excluded.revision,document=excluded.document,updated_at=clock_timestamp()",
        (owner, revision, Jsonb(document)),
    )
    db.execute(
        "INSERT INTO wealthlens.budget_history(owner_id,before_document,after_document,source_revision,after_revision) VALUES(%s,%s,%s,%s,%s)",
        (
            owner,
            Jsonb(current["document"]) if current else None,
            Jsonb(document),
            current["revision"] if current else None,
            revision,
        ),
    )
    removed = db.execute(
        "DELETE FROM wealthlens.budget_history WHERE owner_id=%s AND (created_at<now()-%s OR id NOT IN(SELECT id FROM wealthlens.budget_history WHERE owner_id=%s ORDER BY created_at DESC,id DESC LIMIT %s)) RETURNING id",
        (owner, timedelta(days=HISTORY_DAYS), owner, HISTORY_LIMIT),
    ).fetchall()
    if removed:
        db.execute(
            "UPDATE wealthlens.budget_books SET pruned_count=pruned_count+%s WHERE owner_id=%s",
            (len(removed), owner),
        )
    return {"revision": revision, "plan": plan, "backup_created": True}


@router.post("/commit")
def commit(data: Mutation, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        rows = sources(db, cfg, owner, True)
        preview = prepare(data, rows)
        if data.expected_digest != preview["digest"]:
            raise HTTPException(409, "정확한 예산 미리보기로 확정하세요.")
        return persist(db, owner, rows, data.plan)


class CsvRequest(Mutation):
    csv_text: str
    kind: Literal["actuals", "budgets"] = "actuals"


def actual_key(a):
    return (a.day, a.flow, a.category_id, a.amount_krw, a.transaction_id, a.bucket_id)


@router.post("/csv-preview")
def csv_preview(data: CsvRequest, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        rows = sources(db, cfg, owner)
        prepare(data, rows)
        if data.kind == "budgets":
            return preview_budget_rows(data, rows)
        try:
            raw = parse_csv(data.csv_text, CSV_HEADERS)
        except CsvError as e:
            raise HTTPException(422, str(e)) from None
        seen = {actual_key(a) for a in data.plan.actuals}
        ids = {a.id for a in data.plan.actuals}
        links = {a.transaction_id for a in data.plan.actuals if a.transaction_id}
        accepted = []
        line_by_id = {}
        errors = []
        duplicates = []
        categories = {c.id for c in data.plan.categories}
        for line, row in raw:
            if row is None:
                errors.append({"line": line, "reason": "열 개수가 헤더와 다릅니다."})
                continue
            try:
                values = {k: v.strip() or None for k, v in row.items()}
                amount = row["amount_krw"]
                if not amount.isascii() or not amount.isdecimal():
                    raise ValueError("금액은 KRW 원 단위 양의 정수여야 합니다.")
                values.update(
                    id=values["id"] or str(uuid4()),
                    amount_krw=int(amount),
                    source="csv",
                    memo=row["memo"] or None,
                )
                entry = Actual.model_validate(values)
                if entry.category_id and entry.category_id not in categories:
                    raise ValueError("현재 예산에 없는 카테고리입니다.")
                if (
                    entry.id in ids
                    or actual_key(entry) in seen
                    or entry.transaction_id
                    and entry.transaction_id in links
                ):
                    duplicates.append(
                        {
                            "line": line,
                            "reason": "동일 ID·거래 참조 또는 일자·유형·분류·금액 중복",
                        }
                    )
                    continue
                accepted.append(entry)
                line_by_id[str(entry.id)] = line
                ids.add(entry.id)
                seen.add(actual_key(entry))
                if entry.transaction_id:
                    links.add(entry.transaction_id)
            except ValidationError as e:
                errors.append(
                    {
                        "line": line,
                        "reason": "; ".join(
                            ".".join(map(str, x["loc"])) + ": " + x["msg"]
                            for x in e.errors(
                                include_input=False, include_context=False
                            )
                        ),
                    }
                )
            except ValueError:
                errors.append(
                    {"line": line, "reason": "금액·카테고리·일자·유형을 확인하세요."}
                )
        preview_result = None
        if not errors and accepted:
            try:
                plan = BudgetPlan.model_validate(
                    {
                        **data.plan.model_dump(mode="json"),
                        "actuals": [
                            a.model_dump(mode="json")
                            for a in [*data.plan.actuals, *accepted]
                        ],
                        "months": [
                            {
                                "month": m.month,
                                "complete": False
                                if m.month
                                in {a.day.strftime("%Y-%m") for a in accepted}
                                else m.complete,
                            }
                            for m in data.plan.months
                        ],
                    }
                )
                linked = analyze_budget(
                    plan,
                    read_document(rows[0]["document"])[0] if rows[0] else None,
                    TransactionPlan.model_validate(rows[1]["document"])
                    if rows[1]
                    else None,
                )["issues"]
                if linked:
                    errors.extend(
                        {"line": line_by_id.get(i["entry_id"]), "reason": i["reason"]}
                        for i in linked
                    )
                else:
                    preview_result = prepare(
                        Mutation(
                            revision=data.revision,
                            ledger_revision=data.ledger_revision,
                            transaction_revision=data.transaction_revision,
                            plan=plan,
                        ),
                        rows,
                    )
            except (ValidationError, HTTPException):
                errors.append(
                    {
                        "line": None,
                        "reason": "전체 기록의5000건/120개월/4MiB 한도와 거래·버킷 참조를 확인하세요.",
                    }
                )
    return {
        "report": {
            "rows": len(raw),
            "accepted": len(accepted),
            "duplicates": duplicates,
            "errors": errors,
        },
        "preview": preview_result,
        "can_import": preview_result is not None,
        "backup_note": "확정 직전 저장본을 서버 이력에 보존합니다. 미저장 초안도 보관하려면 먼저 저장/내보내기하세요.",
    }


@router.get("/history")
def history(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        entries = db.execute(
            "SELECT id,created_at,source_revision,after_revision FROM wealthlens.budget_history WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
            (owner, timedelta(days=HISTORY_DAYS), HISTORY_LIMIT),
        ).fetchall()
    return {
        "entries": entries,
        "max_entries": HISTORY_LIMIT,
        "retention_days": HISTORY_DAYS,
    }


class Restore(Input):
    revision: UUID
    ledger_revision: UUID | None
    transaction_revision: UUID | None
    history_id: UUID
    expected_digest: str | None = None


def restored_preview(db, cfg, owner, data, lock=False):
    rows = sources(db, cfg, owner, lock)
    entry = db.execute(
        "SELECT before_document FROM wealthlens.budget_history WHERE owner_id=%s AND id=%s AND created_at>=now()-%s",
        (owner, data.history_id, timedelta(days=HISTORY_DAYS)),
    ).fetchone()
    if not entry:
        raise HTTPException(404, "예산 백업이 없거나 보존 기간이 지났습니다.")
    payload = entry["before_document"] or BudgetPlan().model_dump(mode="json")
    preview = prepare(
        Mutation(
            revision=data.revision,
            ledger_revision=data.ledger_revision,
            transaction_revision=data.transaction_revision,
            plan=BudgetPlan.model_validate(payload),
        ),
        rows,
    )
    preview["digest"] = hashlib.sha256(
        canonical([str(data.history_id), preview["digest"]]).encode()
    ).hexdigest()
    return rows, preview


@router.post("/restore-preview")
def restore_preview(data: Restore, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        return restored_preview(db, cfg, owner, data)[1]


class RestoreCommit(Restore):
    password: SecretStr


@router.post("/restore")
def restore(data: RestoreCommit, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        rows, preview = restored_preview(db, cfg, owner, data, True)
        if preview["digest"] != data.expected_digest:
            raise HTTPException(409, "정확한 예산 복원 미리보기로 확정하세요.")
        return persist(db, owner, rows, preview["plan"])


class Export(Input):
    password: SecretStr
    basis: Literal["saved", "draft"] = "saved"
    draft: BudgetPlan | None = None
    include_history: bool = False


@router.post("/export")
def export(data: Export, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        rows = sources(db, cfg, owner)
        if data.basis == "draft" and data.draft is None:
            raise HTTPException(422, "내보낼 초안이 없습니다.")
        entries = (
            db.execute(
                "SELECT * FROM wealthlens.budget_history WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
                (owner, timedelta(days=HISTORY_DAYS), HISTORY_LIMIT),
            ).fetchall()
            if data.include_history
            else []
        )
    return {
        "budget": rows[2]
        if data.basis == "saved"
        else {"plan": data.draft, "revision": None},
        "history": entries,
        "metadata": {
            "schema_version": 1,
            "app_version": "0.1.0",
            "basis": data.basis,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "account_deletion": "소유자 예산·이력은 계정 삭제 시 함께 삭제됩니다.",
        },
    }


def preview_budget_rows(data, rows):
    from .budget_model import MonthlyBudget

    try:
        raw = parse_csv(data.csv_text, ("month", "category_id", "amount_krw"))
    except CsvError as e:
        raise HTTPException(422, str(e)) from None
    seen = {(b.month, b.category_id): b.amount_krw for b in data.plan.budgets}
    categories = {c.id for c in data.plan.categories}
    accepted, duplicates, errors = [], [], []
    for line, row in raw:
        if row is None:
            errors.append({"line": line, "reason": "열 개수가 헤더와 다릅니다."})
            continue
        try:
            amount = row["amount_krw"]
            if not amount.isascii() or not amount.isdecimal():
                raise ValueError("KRW 원 단위 정수가 필요합니다.")
            budget = MonthlyBudget.model_validate({**row, "amount_krw": int(amount)})
            from datetime import date

            date.fromisoformat(budget.month + "-01")
            if budget.category_id not in categories:
                raise ValueError("현재 카테고리 ID를 사용하세요.")
            key = (budget.month, budget.category_id)
            if key in seen:
                if seen[key] != budget.amount_krw:
                    errors.append(
                        {
                            "line": line,
                            "reason": "같은 월·카테고리에 다른 예산이 있습니다. 기존 예산 수정으로 확인하세요.",
                        }
                    )
                else:
                    duplicates.append(
                        {"line": line, "reason": "같은 월·카테고리·금액의 예산 중복"}
                    )
                continue
            seen[key] = budget.amount_krw
            accepted.append(budget)
        except ValueError:
            errors.append(
                {"line": line, "reason": "월·카테고리 ID·금액 형식을 확인하세요."}
            )
    preview = None
    if not errors and accepted:
        try:
            plan = BudgetPlan.model_validate(
                {
                    **data.plan.model_dump(mode="json"),
                    "budgets": [
                        b.model_dump(mode="json")
                        for b in [*data.plan.budgets, *accepted]
                    ],
                }
            )
            preview = prepare(
                Mutation(
                    revision=data.revision,
                    ledger_revision=data.ledger_revision,
                    transaction_revision=data.transaction_revision,
                    plan=plan,
                ),
                rows,
            )
        except (ValidationError, HTTPException):
            errors.append(
                {"line": None, "reason": "예산5000건/120개월/4MiB 한도를 확인하세요."}
            )
    return {
        "report": {
            "rows": len(raw),
            "accepted": len(accepted),
            "duplicates": duplicates,
            "errors": errors,
        },
        "preview": preview,
        "can_import": preview is not None,
        "backup_note": "월 예산은 실제 지출과 별개입니다. 확정 직전 저장본을 서버 백업에 보존합니다.",
    }


def purge_expired_budget_history(db):
    db.execute(
        """WITH locked AS MATERIALIZED (
      SELECT owner_id FROM wealthlens.budget_books WHERE owner_id IN (
        SELECT owner_id FROM wealthlens.budget_history WHERE created_at<now()-%s)
      ORDER BY owner_id FOR UPDATE
    ), removed AS (
      DELETE FROM wealthlens.budget_history h USING locked l
      WHERE h.owner_id=l.owner_id AND h.created_at<now()-%s RETURNING h.owner_id
    ), counts AS (SELECT owner_id,count(*) n FROM removed GROUP BY owner_id)
    UPDATE wealthlens.budget_books b SET pruned_count=b.pruned_count+c.n FROM counts c WHERE b.owner_id=c.owner_id""",
        (timedelta(days=HISTORY_DAYS), timedelta(days=HISTORY_DAYS)),
    )
