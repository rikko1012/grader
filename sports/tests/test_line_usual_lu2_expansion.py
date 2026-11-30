"""lu-2 for soccer / tennis (sports/expansion_line_usual.py): the side store names the exact forecast revision and its ORIGINAL
side, the closing comparison (same book / event / player / stat / period / variant, never after the start, "unavailable" with a
reason - never zero movement - when no verified closing exists), per-pass coverage buckets, and the cached admin report.
Owner 2026-11-29 (research/eval_1129/PREREG_LX2_AMEND1.md). Every name / number is a TEST FIXTURE."""
import json
import re
import sqlite3

from sports import expansion_line_usual as X
from sports.expansion_forecasts import offer_key
from sports.tests.test_line_usual_expansion import GAMES, PID, entry, history, offer, rkey, statuses_final  # noqa: F401

START = '2026-11-25T12:00:00Z'


def rev_offer(line, rev, observed, platform='prizepicks', scope='full_game', variant='standard'):
    return dict(offer('now', START, line, observed=observed, platform=platform, scope=scope, variant=variant),
                offer_id='off-1', revision=rev)


def fc(o, fid, side, e):
    return {offer_key(o): {'id': fid, 'offer_revision': o['revision'], 'line': o['line'], 'side': side, 'identity': e['identity'],
                           'model_version': 'xf-test'}}


def run(tmp_path, o, now, forecasts=None, games=GAMES):
    e = entry('atp:now', games, context={'best_of': 3})
    return X.annotate('tennis', [o], {rkey(o): e}, rkey, tmp_path, None, now=now, forecasts=forecasts)


def side_rows(tmp_path):
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM side ORDER BY id")]
    con.close()
    return rows


def compare(tmp_path, now):
    con = X.connect(tmp_path)
    try:
        # lc-4: the comparison's own event status is read (the autouse statuses_final reader: a definite final)
        return X.closing_compare(con, 'tennis', now, directory=tmp_path)
    finally:
        con.close()


def graded_then_closed(tmp_path, side='over', close_line=10.5, close_at='2026-11-25T11:30:00Z'):
    """Graded at 9.5 five hours before the start (forecast f1, original side `side`), then the line moved to close_line and
    was seen 30 minutes before the start (forecast f2 for that revision)."""
    history(tmp_path)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    o1 = rev_offer(9.5, 'r1', '2026-11-25T07:00:00Z')
    run(tmp_path, o1, '2026-11-25T07:00:00Z', fc(o1, 'f1', side, e))
    o2 = rev_offer(close_line, 'r2', close_at)
    run(tmp_path, o2, close_at, fc(o2, 'f2', side, e))
    return o1, o2


# ------------------------------------------------------------------------------------------------ forecast revision on the row

def test_side_row_names_the_exact_forecast_revision_and_its_original_side(tmp_path):
    history(tmp_path)
    o = rev_offer(9.5, 'r1', '2026-11-24T08:00:00Z')
    e = entry('atp:now', GAMES, context={'best_of': 3})
    blocks, st = run(tmp_path, o, '2026-11-24T09:00:00Z', fc(o, 'f1', 'under', e))
    r = side_rows(tmp_path)[-1]
    assert (r['forecast_id'], r['side'], r['model_version'], r['offer_id'], r['offer_revision'], r['variant'], r['observed_at']) == \
        ('f1', 'under', 'xf-test', 'off-1', 'r1', 'standard', '2026-11-24T08:00:00Z')
    assert blocks[rkey(o)]['forecast_id'] == 'f1' and st['coverage']['with_forecast_side'] == 1
    # every reason is context: weight 0, never "used" by the model
    assert blocks[rkey(o)]['reasons'] and all(x['used'] is False for x in blocks[rkey(o)]['reasons'])


def test_a_forecast_of_another_revision_or_line_is_never_attached(tmp_path):
    history(tmp_path)
    o = rev_offer(9.5, 'r2', '2026-11-24T08:00:00Z')
    e = entry('atp:now', GAMES, context={'best_of': 3})
    stale = {offer_key(o): dict(fc(o, 'f1', 'over', e)[offer_key(o)], offer_revision='r1')}
    other_line = {offer_key(o): dict(fc(o, 'f1', 'over', e)[offer_key(o)], line=8.5)}
    for f in (stale, other_line, None):
        blocks, _ = run(tmp_path, o, '2026-11-24T09:00:00Z', f)
        assert blocks[rkey(o)]['forecast_id'] is None
    assert all(r['forecast_id'] is None and r['side'] is None for r in side_rows(tmp_path))


def test_a_new_forecast_revision_appends_a_row_and_never_touches_the_old_one(tmp_path):
    history(tmp_path)
    o = rev_offer(9.5, 'r1', '2026-11-24T08:00:00Z')
    e = entry('atp:now', GAMES, context={'best_of': 3})
    run(tmp_path, o, '2026-11-24T09:00:00Z', fc(o, 'f1', 'over', e))
    first = side_rows(tmp_path)
    _, st = run(tmp_path, o, '2026-11-24T09:05:00Z', fc(o, 'f1', 'over', e))           # unchanged: no row
    assert st['side_written'] == 0
    o2 = dict(o, revision='r2')
    _, st = run(tmp_path, o2, '2026-11-24T09:10:00Z', fc(o2, 'f9', 'under', e))         # new revision: one new row
    rows = side_rows(tmp_path)
    assert st['side_written'] == 1 and rows[:len(first)] == first
    assert (rows[-1]['forecast_id'], rows[-1]['side'], rows[-1]['offer_revision']) == ('f9', 'under', 'r2')


def test_old_tables_get_the_new_columns_by_add_column_and_keep_their_rows(tmp_path):
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    con.execute("CREATE TABLE side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL, "
                "line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL, start TEXT)")
    con.execute("CREATE TABLE closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, player TEXT NOT NULL, stat TEXT NOT NULL, "
                "scope TEXT NOT NULL, event TEXT NOT NULL, start TEXT NOT NULL, line REAL NOT NULL, seen TEXT NOT NULL, ctx TEXT)")
    con.execute("INSERT INTO side (version, sport, key, event, line, usual, n, gap, dir, explained, codes, at, start) VALUES "
                "('lu-1', 'tennis', 'k', 'e', 9.5, 6, 3, 3.5, 'above', 0, '', '2026-11-20T00:00:00Z', '2026-11-21T00:00:00Z')")
    con.commit()
    before = con.execute("SELECT * FROM side").fetchall()
    con.close()
    con = X.connect(tmp_path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(side)")}
    assert set(X.SIDE_ADD) <= cols and set(X.CLOSINGS_ADD) <= {r[1] for r in con.execute("PRAGMA table_info(closings)")}
    after = con.execute("SELECT * FROM side").fetchall()
    con.close()
    assert [r[:len(before[0])] for r in after] == before and all(v is None for v in after[0][len(before[0]):])


# ------------------------------------------------------------------------------------------------ closing comparison

def test_closing_available_over_moved_toward_the_original_side(tmp_path):
    graded_then_closed(tmp_path, side='over')
    out = compare(tmp_path, '2026-11-25T13:00:00Z')
    rows = {r['line_at_grade']: r for r in out['latest_available']}
    r = rows[9.5]
    assert r['status'] == 'available' and r['closing'] == 10.5 and r['movement'] == 1.0 and r['toward_side'] == 1.0
    assert (r['forecast_id'], r['side'], r['offer_revision'], r['graded_at'], r['closing_seen']) == \
        ('f1', 'over', 'r1', '2026-11-25T07:00:00Z', '2026-11-25T11:30:00Z')
    assert r['lead_min'] == 30.0 and r['closing_revision'] == 'r2'
    # the closing line itself, graded at the close: a verified ZERO movement (available, not unavailable)
    z0 = rows[10.5]
    assert z0['movement'] == 0.0 and z0['toward_side'] == 0.0
    assert out['available'] == 2 and out['unavailable'] == 0 and out['toward_side']['n'] == 2
    assert out['label'] == X.LABEL and out['toward_side_by_original_side']['over']['n'] == 2


def test_closing_under_side_counts_a_rise_as_away_from_the_side(tmp_path):
    graded_then_closed(tmp_path, side='under')
    r = {x['line_at_grade']: x for x in compare(tmp_path, '2026-11-25T13:00:00Z')['latest_available']}[9.5]
    assert r['movement'] == 1.0 and r['toward_side'] == -1.0


def test_a_price_seen_after_the_start_is_never_the_closing(tmp_path):
    graded_then_closed(tmp_path)
    con = X.connect(tmp_path)
    con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant) VALUES "
                "('prizepicks', ?, 'aces', 'full_game', 'atp:now', ?, 14.5, '2026-11-25T12:10:00Z', '{}', 'standard')", (PID, START))
    con.commit()
    con.close()
    r = {x['line_at_grade']: x for x in compare(tmp_path, '2026-11-25T13:00:00Z')['latest_available']}[9.5]
    assert r['closing'] == 10.5


def test_missing_or_unverified_closing_is_unavailable_never_zero(tmp_path):
    history(tmp_path)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    o = rev_offer(9.5, 'r1', '2026-11-25T02:00:00Z')
    run(tmp_path, o, '2026-11-25T02:00:00Z', fc(o, 'f1', 'over', e))                  # last seen 10 h before the start
    out = compare(tmp_path, '2026-11-25T13:00:00Z')
    (r,) = out['latest_unavailable']
    assert r['status'] == 'unavailable' and r['reason'] == 'no_closing' and r['detail'] == 'not_seen_near_lock'
    assert 'movement' not in r and 'toward_side' not in r and out['available'] == 0
    assert out['toward_side'] == {'n': 0, 'mean': None, 'median': None}
    assert out['unavailable_by_reason']['no_closing'] == 1 and out['unavailable_detail'] == {'no_closing:not_seen_near_lock': 1}


def test_event_not_started_is_unavailable(tmp_path):
    graded_then_closed(tmp_path)
    out = compare(tmp_path, '2026-11-25T11:45:00Z')
    assert out['available'] == 0 and out['unavailable_by_reason']['event_not_started'] == 2


def _bare_side(tmp_path, variant='standard', side='over'):
    """One logged line written directly (insert only): key / event / start of the fixtures, no closing yet."""
    con = X.connect(tmp_path)
    con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at, variant, "
                "forecast_id, side, offer_revision) VALUES ('lu-1', 'tennis', ?, 'atp:now', ?, 9.5, 6, 3, 3.5, 'above', 0, '', "
                "'2026-11-25T07:00:00Z', ?, 'f1', ?, 'r1')", (f'prizepicks|{PID}|aces|full_game', START, variant, side))
    con.commit()
    return con


def _reason(tmp_path):
    (r,) = compare(tmp_path, '2026-11-25T13:00:00Z')['latest_unavailable']
    return r['reason'], r.get('detail')


def test_no_closing_stored_at_all(tmp_path):
    _bare_side(tmp_path).close()
    assert _reason(tmp_path) == ('no_closing', 'none_stored')


def test_post_lock_only(tmp_path):
    con = _bare_side(tmp_path)
    con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant) VALUES "
                "('prizepicks', ?, 'aces', 'full_game', 'atp:now', ?, 10.5, '2026-11-25T12:05:00Z', '{}', 'standard')", (PID, START))
    con.commit()
    con.close()
    assert _reason(tmp_path) == ('post_lock_only', None)


def test_variant_unknown_for_a_pre_migration_closing(tmp_path):
    con = _bare_side(tmp_path)
    con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx) VALUES "
                "('prizepicks', ?, 'aces', 'full_game', 'atp:now', ?, 10.5, '2026-11-25T11:30:00Z', '{}')", (PID, START))
    con.commit()
    con.close()
    assert _reason(tmp_path) == ('variant_unknown', None)


def test_alternate_only_never_stands_in_for_the_standard_line(tmp_path):
    con = _bare_side(tmp_path)
    con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, start, last_seen) VALUES "
                "('prizepicks', ?, 'aces', 'full_game', 'atp:now', 'demon', 12.5, ?, '2026-11-25T11:50:00Z')", (PID, START))
    con.commit()
    con.close()
    assert _reason(tmp_path) == ('alternate_only', None)


def test_alternate_sightings_come_from_the_pass_and_never_become_closings(tmp_path):
    history(tmp_path)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    o = rev_offer(9.5, 'r1', '2026-11-25T02:00:00Z')
    run(tmp_path, o, '2026-11-25T02:00:00Z', fc(o, 'f1', 'over', e))
    alt = rev_offer(13.5, 'd1', '2026-11-25T11:40:00Z', variant='demon')
    run(tmp_path, alt, '2026-11-25T11:40:00Z')
    con = sqlite3.connect(tmp_path / X.DB_NAME)
    assert con.execute("SELECT COUNT(*) FROM closings WHERE line = 13.5").fetchone()[0] == 0
    assert con.execute("SELECT variant, line FROM sightings WHERE variant = 'demon' AND event = 'atp:now'").fetchall() == [('demon', 13.5)]
    con.close()
    # the standard line was last seen 10 h before the start: still no_closing (the demon line is never used)
    assert _reason(tmp_path) == ('no_closing', 'not_seen_near_lock')


def test_another_book_or_period_never_supplies_the_closing(tmp_path):
    history(tmp_path)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    o = rev_offer(9.5, 'r1', '2026-11-25T02:00:00Z')
    run(tmp_path, o, '2026-11-25T02:00:00Z', fc(o, 'f1', 'over', e))
    for other in (rev_offer(10.5, 'u1', '2026-11-25T11:45:00Z', platform='underdog', variant='balanced'),
                  rev_offer(4.5, 's1', '2026-11-25T11:45:00Z', scope='set_1')):
        run(tmp_path, other, '2026-11-25T11:45:00Z')
    assert _reason(tmp_path) == ('no_closing', 'not_seen_near_lock')


def test_lines_without_an_original_side_are_counted_apart(tmp_path):
    history(tmp_path)
    o = rev_offer(9.5, 'r1', '2026-11-25T11:30:00Z')
    run(tmp_path, o, '2026-11-25T11:30:00Z')                                          # no forecast published for it
    out = compare(tmp_path, '2026-11-25T13:00:00Z')
    assert out['without_original_side'] == 1 and out['compared'] == 0 and out['available'] == 0 and out['unavailable'] == 0


# ------------------------------------------------------------------------------------------------ coverage + report

def test_coverage_puts_every_pre_start_line_in_exactly_one_bucket(tmp_path):
    history(tmp_path)
    good = rev_offer(9.5, 'r1', '2026-11-24T08:00:00Z')
    older = dict(good, observed_at='2026-11-24T07:00:00Z', offer_id='off-0')            # same key: folded into the newer one
    fresh = dict(offer('new', START, 3.5), stat='games_won')                             # no closing history for this stat
    thin = dict(offer('now', START, 6.5), stat='breakpoints_won')
    started = offer('old', '2026-11-20T12:00:00Z', 6.5)
    alt = dict(good, variant='goblin', line=4.5)
    noline = dict(offer('x1', START, None), stat='sets_won')
    noscope = dict(offer('x2', START, 5.5), stat='aces2', scope='')
    unresolved = dict(offer('x3', START, 5.5), stat='tiebreaks')
    e = entry('atp:now', GAMES, context={'best_of': 3})
    players = {rkey(good): e, rkey(fresh): entry('atp:new'), rkey(alt): e, rkey(noline): e, rkey(noscope): e}
    # thin: one earlier closing for breakpoints_won only
    con = X.connect(tmp_path)
    con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant) VALUES "
                "('prizepicks', ?, 'breakpoints_won', 'full_game', 'atp:e9', '2026-11-10T12:00:00Z', 4.5, '2026-11-10T10:00:00Z', '{}', 'standard')",
                (PID,))
    con.commit()
    con.close()
    thin['event_id'] = 'tennis:prizepicks:thin'
    players[rkey(thin)] = e
    players[rkey(unresolved)] = {'identity': {}}
    offers = [good, older, fresh, thin, started, alt, noline, noscope, unresolved]
    _, st = X.annotate('tennis', offers, players, rkey, tmp_path, None, now='2026-11-24T09:00:00Z')
    cov = st['coverage']
    assert cov['seen'] == 8 and cov['started'] == 1
    assert sum(cov[k] for k in X.COVERAGE) == cov['seen']
    assert (cov['with_usual'], cov['folded_duplicate'], cov['no_history_source'], cov['fewer_than_3_events'], cov['alternate_line'],
            cov['stale_or_missing_price'], cov['unsupported_period'], cov['identity_unresolved']) == (1, 1, 1, 1, 1, 1, 1, 1)
    assert cov['above'] == 1 and cov['explained'] == 1


def test_report_is_built_in_the_pass_at_most_every_five_minutes_and_served_from_the_file(tmp_path):
    graded_then_closed(tmp_path)
    path = tmp_path / X.REPORT_FILE
    doc = json.loads(path.read_text(encoding='utf-8'))
    assert doc['at'] == '2026-11-25T11:30:00Z' and doc['coverage']['passes'][-1]['at'] == '2026-11-25T11:30:00Z'
    assert set(doc) >= {'summary', 'closing_comparison', 'coverage'}
    assert doc['summary']['reasons_role'] == 'context' and doc['summary']['model_contribution_recorded'] is False
    con = X.connect(tmp_path)
    assert X.maybe_report(con, tmp_path, 'tennis', '2026-11-25T11:33:00Z') == 'fresh'                # 3 min later: cached
    assert X.maybe_report(con, tmp_path, 'tennis', '2026-11-25T11:36:00Z') == 'written'              # 6 min later: rebuilt
    con.close()
    assert X.read_report(tmp_path, 'tennis')['at'] == '2026-11-25T11:36:00Z'
    assert X.read_report(tmp_path / 'none', 'tennis')['note'] == 'not written yet'


def test_flag_off_writes_no_report(tmp_path, monkeypatch):
    # the research post-pass checks the flag before annotate (expansion_research._line_usual): nothing is created
    from sports import expansion_research as research
    monkeypatch.setenv('SCOUT_LINE_USUAL', '0')
    assert research._line_usual('tennis', [], {}, {}) is None
    assert not (tmp_path / X.REPORT_FILE).exists()


def test_no_profit_or_accuracy_claims_in_the_comparison_wording():
    words = re.compile(r'\b(profit\w*|edge|clv|beat\w*|roi|winning|accura\w*|sharp)\b', re.I)
    assert not words.search(X.LABEL)
    # the definition names profit / accuracy only to say the movement is NOT evidence of either
    assert [m.group(0).lower() for m in words.finditer(X.MOVEMENT_DEF)] == ['profit', 'accuracy']
    assert 'Not evidence of profit or accuracy.' in X.MOVEMENT_DEF


def test_the_unit_is_the_latest_row_a_withdrawn_side_is_never_compared(tmp_path):
    history(tmp_path)
    e = entry('atp:now', GAMES, context={'best_of': 3})
    o = rev_offer(9.5, 'r1', '2026-11-25T07:00:00Z')
    run(tmp_path, o, '2026-11-25T07:00:00Z', fc(o, 'f1', 'over', e))                  # graded with a side ...
    run(tmp_path, dict(o, observed_at='2026-11-25T11:40:00Z'), '2026-11-25T11:40:00Z')  # ... then no forecast on the board
    out = compare(tmp_path, '2026-11-25T13:00:00Z')
    assert out['without_original_side'] == 1 and out['compared'] == 0 and out['truncated'] is False
    con = X.connect(tmp_path)
    assert X.closing_compare(con, 'tennis', '2026-11-25T13:00:00Z', limit=1)['truncated'] is True
    con.close()


def test_classify_cases_match_the_lol_copy():
    """The same cases as lol/tests/test_line_usual_lu2_lol.py (which also pins the two functions' code equal)."""
    row = {"key": "k", "event": "e", "line": 9.5, "start": "2026-11-25T12:00:00Z", "side": "over", "variant": "standard",
           "dir": "above", "explained": False, "at": "2026-11-25T07:00:00Z"}
    near = {"standard": {"line": 10.5, "last_seen": "2026-11-25T11:30:00Z"}}
    pre = [{"variant": "standard", "line": 10.5, "seen": "2026-11-25T11:00:00Z", "revision": "r2", "id": 2}]
    cases = [(row, pre, near, "2026-11-25T13:00:00Z"),
             (dict(row, side="under"), pre, near, "2026-11-25T13:00:00Z"),
             (row, pre, near, "2026-11-25T11:00:00Z"),
             (row, pre, {"standard": {"line": 10.5, "last_seen": "2026-11-25T02:00:00Z"}}, "2026-11-25T13:00:00Z"),
             (row, [dict(pre[0], seen="2026-11-25T12:30:00Z")], {}, "2026-11-25T13:00:00Z"),
             (row, [dict(pre[0], variant=None)], {}, "2026-11-25T13:00:00Z"),
             (row, [], {"demon": {"line": 12.5, "last_seen": "2026-11-25T11:50:00Z"}}, "2026-11-25T13:00:00Z"),
             (row, [], {}, "2026-11-25T13:00:00Z"),
             (dict(row, variant=None), pre, near, "2026-11-25T13:00:00Z")]
    got = [X.classify(*c) for c in cases]
    assert [g.get("reason") or g["toward_side"] for g in got] == [
        1.0, -1.0, "event_not_started", "no_closing", "post_lock_only", "variant_unknown", "alternate_only", "no_closing",
        "variant_unknown"]
