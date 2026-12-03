"""wl-1 (2026-12-03, Codex decision G, then Codex decision 5): every allowed_wager_types SHAPE x PrizePicks VARIANT through the LoL paths:
  center: JSON:API body -> markets.poll (quote archive) -> match.link_open_markets -> forecast.run (saved forecast:
          side_offered of the model's side, slip reasons) - test_offered_side_e2e_lol's fixture world;
  scout:  lol/lines.pp_parse (the scout board rows' over_available / under_available).
What the LoL readers do on every shape (Codex decision 5):
  standard / promo, field absent / null or KNOWN: both sides - the verified PrizePicks standard-line convention (owner
    2026-10-18 + 2026-12-01; f3777b6d; pinned in tests/test_feed_labels.py and lol/tests/test_one_sided_os1.py)
  goblin / demon, known sides (also the comma string 'over,under'): the feed's sides (both readers)
  goblin / demon, field absent: center = More offered, Less NOT CONFIRMED (None); scout = More only
  UNKNOWN ('bogus', '', [], ['bogus'], 3, [{...}]) or CONFLICTING (['over', 'bogus'], 'over_or_bogus', ['under', None])
    value: QUARANTINED by both readers on every variant (standard too) - no quote, no forecast, no slip leg; counted in
    markets.WAGER_QUARANTINE / lines.WAGER_QUARANTINE and logged once per value. Before decision 5 a standard line read
    it two-sided (an invented side). A number used to raise TypeError in the center.
  standard + adjusted_odds=true, absent / known: the center reads it like a goblin / demon (pp_sides); the scout reads it
    two-sided - an OWNER-PENDING divergence (also from the sports readers), pinned below, NOT changed here.
Every team, player and number is a TEST FIXTURE (test_offered_side_e2e_lol); every null / list / unknown / conflicting value
is SYNTHETIC (no saved real body sends one)."""
import copy
import json
from datetime import datetime, timezone

import pytest

from lol import lines
from lol.center import forecast, markets, match
from lol.tests import test_offered_side_e2e_lol as e2e
from lol.tests.test_consolidation import con, _future_world  # noqa: F401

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


def center_expected(shape, variant):
    """(higher offered, lower offered) in the center quote archive; None = not confirmed; a None result = quarantined."""
    if shape in QUARANTINED:
        return None
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, None


def scout_expected(shape, variant):
    if shape in QUARANTINED:
        return None
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, False


def _body(start, shape, variant, adjusted=None):
    b = e2e._pp(start, None, odds_type=variant if variant in ("goblin", "demon") else "standard")
    a = b["data"][0]["attributes"]
    a.pop("allowed_wager_types", None)
    if SHAPES[shape] is not MISSING:
        a["allowed_wager_types"] = copy.deepcopy(SHAPES[shape])
    a["is_promo"] = variant == "promo"
    if variant == "flash":
        a["flash_sale_line_score"] = e2e.LINE - 1
    if adjusted is not None:
        a["adjusted_odds"] = adjusted
    return b


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo", "flash"])
def test_parsers(shape, variant):
    body = _body(datetime(2026, 12, 5, tzinfo=timezone.utc), shape, variant)
    if center_expected(shape, variant) is None:
        assert markets.parse_prizepicks(body) == []                 # quarantined: no quote, no forecast, no slip leg
    else:
        o, = markets.parse_prizepicks(body)
        assert (o["sides"]["higher"]["offered"], o["sides"]["lower"]["offered"]) == center_expected(shape, variant)
        assert forecast.side_offered("prizepicks", o["sides"], "under") == center_expected(shape, variant)[1]
    scout = [x for x in lines.pp_parse(body) if x["id"] == "pp:77001"]
    if scout_expected(shape, variant) is None:
        assert scout == []
    else:
        r, = scout
        assert (r["over_available"], r["under_available"]) == scout_expected(shape, variant)


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo"])
def test_center_full_path_saved_forecast(shape, variant, con, tmp_path, monkeypatch):   # noqa: F811
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    body = _body(start, shape, variant)
    markets.poll(con, "prizepicks", fetcher=lambda p: (200, json.dumps(body).encode()))
    match.link_open_markets(con)
    forecast.run(con, db)
    rows = [dict(r) for r in con.execute("SELECT * FROM lol_forecasts WHERE platform = 'prizepicks'")]
    if center_expected(shape, variant) is None:
        assert rows == []                                         # quarantined: no saved forecast for the line
        return
    assert len(rows) == 1, rows
    f = rows[0]
    assert f["model_side"] == "under"                         # the fixture projection (~8) is below 10.5
    under = center_expected(shape, variant)[1]
    assert f["side_offered"] == (None if under is None else int(under))
    reasons = json.loads(f["slip_reasons"])
    if under is True:
        assert not any(x in r for r in reasons for x in e2e.NOT_OFFERED), reasons
    elif under is False:
        assert "the model's side is not offered on this line" in reasons
    else:
        assert "offered sides not confirmed by the feed" in reasons


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "promo"])
def test_adjusted_standard_line_owner_pending_pin(shape, variant):
    """OWNER-PENDING (wl-1 review 2026-12-03): standard / promo with adjusted_odds=true. The center reads it like a
    goblin / demon (pp_sides, the CS2 rule since f3777b6d); the scout and the sports readers read it two-sided. Not
    changed without an owner ruling; this pin makes any change visible. 0 such lines in the saved LoL bodies. An unknown /
    conflicting value is quarantined by both readers (Codex decision 5; the center used to give More)."""
    body = _body(datetime(2026, 12, 5, tzinfo=timezone.utc), shape, variant, adjusted=True)
    if shape in QUARANTINED:
        assert markets.parse_prizepicks(body) == [] and lines.pp_parse(body) == []
        return
    exp = center_expected(shape, "goblin")
    o, = markets.parse_prizepicks(body)
    assert (o["sides"]["higher"]["offered"], o["sides"]["lower"]["offered"]) == exp
    r, = [x for x in lines.pp_parse(body) if x["id"] == "pp:77001"]
    assert (r["over_available"], r["under_available"]) == (True, True)


def test_lol_wager_kind_matches_the_shared_table():
    """The same table every PrizePicks reader is tested against (CS2 prizepicks.wager_kind, sports/pp_wager.classify)."""
    from pathlib import Path
    table = json.loads((Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "pp_wager_kind_1203.json")
                       .read_text(encoding="utf-8"))["cases"]
    for raw, kind in table:
        assert markets.wager_kind(raw) == kind, raw
        assert lines._wager_kind(raw) == kind, raw


def test_lol_quarantine_is_counted_and_logged_once_per_value(capsys):
    start = datetime(2026, 12, 5, tzinfo=timezone.utc)
    b0, s0 = dict(markets.WAGER_QUARANTINE), dict(lines.WAGER_QUARANTINE)
    SHAPES["lol_log_probe"] = "lol_log_probe"            # a value no other test sends: logged exactly once per reader
    try:
        for _ in range(2):
            assert markets.parse_prizepicks(_body(start, "lol_log_probe", "standard")) == []
            assert lines.pp_parse(_body(start, "lol_log_probe", "standard")) == []
    finally:
        SHAPES.pop("lol_log_probe")
    markets.parse_prizepicks(_body(start, "list_over_bogus", "demon"))
    lines.pp_parse(_body(start, "list_over_bogus", "demon"))
    for now, was in ((markets.WAGER_QUARANTINE, b0), (lines.WAGER_QUARANTINE, s0)):
        assert now.get("unknown_wager_types", 0) - was.get("unknown_wager_types", 0) == 2
        assert now.get("conflicting_wager_types", 0) - was.get("conflicting_wager_types", 0) == 1
    out = capsys.readouterr().out
    for who in ("[lol center]", "[lol scout]"):
        assert sum(1 for x in out.splitlines() if x.startswith(who) and "'lol_log_probe'" in x) == 1, out
    markets.parse_prizepicks(_body(start, "over", "standard"))
    assert markets.WAGER_QUARANTINE.get("unknown_wager_types", 0) - b0.get("unknown_wager_types", 0) == 2


@pytest.mark.parametrize("shape", QUARANTINED)
def test_lol_quarantine_covers_missing_odds_type(shape):
    body = _body(datetime(2026, 12, 5, tzinfo=timezone.utc), shape, "standard")
    body["data"][0]["attributes"].pop("odds_type", None)
    assert markets.parse_prizepicks(body) == [] and lines.pp_parse(body) == []


def test_lol_saved_real_body_reads_unchanged():
    """GENUINE: the saved real LoL body (lol/tests/fixtures/prizepicks_lol_2026-10-17.json) as sent - standard with no
    field 2, demon 'over' 1, goblin 'over' 1. Standard: both sides (the verified convention); goblin / demon 'over': More
    only. Nothing quarantined."""
    from pathlib import Path
    body = json.loads((Path(__file__).resolve().parent / "fixtures" / "prizepicks_lol_2026-10-17.json").read_text(encoding="utf-8"))
    sent = {f"{p['id']}": (p["attributes"].get("odds_type"), p["attributes"].get("allowed_wager_types", "<absent>"))
            for p in body["data"]}
    assert sorted(sent.values()) == sorted([("standard", "<absent>")] * 2 + [("demon", "over"), ("goblin", "over")])
    b0, s0 = dict(markets.WAGER_QUARANTINE), dict(lines.WAGER_QUARANTINE)
    center = markets.parse_prizepicks(body)
    assert len(center) == 4
    for o in center:
        both = o["odds_type"] == "standard"
        assert (o["sides"]["higher"]["offered"], o["sides"]["lower"]["offered"]) == ((True, True) if both else (True, False))
    for r in lines.pp_parse(body):
        both = r["odds_type"] in ("standard", "promo")
        assert (r["over_available"], r["under_available"]) == ((True, True) if both else (True, False))
    assert markets.WAGER_QUARANTINE == b0 and lines.WAGER_QUARANTINE == s0
