import hashlib
import json
import sqlite3

from sports.new_sports import readiness

NOW = '2026-12-11T12:00:00+00:00'


def history(root, sport='cbb', payload_sport=None):
    directory = root/sport
    directory.mkdir(parents=True)
    path = directory/'history.db'
    row = dict(sport=payload_sport or sport, player_id=sport+':p', event_id=sport+':e',
               start='2026-12-10T12:00:00+00:00', observed_at=NOW, known_at=NOW)
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE observations(sport,player,event,start,observed,payload)')
    con.execute('INSERT INTO observations VALUES(?,?,?,?,?,?)',
                (sport, sport+':p', sport+':e', row['start'], NOW, json.dumps(row)))
    con.commit()
    con.close()
    return path


def test_read_only_checks_leave_original_database_bytes_unchanged(tmp_path):
    path = history(tmp_path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    report = readiness.inspect(tmp_path, ['cbb'], now=NOW)
    assert report['sports']['cbb']['history']['completed']
    assert report['sports']['cbb']['history']['problems'] == []
    assert report['member_ready'] is False
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert not (tmp_path/'cbb'/'history.db-wal').exists()


def test_cross_sport_payload_is_not_reported_as_healthy(tmp_path):
    history(tmp_path, payload_sport='nba')
    result = readiness.inspect(tmp_path, ['cbb'], now=NOW)['sports']['cbb']['history']
    assert result['invalid_sampled_payloads'] == 1
    assert 'invalid_sampled_payload' in result['problems']


def test_wrong_database_namespace_and_timeout_fail_closed(tmp_path):
    path = history(tmp_path)
    con = sqlite3.connect(path)
    con.execute("UPDATE observations SET player='nba:p'")
    con.commit()
    con.close()
    assert readiness.database(path, 'cbb')['wrong_sport_rows'] == 1
    # A zero budget must not turn an interrupted large scan into a pass.
    con = sqlite3.connect(path)
    con.executemany('INSERT INTO observations SELECT * FROM observations LIMIT 1', [()] * 2000)
    con.commit()
    con.close()
    assert readiness.database(path, 'cbb', seconds=0)['completed'] is False


def test_missing_database_is_not_created_and_empty_feed_is_distinct(tmp_path):
    r = readiness.inspect(tmp_path, ['nhl'], now=NOW)
    assert r['sports']['nhl']['history']['problems'] == ['missing_history']
    assert not (tmp_path/'nhl').exists()
    directory = tmp_path/'nhl'
    directory.mkdir()
    (directory/'offers.json').write_text(json.dumps({'sport':'nhl', 'built_at':NOW, 'offers':[]}))
    r = readiness.inspect(tmp_path, ['nhl'], now=NOW)
    assert r['sports']['nhl']['providers']['prizepicks']['state'] == 'no_current_offers'
    assert r['sports']['nhl']['providers']['underdog']['state'] == 'not_captured'


def test_stale_rows_and_unoffered_side_fail_even_with_fresh_file(tmp_path):
    directory = tmp_path/'valorant'
    directory.mkdir()
    row = {'sport':'valorant','platform':'underdog','line':15.5,'sides':['under','unknown'],
           'observed_at':'2026-12-10T12:00:00+00:00','start':'2026-12-12T12:00:00+00:00'}
    path = directory/'underdog-offers.json'
    path.write_text(json.dumps({'sport':'valorant','built_at':NOW,'offers':[row]}))
    r = readiness.inspect(tmp_path, ['valorant'], now=NOW)['sports']['valorant']['providers']['underdog']
    assert r['state'] == 'attention'
    assert r['row_problems'] == {'invalid_offered_sides':1,'stale_or_future_quote':1}


def test_corrupt_snapshot_does_not_prevent_other_sport_checks(tmp_path):
    history(tmp_path)
    (tmp_path/'cbb'/'offers.json').write_text('{')
    r = readiness.inspect(tmp_path, ['cbb','cfb'], now=NOW)
    assert r['sports']['cbb']['providers']['prizepicks']['problems'] == ['invalid_snapshot']
    assert r['sports']['cfb']['history']['problems'] == ['missing_history']


def test_malformed_offer_row_is_reported_without_aborting(tmp_path):
    directory = tmp_path/'nhl'
    directory.mkdir()
    (directory/'offers.json').write_text(json.dumps({'sport':'nhl','built_at':NOW,'offers':[None, 3]}))
    r = readiness.inspect(tmp_path, ['nhl','mlb'], now=NOW)
    assert r['sports']['nhl']['providers']['prizepicks']['row_problems'] == {'invalid_offer_row':2}
    assert 'mlb' in r['sports']
