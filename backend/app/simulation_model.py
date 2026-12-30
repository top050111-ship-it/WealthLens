"""Immutable cell forecast v2. V1 inputs and their RNG remain untouched."""

from datetime import date
from math import log1p, exp
from typing import Annotated, Literal
from pydantic import Field, model_validator
from .hosted_auth import Input
from .ledger import Text, BasisPoints
from .forecast import correlation_factor
from .ledger_v2 import ContributionBasis

SIMULATION_ENGINE = 6
MAX_CELL_WORK = 30_000_000
MAX_CELL_WORK_V4 = 300_000_000


def work_budget(paths, months, cells, markets, engine=4, tax=True):
    factor = 2 if engine >= 4 and tax else 1
    units = (
        paths
        * months
        * ((4 if factor == 2 else 2) * cells + markets * markets)
        * factor
    )
    return units, MAX_CELL_WORK_V4 if engine >= 4 else MAX_CELL_WORK


Rate = Annotated[int, Field(strict=True, ge=-9500, le=10000)]
Amount = Annotated[int, Field(strict=True, ge=0, le=9_007_199_254_740_991)]


class Market(Input):
    key: Text
    annual_return_bps: Rate
    annual_volatility_bps: Annotated[int, Field(strict=True, ge=0, le=10000)]


class Cell(Input):
    id: Text
    asset_class: Text
    wrapper: Text
    account_id: Text
    liquidity_lock: Literal["L0", "L1", "L2", "L3", "LX"]
    initial_krw: Amount
    cost_basis_krw: Amount | None = None
    income_yield_bps: BasisPoints | None = None
    monthly_income_krw: Amount | None = None
    annual_fee_bps: BasisPoints | None = None
    sale_cost_bps: BasisPoints = 0
    exposures: dict[Text, BasisPoints] = Field(default_factory=dict, max_length=12)
    unlock_month: Annotated[int, Field(strict=True, ge=0, le=721)] | None = None
    target_weight_bps: BasisPoints = 0
    reserve_krw: Amount = 0
    # Contract and contribution sources are explicit, not additional assets.
    source_ids: list[Text] = Field(default_factory=list, max_length=200)
    deterministic: bool = False
    primary_home: bool = False
    person: Literal["self", "spouse"] = "self"
    receipt_start_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = (
        None
    )
    annual_withdrawal_cap_krw: Amount | None = None
    owner_birth_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None
    isa_variant: Literal["standard", "reduced"] = "standard"
    isa_exemption_used_krw: Amount | None = None
    lifetime_contributed_krw: Amount | None = None
    contribution_credit_bps: BasisPoints | None = None
    contribution_basis: ContributionBasis = Field(default_factory=ContributionBasis)


class MonthlyFlow(Input):
    month: Annotated[int, Field(strict=True, ge=1, le=720)]
    essential_krw: Amount = 0
    discretionary_krw: Amount = 0
    income_krw: Amount = 0
    housing_borrowing_krw: Amount = 0
    income_owner_components: dict[Text, Amount] = Field(
        default_factory=dict, max_length=24
    )
    income_components: dict[Text, Amount] = Field(default_factory=dict, max_length=12)
    spending_components: dict[Text, Amount] = Field(default_factory=dict, max_length=12)
    contributions: dict[Text, Amount] = Field(default_factory=dict, max_length=24)
    contract_contributions: dict[Text, Amount] = Field(
        default_factory=dict, max_length=24
    )
    debt_balance_krw: Amount = 0


class CellEvent(Input):
    month: Annotated[int, Field(strict=True, ge=1, le=720)]
    cell_id: Text
    kind: Literal[
        "maturity",
        "sale",
        "downsizing",
        "reinvest",
        "interest",
        "home_equity_draw",
        "unlock",
    ]
    amount_krw: Amount | None = None
    interest_krw: Amount = 0
    fraction_bps: BasisPoints = 10000
    target_cell_id: Text | None = None


class Provenance(Input):
    ledger_revision: Text | None = None
    income_revision: Text | None = None
    spending_revision: Text | None = None
    assumption_version: Text
    excluded: list[dict] = Field(default_factory=list, max_length=200)
    missing: list[Text] = Field(default_factory=list, max_length=100)
    notes: list[Text] = Field(default_factory=list, max_length=100)
    source_snapshot: dict = Field(default_factory=dict)


class HealthSettings(Input):
    enabled: bool = True
    current_membership: Literal[
        "unknown", "employee", "regional", "dependent", "voluntary"
    ] = "unknown"
    after_retirement: Literal["unknown", "regional", "dependent", "voluntary"] = (
        "unknown"
    )
    retirement_month: Annotated[int, Field(strict=True, ge=-1440, le=720)] | None = None
    property_tax_base_krw: Amount | None = None
    property_points: Annotated[int, Field(strict=True, ge=0, le=1000000)] | None = None
    business_income_krw: Amount | None = None
    business_registered: bool | None = None
    current_monthly_premium_krw: Amount | None = None
    voluntary_monthly_premium_krw: Amount | None = None
    person: Literal["self", "spouse"] = "self"
    conservative_private_inclusion: bool = True


class TaxSettings(Input):
    bound_at: date = Field(default_factory=date.today)
    enabled: bool = True
    freeze_current_policy: bool = False
    private_tax_choice: Literal["unknown", "separate", "comprehensive"] = "unknown"
    prior_ytd_confirmed: bool = False
    prior_income_by_cell: dict[Text, Amount] = Field(
        default_factory=dict, max_length=24
    )
    prior_gains_by_cell: dict[
        Text,
        Annotated[
            int, Field(strict=True, ge=-9_007_199_254_740_991, le=9_007_199_254_740_991)
        ],
    ] = Field(default_factory=dict, max_length=24)
    prior_external_by_person: dict[Text, Amount] = Field(
        default_factory=dict, max_length=24
    )
    prior_withheld_krw: Amount = 0
    credit_enabled: bool = False
    cap_private_threshold: bool = True
    contributions_before_start: dict[Text, Amount] = Field(
        default_factory=dict, max_length=24
    )
    rule_snapshot: list[dict] = Field(default_factory=list, max_length=256)
    health: HealthSettings = Field(default_factory=HealthSettings)


class StressSettings(Input):
    mode: Literal["base", "student_t", "crisis_correlation"] = "base"
    degrees_of_freedom: Annotated[int, Field(strict=True, ge=3, le=30)] = 5
    clip_sigma: Annotated[int, Field(strict=True, ge=3, le=12)] = 8
    crisis_blend_bps: BasisPoints = 6000
    market_keys: list[Text] = Field(default_factory=list, max_length=12)


class GuardrailSettings(Input):
    enabled: bool = False
    drawdown_bps: Annotated[int, Field(strict=True, ge=1, le=10000)] = 2000
    discretionary_reduction_bps: BasisPoints = 1000


class CellForecast(Input):
    version: Literal[2]
    engine_version: Literal[3, 4, 5, 6] = SIMULATION_ENGINE
    as_of: date
    months: Annotated[int, Field(strict=True, ge=1, le=720)]
    paths: Annotated[int, Field(strict=True, ge=1000, le=10000)] = 2000
    seed: Annotated[int, Field(strict=True, ge=0, le=4_294_967_295)] = 714091
    inflation_bps: Annotated[int, Field(strict=True, ge=0, le=2000)]
    markets: list[Market] = Field(max_length=12)
    correlations_bps: list[
        list[Annotated[int, Field(strict=True, ge=-10000, le=10000)]]
    ] = Field(max_length=12)
    cells: list[Cell] = Field(min_length=1, max_length=24)
    flows: list[MonthlyFlow] = Field(default_factory=list, max_length=720)
    events: list[CellEvent] = Field(default_factory=list, max_length=500)
    buffer_target_krw: Amount | None = None
    returns_include_fees: bool = False
    contribution_funding: Literal["cash", "external"] = "cash"
    strategy: Literal["rules", "user_order", "legacy_proportional"] = "rules"
    user_order: list[Text] = Field(default_factory=list, max_length=24)
    rebalance: Literal["none", "contribution_only", "annual_band", "annual_full"] = (
        "contribution_only"
    )
    band_absolute_bps: BasisPoints = 500
    band_relative_bps: BasisPoints = 2000
    allow_early_deposit: bool = False
    early_deposit_cost_bps: BasisPoints | None = None
    scenario_changes: dict[
        Text,
        Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)],
    ] = Field(default_factory=dict, max_length=16)
    stress: StressSettings = Field(default_factory=StressSettings)
    guardrail: GuardrailSettings = Field(default_factory=GuardrailSettings)
    tax: TaxSettings = Field(default_factory=TaxSettings)
    initial_debt_krw: Amount = 0
    legacy_target_krw: Amount | None = 0
    legacy_target_bps: BasisPoints | None = None
    provenance: Provenance

    @model_validator(mode="after")
    def check(self):
        n = len(self.markets)
        if len({m.key for m in self.markets}) != n or len(
            {c.id for c in self.cells}
        ) != len(self.cells):
            raise ValueError("셀과 시장 키는 중복될 수 없습니다.")
        if set(self.stress.market_keys) - {m.key for m in self.markets}:
            raise ValueError("스트레스 시장 키를 확인하세요.")
        if n:
            if len(self.correlations_bps) != n or any(
                len(r) != n for r in self.correlations_bps
            ):
                raise ValueError("시장 상관 행렬 크기를 확인하세요.")
            correlation_factor(self.correlations_bps)
        elif self.correlations_bps:
            raise ValueError("시장 없는 상관 행렬입니다.")
        keys = {m.key for m in self.markets}
        ids = {c.id for c in self.cells}
        if (
            set(self.tax.prior_income_by_cell) | set(self.tax.prior_gains_by_cell)
        ) - ids:
            raise ValueError("올해 이전 소득/손익의 셀 참조를 확인하세요.")
        if self.engine_version >= 4:
            groups = {}
            for c in self.cells:
                if c.account_id in groups and groups[c.account_id] != (
                    c.wrapper,
                    c.person,
                ):
                    raise ValueError(
                        "한 계좌의 wrapper와 소유자는 모든 셀에서 같아야 합니다."
                    )
                groups[c.account_id] = (c.wrapper, c.person)
        if self.engine_version >= 6:
            payout_caps = {}
            for c in self.cells:
                if c.wrapper in ("pension", "irp", "dc") and c.annual_withdrawal_cap_krw is not None:
                    prior = payout_caps.setdefault(c.account_id, c.annual_withdrawal_cap_krw)
                    if prior != c.annual_withdrawal_cap_krw:
                        raise ValueError("한 연금 계좌의 연간 수령 목표액은 같아야 합니다.")
        for c in self.cells:
            if set(c.exposures) - keys or (
                c.exposures and sum(c.exposures.values()) != 10000
            ):
                raise ValueError("셀 시장 노출 비중은 합계100%여야 합니다.")
            if c.deterministic and c.exposures:
                raise ValueError("계약 자산에는 시장 충격을 적용하지 않습니다.")
            if c.reserve_krw > c.initial_krw:
                raise ValueError("비상금 예약은 셀 잔액 이하여야 합니다.")
        if len({f.month for f in self.flows}) != len(self.flows):
            raise ValueError("월 현금흐름이 중복됩니다.")
        for f in self.flows:
            if (
                f.month > self.months
                or (set(f.contributions) | set(f.contract_contributions)) - ids
            ):
                raise ValueError("월 현금흐름 기간·셀 참조를 확인하세요.")
            if set(f.contributions) & set(f.contract_contributions):
                raise ValueError("계약 납입을 추가 적립으로 중복 입력할 수 없습니다.")
        for e in self.events:
            if (
                e.cell_id not in ids
                or e.month > self.months
                or (e.target_cell_id and e.target_cell_id not in ids)
            ):
                raise ValueError("사건 기간·셀 참조를 확인하세요.")
            if e.target_cell_id == e.cell_id:
                raise ValueError("같은 셀로 재이체할 수 없습니다.")
        if (
            len(set(self.user_order)) != len(self.user_order)
            or set(self.user_order) - ids
        ):
            raise ValueError("인출 순서의 셀 참조를 확인하세요.")
        if self.strategy == "user_order" and set(self.user_order) != ids:
            raise ValueError("사용자 순서에는 모든 셀을 한 번씩 넣으세요.")
        if self.allow_early_deposit and self.early_deposit_cost_bps is None:
            raise ValueError("중도 해지 비용 가정을 명시하세요.")
        work, maximum = work_budget(
            self.paths,
            self.months,
            len(self.cells),
            len(self.markets),
            self.engine_version,
            self.tax.enabled,
        )
        if work > maximum:
            raise ValueError(
                f"셀 계산량 {work:,} > {maximum:,}. 경로 수·기간·세부 분류를 줄이세요. 자동 통합하지 않습니다."
            )
        return self


def return_summary(market, inflation_bps):
    mu = market.annual_return_bps / 10000
    sigma = market.annual_volatility_bps / 10000
    return {
        "key": market.key,
        "arithmetic_bps": market.annual_return_bps,
        "geometric_median_bps": round((exp(log1p(mu) - sigma * sigma / 2) - 1) * 10000),
        "real_arithmetic_bps": round(
            ((1 + mu) / (1 + inflation_bps / 10000) - 1) * 10000
        ),
    }
