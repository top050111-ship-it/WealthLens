from fastapi.testclient import TestClient
from app.main import app


def test_public_demo_serves_only_static_app_without_opening_account_server(
    monkeypatch, tmp_path
):
    from app import hosted_web

    monkeypatch.delenv("WEALTHLENS_HOSTED_DATABASE_URL", raising=False)
    monkeypatch.delenv("WEALTHLENS_HOSTED_ORIGIN", raising=False)
    tmp_path.joinpath("index.html").write_text(
        "<html><head></head><body>synthetic demo</body></html>"
    )
    tmp_path.joinpath("assets").mkdir()
    tmp_path.joinpath("assets", "synthetic.js").write_text(
        "/* synthetic static bundle */"
    )
    monkeypatch.setattr(hosted_web, "dist", tmp_path)
    client = TestClient(app)
    assert client.get("/demo").status_code == 200
    assert client.get("/assets/synthetic.js").status_code == 200
    assert client.get("/").status_code == 404
    assert client.get("/api/v1/workspace").status_code == 503
    assert client.get("/api/v1/auth/session").status_code == 503
    assert client.get("/api/v1/signup").status_code == 503


def test_test_only_preview_marks_static_page_without_exposing_settings(monkeypatch, tmp_path):
    from app import hosted_web
    monkeypatch.delenv("WEALTHLENS_HOSTED_DATABASE_URL", raising=False)
    monkeypatch.delenv("WEALTHLENS_HOSTED_ORIGIN", raising=False)
    tmp_path.joinpath("index.html").write_text("<html><head></head><body>synthetic demo</body></html>")
    monkeypatch.setattr(hosted_web, "dist", tmp_path)
    client = TestClient(app)
    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    assert 'name="wealthlens-preview" content="synthetic-only"' in client.get("/demo").text
    monkeypatch.delenv("WEALTHLENS_TEST_ONLY")
    assert 'name="wealthlens-preview"' not in client.get("/demo").text
