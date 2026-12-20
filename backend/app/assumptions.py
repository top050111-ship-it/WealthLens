"""Versioned editorial assumptions, not institution forecasts or investment advice."""

from pathlib import Path
from typing import Annotated, Literal
from datetime import date

import numpy as np
from fastapi import APIRouter
from pydantic import Field, HttpUrl, model_validator

from .hosted_auth import Input, Owner
from .ledger import Text, Note

router = APIRouter(prefix="/api/v1/assumptions")
Rate = Annotated[int, Field(strict=True, ge=-2000, le=3000)]
Risk = Annotated[int, Field(strict=True, ge=0, le=8000)]


class Sleeve(Input):
    key: Text
    annual_return_bps: Rate | None
    annual_volatility_bps: Risk | None
    correlation_key: Text | None
    income_return_bps: Rate | None = None
    price_return_bps: Rate | None = None

    @model_validator(mode="after")
    def components(self):
        if (self.annual_return_bps is None) != (self.annual_volatility_bps is None):
            raise ValueError("수익률과 변동성은 함께 입력하거나 함께 비우세요.")
        if (
            self.income_return_bps is not None
            and self.price_return_bps is not None
            and self.income_return_bps + self.price_return_bps != self.annual_return_bps
        ):
            raise ValueError("소득수익과 가격수익 합계는 총수익이어야 합니다.")
        return self


class AssumptionSet(Input):
    id: Text
    version: Text
    source_name: Text
    source_url: HttpUrl
    as_of: date
    horizon_years: Annotated[int, Field(strict=True, ge=1, le=60)]
    currency_basis: Literal["KRW_nominal_pretax_arithmetic_total_return"]
    reviewed_at: date
    notes: Note
    costs_included: Literal[False] = False
    advanced_negative_inflation: bool = False
    inflation_bps: Annotated[int, Field(strict=True, ge=-1000, le=1000)] = 200
    preset: Literal["reference", "conservative", "optimistic", "custom"] = "reference"
    sleeves: list[Sleeve] = Field(min_length=1, max_length=24)
    correlation_keys: list[Text] = Field(min_length=1, max_length=24)
    correlations_bps: list[
        list[Annotated[int, Field(strict=True, ge=-10000, le=10000)]]
    ] = Field(max_length=24)

    @model_validator(mode="after")
    def check(self):
        n = len(self.correlation_keys)
        if len(set(self.correlation_keys)) != n or len(
            {s.key for s in self.sleeves}
        ) != len(self.sleeves):
            raise ValueError("가정 키는 중복될 수 없습니다.")
        if self.inflation_bps < 0 and not self.advanced_negative_inflation:
            raise ValueError("음수 물가는 고급 옵션을 명시하세요.")
        if self.reviewed_at < self.as_of:
            raise ValueError("검토일은 기준일 이후여야 합니다.")
        if any(
            s.correlation_key and s.correlation_key not in self.correlation_keys
            for s in self.sleeves
        ):
            raise ValueError("슬리브 상관 키가 없습니다.")
        if len(self.correlations_bps) != n or any(
            len(row) != n for row in self.correlations_bps
        ):
            raise ValueError("상관 행렬 크기를 확인하세요.")
        raw = np.array(self.correlations_bps, dtype=float) / 10000
        if not np.array_equal(raw, raw.T) or not np.all(np.diag(raw) == 1):
            raise ValueError("상관 행렬은 대칭·대각 1이어야 합니다.")
        if np.linalg.eigvalsh(raw)[0] < -1e-10:
            raise ValueError("상관 행렬은 PSD여야 합니다. 자동 보정하지 않습니다.")
        return self


def default_set():
    return AssumptionSet.model_validate_json(
        (Path(__file__).parent / "data" / "assumptions-v1.json").read_text()
    )


def sensitivity(source: AssumptionSet, mode: str):
    data = source.model_dump(mode="json")
    data["preset"] = mode
    data["inflation_bps"] = {"reference": 200, "conservative": 250, "optimistic": 180}[
        mode
    ]
    if mode == "reference":
        return AssumptionSet.model_validate(data)
    for row in data["sleeves"]:
        if row["annual_return_bps"] is None or row["key"] in (
            "time_deposit",
            "installment_savings",
        ):
            continue
        key = row["key"]
        equity_property = key.startswith(
            ("kr_equity", "global_equity", "real_estate", "listed_real")
        )
        bond = "bond" in key
        change = (
            (-150 if equity_property else -50 if bond or key == "cash" else 0)
            if mode == "conservative"
            else (100 if equity_property else 30 if bond else 0)
        )
        row["annual_return_bps"] += change
        if row["price_return_bps"] is not None:
            row["price_return_bps"] += change
        row["annual_volatility_bps"] = round(
            row["annual_volatility_bps"] * (1.15 if mode == "conservative" else 0.90)
        )
    if mode == "conservative":
        # A PSD-preserving common crisis component for the risky block; cash stays independent.
        data["correlations_bps"] = [
            [
                10000 if i == j else 0 if i == 0 or j == 0 else min(9500, value + 1000)
                for j, value in enumerate(row)
            ]
            for i, row in enumerate(data["correlations_bps"])
        ]
    return AssumptionSet.model_validate(data)


def assumption_warnings(data: AssumptionSet):
    return [
        s.key + ": 장기 가정으로 이례적"
        for s in data.sleeves
        if "equity" in s.key
        and s.annual_return_bps is not None
        and (s.annual_return_bps > 1200 or s.annual_volatility_bps < 500)
    ]


@router.get("")
def catalog(owner: Owner):
    base = default_set()
    return {
        "sets": [
            sensitivity(base, mode)
            for mode in ("reference", "conservative", "optimistic")
        ]
    }


@router.post("/validate")
def validate(data: AssumptionSet, owner: Owner):
    return {"assumption_set": data, "warnings": assumption_warnings(data)}
