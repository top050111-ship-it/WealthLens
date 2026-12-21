"""Immutable owner-scoped month-end measurements; no inferred transaction returns."""

from calendar import monthrange
from datetime import date, datetime, timezone
from uuid import UUID
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from .hosted_auth import Input, Owner, Config, verify_account_password
from .workspace import read_document, RawWorkspace
from .ledger import ledger_summary
from .ledger_analysis import analyze

router = APIRouter(prefix="/api/v1/snapshots")
MAX_SNAPSHOTS = 120


class CreateSnapshot(Input):
    revision: UUID
    month_end: date
    corrects: UUID | None = None


def measure(book, revision):
    summary = ledger_summary(book)
    analysis = analyze(book) if book.version == 2 else None
    if analysis:
        summary["known_assets_krw"] = analysis["known_assets_krw"]
        summary["net_worth_krw"] = analysis["net_worth_krw"]
    allocations = {}
    for asset in book.assets:
        value = asset.value_krw()
        if value is not None and not (
            book.version == 2
            and asset.asset_class == "insurance_surrender"
            and not asset.details.include_in_net_worth
        ):
            key = asset.asset_class if book.version == 2 else asset.type
            allocations[key] = allocations.get(key, 0) + value
    return {
        "schema_version": 1,
        "ledger_schema_version": book.version,
        "classification_basis": "asset_class" if book.version == 2 else "asset_type",
        "ledger_revision": str(revision),
        "as_of": book.as_of.isoformat(),
        "summary": summary,
        "analysis": analysis,
        "allocation_krw": allocations,
        "valuation_inputs": [
            {"asset_id": str(a.id), "valuation_date": a.valuation_date.isoformat()}
            for a in book.assets
        ],
        "fx_inputs": [
            {
                "asset_id": str(a.id),
                "quote": a.quote.model_dump(mode="json") if a.quote else None,
            }
            for a in book.assets
            if a.currency != "KRW"
        ],
        "attribution": {
            "status": "unavailable",
            "reason": "거래별 적립·지출·가격수익 기록이 없어 변화 요인을 분해할 수 없습니다.",
        },
    }


@router.post("", status_code=201)
def create(data: CreateSnapshot, owner: Owner, cfg: Config):
    if (
        data.month_end.day != monthrange(data.month_end.year, data.month_end.month)[1]
        or data.month_end > date.today()
    ):
        raise HTTPException(422, "완료된 월의 월말 날짜를 선택하세요.")
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id=%s FOR UPDATE", (owner,)
        )
        row = db.execute(
            "SELECT revision,document FROM wealthlens.workspaces WHERE owner_id=%s FOR UPDATE",
            (owner,),
        ).fetchone()
        if not row or row["revision"] != data.revision:
            raise HTTPException(409, "저장 장부 리비전이 바뀌었습니다. 다시 읽으세요.")
        book = read_document(row["document"])[0]
        if book.as_of != data.month_end:
            raise HTTPException(
                422,
                "저장 장부 기준일이 해당 월말이어야 합니다. 과거 평가액을 자동 추정하지 않습니다.",
            )
        previous = db.execute(
            "SELECT id FROM wealthlens.monthly_snapshots WHERE owner_id=%s AND month_end=%s ORDER BY created_at DESC,id DESC LIMIT 1",
            (owner, data.month_end),
        ).fetchone()
        if (previous["id"] if previous else None) != data.corrects:
            raise HTTPException(
                409, "같은 달 최신 스냅샷을 확인하고 정정본으로 생성하세요."
            )
        if (
            db.execute(
                "SELECT count(*) n FROM wealthlens.monthly_snapshots WHERE owner_id=%s",
                (owner,),
            ).fetchone()["n"]
            >= MAX_SNAPSHOTS
        ):
            raise HTTPException(
                409, "스냅샷 보존 상한120개입니다. 기존 기록은 자동 삭제하지 않습니다."
            )
        existing = db.execute(
            "SELECT id FROM wealthlens.monthly_snapshots WHERE owner_id=%s AND ledger_revision=%s AND month_end=%s",
            (owner, data.revision, data.month_end),
        ).fetchone()
        if existing:
            raise HTTPException(
                409,
                "이 저장 리비전의 월말 스냅샷은 이미 있습니다. 장부 정정 후 새 리비전을 저장하세요.",
            )
        return db.execute(
            "INSERT INTO wealthlens.monthly_snapshots(owner_id,month_end,ledger_revision,supersedes,report) VALUES(%s,%s,%s,%s,%s) RETURNING *",
            (
                owner,
                data.month_end,
                data.revision,
                data.corrects,
                Jsonb(
                    __import__("json").loads(
                        __import__("json").dumps(
                            measure(book, row["revision"]), default=str
                        )
                    )
                ),
            ),
        ).fetchone()


@router.get("")
def listing(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        rows = db.execute(
            "SELECT * FROM wealthlens.monthly_snapshots WHERE owner_id=%s ORDER BY month_end,created_at,id",
            (owner,),
        ).fetchall()
        current = db.execute(
            "SELECT revision,document FROM wealthlens.workspaces WHERE owner_id=%s",
            (owner,),
        ).fetchone()
    latest = {row["month_end"]: row["id"] for row in rows}
    previous = None
    for row in rows:
        row["latest"] = latest[row["month_end"]] == row["id"]
        row["basis_changed"] = bool(
            row["latest"]
            and previous
            and previous != row["report"]["classification_basis"]
        )
        if row["latest"]:
            previous = row["report"]["classification_basis"]
    suggestion = "월말 기준 장부를 저장하고 수동 스냅샷을 만드세요. 정기 자동 생성은 실행하지 않습니다."
    if current:
        asof = current["document"].get("as_of")
        if asof and asof not in {r["month_end"].isoformat() for r in rows}:
            suggestion = f"저장 기준일 {asof}: 해당 월 스냅샷이 없습니다. 월말 기준일·평가액을 확인하세요."
    return {
        "entries": rows,
        "latest_count": len(latest),
        "max_entries": MAX_SNAPSHOTS,
        "suggestion": suggestion,
        "empty_reason": "추이를 보려면 서로 다른 월말 스냅샷2개가 필요합니다."
        if len(latest) < 2
        else None,
    }


@router.get("/{snapshot_id}")
def get_one(snapshot_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT * FROM wealthlens.monthly_snapshots WHERE owner_id=%s AND id=%s",
            (owner, snapshot_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "스냅샷을 찾을 수 없습니다.")
    return row


@router.post("/export")
def export(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    return {
        "snapshots": listing(owner, cfg),
        "metadata": {
            "schema_version": 1,
            "app_version": "0.1.0",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "basis": "saved",
        },
    }
