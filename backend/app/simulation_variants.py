"""Owner-only immutable variants. A single explicit setting changes per saved-source copy."""

from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import Field
from .hosted_auth import Owner, Config, Input
from .forecast_jobs import forecast_adapter, enqueue
from .simulation_model import CellForecast
from .simulation_compile import CompileRequest, compile_plan
from .income_plan import IncomePlan
from .spending_plan import SpendingPlan
from .ledger_v2 import WorkspaceV2
from .tax_rules import RuleAdapter
from .forecast import Forecast

router = APIRouter(prefix="/api/v1/simulation")


class Variant(Input):
    change: Literal[
        "clone",
        "return",
        "saving",
        "inflation",
        "end_age",
        "national_start",
        "national_benefit",
        "guardrail",
        "student_t",
        "crisis_correlation",
    ]
    value: Annotated[
        int, Field(strict=True, ge=-100_000_000_000, le=100_000_000_000)
    ] = 0


def _apply_direct(p, changes):
    delta = changes.get("return", 0)
    for market in p.markets:
        market.annual_return_bps += delta
    saving = changes.get("saving", 0)
    if saving:
        active = [f for f in p.flows if sum(f.contributions.values()) > 0]
        if not active:
            raise HTTPException(
                422, "적립 입력 없음: 기존 양수 적립월을 먼저 설정하세요."
            )
        for flow in active:
            total = sum(flow.contributions.values())
            target = total + saving
            if target < 0:
                raise HTTPException(
                    422, "적립액0원 하한을 넘습니다. 변화액을 줄이세요."
                )
            # Preserve the existing allocation without applying a total delta to one small cell.
            allocation = {
                key: amount * target // total
                for key, amount in flow.contributions.items()
            }
            first = next(
                key for key, amount in flow.contributions.items() if amount > 0
            )
            allocation[first] += target - sum(allocation.values())
            flow.contributions = allocation
    factor = changes.get("national_factor_bps", 10000)
    if factor != 10000:
        found = False
        for flow in p.flows:
            current = flow.income_components.get("national", 0)
            if not current:
                continue
            found = True
            owners = [
                key for key in flow.income_owner_components if key.endswith(":national")
            ]
            for key in owners:
                flow.income_owner_components[key] = round(
                    flow.income_owner_components[key] * factor / 10000
                )
            new = (
                sum(flow.income_owner_components[key] for key in owners)
                if owners
                else round(current * factor / 10000)
            )
            flow.income_components["national"] = new
            flow.income_krw += new - current
        if not found:
            raise HTTPException(422, "국민연금 유입 입력 없음")
    return p


def _source_build(original, changes):
    snapshot = original.provenance.source_snapshot
    required = ["ledger", "spending_plan", "original_household", "compile_request"]
    if any(k not in snapshot for k in required):
        raise HTTPException(
            422, "원본 입력 없음: P1/P2/P3에서 새 셀 입력을 만들어 비교하세요."
        )
    book = WorkspaceV2.model_validate(snapshot["ledger"])
    h = IncomePlan.model_validate(snapshot["original_household"])
    spending = SpendingPlan.model_validate(snapshot["spending_plan"])
    settings = CompileRequest.model_validate(snapshot["compile_request"])
    rules = [
        RuleAdapter.validate_python(r) for r in snapshot.get("income_rule_snapshot", [])
    ]
    inflation = changes.get("inflation", 0)
    if inflation:
        base = (
            spending.inflation_override_bps
            if spending.inflation_override_bps is not None
            else spending.assumption_set.inflation_bps
        )
        if not 0 <= base + inflation <= 1000:
            raise HTTPException(422, "유효 물가 범위를 넘습니다.")
        spending.inflation_override_bps = base + inflation
    if "end_age" in changes:
        settings.end_age = changes["end_age"]
    shift = changes.get("national_start", 0)
    if shift:
        streams = [s for s in h.streams if s.enabled and s.kind == "national"]
        if not streams:
            raise HTTPException(422, "국민연금 입력 없음")
        for stream in streams:
            if stream.amount_basis == "normal_start":
                raise HTTPException(
                    422,
                    "정상개시 기준액은 개시 변경 시 조기·연기 금액도 달라집니다. 일정만 비교하려면 선택 개시 시점 조회 월액(selected_start)을 명시하세요.",
                )
            if stream.start_age is None:
                raise HTTPException(422, "국민연금 개시 나이 입력 없음")
            stream.start_age += shift
        h = IncomePlan.model_validate(h.model_dump(mode="json"))
    settings.tax = original.tax
    result = compile_plan(settings, book, h, spending, rules=rules, engine_version=original.engine_version)
    result.engine_version = original.engine_version
    for field in (
        "seed",
        "paths",
        "strategy",
        "user_order",
        "rebalance",
        "band_absolute_bps",
        "band_relative_bps",
        "allow_early_deposit",
        "early_deposit_cost_bps",
        "contribution_funding",
        "returns_include_fees",
        "tax",
        "stress",
        "guardrail",
    ):
        setattr(result, field, getattr(original.model_copy(deep=True), field))
    result.provenance.source_snapshot = original.model_copy(
        deep=True
    ).provenance.source_snapshot
    result.scenario_changes = dict(changes)
    return _apply_direct(result, changes)


def variant_plan(original, request):
    p = original.model_copy(deep=True)
    change, value = request.change, request.value
    if not isinstance(p, CellForecast):
        raise HTTPException(422, "v1은 호환 미리보기에서 원본 엔진으로 재생하세요.")
    if p.engine_version < 5 and change in (
        "guardrail",
        "student_t",
        "crisis_correlation",
    ):
        raise HTTPException(422, "이 스트레스/가드레일은 엔진5 원본에서 실행하세요.")
    ranges = {
        "return": (-1000, 1000),
        "saving": (-1000000, 1000000),
        "inflation": (-1000, 1000),
        "national_start": (-5, 5),
        "national_benefit": (-10000, 10000),
    }
    if change in ranges and not ranges[change][0] <= value <= ranges[change][1]:
        raise HTTPException(422, "변화액 범위를 확인하세요.")
    if change == "end_age" and value not in (90, 95, 100):
        raise HTTPException(422, "종료 나이는90/95/100세 중 선택하세요.")
    if change == "guardrail":
        if value not in (0, 1):
            raise HTTPException(422, "가드레일 토글은0/1이어야 합니다.")
        p.guardrail.enabled = bool(value)
    elif change in ("student_t", "crisis_correlation"):
        p.stress.mode = change
    elif change != "clone":
        has_source = all(
            k in p.provenance.source_snapshot
            for k in [
                "ledger",
                "spending_plan",
                "original_household",
                "compile_request",
            ]
        )
        if has_source:
            expected = _source_build(p, p.scenario_changes)
            # Manual edits must not disappear under a source-indexed change.
            fields = (
                "as_of",
                "initial_debt_krw",
                "cells",
                "markets",
                "correlations_bps",
                "events",
                "flows",
                "inflation_bps",
                "months",
                "legacy_target_krw",
                "legacy_target_bps",
                "buffer_target_krw",
            )
            before = p.model_dump(mode="json")
            known = expected.model_dump(mode="json")
            if any(before[key] != known[key] for key in fields):
                raise HTTPException(
                    422,
                    "수동 JSON과 원본 재빌드가 다릅니다. P1/P2/P3에서 값을 반영하고 새 기준을 만드세요.",
                )
            changes = dict(p.scenario_changes)
            if change == "end_age":
                changes["end_age"] = value
            elif change == "national_benefit":
                changes["national_factor_bps"] = round(
                    changes.get("national_factor_bps", 10000) * (1 + value / 10000)
                )
            else:
                changes[change] = changes.get(change, 0) + value
            p = _source_build(p, changes)
        elif change in ("return", "saving", "national_benefit"):
            p = _apply_direct(
                p,
                {"national_factor_bps": round((1 + value / 10000) * 10000)}
                if change == "national_benefit"
                else {change: value},
            )
        else:
            raise HTTPException(
                422,
                "원본 입력 없음: 재빌드형 비교를 위해 저장 원본에서 셀 입력을 만드세요.",
            )
    p.provenance.notes.append(
        "비교 변화 "
        + change
        + "="
        + str(value)
        + " · 변수 하나의 조건 차이이며 우열 판정이 아닙니다. 납입은 기존 적립월/재원만 변경하고 선택 개시 조회액은 일정 비교에서 유지합니다."
    )
    return CellForecast.model_validate(p.model_dump(mode="json"))


@router.post("/jobs/{job_id}/variant", status_code=202)
def create_variant(job_id: UUID, data: Variant, owner: Owner, cfg: Config):
    with cfg.connect() as db:
        row = db.execute(
            "SELECT input FROM wealthlens.forecasts WHERE id=%s AND owner_id=%s",
            (job_id, owner),
        ).fetchone()
    if not row:
        raise HTTPException(404, "원본 시나리오를 찾을 수 없습니다.")
    original = forecast_adapter.validate_python(row["input"])
    try:
        result = variant_plan(original, data)
    except ValueError:
        raise HTTPException(422, "변경 후 기간·금액·가정 범위를 확인하세요.") from None
    return enqueue(result, owner, cfg, frozen=True)


class LegacyRequest(Input):
    forecast: Forecast


@router.post("/legacy-preview")
def legacy_preview(data: LegacyRequest, owner: Owner):
    # Read-only adapter. No stored v1 document or computation semantics are migrated.
    return {
        "mapping_version": 2,
        "execution_engine_version": 2,
        "strategy": "legacy_proportional",
        "original_input": data.forecast,
        "cells": [
            {
                "asset_class": "custom_sleeve",
                "label": a.label,
                "initial_krw": a.initial_krw,
                "market_key": "custom_sleeve_" + str(i),
                "wrapper": "general",
                "liquidity_lock": "L1",
            }
            for i, a in enumerate(data.forecast.assets)
        ],
        "note": "자유 입력 이름을 실제 자산군으로 추정 매핑하지 않습니다. 원본 v1 입력·엔진으로 재생하여 과거 결과를 보존합니다.",
    }


@router.post("/legacy-replay", status_code=202)
def legacy_replay(data: LegacyRequest, owner: Owner, cfg: Config):
    return enqueue(data.forecast, owner, cfg, frozen=True)
