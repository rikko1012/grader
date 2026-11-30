"""lc-4 (owner 2026-11-29 round 4) for soccer / tennis: items 1 (available side on one-sided standard lines), 3 (closing
comparison exclusions), 5 (tennis name-parsing defects) and 7 (actual coverage: distinct eligible prior events).
Every name / number is a TEST FIXTURE, except the provider labels of item 5, copied exactly from the live board of
2026-11-29 21:21Z (LU1_COVERAGE_AUDIT_1129.md (b))."""
import json
import sqlite3

import pytest

from sports import expansion_history as history, expansion_line_usual as X, expansion_offers as offers
from sports.expansion_forecasts import offer_key
from sports.tests.test_line_usual_expansion import GAMES, PID, entry, history as past, offer, rkey, statuses_final  # noqa: F401
from sports.tests.test_expansion_offers import pp_tennis, ud_tennis
from sports.tests.test_expansion_forecasts import fixture as forecast_fixture

START = '2026-11-25T12:00:00Z'
NOW = '2026-11-17T12:00:00Z'


def side_offer(line, sides, rev='r1', observed='2026-11-25T07:00:00Z', platform='prizepicks'):
    return dict(offer('now', START, line, observed=observed, platform=platform), offer_id='off-1', revision=rev,
                sides={s: {'multiplier': None} for s in sides})


def fc(o, side, e, fid='f1'):
    return {offer_key(o): {'id': fid, 'offer_revision': o['revision'], 'line': o['line'], 'side': side, 'identity': e['identity'],
                           'model_version': 'xf-test'}}


def run(tmp_path, o, now, forecasts=None):
    e = entry('atp:now', GAMES, context={'best_of': 3})
    return X.annotate('tennis', [o], {rkey(o): e}, rkey, tmp_path, None, now=now, forecasts=forecasts)


def rows(tmp_path, sql):
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql)]
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------ item 1: available side

def test_one_sided_standard_line_is_kept_with_the_side_it_offers(tmp_path):
    """lc-6 (owner 2026-11-30; was: the More-only line got its usual line from the TWO-SIDED history): the one-sided line
    is kept (closing, sighting, sides recorded) in its OWN category - two-sided priors never give it a usual line; once
    its key has three More-only prior events, its usual line is theirs."""
    past(tmp_path)
    o = side_offer(9.5, ['over'])                              # a More-only standard line (live soccer: 10 of 10)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    blocks, st = run(tmp_path, o, '2026-11-25T07:00:00Z', fc(o, 'over', e))
    assert st['closings_written'] == 1 and rkey(o) not in blocks        # kept, but no category-mixed usual line
    m = st['coverage']['lc6']['prizepicks']
    assert m['by_category'] == {X.ONE_OVER: 1} and m['prior_excluded'] == {'category_mismatch': 3}
    assert m['legacy_lc4']['moved_by_outcome']['depended_on_category_mixing'] == 1
    (c,) = rows(tmp_path, "SELECT line, sides, variant FROM closings WHERE event = 'atp:now'")
    assert c == {'line': 9.5, 'sides': 'over', 'variant': 'standard'}
    (s,) = rows(tmp_path, "SELECT sides FROM sightings WHERE event = 'atp:now'")
    assert s['sides'] == 'over'
    assert rows(tmp_path, "SELECT side FROM side WHERE event = 'atp:now'") == []


def test_a_one_sided_line_gets_its_usual_line_from_one_sided_priors_of_its_side(tmp_path):
    past(tmp_path, sides=['over'])
    o = side_offer(9.5, ['over'])
    e = entry('atp:now', GAMES, context={'best_of': 3})
    blocks, st = run(tmp_path, o, '2026-11-25T07:00:00Z', fc(o, 'over', e))
    assert blocks[rkey(o)]['usual'] == 5.83 and blocks[rkey(o)]['n'] == 3
    r = rows(tmp_path, "SELECT side, offered_sides FROM side ORDER BY id")[-1]
    assert r == {'side': 'over', 'offered_sides': 'over'}
    assert st['coverage']['lc6']['prizepicks']['verified'] == {'lines': 1, 'moved': 1}
    u = side_offer(9.5, ['under'], rev='r9')                   # an Under-only line of the same key: no Under-only priors
    blocks, _ = run(tmp_path, u, '2026-11-25T07:05:00Z', fc(u, 'under', e))
    assert rkey(u) not in blocks


def test_an_unoffered_forecast_side_is_never_recorded_or_compared(tmp_path):
    past(tmp_path, sides=['over'])
    o = side_offer(9.5, ['over'])
    e = entry('atp:now', GAMES, context={'best_of': 3})
    blocks, _ = run(tmp_path, o, '2026-11-25T07:00:00Z', fc(o, 'under', e))
    r = rows(tmp_path, "SELECT forecast_id, side, offered_sides FROM side ORDER BY id")[-1]
    assert r == {'forecast_id': 'f1', 'side': None, 'offered_sides': 'over'}
    assert blocks[rkey(o)]['forecast_id'] == 'f1'               # the block (member card) is unchanged
    con = X.connect(tmp_path)
    try:
        out = X.closing_compare(con, 'tennis', '2026-11-25T13:00:00Z', directory=tmp_path)
    finally:
        con.close()
    assert out['without_original_side'] == 1 and out['compared'] == 0


@pytest.mark.parametrize('sides', [['over'], ['under'], ['over', 'under']])
def test_the_expansion_grader_grades_only_an_offered_side(sides):
    o, facts = forecast_fixture()
    o['sides'] = {s: {} for s in sides}
    f, _ = __import__('sports.expansion_forecasts', fromlist=['make_forecast']).make_forecast(o, facts, '2026-11-17T12:00:00Z')
    assert f['side'] in sides


def test_a_change_of_the_listed_sides_is_a_new_row_but_a_pre_lc4_null_is_not(tmp_path):
    past(tmp_path)
    run(tmp_path, side_offer(9.5, ['over', 'under']), '2026-11-25T07:00:00Z')
    con = X.connect(tmp_path)
    with con:                                                   # a row written before lc-4: no sides recorded
        con.execute("UPDATE closings SET sides = NULL WHERE event = 'atp:now'")
    con.close()
    side_before = len(rows(tmp_path, "SELECT id FROM side"))
    _, st = run(tmp_path, side_offer(9.5, ['over', 'under'], observed='2026-11-25T08:00:00Z'), '2026-11-25T08:00:00Z')
    assert st['closings_written'] == 0                          # NULL -> value: no rewrite burst
    _, st = run(tmp_path, side_offer(9.5, ['over'], rev='r2', observed='2026-11-25T09:00:00Z'), '2026-11-25T09:00:00Z')
    assert st['closings_written'] == 0                          # the stored row is NULL: compared on line + ctx only
    con = X.connect(tmp_path)
    with con:
        con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant, sides) "
                    "SELECT platform, player, stat, scope, event, start, line, '2026-11-25T09:30:00Z', ctx, variant, 'over,under' "
                    "FROM closings WHERE event = 'atp:now' ORDER BY id DESC LIMIT 1")
    con.close()
    _, st = run(tmp_path, side_offer(9.5, ['over'], rev='r2', observed='2026-11-25T10:00:00Z'), '2026-11-25T10:00:00Z')
    assert st['closings_written'] == 1                          # two-sided -> More-only on the same line: a new closing row
    assert len(rows(tmp_path, "SELECT id FROM side")) >= side_before


# ------------------------------------------------------------------------------------------------ item 3: exclusions

def _cmp_row(**kw):
    r = {'key': f'prizepicks|{PID}|aces|full_game', 'event': 'atp:now', 'line': 9.5, 'dir': 'above', 'explained': 0, 'codes': '',
         'at': '2026-11-25T07:00:00Z', 'start': START, 'variant': 'standard', 'offer_id': 'o', 'offer_revision': 'r1',
         'observed_at': '2026-11-25T07:00:00Z', 'forecast_id': 'f1', 'model_version': 'm', 'side': 'over',
         'offered_sides': 'over,under'}
    r.update(kw)
    return r


def _store_compare(tmp_path, side_kw=(), ev=None, player=None):
    """One graded line (side row) closed at 10.5, seen 10 min before the start; ev / player: eligibility rows to store."""
    con = X.connect(tmp_path)
    r = _cmp_row(**{k: v for k, v in dict(side_kw).items() if k != 'closing_sides'})
    with con:
        con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at, variant, "
                    "offer_id, offer_revision, observed_at, forecast_id, model_version, side, offered_sides) VALUES "
                    "('lu-1','tennis',?,?,?,?,9.0,3,0.5,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r['key'], r['event'], r['start'], r['line'], r['dir'], r['explained'], r['codes'], r['at'], r['variant'],
                     r['offer_id'], r['offer_revision'], r['observed_at'], r['forecast_id'], r['model_version'], r['side'],
                     r['offered_sides']))
        con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant, sides) VALUES "
                    "('prizepicks', ?, 'aces', 'full_game', 'atp:now', ?, 10.5, '2026-11-25T11:40:00Z', '{}', 'standard', ?)",
                    (PID, START, dict(side_kw).get('closing_sides', 'over,under')))
        con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, start, last_seen) VALUES "
                    "('prizepicks', ?, 'aces', 'full_game', 'atp:now', 'standard', 10.5, ?, '2026-11-25T11:50:00Z')", (PID, START))
        if ev:
            con.execute("INSERT INTO eligibility (event, player, status, detail, source, start, checked_at) VALUES "
                        "('atp:now', '', ?, NULL, 'test', ?, '2026-11-25T13:00:00Z')", (ev, START))
        if player:
            con.execute("INSERT INTO eligibility (event, player, status, detail, source, start, checked_at) VALUES "
                        "('atp:now', ?, ?, NULL, 'test', NULL, '2026-11-25T13:00:00Z')", (PID, player))
    results = []
    out = X.closing_compare(con, 'tennis', '2026-11-25T13:00:00Z', results_out=results)
    return con, out, results


@pytest.mark.parametrize('ev,player,why', [('final', 'did_not_play', 'player_did_not_play'), ('walkover', None, 'walkover'),
                                           ('retired', None, 'retired'), ('cancelled', None, 'cancelled'),
                                           (None, None, 'no_status_source')])
def test_closing_comparison_excludes_ineligible_outcomes_and_keeps_the_original(tmp_path, ev, player, why):
    con, out, (r,) = _store_compare(tmp_path, ev=ev, player=player)
    try:
        # the classifier's result is kept on the row (original values), the exclusion is its own field
        assert (r['status'], r['closing'], r['movement'], r['excluded']) == ('available', 10.5, 1.0, why)
        assert out['available'] == 1 and out['counted'] == 0 and out['excluded'] == 1
        assert out['excluded_by_reason'] == {why: 1} and out['toward_side']['n'] == 0
        assert (out['excluded_pending'], out['excluded_ineligible']) == ((1, 0) if why in X.PENDING else (0, 1))
        assert X.compare_write(con, 'tennis', [r], '2026-11-25T13:00:00Z') == 1
        assert con.execute("SELECT status, excluded, closing FROM closing_compare").fetchall() == [('available', why, 10.5)]
        assert con.execute("SELECT COUNT(*) FROM closings").fetchone()[0] == 1        # original records untouched
    finally:
        con.close()


def test_an_eligible_line_is_counted_and_a_later_status_change_is_appended(tmp_path):
    con, out, (r,) = _store_compare(tmp_path, ev='final')
    try:
        assert r['excluded'] is None and out['counted'] == 1 and out['toward_side']['n'] == 1
        assert X.compare_write(con, 'tennis', [r], '2026-11-25T13:00:00Z') == 1
        with con:
            con.execute("INSERT INTO eligibility (event, player, status, detail, source, start, checked_at) VALUES "
                        "('atp:now', ?, 'did_not_play', NULL, 'test', NULL, '2026-11-26T00:00:00Z')", (PID,))
        res = []
        X.closing_compare(con, 'tennis', '2026-11-26T00:00:00Z', results_out=res)
        assert res[0]['excluded'] == 'player_did_not_play'
        assert X.compare_write(con, 'tennis', res, '2026-11-26T00:00:00Z') == 1      # appended, the first row kept
        assert [x[0] for x in con.execute("SELECT excluded FROM closing_compare ORDER BY id")] == [None, 'player_did_not_play']
    finally:
        con.close()


def test_a_side_the_line_does_not_offer_is_excluded_from_the_comparison(tmp_path):
    con, out, (r,) = _store_compare(tmp_path, side_kw={'offered_sides': 'under'}, ev='final')
    con.close()
    assert r['excluded'] == 'side_not_offered' and out['counted'] == 0


def test_the_report_reads_the_comparison_events_own_status(tmp_path):
    con, _, _ = _store_compare(tmp_path)                          # nothing stored for the event
    try:
        X.maybe_report(con, tmp_path, 'tennis', '2026-11-25T13:00:00Z', force=True)
    finally:
        con.close()
    rep = X.read_report(tmp_path, 'tennis')['closing_comparison']
    assert rep['counted'] == 1 and rep['excluded'] == 0            # statuses_final: the report refreshed 'atp:now' itself


# ------------------------------------------------------------------------------------------------ item 7: actual coverage

def _closing(con, platform, event, start, line, seen, offer_id='o', sides='over,under'):
    con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant, offer_id, sides) "
                "VALUES (?, ?, 'aces', 'full_game', ?, ?, ?, ?, '{}', 'standard', ?, ?)",
                (platform, PID, event, start, line, seen, offer_id, sides))


def test_revisions_markets_and_other_books_of_one_event_count_once(tmp_path):
    con = X.connect(tmp_path)
    with con:
        for ev, day in (('atp:p1', '02'), ('atp:p2', '04')):        # two prior events, each with 3 revisions + a 2nd market
            for h, line in ((6, 5.5), (8, 6.5), (10, 7.5)):
                _closing(con, 'prizepicks', ev, f'2026-11-{day}T12:00:00Z', line, f'2026-11-{day}T{h:02d}:00:00Z')
            _closing(con, 'prizepicks', ev, f'2026-11-{day}T12:00:00Z', 7.5, f'2026-11-{day}T11:00:00Z', offer_id='o2')
        for ev, day in (('atp:p1', '02'), ('atp:p2', '04'), ('atp:p3', '06')):   # another book: its own key
            _closing(con, 'underdog', ev, f'2026-11-{day}T12:00:00Z', 6.5, f'2026-11-{day}T10:00:00Z')
    con.close()
    pp_line = dict(offer('now', START, 9.5, observed='2026-11-25T07:00:00Z'), offer_id='a', revision='r',
                   sides={'over': {}, 'under': {}})
    ud_line = dict(offer('now', START, 9.5, platform='underdog', observed='2026-11-25T07:00:00Z', variant='balanced'),
                   offer_id='b', revision='r', sides={'over': {}, 'under': {}})
    e = entry('atp:now', GAMES, context={'best_of': 3})
    blocks, st = X.annotate('tennis', [pp_line, ud_line], {rkey(pp_line): e, rkey(ud_line): e}, rkey, tmp_path, None,
                            now='2026-11-25T07:00:00Z')
    cov = st['coverage']
    # 8 PrizePicks rows over 2 events: 2 distinct events, below the 3-event minimum (unchanged)
    assert cov['fewer_than_3_events'] == 1 and cov['with_usual'] == 1 and rkey(pp_line) not in blocks
    pp, ud = cov['actual']['prizepicks'], cov['actual']['underdog']
    assert pp['prior_events'] == {'0': 0, '1': 0, '2': 1, '3+': 0} and pp['qualifying_lines'] == 0 and pp['keys'] == 1
    assert ud['prior_events'] == {'0': 0, '1': 0, '2': 0, '3+': 1} and ud['qualifying_lines'] == 1
    assert pp['players_with_line'] == 1 and pp['resolved_players'] == 1 and pp['lines'] == 1
    assert blocks[rkey(ud_line)]['n'] == 3


def test_actual_coverage_is_kept_with_the_pass_and_in_the_report(tmp_path):
    past(tmp_path)
    run(tmp_path, side_offer(9.5, ['over', 'under']), '2026-11-25T07:00:00Z')
    con = X.connect(tmp_path)
    try:
        X.maybe_report(con, tmp_path, 'tennis', '2026-11-25T07:00:00Z', force=True)
    finally:
        con.close()
    cov = X.read_report(tmp_path, 'tennis')['coverage']
    assert cov['actual']['prizepicks']['prior_events']['3+'] == 1 and cov['actual']['prizepicks']['qualifying_lines'] == 1
    assert 'DISTINCT' in cov['actual_rule'] and X.lu.MIN_EVENTS == 3 and X.lu.MAX_EVENTS == 10    # thresholds unchanged
    assert len(json.dumps(cov['passes'][-1]['actual'])) < 1000


# ------------------------------------------------------------------------------------------------ item 5: tennis parser

def test_underdog_year_prefixed_label_reads_its_tour_and_level():
    label = '2025 ATP Challenger Bogota (Los Lagartos)'          # exact live label (6 lines, 2026-11-29)
    row = offers.underdog(ud_tennis(sport_group_name=label), NOW)[0]
    assert row['tour'] == 'atp' and row['competition'] == label    # the provider label itself is kept verbatim
    m = {'event_id': 'atp:365scores:atp_challenger:1:2', 'competition': 'atp_challenger', 'start': '2026-11-18T14:00:00Z',
         'participants': [{'id': 'A', 'name': 'Frances Tiafoe'}, {'id': 'B', 'name': 'Kyrian Jacquet'}]}
    assert history.resolve(row, [m])['player_id'] == 'A'
    # the level still has to agree: the tour store is not the Challenger store
    assert history.resolve(row, [dict(m, competition='atp', event_id='atp:espn:atp:t:1')]) is None
    assert offers.tour_label('ATP Challenger Trnava') == 'ATP Challenger Trnava'
    assert offers.tour_label('WTA 125K Angers') == 'WTA 125K Angers' and offers.tour_label('2025') == '2025'


def test_prizepicks_set_line_opponent_loses_only_the_exact_set_suffix():
    for desc, dur, label in (('Jenny Lim 1st Set', '1st Set', '1st Set Total Games Won'),
                             ('Alice Soulie 1st Set', '1st Set', '1st Set Total Games')):     # exact live descriptions
        row = offers.prizepicks(pp_tennis(label, duration=dur, description=desc), 'tennis', NOW)[0]
        assert row['opponent'] == desc[:-len(' 1st Set')] and row['match'] == desc and row['scope'] == 'set1'
    # a full-match line keeps its description as it is; only the line's own period suffix is ever removed
    assert offers.prizepicks(pp_tennis(description='Jenny Lim 1st Set'), 'tennis', NOW)[0]['opponent'] == 'Jenny Lim 1st Set'
    assert offers.prizepicks(pp_tennis('2nd Set Total Games', duration='2nd Set', description='Jenny Lim 1st Set'),
                             'tennis', NOW)[0]['opponent'] == 'Jenny Lim 1st Set'


def test_underdog_birth_year_disambiguator_matches_the_exact_pair_only():
    body = ud_tennis(away_player_name='Kenta (2004) Miyoshi')
    row = offers.underdog(body, NOW)[0]
    assert row['opponent'] == 'Kenta (2004) Miyoshi'               # the book's text is kept on the offer
    m = {'event_id': 'atp:espn:atp:t:1', 'competition': 'atp', 'start': '2026-11-18T14:00:00Z',
         'participants': [{'id': 'A', 'name': 'Frances Tiafoe'}, {'id': 'B', 'name': 'Kenta Miyoshi'}]}
    assert history.resolve(row, [m])['player_id'] == 'A'
    me = dict(row, player='Kenta (2004) Miyoshi', opponent='Frances Tiafoe')
    assert history.resolve(me, [m])['player_id'] == 'B'
    # never a looser match: another opponent, another start, or two such fixtures still abstain
    assert history.resolve(dict(me, opponent='Calvin Hemery'), [m]) is None
    assert history.resolve(me, [dict(m, start='2026-11-18T17:00:00Z')]) is None
    assert history.resolve(me, [m, dict(m, event_id='atp:espn:atp:t:2')]) is None
    assert history.book_name('Kenta (04) Miyoshi') == 'Kenta (04) Miyoshi' and history.book_name('(2) Kenta') == '(2) Kenta'


def test_names_and_labels_without_those_tokens_resolve_exactly_as_before():
    """The parser fixes only ever touch an exact leading year, an exact ' (YYYY)' token or the line's own set suffix: every
    other offer reaches resolve() with the same fields (the 4,541 saved raw rows of 2026-11-18 replay byte-identical)."""
    for name in ('Carlos Alcaraz', 'Jay Friend', 'Soon-Woo Kwon', 'Juan Pablo Ficovich', 'Miguel Tobon'):
        assert history.book_name(name) == name
    for label in ('ATP Challenger Kobe', 'WTA 125K Colina', 'ATP Paris', 'WTA Finals', '', None):
        assert offers.tour_label(label) == str(label or '')
    row = offers.prizepicks(pp_tennis(teams=('Frances Tiafoe', 'Flavio Cobolli'), description='Flavio Cobolli'), 'tennis', NOW)[0]
    assert row['opponent'] == 'Flavio Cobolli'
    assert offers.underdog(ud_tennis(), NOW)[0]['tour'] == 'atp'


def test_conflicting_game_and_description_opponents_still_abstain():
    """The 2 remaining unresolved lines (Jessika Ponchet, PrizePicks, live 2026-11-29): the game names both players, yet the
    adapter left no opponent - by the code, only a description naming a different opponent does that. Never resolved."""
    row = offers.prizepicks(pp_tennis(teams=('Frances Tiafoe', 'Flavio Cobolli'), description='Other Player'), 'tennis', NOW)[0]
    assert row['opponent'] is None
    m = {'event_id': 'atp:espn:atp:t:1', 'competition': 'atp', 'start': '2026-11-18T12:00:00Z',
         'participants': [{'id': 'A', 'name': 'Frances Tiafoe'}, {'id': 'B', 'name': 'Flavio Cobolli'}]}
    assert history.resolve(row, [m]) is None
