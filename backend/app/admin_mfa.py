"""Opt-in authenticator step-up for administrator code issuance."""

import base64
import binascii
import hashlib
import hmac
import os
import re
import time
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, SecretStr

MODE_ENV = "WEALTHLENS_HOSTED_ADMIN_MFA"
SEED_ENV = "WEALTHLENS_HOSTED_ADMIN_TOTP_SEED"
STEP_SECONDS = 30
unix_time = time.time
INVALID_CODE = "관리자 인증 앱에서 새 코드를 확인한 뒤 다시 시도하세요."
INVALID_SETUP = "관리자 추가 인증 설정을 확인해야 합니다."


class AdminTotpInput(BaseModel):
    totp: SecretStr | None = None


def mfa_required() -> bool:
    # An empty or partial configuration cannot silently disable the step-up.
    return MODE_ENV in os.environ or SEED_ENV in os.environ


def _configured_seed() -> bytes:
    text = os.getenv(SEED_ENV, "").upper()
    if os.getenv(MODE_ENV) != "totp" or not re.fullmatch(r"[A-Z2-7]{32,104}", text):
        raise HTTPException(503, INVALID_SETUP)
    try:
        seed = base64.b32decode(text + "=" * (-len(text) % 8))
    except (ValueError, binascii.Error):
        raise HTTPException(503, INVALID_SETUP) from None
    if not 20 <= len(seed) <= 64 or base64.b32encode(seed).decode().rstrip("=") != text:
        raise HTTPException(503, INVALID_SETUP)
    return seed


def hotp(seed: bytes, counter: int, digits: int = 6) -> str:
    """RFC 4226 dynamic truncation as used by RFC 6238 authenticator apps."""
    raw = hmac.digest(seed, counter.to_bytes(8, byteorder="big"), "sha1")
    start = raw[-1] & 15
    value = int.from_bytes(raw[start : start + 4], byteorder="big") & 0x7FFFFFFF
    return f"{value % (10**digits):0{digits}d}"


def consume_admin_totp(db, owner: UUID, value: SecretStr | None):
    """Runs inside the privileged operation's transaction; replay cannot commit twice."""
    if not mfa_required():
        return
    seed = _configured_seed()
    code = value.get_secret_value() if value else ""
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(403, INVALID_CODE)
    counter = int(unix_time()) // STEP_SECONDS
    matches = [
        candidate for candidate in (counter - 1, counter, counter + 1)
        if candidate >= 0 and hmac.compare_digest(code, hotp(seed, candidate))
    ]
    if not matches:
        raise HTTPException(403, INVALID_CODE)
    seed_id = hashlib.sha256(b"WealthLens administrator TOTP generation\x00" + seed).digest()
    accepted = db.execute(
        """INSERT INTO wealthlens.admin_totp_uses AS prior(owner_id,seed_id,last_counter)
           VALUES (%s,%s,%s)
           ON CONFLICT(owner_id,seed_id) DO UPDATE SET last_counter = excluded.last_counter
           WHERE prior.last_counter < excluded.last_counter RETURNING 1""",
        (owner, seed_id, max(matches)),
    ).fetchone()
    if not accepted:
        raise HTTPException(403, INVALID_CODE)
