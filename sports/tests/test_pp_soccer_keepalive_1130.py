"""boardfix-1130 defect 2 (soccer member board flicker): between 18:48 and 19:45Z on 2026-11-30 the soccer board went 37, 29, 6,
0, 40, 46, 0, 6, 10, 18 rows with every feed ok, and Ipswich - Coventry (EPL, kickoff the next day) came and went. Watched again
20:29-20:41Z (cs2_scout_ops/logs/ar_1130/boardfix_1130/soccer_watch_2029-2041Z.jsonl): at coverage level 1 (one PrizePicks
request per 90 s) tab 82 was read at 20:37:04 and again at 20:39:57 because tab 82 always went first once due (170 s), while the
EPL tab's rows (read 20:35:07) passed their own 300 s: at 20:40:56 the board had 1 row instead of 42, back at 20:41:51 after EPL
was read at 20:41:37 (a 390 s gap, no 429 anywhere). With the streak guard, every third non-82 slot also went to another league
whose rows could not be kept on, so they showed for five minutes and left again.

Now each request goes to the source whose rows leave the board soonest among the sources the level can keep on (tab 82, then
the priority tabs, then the leagues already on the board, then the soonest kick-off), so a line that is still offered stays on
the board between reads. MAX_AGE (300 s), the level, the request count, spacing, back-off and the 170 s re-read floor are
unchanged; SCOUT_SOCCER_PP_KEEPALIVE=0 restores the previous order exactly."""
import json
import random
from collections import Counter
from datetime import datetime, timedelta

import pytest

from sports import expansion_board as board
from sports.tests.test_pp_soccer_leagues_1119 import env, run, status, pp_tab  # noqa: F401
from sports.tests.test_pp_soccer_epl_priority_1120 import SOON, live_like

ONLY_82_EPL = {82: ('SOCCER', 10, 'soccer', None), 14: ('EPL', 50, 'soccer', None), 6: ('MLS', 0, 'soccer', None),
               531: ('La Liga', 0, 'soccer', None)}


def epl(env, start=SOON, n=3):
    env['tabs'][14] = pp_tab(14, 'EPL', [(f'14{i}', f'p2{i}', 'Shots', 1.5 + i, 'standard') for i in range(n)],
                             teams=('Ipswich', 'Coventry'), full=(('Ipswich', 'Ipswich Town'), ('Coventry', 'Coventry City')),
                             start=start)


def watch(env, steps):
    """Runs at the given spacings; after each, the rows a member sees at every 5 s until the next run, by source."""
    out = []
    for step in steps:
        env['calls'].clear()
        snap = board.collect('soccer')
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        worst = None
        for t in range(0, int(step), 5):
            at = built + timedelta(seconds=t)
            seen = Counter(r.get('pp_league') or 'SOCCER' for r in snap['offers']
                           if (at - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds() <= board.MAX_AGE)
            worst = seen if worst is None else Counter({k: min(worst[k], seen[k]) for k in set(worst) | set(seen)})
        out.append((list(env['calls']), worst))
        env['clock'].t += timedelta(seconds=step)
    return out


# Runs 50-90 s apart (45 s nominal): live at level 1 the PrizePicks soccer requests were 97-174 s apart (20:26-20:41Z), the
# job's runs later than 45 s and one run's share of credit capped at one request, so the fraction earned past it was lost.
_R = random.Random(2)
LIVE_STEPS = [_R.randint(50, 90) for _ in range(80)]


def _gaps(env, monkeypatch, keepalive):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    if keepalive is not None:
        monkeypatch.setenv('SCOUT_SOCCER_PP_KEEPALIVE', keepalive)
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    runs = watch(env, LIVE_STEPS)
    after = runs[6:]                                                # after the first round
    return sum(1 for _, seen in after if not seen['EPL']), sum(1 for _, seen in after if not seen['SOCCER']), runs


def test_the_live_shape_keeps_epl_and_tab_82_on_the_board_between_reads(env, monkeypatch):
    epl_gaps, base_gaps, runs = _gaps(env, monkeypatch, None)
    assert epl_gaps == 0 and base_gaps == 0
    assert all(len([c for c in calls if c != 'leagues']) <= 1 for calls, _ in runs)        # still one request a run at most
    reads = Counter(c for calls, _ in runs for c in calls if c != 'leagues')
    assert reads[82] >= 0.4 * sum(reads.values()) and reads[14] >= 0.4 * sum(reads.values())
    assert sum(reads.values()) <= sum(LIVE_STEPS) / board.LEVEL_UNIT_S + 1      # never past level 1: one request per 90 s


def test_the_previous_order_drops_the_epl_lines_on_the_same_runs(env, monkeypatch):
    """The reproduction: the same runs with the previous order (kill switch) leave the EPL lines off the board between reads."""
    epl_gaps, _, _ = _gaps(env, monkeypatch, '0')
    assert epl_gaps > 0


def test_level_one_with_every_league_listed_keeps_the_kept_sources_steady(env, monkeypatch):
    """Six sources at level 1: the level keeps two on the board for good (tab 82 + the EPL priority tab); the others are not
    flashed on for five minutes and off again."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    live_like(env)
    runs = watch(env, [45] * 120)
    after = runs[8:]
    assert all(seen['SOCCER'] for _, seen in after) and all(seen['EPL'] for _, seen in after)
    for name in ('MLS', 'Liga MX', 'Serie A', 'La Liga'):
        on = [bool(seen[name]) for _, seen in runs]
        drops = [i for i, (a, b) in enumerate(zip(on, on[1:])) if a and not b]
        assert len(drops) <= 1, name           # at most once: its first read (lines not known yet), never again
    st = status(env)
    assert st['coverage']['level'] == 1 and st['keepalive']['on'] and st['keepalive']['capacity'] == 2
    assert st['keepalive']['kept'] == [82, 14]


def test_a_higher_level_keeps_more_sources_on(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '3')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '3')
    live_like(env)
    runs = watch(env, [45] * 60)
    after = runs[10:]
    for name in ('SOCCER', 'EPL', 'MLS', 'Liga MX', 'Serie A', 'La Liga'):
        assert all(seen[name] for _, seen in after), name
    assert status(env)['keepalive']['capacity'] >= 6


def test_without_epl_lines_the_next_league_takes_the_slot_and_stays(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    live_like(env)
    env['tabs'][14] = pp_tab(14, 'EPL', [('14a', 'p2', 'Shots', 1.5, 'demon')], start=SOON)     # no standard line
    runs = watch(env, [45] * 120)
    after = runs[40:]
    kept = status(env)['keepalive']['kept']
    assert kept[0] == 82 and len(kept) == 2 and kept[1] != 14
    name = {6: 'MLS', 536: 'Liga MX', 534: 'Serie A', 531: 'La Liga'}[kept[1]]
    assert all(seen[name] for _, seen in after) and all(seen['SOCCER'] for _, seen in after)


def test_a_failed_read_never_keeps_a_line_past_its_own_300_s(env, monkeypatch):
    """EPL reads failing (429) from some point: at every snapshot no row is older than 300 s at its own built_at, the EPL rows
    leave once their 300 s are over, and tab 82 stays on.
    soccer-collapse-1201: pinned with its back-off recovery off (the back-off then reads tab 82 only); the flag-on twin, where the
    EPL tab gets one back-off try and tab 82 may be off once for at most 60 s, is in test_soccer_collapse_1201.py."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_RECOVER', '0')
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    watch(env, [45] * 10)
    env['fail'] = {14: 429}
    t_fail = env['clock'].t
    for _ in range(16):
        snap = board.collect('soccer')
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        ages = [(built - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds() for r in snap['offers']]
        assert ages and max(ages) <= board.MAX_AGE
        if (built - t_fail).total_seconds() > board.MAX_AGE + 5:
            assert not [r for r in snap['offers'] if r.get('pp_league') == 'EPL']
        assert [r for r in snap['offers'] if not r.get('pp_league')]                    # tab 82's own line stays
        env['clock'].t += timedelta(seconds=45)
    assert board.MAX_AGE == 300


def _six(env, monkeypatch, level):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', str(level))
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', str(level))
    live_like(env)


@pytest.mark.parametrize('level', [1, 2, 3])
def test_late_runs_at_every_level_never_drop_tab_82_or_epl(env, monkeypatch, level):
    """Review: the kept set is sized from what the runs can really spend (one run's cap, the measured run spacing), so late
    runs at level 2 / 3 never over-fill it and fail every kept source in turn."""
    _six(env, monkeypatch, level)
    runs = watch(env, LIVE_STEPS)
    after = runs[12:]
    assert all(seen['SOCCER'] for _, seen in after) and all(seen['EPL'] for _, seen in after)
    ka = status(env)['keepalive']
    assert 2 <= ka['capacity'] <= 6 and ka['kept'][:2] == [82, 14] and ka['run_gap_s'] > 45
    on = {name: [bool(seen[name]) for _, seen in after] for name in ('MLS', 'Liga MX', 'Serie A', 'La Liga')}
    for name, v in on.items():                                   # a kept league stays; the others are not flashed on and off
        assert sum(1 for a, b in zip(v, v[1:]) if a and not b) <= 1, name


@pytest.mark.parametrize('broken', ['empty', 'bad_body'])
def test_a_failing_league_never_holds_a_kept_slot(env, monkeypatch, broken):
    """Review: EPL without standard lines, level 1; the league holding the second kept slot then fails every read (an empty
    answer from a listed tab, or a broken body - not a 429): after two failures the slot moves to the next league."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    live_like(env)
    env['tabs'][14] = pp_tab(14, 'EPL', [('14a', 'p2', 'Shots', 1.5, 'demon')], start=SOON)
    watch(env, [45] * 60)
    first = status(env)['keepalive']['kept'][1]
    if broken == 'empty':
        env['fail'] = {first: 'empty'}
    else:
        env['tabs'][first] = 'not json'
    watch(env, [45] * 40)
    kept = status(env)['keepalive']['kept']
    assert kept[0] == 82 and kept[1] not in (first, 14)
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert int(st['per'][str(first)]['fails']) >= 2


def test_cool_off_and_back_off_still_read_tab_82_only_and_say_how_long_epl_is_off(env, monkeypatch):
    """Not fixed here (rate-limit policy): another consumer's 429 before a run (cool-off) or two own 429s in 15 min (back-off,
    600 s) read tab 82 only, so the EPL rows can lapse while that lasts. Pinned with numbers so a change is seen."""
    import time as _t
    import types
    from sports import expansion_sources as sources
    shim = types.SimpleNamespace(**{k: getattr(_t, k) for k in dir(_t) if not k.startswith('__')})
    shim.time = env['clock'].mono
    monkeypatch.setattr(board, 'time', shim)
    monkeypatch.setattr(sources, 'time', shim)
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    env['listed'] = dict(ONLY_82_EPL)
    epl(env)
    watch(env, [45] * 10)
    off = []
    for _ in range(12):                                         # 9 min: another consumer's 429 before every run
        sources.record_429('nba_nfl')
        (calls, seen), = watch(env, [45])
        assert all(c == 82 for c in calls if c != 'leagues')
        off.append(not seen['EPL'])
    assert any(off)                                             # the EPL rows lapse under a sustained cool-off (known gap)
    runs = watch(env, [45] * 10)                                # cool-off over: back on within the level's pace
    assert all(seen['EPL'] for _, seen in runs[5:])


def test_kill_switch_restores_the_previous_order(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEEPALIVE', '0')
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    live_like(env)
    runs = watch(env, [45] * 60)
    others = Counter(c for calls, _ in runs for c in calls if c not in ('leagues', 82, 14))
    assert len(others) >= 3                                          # the streak guard's rotation, as before
    assert status(env)['keepalive']['on'] is False


@pytest.mark.parametrize('level,every,gap,want', [(1, 45, None, 2), (2, 45, None, 5), (3, 45, None, 8), (1, 180, None, 1),
                                                   (5, 45, None, 13), (2, 45, 70, 3), (1, 45, 70, 2), (1, 45, 120, 1),
                                                   (3, 45, 70, 6), (2, 45, 90, 2), (3, 45, 90, 4)])
def test_capacity(level, every, gap, want):
    assert board.keep_capacity(level, every, gap) == want


def test_credit_carry_has_its_own_switch(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_CREDIT_CARRY', '0')
    assert board.pp_keepalive_on() and not board.pp_credit_carry_on()
    monkeypatch.delenv('SCOUT_SOCCER_PP_CREDIT_CARRY')
    assert board.pp_credit_carry_on()
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEEPALIVE', '0')
    assert not board.pp_credit_carry_on()                       # the order's kill switch turns the carry off too
