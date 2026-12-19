"""Independent, seed-reproducible multi-asset model for the hosted planner."""

from collections.abc import Callable
from math import exp, log1p, sqrt
from random import Random
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .hosted_auth import Input
from .ledger import Money, Text

ENGINE_VERSION = 1
Correlation = Annotated[int, Field(strict=True, ge=-10_000, le=10_000)]
Month = Annotated[int, Field(strict=True, ge=1, le=720)]


class InvestmentClass(Input):
    label: Text
    initial_krw: Money
    monthly_saving_krw: Money
    annual_return_bps: Annotated[int, Field(strict=True, ge=-9500, le=10_000)]
    annual_volatility_bps: Annotated[int, Field(strict=True, ge=0, le=10_000)]


class CashFlow(Input):
    label: Text
    starts: Month
    ends: Month
    amount_krw: Annotated[int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)]


class Goal(Input):
    month: Month
    target_krw: Money


class Forecast(Input):
    version: Literal[1]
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
        size, months = len(self.assets), self.years * 12
        if len(self.correlations_bps) != size or any(len(row) != size for row in self.correlations_bps):
            raise ValueError("상관 행렬 크기는 자산군 수와 같아야 합니다.")
        if len({asset.label for asset in self.assets}) != size:
            raise ValueError("자산군 이름은 서로 달라야 합니다.")
        if self.goal.month > months or any(not row.starts <= row.ends <= months for row in self.cashflows):
            raise ValueError("목표와 현금흐름은 전망 기간 안에 있어야 합니다.")
        if self.rebalance == "annual" and not any(asset.initial_krw for asset in self.assets):
            raise ValueError("연말 리밸런싱에는 초기 배분이 필요합니다.")
        factor(self.correlations_bps)
        return self


def factor(matrix: list[list[int]]) -> list[list[float]]:
    """Factor a symmetric, positive semidefinite correlation matrix, including singular cases."""
    size = len(matrix)
    tolerance = 1e-10
    result = [[0.0] * size for _ in matrix]
    for i in range(size):
        if matrix[i][i] != 10_000:
            raise ValueError("상관 행렬의 대각선은 10000bp여야 합니다.")
        for j in range(i + 1):
            if matrix[i][j] != matrix[j][i]:
                raise ValueError("상관 행렬은 대칭이어야 합니다.")
            residual = matrix[i][j] / 10_000 - sum(result[i][k] * result[j][k] for k in range(j))
            if i == j:
                if residual < -tolerance:
                    raise ValueError("상관 행렬은 양의 준정부호여야 합니다.")
                result[i][i] = sqrt(max(0, residual)) if residual > tolerance else 0.0
            elif result[j][j]:
                result[i][j] = residual / result[j][j]
            elif abs(residual) > tolerance:
                raise ValueError("상관 행렬은 양의 준정부호여야 합니다.")
    return result


class ForecastInterrupted(Exception):
    pass


def run_forecast(plan: Forecast, active: Callable[[], bool] = lambda: True):
    rng = Random(plan.seed)
    years, size = plan.years, len(plan.assets)
    starting = [asset.initial_krw for asset in plan.assets]
    initial = sum(starting)
    allocation = [value / initial for value in starting] if initial else []
    cholesky = factor(plan.correlations_bps)
    volatilities = [asset.annual_volatility_bps / 10_000 / sqrt(12) for asset in plan.assets]
    inflation = log1p(plan.inflation_bps / 10_000) / 12
    monthly_drifts = [log1p(asset.annual_return_bps / 10_000) / 12 - inflation - sigma ** 2 / 2
                      for asset, sigma in zip(plan.assets, volatilities)]
    contributions = [asset.monthly_saving_krw for asset in plan.assets]
    net = [0] * (years * 12 + 1)
    for event in plan.cashflows:
        for month in range(event.starts, event.ends + 1):
            net[month] += event.amount_krw
    observations = [[] for _ in range(years + 1)]
    observations[0] = [float(initial)] * plan.paths
    goal_observations = []
    fully_funded = 0
    deadline = monotonic() + 40
    for path in range(plan.paths):
        if path % 25 == 0 and (monotonic() > deadline or not active()):
            raise ForecastInterrupted
        balance = [float(value) for value in starting]
        funded = True
        for month in range(1, years * 12 + 1):
            independent = [rng.gauss(0, 1) for _ in range(size)]
            for i, row in enumerate(cholesky):
                shock = sum(row[j] * independent[j] for j in range(i + 1))
                balance[i] = balance[i] * exp(monthly_drifts[i] + volatilities[i] * shock) + contributions[i]
            if net[month] >= 0:
                balance[0] += net[month]
            else:
                available = sum(balance)
                if -net[month] > available + 1e-8:
                    funded = False
                remaining_fraction = max(0, available + net[month]) / available if available else 0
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
        "version": ENGINE_VERSION, "seed": plan.seed, "paths": plan.paths, "currency": "KRW", "basis": "real",
        "distribution": [{"year": year, **percentiles(values)} for year, values in enumerate(observations)],
        "goal": {"month": plan.goal.month, "target_krw": plan.goal.target_krw,
                 "reached_paths": sum(value >= plan.goal.target_krw for value in goal_observations),
                 **percentiles(goal_observations)},
        "fully_funded_paths": fully_funded,
    }
