"""Extra owner-only perimeter for a disposable SYNTHETIC preview.

Browser navigation uses a first-party form and a short-lived signed HTTPS-only
cookie; explicit HTTP Basic remains available to API smoke tests. The actual
WealthLens invitation/password/session and database authorization stay active.
"""
import asyncio
import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from app.main import app as wealthlens_app

if os.environ.get("WEALTHLENS_TEST_ONLY") != "1":
    raise RuntimeError("Synthetic-only preview must be explicitly enabled")
gate = os.environ.get("WEALTHLENS_TEST_GATE_PASSWORD", "")
if not 24 <= len(gate) <= 256:
    raise RuntimeError("Set a unique 24–256 character preview gate password")
origin = os.environ.get("WEALTHLENS_HOSTED_ORIGIN", "")
if not origin.startswith("https://") or not origin.endswith(".onrender.com"):
    raise RuntimeError("Use the exact HTTPS preview origin")

expected = ("preview:" + gate).encode()
key = hmac.new(gate.encode(), b"WealthLens preview gate cookie v1", hashlib.sha256).digest()
COOKIE = b"__Host-wealthlens_preview_gate"
ACCESS_PATH = "/__preview_access"
TTL = 8 * 60 * 60
MAX_FORM = 1024
FORM_READ_SECONDS = 3
MAX_AUTHORIZATION = 4096
base_headers = [
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"strict-transport-security", b"max-age=31536000"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"x-robots-tag", b"noindex, nofollow, noarchive"),
]


def sign(payload):
    return hmac.new(key, payload, hashlib.sha256).hexdigest().encode()


def session_token():
    payload = f"{int(time.time()) + TTL}.{secrets.token_urlsafe(24)}".encode()
    return payload + b"." + sign(payload)


def cookie_valid(headers):
    values = [part.strip().partition(b"=")[2]
              for name, value in headers if name.lower() == b"cookie"
              for part in value.split(b";")
              if part.strip().partition(b"=")[0] == COOKIE]
    if len(values) != 1 or len(values[0]) > 128:
        return False
    token = values[0]
    if not re.fullmatch(rb"\d{1,12}\.[A-Za-z0-9_-]{32}\.[a-f0-9]{64}", token):
        return False
    expiry, nonce, supplied = token.split(b".")
    if not hmac.compare_digest(supplied, sign(expiry + b"." + nonce)):
        return False
    now = int(time.time())
    return now < int(expiry) <= now + TTL


def basic_valid(headers):
    candidates = [v for k, v in headers if k.lower() == b"authorization"]
    try:
        raw = candidates[0] if len(candidates) == 1 else b""
        provided = base64.b64decode(raw[6:], validate=True) if len(raw) <= MAX_AUTHORIZATION and raw[:6].lower() == b"basic " else b""
    except (ValueError, binascii.Error):
        provided = b""
    return secrets.compare_digest(provided, expected)


def headers_values(headers, name):
    return [v for k, v in headers if k.lower() == name]


def same_origin_form(headers):
    origins = headers_values(headers, b"origin")
    if origins:
        return origins == [origin.encode()]
    referers = headers_values(headers, b"referer")
    if len(referers) != 1:
        return False
    try:
        ref = urlsplit(referers[0].decode("ascii"))
        return f"{ref.scheme}://{ref.netloc}" == origin
    except (UnicodeDecodeError, ValueError):
        return False


def clean_headers(headers):
    # Neither perimeter credential is forwarded to the app or its diagnostics.
    clean = []
    for k, v in headers:
        if k.lower() == b"authorization":
            continue
        if k.lower() == b"cookie":
            parts = [p.strip() for p in v.split(b";")
                     if p.strip().partition(b"=")[0] != COOKIE]
            if not parts:
                continue
            v = b"; ".join(parts)
        clean.append((k, v))
    return clean


async def response(send, status, body=b"", headers=()):
    await send({"type": "http.response.start", "status": status, "headers": [*base_headers, *headers]})
    await send({"type": "http.response.body", "body": body})


async def form(send, *, error=False, status=200):
    message = '<p role="alert">접근 암호를 확인한 뒤 다시 입력하세요. / Check the access password and try again.</p>' if error else ""
    html = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>WealthLens · 테스트 접근</title><style>
body{background:#f1f5f9;color:#17243c;font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:95vh;margin:0}
main{width:min(88vw,460px);box-sizing:border-box;background:white;padding:32px;border:1px solid #cbd5e1;border-radius:16px}h1{font-size:24px}
p{line-height:1.6}label{display:block;margin-top:1rem}input,button{box-sizing:border-box;width:100%;font:inherit;padding:12px;border-radius:8px;margin:8px 0;border:1px solid #94a3b8}button{background:#2858e5;color:white;border:none;cursor:pointer}
[role=alert]{color:#ae1824}</style><main><h1>WealthLens · 테스트 접근</h1>
<p>1단계: 사이트 공통 접근 암호를 입력하세요.<br>2단계: 개인 WealthLens 계정으로 로그인하세요.</p>
<p>Private synthetic preview only. 실제 재무정보를 입력하지 마세요.</p>""" + message + """
<form action="/__preview_access" method="post"><label for="pw">사이트 접근 암호 / Access password</label>
<input id="pw" name="password" type="password" autocomplete="current-password" required maxlength="256"><button type="submit">접속 / Continue</button></form><small data-origin="WL-ORIGIN-TOP050111-20261222-7F3B9C">WealthLens · © 2026 @top050111-ship-it · <a href="https://github.com/top050111-ship-it/WealthLens" rel="noreferrer">원본 / Source</a> · <a href="https://github.com/top050111-ship-it/WealthLens/blob/main/LICENSE" rel="noreferrer">AGPL-3.0</a></small></main></html>"""
    await response(send, status, html.encode(), [
        (b"content-type", b"text/html; charset=utf-8"),
        (b"content-security-policy", b"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
        (b"x-frame-options", b"DENY"),
    ])


async def redirect_authenticated(send):
    cookie = COOKIE + b"=" + session_token() + b"; Path=/; Max-Age=" + str(TTL).encode() + b"; Secure; HttpOnly; SameSite=Strict"
    return await response(send, 303, headers=[(b"location", b"/"), (b"set-cookie", cookie)])


async def access(scope, receive, send, headers):
    if scope["method"] == "GET":
        if cookie_valid(headers):
            return await response(send, 303, headers=[(b"location", b"/")])
        if basic_valid(headers):
            return await redirect_authenticated(send)
        return await form(send)
    if scope["method"] != "POST":
        return await response(send, 405, headers=[(b"allow", b"GET, POST")])
    if not same_origin_form(headers):
        return await form(send, error=True, status=403)
    content_types = headers_values(headers, b"content-type")
    if len(content_types) != 1 or content_types[0].split(b";", 1)[0].strip().lower() != b"application/x-www-form-urlencoded":
        return await response(send, 415)
    lengths = headers_values(headers, b"content-length")
    declared = None
    if lengths:
        if len(lengths) != 1 or not re.fullmatch(rb"[0-9]{1,10}", lengths[0]):
            return await response(send, 400)
        declared = int(lengths[0])
        if declared > MAX_FORM:
            return await response(send, 413)
    body = bytearray()
    try:
        async with asyncio.timeout(FORM_READ_SECONDS):
            while True:
                event = await receive()
                if event["type"] != "http.request":
                    return await response(send, 400)
                chunk = event.get("body", b"")
                if len(chunk) > MAX_FORM - len(body):
                    return await response(send, 413)
                body.extend(chunk)
                if not event.get("more_body"):
                    break
    except TimeoutError:
        return await response(send, 408)
    if declared is not None and len(body) != declared:
        return await response(send, 400)
    try:
        fields = parse_qs(body.decode("utf-8"), strict_parsing=True, keep_blank_values=True, max_num_fields=2)
        pw = fields["password"]
        if set(fields) != {"password"} or len(pw) != 1 or len(pw[0]) > 256:
            raise ValueError
        valid = secrets.compare_digest(pw[0].encode(), gate.encode())
    except (KeyError, UnicodeDecodeError, ValueError):
        valid = False
    if not valid:
        return await form(send, error=True, status=401)
    return await redirect_authenticated(send)


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        return await wealthlens_app(scope, receive, send)
    if scope["type"] == "websocket":
        return await send({"type": "websocket.close", "code": 1008})
    if scope["type"] != "http":
        return
    if scope["method"] == "GET" and scope["path"] == "/api/health":
        return await wealthlens_app(scope, receive, send)
    headers = scope.get("headers", ())
    if scope["path"] == ACCESS_PATH:
        return await access(scope, receive, send, headers)
    cookie_ok, basic_ok = cookie_valid(headers), basic_valid(headers)
    html_navigation = scope["method"] == "GET" and any(b"text/html" in val for val in headers_values(headers, b"accept"))
    # A browser with a cached top-level Basic credential still needs a cookie
    # for embedded-browser AJAX; upgrade it through the gate route.
    if html_navigation and basic_ok and not cookie_ok:
        return await response(send, 303, headers=[(b"location", ACCESS_PATH.encode())])
    if not (cookie_ok or basic_ok):
        # The browser must not generate a Basic-auth popup on AJAX requests.
        # HTML navigation gets only the standalone gate form, never app data.
        if html_navigation:
            return await response(send, 303, headers=[(b"location", ACCESS_PATH.encode())])
        if headers_values(headers, b"x-wealthlens"):
            return await response(send, 403,
                                  '{"detail":"사이트 접근 인증이 만료됐습니다. 페이지를 새로고침하세요."}'.encode(),
                                  [(b"content-type", b"application/json; charset=utf-8")])
        return await response(send, 401, b"Private synthetic preview", [
            (b"www-authenticate", b'Basic realm="WealthLens synthetic preview"'),
            (b"content-type", b"text/plain; charset=utf-8"),
        ])
    async def send_preview(message):
        if message["type"] == "http.response.start":
            existing = list(message.get("headers", ()))
            if not any(name.lower() == b"x-robots-tag" for name, _ in existing):
                existing.append((b"x-robots-tag", b"noindex, nofollow, noarchive"))
            message = {**message, "headers": existing}
        await send(message)
    return await wealthlens_app({**scope, "headers": clean_headers(headers)}, receive, send_preview)
