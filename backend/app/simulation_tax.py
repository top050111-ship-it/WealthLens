"""Annual tax/insurance book. Only versioned registry data supplies policy numbers."""

from datetime import date
from copy import deepcopy
from fastapi import HTTPException
import numpy as np
from .tax_rules import (
    RuleAdapter,
    InvestmentTaxRule,
    IsaRule,
    PensionRule,
    RetirementRule,
    read_rules,
    retirement_parameters,
)

PENSION = {"pension", "irp", "dc"}


def attach_rules(plan):
    """Bind current operator data at public submission; immutable owner variants reuse stored data."""
    if plan.engine_version < 4:
        return plan
    data = plan.model_dump(mode="json")
    years = {
        plan.as_of.year + (plan.as_of.month - 1 + m) // 12 for m in range(plan.months)
    }
    active = []
    for rule in read_rules():
        if rule.verified_at > date.today():
            continue
        if isinstance(rule, InvestmentTaxRule) and not any(
            c.wrapper == rule.wrapper_type and c.asset_class == rule.asset_class
            for c in plan.cells
        ):
            continue
        if isinstance(rule, IsaRule) and not any(
            c.wrapper == "isa" for c in plan.cells
        ):
            continue
        if isinstance(rule, PensionRule) and not any(
            c.wrapper in PENSION for c in plan.cells
        ):
            continue
        if (
            rule.year in years
            or (isinstance(rule, RetirementRule) or plan.tax.freeze_current_policy)
            and rule.year < min(years)
        ):
            active.append(rule)
    # Preserve only the latest pre-plan year per registry key, alongside exact future years.
    groups = {}
    for r in active:
        if r.year >= min(years):
            continue
        key = (
            r.kind,
            getattr(r, "policy", None),
            getattr(r, "wrapper_type", None),
            getattr(r, "asset_class", None),
        )
        groups[key] = max(groups.get(key, 0), r.year)
    active = [
        r
        for r in active
        if r.year >= min(years)
        or r.year
        == groups[
            (
                r.kind,
                getattr(r, "policy", None),
                getattr(r, "wrapper_type", None),
                getattr(r, "asset_class", None),
            )
        ]
    ]
    if len(active) > 256:
        raise HTTPException(422, "규칙 snapshot이 너무 큽니다. 기간/분류를 줄이세요.")
    data["tax"]["bound_at"] = date.today().isoformat()
    data["tax"]["rule_snapshot"] = [r.model_dump(mode="json") for r in active]
    return type(plan).model_validate(data)


def progressive(amount, params, prefix):
    """Marginal brackets are operator data: <prefix>_rate_le_<won>_bps plus top_rate_bps."""
    keys = []
    for key, value in params.items():
        if key.startswith(prefix + "_rate_le_") and key.endswith("_bps"):
            try:
                keys.append((int(key[len(prefix + "_rate_le_") : -4]), value))
            except ValueError:
                continue
    top = params.get(prefix + "_top_rate_bps")
    if not keys or top is None:
        return None
    previous = 0
    tax = np.zeros_like(amount, dtype=float)
    for ceiling, rate in sorted(keys):
        tax += np.maximum(0, np.minimum(amount, ceiling) - previous) * rate / 10000
        previous = ceiling
    return tax + np.maximum(0, amount - previous) * top / 10000


class TaxBook:
    def __init__(self, plan):
        self.plan = plan
        self.p = plan.paths
        self.n = len(plan.cells)
        self.rules = [RuleAdapter.validate_python(r) for r in plan.tax.rule_snapshot]
        self.years = {}
        self.rows = []
        self.missing = set()
        if not self.rules:
            self.missing.add("catalog_missing")
        self.warnings = []
        self.cumulative_tax = np.zeros(self.p)
        self.cumulative_health = np.zeros(self.p)
        self.cumulative_credit = np.zeros(self.p)
        self.cumulative_unpaid = np.zeros(self.p)
        self.uncredited = {}
        self.retirement = {}
        self.isa_gain = {}
        self.isa_assessed = {}
        self.isa_exempt = {}
        self.contributed = {}
        self.prior_contribution = {}
        self.withdrawal_year = {}
        self.opening_balances = {}
        self.contribution_excess = {}
        self.household = plan.provenance.source_snapshot.get("household") or {}
        if not isinstance(self.household, dict):
            self.missing.add("source_context_invalid")
            self.household = {}
        originals = plan.provenance.source_snapshot.get("income_rule_snapshot") or []
        if not isinstance(originals, list):
            self.missing.add("source_context_invalid")
            originals = []
        for original in originals:
            if original not in plan.tax.rule_snapshot:
                self.missing.add("income_rule_snapshot_unverified")
        if any(f.housing_borrowing_krw for f in plan.flows):
            self.missing.add("housing_finance_cost_not_verified")
        for c in plan.cells:
            key = c.account_id
            if c.initial_krw and c.cost_basis_krw is None:
                self.missing.add("cost_basis_missing:" + c.id)
            if key not in self.uncredited:
                b = c.contribution_basis
                self.uncredited[key] = np.full(
                    self.p, b.uncredited_principal_krw or 0, dtype=float
                )
                self.retirement[key] = np.full(
                    self.p, b.retirement_principal_krw or 0, dtype=float
                )
                self.isa_gain[key] = np.zeros(self.p)
                self.isa_assessed[key] = np.zeros(self.p)
                self.isa_exempt[key] = c.isa_exemption_used_krw
            if (
                c.initial_krw
                and c.exposures
                and c.owner_birth_year is None
                and self.household.get("spouse")
            ):
                self.missing.add("asset_owner_confirmation_missing:" + c.id)
            if (
                c.wrapper in PENSION
                and any(v is None for v in c.contribution_basis.model_dump().values())
                and c.initial_krw
            ):
                self.missing.add("contribution_basis_missing:" + key)
            if (
                c.exposures
                and c.income_yield_bps is None
                and c.monthly_income_krw is None
            ):
                self.missing.add("income_yield_missing:" + c.id)
            if (
                c.annual_fee_bps is None
                and c.initial_krw
                and not plan.returns_include_fees
            ):
                self.missing.add("fees_missing:" + c.id)

    def year(self, month):
        return self.plan.as_of.year + (self.plan.as_of.month - 1 + month - 1) // 12

    def entry(self, year):
        if year not in self.years:
            self.years[year] = {
                "income": np.zeros((self.p, self.n)),
                "gains": np.zeros((self.p, self.n)),
                "private": {},
                "pension_gross": {},
                "retirement": {},
                "contributions": {},
                "withheld": np.zeros(self.p),
                "paid": np.zeros(self.p),
                "health_paid": np.zeros(self.p),
                "external": {},
                "external_by_person": {},
                "unknown": set(),
                "months": set(),
            }
            if year == self.plan.as_of.year:
                if (self.plan.as_of.month, self.plan.as_of.day) != (
                    1,
                    1,
                ) and not self.plan.tax.prior_ytd_confirmed:
                    self.unknown(self.years[year], "prior_year_to_date_missing")
                elif self.plan.tax.prior_ytd_confirmed:
                    e = self.years[year]
                    for i, c in enumerate(self.plan.cells):
                        e["income"][:, i] += self.plan.tax.prior_income_by_cell.get(
                            c.id, 0
                        )
                        e["gains"][:, i] += self.plan.tax.prior_gains_by_cell.get(
                            c.id, 0
                        )
                    for key, value in self.plan.tax.prior_external_by_person.items():
                        if ":" not in key or key.split(":", 1)[0] not in (
                            "self",
                            "spouse",
                        ):
                            self.unknown(e, "prior_income_owner_invalid")
                            continue
                        owner, kind = key.split(":", 1)
                        if kind == "housing":
                            continue
                        e["external_by_person"][key] = value
                        e["external"][kind] = e["external"].get(kind, 0) + value
                    e["withheld"] += self.plan.tax.prior_withheld_krw
                    e["contributions"] = {
                        key: np.full(self.p, value, dtype=float)
                        for key, value in self.plan.tax.contributions_before_start.items()
                        if any(c.account_id == key for c in self.plan.cells)
                    }
        return self.years[year]

    def params(self, policy, year):
        result = retirement_parameters(
            policy,
            year,
            freeze_current=self.plan.tax.freeze_current_policy,
            rules=[
                r
                for r in self.rules
                if r.verified_at <= self.plan.tax.bound_at
                and r.effective_from == date(r.year, 1, 1)
                and r.effective_to == date(r.year, 12, 31)
            ],
        )
        params = result["parameters"]
        if params and any(
            key.endswith("_bps")
            and key != "limit_multiplier_bps"
            and not 0 <= value <= 10000
            for key, value in params.items()
        ):
            return None, {**result, "status": "needs_rule", "parameters": None}
        return params, result

    def rule(self, cls, year, cell=None):
        day = date(year, 12, 31)
        candidates = [
            r
            for r in self.rules
            if isinstance(r, cls)
            and r.verified_at <= self.plan.tax.bound_at
            and r.effective_from == date(year, 1, 1)
            and r.effective_to == day
        ]
        if cls is InvestmentTaxRule:
            candidates = [
                r
                for r in candidates
                if r.wrapper_type == cell.wrapper and r.asset_class == cell.asset_class
            ]
        if len(candidates) != 1 and self.plan.tax.freeze_current_policy:
            prior = [
                r
                for r in self.rules
                if isinstance(r, cls)
                and r.year < year
                and r.verified_at <= self.plan.tax.bound_at
                and r.effective_from == date(r.year, 1, 1)
                and r.effective_to == date(r.year, 12, 31)
                and r.verified_at <= self.plan.tax.bound_at
            ]
            if cls is InvestmentTaxRule:
                prior = [
                    r
                    for r in prior
                    if r.wrapper_type == cell.wrapper
                    and r.asset_class == cell.asset_class
                ]
            if prior:
                latest = max(r.year for r in prior)
                candidates = [r for r in prior if r.year == latest]
        return candidates[0] if len(candidates) == 1 else None

    def unknown(self, entry, reason):
        entry["unknown"].add(reason)
        self.missing.add(reason)

    def income(self, i, amount, month):
        c = self.plan.cells[i]
        year = self.year(month)
        entry = self.entry(year)
        entry["income"][:, i] += amount
        if c.wrapper != "general":
            if c.wrapper not in PENSION | {"isa"} and np.any(amount > 0.5):
                self.unknown(entry, "wrapper_income_rule:" + c.wrapper)
            return np.zeros(self.p)
        rule = self.rule(InvestmentTaxRule, year, c)
        if rule is None:
            if np.any(amount > 0.5):
                self.unknown(entry, "income_tax_rule:" + c.id + ":" + str(year))
            return np.zeros(self.p)
        tax = np.floor(np.maximum(0, amount) * rule.income_tax_bps / 10000 + 0.5)
        entry["withheld"] += tax
        self.cumulative_tax += tax
        return tax

    def sale(self, i, gross, gain, fee, month, withdrawal=True):
        if not np.any(gross > 0.5):
            return
        c = self.plan.cells[i]
        year = self.year(month)
        entry = self.entry(year)
        if c.wrapper == "general":
            entry["gains"][:, i] += gain - fee
            if c.cost_basis_krw is None and np.any(gross > 0.5):
                self.unknown(entry, "cost_basis_missing:" + c.id)
        elif withdrawal and c.wrapper == "isa":
            self.isa_gain[c.account_id] += gain - fee
            if c.cost_basis_krw is None:
                self.unknown(entry, "cost_basis_missing:" + c.id)
        elif withdrawal and c.wrapper in PENSION:
            key = c.account_id
            entry["pension_gross"].setdefault(key, np.zeros(self.p))
            entry["pension_gross"][key] += gross
            free = np.minimum(gross, self.uncredited[key])
            self.uncredited[key] -= free
            retire = np.minimum(np.maximum(0, gross - free), self.retirement[key])
            self.retirement[key] -= retire
            private = np.maximum(0, gross - free - retire)
            entry["private"].setdefault(key, np.zeros(self.p))
            entry["private"][key] += private
            entry["retirement"].setdefault(key, np.zeros(self.p))
            entry["retirement"][key] += retire

        elif withdrawal and c.wrapper not in PENSION | {"isa", "general"}:
            self.unknown(entry, "wrapper_withdrawal_rule:" + c.wrapper)

    def external(self, flow, month):
        entry = self.entry(self.year(month))
        classified = sum(
            value for kind, value in flow.income_components.items() if kind != "housing"
        )
        if classified != flow.income_krw:
            self.unknown(entry, "income_components_incomplete:" + str(self.year(month)))
        if flow.income_components.get("housing", 0) != flow.housing_borrowing_krw:
            self.unknown(
                entry,
                "housing_borrowing_components_incomplete:" + str(self.year(month)),
            )
        if flow.income_owner_components:
            by_kind = {}
            for key, value in flow.income_owner_components.items():
                owner, kind = key.split(":", 1) if ":" in key else ("unknown", key)
                if owner not in ("self", "spouse"):
                    self.unknown(entry, "income_owner_components_invalid")
                by_kind[kind] = by_kind.get(kind, 0) + value
            if any(
                by_kind.get(kind, 0) != value
                for kind, value in flow.income_components.items()
            ) or any(
                kind not in flow.income_components and value
                for kind, value in by_kind.items()
            ):
                self.unknown(entry, "income_owner_components_mismatch")
        entry["months"].add(month)
        for key, amount in flow.income_owner_components.items():
            if not key.endswith(":housing"):
                entry["external_by_person"][key] = (
                    entry["external_by_person"].get(key, 0) + amount
                )
        for kind, amount in flow.income_components.items():
            if kind == "housing":
                continue
            entry["external"][kind] = entry["external"].get(kind, 0) + amount

    def contribute(self, i, amount, month):
        c = self.plan.cells[i]
        entry = self.entry(self.year(month))
        key = c.account_id
        entry["contributions"].setdefault(key, np.zeros(self.p))
        entry["contributions"][key] += amount
        if c.wrapper in PENSION | {"isa"}:
            year = self.year(month)
            group = c.account_id if c.wrapper == "isa" else "pension:" + c.person
            cache = (year, group)
            if cache in self.contributed:
                self.contributed[cache] += amount
        if c.wrapper in PENSION:
            if c.contribution_credit_bps is None:
                if np.any(amount > 0.5):
                    self.unknown(entry, "contribution_credit_basis:" + key)
            else:
                self.uncredited[key] += amount * (1 - c.contribution_credit_bps / 10000)

    def cap(self, amounts, month, contract=False):
        """Keep excess in funding cash. Unknown historical/operative limits are never asserted."""
        result = {}
        reserved = {}
        year = self.year(month)
        entry = self.entry(year)
        for ident, value in amounts.items():
            i = next(i for i, c in enumerate(self.plan.cells) if c.id == ident)
            c = self.plan.cells[i]
            key = c.account_id
            amount = np.broadcast_to(value, (self.p,)).astype(float).copy()
            if c.wrapper not in PENSION | {"isa"}:
                result[ident] = amount
                continue
            rule = self.rule(IsaRule if c.wrapper == "isa" else PensionRule, year)
            before = self.plan.tax.contributions_before_start.get(key)
            if rule is None or (
                year == self.plan.as_of.year
                and (self.plan.as_of.month, self.plan.as_of.day) != (1, 1)
                and before is None
                and not self.plan.tax.prior_ytd_confirmed
            ):
                self.unknown(
                    entry, "contribution_limit_not_applied:" + key + ":" + str(year)
                )
                result[ident] = amount
                continue
            group = key if c.wrapper == "isa" else "pension:" + c.person
            cache = (year, group)
            if cache not in self.contributed:
                members = (
                    {
                        x.account_id
                        for x in self.plan.cells
                        if x.wrapper in PENSION and x.person == c.person
                    }
                    if c.wrapper in PENSION
                    else {key}
                )
                history = (
                    sum(
                        self.plan.tax.contributions_before_start.get(k, 0)
                        for k in members
                    )
                    if year == self.plan.as_of.year
                    else 0
                )
                self.contributed[cache] = np.full(self.p, history, dtype=float)
                self.prior_contribution[cache] = history
            used = self.contributed[cache]
            reserve = reserved.setdefault(cache, np.zeros(self.p))
            annual = (
                rule.annual_limit_krw
                if c.wrapper == "isa"
                else rule.contribution_limit_krw
            )
            available = np.maximum(0, annual - used - reserve)
            if c.wrapper == "isa":
                if c.lifetime_contributed_krw is None:
                    self.unknown(entry, "isa_lifetime_limit_not_applied:" + key)
                else:
                    all_years = sum(
                        (
                            v - self.prior_contribution.get((y, k), 0)
                            for (y, k), v in self.contributed.items()
                            if k == group
                        ),
                        np.zeros(self.p),
                    )
                    available = np.minimum(
                        available,
                        np.maximum(
                            0,
                            rule.lifetime_limit_krw
                            - c.lifetime_contributed_krw
                            - all_years
                            - reserve,
                        ),
                    )
            requested = amount.copy()
            amount = np.minimum(amount, available)
            excess = np.maximum(0, requested - amount)
            if np.any(excess > 0.5):
                excess_key = (year, key)
                self.contribution_excess.setdefault(excess_key, np.zeros(self.p))
                self.contribution_excess[excess_key] += excess
                if contract:
                    self.unknown(entry, "contract_contribution_limit_conflict:" + key)
            reserved[cache] += amount
            result[ident] = amount
        return result

    def private_tax(self, entry, year):
        tax = np.zeros(self.p)
        by_person = {p: np.zeros(self.p) for p in ("self", "spouse")}
        private_by_person = {
            person: sum(
                (
                    v
                    for key, v in entry["private"].items()
                    if next(c for c in self.plan.cells if c.account_id == key).person
                    == person
                ),
                np.zeros(self.p),
            )
            for person in ("self", "spouse")
        }
        crossings = []
        for key, value in entry["private"].items():
            c = next(c for c in self.plan.cells if c.account_id == key)
            params, meta = self.params(
                "personal_pension" if c.wrapper == "pension" else "retirement_pension",
                year,
            )
            if params is None or c.owner_birth_year is None:
                self.unknown(entry, "private_pension_rule:" + key + ":" + str(year))
                continue
            denominator = params.get("limit_denominator_base")
            multiplier = params.get("limit_multiplier_bps")
            if np.any(value > 0.5):
                if (
                    denominator is None
                    or multiplier is None
                    or c.receipt_start_year is None
                    or year not in self.opening_balances
                ):
                    self.unknown(entry, "pension_receiving_scope_missing:" + key)
                else:
                    receipt = year - c.receipt_start_year + 1
                    opening = self.opening_balances[year][key]
                    limit = (
                        opening * multiplier / (10000 * (denominator - receipt))
                        if denominator > receipt > 0
                        else opening
                        if receipt > 0
                        else np.zeros(self.p)
                    )
                    if np.any(
                        entry["pension_gross"].get(key, np.zeros(self.p)) > limit + 0.5
                    ):
                        self.unknown(
                            entry, "pension_nonreceipt_excess_tax_scope:" + key
                        )
            age = year - c.owner_birth_year
            rates = []
            for name, rate in params.items():
                if name.startswith("tax_rate_age_le_") and name.endswith("_bps"):
                    try:
                        rates.append((int(name[len("tax_rate_age_le_") : -4]), rate))
                    except ValueError:
                        continue
            rate = next((r for ceiling, r in sorted(rates) if age <= ceiling), None)
            threshold = params.get("private_income_threshold_krw")
            if rate is None or threshold is None:
                self.unknown(entry, "private_pension_parameters:" + key)
                continue
            all_private = private_by_person[c.person]
            above = all_private > threshold
            crossings.append(
                {
                    "kind": "private_pension",
                    "year": year,
                    "threshold_krw": threshold,
                    "excess_p50_krw": round(
                        float(np.median(np.maximum(0, all_private - threshold)))
                    ),
                    "paths": int(above.sum()),
                    "basis_year": meta["basis_year"],
                }
            )
            extra = (
                params.get("private_excess_separate_tax_bps")
                if self.plan.tax.private_tax_choice == "separate"
                else params.get("private_comprehensive_effective_tax_bps")
                if self.plan.tax.private_tax_choice == "comprehensive"
                else None
            )
            if np.any(above) and extra is None:
                self.unknown(entry, "private_pension_choice_or_rate:" + key)
            minimum = params.get("minimum_start_age")
            if minimum is None:
                self.unknown(entry, "pension_start_rule:" + key)
            if minimum is not None and age < minimum:
                rate = params.get("early_withdrawal_tax_bps")
                if rate is None:
                    self.unknown(entry, "early_pension_tax:" + key)
                    continue
            component = (
                value * np.where(above, extra if extra is not None else 0, rate) / 10000
            )
            tax += component
            by_person[c.person] += component
        for key, value in entry["retirement"].items():
            params, _ = self.params("retirement_pension", year)
            rate = params.get("retirement_income_effective_tax_bps") if params else None
            c = next(c for c in self.plan.cells if c.account_id == key)
            if rate is None and params and c.receipt_start_year is not None:
                receipt = year - c.receipt_start_year + 1
                reductions = sorted(
                    (int(k[len("retirement_reduction_from_year_") : -4]), v)
                    for k, v in params.items()
                    if k.startswith("retirement_reduction_from_year_")
                    and k.endswith("_bps")
                    and k[len("retirement_reduction_from_year_") : -4].isdigit()
                )
                reduction = next(
                    (
                        value
                        for start, value in reversed(reductions)
                        if receipt >= start
                    ),
                    None,
                )
                base = params.get("retirement_income_base_tax_bps")
                if base is not None and reduction is not None:
                    rate = base * (1 - reduction / 10000)
            if np.any(value > 0.5) and rate is None:
                self.unknown(entry, "retirement_income_tax:" + key)
            else:
                component = value * (rate or 0) / 10000
                tax += component
                owner = next(c.person for c in self.plan.cells if c.account_id == key)
                by_person[owner] += component
        return tax, crossings, by_person

    def assess(self, year):
        e = self.entry(year)
        people = ("self", "spouse")
        due_by = {p: np.zeros(self.p) for p in people}
        financial = {p: np.zeros(self.p) for p in people}
        foreign = {p: np.zeros(self.p) for p in people}
        rates = {p: [] for p in people}
        crossings = []
        for i, c in enumerate(self.plan.cells):
            if c.wrapper != "general":
                continue
            income = e["income"][:, i]
            gain = e["gains"][:, i]
            financial[c.person] += income
            if not np.any(income > 0.5) and not np.any(np.abs(gain) > 0.5):
                continue
            rule = self.rule(InvestmentTaxRule, year, c)
            if rule is None:
                self.unknown(e, "investment_tax_rule:" + c.id + ":" + str(year))
                continue
            due_by[c.person] += income * rule.income_tax_bps / 10000
            if c.asset_class == "global_equity":
                foreign[c.person] += gain
                rates[c.person].append(rule.realized_gain_tax_bps)
            else:
                due_by[c.person] += (
                    np.maximum(0, gain) * rule.realized_gain_tax_bps / 10000
                )
        fp, meta = self.params("financial_income", year)
        for owner in people:
            if rates[owner]:
                exemption = (
                    fp.get("foreign_equity_annual_exemption_krw") if fp else None
                )
                if exemption is None or len(set(rates[owner])) != 1:
                    self.unknown(
                        e, "foreign_equity_exemption:" + owner + ":" + str(year)
                    )
                else:
                    due_by[owner] += (
                        np.maximum(0, foreign[owner] - exemption)
                        * rates[owner][0]
                        / 10000
                    )
            if np.any(financial[owner] > 0.5):
                threshold = fp.get("financial_income_threshold_krw") if fp else None
                if threshold is None:
                    self.unknown(
                        e, "financial_income_boundary:" + owner + ":" + str(year)
                    )
                else:
                    excess = np.maximum(0, financial[owner] - threshold)
                    crossings.append(
                        {
                            "kind": "financial_income:" + owner,
                            "year": year,
                            "threshold_krw": threshold,
                            "paths": int((excess > 0).sum()),
                            "excess_p50_krw": round(float(np.median(excess))),
                            "basis_year": meta["basis_year"],
                        }
                    )
                    if np.any(excess):
                        extra = progressive(excess, fp, "financial_additional")
                        if extra is None:
                            self.unknown(
                                e,
                                "financial_income_progressive_rule:"
                                + owner
                                + ":"
                                + str(year),
                            )
                        else:
                            due_by[owner] += extra
        for key, gain in self.isa_gain.items():
            if not np.any(np.abs(gain) > 0.5):
                continue
            c = next(c for c in self.plan.cells if c.account_id == key)
            rule = self.rule(IsaRule, year)
            recognition, _ = self.params("isa_transfer", year)
            if (
                rule is None
                or self.isa_exempt[key] is None
                or not recognition
                or "withdrawal_gain_recognition_bps" not in recognition
            ):
                self.unknown(e, "isa_exemption_history_or_recognition:" + key)
                continue
            exempt = (
                rule.reduced_exempt_krw
                if c.isa_variant == "reduced"
                else rule.standard_exempt_krw
            ) - self.isa_exempt[key]
            recognized = gain * recognition["withdrawal_gain_recognition_bps"] / 10000
            assessed = (
                np.maximum(0, recognized - max(0, exempt)) * rule.excess_tax_bps / 10000
            )
            due_by[c.person] += np.maximum(0, assessed - self.isa_assessed[key])
        pension, cross, private_by = self.private_tax(e, year)
        crossings.extend(cross)
        for owner in people:
            due_by[owner] += private_by[owner]
        interactions, _ = self.params("employment_interactions", year)
        external = e["external_by_person"] or {
            "self:" + kind: value for kind, value in e["external"].items()
        }
        if (
            e["external"]
            and not e["external_by_person"]
            and self.household.get("spouse")
        ):
            self.unknown(e, "external_income_owner_missing:" + str(year))
        for key, amount in external.items():
            owner, kind = key.split(":", 1) if ":" in key else ("self", key)
            if owner not in due_by:
                self.unknown(e, "external_income_owner_invalid")
                continue
            if not amount or kind in ("housing", "isa", "dc", "irp", "personal"):
                continue
            rate = interactions.get(kind + "_income_tax_bps") if interactions else None
            if rate is None:
                self.unknown(e, "external_income_tax:" + key + ":" + str(year))
            else:
                due_by[owner] += amount * rate / 10000
        credit = np.zeros(self.p)
        if self.plan.tax.credit_enabled:
            rule = self.rule(PensionRule, year)
            if rule is None:
                self.unknown(e, "pension_credit_rule:" + str(year))
            else:
                for owner in people:
                    work = external.get(owner + ":work", 0)
                    rate = (
                        rule.lower_income_credit_bps
                        if work <= rule.lower_income_threshold_krw
                        else rule.regular_credit_bps
                    )
                    eligible = np.zeros(self.p)
                    personal = np.zeros(self.p)
                    for key, value in e["contributions"].items():
                        c = next(c for c in self.plan.cells if c.account_id == key)
                        if c.wrapper not in PENSION or c.person != owner:
                            continue
                        if c.contribution_credit_bps is None:
                            self.unknown(e, "credit_basis:" + key)
                            continue
                        amount = value * c.contribution_credit_bps / 10000
                        if c.wrapper == "pension":
                            personal += amount
                        else:
                            eligible += amount
                    eligible = np.minimum(
                        rule.combined_credit_ceiling_krw,
                        eligible
                        + np.minimum(personal, rule.pension_credit_ceiling_krw),
                    )
                    benefit = np.minimum(due_by[owner], eligible * rate / 10000)
                    credit += benefit
                    due_by[owner] -= benefit
        due = np.floor(np.maximum(0, sum(due_by.values(), np.zeros(self.p))) + 0.5)
        if e["unknown"]:
            due = np.maximum(due, e["withheld"])
        owner = self.plan.tax.health.person
        external_owner = sum(
            value for key, value in external.items() if key.startswith(owner + ":")
        )
        private_owner = sum(
            (
                value
                for key, value in e["private"].items()
                if next(c for c in self.plan.cells if c.account_id == key).person
                == owner
            ),
            np.zeros(self.p),
        )
        health, health_meta = self.health(
            year, financial[owner] + external_owner, private_owner
        )
        return due, health, crossings, credit, health_meta

    def health(self, year, income, private):
        h = self.plan.tax.health
        entry = self.entry(year)
        if not h.enabled:
            return np.zeros(self.p), {
                "status": "disabled",
                "note": "건보료는 별도 범위로 제외",
            }
        if any(
            reason.startswith(
                (
                    "income_components",
                    "income_owner",
                    "external_income_owner",
                    "housing_borrowing_components",
                )
            )
            for reason in entry["unknown"]
        ):
            return np.zeros(self.p), {
                "status": "needs_rule",
                "eligible": None,
                "monthly_krw": None,
            }
        params, meta = self.params("health_insurance", year)
        required = [
            "dependent_income_threshold_krw",
            "dependent_property_low_krw",
            "dependent_property_high_krw",
            "dependent_middle_income_threshold_krw",
            "regional_income_rate_bps",
            "property_point_value_milli_krw",
            "minimum_monthly_krw",
            "longterm_care_rate_bps",
            "voluntary_max_months",
            "private_pension_inclusion_bps",
        ]
        if (
            h.current_membership == "unknown"
            or params is None
            or any(k not in params for k in required)
            or h.property_tax_base_krw is None
            or h.business_income_krw is None
            or h.business_registered is None
            or h.retirement_month is None
        ):
            self.unknown(entry, "health_insurance_inputs_or_rule:" + str(year))
            return np.zeros(self.p), {
                "status": "needs_rule",
                "eligible": None,
                "monthly_krw": None,
            }
        private_ratio = (
            10000
            if h.conservative_private_inclusion
            else params["private_pension_inclusion_bps"]
        )
        assessed = income + private * private_ratio / 10000 + h.business_income_krw
        eligible = (assessed <= params["dependent_income_threshold_krw"]) & (
            h.property_tax_base_krw <= params["dependent_property_high_krw"]
        )
        if h.property_tax_base_krw > params["dependent_property_low_krw"]:
            eligible &= assessed <= params["dependent_middle_income_threshold_krw"]
        if h.business_registered:
            threshold = params.get("registered_business_income_max_krw")
        else:
            threshold = params.get("unregistered_business_income_max_krw")
        if threshold is None:
            self.unknown(entry, "health_business_rule:" + str(year))
            return np.zeros(self.p), {
                "status": "needs_rule",
                "eligible": None,
                "monthly_krw": None,
            }
        eligible &= h.business_income_krw <= threshold
        required_regional = h.after_retirement in ("regional", "dependent")
        if required_regional and h.property_points is None:
            self.unknown(entry, "health_property_points:" + str(year))
            return np.zeros(self.p), {
                "status": "needs_rule",
                "eligible": None,
                "monthly_krw": None,
            }
        regional = np.maximum(
            params["minimum_monthly_krw"],
            assessed / 12 * params["regional_income_rate_bps"] / 10000
            + (h.property_points or 0)
            * params["property_point_value_milli_krw"]
            / 1000,
        ) * (1 + params["longterm_care_rate_bps"] / 10000)
        total = np.zeros(self.p)
        for month in sorted(entry["months"]):
            since = month - h.retirement_month
            if since < 0:
                if h.current_monthly_premium_krw is None:
                    self.unknown(entry, "current_health_premium:" + str(year))
                    continue
                total += h.current_monthly_premium_krw
                continue
            if h.after_retirement == "dependent":
                total += np.where(eligible, 0, regional)
            elif h.after_retirement == "regional":
                total += regional
            elif h.after_retirement == "voluntary":
                if h.voluntary_monthly_premium_krw is None or h.property_points is None:
                    self.unknown(entry, "voluntary_health_inputs:" + str(year))
                    continue
                total += (
                    h.voluntary_monthly_premium_krw
                    if since < params["voluntary_max_months"]
                    else regional
                )
            else:
                self.unknown(entry, "health_membership_plan:" + str(year))
        return np.floor(total + 0.5), {
            "status": "conservative_assumption"
            if h.conservative_private_inclusion
            else "estimated",
            "dependent_eligible_paths": int(eligible.sum()),
            "income_excess_p50_krw": round(
                float(
                    np.median(
                        np.maximum(
                            0, assessed - params["dependent_income_threshold_krw"]
                        )
                    )
                )
            ),
            "basis_year": meta["basis_year"],
            "private_income_note": "사적연금 재원 포함은 보수 가정. 주택연금은 대출 유입으로 제외. 부과 시차·자격 확정은 별도 확인 필요.",
        }

    def liquidation(self, balances, basis, net, month, quantiles):
        copy = deepcopy(self)
        year = self.year(month)
        before = copy.assess(year)[0]
        fees = np.zeros(self.p)
        for i, c in enumerate(self.plan.cells):
            value = balances[:, i]
            if c.asset_class == "cash" and c.wrapper == "general":
                continue
            if not np.any(value > 0.5):
                continue
            fee = value * c.sale_cost_bps / 10000
            fees += fee
            copy.sale(i, value, value - basis[:, i], fee, month, True)
        after = copy.assess(year)[0]
        extra = np.maximum(0, after - before)
        unknown = sorted(copy.missing)
        return {
            "status": "needs_rule" if unknown else "estimated",
            "net_krw": None if unknown else quantiles(net - extra - fees),
            "deferred_tax_and_cost_krw": None if unknown else quantiles(extra + fees),
            "unknown": unknown,
            "note": "종료 시점 모든 자산 일시 청산 가정의 추가 세금·매각 비용. 실제 인출 재원 또는 주택 매각 지시가 아닙니다.",
        }

    def opening(self, month, balances):
        year = self.year(month)
        self.entry(year)["months"].add(month)
        if year not in self.opening_balances:
            self.opening_balances[year] = {
                key: sum(
                    (
                        balances[:, i]
                        for i, c in enumerate(self.plan.cells)
                        if c.account_id == key
                    ),
                    np.zeros(self.p),
                ).copy()
                for key in {c.account_id for c in self.plan.cells}
            }

    def withdrawal_cap(self, i, balance, month):
        c = self.plan.cells[i]
        if (
            c.wrapper not in PENSION
            or not self.plan.tax.cap_private_threshold
            or self.plan.strategy != "rules"
        ):
            return balance
        year = self.year(month)
        entry = self.entry(year)
        params, _ = self.params(
            "personal_pension" if c.wrapper == "pension" else "retirement_pension", year
        )
        if params is None or "private_income_threshold_krw" not in params:
            self.unknown(
                entry,
                "pension_withdrawal_limit_not_applied:"
                + c.account_id
                + ":"
                + str(year),
            )
            return balance
        used = sum(
            (
                value
                for key, value in entry["private"].items()
                if next(x for x in self.plan.cells if x.account_id == key).person
                == c.person
            ),
            np.zeros(self.p),
        )
        free = self.uncredited[c.account_id] + self.retirement[c.account_id]
        available = np.minimum(
            balance, free + np.maximum(0, params["private_income_threshold_krw"] - used)
        )
        already = entry["pension_gross"].get(c.account_id, np.zeros(self.p))
        # Engine6 handles the user-entered target separately in the waterfall.
        # Retain engine4/5 behavior for historical replay.
        if self.plan.engine_version < 6 and c.annual_withdrawal_cap_krw is not None:
            available = np.minimum(
                available, np.maximum(0, c.annual_withdrawal_cap_krw - already)
            )
        denominator = params.get("limit_denominator_base")
        multiplier = params.get("limit_multiplier_bps")
        if c.receipt_start_year is None or denominator is None or multiplier is None:
            self.unknown(entry, "pension_receiving_limit_not_applied:" + c.account_id)
        else:
            receipt = year - c.receipt_start_year + 1
            opening = self.opening_balances[year][c.account_id]
            legal_limit = (
                opening * multiplier / (10000 * (denominator - receipt))
                if denominator > receipt > 0
                else opening
                if receipt > 0
                else np.zeros(self.p)
            )
            available = np.minimum(available, np.maximum(0, legal_limit - already))
        return available

    def finish(self, year, balances, withdraw, month, quantiles):
        e = self.entry(year)
        paid = e["withheld"].copy()
        health_paid = np.zeros(self.p)
        unpaid = np.zeros(self.p)
        # Paying tax can itself realize gains. Reassess until won convergence, bounded.
        for iteration in range(16):
            due, health, crossings, credit, health_meta = self.assess(year)
            target = due + health
            already = paid + health_paid
            extra = target - already
            refund = np.maximum(0, -extra)
            if np.any(refund):
                balances[:, self.plan_cash] += refund
                already -= refund
                tax_refund = np.minimum(paid, refund)
                paid -= tax_refund
                health_paid = np.maximum(0, health_paid - (refund - tax_refund))
            request = np.maximum(0, extra)
            if np.max(request) <= 0.5:
                break
            missing = withdraw(request, month, False)
            delivered = request - missing
            tax_part = np.minimum(delivered, np.maximum(0, due - paid))
            paid += tax_part
            health_paid += delivered - tax_part
            if not np.any(delivered > 0.5):
                break
        else:
            self.unknown(e, "tax_settlement_not_converged:" + str(year))
            unpaid = np.maximum(unpaid, np.maximum(0, target - paid - health_paid))
        due, health, crossings, credit, health_meta = self.assess(year)
        unpaid = np.maximum(0, due + health - paid - health_paid)
        additional = paid - e["withheld"]
        self.cumulative_tax += additional
        self.cumulative_health += health_paid
        self.cumulative_credit += credit
        self.cumulative_unpaid += unpaid
        e["paid"] = paid
        e["health_paid"] = health_paid
        for key, gain in self.isa_gain.items():
            c = next(c for c in self.plan.cells if c.account_id == key)
            rule = self.rule(IsaRule, year)
            recognition, _ = self.params("isa_transfer", year)
            if (
                rule
                and self.isa_exempt[key] is not None
                and recognition
                and "withdrawal_gain_recognition_bps" in recognition
            ):
                exempt = (
                    rule.reduced_exempt_krw
                    if c.isa_variant == "reduced"
                    else rule.standard_exempt_krw
                ) - self.isa_exempt[key]
                self.isa_assessed[key] = (
                    np.maximum(
                        0,
                        gain * recognition["withdrawal_gain_recognition_bps"] / 10000
                        - max(0, exempt),
                    )
                    * rule.excess_tax_bps
                    / 10000
                )
        unknown = sorted(e["unknown"] | self.missing)
        self.rows.append(
            {
                "year": year,
                "status": "needs_rule" if unknown else "estimated",
                "unknown": unknown,
                "tax_krw": None if unknown else quantiles(due),
                "known_tax_subtotal_krw": quantiles(due),
                "health_krw": None
                if health_meta["status"] == "needs_rule"
                else quantiles(health),
                "health": health_meta,
                "paid_tax_krw": quantiles(paid),
                "paid_health_krw": quantiles(health_paid),
                "unpaid_krw": quantiles(unpaid),
                "credit_krw": quantiles(credit),
                "crossings": crossings,
            }
        )
        return unpaid
