"""Worker latency and terminal-state regressions with disposable synthetic data."""

from time import monotonic, sleep

from app.forecast_jobs import run_next, throttled_active
from app.simulation_engine import run_cells
from test_hosted import activate, WRITE
from test_p4_cells import plan, cell
import pytest


def test_remote_probe_throttles_and_never_revives_cancelled():
    instant = [0.0]
    calls = []
    def check():
        calls.append(instant[0])
        return len(calls) == 1

    active = throttled_active(check, clock=lambda: instant[0])
    assert active()
    for _ in range(200):
        assert active()
    assert len(calls) == 1
    instant[0] = .499
    assert active()
    instant[0] = .5
    assert not active()
    instant[0] = 10
    assert not active()
    assert calls == [0.0, .5]


def test_failed_probe_is_not_silently_cached():
    def check():
        raise ConnectionError("synthetic unavailable")
    with pytest.raises(ConnectionError):
        throttled_active(check)()


def test_long_tax_enabled_plan_remote_latency_is_bounded():
    # 529 months matches the long-horizon synthetic hosted regression.
    p = plan(
        engine_version=5, as_of="2026-12-22", months=529, paths=2000,
        cells=[cell(initial_krw=10_000_000, cost_basis_krw=None)],
        tax={"enabled": True, "health": {"enabled": True}},
        flows=[{"month": m, "essential_krw": 1_200_000, "discretionary_krw": 600_000,
                "income_krw": 1_000_000 if m > 168 else 0} for m in range(1, 530)],
    )
    calls = []
    def remote():
        calls.append(1)
        sleep(.12)
        return True

    start = monotonic()
    actual = run_cells(p, throttled_active(remote))
    elapsed = monotonic() - start
    assert actual["paths"] == 2000
    assert len(calls) < 100  # old three-month polling ~352 remote calls for both passes
    assert elapsed < 40
    assert actual == run_cells(p)


@pytest.mark.parametrize("interruption", ["cancel", "expired_lease"])
def test_worker_cannot_publish_after_cancel_or_expired_lease(hosted_database, monkeypatch, interruption):
    from test_forecast import example
    a = activate(hosted_database, "latency-a@example.org")
    b = activate(hosted_database, "latency-b@example.org")
    job = a.post("/api/v1/forecasts", headers=WRITE, json=example()).json()
    url = "/api/v1/forecasts/" + job["id"]
    assert b.post(url + "/cancel", headers=WRITE, json={}).status_code == 404
    assert b.get(url).status_code == 404

    def finishes_after_interruption(_plan, active):
        assert active()
        if interruption == "cancel":
            assert a.post(url + "/cancel", headers=WRITE, json={}).status_code == 200
        else:
            with hosted_database.connect() as db:
                db.execute("UPDATE wealthlens.forecasts SET lease_until = now() - interval '1 second' WHERE id = %s",
                           (job["id"],))
        # A slow calculation may finish inside the short cache interval;
        # atomic finalization, not a cached result, is authoritative.
        return {"synthetic": True}

    monkeypatch.setattr("app.forecast_jobs.run_forecast", finishes_after_interruption)
    assert run_next(hosted_database)
    saved = a.get(url).json()
    assert saved["state"] == ("cancelled" if interruption == "cancel" else "running")
    assert saved["result"] is None
