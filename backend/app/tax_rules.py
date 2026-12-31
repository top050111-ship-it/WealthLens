"""Version-selected tax estimates; catalog values are operator-verified, never built-in tax advice."""

import json
import logging
import os
from functools import lru_cache
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, HttpUrl, StrictBool, TypeAdapter, ValidationError, model_validator

from .hosted_auth import Config, Input, Owner
from .ledger import Money, Text, Note, round_won, AccountType
from .ledger_v2 import AssetClass

router = APIRouter(prefix="/api/v1/tax")
logger = logging.getLogger("wealthlens.tax")
RuleAmount = Annotated[int, Field(strict=True, gt=0, le=100_000_000_000)]
RuleRate = Annotated[int, Field(strict=True, gt=0, le=10_000)]


class Rule(Input):
    id: Text
    version: Text
    year: Annotated[int, Field(strict=True, ge=2000, le=9999)]
    effective_from: date
    effective_to: date
    official_source: HttpUrl
    legal_basis: Text
    verified_at: date
    # All tax/credit bps include local income tax. Legacy catalogs use this same documented basis.
    includes_local_income_tax: Literal[True] = True

    @model_validator(mode="after")
    def evidence(self):
        host = self.official_source.host or ""
        if self.official_source.scheme != "https" or not host.endswith(".go.kr"):
            raise ValueError("공식 정부 HTTPS 원문 주소가 필요합니다.")
        if self.effective_from > self.effective_to:
            raise ValueError("시행 기간을 확인하세요.")
        if self.effective_from.year != self.year or self.effective_to.year != self.year:
            raise ValueError("규칙은 한 과세연도 안에서 적용됩니다.")
        return self


class IsaRule(Rule):
    kind: Literal["isa"]
    annual_limit_krw: RuleAmount
    lifetime_limit_krw: RuleAmount
    term_years: Annotated[int, Field(strict=True, ge=1, le=20)]
    standard_exempt_krw: RuleAmount
    reduced_exempt_krw: RuleAmount
    excess_tax_bps: RuleRate

    @model_validator(mode="after")
    def ceilings(self):
        if self.annual_limit_krw > self.lifetime_limit_krw or self.standard_exempt_krw > self.reduced_exempt_krw:
            raise ValueError("연간≤총 한도, 일반≤서민형 비과세 한도를 확인하세요.")
        return self


class PensionRule(Rule):
    kind: Literal["pension"]
    contribution_limit_krw: RuleAmount
    pension_credit_ceiling_krw: RuleAmount
    combined_credit_ceiling_krw: RuleAmount
    lower_income_threshold_krw: RuleAmount
    # None preserves salary-only legacy catalogs; comprehensive-income estimates need this field.
    lower_comprehensive_income_threshold_krw: RuleAmount | None = None
    lower_income_credit_bps: RuleRate
    regular_credit_bps: RuleRate

    @model_validator(mode="after")
    def ceilings(self):
        if not self.pension_credit_ceiling_krw <= self.combined_credit_ceiling_krw <= self.contribution_limit_krw:
            raise ValueError("연금저축≤합산 공제≤납입 한도를 확인하세요.")
        if self.lower_income_credit_bps < self.regular_credit_bps:
            raise ValueError("저소득 공제율은 일반 공제율 이상이어야 합니다.")
        return self


class InvestmentTaxRule(Rule):
    kind: Literal["investment"]
    wrapper_type: AccountType
    asset_class: AssetClass
    income_tax_bps: Annotated[int, Field(strict=True, ge=0, le=10000)]
    realized_gain_tax_bps: Annotated[int, Field(strict=True, ge=0, le=10000)]
    withdrawal_tax_bps: Annotated[int, Field(strict=True, ge=0, le=10000)] | None = None


class RetirementRule(Rule):
    """Shared P2–P6 registry. Values must be verified operator data, never defaults."""
    kind: Literal["retirement"]
    policy: Literal["national_pension", "basic_pension", "retirement_pension", "personal_pension", "isa_transfer", "housing_pension", "employment_interactions", "spending_statistics", "care_costs", "housing_costs", "gift_tax", "estate_tax", "financial_income", "health_insurance"]
    parameters: dict[Text, Annotated[int, Field(strict=True, ge=0, le=100_000_000_000)]] = Field(min_length=1, max_length=64)
    scope: Text


class RuleProposal(Input):
    """Sourced statistics or input suggestions; never operative rules."""
    id: Text
    version: Text
    policy: Text
    year: Annotated[int, Field(strict=True, ge=1900, le=9999)]
    source_name: Text
    source_url: HttpUrl
    reviewed_at: date
    status: Literal["needs_rule", "verified_statistic"]
    verified_at: date | None = None
    parameters: dict[Text, Annotated[int, Field(strict=True, ge=-100000, le=100_000_000_000)]] = Field(max_length=64)
    notes: Note


def read_proposals():
    path = Path(__file__).parent / "data" / "tax-rule-proposals.json"
    return TypeAdapter(list[RuleProposal]).validate_json(path.read_text())


RuleAdapter = TypeAdapter(Annotated[IsaRule | PensionRule | InvestmentTaxRule | RetirementRule, Field(discriminator="kind")])
Catalog = TypeAdapter(list[Annotated[IsaRule | PensionRule | InvestmentTaxRule | RetirementRule, Field(discriminator="kind")]])


def read_catalog():
    filename = os.environ.get("WEALTHLENS_TAX_CATALOG")
    if not filename:
        return {"status": "missing_catalog", "rules": [], "rejected": 0, "warnings": [], "proposals": read_proposals()}
    catalog = catalog_file(filename)
    rules = [rule for rule in catalog["rules"] if rule.id not in VERIFIED_REVIEW_IDS]
    excluded = len(catalog["rules"]) - len(rules)
    if excluded:
        # Keep reserved standalone rule IDs out of integrated forecasts even if a file is misconfigured.
        return {**catalog, "rules": rules, "status": "available" if rules else "no_valid_rules",
                "rejected": catalog["rejected"] + excluded}
    return catalog


def catalog_file(filename):
    try:
        stat = Path(filename).stat()
    except OSError:
        raise HTTPException(503, "검증된 세제 규칙 파일을 읽을 수 없습니다.") from None
    return cached_catalog(filename, stat.st_mtime_ns, stat.st_size, date.today())


@lru_cache(maxsize=4)
def cached_catalog(filename, modified, size, today):
    try:
        with Path(filename).open("rb") as handle:
            content = handle.read(262_145)
        if len(content) > 262_144:
            raise ValueError("too big")
        raw = json.loads(content)
        if not isinstance(raw, list):
            raise ValueError("catalog must be an array")
    except (OSError, ValueError):
        raise HTTPException(503, "검증된 세제 규칙 파일을 읽을 수 없습니다.") from None
    rules, rejected = [], 0
    for index, record in enumerate(raw):
        try:
            rules.append(RuleAdapter.validate_python(record))
        except ValidationError:
            rejected += 1
            logger.warning("tax_rule_rejected", extra={"rule_index": index, "reason": "validation"})
    # Ambiguous overlaps/duplicate versions quarantine every conflicting rule, not an arbitrary winner.
    invalid = set()
    warnings = []
    for i, left in enumerate(rules):
        for j in range(i):
            right = rules[j]
            duplicate = (left.id, left.version) == (right.id, right.version)
            same_scope = left.kind == right.kind and (left.kind != "investment" or (left.wrapper_type, left.asset_class) == (right.wrapper_type, right.asset_class)) and (left.kind != "retirement" or left.policy == right.policy)
            overlap = same_scope and left.effective_from <= right.effective_to and right.effective_from <= left.effective_to
            if left.verified_at > today or right.verified_at > today:
                if duplicate or overlap:
                    warnings.append({"left_rule_index": j, "right_rule_index": i,
                                     "activation_date": max(left.verified_at, right.verified_at).isoformat(),
                                     "reason": "duplicate" if duplicate else "overlap"})
                    logger.warning("tax_rules_pending_conflict", extra={"rule_index": i, "reason": "duplicate" if duplicate else "overlap"})
                continue  # Warn now; quarantine only when both rules are active.
            if duplicate or overlap:
                invalid.update((i, j))
    if invalid:
        logger.warning("tax_rules_ambiguous", extra={"rejected_count": len(invalid)})
    rules = [rule for index, rule in enumerate(rules) if index not in invalid]
    return {"status": "available" if rules else "no_valid_rules", "rules": rules, "rejected": rejected + len(invalid), "warnings": warnings, "proposals": read_proposals()}


def read_rules():
    return read_catalog()["rules"]


VERIFIED_REVIEW_FILE = Path(__file__).with_name("data") / "verified-kr-tax-review.json"
VERIFIED_REVIEW_IDS = {"kr-ordinary-isa-2026", "kr-ordinary-pension-2026",
                       "kr-ordinary-isa-2027", "kr-ordinary-pension-2027"}
VERIFIED_REVIEW_SOURCES = {
    "isa": [
        {"label": "조세특례제한법 제91조의18", "url": "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1021859593"},
        {"label": "지방세법 제103조의13", "url": "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1000226371"},
    ],
    "pension": [
        {"label": "소득세법 제59조의3", "url": "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1034037067"},
        {"label": "소득세법 시행령 제40조의2", "url": "https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1033294419"},
        {"label": "지방세특례제한법 제167조의2", "url": "https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1021964939"},
        {"label": "국세청 연금계좌 세액공제 안내", "url": "https://www.nts.go.kr/nts/cm/cntnts/cntntsView.do?cntntsId=7875&mi=6608"},
    ],
}


def tax_review_catalog():
    """Select a catalog for the standalone tax tab only; never feed the integrated engine."""
    if os.environ.get("WEALTHLENS_VERIFIED_TAX_REVIEW") == "1":
        catalog = catalog_file(str(VERIFIED_REVIEW_FILE))
        if (catalog["rejected"]
                or {rule.kind for rule in catalog["rules"]} != {"isa", "pension"}
                or {rule.id for rule in catalog["rules"]} != VERIFIED_REVIEW_IDS):
            raise HTTPException(503, "검증된 세제 규칙 파일을 읽을 수 없습니다.")
        return {**catalog, "verified_review": True}, False
    filename = os.environ.get("WEALTHLENS_SYNTHETIC_TAX_CATALOG")
    if os.environ.get("WEALTHLENS_TEST_ONLY") != "1" or not filename:
        return read_catalog(), False
    catalog = catalog_file(filename)
    rules = catalog["rules"]
    if catalog["rejected"] or not rules or any(
        not isinstance(rule, (IsaRule, PensionRule))
        or not rule.id.startswith("synthetic-")
        or rule.version != "test"
        for rule in rules
    ):
        raise HTTPException(503, "합성 세제 규칙 파일이 유효하지 않습니다.")
    return catalog, True


class IsaAssessment(Input):
    kind: Literal["isa"]
    as_of: date
    standard_scope_confirmed: StrictBool = False
    opened: date
    variant: Literal["standard", "reduced"]
    paid_current_krw: Money
    lifetime_paid_krw: Money
    eligible_carry_krw: Money
    eligible_net_gain_krw: Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)]

    @model_validator(mode="after")
    def check(self):
        if self.opened > self.as_of or self.paid_current_krw > self.lifetime_paid_krw:
            raise ValueError("개설일과 납입액을 확인하세요.")
        return self


class PensionAssessment(Input):
    kind: Literal["pension"]
    as_of: date
    standard_scope_confirmed: StrictBool = False
    income_basis: Literal["employment", "comprehensive"] = "employment"
    employment_income_krw: Money | None = None
    comprehensive_income_krw: Money | None = None
    pension_paid_krw: Money
    other_eligible_pension_paid_krw: Money
    # Additional personal payments omitted from both credit-eligible fields above.
    # None means unknown, never zero. Employer contributions are outside this estimate.
    non_credit_pension_paid_krw: Money | None = None


def evaluate(request: IsaAssessment | PensionAssessment, rules, catalog_status=None, *, verified_review=False):
    candidates = [item for item in rules if item.kind == request.kind and item.effective_from <= request.as_of <= item.effective_to]
    rule = next((item for item in candidates if item.verified_at <= date.today()), None)
    if rule is None:
        reason = "future_verification" if candidates else catalog_status if catalog_status in ("missing_catalog", "no_valid_rules") else "year_unavailable"
        return {"status": "needs_rule", "year": request.as_of.year, "reason": reason}
    if verified_review and not request.standard_scope_confirmed:
        return {"status": "needs_rule", "year": request.as_of.year, "reason": "ordinary_scope_unconfirmed"}
    provenance = {"id": rule.id, "version": rule.version, "official_source": rule.official_source,
                  "legal_basis": rule.legal_basis, "verified_at": rule.verified_at, "year": rule.year,
                  "includes_local_income_tax": rule.includes_local_income_tax}
    if verified_review:
        provenance.update(effective_from=rule.effective_from, effective_to=rule.effective_to,
                          sources=VERIFIED_REVIEW_SOURCES[rule.kind])
    if isinstance(request, IsaAssessment) and isinstance(rule, IsaRule):
        elapsed_years = request.as_of.year - request.opened.year
        prior_paid = request.lifetime_paid_krw - request.paid_current_krw
        # Carry cannot exceed the annual limits of the elapsed calendar years
        # that were not already paid in prior years, nor the lifetime headroom
        # beyond one annual limit (a sanity bound, not the remaining lifetime
        # capacity). The institution-confirmed carry input is
        # still required; this only rejects amounts that cannot exist yet.
        maximum_carry = max(0, min(rule.lifetime_limit_krw - rule.annual_limit_krw,
                                  elapsed_years * rule.annual_limit_krw - prior_paid))
        if request.eligible_carry_krw > maximum_carry:
            raise HTTPException(422, f"eligible_carry_krw: 확인한 이월 한도는 {maximum_carry:,}원 이하여야 합니다.")
        annual = rule.annual_limit_krw + request.eligible_carry_krw - request.paid_current_krw
        lifetime = rule.lifetime_limit_krw - request.lifetime_paid_krw
        exempt = rule.standard_exempt_krw if request.variant == "standard" else rule.reduced_exempt_krw
        year = request.opened.year + rule.term_years
        if year > 9999:
            raise HTTPException(422, "개설일을 확인하세요.")
        try:
            earliest_exit = request.opened.replace(year=year)
        except ValueError:
            if verified_review:
                return {"status": "needs_rule", "year": request.as_of.year, "reason": "isa_leap_term_unavailable"}
            earliest_exit = request.opened.replace(year=year, day=28)
        tax = round_won(Decimal(max(0, request.eligible_net_gain_krw - exempt)) * rule.excess_tax_bps / 10_000)
        excess = {"annual_contribution_krw": max(0, -annual), "lifetime_contribution_krw": max(0, -lifetime)}
        return {"status": "estimated", "rule": provenance, "remaining_contribution_krw": max(0, min(annual, lifetime)),
                "earliest_exit": earliest_exit, "term_met": request.as_of >= earliest_exit,
                "excess": excess, "limit_exceeded": any(excess.values()),
                "estimated_tax_krw": tax if request.as_of >= earliest_exit else None}
    if isinstance(request, PensionAssessment) and isinstance(rule, PensionRule):
        paid = request.pension_paid_krw + request.other_eligible_pension_paid_krw
        total_known = request.non_credit_pension_paid_krw is not None
        total_paid = paid + (request.non_credit_pension_paid_krw or 0)
        unused = "comprehensive_income_krw" if request.income_basis == "employment" else "employment_income_krw"
        ignored_income_fields = [unused] if getattr(request, unused) else []
        eligible = min(min(request.pension_paid_krw, rule.pension_credit_ceiling_krw) + request.other_eligible_pension_paid_krw,
                       rule.combined_credit_ceiling_krw)
        income = request.employment_income_krw if request.income_basis == "employment" else request.comprehensive_income_krw
        threshold = rule.lower_income_threshold_krw if request.income_basis == "employment" else rule.lower_comprehensive_income_threshold_krw
        if threshold is None:
            return {"status": "needs_rule", "year": request.as_of.year, "reason": "income_threshold_missing"}
        rate = None if not income else rule.lower_income_credit_bps if income <= threshold else rule.regular_credit_bps
        excess = {"contribution_krw": max(0, total_paid - rule.contribution_limit_krw),
                  "pension_credit_krw": max(0, request.pension_paid_krw - rule.pension_credit_ceiling_krw),
                  "combined_credit_krw": max(0, min(request.pension_paid_krw, rule.pension_credit_ceiling_krw) + request.other_eligible_pension_paid_krw - rule.combined_credit_ceiling_krw)}
        return {"status": "estimated", "rule": provenance,
                "remaining_contribution_krw": max(0, rule.contribution_limit_krw - total_paid) if total_known else None,
                "contribution_total_known": total_known, "non_credit_pension_paid_krw": request.non_credit_pension_paid_krw,
                "ignored_income_fields": ignored_income_fields,
                "eligible_credit_base_krw": eligible, "estimated_credit_krw": None if rate is None else round_won(Decimal(eligible) * rate / 10_000),
                "income_required": rate is None, "excess": excess, "limit_exceeded": any(excess.values())}
    raise ValueError("Tax rule and request types differ")


def expiry_warnings(rules, today):
    """Warn 14 days before continuous coverage ends, and during any gap.

    Coverage is chained across contiguous rules in the same scope, so a
    one-day successor does not silence the warning and a gap between rules
    still warns. Only rules whose verification date has arrived count as
    successors. ``days_remaining`` is negative once coverage has ended;
    ``successor_from`` names the next verified rule after a gap, if any.
    """
    scopes = {}
    for rule in rules:
        if rule.verified_at > today:
            continue
        scope = (rule.kind,
                 getattr(rule, "wrapper_type", None), getattr(rule, "asset_class", None),
                 getattr(rule, "policy", None))
        scopes.setdefault(scope, []).append(rule)
    warnings = []
    for (kind, *_), scoped in sorted(scopes.items(), key=lambda item: str(item[0])):
        scoped.sort(key=lambda rule: rule.effective_from)
        covering = [rule for rule in scoped if rule.effective_from <= today <= rule.effective_to]
        if covering:
            expiry = max(rule.effective_to for rule in covering)
            extended = True
            while extended:
                extended = False
                for rule in scoped:
                    if rule.effective_from > today and (rule.effective_from - expiry).days <= 1 \
                            and rule.effective_to > expiry:
                        expiry = rule.effective_to
                        extended = True
            if (expiry - today).days <= 14:
                successor = min((rule.effective_from for rule in scoped
                                 if (rule.effective_from - expiry).days > 1), default=None)
                warnings.append({"kind": kind, "effective_to": expiry.isoformat(),
                                 "days_remaining": (expiry - today).days,
                                 "successor_from": successor.isoformat() if successor else None})
        else:
            past = [rule for rule in scoped if rule.effective_to < today]
            if past:
                expiry = max(rule.effective_to for rule in past)
                successor = min((rule.effective_from for rule in scoped
                                 if rule.effective_from > today), default=None)
                warnings.append({"kind": kind, "effective_to": expiry.isoformat(),
                                 "days_remaining": (expiry - today).days,
                                 "successor_from": successor.isoformat() if successor else None})
    return warnings


@router.get("/rules")
def available_rules(_owner: Owner):
    catalog, synthetic = tax_review_catalog()
    active = [rule for rule in catalog["rules"] if rule.verified_at <= date.today()]
    return {"status": catalog["status"], "synthetic": synthetic, "years": sorted({rule.year for rule in active}), "rejected_count": catalog["rejected"],
            "warnings": catalog["warnings"], "expiry_warnings": expiry_warnings(catalog["rules"], date.today()),
            "rules": [{"kind": rule.kind, "year": rule.year, "version": rule.version,
                       "effective_from": rule.effective_from.isoformat(), "effective_to": rule.effective_to.isoformat()} for rule in active],
            "future_verified_years": sorted({rule.year for rule in catalog["rules"] if rule.verified_at > date.today()}),
            **({"verified_review": True, "preview_only": os.environ.get("WEALTHLENS_TEST_ONLY") == "1"}
               if catalog.get("verified_review") else {})}


@router.post("/evaluate")
def assess(data: Annotated[IsaAssessment | PensionAssessment, Field(discriminator="kind")], _owner: Owner, cfg: Config):
    catalog, synthetic = tax_review_catalog()
    result = evaluate(data, catalog["rules"], catalog["status"], verified_review=catalog.get("verified_review", False))
    if synthetic and "rule" in result:
        result["rule"] = {key: result["rule"][key] for key in ("id", "version", "year")}
    return {**result, "synthetic": synthetic}


def retirement_parameters(policy: str, year: int, *, freeze_current=False, rules=None):
    """An absent or future rule never silently inherits last year's policy."""
    candidates = [rule for rule in (read_rules() if rules is None else rules)
                  if isinstance(rule, RetirementRule) and rule.policy == policy
                  and rule.verified_at <= date.today()]
    exact = [rule for rule in candidates if rule.year == year]
    frozen = False
    if not exact and freeze_current and policy != "basic_pension":
        prior = [rule for rule in candidates if rule.year < year]
        if prior:
            latest = max(rule.year for rule in prior)
            exact = [rule for rule in prior if rule.year == latest]
            frozen = True
    if len(exact) != 1:
        return {"status": "needs_rule", "policy": policy, "requested_year": year,
                "basis_year": None, "parameters": None, "assumption": None}
    rule = exact[0]
    return {"status": "available", "policy": policy, "requested_year": year,
            "basis_year": rule.year, "parameters": dict(rule.parameters),
            "version": rule.version, "official_source": str(rule.official_source),
            "verified_at": rule.verified_at.isoformat(), "scope": rule.scope,
            "assumption": "현행 제도 고정 가정" if frozen else None}
