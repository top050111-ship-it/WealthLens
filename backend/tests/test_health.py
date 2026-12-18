from unittest.mock import MagicMock, Mock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture(autouse=True)
def connect(monkeypatch):
    monkeypatch.delenv("WEALTHLENS_DB_PASSWORD", raising=False)
    monkeypatch.delenv("WEALTHLENS_DB_PORT", raising=False)
    connect = Mock()
    monkeypatch.setattr(db.psycopg, "connect", connect)
    return connect


def test_health_ignores_database(connect, monkeypatch):
    monkeypatch.setenv("WEALTHLENS_DB_PASSWORD", "synthetic-test-value")
    connect.side_effect = psycopg.OperationalError("database unavailable")

    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    connect.assert_not_called()


def test_readiness_without_database_configuration(connect):
    response = TestClient(app).get("/api/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    connect.assert_not_called()


def test_readiness_runs_read_only_probe(connect, monkeypatch):
    monkeypatch.setenv("WEALTHLENS_DB_PASSWORD", "synthetic-test-value")
    monkeypatch.setenv("WEALTHLENS_DB_PORT", "55432")
    context = MagicMock()
    connect.return_value = context

    response = TestClient(app).get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert connect.call_args.kwargs["hostaddr"] == "127.0.0.1"
    assert connect.call_args.kwargs["port"] == "55432"
    context.__enter__.return_value.execute.assert_called_once_with("SELECT 1")
    context.__exit__.assert_called_once()


def test_readiness_hides_connection_failure(connect, monkeypatch):
    monkeypatch.setenv("WEALTHLENS_DB_PASSWORD", "synthetic-test-value")
    connect.side_effect = psycopg.OperationalError("synthetic connection details")

    response = TestClient(app).get("/api/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
