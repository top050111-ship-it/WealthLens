from typing import Literal

from fastapi import FastAPI, Response, status
from pydantic import BaseModel

from .db import database_is_ready


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]


app = FastAPI(title="WealthLens API", version="0.1.0")


@app.get("/api/health")
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/api/ready", responses={503: {"model": ReadinessResponse}})
def readiness(response: Response) -> ReadinessResponse:
    if not database_is_ready():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="not_ready")
    return ReadinessResponse(status="ready")
