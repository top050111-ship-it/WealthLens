"""Three-axis, conservative eligibility slots; no withdrawal or tax engine."""

from datetime import date
from fastapi import HTTPException

from .ledger_v2 import WorkspaceV2, SUBCLASSES
from .tax_rules import read_rules, InvestmentTaxRule

LEVEL = {k: i for i, k in enumerate(("L0", "L1", "L2", "L3", "LX"))}
PENSION = {"pension", "irp", "dc"}


def tax_slot(asset, account, as_of, rules, assume_current_cost=False):
    matches = [
        r
        for r in rules
        if isinstance(r, InvestmentTaxRule)
        and r.wrapper_type == account.wrapper_type
        and r.asset_class == asset.asset_class
        and r.effective_from <= as_of <= r.effective_to
        and r.verified_at <= date.today()
    ]
    rule = matches[0] if len(matches) == 1 else None
    return {
        "status": "available" if rule else "needs_rule",
        "year": as_of.year,
        "rule": rule.model_dump(mode="json") if rule else None,
        "cost_basis_status": "known"
        if asset.cost_basis_krw is not None
        else "explicit_current_value_assumption"
        if assume_current_cost
        else "cost_basis_missing",
        "income_yield_bps": asset.income_yield_bps,
        "price_return_bps": None,
        "events": ["income", "realized_price_gain"],
        "after_tax_result": None,
    }


def liquidity(asset, account, bucket, contract, as_of):
    cls = asset.asset_class
    base = (
        "L0"
        if cls == "cash"
        else "L2"
        if cls in ("time_deposit", "installment_savings")
        else "LX"
        if cls in ("real_estate_primary", "unclassified")
        else "L3"
        if cls in ("real_estate_investment", "insurance_surrender")
        else "L1"
    )
    reasons = []
    if contract and as_of >= contract.matures:
        base = "L0"
        reasons.append("matured_cash_transition_pending")
    elif contract:
        reasons.append("contract_maturity_lock")
    # Overrides may change an economic default, but cannot defeat legal/bucket/contract locks.
    result = asset.liquidity_override or base
    floors = []
    if contract and as_of < contract.matures:
        floors.append("L2")
    if account.wrapper_type in PENSION and (
        account.pension_start_date is None or as_of < account.pension_start_date
    ):
        floors.append("L2")
        reasons.append("pension_before_start_or_unknown")
    if account.wrapper_type in {"isa", "youth_savings", "housing", "tax_free"} and (
        account.maturity is None or as_of < account.maturity
    ):
        floors.append("L2")
        reasons.append("wrapper_term_or_rule_required")
    if (
        cls in ("real_estate_primary", "unclassified")
        or bucket
        and bucket.purpose == "primary_residence"
    ):
        floors.append("LX")
        reasons.append("primary_residence_or_unclassified")
    for floor in floors:
        result = max(result, floor, key=LEVEL.get)
    if bucket and bucket.purpose in ("emergency", "short_term"):
        reasons.append(
            "emergency_buffer"
            if bucket.purpose == "emergency"
            else "short_term_reserved"
        )
    if result in ("L2", "L3", "LX"):
        reasons.append("existing_engine_cannot_model_unlock_or_sale")
    return result, reasons


def split_value(value, allocations):
    """Integer remainder stays in the last sleeve, so matrix and ledger always reconcile."""
    parts = [value * a.weight_bps // 10000 for a in allocations]
    parts[-1] += value - sum(parts)
    return parts


def analyze(workspace: WorkspaceV2, rules=None):
    rules = read_rules() if rules is None else rules
    accounts = {a.id: a for a in workspace.accounts}
    buckets = {b.id: b for b in workspace.buckets}
    contracts = {d.asset_id: d for d in workspace.deposits}
    wrappers = list(dict.fromkeys(a.wrapper_type for a in workspace.accounts))
    matrix = {cls: {wrapper: 0 for wrapper in wrappers} for cls in SUBCLASSES}
    known = liquid = spendable = emergency = excluded = review = 0
    missing, rows = [], []
    for asset in workspace.assets:
        account, bucket = accounts[asset.account_id], buckets.get(asset.bucket_id)
        value = asset.value_krw()
        level, reasons = liquidity(
            asset, account, bucket, contracts.get(asset.id), workspace.as_of
        )
        if asset.classification_confidence == "needs_review":
            reasons.append("classification_needs_review")
        if (
            asset.asset_class == "insurance_surrender"
            and not asset.details.include_in_net_worth
        ):
            reasons.append("insurance_net_worth_opt_out")
        included = "insurance_net_worth_opt_out" not in reasons
        eligible = (
            included and not reasons
        )  # restricted contracts/unknown classification never reach the legacy engine
        # A matured deposit is represented by an explicit cash slot in the adapter.
        if reasons == ["matured_cash_transition_pending"]:
            eligible = True
        sleeves = []
        if value is None:
            missing.append(str(asset.id))
            eligible = False
            reasons.append("missing_fx")
        elif included:
            known += value
            if level in ("L0", "L1") and asset.asset_class not in (
                "real_estate_primary",
                "real_estate_investment",
                "unclassified",
            ):
                liquid += value
            if bucket and bucket.purpose == "emergency":
                emergency += value
            if asset.classification_confidence == "needs_review":
                review += value
            if eligible:
                spendable += value
            else:
                excluded += value
        if value is not None:
            allocations = asset.lookthrough_allocations
            if allocations:
                parts = split_value(value, allocations)
                for a, part in zip(allocations, parts):
                    matrix[a.asset_class][account.wrapper_type] += part
                    sleeves.append(
                        {
                            "asset_class": a.asset_class,
                            "subclass": a.subclass,
                            "value_krw": part,
                        }
                    )
            else:
                matrix[asset.asset_class][account.wrapper_type] += value
                sleeves.append(
                    {
                        "asset_class": asset.asset_class,
                        "subclass": asset.subclass,
                        "value_krw": value,
                    }
                )
        rows.append(
            {
                "id": str(asset.id),
                "value_krw": value,
                "wrapper": account.wrapper_type,
                "liquidity": level,
                "retirement_eligible": eligible,
                "reasons": reasons,
                "sleeves": sleeves,
                "tax": tax_slot(asset, account, workspace.as_of, rules),
                "maturity_cash_slot": contracts[asset.id].matures.isoformat()
                if asset.id in contracts
                else None,
            }
        )
    debt = sum(d.balance_krw for d in workspace.liabilities)
    matrix_total = sum(sum(c.values()) for c in matrix.values())
    if matrix_total > 9_007_199_254_740_991:
        raise HTTPException(
            422,
            "집계 금액이 화면의 정확한 정수 상한(9,007,199,254,740,991원)을 넘습니다. 장부 저장·내보내기는 유지되며 집계·전망 입력 금액을 줄이세요.",
        )
    return {
        "schema_version": 2,
        "as_of": workspace.as_of,
        "known_assets_krw": known,
        "net_worth_krw": None if missing else known - debt,
        "liquid_financial_assets_krw": liquid,
        "retirement_spendable_assets_krw": max(0, spendable - debt),
        "retirement_gross_krw": spendable,
        "debt_reserve_krw": debt,
        "excluded_krw": excluded,
        "emergency_buffer_krw": emergency,
        "needs_review_krw": review,
        "unclassified_warning": bool(known and review * 5 >= known),
        "missing_valuations": missing,
        "wrappers": wrappers,
        "matrix": matrix,
        "matrix_total_krw": matrix_total,
        "reconciliation": {
            "net_worth_opt_out_krw": matrix_total - known,
            "matrix_minus_net_worth_krw": None
            if missing
            else matrix_total - known + debt,
            "matrix_minus_liquid_krw": matrix_total - liquid,
            "matrix_minus_retirement_krw": matrix_total - max(0, spendable - debt),
            "balanced": matrix_total
            == sum(a.value_krw() or 0 for a in workspace.assets),
        },
        "rows": rows,
    }
