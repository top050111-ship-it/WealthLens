"""Configurable evidence checks; signals never prescribe investment actions."""

import json
from pathlib import Path


from datetime import date, datetime, timezone
from calendar import monthrange
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator
from psycopg.types.json import Jsonb
from .ledger_storage import open_row
from .hosted_auth import Input, Owner, Config, verify_account_password
from .workspace import RawWorkspace
from .ledger_versions import read_document
from .ledger import Text
from .snapshots import measure, listing

REVIEW_RULES = json.loads(
    (Path(__file__).parent / "data/review-rules.json").read_text()
)
router = APIRouter(prefix="/api/v1/review")
Money = Annotated[int, Field(strict=True, ge=0, le=100_000_000_000)]
Bps = Annotated[int, Field(strict=True, ge=0, le=10000)]


class Settings(Input):
    version: Literal[1] = 1
    single_warn_bps: Bps = 2500
    single_check_bps: Bps = 5000
    theme_warn_bps: Bps = 4000
    theme_check_bps: Bps = 6000
    emergency_min_months: Annotated[int, Field(strict=True, ge=0, le=60)] = 3
    emergency_normal_months: Annotated[int, Field(strict=True, ge=0, le=120)] = 6
    stale_warn_days: Annotated[int, Field(strict=True, ge=0, le=3650)] = 30
    stale_check_days: Annotated[int, Field(strict=True, ge=0, le=3650)] = 60
    current_essential_monthly_krw: Money | None = None
    current_expense_source: Literal["manual","budget"] = "manual"
    budget_actual_month: Annotated[str,Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")] | None = None
    emergency_bucket_ids: list[UUID] = Field(default_factory=list, max_length=100)
    security_ids: dict[str, Text] = Field(default_factory=dict, max_length=200)
    theme_tags: dict[str, list[Text]] = Field(default_factory=dict, max_length=200)
    bucket_monthly_contributions: dict[str, Money] = Field(
        default_factory=dict, max_length=100
    )

    @model_validator(mode="after")
    def bounds(self):
        if self.budget_actual_month:
            date.fromisoformat(self.budget_actual_month + "-01")
        if (
            self.version != 1
            or self.single_warn_bps > self.single_check_bps
            or self.theme_warn_bps > self.theme_check_bps
            or self.emergency_min_months > self.emergency_normal_months
            or self.stale_warn_days > self.stale_check_days
        ):
            raise ValueError("주의/점검 임계값 순서를 확인하세요.")
        if any(
            len(tags) > 12 or len(set(tags)) != len(tags)
            for tags in self.theme_tags.values()
        ):
            raise ValueError("자산당 테마 태그는 중복 없이12개 이하여야 합니다.")
        return self


class Update(Input):
    revision: UUID | None
    settings: Settings


@router.get("/settings")
def get_settings(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision,settings,updated_at FROM wealthlens.review_settings WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    return row or {
        "revision": None,
        "settings": Settings().model_dump(mode="json"),
        "updated_at": None,
    }


@router.put("/settings")
def save_settings(data: Update, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        if data.revision is None:
            row = db.execute(
                "INSERT INTO wealthlens.review_settings(owner_id,settings) VALUES(%s,%s) ON CONFLICT(owner_id) DO NOTHING RETURNING revision,settings,updated_at",
                (owner, Jsonb(data.settings.model_dump(mode="json"))),
            ).fetchone()
        else:
            row = db.execute(
                "UPDATE wealthlens.review_settings SET revision=gen_random_uuid(),updated_at=clock_timestamp(),settings=%s WHERE owner_id=%s AND revision=%s RETURNING revision,settings,updated_at",
                (Jsonb(data.settings.model_dump(mode="json")), owner, data.revision),
            ).fetchone()
        if not row:
            raise HTTPException(409, "점검 설정이 바뀌었습니다. 다시 읽으세요.")
    return row


def evaluate(book, settings, today=None, last_saved_at=None, settings_revision=None, actual_expense=None):
    today = today or date.today()
    measured = measure(
        book, "current", settings.model_dump(mode="json"), settings_revision
    )
    summary = measured["summary"]
    net = summary["net_worth_krw"]
    values = {str(a.id): a.value_krw() for a in book.assets}
    included = {
        str(a.id): a
        for a in book.assets
        if not (
            book.version == 2
            and a.asset_class == "insurance_surrender"
            and not a.details.include_in_net_worth
        )
    }
    values = {key: values[key] for key in included}
    complete = all(v is not None for v in values.values())
    rules = []

    def add(key, title, level, evidence, missing=False):
        rules.append(
            {
                "key": key,
                "title": title,
                "level": level,
                "status": "needs_input" if missing else "evaluated",
                "has_verified_signal": not missing and level != "정상",
                "evidence": evidence,
                "as_of": book.as_of.isoformat(),
                "message": "입력·근거를 확인해 보세요."
                if missing
                else "근거 수치를 확인해 보세요.",
            }
        )

    def severity(amount, denominator, warn, check):
        return (
            "점검 필요"
            if amount * 10000 > denominator * check
            else "주의"
            if amount * 10000 > denominator * warn
            else "정상"
        )

    def concentration(kind, groups, warn, check, unknown):
        rows = []
        for key, amount in groups.items():
            ratio = amount / net if net is not None and net > 0 and complete else None
            rows.append(
                {
                    "identity": key,
                    "numerator_krw": amount,
                    "denominator_krw": net,
                    "ratio": ratio,
                }
            )
        missing = bool(unknown) or not complete or net is None or net <= 0
        add(
            kind,
            "단일 종목 집중도" if kind == "security" else "테마 집중도",
            "점검 필요"
            if missing
            else severity(max(groups.values(), default=0), net, warn, check),
            {
                "holdings": sorted(
                    rows, key=lambda r: r["numerator_krw"], reverse=True
                ),
                "unknown_asset_ids": unknown,
                "warn_bps": warn,
                "check_bps": check,
                "denominator": "순자산",
                "note": "테마는 중복 태그가 있을 수 있어 테마 합계를 전체 자산에 다시 더하지 않습니다.",
            },
            missing,
        )

    securities = {}
    themes = {}
    unknown = []
    for key, a in included.items():
        value = values[key]
        if a.type in ("equity", "fund"):
            identity = settings.security_ids.get(key)
            if not identity:
                unknown.append(key)
            elif value is not None:
                securities[identity] = securities.get(identity, 0) + value
        for tag in settings.theme_tags.get(key, []):
            if value is not None:
                themes[tag] = themes.get(tag, 0) + value
    concentration(
        "security",
        securities,
        settings.single_warn_bps,
        settings.single_check_bps,
        unknown,
    )
    untagged = [
        key
        for key, a in included.items()
        if a.type in ("equity", "fund") and not settings.theme_tags.get(key)
    ]
    concentration(
        "theme", themes, settings.theme_warn_bps, settings.theme_check_bps, untagged
    )
    buckets = {str(b.id): b for b in book.buckets}
    emergency = [
        key
        for key, a in included.items()
        if getattr(buckets.get(str(a.bucket_id)), "purpose", None) == "emergency"
        or a.bucket_id in settings.emergency_bucket_ids
    ]
    emergency_value = sum(values[key] or 0 for key in emergency)
    expense = settings.current_essential_monthly_krw
    expense_source = {"status":"manual_input","month":None,"note":"현재 월 필수지출 사용자 입력. P3 은퇴 지출은 사용하지 않습니다."}
    if settings.current_expense_source == "budget":
        expense_source = actual_expense or {"status":"manual_fallback","month":settings.budget_actual_month,"note":"완료 실제 월이 없어 수동 입력값을 사용합니다."}
        if expense_source.get("amount_krw") is not None:
            expense = expense_source["amount_krw"]
    months = (
        emergency_value / expense
        if expense
        and all(values[k] is not None for k in emergency)
        and (book.version == 2 or settings.emergency_bucket_ids)
        else None
    )
    add(
        "emergency",
        "비상금 개월 수",
        "점검 필요"
        if months is None or months < settings.emergency_min_months
        else "주의"
        if months < settings.emergency_normal_months
        else "정상",
        {
            "numerator_krw": emergency_value,
            "denominator_krw": expense,
            "months": months,
            "source": expense_source["note"],
            "expense_provenance": expense_source,
            "min_months": settings.emergency_min_months,
            "normal_months": settings.emergency_normal_months,
        },
        months is None,
    )
    near = []
    for key, b in buckets.items():
        if not 0 <= (b.due - today).days <= 365:
            continue
        assets = [a for a in included.values() if str(a.bucket_id) == key]
        volatile = [
            a
            for a in assets
            if (
                a.asset_class not in ("cash", "time_deposit", "installment_savings")
                if book.version == 2
                else a.type not in ("cash", "deposit")
            )
        ]
        missing = any(values[str(a.id)] is None for a in assets)
        near.append(
            {
                "bucket_id": key,
                "name": b.name,
                "volatile_krw": sum(values[str(a.id)] or 0 for a in volatile),
                "total_krw": sum(values[str(a.id)] or 0 for a in assets),
                "missing": missing,
            }
        )
    add(
        "short_term",
        "1년 내 자금 분리",
        "점검 필요"
        if any(r["volatile_krw"] > 0 or r["missing"] for r in near)
        else "정상",
        {"buckets": near, "window_days": 365},
        any(r["missing"] for r in near),
    )
    goals = []
    for key, b in buckets.items():
        items = [values[k] for k, a in included.items() if str(a.bucket_id) == key]
        amount = sum(v or 0 for v in items)
        monthly = settings.bucket_monthly_contributions.get(key)
        remaining = max(0, (b.due.year - today.year) * 12 + b.due.month - today.month)
        projected = (
            amount + monthly * remaining
            if monthly is not None and all(v is not None for v in items)
            else amount
            if amount >= b.target_krw and all(v is not None for v in items)
            else None
        )
        if b.due <= today and all(v is not None for v in items):
            projected = amount
        goals.append(
            {
                "bucket_id": key,
                "name": b.name,
                "current_krw": amount,
                "target_krw": b.target_krw,
                "due": b.due.isoformat(),
                "monthly_contribution_krw": monthly,
                "projected_krw": projected,
                "missing": projected is None,
                "note": "미래 수익률0 가정·명시 월 납입만 반영; 납입 재원/실행을 보장하지 않습니다.",
            }
        )
    add(
        "goal",
        "목표 궤도",
        "점검 필요"
        if any(r["missing"] for r in goals)
        else "주의"
        if any(r["projected_krw"] < r["target_krw"] for r in goals)
        else "정상",
        {"buckets": goals},
        any(r["missing"] for r in goals),
    )
    dates = (
        [("장부 기준일", book.as_of)]
        + [(str(a.id), a.valuation_date) for a in included.values()]
        + [(str(a.id) + ":FX", a.quote.as_of) for a in included.values() if a.quote]
    )
    if last_saved_at is not None:
        dates.append(("마지막 저장", last_saved_at))
    age = max(((today - d).days for _, d in dates), default=0)
    add(
        "freshness",
        "데이터 신선도",
        "점검 필요"
        if age > settings.stale_check_days
        else "주의"
        if age > settings.stale_warn_days
        else "정상",
        {
            "oldest_age_days": age,
            "inputs": [
                {"source": k, "as_of": d.isoformat(), "age_days": (today - d).days}
                for k, d in dates
            ],
            "warn_days": settings.stale_warn_days,
            "check_days": settings.stale_check_days,
        },
    )
    if book.version == 2:
        review = sum(
            values[k] or 0
            for k, a in included.items()
            if a.classification_confidence != "confirmed"
            or a.asset_class == "unclassified"
        )
        total = summary["known_assets_krw"]
        ratio = review / total if total and complete else None
        add(
            "classification",
            "분류 확인 필요 비중",
            "주의" if review > 0 else "정상",
            {"numerator_krw": review, "denominator_krw": total, "ratio": ratio},
            not complete,
        )
    institutions = {}
    accounts = {str(a.id): a for a in book.accounts}
    for key, a in included.items():
        if a.type == "deposit" or getattr(a, "asset_class", None) in (
            "time_deposit",
            "installment_savings",
        ):
            institution = accounts[str(a.account_id)].institution
            institutions[institution] = (
                None
                if values[key] is None or institutions.get(institution, 0) is None
                else institutions.get(institution, 0) + values[key]
            )
    add(
        "protection",
        "예금자보호 점검",
        "점검 필요",
        {
            "status": "needs_rule",
            "year": today.year,
            "limit_krw": REVIEW_RULES["deposit_protection"]["limit_krw"],
            "rule": REVIEW_RULES["deposit_protection"],
            "institution_deposit_krw": institutions,
            "note": "법정 보호 한도·상품/기관별 적용 범위 원문 검증이 필요합니다. 예금 합계만으로 보호 여부를 확정하지 않습니다.",
        },
        True,
    )
    end_month = today.year * 12 + today.month - 1 + 24
    ey, em = divmod(end_month, 12)
    end = date(ey, em + 1, min(today.day, monthrange(ey, em + 1)[1]))
    maturities = [
        {
            "asset_id": str(d.asset_id),
            "matures": d.matures.isoformat(),
            "days_until": (d.matures - today).days,
        }
        for d in book.deposits
        if today <= d.matures <= end
    ]
    add(
        "ladder",
        "24개월 만기 사다리",
        "주의" if any(r["days_until"] <= 30 for r in maturities) else "정상",
        {
            "maturities": sorted(maturities, key=lambda r: r["matures"]),
            "source": "장부 계약 만기일",
        },
    )
    isa = [
        {
            "account_id": str(a.id),
            "maturity": a.maturity.isoformat(),
            "days_until": (a.maturity - today).days,
        }
        for a in book.accounts
        if a.type == "isa" and a.maturity and 0 <= (a.maturity - today).days <= 60
    ]
    add(
        "tax_calendar",
        "세제 일정 안내",
        "점검 필요",
        {
            "status": "needs_rule",
            "year": today.year,
            "rule": REVIEW_RULES["tax_calendar"],
            "contract_isa_maturities": isa,
            "note": "계약 만기일은 입력 기준입니다. ISA 이전60일·세액공제 마감·해외주식 신고기한은 검증 규칙 없이 확정하지 않습니다.",
        },
        True,
    )
    for rule in rules:
        if rule["key"] == "goal":
            rule["has_verified_signal"] = any(
                r["projected_krw"] is not None and r["projected_krw"] < r["target_krw"]
                for r in goals
            )
        if rule["key"] == "short_term":
            rule["has_verified_signal"] = any(r["volatile_krw"] > 0 for r in near)
    return {
        "schema_version": 1,
        "ledger_schema_version": book.version,
        "assets": [
            {
                "id": str(a.id),
                "name": a.name,
                "type": a.type,
                "value_krw": values[str(a.id)],
            }
            for a in included.values()
        ],
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": book.as_of.isoformat(),
        "summary": summary,
        "analysis": measured["analysis"],
        "allocation_krw": measured["allocation_krw"],
        "rules": rules,
        "signal_count": sum(r["has_verified_signal"] for r in rules),
        "input_required_count": sum(r["status"] == "needs_input" for r in rules),
        "notice": "일반 정보이며 개인 재무 자문이 아닙니다. 모든 신호는 확인 필요 정보이며 매수·매도 지시가 아닙니다.",
    }


@router.get("/report")
def report(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision,document,updated_at FROM wealthlens.workspaces WHERE owner_id=%s",
            (owner,),
        ).fetchone()
        row = open_row(cfg, owner, row)
        settings = db.execute(
            "SELECT revision,settings FROM wealthlens.review_settings WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "저장 장부가 없습니다. 먼저 장부를 저장하세요.")
    checked_settings = Settings.model_validate(settings["settings"]) if settings else Settings()
    expense = None
    if checked_settings.current_expense_source == "budget":
        from .budget_engine import essential_source
        from .budget_model import BudgetPlan
        from .transaction_model import TransactionPlan
        with cfg.connect() as db:
            budget = db.execute("SELECT document,revision FROM wealthlens.budget_books WHERE owner_id=%s",(owner,)).fetchone()
            tx = db.execute("SELECT document FROM wealthlens.transaction_books WHERE owner_id=%s",(owner,)).fetchone()
        if budget:
            try:
                expense = essential_source(BudgetPlan.model_validate(budget["document"]),read_document(row["document"])[0],TransactionPlan.model_validate(tx["document"]) if tx else None,checked_settings.budget_actual_month)
                expense["budget_revision"] = str(budget["revision"])
            except ValueError:
                expense = {"status":"manual_fallback","month":checked_settings.budget_actual_month,"amount_krw":None,"note":"예산·거래 저장본 규격을 확인할 수 없어 수동 필수지출로 대체합니다."}
    result = evaluate(
        read_document(row["document"])[0],
        checked_settings,
        actual_expense=expense,
    )
    result.update(
        {
            "ledger_revision": row["revision"],
            "last_saved_at": row["updated_at"],
            "settings_revision": settings["revision"] if settings else None,
            "snapshots": listing(owner, cfg),
        }
    )
    return result


@router.post("/export")
def export(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    return {
        "report": report(owner, cfg),
        "settings": get_settings(owner, cfg),
        "metadata": {
            "schema_version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "app_version": "0.1.0",
            "basis": "saved",
        },
    }
