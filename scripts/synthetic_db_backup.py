"""Bounded, offline WealthLens PostgreSQL backup and disposable restore drill (Linux)."""

import argparse
import os
from pathlib import Path
import re
import secrets
import socket as net_socket
import selectors
import stat
import subprocess
import tempfile
import time

from cryptography.fernet import Fernet, InvalidToken


MARKER = "wealthlens:synthetic-only:v1"
MAGIC = b"WealthLens synthetic postgres archive v1\n"
MAX_DUMP = 16 * 1024 * 1024
MAX_ARTIFACT = 24 * 1024 * 1024
TIMEOUT = 120
ROLE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
DB = re.compile(r"wealthlens_synthetic_[a-z0-9_]{1,42}\Z")


class DrillError(Exception):
    pass


def env(socket: Path | str | None = None, port: int = 5432, user: str = "wl_owner",
        passfile: Path | None = None) -> dict:
    # Do not inherit DATABASE_URL, service definitions, PGOPTIONS, or pgpass paths.
    result = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C",
              "PGCONNECT_TIMEOUT": "5", "PGPASSFILE": "/dev/null"}
    if socket is not None:
        result.update(PGHOST=str(socket), PGPORT=str(port), PGUSER=user)
    if passfile is not None:
        result["PGPASSFILE"] = str(passfile)
    if socket == "127.0.0.1":
        result["PGREQUIREAUTH"] = "scram-sha-256"
    return result


def command(args, environment, *, payload=None, limit=0):
    """Never emit subprocess stderr, SQL, filenames, credentials, or row values."""
    kwargs = dict(env=environment, stderr=subprocess.DEVNULL)
    try:
        if not limit:
            subprocess.run(args, **kwargs, stdout=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL if payload is None else None,
                           input=payload, check=True, timeout=TIMEOUT)
            return b""
        with subprocess.Popen(args, **kwargs, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as process:
            try:
                data = bytearray()
                deadline = time.monotonic() + TIMEOUT
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise DrillError(f"{args[0]} timed out")
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        if len(chunk) > limit - len(data):
                            raise DrillError(f"{args[0]} output exceeds the drill limit")
                        data.extend(chunk)
                if process.wait(timeout=max(0, deadline - time.monotonic())):
                    raise DrillError(f"{args[0]} failed")
                return bytes(data)
            finally:
                if process.poll() is None:
                    process.kill()
    except (OSError, subprocess.SubprocessError):
        raise DrillError(f"{args[0]} failed or timed out") from None


def read_file(path: Path, limit: int) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_size > limit):
                raise DrillError("input must be a small owner-only regular file")
            data = file.read(limit + 1)
            if len(data) > limit:
                raise DrillError("input exceeded its size limit")
            return data
    except OSError:
        raise DrillError("unable to read a protected input file") from None


def write_new(path: Path, data: bytes) -> None:
    created = False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        created = True
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    except OSError:
        if created:
            path.unlink(missing_ok=True)
        raise DrillError("unable to write a new protected output file (no overwrite)") from None


def key(path: Path) -> Fernet:
    try:
        return Fernet(read_file(path, 64).strip())
    except (ValueError, TypeError):
        raise DrillError("invalid backup key") from None


def sql(database: str, statement: str, environment: dict) -> bytes:
    return command(["psql", "--no-psqlrc", "--no-password", "--tuples-only",
                    "--no-align", "--set=ON_ERROR_STOP=1", f"--dbname={database}",
                    f"--command={statement}"], environment, limit=4096).rstrip(b"\n")


def dump(source: Path | str, port: int, user: str, database: str, cipher: Fernet, out: Path,
         passfile: Path | None = None):
    if not DB.fullmatch(database) or not ROLE.fullmatch(user) or not (1 <= port <= 65535):
        raise DrillError("source must use the synthetic database name, simple role, and valid port")
    if source == "127.0.0.1":
        if passfile is None:
            raise DrillError("loopback source requires an owner-only pgpass file")
        read_file(passfile, 4096)
    elif (not isinstance(source, Path) or not source.is_absolute() or "," in str(source)
            or not (source / f".s.PGSQL.{port}").is_socket()):
        raise DrillError("source must be a local PostgreSQL Unix socket directory")
    elif passfile is not None:
        read_file(passfile, 4096)
    settings = env(source, port, user, passfile)
    if sql(database, "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                    "WHERE datname=current_database()", settings) != MARKER.encode():
        raise DrillError("source is missing the explicit synthetic-only database marker")
    archive = command(["pg_dump", "--no-password", "--format=custom", "--no-owner",
                       "--no-acl", f"--dbname={database}"], settings, limit=MAX_DUMP)
    if not archive.startswith(b"PGDMP"):
        raise DrillError("unexpected backup archive format")
    write_new(out, cipher.encrypt(MAGIC + archive))


def decode(path: Path, cipher: Fernet) -> bytes:
    try:
        authenticated = cipher.decrypt(read_file(path, MAX_ARTIFACT))
    except InvalidToken:
        raise DrillError("archive authentication failed") from None
    if not authenticated.startswith(MAGIC + b"PGDMP") or len(authenticated) > len(MAGIC) + MAX_DUMP:
        raise DrillError("unsupported archive version/format or size")
    return authenticated[len(MAGIC):]


def require_ram_disk():
    try:
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        types = [mount.split(" - ", 1)[1].split()[0] for mount in mounts
                 if mount.split(" - ", 1)[0].split()[4] == "/dev/shm"]
    except (IndexError, OSError):
        types = []
    if not types or set(types) != {"tmpfs"}:
        raise DrillError("restore requires /dev/shm mounted as tmpfs")


def init_cluster(scratch: Path, loopback: bool):
    """Create fresh private cluster credentials before allowing any client connection."""
    cluster = scratch / "db"
    if not loopback:
        admin = env(scratch)
        command(["initdb", "-D", str(cluster), "-A", "trust", "-U", "wl_owner",
                 "--no-instructions", "--no-sync"], admin)
        return admin, env(scratch, user="wl_restore"), f"-h '' -k {scratch} -c unix_socket_permissions=0700"

    with net_socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    owner_secret = secrets.token_hex(32)
    restore_secret = secrets.token_hex(32)
    pwfile, pgpass = scratch / "bootstrap-password", scratch / "pgpass"
    write_new(pwfile, (owner_secret + "\n").encode())
    write_new(pgpass, (f"127.0.0.1:{port}:*:wl_owner:{owner_secret}\n"
                      f"127.0.0.1:{port}:*:wl_restore:{restore_secret}\n").encode())
    admin = env("127.0.0.1", port, passfile=pgpass)
    command(["initdb", "-D", str(cluster), "-A", "scram-sha-256", "-U", "wl_owner",
             "--no-instructions", "--no-sync", f"--pwfile={pwfile}"], admin)
    pwfile.unlink()
    # Feed the generated password through psql stdin, not process arguments or logs.
    # Role creation occurs after pg_ctl starts.
    create_role = f"CREATE ROLE wl_restore LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '{restore_secret}';"
    return admin, env("127.0.0.1", port, "wl_restore", pgpass), f"-h 127.0.0.1 -p {port} -k ''", create_role


def restore(archive: bytes, loopback: bool = False):
    require_ram_disk()
    with tempfile.TemporaryDirectory(prefix="wl-restore-", dir="/dev/shm") as temp:
        scratch = Path(temp)
        cluster = scratch / "db"
        database = "wealthlens_synthetic_restore"
        admin, limited, options, *role = init_cluster(scratch, loopback)
        try:
            command(["pg_ctl", "-D", str(cluster), "-l", "/dev/null", "-w",
                     "-o", options + " -c logging_collector=off", "start"], admin)
            if role:
                command(["psql", "--no-psqlrc", "--no-password", "--set=ON_ERROR_STOP=1",
                         "--dbname=postgres"], admin, payload=role[0].encode())
            else:
                sql("postgres", "CREATE ROLE wl_restore LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE", admin)
            sql("postgres", f"CREATE DATABASE {database} OWNER wl_restore TEMPLATE template0", admin)
            command(["pg_restore", "--no-password", "--no-owner", "--no-acl",
                     "--exit-on-error", "--single-transaction", f"--dbname={database}"],
                    limited, payload=archive)
            catalogs = sql(database, "SELECT count(*) FROM pg_tables WHERE schemaname='wealthlens' "
                           "AND tablename IN ('accounts','workspaces','schema_versions')", limited)
            if catalogs != b"3":
                raise DrillError("restore verification found missing WealthLens tables")
            checks = sql(database, "SELECT EXISTS (SELECT FROM wealthlens.schema_versions WHERE version='0001_hosted') "
                         "AND NOT EXISTS (SELECT FROM wealthlens.workspaces w LEFT JOIN wealthlens.accounts a "
                         "ON w.owner_id=a.id WHERE a.id IS NULL)", limited)
            if checks != b"t":
                raise DrillError("restore verification found missing schema metadata or orphaned workspaces")
        finally:
            if (cluster / "postmaster.pid").exists():
                command(["pg_ctl", "-D", str(cluster), "-w", "-m", "immediate", "stop"], admin)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("keygen").add_argument("key", type=Path)
    for action in ("backup", "verify", "restore-drill"):
        item = sub.add_parser(action)
        item.add_argument("--key", type=Path, required=True)
        item.add_argument("--archive", type=Path, required=True)
        if action == "backup":
            source = item.add_mutually_exclusive_group(required=True)
            source.add_argument("--socket-dir", type=Path)
            source.add_argument("--loopback", action="store_true", help="127.0.0.1 only")
            item.add_argument("--pgpass-file", type=Path)
            item.add_argument("--port", type=int, default=5432)
            item.add_argument("--user", required=True)
            item.add_argument("--database", required=True)
            item.add_argument("--synthetic-only", action="store_true", required=True)
        elif action == "restore-drill":
            item.add_argument("--loopback", action="store_true", help="fresh SCRAM-only 127.0.0.1 listener")
    args = parser.parse_args(argv)
    try:
        if args.action == "keygen":
            write_new(args.key, Fernet.generate_key() + b"\n")
        elif args.action == "backup":
            dump("127.0.0.1" if args.loopback else args.socket_dir, args.port, args.user,
                 args.database, key(args.key), args.archive, args.pgpass_file)
        else:
            archive = decode(args.archive, key(args.key))
            if args.action == "verify":
                command(["pg_restore", "--list"], env(), payload=archive)
            else:
                restore(archive, args.loopback)
    except DrillError as exc:
        parser.exit(1, f"Error: {exc}\n")
    print(f"{args.action}: OK")


if __name__ == "__main__":
    main()
