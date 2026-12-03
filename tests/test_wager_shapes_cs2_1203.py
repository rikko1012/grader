"""wl-1 (2026-12-03, Codex decision G, then Codex decision 5): every allowed_wager_types SHAPE x PrizePicks VARIANT through
the CS2 path: JSON:API body (the saved real tests/fixtures/prizepicks_cs2_2026-10-14.json, one projection's fields set) ->
prizepicks.parse_direct -> prizepicks.rows_from (the board row) -> grader.grade_leg with less_available = the row's
under_available and the board's line type (server.py board loop) -> the board row's side label (server.side_unavailable).

What the CS2 reader does on every shape (Codex decision 5):
  field absent / null, or a KNOWN value (every token over / under):
    standard / promo / flash: both sides - the verified PrizePicks standard-line convention (owner 2026-10-18 +
      2026-12-01 "Not offered - yes it is offered"; f3777b6d; pinned in tests/test_feed_labels.py
      test_prizepicks_standard_line_offers_both_sides_whatever_the_feed_marks: None, 'over', ['over'], 'under_or_over')
    goblin / demon: the feed's sides; field absent -> More offered, Less not confirmed (prizepicks.directions)
  UNKNOWN ('bogus', '', [], ['bogus'], 3, [{...}]) or CONFLICTING (['over', 'bogus'], 'over_or_bogus', ['under', None])
    value: QUARANTINED on every variant (standard, promo, flash, goblin, demon, adjusted, unknown odds_type) - no row, no
    side, counted in prizepicks.WAGER_QUARANTINE and logged once per value. Before decision 5 a standard line read it
    two-sided (an invented side).
  a number or a list of non-strings used to raise TypeError in parse_direct (the whole read failed); now quarantined.
  standard + adjusted_odds=true with an absent / known value: read like a goblin / demon (prizepicks.directions,
    f3777b6d, pinned by test_feed_labels); the sports readers read it two-sided - an OWNER-PENDING divergence, pinned
    below, NOT changed here.
Projection inputs are LABELLED TEST FIXTURES (test_offered_side_e2e_cs2._d); every non-string / list / null / unknown /
conflicting value is SYNTHETIC (no saved real body sends one)."""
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
          "comma_both": "over,under", "number": 3, "list_dict": [{"over": 1}], "empty_string": "",
          "over_or_bogus": "over_or_bogus", "list_under_null": ["under", None]}
KNOWN = {"over": {"over"}, "under": {"under"}, "under_or_over": {"over", "under"}, "list_over": {"over"},
         "list_under": {"under"}, "list_both": {"over", "under"}, "comma_both": {"over", "under"}}
UNKNOWN = ("list_bogus", "bogus", "list_empty", "number", "list_dict", "empty_string")
CONFLICTING = ("list_over_bogus", "over_or_bogus", "list_under_null")
QUARANTINED = UNKNOWN + CONFLICTING
PID = {"standard": e2e.STD_OVER_KILLS, "promo": e2e.STD_OVER_KILLS, "flash": e2e.STD_OVER_KILLS,
       "goblin": e2e.GOBLIN, "demon": e2e.DEMON}


def expected(shape, variant):
    """(over offered, under offered) on the CS2 board row; None = the line is quarantined (no row)."""
    if shape in QUARANTINED:
        return None                              # Codex decision 5: no side on ANY variant, never graded
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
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
        assert f"pp:{PID[variant]}" not in rows                  # quarantined: no board row, no grade, no slip leg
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
    ruling - this pin makes any change visible. 0 such lines in the saved CS2 bodies; 42 in the 2026-11-20 sports bodies.
    An unknown / conflicting value is quarantined here too (Codex decision 5; it used to get More)."""
    if shape in QUARANTINED:
        return None
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, False                           # absent: More, Less not confirmed (unchanged)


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


@pytest.mark.parametrize("shape", QUARANTINED)
@pytest.mark.parametrize("odds_type", [None, "boost"])
def test_cs2_quarantine_covers_missing_and_unknown_odds_type(shape, odds_type):
    rows_body = e2e._body()
    p, = [x for x in rows_body["data"] if x["id"] == e2e.STD_OVER_KILLS]
    p["attributes"]["allowed_wager_types"] = SHAPES[shape]
    if odds_type is None:
        p["attributes"].pop("odds_type", None)
    else:
        p["attributes"]["odds_type"] = odds_type
    assert f"pp:{e2e.STD_OVER_KILLS}" not in e2e._rows(rows_body)


def test_cs2_quarantine_is_counted_and_logged_once_per_value(capsys):
    import prizepicks
    before = dict(prizepicks.WAGER_QUARANTINE)
    for _ in range(2):                                   # a value no other test sends: logged exactly once
        rows = e2e._body()
        p, = [x for x in rows["data"] if x["id"] == e2e.STD_OVER_KILLS]
        p["attributes"]["allowed_wager_types"] = "cs2_log_probe"
        assert f"pp:{e2e.STD_OVER_KILLS}" not in e2e._rows(rows)
    _rows_for("list_over_bogus", "goblin")
    after = prizepicks.WAGER_QUARANTINE
    assert after.get("unknown_wager_types", 0) - before.get("unknown_wager_types", 0) == 2
    assert after.get("conflicting_wager_types", 0) - before.get("conflicting_wager_types", 0) == 1
    out = capsys.readouterr().out
    assert out.count("quarantined (unknown_wager_types), no side: allowed_wager_types='cs2_log_probe'") == 1
    _rows_for("over", "standard")                                    # a known value is never counted
    assert prizepicks.WAGER_QUARANTINE.get("unknown_wager_types", 0) - before.get("unknown_wager_types", 0) == 2


def test_cs2_every_line_quarantined_fails_the_read_loudly():
    """A provider token rename would quarantine every line: parse_direct raises its existing 'none could be read' guard
    (naming the quarantine count) instead of serving an empty board; _load then follows its existing failed-direct-read
    path (keeps the last direct board, or the scraper copy - whose sides the scraper stored, NOT covered here)."""
    import prizepicks
    body = e2e._body()
    for p in body["data"]:
        p["attributes"]["allowed_wager_types"] = "more_or_less"
    with pytest.raises(ValueError, match="quarantined"):
        prizepicks.parse_direct(body, e2e.SEEN)


def test_cs2_saved_real_body_reads_unchanged():
    """GENUINE: the saved real CS2 body (2026-10-14) as sent - standard with no field 6, standard 'over' 4, demon / goblin
    with no field 1 + 1 (no null, list, unknown or conflicting value in any saved body). Standard: both sides (the verified
    convention); goblin / demon with no field: More, Less not confirmed. Nothing quarantined."""
    import prizepicks
    body = e2e._body()
    before = dict(prizepicks.WAGER_QUARANTINE)
    got = {r["line_id"]: (r["odds_type"], r["higher"], r["lower"]) for r in prizepicks.parse_direct(body, e2e.SEEN)}
    sent = {p["id"]: (p["attributes"].get("odds_type"), p["attributes"].get("allowed_wager_types", "<absent>"))
            for p in body["data"]}
    assert sorted(sent.values(), key=str).count(("standard", "<absent>")) == 6
    assert sorted(sent.values(), key=str).count(("standard", "over")) == 4
    assert set(got) == set(sent)
    for pid, (ot, hi, lo) in got.items():
        if ot == "standard":
            assert (hi, lo) == (1.0, 1.0), pid
        else:
            assert sent[pid][1] == "<absent>" and (hi, lo) == (1.0, None), pid
    assert prizepicks.WAGER_QUARANTINE == before
