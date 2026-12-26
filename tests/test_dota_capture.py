"""Dota line capture (dota_capture): exact board revisions, raw platform ids, append-only journal, outage != withdrawal,
forced read-only Postgres sessions. No network, no database."""
import json
import sqlite3
import time
from datetime import timedelta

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


@pytest.mark.parametrize("stat", [("kills_on_maps_1_2", "Kills on Maps 1+2"),
                                  ("fantasy_points_on_games_1_2", "Fantasy Points in Games 1+2")])
def test_nonstandard_grading_is_audit_only_not_a_line_or_settlement_input(monkeypatch, journal, stat):
    from copy import deepcopy
    import dota_release_export as ex
    import dota_forecast_worker as worker
    import dota_underdog as du
    from tests.test_workspace_dota_ud import one_line

    body = one_line(stat=stat)
    now = time.time()
    stamp = du.stamp(now)
    row = body["over_under_lines"][0]
    normal = deepcopy(row)
    normal["over_under"]["appearance_stat"]["graded_by"] = "high_score"
    row["over_under"]["appearance_stat"]["graded_by"] = "low_score"
    monkeypatch.delenv("SCOUT_DOTA_FORECAST_C2", raising=False)
    assert cap.extract_ud(body, stamp, now) == []
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_C2", "1")
    for lines in ([row], [row, normal], [normal, row]):
        body["over_under_lines"] = lines
        adjusted = []
        assert du.parse(body, now, adjusted) == [] and not adjusted
        state, = cap.extract_ud(body, stamp, now)
        assert state["variant"] == "grading_only" and state["graded_by"] == "low_score"
    con = cap.lines_db()
    try:
        before = con.execute("SELECT name FROM sqlite_master").fetchall()
        assert ("grading_only",) not in before
        monkeypatch.delenv("SCOUT_DOTA_FORECAST_C2")
        assert cap.record_read(con, "underdog", stamp, [state]) == (0, cap.digest([]))
        assert con.execute("SELECT name FROM sqlite_master").fetchall() == before
        monkeypatch.setenv("SCOUT_DOTA_FORECAST_C2", "1")
        assert cap.record_read(con, "underdog", stamp, [state]) == (0, cap.digest([]))
        cap.record_read(con, "underdog", stamp, [state])
        assert con.execute("SELECT graded_by FROM grading_only").fetchall() == [("low_score",)]
        assert con.execute("SELECT count(*) FROM offer_states").fetchone() == (0,)
        assert not cap.listed_now(con, "underdog", 600, now)[1]
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            con.execute("DELETE FROM grading_only")
        con.rollback()
        assert not worker._listed({}, lambda: now)[0]
        exported, info = ex.capture_rows(journal / "lines.db")
        assert not info["states"] and {e["kind"] for e in exported} == {"capture"}
        # The same ID under the supported rule is a separate active listing.
        body["over_under_lines"] = [normal]
        good, = cap.extract_ud(body, stamp, now)
        assert good["variant"] == "standard" and good["graded_by"] == "high_score"
        cap.record_read(con, "underdog", stamp, [good, state])
        active, = cap.listed_now(con, "underdog", 600, now)[1]
        assert active["state_id"] == cap.state_id(good) and active["graded_by"] == "high_score"
        assert cap.read_state(con, "underdog", [state]) == "suspect"
    finally:
        con.close()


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
    import dota_forecast_worker as w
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
    budget = w.status_doc(w.Capture(), {})['budget']           # past the soft budget the owner status says so
    assert budget['lines.db']['over'] is True and budget['lines.db']['soft_budget'] == -1
    assert budget['forecasts.db']['over'] is False


# ------------------------------------------------------------------------------------------------------------ review fixes (e870e096)

def test_listed_now_follows_a_digest_only_read_back_to_the_full_set():
    con = cap.lines_db()
    states = cap.extract_pp(feed(), time.time())
    t1 = (cap.datetime.now(cap.timezone.utc) - timedelta(minutes=5)).isoformat()
    t2 = cap.datetime.now(cap.timezone.utc).isoformat()
    _, d1 = cap.record_read(con, 'prizepicks', t1, states)
    cap.record_read(con, 'prizepicks', t2, states, prev_digest=d1)
    assert con.execute('SELECT listed FROM reads ORDER BY id DESC LIMIT 1').fetchone()[0] is None    # digest only
    at, listed = cap.listed_now(con, 'prizepicks', 600)
    assert at == t2 and len(listed) == 1 and listed[0]['listed_at'] == t2 and listed[0]['first_seen_at'] == t1
    con.close()


def test_safe_error_drops_quoted_hosts_ips_and_user_names():
    e = RuntimeError('connection to server at "dpg-abc123.oregon-postgres.render.com" (35.1.2.3), port 5432 failed: '
                     'FATAL: password authentication failed for user "hltv_reader"')
    msg = cap.safe_error(e)
    for secret in ('dpg-abc123', 'render.com', '35.1.2.3', 'hltv_reader'):
        assert secret not in msg, msg
    assert cap.safe_error(KeyError('started_at')) == "KeyError: 'started_at'"          # ordinary diagnostics stay readable


class _Feeds:
    """Stand-ins for the two platform sources Capture.once reads (no network, no database)."""

    def __init__(self, monkeypatch):
        import dota_pp_direct
        import dota_underdog as du
        from tests.test_workspace_dota_ud import shifted
        self.pp = (feed(), cap.datetime.now(cap.timezone.utc).isoformat())
        self.pp_error = None
        self.ud = shifted()
        self.ud_error = None
        monkeypatch.setenv('SCOUT_DOTA_UD', '1')
        monkeypatch.setattr(dota_pp_direct, 'enabled', lambda: True)
        monkeypatch.setattr(dota_pp_direct, 'load_saved', self.load_saved)
        monkeypatch.setattr(du, '_fetch', self.fetch)

    def load_saved(self, max_age, now=None):
        if self.pp_error:
            raise self.pp_error
        return self.pp

    def fetch(self):
        if self.ud_error:
            raise self.ud_error
        return self.ud


def _reads(con, platform):
    return [r for r in con.execute('SELECT state,n,listed IS NOT NULL FROM reads WHERE platform=? ORDER BY id', (platform,))]


def test_capture_once_records_both_platforms_and_an_underdog_outage_is_not_a_withdrawal(monkeypatch):
    import dota_forecast_worker as w
    feeds = _Feeds(monkeypatch)
    c = w.Capture()
    t = time.time()
    c.once(now=t)
    con = cap.lines_db()
    assert _reads(con, 'prizepicks') == [('ok', 1, 1)]
    ud = _reads(con, 'underdog')
    assert len(ud) == 1 and ud[0][0] == 'ok' and ud[0][1] > 100
    n_ud = len(cap.listed_now(con, 'underdog', 600)[1])
    c.once(now=t + 60)                                   # the same saved PrizePicks board is never recorded twice; UD not due
    assert len(_reads(con, 'prizepicks')) == 1 and len(_reads(con, 'underdog')) == 1
    feeds.ud_error = ConnectionError('feed down')
    c.once(now=t + w.UD_EVERY + 1)
    assert _reads(con, 'underdog')[-1] == ('failed', 0, 0) and c.errors['underdog'] == 1
    assert len(cap.listed_now(con, 'underdog', 600)[1]) == n_ud          # still the last successful listing
    con.close()


def test_capture_once_a_prizepicks_failure_is_recorded_and_never_stops_underdog(monkeypatch):
    import dota_forecast_worker as w
    feeds = _Feeds(monkeypatch)
    feeds.pp_error = OSError('snapshot unreadable')
    w.Capture().once(now=time.time())
    con = cap.lines_db()
    assert _reads(con, 'prizepicks') == [('failed', 0, 0)]
    assert _reads(con, 'underdog')[0][0] == 'ok'
    con.close()


def test_capture_once_collector_board_path_with_the_database_down(monkeypatch):
    import dota_forecast_worker as w
    feeds = _Feeds(monkeypatch)
    import dota_pp_direct
    monkeypatch.setattr(dota_pp_direct, 'enabled', lambda: False)
    monkeypatch.setattr(cap, 'ro_connect', lambda: (_ for _ in ()).throw(OSError('db down')))
    c = w.Capture()
    c.once(now=time.time())
    con = cap.lines_db()
    assert _reads(con, 'prizepicks') == [('failed', 0, 0)] and _reads(con, 'underdog')[0][0] == 'ok'
    assert c.errors['prizepicks'] == 1 and c.last_error.startswith('OSError')
    con.close()


def test_an_empty_underdog_read_after_a_listing_is_suspect_until_confirmed(monkeypatch):
    import dota_forecast_worker as w
    feeds = _Feeds(monkeypatch)
    c = w.Capture()
    t = time.time()
    c.once(now=t)
    con = cap.lines_db()
    n = len(cap.listed_now(con, 'underdog', 600)[1])
    feeds.ud = {'over_under_lines': [], 'appearances': [], 'players': [], 'games': [], 'solo_games': []}
    c.once(now=t + w.UD_EVERY + 1)
    assert _reads(con, 'underdog')[-1] == ('suspect', 0, 0)
    assert len(cap.listed_now(con, 'underdog', 600)[1]) == n             # one empty read is not a withdrawal
    c.once(now=t + 2 * w.UD_EVERY + 2)
    assert _reads(con, 'underdog')[-1][0] == 'ok' and cap.listed_now(con, 'underdog', 600)[1] == []   # confirmed
    con.close()
