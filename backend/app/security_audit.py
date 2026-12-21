"""Minimal security events. No financial values, names, tokens, actor identifiers, UA/IP."""

from datetime import timedelta, datetime, timezone
from fastapi import APIRouter, HTTPException
from .hosted_auth import Owner, Config, Input, verify_account_password
from .workspace import RawWorkspace
from typing import Literal

router = APIRouter(prefix="/api/v1/audit")
MAX_EVENTS = 1000
RETENTION_DAYS = 365


def record(db, owner, kind, outcome="accepted", share_id=None):
    if owner is None:
        # Anonymous deletion proves only that a deletion occurred, with no identifier.
        assert kind == "account_delete" and share_id is None
        db.execute("SELECT pg_advisory_xact_lock(71903013)")
    else:
        if not db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        ).fetchone():
            return False
    db.execute(
        "INSERT INTO wealthlens.security_audit(owner_id,kind,outcome,share_id) VALUES(%s,%s,%s,%s)",
        (owner, kind, outcome, share_id),
    )
    db.execute(
        "DELETE FROM wealthlens.security_audit WHERE owner_id IS NOT DISTINCT FROM %s AND (created_at<now()-%s OR id NOT IN(SELECT id FROM wealthlens.security_audit WHERE owner_id IS NOT DISTINCT FROM %s ORDER BY created_at DESC,id DESC LIMIT %s))",
        (owner, timedelta(days=RETENTION_DAYS), owner, MAX_EVENTS),
    )
    return True


def listing(db, owner):
    return db.execute(
        "SELECT id,kind,outcome,share_id,created_at FROM wealthlens.security_audit WHERE owner_id=%s AND created_at>=now()-%s ORDER BY created_at DESC,id DESC LIMIT %s",
        (owner, timedelta(days=RETENTION_DAYS), MAX_EVENTS),
    ).fetchall()


@router.get("")
def read(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        events = listing(db, owner)
    return {
        "events": events,
        "max_entries": MAX_EVENTS,
        "retention_days": RETENTION_DAYS,
        "note": "계정 소유 사건과 소유 공유의 접근 성공/거절만 기록합니다. 접근자 식별자·IP·UA·금액·이름·토큰은 보관하지 않습니다. 계정 삭제 시 소유 로그를 삭제하고 식별자 없는 삭제 사건 시각/종류만 남깁니다.",
    }


class ClientExport(Input):
    kind: Literal["forecast", "simulation_draft", "simulation_result"]


@router.post("/client-export")
def client_export(data: ClientExport, owner: Owner, cfg: Config):
    # Client-calculated hosted forecasts need an explicit export event, without their data.
    with cfg.connect() as db:
        if not record(db, owner, "data_export"):
            raise HTTPException(401, "로그인이 필요합니다.")
    return {"recorded": True}


@router.post("/export")
def export(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        events = listing(db, owner)
    return {
        "events": events,
        "metadata": {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "schema_version": 1,
            "app_version": "0.1.0",
            "scope": "내 계정 소유 로그와 소유 공유 접근 결과. 이 내보내기 자체는 다음 조회에 표시됩니다.",
            "deletion": "소유 로그는 계정 삭제 시 삭제되며 익명 삭제 사건은 식별자 없이 별도 보존됩니다.",
        },
    }


def purge_expired_audit(db):
    db.execute(
        "SELECT id FROM wealthlens.accounts WHERE id IN(SELECT owner_id FROM wealthlens.security_audit WHERE owner_id IS NOT NULL AND created_at<now()-%s) ORDER BY id FOR UPDATE",
        (timedelta(days=RETENTION_DAYS),),
    )
    db.execute("SELECT pg_advisory_xact_lock(71903013)")
    db.execute(
        "DELETE FROM wealthlens.security_audit WHERE created_at<now()-%s",
        (timedelta(days=RETENTION_DAYS),),
    )
