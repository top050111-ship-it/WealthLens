import json
from datetime import date

from test_hosted import WRITE, activate
from test_tax_rules import synthetic_isa


def test_b3_deadline_conflict_explains_delete_and_resubmit(hosted_database):
    from app.forecast_jobs import run_next
    from app.forecast import ForecastInterrupted
    from test_forecast import example
    from unittest.mock import patch
    client = activate(hosted_database, 'b3@example.org')
    data = example()
    assert client.post('/api/v1/forecasts', headers=WRITE, json=data).status_code == 202
    with patch('app.forecast_jobs.run_forecast', side_effect=ForecastInterrupted('deadline')):
        assert run_next(hosted_database)
    response = client.post('/api/v1/forecasts', headers=WRITE, json=data)
    assert response.status_code == 409 and '작업 삭제 후 재제출' in response.json()['detail']


def test_b4_future_conflicts_warn_before_activation_and_quarantine_on_activation(tmp_path, monkeypatch, caplog):
    import app.tax_rules as tax
    current = synthetic_isa().model_dump(mode='json')
    future = synthetic_isa(id='synthetic-future', verified_at=date(9999, 1, 1)).model_dump(mode='json')
    path = tmp_path / 'synthetic-pending.json'
    path.write_text(json.dumps([current, future]))
    monkeypatch.setenv('WEALTHLENS_TAX_CATALOG', str(path))
    catalog = tax.read_catalog()
    assert catalog['rejected'] == 0
    warning, = tax.available_rules(None)['warnings']
    assert warning['activation_date'] == '9999-01-01' and warning['reason'] == 'overlap'
    assert 'tax_rules_pending_conflict' in caplog.text
    activated = tax.cached_catalog(str(path), path.stat().st_mtime_ns, path.stat().st_size, date(9999, 1, 1))
    assert activated['rejected'] == 2 and activated['rules'] == []


def test_b7_restoring_a_branch_twice_is_idempotent_and_extends_existing_branch():
    from app.workspace import merge_journal
    from test_hosted import workbook
    original = workbook()['journal']
    incoming = [dict(original[0], hypothesis='합성 분기')]
    merged, forks = merge_journal(original, incoming)
    assert len(forks) == 1
    again, forks = merge_journal(merged, incoming)
    assert again == merged and forks == []
    extended, forks = merge_journal(merged, incoming + [dict(incoming[0], version=2)])
    assert forks == [] and len(extended) == 3
    assert extended[-1]['id'] == merged[-1]['id']


def test_b7_multiple_divergent_extensions_use_the_accumulated_history():
    from uuid import uuid4
    from app.workspace import merge_journal
    from app.ledger import Workspace
    from test_hosted import workbook
    data = workbook()
    original = data['journal'][0]
    branch = dict(original, id=str(uuid4()), restored_from=original['id'], hypothesis='합성 분기')
    incoming = []
    for conclusion in ('supported', 'refuted'):
        identity = str(uuid4())
        incoming.extend([dict(branch, id=identity), dict(branch, id=identity, version=2, conclusion=conclusion)])
    published = [original, branch]
    merged, _ = merge_journal(published, incoming)
    Workspace.model_validate(dict(data, journal=merged))
    assert len(merged) == 5 and merged[:2] == published
    again, forks = merge_journal(merged, incoming)
    assert again == merged and forks == []
