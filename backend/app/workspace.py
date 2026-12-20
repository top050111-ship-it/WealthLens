from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import SecretStr, StringConstraints
from psycopg.types.json import Jsonb

from .hosted_auth import Config, Input, Owner, limit, passwords, normalize_password, owner_limit, verify_account_password
from .ledger import Workspace, ledger_summary

router = APIRouter(prefix="/api/v1")


class Update(Input):
    revision: UUID | None
    workspace: Workspace


class DeleteAccount(Input):
    password: SecretStr
    confirmation: Annotated[str, StringConstraints(pattern=r"^DELETE$")]


def with_summary(row):
    if row is None:
        return {"revision": None, "workspace": None, "summary": None}
    workspace = Workspace.model_validate(row["document"])
    return {"revision": row["revision"], "workspace": workspace, "summary": ledger_summary(workspace)}


@router.get("/workspace")
def read_workspace(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    return with_summary(row)


@router.put("/workspace")
def put_workspace(data: Update, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "workspace-write")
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
                "SELECT document FROM wealthlens.workspaces WHERE owner_id = %s AND revision = %s FOR UPDATE",
                (owner, data.revision),
            ).fetchone()
            if not current:
                raise HTTPException(409, "장부를 다시 읽은 후 저장하세요.")
            published = Workspace.model_validate(current["document"]).model_dump(mode="json")["journal"]
            if document.obj["journal"][:len(published)] != published:
                raise HTTPException(409, "기존 저널은 뒤에 새 버전을 추가해 수정하세요.")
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
    owner_limit(cfg, owner, "workspace-validate", 60)
    with cfg.connect() as db:
        current = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    published = Workspace.model_validate(current["document"]).model_dump(mode="json")["journal"] if current else []
    document = data.workspace.model_dump(mode="json")
    return {"workspace": document, "revision": current["revision"] if current else None,
            "journal_conflict": document["journal"][:len(published)] != published}


@router.delete("/account", status_code=204)
def delete_account(data: DeleteAccount, request: Request, owner: Owner, cfg: Config):
    limit(cfg, request, "delete", str(owner))
    password = normalize_password(data.password.get_secret_value())
    if len(password) > 128:
        raise HTTPException(403, "계정 암호를 확인하세요.")
    with cfg.connect() as db:
        account = db.execute("SELECT email, password_hash FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (owner,)).fetchone()
        if not account or not passwords.verify(password, account["password_hash"]):
            raise HTTPException(403, "계정 암호를 확인하세요.")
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
    for identity, entries in restored.items():
        previous = stored.get(identity, [])
        common = min(len(previous), len(entries))
        if previous[:common] == entries[:common]:
            merged.extend(entries[len(previous):])
        else:
            branch = str(uuid4())
            forks.append({"source_id": identity, "restored_id": branch})
            merged.extend(dict(item, id=branch, restored_from=identity) for item in entries)
    return merged, forks


@router.post("/workspace/merge-journal")
def merge_workspace_journal(data: Update, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "workspace-merge", 30)
    # This is a preview, not a write. PUT still checks the exact revision and prefix.
    with cfg.connect() as db:
        row = db.execute("SELECT revision, document FROM wealthlens.workspaces WHERE owner_id = %s", (owner,)).fetchone()
    current = with_summary(row)
    incoming = data.workspace.model_dump(mode="json")
    published = current["workspace"].model_dump(mode="json")["journal"] if row else []
    incoming["journal"], forks = merge_journal(published, incoming["journal"])
    incoming["as_of"] = max([incoming["as_of"], *(entry["as_of"] for entry in incoming["journal"])])
    from pydantic import ValidationError
    try:
        merged = Workspace.model_validate(incoming)
    except ValidationError:
        raise HTTPException(422, "병합한 저널은 500개 이하여야 하며 모든 참조·날짜가 유효해야 합니다.") from None
    return {"workspace": merged, "current": current, "forks": forks}


class ExportWorkspace(Input):
    password: SecretStr
    workspace: Workspace


@router.post("/workspace/export")
def export_workspace(data: ExportWorkspace, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "workspace-export", 10)
    verify_account_password(cfg, owner, data.password)
    return {"workspace": data.workspace}
