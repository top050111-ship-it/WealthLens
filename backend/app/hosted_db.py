"""Opt-in PostgreSQL configuration independent of the Phase 0 readiness probe."""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row

migration_directory = Path(__file__).with_name("migrations")


def migrations():
    return sorted(migration_directory.glob("[0-9]*.sql"))


@dataclass(frozen=True)
class HostedConfig:
    database_url: str
    origin: str

    @property
    def secure_cookie(self):
        return self.origin.startswith("https://")

    @property
    def session_cookie(self):
        return "__Host-wealthlens_session" if self.secure_cookie else "wealthlens_dev_session"

    def connect(self):
        return psycopg.connect(self.database_url, connect_timeout=3, row_factory=dict_row)


def hosted_config() -> HostedConfig | None:
    dsn = os.environ.get("WEALTHLENS_HOSTED_DATABASE_URL")
    origin = os.environ.get("WEALTHLENS_HOSTED_ORIGIN")
    if not dsn or not origin:
        return None
    try:
        address = urlsplit(origin)
        if not address.hostname or address.username or address.password:
            return None
        if address.path or address.query or address.fragment or address.netloc.endswith(":"):
            return None
        if address.port == 0:
            return None
    except ValueError:
        return None
    if address.scheme != "https" and not (
        address.scheme == "http" and address.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        return None
    return HostedConfig(dsn, origin)


def migrate(config: HostedConfig):
    """Install pending schema versions in a transaction using the migration role."""
    with config.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(814071, 1445)")
        db.execute("CREATE SCHEMA IF NOT EXISTS wealthlens")
        db.execute(
            """CREATE TABLE IF NOT EXISTS wealthlens.schema_versions (
                version text PRIMARY KEY,
                installed_at timestamptz NOT NULL DEFAULT now()
            )"""
        )
        installed = {row["version"] for row in db.execute("SELECT version FROM wealthlens.schema_versions")}
        for migration in migrations():
            if migration.stem not in installed:
                db.execute(migration.read_text(encoding="utf-8"))
                db.execute("INSERT INTO wealthlens.schema_versions(version) VALUES (%s)", (migration.stem,))


def hosted_schema_ready(config: HostedConfig):
    with config.connect() as db:
        installed = {row["version"] for row in db.execute("SELECT version FROM wealthlens.schema_versions")}
    return {migration.stem for migration in migrations()} <= installed
