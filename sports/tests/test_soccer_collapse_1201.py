"""soccer-collapse-1201 (owner 2026-12-01: "Investigate the soccer collapse from 78 lines to 1 ... Identify whether it was legitimate
withdrawals, an incomplete source response, mapping failure or filtering. Add appropriate detection and recovery. Preserve
historical data, but never keep withdrawn offers actionable simply to maintain counts").

Live 04:39Z: 97 current offers (EPL tab 77, tab 82 20). 04:50Z: 20 (tab 82 only). 04:55Z: 97. The EPL tab drew soccer's own
second 429 in 15 min at 04:42:49Z; the 600 s back-off read tab 82 only, so the EPL rows passed their own 300 s and left until
the back-off ended at 04:52:50Z. These tests replay that shape and pin one test per cause class of the detector: rate_limited,
withdrawn, partial_response, read_failed, started, unmapped, state_lost - and that no row is ever shown past its own 300 s."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from sports import expansion_board as board, net
from sports.tests.test_pp_soccer_leagues_1119 import env, run, status, pp_tab  # noqa: F401

SOON = '2026-11-20T15:00:00Z'          # 23 h after the harness clock (2026-11-19 16:00Z)
TAB82_EPL = {82: ('SOCCER', 10, 'soccer', None), 14: ('EPL', 50, 'soccer', None), 6: ('MLS', 0, 'soccer', None),
             531: ('La Liga', 0, 'soccer', None)}


def epl(env, n=12, start=SOON, alt=0):
    rows = [(f'14s{i}', f'p14{i}', 'Shots', 1.5 + i, 'standard') for i in range(n)]
    rows += [(f'14d{i}', f'p14{i % max(1, n)}', 'Shots', 4.5 + i, 'demon') for i in range(alt)]
    env['tabs'][14] = pp_tab(14, 'EPL', rows, teams=('Ipswich', 'Coventry'),
                             full=(('Ipswich', 'Ipswich Town'), ('Coventry', 'Coventry City')), start=start)


def setup(env, monkeypatch, n=12, listed=None):
    monkeypatch.setenv('SCOUT_SOCCER_PP_MAX_LEVEL', '1')
    monkeypatch.setenv('SCOUT_SOCCER_PP_START_LEVEL', '1')
    env['listed'] = dict(listed or TAB82_EPL)
    epl(env, n)


def board_rows(snap, at):
    """What a member sees at `at`: the 300 s rule applied per row (the board route's own filter)."""
    return [r for r in snap['offers']
            if 0 <= (at - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds() <= board.MAX_AGE
            and datetime.fromisoformat(r['start'].replace('Z', '+00:00')) > at]


def watch_runs(env, n, step=45):
    """n runs; -> (EPL seconds off the board, requests, [snapshots]) sampling every 5 s between runs."""
    off, calls, snaps = 0, [], []
    for _ in range(n):
        env['calls'].clear()
        snap = board.collect('soccer')
        snaps.append(snap)
        calls += [c for c in env['calls'] if c != 'leagues']
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        for t in range(0, step, 5):
            at = built + timedelta(seconds=t)
            if not any(r.get('pp_league') == 'EPL' and r['variant'] == 'standard' for r in board_rows(snap, at)):
                off += 5
        env['clock'].t += timedelta(seconds=step)
    return off, calls, snaps


def events(env):
    return status(env)['collapse']['events']


def into_backoff(env):
    """EPL answers 429 until soccer's second own 429 in 15 min starts the 600 s back-off (the 04:42:49Z shape)."""
    env['fail'][14] = 429
    for _ in range(20):
        run(env, 1)
        if status(env)['backoff_until']:
            break
    assert status(env)['backoff_until']
    env['fail'].pop(14)


# ------------------------------------------------------------------------------------------ the 04:42Z replay (rate_limited)
def _replay(env, monkeypatch, recover):
    monkeypatch.setenv('SCOUT_SOCCER_PP_RECOVER', recover)
    setup(env, monkeypatch)
    run(env, 12)                                                    # steady: tab 82 + EPL kept on the board
    st = status(env)
    assert st['keepalive']['kept'] == [82, 14]
    into_backoff(env)
    return watch_runs(env, 16)                                      # 12 min: the whole 600 s back-off and after


def test_the_live_backoff_shape_is_classed_rate_limited_never_withdrawn(env, monkeypatch):
    """Recovery off = the code that was live: the EPL lines leave during the back-off and the detector names the cause."""
    off, calls, _ = _replay(env, monkeypatch, '0')
    assert off >= 300                                                # the reproduction: EPL off for minutes
    ev = [e for e in events(env) if e['source'] in ('14', 'all')]
    assert ev and {e['cause'] for e in ev} == {'rate_limited'}
    assert all('withdrawn' not in e['lost'] for e in ev)
    epl_ev = next(e for e in ev if e['source'] == '14')
    assert epl_ev['before'] == 12 and epl_ev['after'] == 0 and epl_ev['lost'] == {'rate_limited': 12}
    assert status(env)['collapse']['counts']['rate_limited'] >= 1


def test_the_backoff_request_goes_to_the_source_with_the_most_member_lines(env, monkeypatch):
    off_new, calls_new, _ = _replay(env, monkeypatch, '1')
    env['calls'].clear()
    # the same replay with recovery off, in a fresh state directory
    import shutil
    shutil.rmtree(env['dir'], ignore_errors=True)
    env['clock'].t = datetime(2026, 11, 19, 16, 0, tzinfo=timezone.utc)
    env['fail'].clear()
    off_old, calls_old, _ = _replay(env, monkeypatch, '0')
    assert off_new < off_old and off_new <= 240, (off_new, off_old)
    assert len(calls_new) <= len(calls_old) + 1                     # never more requests than the previous back-off


def test_back_off_keeps_tab_82_when_it_holds_as_many_lines(env, monkeypatch):
    """A tie (or tab 82 larger) is the previous back-off exactly: tab 82 only, every 180 s."""
    monkeypatch.setenv('SCOUT_SOCCER_PP_RECOVER', '1')
    setup(env, monkeypatch, n=1)                                    # EPL 1 line, tab 82 1 line
    run(env, 12)
    into_backoff(env)
    reads = [c for c, _ in run(env, 12)]
    assert all(c in ([82], []) for c in reads) and reads.count([82]) == 3


def test_no_row_is_ever_shown_past_its_own_300_s(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_RECOVER', '1')
    setup(env, monkeypatch)
    run(env, 12)
    into_backoff(env)
    _, _, snaps = watch_runs(env, 16)
    for snap in snaps:
        built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
        for r in snap['offers']:
            age = (built - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds()
            assert 0 <= age <= board.MAX_AGE                        # carried rows keep their own observed_at


# ------------------------------------------------------------------------------------------------ withdrawn (confirmed read)
def test_offers_missing_from_a_complete_read_leave_at_once_and_are_classed_withdrawn(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    epl(env, n=2)                                                   # PrizePicks pulled 10 of the 12 lines
    for _ in range(6):
        calls, snap = run(env, 1)[0]
        if 14 in calls:
            break
    assert 14 in calls
    on = {r['offer_id'] for r in snap['offers'] if r.get('pp_league') == 'EPL'}
    assert on == {'14s0', '14s1'}                                   # removed in the run that read the tab, not 300 s later
    ev = next(e for e in events(env) if e['source'] == '14')
    assert ev['cause'] == 'withdrawn' and ev['lost'] == {'withdrawn': 10}


def test_a_tab_listing_no_lines_is_a_confirmed_withdrawal(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    env['listed'][14] = ('EPL', 0, 'soccer', None)
    st = board._read_json(env['dir'] / board.PP_STATE, {})
    st['leagues']['fetched_at'] = '2000-01-01T00:00:00Z'           # the hourly list is due
    (env['dir'] / board.PP_STATE).write_text(json.dumps(st), encoding='utf-8')
    for _ in range(4):
        run(env, 1)
    ev = next(e for e in events(env) if e['source'] == '14')
    assert ev['cause'] == 'withdrawn'


# --------------------------------------------------------------------------------------------- partial_response (cut answer)
def test_a_cut_answer_is_a_failed_read_not_a_withdrawal(env, monkeypatch):
    listed = {**TAB82_EPL, 14: ('EPL', 400, 'soccer', None)}
    setup(env, monkeypatch, listed=listed)
    epl(env, n=12, alt=388)                                         # 400 projections, 12 standard
    run(env, 8)
    on_before = {r['offer_id'] for r in run(env, 1)[0][1]['offers'] if r.get('pp_league') == 'EPL'}
    assert len(on_before) == 12
    epl(env, n=3, alt=97)                                           # 100 of 400: a cut answer
    seen_cut = False
    for _ in range(4):
        calls, snap = run(env, 1)[0]
        if 14 in calls:
            seen_cut = True
            break
    assert seen_cut
    e14 = next(lg for lg in status(env)['leagues'] if lg['id'] == 14)
    assert e14['last_error'] == 'partial_tab'
    rows = [r for r in snap['offers'] if r.get('pp_league') == 'EPL']
    assert {r['offer_id'] for r in rows} == on_before               # the last good rows, their own observed_at
    built = datetime.fromisoformat(snap['built_at'].replace('Z', '+00:00'))
    assert all((built - datetime.fromisoformat(r['observed_at'].replace('Z', '+00:00'))).total_seconds() > 0 for r in rows)
    st = board._read_json(env['dir'] / board.PP_STATE, {})
    assert st['leagues']['refresh'] is True or st['leagues'].get('fetched_at')   # /leagues re-read to confirm
    assert st['per']['14'].get('retry_soon') is True                # a kept tab: retried on the next run with a request
    for _ in range(10):                                             # the cut answer persists: rows leave at their 300 s
        run(env, 1)
    causes = {e['cause'] for e in events(env) if e['source'] == '14'}
    assert causes and 'withdrawn' not in causes and causes <= {'partial_response', 'withdrawn'}


def test_kill_switch_takes_a_cut_answer_as_before(env, monkeypatch):
    monkeypatch.setenv('SCOUT_SOCCER_PP_RECOVER', '0')
    listed = {**TAB82_EPL, 14: ('EPL', 400, 'soccer', None)}
    setup(env, monkeypatch, listed=listed)
    epl(env, n=12, alt=388)
    run(env, 8)
    epl(env, n=3, alt=97)
    for _ in range(4):
        calls, snap = run(env, 1)[0]
        if 14 in calls:
            break
    assert len([r for r in snap['offers'] if r.get('pp_league') == 'EPL']) == 3


# ------------------------------------------------------------------------------------------------- read_failed (5xx / bad)
def test_a_failed_kept_tab_read_is_retried_on_the_next_run_with_credit(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    from sports.tests import test_pp_soccer_leagues_1119 as h
    real = h.sources.get_json
    state = {'fail': True}

    def flaky(sport, url, params=None, **kw):
        if (params or {}).get('league_id') == 14 and state['fail']:
            env['calls'].append(14)
            raise net.HttpError(503, url, '')
        return real(sport, url, params=params, **kw)
    monkeypatch.setattr(h.sources, 'get_json', flaky)
    t_fail = None
    for _ in range(8):
        calls, _ = run(env, 1)[0]
        if 14 in calls:
            t_fail = env['clock'].t
            break
    assert t_fail is not None
    st = board._read_json(env['dir'] / board.PP_STATE, {})
    assert st['per']['14'].get('retry_soon') is True
    state['fail'] = False
    waited = 0
    for _ in range(6):
        calls, _ = run(env, 1)[0]
        waited += 45
        if 14 in calls:
            break
    assert 14 in calls and waited < board.REREAD_MIN_S + 45         # sooner than the 170 s pace


def test_an_empty_listed_tab_until_its_rows_age_out_is_classed_partial_response(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    env['fail'][14] = 'empty'                                        # listed 50 -> an empty listed tab is a failed read too
    env['listed'][14] = ('EPL', 50, 'soccer', None)
    run(env, 10)
    causes = {e['cause'] for e in events(env) if e['source'] == '14'}
    assert causes == {'partial_response'}                           # an empty listed tab: an incomplete source response
    env['fail'].clear()


def test_a_5xx_until_the_rows_age_out_is_read_failed(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    from sports.tests import test_pp_soccer_leagues_1119 as h
    real = h.sources.get_json

    def broken(sport, url, params=None, **kw):
        if (params or {}).get('league_id') == 14:
            env['calls'].append(14)
            raise net.HttpError(500, url, '')
        return real(sport, url, params=params, **kw)
    monkeypatch.setattr(h.sources, 'get_json', broken)
    run(env, 10)
    causes = {e['cause'] for e in events(env) if e['source'] == '14'}
    assert causes == {'read_failed'}


# ------------------------------------------------------------------------------------------------------------------ started
def test_lines_whose_match_started_are_classed_started(env, monkeypatch):
    kick = '2026-11-19T16:12:00Z'
    setup(env, monkeypatch)
    epl(env, n=12, start=kick)
    run(env, 8)                                                      # 6 min: clock 16:06
    run(env, 10)                                                     # past the kick-off
    ev = next(e for e in events(env) if e['source'] == '14')
    assert ev['cause'] == 'started' and set(ev['lost']) == {'started'}


# ---------------------------------------------------------------------------------------------------- unmapped / state_lost
def test_a_renamed_tab_is_classed_unmapped(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    env['listed'][14] = ('Premier League', 50, 'soccer', None)
    st = board._read_json(env['dir'] / board.PP_STATE, {})
    st['leagues']['fetched_at'] = '2000-01-01T00:00:00Z'
    (env['dir'] / board.PP_STATE).write_text(json.dumps(st), encoding='utf-8')
    run(env, 3)
    ev = next(e for e in events(env) if e['source'] == '14')
    assert ev['cause'] == 'unmapped'
    assert status(env)['renamed']


def test_a_lost_state_file_is_classed_state_lost(env, monkeypatch):
    setup(env, monkeypatch)
    run(env, 8)
    (env['dir'] / board.PP_STATE).write_text('{not json', encoding='utf-8')
    run(env, 1)
    st = status(env)
    assert st['state_lost'] == 'unreadable'
    ev = [e for e in st['collapse']['this_run'] if e['source'] == '14']
    assert ev and ev[0]['cause'] == 'state_lost'


# ---------------------------------------------------------------------------------------------------- the detector itself
def test_board_watch_thresholds_and_counters():
    now = '2026-11-19T16:00:00Z'
    later = '2030-01-01T00:00:00Z'
    prev = {'on': {'14': {f'x{i}': later for i in range(10)}, '82': {f'y{i}': later for i in range(9)},
                   '6': {f'z{i}': later for i in range(30)}}}
    run_ = {'constrained': None, 'stopped': None, 'backoff_on': False}
    # 14 loses 4 of 10 (40 %): no event; 82 loses all 9 (below COLLAPSE_MIN): no source event; all 49 -> 36: no board event
    w, ev = board.board_watch(prev, {'14': {f'x{i}': later for i in range(6)}, '6': prev['on']['6']}, {}, now, set(), run_,
                              {}, {})
    assert [e['source'] for e in ev] == []
    assert w['rows_lost'] == {'not_reread': 13}
    w, ev = board.board_watch(w, {'14': {}, '6': prev['on']['6']}, {'14': {'error': 'HttpError', 'limited': True,
                                                     'error_at': '2026-11-19T15:59:00Z', 'ok_at': '2026-11-19T15:50:00Z'}},
                              now, set(), run_, {}, {'14': 'EPL'})
    assert w['rows_lost']['rate_limited'] == 6
    w, ev = board.board_watch({'on': {'14': {f'x{i}': later for i in range(10)}}}, {'14': {}}, {}, now, {'14'}, run_, {},
                              {'14': 'EPL'})
    assert [(e['source'], e['cause'], e['name']) for e in ev] == [('14', 'withdrawn', 'EPL'), ('all', 'withdrawn',
                                                                                                'all PrizePicks soccer')]
    assert w['counts'] == {'withdrawn': 2}
    many = {'events': [{'at': now}] * 40, 'on': {}}
    w, _ = board.board_watch(many, {}, {}, now, set(), run_, {}, {})
    assert len(w['events']) == board.COLLAPSE_EVENTS


def test_ops_alerts_a_recent_drop_with_its_cause(env, monkeypatch):
    from sports import service
    from sports.tests.test_service import _ops
    setup(env, monkeypatch)
    run(env, 3)
    st = service.expansion_pp_soccer()
    stamp = datetime.fromtimestamp(time.time() - 60, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    old = datetime.fromtimestamp(time.time() - 3600, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    st['collapse']['events'] = [{'at': old, 'source': '14', 'cause': 'rate_limited', 'before': 77, 'after': 0, 'lost': {}},
                                {'at': stamp, 'source': 'all', 'name': 'all', 'cause': 'rate_limited', 'before': 97,
                                 'after': 20, 'lost': {'rate_limited': 77}}]
    drops = [a for a in service.alerts(_ops(expansion_pp_soccer=st)) if a['code'] == 'pp_soccer_board_drop']
    assert len(drops) == 1 and drops[0]['detail']['cause'] == 'rate_limited' and drops[0]['level'] == 'warn'
