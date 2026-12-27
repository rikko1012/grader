"""A player's verified past games and the sport-wide fallback are different evidence."""
import copy
import json

import pytest

import grade_every as g
from tests.test_grade_every_1223 import NOW, row


def listing():
    return row(sport="tennis", app="prizepicks", line=22.5, stat="games_played",
               period="full_game", view_only=True, slip_ok=False, research_only=True,
               history=dict(l5=None, l10=None, l20=None, recent=None, avg=None),
               scout={"read_rev": "history-only", "forecast_at": None})


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("has_player_results", [False, True])
def test_first_tennis_card_names_the_sports_baseline(monkeypatch, units, has_player_results):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    r = listing()
    if has_player_results:
        r["research_sample"] = dict(kind="player", line=22.5, until=(NOW + 120)*1000,
                                    l10=dict(n=6, over=3, under=3, push=0))
    source = copy.deepcopy(r)
    body = json.dumps({"sport": "tennis", "records": [r], "feeds": {}}, separators=(",", ":")).encode()
    out, = json.loads(g.build("tennis", body, now=NOW)[0])["records"]
    single = g.view(r, now=NOW)
    assert r == source
    for result in (out, single):
        s = result["scout"]
        assert s["validation"]["label"] == "Tennis baseline"
        assert "overall tennis rate" in s["validation"]["detail"]
        assert "No past results" not in s["validation"]["detail"]
        assert s["no_stake"] == "missing_history" and s["units"] == 0
        assert s["stake_reason"] == "No player projection for this match. Stake 0U."
        assert s["side"] == "under" and s["p_side"] == 0.509999 and s["grade"] == "Lean"
        assert s["ap"] == "usual" and s.get("projection") is None
        assert result["slip_ok"] is False and result.get("research_sample") == r.get("research_sample")


def test_no_baseline_label_for_proven_prices_or_other_sports(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    for extra in (dict(sport="cs2"), dict(sport="nhl"), dict(view_only=False),
                  dict(history={"l20": {"n": 20, "over": 13, "under": 7}, "avg": 24.9}),
                  dict(market_chance={"p_over": .62, "p_under": .38, "sources": 3})):
        result = g.view(dict(listing(), **extra), now=NOW)
        assert result["scout"]["validation"].get("label") != "Tennis baseline"
