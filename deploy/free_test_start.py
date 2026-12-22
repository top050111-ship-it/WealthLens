"""Fail closed, use a dedicated disposable database, and supervise the existing worker."""
import os
import re
import signal
import subprocess
import sys
import time
from datetime import timedelta

from app.hosted_db import hosted_config, migrate, validate_dsn
from app.hosted_auth import digest

if os.environ.get("WEALTHLENS_TEST_ONLY") != "1":
    raise SystemExit("Synthetic test flag required.")
gate = os.environ.get("WEALTHLENS_TEST_GATE_PASSWORD", "")
invite = os.environ.get("WEALTHLENS_TEST_INVITE_CODE", "")
if not 24 <= len(gate) <= 256:
    raise SystemExit("Set a strong preview gate password.")
if not os.environ.get("WEALTHLENS_HOSTED_ORIGIN"):
    os.environ["WEALTHLENS_HOSTED_ORIGIN"] = os.environ.get("RENDER_EXTERNAL_URL", "")
origin = os.environ["WEALTHLENS_HOSTED_ORIGIN"]
if not origin.startswith("https://") or not origin.endswith(".onrender.com"):
    raise SystemExit("Configure the exact HTTPS Render preview origin.")
cfg = hosted_config()
if cfg is None or not cfg.secure_cookie:
    raise SystemExit("Invalid HTTPS origin or database configuration.")
db = validate_dsn(cfg.database_url)
if db.get("sslmode") != "verify-full" or db.get("dbname") != "wealthlens_synthetic_preview":
    raise SystemExit("Use a dedicated synthetic preview database with verify-full TLS.")
migrate(cfg)
email = "preview@example.org"
with cfg.connect() as conn:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (email,))
    account = conn.execute("SELECT 1 FROM wealthlens.accounts LIMIT 1").fetchone()
    previous = conn.execute("SELECT 1 FROM wealthlens.access_codes WHERE email=%s AND purpose='invite'", (email,)).fetchone()
    # Once an administrator is configured, an owner changing their email must never
    # cause the original bootstrap invitation to be re-issued.
    if cfg.invite_admin_id is None and not account and not previous:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", invite) or gate == invite:
            raise SystemExit("Set a separate app-compatible 43-character one-time invite.")
        conn.execute(
            "INSERT INTO wealthlens.access_codes (digest,email,purpose,expires_at) VALUES (%s,%s,'invite',now()+%s)",
            (digest(invite), email, timedelta(hours=24)),
        )
# Do not pass the invite token to child processes; only its digest exists in the database.
os.environ.pop("WEALTHLENS_TEST_INVITE_CODE", None)
# The synthetic preview is not a public developer API and never enables API docs.
os.environ.pop("WEALTHLENS_ENABLE_API_DOCS", None)
# Never load real operator rules in this disposable environment.
os.environ.pop("WEALTHLENS_TAX_CATALOG", None)
os.environ.pop("WEALTHLENS_SYNTHETIC_TAX_CATALOG", None)
worker_env = {**os.environ}
worker_env.pop("WEALTHLENS_TEST_GATE_PASSWORD", None)
worker_env.pop("WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID", None)
worker_env.pop("WEALTHLENS_VERIFIED_TAX_REVIEW", None)
worker = subprocess.Popen([sys.executable, "-m", "app.forecast_jobs"], env=worker_env)
web_env = {**os.environ, "WEALTHLENS_SYNTHETIC_TAX_CATALOG": "/app/preview-fixtures/synthetic-tax-catalog.json"}
web = subprocess.Popen([
    sys.executable, "-m", "uvicorn", "free_test_gate:app",
    "--host", "0.0.0.0", "--port", os.environ.get("PORT", "10000"),
    "--no-proxy-headers", "--no-access-log", "--ws", "none", "--limit-concurrency", "16",
], env=web_env)
def stop(*_):
    for child in (web, worker):
        if child.poll() is None:
            child.terminate()
signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
try:
    while web.poll() is None and worker.poll() is None:
        time.sleep(1)
finally:
    stop()
    for child in (web, worker):
        try: child.wait(timeout=10)
        except subprocess.TimeoutExpired: child.kill(); child.wait()
raise SystemExit(1 if web.returncode not in (0, -signal.SIGTERM) or worker.returncode not in (0, -signal.SIGTERM) else 0)
