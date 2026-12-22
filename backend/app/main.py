import os
from threading import Lock
from time import monotonic
from contextlib import asynccontextmanager
from typing import Literal

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .db import database_is_ready
from .planner import router as planner_router
from .assumptions import router as assumption_router
from .shares import router as shares_router
from .security_audit import router as audit_router
from .budgets import router as budgets_router
from .transactions import router as transactions_router
from .review_report import router as review_router
from .snapshots import router as snapshots_router
from .simulation_variants import router as variants_router
from .simulation_compile import router as simulation_router
from .spending_plan import router as spending_router
from .income_plan import router as income_router
from .forecast_jobs import router as forecast_router
from .hosted_auth import Config, router as auth_router
from .hosted_email_change import router as email_change_router
from .hosted_boundary import HostedBoundary, hosted_path
from .hosted_db import hosted_schema_ready, hosted_config
from .hosted_vault import router as vault_router
from .hosted_web import router as web_router
from .tax_rules import router as tax_router
from .workspace import router as workspace_router
from .operations import SecurityHeaders, logger


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]


@asynccontextmanager
async def lifespan(_app):
    if os.environ.get("WEALTHLENS_HOSTED_DATABASE_URL") or os.environ.get("WEALTHLENS_HOSTED_ORIGIN"):
        if hosted_config() is None:
            raise RuntimeError("유효한 호스팅 Origin과 PostgreSQL 설정이 필요합니다.")
    yield


docs_enabled = os.environ.get("WEALTHLENS_ENABLE_API_DOCS") == "1"
app = FastAPI(title="WealthLens API", version="0.1.0", lifespan=lifespan,
              docs_url="/docs" if docs_enabled else None, redoc_url="/redoc" if docs_enabled else None,
              openapi_url="/openapi.json" if docs_enabled else None)
app.add_middleware(HostedBoundary)
app.add_middleware(SecurityHeaders)
app.include_router(auth_router)
app.include_router(email_change_router)
app.include_router(forecast_router)
app.include_router(vault_router)
app.include_router(workspace_router)
app.include_router(tax_router)
app.include_router(income_router)
app.include_router(spending_router)
app.include_router(simulation_router)
app.include_router(variants_router)
app.include_router(snapshots_router)
app.include_router(review_router)
app.include_router(transactions_router)
app.include_router(budgets_router)
app.include_router(shares_router)
app.include_router(audit_router)
app.include_router(assumption_router)
app.include_router(planner_router)
app.include_router(web_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if hosted_path(request.url.path):
        if request.url.path.startswith("/api/v1/"):
            # Only locations and reasons leave this dry-run endpoint, never inputs or ctx.
            path = request.url.path
            if path == "/api/v1/workspace/validate":
                context = "장부 백업"
            elif path.startswith("/api/v1/workspace"):
                context = "장부 입력"
            elif path.startswith("/api/v1/spending-plan"):
                context = "지출 입력"
            elif path.startswith("/api/v1/income-plan"):
                context = "가구·소득원 입력"
            elif path.startswith("/api/v1/forecasts"):
                context = "전망 입력"
            elif path.startswith("/api/v1/tax/"):
                context = "세제 입력"
            elif path.startswith("/api/v1/auth/"):
                context = "인증 입력"
            else:
                context = "계정 입력"
            return JSONResponse({"detail": context + " 검증에 실패했습니다.", "errors": [
                {"path": list(item["loc"]), "reason": item["msg"]} for item in error.errors()
            ]}, status_code=422)
        return JSONResponse({"detail": "입력 형식을 확인하세요."}, status_code=422)
    return await request_validation_exception_handler(request, error)


@app.exception_handler(psycopg.Error)
async def database_error(_request: Request, _error: psycopg.Error):
    logger.error("database_unavailable", extra={"error_type": type(_error).__name__})
    return JSONResponse({"detail": "저장소에 연결할 수 없습니다."}, status_code=503)


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, error: Exception):
    logger.error("request_failed", extra={"error_type": type(error).__name__})
    return JSONResponse({"detail": "요청을 처리하지 못했습니다. 잠시 뒤 다시 시도하세요."}, status_code=500)


@app.get("/api/health")
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/api/ready", responses={503: {"model": ReadinessResponse}})
def readiness(response: Response) -> ReadinessResponse:
    if not database_is_ready():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="not_ready")
    return ReadinessResponse(status="ready")


READINESS_CACHE_SECONDS = 3
readiness_cache = {}
readiness_lock = Lock()


def cached_hosted_readiness(config):
    with readiness_lock:
        cached = readiness_cache.get(config)
        if cached and monotonic() < cached[0]:
            return cached[1]
        try:
            ready = hosted_schema_ready(config)
        except psycopg.Error:
            ready = False
        if len(readiness_cache) >= 4:
            readiness_cache.clear()
        readiness_cache[config] = (monotonic() + READINESS_CACHE_SECONDS, ready)
        return ready


@app.get("/api/v1/ready", responses={503: {"model": ReadinessResponse}})
def hosted_readiness(response: Response, config: Config) -> ReadinessResponse:
    if cached_hosted_readiness(config):
        return ReadinessResponse(status="ready")
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="not_ready")
