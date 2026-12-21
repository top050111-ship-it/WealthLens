from typing import Annotated
from uuid import UUID, uuid4
from datetime import datetime, timedelta, timezone
import hashlib
import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BeforeValidator, SecretStr, StringConstraints, ValidationError
from psycopg.types.json import Jsonb

from .hosted_auth import Config, Input, Owner, limit, passwords, normalize_password, verify_account_password
from .ledger import Workspace, ledger_summary
from .ledger_v2 import WorkspaceV2
from .ledger_analysis import analyze
from .ledger_versions import document_schema, read_document, validate_document, UnsupportedDocumentVersion

router = APIRouter(prefix="/api/v1")
HISTORY_MAX_ENTRIES = 10
HISTORY_RETENTION_DAYS = 30
VersionedWorkspace = Annotated[WorkspaceV2 | Workspace, BeforeValidator(validate_document)]


class Update(Input):
    revision: UUID | None
    workspace: VersionedWorkspace


class DeleteAccount(Input):
    password: SecretStr
    confirmation: Annotated[str, StringConstraints(pattern=r"^DELETE$")]


def with_summary(row):
    if row is None:
        return {"revision": None, "workspace": None, "summary": None}
    try:
        workspace, normalized = read_document(row["document"])
    except (ValueError, ValidationError):
        raise HTTPException(409, "저장본을 읽을 수 없습니다. 서버 복구 기록에서 원본을 내려받거나 직전 유효본을 복원하세요.") from None
    result = {"revision": row["revision"], "workspace": workspace, "summary": ledger_summary(workspace) if workspace.version == 1 else None}
    if normalized:
        result["normalized_legacy_text"] = True
    return result


def published_document(document):
    try:
        document_schema(document)
    except UnsupportedDocumentVersion:
        raise HTTPException(409, "지원하지 않는 장부 버전은 덮어쓸 수 없습니다. 원본을 내려받으세요.") from None
    try:
        return read_document(document)[0]
    except ValidationError:
        # A matching revision may replace a damaged known-version document. Archive it first.
        return None


def archive_document(db, owner, row):
    try:
        validate_document(row["document"])
        valid = True
    except ValueError:
        valid = False
    encoded = json.dumps(row["document"], ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    db.execute(
        """INSERT INTO wealthlens.workspace_history
           (owner_id, revision, saved_at, document, document_hash, schema_valid)
           VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (owner_id, revision) DO NOTHING""",
        (owner, row["revision"], row["updated_at"], Jsonb(row["document"]), hashlib.sha256(encoded).hexdigest(), valid),
    )
    removed = db.execute(
        """DELETE FROM wealthlens.workspace_history WHERE owner_id = %s AND
           (archived_at < now() - %s OR revision NOT IN (
             SELECT revision FROM wealthlens.workspace_history WHERE owner_id = %s
             ORDER BY archived_at DESC, revision LIMIT %s)) RETURNING revision""",
        (owner, timedelta(days=HISTORY_RETENTION_DAYS), owner, HISTORY_MAX_ENTRIES),
    ).fetchall()
    if removed:
        db.execute("UPDATE wealthlens.workspaces SET history_pruned_count=history_pruned_count+%s, history_pruned_at=now() WHERE owner_id=%s", (len(removed), owner))



def purge_expired_history(db):
    db.execute(
        """WITH locked AS MATERIALIZED (
      SELECT owner_id FROM wealthlens.workspaces WHERE owner_id IN (
        SELECT owner_id FROM wealthlens.workspace_history WHERE archived_at<now()-%s)
      ORDER BY owner_id FOR UPDATE
    ), removed AS (
      DELETE FROM wealthlens.workspace_history h USING locked l
      WHERE h.owner_id=l.owner_id AND h.archived_at<now()-%s RETURNING h.owner_id
    ), counts AS (SELECT owner_id,count(*) n FROM removed GROUP BY owner_id)
    UPDATE wealthlens.workspaces w SET history_pruned_count=w.history_pruned_count+c.n, history_pruned_at=now()
    FROM counts c WHERE w.owner_id=c.owner_id""",
        (
            timedelta(days=HISTORY_RETENTION_DAYS),
            timedelta(days=HISTORY_RETENTION_DAYS),
        ),
    )


@router.get("/workspace/analysis")
def analyze_saved(owner: Owner, cfg: Config):
    current = read_workspace(owner, cfg)
    if not isinstance(current["workspace"], WorkspaceV2):
        raise HTTPException(409, "v2 장부를 먼저 저장하세요.")
    return {"revision": current["revision"], "analysis": analyze(current["workspace"])}


@router.get("/workspace")
def read_workspace(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    return with_summary(row)


@router.put("/workspace")
def put_workspace(data: Update, owner: Owner, cfg: Config):
    document = Jsonb(data.workspace.model_dump(mode="json"))
    with cfg.connect() as db:
        if data.revision is None:
            row = db.execute(
                """INSERT INTO wealthlens.workspaces (owner_id, document) VALUES (%s, %s)
                   ON CONFLICT (owner_id) DO NOTHING RETURNING revision, document""",
                (owner, document),
            ).fetchone()
        else:
            current = db.execute(
                "SELECT revision, document, updated_at FROM wealthlens.workspaces WHERE owner_id = %s AND revision = %s FOR UPDATE",
                (owner, data.revision),
            ).fetchone()
            if not current:
                raise HTTPException(409, "장부를 다시 읽은 후 저장하세요.")
            previous = published_document(current["document"])
            if current["document"].get("version", 0) > data.workspace.version:
                raise HTTPException(409, "새 버전 장부를 구버전으로 덮어쓸 수 없습니다.")
            published = previous.model_dump(mode="json")["journal"] if previous else []
            if document.obj["journal"][:len(published)] != published:
                raise HTTPException(409, "기존 저널은 뒤에 새 버전을 추가해 수정하세요.")
            archive_document(db, owner, current)
            row = db.execute(
                """UPDATE wealthlens.workspaces SET document = %s, revision = gen_random_uuid(), updated_at = now()
                   WHERE owner_id = %s AND revision = %s RETURNING revision, document""",
                (document, owner, data.revision),
            ).fetchone()
    if not row:
        raise HTTPException(409, "장부를 다시 읽은 후 저장하세요.")
    return with_summary(row)


@router.post("/workspace/validate")
def validate_workspace(data: Update, owner: Owner, cfg: Config):
    """Validate a backup without writing; journal compatibility uses the owner's latest saved document."""
    with cfg.connect() as db:
        current = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    previous = published_document(current["document"]) if current else None
    published = previous.model_dump(mode="json")["journal"] if previous else []
    document = data.workspace.model_dump(mode="json")
    return {"workspace": document, "revision": current["revision"] if current else None,
            "journal_conflict": document["journal"][:len(published)] != published}


@router.delete("/account", status_code=204)
def delete_account(data: DeleteAccount, request: Request, owner: Owner, cfg: Config):
    limit(cfg, request, "delete", str(owner))
    password = normalize_password(data.password.get_secret_value())
    if len(password) > 128:
        raise HTTPException(403, "계정 암호를 확인하세요. 이전 암호 형식이면 다시 로그인한 후 재시도하세요.")
    with cfg.connect() as db:
        account = db.execute("SELECT email, password_hash FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (owner,)).fetchone()
        if not account or not passwords.verify(password, account["password_hash"]):
            raise HTTPException(403, "계정 암호를 확인하세요. 이전 암호 형식이면 다시 로그인한 후 재시도하세요.")
        from .security_audit import record
        record(db, None, "account_delete")
        db.execute("DELETE FROM wealthlens.access_codes WHERE email = %s", (account["email"],))
        db.execute("DELETE FROM wealthlens.accounts WHERE id = %s", (owner,))


def merge_journal(published: list, incoming: list):
    """Keep the published prefix unchanged; divergent histories become new identified branches."""
    from collections import defaultdict
    stored, restored = defaultdict(list), defaultdict(list)
    for item in published:
        stored[item["id"]].append(item)
    for item in incoming:
        restored[item["id"]].append(item)
    merged, forks = list(published), []
    def append(identity, entries):
        additions = list(entries)
        merged.extend(additions)
        stored[identity].extend(additions)
    for identity, entries in restored.items():
        previous = stored.get(identity, [])
        common = min(len(previous), len(entries))
        aligned = previous[:common] == entries[:common]
        if aligned and not entries[0].get("restored_from"):
            append(identity, entries[len(previous):])
        else:
            source = entries[0].get("restored_from") or identity
            def content(item):
                return {key: value for key, value in item.items() if key not in ("id", "restored_from")}
            branch_entries = next((rows for rows in stored.values() if rows[0].get("restored_from") == source and
                                   [content(item) for item in rows[:min(len(rows), len(entries))]] ==
                                   [content(item) for item in entries[:min(len(rows), len(entries))]]), None)
            if branch_entries:
                append(branch_entries[0]["id"], (dict(item, id=branch_entries[0]["id"], restored_from=source) for item in entries[len(branch_entries):]))
                continue
            if aligned:
                append(identity, entries[len(previous):])
                continue
            branch = str(uuid4())
            forks.append({"source_id": source, "restored_id": branch})
            append(branch, (dict(item, id=branch, restored_from=source) for item in entries))
    return merged, forks


@router.post("/workspace/merge-journal")
def merge_workspace_journal(data: Update, owner: Owner, cfg: Config):
    # This is a preview, not a write. PUT still checks the exact revision and prefix.
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    if row:
        published_document(row["document"])
    current = with_summary(row)
    incoming = data.workspace.model_dump(mode="json")
    published = current["workspace"].model_dump(mode="json")["journal"] if row else []
    incoming["journal"], forks = merge_journal(published, incoming["journal"])
    incoming["as_of"] = max([incoming["as_of"], *(entry["as_of"] for entry in incoming["journal"])])
    from pydantic import ValidationError
    try:
        merged = validate_document(incoming)
    except ValidationError:
        raise HTTPException(422, "병합한 저널은 500개 이하여야 하며 모든 참조·날짜가 유효해야 합니다.") from None
    return {"workspace": merged, "current": current, "forks": forks}


class ExportWorkspace(Input):
    password: SecretStr
    workspace: VersionedWorkspace | None = None
    basis: str = "saved"


@router.post("/workspace/export")
def export_workspace(data: ExportWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    if data.basis not in ("saved", "draft"):
        raise HTTPException(422, "내보내기 기준은 saved/draft입니다.")
    current = read_workspace(owner, cfg)
    workspace = data.workspace if data.basis == "draft" else current["workspace"]
    if workspace is None:
        raise HTTPException(404, "내보낼 저장본/초안이 없습니다.")
    return {"workspace": workspace, "metadata": {"schema_version": workspace.version, "exported_at": datetime.now(timezone.utc).isoformat(), "app_version": "0.1.0", "revision": current["revision"] if data.basis == "saved" else None, "basis": data.basis}}



class RawWorkspace(Input):
    password: SecretStr
    revision: UUID | None = None


class RestoreWorkspace(Input):
    password: SecretStr
    revision: UUID
    source_revision: UUID


@router.get("/workspace/history")
def workspace_history(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document, updated_at, history_pruned_count, history_pruned_at FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
        entries = db.execute(
            """SELECT revision, saved_at, archived_at, document_hash, schema_valid, document
               FROM wealthlens.workspace_history WHERE owner_id = %s AND archived_at >= now() - %s
               ORDER BY archived_at DESC, revision LIMIT %s""",
            (owner, timedelta(days=HISTORY_RETENTION_DAYS), HISTORY_MAX_ENTRIES),
        ).fetchall()
    def metadata(document):
        return {"schema_version": document.get("version") if isinstance(document, dict) else None,
                "item_counts": {key: len(document.get(key, [])) if isinstance(document.get(key), list) else None for key in ("accounts","assets","buckets","liabilities","deposits","journal")} if isinstance(document, dict) else {}}
    for entry in entries:
        entry.update(metadata(entry.pop("document")))
    previous_counts = None
    for entry in reversed(entries):
        counts = entry["item_counts"]
        entry["count_changes"] = {key: counts[key]-previous_counts[key] if counts[key] is not None and previous_counts.get(key) is not None else None for key in counts} if previous_counts else None
        previous_counts = counts
    supported, valid = False, False
    if row:
        try:
            document_schema(row["document"])
            supported = True
            read_document(row["document"])
            valid = True
        except ValueError:
            pass
    return {"current": {"revision": row["revision"], "supported": supported, "readable": valid, "saved_at": row["updated_at"], **metadata(row["document"]), "document_hash": hashlib.sha256(json.dumps(row["document"], ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()} if row else None,
            "pruned_count": row["history_pruned_count"] if row else 0, "pruned_at": row["history_pruned_at"] if row else None,
            "entries": entries, "max_entries": HISTORY_MAX_ENTRIES, "retention_days": HISTORY_RETENTION_DAYS}


@router.post("/workspace/raw")
def raw_workspace(data: RawWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        row = db.execute(
            "SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s" +
            (" AND revision = %s" if data.revision else ""),
            (owner, data.revision) if data.revision else (owner,),
        ).fetchone()
        if row is None and data.revision:
            row = db.execute(
                """SELECT revision, document FROM wealthlens.workspace_history
                   WHERE owner_id = %s AND revision = %s AND archived_at >= now() - %s""",
                (owner, data.revision, timedelta(days=HISTORY_RETENTION_DAYS)),
            ).fetchone()
    if row is None:
        raise HTTPException(404, "원본이 없거나 보존 기간이 지났습니다.")
    return {"revision": row["revision"], "workspace": row["document"]}


@router.post("/workspace/restore")
def restore_workspace(data: RestoreWorkspace, owner: Owner, cfg: Config):
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        source = db.execute(
            """SELECT document FROM wealthlens.workspace_history
               WHERE owner_id = %s AND revision = %s AND archived_at >= now() - %s""",
            (owner, data.source_revision, timedelta(days=HISTORY_RETENTION_DAYS)),
        ).fetchone()
        if source is None:
            raise HTTPException(404, "복원할 기록이 없거나 보존 기간이 지났습니다.")
        current = db.execute(
            "SELECT revision, document, updated_at FROM wealthlens.workspaces WHERE owner_id = %s FOR UPDATE", (owner,),
        ).fetchone()
        if current is None or current["revision"] != data.revision:
            raise HTTPException(409, "장부를 다시 읽은 후 복원하세요.")
        previous = published_document(current["document"])
        try:
            restored = read_document(source["document"])[0].model_dump(mode="json")
            if current["document"].get("version") == 2 and restored["version"] == 1:
                raise HTTPException(409, "v1 원본을 내려받아 변환 미리보기 후 복원하세요.")
            if previous:
                restored["journal"], _ = merge_journal(previous.model_dump(mode="json")["journal"], restored["journal"])
                restored["as_of"] = max([restored["as_of"], *(item["as_of"] for item in restored["journal"])])
            restored = validate_document(restored)
        except ValueError:
            raise HTTPException(422, "이 기록은 바로 복원할 수 없습니다. 원본을 내려받아 검증 후 다시 가져오세요.") from None
        archive_document(db, owner, current)
        row = db.execute(
            """UPDATE wealthlens.workspaces SET document = %s, revision = gen_random_uuid(), updated_at = now()
               WHERE owner_id = %s AND revision = %s RETURNING revision, document""",
            (Jsonb(restored.model_dump(mode="json")), owner, data.revision),
        ).fetchone()
    return with_summary(row)


class MigrationPreview(Input):
    revision: UUID | None
    workspace: VersionedWorkspace | None = None


@router.post("/workspace/migrate")
def preview_migration(data: MigrationPreview, owner: Owner, cfg: Config):
    from .ledger_migration import migrate_v1_to_v2
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    if (row["revision"] if row else None) != data.revision:
        raise HTTPException(409, "최신 장부를 다시 읽은 후 변환하세요.")
    stored = published_document(row["document"]) if row else None
    current = data.workspace or stored
    if current is None or current.version != 1:
        raise HTTPException(409, "읽을 수 있는 v1 장부만 변환하세요. 원본은 복구 메뉴에서 내려받을 수 있습니다.")
    workspace, report = migrate_v1_to_v2(current.model_dump(mode="json"))
    return {"revision": row["revision"] if row else None, "workspace": workspace, "report": report}
