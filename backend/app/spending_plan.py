"""Household spending curves. P2 owns the household; P4 owns asset depletion."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError, model_validator
from psycopg.types.json import Jsonb

from .ledger_storage import open_row
from .assumptions import AssumptionSet, default_set
from .hosted_auth import Input, Owner, Config
from .income_plan import IncomePlan
from .ledger import Money, Text, BasisPoints, round_won
from .ledger_v2 import WorkspaceV2
from .tax_rules import read_catalog, retirement_parameters, RuleProposal

router = APIRouter(prefix="/api/v1/spending-plan")
Age = Annotated[int, Field(strict=True, ge=0, le=120)]
Change = Annotated[int, Field(strict=True, ge=-2000, le=1000)]
SAFE = 9_007_199_254_740_991


class LivingItem(Input):
    kind: Literal[
        "housing",
        "food",
        "medical",
        "insurance",
        "other_essential",
        "travel",
        "leisure",
        "other_discretionary",
    ]
    monthly_krw: Money | None = None


class Living(Input):
    mode: Literal["total", "items"] = "total"
    monthly_total_krw: Money | None = None
    monthly_essential_krw: Money | None = None
    items: list[LivingItem] = Field(default_factory=list, max_length=8)
    included_housing_krw: Money = 0
    included_medical_krw: Money = 0
    included_insurance_krw: Money = 0
    included_housing_is_rent: bool = False
    shape: Literal["flat", "smile"] = "smile"
    slow_age: Age | None = None
    late_age: Age | None = None
    slow_change_bps: Change | None = None
    late_change_bps: Change | None = None
    survivor_ratio_bps: BasisPoints | None = None
    death_order: Literal["p2", "self_first", "spouse_first", "simultaneous"] = "p2"
    proposal_id: Text | None = None
    proposal_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None

    @model_validator(mode="after")
    def check(self):
        if len({i.kind for i in self.items}) != len(self.items):
            raise ValueError("생활비 항목이 중복됩니다.")
        if (
            self.monthly_total_krw is not None
            and self.monthly_essential_krw is not None
            and self.monthly_essential_krw > self.monthly_total_krw
        ):
            raise ValueError("필수 생활비는 총 생활비 이하여야 합니다.")
        if (
            self.mode == "total"
            and self.monthly_essential_krw is not None
            and self.included_housing_krw
            + self.included_medical_krw
            + self.included_insurance_krw
            > self.monthly_essential_krw
        ):
            raise ValueError("별도 항목에 포함된 금액은 필수 생활비 이하여야 합니다.")
        if (
            self.slow_age is not None
            and self.late_age is not None
            and self.slow_age >= self.late_age
        ):
            raise ValueError("둔화기 경계는 쇠퇴기 경계보다 앞서야 합니다.")
        return self


class MedicalBand(Input):
    person: Literal["household", "self", "spouse"] = "household"
    from_age: Age
    until_age: Age
    monthly_krw: Money | None = None

    @model_validator(mode="after")
    def ages(self):
        if self.from_age > self.until_age:
            raise ValueError("의료 예산 종료 나이를 확인하세요.")
        return self


class CareEvent(Input):
    id: UUID
    enabled: bool = False
    person: Literal["self", "spouse"] = "self"
    kind: Literal["home", "facility", "hospital", "direct"] = "direct"
    start_age: Age | None = None
    duration_months: Annotated[int, Field(strict=True, ge=1, le=240)] | None = None
    monthly_copay_krw: Money | None = None
    monthly_noncovered_krw: Money | None = None
    grade: Literal["1", "2", "3", "4", "5", "cognitive", "unknown"] = "unknown"


class Premium(Input):
    id: UUID
    name: Text
    person: Literal["self", "spouse"] = "self"
    kind: Literal["medical", "whole_life", "care", "other"] = "other"
    enabled: bool = True
    from_year: Annotated[int, Field(strict=True, ge=1900, le=9999)]
    until_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None
    monthly_krw: Money | None = None
    indexed: bool = False

    @model_validator(mode="after")
    def years(self):
        if self.until_year is not None and self.from_year > self.until_year:
            raise ValueError("보험료 종료 연도를 확인하세요.")
        return self


class Health(Input):
    enabled: bool = False
    medical_insurance: bool | None = None
    care_insurance: bool | None = None
    medical_spread_bps: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = None
    bands: list[MedicalBand] = Field(default_factory=list, max_length=16)
    care_events: list[CareEvent] = Field(default_factory=list, max_length=12)
    premiums: list[Premium] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def bands_valid(self):
        for i, left in enumerate(self.bands):
            for right in self.bands[:i]:
                if (
                    left.person == right.person
                    and left.from_age <= right.until_age
                    and right.from_age <= left.until_age
                ):
                    raise ValueError("같은 대상의 의료 예산 나이 구간이 겹칩니다.")
        if any(b.person == "household" for b in self.bands) and any(
            b.person != "household" for b in self.bands
        ):
            raise ValueError(
                "의료 예산은 가구 합계 또는 개인별 방식 중 하나만 선택하세요."
            )
        ids = [x.id for x in self.care_events] + [x.id for x in self.premiums]
        if len(set(ids)) != len(ids):
            raise ValueError("요양·보험료 ID가 중복됩니다.")
        return self


class Housing(Input):
    enabled: bool = False
    mode: Literal["own", "jeonse", "rent", "none"] = "none"
    home_asset_id: UUID | None = None
    annual_property_tax_krw: Money | None = None
    annual_comprehensive_tax_krw: Money | None = None
    monthly_management_krw: Money | None = None
    annual_repairs_krw: Money | None = None
    monthly_rent_krw: Money | None = None
    deposit_asset_id: UUID | None = None
    deposit_krw: Money | None = None
    deposit_return_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = (
        None
    )
    deposit_return_liability_id: UUID | None = None
    jeonse_cost: Literal["opportunity", "loan_interest"] = "opportunity"
    opportunity_rate_bps: Annotated[int, Field(strict=True, ge=0, le=3000)] | None = (
        None
    )
    loan_liability_id: UUID | None = None
    downsizing_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None
    downsizing_gross_delta_krw: (
        Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)]
        | None
    ) = None
    replacement_annual_cost_krw: Money | None = None
    housing_income_stream_id: UUID | None = None

    @model_validator(mode="after")
    def no_rent_twice(self):
        if (
            self.enabled
            and self.mode in ("own", "jeonse")
            and self.monthly_rent_krw not in (None, 0)
        ):
            raise ValueError("자가·전세 모형에는 월세를 동시에 입력할 수 없습니다.")
        return self


class Child(Input):
    id: UUID
    age_at_as_of: Age | None = None
    regular_support_enabled: bool = False
    monthly_support_krw: Money | None = None
    from_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None
    until_year: Annotated[int, Field(strict=True, ge=1900, le=9999)] | None = None
    indexed: bool = True

    @model_validator(mode="after")
    def period(self):
        if (
            self.from_year is not None
            and self.until_year is not None
            and self.from_year > self.until_year
        ):
            raise ValueError("자녀 지원 종료 연도를 확인하세요.")
        return self


class LumpEvent(Input):
    id: UUID
    enabled: bool = True
    child_id: UUID | None = None
    purpose: Literal["tuition", "wedding", "housing", "other"] = "other"
    year: Annotated[int, Field(strict=True, ge=1900, le=9999)]
    month: Annotated[int, Field(strict=True, ge=1, le=12)] = 1
    amount_krw: Money | None = None
    indexed: bool = True


class ExtraPayment(Input):
    id: UUID
    liability_id: UUID
    year: Annotated[int, Field(strict=True, ge=1900, le=9999)]
    month: Annotated[int, Field(strict=True, ge=1, le=12)]
    amount_krw: Money


class DebtSettings(Input):
    enabled: bool = True
    excluded_ids: list[UUID] = Field(default_factory=list, max_length=100)
    fixed_payment_for_unknown: bool = False
    variable_rate_fixed_assumption: bool = False
    interest_only_bullet_monthly_assumption: bool = False
    settle_overdue_at_start: bool = False
    extra_payments: list[ExtraPayment] = Field(default_factory=list, max_length=100)


class Emergency(Input):
    current_cash_krw: Money | None = None
    target_months: Annotated[int, Field(strict=True, ge=0, le=36)] | None = None


class LegacyGoal(Input):
    mode: Literal["zero", "amount", "percent"] = "zero"
    amount_krw: Money | None = None
    percentage_bps: BasisPoints | None = None
    percent_basis: Literal["current_net_worth", "terminal_asset_share"] = (
        "current_net_worth"
    )
    spouse_bps: BasisPoints | None = None
    children_bps: BasisPoints | None = None
    others_bps: BasisPoints | None = None
    tax_review_enabled: bool = False

    @model_validator(mode="after")
    def heirs(self):
        values = [self.spouse_bps, self.children_bps, self.others_bps]
        if any(v is not None for v in values) and (
            any(v is None for v in values) or sum(values) != 10000
        ):
            raise ValueError("상속 대상 비중은 모두 입력하고 합계100%여야 합니다.")
        return self


class SpendingPlan(Input):
    version: Literal[1] = 1
    income_revision: UUID
    workspace_revision: UUID | None
    assumption_set: AssumptionSet
    inflation_override_bps: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = (
        None
    )
    input_proposals: list[RuleProposal] = Field(default_factory=list, max_length=8)
    living: Living = Field(default_factory=Living)
    health: Health = Field(default_factory=Health)
    housing: Housing = Field(default_factory=Housing)
    children: list[Child] = Field(default_factory=list, max_length=20)
    events: list[LumpEvent] = Field(default_factory=list, max_length=100)
    gift_review_enabled: bool = False
    legacy: LegacyGoal = Field(default_factory=LegacyGoal)
    debts: DebtSettings = Field(default_factory=DebtSettings)
    emergency: Emergency = Field(default_factory=Emergency)

    @model_validator(mode="before")
    @classmethod
    def version_valid(cls, value):
        if isinstance(value, dict) and (
            type(value.get("version")) is not int or value.get("version") != 1
        ):
            raise ValueError("지원하지 않는 지출 문서 버전입니다.")
        return value


def living_amounts(living):
    if living.mode == "total":
        return (
            living.monthly_total_krw,
            living.monthly_essential_krw,
            {
                "housing": living.included_housing_krw,
                "medical": living.included_medical_krw,
                "insurance": living.included_insurance_krw,
            },
        )
    if not living.items or any(i.monthly_krw is None for i in living.items):
        return None, None, {"housing": None, "medical": None, "insurance": None}
    amounts = {i.kind: i.monthly_krw for i in living.items}
    return (
        sum(amounts.values()),
        sum(
            value
            for kind, value in amounts.items()
            if kind not in ("travel", "leisure", "other_discretionary")
        ),
        {kind: amounts.get(kind, 0) for kind in ("housing", "medical", "insurance")},
    )


def death_context(plan, household):
    self_death = (
        household.self_person.birth_year + household.self_person.death_age_scenario
        if household.self_person.death_age_scenario is not None
        else None
    )
    spouse_death = (
        household.spouse.birth_year + household.spouse.death_age_scenario
        if household.spouse and household.spouse.death_age_scenario is not None
        else None
    )
    order = plan.living.death_order
    if order != "p2":
        if not household.spouse or self_death is None or spouse_death is None:
            raise HTTPException(
                422,
                "사망 순서 시나리오는 P2 가구에 본인·배우자 사망 나이를 입력한 뒤 선택하세요.",
            )
        if (
            order == "self_first"
            and self_death >= spouse_death
            or order == "spouse_first"
            and spouse_death >= self_death
            or order == "simultaneous"
            and self_death != spouse_death
        ):
            raise HTTPException(
                422,
                "선택한 사망 순서와 P2의 사망 연도가 다릅니다. 가구 원본은 P2에서 수정하세요.",
            )
    return self_death, spouse_death


def curve_factor(living, age, base_age):
    if living.shape == "flat":
        return Decimal(1)
    if any(
        v is None
        for v in (
            living.slow_age,
            living.late_age,
            living.slow_change_bps,
            living.late_change_bps,
        )
    ):
        return None

    def powers(a):
        return max(0, min(a, living.late_age) - living.slow_age), max(
            0, a - living.late_age
        )

    slow, late = powers(age)
    base_slow, base_late = powers(base_age)
    return (1 + Decimal(living.slow_change_bps) / 10000) ** (slow - base_slow) * (
        1 + Decimal(living.late_change_bps) / 10000
    ) ** (late - base_late)


def survivor_factor(living, household, year, deaths):
    self_dead = deaths[0] is not None and year >= deaths[0]
    spouse_dead = (
        household.spouse is not None and deaths[1] is not None and year >= deaths[1]
    )
    if not household.spouse:
        return Decimal(0) if self_dead else Decimal(1)
    if self_dead and spouse_dead:
        return Decimal(0)
    if self_dead or spouse_dead:
        return (
            None
            if living.survivor_ratio_bps is None
            else Decimal(living.survivor_ratio_bps) / 10000
        )
    return Decimal(1)


def bounded(value):
    if value is not None and (value < 0 or value > SAFE):
        raise HTTPException(
            422,
            "지출 산출액이 정확한 정수 상한을 넘습니다. 금액·기간·상승률을 줄이세요.",
        )
    return value


def evaluate_spending(plan, household, workspace=None):
    inflation = (
        plan.inflation_override_bps
        if plan.inflation_override_bps is not None
        else plan.assumption_set.inflation_bps
    )
    if inflation < 0:
        raise HTTPException(
            422,
            "P3 지출 곡선은 음수 물가를 지원하지 않습니다. 원본 가정은 보존하고 override를 명시하세요.",
        )
    validate_spending_links(plan, household, workspace)
    total, essential, included = living_amounts(plan.living)
    deaths = death_context(plan, household)
    start = household.as_of.year
    base_age = household.self_person.retirement_age
    core_essential = (
        None
        if essential is None or any(v is None for v in included.values())
        else essential - sum(included.values())
    )
    discretionary = None if total is None or essential is None else total - essential
    if plan.living.mode == "items":
        core = [
            i
            for i in plan.living.items
            if i.kind
            not in (
                "housing",
                "medical",
                "insurance",
                "travel",
                "leisure",
                "other_discretionary",
            )
        ]
        optional = [
            i
            for i in plan.living.items
            if i.kind in ("travel", "leisure", "other_discretionary")
        ]
        core_essential = (
            None
            if not plan.living.items or any(i.monthly_krw is None for i in core)
            else sum(i.monthly_krw for i in core)
        )
        discretionary = (
            None
            if not plan.living.items or any(i.monthly_krw is None for i in optional)
            else sum(i.monthly_krw for i in optional)
        )
    scenarios = []
    longest = max(
        p.birth_year + max(p.end_age, 100)
        for p in (household.self_person, household.spouse)
        if p
    )
    debt = project_debts(plan, household, workspace, longest)
    for end_override in (None, 90, 95, 100):
        end = max(
            p.birth_year + (end_override if end_override is not None else p.end_age)
            for p in (household.self_person, household.spouse)
            if p
        )
        if end > 9999 or end - start > 120:
            raise HTTPException(422, "지출 타임라인은 120년·9999년 이내여야 합니다.")
        rows = []
        for year in range(start, end + 1):
            age = year - household.self_person.birth_year
            months = 12 - household.as_of.month + 1 if year == start else 12
            factor = curve_factor(plan.living, max(age, base_age), base_age)
            survivors = survivor_factor(plan.living, household, year, deaths)
            inflation_factor = (1 + Decimal(inflation) / 10000) ** (year - start)
            components = {}
            for key, value in [
                ("living_essential", core_essential),
                ("living_discretionary", discretionary),
            ]:
                components[key] = (
                    0
                    if survivors == 0
                    else None
                    if value is None or factor is None or survivors is None
                    else bounded(
                        round_won(
                            Decimal(value)
                            * months
                            * factor
                            * survivors
                            * inflation_factor
                        )
                    )
                )
            components.update(
                health_costs(
                    plan, household, year, months, deaths, survivors, inflation
                )
            )
            housing, opportunity = housing_cost(
                plan, household, workspace, year, months, inflation_factor
            )
            debt_year = debt["years"][year]
            routed = (
                plan.housing.loan_liability_id
                if plan.housing.enabled
                and plan.housing.mode == "jeonse"
                and plan.housing.jeonse_cost == "loan_interest"
                else None
            )
            routed_interest = (
                debt_year["by_id"][str(routed)]["interest"] if routed is not None else 0
            )
            if routed is not None:
                housing = (
                    None
                    if housing is None or routed_interest is None
                    else bounded(housing + routed_interest)
                )
            components["housing"] = housing
            components["debt_principal"] = debt_year["principal"]
            components["debt_fees"] = debt_year["fees"]
            other_interest = [
                cost["interest"]
                for ident, cost in debt_year["by_id"].items()
                if ident != str(routed)
            ]
            components["debt_interest"] = (
                None if any(v is None for v in other_interest) else sum(other_interest)
            )
            components.update(
                family_costs(plan, household, year, months, inflation_factor, survivors)
            )
            missing = [key for key, value in components.items() if value is None]
            known = sum(value for value in components.values() if value is not None)
            nominal = None if missing else bounded(known)
            real = {
                key: None
                if value is None
                else bounded(round_won(Decimal(value) / inflation_factor))
                for key, value in components.items()
            }
            real_total = None if missing else bounded(sum(real.values()))
            real_discretionary = real["living_discretionary"]
            nominal_discretionary = components["living_discretionary"]
            rows.append(
                {
                    "year": year,
                    "months_included": months,
                    "self_age": age,
                    "spouse_age": year - household.spouse.birth_year
                    if household.spouse
                    else None,
                    "stage": "flat"
                    if plan.living.shape == "flat"
                    else "unknown"
                    if factor is None
                    else "go_go"
                    if age < plan.living.slow_age
                    else "slow_go"
                    if age < plan.living.late_age
                    else "no_go",
                    "retired": age >= base_age,
                    "nominal_components_krw": components,
                    "real_components_krw": real,
                    "missing_components": missing,
                    "known_nominal_krw": bounded(known),
                    "real_essential_krw": None
                    if missing
                    else real_total - real_discretionary,
                    "real_discretionary_krw": real_discretionary,
                    "nominal_essential_krw": None
                    if missing
                    else nominal - nominal_discretionary,
                    "nominal_discretionary_krw": nominal_discretionary,
                    "total_real_krw": real_total,
                    "total_nominal_krw": nominal,
                    "housing_opportunity_cost_krw": opportunity,
                    "total_economic_cost_krw": None
                    if nominal is None or opportunity is None
                    else bounded(nominal + opportunity),
                    "survivor_factor": float(survivors)
                    if survivors is not None
                    else None,
                }
            )
        scenarios.append(
            {
                "end_age_override": end_override,
                "household_owner": "P2",
                "end_year": end,
                "rows": rows,
                "legacy_goal": legacy_goal(plan, household, workspace, end, inflation),
                "emergency": emergency_summary(
                    plan, household, workspace, rows, inflation
                ),
            }
        )
    return {
        "version": 1,
        "as_of": household.as_of,
        "income_revision": plan.income_revision,
        "workspace_revision": plan.workspace_revision,
        "inflation": {
            "effective_bps": inflation,
            "source": "P3_explicit_override"
            if plan.inflation_override_bps is not None
            else "P1_assumption_snapshot",
            "assumption_version": plan.assumption_set.version,
            "original_bps": plan.assumption_set.inflation_bps,
            "p2_saved_bps": household.inflation_bps,
            "p2_combined_override_bps": inflation,
        },
        "scenarios": scenarios,
        "included_components": [
            "living_essential",
            "living_discretionary",
            "medical",
            "care",
            "insurance",
            "housing",
            "child_support",
            "events",
            "debt_principal",
            "debt_interest",
            "debt_fees",
        ],
        "execution_ownership": {
            "spending": "P3",
            "asset_depletion": "P4",
            "opportunity_cost": "noncash_do_not_withdraw",
            "housing_income": "P2_reference_only",
            "debt_principal_interest": "P3_schedule"
            if plan.debts.enabled
            else "P4_external",
            "excluded_debt_ids": plan.debts.excluded_ids,
            "disable_P1_initial_debt_reserve": plan.debts.enabled,
            "housing_debt_interest_routed_id": plan.housing.loan_liability_id
            if plan.housing.enabled
            and plan.housing.mode == "jeonse"
            and plan.housing.jeonse_cost == "loan_interest"
            else None,
            "deposit_principal": "P1_asset_only_not_spending",
            "legacy_goal": "P4_terminal_constraint",
        },
        "household": household.model_dump(mode="json", exclude={"streams"}),
        "warnings": [
            "기준일 월을 포함한 남은 월만 첫 연도에 반영합니다. 물가·나이는 연도 단위 근사입니다.",
            "의료·요양·주거·보험료로 분리 지정한 초기 생활비는 기본 곡선에서 뺍니다. 해당 모형을 끄면 그 부분은 지출에서 제외됩니다.",
        ],
        "unknown_living": total is None or essential is None,
        "p4_success_probability": None,
        "housing_reference": housing_reference(plan, household, workspace),
        "debt_summary": {key: value for key, value in debt.items() if key != "years"},
        "gift_review": {
            "enabled": plan.gift_review_enabled,
            "status": "needs_rule" if plan.gift_review_enabled else "disabled",
            "taxable_amount_krw": None,
            "rules": [
                retirement_parameters("gift_tax", year)
                for year in sorted(
                    {event.year for event in plan.events if event.enabled}
                )
            ]
            if plan.gift_review_enabled
            else [],
            "note": "지원 목적·증여 해당 여부·기간 합산은 검증된 규칙과 정밀 입력 없이는 확정하지 않습니다.",
        },
        "event_timing_warning": "목돈이 은퇴 직전·초기와 겹치면 순서 리스크와 결합할 수 있습니다. 성공확률은 P4 범위입니다.",
        "mortality_weighting": "P4_advanced_only",
    }


def person_for(household, owner):
    return household.self_person if owner in ("self", "household") else household.spouse


def alive(household, owner, year):
    person = person_for(household, owner)
    return person is not None and (
        person.death_age_scenario is None
        or year < person.birth_year + person.death_age_scenario
    )


def health_costs(plan, household, year, months, deaths, survivors, inflation):
    health = plan.health
    result = {"medical": 0, "care": 0, "insurance": 0}
    medical_growth = (
        None
        if health.medical_spread_bps is None
        else (1 + Decimal(inflation + health.medical_spread_bps) / 10000)
        ** (year - household.as_of.year)
    )
    if health.enabled:
        medical = Decimal(0)
        if survivors == 0:
            medical = Decimal(0)
        elif not health.bands or medical_growth is None:
            medical = None
        else:
            owners = set(b.person for b in health.bands)
            for owner in owners:
                if owner == "household":
                    if survivors == 0:
                        continue
                    multiplier = survivors
                elif not alive(household, owner, year):
                    continue
                else:
                    multiplier = Decimal(1)
                person = person_for(household, owner)
                band = next(
                    (
                        b
                        for b in health.bands
                        if b.person == owner
                        and b.from_age <= year - person.birth_year <= b.until_age
                    ),
                    None,
                )
                if band is None or band.monthly_krw is None or multiplier is None:
                    medical = None
                    break
                medical += (
                    Decimal(band.monthly_krw) * months * multiplier * medical_growth
                )
        result["medical"] = None if medical is None else bounded(round_won(medical))
    for event in health.care_events:
        if not event.enabled or not alive(household, event.person, year):
            continue
        if event.start_age is None or event.duration_months is None:
            result["care"] = None
            continue
        person = person_for(household, event.person)
        first = (person.birth_year + event.start_age) * 12
        last = first + event.duration_months
        window_start = year * 12 + (
            household.as_of.month - 1 if year == household.as_of.year else 0
        )
        used = max(0, min((year + 1) * 12, last) - max(window_start, first))
        if not used:
            continue
        if (
            event.monthly_copay_krw is None
            or event.monthly_noncovered_krw is None
            or medical_growth is None
        ):
            result["care"] = None
        elif result["care"] is not None:
            result["care"] += bounded(
                round_won(
                    Decimal(event.monthly_copay_krw + event.monthly_noncovered_krw)
                    * used
                    * medical_growth
                )
            )
    for premium in health.premiums:
        if (
            not premium.enabled
            or not alive(household, premium.person, year)
            or year < premium.from_year
            or premium.until_year is not None
            and year > premium.until_year
        ):
            continue
        if premium.monthly_krw is None:
            result["insurance"] = None
        elif result["insurance"] is not None:
            growth = (
                (1 + Decimal(inflation) / 10000) ** (year - household.as_of.year)
                if premium.indexed
                else Decimal(1)
            )
            result["insurance"] += bounded(
                round_won(Decimal(premium.monthly_krw) * months * growth)
            )
    return result


def housing_reference(plan, household, workspace):
    h = plan.housing
    assets = {a.id: a for a in workspace.assets} if workspace else {}
    streams = {s.id: s for s in household.streams}
    deposit = assets.get(h.deposit_asset_id)
    return {
        "mode": h.mode,
        "enabled": h.enabled,
        "home_asset_id": h.home_asset_id,
        "deposit_asset_id": h.deposit_asset_id,
        "deposit_krw": deposit.value_krw() if deposit else h.deposit_krw,
        "deposit_return_year": h.deposit_return_year,
        "deposit_return_liability_id": h.deposit_return_liability_id,
        "added_assets_krw": 0,
        "deposit_return_execution": "P4_unlock_existing_P1_asset_only",
        "deposit_return_risk": "보증금 반환 시점·금액·회수 가능성을 보장하지 않습니다.",
        "housing_income_stream_id": h.housing_income_stream_id,
        "housing_income_owner": "P2",
        "housing_monthly_income_krw": streams[h.housing_income_stream_id].monthly_krw
        if h.housing_income_stream_id in streams
        else None,
        "downsizing_year": h.downsizing_year,
        "gross_delta_krw": h.downsizing_gross_delta_krw,
        "after_tax_delta_krw": None,
        "tax_status": "needs_rule",
        "downsizing_execution": "P4_event_only",
        "replacement_annual_cost_krw": h.replacement_annual_cost_krw,
    }


def housing_cost(plan, household, workspace, year, months, inflation_factor):
    h = plan.housing
    if not h.enabled or h.mode == "none":
        return 0, 0
    if (
        h.mode in ("rent", "jeonse")
        and h.deposit_return_year is not None
        and year > h.deposit_return_year
    ):
        return (
            None
            if h.replacement_annual_cost_krw is None
            else bounded(
                round_won(
                    Decimal(h.replacement_annual_cost_krw)
                    * months
                    / 12
                    * inflation_factor
                )
            )
        ), 0
    if h.downsizing_year is not None and year >= h.downsizing_year:
        return (
            None
            if h.replacement_annual_cost_krw is None
            else bounded(
                round_won(
                    Decimal(h.replacement_annual_cost_krw)
                    * months
                    / 12
                    * inflation_factor
                )
            )
        ), 0
    if h.mode == "own":
        values = [
            h.annual_property_tax_krw,
            h.annual_comprehensive_tax_krw,
            h.monthly_management_krw,
            h.annual_repairs_krw,
        ]
        if any(v is None for v in values):
            return None, 0
        return bounded(
            round_won(
                (
                    Decimal(
                        h.annual_property_tax_krw
                        + h.annual_comprehensive_tax_krw
                        + h.annual_repairs_krw
                    )
                    * months
                    / 12
                    + Decimal(h.monthly_management_krw) * months
                )
                * inflation_factor
            )
        ), 0
    management = (
        None
        if h.monthly_management_krw is None
        else bounded(
            round_won(Decimal(h.monthly_management_krw) * months * inflation_factor)
        )
    )
    if h.mode == "rent":
        return (
            None
            if management is None or h.monthly_rent_krw is None
            else bounded(
                management
                + round_won(Decimal(h.monthly_rent_krw) * months * inflation_factor)
            )
        ), 0
    if h.jeonse_cost == "loan_interest":
        return (
            management,
            0,
        )  # P3 debt schedule supplies the linked interest in stage 3.
    assets = {a.id: a for a in workspace.assets} if workspace else {}
    deposit = (
        assets[h.deposit_asset_id].value_krw()
        if h.deposit_asset_id in assets
        else h.deposit_krw
    )
    opportunity = (
        None
        if deposit is None or h.opportunity_rate_bps is None
        else bounded(
            round_won(Decimal(deposit) * h.opportunity_rate_bps * months / 120000)
        )
    )
    return management, opportunity


def source_rows(db, cfg, owner, lock=False):
    suffix = " FOR SHARE" if lock else ""
    income = db.execute(
        "SELECT revision,document FROM wealthlens.income_plans WHERE owner_id=%s"
        + suffix,
        (owner,),
    ).fetchone()
    workspace = db.execute(
        "SELECT revision,document FROM wealthlens.workspaces WHERE owner_id=%s"
        + suffix,
        (owner,),
    ).fetchone()
    return income, open_row(cfg, owner, workspace)


def parse_sources(rows):
    income, workspace = rows
    if not income:
        raise HTTPException(409, "P2 가구·소득원 계획을 먼저 저장하세요.")
    try:
        household = IncomePlan.model_validate(income["document"])
        if workspace and workspace["document"].get("version") != 2:
            raise ValueError("v2 required")
        book = WorkspaceV2.model_validate(workspace["document"]) if workspace else None
    except (ValueError, ValidationError):
        raise HTTPException(
            409,
            "P2 가구 또는 P1 v2 장부를 읽을 수 없습니다. 해당 탭에서 원본을 복구하세요.",
        ) from None
    return (
        household,
        book,
        income["revision"],
        workspace["revision"] if workspace else None,
    )


def assert_sources(plan, source):
    if plan.income_revision != source[2] or plan.workspace_revision != source[3]:
        raise HTTPException(
            409, "가구·장부 입력 변경됨: 원본 리비전을 다시 연결하고 미리보기 하세요."
        )


class Update(Input):
    revision: UUID | None
    plan: SpendingPlan


@router.get("/options")
def options(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        source = parse_sources(source_rows(db, cfg, owner))
    catalog = read_catalog()
    return {
        "household": source[0],
        "workspace": source[1],
        "income_revision": source[2],
        "workspace_revision": source[3],
        "assumption_set": default_set(),
        "proposals": catalog["proposals"],
        "catalog_status": catalog["status"],
    }


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision,document FROM wealthlens.spending_plans WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    if not row:
        return {"revision": None, "plan": None}
    try:
        plan = SpendingPlan.model_validate(row["document"])
    except ValidationError:
        raise HTTPException(
            409, "저장 지출 문서를 읽을 수 없습니다. 원본 내보내기로 보존하세요."
        ) from None
    return {"revision": row["revision"], "plan": plan}


@router.post("/preview")
def preview(data: SpendingPlan, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        source = parse_sources(source_rows(db, cfg, owner))
    assert_sources(data, source)
    return {"plan": data, "analysis": evaluate_spending(data, source[0], source[1])}


@router.put("")
def save(data: Update, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        source = parse_sources(source_rows(db, cfg, owner, True))
        assert_sources(data.plan, source)
        existing = db.execute(
            "SELECT revision,document FROM wealthlens.spending_plans WHERE owner_id=%s FOR UPDATE",
            (owner,),
        ).fetchone()
        if existing and (
            type(existing["document"].get("version")) is not int
            or existing["document"].get("version") != 1
        ):
            raise HTTPException(
                409, "지원하지 않는 지출 문서는 덮어쓸 수 없습니다. 원본을 보존하세요."
            )
        validate_spending_links(data.plan, source[0], source[1])
        document = Jsonb(data.plan.model_dump(mode="json"))
        if data.revision is None:
            row = db.execute(
                "INSERT INTO wealthlens.spending_plans(owner_id,document) VALUES(%s,%s) ON CONFLICT(owner_id) DO NOTHING RETURNING revision,document",
                (owner, document),
            ).fetchone()
        else:
            row = db.execute(
                "UPDATE wealthlens.spending_plans SET document=%s,revision=gen_random_uuid(),updated_at=now() WHERE owner_id=%s AND revision=%s RETURNING revision,document",
                (document, owner, data.revision),
            ).fetchone()
    if not row:
        raise HTTPException(
            409, "지출 저장본이 변경됐습니다. 초안을 내보내고 다시 읽어 비교하세요."
        )
    return {"revision": row["revision"], "plan": row["document"]}


def validate_spending_links(plan, household, workspace):
    death_context(plan, household)
    for item in [*plan.health.bands, *plan.health.care_events, *plan.health.premiums]:
        if item.person == "spouse" and household.spouse is None:
            raise HTTPException(
                422, "배우자 의료·요양·보험료에는 P2 배우자 가구 정보가 필요합니다."
            )
    children = {child.id for child in plan.children}
    ids = (
        [child.id for child in plan.children]
        + [event.id for event in plan.events]
        + [payment.id for payment in plan.debts.extra_payments]
    )
    if len(ids) != len(set(ids)):
        raise HTTPException(422, "자녀·이벤트·조기상환 ID가 중복됩니다.")
    debts = {d.id: d for d in workspace.liabilities} if workspace else {}
    if any(ident not in debts for ident in plan.debts.excluded_ids) or len(
        set(plan.debts.excluded_ids)
    ) != len(plan.debts.excluded_ids):
        raise HTTPException(422, "제외할 부채는 현재 사용자의 P1 부채여야 합니다.")
    max_end = max(
        p.birth_year + max(p.end_age, 100)
        for p in (household.self_person, household.spouse)
        if p
    )
    for event in plan.events:
        if event.child_id is not None and event.child_id not in children:
            raise HTTPException(422, "목돈 이벤트의 자녀 연결을 확인하세요.")
        if event.enabled and not (household.as_of.year, household.as_of.month) <= (
            event.year,
            event.month,
        ) <= (max_end, 12):
            raise HTTPException(
                422, "목돈 이벤트는 기준일 월 이후 분석 범위 안에 입력하세요."
            )
    for event in plan.debts.extra_payments:
        if (
            not plan.debts.enabled
            or event.liability_id not in debts
            or event.liability_id in plan.debts.excluded_ids
        ):
            raise HTTPException(
                422, "조기상환은 P3에서 계산하는 현재 사용자의 부채에 연결하세요."
            )
        if (
            not (household.as_of.year, household.as_of.month)
            <= (event.year, event.month)
            <= (max_end, 12)
        ):
            raise HTTPException(
                422, "조기상환 시점은 기준일 이후 분석 범위 안이어야 합니다."
            )
    if (
        plan.debts.enabled
        and workspace
        and any(
            d.balance_krw > 0 and d.id not in plan.debts.excluded_ids
            for d in workspace.liabilities
        )
        and workspace.as_of != household.as_of
    ):
        raise HTTPException(
            422,
            "부채 일정은 P1 장부와 P2 가구 기준일을 맞춰야 합니다. 또는 P3 부채를 끄고 P4 외부 경로로 명시하세요.",
        )
    h = plan.housing
    if (
        h.enabled
        and h.mode == "jeonse"
        and h.jeonse_cost == "loan_interest"
        and (not plan.debts.enabled or h.loan_liability_id in plan.debts.excluded_ids)
    ):
        raise HTTPException(
            422, "전세 이자 경로는 연결 부채를 P3 일정에 포함해야 합니다."
        )
    if h.enabled and h.downsizing_year is not None and h.mode != "own":
        raise HTTPException(422, "다운사이징 계획은 자가 주거에만 지정하세요.")
    if not h.enabled:
        return
    assets = {a.id: a for a in workspace.assets} if workspace else {}
    debts = {d.id: d for d in workspace.liabilities} if workspace else {}
    if h.mode == "own":
        home = assets.get(h.home_asset_id)
        if home is None or home.asset_class != "real_estate_primary":
            raise HTTPException(422, "현재 사용자의 P1 자가 주택을 연결하세요.")
        if plan.living.included_housing_is_rent and (
            plan.living.included_housing_krw
            or any(i.kind == "housing" and i.monthly_krw for i in plan.living.items)
        ):
            raise HTTPException(
                422,
                "자가 주거에 초기 생활비의 임대료를 중복 포함할 수 없습니다. 임대료 여부와 분리 금액을 확인하세요.",
            )
    if h.deposit_asset_id is not None:
        deposit = assets.get(h.deposit_asset_id)
        if deposit is None or deposit.asset_class in (
            "real_estate_primary",
            "real_estate_investment",
        ):
            raise HTTPException(
                422, "보증금은 부동산 시가가 아닌 별도 반환 자산에 연결하세요."
            )
        if h.deposit_krw is not None and deposit.value_krw() != h.deposit_krw:
            raise HTTPException(
                422,
                "보증금 입력과 P1 연결 자산의 평가액이 다릅니다. 같은 돈을 두 번 입력하지 마세요.",
            )
    for ident in (h.loan_liability_id, h.deposit_return_liability_id):
        if ident is not None and ident not in debts:
            raise HTTPException(422, "현재 사용자의 P1 부채를 연결하세요.")
    if (
        h.enabled
        and h.mode == "jeonse"
        and h.jeonse_cost == "loan_interest"
        and h.loan_liability_id is None
    ):
        raise HTTPException(422, "전세대출 이자 방식은 P1 대출 연결이 필요합니다.")
    if h.housing_income_stream_id is not None:
        income = next(
            (
                s
                for s in household.streams
                if s.id == h.housing_income_stream_id
                and s.kind == "housing"
                and s.enabled
                and s.eligibility != "not_applicable"
            ),
            None,
        )
        if income is None or income.linked_home_asset_id != h.home_asset_id:
            raise HTTPException(
                422, "같은 주택에 연결된 현재 사용자의 P2 주택연금 수령권을 참조하세요."
            )
    max_end = max(
        p.birth_year + max(p.end_age, 100)
        for p in (household.self_person, household.spouse)
        if p
    )
    for when in (h.downsizing_year, h.deposit_return_year):
        if when is not None and not household.as_of.year <= when <= max_end:
            raise HTTPException(
                422, "주거 사건 연도는 분석 시나리오 범위 안이어야 합니다."
            )
    if (
        h.enabled
        and h.mode == "jeonse"
        and h.jeonse_cost == "opportunity"
        and h.deposit_asset_id is not None
        and workspace
        and workspace.as_of != household.as_of
    ):
        raise HTTPException(422, "보증금 기회비용은 P1·P2 기준일을 맞춘 뒤 계산하세요.")


@router.get("/export")
def export(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision,document FROM wealthlens.spending_plans WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    return {
        "revision": row["revision"] if row else None,
        "plan": row["document"] if row else None,
        "metadata": {
            "schema_version": row["document"].get("version") if row else 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "app_version": "0.1.0",
        },
    }


def empty_debt_year():
    return {"principal": 0, "interest": 0, "fees": 0, "by_id": {}}


def add_nullable(left, right):
    return None if left is None or right is None else bounded(left + right)


def project_debts(plan, household, workspace, last_year, include_monthly=False):
    start = household.as_of
    years = {year: empty_debt_year() for year in range(start.year, last_year + 1)}
    settings = plan.debts
    selected = (
        [d for d in workspace.liabilities if d.id not in settings.excluded_ids]
        if workspace and settings.enabled
        else []
    )
    retire_year = (
        household.self_person.birth_year + household.self_person.retirement_age
    )
    can_retire_project = (
        retire_year > start.year or retire_year == start.year and start.month == 1
    )
    retirement_balance = 0 if can_retire_project else None
    warnings = []
    monthly_balances = {}
    monthly_costs = {}
    summaries = []
    for debt in selected:
        ident = str(debt.id)
        balance = debt.balance_krw
        maturity = (
            debt.maturity.year * 12 + debt.maturity.month - 1 if debt.maturity else None
        )
        method = debt.repayment_method
        known = (
            (method != "unknown" or settings.fixed_payment_for_unknown)
            and (debt.rate_type == "fixed" or settings.variable_rate_fixed_assumption)
            and (
                method not in ("bullet", "interest_only")
                or settings.interest_only_bullet_monthly_assumption
            )
            and (
                maturity is None
                or maturity >= start.year * 12 + start.month - 1
                or settings.settle_overdue_at_start
            )
        )
        if balance == 0:
            known = True
        if (
            known
            and balance
            and method in ("bullet", "interest_only")
            and debt.monthly_payment_krw
            != round_won(Decimal(balance) * debt.annual_rate_bps / 120000)
        ):
            warnings.append(
                ident
                + ": P1 월상환액과 단순 이자가 다릅니다. 명시 선택한 월 이자·만기 원금 모형이 우선합니다."
            )
        if method == "unknown":
            method = "annuity"
        principal_step = (
            debt.monthly_payment_krw
            - round_won(Decimal(balance) * debt.annual_rate_bps / 120000)
            if method == "principal"
            else None
        )
        if known and balance and method == "principal" and principal_step <= 0:
            raise HTTPException(
                422,
                "원금균등은 기준 첫 월 총상환액이 이자보다 커야 합니다. P1 월 상환액을 확인하세요.",
            )
        if not known:
            if can_retire_project:
                retirement_balance = None
            for year in years:
                years[year]["by_id"][ident] = {
                    "principal": None,
                    "interest": None,
                    "fees": None,
                    "ending_balance": None,
                    "accrued_interest": None,
                }
            warnings.append(
                ident + ": 상환방식·변동금리·이자 지급·만기 경과 가정 확인 필요"
            )
            summaries.append(
                {
                    "id": debt.id,
                    "status": "needs_input",
                    "initial_balance_krw": balance,
                    "ending_balance_krw": None,
                }
            )
            continue
        if can_retire_project and retire_year == start.year:
            retirement_balance = add_nullable(retirement_balance, balance)
        negative = False
        for year in years:
            cost = {
                "principal": 0,
                "interest": 0,
                "fees": 0,
                "ending_balance": balance,
                "accrued_interest": 0,
            }
            for month in range(start.month if year == start.year else 1, 13):
                if (
                    can_retire_project
                    and year == retire_year
                    and month == 1
                    and year != start.year
                ):
                    retirement_balance = add_nullable(retirement_balance, balance)
                if not balance:
                    continue
                previous_costs = {key: cost[key] for key in ("principal", "interest", "fees")}
                interest = round_won(Decimal(balance) * debt.annual_rate_bps / 120000)
                cost["accrued_interest"] += interest
                if maturity is not None and year * 12 + month - 1 >= maturity:
                    principal = balance
                    paid_interest = interest
                    balance = 0
                elif method in ("bullet", "interest_only"):
                    principal = 0
                    paid_interest = interest
                elif method == "principal":
                    principal = min(balance, principal_step)
                    paid_interest = interest
                    balance -= principal
                else:
                    cash = min(debt.monthly_payment_krw, balance + interest)
                    paid_interest = min(cash, interest)
                    principal = max(0, cash - interest)
                    unpaid = interest - paid_interest
                    balance = balance - principal + unpaid
                    negative = negative or unpaid > 0
                cost["principal"] += principal
                cost["interest"] += paid_interest
                for extra in settings.extra_payments:
                    if (
                        extra.liability_id != debt.id
                        or extra.year != year
                        or extra.month != month
                    ):
                        continue
                    applied = min(balance, extra.amount_krw)
                    balance -= applied
                    cost["principal"] += applied
                    fee = (
                        None
                        if applied and debt.prepayment_fee_bps is None
                        else round_won(
                            Decimal(applied) * (debt.prepayment_fee_bps or 0) / 10000
                        )
                    )
                    cost["fees"] = add_nullable(cost["fees"], fee)
                bounded(balance)
                if include_monthly:
                    key = year * 12 + month - 1
                    monthly_balances[key] = monthly_balances.get(key, 0) + balance
                    entry = monthly_costs.setdefault(key, {name: 0 for name in ("principal", "interest", "fees")})
                    for name in entry:
                        entry[name] = add_nullable(entry[name], None if cost[name] is None or previous_costs[name] is None else cost[name] - previous_costs[name])
            cost["ending_balance"] = balance
            years[year]["by_id"][ident] = cost
        if negative:
            warnings.append(
                ident
                + ": 월 납입액보다 이자가 커 미지급 이자가 잔액에 더해지는 고정 입력 시나리오"
            )
        summaries.append(
            {
                "id": debt.id,
                "status": "projected",
                "initial_balance_krw": debt.balance_krw,
                "ending_balance_krw": balance,
                "method": method,
            }
        )
    for values in years.values():
        for cost in values["by_id"].values():
            for key in ("principal", "interest", "fees"):
                values[key] = add_nullable(values[key], cost[key])
    return {
        "years": years,
        **({"monthly_balances": monthly_balances, "monthly_costs": monthly_costs} if include_monthly else {}),
        "owner": "P3_schedule" if settings.enabled else "P4_external",
        "retirement_year": retire_year,
        "retirement_balance_krw": retirement_balance if settings.enabled else None,
        "retirement_balance_status": "projection"
        if can_retire_project and settings.enabled
        else "historical_or_external_unknown",
        "current_balance_krw": sum(d.balance_krw for d in selected),
        "debts": summaries,
        "warnings": warnings,
        "timing": "기준일 월 포함, 월 정규 상환 후 조기상환, 이자만/만기일시는 명시 선택한 월 이자 지급 가정",
    }


def family_costs(plan, household, year, months, inflation_factor, survivors):
    regular = 0
    events = 0
    for child in plan.children:
        if not child.regular_support_enabled:
            continue
        if child.from_year is None or child.until_year is None:
            regular = None
        elif child.from_year <= year <= child.until_year:
            amount = (
                None
                if child.monthly_support_krw is None
                else round_won(
                    Decimal(child.monthly_support_krw)
                    * months
                    * (inflation_factor if child.indexed else 1)
                )
            )
            regular = add_nullable(regular, amount)
    if survivors == 0:
        regular = 0
    for event in plan.events:
        if event.enabled and event.year == year:
            amount = (
                None
                if event.amount_krw is None
                else round_won(
                    Decimal(event.amount_krw)
                    * (inflation_factor if event.indexed else 1)
                )
            )
            events = add_nullable(events, amount)
    return {"child_support": regular, "events": events}


def legacy_goal(plan, household, workspace, end_year, inflation):
    goal = plan.legacy
    target = None
    if goal.mode == "zero":
        target = 0
    elif goal.mode == "amount":
        target = goal.amount_krw
    elif (
        goal.percent_basis == "current_net_worth"
        and workspace
        and workspace.as_of == household.as_of
        and goal.percentage_bps is not None
    ):
        values = [
            asset.value_krw()
            for asset in workspace.assets
            if asset.asset_class != "insurance_surrender"
            or asset.details.include_in_net_worth
        ]
        if all(value is not None for value in values):
            net = sum(values) - sum(debt.balance_krw for debt in workspace.liabilities)
            if net >= 0:
                target = round_won(Decimal(net) * goal.percentage_bps / 10000)
    nominal = (
        None
        if target is None
        else bounded(
            round_won(
                Decimal(target)
                * (1 + Decimal(inflation) / 10000) ** (end_year - household.as_of.year)
            )
        )
    )
    rule = (
        retirement_parameters("estate_tax", end_year)
        if goal.tax_review_enabled
        else None
    )
    return {
        "mode": goal.mode,
        "basis": goal.percent_basis,
        "current_net_worth_basis_includes_primary_home": True,
        "percentage_bps": goal.percentage_bps,
        "target_real_krw": target,
        "target_nominal_krw": nominal,
        "end_year": end_year,
        "heirs": {
            "spouse_bps": goal.spouse_bps,
            "children_bps": goal.children_bps,
            "others_bps": goal.others_bps,
        },
        "execution": "P4_terminal_constraint",
        "tax_status": "needs_rule" if goal.tax_review_enabled else "disabled",
        "tax_rule": rule,
        "estimated_tax_krw": None,
        "estate_tax_liquidity_krw": None,
        "survivor_income_owner": "P2",
        "tax_note": "미확인 공제·세율·개정안을 확정하지 않습니다. 과세 대상·공제 적격·납부 유동성은 별도 검증이 필요합니다.",
    }


def emergency_summary(plan, household, workspace, rows, inflation):
    source = (
        "user_override"
        if plan.emergency.current_cash_krw is not None
        else "P1_emergency_buckets_only"
    )
    current = plan.emergency.current_cash_krw
    ids = []
    tagged_usable = None
    restricted = None
    if workspace and workspace.as_of == household.as_of:
        from .ledger_analysis import liquidity

        buckets = {b.id: b for b in workspace.buckets if b.purpose == "emergency"}
        accounts = {a.id: a for a in workspace.accounts}
        contracts = {c.asset_id: c for c in workspace.deposits}
        assets = [a for a in workspace.assets if a.bucket_id in buckets]
        usable = []
        locked = []
        for asset in assets:
            level, _ = liquidity(
                asset,
                accounts[asset.account_id],
                buckets[asset.bucket_id],
                contracts.get(asset.id),
                household.as_of,
            )
            value = asset.value_krw()
            (
                usable
                if level in ("L0", "L1")
                and asset.asset_class
                not in (
                    "real_estate_primary",
                    "real_estate_investment",
                    "insurance_surrender",
                    "unclassified",
                )
                else locked
            ).append(value)
        tagged_usable = sum(usable) if all(v is not None for v in usable) else None
        restricted = sum(locked) if all(v is not None for v in locked) else None
        ids = [a.id for a in assets]
        if current is None:
            current = tagged_usable
    retire_year = (
        household.self_person.birth_year + household.self_person.retirement_age
    )
    row = next(
        (r for r in rows if r["year"] >= max(retire_year, household.as_of.year)), None
    )
    target = None
    if row and plan.emergency.target_months is not None:
        values = [
            v
            for key, v in row["real_components_krw"].items()
            if key not in ("living_discretionary", "events")
        ]
        if all(v is not None for v in values):
            target = bounded(
                round_won(
                    Decimal(sum(values))
                    * plan.emergency.target_months
                    / row["months_included"]
                )
            )
    shortfall = None if current is None or target is None else max(0, target - current)
    return {
        "current_krw": current,
        "source": source,
        "asset_ids": ids,
        "tagged_usable_krw": tagged_usable,
        "tagged_restricted_krw": restricted,
        "manual_amount_verified": plan.emergency.current_cash_krw is None
        or plan.emergency.current_cash_krw == tagged_usable,
        "target_months": plan.emergency.target_months,
        "target_real_krw": target,
        "shortfall_real_krw": shortfall,
        "status": "unknown"
        if shortfall is None
        else "shortfall_under_assumption"
        if shortfall
        else "meets_assumed_target",
        "exclude_from_withdrawable_assets": True,
        "added_assets_krw": 0,
        "deduplicate_existing_P1_emergency_bucket": True,
        "P5_report_slot": "emergency_buffer",
        "note": "목표 개월 수는 사용자 가정이며 개인별 권장액이나 인출 실행이 아닙니다.",
    }
