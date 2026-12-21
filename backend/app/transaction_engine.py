"""Decimal average-cost replay. No prices, starting quantities, or tax rates are invented."""

from decimal import Decimal, localcontext
from .ledger import round_won

SAFE = 9_007_199_254_740_991


class TransactionError(ValueError):
    def __init__(self, message, trade_id=None):
        super().__init__(message)
        self.trade_id = trade_id


def is_cash(asset):
    return getattr(asset, "asset_class", asset.type) == "cash"


def is_deposit(asset):
    return getattr(asset, "asset_class", asset.type) in (
        "deposit",
        "time_deposit",
        "installment_savings",
    )


def replay(plan, book):
    with localcontext() as context:
        context.prec = 64
        return _replay(plan, book)


def _replay(plan, book):
    assets = {a.id: a for a in book.assets}
    accounts = {a.id: a for a in book.accounts}
    debts = {d.id: d for d in book.liabilities}
    cash = {c.cash_asset_id: c.balance_minor for c in plan.cash}
    positions = {
        p.asset_id: {
            "quantity": p.quantity,
            "basis": Decimal(p.cost_basis_krw)
            if p.cost_basis_krw is not None
            else None,
        }
        for p in plan.positions
    }
    balances = dict(plan.liability_balances)
    for key in cash:
        if key not in assets or not is_cash(assets[key]):
            raise TransactionError("초기 현금 참조를 확인하세요.")
    for key in positions:
        if key not in assets or is_cash(assets[key]):
            raise TransactionError(
                "초기 포지션은 저장 장부의 비현금 자산이어야 합니다."
            )
    for key, position in positions.items():
        units = position["quantity"] * (100 if assets[key].currency == "USD" else 1)
        if is_deposit(assets[key]) and units != units.to_integral_value():
            raise TransactionError(
                "예적금 초기 원금 수량은 통화 최소단위로 표시 가능해야 합니다."
            )
    if set(balances) - set(debts):
        raise TransactionError("초기 부채 참조를 확인하세요.")
    marks = {m.asset_id: m for m in plan.marks}
    if set(marks) - (set(positions) | set(cash)):
        raise TransactionError("평가 단가의 대상 포지션을 확인하세요.")
    journals = {j.id for j in book.journal}
    if any(
        set(t.journal_ids) - journals or len(t.journal_ids) != len(set(t.journal_ids))
        for t in [*plan.positions, *plan.trades]
    ):
        raise TransactionError("연결 저널은 현재 장부의 중복 없는 저널 ID여야 합니다.")
    for key, mark in marks.items():
        if key in cash and mark.unit_price != 1:
            raise TransactionError("현금 평가는 통화1단위 기준으로 환율만 지정하세요.")
        if (assets[key].currency == "USD") != (mark.quote is not None):
            raise TransactionError("평가 단가의 통화·환율을 확인하세요.")
    invalidated = set()
    rows = []
    warnings = []
    income = []
    gaps = []
    total_realized = Decimal(0)
    total_fees = Decimal(0)
    ordered = sorted(
        enumerate(plan.trades), key=lambda pair: (pair[1].traded_on, pair[0])
    )
    for original_index, t in ordered:
        if t.voided:
            continue
        if (
            t.account_id not in accounts
            or t.cash_asset_id not in cash
            or assets[t.cash_asset_id].account_id != t.account_id
        ):
            raise TransactionError(
                "거래의 계좌·초기 현금 참조를 확인하세요.", trade_id=str(t.id)
            )
        if t.traded_on < accounts[t.account_id].opened:
            raise TransactionError(
                "거래일은 계좌 개설일 이후여야 합니다.", trade_id=str(t.id)
            )
        cash_asset = assets[t.cash_asset_id]
        if cash_asset.currency != t.currency:
            raise TransactionError(
                "거래와 계좌 현금의 통화가 다릅니다. 환전 내역은 별도 확인하세요.",
                trade_id=str(t.id),
            )
        if t.asset_id:
            if (
                t.asset_id not in assets
                or assets[t.asset_id].account_id != t.account_id
                or assets[t.asset_id].currency != t.currency
            ):
                raise TransactionError(
                    "대상 자산의 소유 계좌·통화를 확인하세요.", trade_id=str(t.id)
                )
            if (
                t.kind in ("buy", "sell", "deposit_contribution", "deposit_maturity")
                and t.asset_id not in positions
            ):
                raise TransactionError(
                    "대상 자산의 초기 수량·원가를 확인하세요.", trade_id=str(t.id)
                )
        if t.kind in ("deposit_contribution", "deposit_maturity") and not is_deposit(
            assets[t.asset_id]
        ):
            raise TransactionError(
                "예적금 거래는 예금성 자산에만 기록하세요.", trade_id=str(t.id)
            )
        if t.kind in ("buy", "sell") and is_deposit(assets[t.asset_id]):
            raise TransactionError(
                "예적금은 납입/만기 유형으로 원금을 기록하세요.", trade_id=str(t.id)
            )
        if t.kind == "transfer":
            if (
                t.to_cash_asset_id not in cash
                or t.to_cash_asset_id == t.cash_asset_id
                or assets[t.to_cash_asset_id].account_id == t.account_id
            ):
                raise TransactionError(
                    "다른 계좌의 초기 현금 자산을 선택하세요.", trade_id=str(t.id)
                )
            if t.traded_on < accounts[assets[t.to_cash_asset_id].account_id].opened:
                raise TransactionError(
                    "받는 계좌 개설일 이전에 이체할 수 없습니다.", trade_id=str(t.id)
                )
            if assets[t.to_cash_asset_id].currency != t.currency:
                raise TransactionError(
                    "이체 통화가 다릅니다. 자동 환전하지 않습니다.", trade_id=str(t.id)
                )
        if t.kind == "debt_repayment" and (
            t.liability_id not in balances or t.currency != "KRW"
        ):
            raise TransactionError(
                "초기 원화 부채와 상환 계좌를 확인하세요.", trade_id=str(t.id)
            )
        rate = t.quote.krw_per_usd / 100 if t.currency == "USD" else Decimal(1)
        amount = Decimal(t.amount_minor) * rate
        fees = Decimal(t.fee_minor) * rate
        tax = Decimal(t.tax_minor) * rate
        before = cash[t.cash_asset_id]
        p = positions.get(t.asset_id)
        old_qty = p["quantity"] if p else None
        old_basis = p["basis"] if p else None
        realized = None
        income_krw = None
        if t.kind == "buy":
            if (
                p["quantity"] == 0
                and p["basis"] is None
                and t.asset_id not in invalidated
            ):
                p["basis"] = Decimal(0)
            p["quantity"] += t.quantity
            if p["basis"] is not None:
                p["basis"] += amount + fees + tax
            cash[t.cash_asset_id] -= t.amount_minor + t.fee_minor + t.tax_minor
        elif t.kind == "sell":
            removed = (
                p["basis"] * t.quantity / p["quantity"]
                if p["basis"] is not None
                and p["quantity"] > 0
                and t.quantity <= p["quantity"]
                else None
            )
            realized = amount - fees - tax - removed if removed is not None else None
            p["quantity"] -= t.quantity
            p["basis"] = p["basis"] - removed if removed is not None else None
            if p["quantity"] == 0 and removed is not None:
                p["basis"] = Decimal(0)
            cash[t.cash_asset_id] += t.amount_minor - t.fee_minor - t.tax_minor
        elif t.kind in ("deposit", "dividend", "interest"):
            cash[t.cash_asset_id] += t.amount_minor - t.fee_minor - t.tax_minor
            if t.kind in ("dividend", "interest"):
                income_krw = amount
        elif t.kind in ("withdraw", "fee"):
            cash[t.cash_asset_id] -= t.amount_minor + t.fee_minor + t.tax_minor
        elif t.kind == "transfer":
            cash[t.cash_asset_id] -= t.amount_minor + t.fee_minor + t.tax_minor
            cash[t.to_cash_asset_id] += t.amount_minor
        elif t.kind == "deposit_contribution":
            units = Decimal(t.amount_minor) / (100 if t.currency == "USD" else 1)
            if (
                p["quantity"] == 0
                and p["basis"] is None
                and t.asset_id not in invalidated
            ):
                p["basis"] = Decimal(0)
            p["quantity"] += units
            if p["basis"] is not None:
                p["basis"] += amount + fees + tax
            cash[t.cash_asset_id] -= t.amount_minor + t.fee_minor + t.tax_minor
        elif t.kind == "deposit_maturity":
            units = Decimal(t.amount_minor) / (100 if t.currency == "USD" else 1)
            removed = (
                p["basis"] * units / p["quantity"]
                if p["basis"] is not None
                and p["quantity"] > 0
                and units <= p["quantity"]
                else None
            )
            p["quantity"] -= units
            p["basis"] = p["basis"] - removed if removed is not None else None
            cash[t.cash_asset_id] += (
                t.amount_minor + t.interest_minor - t.fee_minor - t.tax_minor
            )
            income_krw = Decimal(t.interest_minor) * rate
        elif t.kind == "debt_repayment":
            if t.amount_minor > balances[t.liability_id]:
                raise TransactionError(
                    "상환 원금이 남은 부채를 초과합니다.", trade_id=str(t.id)
                )
            balances[t.liability_id] -= t.amount_minor
            cash[t.cash_asset_id] -= (
                t.amount_minor + t.interest_minor + t.fee_minor + t.tax_minor
            )
        if cash[t.cash_asset_id] < 0 or (p and p["quantity"] < 0):
            gaps.append(
                {
                    "transaction_id": str(t.id),
                    "date": t.traded_on.isoformat(),
                    "reason": "incomplete_backdated_history",
                }
            )
            if not (plan.allow_backdated_gaps and t.traded_on < plan.as_of):
                raise TransactionError(
                    "초과 매도 또는 현금 부족입니다. 초기 잔액·날짜 순서를 확인하세요.",
                    trade_id=str(t.id),
                )
            if p:
                p["basis"] = None
                invalidated.add(t.asset_id)
        if any(
            v is not None and abs(v) > SAFE
            for v in (old_basis, p["basis"] if p else None)
        ):
            raise TransactionError(
                "거래별 원가가 화면의 정확한 정수 상한을 넘습니다.", trade_id=str(t.id)
            )
        total_fees += fees + (amount if t.kind == "fee" else 0)
        if realized is not None:
            total_realized += realized
        if income_krw is not None:
            income.append(
                {
                    "transaction_id": str(t.id),
                    "asset_id": str(t.asset_id) if t.asset_id else None,
                    "account_id": str(t.account_id),
                    "date": t.traded_on.isoformat(),
                    "kind": t.kind,
                    "gross_krw": round_won(income_krw),
                    "withheld_krw": round_won(tax),
                    "rule_status": "needs_rule",
                    "source": "user_recorded_actual_not_forecast",
                }
            )
        rows.append(
            {
                "id": str(t.id),
                "date": t.traded_on.isoformat(),
                "kind": t.kind,
                "cash_asset_id": str(t.cash_asset_id),
                "cash_before_minor": before,
                "cash_after_minor": cash[t.cash_asset_id],
                "cash_change_minor": cash[t.cash_asset_id] - before,
                "currency": t.currency,
                "quantity_before": str(old_qty) if old_qty is not None else None,
                "quantity_after": str(p["quantity"]) if p else None,
                "cost_basis_before_krw": round_won(old_basis)
                if old_basis is not None
                else None,
                "cost_basis_after_krw": round_won(p["basis"])
                if p and p["basis"] is not None
                else None,
                "realized_gain_krw": round_won(realized)
                if realized is not None
                else None,
                "income_gross_krw": round_won(income_krw)
                if income_krw is not None
                else None,
                "withheld_krw": round_won(tax),
                "source": t.source,
            }
        )
    if any(v < 0 for v in cash.values()) or any(
        p["quantity"] < 0 for p in positions.values()
    ):
        raise TransactionError("기준일의 최종 현금·수량은 음수일 수 없습니다.")
    if gaps:
        warnings.append(
            "소급 순서의 일시 음수를 명시 허용했습니다. 해당 자산 원가·실현손익은 계산 불가로 유지합니다. 최종 잔액은 음수가 아닙니다."
        )
    output = []
    differences = []
    for key, p in positions.items():
        asset = assets[key]
        mark = marks.get(key)
        value = (
            round_won(
                p["quantity"]
                * mark.unit_price
                * (100 if asset.currency == "USD" else 1)
            )
            if mark
            else 0
            if p["quantity"] == 0
            else None
        )
        converted = (
            Decimal(value)
            * (mark.quote.krw_per_usd / 100 if mark and mark.quote else 1)
            if value is not None
            else None
        )
        if converted is not None and (abs(value) > SAFE or abs(converted) > SAFE):
            raise TransactionError("평가 금액이 화면의 정확한 정수 상한을 넘습니다.")
        basis = round_won(p["basis"]) if p["basis"] is not None else None
        output.append(
            {
                "asset_id": str(key),
                "quantity": str(p["quantity"]),
                "cost_basis_krw": basis,
                "average_cost_krw": str(p["basis"] / p["quantity"])
                if p["basis"] is not None and p["quantity"] > 0
                else None,
                "basis_status": "average_cost_recorded"
                if basis is not None
                else "cost_basis_missing",
                "calculated_minor_value": value,
                "manual_minor_value": asset.minor_value,
                "currency": asset.currency,
                "valuation_date": plan.as_of.isoformat(),
                "valuation_quote": mark.quote.model_dump(mode="json")
                if mark and mark.quote
                else None,
                "simple_valuation_gain_krw": round_won(
                    Decimal(value)
                    * (mark.quote.krw_per_usd / 100 if mark and mark.quote else 1)
                    - p["basis"]
                )
                if value is not None and p["basis"] is not None
                else None,
                "xirr": None,
                "twr": None,
                "return_metric_status": "계산 불가: XIRR 현금흐름 정의/다중 근과 TWR 구간별 평가 입력·검증이 필요합니다.",
            }
        )
        if (
            value is None
            or value != asset.minor_value
            or (book.version == 2 and basis != asset.cost_basis_krw)
        ):
            differences.append(
                {
                    "asset_id": str(key),
                    "manual_minor_value": asset.minor_value,
                    "calculated_minor_value": value,
                    "manual_cost_basis_krw": getattr(asset, "cost_basis_krw", None),
                    "calculated_cost_basis_krw": basis,
                }
            )
    for key, value in cash.items():
        if value != assets[key].minor_value:
            differences.append(
                {
                    "asset_id": str(key),
                    "manual_minor_value": assets[key].minor_value,
                    "calculated_minor_value": value,
                }
            )
    for key, value in balances.items():
        if value != debts[key].balance_krw:
            differences.append(
                {
                    "liability_id": str(key),
                    "manual_balance_krw": debts[key].balance_krw,
                    "calculated_balance_krw": value,
                }
            )
    if any(abs(v) > SAFE for v in cash.values()) or any(
        p["cost_basis_krw"] is not None and abs(p["cost_basis_krw"]) > SAFE
        for p in output
    ):
        raise TransactionError("거래 집계가 화면의 정확한 정수 상한을 넘습니다.")
    if abs(total_realized) > SAFE or abs(total_fees) > SAFE:
        raise TransactionError("손익·수수료 합계가 화면의 정확한 정수 상한을 넘습니다.")
    return {
        "version": 1,
        "as_of": plan.as_of.isoformat(),
        "cost_policy": "decimal_average_buy_fees_and_taxes_capitalized_sell_fees_and_taxes_net_proceeds",
        "positions": output,
        "cash": {str(k): v for k, v in cash.items()},
        "liability_balances": {str(k): v for k, v in balances.items()},
        "rows": rows,
        "income_tax_events": income,
        "realized_gain_known_krw": round_won(total_realized),
        "fees_krw": round_won(total_fees),
        "gaps": gaps,
        "warnings": warnings,
        "differences": differences,
        "requires_valuation_choice": bool(differences),
        "missing_cost_basis_assets": [
            p["asset_id"] for p in output if p["cost_basis_krw"] is None
        ],
        "source_note": "사용자 수동/CSV 기록. 실제 계좌 연결·주문 실행 없음. 과거 배당·이자를 미래 현금흐름에 다시 더하지 않습니다.",
    }
