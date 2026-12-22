"""Explicit-only regression: use the strict runner, not the default pytest suite."""
import os

from test_hosted import PASSWORD, WRITE, activate, workbook


def test_hosted_encrypted_from_start(hosted_database):
    cfg = hosted_database
    owner = activate(cfg, "strict-owner@example.org")
    unrelated = activate(cfg, "strict-unrelated@example.org")
    doc = workbook()
    first = owner.put("/api/v1/workspace", headers=WRITE, json={"revision": None, "workspace": doc})
    assert first.status_code == 200
    older_revision = first.json()["revision"]
    doc["spending_krw"] += 1
    second = owner.put("/api/v1/workspace", headers=WRITE, json={"revision": older_revision, "workspace": doc})
    assert second.status_code == 200
    assert owner.get("/api/v1/workspace").json()["workspace"]["spending_krw"] == doc["spending_krw"]
    history = owner.get("/api/v1/workspace/history")
    assert history.status_code == 200
    assert history.json()["entries"][0]["revision"] == older_revision
    raw = owner.post("/api/v1/workspace/raw", headers=WRITE, json={
        "password": PASSWORD,
        "revision": older_revision,
    })
    assert raw.status_code == 200
    assert raw.json()["workspace"]["spending_krw"] == doc["spending_krw"] - 1
    assert unrelated.get("/api/v1/workspace").json()["workspace"] is None
    assert unrelated.get("/api/v1/workspace/history").json()["entries"] == []
    with cfg.connect() as db:
        current = db.execute("SELECT document FROM wealthlens.workspaces").fetchone()["document"]
        previous = db.execute("SELECT document FROM wealthlens.workspace_history").fetchone()["document"]
        for envelope in (current, previous):
            assert envelope["key_id"] == os.environ["WEALTHLENS_LEDGER_ACTIVE_KEY_ID"]
            assert "ciphertext" in envelope
            assert "assets" not in envelope and "accounts" not in envelope
