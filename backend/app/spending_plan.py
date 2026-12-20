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


class SpendingPlan(Input):
    version: Literal[1] = 1
    income_revision: UUID
    workspace_revision: UUID | None
    assumption_set: AssumptionSet
    inflation_override_bps: Annotated[int, Field(strict=True, ge=0, le=1000)] | None = (
        None
    )
    living: Living = Field(default_factory=Living)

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
    total, essential, included = living_amounts(plan.living)
    deaths = death_context(plan, household)
    start = household.as_of.year
    base_age = household.self_person.retirement_age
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
            factor = curve_factor(plan.living, max(age, base_age), base_age)
            survivors = survivor_factor(plan.living, household, year, deaths)
            known = (
                total is not None
                and essential is not None
                and factor is not None
                and survivors is not None
            )
            real_essential = (
                bounded(round_won(Decimal(essential) * 12 * factor * survivors))
                if known
                else None
            )
            real_discretionary = (
                bounded(round_won(Decimal(total - essential) * 12 * factor * survivors))
                if known
                else None
            )
            inflation_factor = (1 + Decimal(inflation) / 10000) ** (year - start)
            rows.append(
                {
                    "year": year,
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
                    "real_essential_krw": real_essential,
                    "real_discretionary_krw": real_discretionary,
                    "nominal_essential_krw": bounded(
                        round_won(Decimal(real_essential) * inflation_factor)
                    )
                    if known
                    else None,
                    "nominal_discretionary_krw": bounded(
                        round_won(Decimal(real_discretionary) * inflation_factor)
                    )
                    if known
                    else None,
                    "total_real_krw": bounded(real_essential + real_discretionary)
                    if known
                    else None,
                    "total_nominal_krw": bounded(
                        round_won(
                            Decimal(real_essential + real_discretionary)
                            * inflation_factor
                        )
                    )
                    if known
                    else None,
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
        "included_components": ["living_essential", "living_discretionary"],
        "execution_ownership": {"spending": "P3", "asset_depletion": "P4"},
        "household": household.model_dump(mode="json", exclude={"streams"}),
        "warnings": [],
        "unknown_living": total is None or essential is None,
        "p4_success_probability": None,
    }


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
