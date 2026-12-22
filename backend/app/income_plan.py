"""Owner-scoped household income inputs and P4 constraints, never a withdrawal engine."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator, ValidationError
from psycopg.types.json import Jsonb

from .ledger_storage import open_row
from .hosted_auth import Config, Input, Owner
from .ledger import Money, BasisPoints, round_won
from .tax_rules import retirement_parameters, read_rules
from .workspace import read_workspace

router = APIRouter(prefix="/api/v1/income-plan")
Age = Annotated[int, Field(strict=True, ge=0, le=120)]
KINDS = ("national", "basic", "db", "dc", "irp", "personal", "isa", "housing", "work")
POLICY = dict(
    national="national_pension",
    basic="basic_pension",
    db="retirement_pension",
    dc="retirement_pension",
    irp="retirement_pension",
    personal="personal_pension",
    isa="isa_transfer",
    housing="housing_pension",
    work="employment_interactions",
)
BALANCE_KINDS = {"dc", "irp", "personal", "isa"}


class Person(Input):
    birth_year: Annotated[int, Field(strict=True, ge=1900, le=9999)]
    retirement_age: Age
    end_age: Annotated[int, Field(strict=True, ge=85, le=105)] = 95
    death_age_scenario: Age | None = None
    survivor_reduction_bps: BasisPoints | None = None

    @model_validator(mode="after")
    def horizon(self):
        if (
            self.retirement_age >= self.end_age
            or self.death_age_scenario is not None
            and self.death_age_scenario > self.end_age
        ):
            raise ValueError("은퇴·사망 시나리오 연령은 계획 종료 전이어야 합니다.")
        if self.death_age_scenario is not None and self.survivor_reduction_bps is None:
            raise ValueError(
                "사망 시나리오에는 가정한 사망 후 소득 감소율을 명시하세요."
            )
        return self


class IncomeStream(Input):
    id: UUID
    kind: Literal[
        "national", "basic", "db", "dc", "irp", "personal", "isa", "housing", "work"
    ]
    person: Literal["self", "spouse"] = "self"
    enabled: bool = True
    eligibility: Literal["expected", "unknown", "not_applicable"] = "unknown"
    monthly_krw: Money | None = None
    estimated: bool = False
    amount_basis: Literal["selected_start", "normal_start"] = "selected_start"
    start_age: Age | None = None
    end_age: Age | None = None
    indexed: bool = False
    timing_shift_months: Annotated[int, Field(strict=True, ge=-120, le=120)] = 0
    deferred_portion_bps: Annotated[int, Field(strict=True, ge=0, le=10000)] = 10000
    survivor_conversion: bool = False
    linked_account_id: UUID | None = None
    linked_home_asset_id: UUID | None = None
    annual_contribution_krw: Money | None = None
    annual_wage_growth_bps: (
        Annotated[int, Field(strict=True, ge=-2000, le=3000)] | None
    ) = None
    annual_return_bps: Annotated[int, Field(strict=True, ge=-2000, le=3000)] | None = (
        None
    )
    annual_target_krw: Money | None = None
    payout: Literal["annuity", "lump_sum"] = "annuity"
    lump_sum_krw: Money | None = None
    credited_basis_ratio_bps: BasisPoints | None = None
    ratio_assumption_confirmed: bool = False
    isa_pension_transfer: bool = False
    public_home_price_krw: Money | None = None
    mortgage_conditions_confirmed: bool = False
    annual_decline_bps: BasisPoints = 0
    recognized_income_monthly_krw: Money | None = None
    contribution_years: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None

    @model_validator(mode="after")
    def input_consistency(self):
        if (
            self.start_age is not None
            and self.end_age is not None
            and self.start_age > self.end_age
        ):
            raise ValueError("소득 종료 연령은 개시 연령 이후여야 합니다.")
        if self.kind in BALANCE_KINDS and (
            self.monthly_krw is not None or self.lump_sum_krw is not None
        ):
            raise ValueError(
                "DC·IRP·개인연금·ISA 잔액은 소득으로 더하지 않습니다. 수령 목표만 입력하세요."
            )
        if (
            self.credited_basis_ratio_bps is not None
            and not self.ratio_assumption_confirmed
        ):
            raise ValueError("공제 원금 비율은 명시 확인한 가정만 사용할 수 있습니다.")
        if self.kind != "national" and (
            self.timing_shift_months or self.deferred_portion_bps != 10000
        ):
            raise ValueError("조기·연기 월 조정은 국민연금에만 적용합니다.")
        return self


class IncomePlan(Input):
    @model_validator(mode="before")
    @classmethod
    def document_version(cls, value):
        if isinstance(value, dict) and (
            "version" in value
            and (type(value["version"]) is not int or value["version"] != 1)
        ):
            raise ValueError("지원하지 않는 소득원 버전입니다.")
        return value

    version: Literal[1] = 1
    as_of: date
    self_person: Person
    spouse: Person | None = None
    inflation_bps: Annotated[int, Field(strict=True, ge=0, le=1000)] = 200
    freeze_current_policy: bool = False
    streams: list[IncomeStream] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def integrity(self):
        people = [self.self_person] + ([self.spouse] if self.spouse else [])
        if any(
            p.birth_year > self.as_of.year
            or p.birth_year + p.end_age > 9999
            or self.as_of.year > p.birth_year + p.end_age
            for p in people
        ):
            raise ValueError("생년·기준연도·계획 종료 연도를 확인하세요.")
        if len({s.id for s in self.streams}) != len(self.streams):
            raise ValueError("소득원 ID가 중복됩니다.")
        exclusive = [
            (s.kind, s.person)
            for s in self.streams
            if s.enabled
            and s.eligibility != "not_applicable"
            and s.kind in ("national", "basic")
        ]
        if len(set(exclusive)) != len(exclusive):
            raise ValueError("국민·기초연금은 가구원별로 하나씩만 입력하세요.")
        links = [
            s.linked_account_id
            for s in self.streams
            if s.enabled
            and s.eligibility != "not_applicable"
            and s.linked_account_id is not None
        ]
        if len(set(links)) != len(links):
            raise ValueError(
                "같은 계좌는 하나의 수령 제약에만 연결하세요. 재원은 contribution_basis로 분리합니다."
            )
        homes = [
            s.linked_home_asset_id
            for s in self.streams
            if s.enabled and s.kind == "housing" and s.linked_home_asset_id
        ]
        if len(set(homes)) != len(homes):
            raise ValueError("동일 주택연금 수령권을 중복 입력할 수 없습니다.")
        if any(s.person == "spouse" for s in self.streams) and not self.spouse:
            raise ValueError("배우자 소득에는 배우자 생년이 필요합니다.")
        return self


def validate_links(plan, workspace):
    accounts = (
        {a.id: a for a in workspace.accounts}
        if workspace and workspace.version == 2
        else {}
    )
    assets = (
        {a.id: a for a in workspace.assets}
        if workspace and workspace.version == 2
        else {}
    )
    expected = {
        "dc": {"dc"},
        "irp": {"irp"},
        "personal": {"pension", "irp"},
        "isa": {"isa"},
    }
    for stream in plan.streams:
        if not stream.enabled or stream.eligibility == "not_applicable":
            continue
        if stream.kind in BALANCE_KINDS:
            account = accounts.get(stream.linked_account_id)
            if not account or account.wrapper_type not in expected[stream.kind]:
                raise HTTPException(
                    422,
                    "현재 사용자의 P1 v2 장부에서 올바른 wrapper 계좌를 연결하세요.",
                )
        elif stream.linked_account_id is not None:
            raise HTTPException(
                422,
                "DB 수령권·공적연금·근로·주택연금에는 계좌 잔액을 연결하지 않습니다.",
            )
        if stream.kind == "housing":
            home = assets.get(stream.linked_home_asset_id)
            if not home or home.asset_class != "real_estate_primary":
                raise HTTPException(422, "현재 사용자의 자가 주택 자산을 연결하세요.")
        elif stream.linked_home_asset_id is not None:
            raise HTTPException(422, "주택 자산은 주택연금에만 연결하세요.")
    return accounts, assets


def national_rate(stream, params, birth_year):
    """No legal ages or rates live in code; missing parameters never imply 0% tax."""
    bands = sorted(
        (int(k.removeprefix("normal_age_birth_le_")), v)
        for k, v in params.items()
        if k.startswith("normal_age_birth_le_")
        and k.removeprefix("normal_age_birth_le_").isdigit()
    )
    normal = next(
        (age for year, age in bands if birth_year <= year),
        params.get("normal_age_default"),
    )
    required = (
        "early_month_bps",
        "deferred_month_bps",
        "max_early_months",
        "max_deferred_months",
    )
    if (
        normal is None
        or stream.start_age is None
        or any(k not in params for k in required)
    ):
        return None
    if (
        not 0 <= normal <= 120
        or not 0 <= params["early_month_bps"] * params["max_early_months"] <= 10000
        or params["deferred_month_bps"] * params["max_deferred_months"] > 10000
    ):
        return None
    shift = (stream.start_age - normal) * 12 + stream.timing_shift_months
    if not -params["max_early_months"] <= shift <= params["max_deferred_months"]:
        raise HTTPException(422, "국민연금 개시가 검증된 조기·연기 범위를 벗어납니다.")
    if stream.deferred_portion_bps != 10000:
        if shift <= 0 or not all(
            k in params for k in ("partial_defer_min_bps", "partial_defer_max_bps")
        ):
            return None
        if (
            not params["partial_defer_min_bps"]
            <= stream.deferred_portion_bps
            <= params["partial_defer_max_bps"]
        ):
            raise HTTPException(422, "부분 연기 비중 범위를 확인하세요.")
    return {
        "normal_age": normal,
        "shift_months": shift,
        "rate_bps": 10000
        + shift
        * (params["early_month_bps"] if shift < 0 else params["deferred_month_bps"]),
    }


def evaluate_plan(plan: IncomePlan, workspace=None, rules=None, include_monthly=False):
    accounts, assets = validate_links(plan, workspace)
    rules = read_rules() if rules is None else rules
    people = {"self": plan.self_person, "spouse": plan.spouse}
    end_year = max(p.birth_year + p.end_age for p in people.values() if p)
    if end_year - plan.as_of.year > 120:
        raise HTTPException(422, "연도별 타임라인은 최대120년입니다.")
    summaries, constraints, warnings, schedules = [], [], [], {}
    for stream in plan.streams:
        if not stream.enabled or stream.eligibility == "not_applicable":
            continue
        person = people[stream.person]
        rule = retirement_parameters(
            POLICY[stream.kind],
            plan.as_of.year,
            freeze_current=plan.freeze_current_policy,
            rules=rules,
        )
        params = rule["parameters"] or {}
        rate = (
            national_rate(stream, params, person.birth_year)
            if stream.kind == "national"
            else None
        )
        amount = stream.monthly_krw
        reason = []
        if stream.eligibility == "unknown":
            amount = None
            reason.append("수급 여부 미확인")
        if stream.kind == "national" and stream.amount_basis == "normal_start":
            if rate is None or stream.monthly_krw is None:
                amount = None
                reason.append("기준 연금액의 조기·연기 조정 규칙 확인 필요")
        if (
            stream.kind == "basic"
            and amount is None
            and stream.eligibility == "expected"
        ):
            if all(
                k in params
                for k in ("maximum_monthly_krw", "start_age", "couple_reduction_bps")
            ):
                amount = params["maximum_monthly_krw"]
                both = (
                    len(
                        [
                            s
                            for s in plan.streams
                            if s.kind == "basic"
                            and s.enabled
                            and s.eligibility == "expected"
                        ]
                    )
                    > 1
                )
                if both:
                    amount = round_won(
                        Decimal(amount)
                        * (10000 - params["couple_reduction_bps"])
                        / 10000
                    )
                reason.append("기준연금 최대액 가정: 실제 수급액·선정 여부 확정 아님")
            else:
                reason.append("기초연금액·수급 기준 needs_rule")
        start_age = (
            stream.start_age
            if stream.start_age is not None
            else params.get("start_age")
        )
        if start_age is None:
            amount = None
            reason.append("개시 연령 미입력")
        start_year = person.birth_year + start_age if start_age is not None else None
        stop_year = person.birth_year + (
            stream.end_age if stream.end_age is not None else person.end_age
        )
        if stream.kind == "housing":
            reason.append(
                "사용자 입력 월액의 대출 현금유입: 주택 지분 감소는 P4에서 한 번만 반영"
            )
            if not stream.mortgage_conditions_confirmed:
                warnings.append(str(stream.id) + ": 주택담보대출 상환 조건 확인 필요")
        if stream.kind in ("national", "basic"):
            warnings.append(
                str(stream.id)
                + ": 근로 중복·소득평가·건강보험·지급정지/감액은 규칙 확인과 P4 판정 필요"
            )
        if (
            stream.kind == "national"
            and stream.amount_basis == "normal_start"
            and (
                "minimum_contribution_years" not in params
                or stream.contribution_years is None
                or stream.contribution_years < params["minimum_contribution_years"]
            )
        ):
            amount = None
            reason.append("가입기간 및 지급 요건 확인 필요")
        if (
            stream.kind == "db"
            and stream.payout == "lump_sum"
            and stream.lump_sum_krw is not None
            and stream.eligibility == "expected"
        ):
            amount = 0
        if stream.kind == "basic" and stream.recognized_income_monthly_krw is not None:
            threshold = params.get(
                "couple_selection_threshold_krw"
                if plan.spouse
                else "single_selection_threshold_krw"
            )
            if threshold is None:
                reason.append("선정기준액 needs_rule")
            else:
                margin = params.get("selection_warning_margin_krw", 0)
                if stream.recognized_income_monthly_krw >= max(0, threshold - margin):
                    warnings.append(
                        str(stream.id)
                        + ": 소득인정액이 기준연도 선정기준에 근접하거나 초과합니다. 수급을 확정하지 않습니다."
                    )
        schedule = []
        for year in range(plan.as_of.year, end_year + 1):
            year_rule = retirement_parameters(
                POLICY[stream.kind],
                year,
                freeze_current=plan.freeze_current_policy,
                rules=rules,
            )
            yearly = year_rule["parameters"] or {}
            effective_age = (
                stream.start_age
                if stream.start_age is not None
                else yearly.get("start_age")
            )
            effective_start_year = (
                person.birth_year + effective_age if effective_age is not None else None
            )
            year_rate = (
                national_rate(stream, yearly, person.birth_year)
                if stream.kind == "national"
                else None
            )
            year_amount = amount
            if stream.kind == "national" and stream.amount_basis == "normal_start":
                eligible = (
                    stream.eligibility == "expected"
                    and year_rate is not None
                    and stream.contribution_years is not None
                    and yearly.get("minimum_contribution_years") is not None
                    and stream.contribution_years
                    >= yearly["minimum_contribution_years"]
                )
                year_amount = stream.monthly_krw if eligible else None
            if (
                stream.kind == "basic"
                and stream.monthly_krw is not None
                and stream.eligibility == "expected"
            ):
                year_amount = stream.monthly_krw
            if stream.kind == "basic" and stream.monthly_krw is None:
                yearly = year_rule["parameters"] or {}
                if stream.eligibility != "expected" or not all(
                    k in yearly for k in ("maximum_monthly_krw", "couple_reduction_bps")
                ):
                    year_amount = None
                else:
                    recipients = [
                        s
                        for s in plan.streams
                        if s.kind == "basic"
                        and s.enabled
                        and s.eligibility == "expected"
                        and (
                            s.start_age
                            if s.start_age is not None
                            else yearly.get("start_age")
                        )
                        is not None
                        and people[s.person].birth_year
                        + (
                            s.start_age
                            if s.start_age is not None
                            else yearly["start_age"]
                        )
                        <= year
                        <= people[s.person].birth_year
                        + (
                            s.end_age
                            if s.end_age is not None
                            else people[s.person].end_age
                        )
                    ]
                    recipients = [
                        s
                        for s in recipients
                        if people[s.person].death_age_scenario is None
                        or year
                        < people[s.person].birth_year
                        + people[s.person].death_age_scenario
                    ]
                    year_amount = yearly["maximum_monthly_krw"]
                    if len(recipients) > 1:
                        year_amount = round_won(
                            Decimal(year_amount)
                            * (10000 - yearly["couple_reduction_bps"])
                            / 10000
                        )
            if effective_start_year is None:
                year_amount = None
                active_start = None
            else:
                active_start_month = (
                    effective_start_year * 12 + stream.timing_shift_months
                )
                if (
                    year_rate is not None
                    and stream.amount_basis == "normal_start"
                    and stream.deferred_portion_bps < 10000
                    and year_rate["shift_months"] > 0
                ):
                    active_start_month = min(
                        active_start_month,
                        (person.birth_year + year_rate["normal_age"]) * 12,
                    )
                active_start = active_start_month // 12
            active = (active_start is None and year <= stop_year) or (
                active_start is not None and active_start <= year <= stop_year
            )
            monthly_amounts = [None if active and year_amount is None else 0] * 12
            total = None if active and year_amount is None else 0
            if active and year_amount is not None:
                total = 0
                for month in range(12):
                    amount_month = Decimal(year_amount)
                    offset = (
                        (year - effective_start_year) * 12
                        + month
                        - stream.timing_shift_months
                    )
                    if (
                        stream.kind == "national"
                        and stream.amount_basis == "normal_start"
                    ):
                        normal_offset = (
                            year - person.birth_year - year_rate["normal_age"]
                        ) * 12 + month
                        portion = Decimal(stream.deferred_portion_bps) / 10000
                        if year_rate["shift_months"] > 0:
                            amount_month *= (
                                (1 - portion) if normal_offset >= 0 else 0
                            ) + (
                                portion * Decimal(year_rate["rate_bps"]) / 10000
                                if normal_offset >= year_rate["shift_months"]
                                else 0
                            )
                        elif normal_offset >= year_rate["shift_months"]:
                            amount_month *= Decimal(year_rate["rate_bps"]) / 10000
                        else:
                            continue
                    elif offset < 0:
                        continue
                    if stream.indexed and not (
                        stream.kind == "basic" and stream.monthly_krw is None
                    ):
                        amount_month *= (1 + Decimal(plan.inflation_bps) / 10000) ** (
                            year - plan.as_of.year
                        )
                    if stream.kind == "work" and year > effective_start_year:
                        amount_month *= (
                            1 - Decimal(stream.annual_decline_bps) / 10000
                        ) ** (year - effective_start_year)
                    if (
                        person.death_age_scenario is not None
                        and year >= person.birth_year + person.death_age_scenario
                    ):
                        amount_month = (
                            amount_month
                            * (10000 - person.survivor_reduction_bps)
                            / 10000
                            if stream.survivor_conversion
                            else Decimal(0)
                        )
                    monthly_amounts[month] = round_won(amount_month)
                    total += round_won(amount_month)
                if stream.payout == "lump_sum":
                    total = stream.lump_sum_krw if year == effective_start_year else 0
                    if total is not None and total and stream.indexed:
                        total = round_won(
                            Decimal(total)
                            * (1 + Decimal(plan.inflation_bps) / 10000)
                            ** (year - plan.as_of.year)
                        )
                    if (
                        total is not None
                        and person.death_age_scenario is not None
                        and year >= person.birth_year + person.death_age_scenario
                    ):
                        total = (
                            round_won(
                                Decimal(total)
                                * (10000 - person.survivor_reduction_bps)
                                / 10000
                            )
                            if stream.survivor_conversion
                            else 0
                        )
            if stream.payout == "lump_sum":
                monthly_amounts = [total if m == stream.timing_shift_months % 12 else 0 for m in range(12)]
            schedule.append(
                {
                    "year": year,
                    "annual_krw": total,
                    **({"monthly_krw": monthly_amounts} if include_monthly else {}),
                    "start_year": effective_start_year,
                    "adjustment": year_rate,
                    "rule_status": year_rule["status"],
                    "basis_year": year_rule["basis_year"],
                    "assumption": year_rule["assumption"],
                }
            )
        if stream.kind in BALANCE_KINDS:
            account = accounts[stream.linked_account_id]
            linked = [a for a in workspace.assets if a.account_id == account.id]
            values = [a.value_krw() for a in linked]
            balance = sum(values) if all(v is not None for v in values) else None
            if balance is not None and balance > 9_007_199_254_740_991:
                raise HTTPException(
                    422, "연결 계좌 합계가 정확한 정수 상한을 넘습니다."
                )
            basis = account.contribution_basis.model_dump(mode="json")
            if any(value is None for value in basis.values()):
                reason.append("기여 재원 미확인: 세액공제 비율 가정은 명시 선택만 적용")
            accumulation = None
            if (
                balance is not None
                and stream.annual_return_bps is not None
                and stream.annual_contribution_krw is not None
                and start_year is not None
            ):
                accumulation = Decimal(balance)
                for contribution_year in range(max(0, start_year - plan.as_of.year)):
                    accumulation = (
                        accumulation * (1 + Decimal(stream.annual_return_bps) / 10000)
                        + Decimal(stream.annual_contribution_krw)
                        * (1 + Decimal(stream.annual_wage_growth_bps or 0) / 10000)
                        ** contribution_year
                    )
                accumulation = round_won(accumulation)
            constraints.append(
                {
                    "stream_id": stream.id,
                    "account_id": account.id,
                    "kind": stream.kind,
                    "wrapper_type": account.wrapper_type,
                    "account_opened": account.opened,
                    "account_maturity": account.maturity,
                    "isa_variant": account.isa_variant,
                    "priority_slot": "bridge_asset"
                    if stream.kind == "isa"
                    else "pension_asset",
                    "balance_krw": balance,
                    "accumulation_estimate_krw": accumulation,
                    "annual_target_krw": stream.annual_target_krw,
                    "payout": stream.payout,
                    "yearly_constraints": [
                        receiving_constraints(
                            stream,
                            y,
                            person,
                            balance,
                            retirement_parameters(
                                POLICY[stream.kind],
                                y,
                                freeze_current=plan.freeze_current_policy,
                                rules=rules,
                            ),
                        )
                        for y in range(plan.as_of.year, end_year + 1)
                    ],
                    "start_age": stream.start_age,
                    "end_age": stream.end_age,
                    "contribution_basis": basis,
                    "credited_basis_ratio_bps": stream.credited_basis_ratio_bps,
                    "ratio_assumption_confirmed": stream.ratio_assumption_confirmed,
                    "isa_pension_transfer": stream.isa_pension_transfer,
                    "rule": rule,
                    "execution": "P4_asset_withdrawal_only",
                    "added_income_krw": 0,
                }
            )
            for item in schedule:
                item["annual_krw"] = 0
                if include_monthly:
                    item["monthly_krw"] = [0] * 12
            reason.append("잔액 인출 목표: 소득에 중복 가산하지 않음")
        schedules[str(stream.id)] = schedule
        resolved_starts = [
            item["start_year"] for item in schedule if item["start_year"] is not None
        ]
        displayed_start = min(resolved_starts) if resolved_starts else start_year
        commencement = (
            (start_year * 12 + stream.timing_shift_months) // 12
            if start_year is not None
            else None
        )
        commencement_entry = (
            next(
                (
                    item
                    for item in schedule
                    if item["year"] == max(plan.as_of.year, commencement)
                ),
                None,
            )
            if commencement is not None
            else None
        )
        summaries.append(
            {
                "id": stream.id,
                "kind": stream.kind,
                "person": stream.person,
                "estimated": stream.estimated,
                "start_year": displayed_start,
                "end_year": stop_year,
                "adjustment": commencement_entry["adjustment"]
                if commencement_entry
                else None,
                "adjustment_basis_year": commencement_entry["basis_year"]
                if commencement_entry
                else None,
                "adjustment_assumption": commencement_entry["assumption"]
                if commencement_entry
                else None,
                "break_even": national_break_even(
                    stream, person, rate if amount is not None else None, plan
                )
                if stream.kind == "national"
                else None,
                "monthly_input_krw": stream.monthly_krw,
                "linked_home_asset_id": stream.linked_home_asset_id,
                "home_value_krw": assets[stream.linked_home_asset_id].value_krw()
                if stream.kind == "housing"
                else None,
                "home_equity_event_id": str(stream.id)
                if stream.kind == "housing"
                else None,
                "public_home_price_krw": stream.public_home_price_krw,
                "rule": rule,
                "reasons": reason,
                "tax_status": "needs_rule",
                "pretax": True,
                "schedule": schedule,
            }
        )
    timeline = []
    retire_year = plan.self_person.birth_year + plan.self_person.retirement_age
    for year in range(plan.as_of.year, end_year + 1):
        composition = {kind: 0 for kind in KINDS}
        unknown = []
        for stream in summaries:
            item = next(x for x in schedules[str(stream["id"])] if x["year"] == year)
            if item["annual_krw"] is None:
                unknown.append(str(stream["id"]))
            else:
                composition[stream["kind"]] += item["annual_krw"]
        targets = []
        for source in plan.streams:
            if (
                not source.enabled
                or source.eligibility == "not_applicable"
                or source.kind not in BALANCE_KINDS
            ):
                continue
            who = people[source.person]
            if source.start_age is None:
                targets.append(None)
            elif who.birth_year + source.start_age <= year <= who.birth_year + (
                source.end_age if source.end_age is not None else who.end_age
            ) and (
                source.payout != "lump_sum" or year == who.birth_year + source.start_age
            ):
                targets.append(source.annual_target_krw)
        withdrawal_target = (
            None if any(value is None for value in targets) else sum(targets)
        )
        known = sum(composition.values())
        if known > 9_007_199_254_740_991 or any(
            c.get("accumulation_estimate_krw") is not None
            and c["accumulation_estimate_krw"] > 9_007_199_254_740_991
            for c in constraints
        ):
            raise HTTPException(
                422,
                "소득·적립 추정이 화면의 정확한 정수 상한을 넘습니다. 기간·수익률·금액을 줄이세요.",
            )
        timeline.append(
            {
                "year": year,
                "self_age": year - plan.self_person.birth_year,
                "spouse_age": year - plan.spouse.birth_year if plan.spouse else None,
                "composition_krw": composition,
                "known_cash_inflow_krw": known,
                "known_annual_income_krw": known - composition["housing"],
                "annual_income_krw": None
                if any(
                    s["kind"] != "housing" and str(s["id"]) in unknown
                    for s in summaries
                )
                else known - composition["housing"],
                "annual_cash_inflow_krw": None if unknown else known,
                "unknown_stream_ids": unknown,
                "retired": year >= retire_year,
                "income_gap": year >= retire_year and known == 0 and not unknown,
                "potential_gap": year >= retire_year and known == 0 and bool(unknown),
                "asset_withdrawal_target_krw": withdrawal_target,
                "asset_withdrawal": "P4_not_executed",
            }
        )
    return {
        "version": 1,
        "as_of": plan.as_of,
        "precision": "생년 기준 연도별 근사, 개시 월 조정만 월 단위 반영",
        "streams": summaries,
        "constraints": constraints,
        "timeline": timeline,
        "warnings": warnings,
        "rule_status": "needs_rule"
        if any(s["rule"]["status"] != "available" for s in summaries)
        else "available",
        "pretax": True,
        "housing_equity_execution": "P4_pending",
        "break_even": "가정·세금·물가·생존기간에 따라 달라 단정하지 않음",
    }


class Update(Input):
    revision: UUID | None
    plan: IncomePlan


def linked_workspace(owner, cfg):
    return read_workspace(owner, cfg)


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision, document FROM wealthlens.income_plans WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    if not row:
        return {"revision": None, "plan": None}
    try:
        document = IncomePlan.model_validate(row["document"])
    except ValidationError:
        raise HTTPException(
            409, "저장 소득원을 읽을 수 없습니다. 저장 원본 내보내기로 보존하세요."
        ) from None
    return {"revision": row["revision"], "plan": document}


@router.post("/preview")
def preview(data: IncomePlan, owner: Owner, cfg: Config):
    stored = linked_workspace(owner, cfg)
    return {
        "plan": data,
        "analysis": evaluate_plan(data, stored["workspace"]),
        "workspace_revision": stored["revision"],
    }


@router.put("")
def save(data: Update, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        existing = db.execute(
            "SELECT revision,document FROM wealthlens.income_plans WHERE owner_id=%s FOR UPDATE",
            (owner,),
        ).fetchone()
        if existing and (
            type(existing["document"].get("version")) is not int
            or existing["document"].get("version") != 1
        ):
            raise HTTPException(
                409,
                "지원하지 않는 소득원 버전은 덮어쓸 수 없습니다. 원본을 내보내세요.",
            )
        # Serialize against concurrent ledger replacement; never accept another owner's account IDs.
        current = db.execute(
            "SELECT revision,document FROM wealthlens.workspaces WHERE owner_id=%s FOR SHARE",
            (owner,),
        ).fetchone()
        from .workspace import with_summary

        validate_links(data.plan, with_summary(open_row(cfg, owner, current))["workspace"])
        document = Jsonb(data.plan.model_dump(mode="json"))
        if data.revision is None:
            row = db.execute(
                "INSERT INTO wealthlens.income_plans(owner_id,document) VALUES (%s,%s) ON CONFLICT(owner_id) DO NOTHING RETURNING revision,document",
                (owner, document),
            ).fetchone()
        else:
            row = db.execute(
                "UPDATE wealthlens.income_plans SET document=%s,revision=gen_random_uuid(),updated_at=now() WHERE owner_id=%s AND revision=%s RETURNING revision,document",
                (document, owner, data.revision),
            ).fetchone()
    if not row:
        raise HTTPException(
            409, "소득원 계획이 변경됐습니다. 초안을 내보낸 뒤 다시 읽어 비교하세요."
        )
    return {"revision": row["revision"], "plan": row["document"]}


@router.get("/export")
def export(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision,document FROM wealthlens.income_plans WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    saved = (
        {"revision": row["revision"], "plan": row["document"]}
        if row
        else {"revision": None, "plan": None}
    )
    return {
        **saved,
        "metadata": {
            "schema_version": saved["plan"].get("version") if saved["plan"] else 1,
            "app_version": "0.1.0",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "contains": "household_income_and_account_constraints",
        },
    }


def receiving_constraints(stream, year, person, balance, rule):
    params = rule["parameters"] or {}
    age = year - person.birth_year
    receipt_year = (
        year - (person.birth_year + stream.start_age) + 1
        if stream.start_age is not None
        else None
    )
    denominator = params.get("limit_denominator_base")
    multiplier = params.get("limit_multiplier_bps")
    limit = None
    if (
        balance is not None
        and receipt_year is not None
        and receipt_year > 0
        and denominator is not None
        and multiplier is not None
    ):
        limit = (
            round_won(
                Decimal(balance) * multiplier / (10000 * (denominator - receipt_year))
            )
            if denominator > receipt_year
            else balance
        )
    threshold = params.get("private_income_threshold_krw")
    tax_bands = sorted(
        (int(k.removeprefix("tax_rate_age_le_").removesuffix("_bps")), v)
        for k, v in params.items()
        if k.startswith("tax_rate_age_le_")
        and k.endswith("_bps")
        and k.removeprefix("tax_rate_age_le_").removesuffix("_bps").isdigit()
    )
    rate = next((value for last, value in tax_bands if age <= last), None)
    reductions = sorted(
        (int(k.removeprefix("retirement_reduction_from_year_").removesuffix("_bps")), v)
        for k, v in params.items()
        if k.startswith("retirement_reduction_from_year_")
        and k.endswith("_bps")
        and k.removeprefix("retirement_reduction_from_year_")
        .removesuffix("_bps")
        .isdigit()
    )
    reduction = next(
        (
            v
            for first, v in reversed(reductions)
            if receipt_year is not None and receipt_year >= first
        ),
        None,
    )
    if stream.payout == "lump_sum":
        reduction = params.get("lump_sum_reduction_bps")
    return {
        "year": year,
        "age": age,
        "receipt_year": receipt_year,
        "limit_krw": limit,
        "threshold_krw": threshold,
        "above_threshold": None
        if threshold is None or stream.annual_target_krw is None
        else stream.annual_target_krw > threshold,
        "minimum_start_age": params.get("minimum_start_age"),
        "minimum_start_age_met": None
        if params.get("minimum_start_age") is None or stream.start_age is None
        else stream.start_age >= params["minimum_start_age"],
        "minimum_account_years": params.get("minimum_account_years"),
        "age_tax_rate_bps": rate
        if receipt_year is not None and receipt_year > 0
        else None,
        "retirement_tax_reduction_bps": reduction,
        "basis_year": rule["basis_year"],
        "rule_status": rule["status"],
        "assumption": rule["assumption"],
        "after_tax_krw": None,
    }


def national_break_even(stream, person, rate, plan):
    effective_horizon = min(
        person.end_age,
        stream.end_age if stream.end_age is not None else person.end_age,
        person.death_age_scenario
        if person.death_age_scenario is not None
        else person.end_age,
    )
    assumptions = {
        "pretax": True,
        "inflation_bps": plan.inflation_bps,
        "discounting": "none",
        "current_policy_fixed": plan.freeze_current_policy,
        "horizon_age": effective_horizon,
        "end_convention": "종료 나이의 마지막 연도 포함, 사망 시나리오 연도 전까지",
        "method": "월 누적 명목액 비교, 미래 제도·세금·유족 정산 미반영",
    }
    if (
        rate is None
        or stream.eligibility != "expected"
        or stream.amount_basis != "normal_start"
        or not stream.monthly_krw
        or not plan.freeze_current_policy
    ):
        return {"status": "needs_rule_or_baseline", "assumptions": assumptions}
    shift = rate["shift_months"]
    if shift == 0:
        return {"status": "same_start", "assumptions": assumptions}
    normal = rate["normal_age"] * 12
    chosen = normal + shift
    end = min(
        (person.end_age + 1) * 12,
        (stream.end_age + 1) * 12
        if stream.end_age is not None
        else (person.end_age + 1) * 12,
        person.death_age_scenario * 12
        if person.death_age_scenario is not None
        else (person.end_age + 1) * 12,
    )
    normal_sum = chosen_sum = Decimal(0)
    portion = Decimal(stream.deferred_portion_bps) / 10000
    for month in range(min(normal, chosen), end):
        amount = Decimal(stream.monthly_krw)
        if stream.indexed:
            amount *= (1 + Decimal(plan.inflation_bps) / 10000) ** (
                (person.birth_year + month // 12) - plan.as_of.year
            )
        if month >= normal:
            normal_sum += amount
        if shift > 0:
            chosen_sum += amount * (
                (1 - portion if month >= normal else 0)
                + (
                    portion * Decimal(rate["rate_bps"]) / 10000
                    if month >= chosen
                    else 0
                )
            )
        elif month >= chosen:
            chosen_sum += amount * rate["rate_bps"] / 10000
        if month >= max(normal, chosen) and (
            (shift < 0 and normal_sum >= chosen_sum)
            or (shift > 0 and chosen_sum >= normal_sum)
        ):
            return {
                "status": "scenario_estimate",
                "age_years": (month + 1) // 12,
                "age_months": (month + 1) % 12,
                "assumptions": assumptions,
            }
    return {"status": "not_reached_in_horizon", "assumptions": assumptions}
