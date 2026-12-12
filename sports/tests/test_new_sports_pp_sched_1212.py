"""pp-sched-1212: PrizePicks new-sport capture spends a fixed send budget on the league whose member lines expire first.

One PrizePicks read cannot serve several leagues (a comma list of league ids answers 200 with an empty body; there is
no other multi-league form), so every league stays one request with the same shared hold / Retry-After / pacing
(sports.expansion_sources.pp_consumer_read). These tests pin: the send budget (never more sends than the old
schedule), deadline order, held reads (nothing sent: no send counted, no league freshened), failed / partial answers
(never fresh), the empty backoff and the =0 rollback."""
import json
from datetime import datetime
from pathlib import Path

import pytest

from sports import net
from sports.new_sports import quotes
from sports.new_sports.offers import PP_LEAGUES

FIX = Path(__file__).parent / 'fixtures/new_sports_1210'
NOW = datetime.fromisoformat('2026-12-10T00:00:00+00:00').timestamp()
URL = 'https://partner-api.prizepicks.com/projections'
LIVE = ('cbb', 'cfb', 'cod', 'nhl', 'valorant')
BODY = {s: json.loads((FIX / f'pp_{s}.json').read_text(encoding='utf-8')) for s in LIVE}
EMPTY = {'data': [], 'included': []}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ('SCOUT_NEW_SPORTS_PP_SCHED', 'SCOUT_NEW_SPORTS_PP_SEND_CAP', 'SCOUT_NEW_SPORTS_HELD_RETRY',
              'SCOUT_NEW_SPORTS_EMPTY_BACKOFF'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(quotes, 'record_quote_history', lambda *a, **kw: {'state': 'ok'})


def _jobs(root):
    with quotes.sqlite3.connect(root / 'quote-jobs.db') as con:
        con.row_factory = quotes.sqlite3.Row
        has = con.execute("SELECT name FROM sqlite_master WHERE name='sched'").fetchone()
        sql = 'SELECT j.*,s.live,s.empties FROM jobs j LEFT JOIN sched s USING(sport)' if has else \
            'SELECT *,NULL AS live,NULL AS empties FROM jobs'
        return {r['sport']: dict(r) for r in con.execute(sql)}


def _live(root, sport, live, empties=0):
    with quotes.sqlite3.connect(root / 'quote-jobs.db') as con:
        con.execute('INSERT OR REPLACE INTO sched VALUES(?,?,?)', (sport, live, empties))


def _sends(root):
    with quotes.sqlite3.connect(root / 'quote-jobs.db') as con:
        return con.execute('SELECT COUNT(*) FROM sends').fetchone()[0]


def _set(root, sql, *args):
    with quotes.sqlite3.connect(root / 'quote-jobs.db') as con:
        con.execute(sql, args)


class Provider:
    """A counting fake of the PrizePicks read: live leagues answer their fixture, mlb / wnba answer empty."""
    def __init__(self, fail=None):
        self.sent, self.fail = [], fail or (lambda sport, n: None)

    def __call__(self, sport):
        exc = self.fail(sport, len(self.sent))
        if exc is not None and getattr(exc, 'held', False):
            raise exc                                  # a hold: nothing left the worker
        self.sent.append(sport)
        if exc is not None:
            raise exc
        return BODY.get(sport, EMPTY)


def _run(root, reader, start, seconds, every=31.0):
    out, t = [], start
    while t < start + seconds:
        out.append((t, quotes.tick(root, now=t, reader=reader)))
        t += every
    return out


def test_one_read_per_league_is_the_only_multi_league_form():
    """Each request names exactly one league id (the partner API answers a comma list with an empty body)."""
    import inspect
    src = inspect.getsource(quotes.fetch)
    assert "'league_id':PP_LEAGUES[sport]" in src
    assert all(type(v) is int for v in PP_LEAGUES.values())        # one numeric id per request, never a list


def test_send_budget_never_exceeds_the_old_schedule(tmp_path, monkeypatch):
    """Same job starts for an hour, every answer good: the budgeted schedule sends no more than the old one, and never
    more than SEND_CAP in any SEND_WINDOW_S."""
    old, new = Provider(), Provider()
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SCHED', '0')          # the schedule on origin/main
    monkeypatch.setenv('SCOUT_NEW_SPORTS_EMPTY_BACKOFF', '0')
    _run(tmp_path / 'old', old, NOW, 3600)
    monkeypatch.delenv('SCOUT_NEW_SPORTS_PP_SCHED')
    monkeypatch.delenv('SCOUT_NEW_SPORTS_EMPTY_BACKOFF')
    new_ticks = _run(tmp_path / 'new', new, NOW, 3600)
    assert len(new.sent) <= len(old.sent)
    assert len(new.sent) <= quotes.SEND_CAP * 3600 / quotes.SEND_WINDOW_S
    times = [t for t, r in new_ticks if r['status'] in ('captured', 'retry_scheduled')]
    assert all(sum(1 for u in times if t <= u < t + quotes.SEND_WINDOW_S) <= quotes.SEND_CAP for t in times)
    assert any(r['status'] == 'budget' for _, r in new_ticks)


def test_cycle_sends_at_most_one_per_league(tmp_path):
    """A cycle (one refresh interval): every league is read at most once (the old cycle read all 7), and a 'budget'
    tick sends nothing and changes nothing."""
    p = Provider()
    _run(tmp_path, p, NOW, quotes.LIVE_REFRESH_S - 1)
    assert len(p.sent) == len(set(p.sent)) <= len(PP_LEAGUES)
    _set(tmp_path, 'UPDATE jobs SET due=?', NOW)
    before, n = _jobs(tmp_path), len(p.sent)
    for i in range(quotes.SEND_CAP):      # fill the window
        _set(tmp_path, 'INSERT OR IGNORE INTO sends VALUES(?,?)', f'x{i}', NOW + 290)
    r = quotes.tick(tmp_path, now=NOW + 300, reader=p)
    assert r['status'] == 'budget' and len(p.sent) == n and _jobs(tmp_path) == before


def test_live_league_closest_to_expiry_goes_first(tmp_path):
    p = Provider()
    quotes.tick(tmp_path, now=NOW, reader=p)                      # creates the jobs
    for sport, last in (('nhl', NOW - 280), ('cbb', NOW - 200), ('cod', NOW - 290)):
        _set(tmp_path, 'UPDATE jobs SET last_ok=?,due=? WHERE sport=?', last, NOW, sport)
        _live(tmp_path, sport, 1)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='mlb'", NOW - 100)
    _live(tmp_path, 'mlb', 0, 1)   # an empty league due earlier
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport NOT IN ('nhl','cbb','cod','mlb')", NOW + 999)
    _set(tmp_path, 'DELETE FROM pacing')
    seen = []
    for k in range(4):
        _set(tmp_path, 'DELETE FROM pacing')
        seen.append(quotes.tick(tmp_path, now=NOW + k, reader=p)['sport'])
    assert seen == ['cod', 'nhl', 'cbb', 'mlb']                 # deadlines +10, +20, +100 s; empty mlb: due + TTL


def test_empty_league_is_not_starved_by_live_leagues(tmp_path):
    """A live league that keeps expiring never takes every send: an empty league due for a TTL wins its turn."""
    p = Provider()
    quotes.tick(tmp_path, now=NOW, reader=p)
    _set(tmp_path, "UPDATE jobs SET last_ok=?,due=? WHERE sport='nhl'", NOW - 400, NOW)   # expired 100 s ago
    _live(tmp_path, 'nhl', 1)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='wnba'", NOW - 500)                # due for 500 s
    _live(tmp_path, 'wnba', 0, 3)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport NOT IN ('nhl','wnba')", NOW + 9999)
    _set(tmp_path, 'DELETE FROM pacing')
    assert quotes.tick(tmp_path, now=NOW, reader=p)['sport'] == 'wnba'


def test_held_reads_send_nothing_and_freshen_nothing(tmp_path):
    """A shared hold (another consumer's 429 / a Retry-After) holds EVERY league: zero sends, no send counted, no
    league's last_ok / live / offers changed, each held league keeps its place (due = hold end)."""
    good = Provider()
    for k in range(len(PP_LEAGUES)):
        assert quotes.tick(tmp_path, now=NOW + 31 * k, reader=good)['status'] == 'captured'
    before = _jobs(tmp_path)
    offers = {s: (tmp_path / s / 'offers.json').read_bytes() for s in LIVE}
    sends = _sends(tmp_path)
    until = NOW + 2000
    held = Provider(fail=lambda sport, n: net.HttpError(429, URL, '', not_before=until, held=True))
    _set(tmp_path, 'UPDATE jobs SET due=?', NOW + 400)
    seen = []
    for k in range(len(PP_LEAGUES)):
        _set(tmp_path, 'DELETE FROM pacing')
        r = quotes.tick(tmp_path, now=NOW + 400 + k, reader=held)
        assert r['status'] == 'retry_scheduled' and r['error'] == 'HttpError held'
        seen.append(r['sport'])
        st = json.loads((tmp_path / r['sport'] / 'quote-status.json').read_text())
        assert st['error'] == 'HttpError held' and st['retry_at'] == until + 1     # per-league held accounting
    assert sorted(seen) == sorted(PP_LEAGUES) and held.sent == []
    assert _sends(tmp_path) == sends
    after = _jobs(tmp_path)
    for s in PP_LEAGUES:
        assert after[s]['due'] == until + 1
        assert (after[s]['last_ok'], after[s]['live'], after[s]['empties']) == \
            (before[s]['last_ok'], before[s]['live'], before[s]['empties'])
    assert {s: (tmp_path / s / 'offers.json').read_bytes() for s in LIVE} == offers


@pytest.mark.parametrize('exc', [net.HttpError(500, URL, ''), net.HttpError(None, URL, 'dropped'),
                                 ValueError('response too large'), net.HttpError(403, URL, '')])
def test_failed_or_partial_answer_never_marks_fresh(tmp_path, exc):
    good = Provider()
    quotes.tick(tmp_path, now=NOW, reader=good)                   # cbb captured
    before = _jobs(tmp_path)['cbb']
    offers = (tmp_path / 'cbb/offers.json').read_bytes()
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport!='cbb'", NOW + 9999)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='cbb'", NOW + 300)
    bad = Provider(fail=lambda sport, n: exc)
    r = quotes.tick(tmp_path, now=NOW + 300, reader=bad)
    after = _jobs(tmp_path)['cbb']
    assert r['status'] == 'retry_scheduled' and bad.sent == ['cbb'] and _sends(tmp_path) == 2   # a send is counted
    assert (after['last_ok'], after['live']) == (before['last_ok'], before['live'])
    assert (tmp_path / 'cbb/offers.json').read_bytes() == offers
    assert after['due'] == NOW + 300 + (3600 if getattr(exc, 'status', None) == 403 else 300)


def test_bad_body_never_marks_fresh(tmp_path):
    """A 200 whose body is not a projections index (cut / wrong shape) is a failed read, not an empty league."""
    r = quotes.tick(tmp_path, now=NOW, reader=lambda sport: {'data': None})
    j = _jobs(tmp_path)[r['sport']]
    assert r['status'] == 'retry_scheduled' and j['last_ok'] is None and not j['live'] and not j['empties']
    assert not (tmp_path / r['sport'] / 'offers.json').exists()


def test_real_429_keeps_the_old_schedule_and_counts_as_a_send(tmp_path):
    p = Provider(fail=lambda sport, n: net.HttpError(429, URL, ''))
    r = quotes.tick(tmp_path, now=NOW, reader=p)
    assert r['error'] == 'HttpError HTTP 429' and r['retry_at'] == NOW + 300
    p2 = Provider(fail=lambda sport, n: net.HttpError(429, URL, '', not_before=NOW + 900))
    _set(tmp_path, 'DELETE FROM pacing')
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport!='cbb'", NOW + 9999)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='cbb'", NOW + 100)
    r = quotes.tick(tmp_path, now=NOW + 100, reader=p2)
    assert r['retry_at'] == NOW + 900                             # the provider's Retry-After always wins
    assert _sends(tmp_path) == 2                                  # both real 429s were sends and are counted
    assert _jobs(tmp_path)['cbb']['last_ok'] is None


def test_empty_backoff_survives_a_held_read_between_empty_answers(tmp_path):
    quotes.tick(tmp_path, now=NOW, reader=lambda s: EMPTY)       # cbb: first empty -> 5 min
    assert _jobs(tmp_path)['cbb']['due'] == NOW + 300 and _jobs(tmp_path)['cbb']['empties'] == 1
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport!='cbb'", NOW + 99999)
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='cbb'", NOW + 300)
    quotes.tick(tmp_path, now=NOW + 300,
                reader=lambda s: (_ for _ in ()).throw(net.HttpError(429, URL, '', not_before=NOW + 320, held=True)))
    _set(tmp_path, 'DELETE FROM pacing')
    quotes.tick(tmp_path, now=NOW + 321, reader=lambda s: EMPTY)
    assert _jobs(tmp_path)['cbb']['due'] == NOW + 321 + quotes.EMPTY_BACKOFF_S
    _set(tmp_path, "UPDATE jobs SET due=? WHERE sport='cbb'", NOW + 400)
    _set(tmp_path, 'DELETE FROM pacing')
    quotes.tick(tmp_path, now=NOW + 400, reader=lambda s: BODY['cbb'])
    j = _jobs(tmp_path)['cbb']
    assert (j['live'], j['empties'], j['due']) == (1, 0, NOW + 400 + quotes.LIVE_REFRESH_S)


def test_send_cap_env_can_only_lower(monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SEND_CAP', '50')
    assert quotes.send_cap() == quotes.SEND_CAP
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SEND_CAP', '3')
    assert quotes.send_cap() == 3
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SEND_CAP', 'x')
    assert quotes.send_cap() == quotes.SEND_CAP


def test_old_jobs_db_migrates_and_rollback_is_the_old_order(tmp_path, monkeypatch):
    with quotes.sqlite3.connect(tmp_path / 'quote-jobs.db') as con:        # a db written by the old code
        con.execute('CREATE TABLE jobs(sport TEXT PRIMARY KEY,due REAL,last_ok REAL,error TEXT)')
        con.execute("INSERT INTO jobs VALUES('nhl',?,?,NULL)", (NOW - 10, NOW - 290))
        con.execute("INSERT INTO jobs VALUES('cbb',?,NULL,NULL)", (NOW - 50,))
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SCHED', '0')
    r = quotes.tick(tmp_path, now=NOW, reader=Provider())
    assert r['sport'] == 'cbb'                                    # ORDER BY due, sport exactly as before
    with quotes.sqlite3.connect(tmp_path / 'quote-jobs.db') as con:
        assert not con.execute("SELECT name FROM sqlite_master WHERE name='sched'").fetchone()  # rollback: no schema
    monkeypatch.delenv('SCOUT_NEW_SPORTS_PP_SCHED')
    _set(tmp_path, 'DELETE FROM pacing')
    r = quotes.tick(tmp_path, now=NOW + 1, reader=Provider())
    assert r['status'] == 'captured' and _jobs(tmp_path)[r['sport']]['live'] == 1


def test_underdog_is_unchanged(tmp_path):
    ud = {'over_under_lines': [], 'appearances': [], 'players': [], 'games': []}
    quotes.tick(tmp_path, now=NOW, platform='underdog', reader=lambda s: ud)
    with quotes.sqlite3.connect(tmp_path / 'underdog-quote-jobs.db') as con:
        assert not con.execute("SELECT name FROM sqlite_master WHERE name='sched'").fetchone()
        assert not con.execute("SELECT name FROM sqlite_master WHERE name='sends'").fetchone()


def test_member_ttl_constant_matches_member():
    import re
    src = (Path(quotes.__file__).parent / 'member.py').read_text(encoding='utf-8')
    assert int(re.search(r'^QUOTE_MAX_AGE_S\s*=\s*(\d+)', src, re.M)[1]) == quotes.MEMBER_TTL_S
    assert quotes.LIVE_REFRESH_S < quotes.MEMBER_TTL_S
    assert quotes.SEND_CAP * 3600 / quotes.SEND_WINDOW_S <= 56.6          # the old schedule's calm send rate


def test_jobs_table_keeps_its_old_shape_for_a_reverted_deploy(tmp_path):
    """The schedule's state lives in its own tables: the old code's 4-value INSERT into jobs still works."""
    quotes.tick(tmp_path, now=NOW, reader=Provider())
    with quotes.sqlite3.connect(tmp_path / 'quote-jobs.db') as con:
        assert [c[1] for c in con.execute('PRAGMA table_info(jobs)')] == ['sport', 'due', 'last_ok', 'error']
        con.execute("INSERT OR IGNORE INTO jobs VALUES('x',?,NULL,NULL)", (NOW,))
