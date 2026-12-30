"""Run the real hosted browser flow against a new, disposable loopback database.

All passwords, invite codes and financial inputs in this runner are synthetic.
Run with backend's locked Python environment; no production configuration is used.
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from uuid import uuid4

import psycopg
from psycopg import conninfo, sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.hosted_auth import issue_code  # noqa: E402
from app.hosted_db import HostedConfig, migrate  # noqa: E402


def run():
    admin = os.environ.get("WEALTHLENS_TEST_DATABASE_URL")
    if not admin:
        raise SystemExit("WEALTHLENS_TEST_DATABASE_URL is required (disposable loopback PostgreSQL).")
    settings = conninfo.conninfo_to_dict(admin)
    if settings.get("host") not in {"127.0.0.1", "localhost", "::1"} or settings.get("hostaddr", "127.0.0.1") not in {"127.0.0.1", "::1"}:
        raise SystemExit("Hosted E2E only accepts a disposable loopback PostgreSQL server.")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    name = "wealthlens_e2e_" + uuid4().hex
    config = HostedConfig(conninfo.make_conninfo(admin, dbname=name), f"http://127.0.0.1:{port}")
    env = os.environ | {
        "WEALTHLENS_HOSTED_DATABASE_URL": config.database_url,
        "WEALTHLENS_HOSTED_ORIGIN": config.origin,
        "WEALTHLENS_REQUIRE_INTEGRATION": "1",
        "WEALTHLENS_ENABLE_API_DOCS": "0",
    }
    # Catalogs and Phase 0 settings from the caller must not leak into the synthetic service.
    for key in ("WEALTHLENS_TAX_CATALOG", "WEALTHLENS_DB_PASSWORD", "WEALTHLENS_DB_PORT"):
        env.pop(key, None)
    services = []
    with psycopg.connect(admin, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(config)
            env["WEALTHLENS_HOSTED_E2E_CODE"] = issue_code(config, "synthetic-browser@example.org", "invite")
            env["WEALTHLENS_HOSTED_E2E_ORIGIN"] = config.origin
            env["WEALTHLENS_SIMULATION_E2E_CODE"] = issue_code(config, "synthetic-cells@example.org", "invite")
            env["WEALTHLENS_TAB_A_E2E_CODE"] = issue_code(config, "synthetic-tab-a@example.org", "invite")
            env["WEALTHLENS_TAB_B_E2E_CODE"] = issue_code(config, "synthetic-tab-b@example.org", "invite")
            with tempfile.TemporaryDirectory(prefix="wealthlens-e2e-") as directory:
                with (Path(directory) / "services.log").open("w+") as log:
                    try:
                        commands = [
                            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-proxy-headers", "--no-access-log"],
                            [sys.executable, "-m", "app.forecast_jobs"],
                        ]
                        for command in commands:
                            services.append(subprocess.Popen(command, cwd=ROOT / "backend", env=env, stdout=log, stderr=log))
                        deadline = time.monotonic() + 25
                        while time.monotonic() < deadline:
                            if any(service.poll() is not None for service in services):
                                raise RuntimeError("Synthetic API or worker exited before readiness.")
                            try:
                                with urlopen(config.origin + "/api/v1/ready", timeout=1) as response:
                                    if response.status == 200:
                                        break
                            except OSError:
                                time.sleep(.2)
                        else:
                            raise RuntimeError("Synthetic API did not become ready.")
                        result = subprocess.run(["node", "--test", "hosted.test.mjs"], cwd=ROOT / "tests/browser", env=env, check=False, timeout=180)
                        if any(service.poll() is not None for service in services):
                            raise RuntimeError("Synthetic API or worker exited during E2E.")
                        return result.returncode
                    finally:
                        for service in services:
                            service.terminate()
                        for service in services:
                            try:
                                service.wait(timeout=10)
                            except subprocess.TimeoutExpired:
                                service.kill()
                                service.wait()
        finally:
            # The name was generated here; this is never the caller's database.
            db.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


if __name__ == "__main__":
    sys.exit(run())
