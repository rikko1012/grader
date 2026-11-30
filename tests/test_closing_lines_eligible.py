"""r5 (owner 2026-11-30): "L10 vs closing" leaves void and otherwise ineligible games (cs2_line_usual.settlement_code: void,
rescheduled - the card tile's own lookup, workspace_linehist._ineligible_for) out of the numerator AND the denominator, keeps the
saved closing rows untouched, and says how many eligible games it counts. No lookup (SCOUT_LINE_USUAL off / no pass yet) = the
answer exactly as before. Display only: never a grade, stake, settlement or record input."""
import copy
from pathlib import Path

import closing_lines as cl
import workspace_api
import workspace_linehist as wl

ROOT = Path(__file__).resolve().parent.parent
VALUES = [45, 40, 38, 30, 50, 41, 39, 20, 44, 42, 60]          # newest first; game 10 (60) is outside the last 10


def data():
    ser = [{"date": f"2026-10-{20 - i:02d}", "opponent": f"T{i}", "value": v} for i, v in enumerate(VALUES)]
    mids = [f"hltv-{i}" for i in range(11)]
    rows = [{"event_id": f"hltv:{i}", "line": ln, "over_offered": 1, "under_offered": 1} for i, ln in
            [(0, 40.5), (1, 40.0), (2, 36.5), (3, 33.5), (4, 48.5), (5, 41.5), (10, 10.5)]]
    return ser, mids, rows


def look(codes):
    return lambda k: codes.get(k)


def test_a_void_game_leaves_the_numerator_and_the_denominator():
    ser, mids, rows = data()
    before = cl.l10_vs_closing(ser, mids, rows, notes=False)
    assert (before["n"], before["over"], before["under"], before["push"]) == (6, 3, 2, 1)
    keep = copy.deepcopy(rows)
    out = cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=look({"hltv:0": "void"}))
    # game 0 (45 vs 40.5, an Over) is void: 5 eligible games, 2 Overs - never 3 of 5, never 2 of 6
    assert (out["n"], out["over"], out["under"], out["push"]) == (5, 2, 2, 1)
    assert [g["date"] for g in out["games"]] == [g["date"] for g in before["games"]][1:]
    assert out["eligible"] is True and out["excluded"] == 1 and out["excluded_by"] == {"void": 1}
    assert rows == keep                                             # the saved closing rows are read, never changed


def test_a_rescheduled_game_is_left_out_too_and_the_window_is_not_refilled():
    ser, mids, rows = data()
    out = cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=look({"hltv:3": "rescheduled", "hltv:4": "void", "hltv:10": "void"}))
    assert (out["n"], out["over"], out["under"], out["push"]) == (4, 2, 1, 1)
    assert out["excluded"] == 2 and out["excluded_by"] == {"rescheduled": 1, "void": 1}   # game 10 is outside the last 10
    assert all(g["date"] != "2026-10-10" for g in out["games"])     # game 10 never comes in to fill the window


def test_no_lookup_is_exactly_the_answer_before():
    ser, mids, rows = data()
    a = cl.l10_vs_closing(ser, mids, rows, notes=False)
    b = cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=None)
    assert a == b and "eligible" not in a and "excluded" not in a and "excluded_by" not in a
    c = cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=look({}))           # a lookup with nothing left out
    assert {k: v for k, v in c.items() if k not in ("eligible", "excluded", "excluded_by")} == a
    assert (c["eligible"], c["excluded"], c["excluded_by"]) == (True, 0, {})


def test_every_game_ineligible_is_no_block():
    ser, mids, rows = data()
    codes = {f"hltv:{i}": "void" for i in range(11)}
    assert cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=look(codes)) is None


def test_the_tile_and_l10_vs_closing_leave_out_the_same_games():
    """the card's "Avg closing line" tile (workspace_linehist.eligible_l10) and "L10 vs closing" read the same last 10 games and
    leave out the same ones with the same lookup"""
    ser, mids, rows = data()
    codes = {"hltv:1": "void", "hltv:5": "rescheduled"}
    tile = wl.eligible_l10(ser, mids, rows, stale=cl.is_stale, ineligible=look(codes))
    l10 = cl.l10_vs_closing(ser, mids, rows, notes=False, ineligible=look(codes))
    assert sorted(k for k, _ in tile["excluded"]) == sorted(codes) and l10["excluded"] == len(codes)
    assert tile["n"] == l10["n"] == 4 and tile["dates"] == [g["date"] for g in l10["games"]]


class Srv:
    def shared(self, key, fn, ttl=None):
        return fn()


def test_the_card_passes_the_tiles_lookup(monkeypatch):
    ser, mids, rows = data()
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    monkeypatch.setattr(cl, "rows_for", lambda *a: rows)
    x = {"nick": "vargo", "prop": "kills", "scope": "12", "book": "underdog", "player_id": 7, "over_available": True,
         "under_available": True}
    full = {"ser": ser, "mids": mids}
    monkeypatch.setattr(wl, "_ineligible_for", lambda row: look({"hltv:0": "void"}) if row is x else None)
    out = workspace_api._closing(Srv(), x, full)
    assert out["eligible"] is True and out["n"] == 5 and out["excluded_by"] == {"void": 1}
    # SCOUT_LINE_USUAL off (the real _ineligible_for answers None): unchanged, no "eligible"
    monkeypatch.undo()
    monkeypatch.setenv("SCOUT_CLOSING_LINES", "1")
    monkeypatch.delenv("SCOUT_LINE_USUAL", raising=False)
    monkeypatch.setattr(cl, "rows_for", lambda *a: rows)
    off = workspace_api._closing(Srv(), x, full)
    assert off["n"] == 6 and "eligible" not in off


def test_the_label_says_eligible_only_with_the_lookup():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    i = hub.index("/* L10 vs closing (SCOUT_CLOSING_LINES)")
    body = hub[i:hub.index("const chart=", i)]
    assert "cl.eligible?`L10 vs closing (${cl.n} eligible ${cl.n===1?'game':'games'})`:'L10 vs closing'" in body
    assert "L10 vs closing lines${cl.eligible?` (${cl.n} eligible ${cl.n===1?'game':'games'})`:''}" in body
    assert "void or rescheduled left out" in body
