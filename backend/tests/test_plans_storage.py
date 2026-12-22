import base64
from dataclasses import replace
from json import dumps
from uuid import uuid4

import psycopg
import pytest

from app.hosted_db import hosted_config
from app.ledger_storage import INCOME, MARKER, PLAN_FIELDS, REVIEW, SPENDING, LedgerCodec, LedgerStorageError, reencrypt_plans
from test_hosted import WRITE, activate
from test_p3_spending import household, spending


def configure(monkeypatch, active="key-a", both=False):
    base = 64 if active == "key-a" else 96
    keys = {active: base64.b64encode(bytes(range(base, base + 32))).decode()}
    if both:
        keys["key-a"] = base64.b64encode(bytes(range(64, 96))).decode()
    monkeypatch.setenv("WEALTHLENS_PLANS_ENCRYPTION", "required")
    monkeypatch.setenv("WEALTHLENS_PLANS_ACTIVE_KEY_ID", active)
    monkeypatch.setenv("WEALTHLENS_PLANS_KEYS_JSON", dumps(keys))
    return LedgerCodec.from_env("WEALTHLENS_PLANS")


def save(client, path, key, payload, revision=None):
    result = client.put(path, headers=WRITE, json={"revision": revision, key: payload})
    assert result.status_code == 200, result.text
    return result.json()


def test_scope_cutover_rotation_and_read_paths(hosted_database, monkeypatch):
    for part in ("ENCRYPTION", "ACTIVE_KEY_ID", "KEYS_JSON"):
        monkeypatch.delenv("WEALTHLENS_PLANS_" + part, raising=False)
    cfg = replace(hosted_database, plans_codec=LedgerCodec())
    first = activate(cfg, "plan-cutover@example.org")
    other = activate(cfg, "plan-cutover-other@example.org")
    p2, p3, review = ("/api/v1/income-plan", "/api/v1/spending-plan", "/api/v1/review/settings")
    one = save(first, p2, "plan", household().model_dump(mode="json"))
    two = save(first, p3, "plan", spending(income_revision=one["revision"]).model_dump(mode="json"))
    settings = first.get(review).json()["settings"]
    settings["current_essential_monthly_krw"] = 200_000
    three = save(first, review, "settings", settings)
    codec = configure(monkeypatch)
    enc = replace(cfg, plans_codec=codec)
    for path in (p2, p3, review):
        assert first.get(path).status_code == 503
    with pytest.raises(LedgerStorageError):
        reencrypt_plans(enc)
    assert reencrypt_plans(enc, allow_legacy=True) == {INCOME: 1, SPENDING: 1, REVIEW: 1}
    for table, field in PLAN_FIELDS.items():
        with cfg.connect() as db:
            result = db.execute(f"SELECT {field} FROM wealthlens.{table}").fetchone()[field]
            assert set(result) == {MARKER, "key_id", "nonce", "ciphertext"}
        with pytest.raises(psycopg.errors.CheckViolation), cfg.connect() as db:
            db.execute(f"UPDATE wealthlens.{table} SET {field}='{{}}'")
    assert first.get(p2 + "/export").json()["plan"] == one["plan"]
    assert first.get(p3 + "/export").json()["plan"] == two["plan"]
    assert first.get(review).json() == three
    assert other.get(p2).json()["plan"] is None
    assert other.get(p3).json()["plan"] is None
    assert other.get(review).json()["revision"] is None
    rotated = configure(monkeypatch, "key-b", both=True)
    assert reencrypt_plans(replace(cfg, plans_codec=rotated)) == {INCOME: 1, SPENDING: 1, REVIEW: 1}
    configure(monkeypatch, "key-b")
    assert first.get(p3 + "/options").json()["income_revision"] == one["revision"]
    updated = save(first, review, "settings", settings, three["revision"])
    assert updated["revision"] != three["revision"]
    configure(monkeypatch, "key-a")
    assert first.get(review).status_code == 503
    assert first.get("/api/v1/workspace").status_code == 200


def test_context_and_scope_key_separation(hosted_database, monkeypatch):
    codec = configure(monkeypatch)
    owner, revision = uuid4(), uuid4()
    envelope = codec.seal({"private": "synthetic"}, owner, revision, INCOME)
    for other_owner, other_revision, other_table in [
        (uuid4(), revision, INCOME), (owner, uuid4(), INCOME), (owner, revision, SPENDING),
    ]:
        with pytest.raises(LedgerStorageError):
            codec.open(envelope, other_owner, other_revision, other_table)
    monkeypatch.setenv("WEALTHLENS_LEDGER_ENCRYPTION", "required")
    monkeypatch.setenv("WEALTHLENS_LEDGER_ACTIVE_KEY_ID", "key-a")
    monkeypatch.setenv("WEALTHLENS_LEDGER_KEYS_JSON", dumps({"key-a": base64.b64encode(codec.keys["key-a"]).decode()}))
    assert hosted_config() is None
