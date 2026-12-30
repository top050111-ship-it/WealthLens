"""Vectorized extension of the existing lognormal/PSD forecast mathematics."""

from math import log1p, sqrt
from time import monotonic
import numpy as np
from .forecast import ForecastInterrupted, correlation_factor
from .simulation_model import return_summary
from .simulation_tax import TaxBook
from .simulation_report import Diagnostics, FundingTrace
from .simulation_engine_v3 import run_cells_v3

PENSION = {"pension", "irp", "dc"}
PROPERTY = {"real_estate_primary", "real_estate_investment"}


def quantiles(values):
    # Same order-statistic convention as Forecast v1 (including even-N midpoint).
    v = np.sort(np.asarray(values))
    if not np.all(np.isfinite(v)) or np.any(np.abs(v) > 9_007_199_254_740_991):
        raise ValueError("산출액이 정확한 정수 범위를 넘습니다.")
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


def run_cells(plan, active=lambda: True):
    if plan.engine_version == 3:
        return run_cells_v3(plan, active)
    report = Diagnostics(plan) if plan.engine_version >= 5 else None
    funding = FundingTrace(plan) if report else None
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
    taxbook = TaxBook(plan) if plan.engine_version >= 4 and plan.tax.enabled else None
    if taxbook:
        taxbook.plan_cash = cash
    # Engine6 user payout targets are annual account-level constraints in the
    # rules-based waterfall, independent of tax calculations or legal caps.
    # Legacy engines and explicit user/proportional strategies retain their math.
    payout_caps = {}
    payout_used = {}
    if plan.engine_version >= 6 and plan.strategy == "rules":
        for c in plan.cells:
            if c.wrapper in PENSION and c.annual_withdrawal_cap_krw is not None:
                payout_caps[c.account_id] = c.annual_withdrawal_cap_krw

    def payout_key(i, month):
        return (
            plan.as_of.year + (plan.as_of.month - 1 + month - 1) // 12,
            plan.cells[i].account_id,
        )

    def remaining_payout(i, month):
        key = payout_key(i, month)
        if key[1] not in payout_caps:
            return None
        used = payout_used.setdefault(key, np.zeros(p))
        return np.maximum(0, payout_caps[key[1]] - used)

    def record_payout(i, amount, month):
        key = payout_key(i, month)
        if key[1] in payout_caps:
            payout_used.setdefault(key, np.zeros(p))[:] += amount

    root, info = (
        correlation_factor(plan.correlations_bps)
        if k
        else ([], {"correlation_adjusted": False, "max_correlation_adjustment": 0})
    )
    root = np.asarray(root)
    stress_meta = {
        "mode": plan.stress.mode,
        "clipped_innovations": 0,
        "note": "기본 결과를 대체하지 않는 별도 스트레스 가정.",
    }
    if report and plan.stress.mode == "crisis_correlation" and k:
        selected = set(plan.stress.market_keys) or {
            key
            for c in plan.cells
            if c.asset_class
            not in PROPERTY | {"cash", "time_deposit", "installment_savings"}
            for key in c.exposures
        }
        rho = plan.stress.crisis_blend_bps / 10000
        mask = np.array([m.key in selected for m in plan.markets])
        d = np.where(mask, np.sqrt(1 - rho), 1)
        v = np.where(mask, np.sqrt(rho), 0)
        original = root @ root.T
        crisis = original * d[:, None] * d[None, :] + np.outer(v, v)
        new_root, new_info = correlation_factor(
            np.rint(crisis * 10000).astype(int).tolist()
        )
        root = np.asarray(new_root)
        info.update(new_info)
        stress_meta["max_correlation_change"] = float(np.max(np.abs(crisis - original)))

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
    if report:
        totals["market_income_return"] = np.zeros(p)
    guard_index = np.ones(p)
    guard_peak = np.ones(p)
    guard_saved = np.zeros(p)
    guard_events = []
    risk_indices = [
        i
        for i, c in enumerate(plan.cells)
        if c.exposures
        and not c.deterministic
        and c.asset_class not in PROPERTY | {"cash"}
    ]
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

    def free_balances(month):
        inflation = (1 + plan.inflation_bps / 10000) ** (month / 12)
        free = np.zeros_like(balances)
        protected = np.zeros(p)
        for i, c in enumerate(plan.cells):
            if not eligible(i, month):
                continue
            protected += np.minimum(balances[:, i], c.reserve_krw * inflation)
            free[:, i] = np.maximum(0, balances[:, i] - c.reserve_krw * inflation)
        remaining = np.maximum(0, (plan.buffer_target_krw or 0) * inflation - protected)
        # Fixed reverse priority reserves the target exactly once across all cash cells.
        for i in reversed(ordered(month)):
            c = plan.cells[i]
            if (
                c.asset_class != "cash"
                or c.wrapper != "general"
                or c.liquidity_lock != "L0"
            ):
                continue
            reserved = np.minimum(free[:, i], remaining)
            free[:, i] -= reserved
            remaining -= reserved
        return free

    def sell(
        i,
        needed,
        month,
        track=True,
        gross_amount=None,
        withdrawal=True,
        available_override=None,
    ):
        if gross_amount is None and not np.any(np.asarray(needed) > 0.0000001):
            return np.zeros(p)
        c = plan.cells[i]
        reserve = c.reserve_krw * (1 + plan.inflation_bps / 10000) ** (month / 12)
        available = np.maximum(0, balances[:, i] - reserve)
        if available_override is not None:
            available = np.minimum(available, available_override)
        if gross_amount is None and withdrawal:
            remaining = remaining_payout(i, month)
            if remaining is not None:
                available = np.minimum(available, remaining)
        if taxbook and gross_amount is None and (withdrawal or c.account_id not in payout_caps):
            available = taxbook.withdrawal_cap(i, available, month)
        fee = (
            (plan.early_deposit_cost_bps or 0) / 10000
            if c.deterministic and i not in matured
            else c.sale_cost_bps / 10000
        )
        gross = (
            np.minimum(available, gross_amount)
            if gross_amount is not None
            else np.minimum(available, needed / (1 - fee))
            if fee < 1
            else np.zeros(p)
        )
        ratio = np.divide(
            gross, balances[:, i], out=np.zeros(p), where=balances[:, i] > 0
        )
        realized = gross - basis[:, i] * ratio
        basis[:, i] *= 1 - ratio
        balances[:, i] -= gross
        totals["fees"] += gross * fee
        totals["realized_gains"] += realized
        if withdrawal:
            record_payout(i, gross, month)
        if taxbook:
            taxbook.sale(i, gross, realized, gross * fee, month, withdrawal)
        net = gross * (1 - fee)
        if funding:
            funding.take(i, gross, net, track)
        if track:
            sources[group(i)] += net
        return net

    def transfer(i, j, month, origin="cash"):
        reserve = plan.cells[i].reserve_krw * (1 + plan.inflation_bps / 10000) ** (
            month / 12
        )
        amount = np.maximum(0, balances[:, i] - reserve)
        ratio = np.divide(
            amount, balances[:, i], out=np.zeros(p), where=balances[:, i] > 0
        )
        moved_basis = basis[:, i] * ratio
        withdrawal = plan.cells[i].wrapper != plan.cells[j].wrapper
        if withdrawal:
            record_payout(i, amount, month)
        if taxbook:
            taxbook.sale(
                i,
                amount,
                amount - moved_basis,
                np.zeros(p),
                month,
                withdrawal,
            )
        if funding:
            funding.take(i, amount)
            funding.add(j, amount, origin)
        balances[:, j] += amount
        balances[:, i] -= amount
        basis[:, j] += moved_basis
        basis[:, i] -= moved_basis

    def withdraw(amount, month, track=True):
        remaining = np.maximum(0, np.broadcast_to(amount, (p,))).astype(float).copy()
        candidates = [i for i in ordered(month) if eligible(i, month)]
        free = free_balances(month)
        if plan.strategy == "legacy_proportional":
            avail = free[:, candidates]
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
                    available_override=avail[:, j],
                )
        else:
            for i in candidates:
                remaining -= sell(
                    i, remaining, month, track, available_override=free[:, i]
                )
        return np.maximum(0, remaining)

    def observe(month, flow):
        def point(mask):
            return balances[:, mask].sum(axis=1)

        usable = free_balances(month).sum(axis=1)
        homes = (
            point([i for i, c in enumerate(plan.cells) if c.primary_home])
            - totals["housing_borrowing"]
        )
        total = (
            balances.sum(axis=1)
            - outstanding_debt
            - totals["housing_borrowing"]
            - (taxbook.cumulative_unpaid if taxbook else 0)
        )
        inflation = (1 + plan.inflation_bps / 10000) ** (month / 12)
        if report:
            report.observe(month, total, usable)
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
    if report:
        report.zero |= free_balances(0).sum(axis=1) <= 0.5
    for month in range(1, plan.months + 1):
        if monotonic() > deadline:
            raise ForecastInterrupted("deadline")
        if month % 3 == 1 and not active():
            raise ForecastInterrupted("cancelled")
        if taxbook:
            taxbook.opening(month, balances)
        before = balances.copy()
        if k:
            if report and plan.stress.mode == "student_t":
                raw = rng.standard_t(plan.stress.degrees_of_freedom, (p, k)) * np.sqrt(
                    (plan.stress.degrees_of_freedom - 2)
                    / plan.stress.degrees_of_freedom
                )
                stress_meta["clipped_innovations"] += int(
                    (np.abs(raw) > plan.stress.clip_sigma).sum()
                )
                shocks = (
                    np.clip(raw, -plan.stress.clip_sigma, plan.stress.clip_sigma)
                    @ root.T
                )
                stress_meta["note"] = (
                    "분산 정규화·명시 절단 Student-t 로그충격. 정규 로그정규 산술 기대 보정과 같은 평균을 보장하지 않는 별도 스트레스."
                )
            else:
                shocks = rng.standard_normal((p, k)) @ root.T
            market_returns = np.expm1(drift + sig * shocks)
            returns = market_returns @ exposures.T
            balances *= 1 + returns
        if funding:
            funding.scale(balances)
        totals["market_return"] += (balances - before).sum(axis=1)
        guard_trigger = np.zeros(p, dtype=bool)
        if report and plan.guardrail.enabled and risk_indices:
            prior = before[:, risk_indices].sum(axis=1)
            current = balances[:, risk_indices].sum(axis=1)
            real_factor = np.divide(current, prior, out=np.ones(p), where=prior > 0) / (
                1 + plan.inflation_bps / 10000
            ) ** (1 / 12)
            guard_index *= np.where(prior > 0, real_factor, 1)
            guard_peak = np.maximum(guard_peak, guard_index)
            guard_trigger = (prior > 0) & (
                1 - guard_index / guard_peak >= plan.guardrail.drawdown_bps / 10000
            )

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
                if funding:
                    funding.take(i, income)
                    funding.add(
                        cash,
                        income,
                        "rental" if c.asset_class in PROPERTY else "investment_income",
                    )
                balances[:, i] -= income
                balances[:, cash] += income
                basis[:, cash] += income
            if taxbook:
                withholding = taxbook.income(i, income, month)
                balances[:, cash] -= withholding
                if funding:
                    funding.take(cash, withholding)
            totals["income_return"] += income
            if report:
                totals["market_income_return"] += income
            if c.asset_class in PROPERTY:
                sources["rental"] += income
            fee = (
                balances[:, i]
                * (0 if plan.returns_include_fees else (c.annual_fee_bps or 0))
                / 120000
            )
            balances[:, i] -= fee
            if funding:
                funding.take(i, fee)
            totals["fees"] += fee
        flow = flows.get(month)
        if flow:
            outstanding_debt = flow.debt_balance_krw
            if taxbook:
                taxbook.external(flow, month)
            balances[:, cash] += flow.income_krw + flow.housing_borrowing_krw
            basis[:, cash] += flow.income_krw + flow.housing_borrowing_krw
            totals["income"] += flow.income_krw
            totals["housing_borrowing"] += flow.housing_borrowing_krw
            if funding:
                funding.add(cash, flow.income_krw, "P2_income")
                funding.add(cash, flow.housing_borrowing_krw, "housing_borrowing")
            amounts = flow.contract_contributions
            vectors = (
                taxbook.cap(amounts, month, True)
                if taxbook
                else {
                    ident: np.full(p, value, dtype=float)
                    for ident, value in amounts.items()
                }
            )
            total = sum(vectors.values(), np.zeros(p))
            if plan.contribution_funding == "external":
                excess = np.maximum(0, sum(amounts.values()) - total)
                balances[:, cash] += excess
                basis[:, cash] += excess
                totals["contributions"] += excess
                if funding:
                    funding.add(cash, excess, "cash")
            if np.any(total):
                missing = (
                    withdraw(total, month, False)
                    if plan.contribution_funding == "cash"
                    else np.zeros(p)
                )
                paid = np.maximum(0, total - missing)
                fraction = np.divide(paid, total, out=np.zeros(p), where=total > 0)
                for ident, value in vectors.items():
                    i = ids[ident]
                    amount = value * fraction
                    balances[:, i] += amount
                    basis[:, i] += amount
                    if funding:
                        funding.add(i, amount, "cash")
                    if taxbook:
                        taxbook.contribute(i, amount, month)
                totals["contributions"] += paid
                totals["shortfall"] += missing
                if report:
                    report.record(missing, month, "contribution_funding")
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
                    transfer(
                        i,
                        j,
                        month,
                        "deposit_return"
                        if plan.cells[i].deterministic
                        else funding.group(i)
                        if funding
                        else "cash",
                    )
                matured.add(i)
            elif event.kind == "interest":
                target = cash if plan.cells[i].wrapper == "general" else i
                balances[:, target] += event.interest_krw
                basis[:, target] += event.interest_krw
                if funding:
                    funding.add(target, event.interest_krw, "investment_income")
                if taxbook:
                    withheld = taxbook.income(i, np.full(p, event.interest_krw), month)
                    balances[:, target] -= withheld
                    if funding:
                        funding.take(target, withheld)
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
                if funding:
                    funding.add(i, interest, "deposit_maturity")
                if taxbook:
                    withheld = taxbook.income(i, interest, month)
                    balances[:, i] -= withheld
                    if funding:
                        funding.take(i, withheld)
                totals["income_return"] += interest
                matured.add(i)
                if event.target_cell_id:
                    j = ids[event.target_cell_id]
                    transfer(i, j, month, "deposit_maturity")
            elif event.kind in ("sale", "downsizing", "reinvest"):
                amount = (
                    balances[:, i] * event.fraction_bps / 10000
                    if event.amount_krw is None
                    else np.minimum(balances[:, i], event.amount_krw)
                )
                # Explicit property event bypasses automatic waterfall prohibition only here.
                net = sell(
                    i,
                    np.zeros(p),
                    month,
                    False,
                    gross_amount=amount,
                    withdrawal=not event.target_cell_id
                    or plan.cells[i].wrapper
                    != plan.cells[ids[event.target_cell_id]].wrapper,
                )
                j = ids[event.target_cell_id] if event.target_cell_id else cash
                balances[:, j] += net
                basis[:, j] += net
                if funding:
                    funding.add(
                        j,
                        net,
                        "property_sales"
                        if plan.cells[i].asset_class in PROPERTY
                        else funding.group(i),
                    )
                sources[
                    "property_sales"
                    if plan.cells[i].asset_class in PROPERTY
                    else "general_sales"
                ] += net
        flow = flows.get(month)
        if flow:
            amounts = flow.contributions
            vectors = (
                taxbook.cap(amounts, month)
                if taxbook
                else {
                    ident: np.full(p, value, dtype=float)
                    for ident, value in amounts.items()
                }
            )
            total = sum(vectors.values(), np.zeros(p))
            if plan.contribution_funding == "external":
                excess = np.maximum(0, sum(amounts.values()) - total)
                balances[:, cash] += excess
                basis[:, cash] += excess
                totals["contributions"] += excess
                if funding:
                    funding.add(cash, excess, "cash")
            if np.any(total):
                missing = (
                    withdraw(total, month, False)
                    if plan.contribution_funding == "cash"
                    else np.zeros(p)
                )
                paid = np.maximum(0, total - missing)
                fraction = np.divide(paid, total, out=np.zeros(p), where=total > 0)
                for ident, value in vectors.items():
                    i = ids[ident]
                    amount = value * fraction
                    balances[:, i] += amount
                    basis[:, i] += amount
                    if funding:
                        funding.add(i, amount, "cash")
                    if taxbook:
                        taxbook.contribute(i, amount, month)
                totals["contributions"] += paid
                totals["shortfall"] += missing
                if report:
                    report.record(missing, month, "contribution_funding")
                newly = (missing > 0.5) & ~fail
                first_fail[newly] = month
                fail |= missing > 0.5
            discretionary = np.full(p, flow.discretionary_krw, dtype=float)
            if report and plan.guardrail.enabled:
                saved = (
                    discretionary
                    * guard_trigger
                    * plan.guardrail.discretionary_reduction_bps
                    / 10000
                )
                discretionary -= saved
                guard_saved += saved
                if np.any(saved > 0.5):
                    guard_events.append(
                        {
                            "month": month,
                            "paths": int((saved > 0.5).sum()),
                            "saved_krw": quantiles(saved),
                        }
                    )
            spending = flow.essential_krw + discretionary
            missing = withdraw(spending, month)
            if report:
                report.record(missing, month, "spending", flow, spending)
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
            for wrapper, account in sorted(
                {(c.wrapper, c.account_id) for c in plan.cells}
            ):
                indices = [
                    i
                    for i, c in enumerate(plan.cells)
                    if c.wrapper == wrapper
                    and c.account_id == account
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
                free = free_balances(month)
                total = free[:, indices].sum(axis=1)
                current = np.divide(
                    free[:, indices],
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
                pool_basis = np.zeros(p)
                for j, i in enumerate(indices):
                    before_sale = balances[:, i].copy()
                    basis_before = basis[:, i].copy()
                    pool += sell(
                        i,
                        np.where(trigger, np.maximum(0, free[:, i] - targets[:, j]), 0),
                        month,
                        False,
                        withdrawal=wrapper == "general",
                        available_override=free[:, i],
                    )
                    free[:, i] -= before_sale - balances[:, i]
                    pool_basis += basis_before - basis[:, i]
                deficits = np.maximum(0, targets - free[:, indices])
                sums = deficits.sum(axis=1)
                for j, i in enumerate(indices):
                    purchase = np.divide(
                        pool * deficits[:, j], sums, out=np.zeros(p), where=sums > 0
                    )
                    balances[:, i] += purchase
                    if funding:
                        funding.add(i, purchase, "cash")
                    basis[:, i] += (
                        np.divide(
                            pool_basis * purchase, pool, out=np.zeros(p), where=pool > 0
                        )
                        if wrapper == "isa"
                        else purchase
                    )
                rebalancings.append(
                    {
                        "month": month,
                        "wrapper": wrapper,
                        "account_id": account,
                        "paths": int(trigger.sum()),
                    }
                )
        if taxbook and (
            (plan.as_of.month - 1 + month) % 12 == 0 or month == plan.months
        ):
            unpaid = taxbook.finish(
                taxbook.year(month), balances, withdraw, month, quantiles
            )
            newly = (unpaid > 0.5) & ~fail
            first_fail[newly] = month
            fail |= unpaid > 0.5
            totals["shortfall"] += unpaid
            if report:
                report.record(unpaid, month, "tax_and_health")
            if funding:
                funding.refund(balances)
        if (
            not np.all(np.isfinite(balances))
            or np.max(balances) > 9_007_199_254_740_991
        ):
            raise ValueError("잔액 계산 범위를 넘습니다.")
        if report:
            report.zero |= free_balances(month).sum(axis=1) <= 0.5
        if month % 12 == 0 or month == plan.months:
            observe(month, flow)
    total = (
        balances.sum(axis=1)
        - outstanding_debt
        - totals["housing_borrowing"]
        - (taxbook.cumulative_unpaid if taxbook else 0)
    )
    legacy_met = (
        np.ones(p, dtype=bool)
        if plan.legacy_target_krw is None
        else total >= plan.legacy_target_krw
    )
    if plan.legacy_target_bps is not None:
        legacy_met &= total * (1 - plan.legacy_target_bps / 10000) >= 0
    result = {
        "version": plan.engine_version,
        "schema_version": 2,
        "seed": plan.seed,
        "paths": p,
        "currency": "KRW",
        "basis": "nominal_and_real",
        "pretax": not taxbook or bool(taxbook.missing),
        "tax_status": "needs_rule" if not taxbook or taxbook.missing else "estimated",
        "annual_settlement": taxbook.rows if taxbook else [],
        "cumulative_tax_krw": quantiles(taxbook.cumulative_tax) if taxbook else None,
        "cumulative_health_krw": quantiles(taxbook.cumulative_health)
        if taxbook
        else None,
        "cumulative_credit_krw": quantiles(taxbook.cumulative_credit)
        if taxbook
        else None,
        "unpaid_tax_health_krw": quantiles(taxbook.cumulative_unpaid)
        if taxbook
        else None,
        "liquidation_after_tax_krw": None,
        "buffer_target_real_krw": plan.buffer_target_krw,
        "buffer_target_status": "missing_P1_reserved_buckets_only"
        if plan.buffer_target_krw is None
        else "explicit_P3_or_user_target",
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
        "rebalance_denominator": "unlocked_listed_financial_within_account_wrapper_excluding_buffer",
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
            "규칙·원가·건보 입력이 미확인이면 세후 결과를 확정하지 않습니다. 주택연금 보증료·대출이자 및 미실현 청산세액은 별도 확인 필요.",
            "인출 순서는 사용자 계산 가정이며 추천이 아닙니다.",
        ],
    }

    if report:
        if payout_caps:
            result["pension_payout_target_policy"] = "account_calendar_year_gross_v1"
            result["limitations"].append(
                "연금 연간 수령 목표는 규칙 기반 자동 인출의 계좌별·달력연도별 세전 상한이며 법정 한도가 아닙니다. "
                "기준일 이전 수령액은 포함하지 않습니다. 직접 인출 사건/사용자 순서/비례 방식은 별도 가정입니다. 연금의 지출 가능 자산 잔액에는 연간 인출 한도가 차감되지 않습니다."
            )
        result["diagnostics"] = report.result(
            totals, fail, total, guard_saved, guard_events, stress_meta
        )
        result["diagnostics"]["funding_sources"] = funding.result()
        result["diagnostics"]["funding_source_note"] = (
            "실제 지출 인출 기준으로 현금 유입의 직전 출처를 추적합니다. 임대/매각 유입을 일반 현금 인출과 중복 합산하지 않습니다. 중간 재투자/배분 후 원천은 새 인출 자산으로 분류합니다."
        )
        if plan.legacy_target_bps is not None:
            result["goal_reached_paths"] = None
            result["legacy_goal_status"] = (
                "terminal_asset_share_constraint_only_amount_basis_required"
            )
    if taxbook:
        liquidation = taxbook.liquidation(
            balances, basis, total, plan.months, quantiles
        )
        result["deferred_liquidation"] = liquidation
        result["liquidation_after_tax_krw"] = liquidation["net_krw"]
        pretax_plan = plan.model_copy(deep=True)
        pretax_plan.tax.enabled = False
        baseline = run_cells(pretax_plan, active)
        result["pretax_distribution"] = baseline["distribution"]
        result["known_tax_and_health_effect_krw"] = (
            baseline["distribution"][-1]["net_worth_nominal"]["p50"]
            - result["distribution"][-1]["net_worth_nominal"]["p50"]
        )
        result["contribution_limit_excess"] = [
            {
                "year": year,
                "account_id": account,
                "excess_krw": quantiles(values),
                "handling": "keep_in_funding_cash",
            }
            for (year, account), values in sorted(taxbook.contribution_excess.items())
        ]
        result["tax_rule_versions"] = [
            {
                "id": r.id,
                "version": r.version,
                "year": r.year,
                "official_source": str(r.official_source),
                "verified_at": r.verified_at.isoformat(),
            }
            for r in taxbook.rules
        ]
        result["tax_scope_note"] = (
            "세후는 입력 재원·확인된 규칙 범위의 추정이며, needs_rule이면 차이는 알려진 세금/건보/납입 한도 효과만 표시합니다. 미실현 청산세액은 미확정."
        )
        if monotonic() > deadline:
            raise ForecastInterrupted("deadline")
    return result
