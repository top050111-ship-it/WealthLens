"""Bound and authenticate browser mutations independently of the Sites proxy."""

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from .hosted_db import hosted_config

# See frontend/src/ledgerBackup.ts and docs/draft-and-size-limits.md.
# Increase only the bounded ledger write/validation routes; other requests stay at 256 KiB.
LEDGER_BODY_LIMIT = 16 * 1024 * 1024
DEFAULT_BODY_LIMIT = 262_144


def hosted_path(path: str) -> bool:
    return path == "/api/profile" or path.startswith("/api/v1/")


class HostedBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not hosted_path(scope["path"]):
            return await self.app(scope, receive, send)

        async def send_private(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "private, no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            await send(message)

        cfg = hosted_config()
        if cfg is None:
            return await JSONResponse({"detail": "계정 서버가 설정되지 않았습니다."}, status_code=503)(scope, receive, send_private)
        if scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            headers = Headers(scope=scope)
            action = "profile" if scope["path"] == "/api/profile" else "hosted"
            if (headers.getlist("origin") != [cfg.origin] or headers.getlist("x-wealthlens") != [action]
                    or headers.getlist("content-type") != ["application/json"]):
                return await JSONResponse({"detail": "쓰기 요청을 확인할 수 없습니다."}, status_code=403)(scope, receive, send_private)
            data = bytearray()
            maximum = LEDGER_BODY_LIMIT if (scope["method"], scope["path"]) in {
                ("PUT", "/api/v1/workspace"), ("POST", "/api/v1/workspace/export"), ("POST", "/api/v1/workspace/validate"), ("POST", "/api/v1/workspace/merge-journal"),
            } else DEFAULT_BODY_LIMIT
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

            pending = bytes(data)

            async def replay():
                nonlocal pending
                if pending is not None:
                    body, pending = pending, None
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, send_private)
        return await self.app(scope, receive, send_private)
