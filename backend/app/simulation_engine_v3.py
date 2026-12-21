"""Frozen P4 stage1 engine3 compatibility. Change the new engine, never this math."""

from math import log1p, sqrt
from time import monotonic
import numpy as np
from .forecast import ForecastInterrupted, correlation_factor
from .simulation_model import return_summary

SIMULATION_ENGINE = 3

PENSION = {"pension", "irp", "dc"}
PROPERTY = {"real_estate_primary", "real_estate_investment"}


def quantiles(values):
    # Same order-statistic convention as Forecast v1 (including even-N midpoint).
    v = np.sort(np.asarray(values))
    n = len(v)
    return dict(
        zip(
            ("p10", "p25", "p50", "p75", "p90"),
            (
                round(float(v[(n - 1) // 10])),
                round(float(v[(n - 1) // 4])),
                round(float((v[(n - 1) // 2] + v[n // 2]) / 2)),
                round(float(v[(3 * n - 1) // 4])),
                round(float(v[(9 * n - 1) // 10])),
            ),
        )
    )


def run_cells_v3(plan, active=lambda: True):
    rng = np.random.default_rng(plan.seed)
    p, n = plan.paths, len(plan.cells)
    k = len(plan.markets)
    balances = (
        np.broadcast_to([c.initial_krw for c in plan.cells], (p, n))
        .astype(float)
        .copy()
    )
    basis = (
        np.broadcast_to([c.cost_basis_krw or 0 for c in plan.cells], (p, n))
        .astype(float)
        .copy()
    )
    ids = {c.id: i for i, c in enumerate(plan.cells)}
    cash = next(
        (
            i
            for i, c in enumerate(plan.cells)
            if c.asset_class == "cash"
            and c.wrapper == "general"
            and c.liquidity_lock == "L0"
            and c.unlock_month == 0
        ),
        None,
    )
    if cash is None:
        raise ValueError("인출·정산용 일반 L0 현금 셀이 필요합니다.")
    root, info = (
        correlation_factor(plan.correlations_bps)
        if k
        else ([], {"correlation_adjusted": False, "max_correlation_adjustment": 0})
    )
    root = np.asarray(root)
    exposures = np.array(
        [[c.exposures.get(m.key, 0) / 10000 for m in plan.markets] for c in plan.cells]
    )
    sig = np.array([m.annual_volatility_bps / 10000 / sqrt(12) for m in plan.markets])
    drift = np.array(
        [
            log1p(m.annual_return_bps / 10000) / 12 - s * s / 2
            for m, s in zip(plan.markets, sig)
        ]
    )
    flows = {f.month: f for f in plan.flows}
    events = {}
    for event in plan.events:
        events.setdefault(event.month, []).append(event)
    totals = {
        key: np.zeros(p)
        for key in [
            "contributions",
            "market_return",
            "income_return",
            "fees",
            "realized_gains",
            "income",
            "spending",
            "shortfall",
            "housing_borrowing",
        ]
    }
    sources = {
        key: np.zeros(p)
        for key in [
            "cash",
            "deposit_maturity",
            "general_sales",
            "isa",
            "pension",
            "property_sales",
            "rental",
        ]
    }
    yearly = []
    fail = np.zeros(p, dtype=bool)
    first_fail = np.zeros(p, dtype=int)
    matured = set()
    unlocked = set()
    outstanding_debt = plan.initial_debt_krw
    rebalancings = []
    shortfall_rows = []
    cost_basis_missing = any(
        c.cost_basis_krw is None and c.initial_krw for c in plan.cells
    )
    deadline = monotonic() + 40

    def eligible(i, month):
        c = plan.cells[i]
        if c.primary_home or c.asset_class in PROPERTY or c.liquidity_lock == "LX":
            return False
        if i not in unlocked and (c.unlock_month is None or month < c.unlock_month):
            return False
        if c.deterministic and i not in matured:
            return plan.allow_early_deposit
        return c.liquidity_lock not in ("L3",)

    def group(i):
        c = plan.cells[i]
        return (
            "deposit_maturity"
            if c.deterministic
            else "pension"
            if c.wrapper in PENSION
            else "isa"
            if c.wrapper == "isa"
            else "cash"
            if c.asset_class == "cash"
            else "general_sales"
        )

    def ordered(month):
        if plan.strategy == "user_order":
            return [ids[key] for key in plan.user_order]

        def rank(i):
            c = plan.cells[i]
            return (
                0
                if c.asset_class == "cash" and c.wrapper == "general"
                else 1
                if c.deterministic
                else 4
                if c.wrapper == "isa"
                else 5
                if c.wrapper in PENSION
                else 2
                if "bond" in c.asset_class
                else 3,
                i,
            )

        return sorted(range(n), key=rank)

    def sell(i, needed, month, track=True):
        c = plan.cells[i]
        reserve = c.reserve_krw * (1 + plan.inflation_bps / 10000) ** (month / 12)
        available = np.maximum(0, balances[:, i] - reserve)
        fee = (
            (plan.early_deposit_cost_bps or 0) / 10000
            if c.deterministic and i not in matured
            else c.sale_cost_bps / 10000
        )
        gross = np.minimum(available, needed / (1 - fee)) if fee < 1 else np.zeros(p)
        ratio = np.divide(
            gross, balances[:, i], out=np.zeros(p), where=balances[:, i] > 0
        )
        realized = gross - basis[:, i] * ratio
        basis[:, i] *= 1 - ratio
        balances[:, i] -= gross
        totals["fees"] += gross * fee
        totals["realized_gains"] += realized
        net = gross * (1 - fee)
        if track:
            sources[group(i)] += net
        return net

    def transfer(i, j, month):
        reserve = plan.cells[i].reserve_krw * (1 + plan.inflation_bps / 10000) ** (
            month / 12
        )
        amount = np.maximum(0, balances[:, i] - reserve)
        ratio = np.divide(
            amount, balances[:, i], out=np.zeros(p), where=balances[:, i] > 0
        )
        moved_basis = basis[:, i] * ratio
        balances[:, j] += amount
        balances[:, i] -= amount
        basis[:, j] += moved_basis
        basis[:, i] -= moved_basis

    def withdraw(amount, month, track=True):
        remaining = np.maximum(0, np.broadcast_to(amount, (p,))).astype(float).copy()
        candidates = [i for i in ordered(month) if eligible(i, month)]
        if plan.strategy == "legacy_proportional":
            avail = (
                np.stack(
                    [
                        np.maximum(
                            0,
                            balances[:, i]
                            - plan.cells[i].reserve_krw
                            * (1 + plan.inflation_bps / 10000) ** (month / 12),
                        )
                        for i in candidates
                    ],
                    axis=1,
                )
                if candidates
                else np.zeros((p, 0))
            )
            total = avail.sum(axis=1)
            original = remaining.copy()
            for j, i in enumerate(candidates):
                remaining -= sell(
                    i,
                    np.divide(
                        original * avail[:, j], total, out=np.zeros(p), where=total > 0
                    ),
                    month,
                    track,
                )
        else:
            for i in candidates:
                remaining -= sell(i, remaining, month, track)
        return np.maximum(0, remaining)

    def observe(month, flow):
        def point(mask):
            return balances[:, mask].sum(axis=1)

        available = [i for i in range(n) if eligible(i, month)]
        # Buffer and restricted balances never hide spendable depletion.
        usable = sum(
            (
                np.maximum(
                    0,
                    balances[:, i]
                    - plan.cells[i].reserve_krw
                    * (1 + plan.inflation_bps / 10000) ** (month / 12),
                )
                for i in available
            ),
            np.zeros(p),
        )
        homes = (
            point([i for i, c in enumerate(plan.cells) if c.primary_home])
            - totals["housing_borrowing"]
        )
        total = balances.sum(axis=1) - outstanding_debt - totals["housing_borrowing"]
        inflation = (1 + plan.inflation_bps / 10000) ** (month / 12)
        yearly.append(
            {
                "month": month,
                "year": plan.as_of.year
                + (plan.as_of.month - 1 + max(0, month - 1)) // 12,
                "net_worth_nominal": quantiles(total),
                "net_worth_real": quantiles(total / inflation),
                "spendable_nominal": quantiles(usable),
                "spendable_real": quantiles(usable / inflation),
                "home_equity_median_krw": round(float(np.median(homes))),
                "pension_median_krw": round(
                    float(
                        np.median(
                            point(
                                [
                                    i
                                    for i, c in enumerate(plan.cells)
                                    if c.wrapper in PENSION
                                ]
                            )
                        )
                    )
                ),
                "liquid_median_krw": round(float(np.median(usable))),
            }
        )

    observe(0, None)
    for month in range(1, plan.months + 1):
        if monotonic() > deadline:
            raise ForecastInterrupted("deadline")
        if month % 3 == 1 and not active():
            raise ForecastInterrupted("cancelled")
        before = balances.copy()
        if k:
            shocks = rng.standard_normal((p, k)) @ root.T
            market_returns = np.expm1(drift + sig * shocks)
            returns = market_returns @ exposures.T
            balances *= 1 + returns
        totals["market_return"] += (balances - before).sum(axis=1)
        # Income return is separated FROM total return, never added a second time.
        for i, c in enumerate(plan.cells):
            if c.deterministic:
                continue
            income = np.minimum(
                balances[:, i],
                c.monthly_income_krw
                * (1 + plan.inflation_bps / 10000) ** ((month - 1) / 12)
                if c.monthly_income_krw is not None
                else before[:, i] * (c.income_yield_bps or 0) / 120000,
            )
            if c.wrapper == "general":
                balances[:, i] -= income
                balances[:, cash] += income
                basis[:, cash] += income
            totals["income_return"] += income
            if c.asset_class in PROPERTY:
                sources["rental"] += income
            fee = balances[:, i] * (c.annual_fee_bps or 0) / 120000
            balances[:, i] -= fee
            totals["fees"] += fee
        flow = flows.get(month)
        if flow:
            outstanding_debt = flow.debt_balance_krw
            balances[:, cash] += flow.income_krw + flow.housing_borrowing_krw
            basis[:, cash] += flow.income_krw + flow.housing_borrowing_krw
            totals["income"] += flow.income_krw
            totals["housing_borrowing"] += flow.housing_borrowing_krw
            amounts = flow.contract_contributions
            total = sum(amounts.values())
            if total:
                missing = (
                    withdraw(total, month, False)
                    if plan.contribution_funding == "cash"
                    else np.zeros(p)
                )
                paid = np.maximum(0, total - missing)
                fraction = paid / total
                for ident, value in amounts.items():
                    i = ids[ident]
                    balances[:, i] += value * fraction
                    basis[:, i] += value * fraction
                totals["contributions"] += paid
                totals["shortfall"] += missing
                newly = (missing > 0.5) & ~fail
                first_fail[newly] = month
                fail |= missing > 0.5
        for event in events.get(month, []):
            i = ids[event.cell_id]
            if event.kind == "home_equity_draw":
                continue  # Loan balance tracked with P2 receipts below.
            if event.kind == "unlock":
                unlocked.add(i)
                if event.target_cell_id:
                    j = ids[event.target_cell_id]
                    transfer(i, j, month)
                matured.add(i)
            elif event.kind == "interest":
                target = cash if plan.cells[i].wrapper == "general" else i
                balances[:, target] += event.interest_krw
                basis[:, target] += event.interest_krw
                totals["income_return"] += event.interest_krw
            elif event.kind == "maturity":
                interest = (
                    event.interest_krw
                    * np.minimum(1, balances[:, i] / event.amount_krw)
                    if event.amount_krw
                    else np.full(p, event.interest_krw)
                )
                balances[:, i] += interest
                basis[:, i] += interest
                totals["income_return"] += interest
                matured.add(i)
                if event.target_cell_id:
                    j = ids[event.target_cell_id]
                    transfer(i, j, month)
            elif event.kind in ("sale", "downsizing", "reinvest"):
                amount = (
                    balances[:, i] * event.fraction_bps / 10000
                    if event.amount_krw is None
                    else np.minimum(balances[:, i], event.amount_krw)
                )
                # Explicit property event bypasses automatic waterfall prohibition only here.
                fee_rate = (
                    (plan.early_deposit_cost_bps or 0) / 10000
                    if plan.cells[i].deterministic and i not in matured
                    else plan.cells[i].sale_cost_bps / 10000
                )
                net = sell(i, amount * (1 - fee_rate), month, False)
                j = ids[event.target_cell_id] if event.target_cell_id else cash
                balances[:, j] += net
                basis[:, j] += net
                sources[
                    "property_sales"
                    if plan.cells[i].asset_class in PROPERTY
                    else "general_sales"
                ] += net
        flow = flows.get(month)
        if flow:
            amounts = flow.contributions
            total = sum(amounts.values())
            if total:
                missing = (
                    withdraw(total, month, False)
                    if plan.contribution_funding == "cash"
                    else np.zeros(p)
                )
                paid = np.maximum(0, total - missing)
                fraction = paid / total
                for ident, value in amounts.items():
                    i = ids[ident]
                    balances[:, i] += value * fraction
                    basis[:, i] += value * fraction
                totals["contributions"] += paid
                totals["shortfall"] += missing
                newly = (missing > 0.5) & ~fail
                first_fail[newly] = month
                fail |= missing > 0.5
            spending = flow.essential_krw + flow.discretionary_krw
            missing = withdraw(spending, month)
            newly = (missing > 0.5) & ~fail
            first_fail[newly] = month
            fail |= missing > 0.5
            totals["spending"] += spending - missing
            totals["shortfall"] += missing
            if np.any(missing > 0.5):
                shortfall_rows.append(
                    {
                        "month": month,
                        "year": plan.as_of.year
                        + (plan.as_of.month - 1 + month - 1) // 12,
                        "paths": int(np.sum(missing > 0.5)),
                        **quantiles(missing),
                    }
                )
        # Only currently unlocked listed assets within ONE wrapper can trade.
        if month % 12 == 0 and plan.rebalance in ("annual_band", "annual_full"):
            for wrapper in sorted({c.wrapper for c in plan.cells}):
                indices = [
                    i
                    for i, c in enumerate(plan.cells)
                    if c.wrapper == wrapper
                    and not c.deterministic
                    and c.asset_class not in PROPERTY
                    and c.liquidity_lock not in ("LX", "L3")
                    and eligible(i, month)
                    and c.reserve_krw == 0
                ]
                weights = np.array(
                    [plan.cells[i].target_weight_bps for i in indices], float
                )
                if not len(indices) or not weights.sum():
                    continue
                weights /= weights.sum()
                total = balances[:, indices].sum(axis=1)
                current = np.divide(
                    balances[:, indices],
                    total[:, None],
                    out=np.zeros((p, len(indices))),
                    where=total[:, None] > 0,
                )
                deviation = np.abs(current - weights)
                trigger = (
                    np.ones(p, dtype=bool)
                    if plan.rebalance == "annual_full"
                    else np.any(
                        (deviation > plan.band_absolute_bps / 10000)
                        | (deviation > weights * plan.band_relative_bps / 10000),
                        axis=1,
                    )
                )
                targets = total[:, None] * weights
                pool = np.zeros(p)
                for j, i in enumerate(indices):
                    pool += sell(
                        i,
                        np.where(
                            trigger, np.maximum(0, balances[:, i] - targets[:, j]), 0
                        ),
                        month,
                        False,
                    )
                deficits = np.maximum(0, targets - balances[:, indices])
                sums = deficits.sum(axis=1)
                for j, i in enumerate(indices):
                    purchase = np.divide(
                        pool * deficits[:, j], sums, out=np.zeros(p), where=sums > 0
                    )
                    balances[:, i] += purchase
                    basis[:, i] += purchase
                rebalancings.append(
                    {"month": month, "wrapper": wrapper, "paths": int(trigger.sum())}
                )
        if (
            not np.all(np.isfinite(balances))
            or np.max(balances) > 9_007_199_254_740_991
        ):
            raise ValueError("잔액 계산 범위를 넘습니다.")
        if month % 12 == 0 or month == plan.months:
            observe(month, flow)
    total = balances.sum(axis=1) - outstanding_debt - totals["housing_borrowing"]
    legacy_met = (
        np.ones(p, dtype=bool)
        if plan.legacy_target_krw is None
        else total >= plan.legacy_target_krw
    )
    if plan.legacy_target_bps is not None:
        legacy_met &= total * (1 - plan.legacy_target_bps / 10000) >= 0
    return {
        "version": SIMULATION_ENGINE,
        "schema_version": 2,
        "seed": plan.seed,
        "paths": p,
        "currency": "KRW",
        "basis": "nominal_and_real",
        "pretax": True,
        "tax_status": "needs_rule",
        "fully_funded_paths": int((~fail).sum()),
        "goal_reached_paths": int((~fail & legacy_met).sum()),
        "depletion_probability": float(fail.mean()),
        "distribution": yearly,
        "shortfalls": shortfall_rows,
        "first_shortfall_month": quantiles(first_fail[first_fail > 0])
        if np.any(first_fail)
        else None,
        "totals": {key: quantiles(value) for key, value in totals.items()},
        "withdrawal_sources": {key: quantiles(value) for key, value in sources.items()},
        "rebalance_events": rebalancings,
        "rebalance_denominator": "unlocked_listed_financial_within_wrapper_excluding_buffer",
        "provenance": plan.provenance.model_dump(mode="json"),
        "return_assumptions": [
            return_summary(m, plan.inflation_bps) for m in plan.markets
        ],
        "cost_basis_missing": cost_basis_missing,
        "numpy_version": np.__version__,
        **info,
        "stress_slots": {
            "student_t": "not_run",
            "crisis_correlation": "not_run",
            "historical_replay": "input_data_required",
        },
        "limitations": [
            "추정이며 보장 아님. 일반 정보이며 개인 재무 자문이 아닙니다.",
            "월별 로그정규는 급락 꼬리와 변동성 군집을 과소평가할 수 있습니다.",
            "단계1은 세전·needs_rule. 주택연금 누적 원금만 부채로 반영하며 보증료·대출이자는 규칙 확인 필요.",
            "인출 순서는 사용자 계산 가정이며 추천이 아닙니다.",
        ],
    }
