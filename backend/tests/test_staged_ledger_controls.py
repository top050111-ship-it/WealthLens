"""Combined opt-in encryption/RLS regression on disposable PostgreSQL only."""
import base64
import json
import secrets
from uuid import UUID

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.ledger_rls import OWNER_SETTING
from app.hosted_db import hosted_config
from app.ledger_storage import reencrypt_existing
from test_hosted import WRITE, PASSWORD
from test_ledger_rls import ledger_pilot as ledger_pilot
from test_p7_sharing import setup, create, open_link


def test_encrypted_ledger_history_with_rls_and_authorized_sharing(ledger_pilot, monkeypatch):
    cfg, restricted_dsn = ledger_pilot
    monkeypatch.setenv("WEALTHLENS_LEDGER_ENCRYPTION", "required")
    monkeypatch.setenv("WEALTHLENS_LEDGER_ACTIVE_KEY_ID", "synthetic-combined")
    monkeypatch.setenv("WEALTHLENS_LEDGER_KEYS_JSON", json.dumps({
        "synthetic-combined": base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    }))
    assert reencrypt_existing(hosted_config()) == {"workspaces": 0, "workspace_history": 0}
    owner, recipient, outsider, book, initial = setup(cfg)
    owner_id = UUID(owner.get("/api/v1/auth/session").json()["owner_id"])
    recipient_id = UUID(recipient.get("/api/v1/auth/session").json()["owner_id"])
    frozen, _, _ = create(owner, mode="snapshot", hide_amounts=False, scopes=["dashboard"])
    live, _, _ = create(owner, mode="live", hide_amounts=False, scopes=["dashboard"])
    before = open_link(recipient, frozen["token"]).json()["payload"]
    assert open_link(outsider, live["token"]).status_code == 404
    book.assets[-1].minor_value = 700
    updated = owner.put("/api/v1/workspace", headers=WRITE, json={
        "revision": initial["revision"], "workspace": book.model_dump(mode="json")
    })
    assert updated.status_code == 200, updated.text
    assert open_link(recipient, frozen["token"]).json()["payload"] == before
    assert open_link(recipient, live["token"]).json()["payload"]["dashboard"]["known_assets_krw"] == 900
    assert recipient.get("/api/v1/workspace").json()["workspace"] is None
    history = owner.get("/api/v1/workspace/history")
    assert history.status_code == 200, history.text
    assert history.json()["entries"][0]["revision"] == initial["revision"]
    archived = owner.post("/api/v1/workspace/raw", headers=WRITE, json={
        "password": PASSWORD, "revision": initial["revision"]
    })
    assert archived.status_code == 200, archived.text
    assert archived.json()["revision"] == initial["revision"]
    with cfg.connect() as db:
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("UPDATE wealthlens.workspaces SET document=%s WHERE owner_id=%s", (Jsonb({"version": 2}), owner_id))
    with psycopg.connect(restricted_dsn) as db:
        db.execute("SELECT set_config(%s,%s,true)", (OWNER_SETTING, str(recipient_id)))
        assert db.execute("SELECT document FROM wealthlens.workspaces").fetchall() == []
        assert db.execute("SELECT document FROM wealthlens.workspace_history").fetchall() == []
    with psycopg.connect(restricted_dsn) as db:
        db.execute("SELECT set_config(%s,%s,true)", (OWNER_SETTING, str(owner_id)))
        raw = db.execute("SELECT document FROM wealthlens.workspaces").fetchone()[0]
        old = db.execute("SELECT document FROM wealthlens.workspace_history").fetchone()[0]
        assert raw != updated.json()["workspace"]
        for envelope in (raw, old):
            assert "assets" not in envelope and "accounts" not in envelope
            assert "비공개" not in json.dumps(envelope, ensure_ascii=False)
