"""Soccer and tennis cards say what the line and the forecast really read (cards audit, Dec 31, 2026). Made-up players and matches."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

import player_research
import team_odds
import workspace_expansion as wx
from tests.test_expansion_main_board import forecast_fixture, source
from tests.test_soccer_card_research_1221 import card, fixture


def soccer(comp="eng.1", scope="full_game", **more):
    doc = source("soccer")
    o = dict(doc["offers"][0], scope=scope)
    q = deepcopy(doc["research"][wx._key(doc["offers"][0])])
    q["identity"]["competition"] = comp
    q["scope"] = "regulation"
    return o, q, dict(forecast_fixture(o, q), **more)


# ------------------------------------------------------------------------------------------- the games settle the line (SOC-1)
@pytest.mark.parametrize("comp,more,flag", [
    ("eng.1", {}, True), ("ksa.1", {}, False), ("ksa.1", {"scope_rule": {"extra_time": "none"}}, True),
    ("eng.fa", {"scope_rule": {"extra_time": "possible"}, "settlement_scope": "regulation"}, False),
    ("eng.1", {"settlement_scope": "regulation_plus_extra_time"}, False),
])
def test_only_a_match_without_extra_time_is_settled_by_its_regulation_games(comp, more, flag):
    o, q, f = soccer(comp, **more)
    r = wx._record(o, q, f)
    assert r["history"].get("settles_line", False) is flag and r["history"]["scope_label"] == "Regulation time"
    snap = dict(index={("prizepicks", r["offer"]["offer_id"]): dict(rec=r, offer=o, research=q, forecast=f)}, props={})
    st, doc = wx.line_doc(None, "soccer", "prizepicks", r["offer"]["offer_id"], snap)
    assert st == 200 and doc["history"].get("settles_line", False) is flag
    out = player_research.for_line(None, doc)
    assert out["comparable"] is flag and out["history_scope"] == "regulation" and out.get("settles_line", False) is flag


def test_a_flag_never_makes_another_period_or_sport_comparable():
    o, q, f = soccer()
    r = wx._record(o, q, f)
    half = dict(r, market=dict(r["market"], period="first_half"))
    hist = {"scope": "regulation", "settles_line": True, "series": [{"date": "2026-11-12", "value": 1}]}
    assert not player_research.for_line(None, {"record": half, "history": hist})["comparable"]
    assert not player_research.for_line(None, {"record": dict(r, sport="tennis"), "history": hist})["comparable"]
    assert not wx.settles_line(dict(o, scope="first_half"), q, f)


# ------------------------------------------------------------------------------------------- what the forecast read
def test_first_half_goals_say_what_they_are_scaled_from():
    o, q, f = soccer(scope="first_half", component_model="first_half_goals")
    said = wx._record(o, q, f)["scout"]["validation"]["detail"]
    assert "(regulation time), scaled to the first half." in said and "same stat and period" not in said
    full, q, f = soccer()
    assert "at the same stat and period" in wx._record(full, q, f)["scout"]["validation"]["detail"]


def test_a_card_without_a_chance_gives_one_reason_and_no_estimate(monkeypatch):
    for k in ("EXPANSION_ELIG_ZERO_STAKE", "EXPANSION_ELIG_DISPLAY", "EXPANSION_CHANCE_WITHHOLD"):
        monkeypatch.setenv(k, "1")
    doc = card(fixture())
    assert doc["record"]["scout"]["chance_withheld"] and doc["history"]["series"]
    assert doc["history"]["research_note"] == "Recent games are shown for research."
    rows = {r["label"]: r["value"] for r in doc["context"]["rows"]}
    assert "Forecast sample" not in rows and rows["Verified results"] == 20
    assert "none of this player's past games" in doc["record"]["scout"]["hold"]["reason"]


# ------------------------------------------------------------------------------------------- one match, one spelling (TEN-2)
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def tennis(pid, name, rival, stat="aces", event="tennis:prizepicks:77", app="prizepicks", team=None):
    o = dict(source("tennis")["offers"][0], platform=app, offer_id=f"{app}-{pid}-{stat}", player_id=pid, event_id=event, player=name,
             team=name if team is None else team, opponent=rival, match=rival, stat=stat, label=stat.title(),
             start=(NOW + timedelta(hours=3)).isoformat())
    return wx._record(o, {"identity": {"event_id": event, "player_id": pid, "competition": None}, "scope": "full_game", "games": []})


def test_a_match_names_each_player_once_by_the_apps_own_ids():
    rows = [tennis("tennis:prizepicks:1", "Danil Prizman", "Alexander Testov", s) for s in ("aces", "games_won")]
    rows += [tennis("tennis:prizepicks:2", "Aleksandr Testov", "Danil Prizman", s) for s in ("aces", "games_won")]
    keep = [(r["key"], r["event"]["id"], r["player"]["id"], r["player"]["key"], deepcopy(r["offer"]), deepcopy(r["scout"]),
             wx.rule_name(r["player"])) for r in rows]
    said = wx.one_spelling(rows)
    assert {t for r in rows for t in r["event"]["teams"]} == {"Danil Prizman", "Aleksandr Testov"}
    assert all(r["player"]["opponent"] == r["event"]["label"] == "Aleksandr Testov" for r in rows[:2])
    assert said == {"tennis:prizepicks:77": {"Aleksandr Testov": {"Alexander Testov"}}}
    assert keep == [(r["key"], r["event"]["id"], r["player"]["id"], r["player"]["key"], r["offer"], r["scout"],
                     wx.rule_name(r["player"])) for r in rows]


def test_a_players_own_two_spellings_become_one_and_the_rules_keep_the_apps_name():
    rows = [tennis("tennis:prizepicks:2", n, "Danil Prizman", s) for n, s in
            (("Aleksandr Testov", "aces"), ("Aleksandr Testov", "games_won"), ("Alexander Testov", "sets_played"))]
    wx.one_spelling(rows)
    assert {r["player"]["name"] for r in rows} == {"Aleksandr Testov"} and rows[2]["event"]["teams"][0] == "Aleksandr Testov"
    assert wx.rule_name(rows[2]["player"]) == "Alexander Testov"


def test_nobody_is_joined_by_a_name_alone():
    a = tennis("tennis:prizepicks:1", "Danil Prizman", "Alexander Testov")
    b = tennis("tennis:prizepicks:2", "Someone Else", "Danil Prizman")
    c = tennis("tennis:prizepicks:3", "Aleksandr Testov", "Danil Prizman", event="tennis:prizepicks:78")
    wx.one_spelling([a, b, c])
    assert a["player"]["opponent"] == "Alexander Testov" and c["player"]["name"] == "Aleksandr Testov"


def test_an_underdog_match_has_both_of_its_sides():
    r = tennis("tennis:underdog:x", "Tomas Example", "Yann Sample", "games_won", "tennis:underdog:5", "underdog", team="")
    wx.one_spelling([r])
    assert r["event"]["teams"] == ["Tomas Example", "Yann Sample"] and r["player"]["team"] == ""


def test_the_match_price_is_found_under_either_spelling():
    start = NOW + timedelta(hours=3)
    doc = {"games": [{"id": "g", "teams": ["Danil Prizman", "Alexander Testov"], "start": (start + timedelta(minutes=30)).isoformat(),
                      "seen_at": NOW.isoformat(), "quotes": [{"source": "BetRivers", "kind": "american", "prices": [-190, 148],
                                                               "seen_at": NOW.isoformat()}]}]}
    norm = lambda s: "".join(c for c in str(s).lower() if c.isalnum())                      # noqa: E731
    events = {"e": (["Aleksandr Testov", "Danil Prizman"], start)}
    known = {"e": {"Aleksandr Testov": {"Alexander Testov"}}}
    fit = team_odds.fits("tennis", norm)
    assert not team_odds.games("tennis", events, doc, fit, NOW)
    got = team_odds.games("tennis", events, doc, fit, NOW, known)["e"]
    assert got["teams"] == ["Aleksandr Testov", "Danil Prizman"] and got["prices"] == [148, -190]
