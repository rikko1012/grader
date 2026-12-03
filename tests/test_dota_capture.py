"""Dota line capture (dota_capture): exact board revisions, raw platform ids, append-only journal, outage != withdrawal,
forced read-only Postgres sessions. No network, no database."""
import json
import sqlite3
import time

import pytest

import dota_capture as cap
import workspace_dota as d
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import shifted


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(tmp_path / 'forecast'))
    return tmp_path / 'forecast'


def test_pp_states_keep_raw_ids_and_the_board_revision():
    body = feed()
    now = time.time()
    states = cap.extract_pp(body, now)
    rec = d.normalize(body, now)[0]
    assert len(states) == 1
    s = states[0]
    assert s['platform'] == 'prizepicks' and s['offer_id'] == '42' and s['offer_key'] == rec['offer']['offer_id']
    assert s['revision'] == rec['offer']['revision'] and s['line'] == 15.5 and s['scope'] == 'Maps 1-2'
    assert s['ids'] == {'projection_id': '42', 'pp_player_id': '1', 'game_id': '2', 'league_id': '174'}
    assert s['event_id'] == 'pp-2' and s['player_id'] == 'pp-1'
    assert s['sides'] == {'over': {'offered': True, 'payout': None}, 'under': {'offered': True, 'payout': None}}


def test_ud_states_are_the_board_rows_with_underdog_stable_ids():
    import dota_underdog as du
    body = shifted()
    now = time.time()
    seen = du.stamp(now)
    states = cap.extract_ud(body, seen, now)
    recs = d.ud_normalize(du.parse(body, now), seen)
    assert len(states) == len(recs) > 100
    by = {r['offer']['offer_id']: r for r in recs}
    for s in states:
        r = by[s['offer_key']]
        assert s['revision'] == r['offer']['revision'] and s['line'] == r['offer']['line']
        # stable_id is optional (the saved sample is trimmed); the over_under, player, team and match ids are always kept
        assert 'stable_id' in s['ids'] and s['ids']['over_under_id'] and s['ids']['ud_player_id'] and s['ids']['ud_team_id']
        assert s['ids']['ud_match_id'] is not None
        assert s['event_id'] == 'ud-' + str(s['ids']['ud_match_id']) and s['player_id'] == 'ud-' + s['ids']['ud_player_id']
        # Underdog lists the Over only on every Dota line in the sample: the Under is never made up
        assert s['sides']['over']['offered'] and not s['sides']['under']['offered']


def test_journal_is_append_only_and_dedupes_states():
    con = cap.lines_db()
    body = feed()
    states = cap.extract_pp(body, time.time())
    n1, d1 = cap.record_read(con, 'prizepicks', '2026-12-03T05:00:00+00:00', states)
    n2, d2 = cap.record_read(con, 'prizepicks', '2026-12-03T05:02:00+00:00', states, prev_digest=d1)
    assert (n1, n2) == (1, 0) and d1 == d2
    reads = con.execute('SELECT observed_at,listed FROM reads ORDER BY id').fetchall()
    assert reads[0][1] is not None and reads[1][1] is None          # unchanged set: digest only
    first = con.execute('SELECT first_seen_at FROM offer_states').fetchone()[0]
    assert first == '2026-12-03T05:00:00+00:00'                     # first observation kept
    for sql in ('UPDATE offer_states SET line=1', 'DELETE FROM offer_states', 'UPDATE reads SET n=0', 'DELETE FROM reads'):
        with pytest.raises(sqlite3.DatabaseError):
            with con:
                con.execute(sql)
    con.close()


def test_line_move_is_a_new_revision_and_listed_now_follows_it():
    con = cap.lines_db()
    body = feed()
    now = time.time()
    seen = cap.datetime.now(cap.timezone.utc).isoformat()
    _, d1 = cap.record_read(con, 'prizepicks', seen, cap.extract_pp(body, now))
    body['data'][0]['attributes']['line_score'] = 16.5
    n, _ = cap.record_read(con, 'prizepicks', seen, cap.extract_pp(body, now), prev_digest=d1)
    assert n == 1
    at, listed = cap.listed_now(con, 'prizepicks', 600)
    assert [s['line'] for s in listed] == [16.5] and listed[0]['listed_at'] == at
    revs = {r[0] for r in con.execute('SELECT revision FROM offer_states')}
    assert len(revs) == 2
    con.close()


def test_failed_read_is_an_outage_not_a_withdrawal():
    con = cap.lines_db()
    seen = cap.datetime.now(cap.timezone.utc).isoformat()
    cap.record_read(con, 'underdog', seen, cap.extract_pp(feed(), time.time()))
    cap.record_read(con, 'underdog', seen, [], state='failed', error='ConnectionError')
    row = con.execute("SELECT state,n,set_digest,listed FROM reads ORDER BY id DESC LIMIT 1").fetchone()
    assert row == ('failed', 0, None, None)
    assert len(cap.listed_now(con, 'underdog', 600)[1]) == 1       # still the last successful listing
    con.close()


def test_listed_now_expires_old_reads():
    con = cap.lines_db()
    cap.record_read(con, 'prizepicks', '2020-01-01T00:00:00+00:00', cap.extract_pp(feed(), time.time()))
    assert cap.listed_now(con, 'prizepicks', 600) == (None, [])
    con.close()


def test_read_only_session_forced_in_code(monkeypatch):
    import psycopg2
    seen = {}

    class Con:
        def set_session(self, **kw):
            seen['session'] = kw
    monkeypatch.setenv('DOTA_READ_DSN', 'postgresql://reader@example.invalid/db')
    monkeypatch.setattr(psycopg2, 'connect', lambda dsn, **kw: seen.update(dsn=dsn, kw=kw) or Con())
    cap.ro_connect()
    assert 'default_transaction_read_only=on' in seen['kw']['options']
    assert 'statement_timeout=60000' in seen['kw']['options']
    assert seen['session'] == {'readonly': True}


def test_no_postgres_writes_in_capture_or_worker_sources():
    import inspect
    import dota_forecast_worker
    import dota_identity
    for mod in (cap, dota_identity, dota_forecast_worker):
        src = inspect.getsource(mod)
        # every Postgres access goes through ro_connect; SQL writes appear only against the local SQLite journal
        assert 'psycopg2.connect(' not in src or mod is cap
        for word in ('INSERT INTO dota.', 'UPDATE dota.', 'DELETE FROM dota.', 'CREATE TABLE dota.', 'ALTER TABLE dota.'):
            assert word not in src


def test_safe_error_never_carries_a_dsn():
    e = RuntimeError('could not connect to postgresql://u:secretpw@db.host/x password=hunter2 host=db.internal')
    msg = cap.safe_error(e)
    assert 'secretpw' not in msg and 'hunter2' not in msg and 'db.internal' not in msg and msg.startswith('RuntimeError')


def test_adjusted_underdog_lines_are_captured_apart_never_as_standard():
    import dota_underdog as du
    from tests.test_workspace_dota_ud import one_line
    now = time.time()
    states = cap.extract_ud(one_line(mult='1.5'), du.stamp(now), now)
    assert len(states) == 1 and states[0]['variant'] == 'adjusted'
    assert states[0]['sides']['over'] == {'offered': True, 'payout': 1.5} and not states[0]['sides']['under']['offered']
    std = cap.extract_ud(one_line(), du.stamp(now), now)
    assert std[0]['variant'] == 'standard' and std[0]['sides']['over'] == {'offered': True, 'payout': 1.0}
    assert d.ud_normalize(du.parse(one_line(mult='1.5'), now), du.stamp(now)) == []      # the board never shows it


def test_changed_sets_are_always_stored_even_past_the_budget(monkeypatch):
    monkeypatch.setattr(cap, 'LINES_SOFT_BUDGET', -1)
    con = cap.lines_db()
    seen = cap.datetime.now(cap.timezone.utc).isoformat()
    body = feed()
    _, d1 = cap.record_read(con, 'prizepicks', seen, cap.extract_pp(body, time.time()))
    body['data'][0]['attributes']['line_score'] = 17.5
    cap.record_read(con, 'prizepicks', seen, cap.extract_pp(body, time.time()), prev_digest=d1)
    assert con.execute('SELECT count(*) FROM reads WHERE listed IS NOT NULL').fetchone()[0] == 2
    assert [s['line'] for s in cap.listed_now(con, 'prizepicks', 600)[1]] == [17.5]
    con.close()
