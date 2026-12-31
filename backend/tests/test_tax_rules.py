from datetime import date

import pytest
from pydantic import ValidationError

from app.tax_rules import IsaAssessment, IsaRule, PensionAssessment, PensionRule, evaluate

common = {
    "id": "synthetic-only", "version": "test", "year": 2024,
    "effective_from": date(2024, 1, 1), "effective_to": date(2024, 12, 31),
    "verified_at": date(2024, 1, 1), "official_source": "https://www.law.go.kr/",
    "legal_basis": "합성 단위 테스트 규칙",
}


def test_isa_rule_exact_year_carry_and_term():
    rule = IsaRule(kind="isa", **common, annual_limit_krw=1000, lifetime_limit_krw=2000,
                   standard_exempt_krw=100, reduced_exempt_krw=200, term_years=3, excess_tax_bps=1000)
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 6, 1), variant="standard",
                            paid_current_krw=500, lifetime_paid_krw=1500, eligible_carry_krw=300, eligible_net_gain_krw=400)
    result = evaluate(request, [rule])
    assert result["estimated_tax_krw"] == 30 and result["remaining_contribution_krw"] == 500
    assert result["rule"]["version"] == "test"
    assert evaluate(request.model_copy(update={"as_of": date(2024, 5, 31)}), [rule])["estimated_tax_krw"] is None
    assert evaluate(request.model_copy(update={"as_of": date(2025, 1, 1)}), [rule]) == {"status": "needs_rule", "year": 2025, "reason": "year_unavailable"}


def test_pension_uses_combined_cap_and_requires_official_source():
    rule = PensionRule(kind="pension", **common, contribution_limit_krw=1800, pension_credit_ceiling_krw=600,
                       combined_credit_ceiling_krw=900, lower_income_threshold_krw=5000,
                       lower_income_credit_bps=1500, regular_credit_bps=1000)
    request = PensionAssessment(kind="pension", as_of=date(2024, 12, 31), employment_income_krw=5000,
                                pension_paid_krw=800, other_eligible_pension_paid_krw=400, non_credit_pension_paid_krw=0)
    result = evaluate(request, [rule])
    assert result["remaining_contribution_krw"] == 600
    assert result["eligible_credit_base_krw"] == 900
    assert result["estimated_credit_krw"] == 135
    with pytest.raises(ValidationError, match="공식 정부"):
        PensionRule.model_validate({**rule.model_dump(), "official_source": "https://example.org/source"})


def synthetic_isa(**updates):
    data = dict(kind="isa", **common, annual_limit_krw=1000, lifetime_limit_krw=2000,
                standard_exempt_krw=100, reduced_exempt_krw=200, term_years=3, excess_tax_bps=1000)
    return IsaRule.model_validate(data | updates)


def synthetic_pension(**updates):
    data = dict(kind="pension", **common, contribution_limit_krw=1800, pension_credit_ceiling_krw=600,
                combined_credit_ceiling_krw=900, lower_income_threshold_krw=5000,
                lower_comprehensive_income_threshold_krw=4000, lower_income_credit_bps=1500, regular_credit_bps=1000)
    return PensionRule.model_validate(data | updates)


def test_next_year_preload_and_invalid_rule_isolation(tmp_path, monkeypatch, caplog):
    import json
    from app.tax_rules import read_catalog, available_rules
    current = synthetic_isa().model_dump(mode="json")
    future = synthetic_isa(id="synthetic-future", year=2027, effective_from=date(2027, 1, 1),
                           effective_to=date(2027, 12, 31), verified_at=date(2026, 12, 1)).model_dump(mode="json")
    path = tmp_path / "synthetic-only-catalog.json"
    path.write_text(json.dumps([current, future, {"kind": "isa", "private-invalid": "not-a-rule"}]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    catalog = read_catalog()
    assert len(catalog["rules"]) == 2 and catalog["rejected"] == 1
    assert "tax_rule_rejected" in caplog.text and "private-invalid" not in caplog.text
    assert 2024 in available_rules(None)["years"]
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=0, lifetime_paid_krw=0, eligible_carry_krw=0, eligible_net_gain_krw=400)
    assert evaluate(request, catalog["rules"])["estimated_tax_krw"] == 30


@pytest.mark.parametrize("updates", [{"annual_limit_krw": 3000}, {"standard_exempt_krw": 300}])
def test_isa_cross_field_inversions_are_rejected(updates):
    with pytest.raises(ValidationError):
        synthetic_isa(**updates)


@pytest.mark.parametrize("updates", [{"pension_credit_ceiling_krw": 1000}, {"lower_income_credit_bps": 500}])
def test_pension_cross_field_inversions_are_rejected(updates):
    with pytest.raises(ValidationError):
        synthetic_pension(**updates)


def test_excesses_are_returned_and_carry_is_bounded():
    from fastapi import HTTPException
    rule = synthetic_isa()
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=1200, lifetime_paid_krw=2200, eligible_carry_krw=0, eligible_net_gain_krw=400)
    result = evaluate(request, [rule])
    assert result["limit_exceeded"] and result["excess"] == {"annual_contribution_krw": 200, "lifetime_contribution_krw": 200}
    with pytest.raises(HTTPException) as error:
        evaluate(request.model_copy(update={"eligible_carry_krw": 1001}), [rule])
    assert error.value.status_code == 422
    pension = PensionAssessment(kind="pension", as_of=date(2024, 1, 1), employment_income_krw=1000,
                                pension_paid_krw=1000, other_eligible_pension_paid_krw=1000)
    result = evaluate(pension, [synthetic_pension()])
    assert result["excess"] == {"contribution_krw": 200, "pension_credit_krw": 400, "combined_credit_krw": 700}


def test_comprehensive_income_boundary_and_zero_salary_need_input():
    request = PensionAssessment(kind="pension", as_of=date(2024, 1, 1), income_basis="comprehensive",
                                comprehensive_income_krw=4000, employment_income_krw=0,
                                pension_paid_krw=600, other_eligible_pension_paid_krw=300)
    assert evaluate(request, [synthetic_pension()])["estimated_credit_krw"] == 135
    assert evaluate(request.model_copy(update={"comprehensive_income_krw": 4001}), [synthetic_pension()])["estimated_credit_krw"] == 90
    missing = evaluate(request.model_copy(update={"income_basis": "employment"}), [synthetic_pension()])
    assert missing["income_required"] and missing["estimated_credit_krw"] is None
    assert synthetic_pension().includes_local_income_tax is True


def test_future_verification_and_missing_catalog_reasons(monkeypatch):
    from app.tax_rules import read_catalog
    rule = synthetic_isa(verified_at=date(9999, 1, 1))
    request = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 1, 1), variant="standard",
                            paid_current_krw=0, lifetime_paid_krw=0, eligible_carry_krw=0, eligible_net_gain_krw=0)
    assert evaluate(request, [rule])["reason"] == "future_verification"
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    assert read_catalog()["status"] == "missing_catalog"
    assert evaluate(request, [], "missing_catalog")["reason"] == "missing_catalog"


def test_inactive_future_rule_cannot_disable_active_rule_and_ambiguous_active_rules_are_isolated(tmp_path, monkeypatch):
    import json
    from app.tax_rules import read_catalog
    current = synthetic_isa().model_dump(mode="json")
    future = synthetic_isa(id="synthetic-future-overlap", verified_at=date(9999, 1, 1)).model_dump(mode="json")
    path = tmp_path / "synthetic-overlaps.json"
    path.write_text(json.dumps([future, current]))
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(path))
    assert read_catalog()["rejected"] == 0
    overlapping = synthetic_isa(id="synthetic-ambiguous").model_dump(mode="json")
    path.write_text(json.dumps([current, overlapping, synthetic_pension().model_dump(mode="json") | {"id": "synthetic-pension"}]))
    result = read_catalog()
    assert result["rejected"] == 2 and [rule.kind for rule in result["rules"]] == ["pension"]


def test_preview_catalog_requires_both_flags_and_is_excluded_from_operator_rules(monkeypatch):
    from pathlib import Path

    from app.tax_rules import assess, available_rules, read_catalog, read_rules
    fixture = Path(__file__).parent / "fixtures" / "synthetic-tax-catalog.json"
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    monkeypatch.setenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG", str(fixture))
    monkeypatch.delenv("WEALTHLENS_TEST_ONLY", raising=False)
    assert available_rules(None)["status"] == "missing_catalog"
    assert available_rules(None)["synthetic"] is False

    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    catalog = available_rules(None)
    assert catalog["synthetic"] is True and catalog["years"] == [2024]
    isa = IsaAssessment(kind="isa", as_of=date(2024, 6, 1), opened=date(2021, 6, 1),
                        variant="standard", paid_current_krw=500, lifetime_paid_krw=1500,
                        eligible_carry_krw=300, eligible_net_gain_krw=400)
    result = assess(isa, None, None)
    assert result["synthetic"] is True
    assert result["estimated_tax_krw"] == 30 and result["remaining_contribution_krw"] == 500
    assert result["rule"] == {"id": "synthetic-isa-first-half", "version": "test", "year": 2024}
    assert assess(isa.model_copy(update={"as_of": date(2026, 12, 22)}), None, None) == {
        "status": "needs_rule", "reason": "year_unavailable", "year": 2026, "synthetic": True,
    }
    pension = PensionAssessment(kind="pension", as_of=date(2024, 12, 31),
                                employment_income_krw=5000, pension_paid_krw=800,
                                other_eligible_pension_paid_krw=400, non_credit_pension_paid_krw=0)
    result = assess(pension, None, None)
    assert result["estimated_credit_krw"] == 135 and result["remaining_contribution_krw"] == 600
    assert read_catalog()["status"] == "missing_catalog"
    assert read_rules() == []

    monkeypatch.delenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG")
    assert available_rules(None)["synthetic"] is False


def test_preview_catalog_refuses_rules_without_synthetic_markers(monkeypatch, tmp_path):
    import json
    from fastapi import HTTPException

    from app.tax_rules import available_rules
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps([synthetic_isa(id="non-synthetic", version="production").model_dump(mode="json")]))
    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    monkeypatch.setenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG", str(p))
    with pytest.raises(HTTPException) as error:
        available_rules(None)
    assert error.value.status_code == 503


def test_verified_korean_tax_rules_scope_dates_source_and_isolation(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import tax_rules
    from app.hosted_auth import config, current_owner

    class ReviewDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 22)

    monkeypatch.setattr(tax_rules, "date", ReviewDate)
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    monkeypatch.setenv("WEALTHLENS_TEST_ONLY", "1")
    monkeypatch.setenv("WEALTHLENS_SYNTHETIC_TAX_CATALOG", "/not-used")
    monkeypatch.setenv("WEALTHLENS_VERIFIED_TAX_REVIEW", "1")
    app = FastAPI()
    app.include_router(tax_rules.router)
    app.dependency_overrides.update({current_owner: lambda: None, config: lambda: None})
    with TestClient(app) as client:
        rules = client.get("/api/v1/tax/rules").json()
        assert rules["verified_review"] and rules["preview_only"] and not rules["synthetic"]
        assert rules["years"] == [2026]
        assert {(rule["effective_from"], rule["effective_to"]) for rule in rules["rules"]} == {
            ("2026-12-03", "2026-12-31"),
        }

        isa = {
            "kind": "isa", "as_of": "2026-12-22", "opened": "2022-12-22", "variant": "standard",
            "paid_current_krw": 10_000_000, "lifetime_paid_krw": 30_000_000, "eligible_carry_krw": 20_000_000,
            "eligible_net_gain_krw": 5_000_000, "standard_scope_confirmed": True,
        }
        assess = "/api/v1/tax/evaluate"
        result = client.post(assess, json=isa).json()
        assert result["estimated_tax_krw"] == 297_000 and result["remaining_contribution_krw"] == 30_000_000
        assert result["rule"]["effective_to"] == "2026-12-31" and len(result["rule"]["sources"]) == 2
        assert client.post(assess, json={**isa, "variant": "reduced"}).json()["estimated_tax_krw"] == 99_000
        assert client.post(assess, json={**isa, "eligible_net_gain_krw": -1_000_000}).json()["estimated_tax_krw"] == 0
        assert client.post(assess, json={**isa, "opened": "2024-01-01"}).json()["estimated_tax_krw"] is None
        assert client.post(assess, json={**isa, "opened": "2024-02-29"}).json()["reason"] == "isa_leap_term_unavailable"
        assert client.post(assess, json={**isa, "standard_scope_confirmed": False}).json()["reason"] == "ordinary_scope_unconfirmed"
        assert client.post(assess, json={**isa, "standard_scope_confirmed": "true"}).status_code == 422
        for as_of in ("2026-12-02", "2025-12-22"):
            result = client.post(assess, json={**isa, "as_of": as_of}).json()
            assert result["status"] == "needs_rule" and result["reason"] == "year_unavailable"
        # The 2027 rule exists but its verification date (2026-12-31) is still
        # in the future on the mocked review date, so it must not activate yet.
        result = client.post(assess, json={**isa, "as_of": "2027-01-01"}).json()
        assert result["status"] == "needs_rule" and result["reason"] == "future_verification"

        pension = {
            "kind": "pension", "as_of": "2026-12-22", "income_basis": "employment", "employment_income_krw": 55_000_000,
            "pension_paid_krw": 6_000_000, "other_eligible_pension_paid_krw": 3_000_000,
            "non_credit_pension_paid_krw": 0, "standard_scope_confirmed": True,
        }
        result = client.post(assess, json=pension).json()
        assert result["estimated_credit_krw"] == 1_485_000 and result["remaining_contribution_krw"] == 9_000_000
        assert len(result["rule"]["sources"]) == 4
        assert client.post(assess, json={**pension, "employment_income_krw": 55_000_001}).json()["estimated_credit_krw"] == 1_188_000
        assert client.post(assess, json={**pension, "employment_income_krw": None}).json()["estimated_credit_krw"] is None
        assert client.post(assess, json={**pension, "as_of": "2027-01-01"}).json()["reason"] == "future_verification"

    assert tax_rules.read_catalog()["status"] == "missing_catalog" and tax_rules.read_rules() == []
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(tax_rules.VERIFIED_REVIEW_FILE))
    assert tax_rules.read_catalog()["status"] == "no_valid_rules" and tax_rules.read_rules() == []


def _verified_client(monkeypatch, today):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import tax_rules
    from app.hosted_auth import config, current_owner

    class ReviewDate(date):
        @classmethod
        def today(cls):
            return today

    monkeypatch.setattr(tax_rules, "date", ReviewDate)
    monkeypatch.delenv("WEALTHLENS_TAX_CATALOG", raising=False)
    monkeypatch.setenv("WEALTHLENS_VERIFIED_TAX_REVIEW", "1")
    app = FastAPI()
    app.include_router(tax_rules.router)
    app.dependency_overrides.update({current_owner: lambda: None, config: lambda: None})
    return TestClient(app)


ISA_2027 = {
    "kind": "isa", "as_of": "2027-01-01", "opened": "2023-01-01", "variant": "standard",
    "paid_current_krw": 0, "lifetime_paid_krw": 20_000_000, "eligible_carry_krw": 20_000_000,
    "eligible_net_gain_krw": 5_000_000, "standard_scope_confirmed": True,
}
PENSION_2027 = {
    "kind": "pension", "as_of": "2027-01-01", "income_basis": "employment",
    "employment_income_krw": 55_000_000, "pension_paid_krw": 6_000_000,
    "other_eligible_pension_paid_krw": 3_000_000, "non_credit_pension_paid_krw": 0,
    "standard_scope_confirmed": True,
}


def test_verified_2027_rules_boundary_dates(monkeypatch):
    with _verified_client(monkeypatch, date(2026, 12, 31)) as client:
        rules = client.get("/api/v1/tax/rules").json()
        assert rules["years"] == [2026, 2027]
        assert {(rule["effective_from"], rule["effective_to"]) for rule in rules["rules"]} == {
            ("2026-12-03", "2026-12-31"), ("2027-01-01", "2027-12-31"),
        }
        # A verified 2027 successor exists, so the 2026 expiry must not warn.
        assert rules["expiry_warnings"] == []
        assess = "/api/v1/tax/evaluate"
        last_2026 = client.post(assess, json={**ISA_2027, "as_of": "2026-12-31"}).json()
        assert last_2026["status"] == "estimated" and last_2026["rule"]["version"] == "kr-2026-12.1"
        first_2027 = client.post(assess, json=ISA_2027).json()
        assert first_2027["status"] == "estimated" and first_2027["rule"]["version"] == "kr-2027-01.1"
        assert first_2027["rule"]["verified_at"] == "2026-12-31"
        assert first_2027["estimated_tax_krw"] == 297_000
        pension = client.post(assess, json=PENSION_2027).json()
        assert pension["status"] == "estimated" and pension["rule"]["version"] == "kr-2027-01.1"
        assert pension["estimated_credit_krw"] == 1_485_000
        for payload in ({**ISA_2027, "as_of": "2028-01-01"}, {**PENSION_2027, "as_of": "2028-01-01"},
                        {**ISA_2027, "as_of": "2026-12-02"}):
            result = client.post(assess, json=payload).json()
            assert result["status"] == "needs_rule" and result["reason"] == "year_unavailable"


@pytest.mark.parametrize("opened,as_of,prior_paid,carry,accepted", [
    # P2 reproduction: opened 2025-12-01, one elapsed year cannot carry 80M.
    ("2025-12-01", "2026-12-22", 0, 80_000_000, False),
    ("2025-12-01", "2026-12-22", 0, 20_000_000, True),
    ("2026-01-01", "2026-12-22", 0, 1, False),          # opening year: no carry
    ("2024-01-01", "2026-12-22", 0, 40_000_000, True),  # two elapsed years
    ("2024-01-01", "2026-12-22", 0, 40_000_001, False),
    ("2024-01-01", "2026-12-22", 10_000_000, 30_000_000, True),   # prior payments consume carry
    ("2024-01-01", "2026-12-22", 10_000_000, 30_000_001, False),
    ("2022-01-01", "2026-12-22", 0, 80_000_000, True),  # four elapsed years reach the lifetime cap
    ("2020-01-01", "2027-06-01", 0, 80_000_000, True),  # beyond four years stays capped at 80M
    ("2020-01-01", "2027-06-01", 0, 80_000_001, False),
])
def test_verified_isa_carry_is_capped_by_elapsed_years(monkeypatch, opened, as_of, prior_paid, carry, accepted):
    with _verified_client(monkeypatch, date(2026, 12, 31)) as client:
        payload = {**ISA_2027, "as_of": as_of, "opened": opened,
                   "paid_current_krw": 0, "lifetime_paid_krw": prior_paid,
                   "eligible_carry_krw": carry}
        response = client.post("/api/v1/tax/evaluate", json=payload)
        if accepted:
            assert response.status_code == 200 and response.json()["status"] == "estimated"
        else:
            assert response.status_code == 422


def test_expiry_warnings_fourteen_days_and_expired():
    from app.tax_rules import expiry_warnings

    rule = synthetic_isa(effective_from=date(2026, 1, 1), effective_to=date(2026, 12, 31),
                         year=2026, verified_at=date(2026, 1, 1))
    assert expiry_warnings([rule], date(2026, 12, 16)) == []
    assert expiry_warnings([rule], date(2026, 12, 17)) == [
        {"kind": "isa", "effective_to": "2026-12-31", "days_remaining": 14, "successor_from": None}]
    assert expiry_warnings([rule], date(2026, 12, 31))[0]["days_remaining"] == 0
    assert expiry_warnings([rule], date(2027, 1, 15))[0]["days_remaining"] == -15
    successor = synthetic_isa(id="synthetic-next", year=2027, effective_from=date(2027, 1, 1),
                              effective_to=date(2027, 12, 31), verified_at=date(2026, 12, 31))
    assert expiry_warnings([rule, successor], date(2026, 12, 31)) == []
    # A successor verified only in the future does not suppress the warning.
    unverified = synthetic_isa(id="synthetic-next", year=2027, effective_from=date(2027, 1, 1),
                               effective_to=date(2027, 12, 31), verified_at=date(2027, 6, 1))
    assert expiry_warnings([rule, unverified], date(2026, 12, 31))[0]["days_remaining"] == 0


def test_verified_catalog_snapshot_and_2027_values_match_2026(monkeypatch):
    import json

    from app import tax_rules

    records = json.loads(tax_rules.VERIFIED_REVIEW_FILE.read_text())
    assert {(r["kind"], r["year"], r["id"], r["version"], r["effective_from"], r["effective_to"], r["verified_at"])
            for r in records} == {
        ("isa", 2026, "kr-ordinary-isa-2026", "kr-2026-12.1", "2026-12-03", "2026-12-31", "2026-12-22"),
        ("pension", 2026, "kr-ordinary-pension-2026", "kr-2026-12.1", "2026-12-03", "2026-12-31", "2026-12-22"),
        ("isa", 2027, "kr-ordinary-isa-2027", "kr-2027-01.1", "2027-01-01", "2027-12-31", "2026-12-31"),
        ("pension", 2027, "kr-ordinary-pension-2027", "kr-2027-01.1", "2027-01-01", "2027-12-31", "2026-12-31"),
    }
    by_kind_year = {(r["kind"], r["year"]): r for r in records}
    amount_fields = {
        "isa": ["annual_limit_krw", "lifetime_limit_krw", "term_years", "standard_exempt_krw",
                "reduced_exempt_krw", "excess_tax_bps"],
        "pension": ["contribution_limit_krw", "pension_credit_ceiling_krw", "combined_credit_ceiling_krw",
                    "lower_income_threshold_krw", "lower_comprehensive_income_threshold_krw",
                    "lower_income_credit_bps", "regular_credit_bps"],
    }
    for kind, fields in amount_fields.items():
        assert {field: by_kind_year[(kind, 2027)][field] for field in fields} == \
               {field: by_kind_year[(kind, 2026)][field] for field in fields}
    # Reserved verified-review IDs, including the 2027 pair, never leak into
    # the integrated catalog even if the file is misconfigured as its source.
    monkeypatch.setenv("WEALTHLENS_TAX_CATALOG", str(tax_rules.VERIFIED_REVIEW_FILE))
    catalog = tax_rules.read_catalog()
    assert catalog["status"] == "no_valid_rules" and catalog["rules"] == [] and catalog["rejected"] == 4


def test_expiry_warnings_gap_and_short_successor():
    from app.tax_rules import expiry_warnings

    rule = synthetic_isa(effective_from=date(2026, 1, 1), effective_to=date(2026, 12, 31),
                         year=2026, verified_at=date(2026, 1, 1))
    gap_successor = synthetic_isa(id="synthetic-gap", year=2027, effective_from=date(2027, 2, 1),
                                  effective_to=date(2027, 12, 31), verified_at=date(2026, 12, 31))
    # Inside the gap the warning must not go silent, and names the successor.
    warning = expiry_warnings([rule, gap_successor], date(2027, 1, 15))
    assert warning == [{"kind": "isa", "effective_to": "2026-12-31",
                        "days_remaining": -15, "successor_from": "2027-02-01"}]
    # Before the gap, the warning also names the successor start.
    warning = expiry_warnings([rule, gap_successor], date(2026, 12, 31))
    assert warning[0]["successor_from"] == "2027-02-01" and warning[0]["days_remaining"] == 0
    # A one-day successor extends coverage by one day only; the warning
    # still fires 14 days before the chained coverage actually ends.
    short = synthetic_isa(id="synthetic-short", year=2027, effective_from=date(2027, 1, 1),
                          effective_to=date(2027, 1, 1), verified_at=date(2026, 12, 1))
    assert expiry_warnings([rule, short], date(2026, 12, 17)) == []
    warning = expiry_warnings([rule, short], date(2026, 12, 18))
    assert warning == [{"kind": "isa", "effective_to": "2027-01-01",
                        "days_remaining": 14, "successor_from": None}]
