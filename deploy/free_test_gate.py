"""Extra owner-only perimeter for a disposable SYNTHETIC preview.
The actual WealthLens invite/password/session and all database authorization remain active.
No new authentication endpoint and no production use.
"""
import base64
import binascii
import os
import secrets
from app.main import app as wealthlens_app

if os.environ.get("WEALTHLENS_TEST_ONLY") != "1":
    raise RuntimeError("Synthetic-only preview must be explicitly enabled")
gate = os.environ.get("WEALTHLENS_TEST_GATE_PASSWORD", "")
if len(gate) < 24:
    raise RuntimeError("Set a unique 24+ character preview gate password")
expected = ("preview:" + gate).encode()

async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        return await wealthlens_app(scope, receive, send)
    if scope["type"] == "websocket":
        return await send({"type": "websocket.close", "code": 1008})
    if scope["type"] != "http":
        return
    # A liveness-only check does not access any private data.
    if scope["method"] == "GET" and scope["path"] == "/api/health":
        return await wealthlens_app(scope, receive, send)
    headers = scope.get("headers", ())
    candidates = [v for k, v in headers if k.lower() == b"authorization"]
    try:
        raw = candidates[0] if len(candidates) == 1 else b""
        provided = base64.b64decode(raw[6:], validate=True) if raw[:6].lower() == b"basic " else b""
    except (ValueError, binascii.Error):
        provided = b""
    if not secrets.compare_digest(provided, expected):
        await send({"type": "http.response.start", "status": 401, "headers": [
            (b"www-authenticate", b'Basic realm="WealthLens synthetic preview"'),
            (b"cache-control", b"no-store"), (b"content-type", b"text/plain; charset=utf-8"),
        ]})
        return await send({"type": "http.response.body", "body": b"Private synthetic preview"})
    # Do not hand the outer credential to the application or its diagnostics.
    clean = {**scope, "headers": [(k,v) for k,v in headers if k.lower() != b"authorization"]}
    return await wealthlens_app(clean, receive, send)
