"""r5-final review (2026-11-30): adversarial checks the builders' suites did not cover.

1. A 10-day-old settlement correction, seen by a pass that is interrupted before it writes, then a restart (memory gone, store
   kept), then the same correction seen again twice: the side store appends exactly one corrected row after the original, and
   the member route (workspace_api._closing -> L10 vs closing, workspace_linehist tile) leaves the game out of numerator and
   denominator from the first completed pass on, with the closing rows read from the shared cache (no TTL wait).
2. One-sided lines with no pass yet (SCOUT_LINE_USUAL on, after a restart): a one-sided offer's tile and L10 vs closing never
   average two-sided closings; with the flag off everything is exactly as before.
3. Underdog's adapter keeps only active options: a one-side Underdog record (offer, closing or quote) never establishes a
   verified category anywhere, so it cannot enter a verified headline or its denominator.
Every name and number is a TEST FIXTURE. Display / admin only: no grade, side, stake, letter, forecast or model tag is read or
written here."""
import gc
import sqlite3

import closing_lines as cl
import cs2_line_usual as clu
import line_usual as lu
import workspace_api
import workspace_linehist as wl
from tests.test_cs2_line_usual import (DAY, NOW, board_row, block, crow, data, pick, quote_doc, run, series)  # noqa: F401

OVER_ONLY = {"over_offered": 1, "under_offered": 0}


class _Srv:
    """srv.shared with a real TTL cache (the member route's shared cache), clock driven by the test."""
    def __init__(self):
        self.now, self.cache, self.calls = 0.0, {}, 0

    def shared(self, key, fn, ttl=None):
        hit = self.cache.get(key)
        if hit is not None and self.now - hit[0] < (ttl or 0):
            return hit[1]
        self.calls += 1
        val = fn()
        self.cache[key] = (self.now, val)
        return val


def _side_rows(tmp):
    con = sqlite3.connect(str(tmp / "line_usual.db"))
    try:
        return con.execute("SELECT n, usual, excluded_events FROM line_usual ORDER BY id").fetchall()
    finally:
        con.close()


def _member(srv, x, inp, monkeypatch):
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    monkeypatch.setattr(cl, "rows_for", lambda *a: inp["closing"])
    l10 = workspace_api._closing(srv, x, {"ser": inp["ser"], "mids": inp["mids"]})
    look = wl.sided(x, inp["closing"], wl._ineligible_for(x), stale=cl.is_stale)
    m = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=look)
    return l10, m


def test_ten_day_correction_interrupted_restart_duplicate_reaches_the_member_route_once(data, monkeypatch):
    closing = [crow(0, 30.0), crow(1, 31.0), crow(2, 32.0), crow(9, 40.0)]
    key = "hltv:109"
    played = [pick("m9", NOW - 10 * DAY, 40.0, status="settled", actual=41, result={"source": "hltv"})]
    voided = [pick("m9", NOW - 10 * DAY, 40.0, status="void")]
    x = board_row()
    inp = series([(c["event_id"].replace(":", "-"), 35.0) for c in closing], closing)
    srv = _Srv()

    run(data, [x], closing=closing, picks=played)
    l10, m = _member(srv, x, inp, monkeypatch)
    assert (block(x)["n"], l10["n"], m["n_l10"]) == (4, 4, 4)

    # the pass that sees the 10-day-old correction is interrupted before it writes: nothing appended, the card keeps the last
    # published answer (card and store never part)
    real = clu._write

    def boom(rows):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(clu, "_write", boom)
    st = run(data, [x], closing=closing, picks=voided, now=NOW + 300)
    assert st.get("error") and block(x)["n"] == 4 and len(_side_rows(data)) == 1
    srv.now += 1
    l10, m = _member(srv, x, inp, monkeypatch)
    assert (l10["n"], m["n_l10"]) == (4, 4)
    monkeypatch.setattr(clu, "_write", real)

    # restart: memory gone, the store kept; the first completed pass appends the corrected row once
    gc.collect()                       # the failed pass's traceback frames released before the fixture rewrites its db files
    clu.reset()
    st = run(data, [x], closing=closing, picks=voided, now=NOW + 600)
    assert st["side_written"] == 1
    assert _side_rows(data) == [(4, 33.25, None), (3, 31.0, f"{key}:void")]             # the earlier revision kept
    srv.now += 1                                                                          # inside ws_closing's TTL: cached rows
    calls = srv.calls
    l10, m = _member(srv, x, inp, monkeypatch)
    assert srv.calls == calls                                                             # no new closing read was needed
    assert (block(x)["usual"], block(x)["n"]) == (31.0, 3)
    assert (l10["n"], l10["over"] + l10["under"] + l10["push"], l10["excluded"], l10["excluded_by"]) == (3, 3, 1, {"void": 1})
    assert key not in {g.get("match_id") for g in l10["games"]} and len(l10["games"]) == 3
    assert (m["avg_l10"], m["n_l10"], m["excluded_l10"]) == (31.0, 3, 1)                 # tile == block == L10 vs closing

    # the same correction again (a duplicate) and a restart in between: never a second row, the member answer unchanged
    for k in range(2):
        st = run(data, [x], closing=closing, picks=voided, now=NOW + 900 + k)
        assert st["side_written"] == 0
    clu.reset()
    st = run(data, [x], closing=closing, picks=voided, now=NOW + 1200)
    assert st["side_written"] == 0 and len(_side_rows(data)) == 2
    l10, m = _member(srv, x, inp, monkeypatch)
    assert (l10["n"], l10["excluded_by"], m["n_l10"]) == (3, {"void": 1}, 3)


def test_a_one_sided_offer_never_averages_two_sided_closings_before_the_first_pass(data, monkeypatch):
    x = board_row(book="prizepicks", under_available=False)
    closing = [dict(crow(i, 30.0 + i), book="prizepicks") for i in range(4)]
    inp = series([(c["event_id"].replace(":", "-"), 35.0) for c in closing], closing, book="prizepicks")
    clu.reset()                                                                           # flag on, no pass yet
    assert clu.tile_ineligible(x) is None
    look = wl.sided(x, inp["closing"], wl._ineligible_for(x), stale=cl.is_stale)
    assert look is not None and all(look(c["event_id"]) == lu.OTHER_SIDE_CATEGORY for c in closing)
    m = wl.closing_marks(inp["ser"], inp["mids"], inp["closing"], stale=cl.is_stale, ineligible=look)
    assert (m["avg_l10"], m["n_l10"], m["excluded_l10"]) == (None, 0, 4)
    srv = _Srv()
    l10, _ = _member(srv, x, inp, monkeypatch)
    assert l10 is None                                                                    # no game of its category: no block
    # a two-sided offer on the same rows, no pass yet: every game counts (same category)
    x2 = board_row(book="prizepicks")
    l10, m = _member(srv, x2, inp, monkeypatch)
    assert (l10["n"], m["n_l10"], m["avg_l10"]) == (4, 4, 31.5)
    # the switch off: exactly as before (no lookup, no "eligible" key)
    monkeypatch.delenv(clu.FLAG)
    assert wl.sided(x, inp["closing"], wl._ineligible_for(x)) is None
    l10, m = _member(srv, x, inp, monkeypatch)
    assert l10["n"] == 4 and "eligible" not in l10 and "eligible" not in m


def test_an_underdog_one_side_record_is_never_a_verified_category(data):
    assert wl.offer_category(board_row(under_available=False)) == lu.UNVERIFIED_SIDES
    assert wl.offer_category(board_row(over_available=False)) == lu.UNVERIFIED_SIDES
    assert wl.offer_category(board_row()) == lu.TWO_SIDED
    assert wl.closing_category(dict(crow(0, 30.0), **OVER_ONLY), "underdog") == lu.UNVERIFIED_SIDES
    assert wl.closing_category({"over_offered": None, "under_offered": None}, "prizepicks") == lu.UNVERIFIED_SIDES   # NULL sides
    assert clu.quote_category(quote_doc(False, True), "underdog") == lu.UNVERIFIED_SIDES
    # a one-side Underdog offer with one-side Underdog closings: no usual line (never "one-sided vs one-sided" verified)
    closing = [crow(i, 20.0 + i, **OVER_ONLY) for i in range(5)]
    st = run(data, [board_row(line=21.0, under_available=False)], closing=closing)
    assert block(board_row(line=21.0, under_available=False)) is None
    assert st["coverage"]["lines_by_side_category"][lu.ONE_SIDED_OVER] == 0
