import json
from pathlib import Path
import subprocess
import sys
import unicodedata

import pytest
from pydantic import ValidationError

from app.hosted_db import validate_dsn
from app.ledger import Workspace, ledger_summary
from test_hosted import PASSWORD, WRITE, activate, workbook
from test_tax_rules import synthetic_isa, synthetic_pension


@pytest.mark.parametrize('path,word', [('/api/v1/forecasts', '전망'), ('/api/v1/tax/evaluate', '세제'), ('/api/v1/auth/password', '인증')])
def test_b11_validation_detail_matches_route(hosted_database, path, word):
    client = activate(hosted_database, 'validation-context@example.org')
    response = client.post(path, headers=WRITE, json={})
    assert response.status_code == 422 and word in response.json()['detail']
    assert '장부 백업' not in response.json()['detail']


def test_b13_interest_only_debt_warns_without_calling_it_negative_amortization():
    data = workbook()
    data['liabilities'][0].update(balance_krw=10000, annual_rate_bps=1200, monthly_payment_krw=100)
    debt, = ledger_summary(Workspace.model_validate(data))['next_debt_payments']
    assert debt['interest_only'] and not debt['negative_amortization']


@pytest.mark.parametrize('factory,updates', [
    (synthetic_isa, {'annual_limit_krw': 0}), (synthetic_isa, {'excess_tax_bps': 0}),
    (synthetic_pension, {'pension_credit_ceiling_krw': 0}), (synthetic_pension, {'regular_credit_bps': 0}),
])
def test_b14_zero_limits_and_tax_rates_are_rejected(factory, updates):
    with pytest.raises(ValidationError):
        factory(**updates)


def test_b14_partial_year_metadata_and_ignored_income_are_explicit(tmp_path, monkeypatch):
    from app.tax_rules import available_rules, PensionAssessment, evaluate
    rule = synthetic_isa().model_dump(mode='json')
    path = tmp_path / 'synthetic-partial.json'
    path.write_text(json.dumps([dict(rule, effective_to='2024-06-30'), dict(rule, id='synthetic-second', effective_from='2024-07-01')]))
    monkeypatch.setenv('WEALTHLENS_TAX_CATALOG', str(path))
    rules = available_rules(None)
    assert rules['years'] == [2024]
    assert rules['rules'][0]['effective_to'] == '2024-06-30'
    request = PensionAssessment(kind='pension', as_of='2024-06-01', income_basis='employment', employment_income_krw=1000,
                                comprehensive_income_krw=2000, pension_paid_krw=100, other_eligible_pension_paid_krw=0)
    assert evaluate(request, [synthetic_pension()])['ignored_income_fields'] == ['comprehensive_income_krw']


def test_b14_synthetic_example_catalog_is_valid_and_not_a_default(monkeypatch):
    from app.tax_rules import Catalog, read_catalog
    path = Path(__file__).with_name('fixtures') / 'synthetic-tax-catalog.json'
    rules = Catalog.validate_json(path.read_text())
    assert len(rules) >= 3 and all(rule.id.startswith('synthetic-') for rule in rules)
    monkeypatch.delenv('WEALTHLENS_TAX_CATALOG', raising=False)
    assert read_catalog()['status'] == 'missing_catalog'


@pytest.mark.parametrize('path,method', [('/api/v1/workspace/export', 'POST'), ('/api/v1/auth/password', 'POST'), ('/api/v1/account', 'DELETE')])
def test_b15_legacy_password_failures_explain_relogin(hosted_database, path, method):
    from app.hosted_auth import passwords
    client = activate(hosted_database, 'legacy-guidance@example.org')
    phrase = '합성 계정 암호 구문입니다'
    with hosted_database.connect() as db:
        db.execute('UPDATE wealthlens.accounts SET password_hash = %s', (passwords.hash(unicodedata.normalize('NFD', phrase)),))
    body = {'password': phrase}
    if path.endswith('/export'):
        body['workspace'] = workbook()
    elif path.endswith('/password'):
        body['new_password'] = PASSWORD
    else:
        body['confirmation'] = 'DELETE'
    response = client.request(method, path, headers=WRITE, json=body)
    assert response.status_code == 403 and '다시 로그인' in response.json()['detail']


@pytest.mark.parametrize('environment,dsn', [
    ({'PGHOST': 'db.example.org'}, 'dbname=synthetic'),
    ({'PGHOSTADDR': '203.0.113.1'}, 'host=localhost dbname=synthetic'),
    ({'PGHOST': 'db.example.org', 'PGSSLMODE': 'disable'}, 'dbname=synthetic'),
    ({'PGSERVICE': 'synthetic-service'}, 'host=127.0.0.1 dbname=synthetic'),
])
def test_b16_environment_cannot_hide_remote_or_service_connections(monkeypatch, environment, dsn):
    for key in ('PGHOST', 'PGHOSTADDR', 'PGSSLMODE', 'PGSERVICE'):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        validate_dsn(dsn)


def test_b16_verified_environment_destination_is_passed_explicitly_to_libpq(monkeypatch):
    from app.hosted_db import HostedConfig
    from unittest.mock import Mock
    monkeypatch.delenv('PGSERVICE', raising=False)
    monkeypatch.delenv('PGHOSTADDR', raising=False)
    monkeypatch.setenv('PGHOST', 'db.example.org')
    monkeypatch.setenv('PGSSLMODE', 'verify-full')
    connect = Mock()
    monkeypatch.setattr('app.hosted_db.psycopg.connect', connect)
    HostedConfig('dbname=synthetic', 'https://example.org').connect()
    assert connect.call_args.kwargs['host'] == 'db.example.org'
    assert connect.call_args.kwargs['sslmode'] == 'verify-full'


def test_b17_api_and_maintenance_have_separate_timeouts(hosted_database, monkeypatch):
    from app.hosted_db import HostedConfig, migrate
    from app.hosted_cli import main
    with hosted_database.connect() as db:
        assert db.execute('SHOW statement_timeout').fetchone()['statement_timeout'] == '15s'
    with hosted_database.connect(maintenance=True) as db:
        assert db.execute('SHOW statement_timeout').fetchone()['statement_timeout'] == '2min'
    original, modes = HostedConfig.connect, []
    def connect(self, *, maintenance=False):
        modes.append(maintenance)
        return original(self, maintenance=maintenance)
    monkeypatch.setattr(HostedConfig, 'connect', connect)
    migrate(hosted_database)
    monkeypatch.setattr(sys, 'argv', ['hosted_cli', 'purge-expired'])
    main()
    # Maintenance may commit authentication cleanup before account/document locks.
    assert len(modes) >= 2 and all(modes)


def test_b18_standalone_worker_logs_json_failure_reason():
    result = subprocess.run([sys.executable, '-c', "from app.forecast_jobs import logger; logger.warning('forecast_failed', extra={'failure_reason': 'deadline'})"],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stderr) == {'event': 'forecast_failed', 'level': 'WARNING', 'failure_reason': 'deadline'}
