"""lc-6 (owner 2026-11-30 "one-sided lines"), CS2 + the shared core: a closing's side category comes from its OWN stored record
(closing_lines over_offered / under_offered; a pick-log line's from its forecast's stored quote), a usual line counts only
prior closings of the current offer's category, and the card's "Avg closing line" tile, the lu-1 block and "L10 vs closing"
leave out the same games with one lookup. Closing comparisons: same category = verified, different = excluded (never a line
move), not established = uncertain (counted apart, never in the verified headline or its denominator). Weight 0, display /
admin only. Every name and number is a TEST FIXTURE."""
import json
import sqlite3

import pytest

import closing_lines as cl
import cs2_line_usual as clu
import line_usual as lu
import workspace_api
import workspace_linehist as wl
from tests.test_cs2_line_usual import (DAY, NOW, board_row, block, closing_db, cold, crow, data, iso, pick, picks_db, quote_doc,  # noqa: F401
                                       run, series)
from tests.test_cs2_line_usual_closing import IDENT, LOCK, closing_row, report, unit

OVER_ONLY = {"over_offered": 1, "under_offered": 0}
UNSTATED = {"over_offered": 0, "under_offered": 0}


# ------------------------------------------------------------------------------------------------ core

def test_side_category_is_tri_state_and_never_guesses():
    assert lu.side_category(True, True) == lu.TWO_SIDED
    assert lu.side_category(True, False) == lu.ONE_SIDED_OVER and lu.side_category(False, True) == lu.ONE_SIDED_UNDER
    for o, u in ((True, None), (None, True), (None, None), (False, False), (1, 1)):   # None / ints / neither listed: not established
        assert lu.side_category(o, u) == lu.UNVERIFIED_SIDES
    assert lu.side_exclusion(lu.TWO_SIDED, lu.TWO_SIDED) is None
    assert lu.side_exclusion(lu.TWO_SIDED, lu.ONE_SIDED_OVER) == lu.OTHER_SIDE_CATEGORY
    assert lu.side_exclusion(lu.TWO_SIDED, lu.UNVERIFIED_SIDES) == lu.UNVERIFIED_SIDES
    assert lu.side_exclusion(lu.UNVERIFIED_SIDES, lu.TWO_SIDED) == lu.UNVERIFIED_SIDES
    assert lu.side_exclusion(lu.ONE_SIDED_OVER, None) == lu.UNVERIFIED_SIDES
    assert [lu.sides_check(lu.TWO_SIDED, c) for c in (lu.TWO_SIDED, lu.ONE_SIDED_UNDER, lu.UNVERIFIED_SIDES)] == \
        ["verified", "differs", "uncertain"]


def test_usual_without_a_category_is_exactly_as_before_and_with_one_leaves_other_categories_out():
    prior = [{"event": f"e{i}", "start": f"2026-11-{10 + i:02d}T10:00:00Z", "line": 20.0 + i, "seen": f"2026-11-{10 + i:02d}T09:00:00Z",
              "line_type": "standard", "category": lu.ONE_SIDED_OVER if i == 1 else lu.TWO_SIDED} for i in range(5)]
    before = lu.usual(prior, now="2026-11-30T00:00:00Z")
    assert before == {"usual": 22.0, "n": 5, "lines": [20.0, 21.0, 22.0, 23.0, 24.0], "first": prior[0]["start"],
                      "last": prior[4]["start"]}                                           # no new key without a category
    got = lu.usual(prior, now="2026-11-30T00:00:00Z", category=lu.TWO_SIDED)
    assert (got["n"], got["usual"], got["side_excluded"]) == (4, 22.25, [("e1", lu.OTHER_SIDE_CATEGORY)])
    # the latest-seen closing of an event decides (its own record), never an earlier revision of the same event
    later = dict(prior[2], seen="2026-11-12T09:30:00Z", line=99.0, category=lu.UNVERIFIED_SIDES)
    got = lu.usual(prior + [later], now="2026-11-30T00:00:00Z", category=lu.TWO_SIDED)
    assert got["n"] == 3 and ("e2", lu.UNVERIFIED_SIDES) in got["side_excluded"] and 99.0 not in got["lines"]


# ------------------------------------------------------------------------------------------------ CS2 readers

def test_offer_and_closing_categories_read_their_own_records():
    assert wl.offer_category(board_row()) == lu.TWO_SIDED
    assert wl.offer_category(board_row(book="prizepicks", under_available=False)) == lu.ONE_SIDED_OVER
    assert wl.offer_category(board_row(over_available=False, under_available=False)) == lu.UNVERIFIED_SIDES
    # r5-final: Underdog's adapter keeps only ACTIVE options, so a one-side Underdog record (a one-listed line or a suspended
    # side) never establishes a one-sided category
    assert wl.offer_category(board_row(under_available=False)) == lu.UNVERIFIED_SIDES
    # the closing row's capture rule (closing_lines._offered): a row without the flags reads its payouts
    pp = {k: v for k, v in board_row(book="prizepicks").items() if not k.endswith("_available")}
    assert wl.offer_category(dict(pp, higher=1.8, lower=None)) == lu.ONE_SIDED_OVER
    assert wl.closing_category({"over_offered": 1, "under_offered": 1}) == lu.TWO_SIDED
    assert wl.closing_category(dict(OVER_ONLY), "prizepicks") == lu.ONE_SIDED_OVER
    assert wl.closing_category(dict(OVER_ONLY, book="prizepicks"), "underdog") == lu.ONE_SIDED_OVER     # the row's own book
    assert wl.closing_category(dict(OVER_ONLY), "underdog") == lu.UNVERIFIED_SIDES
    assert wl.closing_category(dict(OVER_ONLY, book="underdog"), "prizepicks") == lu.UNVERIFIED_SIDES
    assert wl.closing_category({"line": 30.5}) == lu.UNVERIFIED_SIDES                    # a read that did not select the flags
    assert wl.closing_category(dict(UNSTATED)) == lu.UNVERIFIED_SIDES


def test_a_forecast_quote_is_read_in_the_shape_server_py_stores_it():
    """forecasts.quote (server.py: res["book"]["quote"]) carries the adapter's over_available / under_available at the top level
    and the pl-2 anchor record (anchors.target over_offered / under_offered) inside; both adapters set the flags as booleans
    (prizepicks.py / underdog.py)."""
    assert clu.quote_category(quote_doc(True, True)) == lu.TWO_SIDED
    assert clu.quote_category(json.dumps(quote_doc(True, False)), "prizepicks") == lu.ONE_SIDED_OVER   # stored JSON text
    assert clu.quote_category(quote_doc(False, True), "prizepicks") == lu.ONE_SIDED_UNDER
    # r5-final: an Underdog quote with one side does not establish a one-sided listing (active options only)
    assert clu.quote_category(quote_doc(True, False), "underdog") == lu.UNVERIFIED_SIDES
    assert clu.quote_category(dict(quote_doc(True, False), anchors={"target": {"book": "underdog"}})) == lu.UNVERIFIED_SIDES
    assert clu.quote_category(dict(quote_doc(True, False), anchors={"target": {"book": "prizepicks"}})) == lu.ONE_SIDED_OVER
    real = dict(quote_doc(True, True), anchors={"target": {"book": "underdog", "over_offered": True, "under_offered": None}})
    assert clu.quote_category(real) == lu.TWO_SIDED                     # the top-level flags are the graded row's own
    old = {"price_over": None, "payout_over": 1.0, "payout_under": 1.0, "feed_odds_type": "standard"}
    assert clu.quote_category(old) == lu.UNVERIFIED_SIDES              # no flags: never inferred from the payouts
    assert clu.quote_category(dict(old, anchors={"target": {"over_offered": True, "under_offered": True}})) == lu.TWO_SIDED
    assert clu.quote_category(dict(old, anchors={"target": {"over_offered": True, "under_offered": None}})) == lu.UNVERIFIED_SIDES
    assert clu.quote_category(dict(quote_doc(None, None), over_available=1, under_available=1)) == lu.UNVERIFIED_SIDES
    for bad in (None, "", "not json", "[]", {"over_offered": True, "under_offered": True}):    # top-level over_offered: not a quote field
        assert clu.quote_category(bad) == lu.UNVERIFIED_SIDES


def test_rows_for_returns_the_stored_sides(data, monkeypatch):
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    closing_db(data, [crow(0, 30.5), crow(1, 31.5, **OVER_ONLY)])
    rows = cl.rows_for("vargo", "kills", "12", "underdog", "standard")
    assert sorted((r["line"], r["over_offered"], r["under_offered"]) for r in rows) == [(30.5, 1, 1), (31.5, 1, 0)]


def _mixed():
    """Six prior games, newest first: game 2 closed Over-only, game 4's record states no sides, the rest two-sided."""
    return [crow(0, 30.0), crow(1, 31.0), crow(2, 50.0, **OVER_ONLY), crow(3, 32.0), crow(4, 60.0, **UNSTATED), crow(5, 33.0)]


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_tile_block_and_l10_leave_out_the_same_games_on_a_mixed_fixture(data, monkeypatch, book):
    # r5-final: on Underdog the Over-only record is unverified (active options only), on PrizePicks another category
    want = {"other_side_category": 1, "unverified_sides": 1} if book == "prizepicks" else {"unverified_sides": 2}
    closing = [dict(c, book=book) for c in _mixed()]
    st = run(data, [board_row(book=book)], closing=closing)
    b = block(board_row(book=book))
    assert (b["usual"], b["n"]) == (31.5, 4)                                               # 30, 31, 32, 33: never 50 or 60
    assert {k: v for k, v in st["coverage"]["ineligible_events_excluded"].items()
            if k in ("other_side_category", "unverified_sides") and v} == want
    assert st["coverage"]["lines_by_side_category"] == {lu.TWO_SIDED: 1, lu.ONE_SIDED_OVER: 0, lu.ONE_SIDED_UNDER: 0,
                                                        lu.UNVERIFIED_SIDES: 0}
    # the card's own path (workspace_linehist.block -> closing_marks, workspace_api._closing -> l10_vs_closing) with the
    # published pass's lookup: the same mean and the same count, and the side store holds the offer's category
    x = board_row(book=book)
    inp = series([(c["event_id"].replace(":", "-"), 35.0) for c in closing], closing, book=book)
    look = wl.sided(x, inp["closing"], clu.tile_ineligible(x), stale=cl.is_stale)
    marks = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=look)
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    monkeypatch.setattr(cl, "rows_for", lambda *a: inp["closing"])

    class Srv:
        def shared(self, key, fn, ttl=None):
            return fn()
    l10 = workspace_api._closing(Srv(), x, {"ser": inp["ser"], "mids": inp["mids"]})
    assert (marks["avg_l10"], marks["n_l10"], marks["excluded_l10"]) == (b["usual"], b["n"], 2)
    assert l10["n"] == b["n"] and l10["excluded_by"] == want
    assert len(marks["marks"]) == 6                                                        # every game's closing tick stays shown
    con = sqlite3.connect(str(data / "line_usual.db"))
    assert con.execute("SELECT side_category FROM line_usual").fetchall() == [(lu.TWO_SIDED,)]
    con.close()


def test_a_one_sided_offer_uses_only_one_sided_closings_of_its_side(data):
    pp = dict(book="prizepicks")
    closing = [crow(i, 20.0 + i, **OVER_ONLY, **pp) for i in range(3)] + [crow(i, 40.0, **pp) for i in range(3, 6)]
    run(data, [board_row(line=21.0, under_available=False, **pp)], closing=closing)
    b = block(board_row(line=21.0, under_available=False, **pp))
    assert (b["usual"], b["n"]) == (21.0, 3)                                               # the Over-only closings only
    run(data, [board_row(line=21.0, **pp)], closing=closing)
    assert (block(board_row(line=21.0, **pp))["usual"], block(board_row(line=21.0, **pp))["n"]) == (40.0, 3)   # two-sided


def test_an_underdog_one_side_offer_gets_no_usual_line_and_its_one_side_closings_never_count(data):
    """r5-final: Underdog's adapter keeps only active options, so a one-side record cannot tell a one-listed line from a two-sided
    line with a side suspended. Neither the current offer nor such a closing establishes a category: no block for the offer,
    and a two-sided offer's usual line never counts those closings (unverified_sides)."""
    closing = [crow(i, 20.0 + i, **OVER_ONLY) for i in range(3)] + [crow(i, 40.0) for i in range(3, 6)]
    st = run(data, [board_row(line=21.0, under_available=False)], closing=closing)
    assert block(board_row(line=21.0, under_available=False)) is None
    assert st["coverage"]["lines_by_side_category"][lu.UNVERIFIED_SIDES] == 1
    st = run(data, [board_row(line=21.0)], closing=closing)
    assert (block(board_row(line=21.0))["usual"], block(board_row(line=21.0))["n"]) == (40.0, 3)
    assert st["coverage"]["ineligible_events_excluded"]["unverified_sides"] == 3
    assert not st["coverage"]["ineligible_events_excluded"].get("other_side_category")


def test_switch_off_rolls_both_rules_back():
    x, rows = board_row(), [dict(crow(0, 30.0), **OVER_ONLY)]
    assert wl.sided(x, rows, None) is None                                                # SCOUT_LINE_USUAL off / no pass yet
    ser, mids = [{"date": "2026-11-01", "value": 31}], ["hltv-100"]
    assert wl.eligible_l10(ser, mids, rows, stale=cl.is_stale, ineligible=None)["n"] == 1   # the tile as before


def test_a_baseline_from_before_lc6_is_revalidated_against_the_closing_rows(data):
    closing = [crow(i, 30.0 + i) for i in range(5)]
    run(data, [board_row()], closing=closing)
    rec = clu._BASE["rows"][clu._bkey(board_row())]
    rec.pop("category")                                                                    # a baseline stored before lc-6
    st = run(data, [board_row()], closing=closing, hist={"vargo": cold(closing)})
    assert st["coverage"]["with_usual_by_source"]["baseline"] == 1                         # every counted game still two-sided
    assert "category" not in clu._BASE["rows"][clu._bkey(board_row())]                  # a cold pass never rewrites it
    # the same games, but the record of game 1 states Over only (an old baseline counted it): invalidated, never served
    changed = [dict(c, **OVER_ONLY) if c["event_id"] == "hltv:101" else c for c in closing]
    st = run(data, [board_row()], closing=changed, hist={"vargo": cold(changed)})
    assert block(board_row()) is None and st["baselines"]["invalidated_since_start"]["sides_changed"] == 1
    con = sqlite3.connect(str(data / "line_usual.db"))
    assert con.execute("SELECT status, reason FROM line_usual_baseline ORDER BY id DESC LIMIT 1").fetchone() == \
        ("invalidated", "sides_changed")
    con.close()


def test_a_baseline_for_another_offer_category_is_invalidated(data):
    closing = [crow(i, 30.0 + i) for i in range(5)]
    run(data, [board_row()], closing=closing)
    st = run(data, [board_row(under_available=False)], closing=closing, hist={"vargo": cold(closing)})
    assert block(board_row(under_available=False)) is None
    assert st["baselines"]["invalidated_since_start"]["sides_changed"] == 1


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_pick_log_lines_count_only_with_a_stored_quote_of_the_same_category(data, book):
    bk = dict(book=book)
    hist = {"vargo": series([], book=book)}
    picks = [pick(f"p{i}", NOW - (i + 1) * DAY, 30.5, status="settled", **bk) for i in range(3)]
    run(data, [board_row(**bk)], picks=picks, hist=hist)
    b = block(board_row(**bk))
    assert (b["basis"], b["usual"], b["n"]) == ("pick_log", 30.5, 3)                       # quotes (True, True): two-sided
    one = [dict(p, quote=(True, False)) for p in picks]
    st = run(data, [board_row(**bk)], picks=one, hist=hist)
    # r5-final: an Underdog one-side quote is unverified (active options only); a PrizePicks one is another category
    why = "other_side_category" if book == "prizepicks" else "unverified_sides"
    assert block(board_row(**bk)) is None and st["coverage"]["ineligible_events_excluded"][why] == 3
    st = run(data, [board_row(under_available=False, **bk)], picks=one, hist=hist)
    if book == "prizepicks":
        assert block(board_row(under_available=False, **bk))["n"] == 3                     # the Over-only offer: same category
    else:
        assert block(board_row(under_available=False, **bk)) is None                       # never a verified one-sided usual
    none = [dict(p, quote=None) for p in picks] + [dict(pick("q", NOW - 5 * DAY, 30.5, status="settled", **bk), quote=(True, None))]
    st = run(data, [board_row(**bk)], picks=none, hist=hist)
    assert block(board_row(**bk)) is None and st["coverage"]["ineligible_events_excluded"]["unverified_sides"] == 4


# ------------------------------------------------------------------------------------------------ closing comparison

def test_comparison_same_category_verified_different_excluded_unstated_uncertain(data):
    pk = lambda n: IDENT.replace("vargo", n)
    ppk = lambda n: IDENT.replace("vargo", n).replace("underdog", "prizepicks")
    units = [unit(),                                                                         # two-sided vs two-sided: verified
             unit(key="81|kills|12|prizepicks|standard", cl_ident=ppk("a"), player_key="a", book="prizepicks"),  # vs Over-only: excluded
             unit(key="82|kills|12|underdog|standard", cl_ident=pk("b"), player_key="b", side_category=None, forecast_id=None),
             unit(key="83|kills|12|underdog|standard", cl_ident=pk("c"), player_key="c"),    # closing states no sides: uncertain
             # r5-final: an Underdog one-side closing (active options only) does not establish a category: uncertain, never
             # "differs" and never verified
             unit(key="84|kills|12|underdog|standard", cl_ident=pk("d"), player_key="d")]
    closings = [closing_row(40.0), closing_row(40.0, ident=ppk("a"), player_key="a", book="prizepicks", **OVER_ONLY),
                closing_row(41.0, ident=pk("b"), player_key="b"), closing_row(42.0, ident=pk("c"), player_key="c", **UNSTATED),
                closing_row(43.0, ident=pk("d"), player_key="d", **OVER_ONLY)]
    doc = report(data, units, closings)
    sp = doc["by_sport"]["cs2"]
    assert sp["available"] == 1 and sp["toward_side"]["n"] == 1 and sp["toward_side"]["mean"] == 1.5   # the verified one only
    assert sp["side_category_differs"] == {f"{lu.TWO_SIDED}|{lu.ONE_SIDED_OVER}": 1}
    assert sp["uncertain"]["units"] == 3 and sp["uncertain"]["by_reason"] == {
        "graded_sides_not_recorded": 1, "closing_sides_not_recorded": 2, "neither_recorded": 0}
    assert sp["uncertain"]["toward_side"]["n"] == 3 and doc["sides_rule"].startswith("lc-6")
    checks = {s["key"].split("|")[0]: s.get("sides_check") for s in doc["sample"]}
    assert checks == {"77": "verified", "81": "differs", "82": "uncertain", "83": "uncertain", "84": "uncertain"}


def test_an_older_row_takes_its_sides_from_the_forecast_quote(data):
    con = picks_db(data, [])
    con.execute("INSERT INTO forecasts (id, pick_id, logged_at, line, quote) VALUES (7, 1, ?, 38.5, ?)",
                (iso(NOW - 700), json.dumps(quote_doc(True, True))))
    con.commit()
    closing_db(data, [closing_row(40.0)])
    clu._write([unit(side_category=None, forecast_id=7)])
    doc = clu.closing_report(now=LOCK + 3600, closing_path=data / "closing_lines.db", picks_con=con, write=True)
    con.close()
    sp = doc["by_sport"]["cs2"]
    assert sp["available"] == 1 and sp["uncertain"]["units"] == 0                          # established from its own stored quote
    rec = sqlite3.connect(str(data / "line_usual.db")).execute(
        "SELECT graded_category, closing_category, sides_check FROM line_usual_compare").fetchall()
    assert rec == [(lu.TWO_SIDED, lu.TWO_SIDED, "verified")]


def test_admin_moved_lines_split_verified_from_rows_written_before_the_rule(data):
    clu._write([unit(), unit(key="90|kills|12|underdog|standard", side_category=None),
                unit(key="91|kills|12|underdog|standard", dir="below", explained=1)])
    doc = clu.admin_doc()
    ml = doc["moved_lines"]
    assert ml["verified"]["cs2"]["moved"] == 2 and ml["verified"]["cs2"]["unexplained"] == 1
    assert ml["excluded"]["cs2"] == {"computed_before_side_rule": 1} and "computed_before_side_rule" in ml["rule"]
    con = sqlite3.connect(str(data / "line_usual.db"))
    assert con.execute("SELECT COUNT(*) FROM line_usual").fetchone()[0] == 3              # nothing rewritten
    con.close()


def test_the_side_rule_appends_one_row_per_line_once(data):
    closing = [crow(i, 30.0 + i) for i in range(5)]
    run(data, [board_row()], closing=closing)
    con = sqlite3.connect(str(data / "line_usual.db"))
    first = con.execute("SELECT COUNT(*) FROM line_usual").fetchone()[0]
    con.close()
    run(data, [board_row()], closing=closing, now=NOW + 300)
    con = sqlite3.connect(str(data / "line_usual.db"))
    assert con.execute("SELECT COUNT(*) FROM line_usual").fetchone()[0] == first == 1
    con.close()
