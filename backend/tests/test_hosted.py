import os
from datetime import date
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import conninfo, sql

from app.hosted_auth import issue_code
from app.hosted_db import hosted_config, migrate
from app.forecast_jobs import run_next
from app.ledger import Workspace, ledger_summary
from app.main import app

ORIGIN = "https://wealthlens.example.org"
WRITE = {"Origin": ORIGIN, "X-WealthLens": "hosted"}
VAULT_WRITE = {"Origin": ORIGIN, "X-WealthLens": "profile"}
PASSWORD = "synthetic account phrase"


@pytest.fixture
def hosted_database(monkeypatch):
    admin = os.environ.get("WEALTHLENS_TEST_DATABASE_URL")
    if not admin:
        pytest.skip("WEALTHLENS_TEST_DATABASE_URL requires a disposable PostgreSQL server")
    name = "wealthlens_test_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setenv("WEALTHLENS_HOSTED_DATABASE_URL", conninfo.make_conninfo(admin, dbname=name))
            monkeypatch.setenv("WEALTHLENS_HOSTED_ORIGIN", ORIGIN)
            config = hosted_config()
            migrate(config)
            migrate(config)  # Existing versions are skipped on restart.
            yield config
        finally:
            db.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def activate(cfg, email):
    client = TestClient(app, base_url=ORIGIN)
    code = issue_code(cfg, email, "invite")
    result = client.post("/api/v1/auth/activate", headers=WRITE, json={"password": PASSWORD, "code": code})
    assert result.status_code == 201, result.text
    cookie = result.headers["set-cookie"].lower()
    assert "__host-wealthlens_session" in cookie
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    session_info = client.get("/api/v1/auth/session").json()
    assert session_info["email"] == email
    assert session_info["owner_id"]
    assert session_info["expires_at"]
    client.headers["X-WealthLens-Owner"] = session_info["owner_id"]
    assert client.post("/api/v1/auth/activate", headers=WRITE, json={"password": PASSWORD, "code": code}).status_code == 400
    return client


def workbook():
    account, bucket, stock, deposit, cash = [str(uuid4()) for _ in range(5)]
    return {
        "version": 1, "as_of": "2026-12-19", "spending_krw": 2_000_000, "concentration_bps": 2000,
        "accounts": [
            {"id": account, "name": "합성 계좌", "institution": "합성 금융기관", "type": "isa", "opened": "2023-01-01"},
        ],
        "buckets": [{"id": bucket, "name": "비상금", "target_krw": 8_000_000, "due": "2027-01-01"}],
        "assets": [
            {"id": cash, "account_id": account, "name": "현금", "type": "cash", "minor_value": 4_000_000,
             "valuation_date": "2026-12-19", "bucket_id": bucket},
            {"id": stock, "account_id": account, "name": "합성 주식", "type": "equity", "currency": "USD",
             "minor_value": 500_000, "valuation_date": "2026-12-19",
             "quote": {"krw_per_usd": "1400", "as_of": "2026-12-18", "source": "https://example.org/fx"}},
            {"id": deposit, "account_id": account, "name": "합성 예금", "type": "deposit",
             "minor_value": 10_000_000, "valuation_date": "2026-12-19"},
        ],
        "liabilities": [{"id": str(uuid4()), "name": "대출", "balance_krw": 1_000_000,
                         "annual_rate_bps": 600, "monthly_payment_krw": 100_000}],
        "deposits": [{"asset_id": deposit, "opens": "2026-12-19", "matures": "2027-12-19",
                      "annual_rate_bps": 400, "interest_tax_bps": 1540}],
        "journal": [{"id": str(uuid4()), "version": 1, "title": "합성 투자 가설", "hypothesis": "가상 사례",
                     "revisit_condition": "검증 지표 확인", "as_of": "2026-12-19", "conclusion": "open"}],
    }


def test_ledger_calculations_and_missing_fx():
    data = workbook()
    summary = ledger_summary(Workspace.model_validate(data))
    assert summary["net_worth_krw"] == 20_000_000
    assert summary["cash_months"] == 2
    assert summary["buckets"][0]["progress"] == .5
    assert summary["concentrated"][0]["ratio"] == .35
    assert summary["next_debt_payments"][0]["principal_paid_krw"] == 95_000
    assert summary["deposit_maturities"][0] == {
        "id": summary["deposit_maturities"][0]["id"], "maturity": date(2027, 12, 19),
        "gross_krw": 10_400_000, "interest_krw": 400_000, "net_krw": 10_338_400,
    }
    del data["assets"][1]["quote"]
    missing = ledger_summary(Workspace.model_validate(data))
    assert missing["known_assets_krw"] == 14_000_000
    assert missing["net_worth_krw"] is None and not missing["concentration_applicable"]
    assert len(missing["missing_valuations"]) == 1


def test_savings_payments_are_not_all_treated_as_opening_principal():
    data = workbook()
    data["as_of"] = "2026-03-31"
    data["journal"] = []
    data["assets"] = [dict(data["assets"][2], minor_value=150_000, valuation_date="2026-03-31")]
    data["deposits"][0].update(opens="2026-01-31", matures="2026-04-30", monthly_contribution_krw=50_000)
    progress = ledger_summary(Workspace.model_validate(data))
    assert progress["deposit_maturities"][0]["gross_krw"] == 150_000 + round(50_000 * (89 + 61 + 30) * .04 / 365)


def test_postgresql_account_reset_and_revocation(hosted_database):
    client = activate(hosted_database, "reset@example.org")
    assert client.get("/api/v1/ready").json() == {"status": "ready"}
    session = client.cookies.get("__Host-wealthlens_session")
    other_tab = TestClient(app, base_url=ORIGIN, cookies={"__Host-wealthlens_session": session})
    reset = issue_code(hosted_database, "reset@example.org", "reset")
    changed = "replacement synthetic phrase"
    assert client.post("/api/v1/auth/reset", headers=WRITE, json={"code": reset, "password": changed}).status_code == 200
    assert other_tab.get("/api/v1/auth/session").status_code == 401
    assert client.post("/api/v1/auth/reset", headers=WRITE, json={"code": reset, "password": changed}).status_code == 400
    assert client.post("/api/v1/auth/logout", headers=WRITE, json={}).status_code == 204
    assert client.get("/api/v1/auth/session").status_code == 401
    for email, password, status in (
        ("nobody@example.org", changed, 401), ("reset@example.org", PASSWORD, 401), ("reset@example.org", changed, 200)
    ):
        response = client.post("/api/v1/auth/login", headers=WRITE, json={"email": email, "password": password})
        assert response.status_code == status
        assert password not in response.text


def test_postgresql_owner_boundaries_and_conflict(hosted_database):
    a = activate(hosted_database, "first@example.org")
    b = activate(hosted_database, "second@example.org")
    data = workbook()
    missing = b.get("/api/v1/workspace").json()
    assert missing["workspace"] is None
    assert a.put("/api/v1/workspace", json={"revision": None, "workspace": data}).status_code == 403
    saved = a.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": data})
    assert saved.status_code == 200, saved.text
    original = saved.json()
    assert original["summary"]["net_worth_krw"] == 20_000_000
    assert b.put("/api/v1/workspace", headers=WRITE, json={"revision": original["revision"], "workspace": data}).status_code == 409
    assert b.get("/api/v1/workspace").json() == missing
    changed = dict(data, journal=[])
    assert a.put("/api/v1/workspace", headers=WRITE, json={"revision": original["revision"], "workspace": changed}).status_code == 409
    data["journal"].append(dict(data["journal"][0], version=2, conclusion="supported"))
    assert a.put("/api/v1/workspace", headers=WRITE, json={"revision": original["revision"], "workspace": data}).status_code == 200
    assert a.put("/api/v1/workspace", headers=WRITE, json={"revision": original["revision"], "workspace": data}).status_code == 409
    assert len(a.get("/api/v1/workspace").json()["workspace"]["journal"]) == 2
    assert b.request("DELETE", "/api/v1/account", headers=WRITE,
                     json={"password": PASSWORD, "confirmation": "DELETE"}).status_code == 204
    assert b.get("/api/v1/workspace").status_code == 401
    assert a.get("/api/v1/workspace").status_code == 200


def test_hosted_vault_contract_and_request_limits(hosted_database):
    a = activate(hosted_database, "vault-a@example.org")
    b = activate(hosted_database, "vault-b@example.org")
    assert a.post("/api/profile", headers=WRITE, json={"consentVersion": 1}).status_code == 403
    a_profile = a.post("/api/profile", headers=VAULT_WRITE, json={"consentVersion": 1}).json()["profile"]
    b_profile = b.post("/api/profile", headers=VAULT_WRITE, json={"consentVersion": 1}).json()["profile"]
    envelope = "v1." + "A" * 22 + "==." + "B" * 16 + "." + "C" * 64
    data = {"revision": a_profile["revision"], "ciphertext": envelope, "portfolioCiphertext": envelope}
    assert b.put("/api/profile", headers=VAULT_WRITE, json=data).status_code == 409
    assert b.request("DELETE", "/api/profile", headers=VAULT_WRITE, json={"revision": a_profile["revision"], "password": PASSWORD}).status_code == 409
    assert b.get("/api/profile").json()["profile"] == b_profile
    plan = a.put("/api/profile", headers=VAULT_WRITE, json=data).json()["profile"]
    legacy = a.put("/api/profile", headers=VAULT_WRITE, json={"revision": plan["revision"], "ciphertext": envelope})
    assert legacy.json()["profile"]["portfolioCiphertext"] == envelope
    assert a.put("/api/profile", headers=VAULT_WRITE | {"Content-Type": "application/json"},
                 content=b" " * 262_145).status_code == 413
    assert b.put("/api/profile", headers=VAULT_WRITE | {"Origin": "https://different.example.org"}, json=data).status_code == 403
    assert a.get("/api/profile").headers["cache-control"] == "private, no-store"


def test_postgresql_jobs_are_cached_and_owner_scoped(hosted_database):
    a = activate(hosted_database, "jobs-a@example.org")
    b = activate(hosted_database, "jobs-b@example.org")
    data = {"version": 1, "years": 1, "paths": 1000, "seed": 37, "inflation_bps": 0,
            "assets": [{"label": "합성", "initial_krw": 100, "monthly_saving_krw": 10,
                        "annual_return_bps": 0, "annual_volatility_bps": 0}],
            "correlations_bps": [[10000]], "goal": {"month": 12, "target_krw": 220}}
    pending = a.post("/api/v1/forecasts", headers=WRITE, json=data).json()
    assert pending["state"] == "queued"
    endpoint = "/api/v1/forecasts/" + pending["id"]
    assert b.get(endpoint).status_code == 404
    assert b.post(endpoint + "/cancel", headers=WRITE, json={}).status_code == 404
    assert b.get("/api/v1/forecasts").json() == []
    assert a.post(endpoint + "/cancel", headers=WRITE, json={}).json()["state"] == "cancelled"
    assert not run_next(hosted_database)
    retry = a.post("/api/v1/forecasts", headers=WRITE, json=data).json()
    assert retry["id"] == pending["id"] and retry["state"] == "queued"
    assert run_next(hosted_database)
    result = a.get(endpoint).json()
    assert result["result"]["goal"]["reached_paths"] == 1000
    cached = a.post("/api/v1/forecasts", headers=WRITE, json=data).json()
    assert cached.pop("cached") is True
    assert cached == result
    assert b.post("/api/v1/forecasts", headers=WRITE, json=data).json()["id"] != pending["id"]


def test_ledger_size_bound_and_frontend_contract():
    from pathlib import Path
    from app.hosted_boundary import LEDGER_BODY_LIMIT
    from max_ledger import conservative_bound
    from max_ledger import maximal_workbook
    schema = Workspace.model_json_schema()
    maximum = maximal_workbook()
    for field in ("accounts", "assets", "buckets", "liabilities", "deposits", "journal"):
        assert schema["properties"][field]["maxItems"] == len(maximum[field])
    assert schema["$defs"]["Account"]["properties"]["name"]["maxLength"] == 120
    assert schema["$defs"]["JournalEntry"]["properties"]["hypothesis"]["maxLength"] == 2000
    assert schema["$defs"]["Quote"]["properties"]["source"]["maxLength"] == 2083
    assert conservative_bound() == 14_505_829
    assert conservative_bound() < LEDGER_BODY_LIMIT == 16 * 1024 * 1024
    frontend = (Path(__file__).resolve().parents[2] / "frontend/src/ledgerBackup.ts").read_text()
    assert "export const ledgerBytesLimit = 16 * 1024 * 1024" in frontend


@pytest.mark.parametrize("character", ["한", "😀", '"'])
def test_postgresql_max_ledger_backup_roundtrip(hosted_database, character):
    import json
    from app.hosted_boundary import LEDGER_BODY_LIMIT
    from max_ledger import maximal_workbook
    client = activate(hosted_database, "max-ledger@example.org")
    first = client.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": maximal_workbook(character)})
    assert first.status_code == 200, first.text[:500]
    saved = first.json()
    exported = json.dumps(saved["workspace"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(exported) > 262_144
    payload = json.dumps({"revision": saved["revision"], "workspace": json.loads(exported)}, ensure_ascii=False, separators=(",", ":"))
    assert len(payload.encode("utf-8")) < LEDGER_BODY_LIMIT
    check = client.post("/api/v1/workspace/validate", headers=WRITE | {"Content-Type": "application/json"}, content=payload)
    assert check.status_code == 200 and not check.json()["journal_conflict"]
    assert client.get("/api/v1/workspace").json() == saved  # Dry-run never writes.
    again = client.put("/api/v1/workspace", headers=WRITE, json={"revision": saved["revision"], "workspace": check.json()["workspace"]})
    assert again.status_code == 200
    assert again.json()["workspace"] == saved["workspace"]


def test_postgresql_backup_validation_errors_and_journal_warning(hosted_database):
    import copy
    from app.hosted_boundary import LEDGER_BODY_LIMIT
    client = activate(hosted_database, "validation@example.org")
    data = workbook()
    saved = client.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": data}).json()
    for field, edit, path in (
        ("assets", lambda rows: rows[0].update(minor_value="private-invalid-value"), ["workspace", "assets", 0, "minor_value"]),
        ("assets", lambda rows: rows[0].update(account_id=str(uuid4())), ["workspace", "assets", 0, "account_id"]),
        ("accounts", lambda rows: rows.append(rows[0]), ["workspace", "accounts", 1, "id"]),
        ("accounts", lambda rows: rows[0].update(opened="bad-private-date"), ["workspace", "accounts", 0, "opened"]),
    ):
        invalid = copy.deepcopy(data)
        edit(invalid[field])
        result = client.post("/api/v1/workspace/validate", headers=WRITE, json={"revision": saved["revision"], "workspace": invalid})
        assert result.status_code == 422, result.text
        assert result.json()["errors"][0]["path"] == ["body", *path]
        assert "private" not in result.text and '"input"' not in result.text and '"ctx"' not in result.text
    old = client.post("/api/v1/workspace/validate", headers=WRITE, json={"revision": saved["revision"], "workspace": dict(data, journal=[])})
    assert old.status_code == 200 and old.json()["journal_conflict"]
    assert client.get("/api/v1/workspace").json() == saved
    other = activate(hosted_database, "validation-other@example.org")
    assert not other.post("/api/v1/workspace/validate", headers=WRITE, json={"revision": None, "workspace": dict(data, journal=[])}).json()["journal_conflict"]
    assert client.post("/api/v1/workspace/validate", json={"revision": None, "workspace": data}).status_code == 403
    assert TestClient(app, base_url=ORIGIN).post("/api/v1/workspace/validate", headers=WRITE, json={"revision": None, "workspace": data}).status_code == 401
    for endpoint, method in (("/api/v1/workspace", "PUT"), ("/api/v1/workspace/validate", "POST")):
        too_large = client.request(method, endpoint, headers=WRITE | {"Content-Type": "application/json"}, content=b" " * (LEDGER_BODY_LIMIT + 1))
        assert too_large.status_code == 413
        assert too_large.json()["limit_bytes"] == LEDGER_BODY_LIMIT
        assert too_large.json()["received_bytes"] == LEDGER_BODY_LIMIT + 1


def test_postgresql_journal_restore_preserves_published_history(hosted_database):
    import copy
    client = activate(hosted_database, "restore@example.org")
    data = workbook()
    first = client.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": data}).json()
    branched = copy.deepcopy(first["workspace"])
    branched["journal"][0]["hypothesis"] = "합성 분기 기록"
    data["journal"].append(dict(data["journal"][0], version=2, conclusion="supported"))
    latest = client.put("/api/v1/workspace", headers=WRITE, json={"revision": first["revision"], "workspace": data}).json()
    result = client.post("/api/v1/workspace/merge-journal", headers=WRITE, json={"revision": first["revision"], "workspace": branched})
    assert result.status_code == 200, result.text
    merged = result.json()
    assert merged["current"] == latest
    assert len(merged["forks"]) == 1
    assert merged["workspace"]["journal"][:2] == latest["workspace"]["journal"]
    branch = merged["workspace"]["journal"][-1]
    assert branch["restored_from"] == first["workspace"]["journal"][0]["id"]
    assert branch["hypothesis"] == "합성 분기 기록" and branch["id"] != branch["restored_from"]
    assert client.get("/api/v1/workspace").json() == latest
    saved = client.put("/api/v1/workspace", headers=WRITE, json={"revision": latest["revision"], "workspace": merged["workspace"]})
    assert saved.status_code == 200
    # Restoring an older matching prefix retains all newer published records.
    older = client.post("/api/v1/workspace/merge-journal", headers=WRITE, json={"revision": first["revision"], "workspace": first["workspace"]}).json()
    assert older["workspace"]["journal"] == saved.json()["workspace"]["journal"]


@pytest.mark.parametrize("section,field", [("accounts", "name"), ("journal", "hypothesis")])
def test_control_characters_are_validation_errors_not_database_errors(hosted_database, section, field):
    client = activate(hosted_database, "control@example.org")
    data = workbook()
    data[section][0][field] = "합성\0값"
    for endpoint, method in (("/api/v1/workspace", "PUT"), ("/api/v1/workspace/validate", "POST")):
        response = client.request(method, endpoint, headers=WRITE, json={"revision": None, "workspace": data})
        assert response.status_code == 422
        assert response.json()["errors"][0]["path"] == ["body", "workspace", section, 0, field]
        assert "합성" not in response.text and "input" not in response.text


def test_deposit_opening_installment_and_maturity_no_double_interest():
    from app.ledger import Deposit
    from datetime import date
    data = dict(asset_id=uuid4(), opens=date(2026, 1, 1), matures=date(2026, 2, 1),
                annual_rate_bps=1000, monthly_contribution_krw=100)
    included = Deposit(**data)
    extra = Deposit(**data, opening_contribution_included=False)
    assert included.proceeds(100, date(2026, 1, 1))["gross_krw"] == 101
    assert extra.proceeds(100, date(2026, 1, 1))["gross_krw"] == 202
    assert included.proceeds(101, date(2026, 2, 1)) == {"gross_krw": 101, "interest_krw": 0, "net_krw": 101}


def test_postgresql_forecast_failure_reason_and_deterministic_retry_block(hosted_database, monkeypatch):
    from app.forecast import ForecastInterrupted
    client = activate(hosted_database, "failed-forecast@example.org")
    from test_forecast import example
    queued = client.post("/api/v1/forecasts", headers=WRITE, json=example()).json()
    def deadline(*_args):
        raise ForecastInterrupted("deadline")
    monkeypatch.setattr("app.forecast_jobs.run_forecast", deadline)
    assert run_next(hosted_database)
    failed = client.get("/api/v1/forecasts/" + queued["id"]).json()
    assert failed["state"] == "failed" and failed["failure_reason"] == "deadline"
    assert failed["finished_at"] and failed["attempt_count"] == 1
    assert failed["input"]["seed"] == 37
    assert client.post("/api/v1/forecasts", headers=WRITE, json=example()).status_code == 409


def test_worker_reuses_connection_for_cancellation_checks(hosted_database, monkeypatch):
    from app.hosted_db import HostedConfig
    from test_forecast import example
    client = activate(hosted_database, "worker-connection@example.org")
    client.post("/api/v1/forecasts", headers=WRITE, json=example())
    original = HostedConfig.connect
    calls = []
    def counted(cfg):
        calls.append(1)
        return original(cfg)
    monkeypatch.setattr(HostedConfig, "connect", counted)
    assert run_next(hosted_database)
    assert len(calls) == 2
