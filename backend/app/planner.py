"""P1 input adapters to the existing bounded engine; no new withdrawal/tax model."""

import json
from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator

from .assumptions import AssumptionSet, default_set, assumption_warnings
from .forecast import Forecast, MAX_WORK
from .hosted_auth import Input, Owner, Config
from .ledger import Money, BasisPoints
from .ledger_v2 import WorkspaceV2
from .ledger_analysis import analyze
from .workspace import read_workspace

router = APIRouter(prefix="/api/v1/planner")


class Timing(Input):
    retirement_in_years: Annotated[int, Field(strict=True, ge=0, le=59)]
    retirement_years: Annotated[int, Field(strict=True, ge=1, le=60)] = 25
    monthly_saving_krw: Money = 0
    monthly_spending_krw: Money
    national_pension_monthly_krw: Money | None = None
    national_pension_starts_in_years: (
        Annotated[int, Field(strict=True, ge=0, le=59)] | None
    ) = None

    @model_validator(mode="after")
    def horizon(self):
        if self.retirement_in_years + self.retirement_years > 60:
            raise ValueError("은퇴 전후 전체 기간은 60년 이하여야 합니다.")
        if (
            self.national_pension_monthly_krw
            and self.national_pension_starts_in_years is None
        ):
            raise ValueError("국민연금 예상액의 수령 시작 시점을 입력하세요.")
        if (
            self.national_pension_starts_in_years is not None
            and self.national_pension_starts_in_years
            >= self.retirement_in_years + self.retirement_years
        ):
            raise ValueError("국민연금 개시는 전망 기간 안이어야 합니다.")
        return self


class Preview(Input):
    workspace: WorkspaceV2
    revision: UUID | None = None
    timing: Timing
    assumption_set: AssumptionSet
    excluded_asset_ids: list[UUID] = Field(default_factory=list, max_length=200)
    assume_current_cost: bool = False
    early_pension_withdrawal: bool = False
    early_pension_acknowledged: bool = False


class Quick(Input):
    as_of: date
    financial_total_krw: Money
    owns_home: bool
    home_value_krw: Money | None = None
    financial_includes_home: bool
    pension_balance_krw: Money
    financial_includes_pension: bool
    debt_total_krw: Money
    allocation_bps: list[BasisPoints] = Field(min_length=4, max_length=4)
    timing: Timing
    assumption_set: AssumptionSet | None = None

    @model_validator(mode="after")
    def total(self):
        if sum(self.allocation_bps) != 10000:
            raise ValueError("비중 합계는 100%여야 합니다.")
        if self.owns_home and self.home_value_krw is None:
            raise ValueError("자가 추정가를 입력하세요.")
        if not self.owns_home and (self.home_value_krw or self.financial_includes_home):
            raise ValueError("자가 여부와 포함 여부를 확인하세요.")
        if self.general_total() < 0:
            raise ValueError(
                "총액보다 포함된 자가·연금 잔액이 큽니다. 중복 포함 여부를 확인하세요."
            )
        return self

    def general_total(self):
        return (
            self.financial_total_krw
            - ((self.home_value_krw or 0) if self.financial_includes_home else 0)
            - (self.pension_balance_krw if self.financial_includes_pension else 0)
        )


def quick_workspace(data: Quick):
    """Create only a transient draft. Never query or update a workspace here."""
    general, pension = uuid4(), uuid4()

    def account(ident, wrapper, name):
        return {
            "id": ident,
            "name": name,
            "institution": "미입력",
            "type": wrapper,
            "wrapper_type": wrapper,
            "opened": data.as_of,
        }

    accounts = [account(general, "general", "간편 입력 일반")]
    assets = []

    def asset(cls, kind, amount, owner=general):
        return {
            "id": uuid4(),
            "account_id": owner,
            "name": cls,
            "type": kind,
            "asset_class": cls,
            "minor_value": amount,
            "valuation_date": data.as_of,
            "classification_source": "quick_preset",
            "classification_confidence": "inferred",
        }

    total = data.general_total()
    parts = [total * weight // 10000 for weight in data.allocation_bps]
    parts[-1] += total - sum(parts)
    for cls, kind, amount in zip(
        ("cash", "kr_bond", "kr_equity", "global_equity"),
        ("cash", "bond", "equity", "equity"),
        parts,
    ):
        if amount:
            assets.append(asset(cls, kind, amount))
    if data.pension_balance_krw:
        accounts.append(account(pension, "pension", "내부 구성 확인 필요"))
        item = asset("unclassified", "pension", data.pension_balance_krw, pension)
        item["classification_confidence"] = "needs_review"
        assets.append(item)
    if data.owns_home:
        assets.append(asset("real_estate_primary", "property", data.home_value_krw))
    liabilities = (
        [
            {
                "id": uuid4(),
                "name": "간편 입력 부채",
                "balance_krw": data.debt_total_krw,
                "annual_rate_bps": 0,
                "monthly_payment_krw": 0,
            }
        ]
        if data.debt_total_krw
        else []
    )
    return WorkspaceV2.model_validate(
        {
            "version": 2,
            "as_of": data.as_of,
            "accounts": accounts,
            "assets": assets,
            "liabilities": liabilities,
            "spending_krw": data.timing.monthly_spending_krw,
        }
    )


def sleeve_key(cls, sub, asset):
    if cls == "global_bond":
        sub = sub or (
            "hedged"
            if asset.details.fx_hedged is True
            else "unhedged"
            if asset.details.fx_hedged is False
            else None
        )
        return f"{cls}.{sub}" if sub else None
    if cls == "kr_bond" and sub in ("short", "long"):
        return f"{cls}.{sub}"
    if cls == "alternative":
        return f"{cls}.{sub}" if sub else None
    return cls


def adapt(data: Preview, mode="detailed", ledger_is_draft=True):
    book, assumptions = data.workspace, data.assumption_set
    report = analyze(book)
    excluded, groups, warnings = [], {}, assumption_warnings(assumptions)
    by_id = {a.id: a for a in book.assets}
    if any(ident not in by_id for ident in data.excluded_asset_ids):
        raise HTTPException(422, "제외할 자산이 초안에 없습니다.")
    if data.early_pension_withdrawal and not data.early_pension_acknowledged:
        raise HTTPException(422, "연금 수령 전 인출 불이익을 명시적으로 확인하세요.")
    if data.early_pension_withdrawal:
        warnings.append(
            "연금 조기 인출: 세금·불이익은 모델링하지 않아 이번 엔진에서는 제외합니다."
        )
    contracts = {d.asset_id: d for d in book.deposits}
    defined = {s.key: s for s in assumptions.sleeves}
    for row in report["rows"]:
        asset = by_id[UUID(row["id"])]
        if asset.details.downsizing_year is not None:
            if (
                not book.as_of.year
                <= asset.details.downsizing_year
                <= book.as_of.year
                + data.timing.retirement_in_years
                + data.timing.retirement_years
            ):
                raise HTTPException(
                    422, "부동산 매각 연도는 전망 기간 안이어야 합니다."
                )
            if (
                asset.asset_class == "real_estate_primary"
                and asset.details.replacement_housing_krw is None
            ):
                warnings.append(
                    str(asset.id) + ": 자가 매각의 대체 주거 계획이 없습니다."
                )
        # Explicit exclusion is required for assets having no default economic assumption.
        missing_assumption = any(
            (key := sleeve_key(p["asset_class"], p["subclass"], asset)) not in defined
            or defined[key].annual_return_bps is None
            for p in row["sleeves"]
        )
        if (
            missing_assumption
            and asset.asset_class == "alternative"
            and asset.id not in data.excluded_asset_ids
        ):
            raise HTTPException(
                422,
                "코인·기타 대안은 사용자 가정 입력 또는 명시적 전망 제외가 필요합니다.",
            )
        if not row["retirement_eligible"] or asset.id in data.excluded_asset_ids:
            excluded.append(
                {
                    "asset_id": asset.id,
                    "value_krw": row["value_krw"],
                    "reasons": row["reasons"]
                    + (
                        ["user_excluded"] if asset.id in data.excluded_asset_ids else []
                    ),
                }
            )
            continue
        for part in row["sleeves"]:
            cls, sub, value = part["asset_class"], part["subclass"], part["value_krw"]
            if cls in (
                "real_estate_primary",
                "real_estate_investment",
                "unclassified",
                "insurance_surrender",
            ):
                excluded.append(
                    {
                        "asset_id": asset.id,
                        "value_krw": value,
                        "reasons": ["unsupported_lookthrough_sleeve"],
                    }
                )
                continue
            key = (
                "cash"
                if "matured_cash_transition_pending" in row["reasons"]
                else sleeve_key(cls, sub, asset)
            )
            setting = defined.get(key)
            if (
                setting is None
                or setting.annual_return_bps is None
                or setting.correlation_key is None
            ):
                raise HTTPException(
                    422,
                    "해당 슬리브 가정·상관을 입력하거나 자산을 명시적으로 제외하세요.",
                )
            annual_return = setting.annual_return_bps
            if (
                cls in ("cash", "time_deposit", "installment_savings")
                and asset.income_yield_bps is not None
            ):
                annual_return = asset.income_yield_bps
            if (
                asset.id in contracts
                and "matured_cash_transition_pending" not in row["reasons"]
            ):
                annual_return = contracts[asset.id].annual_rate_bps
            annual_return -= asset.annual_fee_bps or 0
            if not -2000 <= annual_return <= 3000:
                raise HTTPException(
                    422, "보수 차감 후 기대수익률 범위(-20~30%)를 확인하세요."
                )
            group_key = (
                key,
                annual_return,
                setting.annual_volatility_bps,
                setting.correlation_key,
            )
            groups[group_key] = groups.get(group_key, 0) + value
    if report["unclassified_warning"]:
        warnings.append(
            "분류 확인 필요 자산이 20% 이상입니다. 제외된 자산 때문에 결과 범위가 제한됩니다."
        )
    if mode == "quick":
        warnings.append(
            "간편 입력의 추정 배분입니다. 연금 내부 미분류와 자가는 전망에서 제외합니다."
        )
    if len(groups) > 8:
        raise HTTPException(
            422,
            "기존 엔진은 최대 8개 슬리브입니다. 가정·보수를 통일하거나 일부 자산을 명시적으로 제외하세요.",
        )
    assets, corr_keys = [], []
    original = sum(groups.values())
    reserve = min(original, report["debt_reserve_krw"])
    balances = [
        v * (original - reserve) // original if original else 0 for v in groups.values()
    ]
    if balances:
        balances[-1] += original - reserve - sum(balances)
    for index, ((key, rate, risk, corr), amount) in enumerate(zip(groups, balances)):
        if amount > 100_000_000_000:
            raise HTTPException(
                422,
                "한 전망 슬리브는 1000억원 이하여야 합니다. 장부 원본은 유지됩니다.",
            )
        assets.append(
            {
                "label": f"{key} / {index + 1}",
                "initial_krw": amount,
                "monthly_saving_krw": 0,
                "annual_return_bps": rate,
                "annual_volatility_bps": risk,
            }
        )
        corr_keys.append(corr)
    if not assets:
        assets = [
            {
                "label": "지출 가능 자산 없음",
                "initial_krw": 0,
                "monthly_saving_krw": 0,
                "annual_return_bps": 0,
                "annual_volatility_bps": 0,
            }
        ]
        corr_keys = ["cash"]
    index = {key: i for i, key in enumerate(assumptions.correlation_keys)}
    if any(key not in index for key in corr_keys):
        raise HTTPException(422, "현금 슬리브를 포함한 상관 키를 확인하세요.")
    matrix = [
        [assumptions.correlations_bps[index[a]][index[b]] for b in corr_keys]
        for a in corr_keys
    ]
    timing = data.timing
    years = timing.retirement_in_years + timing.retirement_years
    if assumptions.inflation_bps < 0:
        raise HTTPException(
            422, "음수 물가 가정은 보존되지만 기존 엔진에서 실행할 수 없습니다."
        )
    if years * 12 * len(assets) * 1000 > MAX_WORK:
        raise HTTPException(422, "기존 엔진 작업 상한 5,000,000(경로×월×슬리브)을 넘습니다. 전망 기간이나 슬리브 수를 줄이세요.")
    cashflows = []
    if timing.retirement_in_years and timing.monthly_saving_krw:
        weights = [
            v["initial_krw"] * 10000 // (original - reserve)
            if original - reserve
            else 10000
            if i == 0
            else 0
            for i, v in enumerate(assets)
        ]
        weights[-1] += 10000 - sum(weights)
        cashflows.append(
            {
                "label": "은퇴 전 월 적립",
                "starts": 1,
                "ends": timing.retirement_in_years * 12,
                "amount_krw": timing.monthly_saving_krw,
                "allocation_bps": weights,
            }
        )
    if timing.monthly_spending_krw:
        cashflows.append(
            {
                "label": "은퇴 후 월 지출",
                "starts": timing.retirement_in_years * 12 + 1,
                "ends": years * 12,
                "amount_krw": -timing.monthly_spending_krw,
            }
        )
    if timing.national_pension_monthly_krw:
        cashflows.append(
            {
                "label": "국민연금 예상액 (현재 구매력)",
                "starts": timing.national_pension_starts_in_years * 12 + 1,
                "ends": years * 12,
                "amount_krw": timing.national_pension_monthly_krw,
            }
        )
    context = {
        "input_mode": mode,
        "ledger_revision": data.revision,
        "ledger_as_of": book.as_of,
        "ledger_is_draft": ledger_is_draft,
        "excluded": excluded,
        "debt_reserve_krw": report["debt_reserve_krw"],
        "net_worth_krw": report["net_worth_krw"],
        "liquid_financial_assets_krw": report["liquid_financial_assets_krw"],
        "retirement_spendable_assets_krw": sum(v["initial_krw"] for v in assets),
        "warnings": warnings,
        "tax_status": "needs_rule",
        "cost_basis_status": "explicit_current_value_assumption"
        if data.assume_current_cost
        else "cost_basis_missing"
        if any(a.cost_basis_krw is None for a in book.assets)
        else "known",
    }
    try:
        plan = Forecast.model_validate(
            {
                "version": 1,
                "years": years,
                "paths": 1000,
                "seed": 714091,
                "inflation_bps": assumptions.inflation_bps,
                "assets": assets,
                "correlations_bps": matrix,
                "cashflows": cashflows,
                "goal": {"month": years * 12, "target_krw": 0},
                "rebalance": "none",
                "assumption_set": assumptions,
                "input_context": context,
            }
        )
    except ValueError as exc:
        raise HTTPException(
            422, "전망 상한·가정 검증 실패: " + str(exc).split("\n")[0]
        ) from None
    if (
        len(json.dumps(plan.model_dump(mode="json"), ensure_ascii=True).encode())
        > 262_144
    ):
        raise HTTPException(
            422,
            "전망 복사본이 256KiB 상한을 넘습니다. 제외 항목이나 가정을 줄이세요. 장부는 유지됩니다.",
        )
    return {
        "forecast": plan,
        "analysis": report,
        "warnings": warnings,
        "excluded": excluded,
    }


@router.post("/quick")
def quick(data: Quick, owner: Owner):
    draft = quick_workspace(data)
    preview = adapt(
        Preview(
            workspace=draft,
            timing=data.timing,
            assumption_set=data.assumption_set or default_set(),
        ),
        "quick",
    )
    return {
        **preview,
        "workspace": draft,
        "general_allocation_denominator_krw": data.general_total(),
    }


@router.post("/preview")
def preview(data: Preview, owner: Owner, cfg: Config):
    if data.revision is not None:
        current = read_workspace(owner, cfg)
        if current["revision"] != data.revision:
            raise HTTPException(
                409, "장부 입력 변경됨: 저장본을 다시 읽어 전망을 연결하세요."
            )
    saved_matches = data.revision is not None and current["workspace"] == data.workspace
    return adapt(data, ledger_is_draft=not saved_matches)


class Analyze(Input):
    workspace: WorkspaceV2


@router.post("/analyze")
def analyze_draft(data: Analyze, owner: Owner):
    return {"analysis": analyze(data.workspace)}


@router.post("/validate")
def validate_draft(data: Analyze, owner: Owner):
    # A transient scenario is not a backup replacement. Storage still checks history on PUT.
    return {"workspace": data.workspace, "journal_conflict": False}
