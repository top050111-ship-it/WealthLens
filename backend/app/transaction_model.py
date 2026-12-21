"""Explicit opening quantities and user-recorded movements; existing ledger schemas stay intact."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated, Literal
from uuid import UUID
from pydantic import Field, model_validator
from .hosted_auth import Input
from .ledger import Money, Quote, Note

Quantity = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=8)]
Price = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=8)]
Kind = Literal[
    "buy",
    "sell",
    "deposit",
    "withdraw",
    "dividend",
    "interest",
    "fee",
    "transfer",
    "deposit_contribution",
    "deposit_maturity",
    "debt_repayment",
]
MAX_TRANSACTIONS = 5000
MAX_TRANSACTION_BYTES = 8 * 1024 * 1024


class FxQuote(Quote):
    observed_at: datetime

    @model_validator(mode="after")
    def timestamp(self):
        if self.source.username is not None or self.source.password is not None:
            raise ValueError("환율 출처 URL에 로그인 정보를 넣지 마세요.")
        if (
            self.observed_at.tzinfo is None
            or self.observed_at.utcoffset() is None
            or self.observed_at.date() != self.as_of
            or self.observed_at > datetime.now(timezone.utc)
        ):
            raise ValueError("환율 관측 시각에는 시간대와 동일 기준일이 필요합니다.")
        return self


class OpeningPosition(Input):
    asset_id: UUID
    journal_ids: list[UUID] = Field(default_factory=list, max_length=20)
    quantity: Quantity
    cost_basis_krw: Money | None = None

    @model_validator(mode="after")
    def zero_basis(self):
        if self.quantity == 0 and self.cost_basis_krw not in (None, 0):
            raise ValueError("수량0인 초기 포지션에 양수 원가를 둘 수 없습니다.")
        return self


class OpeningCash(Input):
    cash_asset_id: UUID
    balance_minor: Money


class Mark(Input):
    asset_id: UUID
    unit_price: Price
    quote: Quote | None = None


class Trade(Input):
    id: UUID
    journal_ids: list[UUID] = Field(default_factory=list, max_length=20)
    kind: Kind
    account_id: UUID
    cash_asset_id: UUID
    asset_id: UUID | None = None
    liability_id: UUID | None = None
    to_cash_asset_id: UUID | None = None
    traded_on: date
    quantity: Quantity | None = None
    unit_price: Price | None = None
    amount_minor: Money
    currency: Literal["KRW", "USD"] = "KRW"
    quote: FxQuote | None = None
    fee_minor: Money = 0
    tax_minor: Money = 0
    interest_minor: Money = 0
    memo: Note | None = None
    source: Literal["manual", "csv", "system"] = "manual"
    voided: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def fields_for_kind(self):
        if self.currency == "USD" and (
            self.quote is None or self.quote.as_of > self.traded_on
        ):
            raise ValueError(
                "외화 거래에는 거래일 이후가 아닌 환율 출처·기준일이 필요합니다."
            )
        if self.currency == "KRW" and self.quote is not None:
            raise ValueError("원화 거래에는 환율을 넣지 않습니다.")
        if self.kind in ("buy", "sell"):
            if (
                not self.asset_id
                or not self.quantity
                or self.unit_price is None
                or self.unit_price <= 0
            ):
                raise ValueError("매수/매도는 대상·양수 수량·단가가 필요합니다.")
            with localcontext() as context:
                context.prec = 64
                expected = int(
                    (
                        self.quantity
                        * self.unit_price
                        * (100 if self.currency == "USD" else 1)
                    ).quantize(Decimal(1), rounding=ROUND_HALF_UP)
                )
            if expected != self.amount_minor:
                raise ValueError("수량×단가와 통화 최소단위 금액이 일치해야 합니다.")
        elif self.quantity is not None or self.unit_price is not None:
            raise ValueError(
                "수량·단가는 매수/매도에만 입력하세요. 예적금 원금은 금액으로 기록합니다."
            )
        if (
            self.kind in ("deposit_contribution", "deposit_maturity")
            and not self.asset_id
        ):
            raise ValueError("예적금 거래에는 대상 자산이 필요합니다.")
        if self.kind == "transfer" and not self.to_cash_asset_id:
            raise ValueError("이체에는 받는 현금 자산이 필요합니다.")
        if self.kind != "transfer" and self.to_cash_asset_id:
            raise ValueError("받는 현금은 이체에만 사용합니다.")
        if self.kind == "debt_repayment" and not self.liability_id:
            raise ValueError("부채 상환에는 부채 참조가 필요합니다.")
        if self.kind != "debt_repayment" and self.liability_id:
            raise ValueError("부채 참조는 부채 상환에만 사용합니다.")
        if (
            self.kind not in ("deposit_maturity", "debt_repayment")
            and self.interest_minor
        ):
            raise ValueError("별도 이자는 만기/부채 상환에만 입력합니다.")
        if (
            self.kind in ("deposit", "withdraw", "fee", "transfer", "debt_repayment")
            and self.asset_id
        ):
            raise ValueError("이 거래는 현금/부채 참조만 사용합니다.")
        if self.kind in ("fee", "deposit") and (self.fee_minor or self.tax_minor):
            raise ValueError("입금/수수료 거래의 부대 비용은 별도 행으로 입력하세요.")
        if (
            self.kind in ("sell", "dividend", "interest", "deposit_maturity")
            and self.fee_minor + self.tax_minor
            > self.amount_minor + self.interest_minor
        ):
            raise ValueError("수령액보다 수수료·세금이 클 수 없습니다.")
        if self.amount_minor <= 0:
            raise ValueError("거래 금액은 양수여야 합니다.")
        return self


class TransactionPlan(Input):
    version: Literal[1] = 1
    opening_date: date
    as_of: date
    positions: list[OpeningPosition] = Field(default_factory=list, max_length=200)
    cash: list[OpeningCash] = Field(default_factory=list, max_length=200)
    liability_balances: dict[UUID, Money] = Field(default_factory=dict, max_length=100)
    marks: list[Mark] = Field(default_factory=list, max_length=200)
    trades: list[Trade] = Field(default_factory=list, max_length=MAX_TRANSACTIONS)
    allow_backdated_gaps: bool = False
    opening_balances_confirmed: bool = False
    valuation_choice: Literal["manual", "transactions"] | None = None

    @model_validator(mode="after")
    def dates_and_ids(self):
        if self.opening_date > self.as_of or self.as_of > date.today():
            raise ValueError("확인된 과거 초기일~기준일 범위를 입력하세요.")
        for rows, field in [
            (self.positions, "asset_id"),
            (self.cash, "cash_asset_id"),
            (self.marks, "asset_id"),
            (self.trades, "id"),
        ]:
            if len({getattr(r, field) for r in rows}) != len(rows):
                raise ValueError("초기값·평가값·거래 ID가 중복됩니다.")
        if any(not self.opening_date <= t.traded_on <= self.as_of for t in self.trades):
            raise ValueError("거래일은 초기일 이후·기준일 이하여야 합니다.")
        if any(m.quote and m.quote.as_of > self.as_of for m in self.marks):
            raise ValueError("평가 환율은 기준일 이후일 수 없습니다.")
        return self
