"""Distribution diagnostics. Attribution describes components, not causal proof."""

import numpy as np
from .simulation_engine_v3 import quantiles


class Diagnostics:
    def __init__(self, plan):
        self.plan = plan
        self.p = plan.paths
        self.years = {}
        self.causes = {}
        self.traces = []
        self.zero = np.zeros(self.p, dtype=bool)
        h = plan.provenance.source_snapshot.get("household") or {}
        person = h.get("self_person") if isinstance(h, dict) else None
        person = person if isinstance(person, dict) else {}
        self.birth = (
            person.get("birth_year")
            if isinstance(person.get("birth_year"), int)
            else None
        )
        self.retire = (
            person.get("retirement_age")
            if isinstance(person.get("retirement_age"), int)
            else None
        )
        original = plan.provenance.source_snapshot.get("original_household") or h
        people = (
            [original.get("self_person"), original.get("spouse")]
            if isinstance(original, dict)
            else []
        )
        self.original_end = max(
            (
                p["birth_year"] + p["end_age"]
                for p in people
                if isinstance(p, dict)
                and isinstance(p.get("birth_year"), int)
                and isinstance(p.get("end_age"), int)
            ),
            default=None,
        )
        self.national_start = next(
            (f.month for f in plan.flows if f.income_components.get("national", 0) > 0),
            None,
        )

    def year(self, month):
        return self.plan.as_of.year + (self.plan.as_of.month - 1 + month - 1) // 12

    def record(self, missing, month, kind, flow=None, actual_spending=None):
        if not np.any(missing > 0.5):
            return
        year = self.year(month)
        self.years.setdefault(year, np.zeros(self.p))
        self.years[year] += missing
        if kind != "spending":
            pieces = {kind: missing}
        else:
            care = flow.spending_components.get("care", 0)
            events = flow.spending_components.get("events", 0)
            if sum(flow.spending_components.values()) != flow.essential_krw:
                care = events = 0
            care = min(flow.essential_krw, care)
            events = min(max(0, flow.essential_krw - care), events)
            total = np.broadcast_to(actual_spending, (self.p,))
            core = np.maximum(0, total - care - events)
            label = (
                "bridge_gap"
                if self.national_start
                and month < self.national_start
                and self.birth is not None
                and year >= self.birth + (self.retire or 0)
                else "longevity_extension"
                if self.original_end is not None and year > self.original_end
                else "living_or_other"
            )
            pieces = {
                label: np.divide(
                    missing * core, total, out=np.zeros(self.p), where=total > 0
                ),
                "care": np.divide(
                    missing * care, total, out=np.zeros(self.p), where=total > 0
                ),
                "events": np.divide(
                    missing * events, total, out=np.zeros(self.p), where=total > 0
                ),
            }
        for cause, values in pieces.items():
            key = (year, cause)
            self.causes.setdefault(key, np.zeros(self.p))
            self.causes[key] += values

    def observe(self, month, net, spendable):
        factor = (1 + self.plan.inflation_bps / 10000) ** (month / 12)
        self.traces.append((month, net.copy(), spendable.copy(), factor))

    def result(self, totals, fail, final_net, guard_saved, guard_events, stress_meta):
        rows = []
        for year, values in sorted(self.years.items()):
            affected = values > 0.5
            parts = {
                cause: quantiles(v)
                for (y, cause), v in self.causes.items()
                if y == year
            }
            rows.append(
                {
                    "year": year,
                    "self_age": None if self.birth is None else year - self.birth,
                    "affected_paths": int(affected.sum()),
                    "all_paths_krw": quantiles(values),
                    "affected_krw": quantiles(values[affected]),
                    "components_krw": parts,
                }
            )
        worst = (
            np.argsort(-totals["shortfall"], kind="stable")[:3]
            if np.any(totals["shortfall"] > 0.5)
            else np.argsort(final_net, kind="stable")[:3]
        )
        examples = [
            {
                "sample_path": int(i),
                "shortfall_krw": round(float(totals["shortfall"][i])),
                "points": [
                    {
                        "month": month,
                        "net_worth_real_krw": round(float(net[i] / factor)),
                        "spendable_real_krw": round(float(spend[i] / factor)),
                    }
                    for month, net, spend, factor in self.traces
                ],
            }
            for i in worst
        ]
        market_income = totals["market_income_return"]
        decomp = {
            "contribution_transfers": quantiles(totals["contributions"]),
            "external_contributions": quantiles(
                totals["contributions"]
                if self.plan.contribution_funding == "external"
                else np.zeros(self.p)
            ),
            "market_price_return": quantiles(totals["market_return"] - market_income),
            "income_return": quantiles(totals["income_return"]),
            "fees": quantiles(totals["fees"]),
            "debt_interest_scheduled_krw": sum(
                f.spending_components.get("debt_interest", 0) for f in self.plan.flows
            ),
        }
        return {
            "shortfall_by_year": rows,
            "shortfall_probability": float(fail.mean()),
            "spendable_zero_probability": float(self.zero.mean()),
            "zero_definition": "시작/월말 지출 가능 잔액0 도달. 지출 충당 실패와 별도이며 자가·보호 버퍼는 제외.",
            "attribution_note": "부족액은 해당 지출 구성 비례로 배분한 설명이며 원인의 인과 효과가 아닙니다. 각 분해 P50의 합은 전체 P50와 다를 수 있습니다.",
            "worst_sample_paths": examples,
            "sample_note": "이 시드의 부족액 큰/종료 잔액 낮은 표본 경로이며 실제 최악이나 역사 재생이 아닙니다.",
            "decomposition": decomp,
            "guardrail": {
                "enabled": self.plan.guardrail.enabled,
                "saved_krw": quantiles(guard_saved),
                "events": guard_events,
                "definition": "보유 투자금융 자산의 현금흐름 전 실질 시장지수 고점 대비 하락 시 선택지출만 조정. 필수/요양/목돈은 유지.",
            },
            "stress": stress_meta,
            "mortality_weighting": {
                "status": "input_data_required",
                "note": "검증 생명표 없음. 결정론90/95/100세와 종료 나이 조건부 Monte Carlo를 표시합니다.",
            },
            "historical_replay": {
                "status": "input_data_required",
                "note": "정렬된 총수익 데이터/출처/선택 구간이 없어 역사 경로를 생성하지 않았습니다.",
            },
        }


class FundingTrace:
    """Disjoint spending sources; a receipt into cash is not counted again as generic cash."""

    def __init__(self, plan):
        self.plan = plan
        self.p = plan.paths
        self.tags = {
            i: {"cash": np.full(self.p, c.initial_krw, dtype=float)}
            for i, c in enumerate(plan.cells)
            if c.asset_class == "cash" and c.wrapper == "general"
        }
        self.spent = {}

    def group(self, i):
        c = self.plan.cells[i]
        return (
            "pension"
            if c.wrapper in ("pension", "irp", "dc")
            else "isa"
            if c.wrapper == "isa"
            else "deposit_maturity"
            if c.deterministic
            else "cash"
            if c.asset_class == "cash"
            else "general_sales"
        )

    def add(self, i, amount, kind):
        if i not in self.tags:
            return
        self.tags[i].setdefault(kind, np.zeros(self.p))
        self.tags[i][kind] += amount

    def take(self, i, gross, net=None, record=False):
        if i not in self.tags:
            if record:
                self.record(self.group(i), net if net is not None else gross)
            return
        total = sum(self.tags[i].values(), np.zeros(self.p))
        for kind, values in self.tags[i].items():
            share = np.divide(
                gross * values, total, out=np.zeros(self.p), where=total > 0
            )
            values -= share
            if record:
                self.record(
                    kind,
                    np.divide(share * net, gross, out=np.zeros(self.p), where=gross > 0)
                    if net is not None
                    else share,
                )

    def record(self, kind, value):
        self.spent.setdefault(kind, np.zeros(self.p))
        self.spent[kind] += value

    def scale(self, balances):
        for i, tags in self.tags.items():
            total = sum(tags.values(), np.zeros(self.p))
            scale = np.divide(
                balances[:, i], total, out=np.zeros(self.p), where=total > 0
            )
            for values in tags.values():
                values *= scale
            # Explicit reconciliation covers newly created cash with no prior origin tag.
            self.add(i, np.where(total <= 0, balances[:, i], 0), "cash")

    def refund(self, balances):
        for i, tags in self.tags.items():
            gap = np.maximum(0, balances[:, i] - sum(tags.values(), np.zeros(self.p)))
            self.add(i, gap, "tax_refund")

    def result(self):
        total = sum(self.spent.values(), np.zeros(self.p))
        return {
            kind: {
                "amount_krw": quantiles(value),
                "mean_share_bps": round(
                    float(
                        np.mean(
                            np.divide(
                                value, total, out=np.zeros(self.p), where=total > 0
                            )
                        )
                    )
                    * 10000
                ),
            }
            for kind, value in self.spent.items()
        }
