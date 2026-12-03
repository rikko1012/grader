"""Dota board's only PrizePicks source is the grader's own partner-API read (dota_pp_direct, SCOUT_DOTA_PP_DIRECT default on).
Owner 2026-12-03: "PrizePicks Dota board is full" (board showed the collector's 10-line, 30-minute-old copy), then
"Keep it like that get rid of the scrapers version without losing data"."""
import copy
import json
import threading
import time
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_pp_direct as ppd
import workspace_dota as d
from tests.test_workspace_dota import feed

START = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()   # one fixed start so identical reads are identical
REAL_FETCH = ppd._fetch          # captured at import, before the autouse offline fixture replaces it


def many(n, shift=0.0):
    base = feed()
    p0, inc = base['data'][0], list(base['included'])
    data = []
    for i in range(n):
        p = copy.deepcopy(p0)
        p['id'] = str(100 + i)
        p['attributes']['line_score'] = 10.5 + i + shift
        p['attributes']['start_time'] = START
        p['relationships']['new_player']['data']['id'] = str(1000 + i)
        inc.append({'type': 'new_player', 'id': str(1000 + i), 'attributes': {'name': f'P{i}', 'team': 'Team'}})
        data.append(p)
    return {'data': data, 'included': inc}


def down():
    raise ConnectionError('partner api down')


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')            # PrizePicks-only board: the part this change touches
    monkeypatch.setenv('SCOUT_DOTA_PP_DIRECT', '1')     # the live default (conftest pins '0' for the older Dota tests)
    collector = []

    def snap(max_age=0):
        collector.append(1)
        return feed(), (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    monkeypatch.setattr(dota_history, 'board', snap)
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    d.reset()
    monkeypatch.collector = collector
    yield monkeypatch
    settle()
    d.reset()


def settle(timeout=5):
    t0 = time.time()
    while ppd._B['busy'] and time.time() - t0 < timeout:
        time.sleep(0.01)


def build():
    try:
        d._build()
    except ValueError:
        pass
    settle()
    return d._build()


def test_direct_board_is_the_only_prizepicks_source(env):
    env.setattr(ppd, '_fetch', lambda: many(108))
    st, body = build()
    doc = json.loads(body)
    assert st == 200 and len(doc['records']) == 108 and doc['feeds']['prizepicks']['state'] == 'ok'
    assert env.collector == []                           # the collector snapshot is never read


def test_no_direct_board_means_no_prizepicks_rows_not_the_collector_copy(env):
    env.setattr(ppd, '_fetch', down)
    with pytest.raises(ValueError):
        d._build()                                       # loading -> PrizePicks-only board answers no board (as before)
    settle()
    with pytest.raises(ValueError):
        d._build()                                       # failed read, nothing saved -> still no board
    assert env.collector == []


def test_board_survives_a_restart_from_the_saved_snapshot(env):
    env.setattr(ppd, '_fetch', lambda: many(12))
    build()
    assert ppd.SNAPSHOT.exists()
    d.reset()                                            # a deploy / restart: memory is empty
    env.setattr(ppd, '_fetch', down)
    st, body = d._build()                                # first build after restart answers from the saved board at once
    assert st == 200 and len(json.loads(body)['records']) == 12


def test_saved_board_older_than_keep_is_not_used(env):
    ppd._save_snapshot(many(3), datetime.fromtimestamp(time.time() - ppd.KEEP_S - 60, timezone.utc).isoformat())
    env.setattr(ppd, '_fetch', down)
    with pytest.raises(ValueError):
        d._build()


def test_line_history_is_append_only_and_records_every_change(env):
    bodies = [many(3), many(3), many(3, shift=1.0)]
    env.setattr(ppd, '_fetch', lambda: bodies.pop(0))
    for _ in range(3):
        with ppd._LOCK:
            ppd._B['tried'] = ppd._B['at'] = 0.0
            ppd._B['loaded'] = True
        ppd.board(); settle()
    rows = [json.loads(l) for l in ppd.LINES.read_text(encoding='utf-8').splitlines()]
    assert len(rows) == 6                                # 3 first sightings, nothing for the identical read, 3 line moves
    assert [r['first'] for r in rows] == [True] * 3 + [False] * 3
    assert {r['line'] for r in rows[3:]} == {11.5, 12.5, 13.5}
    ppd.reset()                                          # a restart re-reads the file instead of writing the same lines again
    bodies.append(many(3, shift=1.0))
    with ppd._LOCK:
        ppd._B['loaded'] = True
    ppd.board(); settle()
    assert len(ppd.LINES.read_text(encoding='utf-8').splitlines()) == 6


def test_line_history_cap_skips_and_counts_never_deletes(env, monkeypatch):
    monkeypatch.setattr(ppd, 'LINES_MAX_BYTES', 10)
    ppd.LINES.write_text('{"id":"x","digest":"y"}\n' * 3, encoding='utf-8')
    before = ppd.LINES.read_text(encoding='utf-8')
    env.setattr(ppd, '_fetch', lambda: many(2))
    n0 = ppd.STATS['lines_skipped_cap']
    ppd.board(); settle()
    assert ppd.LINES.read_text(encoding='utf-8') == before and ppd.STATS['lines_skipped_cap'] == n0 + 2


def test_fresh_direct_read_with_zero_dota_lines_is_a_normal_empty_board(env):
    env.setattr(ppd, '_fetch', lambda: {'data': [], 'included': []})
    st, body = build()
    doc = json.loads(body)
    assert st == 200 and doc['records'] == [] and doc['feeds']['prizepicks']['state'] == 'ok'


def test_unreadable_body_is_a_failed_read_and_keeps_the_last_good_board(env):
    env.setattr(ppd, '_fetch', lambda: many(4))
    build()
    env.setattr(ppd, '_fetch', lambda: {'unexpected': True})
    with ppd._LOCK:
        ppd._B['tried'] = time.time() - ppd.REFRESH - 1
        ppd._B['at'] = time.time() - ppd.REFRESH - 1
    ppd.board(); settle()
    assert ppd._B['error'] and ppd._B['body'] is not None
    st, body = d._build()
    doc = json.loads(body)
    assert len(doc['records']) == 4 and doc['feeds']['prizepicks']['error']


def test_stale_and_failed_states():
    b = {'at': 1000.0, 'seen': 'x', 'error': None, 'body': {}}
    assert ppd.feed(b, 1000 + ppd.FRESH_S)[0]['state'] == 'ok'
    assert ppd.feed(b, 1000 + ppd.FRESH_S + 1)[0]['state'] == 'stale'
    assert ppd.feed(b, 1000 + ppd.KEEP_S + 1) == ({'state': 'failed', 'at': 'x', 'error': ppd.FAILED}, False)
    assert ppd.feed({'at': 0, 'seen': None, 'error': None}, 5)[0]['state'] == 'loading'


def test_underdog_rows_stay_when_prizepicks_is_loading(env, monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_UD', '1')
    ud_row = d.normalize(feed(), time.time())[0]
    monkeypatch.setattr(d, '_ud_part', lambda now: ([ud_row], {}, {'state': 'ok', 'at': 'x', 'error': None}))
    env.setattr(ppd, '_fetch', down)
    st, body = d._build()
    doc = json.loads(body)
    assert st == 200 and len(doc['records']) == 1 and doc['feeds']['prizepicks']['state'] == 'loading'
    assert d._SHORT[0] is True                           # rebuilt in SHORT_KEEP s while PrizePicks loads


def test_flag_off_rolls_back_to_the_collector_snapshot(env):
    calls = []
    env.setattr(ppd, '_fetch', lambda: calls.append(1) or many(5))
    env.setenv('SCOUT_DOTA_PP_DIRECT', '0')
    st, body = build()
    assert calls == [] and len(json.loads(body)['records']) == 1 and env.collector


def test_research_board_reads_the_grader_snapshot_first(env):
    ppd._save_snapshot(many(2), datetime.now(timezone.utc).isoformat())
    body, _ = ppd.research_board()
    assert len(body['data']) == 2 and env.collector == []
    ppd._save_snapshot(many(2), datetime.fromtimestamp(time.time() - ppd.RESEARCH_MAX_S - 5, timezone.utc).isoformat())
    body, _ = ppd.research_board()                       # too old / away from the web disk: the collector copy, read only
    assert len(body['data']) == 1 and env.collector == [1]


def test_700_members_start_one_direct_read_and_never_wait(env):
    gate = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        gate.wait(10)
        return many(20)
    env.setattr(ppd, '_fetch', slow)
    worst = []

    def member():
        t0 = time.time()
        ppd.board()
        worst.append(time.time() - t0)
    ts = [threading.Thread(target=member) for _ in range(700)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert len(calls) == 1 and max(worst) < 0.5
    gate.set()
    settle()
    assert len(ppd.board()['body']['data']) == 20


def test_board_is_kept_only_seconds_while_a_direct_read_runs(env):
    gate = threading.Event()

    def slow():
        gate.wait(10)
        return many(7)
    ppd._save_snapshot(many(3), datetime.fromtimestamp(time.time() - 20 * 60, timezone.utc).isoformat())
    env.setattr(ppd, '_fetch', slow)
    st, body = d._build()                                # saved 20-min-old board shows at once; a read starts
    assert st == 200 and len(json.loads(body)['records']) == 3 and ppd.reading() and d._SHORT[0] is True
    gate.set(); settle()
    assert not ppd.reading()
    st, body = d._build()
    assert len(json.loads(body)['records']) == 7 and d._SHORT[0] is False


def test_no_thread_available_is_a_failed_attempt_not_a_crash(env, monkeypatch):
    class Boom:
        def __init__(self, *a, **k): pass
        def start(self): raise RuntimeError("can't start new thread")
    monkeypatch.setattr(ppd.threading, 'Thread', Boom)
    out = ppd.board()
    assert out['body'] is None and ppd._B['error'] and not ppd.reading()


def test_reader_asks_partner_api_for_the_dota_league(monkeypatch):
    seen = []

    class R:
        def raise_for_status(self): pass
        def json(self): return {'data': [], 'included': []}

    import requests
    monkeypatch.setattr(requests, 'get', lambda url, params=None, **kw: seen.append((url, params, kw)) or R())
    assert REAL_FETCH() == {'data': [], 'included': []}
    url, params, kw = seen[0]
    assert 'partner-api.prizepicks.com' in url and params['league_id'] == 174 and kw['timeout'] == ppd.TIMEOUT


def test_background_poller_reads_with_nobody_on_the_board(env, monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    env.setattr(ppd, '_fetch', lambda: many(5))
    ticks = []

    def sleep(s):
        ticks.append(s)
        if len(ticks) > 2:
            raise SystemExit                             # stop the loop after one poll
    with pytest.raises(SystemExit):
        ppd.poll_forever(sleep=sleep)
    settle()
    assert ppd.STATS['polls'] >= 1 and len(ppd.board()['body']['data']) == 5 and ppd.LINES.exists()


def test_poller_never_reads_when_dota_is_off(env, monkeypatch):
    monkeypatch.delenv('SCOUT_DOTA_ENABLED', raising=False)
    calls = []
    env.setattr(ppd, '_fetch', lambda: calls.append(1) or many(1))
    ticks = []

    def sleep(s):
        ticks.append(s)
        if len(ticks) > 2:
            raise SystemExit
    with pytest.raises(SystemExit):
        ppd.poll_forever(sleep=sleep)
    settle()
    assert calls == []


def test_expired_board_with_a_read_running_is_loading_not_failed():
    b = {'at': 1000.0, 'seen': 'x', 'error': None, 'body': {}, 'busy': True}
    assert ppd.feed(b, 1000 + ppd.KEEP_S + 1)[0]['state'] == 'loading'
    assert ppd.feed(dict(b, busy=False), 1000 + ppd.KEEP_S + 1)[0]['state'] == 'failed'
    assert ppd.feed({'at': 0, 'seen': None, 'error': None, 'busy': True}, 5)[0]['state'] == 'loading'
    assert ppd.feed({'at': 0, 'seen': None, 'error': 'e', 'busy': True}, 5)[0]['state'] == 'failed'   # outage: no flapping


def test_snapshot_temp_file_is_not_a_tmp_file_kvstore_deletes(env, monkeypatch):
    names = []
    real = ppd.os.replace
    monkeypatch.setattr(ppd.os, 'replace', lambda a, b: names.append(str(a)) or real(a, b))
    ppd._save_snapshot(many(1), datetime.now(timezone.utc).isoformat())
    assert names and not names[0].endswith('.tmp')


def test_odd_history_row_does_not_stop_recording(env):
    ppd.LINES.write_text('[1, 2]\n"text"\n{"id":"100","digest":"zz"}\n', encoding='utf-8')
    env.setattr(ppd, '_fetch', lambda: many(2))
    ppd.board(); settle()
    rows = ppd.LINES.read_text(encoding='utf-8').splitlines()
    assert len(rows) == 5 and ppd.STATS['lines_errors'] == 0


def test_status_has_no_body_and_counts(env):
    env.setattr(ppd, '_fetch', lambda: many(3))
    ppd.board(); settle()
    st = ppd.status()
    assert st['lines_on_board'] == 3 and 'body' not in st and st['line_history_bytes'] > 0


def test_700_members_on_the_full_board_build_with_the_direct_read_on(env, monkeypatch):
    """The standing 700-at-once rule through the whole board build (Underdog on, saved board present, a slow read running)."""
    monkeypatch.setenv('SCOUT_DOTA_UD', '1')
    monkeypatch.setattr(d, '_ud_part', lambda now: ([], {}, {'state': 'ok', 'at': 'x', 'error': None}))
    ppd._save_snapshot(many(40), datetime.fromtimestamp(time.time() - 10 * 60, timezone.utc).isoformat())
    gate = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        gate.wait(10)
        return many(60)
    env.setattr(ppd, '_fetch', slow)
    worst, bad = [], []

    def member():
        t0 = time.time()
        try:
            st, body = d._build_shared()[:2]
            if st != 200 or len(json.loads(body)['records']) != 40:
                bad.append(st)
        except Exception as e:
            bad.append(repr(e))
        worst.append(time.time() - t0)
    ts = [threading.Thread(target=member) for _ in range(700)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert bad == [] and len(calls) == 1 and max(worst) < 5
    gate.set(); settle()
    assert len(json.loads(d._build_shared()[1])['records']) == 60


def test_torn_last_row_stays_on_its_own_line(env):
    ppd.LINES.write_text('{"id": "100", "line": 11, "dig', encoding='utf-8')     # a crash mid-append
    env.setattr(ppd, '_fetch', lambda: many(2))
    ppd.board(); settle()
    lines = ppd.LINES.read_text(encoding='utf-8').splitlines()
    assert lines[0] == '{"id": "100", "line": 11, "dig' and [json.loads(x)['id'] for x in lines[1:]] == ['100', '101']


def test_poller_reads_about_every_refresh_not_every_other(env, monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    assert ppd.POLL_S < ppd.REFRESH / 2
