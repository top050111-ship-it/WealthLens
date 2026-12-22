"""Manual email proof for an authenticated existing account; no mail service."""

import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import EmailStr

from .admin_mfa import AdminTotpInput, consume_admin_totp
from .hosted_auth import (
    Config, Owner, PasswordInput, Redeem, digest, lock_emails,
    lock_reauthenticated_account, normalized_email, reauth_snapshot,
)

router = APIRouter(prefix="/api/v1/auth")


class EmailChangeProofRequest(PasswordInput, AdminTotpInput):
    current_email: EmailStr
    new_email: EmailStr


def email(value: str) -> str:
    try:
        return normalized_email(value)
    except ValueError:
        raise HTTPException(422, "유효한 이메일을 입력하세요.") from None


@router.post("/admin/email-changes", status_code=201)
def issue_email_change(data: EmailChangeProofRequest, request: Request, owner: Owner, cfg: Config):
    if not cfg.can_issue_invites(owner):
        raise HTTPException(403, "관리자만 이메일 변경 코드를 발급할 수 있습니다.")
    current, new = email(data.current_email), email(data.new_email)
    if current == new:
        raise HTTPException(422, "새 이메일은 기존 이메일과 달라야 합니다.")
    admin = reauth_snapshot(cfg, owner, data.password)
    code = secrets.token_urlsafe(32)
    with cfg.connect() as db:
        lock_emails(db, current, new)
        lock_reauthenticated_account(db, cfg, owner, request, admin)
        consume_admin_totp(db, owner, data.totp)
        target = db.execute(
            "SELECT id FROM wealthlens.accounts WHERE email = %s FOR UPDATE", (current,)
        ).fetchone()
        if not target:
            raise HTTPException(404, "기존 계정을 찾을 수 없습니다.")
        if db.execute("SELECT 1 FROM wealthlens.accounts WHERE email = %s", (new,)).fetchone():
            raise HTTPException(409, "이미 등록된 이메일입니다.")
        row = db.execute(
            """INSERT INTO wealthlens.email_change_codes(owner_id, digest, current_email, new_email, expires_at)
               VALUES (%s, %s, %s, %s, clock_timestamp() + %s)
               ON CONFLICT(owner_id) DO UPDATE SET digest = excluded.digest,
                 current_email = excluded.current_email, new_email = excluded.new_email,
                 expires_at = excluded.expires_at RETURNING expires_at""",
            (target["id"], digest(code), current, new, timedelta(minutes=30)),
        ).fetchone()
    return {"code": code, "expires_at": row["expires_at"]}


@router.post("/email-change", status_code=204)
def redeem_email_change(data: Redeem, request: Request, response: Response, owner: Owner, cfg: Config):
    fingerprint = digest(data.code)
    account = reauth_snapshot(cfg, owner, data.password)
    with cfg.connect() as db:
        ticket = db.execute(
            """SELECT current_email, new_email FROM wealthlens.email_change_codes
               WHERE owner_id = %s AND digest = %s AND expires_at > clock_timestamp()""",
            (owner, fingerprint),
        ).fetchone()
        if not ticket or ticket["current_email"] != account["email"]:
            raise HTTPException(400, "사용할 수 없는 이메일 변경 코드입니다.")
        current, new = ticket["current_email"], ticket["new_email"]
        lock_emails(db, current, new)
        lock_reauthenticated_account(db, cfg, owner, request, account)
        if db.execute("SELECT 1 FROM wealthlens.accounts WHERE email = %s", (new,)).fetchone():
            raise HTTPException(409, "이미 등록된 이메일입니다.")
        consumed = db.execute(
            """DELETE FROM wealthlens.email_change_codes
               WHERE owner_id = %s AND digest = %s AND expires_at > clock_timestamp()
               RETURNING new_email""",
            (owner, fingerprint),
        ).fetchone()
        if not consumed or consumed["new_email"] != new:
            raise HTTPException(400, "사용할 수 없는 이메일 변경 코드입니다.")
        db.execute("UPDATE wealthlens.accounts SET email = %s, verified_at = clock_timestamp() WHERE id = %s", (new, owner))
        db.execute("DELETE FROM wealthlens.access_codes WHERE email IN (%s, %s)", (current, new))
        db.execute("DELETE FROM wealthlens.sessions WHERE owner_id = %s", (owner,))
    response.delete_cookie(cfg.session_cookie, path="/", httponly=True, secure=cfg.secure_cookie, samesite="lax")
