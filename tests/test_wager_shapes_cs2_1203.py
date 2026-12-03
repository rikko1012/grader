"""wl-1 (2026-12-03, Codex decision G): every allowed_wager_types SHAPE x PrizePicks VARIANT through the CS2 path:
JSON:API body (the saved real tests/fixtures/prizepicks_cs2_2026-10-14.json, one projection's fields set) ->
prizepicks.parse_direct -> prizepicks.rows_from (the board row) -> grader.grade_leg with less_available = the row's
under_available and the board's line type (server.py board loop) -> the board row's side label (server.side_unavailable).

The CS2 reader is NOT changed by wl-1; this file pins what it does on every shape so a change is visible:
  standard / promo / flash: both sides whatever the field says (owner 2026-10-18 + 2026-12-01)
  goblin / demon, known sides ('over', ['under'], 'under_or_over', ...): the feed's sides
  goblin / demon, field absent: More offered, Less not confirmed (prizepicks.directions)
  goblin / demon, UNRECOGNISED value ('bogus', ['bogus'], []): read like an absent field (More offered, Less not
    confirmed) - the sports readers leave such a line out instead (sports/pp_wager.py). Recorded in
    repairs_1203b/wager/SHAPES.md as an open owner question; no unrecognised value appears in any saved body.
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
          "list_bogus": ["bogus"], "bogus": "bogus", "list_empty": []}
KNOWN = {"over": {"over"}, "under": {"under"}, "under_or_over": {"over", "under"}, "list_over": {"over"},
         "list_under": {"under"}, "list_both": {"over", "under"}}
PID = {"standard": e2e.STD_OVER_KILLS, "promo": e2e.STD_OVER_KILLS, "flash": e2e.STD_OVER_KILLS,
       "goblin": e2e.GOBLIN, "demon": e2e.DEMON}


def expected(shape, variant):
    """(over offered, under offered) on the CS2 board row."""
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, False                           # absent or unrecognised: More offered, Less not confirmed


def _row(shape, variant):
    body = e2e._body()
    p, = [x for x in body["data"] if x["id"] == PID[variant]]
    a = p["attributes"]
    a.pop("allowed_wager_types", None)
    if SHAPES[shape] is not MISSING:
        a["allowed_wager_types"] = SHAPES[shape]
    a["is_promo"] = variant == "promo"
    if variant == "flash":
        a["flash_sale_line_score"] = a["line_score"] - 1
    return e2e._rows(body)[f"pp:{PID[variant]}"]


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo", "flash"])
def test_cs2_board_row_grade_and_label(shape, variant):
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
