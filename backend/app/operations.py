"""Response headers and minimal, credential-free operational error records (not an audit log)."""
import json
import logging
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from .hosted_db import hosted_config

logger = logging.getLogger("wealthlens")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        fields = {"event": record.getMessage(), "level": record.levelname}
        for name in ("error_type", "route", "failure_reason", "rule_index", "reason", "rejected_count"):
            if hasattr(record, name):
                fields[name] = getattr(record, name)
        return json.dumps(fields, ensure_ascii=False)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.handlers = [handler]
logger.propagate = True
logger.setLevel(logging.INFO)


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started, finished = False, False

        async def secure_send(message):
            nonlocal started, finished
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
                headers["X-Content-Type-Options"] = "nosniff"
                cfg = hosted_config()
                if cfg and cfg.secure_cookie:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                finished = True
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, secure_send)
        except Exception as error:
            route = getattr(scope.get("route"), "path", "unmatched")
            logger.error("request_failed", extra={"error_type": type(error).__name__, "route": route})
            if not started:
                # Config errors may have caused secure_send to fail; avoid reading it again.
                await JSONResponse({"detail": "요청을 처리하지 못했습니다. 잠시 뒤 다시 시도하세요."}, status_code=500)(scope, receive, send)
            elif not finished:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
