"""No income/spend inference; linked investment transfers stay out of consumption."""

from datetime import date, timedelta
from decimal import Decimal
from .ledger import round_won


def linked_amount(entry, trade):
    kinds = {
        "income": {"deposit", "dividend", "interest"},
        "expense": {"withdraw", "fee", "debt_repayment"},
        "saving": {"buy", "transfer", "deposit_contribution"},
    }
    if (
        trade.voided
        or trade.kind not in kinds[entry.flow]
        or trade.traded_on != entry.day
    ):
        return None
    rate = (
        trade.quote.krw_per_usd / 100
        if trade.currency == "USD" and trade.quote
        else Decimal(1)
    )
    amount = trade.amount_minor
    if entry.flow == "income":
        amount -= trade.fee_minor + trade.tax_minor
    elif entry.flow == "expense" and trade.kind != "fee":
        amount += trade.fee_minor + trade.tax_minor + trade.interest_minor
    return round_won(Decimal(amount) * rate)


def analyze_budget(plan, book=None, transactions=None, today=None):
    today = today or date.today()
    categories = {str(c.id): c for c in plan.categories}
    buckets = {b.id for b in book.buckets} if book else set()
    trades = {t.id: t for t in transactions.trades} if transactions else {}
    issues = []
    valid = []
    invalid_months = set()
    for entry in plan.actuals:
        reason = None
        if entry.bucket_id and entry.bucket_id not in buckets:
            reason = "적립 버킷이 현재 장부에 없습니다."
        if entry.transaction_id:
            t = trades.get(entry.transaction_id)
            if t is None or linked_amount(entry, t) != entry.amount_krw:
                reason = "연결 거래가 없거나 취소·날짜·유형·금액이 달라졌습니다. 수정 후 다시 확인하세요."
        if reason:
            issues.append({"entry_id": str(entry.id), "reason": reason})
            invalid_months.add(entry.day.strftime("%Y-%m"))
        else:
            valid.append(entry)
    months = sorted(
        {b.month for b in plan.budgets}
        | {a.day.strftime("%Y-%m") for a in plan.actuals}
        | {m.month for m in plan.months}
    )
    completed = {
        m.month for m in plan.months if m.complete and m.month < today.strftime("%Y-%m")
    }
    rows = []
    for month in months:
        entries = [a for a in valid if a.day.strftime("%Y-%m") == month]
        income_rows = [a for a in entries if a.flow == "income"]
        expenses = [a for a in entries if a.flow == "expense"]
        known_income = sum(a.amount_krw for a in income_rows) if income_rows else None
        spending = sum(a.amount_krw for a in expenses)
        complete = month in completed and month not in invalid_months
        coherent = month not in invalid_months
        cat_rows = []
        for key, c in categories.items():
            budget = next(
                (
                    b.amount_krw
                    for b in plan.budgets
                    if b.month == month and str(b.category_id) == key
                ),
                None,
            )
            actual = sum(a.amount_krw for a in expenses if str(a.category_id) == key)
            cat_rows.append(
                {
                    "id": key,
                    "name": c.name,
                    "essential": c.essential,
                    "budget_krw": budget,
                    "actual_krw": actual,
                    "remaining_krw": budget - actual
                    if budget is not None and coherent
                    else None,
                    "share": actual / spending if spending and coherent else None,
                    "budget_ratio": actual / budget if budget and coherent else None,
                }
            )
        rows.append(
            {
                "month": month,
                "complete": complete,
                "recorded_complete": month in completed,
                "coherent": coherent,
                "income_krw": known_income if coherent else None,
                "known_income_subtotal_krw": known_income,
                "spending_krw": spending if coherent else None,
                "known_spending_subtotal_krw": spending,
                "net_inflow_krw": known_income - spending
                if known_income is not None and coherent
                else None,
                "savings_rate": (known_income - spending) / known_income
                if known_income and coherent
                else None,
                "budget_krw": sum(
                    b.amount_krw for b in plan.budgets if b.month == month
                ),
                "essential_krw": sum(
                    a.amount_krw
                    for a in expenses
                    if categories[str(a.category_id)].essential
                )
                if complete
                else None,
                "categories": cat_rows,
                "bucket_saving_krw": sum(
                    a.amount_krw for a in entries if a.flow == "saving"
                ),
                "bucket_allocations": [
                    {
                        "entry_id": str(a.id),
                        "bucket_id": str(a.bucket_id) if a.bucket_id else None,
                        "amount_krw": a.amount_krw,
                    }
                    for a in entries
                    if a.flow == "saving"
                ],
            }
        )
    recurring = []
    for r in plan.recurring:
        factor = {
            "weekly": Decimal(52) / 12,
            "monthly": Decimal(1),
            "quarterly": Decimal(1) / 3,
            "yearly": Decimal(1) / 12,
        }[r.cadence]
        recurring.append(
            {
                "id": str(r.id),
                "name": r.name,
                "active": r.active,
                "monthly_krw": round_won(r.amount_krw * factor) if r.active else 0,
                "next_payment": r.next_payment.isoformat(),
                "overdue": r.active and r.next_payment < today,
                "review_candidate": r.review_candidate,
                "note": "사용자 표시·정보 확인용. 해지 권유가 아닙니다.",
            }
        )
    return {
        "months": rows,
        "recurring": recurring,
        "monthly_fixed_krw": sum(r["monthly_krw"] for r in recurring),
        "issues": issues,
        "assumptions": "주간×52/12, 분기÷3, 연간÷12, 항목별 원 단위 반올림. 고정비는 예정 정보이며 실제 지출에 자동 합산하지 않습니다.",
        "cashflow_note": "수입−실제 소비 지출의 순유입입니다. 적립/투자 이체는 별도 배분 기록이며 소비·소득에 합산하지 않습니다. 소득 미입력 시 순유입·저축률을 추정하지 않습니다.",
    }


def essential_source(plan, book, transactions, month=None, today=None):
    today = today or date.today()
    target = month or (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    analysis = analyze_budget(plan, book, transactions, today)
    expense_months = {
        a.day.strftime("%Y-%m") for a in plan.actuals if a.flow == "expense"
    }
    eligible = [
        m
        for m in analysis["months"]
        if m["complete"] and m["month"] == target and m["month"] in expense_months
    ]
    chosen = eligible[-1] if eligible else None
    return {
        "amount_krw": chosen["essential_krw"] if chosen else None,
        "month": chosen["month"] if chosen else target,
        "status": "actual_complete_month" if chosen else "manual_fallback",
        "note": "사용자가 완료를 확인한 실제 필수지출 합계. P3 은퇴 생활비와 무관합니다."
        if chosen
        else "완료 실제 월이 없거나 연결 거래가 변경되어 수동 현재 필수지출로 대체합니다. 부분 월을 월평균으로 추정하지 않습니다.",
    }
