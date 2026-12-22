import argparse
from datetime import timedelta

import psycopg

from .ledger_storage import LedgerStorageError, reencrypt_existing, reencrypt_plans
from .hosted_auth import issue_code
from .hosted_db import hosted_config, migrate


def purge_owner_documents(db):
    from .workspace import (
        purge_expired_history,
        HISTORY_RETENTION_DAYS as workspace_days,
    )
    from .transactions import (
        purge_expired_transaction_history,
        HISTORY_RETENTION_DAYS as transaction_days,
    )
    from .budgets import purge_expired_budget_history, HISTORY_DAYS as budget_days
    from .security_audit import purge_expired_audit, RETENTION_DAYS as audit_days

    # Match owner writers: sorted account locks precede every document/history lock.
    db.execute(
        """SELECT id FROM wealthlens.accounts WHERE id IN(
      SELECT owner_id FROM wealthlens.workspace_history WHERE archived_at<now()-%s
      UNION SELECT owner_id FROM wealthlens.transaction_history WHERE created_at<now()-%s
      UNION SELECT owner_id FROM wealthlens.budget_history WHERE created_at<now()-%s
      UNION SELECT owner_id FROM wealthlens.security_audit WHERE created_at<now()-%s)
      ORDER BY id FOR UPDATE""",
        tuple(
            timedelta(days=d)
            for d in (workspace_days, transaction_days, budget_days, audit_days)
        ),
    )
    purge_expired_history(db)
    purge_expired_transaction_history(db)
    purge_expired_budget_history(db)
    purge_expired_audit(db)


def main():
    parser = argparse.ArgumentParser(
        description="Manage the independent WealthLens hosted database."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    for name in ("reencrypt-ledger", "reencrypt-plans"):
        reencrypt = commands.add_parser(name)
        reencrypt.add_argument("--allow-legacy-plaintext", action="store_true")
    commands.add_parser("purge-expired")
    for name in ("invite", "reset"):
        commands.add_parser(name).add_argument("email")
    args = parser.parse_args()
    try:
        cfg = hosted_config()
    except ValueError as error:
        parser.error(str(error))
    if cfg is None:
        parser.error("Set WEALTHLENS_HOSTED_DATABASE_URL and WEALTHLENS_HOSTED_ORIGIN.")
    if args.command == "migrate":
        migrate(cfg)
    elif args.command in ("reencrypt-ledger", "reencrypt-plans"):
        try:
            operation = reencrypt_existing if args.command == "reencrypt-ledger" else reencrypt_plans
            counts = operation(cfg, allow_legacy=args.allow_legacy_plaintext)
        except LedgerStorageError as error:
            parser.error(str(error))
        except psycopg.Error:
            parser.error("Encrypted document rewrite aborted; verify maintenance role, database state and lock availability.")
        print(f"Re-encrypted: {counts}")
    elif args.command == "purge-expired":
        # Authentication cleanup commits before account/document locks: authentication rows
        # and owner documents have independent locking order.
        with cfg.connect(maintenance=True) as db:
            db.execute("DELETE FROM wealthlens.sessions WHERE expires_at <= now()")
            db.execute("DELETE FROM wealthlens.access_codes WHERE expires_at <= now()")
            db.execute("DELETE FROM wealthlens.email_change_codes WHERE expires_at <= now()")
            db.execute(
                "DELETE FROM wealthlens.auth_limits WHERE started_at < now() - %s",
                (timedelta(days=1),),
            )
        with cfg.connect(maintenance=True) as db:
            purge_owner_documents(db)
    else:
        try:
            code = issue_code(cfg, args.email, args.command)
        except ValueError as error:
            parser.error(str(error))
        # This is the one-time delivery channel. Never capture stdout in an audit log.
        print(code)


if __name__ == "__main__":
    main()
