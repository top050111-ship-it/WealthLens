"""Invitation-only recipient ACLs and one-time fragment tokens for read-only projections."""

import secrets
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Literal, Annotated
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import Field, SecretStr, model_validator
from psycopg.types.json import Jsonb
from .ledger_storage import REVIEW, open_plan_row, open_row
from .hosted_auth import Input, Owner, Config, normalized_email, verify_account_password
from .workspace import RawWorkspace
from .transactions import canonical
from .share_projection import project
from .security_audit import record, listing

router = APIRouter(prefix="/api/v1/shares")
MAX_ACTIVE = 50
MAX_ENTRIES = 200
PRIVATE_RECIPIENT = "이메일 비공개 수신 계정"
Scope = Literal["dashboard", "buckets", "review"]
NOTICE = "읽기 전용 일반 정보이며 개인 재무 자문이 아닙니다. 수익을 보장하지 않습니다."


class ShareInput(Input):
    mode: Literal["snapshot", "live"]
    scopes: list[Scope] = Field(min_length=1, max_length=3)
    hide_amounts: Annotated[bool, Field(strict=True)]
    recipient_emails: list[Annotated[str, Field(max_length=320)]] = Field(
        min_length=1, max_length=20
    )
    expires_at: datetime
    expected_digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")] | None = None

    @model_validator(mode="after")
    def choices(self):
        if len(set(self.scopes)) != len(self.scopes):
            raise ValueError("공유 범위는 중복 없이 고르세요.")
        now = datetime.now(timezone.utc)
        if (
            self.expires_at.tzinfo is None
            or not now < self.expires_at <= now + timedelta(days=30)
        ):
            raise ValueError("만료는 시간대를 포함한 미래30일 이내여야 합니다.")
        self.recipient_emails = [normalized_email(e) for e in self.recipient_emails]
        if len(set(self.recipient_emails)) != len(self.recipient_emails):
            raise ValueError("받는 계정은 중복 없이 고르세요.")
        return self


def source_rows(db, cfg, owner, lock=False):
    rows = []
    for table in ("workspaces", "review_settings", "budget_books", "transaction_books"):
        rows.append(
            db.execute(
                f"SELECT * FROM wealthlens.{table} WHERE owner_id=%s"
                + (" FOR UPDATE" if lock else ""),
                (owner,),
            ).fetchone()
        )
    if rows[0] is None:
        raise HTTPException(404, "먼저 공유할 장부를 저장하세요.")
    rows[0] = open_row(cfg, owner, rows[0])
    rows[1] = open_plan_row(cfg, owner, rows[1], REVIEW)
    return rows


def recipients(db, data, owner, lock=False):
    rows = db.execute(
        "SELECT id,email,email_generation FROM wealthlens.accounts WHERE email=ANY(%s) AND verified_at IS NOT NULL",
        (data.recipient_emails,),
    ).fetchall()
    if len(rows) != len(data.recipient_emails) or any(r["id"] == owner for r in rows):
        raise HTTPException(422, "본인 이외의 활성화된 초대 계정을 확인하세요.")
    if lock:
        ids = [owner, *[r["id"] for r in rows]]
        locked = db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=ANY(%s) ORDER BY id FOR UPDATE",
            (ids,),
        ).fetchall()
        if len(locked) != len(ids):
            raise HTTPException(409, "계정 상태가 바뀌었습니다. 다시 확인하세요.")
        rows = db.execute(
            "SELECT id,email,email_generation FROM wealthlens.accounts WHERE email=ANY(%s) AND verified_at IS NOT NULL",
            (data.recipient_emails,),
        ).fetchall()
        if {r["id"] for r in rows} != set(ids[1:]):
            raise HTTPException(409, "받는 계정 상태가 바뀌었습니다.")
    return rows


def preview_value(db, cfg, data, owner, lock=False):
    people = recipients(db, data, owner, lock)
    rows = source_rows(db, cfg, owner, lock)
    payload = project(rows, data.scopes, data.hide_amounts)
    refs = [str(r["revision"]) if r and "revision" in r else None for r in rows]
    digest = hashlib.sha256(
        canonical(
            [
                data.mode,
                sorted(data.scopes),
                data.hide_amounts,
                sorted(str(r["id"]) for r in people),
                data.expires_at.isoformat(),
                refs,
                payload,
            ]
        ).encode()
    ).hexdigest()
    return people, payload, digest


@router.post("/preview")
def preview(data: ShareInput, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        people, payload, digest = preview_value(db, cfg, data, owner)
    return {
        "payload": payload,
        "digest": digest,
        "mode": data.mode,
        "hide_amounts": data.hide_amounts,
        "recipients": [r["email"] for r in people],
        "expires_at": data.expires_at,
        "notice": NOTICE,
    }


@router.post("", status_code=201)
def create(data: ShareInput, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        people, payload, digest = preview_value(db, cfg, data, owner, True)
        if data.expected_digest != digest:
            raise HTTPException(
                409, "공유 원본/설정이 바뀌었습니다. 정확한 공유 미리보기로 생성하세요."
            )
        active = db.execute(
            "SELECT count(*) n FROM wealthlens.shares WHERE owner_id=%s AND revoked_at IS NULL AND expires_at>now()",
            (owner,),
        ).fetchone()["n"]
        if active >= MAX_ACTIVE:
            raise HTTPException(
                409, "활성 공유는50개 이하여야 합니다. 기존 링크를 폐기하세요."
            )
        token = secrets.token_urlsafe(32)
        row = db.execute(
            "INSERT INTO wealthlens.shares(owner_id,token_hash,mode,scopes,hide_amounts,expires_at,frozen_payload) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id,created_at",
            (
                owner,
                hashlib.sha256(token.encode()).digest(),
                data.mode,
                data.scopes,
                data.hide_amounts,
                data.expires_at,
                Jsonb(payload) if data.mode == "snapshot" else None,
            ),
        ).fetchone()
        for person in people:
            db.execute(
                """INSERT INTO wealthlens.share_recipients
                   (share_id,recipient_id,granted_email_generation) VALUES(%s,%s,%s)""",
                (row["id"], person["id"], person["email_generation"]),
            )
        record(db, owner, "share_create", share_id=row["id"])
        removed = db.execute(
            "DELETE FROM wealthlens.shares WHERE owner_id=%s AND (revoked_at IS NOT NULL OR expires_at<=now()) AND id NOT IN(SELECT id FROM wealthlens.shares WHERE owner_id=%s ORDER BY created_at DESC,id DESC LIMIT %s) RETURNING id",
            (owner, owner, MAX_ENTRIES),
        ).fetchall()
        if removed:
            db.execute(
                "UPDATE wealthlens.accounts SET share_pruned_count=share_pruned_count+%s WHERE id=%s",
                (len(removed), owner),
            )
    return {
        "id": row["id"],
        "token": token,
        "created_at": row["created_at"],
        "expires_at": data.expires_at,
        "fragment_path": "/shared#",
        "mode": data.mode,
        "notice": "이 비밀 링크는 지금 한 번만 반환합니다. URL의#뒤 토큰을 쿼리/경로에 옮기지 마세요. "
        + NOTICE,
    }


def list_rows(db, owner):
    rows = db.execute(
        "SELECT id,mode,scopes,hide_amounts,created_at,expires_at,revoked_at FROM wealthlens.shares WHERE owner_id=%s AND ((revoked_at IS NULL AND expires_at>now()) OR id IN(SELECT id FROM wealthlens.shares WHERE owner_id=%s ORDER BY created_at DESC,id DESC LIMIT %s)) ORDER BY created_at DESC,id DESC",
        (owner, owner, MAX_ENTRIES),
    ).fetchall()
    people = db.execute(
        """SELECT r.share_id,
                  CASE WHEN r.granted_email_generation = a.email_generation
                       THEN a.email ELSE %s END AS email
           FROM wealthlens.share_recipients r JOIN wealthlens.shares s ON s.id=r.share_id
           JOIN wealthlens.accounts a ON a.id=r.recipient_id
           WHERE s.owner_id=%s ORDER BY r.share_id,r.recipient_id""",
        (PRIVATE_RECIPIENT, owner),
    ).fetchall()
    for row in rows:
        row["recipients"] = [r["email"] for r in people if r["share_id"] == row["id"]]
    return rows


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        rows = list_rows(db, owner)
        pruned = db.execute(
            "SELECT share_pruned_count FROM wealthlens.accounts WHERE id=%s", (owner,)
        ).fetchone()
    if pruned is None:
        raise HTTPException(401, "로그인이 필요합니다.")
    return {
        "entries": rows,
        "max_active": MAX_ACTIVE,
        "max_entries": MAX_ENTRIES,
        "pruned_count": pruned["share_pruned_count"],
        "notice": "비밀 토큰은 재조회할 수 없습니다. 최근200개와 모든 활성 링크를 표시하며 생성 시 오래된 종료 링크만 정리합니다.",
    }


@router.delete("/{share_id}")
def revoke(share_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        row = db.execute(
            "UPDATE wealthlens.shares SET revoked_at=COALESCE(revoked_at,clock_timestamp()) WHERE id=%s AND owner_id=%s RETURNING id",
            (share_id, owner),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "공유를 찾을 수 없습니다.")
        record(db, owner, "share_revoke", share_id=share_id)
    return {"revoked": True}


class Expiry(Input):
    expires_at: datetime

    @model_validator(mode="after")
    def future(self):
        now = datetime.now(timezone.utc)
        if (
            self.expires_at.tzinfo is None
            or not now < self.expires_at <= now + timedelta(days=30)
        ):
            raise ValueError("시간대를 포함한 미래30일 이내 만료를 입력하세요.")
        return self


@router.patch("/{share_id}")
def change_expiry(share_id: UUID, data: Expiry, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        row = db.execute(
            "UPDATE wealthlens.shares SET expires_at=%s WHERE owner_id=%s AND id=%s AND revoked_at IS NULL AND expires_at>now() RETURNING id,expires_at",
            (data.expires_at, owner, share_id),
        ).fetchone()
        if row is None:
            raise HTTPException(
                404, "활성 공유를 찾을 수 없습니다. 종료 링크는 새로 생성하세요."
            )
        record(db, owner, "share_expiry", share_id=share_id)
    return row


class OpenShare(Input):
    token: Annotated[SecretStr, Field(min_length=43, max_length=43)]


@router.post("/open")
def open_share(data: OpenShare, owner: Owner, cfg: Config):
    token = data.token.get_secret_value()
    with cfg.connect() as db:
        row = db.execute(
            "SELECT * FROM wealthlens.shares WHERE token_hash=%s",
            (hashlib.sha256(token.encode()).digest(),),
        ).fetchone()
        if row:
            # Re-read after the owner lock: concurrent revocation/expiry changes win.
            db.execute(
                "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE",
                (row["owner_id"],),
            )
            row = db.execute(
                "SELECT * FROM wealthlens.shares WHERE token_hash=%s",
                (hashlib.sha256(token.encode()).digest(),),
            ).fetchone()
        allowed = bool(
            row
            and row["revoked_at"] is None
            and row["expires_at"] > datetime.now(timezone.utc)
            and (
                row["owner_id"] == owner
                or db.execute(
                    "SELECT 1 FROM wealthlens.share_recipients WHERE share_id=%s AND recipient_id=%s",
                    (row["id"], owner),
                ).fetchone()
            )
        )
        if row:
            if not record(
                db,
                row["owner_id"],
                "share_access",
                "accepted" if allowed else "denied",
                row["id"],
            ):
                allowed = False
        else:
            record(db, owner, "share_access", "denied")
        payload = None
        if allowed:
            payload = (
                row["frozen_payload"]
                if row["mode"] == "snapshot"
                else project(
                    source_rows(db, cfg, row["owner_id"]), row["scopes"], row["hide_amounts"]
                )
            )
    if not allowed:
        raise HTTPException(
            404,
            "이 계정에서 사용할 수 없는 공유입니다. 만료·폐기·받는 계정을 확인하세요.",
        )
    return {
        "id": row["id"],
        "mode": row["mode"],
        "scopes": row["scopes"],
        "hide_amounts": row["hide_amounts"],
        "generated_at": row["created_at"]
        if row["mode"] == "snapshot"
        else datetime.now(timezone.utc),
        "expires_at": row["expires_at"],
        "payload": payload,
        "notice": NOTICE,
    }


@router.post("/export")
def export(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        shares = list_rows(db, owner)
        events = listing(db, owner)
    return {
        "shares": shares,
        "audit": events,
        "metadata": {
            "schema_version": 1,
            "app_version": "0.1.0",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "scope": "소유 공유의 범위/만료/받는 계정과 감사 로그. 토큰·토큰 해시·공유 재무 스냅샷은 포함하지 않습니다.",
            "deletion": "소유 공유·수신자 연결·소유 감사 로그는 계정 삭제 시 함께 삭제됩니다.",
        },
    }
