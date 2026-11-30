"""boardfix-1130 review fixes (soccer keep-alive + credit carry, on top of af5252d1).

1. One late run evicted EPL: run_gap jumped to the latest gap (any gap up to 180 s), keep_capacity() fell from 2 to 1 above
   ~95 s, EPL left `kept`, and the spare slots only took unknown / failing tabs, so EPL was not read (credit unspent) until
   run_gap decayed - 4-10 minutes off after one 110-170 s gap, worse than the previous order. Now: the kept set is sized
   from the second longest of the last RUN_GAPS_N gaps (one late run never shrinks it); a known league still on the board
   takes unspent credit; the priority tab (EPL) the nominal kept set holds is read with unspent credit even off the board;
   kept sources off the board or about to leave it are read in kept order (tab 82 first); a free kept slot is filled.
2. The credit carry banked to 1.999 through a back-off, hold, pause or idle run and then sent requests in consecutive 45 s
   runs (right after a 429). Now the carry only runs on from a normal run across a run gap (never through a back-off,
   cool-off, hold, 429 or pause), and two requests are never closer than CARRY_SPACING_S / level (never consecutive 45 s
   runs); at steady 45 s runs and after a back-off or pause the requests are exactly those without the carry."""
import json
import random
from datetime import timedelta

import pytest

from sports import expansion_board as board
from sports.tests.test_pp_soccer_leagues_1119 import env, status  # noqa: F401
from sports.tests.test_pp_soccer_epl_priority_1120 import live_like
from sports.tests.test_pp_soccer_keepalive_1130 import ONLY_82_EPL, LIVE_STEPS, epl, watch

PATTERN = [60, 45, 75, 50, 80, 45, 60, 55]          # reviewer's level-1 pattern (all under 95 s)
# live run-to-run gaps of the soccer job, 2026-11-30 (reviewer poll 21:17-21:24Z + builder watch 20:28-20:41Z)
LIVE = [110, 38, 46, 47, 47, 62, 70, 97, 42, 79, 40, 43, 84, 41, 76, 45, 43, 86, 49, 50]


def _level(monkeypatch, level, keepalive=None, carry=None):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', str(level))
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', str(level))
    for name, v in (('SCOUT_SOCCER_PP_KEEPALIVE', keepalive), ('SCOUT_SOCCER_PP_CREDIT_CARRY', carry)):
        if v is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, v)


def _epl_off_runs(env, monkeypatch, steps, keepalive=None, warm=None, skip=0):
    _level(monkeypatch, 1, keepalive)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    if warm:
        watch(env, warm)
    return [i for i, (_, seen) in enumerate(watch(env, steps)) if not seen['EPL'] and i >= skip]


@pytest.mark.parametrize('late', [97, 100, 110, 120, 130, 140, 150, 160])
def test_one_late_run_never_takes_epl_off(env, monkeypatch, late):
    assert _epl_off_runs(env, monkeypatch, PATTERN * 3 + [late] + PATTERN * 3, skip=6) == []


@pytest.mark.parametrize('late', [100, 120, 150])
def test_one_late_run_after_60_s_runs(env, monkeypatch, late):
    assert _epl_off_runs(env, monkeypatch, [late] + [60] * 30, warm=[60] * 20) == []


def test_one_late_run_keeps_the_kept_set(env, monkeypatch):
    _level(monkeypatch, 1)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    watch(env, [45] * 12)
    for step in [150] + [45] * 6:
        (calls, _), = watch(env, [step])
        ka = status(env)['keepalive']
        assert ka['capacity'] == 2 and ka['kept'] == [82, 14], ka


def test_a_very_late_run_is_no_worse_than_the_previous_order(env, monkeypatch):
    steps = PATTERN * 3 + [170] + PATTERN * 3
    now = len(_epl_off_runs(env, monkeypatch, steps, skip=6))
    assert now <= 1                                   # the 170 s gap itself (EPL read before it, 300 s run out inside it)


def test_a_very_late_run_previous_order_reference(env, monkeypatch):
    steps = PATTERN * 3 + [170] + PATTERN * 3
    assert len(_epl_off_runs(env, monkeypatch, steps, keepalive='0', skip=6)) >= 2


@pytest.mark.parametrize('hi', [100, 110])
def test_random_spacing_up_to_110_s_beats_the_previous_order(env, monkeypatch, hi):
    """Reviewer: 80 runs at random.Random(7).randint(40, 110): EPL off 2,332 s with keep-alive vs 777 s with the old order."""
    r = random.Random(7)
    steps = [r.randint(40, hi) for _ in range(80)]
    secs = sum(steps[i] for i in _epl_off_runs(env, monkeypatch, steps, skip=6))
    assert secs <= 120, secs                           # was 2,332 s (hi 110) at af5252d1; the old order: 777 s / 219 s


def test_the_live_gaps_replayed_keep_epl_and_tab_82_on(env, monkeypatch):
    _level(monkeypatch, 1)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    watch(env, [45] * 8)
    runs = watch(env, LIVE * 4)
    assert all(seen['EPL'] and seen['SOCCER'] for _, seen in runs)


@pytest.mark.parametrize('level', [2, 3])
def test_a_late_run_at_higher_levels(env, monkeypatch, level):
    """Reviewer: after [130] at level 2 af5252d1 had EPL 180 s, MLS 405, Liga MX 900, Serie A / La Liga 1,210 s off; at level 3
    MLS 225, Liga MX 360, La Liga 495. Now tab 82 never goes off, at level 3 nothing does, and at level 2 one 130 s run costs
    at most one kept league one short spell besides the gap itself."""
    _level(monkeypatch, level)
    live_like(env)
    watch(env, [45] * 30)
    before = status(env)['keepalive']['kept']
    steps = [130] + [45] * 30
    runs = watch(env, steps)
    names = {82: 'SOCCER', 14: 'EPL', 6: 'MLS', 536: 'Liga MX', 534: 'Serie A', 531: 'La Liga'}
    off = {names[lid]: sum(s for s, (_, seen) in zip(steps, runs) if not seen[names[lid]]) for lid in before}
    assert off['SOCCER'] == 0
    if level == 3:
        assert sum(off.values()) == 0, off
    else:
        assert all(v <= 180 for v in off.values()) and sum(off.values()) <= 310, off
        assert len(before) == 5                        # the fifth slot is filled (it stayed empty at af5252d1)
    assert status(env)['keepalive']['kept'] == before


def test_level_two_fills_its_free_kept_slot(env, monkeypatch):
    _level(monkeypatch, 2)
    live_like(env)
    runs = watch(env, [45] * 40)
    ka = status(env)['keepalive']
    assert ka['capacity'] == 5 and len(ka['kept']) == 5
    for lid, name in ((82, 'SOCCER'), (14, 'EPL'), (6, 'MLS'), (536, 'Liga MX'), (534, 'Serie A')):
        if lid in ka['kept']:
            assert all(seen[name] for _, seen in runs[12:]), name


def _request_times(env, steps):
    t, times = 0, []
    for step in steps:
        (calls, _), = watch(env, [step])
        times += [t] * len([c for c in calls if c != 'leagues'])
        t += step
    return times


@pytest.mark.parametrize('carry', [None, '0'])
def test_steady_45_s_runs_send_exactly_what_they_did_without_the_carry(env, monkeypatch, carry):
    _level(monkeypatch, 1, carry=carry)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    times = _request_times(env, [45] * 80)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert set(gaps) == {90}, sorted(set(gaps))       # af5252d1: gaps {45, 135}, 20 of them under 90 s


def test_the_carry_never_sends_in_consecutive_45_s_runs(env, monkeypatch):
    _level(monkeypatch, 1)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    steps = [45] * 80 + LIVE_STEPS
    times = _request_times(env, steps)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= board.CARRY_SPACING_S         # af5252d1: 45 s
    assert max(sum(1 for x in times if s <= x < s + board.LEVEL_UNIT_S) for s in times) <= 2
    assert len(times) <= sum(steps) / board.LEVEL_UNIT_S + 1     # never past level 1 over time


def _pause_requests(env, monkeypatch, carry, pause):
    _level(monkeypatch, 1, carry=carry)
    live_like(env)
    watch(env, [45] * 20)
    env['clock'].t += timedelta(seconds=pause)
    return [[c for c in calls if c != 'leagues'] for calls, _ in watch(env, [45] * 6)]


@pytest.mark.parametrize('pause', [300, 900])
def test_after_a_pause_the_requests_are_those_without_the_carry(env, monkeypatch, pause):
    got = _pause_requests(env, monkeypatch, None, pause)
    assert got == [[82], [], [14], [], [82], []], got       # af5252d1: [82], [14], [536], [], [82] - a burst


def _backoff_requests(env, monkeypatch, carry):
    _level(monkeypatch, 1, carry=carry)
    live_like(env)
    watch(env, [45] * 20)
    env['fail'] = {82: 429, 14: 429, 6: 429, 536: 429, 534: 429, 531: 429}
    log = []
    for _ in range(30):
        (calls, _), = watch(env, [45])
        st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
        log.append(([c for c in calls if c != 'leagues'], round(float(st['aimd'].get('credit') or 0), 4)))
        if st.get('backoff_until') and env.get('fail'):
            env['fail'] = {}
    return log


@pytest.mark.parametrize('carry', [None, '0'])
def test_after_a_back_off_the_requests_are_those_without_the_carry(env, monkeypatch, carry):
    """af5252d1: credit sat at 1.999 through the back-off and the runs right after it sent [14], [82], [536]."""
    log = _backoff_requests(env, monkeypatch, carry)
    assert [c for c, _ in log] == BACKOFF_REQUESTS
    assert max(credit for _, credit in log[2:]) <= 1.0


BACKOFF_REQUESTS = ([[82], [], [14], [], [82]] + [[], [], [], [82]] * 2 + [[], [], [], [14], [], [82]]
                    + [[], [14], [], [82]] * 2 + [[], [14], []])


def test_carry_state_never_banks_through_a_pause(env, monkeypatch):
    _level(monkeypatch, 1)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    watch(env, [60] * 10)
    env['clock'].t += timedelta(seconds=900)
    watch(env, [45])
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert float(st['aimd']['credit']) < 1.0          # the first run after a pause: one run's share, spent at once


def _six_level_one(env, monkeypatch, steps, fail=None):
    _level(monkeypatch, 1)
    live_like(env)
    if fail:
        env['fail'] = {fail: 'empty'}
    watch(env, [45] * 12)
    runs, times = [], []
    for s in steps:
        run = watch(env, [s])
        runs += run
        n = len([c for c in run[0][0] if c != 'leagues'])
        if n:                                        # the request time as the job stamps it (the clock moves inside a run)
            at = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))['aimd']['req_at']
            times += [board.parse_utc(at).timestamp()] * n
    off = {n: sum(s for s, (_, seen) in zip(steps, runs) if not seen[n]) for n in ('SOCCER', 'EPL')}
    return off, times, status(env)['keepalive']


@pytest.mark.parametrize('fail', [None, 6])
@pytest.mark.parametrize('shape', ['live', 'late110', 'late150'])
def test_production_shape_six_leagues_at_level_one(env, monkeypatch, fail, shape):
    """The live shape: six leagues at level 1 (MLS failing every read in the second case). The replayed live gaps (110 and 97 s
    among them) put the measured capacity at 1, so EPL is held as the nominal priority tab, never behind discovery reads
    (before: EPL 698 s off, 2,109 s with a failing league)."""
    steps = {'live': LIVE * 4, 'late110': PATTERN * 3 + [110] + PATTERN * 3, 'late150': PATTERN * 3 + [150] + PATTERN * 3}[shape]
    off, times, ka = _six_level_one(env, monkeypatch, steps, fail)
    assert off['SOCCER'] <= (60 if fail else 0), off
    assert off['EPL'] <= (150 if shape == 'late150' else 0), off              # late150: the gap itself
    assert 14 in ka['kept'] + ka['priority_held']
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= board.CARRY_SPACING_S, min(gaps)
    assert max(sum(1 for x in times if s <= x < s + board.LEVEL_UNIT_S) for s in times) <= 2
    assert len(times) <= sum(steps) / board.LEVEL_UNIT_S + 1
