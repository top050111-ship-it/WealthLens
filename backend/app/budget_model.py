"""Lightweight manual household records, separate from retirement spending."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from pydantic import Field, model_validator
from .hosted_auth import Input
from .ledger import Money, Text, Note

Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


class Category(Input):
    id: UUID
    name: Text
    essential: bool = False


class MonthlyBudget(Input):
    month: Month
    category_id: UUID
    amount_krw: Money


class Actual(Input):
    id: UUID
    day: date
    flow: Literal["income", "expense", "saving"]
    category_id: UUID | None = None
    amount_krw: Money
    transaction_id: UUID | None = None
    bucket_id: UUID | None = None
    memo: Note | None = None
    source: Literal["manual", "csv"] = "manual"

    @model_validator(mode="after")
    def references(self):
        if self.amount_krw == 0 and self.flow != "income":
            raise ValueError("지출·적립은 양의 금액이어야 합니다.")
        if self.flow == "expense" and self.category_id is None:
            raise ValueError("지출은 직접 선택한 카테고리가 필요합니다.")
        if self.flow != "expense" and self.category_id is not None:
            raise ValueError("카테고리는 지출에만 사용하세요.")
        if self.flow != "saving" and self.bucket_id is not None:
            raise ValueError("버킷 연결은 적립 기록에만 사용하세요.")
        if self.day > date.today():
            raise ValueError("실제 기록은 오늘 이후일 수 없습니다.")
        return self


class Recurring(Input):
    id: UUID
    name: Text
    amount_krw: Money
    cadence: Literal["weekly", "monthly", "quarterly", "yearly"]
    next_payment: date
    active: bool = True
    review_candidate: bool = False
    usage_note: Note | None = None


class Completion(Input):
    month: Month
    complete: bool = False


class BudgetPlan(Input):
    version: Literal[1] = 1
    categories: list[Category] = Field(default_factory=list, max_length=100)
    budgets: list[MonthlyBudget] = Field(default_factory=list, max_length=5000)
    actuals: list[Actual] = Field(default_factory=list, max_length=5000)
    recurring: list[Recurring] = Field(default_factory=list, max_length=500)
    months: list[Completion] = Field(default_factory=list, max_length=120)

    @model_validator(mode="after")
    def unique_and_complete(self):
        for rows, key in [
            (self.categories, lambda r: r.id),
            (self.actuals, lambda r: r.id),
            (self.recurring, lambda r: r.id),
            (self.budgets, lambda r: (r.month, r.category_id)),
            (self.months, lambda r: r.month),
        ]:
            if len({key(r) for r in rows}) != len(rows):
                raise ValueError("ID·월/카테고리 예산·완료 월은 중복될 수 없습니다.")
        categories = {c.id for c in self.categories}
        if any(b.category_id not in categories for b in self.budgets) or any(
            a.category_id is not None and a.category_id not in categories
            for a in self.actuals
        ):
            raise ValueError("존재하는 지출 카테고리를 선택하세요.")
        links = [a.transaction_id for a in self.actuals if a.transaction_id]
        if len(set(links)) != len(links):
            raise ValueError("하나의 거래는 하나의 실제 기록에만 연결할 수 있습니다.")
        current = date.today().strftime("%Y-%m")
        if any(m.complete and m.month >= current for m in self.months):
            raise ValueError("진행 중/미래 월은 실제 기록 완료로 확인할 수 없습니다.")
        months = (
            {b.month for b in self.budgets}
            | {a.day.strftime("%Y-%m") for a in self.actuals}
            | {m.month for m in self.months}
        )
        for month in months:
            date.fromisoformat(month + "-01")
        if len(months) > 120:
            raise ValueError("예산·실제 기록은 서로 다른120개월 이하여야 합니다.")
        return self
