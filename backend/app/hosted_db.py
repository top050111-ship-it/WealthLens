"""Opt-in PostgreSQL configuration independent of the Phase 0 readiness probe."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict

from .ledger_storage import LedgerCodec, LedgerConfigError

migration_directory = Path(__file__).with_name("migrations")
API_STATEMENT_TIMEOUT_MS = 15_000
MAINTENANCE_STATEMENT_TIMEOUT_MS = 120_000


def migrations():
    return sorted(migration_directory.glob("[0-9]*.sql"))


@dataclass(frozen=True)
class HostedConfig:
    database_url: str
    origin: str
    invite_admin_id: UUID | None = None
    ledger_codec: LedgerCodec = field(default_factory=LedgerCodec, repr=False)
    plans_codec: LedgerCodec = field(default_factory=LedgerCodec, repr=False)

    def can_issue_invites(self, owner_id: UUID) -> bool:
        return self.invite_admin_id is not None and self.invite_admin_id == owner_id

    @property
    def secure_cookie(self):
        return self.origin.startswith("https://")

    @property
    def session_cookie(self):
        return "__Host-wealthlens_session" if self.secure_cookie else "wealthlens_dev_session"

    def connect(self, *, maintenance=False):
        settings = validate_dsn(self.database_url)
        timeout = MAINTENANCE_STATEMENT_TIMEOUT_MS if maintenance else API_STATEMENT_TIMEOUT_MS
        settings.update(connect_timeout=3, row_factory=dict_row, options=f"-c statement_timeout={timeout} -c lock_timeout=3000")
        return psycopg.connect(**settings)


def hosted_config() -> HostedConfig | None:
    dsn = os.environ.get("WEALTHLENS_HOSTED_DATABASE_URL")
    origin = os.environ.get("WEALTHLENS_HOSTED_ORIGIN")
    if not dsn or not origin:
        return None
    try:
        address = urlsplit(origin)
        if not address.hostname or address.username or address.password:
            return None
        if address.path not in ("", "/") or address.query or address.fragment or address.netloc.endswith(":"):
            return None
        if address.port == 0:
            return None
    except ValueError:
        return None
    if address.scheme != "https" and not (
        address.scheme == "http" and address.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        return None
    # Browsers serialize origins canonically; normalize harmless casing/default port/slash.
    host = address.hostname.lower()
    host = f"[{host}]" if ":" in host else host.encode("idna").decode("ascii")
    port = address.port
    origin = f"{address.scheme.lower()}://{host}" + (f":{port}" if port and port != (443 if address.scheme.lower() == "https" else 80) else "")
    validate_dsn(dsn)
    try:
        admin_id = UUID(os.environ.get("WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID", ""))
    except ValueError:
        admin_id = None  # Missing/malformed configuration never grants a role.
    try:
        ledger_codec = LedgerCodec.from_env()
        plans_codec = LedgerCodec.from_env("WEALTHLENS_PLANS")
        if set(ledger_codec.keys.values()) & set(plans_codec.keys.values()):
            raise LedgerConfigError("Encryption scopes must use distinct keys.")
    except LedgerConfigError:
        return None  # Reject the hosted configuration; never silently fall back to plaintext.
    return HostedConfig(dsn, origin, admin_id, ledger_codec, plans_codec)


def validate_dsn(dsn: str):
    try:
        settings = conninfo_to_dict(dsn)
    except psycopg.Error:
        raise ValueError("유효한 PostgreSQL 연결 설정이 필요합니다.") from None
    # Service files can hide connection destinations. Require an inspectable DSN instead.
    if settings.get("service") or os.environ.get("PGSERVICE"):
        raise ValueError("PostgreSQL service 대신 명시적인 연결 설정을 사용하세요.")
    for key, variable in (("host", "PGHOST"), ("hostaddr", "PGHOSTADDR"), ("sslmode", "PGSSLMODE")):
        if not settings.get(key) and os.environ.get(variable):
            settings[key] = os.environ[variable]
    hosts = (settings.get("host") or "").split(",") + (settings.get("hostaddr") or "").split(",")
    remote = any(host and host not in {"localhost", "127.0.0.1", "::1"} and not host.startswith("/") for host in hosts)
    if remote and settings.get("sslmode") != "verify-full":
        raise ValueError("원격 PostgreSQL에는 sslmode=verify-full이 필요합니다.")
    return settings


def migrate(config: HostedConfig):
    """Install pending schema versions in a transaction using the migration role."""
    with config.connect(maintenance=True) as db:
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
