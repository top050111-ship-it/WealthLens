from datetime import date
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.budget_model import BudgetPlan, Actual
from app.budget_engine import analyze_budget, essential_source
from app.strict_csv import csv_text
from app.budgets import CSV_HEADERS
from test_hosted import activate, WRITE, PASSWORD
from test_p5_review import rules
from test_workspace_recovery import put


def plan():
    cid = uuid4()
    return BudgetPlan.model_validate(
        {
            "categories": [{"id": cid, "name": "합성 필수", "essential": True}],
            "budgets": [{"month": "2026-11", "category_id": cid, "amount_krw": 200}],
            "actuals": [
                {
                    "id": uuid4(),
                    "day": "2026-11-10",
                    "flow": "expense",
                    "category_id": cid,
                    "amount_krw": 100,
                },
                {
                    "id": uuid4(),
                    "day": "2026-11-01",
                    "flow": "income",
                    "amount_krw": 1000,
                },
            ],
            "months": [{"month": "2026-11", "complete": True}],
            "recurring": [
                {
                    "id": uuid4(),
                    "name": "합성 고정비",
                    "amount_krw": amount,
                    "cadence": cadence,
                    "next_payment": "2026-12-25",
                    "review_candidate": True,
                }
                for cadence, amount in [
                    ("weekly", 120),
                    ("monthly", 100),
                    ("quarterly", 300),
                    ("yearly", 1200),
                ]
            ],
        }
    )


def test_category_totals_cashflow_complete_month_and_recurring_normalization():
    p = plan()
    a = analyze_budget(p, today=date(2026, 12, 21))
    m = a["months"][0]
    assert (
        m["income_krw"] == 1000
        and m["spending_krw"] == 100
        and m["net_inflow_krw"] == 900
        and m["savings_rate"] == 0.9
    )
    assert m["essential_krw"] == 100 and m["complete"]
    assert (
        m["categories"][0]["share"] == 1
        and m["categories"][0]["budget_ratio"] == 0.5
        and m["categories"][0]["remaining_krw"] == 100
    )
    assert (
        a["monthly_fixed_krw"] == 820
    )  # Planned fixed bills are not added to actual spend.
    assert all(r["review_candidate"] for r in a["recurring"])
    p.actuals = p.actuals[:1]
    m = analyze_budget(p)["months"][0]
    assert (
        m["income_krw"] is None
        and m["net_inflow_krw"] is None
        and m["savings_rate"] is None
    )
    p.actuals.append(
        Actual(id=uuid4(), day=date(2026, 11, 1), flow="income", amount_krw=0)
    )
    m = analyze_budget(p)["months"][0]
    assert (
        m["income_krw"] == 0
        and m["net_inflow_krw"] == -100
        and m["savings_rate"] is None
    )


def test_completion_no_partial_month_inference_and_strict_reference_validation():
    p = plan()
    p.months[0].complete = False
    source = essential_source(p, None, None, month="2026-11")
    assert source["amount_krw"] is None and source["status"] == "manual_fallback"
    data = p.model_dump(mode="json")
    for change in [
        {"months": [{"month": date.today().strftime("%Y-%m"), "complete": True}]},
        {
            "budgets": [
                {
                    "month": "0000-01",
                    "category_id": str(p.categories[0].id),
                    "amount_krw": 1,
                }
            ]
        },
        {"actuals": [{**data["actuals"][0], "category_id": str(uuid4())}]},
    ]:
        with pytest.raises(ValidationError):
            BudgetPlan.model_validate({**data, **change})
    link = uuid4()
    data["actuals"][0]["transaction_id"] = str(link)
    data["actuals"][1]["transaction_id"] = str(link)
    with pytest.raises(ValidationError, match="하나의 거래"):
        BudgetPlan.model_validate(data)


def mutate(c, p, revision=None, ledger_revision=None, transaction_revision=None):
    payload = {
        "plan": p.model_dump(mode="json"),
        "revision": revision,
        "ledger_revision": ledger_revision,
        "transaction_revision": transaction_revision,
    }
    preview = c.post("/api/v1/budgets/preview", headers=WRITE, json=payload)
    assert preview.status_code == 200, preview.text
    assert (
        c.post(
            "/api/v1/budgets/commit",
            headers=WRITE,
            json={**payload, "expected_digest": "0" * 64},
        ).status_code
        == 409
    )
    response = c.post(
        "/api/v1/budgets/commit",
        headers=WRITE,
        json={**payload, "expected_digest": preview.json()["digest"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_independent_budget_backup_restore_reauth_idor_and_account_delete(
    hosted_database,
):
    c = activate(hosted_database, "p7-budget@example.org")
    p = plan()
    first = mutate(c, p)
    p.actuals[0].amount_krw = 120
    second = mutate(c, p, first["revision"])
    h = c.get("/api/v1/budgets/history").json()["entries"][0]
    payload = {
        "revision": second["revision"],
        "ledger_revision": None,
        "transaction_revision": None,
        "history_id": h["id"],
    }
    other = activate(hosted_database, "p7-other@example.org")
    other_saved = mutate(other, BudgetPlan())
    assert (
        other.post(
            "/api/v1/budgets/restore-preview",
            headers=WRITE,
            json={**payload, "revision": other_saved["revision"]},
        ).status_code
        == 404
    )
    preview = c.post("/api/v1/budgets/restore-preview", headers=WRITE, json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()["analysis"]["months"][0]["spending_krw"] == 100
    assert (
        c.post(
            "/api/v1/budgets/restore",
            headers=WRITE,
            json={
                **payload,
                "password": "wrong",
                "expected_digest": preview.json()["digest"],
            },
        ).status_code
        == 403
    )
    restored = c.post(
        "/api/v1/budgets/restore",
        headers=WRITE,
        json={
            **payload,
            "password": PASSWORD,
            "expected_digest": preview.json()["digest"],
        },
    )
    assert restored.status_code == 200, restored.text
    assert (
        c.get("/api/v1/budgets").json()["analysis"]["months"][0]["spending_krw"] == 100
    )
    assert (
        c.post(
            "/api/v1/budgets/export", headers=WRITE, json={"password": "wrong"}
        ).status_code
        == 403
    )
    exported = c.post(
        "/api/v1/budgets/export",
        headers=WRITE,
        json={"password": PASSWORD, "include_history": True},
    ).json()
    assert (
        len(exported["history"]) == 3
        and exported["budget"]["revision"] == restored.json()["revision"]
    )
    draft = c.post(
        "/api/v1/budgets/export",
        headers=WRITE,
        json={
            "password": PASSWORD,
            "basis": "draft",
            "draft": p.model_dump(mode="json"),
        },
    ).json()
    assert draft["metadata"]["basis"] == "draft" and draft["budget"]["revision"] is None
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
            db.execute("SELECT count(*) n FROM wealthlens.budget_books").fetchone()["n"]
            == 1
        )  # Other owner stays.
        assert (
            db.execute("SELECT count(*) n FROM wealthlens.budget_history").fetchone()[
                "n"
            ]
            == 1
        )


def test_budget_and_actual_csv_duplicates_row_errors_and_preimport_restore(
    hosted_database,
):
    c = activate(hosted_database, "p7-csv@example.org")
    p = plan()
    p.actuals = []
    first = mutate(c, p)
    values = {k: "" for k in CSV_HEADERS}
    values.update(
        day="2026-11-15",
        flow="expense",
        category_id=str(p.categories[0].id),
        amount_krw="30",
        memo='합성, "메모"\n기록',
    )
    text = csv_text(CSV_HEADERS, [[values[k] for k in CSV_HEADERS]] * 2)
    payload = {
        "revision": first["revision"],
        "ledger_revision": None,
        "transaction_revision": None,
        "plan": p.model_dump(mode="json"),
        "csv_text": text,
    }
    preview = c.post("/api/v1/budgets/csv-preview", headers=WRITE, json=payload)
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert (
        result["can_import"]
        and result["report"]["accepted"] == 1
        and len(result["report"]["duplicates"]) == 1
    )
    assert result["preview"]["plan"]["months"][0]["complete"] is False
    assert c.get("/api/v1/budgets").json()["plan"]["actuals"] == []
    for text in [
        "bad,header\n",
        csv_text(CSV_HEADERS, [[values[k] for k in CSV_HEADERS]]) + "\ufffd",
    ]:
        assert (
            c.post(
                "/api/v1/budgets/csv-preview",
                headers=WRITE,
                json={**payload, "csv_text": text},
            ).status_code
            == 422
        )
    invalid = csv_text(CSV_HEADERS, [["bad width"]])
    bad = c.post(
        "/api/v1/budgets/csv-preview",
        headers=WRITE,
        json={**payload, "csv_text": invalid},
    ).json()
    assert bad["report"]["errors"][0]["line"] == 2 and not bad["can_import"]
    budget_header = ("month", "category_id", "amount_krw")
    monthly = csv_text(
        budget_header,
        [
            ["2026-10", str(p.categories[0].id), 300],
            ["2026-11", str(p.categories[0].id), 200],
        ],
    )
    budget_preview = c.post(
        "/api/v1/budgets/csv-preview",
        headers=WRITE,
        json={**payload, "kind": "budgets", "csv_text": monthly},
    )
    assert budget_preview.status_code == 200, budget_preview.text
    assert (
        budget_preview.json()["report"]["accepted"] == 1
        and len(budget_preview.json()["report"]["duplicates"]) == 1
    )

    imported = BudgetPlan.model_validate(result["preview"]["plan"])
    second = mutate(c, imported, first["revision"])
    entry = c.get("/api/v1/budgets/history").json()["entries"][0]
    restore = {
        "revision": second["revision"],
        "ledger_revision": None,
        "transaction_revision": None,
        "history_id": entry["id"],
    }
    before = c.post(
        "/api/v1/budgets/restore-preview", headers=WRITE, json=restore
    ).json()
    assert before["plan"]["actuals"] == []
    response = c.post(
        "/api/v1/budgets/restore",
        headers=WRITE,
        json={**restore, "password": PASSWORD, "expected_digest": before["digest"]},
    )
    assert response.status_code == 200, response.text
    assert c.get("/api/v1/budgets").json()["plan"]["actuals"] == []


def test_transaction_links_fail_closed_after_void_and_p5_uses_only_complete_actual_month(
    hosted_database,
):
    from test_p6_transactions import fixture, trade
    from test_p6_csv import commit

    b, t = fixture()
    c = activate(hosted_database, "p7-linked@example.org")
    ledger = put(c, None, b.model_dump(mode="json")).json()
    t.trades = [trade(b, "withdraw", amount_minor=100, traded_on="2026-11-10")]
    tx = commit(
        c,
        {
            "revision": None,
            "ledger_revision": ledger["revision"],
            "plan": t.model_dump(mode="json"),
        },
    )
    p = plan()
    p.actuals = p.actuals[:1]
    p.actuals[0].transaction_id = t.trades[0].id
    budget = mutate(
        c, p, ledger_revision=ledger["revision"], transaction_revision=tx["revision"]
    )
    settings = {
        "current_expense_source": "budget",
        "current_essential_monthly_krw": 200,
        "budget_actual_month": "2026-11",
    }
    s = c.put(
        "/api/v1/review/settings",
        headers=WRITE,
        json={"revision": None, "settings": settings},
    )
    assert s.status_code == 200, s.text
    report = c.get("/api/v1/review/report").json()
    evidence = rules(report)["emergency"]["evidence"]
    assert evidence["denominator_krw"] == 100 and evidence["months"] == 6
    assert evidence["expense_provenance"]["status"] == "actual_complete_month"
    t.trades[0].voided = True
    commit(
        c,
        {
            "revision": tx["revision"],
            "ledger_revision": ledger["revision"],
            "plan": t.model_dump(mode="json"),
        },
    )
    current = c.get("/api/v1/budgets").json()
    assert (
        current["analysis"]["issues"]
        and current["analysis"]["months"][0]["spending_krw"] is None
    )
    evidence = rules(c.get("/api/v1/review/report").json())["emergency"]["evidence"]
    assert evidence["denominator_krw"] == 200 and evidence["months"] == 3
    assert evidence["expense_provenance"]["status"] == "manual_fallback"
    options = c.get("/api/v1/budgets/options").json()
    assert options["transactions"] == []
    assert (
        current["revision"] == budget["revision"]
    )  # Read does not silently edit the saved records.


def test_investment_transactions_never_become_household_consumption():
    from test_p6_transactions import fixture, trade
    from app.budget_engine import linked_amount

    b, t = fixture()
    buy = trade(b)
    expense = Actual(
        id=uuid4(),
        day=buy.traded_on,
        flow="expense",
        category_id=uuid4(),
        amount_krw=20,
    )
    income = Actual(id=uuid4(), day=buy.traded_on, flow="income", amount_krw=20)
    assert linked_amount(expense, buy) is None and linked_amount(income, buy) is None
    saving = Actual(id=uuid4(), day=buy.traded_on, flow="saving", amount_krw=20)
    assert linked_amount(saving, buy) == 20


def test_default_expense_month_is_last_calendar_month_and_older_month_needs_selection():
    p = plan()
    fallback = essential_source(p, None, None, today=date(2027, 1, 15))
    assert fallback["amount_krw"] is None and fallback["month"] == "2026-12"
    selected = essential_source(p, None, None, month="2026-11", today=date(2027, 1, 15))
    assert selected["amount_krw"] == 100 and selected["month"] == "2026-11"


def test_expired_budget_history_is_filtered_purged_and_future_raw_export_remains_available(
    hosted_database, monkeypatch
):
    from app import budgets

    c = activate(hosted_database, "p7-expiry@example.org")
    p = plan()
    first = mutate(c, p)
    monkeypatch.setattr(budgets, "HISTORY_DAYS", 0)
    assert c.get("/api/v1/budgets/history").json()["entries"] == []
    assert (
        c.post(
            "/api/v1/budgets/export",
            headers=WRITE,
            json={"password": PASSWORD, "include_history": True},
        ).json()["history"]
        == []
    )
    with hosted_database.connect() as db:
        budgets.purge_expired_budget_history(db)
    assert c.get("/api/v1/budgets").json()["pruned_count"] == 1
    with hosted_database.connect() as db:
        db.execute(
            "UPDATE wealthlens.budget_books SET document=jsonb_set(document,'{version}','2'::jsonb)"
        )
    assert c.get("/api/v1/budgets").status_code == 409
    raw = c.post("/api/v1/budgets/export", headers=WRITE, json={"password": PASSWORD})
    assert raw.status_code == 200 and raw.json()["budget"]["document"]["version"] == 2
    assert (
        c.post(
            "/api/v1/budgets/preview",
            headers=WRITE,
            json={
                "revision": first["revision"],
                "ledger_revision": None,
                "transaction_revision": None,
                "plan": p.model_dump(mode="json"),
            },
        ).status_code
        == 409
    )


def test_completed_month_without_actual_expenses_uses_manual_fallback():
    from app.review_report import Settings, evaluate
    from test_p5_review import book

    p = plan()
    p.actuals = []
    source = essential_source(p, None, None, month="2026-11")
    assert source["amount_krw"] is None and source["status"] == "manual_fallback"
    p.actuals = [
        Actual(id=uuid4(), day=date(2026, 11, 1), flow="income", amount_krw=100)
    ]
    source = essential_source(p, None, None, month="2026-11")
    evidence = rules(
        evaluate(
            book(),
            Settings(
                current_expense_source="budget", current_essential_monthly_krw=200
            ),
            actual_expense=source,
        )
    )["emergency"]["evidence"]
    assert evidence["denominator_krw"] == 200 and evidence["months"] == 3
