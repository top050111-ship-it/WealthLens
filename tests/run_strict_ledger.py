"""Run ledger security tests with encryption required from process startup."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from psycopg import ProgrammingError, conninfo

BACKEND = Path(__file__).resolve().parents[1] / "backend"
TEST_DSN = "WEALTHLENS_TEST_DATABASE_URL"


def main():
    source = os.environ.get(TEST_DSN, "")
    try:
        db = conninfo.conninfo_to_dict(source)
    except ProgrammingError:
        db = {}
    # These tests create temporary databases and may provision a disposable role.
    # Never inherit libpq target overrides or reach an external database.
    if (
        not source or db.get("host") not in {"127.0.0.1", "::1"}
        or db.get("hostaddr", db.get("host")) != db.get("host")
        or db.get("dbname") != "postgres" or "port" not in db or "service" in db
    ):
        sys.exit(f"{TEST_DSN} must name the postgres database on an explicit loopback port on a disposable server.")
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("WEALTHLENS_", "PG", "PYTEST_"))
    }
    key_id = "synthetic-ci"
    env.update({
        TEST_DSN: source,
        "WEALTHLENS_REQUIRE_INTEGRATION": "1",
        "WEALTHLENS_LEDGER_ENCRYPTION": "required",
        "WEALTHLENS_LEDGER_ACTIVE_KEY_ID": key_id,
        "WEALTHLENS_LEDGER_KEYS_JSON": json.dumps({
            key_id: base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
        }),
    })
    return subprocess.run([
        sys.executable, "-m", "pytest", "-q", "tests/strict_ledger_mode.py",
    ], cwd=BACKEND, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
