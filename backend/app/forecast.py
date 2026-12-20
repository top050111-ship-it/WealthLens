"""Independent, seed-reproducible multi-asset model for the hosted planner."""

from collections.abc import Callable
from math import exp, log1p, sqrt
from random import Random
from time import monotonic
from typing import Annotated, Literal

import numpy as np

from pydantic import Field, model_validator

from .hosted_auth import Input
from .ledger import BasisPoints, Money, Text
from datetime import date
from uuid import UUID
from .assumptions import AssumptionSet

ENGINE_VERSION = 2
# Bound pure-Python work; a 5M cell performance regression must finish within the 40s worker deadline.
MAX_WORK = 5_000_000
Correlation = Annotated[int, Field(strict=True, ge=-10_000, le=10_000)]
Month = Annotated[int, Field(strict=True, ge=1, le=720)]


class InvestmentClass(Input):
    label: Text
    target_weight_bps: BasisPoints | None = None
    initial_krw: Money
    monthly_saving_krw: Money
    annual_return_bps: Annotated[int, Field(strict=True, ge=-9500, le=10_000)]
    annual_volatility_bps: Annotated[int, Field(strict=True, ge=0, le=10_000)]


class CashFlow(Input):
    label: Text
    starts: Month
    ends: Month
    allocation_bps: list[BasisPoints] | None = Field(default=None, max_length=8)
    amount_krw: Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)]


class Goal(Input):
    month: Month
    target_krw: Money


class ExcludedAsset(Input):
    asset_id: UUID
    value_krw: (
        Annotated[int, Field(strict=True, ge=0, le=10_000_000_000_000_000)] | None
    )
    reasons: list[Text] = Field(max_length=12)


class InputContext(Input):
    input_mode: Literal["quick", "detailed"]
    ledger_revision: UUID | None
    ledger_as_of: date
    ledger_is_draft: bool = True
    excluded: list[ExcludedAsset] = Field(max_length=2800)
    debt_reserve_krw: Annotated[int, Field(strict=True, ge=0, le=10_000_000_000_000)]
    net_worth_krw: (
        Annotated[
            int, Field(strict=True, ge=-10_000_000_000_000, le=10_000_000_000_000_000)
        ]
        | None
    )
    liquid_financial_assets_krw: Annotated[
        int, Field(strict=True, ge=0, le=10_000_000_000_000_000)
    ]
    retirement_spendable_assets_krw: Annotated[
        int, Field(strict=True, ge=0, le=10_000_000_000_000)
    ]
    warnings: list[Text] = Field(max_length=201)
    tax_status: Literal["needs_rule"]
    cost_basis_status: Literal[
        "known", "cost_basis_missing", "explicit_current_value_assumption"
    ]


class Forecast(Input):
    version: Literal[1]
    assumption_set: AssumptionSet | None = None
    input_context: InputContext | None = None
    years: Annotated[int, Field(strict=True, ge=1, le=60)]
    paths: Annotated[int, Field(strict=True, ge=1000, le=10000)]
    seed: Annotated[int, Field(strict=True, ge=0, le=4_294_967_295)]
    inflation_bps: Annotated[int, Field(strict=True, ge=0, le=2000)]
    assets: list[InvestmentClass] = Field(min_length=1, max_length=8)
    correlations_bps: list[list[Correlation]] = Field(max_length=8)
    cashflows: list[CashFlow] = Field(default_factory=list, max_length=60)
    goal: Goal
    rebalance: Literal["none", "annual"] = "none"

    @model_validator(mode="after")
    def check(self):
        if self.assumption_set is not None and (
            self.inflation_bps > 1000
            or any(
                not -2000 <= a.annual_return_bps <= 3000
                or a.annual_volatility_bps > 8000
                for a in self.assets
            )
        ):
            raise ValueError(
                "P1 가정은 기대수익 -20~30%, 변동성 0~80%, 물가 0~10% 범위입니다."
            )
        if self.input_context is not None and self.assumption_set is None:
            raise ValueError("장부 연결 전망에는 가정 세트 복사본이 필요합니다.")
        size, months = len(self.assets), self.years * 12
        if self.paths * months * size > MAX_WORK:
            raise ValueError(f"경로×월×자산군은 {MAX_WORK:,} 이하여야 합니다. 기간·경로·자산군을 줄이세요.")
        targets = [asset.target_weight_bps for asset in self.assets]
        if any(value is not None for value in targets) and (any(value is None for value in targets) or sum(value or 0 for value in targets) != 10000):
            raise ValueError("목표 비중은 모든 자산군에 입력하고 합계가 10000bp여야 합니다.")
        for flow in self.cashflows:
            if flow.allocation_bps is not None and (flow.amount_krw < 0 or len(flow.allocation_bps) != size or sum(flow.allocation_bps) != 10000):
                raise ValueError("양수 현금흐름 배분은 자산군 순서의 비중이며 합계가 10000bp여야 합니다.")
        if len(self.correlations_bps) != size or any(len(row) != size for row in self.correlations_bps):
            raise ValueError("상관 행렬 크기는 자산군 수와 같아야 합니다.")
        if len({asset.label for asset in self.assets}) != size:
            raise ValueError("자산군 이름은 서로 달라야 합니다.")
        if self.goal.month > months or any(not row.starts <= row.ends <= months for row in self.cashflows):
            raise ValueError("목표와 현금흐름은 전망 기간 안에 있어야 합니다.")
        if self.rebalance == "annual" and not any(asset.initial_krw for asset in self.assets) and all(value is None for value in targets):
            raise ValueError("연말 리밸런싱에는 초기 배분이 필요합니다.")
        factor(self.correlations_bps)
        return self


def correlation_factor(matrix: list[list[int]]):
    """Allow only bp quantization-scale negative eigenvalues, clip and restore unit shock variance."""
    raw = np.asarray(matrix, dtype=float) / 10000
    size = len(raw)
    if raw.shape != (size, size) or not np.array_equal(raw, raw.T):
        raise ValueError("상관 행렬은 대칭이어야 합니다.")
    if not np.all(np.diag(raw) == 1):
        raise ValueError("상관 행렬의 대각선은 10000bp여야 합니다.")
    eigenvalues, eigenvectors = np.linalg.eigh(raw)
    # Each rounded off-diagonal has <=0.5bp error. The symmetric row-sum
    # bound limits the resulting eigenvalue perturbation to (n-1)*0.5bp.
    tolerance = (size - 1) * 0.00005 + 1e-10
    if eigenvalues[0] < -tolerance:
        raise ValueError("상관 행렬은 양의 준정부호여야 합니다.")
    root = eigenvectors * np.sqrt(np.maximum(eigenvalues, 0))
    root /= np.linalg.norm(root, axis=1)[:, None]
    return root.tolist(), {"correlation_adjusted": bool(eigenvalues[0] < -1e-10),
                           "max_correlation_adjustment": float(np.max(np.abs(root @ root.T - raw)))}


def factor(matrix: list[list[int]]) -> list[list[float]]:
    return correlation_factor(matrix)[0]


class ForecastInterrupted(Exception):
    pass


def run_forecast(plan: Forecast, active: Callable[[], bool] = lambda: True):
    rng = Random(plan.seed)
    years, size = plan.years, len(plan.assets)
    starting = [asset.initial_krw for asset in plan.assets]
    initial = sum(starting)
    allocation = [asset.target_weight_bps / 10000 for asset in plan.assets] if plan.assets[0].target_weight_bps is not None else ([value / initial for value in starting] if initial else [])
    cholesky, correlation_info = correlation_factor(plan.correlations_bps)
    volatilities = [asset.annual_volatility_bps / 10_000 / sqrt(12) for asset in plan.assets]
    inflation = log1p(plan.inflation_bps / 10_000) / 12
    monthly_drifts = [log1p(asset.annual_return_bps / 10_000) / 12 - inflation - sigma ** 2 / 2
                      for asset, sigma in zip(plan.assets, volatilities)]
    contributions = [asset.monthly_saving_krw for asset in plan.assets]
    deposits = [[0.0] * size for _ in range(years * 12 + 1)]
    withdrawals = [0] * (years * 12 + 1)
    for event in plan.cashflows:
        weights = [weight / 10000 for weight in event.allocation_bps] if event.allocation_bps is not None else [1.0] + [0.0] * (size - 1)
        for month in range(event.starts, event.ends + 1):
            if event.amount_krw >= 0:
                for i, weight in enumerate(weights):
                    deposits[month][i] += event.amount_krw * weight
            else:
                withdrawals[month] -= event.amount_krw
    observations = [[] for _ in range(years + 1)]
    observations[0] = [float(initial)] * plan.paths
    goal_observations = []
    fully_funded = 0
    deadline = monotonic() + 40
    last_check = monotonic() - 1
    for path in range(plan.paths):
        now = monotonic()
        if now > deadline:
            raise ForecastInterrupted("deadline")
        if now - last_check >= .25:
            if not active():
                raise ForecastInterrupted("cancelled")
            last_check = now
        balance = [float(value) for value in starting]
        funded = True
        for month in range(1, years * 12 + 1):
            independent = [rng.gauss(0, 1) for _ in range(size)]
            for i, row in enumerate(cholesky):
                shock = sum(row[j] * independent[j] for j in range(size))
                balance[i] = balance[i] * exp(monthly_drifts[i] + volatilities[i] * shock) + contributions[i] + deposits[month][i]
            if withdrawals[month]:
                available = sum(balance)
                if withdrawals[month] > available + 1e-8:
                    funded = False
                remaining_fraction = max(0, available - withdrawals[month]) / available if available else 0
                balance = [value * remaining_fraction for value in balance]
            total = sum(balance)
            if month == plan.goal.month:
                goal_observations.append(total)
            if month % 12 == 0:
                observations[month // 12].append(total)
                if plan.rebalance == "annual":
                    balance = [total * fraction for fraction in allocation]
        fully_funded += int(funded)

    def percentiles(values):
        values.sort()
        n = len(values)
        midpoint = (values[(n - 1) // 2] + values[n // 2]) / 2
        return {
            "p10": round(values[(n - 1) // 10]),
            "p25": round(values[(n - 1) // 4]),
            "p50": round(midpoint),
            "p75": round(values[(3 * n - 1) // 4]),
            "p90": round(values[(9 * n - 1) // 10]),
        }

    return {
        "assumption_set_version": plan.assumption_set.version if plan.assumption_set else None,
        "tax_status": "needs_rule", "pretax": True,
        "input_context": plan.input_context.model_dump(mode="json") if plan.input_context else None,
        "version": ENGINE_VERSION, "seed": plan.seed, "paths": plan.paths, "currency": "KRW", "basis": "real",
        "distribution": [{"year": year, **percentiles(values)} for year, values in enumerate(observations)],
        "goal": {"month": plan.goal.month, "target_krw": plan.goal.target_krw,
                 "reached_paths": sum(value >= plan.goal.target_krw for value in goal_observations),
                 **percentiles(goal_observations)},
        "fully_funded_paths": fully_funded, **correlation_info,
        "allocation_basis": "explicit" if plan.assets[0].target_weight_bps is not None else "initial",
    }
