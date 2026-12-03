"""Dota board reads PrizePicks' partner API itself (dota_pp_direct, SCOUT_DOTA_PP_DIRECT), falling back to the collector snapshot.
Owner 2026-12-03: "PrizePicks Dota board is full" while the board showed the collector's 10-line, 30-minute-old copy."""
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

REAL_FETCH = ppd._fetch          # captured at import, before the autouse offline fixture replaces it


def many(n):
    """A partner-API body with n distinct Dota lines (the shape of tests.test_workspace_dota.feed)."""
    base = feed()
    p0, inc = base['data'][0], list(base['included'])
    data = []
    for i in range(n):
        p = copy.deepcopy(p0)
        p['id'] = str(100 + i)
        p['attributes']['line_score'] = 10.5 + i
        p['relationships']['new_player']['data']['id'] = str(1000 + i)
        inc.append({'type': 'new_player', 'id': str(1000 + i), 'attributes': {'name': f'P{i}', 'team': 'Team'}})
        data.append(p)
    return {'data': data, 'included': inc}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')            # PrizePicks-only board: the part this change touches
    monkeypatch.delenv('SCOUT_DOTA_PP_DIRECT', raising=False)
    snap_obs = (datetime.now(timezone.utc) - timedelta(minutes=40)).isoformat()
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (feed(), snap_obs))     # the collector: 1 line, 40 min old
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    d.reset()
    yield monkeypatch
    d.reset()


def settle(timeout=5):
    t0 = time.time()
    while ppd._B['busy'] and time.time() - t0 < timeout:
        time.sleep(0.01)


def test_fresh_direct_board_replaces_the_stale_collector_copy(env):
    env.setattr(ppd, '_fetch', lambda: many(108))
    d._build()                                           # first build: direct not read yet -> collector copy, one read starts
    settle()
    st, body = d._build()
    doc = json.loads(body)
    assert st == 200 and len(doc['records']) == 108
    assert doc['feeds']['prizepicks']['state'] == 'ok'


def test_cold_start_and_failed_direct_read_fall_back_to_the_collector(env):
    calls = []

    def down():
        calls.append(1)
        raise ConnectionError('partner api down')
    env.setattr(ppd, '_fetch', down)
    st, body = d._build()
    settle()
    st2, body2 = d._build()
    for b in (body, body2):
        doc = json.loads(b)
        assert len(doc['records']) == 1 and doc['feeds']['prizepicks']['state'] == 'stale'
    assert len(calls) == 1                               # a failed read is not retried before REFRESH


def test_flag_off_never_reads_direct_and_matches_the_collector_board(env):
    calls = []
    env.setattr(ppd, '_fetch', lambda: calls.append(1) or many(5))
    env.setenv('SCOUT_DOTA_PP_DIRECT', '0')
    _, off = d._build()
    settle()
    _, off2 = d._build()
    assert calls == [] and json.loads(off)['records'] == json.loads(off2)['records']
    assert len(json.loads(off)['records']) == 1


def test_fresh_direct_read_with_zero_dota_lines_is_a_normal_empty_board(env):
    env.setattr(ppd, '_fetch', lambda: {'data': [], 'included': []})
    d._build()
    settle()
    st, body = d._build()
    doc = json.loads(body)
    assert st == 200 and doc['records'] == [] and doc['feeds']['prizepicks'] == {'state': 'ok', 'at': ppd._B['seen'], 'error': None}


def test_direct_board_older_than_fresh_window_is_not_used(env):
    env.setattr(ppd, '_fetch', lambda: many(7))
    d._build()
    settle()
    with ppd._LOCK:
        ppd._B['at'] -= ppd.FRESH_S + 5                  # pretend the last good read is old, and the refresh keeps failing
        ppd._B['tried'] = time.time()
    st, body = d._build()
    assert len(json.loads(body)['records']) == 1         # back to the collector copy, never a silently old direct board


def test_unreadable_direct_body_is_a_failed_read_not_an_empty_board(env):
    env.setattr(ppd, '_fetch', lambda: {'unexpected': True})
    d._build()
    settle()
    assert ppd._B['at'] == 0.0 and ppd._B['error']
    assert len(json.loads(d._build()[1])['records']) == 1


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
        ppd.current()
        worst.append(time.time() - t0)
    ts = [threading.Thread(target=member) for _ in range(700)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert len(calls) == 1 and max(worst) < 0.5          # one read for 700 members, nobody waited on it
    gate.set()
    settle()
    assert ppd.current() is not None and len(ppd.current()[0]['data']) == 20


def test_reader_asks_partner_api_for_the_dota_league(monkeypatch):
    seen = []

    class R:
        def raise_for_status(self): pass
        def json(self): return {'data': [], 'included': []}

    import requests
    monkeypatch.setattr(requests, 'get', lambda url, params=None, **kw: seen.append((url, params, kw)) or R())
    body = REAL_FETCH()
    assert body == {'data': [], 'included': []}
    url, params, kw = seen[0]
    assert 'partner-api.prizepicks.com' in url and params['league_id'] == 174 and kw['timeout'] == ppd.TIMEOUT
