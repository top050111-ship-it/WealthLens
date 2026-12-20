"""Version two stores economic classification separately from legacy type and wrapper."""

from datetime import date
from calendar import monthrange
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from .hosted_auth import Input
from .ledger import (
    Account,
    AccountType,
    Asset,
    AssetType,
    BasisPoints,
    Bucket,
    Deposit,
    Liability,
    Money,
    Text,
    Workspace,
)

AssetClass = Literal[
    "cash",
    "time_deposit",
    "installment_savings",
    "kr_equity",
    "global_equity",
    "kr_bond",
    "global_bond",
    "mixed_fund",
    "real_estate_primary",
    "real_estate_investment",
    "listed_real_asset",
    "alternative",
    "insurance_surrender",
    "unclassified",
]
Liquidity = Literal["L0", "L1", "L2", "L3", "LX"]
SUBCLASSES = {
    "cash": {"demand", "money_market"},
    "time_deposit": {"fixed", "variable"},
    "installment_savings": {"regular", "flexible"},
    "kr_equity": {"stock", "equity_fund"},
    "global_equity": {"stock", "equity_fund", "hedged", "unhedged"},
    "kr_bond": {"short", "intermediate", "long"},
    "global_bond": {"hedged", "unhedged"},
    "mixed_fund": {"balanced", "tdf"},
    "real_estate_primary": {"apartment", "house", "other"},
    "real_estate_investment": {"residential", "commercial", "other"},
    "listed_real_asset": {"reit", "infrastructure"},
    "alternative": {"gold", "crypto", "other"},
    "insurance_surrender": {"life", "annuity", "other"},
    "unclassified": set(),
}


class ContributionBasis(Input):
    credited_principal_krw: Money | None = None
    uncredited_principal_krw: Money | None = None
    retirement_principal_krw: Money | None = None
    estimated_gains_krw: (
        Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)]
        | None
    ) = None


class AccountV2(Account):
    wrapper_type: AccountType
    pension_start_age: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None
    pension_start_date: date | None = None
    contribution_basis: ContributionBasis = Field(default_factory=ContributionBasis)
    tax_rule_status: Literal["needs_rule"] = "needs_rule"

    @model_validator(mode="after")
    def wrapper_matches(self):
        if self.type != self.wrapper_type:
            raise ValueError("기존 계좌 유형과 wrapper_type은 같아야 합니다.")
        return self


class BucketV2(Bucket):
    purpose: Literal[
        "emergency", "short_term", "retirement", "primary_residence", "other", "unknown"
    ] = "unknown"


class Allocation(Input):
    asset_class: AssetClass
    subclass: Text | None = None
    weight_bps: Annotated[int, Field(strict=True, gt=0, le=10000)]

    @model_validator(mode="after")
    def subclass_valid(self):
        if (
            self.subclass is not None
            and self.subclass not in SUBCLASSES[self.asset_class]
        ):
            raise ValueError("자산군과 subclass 조합을 확인하세요.")
        return self


class AssetDetails(Input):
    security_code: Text | None = None
    exchange: Text | None = None
    withholding_country: Annotated[str, Field(pattern=r"^[A-Z]{2}$")] | None = None
    bond_maturity: date | None = None
    ytm_bps: Annotated[int, Field(strict=True, ge=-2000, le=3000)] | None = None
    duration_band: Literal["short", "intermediate", "long"] | None = None
    fx_hedged: bool | None = None
    tdf_target_year: Annotated[int, Field(strict=True, ge=2000, le=9999)] | None = None
    estimated_value_krw: Money | None = None
    downsizing_year: Annotated[int, Field(strict=True, ge=2000, le=9999)] | None = None
    replacement_housing_krw: Money | None = None
    monthly_rent_krw: Money | None = None
    vacancy_bps: BasisPoints | None = None
    monthly_management_krw: Money | None = None
    surrender_value_krw: Money | None = None
    premiums_paid_krw: Money | None = None
    insurance_maturity: date | None = None
    include_in_net_worth: bool = True


class AssetV2(Asset):
    asset_class: AssetClass
    subclass: Text | None = None
    cost_basis_krw: Money | None = None
    acquired_at: date | None = None
    income_yield_bps: BasisPoints | None = None
    annual_fee_bps: BasisPoints | None = None
    liquidity_override: Liquidity | None = None
    sale_cost_bps: BasisPoints | None = None
    sale_delay_months: Annotated[int, Field(strict=True, ge=0, le=1200)] | None = None
    lookthrough_allocations: list[Allocation] | None = Field(
        default=None, min_length=1, max_length=14
    )
    classification_source: Literal[
        "user", "migration_inferred", "csv", "quick_preset", "unknown"
    ] = "unknown"
    classification_confidence: Literal["confirmed", "inferred", "needs_review"] = (
        "needs_review"
    )
    legacy_type: AssetType | None = None
    linked_liability_id: UUID | None = None
    details: AssetDetails = Field(default_factory=AssetDetails)

    @model_validator(mode="after")
    def classification_valid(self):
        if (
            self.subclass is not None
            and self.subclass not in SUBCLASSES[self.asset_class]
        ):
            raise ValueError("자산군과 subclass 조합을 확인하세요.")
        if (
            self.lookthrough_allocations is not None
            and sum(row.weight_bps for row in self.lookthrough_allocations) != 10000
        ):
            raise ValueError("look-through 비중 합계는 10000bp여야 합니다.")
        if self.acquired_at and self.acquired_at > self.valuation_date:
            raise ValueError("취득일은 평가일 이하여야 합니다.")
        return self


class LiabilityV2(Liability):
    liability_type: Literal[
        "mortgage",
        "jeonse_loan",
        "credit_loan",
        "student_loan",
        "card_installment",
        "other",
    ] = "other"
    linked_asset_id: UUID | None = None
    rate_type: Literal["fixed", "variable", "unknown"] = "unknown"
    repayment_method: Literal[
        "principal", "annuity", "interest_only", "bullet", "unknown"
    ] = "unknown"
    prepayment_fee_bps: BasisPoints | None = None


class DepositV2(Deposit):
    principal_krw: Money | None = None
    payment_day: Annotated[int, Field(strict=True, ge=1, le=31)] | None = None
    accumulated_contributions_krw: Money | None = None
    government_contribution: bool | None = None
    interest_payment: Literal["maturity", "monthly", "other", "unknown"] = "unknown"
    tax_method: Literal["catalog", "user_entered", "unknown"] = "unknown"
    early_termination_rate_bps: BasisPoints | None = None

    def payment_dates(self):
        if self.payment_day is None:
            yield from super().payment_dates()
            return
        end_month = self.matures.year * 12 + self.matures.month - 1
        for index in range(self.opens.year * 12 + self.opens.month, end_month + 1):
            year, month = divmod(index, 12)
            day = min(self.payment_day, monthrange(year, month + 1)[1])
            payment = date(year, month + 1, day)
            if payment >= self.matures:
                break
            yield payment


class WorkspaceV2(Workspace):
    version: Literal[2] = 2
    accounts: list[AccountV2] = Field(default_factory=list, max_length=100)
    buckets: list[BucketV2] = Field(default_factory=list, max_length=100)
    assets: list[AssetV2] = Field(default_factory=list, max_length=200)
    liabilities: list[LiabilityV2] = Field(default_factory=list, max_length=100)
    deposits: list[DepositV2] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def new_references(self):
        assets = {row.id: row for row in self.assets}
        debts = {row.id: row for row in self.liabilities}
        for asset in self.assets:
            if asset.linked_liability_id is not None:
                debt = debts.get(asset.linked_liability_id)
                if debt is None or debt.linked_asset_id not in (None, asset.id):
                    raise ValueError("연결 부채 참조를 확인하세요.")
        for debt in self.liabilities:
            if debt.linked_asset_id is not None:
                asset = assets.get(debt.linked_asset_id)
                if asset is None or asset.linked_liability_id not in (None, debt.id):
                    raise ValueError("연결 자산 참조를 확인하세요.")
        for contract in self.deposits:
            asset = assets[contract.asset_id]
            due = (
                sum(day <= asset.valuation_date for day in contract.payment_dates())
                + int(contract.opening_contribution_included)
            ) * contract.monthly_contribution_krw
            if any(
                value is not None and value < due
                for value in (
                    contract.principal_krw,
                    contract.accumulated_contributions_krw,
                )
            ):
                raise ValueError("원금·누적 납입액이 약정 납입액보다 적습니다.")
            if (
                contract.principal_krw is not None
                and contract.accumulated_contributions_krw is not None
                and contract.principal_krw < contract.accumulated_contributions_krw
            ):
                raise ValueError("원금이 누적 납입액보다 적습니다.")
        return self
