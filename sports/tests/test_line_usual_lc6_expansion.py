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
    assert X.category_of('over,under') == X.TWO_SIDED and X.category_of('under,over') == X.TWO_SIDED
    assert X.category_of('over') == X.ONE_OVER and X.category_of('under') == X.ONE_UNDER
    assert X.category_of(None) == X.UNVERIFIED and X.category_of('') == X.UNVERIFIED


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
    ev = rows(tmp_path, "SELECT closing_id, sides, category, source FROM closings_sides ORDER BY id")
    assert [e['category'] for e in ev] == [X.TWO_SIDED] * 4 and {e['source'] for e in ev} == {'quotes.db revision'}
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
    assert st['sides'] == {'read': 4, 'verified': 3, 'unverified': 1, 'reasons': {'revision_not_found': 1}}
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
