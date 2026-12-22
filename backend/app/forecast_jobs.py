"""Durable, owner-scoped forecast API and worker."""

import argparse
import json
from time import monotonic, sleep
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg import Error
from psycopg.types.json import Jsonb

from .forecast import ENGINE_VERSION, Forecast, ForecastInterrupted, run_forecast
from .simulation_model import CellForecast
from .simulation_tax import attach_rules
from .simulation_engine import run_cells
from pydantic import TypeAdapter
from .hosted_auth import Config, Owner, digest
from .hosted_db import HostedConfig, hosted_config
from .operations import logger as operations_logger

ForecastInput = Forecast | CellForecast
forecast_adapter = TypeAdapter(ForecastInput)

router = APIRouter(prefix="/api/v1/forecasts")
columns = (
    "id, state, submitted_at, input, result, failure_reason, attempt_count, finished_at"
)
logger = operations_logger.getChild("worker")


@router.post("", status_code=202)
def submit(data: ForecastInput, owner: Owner, cfg: Config):
    return enqueue(data, owner, cfg)


def enqueue(data, owner, cfg, frozen=False):
    if isinstance(data, CellForecast) and not frozen:
        data = attach_rules(data)
    document = data.model_dump(mode="json")
    if isinstance(data, CellForecast) and data.engine_version < 5:
        if not document.get("scenario_changes"):
            document.pop("scenario_changes", None)
        document.pop("stress", None)
        document.pop("guardrail", None)
        for flow in document["flows"]:
            flow.pop("extra_saving_krw", None)
    if isinstance(data, CellForecast) and data.engine_version == 3:
        document.pop("tax", None)
        document.pop("returns_include_fees", None)
        document.pop("buffer_target_krw", None)
        for cell in document["cells"]:
            for field in (
                "receipt_start_year",
                "annual_withdrawal_cap_krw",
                "person",
                "owner_birth_year",
                "isa_variant",
                "isa_exemption_used_krw",
                "lifetime_contributed_krw",
                "contribution_credit_bps",
            ):
                cell.pop(field, None)
        for flow in document["flows"]:
            flow.pop("income_owner_components", None)
    key = digest(
        json.dumps(
            [
                data.engine_version
                if isinstance(data, CellForecast)
                else ENGINE_VERSION,
                document,
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    with cfg.connect() as db:
        db.execute(
            "SELECT id FROM wealthlens.accounts WHERE id = %s FOR UPDATE", (owner,)
        )
        existing = db.execute(
            f"SELECT {columns} FROM wealthlens.forecasts WHERE owner_id = %s AND input_key = %s",
            (owner, key),
        ).fetchone()
        if existing and existing["state"] not in ("failed", "cancelled"):
            return {**existing, "cached": existing["state"] == "completed"}
        if existing and (
            existing["failure_reason"] in ("deadline", "validation")
            or (existing["attempt_count"] >= 3 and existing["state"] != "cancelled")
        ):
            raise HTTPException(
                409,
                "같은 입력은 다시 실패할 수 있어 격리했습니다. 입력을 변경하거나 작업 삭제 후 재제출하세요.",
            )
        counts = db.execute(
            """SELECT count(*) AS total, count(*) FILTER (WHERE state IN ('queued','running')) AS pending
               FROM wealthlens.forecasts WHERE owner_id = %s""",
            (owner,),
        ).fetchone()
        if counts["pending"] >= 2 or (not existing and counts["total"] >= 40):
            raise HTTPException(
                429, "대기 중인 전망이나 저장된 전망을 정리한 뒤 다시 시도하세요."
            )
        row = db.execute(
            f"""INSERT INTO wealthlens.forecasts (owner_id, input_key, input) VALUES (%s, %s, %s)
               ON CONFLICT (owner_id, input_key) DO UPDATE SET state = 'queued', submitted_at = now(),
                 attempt_count = CASE WHEN forecasts.state = 'cancelled' THEN 0 ELSE forecasts.attempt_count END,
                 attempt = NULL, lease_until = NULL, result = NULL, failure_reason = NULL, finished_at = NULL RETURNING {columns}""",
            (owner, key, Jsonb(document)),
        ).fetchone()
    return {**row, "cached": False}


@router.get("")
def list_jobs(owner: Owner, cfg: Config):
    with cfg.connect() as db:
        return db.execute(
            """SELECT id, state, submitted_at, failure_reason, attempt_count, input->>'version' AS input_version FROM wealthlens.forecasts
               WHERE owner_id = %s ORDER BY submitted_at DESC LIMIT 40""",
            (owner,),
        ).fetchall()


@router.get("/{job_id}")
def get_job(job_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            f"SELECT {columns} FROM wealthlens.forecasts WHERE id = %s AND owner_id = %s",
            (job_id, owner),
        ).fetchone()
    if not row:
        raise HTTPException(404, "전망 작업을 찾을 수 없습니다.")
    return row


@router.post("/{job_id}/cancel")
def cancel(job_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            f"""UPDATE wealthlens.forecasts SET state = 'cancelled', failure_reason = 'cancelled', finished_at = now(), attempt = NULL, lease_until = NULL
                WHERE id = %s AND owner_id = %s AND state IN ('queued','running') RETURNING {columns}""",
            (job_id, owner),
        ).fetchone()
    if not row:
        raise HTTPException(404, "취소할 전망 작업을 찾을 수 없습니다.")
    return row


@router.delete("/{job_id}", status_code=204)
def delete(job_id: UUID, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "DELETE FROM wealthlens.forecasts WHERE id = %s AND owner_id = %s RETURNING id",
            (job_id, owner),
        ).fetchone()
    if not row:
        raise HTTPException(404, "전망 작업을 찾을 수 없습니다.")


def throttled_active(check, *, clock=monotonic, interval=0.5):
    """Bound remote cancellation round trips while retaining a terminal false result.

    The simulation calls active() at its existing safe checkpoints. A positive
    result is reusable for at most half a second; an unsuccessful probe is
    terminal. The atomic result UPDATE below must still verify the attempt and
    its live lease independently of this cache.
    """
    next_check = float("-inf")
    alive = True

    def active():
        nonlocal next_check, alive
        if alive and clock() >= next_check:
            alive = check()
            next_check = clock() + interval
        return alive

    return active


def run_next(cfg: HostedConfig):
    with cfg.connect() as db:
        db.execute("""UPDATE wealthlens.forecasts SET state = 'failed', failure_reason = 'worker_lost',
                      finished_at = now(), attempt = NULL, lease_until = NULL
                      WHERE state = 'running' AND lease_until <= now() AND attempt_count >= 3""")
        pending = db.execute(
            """UPDATE wealthlens.forecasts SET state = 'running', attempt = gen_random_uuid(),
               attempt_count = attempt_count + 1, failure_reason = NULL,
               lease_until = now() + interval '2 minutes' WHERE id = (
                 SELECT id FROM wealthlens.forecasts WHERE (state = 'queued'
                   OR (state = 'running' AND lease_until <= now())) AND attempt_count < 3
                 ORDER BY submitted_at LIMIT 1 FOR UPDATE SKIP LOCKED
               ) RETURNING id, input, attempt"""
        ).fetchone()
    if not pending:
        return False

    # Reuse one autocommit connection; cancellation checks do not hold a long transaction.
    with cfg.connect() as db:
        db.autocommit = True

        def probe():
            return (
                db.execute(
                    """SELECT id FROM wealthlens.forecasts
                   WHERE id = %s AND attempt = %s AND state = 'running' AND lease_until > now()""",
                    (pending["id"], pending["attempt"]),
                ).fetchone()
                is not None
            )

        active = throttled_active(probe)
        result, reason = None, None
        try:
            plan = forecast_adapter.validate_python(pending["input"])
            result = (
                run_cells(plan, active)
                if isinstance(plan, CellForecast)
                else run_forecast(plan, active)
            )
        except ForecastInterrupted as error:
            reason = (
                str(error) if str(error) in ("deadline", "cancelled") else "cancelled"
            )
        except ValueError:
            reason = "validation"
        except Exception:
            reason = "error"
        if reason:
            logger.warning("forecast_failed", extra={"failure_reason": reason})
        db.execute(
            """UPDATE wealthlens.forecasts SET state = %s, result = %s, failure_reason = %s,
               finished_at = now(), attempt = NULL, lease_until = NULL
               WHERE id = %s AND attempt = %s AND state = 'running' AND lease_until > now()""",
            (
                "completed" if result else "failed",
                Jsonb(result) if result else None,
                reason,
                pending["id"],
                pending["attempt"],
            ),
        )
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Process the WealthLens forecast queue."
    )
    parser.add_argument("--once", action="store_true", help="Check the queue once.")
    args = parser.parse_args()
    cfg = hosted_config()
    if cfg is None:
        parser.error("Set WEALTHLENS_HOSTED_DATABASE_URL and WEALTHLENS_HOSTED_ORIGIN.")
    while True:
        try:
            worked = run_next(cfg)
        except Error:
            if args.once:
                parser.exit(1, "Could not process the forecast queue.\n")
            worked = False
        if args.once:
            return
        if not worked:
            sleep(1)


if __name__ == "__main__":
    main()
