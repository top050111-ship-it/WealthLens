from datetime import date, timedelta
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.ledger_v2 import WorkspaceV2
from app.review_report import Settings, evaluate
from test_hosted import activate, WRITE, PASSWORD
from test_workspace_recovery import put


def book():
    account = str(uuid4())
    account2 = str(uuid4())
    bucket = str(uuid4())
    return WorkspaceV2.model_validate(
        {
            "version": 2,
            "as_of": "2026-12-20",
            "accounts": [
                {
                    "id": i,
                    "name": "합성",
                    "institution": "합성은행",
                    "type": "general",
                    "wrapper_type": "general",
                    "opened": "2020-01-01",
                }
                for i in (account, account2)
            ],
            "buckets": [
                {
                    "id": bucket,
                    "name": "합성비상금",
                    "target_krw": 600,
                    "due": "2027-12-20",
                    "purpose": "emergency",
                }
            ],
            "assets": [
                {
                    "id": str(uuid4()),
                    "name": "합성",
                    "account_id": aid,
                    "type": kind,
                    "asset_class": cls,
                    "currency": "KRW",
                    "minor_value": amount,
                    "valuation_date": "2026-12-20",
                    "classification_confidence": "confirmed",
                    "bucket_id": bucket if kind == "cash" else None,
                }
                for aid, kind, cls, amount in [
                    (account, "equity", "global_equity", 100),
                    (account2, "equity", "global_equity", 100),
                    (account, "cash", "cash", 600),
                ]
            ],
        }
    )


def rules(result):
    return {r["key"]: r for r in result["rules"]}


def test_same_security_and_themes_aggregate_across_accounts_at_exact_threshold():
    b = book()
    ids = [str(a.id) for a in b.assets[:2]]
    s = Settings(
        security_ids={i: "SYNTHETIC" for i in ids},
        theme_tags={i: ["합성테마"] for i in ids},
        single_warn_bps=2500,
        theme_warn_bps=2500,
    )
    r = rules(evaluate(b, s, today=b.as_of))
    assert r["security"]["level"] == "정상"
    item = r["security"]["evidence"]["holdings"][0]
    assert (
        item["numerator_krw"] == 200
        and item["denominator_krw"] == 800
        and item["ratio"] == 0.25
    )
    assert r["theme"]["evidence"]["holdings"][0]["numerator_krw"] == 200
    s.single_warn_bps = 2499
    complete = evaluate(b, s, today=b.as_of, settings_revision="synthetic-settings")
    assert complete["summary"]["concentration_applicable"] is True
    assert complete["summary"]["concentrated"][0]["numerator_krw"] == 200
    assert complete["summary"]["concentrated"][0]["ratio"] == item["ratio"]
    assert rules(evaluate(b, s, today=b.as_of))["security"]["level"] == "주의"
    s.single_check_bps = 2499
    assert rules(evaluate(b, s, today=b.as_of))["security"]["level"] == "점검 필요"


@pytest.mark.parametrize(
    "expense,level,months",
    [
        (None, "점검 필요", None),
        (0, "점검 필요", None),
        (100, "정상", 6),
        (200, "주의", 3),
        (201, "점검 필요", 600 / 201),
    ],
)
def test_emergency_current_expense_boundaries(expense, level, months):
    b = book()
    r = rules(
        evaluate(b, Settings(current_essential_monthly_krw=expense), today=b.as_of)
    )["emergency"]
    assert r["level"] == level and r["evidence"]["months"] == months


def test_short_term_goal_freshness_and_unverified_law_are_explicit():
    b = book()
    b.buckets[0].due = b.as_of + timedelta(days=365)
    b.assets[0].bucket_id = b.buckets[0].id
    b.buckets[0].target_krw = 1000
    s = Settings()
    r = rules(evaluate(b, s, today=b.as_of + timedelta(days=30)))
    assert r["freshness"]["level"] == "정상"
    assert r["short_term"]["level"] == "점검 필요"
    assert r["goal"]["status"] == "needs_input"
    assert r["protection"]["evidence"]["status"] == "needs_rule"
    assert r["protection"]["evidence"]["limit_krw"] is None
    assert r["tax_calendar"]["evidence"]["status"] == "needs_rule"
    s.bucket_monthly_contributions = {str(b.buckets[0].id): 0}
    r = rules(evaluate(b, s, today=b.as_of + timedelta(days=31)))
    assert r["goal"]["level"] == "주의" and r["goal"]["status"] == "evaluated"
    assert r["freshness"]["level"] == "주의"
    assert (
        rules(evaluate(b, s, today=b.as_of + timedelta(days=61)))["freshness"]["level"]
        == "점검 필요"
    )


def test_missing_identity_and_nonpositive_net_worth_never_claim_zero_concentration():
    b = book()
    r = rules(evaluate(b, Settings(), today=b.as_of))
    assert r["security"]["status"] == "needs_input"
    from app.ledger_v2 import LiabilityV2

    b.liabilities = [
        LiabilityV2(
            id=uuid4(),
            name="합성부채",
            balance_krw=800,
            annual_rate_bps=0,
            monthly_payment_krw=0,
        )
    ]
    s = Settings(security_ids={str(a.id): "same" for a in b.assets[:2]})
    r = rules(evaluate(b, s, today=b.as_of))
    assert r["security"]["evidence"]["holdings"][0]["ratio"] is None
    with pytest.raises(ValidationError):
        Settings(single_warn_bps=5001, single_check_bps=5000)


def test_settings_revision_report_owner_export_and_delete(hosted_database):
    c = activate(hosted_database, "review-owner@example.org")
    other = activate(hosted_database, "review-other@example.org")
    b = book()
    saved = put(c, None, b.model_dump(mode="json")).json()
    setting = c.get("/api/v1/review/settings").json()
    setting["settings"]["current_essential_monthly_krw"] = 100
    result = c.put(
        "/api/v1/review/settings",
        headers=WRITE,
        json={"revision": None, "settings": setting["settings"]},
    )
    assert result.status_code == 200, result.text
    assert (
        c.put(
            "/api/v1/review/settings",
            headers=WRITE,
            json={"revision": None, "settings": setting["settings"]},
        ).status_code
        == 409
    )
    assert (
        other.get("/api/v1/review/settings").json()["settings"][
            "current_essential_monthly_krw"
        ]
        is None
    )
    assert (
        other.put(
            "/api/v1/review/settings",
            headers=WRITE,
            json={
                "revision": result.json()["revision"],
                "settings": setting["settings"],
            },
        ).status_code
        == 409
    )
    assert other.get("/api/v1/review/report").status_code == 404
    report = c.get("/api/v1/review/report")
    assert report.status_code == 200, report.text
    assert report.json()["ledger_revision"] == saved["revision"]
    assert (
        c.post(
            "/api/v1/review/export", headers=WRITE, json={"password": "wrong"}
        ).status_code
        == 403
    )
    export = c.post("/api/v1/review/export", headers=WRITE, json={"password": PASSWORD})
    assert (
        export.status_code == 200
        and export.json()["settings"]["revision"] == result.json()["revision"]
    )
    assert (
        c.request(
            "DELETE",
            "/api/v1/account",
            headers=WRITE,
            json={"password": PASSWORD, "confirmation": "DELETE"},
        ).status_code
        == 204
    )
    with hosted_database.connect() as db:
        assert (
            db.execute("SELECT count(*) n FROM wealthlens.review_settings").fetchone()[
                "n"
            ]
            == 0
        )


def test_no_evaluated_signals_remain_distinct_from_unverified_rules():
    b = book()
    ids = [str(a.id) for a in b.assets[:2]]
    s = Settings(
        current_essential_monthly_krw=100,
        security_ids={i: "same" for i in ids},
        theme_tags={i: ["theme"] for i in ids},
    )
    result = evaluate(b, s, today=b.as_of)
    assert result["signal_count"] == 0 and result["input_required_count"] == 2


def test_maturity_ladder_window_and_optional_v1_emergency_buckets():
    from app.ledger import Workspace, Deposit

    b = book()
    asset = b.assets[2]
    b.deposits = [
        Deposit(
            asset_id=asset.id,
            opens=date(2026, 1, 1),
            matures=date(2027, 1, 19),
            annual_rate_bps=0,
        )
    ]
    r = rules(evaluate(b, Settings(), today=b.as_of))
    assert r["ladder"]["level"] == "주의"
    # Explicit v1 emergency selection, without guessing a bucket name or using P3 spending.
    raw = b.model_dump(mode="json")
    raw["deposits"] = []
    raw["version"] = 1
    for a in raw["accounts"]:
        for key in list(a):
            if key not in ("id", "name", "institution", "type", "opened", "maturity"):
                a.pop(key)
    for a in raw["assets"]:
        for key in list(a):
            if key not in (
                "id",
                "account_id",
                "bucket_id",
                "name",
                "type",
                "currency",
                "minor_value",
                "valuation_date",
                "quote",
                "csv_code",
            ):
                a.pop(key)
    for bucket in raw["buckets"]:
        for key in list(bucket):
            if key not in ("id", "name", "target_krw", "due"):
                bucket.pop(key)
    old = Workspace.model_validate(raw)
    s = Settings(
        current_essential_monthly_krw=100, emergency_bucket_ids=[old.buckets[0].id]
    )
    assert (
        rules(evaluate(old, s, today=old.as_of))["emergency"]["evidence"]["months"] == 6
    )


def test_known_goal_shortfall_is_not_hidden_by_another_missing_goal_input():
    from app.ledger_v2 import BucketV2

    b = book()
    b.buckets[0].target_krw = 1000
    b.buckets.append(
        BucketV2(id=uuid4(), name="입력미확인", target_krw=100, due=b.buckets[0].due)
    )
    s = Settings(bucket_monthly_contributions={str(b.buckets[0].id): 0})
    result = evaluate(b, s, today=b.as_of)
    goal = rules(result)["goal"]
    assert goal["status"] == "needs_input" and goal["has_verified_signal"]
    assert result["signal_count"] >= 1


def test_due_goal_uses_known_current_shortfall_without_requiring_future_savings():
    b = book()
    b.buckets[0].due = b.as_of
    b.buckets[0].target_krw = 1000
    goal = rules(evaluate(b, Settings(), today=b.as_of))["goal"]
    assert goal["status"] == "evaluated" and goal["level"] == "주의"
    assert goal["evidence"]["buckets"][0]["projected_krw"] == 600
