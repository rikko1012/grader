"""lc-6 (owner 2026-11-30) for soccer / tennis (sports/expansion_line_usual.py): line categories from the sides each line
lists, a usual line from verified same-category prior events only, closings stored before lc-4 established from their OWN
quote revision in quotes.db (appended to closings_sides, never by changing a closing), withdrawn side rows, and the closing
comparison's category check. Every name / number is a TEST FIXTURE. Weight 0: nothing here reaches a grade."""
import json
import sqlite3

import pytest

from sports import expansion_line_usual as X
from sports.tests.test_line_usual_expansion import GAMES, entry, history as past, rkey, statuses_final  # noqa: F401
from sports.tests.test_line_usual_lc4_expansion import _store_compare, fc, rows, run, side_offer

NOW_PASS = '2026-11-25T07:00:00Z'


def test_category_of_listed_sides():
    c = X.line_category
    assert c('prizepicks', 'over,under') == (X.TWO_SIDED, None) and c('underdog', 'under,over') == (X.TWO_SIDED, None)
    assert c('prizepicks', 'over') == (X.ONE_OVER, None) and c('prizepicks', 'under') == (X.ONE_UNDER, None)
    # Underdog: expansion_offers keeps ACTIVE options only - one stored side is a one-listed line or a suspension
    assert c('underdog', 'over') == (X.UNVERIFIED, 'single_side_listing_unknown')
    assert c('underdog', 'under') == (X.UNVERIFIED, 'single_side_listing_unknown')
    assert c('prizepicks', None) == (X.UNVERIFIED, 'sides_not_recorded') and c('prizepicks', '') == (X.UNVERIFIED, 'no_side_offered')
    assert X.category_of('over', 'prizepicks') == X.ONE_OVER and X.category_of('over', 'underdog') == X.UNVERIFIED


def _pre_lc4(tmp_path, quotes=('r-e1', 'r-e2', 'r-e3')):
    """The fixture's three earlier closings as a pre-lc-4 pass stored them (sides NULL), each naming its offer revision;
    quotes.db holds the revisions in `quotes` (two-sided payloads)."""
    past(tmp_path)
    con = X.connect(tmp_path)
    with con:
        for i in range(1, 4):                                        # (e2 has two rows: its line moved before the close)
            con.execute("UPDATE closings SET sides = NULL, offer_id = ?, revision = ? WHERE event = ?",
                        (f'off-e{i}', f'r-e{i}', f'atp:e{i}'))
    con.close()
    q = sqlite3.connect(tmp_path / 'quotes.db')
    with q:
        q.execute("CREATE TABLE revisions (id INTEGER PRIMARY KEY, platform TEXT, offer_id TEXT, revision TEXT, observed_at TEXT, "
                  "payload TEXT)")
        for i in range(1, 4):
            if f'r-e{i}' in quotes:
                q.execute("INSERT INTO revisions (platform, offer_id, revision, observed_at, payload) VALUES (?,?,?,?,?)",
                          ('prizepicks', f'off-e{i}', f'r-e{i}', '2026-11-01T00:00:00Z',
                           json.dumps({'offer_id': f'off-e{i}', 'revision': f'r-e{i}', 'sides': {'over': {}, 'under': {}}})))
    q.close()


def test_pre_lc4_priors_are_unverified_until_their_own_quote_revision_establishes_them(tmp_path):
    _pre_lc4(tmp_path)
    frozen = rows(tmp_path, "SELECT * FROM closings ORDER BY id")
    o = side_offer(9.5, ['over', 'under'])
    blocks, st = run(tmp_path, o, NOW_PASS)
    assert rkey(o) not in blocks                                     # unverified priors never feed a card block
    m = st['coverage']['lc6']['prizepicks']
    assert m['verified'] == {'lines': 0, 'moved': 0} and m['uncertain'] == {'lines': 1, 'moved': 1}
    assert m['prior_excluded'] == {'unverified_sides': 3}
    assert m['legacy_lc4']['moved_by_outcome']['depended_on_unverified_priors'] == 1
    assert st['coverage']['sides_unverified'] == 0 and st['coverage']['fewer_than_3_events'] == 1
    assert st['sides'] == {'read': 4, 'verified': 4, 'unverified': 0, 'reasons': {}}
    ev = rows(tmp_path, "SELECT closing_id, sides, category, source, evidence_rid, evidence_field FROM closings_sides ORDER BY id")
    assert [e['category'] for e in ev] == [X.TWO_SIDED] * 4 and {e['source'] for e in ev} == {'quotes.db revision'}
    assert {e['evidence_field'] for e in ev} == {'payload.sides'} and sorted({e['evidence_rid'] for e in ev}) == [1, 2, 3]
    blocks, st = run(tmp_path, side_offer(9.5, ['over', 'under'], observed='2026-11-25T07:30:00Z'), '2026-11-25T07:30:00Z')
    assert blocks[rkey(o)]['dir'] == 'above' and st['coverage']['lc6']['prizepicks']['verified'] == {'lines': 1, 'moved': 1}
    assert st['sides']['read'] == 0                                  # established once
    after = rows(tmp_path, "SELECT * FROM closings ORDER BY id")
    assert [r for r in after if r['event'] != 'atp:now'] == [r for r in frozen if r['event'] != 'atp:now']   # unchanged
    con = X.connect(tmp_path)
    with pytest.raises(sqlite3.Error):
        con.execute("DELETE FROM closings_sides")
    con.close()


def test_a_revision_missing_from_the_quote_history_stays_unverified_with_its_reason(tmp_path):
    _pre_lc4(tmp_path, quotes=('r-e1', 'r-e2'))
    _, st = run(tmp_path, side_offer(9.5, ['over', 'under']), NOW_PASS)
    assert st['sides'] == {'read': 4, 'verified': 3, 'unverified': 1, 'reasons': {'not_in_hot_quote_history': 1}}
    blocks, st = run(tmp_path, side_offer(9.5, ['over', 'under'], observed='2026-11-25T07:30:00Z'), '2026-11-25T07:30:00Z')
    assert not blocks and st['coverage']['lc6']['prizepicks']['prior_excluded'] == {'unverified_sides': 1}
    assert st['sides']['read'] == 0                                  # an unverified result is recorded once, not retried


def test_a_line_that_loses_its_usual_line_gets_one_withdrawn_side_row(tmp_path):
    past(tmp_path)
    o = side_offer(9.5, ['over', 'under'])
    blocks, _ = run(tmp_path, o, NOW_PASS)
    assert blocks[rkey(o)]['usual'] is not None
    con = X.connect(tmp_path)
    with con:
        con.execute("UPDATE closings SET sides = 'over' WHERE event != 'atp:now'")    # the priors are Over-only lines
    con.close()
    for t in ('2026-11-25T07:30:00Z', '2026-11-25T08:00:00Z'):
        blocks, st = run(tmp_path, side_offer(9.5, ['over', 'under'], observed=t), t)
        assert not blocks
    side = rows(tmp_path, "SELECT usual, dir, n FROM side ORDER BY id")
    assert side[-1] == {'usual': None, 'dir': None, 'n': None} and side[-2]['usual'] is not None
    assert sum(1 for r in side if r['usual'] is None) == 1          # written once


@pytest.mark.parametrize('closing_sides,why', [('over', 'category_changed'), (None, 'sides_unverified')])
def test_comparison_needs_the_same_verified_category_at_grade_and_close(tmp_path, closing_sides, why):
    con, out, (r,) = _store_compare(tmp_path, side_kw={'closing_sides': closing_sides}, ev='final')
    con.close()
    assert (r['status'], r['excluded'], r['grade_category']) == ('available', why, X.TWO_SIDED)
    assert out['counted'] == 0 and out['excluded_by_reason'] == {why: 1} and out['toward_side']['n'] == 0
    assert out['uncertain_historical']['units'] == (1 if why == 'sides_unverified' else 0) and out['rule'] == 'lc-6'


def test_an_unchanged_verified_comparison_is_counted(tmp_path):
    con, out, (r,) = _store_compare(tmp_path, ev='final')
    try:
        assert r['excluded'] is None and out['counted'] == 1 and out['verified_comparisons'] == {'units': 1}
        assert X.compare_write(con, 'tennis', [r], '2026-11-25T13:00:00Z') == 1
        assert con.execute("SELECT rule, grade_category, close_category FROM closing_compare").fetchall() == \
            [('lc-6', X.TWO_SIDED, X.TWO_SIDED)]
    finally:
        con.close()
    _ = (fc, GAMES, entry)


def test_a_transient_quote_history_failure_appends_nothing_and_is_read_on_a_later_pass(tmp_path):
    """quotes.db missing at a pass (moved, locked, not yet written): nothing is appended, so the next pass that can read it
    establishes the closings - a transient failure is never stored as a closing's side availability."""
    _pre_lc4(tmp_path)
    (tmp_path / 'quotes.db').rename(tmp_path / 'quotes.away')
    _, st = run(tmp_path, side_offer(9.5, ['over', 'under']), NOW_PASS)
    assert st['sides']['read'] == 0 and st['sides']['transient'] == 4
    assert rows(tmp_path, "SELECT * FROM closings_sides") == []
    (tmp_path / 'quotes.away').rename(tmp_path / 'quotes.db')
    _, st = run(tmp_path, side_offer(9.5, ['over', 'under'], observed='2026-11-25T07:30:00Z'), '2026-11-25T07:30:00Z')
    assert st['sides'] == {'read': 4, 'verified': 4, 'unverified': 0, 'reasons': {}}
    assert len(rows(tmp_path, "SELECT * FROM closings_sides")) == 4


def test_an_underdog_single_side_line_is_unverified_now_and_in_history(tmp_path):
    """Underdog tennis: a line stored with one active side cannot be told from a two-listed line with a suspended side, so
    the current line gets no usual line (sides_unverified), its priors of that shape are excluded as unverified_sides, and
    a two-sided Underdog line never reads them."""
    past(tmp_path, sides=['over'])
    con = X.connect(tmp_path)
    with con:
        con.execute("UPDATE closings SET platform = 'underdog' WHERE event != 'atp:now'")
    con.close()
    o = side_offer(9.5, ['over'], platform='underdog')
    blocks, st = run(tmp_path, o, NOW_PASS)
    m = st['coverage']['lc6']['underdog']
    assert rkey(o) not in blocks and m['by_category'] == {X.UNVERIFIED: 1}
    assert m['current_unverified_reasons'] == {'single_side_listing_unknown': 1} and st['coverage']['sides_unverified'] == 1
    o2 = side_offer(9.5, ['over', 'under'], observed='2026-11-25T07:30:00Z', platform='underdog')
    blocks, st = run(tmp_path, o2, '2026-11-25T07:30:00Z')
    m = st['coverage']['lc6']['underdog']
    assert rkey(o2) not in blocks and m['prior_excluded'] == {'unverified_sides': 3} and m['verified'] == {'lines': 0, 'moved': 0}
    assert m['uncertain']['lines'] == 1                                # what it would be: research context, never a card


def test_the_saved_admin_report_carries_the_line_categories_and_the_latest_lc6_coverage(tmp_path):
    _pre_lc4(tmp_path, quotes=('r-e1', 'r-e2'))
    run(tmp_path, side_offer(9.5, ['over', 'under']), NOW_PASS)
    con = X.connect(tmp_path)
    try:
        assert X.maybe_report(con, tmp_path, 'tennis', '2026-11-25T07:05:00Z', force=True) == 'written'
    finally:
        con.close()
    doc = X.read_report(tmp_path, 'tennis')
    lc = doc['line_category']
    assert lc['by_platform'] == {'prizepicks': {X.TWO_SIDED: 4, X.UNVERIFIED: 1}}        # 3 established + tonight's line
    assert lc['unverified_reasons'] == {'prizepicks': {'not_in_hot_quote_history': 1}}
    assert doc['coverage']['lc6']['prizepicks']['prior_excluded'] == {'unverified_sides': 3}
