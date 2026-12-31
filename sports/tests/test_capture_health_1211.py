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


def test_renewal_totals_are_private_to_hockey_and_never_loaded_from_files(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "_NHL_RENEWALS", {})
    fake = write(tmp_path, nhl_renewals={"unsafe": 500})
    fake.with_name("quote-status.json").write_bytes(fake.read_bytes())
    sources = dict(ENV, SCOUT_NEW_SPORTS_PRIZEPICKS="1")
    health.note_nhl_renewal("unsafe", 4, 1, 5, 1)
    health.note_nhl_renewal("ambiguous", True, 1, 5, 1)
    assert not health._NHL_RENEWALS
    health.note_nhl_renewal("ambiguous", 0, 0, 2, 1)
    health.note_nhl_renewal("one_update", 8, 1, 9, 1)
    rows = [r for r in health.status(tmp_path, env=sources, now=NOW) if "nhl_renewals" in r]
    assert len(rows) == 1 and (rows[0]["sport"], rows[0]["platform"]) == ("nhl", "prizepicks")
    assert rows[0]["nhl_renewals"] == {"ambiguous":1, "one_update":1, "over_rows":8, "both_rows":1,
                                      "issued_over":11, "issued_both":2}
    rows[0]["nhl_renewals"].clear()
    assert health._NHL_RENEWALS["ambiguous"] == 1


def test_only_nhl_pp_reports_bounded_continuity_codes(tmp_path):
    typed = write(tmp_path, nhl_continuity="memory", nhl_continuity_ms=135)
    assert "nhl_continuity" not in nhl(tmp_path)
    raw = json.loads(typed.read_text("utf-8"))
    def check(sport, code, ms):
        path = tmp_path / sport / "quote-status.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(dict(raw, sport=sport, nhl_continuity=code, nhl_continuity_ms=ms)))
        row = next(r for r in health.status(tmp_path, env={"SCOUT_NEW_SPORTS_PRIZEPICKS":"1"}, now=NOW)
                   if r["sport"] == sport)
        assert row["state"] == "fresh" and row["age_s"] == 0
        return {k:v for k,v in row.items() if k.startswith("nhl_continuity")}
    assert check("nhl","memory",135) == {"nhl_continuity":"memory","nhl_continuity_ms":135}
    assert check("nhl","recorded",0) == {"nhl_continuity":"recorded","nhl_continuity_ms":0}
    assert not check("cbb","memory",135)
    for code, ms in [("other",5), (["time"],2), ("missing",-1), ("time",True), ("error",60001)]:
        assert not check("nhl",code,ms)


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
