import base64
from dataclasses import replace
import json
from uuid import uuid4

import psycopg
import pytest

from app.ledger_storage import (
    HISTORY, MARKER, TABLE, LedgerCodec, LedgerConfigError, LedgerStorageError, reencrypt_existing,
)
from test_hosted import PASSWORD, WRITE, activate, workbook


def encryption_env(monkeypatch, active="test-k1", *, both=False):
    keys = {"test-k1": bytes(range(32))}
    if both or active == "test-k2":
        keys["test-k2"] = bytes(range(32, 64))
    if not both:
        keys = {active: keys[active]}
    monkeypatch.setenv("WEALTHLENS_LEDGER_ENCRYPTION", "required")
    monkeypatch.setenv("WEALTHLENS_LEDGER_ACTIVE_KEY_ID", active)
    monkeypatch.setenv("WEALTHLENS_LEDGER_KEYS_JSON", json.dumps({
        key_id: base64.b64encode(key).decode("ascii") for key_id, key in keys.items()
    }))
    return LedgerCodec.from_env()


def test_authenticated_storage_rejects_wrong_context_and_missing_key(monkeypatch):
    codec = encryption_env(monkeypatch)
    owner, revision = uuid4(), uuid4()
    doc = {"version": 2, "label": "synthetic only"}
    stored = codec.seal(doc, owner, revision, TABLE)
    assert codec.seal(doc, owner, revision, TABLE) != stored
    assert codec.open(stored, owner, revision, TABLE) == doc
    for bad in [
        (codec, stored, uuid4(), revision, TABLE),
        (codec, stored, owner, uuid4(), TABLE),
        (codec, stored, owner, revision, HISTORY),
        (codec, {**stored, MARKER: True}, owner, revision, TABLE),
        (codec, {**stored, "ciphertext": base64.b64encode(b"incorrect contents").decode()}, owner, revision, TABLE),
        (codec, {**stored, "nonce": "===="}, owner, revision, TABLE),
        (codec, doc, owner, revision, TABLE),
        (LedgerCodec(), stored, owner, revision, TABLE),
        (encryption_env(monkeypatch, "test-k2"), stored, owner, revision, TABLE),
    ]:
        candidate, *args = bad
        with pytest.raises(LedgerStorageError):
            candidate.open(*args)


@pytest.mark.parametrize("value", ["{}", "not-json", '{"test-k1":"invalid"}', '{"test-k1":"a","test-k1":"a"}'])
def test_invalid_config_is_generic(monkeypatch, value):
    encryption_env(monkeypatch)
    monkeypatch.setenv("WEALTHLENS_LEDGER_KEYS_JSON", value)
    with pytest.raises(LedgerConfigError, match="Invalid WealthLens ledger encryption configuration"):
        LedgerCodec.from_env()


def save(client, doc, rev=None):
    result = client.put("/api/v1/workspace", headers=WRITE, json={"revision":rev,"workspace":doc})
    assert result.status_code == 200, result.text
    return result.json()["revision"]


def test_cutover_rotation_and_restore_using_api(hosted_database, monkeypatch):
    cfg = hosted_database
    user = activate(cfg, "encrypted-ledger@example.org")
    original = workbook()
    rev1 = save(user, original)
    v2 = {**original, "spending_krw": original["spending_krw"] + 1}
    rev2 = save(user, v2, rev1)
    codec = encryption_env(monkeypatch)
    enc_cfg = replace(cfg, ledger_codec=codec)
    assert user.get("/api/v1/workspace").status_code == 503
    with pytest.raises(LedgerStorageError, match="Legacy plaintext"):
        reencrypt_existing(enc_cfg)
    assert reencrypt_existing(enc_cfg, allow_legacy=True) == {TABLE:1, HISTORY:1}
    assert reencrypt_existing(enc_cfg) == {TABLE:0, HISTORY:0}
    with cfg.connect() as db:
        for table in (TABLE, HISTORY):
            document = db.execute(f"SELECT document FROM wealthlens.{table}").fetchone()["document"]
            assert set(document) == {MARKER, "key_id", "nonce", "ciphertext"}
            assert "test-k1" == document["key_id"]
    with pytest.raises(psycopg.errors.CheckViolation):
        with cfg.connect() as db:
            db.execute("UPDATE wealthlens.workspaces SET document='{}'")
    assert user.get("/api/v1/workspace").json()["revision"] == rev2
    history_before = user.get("/api/v1/workspace/history").json()["entries"][0]
    assert history_before["revision"] == rev1
    raw = user.post("/api/v1/workspace/raw", headers=WRITE, json={"revision":rev1,"password":PASSWORD})
    assert raw.status_code == 200, raw.text
    assert raw.json()["workspace"]["spending_krw"] == original["spending_krw"]
    rotated = encryption_env(monkeypatch, "test-k2", both=True)
    assert reencrypt_existing(replace(cfg, ledger_codec=rotated)) == {TABLE:1, HISTORY:1}
    encryption_env(monkeypatch, "test-k2")
    assert user.get("/api/v1/workspace").json()["revision"] == rev2
    assert user.get("/api/v1/workspace/history").json()["entries"][0]["document_hash"] == history_before["document_hash"]
    restored = user.post("/api/v1/workspace/restore", headers=WRITE,
                         json={"revision":rev2,"source_revision":rev1,"password":PASSWORD})
    assert restored.status_code == 200, restored.text
    assert restored.json()["workspace"]["spending_krw"] == original["spending_krw"]
    with cfg.connect() as db:
        for table in (TABLE, HISTORY):
            seen = db.execute(f"SELECT DISTINCT document->>'key_id' AS key_id FROM wealthlens.{table}").fetchall()
            assert seen == [{"key_id":"test-k2"}]
    encryption_env(monkeypatch)
    assert user.get("/api/v1/workspace").status_code == 503
    monkeypatch.setenv("WEALTHLENS_LEDGER_KEYS_JSON", "broken")
    assert user.get("/api/v1/workspace").status_code == 503
