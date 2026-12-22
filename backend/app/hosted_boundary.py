"""Bound and authenticate browser mutations independently of the Sites proxy."""

import asyncio

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from .hosted_db import hosted_config
from .hosted_auth import current_owner, owner_limit
from .admin_mfa import mfa_required

# See frontend/src/ledgerBackup.ts and docs/draft-and-size-limits.md.
# Increase only the bounded ledger write/validation routes; other requests stay at 256 KiB.
LEDGER_BODY_LIMIT = 16 * 1024 * 1024
DEFAULT_BODY_LIMIT = 262_144
AUTH_BODY_LIMIT = 16_384
ADMIN_INVITE_ROUTE = ("POST", "/api/v1/auth/admin/invitations")
ADMIN_EMAIL_ROUTE = ("POST", "/api/v1/auth/admin/email-changes")
REDEEM_EMAIL_ROUTE = ("POST", "/api/v1/auth/email-change")
ADMIN_ROUTES = {
    ADMIN_INVITE_ROUTE: "관리자만 초대 코드를 발급할 수 있습니다.",
    ADMIN_EMAIL_ROUTE: "관리자만 이메일 변경 코드를 발급할 수 있습니다.",
}
PRIVILEGED_AUTH_ROUTES = {*ADMIN_ROUTES, REDEEM_EMAIL_ROUTE}
BODY_TIMEOUT_SECONDS = 3
AUTHENTICATED_BODY_TIMEOUT_SECONDS = 15
PUBLIC_MUTATIONS = {("POST", "/api/v1/auth/" + action) for action in ("login", "activate", "reset")}
# Charge before receiving/decoding/validating the body, including malformed JSON and 413s.
OWNER_QUOTAS = {
    ADMIN_INVITE_ROUTE: ("admin-invite", 5),
    ADMIN_EMAIL_ROUTE: ("admin-email-change", 5),
    REDEEM_EMAIL_ROUTE: ("redeem-email-change", 5),
    ("POST", "/api/v1/shares"): ("share-create",10),
    ("POST", "/api/v1/shares/preview"): ("share-preview",30),
    ("POST", "/api/v1/shares/open"): ("share-open",30),
    ("POST", "/api/v1/shares/export"): ("share-export",10),
    ("POST", "/api/v1/shares/manage"): ("share-manage",20),
    ("POST", "/api/v1/audit/export"): ("audit-export",10),
    ("POST", "/api/v1/audit/client-export"): ("audit-client-export",20),
    ("POST", "/api/v1/budgets/preview" ): ("budget-preview", 30),
    ("POST", "/api/v1/budgets/commit" ): ("budget-commit", 20),
    ("POST", "/api/v1/budgets/csv-preview" ): ("budget-csv-preview", 20),
    ("POST", "/api/v1/budgets/export" ): ("budget-export", 10),
    ("POST", "/api/v1/budgets/restore-preview" ): ("budget-restore-preview", 20),
    ("POST", "/api/v1/budgets/restore" ): ("budget-restore", 10),

    ("POST", "/api/v1/transactions/csv-preview"): ("transaction-csv",20),
    ("POST", "/api/v1/transactions/restore-preview"): ("transaction-restore-preview",20),
    ("POST", "/api/v1/transactions/restore"): ("transaction-restore",10),
    ("POST", "/api/v1/transactions/preview"): ("transaction-preview",30),
    ("POST", "/api/v1/transactions/commit"): ("transaction-commit",20),
    ("POST", "/api/v1/transactions/export"): ("transaction-export",10),
    ("PUT", "/api/v1/review/settings"): ("review-settings",30),
    ("POST", "/api/v1/review/export"): ("review-export",10),
    ("POST", "/api/v1/snapshots"): ("snapshot-create",20),
    ("POST", "/api/v1/snapshots/export"): ("snapshot-export",10),
    ("POST", "/api/v1/simulation/legacy-preview"): ("legacy-preview",30),
    ("POST", "/api/v1/simulation/compile"): ("simulation-compile", 30),
    ("PUT", "/api/v1/spending-plan"): ("spending-write", 30),
    ("POST", "/api/v1/spending-plan/preview"): ("spending-preview", 60),
    ("PUT", "/api/v1/income-plan"): ("income-write", 30),
    ("POST", "/api/v1/income-plan/preview"): ("income-preview", 60),
    ("POST", "/api/v1/planner/validate"): ("planner-validate", 60),
    ("POST", "/api/v1/planner/analyze"): ("planner-analyze", 60),
    ("POST", "/api/v1/planner/quick"): ("planner-quick", 30),
    ("POST", "/api/v1/planner/preview"): ("planner-preview", 30),
    ("POST", "/api/v1/assumptions/validate"): ("assumption-validate", 60),
    ("POST", "/api/v1/workspace/migrate"): ("workspace-migrate", 30),
    ("PUT", "/api/v1/workspace"): ("workspace-write", 30),
    ("POST", "/api/v1/workspace/validate"): ("workspace-validate", 60),
    ("POST", "/api/v1/workspace/merge-journal"): ("workspace-merge", 30),
    ("POST", "/api/v1/workspace/export"): ("workspace-export", 10),
    ("POST", "/api/v1/workspace/raw"): ("workspace-raw", 10),
    ("POST", "/api/v1/workspace/restore"): ("workspace-restore", 10),
    ("POST", "/api/v1/forecasts"): ("forecast-submit", 20),
    ("POST", "/api/v1/tax/evaluate"): ("tax-evaluate", 60),
    ("POST", "/api/profile"): ("vault-write", 30),
    ("PUT", "/api/profile"): ("vault-write", 30),
    ("DELETE", "/api/profile"): ("vault-delete", 10),
}


def hosted_path(path: str) -> bool:
    return path == "/api/profile" or path.startswith("/api/v1/")


class HostedBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not hosted_path(scope["path"]):
            return await self.app(scope, receive, send)

        owner = None

        async def send_private(message):
            if message["type"] == "http.response.start":
                if 200 <= message["status"] < 300 and owner is not None and (scope["path"].endswith("/export") or scope["path"] == "/api/v1/workspace/raw"):
                    await run_in_threadpool(export_audit, cfg, owner)
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "private, no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Robots-Tag"] = "noindex, nofollow"
                headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            await send(message)

        cfg = hosted_config()
        if cfg is None:
            return await JSONResponse({"detail": "계정 서버가 설정되지 않았습니다."}, status_code=503)(scope, receive, send_private)
        if scope["method"] == "GET" and scope["path"].endswith("/export"):
            try:
                owner = await run_in_threadpool(current_owner, Request(scope), cfg)
                await run_in_threadpool(owner_limit, cfg, owner, "read-export", 10)
            except HTTPException as error:
                return await JSONResponse({"detail":error.detail},status_code=error.status_code,headers=error.headers)(scope,receive,send_private)
        if scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            headers = Headers(scope=scope)
            action = "profile" if scope["path"] == "/api/profile" else "hosted"
            if (headers.getlist("origin") != [cfg.origin] or headers.getlist("x-wealthlens") != [action]
                    or headers.getlist("content-type") != ["application/json"]):
                return await JSONResponse({"detail": "쓰기 요청을 확인할 수 없습니다."}, status_code=403)(scope, receive, send_private)
            route = (scope["method"], scope["path"])
            if scope["path"].startswith("/api/v1/shares/") and scope["method"] in ("DELETE","PATCH"):
                route = ("POST", "/api/v1/shares/manage")
            if scope["method"]=="POST" and ((scope["path"].startswith("/api/v1/simulation/jobs/") and scope["path"].endswith("/variant")) or scope["path"]=="/api/v1/simulation/legacy-replay"):
                route=("POST","/api/v1/forecasts")
            if route not in PUBLIC_MUTATIONS:
                try:
                    owner = await run_in_threadpool(current_owner, Request(scope), cfg)
                    if route in ADMIN_ROUTES and not cfg.can_issue_invites(owner):
                        raise HTTPException(403, ADMIN_ROUTES[route])
                    if route in OWNER_QUOTAS:
                        quota, maximum = OWNER_QUOTAS[route]
                        if route in ADMIN_ROUTES and mfa_required():
                            quota, maximum = "admin-totp-issue", 5
                        await run_in_threadpool(owner_limit, cfg, owner, quota, maximum)
                except HTTPException as error:
                    return await JSONResponse({"detail": error.detail}, status_code=error.status_code,
                                               headers=error.headers)(scope, receive, send_private)
            data = bytearray()
            maximum = LEDGER_BODY_LIMIT if (scope["method"], scope["path"]) in {
                ("POST", "/api/v1/budgets/preview"),
                ("POST", "/api/v1/budgets/commit"),
                ("POST", "/api/v1/budgets/csv-preview"),
                ("POST", "/api/v1/budgets/export"),
                ("POST", "/api/v1/transactions/csv-preview"),
                ("POST", "/api/v1/transactions/export"),
                ("POST", "/api/v1/transactions/preview"),
                ("POST", "/api/v1/transactions/commit"),
                ("POST", "/api/v1/workspace/migrate"),
                ("POST", "/api/v1/planner/preview"),
                ("POST", "/api/v1/planner/analyze"),
                ("POST", "/api/v1/planner/validate"),
                ("PUT", "/api/v1/workspace"), ("POST", "/api/v1/workspace/export"), ("POST", "/api/v1/workspace/validate"), ("POST", "/api/v1/workspace/merge-journal"),
            } else DEFAULT_BODY_LIMIT
            if route == ("POST", "/api/v1/forecasts"):
                maximum = 1024 * 1024  # Bounded 720-month v2 cells, same authenticated quota.
            bounded_auth = route in PUBLIC_MUTATIONS or route in PRIVILEGED_AUTH_ROUTES
            if bounded_auth:
                maximum = 4096 if route in PRIVILEGED_AUTH_ROUTES else AUTH_BODY_LIMIT
            try:
                async with asyncio.timeout(BODY_TIMEOUT_SECONDS if bounded_auth else AUTHENTICATED_BODY_TIMEOUT_SECONDS):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(data) + len(chunk) > maximum:
                            current = len(data) + len(chunk)
                            return await JSONResponse({"detail": f"요청 본문이 너무 큽니다. 현재 수신 {current:,}B / 허용 {maximum:,}B",
                                                       "limit_bytes": maximum, "received_bytes": current}, status_code=413)(scope, receive, send_private)
                        data.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except TimeoutError:
                return await JSONResponse({"detail": "요청 본문 수신 시간이 초과됐습니다."}, status_code=408)(scope, receive, send_private)

            pending = bytes(data)

            async def replay():
                nonlocal pending
                if pending is not None:
                    body, pending = pending, None
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, send_private)
        return await self.app(scope, receive, send_private)


def export_audit(cfg, owner):
    from .security_audit import record
    with cfg.connect() as db:
        record(db, owner, "data_export")
