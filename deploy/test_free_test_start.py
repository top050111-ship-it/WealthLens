"""Synthetic startup guard tests; no network, real database, or subprocesses."""
import os
import runpy
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


START = Path(__file__).with_name("free_test_start.py")
ENV = {
    "WEALTHLENS_TEST_ONLY": "1",
    "WEALTHLENS_TEST_GATE_PASSWORD": "synthetic-preview-gate-password",
    "WEALTHLENS_HOSTED_ORIGIN": "https://wealthlens-example.onrender.com",
    "WEALTHLENS_TAX_CATALOG": "should-never-be-used.json",
    "WEALTHLENS_SYNTHETIC_TAX_CATALOG": "should-be-overridden.json",
    "WEALTHLENS_VERIFIED_TAX_REVIEW": "1",
    "WEALTHLENS_ENABLE_API_DOCS": "1",
    "WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID": "synthetic-account-uuid",
}


def startup(account_exists, invite, previous=False, admin_id=None):
    cfg = MagicMock(secure_cookie=True, database_url="synthetic", invite_admin_id=admin_id)
    conn = cfg.connect.return_value.__enter__.return_value
    conn.execute.return_value.fetchone.side_effect = [
        {"exists": 1} if account_exists else None,
        {"exists": 1} if previous else None,
    ]
    process = MagicMock(returncode=0)
    process.poll.return_value = 0
    with patch.dict(os.environ, {**ENV, "WEALTHLENS_TEST_INVITE_CODE": invite}, clear=True), \
         patch("app.hosted_db.hosted_config", return_value=cfg), \
         patch("app.hosted_db.validate_dsn", return_value={"sslmode": "verify-full", "dbname": "wealthlens_synthetic_preview"}), \
         patch("app.hosted_db.migrate"), patch("signal.signal"), \
         patch("subprocess.Popen", return_value=process) as popen, \
         pytest.raises(SystemExit) as caught:
        runpy.run_path(str(START))
    return caught.value.code, conn.execute.call_args_list, popen.call_args_list


def test_already_activated_preview_redeploy_with_legacy_invite():
    code, queries, processes = startup(True, "a" * 64)
    assert code == 0 and len(processes) == 2
    assert not any("INSERT INTO wealthlens.access_codes" in call.args[0] for call in queries)
    worker, web = (call.kwargs["env"] for call in processes)
    for env in (worker, web):
        assert "WEALTHLENS_TAX_CATALOG" not in env
        assert "WEALTHLENS_TEST_INVITE_CODE" not in env
        assert "WEALTHLENS_ENABLE_API_DOCS" not in env
    assert "WEALTHLENS_TEST_GATE_PASSWORD" not in worker
    assert "WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID" not in worker
    assert web["WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID"] == "synthetic-account-uuid"
    assert "WEALTHLENS_SYNTHETIC_TAX_CATALOG" not in worker
    assert "WEALTHLENS_VERIFIED_TAX_REVIEW" not in worker
    assert web["WEALTHLENS_VERIFIED_TAX_REVIEW"] == "1"
    assert "--ws" in processes[1].args[0] and processes[1].args[0][processes[1].args[0].index("--ws")+1] == "none"
    assert web["WEALTHLENS_SYNTHETIC_TAX_CATALOG"] == "/app/preview-fixtures/synthetic-tax-catalog.json"


def test_fresh_preview_rejects_not_app_compatible_invite():
    code, queries, processes = startup(False, "a" * 64)
    assert isinstance(code, str) and "43-character" in code
    assert not processes
    assert not any("INSERT INTO wealthlens.access_codes" in call.args[0] for call in queries)


def test_fresh_preview_issues_compatible_invite_once():
    code, queries, processes = startup(False, "A" * 43)
    assert code == 0 and len(processes) == 2
    assert sum("INSERT INTO wealthlens.access_codes" in call.args[0] for call in queries) == 1


def test_configured_admin_prevents_bootstrap_after_alias_change_or_deletion():
    code, queries, processes = startup(False, "A" * 43, admin_id="configured-account-uuid")
    assert code == 0 and len(processes) == 2
    assert not any("INSERT INTO wealthlens.access_codes" in call.args[0] for call in queries)
    assert any("FROM wealthlens.accounts LIMIT 1" in call.args[0] for call in queries)
