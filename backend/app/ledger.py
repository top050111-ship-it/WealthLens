"""Validated core entities and deterministic won-based ledger calculations."""

from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal
from uuid import UUID

import re

from pydantic import BeforeValidator, Field, HttpUrl, StringConstraints, ValidationError, model_validator

from .hosted_auth import Input

Money = Annotated[int, Field(strict=True, ge=0, le=100_000_000_000)]
BasisPoints = Annotated[int, Field(strict=True, ge=0, le=10_000)]
def clean_text(value: str):
    if isinstance(value, str) and re.search(r"[\x00-\x1f\x7f-\x9f]", value):
        raise ValueError("제어문자는 사용할 수 없습니다.")
    return value


def clean_note(value: str):
    if isinstance(value, str) and re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", value):
        raise ValueError("줄바꿈·탭 이외의 제어문자는 사용할 수 없습니다.")
    return value


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120), BeforeValidator(clean_text)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2_000), BeforeValidator(clean_note)]
AccountType = Literal["general", "isa", "pension", "irp", "dc", "youth_savings", "housing", "tax_free"]
AssetType = Literal["cash", "deposit", "bond", "equity", "fund", "pension", "alternative", "property", "insurance"]


class Account(Input):
    id: UUID
    name: Text
    institution: Text
    type: AccountType
    isa_variant: Literal["standard", "reduced"] | None = None
    opened: date
    maturity: date | None = None

    @model_validator(mode="after")
    def check_dates(self):
        if self.isa_variant is not None and self.type != "isa":
            raise ValueError("ISA 가입 유형은 ISA 계좌에만 입력하세요.")
        if self.maturity and self.maturity <= self.opened:
            raise ValueError("만기일은 개설일 이후여야 합니다.")
        return self


class Bucket(Input):
    id: UUID
    name: Text
    target_krw: Money
    due: date


class Quote(Input):
    krw_per_usd: Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=4)]
    as_of: date
    source: HttpUrl


class Asset(Input):
    id: UUID
    csv_code: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9._-]{0,39}$")] | None = None
    account_id: UUID
    bucket_id: UUID | None = None
    name: Text
    type: AssetType
    currency: Literal["KRW", "USD"] = "KRW"
    minor_value: Money
    valuation_date: date
    quote: Quote | None = None

    @model_validator(mode="after")
    def check_quote(self):
        if self.quote and (self.currency != "USD" or self.quote.as_of > self.valuation_date):
            raise ValueError("달러 환율은 평가일 이후의 자료를 사용할 수 없습니다.")
        return self

    def value_krw(self):
        if self.currency == "KRW":
            return self.minor_value
        if self.quote is not None:
            return round_won(Decimal(self.minor_value) / 100 * self.quote.krw_per_usd)
        return None


class Liability(Input):
    id: UUID
    name: Text
    balance_krw: Money
    annual_rate_bps: BasisPoints
    monthly_payment_krw: Money
    maturity: date | None = None

    def next_month(self):
        interest = round_won(Decimal(self.balance_krw) * self.annual_rate_bps / 120_000)
        payment = min(self.monthly_payment_krw, self.balance_krw + interest)
        return {
            "interest_krw": interest,
            "principal_paid_krw": max(0, payment - interest),
            "balance_after_krw": self.balance_krw + interest - payment,
        }


class Deposit(Input):
    asset_id: UUID
    opens: date
    matures: date
    annual_rate_bps: BasisPoints
    opening_contribution_included: Annotated[bool, Field(strict=True)] = True
    monthly_contribution_krw: Money = 0
    interest_tax_bps: BasisPoints | None = None

    @model_validator(mode="after")
    def check_term(self):
        if not 0 < (self.matures - self.opens).days <= 365 * 30:
            raise ValueError("예적금 만기는 개설 후 30년 이내여야 합니다.")
        return self

    def payment_dates(self):
        end_month = self.matures.year * 12 + self.matures.month - 1
        for index in range(self.opens.year * 12 + self.opens.month, end_month + 1):
            year, month = divmod(index, 12)
            day = min(self.opens.day, monthrange(year, month + 1)[1])
            payment = date(year, month + 1, day)
            if payment >= self.matures:
                break
            yield payment

    def proceeds(self, principal: int, recorded_on: date):
        # A maturity-day valuation is the received balance: do not add interest again.
        if recorded_on >= self.matures:
            return {"gross_krw": principal, "interest_krw": 0, "net_krw": principal}
        if not self.opening_contribution_included:
            principal += self.monthly_contribution_krw
        # The valuation contains contributions made through recorded_on.
        basis_days = principal * (self.matures - self.opens).days
        future = 0
        if self.monthly_contribution_krw:
            # Fixed monthly savings use one contribution per anniversary month.
            for payment in self.payment_dates():
                if payment > recorded_on:
                    future += self.monthly_contribution_krw
                # Recorded installments were in the current principal. Adjust their
                # accrual start just as for future installments.
                days = (self.matures - payment).days if payment > recorded_on else -(payment - self.opens).days
                basis_days += self.monthly_contribution_krw * days
        interest = round_won(Decimal(basis_days) * self.annual_rate_bps / 3_650_000)
        gross = principal + future + interest
        tax = None if self.interest_tax_bps is None else round_won(Decimal(interest) * self.interest_tax_bps / 10_000)
        return {"gross_krw": gross, "interest_krw": interest, "net_krw": None if tax is None else gross - tax}


class JournalEntry(Input):
    id: UUID
    restored_from: UUID | None = None
    version: Annotated[int, Field(strict=True, ge=1, le=200)]
    title: Text
    hypothesis: Note
    evidence: HttpUrl | None = None
    revisit_condition: Note
    as_of: date
    conclusion: Literal["open", "supported", "refuted", "insufficient"]


class Workspace(Input):
    version: Literal[1] = 1
    as_of: date
    accounts: list[Account] = Field(default_factory=list, max_length=100)
    buckets: list[Bucket] = Field(default_factory=list, max_length=100)
    assets: list[Asset] = Field(default_factory=list, max_length=200)
    liabilities: list[Liability] = Field(default_factory=list, max_length=100)
    deposits: list[Deposit] = Field(default_factory=list, max_length=100)
    journal: list[JournalEntry] = Field(default_factory=list, max_length=500)
    spending_krw: Money | None = None
    concentration_bps: BasisPoints | None = None

    @model_validator(mode="after")
    def check_references(self):
        # Preserve locations for backup dry-run errors; never include a submitted value.
        for field in ("accounts", "buckets", "assets", "liabilities"):
            seen = set()
            for index, item in enumerate(getattr(self, field)):
                if item.id in seen:
                    invalid_reference((field, index, "id"), "같은 유형에 중복된 ID가 있습니다.")
                seen.add(item.id)
        accounts = keyed(self.accounts)
        buckets = keyed(self.buckets)
        assets = keyed(self.assets)
        keyed(self.liabilities)
        if any(account.opened > self.as_of for account in self.accounts):
            raise ValueError("계좌 개설일은 장부 기준일 이하여야 합니다.")
        codes = set()
        for index, asset in enumerate(self.assets):
            if asset.csv_code:
                code_key = (asset.account_id, asset.csv_code)
                if code_key in codes:
                    invalid_reference(("assets", index, "csv_code"), "계좌 안의 CSV 코드가 중복됩니다.")
                codes.add(code_key)
            account = accounts.get(asset.account_id)
            if not account or not account.opened <= asset.valuation_date <= self.as_of:
                invalid_reference(("assets", index, "account_id" if not account else "valuation_date"), "보유 자산의 계좌와 평가일을 확인하세요.")
            if asset.bucket_id is not None and asset.bucket_id not in buckets:
                invalid_reference(("assets", index, "bucket_id"), "보유 자산이 연결된 버킷을 확인하세요.")
        deposit_ids = set()
        for index, deposit in enumerate(self.deposits):
            asset = assets.get(deposit.asset_id)
            if (not asset or asset.type != "deposit" or asset.currency != "KRW"
                    or deposit.asset_id in deposit_ids or not deposit.opens <= asset.valuation_date <= deposit.matures):
                invalid_reference(("deposits", index, "asset_id"), "예적금 계약과 원화 자산의 연결 및 기준일을 확인하세요.")
            deposit_ids.add(deposit.asset_id)
            if not deposit.opening_contribution_included and asset.valuation_date != deposit.opens:
                invalid_reference(("deposits", index, "opening_contribution_included"), "초회 별도 납입은 가입일 평가에서만 사용할 수 있습니다.")
            recorded = sum(day <= asset.valuation_date for day in deposit.payment_dates())
            included = recorded + int(deposit.opening_contribution_included)
            if included * deposit.monthly_contribution_krw > asset.minor_value:
                invalid_reference(("deposits", index, "opening_contribution_included"), "적금 원금이 초회를 포함한 기준일까지의 약정 납입액보다 적습니다.")
        versions: dict[UUID, JournalEntry] = {}
        for item in self.journal:
            previous = versions.get(item.id)
            if item.as_of > self.as_of or item.version != (previous.version + 1 if previous else 1):
                raise ValueError("저널의 기준일과 버전 순서를 확인하세요.")
            if previous and item.as_of < previous.as_of:
                raise ValueError("후속 저널의 날짜는 이전 버전 이후여야 합니다.")
            versions[item.id] = item
        return self


def keyed(items):
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError("같은 유형에 중복된 ID가 있습니다.")
    return result


def invalid_reference(location, reason):
    raise ValidationError.from_exception_data("Workspace", [
        {"type": "value_error", "loc": location, "input": None, "ctx": {"error": ValueError(reason)}}
    ])


def round_won(amount: Decimal):
    return int(amount.to_integral_value(rounding=ROUND_HALF_UP))


def ledger_summary(workspace: Workspace):
    values = {asset.id: asset.value_krw() for asset in workspace.assets}
    missing = [asset.id for asset in workspace.assets if values[asset.id] is None]
    valued = {key: value for key, value in values.items() if value is not None}
    total = sum(valued.values())
    liabilities = sum(debt.balance_krw for debt in workspace.liabilities)
    complete = not missing
    equity = total - liabilities if complete else None
    cash = sum(valued.get(asset.id, 0) for asset in workspace.assets if asset.type == "cash")
    cash_complete = all(asset.id in valued for asset in workspace.assets if asset.type == "cash")
    by_type: dict[str, int] = {}
    buckets = []
    for asset in workspace.assets:
        if asset.id in valued:
            by_type[asset.type] = by_type.get(asset.type, 0) + valued[asset.id]
    for bucket in workspace.buckets:
        assets = [asset for asset in workspace.assets if asset.bucket_id == bucket.id]
        amount = sum(valued.get(asset.id, 0) for asset in assets)
        coverage = all(asset.id in valued for asset in assets)
        buckets.append({
            "id": bucket.id, "name": bucket.name, "valued_krw": amount,
            "target_krw": bucket.target_krw, "due": bucket.due, "past_due": bucket.due < workspace.as_of,
            "progress": amount / bucket.target_krw if coverage and bucket.target_krw else None,
        })
    holdings = keyed(workspace.assets)
    concentrated = [
        {"id": asset.id, "name": asset.name, "ratio": valued[asset.id] / equity}
        for asset in workspace.assets
        if asset.type in ("equity", "fund") and equity and equity > 0 and workspace.concentration_bps is not None
        and valued[asset.id] * 10_000 > equity * workspace.concentration_bps
    ]
    return {
        "as_of": workspace.as_of, "known_assets_krw": total, "total_debt_krw": liabilities, "net_worth_krw": equity,
        "missing_valuations": missing, "valued_by_type_krw": by_type, "buckets": buckets,
        "cash_months": cash / workspace.spending_krw if cash_complete and workspace.spending_krw else None,
        "concentration_threshold_bps": workspace.concentration_bps, "concentrated": concentrated,
        "concentration_applicable": equity is not None and equity > 0 and workspace.concentration_bps is not None,
        "next_debt_payments": [{"id": debt.id, "name": debt.name, "maturity": debt.maturity,
                                "negative_amortization": debt.monthly_payment_krw < debt.next_month()["interest_krw"],
                                "interest_only": debt.balance_krw > 0 and debt.monthly_payment_krw == debt.next_month()["interest_krw"],
                                "past_due": bool(debt.maturity and debt.maturity < workspace.as_of),
                                **debt.next_month()} for debt in workspace.liabilities],
        "deposit_maturities": [
            {"id": deposit.asset_id, "maturity": deposit.matures,
             **deposit.proceeds(holdings[deposit.asset_id].minor_value, holdings[deposit.asset_id].valuation_date)}
            for deposit in sorted(workspace.deposits, key=lambda item: item.matures)
        ],
    }
