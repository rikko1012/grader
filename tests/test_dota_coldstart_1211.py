"""dota-coldstart-1211: right after a deploy the Dota board served lettered lines as "No forecast" (and no Underdog rows) until the
forecast index finished its first load. Transient-failure rule: a cold start never shows a lettered line as ungraded; until a
forecast load has completed since boot the rows a forecast would decide are held off the board (feed 'loading'), a partial board
is kept only SHORT_KEEP s, and the board after warm-up is exactly the board the loaded index gives. Real loader, real journal."""
import copy
import json
import threading
import time
from datetime import datetime, timezone

import pytest

import dota_estimates as est
import dota_history
import workspace_dota as d
from gradecore import dota_policy
from tests.test_dota_forecast_show import journal, show  # noqa: F401 (fixtures)
from tests.test_dota_grades_on import mv
from tests.test_workspace_dota_ud import isolated, join_ud_threads, one_line, ud_loaded  # noqa: F401 (autouse fixture)


def _join_est(timeout=10):
    for t in [t for t in threading.enumerate() if t.name == 'dota-estimates']:
        t.join(timeout)


@pytest.fixture
def cold(show, monkeypatch):
    """Owner override on, a fresh worker pass, the PrizePicks collector down, est.load gated (the first load 'runs' until opened)."""
    monkeypatch.setenv(dota_policy.OWNER_ENV, mv())
    monkeypatch.setattr(est, 'read_pass', lambda: {'ok_at': datetime.now(timezone.utc).isoformat(), 'read_at': time.time()})
    monkeypatch.setattr(dota_history, 'board', lambda max_age=0: (_ for _ in ()).throw(OSError('pp down')))
    monkeypatch.setattr(dota_history, 'read', lambda rows: {})
    gate, calls, real = threading.Event(), [], est.load
    state = {'fail': False}

    def gated(path, now=None, cache=None):
        calls.append(1)
        gate.wait(10)
        if state['fail']:
            raise OSError('database is locked')
        return real(path, now, cache)
    monkeypatch.setattr(est, 'load', gated)
    body = copy.deepcopy(show['body'])
    for ln in body['over_under_lines']:
        ln['over_under']['appearance_stat']['graded_by'] = 'high_score'
    fantasy = one_line(name='13', stat=('fantasy_points_on_games_1_2', 'Fantasy Points in Games 1+2'))['over_under_lines'][0]
    fantasy.update(id='LF')
    fantasy['over_under'].update(id='OUF')
    fantasy['over_under']['appearance_stat']['appearance_id'] = body['appearances'][0]['id']
    body['over_under_lines'].append(fantasy)
    ud_loaded(body)
    yield {'gate': gate, 'calls': calls, 'state': state}
    gate.set()
    _join_est()
    join_ud_threads()


def _board():
    st, raw = d._build()
    return json.loads(raw)


def test_cold_start_never_shows_no_forecast_on_a_forecastable_row(cold, monkeypatch):
    b = _board()
    kills = [r for r in b['records'] if r['market']['stat_label'] == 'Kills']
    # Current offers stay visible during a cold read. Only the recommendation waits.
    assert len(kills) == 2
    for row in kills:
        sc = row['scout']
        assert sc['hold']['short'] == 'Line only' and not row.get('slip_ok')   # no saved series for these lines: no past results claimed
        assert not any(sc.get(k) for k in ('side','projection','p_side','p_over','p_under','grade','units'))
        assert not row.get('dota_estimate') and not row.get('point_estimate')
        code, card = d.line_doc(None,'dota',row['offer']['platform'],row['offer']['offer_id'])
        assert code == 200 and card['record']['scout'] == sc and not card['forecast']
    assert not any(r['scout'].get('hold') == d.HOLD for r in b['records'])
    fantasy = [r for r in b['records'] if r['market']['stat_label'] == 'Fantasy Points']
    assert len(fantasy) == 1 and fantasy[0]['scout']['hold']['short'] == d.NO_STAT_SHORT   # a definite fact stays
    assert b['feeds']['underdog']['state'] == 'loading'
    assert len(d._SNAP['held']) == 2 and all(k not in d._SNAP['index'] for k in d._SNAP['held'])
    out = d._build_shared()
    assert len(out) == 3 and out[2] == d.SHORT_KEEP                   # the held board is kept a few seconds only
    # a slip recheck of a held line asks to retry, it never says the line is gone
    key = next(iter(d._SNAP['held']))
    monkeypatch.setattr(d, 'snapshot', lambda srv, sport='dota': d._SNAP)
    leg = {'book': key[0], 'row_id': key[1], 'side': 'over', 'line': 4.5, 'rev': 'x'}
    res = d.check_leg(None, leg, 'dota', datetime.now(timezone.utc))
    assert res['ok'] is False and res['problems'][0]['code'] == 'retry' and res['problems'][0].get('retry')

    # warm-up done: the lettered rows come back, byte-identical to the board the loaded index gives
    cold['gate'].set()
    _join_est()
    join_ud_threads()
    assert est.ready()
    warm_raw = d._build()[1]
    warm = json.loads(warm_raw)
    graded = [r for r in warm['records'] if r['scout'].get('grade')]
    assert len(graded) == 2 and 'held' not in d._SNAP and warm['feeds']['underdog']['state'] == 'ok'
    index, _ = est.current()
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    assert d._build()[1] == warm_raw
    assert len(cold['calls']) == 1


def test_a_failed_first_load_keeps_holding_until_a_load_completes(cold, monkeypatch):
    cold['state']['fail'] = True
    _board()
    cold['gate'].set()
    _join_est()
    join_ud_threads()
    assert not est.ready() and est.status()['error'] == 'OSError'
    b = _board()                                                       # no completed read: still held, never "No forecast"
    assert sorted(r['market']['stat_label'] for r in b['records']) == ['Fantasy Points','Kills','Kills']
    assert sum(r['scout']['hold']['short'] == 'Line only' for r in b['records']) == 2
    assert b['feeds']['underdog']['state'] == 'loading'
    assert len(d._build_shared()) == 2                                 # a failure is not rebuilt every 5 s (normal TTL)
    cold['state']['fail'] = False
    with est._LOCK:
        est._S['checked'] = 0.0                                        # the next CHECK_S retry
    _board()
    _join_est()
    b = _board()
    assert sum(1 for r in b['records'] if r['scout'].get('grade')) == 2 and b['feeds']['underdog']['state'] == 'ok'


def test_flag_off_or_loaded_board_is_unchanged(cold, monkeypatch):
    """SCOUT_DOTA_FORECAST_SHOW=0: nothing is held (the rows read "No forecast" as main's flag-off board)."""
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '0')
    b = _board()
    assert sum(1 for r in b['records'] if r['scout'].get('hold') == d.HOLD) == 2 and 'held' not in d._SNAP
    assert est.ready()


def test_partial_board_is_not_cached_as_complete(cold, monkeypatch):
    """Through the real single-flight cache: a cold board (forecasts loading) is reused for SHORT_KEEP s only, so the first board
    after the load lands is the complete one; a complete board is reused for the full 60 s. 700 reads at once: one build."""
    import server
    server._RESULTS.clear()
    builds = []
    real = d._build

    def counted():
        builds.append(1)
        return real()
    monkeypatch.setattr(d, '_build', counted)
    snaps, errs = [], []

    def read():
        try:
            snaps.append(d.snapshot(server, 'dota'))
        except Exception as e:                      # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=read) for _ in range(700)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert not errs and len(builds) == 1 and len(cold['calls']) == 1
    assert sum(r['scout']['hold']['short'] == 'Line only' for r in json.loads(snaps[0]['body'])['records']) == 2

    def age(s):                                     # move the cached board s seconds into the past
        with server._RG:
            v = server._RESULTS[('ws_dota',)]
            server._RESULTS[('ws_dota',)] = (v[0] - s, v[1], v[2], v[3] - s) + tuple(v[4:])
    cold['gate'].set()
    _join_est()
    join_ud_threads()
    age(d.SHORT_KEEP + 1)
    snap = d.snapshot(server, 'dota')
    assert len(builds) == 2 and sum(1 for r in json.loads(snap['body'])['records'] if r['scout'].get('grade')) == 2
    age(d.SHORT_KEEP + 1)                           # complete board: still the cached one
    assert d.snapshot(server, 'dota') is snap and len(builds) == 2
    server._RESULTS.clear()


def test_board_continuity_can_revert_independently(cold, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_COLD_LINES","0")
    b = _board()
    assert [r['market']['stat_label'] for r in b['records']] == ['Fantasy Points']
    assert len(d._SNAP['held']) == 2 and not d._SNAP.get('warming')


def test_cold_inventory_is_pending_not_a_real_zero(cold, monkeypatch):
    from types import SimpleNamespace
    import workspace_api as api

    _board()
    monkeypatch.setattr(api, "_sport_q", lambda *args: "dota")
    monkeypatch.setattr(d, "snapshot", lambda *_: d._SNAP)
    handler = SimpleNamespace(send=lambda status, body: (status, body))

    def inventory():
        return api.get_sport_lines(handler, None, {}, None, None, None)

    assert d._SNAP["warming"]
    assert inventory() == (200, {"sport": "dota", "books": [], "warming": True})
    cold["gate"].set()
    _join_est()
    join_ud_threads()
    _board()
    assert inventory() == (200, {"sport": "dota", "books": ["underdog"]})
    d._SNAP["index"] = {}
    assert inventory() == (200, {"sport": "dota", "books": []})


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
