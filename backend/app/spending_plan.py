"""Household spending curves. P2 owns the household; P4 owns asset depletion."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError, model_validator
from psycopg.types.json import Jsonb

from .assumptions import AssumptionSet, default_set
from .hosted_auth import Input, Owner, Config
from .income_plan import IncomePlan
from .ledger import Money, Text, BasisPoints, round_won
from .ledger_v2 import WorkspaceV2
from .tax_rules import read_catalog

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


class SpendingPlan(Input):
    version: Literal[1] = 1
    income_revision: UUID
    workspace_revision: UUID | None
    assumption_set: AssumptionSet
    inflation_override_bps: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = (
        None
    )
    living: Living = Field(default_factory=Living)
    health: Health = Field(default_factory=Health)
    housing: Housing = Field(default_factory=Housing)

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
                    None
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
            components["housing"] = housing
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
        ],
        "execution_ownership": {
            "spending": "P3",
            "asset_depletion": "P4",
            "opportunity_cost": "noncash_do_not_withdraw",
            "housing_income": "P2_reference_only",
        },
        "household": household.model_dump(mode="json", exclude={"streams"}),
        "warnings": [
            "기준일 월을 포함한 남은 월만 첫 연도에 반영합니다. 물가·나이는 연도 단위 근사입니다.",
            "의료·요양·주거·보험료로 분리 지정한 초기 생활비는 기본 곡선에서 뺍니다. 해당 모형을 끄면 그 부분은 지출에서 제외됩니다.",
        ],
        "unknown_living": total is None or essential is None,
        "p4_success_probability": None,
        "housing_reference": housing_reference(plan, household, workspace),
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
        if not health.bands or medical_growth is None:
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
        return None, 0  # P3 debt schedule supplies the linked interest in stage 3.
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


def source_rows(db, owner, lock=False):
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
    return income, workspace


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
        source = parse_sources(source_rows(db, owner))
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
        source = parse_sources(source_rows(db, owner))
    assert_sources(data, source)
    return {"plan": data, "analysis": evaluate_spending(data, source[0], source[1])}


@router.put("")
def save(data: Update, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        source = parse_sources(source_rows(db, owner, True))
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
    h = plan.housing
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
