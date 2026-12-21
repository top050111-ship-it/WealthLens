"""Synthetic regression cases for A1 version dispatch and A10 recovery history."""
from copy import deepcopy

from psycopg.types.json import Jsonb

from test_hosted import PASSWORD, WRITE, activate, workbook


def put(client, revision, document):
    return client.put('/api/v1/workspace', headers=WRITE, json={'revision': revision, 'workspace': document})


def test_control_character_read_replace_and_raw_preservation(hosted_database):
    client = activate(hosted_database, 'legacy-controls@example.org')
    original = put(client, None, workbook()).json()
    damaged = deepcopy(original['workspace'])
    damaged['accounts'][0]['name'] = '합성\x01계좌'
    damaged['journal'][0]['hypothesis'] = '원문\x02보존\n탭\t허용'
    with hosted_database.connect() as db:
        db.execute('UPDATE wealthlens.workspaces SET document = %s', (Jsonb(damaged),))
    read = client.get('/api/v1/workspace')
    assert read.status_code == 200, read.text
    recovered = read.json()
    assert recovered['workspace']['accounts'][0]['name'] == '합성 계좌'
    assert recovered['workspace']['journal'][0]['hypothesis'] == '원문 보존\n탭\t허용'
    assert recovered['normalized_legacy_text'] is True
    raw = client.post('/api/v1/workspace/raw', headers=WRITE, json={'password': PASSWORD})
    assert raw.status_code == 200 and raw.json()['workspace'] == damaged
    for route in ('validate', 'merge-journal'):
        response = client.post('/api/v1/workspace/' + route, headers=WRITE,
                               json={'revision': original['revision'], 'workspace': recovered['workspace']})
        assert response.status_code == 200, response.text
    saved = put(client, original['revision'], recovered['workspace'])
    assert saved.status_code == 200, saved.text
    historical = client.post('/api/v1/workspace/raw', headers=WRITE,
                             json={'password': PASSWORD, 'revision': original['revision']})
    assert historical.json()['workspace'] == damaged
    history = client.get('/api/v1/workspace/history').json()
    assert history['entries'][0]['schema_valid'] is False


def test_future_versions_cannot_be_overwritten_but_can_be_downloaded(hosted_database):
    client = activate(hosted_database, 'future-version@example.org')
    data = workbook()
    original = put(client, None, data).json()
    future = dict(data, version=99)
    with hosted_database.connect() as db:
        db.execute('UPDATE wealthlens.workspaces SET document = %s', (Jsonb(future),))
    read = client.get('/api/v1/workspace')
    assert read.status_code == 409
    assert put(client, original['revision'], data).status_code == 409
    for route in ('validate', 'merge-journal'):
        assert client.post('/api/v1/workspace/' + route, headers=WRITE,
                           json={'revision': original['revision'], 'workspace': data}).status_code == 409
    assert client.post('/api/v1/workspace/raw', headers=WRITE, json={'password': PASSWORD}).json()['workspace'] == future
    for version in (2, True, '1', None):
        assert put(client, original['revision'], dict(data, version=version)).status_code == 422
    missing = deepcopy(data)
    missing.pop('version')
    assert put(client, original['revision'], missing).status_code == 422


def test_matching_revision_can_replace_invalid_known_version(hosted_database):
    client = activate(hosted_database, 'invalid-known@example.org')
    data = workbook()
    original = put(client, None, data).json()
    damaged = dict(data, assets=[None])
    with hosted_database.connect() as db:
        db.execute('UPDATE wealthlens.workspaces SET document = %s', (Jsonb(damaged),))
    assert client.get('/api/v1/workspace').status_code == 409
    assert put(client, str(__import__('uuid').uuid4()), data).status_code == 409
    replaced = put(client, original['revision'], data)
    assert replaced.status_code == 200, replaced.text
    raw = client.post('/api/v1/workspace/raw', headers=WRITE,
                      json={'password': PASSWORD, 'revision': original['revision']})
    assert raw.json()['workspace'] == damaged


def test_history_restore_is_owner_scoped_authenticated_and_revision_checked(hosted_database):
    client = activate(hosted_database, 'recovery-owner@example.org')
    other = activate(hosted_database, 'recovery-other@example.org')
    first = put(client, None, workbook()).json()
    changed = deepcopy(first['workspace'])
    changed['spending_krw'] = 123
    changed['journal'].append(dict(changed['journal'][0], version=2, conclusion='supported'))
    second = put(client, first['revision'], changed).json()
    history = client.get('/api/v1/workspace/history').json()
    assert history['current']['revision'] == second['revision']
    entry, = history['entries']
    assert entry['revision'] == first['revision'] and entry['schema_valid']
    assert entry['saved_at'] and entry['archived_at'] and len(entry['document_hash']) == 64
    assert other.get('/api/v1/workspace/history').json()['entries'] == []
    body = {'revision': second['revision'], 'source_revision': first['revision'], 'password': PASSWORD}
    assert other.post('/api/v1/workspace/restore', headers=WRITE, json=body).status_code == 404
    assert client.post('/api/v1/workspace/restore', headers=WRITE,
                       json=dict(body, password='wrong synthetic password')).status_code == 403
    restored = client.post('/api/v1/workspace/restore', headers=WRITE, json=body)
    assert restored.status_code == 200, restored.text
    value = restored.json()
    assert value['workspace']['spending_krw'] == first['workspace']['spending_krw']
    assert value['workspace']['journal'] == changed['journal']  # published journal remains append-only
    assert value['revision'] not in (first['revision'], second['revision'])
    assert client.post('/api/v1/workspace/restore', headers=WRITE, json=body).status_code == 409
    raw = client.post('/api/v1/workspace/raw', headers=WRITE,
                      json={'revision': second['revision'], 'password': PASSWORD})
    assert raw.json()['workspace'] == second['workspace']
    assert other.post('/api/v1/workspace/raw', headers=WRITE,
                      json={'revision': first['revision'], 'password': PASSWORD}).status_code == 404
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.workspace_history SET archived_at = now() - interval '31 days'")
    assert client.get('/api/v1/workspace/history').json()['entries'] == []
    assert client.post('/api/v1/workspace/raw', headers=WRITE,
                       json={'revision': first['revision'], 'password': PASSWORD}).status_code == 404


def test_history_retention_is_configurable_and_account_deletion_cascades(hosted_database, monkeypatch):
    import app.workspace as workspace
    monkeypatch.setattr(workspace, 'HISTORY_MAX_ENTRIES', 2)
    client = activate(hosted_database, 'recovery-retention@example.org')
    saved = put(client, None, workbook()).json()
    for index in range(4):
        data = dict(saved['workspace'], spending_krw=index)
        saved = put(client, saved['revision'], data).json()
    assert len(client.get('/api/v1/workspace/history').json()['entries']) == 2
    assert client.request('DELETE', '/api/v1/account', headers=WRITE,
                          json={'password': PASSWORD, 'confirmation': 'DELETE'}).status_code == 204
    with hosted_database.connect() as db:
        assert db.execute('SELECT count(*) AS n FROM wealthlens.workspace_history').fetchone()['n'] == 0


def test_history_metadata_pruning_notice_and_saved_export_basis(hosted_database, monkeypatch):
    import app.workspace as workspace
    monkeypatch.setattr(workspace, 'HISTORY_MAX_ENTRIES', 1)
    client = activate(hosted_database, 'p5-history@example.org')
    saved = put(client, None, workbook()).json()
    old = saved['revision']
    draft = dict(saved['workspace'], spending_krw=345)
    saved = put(client, old, draft).json()
    conflict = put(client, old, dict(draft, spending_krw=678))
    assert conflict.status_code == 409
    history = client.get('/api/v1/workspace/history').json()
    assert len(history['entries']) == 1 and history['pruned_count'] == 0
    assert history['current']['schema_version'] == 1
    assert history['entries'][0]['item_counts']['assets'] == len(draft['assets'])
    saved = put(client, saved['revision'], draft).json()
    history = client.get('/api/v1/workspace/history').json()
    assert history['pruned_count'] == 1 and history['pruned_at']
    result = client.post('/api/v1/workspace/export', headers=WRITE, json={'password':PASSWORD,'workspace':dict(draft,spending_krw=999)}).json()
    assert result['workspace']['spending_krw'] == 345
    assert result['metadata']['revision'] == saved['revision'] and result['metadata']['basis'] == 'saved'
    result = client.post('/api/v1/workspace/export', headers=WRITE, json={'password':PASSWORD,'workspace':dict(draft,spending_krw=999),'basis':'draft'}).json()
    assert result['workspace']['spending_krw'] == 999 and result['metadata']['revision'] is None


def test_maintenance_retention_updates_owner_cleanup_notice(hosted_database):
    from app.workspace import purge_expired_history
    client=activate(hosted_database,'p5-maintenance@example.org')
    saved=put(client,None,workbook()).json()
    put(client,saved['revision'],saved['workspace'])
    with hosted_database.connect() as db:
        db.execute("UPDATE wealthlens.workspace_history SET archived_at=now()-interval '31 days'")
        purge_expired_history(db)
    history=client.get('/api/v1/workspace/history').json()
    assert history['pruned_count']==1 and history['pruned_at']
    assert history['entries']==[]
