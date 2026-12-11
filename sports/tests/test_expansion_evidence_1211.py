import hashlib

from sports import expansion_settle as es
from sports.tests.test_expansion_settle import _seed, _f, _rv, _auth, _get, svc, env  # noqa: F401


def test_evidence_is_owner_only_and_saved_inputs_are_not_reconstructed(svc, monkeypatch, tmp_path):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    f = _f('f1', .7, 'over', 'A')
    f.update(projection=4.2, identity={'player_id':'original-player','event_id':'original-event'},
             inputs=[{'value':3,'known_at':'2026-11-01T12:00:00Z'}], p_over=.7, p_under=.3)
    _seed('soccer', [('f1','k1',f,[_rv(4)])])
    url = '/api/sports/admin/expansion/results?sport=soccer&evidence=1'
    assert _get(svc,url)[0] == 401
    assert _get(svc,url,_auth())[0] == 403
    code, body, _ = _get(svc,url,_auth('admin'))
    assert code == 200
    proof = body['rows'][0]['evidence']
    assert proof['forecast'] == f
    assert proof['missing_fields'] == [] and proof['review_id']
    c = es._reader('soccer')
    try:
        raw = c.execute('SELECT payload FROM forecasts WHERE id=?',('f1',)).fetchone()[0]
    finally:
        c.close()
    assert proof['payload_sha256'] == hashlib.sha256(raw.encode()).hexdigest()
    assert 'evidence' not in es.export('soccer')['rows'][0]
    assert _get(svc,url.replace('evidence=1','evidence=yes'),_auth('admin'))[0] == 400


def test_evidence_paginates_without_skips_and_marks_missing_or_large_payload(monkeypatch,tmp_path):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    rows=[]
    for i in range(28):
        f=_f(f'f{i}',.7,'over','A')
        if i==0:f['inputs']=['x'*es.EVIDENCE_ROW_BYTES]
        rows.append((f'f{i}',f'k{i}',f,[]))
    _seed('tennis',rows)
    a=es.export('tennis',limit=2000,evidence=True)
    assert len(a['rows']) == es.EVIDENCE_MAX and a['next']
    assert a['rows'][0]['evidence']['omitted']
    assert 'forecast' not in a['rows'][0]['evidence']
    assert 'inputs' in a['rows'][1]['evidence']['missing_fields']
    b=es.export('tennis',after=a['next'],limit=2000,evidence=True)
    assert [r['id'] for r in a['rows']+b['rows']] == [r[0] for r in rows]
    assert b['next'] is None
