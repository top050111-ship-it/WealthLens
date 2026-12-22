import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .hosted_db import hosted_config

router = APIRouter(include_in_schema=False)
dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
headers = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data:; worker-src 'self'; base-uri 'none'; "
        "object-src 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "private, no-store",
}


@router.get("/demo")
@router.get("/shared")
@router.get("/")
def hosted_index(request: Request):
    index = dist / "index.html"
    if hosted_config() is None and request.url.path != "/demo":
        raise HTTPException(404)
    if not index.is_file():
        raise HTTPException(503, "프런트엔드 빌드를 먼저 실행하세요.")
    html = index.read_text(encoding="utf-8").replace("</head>", '<meta name="wealthlens-mode" content="hosted" /></head>', 1)
    if os.environ.get("WEALTHLENS_TEST_ONLY") == "1":
        html = html.replace("</head>", '<meta name="wealthlens-preview" content="synthetic-only" /></head>', 1)
    private_headers = {**headers, "Referrer-Policy":"no-referrer", "X-Robots-Tag":"noindex, nofollow"} if request.url.path == "/shared" else headers
    if request.url.path == "/shared":
        html=html.replace("</head>",'<meta name="robots" content="noindex,nofollow" /></head>',1)
    return HTMLResponse(html, headers=private_headers)


@router.get("/assets/{name}")
def assets(name: str):
    path = dist / "assets" / name
    if path.parent != dist / "assets" or path.suffix not in {".js", ".css", ".woff2"} or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers=headers)
