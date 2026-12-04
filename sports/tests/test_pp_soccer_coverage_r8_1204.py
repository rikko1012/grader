"""repairs-1204 R8: PrizePicks soccer league coverage under the live 429 pattern (SCOUT_SOCCER_PP_KEPT_LINES).

Live ops 2026-12-04 06:19-06:45Z: seven sources with member lines (tab 82 ~55, La Liga 64, Ligue 1 45, EPL 35, Serie A 22,
Bundesliga 17, MLS), level 1 (627 halvings; 429s per 24 h nba_nfl 69, soccer 50, tennis 21; soccer's own 429 at level 3 at
06:26:26Z set ceiling 3), soccer-quotes runs 67-104 s apart (nominal 45 s), keep-alive capacity 1-2: kept [82] /
[82, Serie A]. EPL (the priority tab, 3,598 projections listed) was last read 2026-12-03 19:56:08Z, four minutes before its
20:00 kick-off: once its rows started and left the board it ranked last ("~") and was never read again.

The IP's limit is not assumed here: the simulation uses the model FITTED to this IP's own calls at ppsoccer-1119
(cs2_scout_ops/logs/ppsoccer_1119/impl/limiter_sim.py: a token bucket of 2, one token per 45 s, for the whole IP - 45 s gaps x6
all pass, 30 s gaps: the 4th call 429, 3 s gaps: the 3rd; fetch_log.txt: Retry-After 50-60 s, and the comma list of league ids
answers empty, so one request cannot read several tabs). Render's own limit was never measured; the live 06:26Z own 429 at
level 3 (one soccer request per 30 s) agrees with it. Every consumer draws from the SAME bucket: tennis every 180 s, the NBA ingest every
300 s and the NFL ingest every 600 s (the live scheduler's every_s at 06:45Z), so the other consumers' 429s depend on soccer's own rate, and a
soccer / tennis 429 holds both for HOLD_S (the shared Retry-After hold). The replay's calibration (429s per 24 h per consumer)
is printed next to the live counts.

Budget: keeping all five sources with unstarted lines (tab 82, La Liga, Ligue 1, Serie A, Bundesliga) inside their 300 s needs
one soccer request every (300 - run gap - 15) / 5 = 36-44 s - faster than the WHOLE IP's 45 s refill before tennis and the
ingest take theirs. Full coverage at the live run gaps is out of reach for any order; the repair changes WHICH sources the
level's requests keep on the board, and coverage IS full where the budget allows it (the 45 s, unconstrained test below).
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
BUCKET_CAP, REFILL_S = 2.0, 45.0                            # ppsoccer-1119 fit of this IP's limiter (local; Render unknown)
HOLD_S = 60                                                 # Retry-After on this IP's 429s: 50-60 s
TENNIS_S, NBA_S, NFL_S = 180, 300, 600                      # the other consumers' cadence (live scheduler every_s 06:45Z)
LIVE_429_24H = {'soccer': 50, 'nba_nfl': 69, 'tennis': 21}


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


class SharedIP:
    """The whole IP's PrizePicks limit: one token bucket every consumer draws from, in time order. Soccer's requests come from
    the board under test; tennis and the NBA / NFL ingest on their own fixed cadence. A soccer or tennis 429 holds both for
    HOLD_S (shared holds db); the ingest has no shared hold (its holds are in its own process). Other consumers' 429s are
    logged as the pp_events rows the board reads."""

    def __init__(self, start, horizon_s, other=True):
        self.tokens, self.last, self.hold = BUCKET_CAP, start, -1.0
        self.reqs, self.r429, self.events = Counter(), Counter(), []
        self.sched = []
        if other:
            self.sched += [(start + 7 + k * TENNIS_S, 'tennis') for k in range(int(horizon_s // TENNIS_S) + 2)]
            for off, who, every in ((131, 'nba', NBA_S), (433, 'nfl', NFL_S)):
                self.sched += [(start + off + k * every, who) for k in range(int(horizon_s // every) + 2)]
        self.sched.sort()

    def draw(self, t, who):
        self.tokens = min(BUCKET_CAP, self.tokens + max(0.0, t - self.last) / REFILL_S)
        self.last = max(self.last, t)
        if who in ('soccer', 'tennis') and t < self.hold:
            return 'held'
        consumer = 'nba_nfl' if who in ('nba', 'nfl') else who
        self.reqs[consumer] += 1
        if self.tokens >= 1:
            self.tokens -= 1
            return 'ok'
        self.r429[consumer] += 1
        if who in ('soccer', 'tennis'):
            self.hold = max(self.hold, t + HOLD_S)
        return '429'

    def advance(self, t):
        while self.sched and self.sched[0][0] <= t:
            at, who = self.sched.pop(0)
            if self.draw(at, who) == '429':
                self.events.append({'id': len(self.events) + 1, 't': at,
                                    'consumer': 'nba_nfl' if who in ('nba', 'nfl') else who})


def limiter(env, monkeypatch, horizon_s, other=True, unlimited=False):
    inner = env.setdefault('inner_get_json', sources.get_json)     # the harness fake, never a previous limiter
    clock = env['clock']
    ip = SharedIP(clock.t.timestamp(), horizon_s, other=other)
    log = {'requests': 0, 'reads': Counter(), 'ip': ip}

    def get_json(sport, url, params=None, **kw):
        t = clock.t.timestamp()
        ip.advance(t)
        if (params or {}).get('league_id') is not None:
            log['requests'] += 1
            log['reads'][NAMES.get(params['league_id'], params['league_id'])] += 1
        if not unlimited and ip.draw(t, 'soccer') != 'ok':
            env['calls'].append((params or {}).get('league_id', 'leagues'))
            clock.t += timedelta(seconds=1)
            raise net.HttpError(429, url, '', not_before=None)
        return inner(sport, url, params=params, **kw)
    monkeypatch.setattr(sources, 'get_json', get_json)

    def held_until(sport, url):
        now = clock.t.timestamp()
        return time.time() + (ip.hold - now) if now < ip.hold else None
    monkeypatch.setattr(sources, 'held_until', held_until)

    def events_since(cursor):
        now = clock.t.timestamp()
        ip.advance(now)
        # 'at' is real epoch: the board's cool-off compares it with time.time()
        return [{'id': e['id'], 'at': time.time() - (now - e['t']), 'consumer': e['consumer'], 'n': 1, 'until': None}
                for e in ip.events if e['id'] > int(cursor)]
    monkeypatch.setattr(sources, 'pp_events_since', events_since)
    return log


def simulate(env, monkeypatch, flag, runs=240, epl_hours=30.0, gaps=GAPS, extra='0', epl_fresh=False, mls_stale=False,
             other=True, unlimited=False, warmup=0):
    """-> member-line seconds and on-share per source, requests, 429s per consumer (shared bucket), collapse drops by cause,
    and held_not_reread: not_reread drops of a source the kept order held in the run before AND this run."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', flag)
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', extra)
    monkeypatch.setenv('SCOUT_SOCCER_PP_GROW_S', '600')
    live_shape(env, epl_hours, epl_fresh=epl_fresh, mls_stale=mls_stale)
    horizon = sum(gaps[i % len(gaps)] for i in range(runs)) + 600
    log = limiter(env, monkeypatch, horizon, other=other, unlimited=unlimited)
    secs, on, total, samples = Counter(), Counter(), 0, 0
    drops, drop_rows, held_prev, held_nr, max_gap = Counter(), Counter(), set(), [], Counter()
    last_ok, refreshed = {}, Counter()
    for i in range(runs):
        step = gaps[i % len(gaps)]
        env['calls'].clear()
        snap = board.collect('soccer')
        st = status(env)
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        for r in snap['offers']:                     # expiry protection: nothing older than its own 300 s, nothing re-stamped
            age = (built - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds()
            assert 0 <= age <= board.MAX_AGE, r['offer_id']
        held = set(st['keepalive']['kept']) | set(st['keepalive']['priority_held'])
        for lid in st['keepalive'].get('refresh_only') or []:   # a stale tab's refresh read: nothing on the board from it
            refreshed[NAMES.get(lid, lid)] += 1
            assert not [r for r in snap['offers'] if r.get('pp_league') == NAMES.get(lid)], lid
        for e in st['collapse']['this_run']:
            if e['source'] == 'all':
                continue
            drops[(NAMES.get(int(e['source']), e['source']), e['cause'])] += 1
            drop_rows[e['cause']] += e['before'] - e['after']
            if e['cause'] == 'not_reread' and int(e['source']) in held and int(e['source']) in held_prev:
                held_nr.append(e)
        held_prev = held
        for lg in st['leagues']:                     # longest gap between good reads of a source that holds lines
            if lg['last_ok_at'] and lg['last_ok_at'] != last_ok.get(lg['id']):
                if lg['id'] in last_ok and i >= warmup:
                    g = (datetime.fromisoformat(lg['last_ok_at'].replace('Z', '+00:00'))
                         - datetime.fromisoformat(last_ok[lg['id']].replace('Z', '+00:00'))).total_seconds()
                    max_gap[NAMES.get(lg['id'], lg['id'])] = max(max_gap[NAMES.get(lg['id'], lg['id'])], g)
                last_ok[lg['id']] = lg['last_ok_at']
        if i >= warmup:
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
    ip = log['ip']
    ip.advance(env['clock'].t.timestamp())
    day = 86400 / max(1, sum(gaps[i % len(gaps)] for i in range(runs)))
    return {'on': {k: round(v / samples, 3) for k, v in on.items()}, 'total_s': total,
            'requests': log['requests'], 'reads': dict(log['reads']),
            'ip_requests': dict(ip.reqs), 'ip_429': dict(ip.r429), 'ip_429_total': sum(ip.r429.values()),
            'ip_429_per_24h': {k: round(v * day, 1) for k, v in ip.r429.items()},
            'drops': {f'{k[0]}:{k[1]}': v for k, v in sorted(drops.items())}, 'rows_lost': dict(drop_rows),
            'held_not_reread': len(held_nr), 'max_read_gap_s': dict(max_gap), 'refresh_only': dict(refreshed),
            'lines_avg': round(sum(secs.values()) / max(1, 5 * samples), 1)}


def _reset(env):
    for p in env['dir'].iterdir():
        p.unlink()


def test_budget_full_coverage_is_out_of_reach_under_the_fitted_limit():
    """Five sources with unstarted member lines, each re-read inside (300 - run gap - KEEP_SLACK_S): soccer alone would need
    a request every 36-44 s; the fitted bucket refills one per 45 s for the WHOLE IP, and the other consumers' cadence takes
    1/180 + 1/300 + 1/600 of it, leaving soccer about one request per 90 s - two sources at most at the live gaps."""
    for gap in (67, 104):
        need = (board.MAX_AGE - gap - board.KEEP_SLACK_S) / 5
        assert 36 <= need <= 44 < REFILL_S
    left = 1 / REFILL_S - 1 / TENNIS_S - 1 / NBA_S - 1 / NFL_S
    assert 85 <= 1 / left <= 95
    for gap in (67, 104):
        assert int((board.MAX_AGE - gap - board.KEEP_SLACK_S) // (1 / left)) <= 2
    assert board.keep_capacity(1, 45, 104) == 1 and board.keep_capacity(2, 45, 104) == 1
    assert board.keep_capacity(1, 45, 67) == 2


def test_replay_calibration_against_live_429_counts(env, monkeypatch):
    """The previous order at the live run gaps under the shared bucket: every consumer draws 429s, soccer's own among them,
    of the order of the live day (soccer 50, nba_nfl 69, tennis 21): each within a factor of two of live."""
    before = simulate(env, monkeypatch, '0')
    print('R8 calibration (per 24 h, replay vs live)', json.dumps(before['ip_429_per_24h']), json.dumps(LIVE_429_24H))
    for k, live in LIVE_429_24H.items():
        assert live / 2 <= before['ip_429_per_24h'].get(k, 0) <= live * 2, k


def _both(env, monkeypatch, epl_hours, extra='0', **kw):
    before = simulate(env, monkeypatch, '0', epl_hours=epl_hours, **kw)
    _reset(env)
    after = simulate(env, monkeypatch, '1', epl_hours=epl_hours, extra=extra, **kw)
    print('R8 before', json.dumps(before))
    print('R8 after ', json.dumps(after))
    # never past level 1's own pace on average (the 429 checks per scenario: every consumer on the shared bucket)
    assert after['requests'] <= after['total_s'] / board.LEVEL_UNIT_S + 5
    return before, after


def test_live_pattern_epl_matchday_inside_48_h(env, monkeypatch):
    """EPL (stale since 2026-12-03 20:00Z) kicks off inside PRIORITY_H: read at once as the priority tab, then kept on - exactly
    the existing EPL-priority schedule (fix-1130: the priority tab's slot past capacity). Compared with the previous order with
    EPL's matchday already known (control), the requests, every consumer's 429s, tab 82's on-time and the held not_reread drops
    are the same: the extra requests and 429s against `before` are that schedule's (owner: EPL first), not new behaviour."""
    before, after = _both(env, monkeypatch, 30.0)
    assert before['on'].get('EPL', 0) == 0 and before['on'].get('La Liga', 0) == 0      # the live picture
    assert after['on']['EPL'] >= 0.6                                # 67.8%
    assert after['lines_avg'] >= 1.25 * before['lines_avg']        # 51.0 -> 72.8
    _reset(env)
    control = simulate(env, monkeypatch, '0', epl_hours=30.0, epl_fresh=True)   # previous order, EPL not stale
    print('R8 control', json.dumps(control))
    assert abs(after['requests'] - control['requests']) <= 2
    assert after['ip_429'] == control['ip_429']
    assert after['on']['SOCCER'] >= control['on']['SOCCER'] - 0.01
    assert after['held_not_reread'] <= control['held_not_reread']


def test_live_pattern_epl_matchday_beyond_48_h(env, monkeypatch):
    """The live case at 06:45Z (EPL's next matchday ~54 h away): one refresh read learns its new kick-off and puts NOTHING on
    the board (no slot holds it: no flash, no not_reread drop for EPL); the free slot goes to the league kicking off tonight
    with the most member lines when one is free (La Liga, 64 - Serie A's 22 had it at 06:45Z)."""
    before, after = _both(env, monkeypatch, 54.0)
    assert 1 <= after['reads'].get('EPL', 0) <= 2 and after['on'].get('EPL', 0) == 0
    assert after['refresh_only'].get('EPL') == after['reads']['EPL']
    assert not [k for k in after['drops'] if k.startswith('EPL:')]
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert st['per']['14']['first_start'] == _at(54.0) and st['per']['14']['rows'] == []
    # capacity 1 at these gaps (kept [82]): with the opt-in slot off, nothing more fits - the same requests, no fewer lines
    assert after['requests'] <= before['requests'] + 2              # 100 -> 100
    assert after['lines_avg'] >= before['lines_avg']                # 51.0 -> 52.1
    assert after['ip_429_total'] <= before['ip_429_total']          # every consumer on the shared bucket: 44 -> 39
    assert after['on']['SOCCER'] >= before['on']['SOCCER'] - 0.01
    assert after['held_not_reread'] <= before['held_not_reread']


def test_at_capacity_two_the_same_requests_keep_more_lines(env, monkeypatch):
    """Runs 67 s apart (measured capacity 2, the live 06:45Z state): stale EPL + kept slots by member lines send the requests
    of the previous order and keep more member lines on; every consumer draws the same 429s from the shared bucket."""
    before = simulate(env, monkeypatch, '0', gaps=[67])
    _reset(env)
    after = simulate(env, monkeypatch, '1', gaps=[67])
    print('R8 67s before', json.dumps(before))
    print('R8 67s after ', json.dumps(after))
    assert after['requests'] <= before['requests'] + 1             # 157 -> 157
    assert after['ip_429'] == before['ip_429']
    assert after['lines_avg'] >= 1.2 * before['lines_avg']         # 67.6 -> 84.8
    assert after['on']['EPL'] >= 0.85 and after['on']['SOCCER'] >= before['on']['SOCCER'] - 0.01
    assert after['held_not_reread'] <= before['held_not_reread']


def test_extra_slot_cost_on_the_shared_ip(env, monkeypatch):
    """SCOUT_SOCCER_PP_BEST_EXTRA (default OFF since the R8 review): the slot past the measured capacity spends credit the
    other order left unspent - more soccer requests on the shared IP. Measured here against the same bucket for every consumer:
    printed, and the default stays off (opt-in) whenever it costs the other consumers 429s."""
    off = simulate(env, monkeypatch, '1', epl_hours=54.0, extra='0')
    _reset(env)
    on = simulate(env, monkeypatch, '1', epl_hours=54.0, extra='1')
    print('R8 extra off', json.dumps(off))
    print('R8 extra on ', json.dumps(on))
    # the gain: member lines 52.1 -> 91.1 (La Liga on 59%); the cost on the shared IP: soccer requests 100 -> 160, soccer's
    # own 429s 14 -> 20 and the NBA / NFL ingest's 22 -> 33 (5.8 h)
    assert on['lines_avg'] > off['lines_avg']
    assert on['requests'] > off['requests'] and on['ip_429'].get('nba_nfl', 0) > off['ip_429'].get('nba_nfl', 0)
    monkeypatch.delenv('SCOUT_SOCCER_PP_BEST_EXTRA', raising=False)
    assert board.pp_best_extra_on() is False                        # so it is opt-in


def test_a_stale_tab_that_is_not_a_priority_tab_is_refreshed_without_a_flash(env, monkeypatch):
    """MLS as live (last read 2026-12-02 22:48Z, kick-off passed, still listed): the previous order never read it again; now
    spare credit refreshes it and its new kick-off is known, without holding a slot and without putting rows on the board for
    one 300 s window (no not_reread drop for it; a later kept slot it loses to a rate limit is the capacity, not a flash)."""
    before = simulate(env, monkeypatch, '0', epl_hours=54.0, mls_stale=True, runs=120)
    assert before['reads'].get('MLS', 0) == 0
    _reset(env)
    after = simulate(env, monkeypatch, '1', epl_hours=54.0, mls_stale=True, runs=120)
    assert after['reads'].get('MLS', 0) >= 1
    st = json.loads((env['dir'] / board.PP_STATE).read_text(encoding='utf-8'))
    assert st['per']['6']['first_start'] == _at(20.0)
    assert after['refresh_only'].get('MLS', 0) >= 1                 # read as a refresh: no row on the board (simulate)
    assert not [k for k in after['drops'] if k in ('MLS:not_reread', 'EPL:not_reread')]   # no one-window flash


def test_every_league_is_reread_inside_its_window_where_the_budget_allows(env, monkeypatch):
    """The brief's criterion where the request budget allows it: runs every 45 s, no other consumer and no limit. After the
    level grows (GROW_S 600 s per step, 30 min warm-up), every source with member lines - tab 82, La Liga, Ligue 1, Serie A,
    Bundesliga and EPL - is re-read inside its 300 s for the rest of the replay: no gap between good reads past MAX_AGE, on the
    board all the time, no not_reread drop."""
    res = simulate(env, monkeypatch, '1', gaps=[45], runs=200, other=False, unlimited=True, warmup=40)
    print('R8 unconstrained', json.dumps(res))
    for name in ('SOCCER', 'La Liga', 'Ligue 1', 'Serie A', 'Bundesliga', 'EPL'):
        assert res['on'][name] == 1.0, name
        assert 0 < res['max_read_gap_s'][name] <= board.MAX_AGE - board.KEEP_SLACK_S, name
    assert res['held_not_reread'] == 0 and not res['rows_lost'].get('rate_limited')
    assert res['ip_429_total'] == 0


def test_kill_switch_keeps_the_previous_order(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '0')
    assert board.pp_kept_lines_on() is False and board.pp_best_extra_on() is False
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', '0')
    assert board.pp_kept_lines_on() is True and board.pp_best_extra_on() is False
    monkeypatch.setenv('SCOUT_SOCCER_PP_BEST_EXTRA', '1')
    assert board.pp_best_extra_on() is True
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEPT_LINES', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_KEEPALIVE', '0')
    assert board.pp_kept_lines_on() is False
