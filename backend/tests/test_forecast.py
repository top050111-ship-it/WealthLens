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


def test_work_budget_refuses_extreme_and_max_accepted_finishes_within_deadline():
    from time import monotonic
    data = example()
    data.update(years=60, paths=10000)
    data["assets"] = [dict(data["assets"][0], label=f"합성 {i}") for i in range(8)]
    data["correlations_bps"] = [[10000 if i == j else 0 for j in range(8)] for i in range(8)]
    with pytest.raises(ValidationError, match="5,000,000"):
        Forecast.model_validate(data)
    data.update(years=52, paths=1000)
    started = monotonic()
    result = run_forecast(Forecast.model_validate(data))
    assert result["paths"] == 1000 and monotonic() - started < 40


def test_quantized_near_singular_matrix_is_projected_with_unit_variance():
    import numpy as np
    from app.forecast import correlation_factor
    angles = np.array([0, .37, 1.11, 2.4])
    vectors = np.stack((np.cos(angles), np.sin(angles)), axis=1)
    quantized = np.rint(vectors @ vectors.T * 10000).astype(int)
    root, info = correlation_factor(quantized.tolist())
    reconstructed = np.array(root) @ np.array(root).T
    assert np.allclose(np.diag(reconstructed), 1, atol=1e-12)
    assert np.min(np.linalg.eigvalsh(reconstructed)) >= -1e-12
    assert np.max(np.abs(reconstructed - quantized / 10000)) < .0003
    assert info["correlation_adjusted"]
    with pytest.raises(ValueError, match="양의 준정부호"):
        correlation_factor([[10000, 9000, 9000], [9000, 10000, -9000], [9000, -9000, 10000]])


def test_explicit_target_preserves_zero_start_asset_savings_and_cashflow_allocation_is_order_independent():
    data = example()
    data.update(years=2, rebalance="annual")
    data["goal"]["month"] = 24
    data["assets"].append(dict(data["assets"][0], label="합성 B", initial_krw=0, annual_return_bps=10000))
    data["assets"][0].update(monthly_saving_krw=0, target_weight_bps=0)
    data["assets"][1]["target_weight_bps"] = 10000
    data["correlations_bps"] = [[10000, 0], [0, 10000]]
    data["cashflows"] = [{"label": "합성 입금", "starts": 1, "ends": 1, "amount_krw": 100, "allocation_bps": [0, 10000]}]
    explicit = run_forecast(Forecast.model_validate(data))
    data["assets"].reverse()
    data["cashflows"][0]["allocation_bps"].reverse()
    assert run_forecast(Forecast.model_validate(data)) == explicit
    for asset in data["assets"]:
        del asset["target_weight_bps"]
    default = run_forecast(Forecast.model_validate(data))
    assert default["goal"]["p50"] < explicit["goal"]["p50"]
