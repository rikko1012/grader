"""repairs-1204 R8: PrizePicks soccer league coverage under the live 429 pattern (SCOUT_SOCCER_PP_KEPT_LINES).

Live ops 2026-12-04 06:19-06:45Z: seven sources with member lines (tab 82 ~55, La Liga 64, Ligue 1 45, EPL 35, Serie A 22,
Bundesliga 17, MLS), level 1-3 (627 halvings: 429s per 24 h nba_nfl 69, soccer 50, tennis 21), soccer-quotes runs 67-104 s
apart (nominal 45 s), keep-alive capacity 1-2: kept [82] / [82, Serie A]. EPL (the priority tab, 3,598 projections listed)
was last read 2026-12-03 19:56:08Z, four minutes before its 20:00 kick-off: once its rows started and left the board it ranked
last ("~") and was never read again. collapse.rows_lost rate_limited 7,934 / not_reread 3,887.

Budget arithmetic: keeping all five sources with unstarted lines inside their 300 s needs one request every
(300 - run gap - 15) / 5 = 36-44 s from soccer alone - above what the shared IP sustains (soccer's own 429 at level 3). The
repair cannot cover every league; it changes WHICH sources the level's requests keep on the board:
  - a stale tab (its known kick-offs passed, no line on the board, /leagues still lists it) has unknown lines again: the
    priority tab is read as a kept source, any other tab takes spare credit only;
  - kept slots after the priority tabs and the incumbents on the board go to the leagues with the most member lines;
  - (SCOUT_SOCCER_PP_BEST_EXTRA) the one slot past the measured capacity goes to the best league when no priority tab
    needs it. This one SPENDS MORE REQUESTS: credit the previous order left unspent (kept [82], tab 82 due every second
    run), still never past the level's own rate. The two others alone keep the request count (test at 67 s gaps).
Tab 82's ~1.4 % off-time in these replays is the existing two-source schedule under the assumed limiter: the previous order
with EPL fresh (not stale) shows the same (control below).

The simulation below is deterministic: fake clock, the live run gaps, another consumer's 429 every 16 min (90 per 24 h),
and own 429s from an assumed limiter (a soccer request draws a 429 when soccer already sent LIMIT_N in the last LIMIT_S).
"""
import json
import time
from collections import Counter
from datetime import datetime, timedelta

import pytest

from sports import expansion_board as board, expansion_sources as sources, net
from sports.tests.test_pp_soccer_leagues_1119 import env, status, pp_tab  # noqa: F401

T0 = '2026-12-04T06:20:00Z'
GAPS = [104, 67, 88, 95, 72, 101, 84, 67, 110, 79]           # live soccer-quotes run gaps (ops run_gap_s 67-104)
OTHER_429_S = 960                                           # nba_nfl 69 + tennis 21 per 24 h: one every 16 min
LIMIT_N, LIMIT_S = 2, 90                                    # assumed: the IP's share left for soccer (level 3 drew a 429)


def _at(hours):
    return (datetime.fromisoformat(T0.replace('Z', '+00:00')) + timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')


# (tab id, name, member lines, first kick-off in hours after T0) - the live counts of 06:19-06:45Z
LIVE_TABS = [(82, 'SOCCER', 55, 6.67), (531, 'La Liga', 64, 14.0), (535, 'Ligue 1', 45, 13.75), (534, 'Serie A', 22, 13.75),
             (533, 'Bundesliga', 17, 13.5), (14, 'EPL', 35, 30.0)]
NAMES = {lid: name for lid, name, _n, _h in LIVE_TABS}
NAMES[6] = 'MLS'


def live_shape(env, epl_hours=30.0, epl_fresh=False, mls_stale=False):
    env['clock'].t = datetime.fromisoformat(T0.replace('Z', '+00:00'))
    env['tabs'] = {}
    for lid, name, n, hours in LIVE_TABS:
        if lid == 14:
            hours = epl_hours
        env['tabs'][lid] = pp_tab(lid, name, [(f'{lid}x{i}', f'p{lid}x{i}', 'Shots', 0.5 + i % 4, 'standard')
                                              for i in range(n)], start=_at(hours))
    env['listed'] = {lid: (name, 4 * n + 100, 'soccer', None) for lid, name, n, _h in LIVE_TABS}
    env['listed'].update({536: ('Liga MX', 0, 'soccer', None), 79: ('UCL', 0, 'soccer', None),
                          6: ('MLS', 0, 'soccer', None)})
    # the live state file at 06:20Z: every league known from its last good read (none of them on the board now), EPL's last
    # read 2026-12-03 19:56:09Z with 35 member lines and a 20:00Z kick-off - long started
    per = {'14': _known('2026-12-03T19:56:09Z', 35, '2026-12-03T20:00:00Z')}
    if epl_fresh:                       # control: EPL's last read already knew this matchday (not stale)
        per['14'] = _known('2026-12-04T06:10:00Z', 35, _at(epl_hours))
    if mls_stale:                       # a stale tab that is NOT a priority tab (MLS as live: last read 2026-12-02 22:48Z)
        env['tabs'][6] = pp_tab(6, 'MLS', [(f'6x{i}', f'p6x{i}', 'Shots', 0.5 + i % 4, 'standard') for i in range(52)],
                                start=_at(20.0))
        env['listed'][6] = ('MLS', 780, 'soccer', None)
        per['6'] = _known('2026-12-02T22:48:09Z', 52, '2026-12-03T00:00:00Z')
    for lid, ok_at in ((531, '2026-12-04T05:01:08Z'), (535, '2026-12-04T05:30:25Z'), (534, '2026-12-04T06:07:22Z'),
                       (533, '2026-12-04T06:14:54Z')):
        _l, _name, n, hours = next(x for x in LIVE_TABS if x[0] == lid)
        per[str(lid)] = _known(ok_at, n, _at(hours))
    d = env['dir']
    d.mkdir(parents=True, exist_ok=True)
    (d / board.PP_STATE).write_text(json.dumps({'per': per}), encoding='utf-8')


def _known(ok_at, n, first_start):
    attempt = (datetime.fromisoformat(ok_at.replace('Z', '+00:00')) - timedelta(seconds=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'ok_at': ok_at, 'attempt_at': attempt, 'rows': [], 'kept': n, 'std': n, 'parsed': n, 'first_start': first_start,
            'fails': 0, 'error': None}


def limiter(env, monkeypatch):
    """Own 429s from the assumed limiter + another consumer's 429 every OTHER_429_S of fake time."""
    inner = env.setdefault('inner_get_json', sources.get_json)     # the harness fake, never a previous limiter
    sent, log = [], {'own_429': 0, 'requests': 0, 'reads': Counter()}
    clock = env['clock']

    def get_json(sport, url, params=None, **kw):
        t = clock.t.timestamp()
        recent = [x for x in sent if t - x < LIMIT_S]
        sent[:] = recent + [t]
        if (params or {}).get('league_id') is not None:
            log['requests'] += 1
            log['reads'][NAMES.get(params['league_id'], params['league_id'])] += 1
        if len(recent) >= LIMIT_N:
            log['own_429'] += 1
            env['calls'].append((params or {}).get('league_id', 'leagues'))
            clock.t += timedelta(seconds=1)
            raise net.HttpError(429, url, '', not_before=None)
        return inner(sport, url, params=params, **kw)
    monkeypatch.setattr(sources, 'get_json', get_json)
    start = clock.t.timestamp()

    def events_since(cursor):
        now = clock.t.timestamp()
        n = int((now - start) // OTHER_429_S)
        # 'at' is real epoch: the board's cool-off compares it with time.time()
        return [{'id': i, 'at': time.time() - (now - (start + i * OTHER_429_S)), 'consumer': 'nba_nfl', 'n': 1,
                 'until': None} for i in range(int(cursor) + 1, n + 1)]
    monkeypatch.setattr(sources, 'pp_events_since', events_since)
    return log


def simulate(env, monkeypatch, flag, runs=120, epl_hours=30.0, gaps=GAPS, extra='1', epl_fresh=False, mls_stale=False):
    """-> {'seconds': {name: member-line-seconds on the board}, 'on': {name: share of time with lines}, requests, 429s}."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', flag)
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', extra)
    monkeypatch.setenv('SCOUT_SOCCER_PP_GROW_S', '600')
    live_shape(env, epl_hours, epl_fresh=epl_fresh, mls_stale=mls_stale)
    log = limiter(env, monkeypatch)
    secs, on, total, samples = Counter(), Counter(), 0, 0
    for i in range(runs):
        step = gaps[i % len(gaps)]
        env['calls'].clear()
        snap = board.collect('soccer')
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        for r in snap['offers']:                     # expiry protection: nothing older than its own 300 s, nothing re-stamped
            age = (built - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds()
            assert 0 <= age <= board.MAX_AGE, r['offer_id']
        for t in range(0, step, 5):
            samples += 1
            at = built + timedelta(seconds=t)
            seen = Counter(r.get('pp_league') or 'SOCCER' for r in snap['offers'] if r.get('variant') == 'standard'
                           and (at - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds()
                           <= board.MAX_AGE)
            for name in NAMES.values():
                secs[name] += 5 * seen[name]
                on[name] += 1 if seen[name] else 0
        total += step
        env['clock'].t += timedelta(seconds=step)
    return {'seconds': dict(secs), 'on': {k: round(v / samples, 3) for k, v in on.items()}, 'total_s': total,
            'requests': log['requests'], 'own_429': log['own_429'], 'reads': dict(log['reads']),
            'lines_avg': round(sum(secs.values()) / (5 * samples), 1)}


def test_budget_arithmetic_full_coverage_is_out_of_reach():
    """Five sources with unstarted member lines, each re-read inside (300 - run gap - KEEP_SLACK_S): soccer alone would need
    a request every 36-44 s, more than the assumed limiter (and the live level-3 429) allows; capacity at the live levels."""
    for gap in (67, 104):
        need = (board.MAX_AGE - gap - board.KEEP_SLACK_S) / 5
        assert 36 <= need <= 44
        assert need < LIMIT_S / LIMIT_N
    assert board.keep_capacity(1, 45, 104) == 1 and board.keep_capacity(2, 45, 104) == 1
    assert board.keep_capacity(1, 45, 67) == 2


def _both(env, monkeypatch, epl_hours, **kw):
    before = simulate(env, monkeypatch, '0', epl_hours=epl_hours, **kw)
    for p in env['dir'].iterdir():
        p.unlink()
    after = simulate(env, monkeypatch, '1', epl_hours=epl_hours, **kw)
    print('R8 before', json.dumps(before))
    print('R8 after ', json.dumps(after))
    # never past level 1 (one request per 90 s, the lowest level AIMD allows)
    assert after['requests'] <= after['total_s'] / board.LEVEL_UNIT_S
    assert after['own_429'] <= before['own_429'] + 1
    return before, after


def _reset(env):
    for p in env['dir'].iterdir():
        p.unlink()


def test_live_pattern_epl_matchday_inside_48_h(env, monkeypatch):
    """EPL (stale since 2026-12-03 20:00Z) kicks off inside PRIORITY_H: read at once as the priority tab, then kept on."""
    before, after = _both(env, monkeypatch, 30.0)
    assert before['on'].get('EPL', 0) == 0 and before['on'].get('La Liga', 0) == 0      # the live picture
    assert after['on']['EPL'] >= 0.9
    assert after['lines_avg'] >= 1.5 * before['lines_avg']          # 55.9 -> 87.9 member lines on average
    _reset(env)
    control = simulate(env, monkeypatch, '0', epl_hours=30.0, epl_fresh=True)   # previous order, EPL not stale
    assert after['on']['SOCCER'] >= control['on']['SOCCER']         # tab 82's off-time is the existing schedule's


def test_live_pattern_epl_matchday_beyond_48_h(env, monkeypatch):
    """The live case at 06:45Z (EPL's next matchday ~54 h away): one refresh read (its new kick-off is known), no slot held;
    the free slot goes to the league kicking off tonight with the most member lines (La Liga, 64 - Serie A's 22 had it)."""
    before, after = _both(env, monkeypatch, 54.0)
    assert after['reads'].get('EPL', 0) <= 2 and after['on']['EPL'] <= 0.05
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert st['per']['14']['first_start'] == _at(54.0)
    assert after['on']['La Liga'] >= 0.9
    assert after['lines_avg'] >= 2 * before['lines_avg']            # 55.9 -> 116.2
    assert after['on']['SOCCER'] >= 0.98


@pytest.mark.parametrize('extra', ['1', '0'])
def test_at_capacity_two_the_same_requests_keep_more_lines(env, monkeypatch, extra):
    """Runs 67 s apart (measured capacity 2, the live 06:45Z state): stale EPL + kept slots by member lines, with or without
    the extra slot, send exactly the requests of the previous order and keep more member lines on (74.0 -> 101.8 / 104.2)."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', extra)
    before = simulate(env, monkeypatch, '0', gaps=[67])
    _reset(env)
    after = simulate(env, monkeypatch, '1', gaps=[67], extra=extra)
    print('R8 67s before', json.dumps(before))
    print('R8 67s after ', json.dumps(after))
    assert after['requests'] <= before['requests'] + 1
    assert after['own_429'] <= before['own_429']
    assert after['lines_avg'] >= 1.3 * before['lines_avg']
    assert after['on']['EPL'] >= 0.9 and after['on']['SOCCER'] >= before['on']['SOCCER']


def test_a_stale_tab_that_is_not_a_priority_tab_is_refreshed_with_spare_credit(env, monkeypatch):
    """MLS as live (last read 2026-12-02 22:48Z, kick-off passed, still listed): the previous order never read it again;
    now spare credit refreshes it and its new kick-off is known, without holding a slot."""
    before = simulate(env, monkeypatch, '0', epl_hours=54.0, mls_stale=True)
    assert before['reads'].get('MLS', 0) == 0
    _reset(env)
    after = simulate(env, monkeypatch, '1', epl_hours=54.0, mls_stale=True)
    assert after['reads'].get('MLS', 0) >= 1
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert st['per']['6']['first_start'] == _at(20.0)


def test_kill_switch_keeps_the_previous_order(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '0')
    assert board.pp_kept_lines_on() is False and board.pp_best_extra_on() is False
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', '0')
    assert board.pp_kept_lines_on() is True and board.pp_best_extra_on() is False
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEEPALIVE', '0')
    assert board.pp_kept_lines_on() is False
