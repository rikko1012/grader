"""wl-1 (2026-12-03, Codex decision G): every allowed_wager_types SHAPE x PrizePicks VARIANT through the LoL paths:
  center: JSON:API body -> markets.poll (quote archive) -> match.link_open_markets -> forecast.run (saved forecast:
          side_offered of the model's side, slip reasons) - test_offered_side_e2e_lol's fixture world;
  scout:  lol/lines.pp_parse (the scout board rows' over_available / under_available).
The LoL readers are NOT changed by wl-1; this file pins what they do on every shape so a change is visible:
  standard / promo: both sides whatever the field says (owner 2026-10-18 + 2026-12-01)
  goblin / demon, known sides: the feed's sides (both readers)
  goblin / demon, field absent: center = More offered, Less NOT CONFIRMED (None); scout = More only
  goblin / demon, UNRECOGNISED value ('bogus', ['bogus'], []): center reads it like an absent field (More offered, Less
    not confirmed); the scout reader offers NO side. The sports readers leave such a line out (sports/pp_wager.py).
    Recorded in repairs_1203b/wager/SHAPES.md as an open owner question; no unrecognised value appears in any saved body.
Every team, player and number is a TEST FIXTURE (test_offered_side_e2e_lol)."""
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
          "list_bogus": ["bogus"], "bogus": "bogus", "list_empty": []}
KNOWN = {"over": {"over"}, "under": {"under"}, "under_or_over": {"over", "under"}, "list_over": {"over"},
         "list_under": {"under"}, "list_both": {"over", "under"}}
UNRECOGNISED = ("list_bogus", "bogus", "list_empty")


def center_expected(shape, variant):
    """(higher offered, lower offered) in the center quote archive; None = not confirmed."""
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return True, None


def scout_expected(shape, variant):
    if variant in ("standard", "promo", "flash"):
        return True, True
    if shape in KNOWN:
        return "over" in KNOWN[shape], "under" in KNOWN[shape]
    return (False, False) if shape in UNRECOGNISED else (True, False)


def _body(start, shape, variant):
    b = e2e._pp(start, None, odds_type=variant if variant in ("goblin", "demon") else "standard")
    a = b["data"][0]["attributes"]
    a.pop("allowed_wager_types", None)
    if SHAPES[shape] is not MISSING:
        a["allowed_wager_types"] = copy.deepcopy(SHAPES[shape])
    a["is_promo"] = variant == "promo"
    if variant == "flash":
        a["flash_sale_line_score"] = e2e.LINE - 1
    return b


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo", "flash"])
def test_parsers(shape, variant):
    body = _body(datetime(2026, 12, 5, tzinfo=timezone.utc), shape, variant)
    o, = markets.parse_prizepicks(body)
    assert (o["sides"]["higher"]["offered"], o["sides"]["lower"]["offered"]) == center_expected(shape, variant)
    assert forecast.side_offered("prizepicks", o["sides"], "under") == center_expected(shape, variant)[1]
    r, = [x for x in lines.pp_parse(body) if x["id"] == "pp:77001"]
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
