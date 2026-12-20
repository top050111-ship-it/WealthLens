"""Read and write the same ciphertext contract as the Sites account vault."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import SecretStr, StringConstraints

from .hosted_auth import Config, Input, Owner, owner_limit, verify_account_password

router = APIRouter(prefix="/api/profile")
envelope = r"^v1\.[A-Za-z0-9+/]{22}==\.[A-Za-z0-9+/]{16}\.[A-Za-z0-9+/]{64,}={0,2}$"
columns = """revision, encrypted_plan AS ciphertext, encrypted_portfolio AS "portfolioCiphertext",
                  floor(extract(epoch FROM updated_at) * 1000)::bigint AS "updatedAt" """


class Consent(Input):
    consentVersion: Literal[1]


class Revision(Input):
    revision: UUID


class DeleteVault(Revision):
    password: SecretStr


class Save(Revision):
    ciphertext: Annotated[str, StringConstraints(max_length=4096, pattern=envelope)]
    portfolioCiphertext: Annotated[str, StringConstraints(max_length=55000, pattern=envelope)] | None = None


@router.get("")
def profile(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(f"SELECT {columns} FROM wealthlens.vaults WHERE owner_id = %s", (owner,)).fetchone()
    return {"profile": row}


@router.post("", status_code=201)
def create_profile(data: Consent, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "vault-write")
    with cfg.connect() as db:
        row = db.execute(
            f"""INSERT INTO wealthlens.vaults (owner_id, consent_version) VALUES (%s, %s)
               ON CONFLICT (owner_id) DO NOTHING RETURNING {columns}""",
            (owner, data.consentVersion),
        ).fetchone()
    if not row:
        raise HTTPException(409, "저장 상태를 다시 확인하세요.")
    return {"profile": row}


@router.put("")
def save_profile(data: Save, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "vault-write")
    replace = "portfolioCiphertext" in data.model_fields_set
    with cfg.connect() as db:
        row = db.execute(
            f"""UPDATE wealthlens.vaults SET encrypted_plan = %s,
                 encrypted_portfolio = CASE WHEN %s THEN %s ELSE encrypted_portfolio END,
                 revision = gen_random_uuid(), updated_at = now()
               WHERE owner_id = %s AND revision = %s RETURNING {columns}""",
            (data.ciphertext, replace, data.portfolioCiphertext, owner, data.revision),
        ).fetchone()
    if not row:
        raise HTTPException(409, "저장 상태를 다시 확인하세요.")
    return {"profile": row}


@router.delete("")
def delete_profile(data: DeleteVault, owner: Owner, cfg: Config):
    owner_limit(cfg, owner, "vault-delete", 10)
    verify_account_password(cfg, owner, data.password)
    with cfg.connect() as db:
        row = db.execute(
            "DELETE FROM wealthlens.vaults WHERE owner_id = %s AND revision = %s RETURNING revision",
            (owner, data.revision),
        ).fetchone()
    if not row:
        raise HTTPException(409, "저장 상태를 다시 확인하세요.")
    return {"profile": None}
