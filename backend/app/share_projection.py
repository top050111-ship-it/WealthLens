"""Server allowlists redact before snapshot storage and every live serialization."""

from .snapshots import measure
from .review_report import Settings, evaluate
from .budget_model import BudgetPlan
from .budget_engine import essential_source
from .transaction_model import TransactionPlan
from .ledger_versions import read_document

RULE_LABELS = {
    "security": "동일 종목 집중도",
    "theme": "테마 집중도",
    "emergency": "비상금 개월 수",
    "short_term": "단기 버킷 변동성",
    "goal": "목표 납입",
    "freshness": "입력 신선도",
    "classification": "분류 확인",
    "protection": "예금자보호",
    "ladder": "만기 사다리",
    "tax_calendar": "세제 일정",
}
CLASSES = {
    "kr_equity",
    "kr_bond",
    "mixed_fund",
    "real_estate_primary",
    "real_estate_investment",
    "listed_real_asset",
    "cash",
    "deposit",
    "bond",
    "equity",
    "fund",
    "pension",
    "alternative",
    "property",
    "insurance",
    "global_equity",
    "domestic_equity",
    "global_bond",
    "domestic_bond",
    "real_estate",
    "gold",
    "crypto",
    "time_deposit",
    "installment_savings",
    "insurance_surrender",
    "unclassified",
    "alternative_other",
}


def project(rows, scopes, hide):
    ledger, settings_row, budget, transactions = rows
    book = read_document(ledger["document"])[0]
    settings = (
        Settings.model_validate(settings_row["settings"])
        if settings_row
        else Settings()
    )
    measured = measure(book, str(ledger["revision"]), settings.model_dump(mode="json"))
    summary = measured["summary"]
    payload = {
        "as_of": book.as_of.isoformat(),
        "valuation_status": "complete"
        if summary["net_worth_krw"] is not None
        else "partial",
    }
    if "dashboard" in scopes:
        total = summary["known_assets_krw"]
        allocation = []
        for key, value in measured["allocation_krw"].items():
            row = {
                "asset_class": key if key in CLASSES else "other",
                "share": value / total if total else None,
            }
            if not hide:
                row["amount_krw"] = value
            allocation.append(row)
        dashboard = {"allocation": allocation, "basis": "known_valuations_only"}
        if not hide:
            dashboard.update(
                known_assets_krw=summary["known_assets_krw"],
                total_debt_krw=summary["total_debt_krw"],
                net_worth_krw=summary["net_worth_krw"],
            )
        payload["dashboard"] = dashboard
    if "buckets" in scopes:
        payload["buckets"] = []
        for i, b in enumerate(summary["buckets"]):
            row = {
                "label": f"버킷 {i + 1}" if hide else b["name"],
                "progress": b["progress"],
            }
            if not hide:
                row.update(
                    current_krw=b["valued_krw"],
                    target_krw=b["target_krw"],
                    due=b["due"].isoformat()
                    if hasattr(b["due"], "isoformat")
                    else str(b["due"]),
                )
            payload["buckets"].append(row)
    if "review" in scopes:
        expense = None
        if settings.current_expense_source == "budget" and budget:
            try:
                expense = essential_source(
                    BudgetPlan.model_validate(budget["document"]),
                    book,
                    TransactionPlan.model_validate(transactions["document"])
                    if transactions
                    else None,
                    settings.budget_actual_month,
                )
            except ValueError:
                expense = {
                    "status": "manual_fallback",
                    "amount_krw": None,
                    "month": settings.budget_actual_month,
                    "note": "완료 실제 월을 확인할 수 없어 수동 필수지출로 대체합니다.",
                }
        result = evaluate(book, settings, actual_expense=expense)
        payload["review"] = [
            {
                "key": r["key"],
                "title": RULE_LABELS[r["key"]],
                "level": r["level"]
                if r["level"] in ("정상", "주의", "점검 필요")
                else "점검 필요",
                "status": r["status"]
                if r["status"] in ("evaluated", "needs_input")
                else "needs_input",
            }
            for r in result["rules"]
            if r["key"] in RULE_LABELS
        ]
    return payload
