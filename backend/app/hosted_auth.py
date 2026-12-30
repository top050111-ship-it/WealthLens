"""Invitation-only authentication for the separate hosted API."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from math import ceil
import unicodedata
from typing import Annotated, Literal
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, SecretStr, StringConstraints

from .admin_mfa import AdminTotpInput, consume_admin_totp, mfa_required
from .hosted_db import HostedConfig, hosted_config
from .password_policy import BoundedPasswords, COMMON_PASSWORDS, normalize_password

router = APIRouter(prefix="/api/v1/auth")
passwords = BoundedPasswords()
dummy_password_hash = passwords.hash(secrets.token_urlsafe(32))
session_duration = timedelta(hours=8)
OWNER_HEADER = "x-wealthlens-owner"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PasswordInput(Input):
    password: SecretStr


class Login(PasswordInput):
    email: EmailStr


class Redeem(PasswordInput):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


def config() -> HostedConfig:
    value = hosted_config()
    if value is None:
        raise HTTPException(503, "계정 서버가 설정되지 않았습니다.")
    return value


Config = Annotated[HostedConfig, Depends(config)]


def digest(value: str):
    return hashlib.sha256(value.encode()).digest()


def normalized_email(email: str) -> str:
    try:
        return validate_email(email, check_deliverability=False, allow_smtputf8=False).normalized.casefold()
    except EmailNotValidError:
        raise ValueError("유효한 이메일을 입력하세요.") from None


def lock_emails(db, *emails: str):
    # All invitations, recovery codes and email changes obtain the address
    # locks before changing code/account state. Sorted order handles two addresses.
    for email in sorted(set(emails)):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (email,))


def _store_code(db, email: str, purpose: Literal["invite", "reset"]):
    code = secrets.token_urlsafe(32)
    lock_emails(db, email)
    exists = db.execute("SELECT id FROM wealthlens.accounts WHERE email = %s", (email,)).fetchone()
    if bool(exists) != (purpose == "reset"):
        raise ValueError("계정 상태와 요청한 코드 종류가 일치하지 않습니다.")
    db.execute("DELETE FROM wealthlens.access_codes WHERE email = %s AND purpose = %s", (email, purpose))
    row = db.execute(
        """INSERT INTO wealthlens.access_codes (digest, email, purpose, expires_at)
           VALUES (%s, %s, %s, clock_timestamp() + %s) RETURNING expires_at""",
        (digest(code), email, purpose, timedelta(hours=24) if purpose == "invite" else timedelta(minutes=30)),
    ).fetchone()
    return code, row["expires_at"]


def issue_code(cfg: HostedConfig, address: str, purpose: Literal["invite", "reset"]):
    with cfg.connect() as db:
        code, _ = _store_code(db, normalized_email(address), purpose)
    return code


def checked_password(value: SecretStr):
    password = normalize_password(value.get_secret_value())
    if len(password.strip()) < 12 or len(password) > 128:
        raise HTTPException(422, "암호는 공백으로만 구성할 수 없으며 12~128자여야 합니다.")
    if password.strip().casefold() in COMMON_PASSWORDS:
        raise HTTPException(422, "흔한 암호는 사용할 수 없습니다. 고유한 긴 암호를 사용하세요.")
    return password


def limit(cfg: HostedConfig, request: Request, action: str, identity: str | None = None):
    network = request.client.host if request.client else "unknown"
    keys = [(digest(f"network:{action}:{network}"), 40)]
    if identity is not None:
        keys.append((digest(f"pair:{action}:{network}:{identity}"), 10))
    with cfg.connect() as db:
        db.execute("DELETE FROM wealthlens.auth_limits WHERE started_at < now() - interval '15 minutes'")
        allowed = True
        retry_after = 1
        charged = []
        for key, maximum in keys:
            row = db.execute(
                """INSERT INTO wealthlens.auth_limits (key, attempts) VALUES (%s, 1)
                   ON CONFLICT (key) DO UPDATE SET
                     started_at = CASE WHEN auth_limits.started_at < now() - interval '15 minutes'
                                       THEN now() ELSE auth_limits.started_at END,
                     attempts = CASE WHEN auth_limits.started_at < now() - interval '15 minutes'
                                     THEN 1 ELSE LEAST(auth_limits.attempts + 1, 1000) END
                   RETURNING attempts, started_at""",
                (key,),
            ).fetchone()
            charged.append((key, row["started_at"]))
            if row["attempts"] > maximum:
                allowed = False
                retry_after = max(1, ceil((row["started_at"] + timedelta(minutes=15) - datetime.now(timezone.utc)).total_seconds()))
                break
    if not allowed:
        raise HTTPException(429, "잠시 뒤 다시 시도하세요.", headers={"Retry-After": str(retry_after)})
    return charged


def refund_attempt(db, charge):
    key, started_at = charge
    row = db.execute("SELECT attempts FROM wealthlens.auth_limits WHERE key = %s AND started_at = %s FOR UPDATE",
                     (key, started_at)).fetchone()
    if row:
        if row["attempts"] == 1:
            db.execute("DELETE FROM wealthlens.auth_limits WHERE key = %s", (key,))
        else:
            db.execute("UPDATE wealthlens.auth_limits SET attempts = attempts - 1 WHERE key = %s", (key,))


def session_key(request: Request, cfg: HostedConfig) -> bytes | None:
    token = request.cookies.get(cfg.session_cookie)
    return digest(token) if token and len(token) == 43 else None


def current_owner(request: Request, cfg: Config) -> UUID:
    key = session_key(request, cfg)
    if key is not None:
        with cfg.connect() as db:
            row = db.execute(
                "SELECT owner_id FROM wealthlens.sessions WHERE digest = %s AND expires_at > now()", (key,)
            ).fetchone()
        if row:
            owner = row["owner_id"]
            expected = request.headers.getlist(OWNER_HEADER)
            # A fresh tab can discover its session, but any request from an
            # already-bound tab (including session checks) must match exactly.
            bootstrap = request.method == "GET" and request.scope["path"] == "/api/v1/auth/session" and not expected
            if bootstrap or expected == [str(owner)]:
                return owner
    raise HTTPException(401, "로그인이 필요합니다.")


Owner = Annotated[UUID, Depends(current_owner)]


def open_session(db, owner: UUID, request: Request, response: Response, cfg: HostedConfig):
    from .security_audit import record
    record(db, owner, "login")
    old = session_key(request, cfg)
    if old is not None:
        db.execute("DELETE FROM wealthlens.sessions WHERE digest = %s AND owner_id = %s", (old, owner))
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO wealthlens.sessions (digest, owner_id, expires_at) VALUES (%s, %s, now() + %s)",
        (digest(token), owner, session_duration),
    )
    response.set_cookie(
        cfg.session_cookie, token, max_age=int(session_duration.total_seconds()), path="/",
        httponly=True, secure=cfg.secure_cookie, samesite="lax",
    )


def redeem_locked(db, public_code: str, purpose: Literal["invite", "reset"]):
    fingerprint = digest(public_code)
    code = db.execute(
        """SELECT email FROM wealthlens.access_codes WHERE digest = %s AND purpose = %s
           AND expires_at > clock_timestamp()""",
        (fingerprint, purpose),
    ).fetchone()
    if not code:
        return None
    lock_emails(db, code["email"])
    return db.execute(
        """DELETE FROM wealthlens.access_codes WHERE digest = %s AND purpose = %s
           AND expires_at > clock_timestamp() RETURNING email""",
        (fingerprint, purpose),
    ).fetchone()


@router.post("/activate", status_code=201)
def activate(data: Redeem, request: Request, response: Response, cfg: Config):
    limit(cfg, request, "activate")
    password = checked_password(data.password)
    with cfg.connect() as db:
        code = redeem_locked(db, data.code, "invite")
        if not code:
            raise HTTPException(400, "사용할 수 없는 초대 코드입니다.")
        account = db.execute(
            """INSERT INTO wealthlens.accounts (email, password_hash) VALUES (%s, %s)
               ON CONFLICT (email) DO NOTHING RETURNING id""",
            (code["email"], passwords.hash(password)),
        ).fetchone()
        if not account:
            raise HTTPException(400, "사용할 수 없는 초대 코드입니다.")
        open_session(db, account["id"], request, response, cfg)
    return {"email": code["email"], "owner_id": account["id"]}


@router.post("/login")
def login(data: Login, request: Request, response: Response, cfg: Config):
    try:
        email = normalized_email(data.email)
    except ValueError:
        raise HTTPException(422, "유효한 이메일을 입력하세요.") from None
    charged = limit(cfg, request, "login", email)
    raw_password = data.password.get_secret_value()
    password = normalize_password(raw_password)
    if len(password) > 128:
        raise HTTPException(401, "로그인 정보를 확인하세요.")
    with cfg.connect() as db:
        account = db.execute(
            "SELECT id, password_hash FROM wealthlens.accounts WHERE email = %s", (email,)
        ).fetchone()
        hashed = account["password_hash"] if account else dummy_password_hash
        valid, updated = passwords.verify_and_update(password, hashed)
        # Legacy hashes were made before normalization. Exact input/NFD are accepted
        # only for migration, then rehashed in NFC under the account row lock.
        if not valid and account:
            legacy = list(dict.fromkeys([raw_password, unicodedata.normalize("NFD", password)]))
            for candidate in legacy:
                if candidate != password and passwords.verify(candidate, hashed):
                    valid, updated = True, passwords.hash(password)
                    break
        if not valid or not account:
            raise HTTPException(401, "로그인 정보를 확인하세요.")
        # A concurrent password reset or email update must win over stale login data.
        latest = db.execute("SELECT email, password_hash FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (account["id"],)).fetchone()
        if not latest or latest["password_hash"] != account["password_hash"] or latest["email"] != email:
            raise HTTPException(401, "로그인 정보를 확인하세요.")
        if updated:
            db.execute("UPDATE wealthlens.accounts SET password_hash = %s WHERE id = %s", (updated, account["id"]))
        open_session(db, account["id"], request, response, cfg)
        network = request.client.host if request.client else "unknown"
        # Keep the same network -> pair lock order as limit() under concurrent login.
        refund_attempt(db, charged[0])
        db.execute("DELETE FROM wealthlens.auth_limits WHERE key = %s", (digest(f"pair:login:{network}:{email}"),))
    return {"email": email, "owner_id": account["id"]}


def invalidate_pending_credentials(db, owner: UUID, email: str):
    # Caller holds the address lock; no parallel operator issuance can replace
    # a pre-existing proof until this rotation/delete transaction commits.
    db.execute("DELETE FROM wealthlens.access_codes WHERE email = %s", (email,))
    db.execute("DELETE FROM wealthlens.email_change_codes WHERE owner_id = %s", (owner,))


@router.post("/reset")
def reset(data: Redeem, request: Request, response: Response, cfg: Config):
    limit(cfg, request, "reset")
    password = checked_password(data.password)
    with cfg.connect() as db:
        code = redeem_locked(db, data.code, "reset")
        if not code:
            raise HTTPException(400, "사용할 수 없는 복구 코드입니다.")
        account = db.execute(
            "UPDATE wealthlens.accounts SET password_hash = %s WHERE email = %s RETURNING id",
            (passwords.hash(password), code["email"]),
        ).fetchone()
        if not account:
            raise HTTPException(400, "사용할 수 없는 복구 코드입니다.")
        invalidate_pending_credentials(db, account["id"], code["email"])
        db.execute("DELETE FROM wealthlens.sessions WHERE owner_id = %s", (account["id"],))
        open_session(db, account["id"], request, response, cfg)
    return {"email": code["email"], "owner_id": account["id"]}


@router.get("/session")
def session(request: Request, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute("""SELECT a.id AS owner_id, a.email, s.expires_at FROM wealthlens.accounts a
                            JOIN wealthlens.sessions s ON s.owner_id = a.id
                            WHERE a.id = %s AND s.digest = %s AND s.expires_at > now()""",
                         (owner, session_key(request, cfg))).fetchone()
    if not row:
        raise HTTPException(401, "로그인이 필요합니다.")
    is_admin = cfg.can_issue_invites(owner)
    return {**row, "can_issue_invites": is_admin, "admin_totp_required": is_admin and mfa_required()}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, owner: Owner, cfg: Config):
    key = session_key(request, cfg)
    if key is not None:
        with cfg.connect() as db:
            db.execute("DELETE FROM wealthlens.sessions WHERE digest = %s AND owner_id = %s", (key, owner))
    response.delete_cookie(cfg.session_cookie, path="/", httponly=True, secure=cfg.secure_cookie, samesite="lax")


def verify_account_password(cfg: HostedConfig, owner: UUID, password: SecretStr):
    with cfg.connect() as db:
        account = db.execute("SELECT password_hash FROM wealthlens.accounts WHERE id = %s", (owner,)).fetchone()
    normalized = normalize_password(password.get_secret_value())
    if len(normalized) > 128 or not account or not passwords.verify(normalized, account["password_hash"]):
        raise HTTPException(403, "계정 암호를 확인하세요. 이전 암호 형식이면 다시 로그인한 후 재시도하세요.")


def owner_limit(cfg: HostedConfig, owner: UUID, action: str, maximum=30):
    key = digest(f"owner:{action}:{owner}")
    with cfg.connect() as db:
        db.execute("DELETE FROM wealthlens.auth_limits WHERE started_at < now() - interval '15 minutes'")
        row = db.execute(
            """INSERT INTO wealthlens.auth_limits(key, attempts) VALUES (%s, 1)
               ON CONFLICT(key) DO UPDATE SET attempts = auth_limits.attempts + 1
               RETURNING attempts, started_at""", (key,)
        ).fetchone()
    if row["attempts"] > maximum:
        remaining = max(1, ceil((row["started_at"] + timedelta(minutes=15) - datetime.now(timezone.utc)).total_seconds()))
        raise HTTPException(429, "요청이 많습니다. 잠시 뒤 다시 시도하세요.", headers={"Retry-After": str(remaining)})


class ChangePassword(Input):
    password: SecretStr
    new_password: SecretStr


@router.post("/password", status_code=204)
def change_password(data: ChangePassword, request: Request, response: Response, owner: Owner, cfg: Config):
    limit(cfg, request, "password", str(owner))
    new_password = checked_password(data.new_password)
    account = reauth_snapshot(cfg, owner, data.password)
    new_hash = passwords.hash(new_password)
    with cfg.connect() as db:
        lock_emails(db, account["email"])
        lock_reauthenticated_account(db, cfg, owner, request, account)
        db.execute("UPDATE wealthlens.accounts SET password_hash = %s WHERE id = %s", (new_hash, owner))
        invalidate_pending_credentials(db, owner, account["email"])
        db.execute("DELETE FROM wealthlens.sessions WHERE owner_id = %s", (owner,))
    response.delete_cookie(cfg.session_cookie, path="/", httponly=True, secure=cfg.secure_cookie, samesite="lax")


@router.get("/sessions")
def sessions(request: Request, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        return db.execute("""SELECT id, created_at, expires_at, digest = %s AS current
                             FROM wealthlens.sessions WHERE owner_id = %s AND expires_at > now()
                             ORDER BY created_at DESC""", (session_key(request, cfg), owner)).fetchall()


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: UUID, request: Request, response: Response, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "sessions")
    with cfg.connect() as db:
        row = db.execute("DELETE FROM wealthlens.sessions WHERE owner_id = %s AND id = %s RETURNING digest",
                         (owner, session_id)).fetchone()
    if not row:
        raise HTTPException(404, "세션을 찾을 수 없습니다.")
    if row["digest"] == session_key(request, cfg):
        response.delete_cookie(cfg.session_cookie, path="/", httponly=True, secure=cfg.secure_cookie, samesite="lax")


def reauth_snapshot(cfg: HostedConfig, owner: UUID, password: SecretStr):
    # Do the expensive Argon2 verification outside transaction locks. The exact
    # hash, email and session are checked again under locks before writing.
    normalized = normalize_password(password.get_secret_value())
    with cfg.connect() as db:
        account = db.execute("SELECT email, password_hash FROM wealthlens.accounts WHERE id = %s", (owner,)).fetchone()
    if len(normalized) > 128 or not account or not passwords.verify(normalized, account["password_hash"]):
        raise HTTPException(403, "계정 암호를 확인하세요. 이전 암호 형식이면 다시 로그인한 후 재시도하세요.")
    return account


def lock_reauthenticated_account(db, cfg: HostedConfig, owner: UUID, request: Request, account):
    latest = db.execute("SELECT email, password_hash FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (owner,)).fetchone()
    session_row = db.execute(
        """SELECT 1 FROM wealthlens.sessions WHERE digest = %s AND owner_id = %s
           AND expires_at > clock_timestamp() FOR UPDATE""",
        (session_key(request, cfg), owner),
    ).fetchone()
    if latest != account or not session_row:
        raise HTTPException(401, "로그인이 필요합니다.")


class InviteRequest(PasswordInput, AdminTotpInput):
    email: EmailStr


@router.post("/admin/invitations", status_code=201)
def issue_admin_invitation(data: InviteRequest, request: Request, owner: Owner, cfg: Config):
    if not cfg.can_issue_invites(owner):
        raise HTTPException(403, "관리자만 초대 코드를 발급할 수 있습니다.")
    try:
        email = normalized_email(data.email)
    except ValueError:
        raise HTTPException(422, "유효한 이메일을 입력하세요.") from None
    account = reauth_snapshot(cfg, owner, data.password)
    with cfg.connect() as db:
        lock_emails(db, email)
        lock_reauthenticated_account(db, cfg, owner, request, account)
        consume_admin_totp(db, owner, data.totp)
        try:
            code, expires_at = _store_code(db, email, "invite")
        except ValueError:
            raise HTTPException(409, "이미 등록된 이메일입니다.") from None
    return {"code": code, "expires_at": expires_at}
