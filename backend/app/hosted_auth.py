"""Invitation-only authentication for the separate hosted API."""

import hashlib
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, EmailStr, SecretStr, StringConstraints

from .hosted_db import HostedConfig, hosted_config

router = APIRouter(prefix="/api/v1/auth")
passwords = PasswordHash.recommended()
dummy_password_hash = passwords.hash(secrets.token_urlsafe(32))
session_duration = timedelta(hours=8)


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


def issue_code(cfg: HostedConfig, address: str, purpose: Literal["invite", "reset"]):
    email = normalized_email(address)
    code = secrets.token_urlsafe(32)
    with cfg.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (email,))
        exists = db.execute("SELECT id FROM wealthlens.accounts WHERE email = %s", (email,)).fetchone()
        if bool(exists) != (purpose == "reset"):
            raise ValueError("계정 상태와 요청한 코드 종류가 일치하지 않습니다.")
        db.execute("DELETE FROM wealthlens.access_codes WHERE email = %s AND purpose = %s", (email, purpose))
        db.execute(
            "INSERT INTO wealthlens.access_codes (digest, email, purpose, expires_at) VALUES (%s, %s, %s, now() + %s)",
            (digest(code), email, purpose, timedelta(hours=24) if purpose == "invite" else timedelta(minutes=30)),
        )
    return code


def checked_password(value: SecretStr):
    password = value.get_secret_value()
    if len(password.strip()) < 12 or len(password) > 128:
        raise HTTPException(422, "암호는 공백으로만 구성할 수 없으며 12~128자여야 합니다.")
    return password


def limit(cfg: HostedConfig, request: Request, action: str, identity: str | None = None):
    network = request.client.host if request.client else "unknown"
    keys = [(digest(f"network:{action}:{network}"), 40)]
    if identity is not None:
        keys.append((digest(f"identity:{action}:{identity}"), 10))
    with cfg.connect() as db:
        allowed = True
        for key, maximum in keys:
            row = db.execute(
                """INSERT INTO wealthlens.auth_limits (key, attempts) VALUES (%s, 1)
                   ON CONFLICT (key) DO UPDATE SET
                     started_at = CASE WHEN auth_limits.started_at < now() - interval '15 minutes'
                                       THEN now() ELSE auth_limits.started_at END,
                     attempts = CASE WHEN auth_limits.started_at < now() - interval '15 minutes'
                                     THEN 1 ELSE LEAST(auth_limits.attempts + 1, 1000) END
                   RETURNING attempts""",
                (key,),
            ).fetchone()
            if row["attempts"] > maximum:
                allowed = False
                break
    if not allowed:
        raise HTTPException(429, "잠시 뒤 다시 시도하세요.", headers={"Retry-After": "900"})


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
            return row["owner_id"]
    raise HTTPException(401, "로그인이 필요합니다.")


Owner = Annotated[UUID, Depends(current_owner)]


def open_session(db, owner: UUID, request: Request, response: Response, cfg: HostedConfig):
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


@router.post("/activate", status_code=201)
def activate(data: Redeem, request: Request, response: Response, cfg: Config):
    limit(cfg, request, "activate")
    password = checked_password(data.password)
    with cfg.connect() as db:
        code = db.execute(
            """DELETE FROM wealthlens.access_codes WHERE digest = %s AND purpose = 'invite'
               AND expires_at > now() RETURNING email""",
            (digest(data.code),),
        ).fetchone()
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
    return {"email": code["email"]}


@router.post("/login")
def login(data: Login, request: Request, response: Response, cfg: Config):
    try:
        email = normalized_email(data.email)
    except ValueError:
        raise HTTPException(422, "유효한 이메일을 입력하세요.") from None
    limit(cfg, request, "login", email)
    password = data.password.get_secret_value()
    if len(password) > 128:
        raise HTTPException(401, "로그인 정보를 확인하세요.")
    with cfg.connect() as db:
        account = db.execute(
            "SELECT id, password_hash FROM wealthlens.accounts WHERE email = %s", (email,)
        ).fetchone()
        valid, updated = passwords.verify_and_update(password, account["password_hash"] if account else dummy_password_hash)
        if not valid or not account:
            raise HTTPException(401, "로그인 정보를 확인하세요.")
        # A concurrent password reset must win over a sign-in using the older password.
        latest = db.execute("SELECT password_hash FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (account["id"],)).fetchone()
        if not latest or latest["password_hash"] != account["password_hash"]:
            raise HTTPException(401, "로그인 정보를 확인하세요.")
        if updated:
            db.execute("UPDATE wealthlens.accounts SET password_hash = %s WHERE id = %s", (updated, account["id"]))
        open_session(db, account["id"], request, response, cfg)
    return {"email": email}


@router.post("/reset")
def reset(data: Redeem, request: Request, response: Response, cfg: Config):
    limit(cfg, request, "reset")
    password = checked_password(data.password)
    with cfg.connect() as db:
        code = db.execute(
            """DELETE FROM wealthlens.access_codes WHERE digest = %s AND purpose = 'reset'
               AND expires_at > now() RETURNING email""",
            (digest(data.code),),
        ).fetchone()
        if not code:
            raise HTTPException(400, "사용할 수 없는 복구 코드입니다.")
        account = db.execute(
            "UPDATE wealthlens.accounts SET password_hash = %s WHERE email = %s RETURNING id",
            (passwords.hash(password), code["email"]),
        ).fetchone()
        if not account:
            raise HTTPException(400, "사용할 수 없는 복구 코드입니다.")
        db.execute("DELETE FROM wealthlens.sessions WHERE owner_id = %s", (account["id"],))
        open_session(db, account["id"], request, response, cfg)
    return {"email": code["email"]}


@router.get("/session")
def session(request: Request, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute("""SELECT a.id AS owner_id, a.email, s.expires_at FROM wealthlens.accounts a
                            JOIN wealthlens.sessions s ON s.owner_id = a.id
                            WHERE a.id = %s AND s.digest = %s AND s.expires_at > now()""",
                         (owner, session_key(request, cfg))).fetchone()
    if not row:
        raise HTTPException(401, "로그인이 필요합니다.")
    return row


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, cfg: Config):
    key = session_key(request, cfg)
    if key is not None:
        with cfg.connect() as db:
            db.execute("DELETE FROM wealthlens.sessions WHERE digest = %s", (key,))
    response.delete_cookie(cfg.session_cookie, path="/", httponly=True, secure=cfg.secure_cookie, samesite="lax")
