"""Soccer and tennis cards say what the line and the forecast really read (cards audit, Dec 31, 2026). Made-up players and matches."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import player_research
import team_odds
import workspace_expansion as wx
import workspace_game_books
import workspace_h2h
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
    assert out["history_scope"] == "regulation" and out.get("settles_line", False) is flag
    # a page opened before this release refuses comparable=true on another period's games, so the flag stands beside it (web/v3/splits.js load)
    refused = out["comparable"] is True and out["history_scope"] and out["history_scope"] != out["identity"]["period"]
    assert out["comparable"] is False and not refused


def test_a_flag_never_makes_another_period_or_sport_comparable():
    o, q, f = soccer()
    r = wx._record(o, q, f)
    half = dict(r, market=dict(r["market"], period="first_half"))
    hist = {"scope": "regulation", "settles_line": True, "series": [{"date": "2026-11-12", "value": 1}]}
    for rec in (half, dict(r, sport="tennis")):
        out = player_research.for_line(None, {"record": rec, "history": hist})
        assert "settles_line" not in out and not out["comparable"]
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


def test_the_past_meetings_are_found_under_the_feeds_own_spelling_too():
    mine = tennis("tennis:prizepicks:1", "Danil Prizman", "Alexander Testov")
    mine["scout"].update(projection=5.0, chance_withheld=False)
    games = [{"date": "2026-10-02", "event_id": "g1", "opponent": "Alexander Testov", "value": 9},
             {"date": "2026-09-02", "event_id": "g2", "opponent": "Aleksandr Testov", "value": 7},
             {"date": "2026-08-02", "event_id": "g3", "opponent": "Aleksandra Testova", "value": 1}]
    doc = lambda n: {"record": deepcopy(mine), "history": {"series": deepcopy(games[:n])}}                      # noqa: E731
    before = workspace_h2h.enrich(doc(1))
    wx.one_spelling([mine, tennis("tennis:prizepicks:2", "Aleksandr Testov", "Danil Prizman")])
    assert mine["player"]["opponent"] == "Aleksandr Testov" and mine["player"]["opponent_names"] == ["Alexander Testov"]
    after = workspace_h2h.enrich(doc(1))
    tally = lambda d: {k: d["h2h"][k] for k in ("n", "over", "under", "push", "avg")}                            # noqa: E731
    assert before["h2h"]["n"] == 1 and tally(after) == tally(before) and after["matchup_estimate"] == before["matchup_estimate"]
    assert after["h2h"]["opponent"] == after["h2h"]["series"][0]["opponent"] == "Aleksandr Testov"               # one name on the card
    assert workspace_h2h.enrich(doc(3))["h2h"]["n"] == 2                                                          # and never somebody else
    alone = tennis("tennis:prizepicks:1", "Danil Prizman", "Alexander Testov")
    wx.one_spelling([alone])
    assert "opponent_names" not in alone["player"]


def test_an_underdog_match_has_both_of_its_sides():
    r = tennis("tennis:underdog:x", "Tomas Example", "Yann Sample", "games_won", "tennis:underdog:5", "underdog", team="")
    wx.one_spelling([r])
    assert r["event"]["teams"] == ["Tomas Example", "Yann Sample"] and r["player"]["team"] == ""


def test_the_match_price_reads_the_spellings_of_the_board(monkeypatch):
    """The wiring: the board's snapshot carries the spellings and the price list is read with them (the resident copy: test_team_resident_1226)."""
    rows = [tennis("tennis:prizepicks:1", "Danil Prizman", "Alexander Testov"), tennis("tennis:prizepicks:2", "Aleksandr Testov", "Danil Prizman")]
    said = wx.one_spelling(rows)
    start = (NOW + timedelta(hours=3, minutes=30)).isoformat()           # another start time: one exact name alone is not enough there
    doc = {"league": "tennis", "games": [{"id": "g", "teams": ["Danil Prizman", "Alexander Testov"], "start": start, "seen_at": NOW.isoformat(),
           "quotes": [{"source": "Real book", "kind": "american", "prices": [-190, 148], "seen_at": NOW.isoformat()}]}]}
    monkeypatch.setattr(workspace_game_books, "moneylines", lambda *_: (200, json.dumps(doc).encode()))
    monkeypatch.setattr(team_odds, "_EVENTS", {})
    srv = SimpleNamespace(_norm_team=lambda: lambda s: "".join(c for c in str(s).lower() if c.isalnum()))
    snap = {"index": {i: {"rec": r} for i, r in enumerate(rows)}, "spellings": said}
    read = lambda s: team_odds.payload(srv, "tennis", s, lambda x: x["rec"], NOW)["events"]                       # noqa: E731
    got = read(snap)["tennis:prizepicks:77"]
    assert dict(zip(got["teams"], got["prices"])) == {"Danil Prizman": -190, "Aleksandr Testov": 148}
    assert not read({k: v for k, v in snap.items() if k != "spellings"})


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


# ------------------------------------------------------------------------------------------- whom the line is against (SOC-4)
def test_the_opposing_team_id_is_only_the_one_of_this_very_match():
    o, q, f = soccer()
    q["identity"]["event_id"] = "soccer:espn:eng.1:740:740"
    team = "soccer:team:espn:380"
    q["opponent_id"] = team
    assert wx._record(o, q, f)["player"]["opponent_id"] == team
    for research in (dict(q, opponent_id=None), dict(q, opponent_id="Wolves"), dict(q, opponent_id=[team]), dict(q, identity=None),
                     dict(q, identity=dict(q["identity"], competition="eng.fa"))):
        assert wx._opponent_team(o, research) is None
    assert wx._opponent_team(dict(o, sport="tennis"), q) is None
    plain = {k: v for k, v in q.items() if k != "opponent_id"}
    a, b = wx._record(o, plain, f), wx._record(o, q, f)
    assert b["player"].pop("opponent_id") and a == b                # nothing else of the line moves, no number and no letter


def test_the_board_row_finds_its_team_in_the_index(tmp_path, monkeypatch):
    """The whole way: sports answer, board row, page code. The index row is made up, in the shape the index has."""
    import subprocess
    from pathlib import Path
    import grade_every
    doc = source("soccer")
    o = doc["offers"][0]
    o["opponent"] = "Wolves"
    for q in doc["research"].values():
        q["identity"]["event_id"] = "soccer:espn:eng.1:740:740"
        q["opponent_id"] = "soccer:team:espn:380"
    monkeypatch.setattr(wx, "_current_document", lambda *a, **k: (doc, False))
    monkeypatch.setattr(grade_every, "_OUT", {})
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    code, body = wx._build(None, "soccer")
    assert code == 200
    rows = json.loads(grade_every.build("soccer", body)[0])["records"]
    index = dict(sport="soccer", scope="regulation", unit="game", min_games=5, labels={}, defense=[
        ["Wolverhampton Wanderers", "shots", .9, 60, 6, 1, 5, 20, "", "eng.1", "soccer:team:espn:380"],
        ["Wolves", "shots", 3, 60, 6, 1, 1, 20, "", "aus.1", "soccer:team:espn:9"]])
    (tmp_path / "in.json").write_text(json.dumps([index, rows]))
    js = ("const d=require(process.argv[1]),[c,rows]=JSON.parse(require('fs').readFileSync(process.argv[2]));"
          "console.log(JSON.stringify(rows.map(r=>[r.offer.offer_id,(d.allowedTo(c,r)||{}).rate??null])))")
    page = Path(wx.__file__).parent / "web" / "v3" / "research-defense.js"
    out = subprocess.run(["node", "-e", js, str(page), str(tmp_path / "in.json")], capture_output=True, text=True, timeout=60)
    found = dict(json.loads(out.stdout)) if out.returncode == 0 else out.stderr
    ids = {r["offer"]["offer_id"]: r["market"]["period"] for r in rows}
    assert "full_game" in ids.values() and "first_half" in ids.values()
    full = {k for k, r in ((r["offer"]["offer_id"], r) for r in rows)
            if r["market"]["period"] == "full_game" and r["player"].get("opponent_id")}
    assert full and {k for k, v in found.items() if v is not None} == full and {found[k] for k in full} == {.9}
