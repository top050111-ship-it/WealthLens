from typing import Literal

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .db import database_is_ready
from .forecast_jobs import router as forecast_router
from .hosted_auth import Config, router as auth_router
from .hosted_boundary import HostedBoundary, hosted_path
from .hosted_db import hosted_schema_ready
from .hosted_vault import router as vault_router
from .hosted_web import router as web_router
from .tax_rules import router as tax_router
from .workspace import router as workspace_router


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]


app = FastAPI(title="WealthLens API", version="0.1.0")
app.add_middleware(HostedBoundary)
app.include_router(auth_router)
app.include_router(forecast_router)
app.include_router(vault_router)
app.include_router(workspace_router)
app.include_router(tax_router)
app.include_router(web_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if hosted_path(request.url.path):
        if request.url.path == "/api/v1/workspace/validate":
            # Only locations and reasons leave this dry-run endpoint, never inputs or ctx.
            return JSONResponse({"detail": "장부 백업 검증에 실패했습니다.", "errors": [
                {"path": list(item["loc"]), "reason": item["msg"]} for item in error.errors()
            ]}, status_code=422)
        return JSONResponse({"detail": "입력 형식을 확인하세요."}, status_code=422)
    return await request_validation_exception_handler(request, error)


@app.exception_handler(psycopg.Error)
async def database_error(_request: Request, _error: psycopg.Error):
    return JSONResponse({"detail": "저장소에 연결할 수 없습니다."}, status_code=503)


@app.get("/api/health")
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/api/ready", responses={503: {"model": ReadinessResponse}})
def readiness(response: Response) -> ReadinessResponse:
    if not database_is_ready():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="not_ready")
    return ReadinessResponse(status="ready")


@app.get("/api/v1/ready", responses={503: {"model": ReadinessResponse}})
def hosted_readiness(response: Response, config: Config) -> ReadinessResponse:
    try:
        if hosted_schema_ready(config):
            return ReadinessResponse(status="ready")
    except psycopg.Error:
        pass
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="not_ready")
