# WealthLens upstream: @top050111-ship-it · WL-ORIGIN-TOP050111-20261222-7F3B9C · AGPL-3.0
"""Owner snapshots -> immutable monthly cell forecast. No invented missing flows."""

from copy import deepcopy
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import Field
from .ledger_storage import SPENDING, open_plan_row
from .hosted_auth import Config, Owner, Input
from .spending_plan import (
    SpendingPlan,
    source_rows,
    parse_sources,
    evaluate_spending,
    project_debts,
)
from .income_plan import evaluate_plan, BALANCE_KINDS, POLICY
from .ledger_analysis import liquidity
from .tax_rules import read_rules, RetirementRule
from .simulation_model import CellForecast, TaxSettings, MAX_CELL_WORK_V4, SIMULATION_ENGINE, work_budget

router = APIRouter(prefix="/api/v1/simulation")


def month_index(start, day):
    return (day.year - start.year) * 12 + day.month - start.month + 1


def spread(amount, count):
    quotient, remainder = divmod(amount, count)
    return [quotient + (i < remainder) for i in range(count)]


def weighted_spread(amount, weights):
    """Split integer won exactly, giving remainders to the highest fractional shares."""
    total_weight = sum(weights)
    if total_weight == 0:
        # Preserve the existing last-cell fallback when every target weight is zero.
        return [0] * (len(weights) - 1) + [amount]
    shares, remainders = map(
        list,
        zip(
            *(divmod(amount * weight, total_weight) for weight in weights), strict=True
        ),
    )
    left = amount - sum(shares)
    for index in sorted(range(len(weights)), key=lambda i: -remainders[i])[:left]:
        shares[index] += 1
    return shares


class CompileRequest(Input):
    ledger_revision: UUID
    income_revision: UUID
    spending_revision: UUID
    end_age: Literal[90, 95, 100] | None = None
    paths: Annotated[int, Field(strict=True, ge=1000, le=10000)] = 2000
    seed: Annotated[int, Field(strict=True, ge=0, le=4294967295)] = 714091
    strategy: Literal["rules", "legacy_proportional"] = "rules"
    rebalance: Literal["none", "contribution_only", "annual_band", "annual_full"] = (
        "contribution_only"
    )
    tax: TaxSettings = Field(default_factory=TaxSettings)
    # Monthly contributions are external savings ONLY if explicitly selected in advanced v2.
    account_contributions: dict[
        str, Annotated[int, Field(strict=True, ge=0, le=100_000_000_000)]
    ] = Field(default_factory=dict, max_length=24)
    asset_contributions: dict[
        str, Annotated[int, Field(strict=True, ge=0, le=100_000_000_000)]
    ] = Field(default_factory=dict, max_length=24)
    account_priority: list[str] = Field(default_factory=list, max_length=24)


def snapshots(owner, cfg):
    with cfg.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        source = parse_sources(source_rows(db, cfg, owner))
        spending = db.execute(
            "SELECT revision,document FROM wealthlens.spending_plans WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    spending = open_plan_row(cfg, owner, spending, SPENDING)
    if source[1] is None or spending is None:
        raise HTTPException(409, "P1 v2 장부와 P2 가구, P3 지출을 먼저 저장하세요.")
    try:
        p = SpendingPlan.model_validate(spending["document"])
    except ValueError:
        raise HTTPException(409, "P3 지출 원본을 복구하세요.") from None
    if p.income_revision != source[2] or p.workspace_revision != source[3]:
        raise HTTPException(409, "P3 탭에서 최신 P1/P2 리비전을 연결하고 저장하세요.")
    return source, p, spending["revision"]


@router.get("/options")
def options(owner: Owner, cfg: Config):
    source, p, revision = snapshots(owner, cfg)
    return {
        "ledger_revision": source[3],
        "income_revision": source[2],
        "spending_revision": revision,
        "as_of": source[0].as_of,
        "assumption_version": p.assumption_set.version,
        "accounts": [
            {"id": str(a.id), "name": a.name, "wrapper": a.wrapper_type}
            for a in source[1].accounts
        ],
        "asset_classes": sorted(
            {a.asset_class for a in source[1].assets if a.asset_class}
        ),
        "end_ages": [90, 95, 100],
        "limits": {"markets": 12, "cells": 24, "work": MAX_CELL_WORK_V4},
        "pretax": True,
        "tax_status": "needs_rule",
    }


@router.post("/compile")
def compile_saved(data: CompileRequest, owner: Owner, cfg: Config):
    source, p, revision = snapshots(owner, cfg)
    if (data.ledger_revision, data.income_revision, data.spending_revision) != (
        source[3],
        source[2],
        revision,
    ):
        raise HTTPException(409, "원본 입력 변경됨. 리비전을 다시 읽으세요.")
    plan = compile_plan(data, source[1], source[0], p)
    with cfg.connect() as db:
        transaction = db.execute(
            "SELECT result FROM wealthlens.transaction_books WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    applied = transaction["result"].get("last_applied") if transaction else None
    if (
        applied
        and applied.get("workspace_revision") == str(source[3])
        and applied.get("cost_basis_to_p4")
    ):
        plan.provenance.source_snapshot["transaction_cost_source"] = applied
        plan.provenance.notes.append(
            "거래 원가 반영 버전 "
            + applied["transaction_revision"]
            + " · 과거 소득 자동 가산 없음"
        )
    return {"plan": plan}


def compile_plan(request, book, household, spending, rules=None, *, engine_version=SIMULATION_ENGINE):
    rules = read_rules() if rules is None else rules
    if book.as_of != household.as_of:
        raise HTTPException(422, "P1 장부와 P2 가구 기준일을 맞춰 주세요.")
    h = household.model_copy(deep=True)
    if request.end_age:
        h.self_person.end_age = request.end_age
        if h.spouse:
            h.spouse.end_age = request.end_age
    # One effective inflation for both source models.
    h.inflation_bps = (
        spending.inflation_override_bps
        if spending.inflation_override_bps is not None
        else spending.assumption_set.inflation_bps
    )
    income = evaluate_plan(h, book, rules=rules, include_monthly=True)
    expense = evaluate_spending(spending, h, book)["scenarios"][0]
    end_year = expense["end_year"]
    months = (end_year - book.as_of.year) * 12 + 13 - book.as_of.month
    if not 1 <= months <= 720:
        raise HTTPException(
            422, "연결 전망은 최대60년입니다. 종료 나이/기준일을 조정하세요."
        )
    accounts = {a.id: a for a in book.accounts}
    buckets = {b.id: b for b in book.buckets}
    contracts = {d.asset_id: d for d in book.deposits}
    assumption = spending.assumption_set
    slv = {s.key: s for s in assumption.sleeves}
    markets = {}
    cells = []
    events = []
    excluded = []
    missing = []
    notes = []
    cash_id = "system-cash"
    cells.append(
        dict(
            id=cash_id,
            asset_class="cash",
            wrapper="general",
            account_id="system",
            liquidity_lock="L0",
            initial_krw=0,
            cost_basis_krw=0,
            income_yield_bps=0,
            annual_fee_bps=0,
            unlock_month=0,
        )
    )
    property_costs = 0
    asset_cell = {}
    groups = {}

    def market_for(cls, subclass):
        key = cls + "_" + subclass if subclass and cls + "_" + subclass in slv else cls
        s = slv.get(key)
        if s is None or s.annual_return_bps is None or s.annual_volatility_bps is None:
            return None
        markets[key] = dict(
            key=key,
            annual_return_bps=s.annual_return_bps,
            annual_volatility_bps=s.annual_volatility_bps,
        )
        return key

    for asset in book.assets:
        value = asset.value_krw()
        account = accounts[asset.account_id]
        contract = contracts.get(asset.id)
        if (
            value is None
            or asset.asset_class == "unclassified"
            or asset.classification_confidence != "confirmed"
        ):
            excluded.append(
                {
                    "asset_id": str(asset.id),
                    "value_krw": value,
                    "reason": "valuation_or_classification_missing",
                }
            )
            continue
        if contract and engine_version >= 6:
            # Principal is recorded through the asset's own valuation date, not
            # the later ledger date. Do not silently skip elapsed payments or
            # assume that they were actually made/that maturity paid out.
            elapsed_payment = contract.monthly_contribution_krw and any(
                asset.valuation_date < day <= book.as_of
                for day in contract.payment_dates()
            )
            elapsed_maturity = asset.valuation_date < contract.matures <= book.as_of
            separate_opening = contract.monthly_contribution_krw and not contract.opening_contribution_included
            if elapsed_payment or elapsed_maturity or separate_opening:
                raise HTTPException(
                    422,
                    "예적금 평가일 이후 납입·만기가 지났거나 초회 납입이 평가액에 미반영되었습니다. "
                    "실제 납입·수령 내역과 평가액을 확인해 장부를 갱신하세요. "
                    f"(자산 ID: {asset.id})",
                )
        level, _ = liquidity(
            asset, account, buckets.get(asset.bucket_id), contract, book.as_of
        )
        unlock = 0
        if account.wrapper_type in ("pension", "irp", "dc"):
            unlock = (
                max(0, month_index(book.as_of, account.pension_start_date))
                if account.pension_start_date
                else None
            )
        elif account.wrapper_type not in ("general",):
            unlock = (
                max(0, month_index(book.as_of, account.maturity))
                if account.maturity
                else None
            )
        elif level in ("L2", "L3", "LX") and not contract:
            unlock = None
        exposures = {}
        if contract is None:
            allocations = asset.lookthrough_allocations or []
            for part in allocations:
                key = market_for(part.asset_class, part.subclass)
                if key is None:
                    break
                exposures[key] = exposures.get(key, 0) + part.weight_bps
            if not allocations:
                key = market_for(asset.asset_class, asset.subclass)
                if key:
                    exposures[key] = 10000
            if (allocations and sum(exposures.values()) != 10000) or not exposures:
                excluded.append(
                    {
                        "asset_id": str(asset.id),
                        "value_krw": value,
                        "reason": "return_assumption_missing",
                    }
                )
                continue
        group = (
            str(account.id),
            asset.asset_class,
            asset.subclass,
            tuple(sorted(exposures.items())),
            level,
            unlock,
            str(asset.id)
            if contract or asset.id == spending.housing.deposit_asset_id
            else "",
        )
        if group not in groups:
            ident = "cell-" + str(len(cells))
            groups[group] = len(cells)
            cells.append(
                dict(
                    id=ident,
                    asset_class=asset.asset_class,
                    wrapper=account.wrapper_type,
                    account_id=str(account.id),
                    liquidity_lock=level,
                    initial_krw=0,
                    cost_basis_krw=0,
                    income_yield_bps=0,
                    annual_fee_bps=0,
                    sale_cost_bps=0,
                    exposures=exposures,
                    unlock_month=unlock,
                    target_weight_bps=0,
                    reserve_krw=0,
                    source_ids=[],
                    deterministic=bool(contract),
                    primary_home=asset.asset_class == "real_estate_primary",
                    contribution_basis=account.contribution_basis.model_dump(),
                )
            )
        c = cells[groups[group]]
        asset_cell[asset.id] = c["id"]
        old = c["initial_krw"]
        c["initial_krw"] += value
        c["source_ids"].append(str(asset.id))
        if c["cost_basis_krw"] is not None and asset.cost_basis_krw is not None:
            c["cost_basis_krw"] += asset.cost_basis_krw
        else:
            c["cost_basis_krw"] = None
        for field, amount in [
            ("income_yield_bps", asset.income_yield_bps),
            ("annual_fee_bps", asset.annual_fee_bps),
            ("sale_cost_bps", asset.sale_cost_bps),
        ]:
            if amount is None:
                if field != "sale_cost_bps":
                    c[field] = None
            elif c.get(field) is not None:
                c[field] = (
                    round((c[field] * old + amount * value) / (old + value))
                    if old + value
                    else 0
                )
        if asset.bucket_id in buckets and buckets[asset.bucket_id].purpose in (
            "emergency",
            "short_term",
        ):
            c["reserve_krw"] += value
        if contract:
            when = month_index(book.as_of, contract.matures)
            if when <= 0:
                c["liquidity_lock"] = "L0"
                c["deterministic"] = False
            elif when <= months:
                gross = contract.proceeds(value, asset.valuation_date)
                if contract.interest_payment not in ("maturity",):
                    missing.append(
                        "예적금 이자 지급 관례를 만기 지급으로 확인해야 합니다: "
                        + str(asset.id)
                    )
                    continue
                expected = gross["gross_krw"] - gross["interest_krw"]
                events.append(
                    dict(
                        month=when,
                        cell_id=c["id"],
                        kind="maturity",
                        amount_krw=expected,
                        interest_krw=gross["interest_krw"],
                        target_cell_id=cash_id
                        if account.wrapper_type == "general" and c["reserve_krw"] == 0
                        else None,
                    )
                )
        if (
            asset.asset_class == "real_estate_investment"
            and asset.details.monthly_rent_krw is not None
        ):
            if (
                asset.details.vacancy_bps is None
                or asset.details.monthly_management_krw is None
            ):
                missing.append("임대 공실/운영비 미입력: " + str(asset.id))
            else:
                net = (
                    round(
                        asset.details.monthly_rent_krw
                        * (1 - asset.details.vacancy_bps / 10000)
                    )
                    - asset.details.monthly_management_krw
                )
                c["monthly_income_krw"] = c.get("monthly_income_krw", 0) + max(0, net)
                property_costs += max(0, -net)
    housing = spending.housing
    if housing.enabled and housing.deposit_asset_id in asset_cell:
        ident = asset_cell[housing.deposit_asset_id]
        c = next(c for c in cells if c["id"] == ident)
        when = (
            (housing.deposit_return_year - book.as_of.year) * 12 + 13 - book.as_of.month
            if housing.deposit_return_year is not None
            else None
        )
        c.update(
            deterministic=True, exposures={}, liquidity_lock="L2", unlock_month=when
        )
        if when is not None and 1 <= when <= months:
            events.append(
                dict(month=when, cell_id=ident, kind="unlock", target_cell_id=cash_id)
            )
    # Remove unused assumptions introduced while rejecting mixed look-through assets.
    used = {key for c in cells for key in c.get("exposures", {})}
    markets = {key: value for key, value in markets.items() if key in used}
    units, maximum = work_budget(
        request.paths, months, len(cells), len(markets), tax=request.tax.enabled
    )
    if len(cells) > 24 or len(markets) > 12 or units > maximum:
        raise HTTPException(
            422, "셀/시장/계산량 상한을 넘습니다. 경로 수·기간·세부 분류를 줄이세요."
        )
    for c in cells:
        if c["account_id"] == "system":
            continue
        account = accounts[UUID(c["account_id"])]
        c["isa_variant"] = account.isa_variant or "standard"
        linked = next(
            (
                s
                for s in household.streams
                if s.enabled and str(s.linked_account_id) == c["account_id"]
            ),
            None,
        )
        if linked:
            person = (
                household.self_person if linked.person == "self" else household.spouse
            )
            c["owner_birth_year"] = person.birth_year
            c["person"] = linked.person
            c["receipt_start_year"] = (
                person.birth_year + linked.start_age
                if linked.start_age is not None
                else None
            )
            c["annual_withdrawal_cap_krw"] = linked.annual_target_krw
            c["contribution_credit_bps"] = (
                linked.credited_basis_ratio_bps
                if linked.ratio_assumption_confirmed
                else None
            )
    keys = sorted(markets)
    correlation_keys = {key: slv[key].correlation_key for key in keys}
    corr = []
    for left in keys:
        row = []
        for right in keys:
            a, b = correlation_keys[left], correlation_keys[right]
            if a is None or b is None:
                raise HTTPException(422, "시장 상관 가정이 없습니다.")
            row.append(
                assumption.correlations_bps[assumption.correlation_keys.index(a)][
                    assumption.correlation_keys.index(b)
                ]
            )
        corr.append(row)
    # Targets use eligible financial asset weights, not home equity.
    for c in cells:
        c["target_weight_bps"] = 0
    for wrapper in {c["wrapper"] for c in cells}:
        members = [
            c
            for c in cells
            if c["wrapper"] == wrapper
            and not c.get("deterministic")
            and c["asset_class"]
            not in ("real_estate_primary", "real_estate_investment")
        ]
        total = sum(c["initial_krw"] for c in members)
        weights = spread(10000, len(members)) if members else []
        remaining = 10000
        for i, c in enumerate(members):
            weight = round(c["initial_krw"] / total * 10000) if total else weights[i]
            c["target_weight_bps"] = (
                remaining if i == len(members) - 1 else min(remaining, weight)
            )
            remaining -= c["target_weight_bps"]
    income_by = {r["year"]: r for r in income["timeline"]}
    expense_by = {r["year"]: r for r in expense["rows"]}
    # Include debts once, regardless of whether P3 or external P4 ownership was selected.
    debt_plan = spending.model_copy(deep=True)
    debt_plan.debts.enabled = True
    debt_plan.debts.excluded_ids = []
    debts = project_debts(debt_plan, h, book, end_year, include_monthly=True)
    if any(d["status"] == "needs_input" for d in debts["debts"]):
        missing.append("부채 상환 가정 미확인. P3에서 확인하세요.")
    monthly = []
    old_debt = project_debts(spending, h, book, end_year)
    for year in range(book.as_of.year, end_year + 1):
        count = 13 - book.as_of.month if year == book.as_of.year else 12
        inc = income_by[year]
        exp = expense_by[year]
        if inc["annual_cash_inflow_krw"] is None:
            missing.append("소득 미입력 연도 " + str(year))
        if exp["total_nominal_krw"] is None:
            missing.append("지출 미입력 연도 " + str(year))
        comp = deepcopy(exp["nominal_components_krw"])
        # Undo routed interest then replace P3 debt parts by the single complete schedule.
        routed = (
            spending.housing.loan_liability_id
            if spending.housing.enabled
            and spending.housing.jeonse_cost == "loan_interest"
            and spending.housing.mode == "jeonse"
            else None
        )
        old = old_debt["years"][year] if routed else None
        if (
            routed
            and comp.get("housing") is not None
            and old["by_id"].get(str(routed), {}).get("interest") is not None
        ):
            comp["housing"] -= old["by_id"][str(routed)]["interest"]
        for part in ("principal", "interest", "fees"):
            comp["debt_" + part] = debts["years"][year][part]
        # Exact lump events retain their specified month. All other yearly values are distributed with integer remainder.
        event_total = comp.pop("events", 0) or 0
        optional = comp.pop("living_discretionary", 0)
        if any(v is None for v in comp.values()) or optional is None:
            missing.append("비용 미확인 연도 " + str(year))
        core_parts = {key: spread(value or 0, count) for key, value in comp.items()}
        optional_parts = spread(optional or 0, count)
        for offset, calendar_month in enumerate(
            range(book.as_of.month if year == book.as_of.year else 1, 13)
        ):
            month = (
                (year - book.as_of.year) * 12 + calendar_month - book.as_of.month + 1
            )
            event_amount = sum(
                round(
                    e.amount_krw
                    * (1 + h.inflation_bps / 10000) ** (year - book.as_of.year)
                )
                if e.indexed
                else e.amount_krw
                for e in spending.events
                if e.enabled
                and e.year == year
                and e.month == calendar_month
                and e.amount_krw is not None
            )
            annual_event_matches = sum(
                1 for e in spending.events if e.enabled and e.year == year
            )
            if event_total and not annual_event_matches:
                missing.append("목돈 일정 원본 없음")
            contributions = {}
            contract_contributions = {}
            for contract in book.deposits:
                if contract.asset_id in asset_cell and any(
                    d.year == year and d.month == calendar_month and d > book.as_of
                    for d in contract.payment_dates()
                ):
                    contract_contributions[asset_cell[contract.asset_id]] = (
                        contract.monthly_contribution_krw
                    )
            for source in h.streams:
                if (
                    not source.enabled
                    or source.kind not in BALANCE_KINDS
                    or not source.annual_contribution_krw
                    or request.asset_contributions
                ):
                    continue
                person = h.self_person if source.person == "self" else h.spouse
                if source.start_age is None:
                    missing.append("P2 적립 종료 시점 미입력")
                    continue
                if (
                    year >= person.birth_year + source.start_age
                    or str(source.linked_account_id) in request.account_contributions
                ):
                    continue
                members = [
                    c
                    for c in cells
                    if c["account_id"] == str(source.linked_account_id)
                    and not c.get("deterministic")
                    and not c.get("primary_home")
                ]
                if not members:
                    missing.append("P2 납입 계좌에 전망 가능 셀이 없음")
                    continue
                amount = round(
                    source.annual_contribution_krw
                    * (1 + (source.annual_wage_growth_bps or 0) / 10000)
                    ** (year - book.as_of.year)
                    / 12
                )
                shares = weighted_spread(
                    amount, [c["target_weight_bps"] for c in members]
                )
                for c, paid in zip(members, shares, strict=True):
                    contributions[c["id"]] = contributions.get(c["id"], 0) + paid
            for ident, amount in request.account_contributions.items():
                members = [
                    c
                    for c in cells
                    if c["account_id"] == ident
                    and c["id"] not in contract_contributions
                    and not c.get("deterministic")
                    and not c.get("primary_home")
                ]
                if not members:
                    raise HTTPException(422, "납입 계좌의 배분 셀이 없습니다.")
                shares = weighted_spread(
                    amount, [c["target_weight_bps"] for c in members]
                )
                for c, paid in zip(members, shares, strict=True):
                    contributions[c["id"]] = paid
            if request.account_contributions and request.asset_contributions:
                raise HTTPException(
                    422, "계좌 우선 또는 자산군 우선 중 하나를 선택하세요."
                )
            for cls, amount in request.asset_contributions.items():
                members = [
                    c
                    for c in cells
                    if c["asset_class"] == cls
                    and not c.get("deterministic")
                    and not c.get("primary_home")
                ]
                members.sort(
                    key=lambda c: (
                        request.account_priority.index(c["account_id"])
                        if c["account_id"] in request.account_priority
                        else 999
                    )
                )
                if not members:
                    raise HTTPException(422, "적립할 자산군 셀이 없습니다.")
                contributions[members[0]["id"]] = amount
            income_owner_components = {}
            income_components = {kind: 0 for kind in inc["composition_krw"]}
            for stream in income["streams"]:
                entry = next(row for row in stream["schedule"] if row["year"] == year)
                value = entry["monthly_krw"][calendar_month - 1]
                if value is None:
                    missing.append("월 소득 미입력: " + str(year))
                else:
                    income_components[stream["kind"]] += value
                    source = next(
                        s for s in h.streams if str(s.id) == str(stream["id"])
                    )
                    key = source.person + ":" + source.kind
                    income_owner_components[key] = (
                        income_owner_components.get(key, 0) + value
                    )
            debt_cost = debts["monthly_costs"].get(
                year * 12 + calendar_month - 1,
                {key: 0 for key in ("principal", "interest", "fees")},
            )
            month_components = {key: value[offset] for key, value in core_parts.items()}
            for part in ("principal", "interest", "fees"):
                month_components["debt_" + part] = debt_cost[part] or 0
            if property_costs:
                month_components["property_operations"] = round(
                    property_costs
                    * (1 + h.inflation_bps / 10000) ** (year - book.as_of.year)
                )
            monthly.append(
                dict(
                    month=month,
                    essential_krw=sum(month_components.values()) + event_amount,
                    discretionary_krw=optional_parts[offset],
                    income_krw=sum(income_components.values())
                    - income_components["housing"],
                    housing_borrowing_krw=income_components["housing"],
                    income_components=income_components,
                    income_owner_components=income_owner_components,
                    spending_components={**month_components, "events": event_amount},
                    contributions=contributions,
                    contract_contributions=contract_contributions,
                    debt_balance_krw=debts["monthly_balances"].get(
                        year * 12 + calendar_month - 1, 0
                    ),
                )
            )
    home = spending.housing
    if home.enabled and home.mode == "own" and home.downsizing_year is not None:
        if home.downsizing_gross_delta_krw is None:
            missing.append("다운사이징 차액 미입력")
        elif home.downsizing_gross_delta_krw < 0:
            missing.append("추가 주택 구입 차액은 명시 매수 사건 필요")
        elif home.home_asset_id in asset_cell:
            when = (home.downsizing_year - book.as_of.year) * 12 + 2 - book.as_of.month
            if 1 <= when <= months:
                events.append(
                    dict(
                        month=when,
                        cell_id=asset_cell[home.home_asset_id],
                        kind="downsizing",
                        amount_krw=round(
                            home.downsizing_gross_delta_krw
                            * (1 + h.inflation_bps / 10000)
                            ** (home.downsizing_year - book.as_of.year)
                        ),
                    )
                )
    notes.extend(income["warnings"])
    if excluded:
        notes.append(
            "제외 자산은 순자산/지출 가능 분포에 포함되지 않습니다. 금액과 이유를 따로 표시합니다."
        )
    if missing:
        raise HTTPException(
            422,
            {
                "message": "미확인 입력을 0으로 채워 시뮬레이션하지 않습니다.",
                "missing": list(dict.fromkeys(missing))[:100],
            },
        )
    notes.extend(
        [
            "세전·needs_rule. 납입 한도/세액공제 적용 미확인.",
            "P3 부채 원리금을 전체 일정 한 경로로 통합. 비현금 전세 기회비용은 인출하지 않음.",
            "P2 계좌형 연금 수령 목표는 소득이 아닌 waterfall 제약 자리이며 잔액을 추가하지 않음.",
            "외부 소득은 월 균등 근사. 목돈은 원본 연월 보존. 예적금 계약 납입은 현금에서 한 번만 이동.",
        ]
    )
    if expense["emergency"]["target_real_krw"] is None:
        notes.append(
            "비상금 목표 미입력: P1 지정 버킷만 보호하며 추가 목표는 적용하지 않습니다."
        )
    legacy = expense["legacy_goal"]
    result = dict(
        version=2,
        engine_version=engine_version,
        tax=request.tax,
        as_of=book.as_of,
        months=months,
        paths=request.paths,
        seed=request.seed,
        inflation_bps=h.inflation_bps,
        markets=[markets[key] for key in keys],
        correlations_bps=corr,
        cells=cells,
        flows=monthly,
        events=events,
        strategy=request.strategy,
        rebalance=request.rebalance,
        buffer_target_krw=expense["emergency"]["target_real_krw"],
        initial_debt_krw=sum(d.balance_krw for d in book.liabilities),
        legacy_target_krw=legacy["target_nominal_krw"],
        legacy_target_bps=legacy["percentage_bps"]
        if legacy["basis"] == "terminal_asset_share"
        else None,
        provenance=dict(
            ledger_revision=str(request.ledger_revision),
            income_revision=str(request.income_revision),
            spending_revision=str(request.spending_revision),
            assumption_version=assumption.version,
            excluded=excluded,
            notes=notes,
            source_snapshot={
                "household": h.model_dump(mode="json"),
                "original_household": household.model_dump(mode="json"),
                "income_rule_snapshot": [
                    r.model_dump(mode="json")
                    for r in rules
                    if isinstance(r, RetirementRule)
                    and r.policy in {POLICY[s.kind] for s in h.streams if s.enabled}
                    and (
                        book.as_of.year <= r.year <= end_year
                        or r.year
                        == max(
                            (
                                x.year
                                for x in rules
                                if isinstance(x, RetirementRule)
                                and x.policy == r.policy
                                and x.year < book.as_of.year
                            ),
                            default=0,
                        )
                    )
                ],
                "spending_plan": spending.model_dump(mode="json"),
                "ledger": book.model_dump(mode="json") | {"journal": []},
                "compile_request": request.model_dump(mode="json"),
                "assumption_set": assumption.model_dump(mode="json"),
                "end_age_override": request.end_age,
            },
        ),
    )
    try:
        return CellForecast.model_validate(result)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
