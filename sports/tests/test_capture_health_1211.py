import json
from sports.new_sports import capture_health as health


ENV = {'SCOUT_NEW_SPORTS_UNDERDOG':'1'}
NOW = 10000


def write(root, **changes):
    p = root / 'nhl' / 'underdog-quote-status.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dict(status='captured', sport='nhl', checked_at=NOW, received=10,
                                offers=3, history_error=None, **changes)), encoding='utf-8')
    return p


def nhl(root, **kw):
    return next(r for r in health.status(root, env=ENV, now=kw.get('now', NOW)) if r['sport']=='nhl')


def test_off_is_read_only_and_missing_does_not_create_files(tmp_path):
    assert health.status(tmp_path,env={},now=NOW)==[]
    rows=health.status(tmp_path,env=ENV,now=NOW)
    assert rows and all(r['state']=='missing' for r in rows)
    assert not list(tmp_path.iterdir())
    assert not health.alerts(rows,100)
    assert len(health.alerts(rows,1801))==len(rows)


def test_capture_counts_are_distinct_from_worker_health(tmp_path):
    write(tmp_path, excluded={'unsupported_market': 7})
    r = nhl(tmp_path, now=NOW+301)
    assert r['state'] == 'fresh' and not r['within_quote_window']
    assert r['received'] == 10 and r['offers'] == 3 and r['excluded'] == {'unsupported_market': 7}
    assert nhl(tmp_path, now=NOW+300)['within_quote_window']


def test_status_age_is_not_refreshed_by_reading(tmp_path):
    p=write(tmp_path); original=p.read_bytes()
    assert nhl(tmp_path)['state']=='fresh'
    assert nhl(tmp_path,now=NOW+601)['state']=='stale'
    assert p.read_bytes()==original


def test_provider_retry_and_archive_failure_are_not_healthy_exits(tmp_path):
    p=write(tmp_path)
    p.write_text(json.dumps({'status':'retry_scheduled','sport':'nhl','checked_at':NOW,
                            'error':'HTTP 429','retry_at':NOW+900}))
    r=nhl(tmp_path)
    assert r['state']=='provider_retry' and r['retry_at']==NOW+900
    assert health.alerts([r])
    p.write_text(json.dumps({'status':'captured','sport':'nhl','checked_at':NOW,'history_error':'disk_reserve'}))
    assert nhl(tmp_path)['state']=='history_write_failed'


def test_empty_feed_is_not_failed_but_must_keep_refreshing(tmp_path):
    p=write(tmp_path)
    d=json.loads(p.read_text());d['received']=0;p.write_text(json.dumps(d))
    assert nhl(tmp_path,now=NOW+300)['state']=='empty'
    assert not health.alerts([nhl(tmp_path,now=NOW+300)])
    assert nhl(tmp_path,now=NOW+601)['state']=='stale'


def test_malformed_and_future_status_fail_closed_without_breaking_other_sports(tmp_path):
    p=write(tmp_path)
    for payload in ('null','[]','{','x'*(health.MAX_BYTES+1),
                    json.dumps({'sport':'nhl','checked_at':NOW+100,'status':'captured'}),
                    json.dumps({'sport':'cbb','checked_at':NOW,'status':'captured'})):
        p.write_text(payload)
        rows=health.status(tmp_path,env=ENV,now=NOW)
        assert next(r for r in rows if r['sport']=='nhl')['state']=='unreadable'
        assert len(rows)>1


def test_provider_override_does_not_enable_disabled_provider(tmp_path):
    rows=health.status(tmp_path,env={'SCOUT_NEW_SPORTS_HISTORY':'1',
        'SCOUT_NEW_SPORTS_PRIZEPICKS':'0','SCOUT_NEW_SPORTS_UNDERDOG':'1'},now=NOW)
    assert {r['platform'] for r in rows}=={'underdog'}
