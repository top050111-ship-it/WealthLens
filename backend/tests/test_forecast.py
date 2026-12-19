import pytest
from pydantic import ValidationError

from app.forecast import Forecast, ForecastInterrupted, run_forecast


def example():
    asset = {"label": "합성 A", "initial_krw": 100, "monthly_saving_krw": 10,
             "annual_return_bps": 0, "annual_volatility_bps": 0}
    return {"version": 1, "years": 1, "paths": 1000, "seed": 37, "inflation_bps": 0,
            "assets": [asset], "correlations_bps": [[10000]], "goal": {"month": 12, "target_krw": 220}}


def test_month_end_cash_flows_and_goal_boundary():
    plan = Forecast.model_validate(example())
    result = run_forecast(plan)
    assert result["distribution"][-1] == {"year": 1, **dict.fromkeys(("p10", "p25", "p50", "p75", "p90"), 220)}
    assert result["goal"]["reached_paths"] == 1000
    data = example()
    data["cashflows"] = [{"label": "사건", "starts": 6, "ends": 6, "amount_krw": -10_000}]
    result = run_forecast(Forecast.model_validate(data))
    assert result["goal"]["reached_paths"] == 0
    assert result["distribution"][-1]["p50"] == 60
    assert result["fully_funded_paths"] == 0


def test_singular_correlation_valid_indefinite_refused_and_seed_reproducible():
    data = example()
    data["assets"][0]["annual_volatility_bps"] = 2000
    data["assets"].append(dict(data["assets"][0], label="합성 B"))
    data["correlations_bps"] = [[10_000, 10_000], [10_000, 10_000]]
    plan = Forecast.model_validate(data)
    assert run_forecast(plan) == run_forecast(plan)
    assert run_forecast(plan)["distribution"][-1]["p10"] < run_forecast(plan)["distribution"][-1]["p90"]
    data["assets"].append(dict(data["assets"][0], label="합성 C"))
    data["correlations_bps"] = [[10_000, 9000, 9000], [9000, 10_000, -9000], [9000, -9000, 10_000]]
    with pytest.raises(ValidationError, match="양의 준정부호"):
        Forecast.model_validate(data)
    with pytest.raises(ForecastInterrupted):
        run_forecast(plan, lambda: False)
