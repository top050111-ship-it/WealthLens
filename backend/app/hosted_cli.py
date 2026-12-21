import argparse
from datetime import timedelta

from .hosted_auth import issue_code
from .hosted_db import hosted_config, migrate


def main():
    parser = argparse.ArgumentParser(description="Manage the independent WealthLens hosted database.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    commands.add_parser("purge-expired")
    for name in ("invite", "reset"):
        commands.add_parser(name).add_argument("email")
    args = parser.parse_args()
    cfg = hosted_config()
    if cfg is None:
        parser.error("Set WEALTHLENS_HOSTED_DATABASE_URL and WEALTHLENS_HOSTED_ORIGIN.")
    if args.command == "migrate":
        migrate(cfg)
    elif args.command == "purge-expired":
        from .workspace import purge_expired_history
        from .security_audit import purge_expired_audit
        from .budgets import purge_expired_budget_history
        from .transactions import purge_expired_transaction_history
        with cfg.connect(maintenance=True) as db:
            db.execute("DELETE FROM wealthlens.sessions WHERE expires_at <= now()")
            db.execute("DELETE FROM wealthlens.access_codes WHERE expires_at <= now()")
            db.execute("DELETE FROM wealthlens.auth_limits WHERE started_at < now() - %s", (timedelta(days=1),))
            purge_expired_history(db)
            purge_expired_transaction_history(db)
            purge_expired_budget_history(db)
            purge_expired_audit(db)
    else:
        try:
            code = issue_code(cfg, args.email, args.command)
        except ValueError as error:
            parser.error(str(error))
        # This is the one-time delivery channel. Never capture stdout in an audit log.
        print(code)


if __name__ == "__main__":
    main()
