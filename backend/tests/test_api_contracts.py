"""Real API responses must pass the same shape guard used in the React client."""
import json
from pathlib import Path
import subprocess

from app.forecast_jobs import run_next
from test_hosted import WRITE, activate, workbook
from test_forecast import example as forecast_request
from test_tax_rules import synthetic_isa


def test_served_responses_and_missing_fields(hosted_database, tmp_path, monkeypatch):
    catalog = tmp_path / "synthetic-contract-rules.json"
    catalog.write_text(json.dumps([synthetic_isa().model_dump(mode="json")]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(catalog))
    client = activate(hosted_database, "synthetic-contract@example.org")
    contracts = []

    def record(url, remove, method="GET", body=None):
        response = client.request(method, "/api/v1" + url, headers=WRITE, json=body)
        assert response.status_code in {200, 201, 202}, response.text
        contracts.append({"url": url, "method": method, "value": response.json(), "remove": remove})
        return response.json()

    record("/auth/session", ["expires_at"])
    record("/auth/sessions", ["0", "current"])
    record("/workspace", ["summary"])
    record("/workspace", ["summary", "known_assets_krw"], "PUT", {"revision": None, "workspace": workbook()})
    record("/tax/rules", ["years"])
    record("/tax/evaluate", ["rule", "verified_at"], "POST", {
        "kind": "isa", "as_of": "2024-12-20", "opened": "2021-01-01", "variant": "standard",
        "paid_current_krw": 0, "lifetime_paid_krw": 0, "eligible_carry_krw": 0, "eligible_net_gain_krw": 0,
    })
    request = forecast_request()
    job = record("/forecasts", ["input"], "POST", request)
    assert run_next(hosted_database)
    record("/forecasts/" + job["id"], ["result", "distribution"])
    result = subprocess.run(["node", "--experimental-strip-types", "tests/check_api_contracts.mjs"],
                            cwd=Path(__file__).resolve().parents[2], input=json.dumps(contracts),
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
