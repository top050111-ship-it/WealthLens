"""Application-layer encryption for current and archived workspace documents."""
import base64
import binascii
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from psycopg.types.json import Jsonb

MARKER = "_wealthlens_ledger_ciphertext"
TABLE = "workspaces"
HISTORY = "workspace_history"
KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class LedgerConfigError(ValueError):
    pass


class LedgerStorageError(Exception):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def duplicate_safe(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def decode(value):
    return base64.b64decode(value, validate=True)


@dataclass(frozen=True)
class LedgerCodec:
    active: str | None = None
    keys: dict[str, bytes] = field(default_factory=dict, repr=False, hash=False)

    @classmethod
    def from_env(cls):
        mode = os.environ.get("WEALTHLENS_LEDGER_ENCRYPTION", "off")
        active = os.environ.get("WEALTHLENS_LEDGER_ACTIVE_KEY_ID")
        raw = os.environ.get("WEALTHLENS_LEDGER_KEYS_JSON")
        if mode == "off" and active is None and raw is None:
            return cls()
        try:
            if mode != "required" or not active or not raw:
                raise ValueError
            values = json.loads(raw, object_pairs_hook=duplicate_safe)
            if not isinstance(values, dict) or not 1 <= len(values) <= 8:
                raise ValueError
            keys = {key: decode(value) for key, value in values.items() if KEY_ID.fullmatch(key)}
            if len(keys) != len(values) or active not in keys or any(len(key) != 32 for key in keys.values()):
                raise ValueError
            if len(set(keys.values())) != len(keys):
                raise ValueError
        except (TypeError, ValueError, binascii.Error):
            raise LedgerConfigError("Invalid WealthLens ledger encryption configuration.") from None
        return cls(active, keys)

    def seal(self, document, owner, revision, table):
        if self.active is None:
            return document
        nonce = os.urandom(12)
        ciphertext = AESGCM(self.keys[self.active]).encrypt(nonce, canonical(document), self._aad(owner, revision, table, self.active))
        return {MARKER: 1, "key_id": self.active,
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ciphertext).decode("ascii")}

    def open(self, stored, owner, revision, table, *, allow_legacy=False):
        if not isinstance(stored, dict) or MARKER not in stored:
            if self.active is None or allow_legacy:
                return stored
            raise LedgerStorageError("Legacy plaintext ledger is not enabled.")
        try:
            if self.active is None or set(stored) != {MARKER, "key_id", "nonce", "ciphertext"}:
                raise ValueError
            if type(stored[MARKER]) is not int or stored[MARKER] != 1:
                raise ValueError
            key_id = stored["key_id"]
            nonce = decode(stored["nonce"])
            if len(nonce) != 12:
                raise ValueError
            data = AESGCM(self.keys[key_id]).decrypt(nonce, decode(stored["ciphertext"]), self._aad(owner, revision, table, key_id))
            return json.loads(data)
        except (ValueError, InvalidTag, KeyError, TypeError, binascii.Error):
            raise LedgerStorageError("Ledger ciphertext cannot be authenticated.") from None

    @staticmethod
    def _aad(owner, revision, table, key_id):
        return canonical(["wealthlens-ledger", 1, table, str(owner), str(revision), key_id])


def open_row(cfg, owner, row, table=TABLE):
    if row is None:
        return None
    try:
        stored = row["document"]
        if table == HISTORY and cfg.ledger_codec.active is not None and digest(stored) != row["document_hash"]:
            raise LedgerStorageError("Ledger archive digest mismatch.")
        return {**row, "document": cfg.ledger_codec.open(stored, owner, row["revision"], table)}
    except LedgerStorageError:
        raise HTTPException(503, "저장된 장부를 열 수 없습니다. 관리자에게 문의하세요.") from None


def write_workspace(db, cfg, owner, document, previous=None, *, restore=False):
    """Create or conditionally replace a workspace; always bind encryption to the new revision."""
    revision = uuid4()
    stored = Jsonb(cfg.ledger_codec.seal(document, owner, revision, TABLE))
    if previous is None:
        row = db.execute(
            """INSERT INTO wealthlens.workspaces (owner_id, revision, document) VALUES (%s, %s, %s)
               ON CONFLICT (owner_id) DO NOTHING RETURNING revision""", (owner, revision, stored),
        ).fetchone()
    else:
        clock = "clock_timestamp()" if restore else "now()"
        row = db.execute(
            f"""UPDATE wealthlens.workspaces SET document=%s, revision=%s, updated_at={clock}
               WHERE owner_id=%s AND revision=%s RETURNING revision""", (stored, revision, owner, previous),
        ).fetchone()
    return {**row, "document": document} if row else None


def reencrypt_existing(cfg, *, allow_legacy=False):
    """Offline maintenance. Requires a separately provisioned all-row maintenance role."""
    codec = cfg.ledger_codec
    if codec.active is None:
        raise LedgerStorageError("Required encryption with an active ledger key must be configured.")
    counts = {}
    with cfg.connect(maintenance=True) as db:
        # Fail instead of applying a partial/no-op rewrite through account isolation policies.
        db.execute("SET LOCAL row_security=off")
        db.execute("LOCK TABLE wealthlens.workspaces, wealthlens.workspace_history IN ACCESS EXCLUSIVE MODE")
        for table in (TABLE, HISTORY):
            extra = ", document_hash" if table == HISTORY else ""
            rows = db.execute(f"SELECT owner_id, revision, document{extra} FROM wealthlens.{table}").fetchall()
            count = 0
            for row in rows:
                owner, rev, old = row["owner_id"], row["revision"], row["document"]
                plain = codec.open(old, owner, rev, table, allow_legacy=allow_legacy)
                if table == HISTORY and digest(old) != row["document_hash"]:
                    raise LedgerStorageError("Ledger archive digest mismatch.")
                if isinstance(old, dict) and old.get("key_id") == codec.active and MARKER in old:
                    continue
                new = codec.seal(plain, owner, rev, table)
                if table == HISTORY:
                    db.execute(
                        "UPDATE wealthlens.workspace_history SET document=%s, document_hash=%s WHERE owner_id=%s AND revision=%s",
                        (Jsonb(new), digest(new), owner, rev),
                    )
                else:
                    db.execute(
                        "UPDATE wealthlens.workspaces SET document=%s WHERE owner_id=%s AND revision=%s",
                        (Jsonb(new), owner, rev),
                    )
                count += 1
            # Prevent accidental plaintext writes by older, downgraded, or misconfigured app processes.
            # The shape guard is not a substitute for AEAD authentication at read time.
            installed = db.execute(
                """SELECT 1 FROM pg_constraint WHERE conname='ledger_ciphertext_only'
                   AND conrelid=%s::regclass AND convalidated""", (f"wealthlens.{table}",),
            ).fetchone()
            if installed is None:
                db.execute(f"""ALTER TABLE wealthlens.{table}
                    ADD CONSTRAINT ledger_ciphertext_only CHECK ((
                        document @> '{{"{MARKER}": 1}}'::jsonb
                        AND jsonb_typeof(document->'key_id')='string'
                        AND jsonb_typeof(document->'nonce')='string'
                        AND jsonb_typeof(document->'ciphertext')='string'
                        AND (document - ARRAY['{MARKER}', 'key_id', 'nonce', 'ciphertext']) = '{{}}'::jsonb
                    ) IS TRUE)""")
            counts[table] = count
    return counts
