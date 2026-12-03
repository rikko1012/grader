"""End-to-end regression for the Dec 1 offered-side fix f3777b6d (CS2 prizepicks.directions), owner 2026-12-01 "Not offered -
yes it is offered": a PrizePicks STANDARD line whose partner feed says allowed_wager_types 'over' (string, as the real feed
sends it, and the ['over'] list shape the parser also accepts) offers BOTH sides. Followed through the product path, not the
parser alone: JSON:API body -> prizepicks.parse_direct -> prizepicks.rows_from (the board row) -> the row's under_available
as the board passes it to the grade (server.py board loop: less_available=r.get("under_available")) and as the card reads
it (server.feed_less_available) -> grader.grade_leg -> the grade dict (less_available, grade_less, units_less), the verdict,
the board row's availability label (server.side_unavailable) and the slip filter (slip_builder.why_excluded).
Goblin / demon lines keep the feed's sides (negative controls). Product rows that carry NO availability (None) are read as
offered on a standard line (separate test; D2 cs2 defect 2 'null availability' is an analysis-artifact class, not a product
defect). Projection inputs are LABELLED TEST FIXTURES; the feed body is the saved real one (tests/fixtures)."""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grader          # noqa: E402
import prizepicks      # noqa: E402
import server          # noqa: E402
import slip_builder as sb   # noqa: E402
import underdog        # noqa: E402
from pick_verdict import verdict   # noqa: E402

FIX = "TEST FIXTURE"
BODY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "prizepicks_cs2_2026-10-14.json")
SEEN = "2026-10-14T12:00:00Z"
STD_OVER_KILLS = "15725288"          # FalleN MAPS 1-2 Kills 23.5, standard, the real feed's allowed_wager_types "over"
STD_OVER_HS = "15725254"             # molodoy MAPS 1-2 Headshots 12, standard, "over"
GOBLIN = "15682777"                  # molodoy MAP 1 Kills 15.5 goblin (adjusted odds)
DEMON = "15682778"                   # molodoy MAP 1 Kills 17.5 demon


def _body(**wagers):
    b = json.load(open(BODY, encoding="utf-8"))
    for p in b["data"]:
        if p["id"] in wagers:
            p["attributes"]["allowed_wager_types"] = copy.deepcopy(wagers[p["id"]])
    return b


def _rows(body):
    rows = prizepicks.rows_from(prizepicks.parse_direct(body, SEEN))
    return {r["id"]: r for r in rows}


def _d(line, less_available, line_type="standard"):
    """A model Under on this exact line: projection 4.5 kills below it (LABELLED TEST FIXTURE inputs, test_feed_sides_core
    shape)."""
    lam = float(line) - 4.5
    return {"prop": "kills", "line": float(line), "line_type": line_type, "scope": "12", "maps_played": 40, "kpr": 0.7,
            "hs_pct": 48, "roster_confirmed": True, "label": FIX, "less_available": less_available,
            "perf": {"version": "perf-2", "lambda": lam, "lambda_kills": lam, "sd": 7.8, "hs_per_kill": 0.5,
                     "spread_c_kills": 1.457, "data_quality": "ok"}}


def _saved_board_row(r, **kw):
    """A saved Prop Board grade for the feed row (server.py board-loop row fields kept_board_row reads)."""
    out = {"book": "prizepicks", "nick": r["player"], "player": r["player"], "prop": r["prop"], "scope": r["scope"],
           "line": r["line"], "graded_line": r["line"], "odds_type": r["odds_type"], "side": "Less", "match_slug": "e2e-m1",
           "start": r["start"], "over_available": True}
    out.update(kw)
    return out


def _kept(saved, nick, line):
    """server.kept_board_row for a card of this player / line, with the board snapshot holding only `saved`."""
    res = {"player_block": {"player": {"nick": nick}}, "next_match": {"start": saved["start"], "slug": "e2e-m1"}}
    old = server._bs_rows
    server._bs_rows = lambda: [saved]
    try:
        why = []
        got = server.kept_board_row(res, saved["prop"], saved["scope"], line, book="prizepicks", why=why)
    finally:
        server._bs_rows = old
    return got, why


def _assert_under_offered_and_staked(g, free):
    """The model Under on a two-sided line: offered, lettered, staked exactly as the same grade with no feed restriction."""
    assert g["less_available"] is True
    assert g["grade_less"] == free["grade_less"] and g["grade_less"] in grader.GRADES
    assert not str(g["grade_less"]).startswith("n/a"), g["grade_less"]
    assert free["units_less"] > 0 and g["units_less"] == free["units_less"]
    assert g["units_free_less"] == free["units_free_less"] > 0
    assert g["value"]["less_playable_at_or_above"] is not None
    v = verdict(g)
    assert v["side"] == "Less" and v["units"] > 0


@pytest.mark.parametrize("wager", ["over", ["over"]], ids=["string", "list"])
def test_standard_over_only_feed_line_grades_the_model_under_with_its_stake(wager):
    rows = _rows(_body(**{STD_OVER_KILLS: wager, STD_OVER_HS: wager}))
    r = rows.get(f"pp:{STD_OVER_KILLS}")
    assert r is not None and r["odds_type"] == "standard" and r["prop"] == "kills" and r["line"] == 23.5
    # the board row: both sides offered, the feed's word kept as basis
    assert r["over_available"] is True and r["under_available"] is True, r["direction_basis"]
    assert "standard line" in r["direction_basis"] and "over" in r["direction_basis"]
    assert rows[f"pp:{STD_OVER_HS}"]["under_available"] is True
    # the board grade: server.py passes less_available=r.get("under_available") and line type standard for standard / promo
    free = grader.grade_leg(_d(r["line"], None))                      # same grade, no feed restriction (line-type rule)
    g = grader.grade_leg(_d(r["line"], r["under_available"]))
    _assert_under_offered_and_staked(g, free)


def test_card_for_the_same_line_reads_the_same_sides(monkeypatch):
    """One stake per line: the card's grade (server.feed_less_available, the board's PrizePicks rows) agrees with the board."""
    rows = _rows(_body(**{STD_OVER_KILLS: "over"}))
    r = rows[f"pp:{STD_OVER_KILLS}"]
    monkeypatch.setattr(prizepicks, "board", lambda *a, **k: {"rows": list(rows.values())})
    monkeypatch.setattr(underdog, "board", lambda *a, **k: {"rows": []})
    for book in ("prizepicks", None):
        av = server.feed_less_available(r["player"], "kills", "12", r["line"], "standard", book, r["start"])
        assert av is True
        free = grader.grade_leg(_d(r["line"], None))
        _assert_under_offered_and_staked(grader.grade_leg(_d(r["line"], av)), free)


def test_board_row_label_and_slip_filter_keep_the_under():
    rows = _rows(_body(**{STD_OVER_KILLS: "over"}))
    r = rows[f"pp:{STD_OVER_KILLS}"]
    g = grader.grade_leg(_d(r["line"], r["under_available"]))
    # the board row as server.py stores it (graded_sides from the feed row; side from the verdict)
    board_row = {"side": verdict(g)["side"], "under_available": r["under_available"], "over_available": r["over_available"],
                 "graded_sides": {"under": r["under_available"], "over": r["over_available"]}}
    assert board_row["side"] == "Less" and server.side_unavailable(board_row) is None
    # the card's stake lookup of the saved board grade (server.kept_board_row) keeps it: the Under is offered
    saved = _saved_board_row(r, under_available=r["under_available"], grade=g["grade_less"])
    assert _kept(saved, r["player"], r["line"]) == (saved, [])
    from tests.test_slip_builder import M, NOW, row
    leg = row(900, 90, book="prizepicks", side="Less", p=round(g["p_less"], 3), grade=g["grade_less"],
              units=g["units_less"], under_available=r["under_available"], over_available=r["over_available"],
              direction_basis=r["direction_basis"])
    assert sb.why_excluded(leg, sb.normalize_settings({"book": "prizepicks"}), M, NOW) is None


@pytest.mark.parametrize("ot,pid", [("goblin", GOBLIN), ("demon", DEMON)])
def test_goblin_demon_keep_the_feeds_sides(ot, pid):
    """Negative controls (pass before and after the fix): an adjusted-odds line follows the feed."""
    over_only = _rows(_body(**{pid: "over"}))[f"pp:{pid}"]
    assert over_only["odds_type"] == ot and over_only["under_available"] is False
    g = grader.grade_leg(_d(over_only["line"], over_only["under_available"], line_type=ot))
    assert g["less_available"] is False and g["units_less"] == 0 and str(g["grade_less"]).startswith("n/a")
    from tests.test_slip_builder import M, NOW, row
    leg = row(901, 91, book="prizepicks", odds_type=ot, side="Less", p=0.8, under_available=False,
              over_available=True, direction_basis=over_only["direction_basis"])
    assert "Less not offered" in sb.why_excluded(leg, sb.normalize_settings({"book": "prizepicks", "market": ot}), M, NOW)
    both = _rows(_body(**{pid: ["over", "under"]}))[f"pp:{pid}"]      # the feed lists the Less: offered
    assert both["under_available"] is True
    g2 = grader.grade_leg(_d(both["line"], both["under_available"], line_type=ot))
    assert g2["less_available"] is True and g2["units_less"] > 0
    unsent = _rows(_body())[f"pp:{pid}"]                                # no field: Less not confirmed
    assert unsent["under_available"] is False


def test_product_reads_null_availability_as_offered_on_a_standard_line(monkeypatch):
    """A product row with NO availability flag (None: a row stored before the flags existed) is offered on a standard line
    and not confirmed on goblin / demon - server.side_unavailable drops a side only when the flag is False,
    server.kept_board_row skips a saved grade only on False,
    slip_builder.why_excluded reads None by the line-type rule, the grader's less_available None uses the same rule.
    Asserts the product's existing behaviour (unchanged by the fix; passes before and after)."""
    from tests.test_slip_builder import M, NOW, row
    std = row(902, 92, book="prizepicks", side="Less", p=0.7)
    assert "under_available" not in std
    assert sb.why_excluded(std, sb.normalize_settings({"book": "prizepicks"}), M, NOW) is None
    assert sb.why_excluded(dict(std, under_available=None), sb.normalize_settings({"book": "prizepicks"}), M, NOW) is None
    gob = row(903, 93, book="prizepicks", odds_type="goblin", side="Less", p=0.8, under_available=None)
    assert "Less not offered" in sb.why_excluded(gob, sb.normalize_settings({"book": "prizepicks", "market": "goblin"}), M, NOW)
    assert server.side_unavailable({"side": "Less", "under_available": None}) is None
    assert server.side_unavailable({"side": "Less"}) is None
    assert server.side_unavailable({"side": "Less", "under_available": False}) == server.SIDE_NOT_OFFERED
    # the card's stake lookup (server.kept_board_row, server.py ~2315) drops a saved grade only when the flag is False
    base = {"player": "ZywOo", "prop": "kills", "scope": "12", "line": 30.5, "odds_type": "standard",
            "start": "2026-10-14T18:00:00+00:00"}
    for flag in (None, "absent"):
        saved = _saved_board_row(base, grade="A-") if flag == "absent" else _saved_board_row(base, grade="A-", under_available=None)
        assert _kept(saved, "ZywOo", 30.5) == (saved, [])
    gone = _saved_board_row(base, grade="A-", under_available=False)
    assert _kept(gone, "ZywOo", 30.5) == (None, [server.SIDE_GONE])
    # the card's lookup: rows without the flag -> None -> the grader's line-type rule (standard: Less offered)
    r = {"player": "ZywOo", "prop": "kills", "scope": "12", "line": 30.5, "odds_type": "standard",
         "start": "2026-10-14T18:00:00+00:00", "book": "prizepicks"}
    monkeypatch.setattr(prizepicks, "board", lambda *a, **k: {"rows": [r]})
    monkeypatch.setattr(underdog, "board", lambda *a, **k: {"rows": []})
    av = server.feed_less_available("ZywOo", "kills", "12", 30.5, "standard", "prizepicks", r["start"])
    assert av is None
    g = grader.grade_leg(_d(30.5, av))
    assert g["less_available"] is True and g["units_less"] > 0
    assert grader.grade_leg(_d(30.5, None, line_type="goblin"))["less_available"] is False
