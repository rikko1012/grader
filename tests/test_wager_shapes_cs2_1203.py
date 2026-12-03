"""wl-1 (2026-12-03, Codex decision G): every allowed_wager_types SHAPE x PrizePicks VARIANT through the CS2 path:
JSON:API body (the saved real tests/fixtures/prizepicks_cs2_2026-10-14.json, one projection's fields set) ->
prizepicks.parse_direct -> prizepicks.rows_from (the board row) -> grader.grade_leg with less_available = the row's
under_available and the board's line type (server.py board loop) -> the board row's side label (server.side_unavailable).

What the CS2 reader does on every shape:
  standard / promo / flash: both sides whatever the field says (owner 2026-10-18 + 2026-12-01)
  goblin / demon, known sides ('over', ['under'], 'under_or_over', 'over,under', ...): the feed's sides
  goblin / demon, field absent: More offered, Less not confirmed (prizepicks.directions)
  goblin / demon, UNRECOGNISED value ('bogus', ['bogus'], [], ['over', 'bogus'], 3, [{...}]): LEFT OUT (wl-1 review
    fix 2026-12-03, Codex G "no fabricated sides"; it used to be read like an absent field and graded More). The same as
    the sports readers (sports/pp_wager.py) and the LoL readers.
  a number or a list of non-strings on a standard line used to raise TypeError in parse_direct (the whole read failed);
    now both sides like any standard line.
  standard + adjusted_odds=true: read like a goblin / demon with the field absent / known (prizepicks.directions,
    f3777b6d, pinned by test_feed_labels), and More for an unrecognised value; the sports readers read it two-sided - an
    OWNER-PENDING divergence, pinned below, NOT changed here.
Projection inputs are LABELLED TEST FIXTURES (test_offered_side_e2e_cs2._d)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grader          # noqa: E402
import server          # noqa: E402
from pick_verdict import verdict   # noqa: E402
from tests import test_offered_side_e2e_cs2 as e2e   # noqa: E402

MISSING = object()
SHAPES = {"over": "over", "under": "under", "under_or_over": "under_or_over", "list_over": ["over"],
          "list_under": ["under"], "list_both": ["over", "under"], "null": None, "missing": MISSING,
          "list_bogus": ["bogus"], "bogus": "bogus", "list_empty": [], "list_over_bogus": ["over", "bogus"],
          "comma_both": "over,under", "number": 3, "list_dict": [{"over": 1}]}
KNOWN = {"over": {"over"}, "under": {"under"}, "under_or_over": {"over", "under"}, "list_over": {"over"},
         "list_under": {"under"}, "list_both": {"over", "under"}, "comma_both": {"over", "under"}}
UNRECOGNISED = ("list_bogus", "bogus", "list_empty", "list_over_bogus", "number", "list_dict")
PID = {"standard": e2e.STD_OVER_KILLS, "promo": e2e.STD_OVER_KILLS, "flash": e2e.STD_OVER_KILLS,
       "goblin": e2e.GOBLIN, "demon": e2e.DEMON}


def expected(shape, variant):
    """(over offered, under offered) on the CS2 board row; None = the line is left out (no row)."""
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    if shape in UNRECOGNISED:
        return None                              # no side can be stated: left out, never graded
    return True, False                           # absent: More offered, Less not confirmed


def _rows_for(shape, variant, adjusted=None):
    body = e2e._body()
    p, = [x for x in body["data"] if x["id"] == PID[variant]]
    a = p["attributes"]
    a.pop("allowed_wager_types", None)
    if SHAPES[shape] is not MISSING:
        a["allowed_wager_types"] = SHAPES[shape]
    a["is_promo"] = variant == "promo"
    if variant == "flash":
        a["flash_sale_line_score"] = a["line_score"] - 1
    if adjusted is not None:
        a["adjusted_odds"] = adjusted
    return e2e._rows(body)


def _row(shape, variant):
    return _rows_for(shape, variant)[f"pp:{PID[variant]}"]


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo", "flash"])
def test_cs2_board_row_grade_and_label(shape, variant):
    if expected(shape, variant) is None:
        rows = _rows_for(shape, variant)
        assert f"pp:{PID[variant]}" not in rows                  # left out: no board row, no grade, no slip leg
        assert rows                                              # the rest of the read is kept
        return
    over, under = expected(shape, variant)
    r = _row(shape, variant)
    assert r["odds_type"] == ("promo" if variant == "promo" else variant if variant in ("goblin", "demon") else "standard")
    assert (r["over_available"], r["under_available"]) == (over, under), r["direction_basis"]
    # the board grade: server.py passes the row's under_available and grades goblin / demon as their own line type
    lt = r["odds_type"] if r["odds_type"] in ("goblin", "demon") else "standard"
    g = grader.grade_leg(e2e._d(r["line"], r["under_available"], line_type=lt))     # the model leans Under
    assert g["less_available"] is under
    if under:
        assert g["units_less"] > 0 and not str(g["grade_less"]).startswith("n/a")
        assert verdict(g)["side"] == "Less"
    else:
        assert g["units_less"] == 0 and str(g["grade_less"]).startswith("n/a")
    # the board row label: a side the feed does not offer is labelled, never presented as offered
    board_row = {"side": verdict(g)["side"], "under_available": r["under_available"], "over_available": r["over_available"],
                 "graded_sides": {"under": r["under_available"], "over": r["over_available"]}}
    side_ok = under if board_row["side"] == "Less" else over if board_row["side"] == "More" else True
    assert (server.side_unavailable(board_row) is None) == bool(side_ok)


def adjusted_standard_expected(shape):
    """OWNER-PENDING (wl-1 review 2026-12-03): a standard / promo line with adjusted_odds=true. CS2 reads it like a
    goblin / demon (prizepicks.directions since f3777b6d, also pinned in test_feed_labels); the sports readers
    (sports/pp_wager.py) read every standard line two-sided whatever adjusted_odds says. Not changed without an owner
    ruling - this pin makes any change visible. 0 such lines in the saved CS2 bodies; 42 in the 2026-11-20 sports bodies."""
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, False                           # absent or unrecognised: More, Less not confirmed (unchanged)


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "promo"])
def test_cs2_adjusted_standard_line_owner_pending_pin(shape, variant):
    rows = _rows_for(shape, variant, adjusted=True)
    exp = adjusted_standard_expected(shape)
    if exp is None:
        assert f"pp:{PID[variant]}" not in rows
        return
    r = rows[f"pp:{PID[variant]}"]
    assert (r["over_available"], r["under_available"]) == exp, r["direction_basis"]


def test_cs2_wager_kind_matches_the_shared_table():
    """The same table every PrizePicks reader is tested against (sports, LoL center, LoL scout)."""
    import json
    import prizepicks
    table = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                                        "pp_wager_kind_1203.json"), encoding="utf-8"))["cases"]
    for raw, kind in table:
        assert prizepicks.wager_kind(raw) == kind, raw
