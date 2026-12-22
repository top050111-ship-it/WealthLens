import importlib.util
from pathlib import Path
import tempfile
from unittest.mock import Mock

from cryptography.fernet import Fernet
import pytest


path = Path(__file__).resolve().parents[1] / "scripts" / "synthetic_db_backup.py"
spec = importlib.util.spec_from_file_location("synthetic_db_backup", path)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def test_encrypted_roundtrip_rejects_wrong_key_tamper_and_old_version(tmp_path):
    cipher = Fernet(Fernet.generate_key())
    archive = tmp_path / "archive"
    content = b"PGDMP not a real database"
    backup.write_new(archive, cipher.encrypt(backup.MAGIC + content))
    assert content not in archive.read_bytes()
    assert backup.decode(archive, cipher) == content
    with pytest.raises(backup.DrillError, match="authentication"):
        backup.decode(archive, Fernet(Fernet.generate_key()))
    damaged = bytearray(archive.read_bytes())
    damaged[80] = ord("a") if damaged[80] != ord("a") else ord("b")
    archive.write_bytes(damaged)
    with pytest.raises(backup.DrillError, match="authentication"):
        backup.decode(archive, cipher)
    archive.write_bytes(cipher.encrypt(b"not supported" + content))
    with pytest.raises(backup.DrillError, match="version"):
        backup.decode(archive, cipher)


def test_protected_files_reject_symlinks_broad_perms_and_overwrite(tmp_path):
    dest = tmp_path / "new"
    backup.write_new(dest, b"test")
    with pytest.raises(backup.DrillError, match="no overwrite"):
        backup.write_new(dest, b"other")
    assert dest.read_bytes() == b"test"
    link = tmp_path / "link"
    link.symlink_to(dest)
    with pytest.raises(backup.DrillError):
        backup.read_file(link, 10)
    with pytest.raises(backup.DrillError):
        backup.read_file(dest, 3)
    dest.chmod(0o644)
    with pytest.raises(backup.DrillError):
        backup.read_file(dest, 10)
    with pytest.raises(backup.DrillError):
        backup.read_file(Path(tempfile.gettempdir()), 10)


def test_restore_never_called_for_unauthenticated_artifact(tmp_path, monkeypatch):
    key, archive = tmp_path / "key", tmp_path / "archive"
    backup.write_new(key, Fernet.generate_key())
    backup.write_new(archive, b"not authentic")
    child = Mock(side_effect=AssertionError("no server should start"))
    monkeypatch.setattr(backup, "command", child)
    with pytest.raises(SystemExit) as result:
        backup.main(["restore-drill", "--key", str(key), "--archive", str(archive)])
    assert result.value.code == 1
    child.assert_not_called()


def test_local_source_guard_rejects_service_connstrings_and_non_synthetic_db(tmp_path, monkeypatch):
    child = Mock(side_effect=AssertionError("no server should be contacted"))
    monkeypatch.setattr(backup, "command", child)
    cipher = Fernet(Fernet.generate_key())
    with pytest.raises(backup.DrillError, match="synthetic database name"):
        backup.dump(tmp_path, 5432, "owner", "postgresql://example/db", cipher, tmp_path / "out")
    with pytest.raises(backup.DrillError, match="Unix socket"):
        backup.dump(tmp_path, 5432, "owner", "wealthlens_synthetic_lab", cipher, tmp_path / "out")
    child.assert_not_called()


def test_postgres_roundtrip(monkeypatch, tmp_path):
    """Opt-in: needs PostgreSQL server/client tools and Linux tmpfs."""
    import os

    if os.getenv("WEALTHLENS_SYNTHETIC_BACKUP_INTEGRATION") != "1":
        pytest.skip("set WEALTHLENS_SYNTHETIC_BACKUP_INTEGRATION=1 to run PostgreSQL drill")
    backup.require_ram_disk()
    with tempfile.TemporaryDirectory(prefix="wl-source-", dir="/dev/shm") as root:
        scratch = Path(root)
        cluster = scratch / "db"
        loopback = os.getenv("WEALTHLENS_SYNTHETIC_BACKUP_LOOPBACK") == "1"
        env, _, options, *_ = backup.init_cluster(scratch, loopback)
        database = "wealthlens_synthetic_fixture"
        source_sql = backup.sql
        try:
            backup.command(["pg_ctl", "-D", str(cluster), "-l", "/dev/null", "-w",
                            "-o", options,
                            "start"], env)
            source_sql("postgres", f"CREATE DATABASE {database}", env)
            source_sql(database, "CREATE SCHEMA wealthlens; CREATE TABLE wealthlens.schema_versions "
                                 "(version text PRIMARY KEY, installed_at timestamptz NOT NULL DEFAULT now())", env)
            migrations = sorted((path.parents[1] / "backend" / "app" / "migrations").glob("[0-9]*.sql"))
            assert migrations
            for migration in migrations:
                backup.command(["psql", "--no-psqlrc", "--no-password", "--set=ON_ERROR_STOP=1",
                                f"--dbname={database}"], env, payload=migration.read_bytes())
                source_sql(database, "INSERT INTO wealthlens.schema_versions(version) "
                                     f"VALUES ('{migration.stem}')", env)
            source_sql(database, "INSERT INTO wealthlens.accounts (id, email, password_hash) VALUES "
                                 "('7e5fa4b8-1edf-4ee1-ad4b-bf92f60df001', 'synthetic@example.invalid', 'synthetic'); "
                                 "INSERT INTO wealthlens.workspaces (owner_id, document) VALUES "
                                 "('7e5fa4b8-1edf-4ee1-ad4b-bf92f60df001', '{\"marker\":\"synthetic sentinel\"}');", env)
            key, archive = tmp_path / "key", tmp_path / "archive"
            assert backup.main(["keygen", str(key)]) is None
            common = ["--key", str(key), "--archive", str(archive)]
            source_options = (["--loopback", "--port", env["PGPORT"], "--pgpass-file", env["PGPASSFILE"]]
                              if loopback else ["--socket-dir", str(scratch)])
            dump_args = ["backup", *common, "--synthetic-only", *source_options,
                         "--user", "wl_owner", "--database", database]
            with pytest.raises(SystemExit) as result:
                backup.main(dump_args)
            assert result.value.code == 1
            assert not archive.exists()
            source_sql(database, f"COMMENT ON DATABASE {database} IS '{backup.MARKER}'", env)
            backup.main(dump_args)
            backup.main(["verify", *common])

            restored_sockets = []

            def verify_fixture(db, statement, settings):
                if db == "wealthlens_synthetic_restore" and statement.startswith("SELECT EXISTS"):
                    assert settings["PGUSER"] == "wl_restore"
                    assert settings["PGHOST"] != env["PGHOST"] or settings["PGPORT"] != env["PGPORT"]
                    restored_sockets.append(Path(settings["PGPASSFILE"]).parent if loopback
                                            else Path(settings["PGHOST"]))
                    assert source_sql(db, "SELECT document->>'marker' FROM wealthlens.workspaces", settings) == b"synthetic sentinel"
                    assert source_sql(db, "SELECT count(*) FROM wealthlens.schema_versions", settings) == str(len(migrations)).encode()
                    assert source_sql(db, "SELECT count(*) FROM wealthlens.accounts", settings) == b"1"
                return source_sql(db, statement, settings)

            monkeypatch.setattr(backup, "sql", verify_fixture)
            backup.main(["restore-drill", *common, *(["--loopback"] if loopback else [])])
            assert len(restored_sockets) == 1 and not restored_sockets[0].exists()
            assert source_sql(database, "SELECT count(*) FROM wealthlens.workspaces", env) == b"1"
        finally:
            if (cluster / "postmaster.pid").exists():
                backup.command(["pg_ctl", "-D", str(cluster), "-w", "-m", "immediate", "stop"], env)
