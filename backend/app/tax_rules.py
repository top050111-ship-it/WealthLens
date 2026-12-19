"""Version-selected tax estimates with an explicit official-source catalog."""

import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, HttpUrl, TypeAdapter, model_validator

from .hosted_auth import Input, Owner
from .ledger import BasisPoints, Money, Text, round_won

router = APIRouter(prefix="/api/v1/tax")


class Rule(Input):
    id: Text
    version: Text
    year: Annotated[int, Field(strict=True, ge=2000, le=9999)]
    effective_from: date
    effective_to: date
    official_source: HttpUrl
    legal_basis: Text
    verified_at: date

    @model_validator(mode="after")
    def evidence(self):
        host = self.official_source.host or ""
        if self.official_source.scheme != "https" or not host.endswith(".go.kr"):
            raise ValueError("공식 정부 HTTPS 원문 주소가 필요합니다.")
        if self.effective_from > self.effective_to or self.verified_at < self.effective_from:
            raise ValueError("시행 기간과 확인일을 확인하세요.")
        if self.effective_from.year != self.year or self.effective_to.year != self.year:
            raise ValueError("규칙은 한 과세연도 안에서 적용됩니다.")
        return self


class IsaRule(Rule):
    kind: Literal["isa"]
    annual_limit_krw: Money
    lifetime_limit_krw: Money
    term_years: Annotated[int, Field(strict=True, ge=1, le=20)]
    standard_exempt_krw: Money
    reduced_exempt_krw: Money
    excess_tax_bps: BasisPoints


class PensionRule(Rule):
    kind: Literal["pension"]
    contribution_limit_krw: Money
    pension_credit_ceiling_krw: Money
    combined_credit_ceiling_krw: Money
    lower_income_threshold_krw: Money
    lower_income_credit_bps: BasisPoints
    regular_credit_bps: BasisPoints


Catalog = TypeAdapter(list[Annotated[IsaRule | PensionRule, Field(discriminator="kind")]])


def read_rules():
    filename = os.environ.get("WEALTHLENS_TAX_CATALOG")
    if not filename:
        return []
    try:
        with Path(filename).open("rb") as handle:
            content = handle.read(262_145)
        if len(content) > 262_144:
            raise ValueError("too big")
        rules = Catalog.validate_json(content)
        versions = {(rule.id, rule.version) for rule in rules}
        if len(versions) != len(rules):
            raise ValueError("version already used")
        ordered = sorted(rules, key=lambda rule: (rule.kind, rule.effective_from))
        for left, right in zip(ordered, ordered[1:]):
            if left.kind == right.kind and left.effective_to >= right.effective_from:
                raise ValueError("overlapping rules")
        return rules
    except (OSError, ValueError):
        raise HTTPException(503, "검증된 세제 규칙 파일을 읽을 수 없습니다.") from None


class IsaAssessment(Input):
    kind: Literal["isa"]
    as_of: date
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
    employment_income_krw: Money
    pension_paid_krw: Money
    other_eligible_pension_paid_krw: Money


def evaluate(request: IsaAssessment | PensionAssessment, rules):
    rule = next((item for item in rules if item.kind == request.kind
                 and item.effective_from <= request.as_of <= item.effective_to and item.verified_at <= date.today()), None)
    if rule is None:
        return {"status": "needs_rule", "year": request.as_of.year}
    provenance = {"id": rule.id, "version": rule.version, "official_source": rule.official_source,
                  "legal_basis": rule.legal_basis, "verified_at": rule.verified_at, "year": rule.year}
    if isinstance(request, IsaAssessment) and isinstance(rule, IsaRule):
        annual = rule.annual_limit_krw + request.eligible_carry_krw - request.paid_current_krw
        lifetime = rule.lifetime_limit_krw - request.lifetime_paid_krw
        exempt = rule.standard_exempt_krw if request.variant == "standard" else rule.reduced_exempt_krw
        year = request.opened.year + rule.term_years
        if year > 9999:
            raise HTTPException(422, "개설일을 확인하세요.")
        try:
            earliest_exit = request.opened.replace(year=year)
        except ValueError:
            earliest_exit = request.opened.replace(year=year, day=28)
        tax = round_won(Decimal(max(0, request.eligible_net_gain_krw - exempt)) * rule.excess_tax_bps / 10_000)
        return {"status": "estimated", "rule": provenance, "remaining_contribution_krw": max(0, min(annual, lifetime)),
                "earliest_exit": earliest_exit, "term_met": request.as_of >= earliest_exit,
                "estimated_tax_krw": tax if request.as_of >= earliest_exit else None}
    if isinstance(request, PensionAssessment) and isinstance(rule, PensionRule):
        paid = request.pension_paid_krw + request.other_eligible_pension_paid_krw
        eligible = min(min(request.pension_paid_krw, rule.pension_credit_ceiling_krw) +
                       request.other_eligible_pension_paid_krw, rule.combined_credit_ceiling_krw)
        rate = rule.lower_income_credit_bps if request.employment_income_krw <= rule.lower_income_threshold_krw else rule.regular_credit_bps
        return {"status": "estimated", "rule": provenance, "remaining_contribution_krw": max(0, rule.contribution_limit_krw - paid),
                "eligible_credit_base_krw": eligible, "estimated_credit_krw": round_won(Decimal(eligible) * rate / 10_000)}
    raise ValueError("Tax rule and request types differ")


@router.get("/rules")
def available_rules(_owner: Owner):
    return [rule for rule in read_rules() if rule.verified_at <= date.today()]


@router.post("/evaluate")
def assess(data: Annotated[IsaAssessment | PensionAssessment, Field(discriminator="kind")], _owner: Owner):
    return evaluate(data, read_rules())
