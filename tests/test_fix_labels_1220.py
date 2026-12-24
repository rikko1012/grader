"""fix-labels-1220: member rows state definite facts, never status / hedge labels (owner no-unsure-labels rule).

Defects: ST-1 / NS-1 (Updating, Checking price, Player research), ST-8 (History only on a 0-game forecast), ST-9 / NS-8 (match
labels name both sides in one order), D4 (unverified fantasy scoring), D5 (No clear side where chance and projection agree),
D7 (ruled-out players). Display only: no side, chance, letter or stake changes anywhere here."""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import workspace_expansion as wx
import workspace_newsports as wn
import workspace_sports as ws

STATUS = ("Updating", "Checking price", "Player research", "unverified", "not released", "refreshing", "reconnecting",
          "fresh price check")


def _texts(rec):
    s = rec["scout"]
    return json.dumps([s.get("hold"), s.get("validation"), s.get("stake_reason")])


# ---------------------------------------------------------------- D4
def test_d4_fantasy_line_reason_is_a_definite_fact(monkeypatch):
    import workspace_listings as lists
    from tests.test_nfl_boxes_ui_1213 import source
    now = 1809000000
    monkeypatch.setattr(time, "time", lambda: now)
    view = lists.build("nfl", None, source(now), now)
    rec = json.loads(next(iter(view["cards"].values()))[0])
    assert rec["scout"]["hold"]["short"] == "Player stats"
    assert rec["scout"]["hold"]["reason"] == "Individual stats shown. No grade for this fantasy line."
    assert "unverified" not in json.dumps(rec)
    assert all(rec["scout"][k] is None for k in ("side", "grade", "units", "p_side"))


# ---------------------------------------------------------------- ST-8
@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_st8_zero_game_reliability_row_never_claims_past_games(sport, monkeypatch):
    from tests.test_expansion_reliability import case
    from tests.test_expansion_main_board import source
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    o, facts, f = case(sport, source(sport), .9)
    f["sample"] = 0
    facts = dict(facts, games=[])
    rec = wx._record(o, facts, f)
    s = rec["scout"]
    unit = "matches" if sport == "tennis" else "games"
    assert s["hold"]["short"] == f"Model used 0 past {unit}" and "overstated" not in _texts(rec)
    assert s["chance_withheld"] and s["units"] == 0 and not rec["slip_ok"]
    assert all(s[k] is None for k in ("p_side", "p_over", "p_under"))
    # a forecast that did read the player's games keeps the reliability sentence
    o, facts, f = case(sport, source(sport), .9)
    rec = wx._record(o, facts, f)
    assert rec["scout"]["hold"]["short"] == "History only" and "overstated" in rec["scout"]["hold"]["reason"]


# ---------------------------------------------------------------- D5
def _nfl(ca, signal=None, line=29.5, mu_raw=31.0):
    q = {"p": "underdog", "r": "offer:underdog:7", "l": line, "o": [1, 1], "f": "f1", "x": signal or {"v": "cf-2", "ln": None},
         "ca": ca}
    m = {"k": "event|player|rec_yds|full_game", "e": "event", "pid": "player", "n": "Jerry Jeudy", "st": "rec_yds", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": .40, "pu": .60, "pp": 0, "mu": mu_raw}}}
    return ws.record_of("nfl", doc, m, q, {})


def test_d5_raw_mean_across_the_line_is_named_not_no_clear_side():
    ca = {"v": "pa-1b:1", "po": .364, "pu": .636, "pp": 0, "mu": 27.87, "mu0": 31.0}
    rec, x = _nfl(ca)
    s = rec["scout"]
    assert s["hold"]["short"] == "Original projection disagrees"
    assert s["hold"]["reason"].startswith("The original projection was on the other side of this line.")
    # label only: no side, letter, stake; the shown chance and adjusted projection are unchanged
    assert s["side"] is None and s["grade"] is None and s["units"] is None and x["lean"] is None
    assert s["projection"] == 27.87 and s["p_under"] == .636
    # raw mean exactly at the line
    rec, _ = _nfl(dict(ca, mu0=29.5))
    assert rec["scout"]["hold"]["reason"].startswith("The original projection was exactly at this line.")


def test_d5_other_no_side_rows_keep_their_wording():
    # adjusted chance and projection disagree -> still "No clear side"
    rec, _ = _nfl({"v": "pa-1b:1", "po": .364, "pu": .636, "pp": 0, "mu": 30.2, "mu0": 31.0})
    assert rec["scout"]["hold"]["short"] == "No clear side"
    # no pa-1b correction -> unchanged
    rec, _ = _nfl(None, mu_raw=27.0)
    assert rec["scout"]["hold"]["short"] in ("No clear side", "No grade yet")
    from offer_contracts.projection_hold import original_side_reason
    ca = {"v": "pa-1b:1", "mu": 27.87, "mu0": 31.0}
    assert original_side_reason("nba", ca, 29.5, "under") is None
    assert original_side_reason("nfl", ca, 29.5, None) is None
    assert original_side_reason("nfl", dict(ca, mu0=28.0), 29.5, "under") is None
    assert original_side_reason("nfl", dict(ca, v="cal-mi-1"), 29.5, "under") is None


# ---------------------------------------------------------------- D7
AV = {"b": "av_out", "t": "Ruled out (ESPN injury report)", "v": "av-1"}


def test_d7_ruled_out_player_with_no_forecast_reads_ruled_out():
    q = {"p": "polymarket", "r": "offer:polymarket:1", "l": 28.5, "o": [1, 1], "f": None, "x": dict(AV)}
    m = {"k": "nba:e1|p1|points|full_game", "e": "nba:e1", "pid": "nba:player:espn:1", "n": "Luka Doncic", "st": "points",
         "mk": None}
    rec, x = ws.record_of("nba", {"fc": {}}, m, q, {"nba:e1|p1|points|full_game": {"point": {"model": "history-p1",
                                                                                               "projection": 30.0, "n": 9}}})
    s = rec["scout"]
    assert s["hold"]["short"] == "Ruled out" and s["hold"]["reason"] == "Ruled out (ESPN injury report)"
    assert "No forecast" not in json.dumps(s) and not rec.get("point_estimate")
    assert all(s[k] is None for k in ("side", "grade", "units", "p_side", "p_over", "projection"))
    assert x["av"] == "av_out" and x["av_t"] == AV["t"]
    # a quote with no forecast and no av-1 hold is unchanged
    rec, x = ws.record_of("nba", {"fc": {}}, m, dict(q, x=None), {})
    assert rec["scout"]["hold"]["short"] == "No forecast" and "av" not in x


def test_d7_listed_row_of_a_ruled_out_player_states_the_fact(monkeypatch):
    import workspace_listings as lists
    from tests.test_nfl_boxes_ui_1213 import source
    now = 1809000000
    monkeypatch.setattr(time, "time", lambda: now)
    plain = json.loads(next(iter(lists.build("nfl", None, source(now), now)["cards"].values()))[0])
    eid, pid = plain["event"]["id"], plain["player"]["id"]
    snap = {"index": {("underdog", "other"): {"av": "av_out", "av_t": AV["t"], "e": eid, "pid": pid}}}
    rec = json.loads(next(iter(lists.build("nfl", snap, source(now), now)["cards"].values()))[0])
    assert rec["scout"]["hold"]["short"] == "Ruled out" and rec["scout"]["validation"]["detail"] == AV["t"]
    assert not rec.get("point_estimate") and rec["scout"]["side"] is None
    # another player / game is untouched; the rollback restores the row's own wording
    other = {"index": {("underdog", "other"): {"av": "av_out", "e": eid, "pid": "nfl:player:espn:9"}}}
    assert json.loads(next(iter(lists.build("nfl", other, source(now), now)["cards"].values()))[0])["scout"]["hold"]["short"] == "Player stats"
    # the real primary-board index entry: a quote WITH a forecast held by av-1 (the usual case) is named too
    q = {"p": "underdog", "r": "offer:underdog:3", "l": 40.5, "o": [1, 1], "f": "f1", "x": dict(AV)}
    m = {"k": "k", "e": eid, "pid": pid, "n": "Sam Game", "st": "pass_yds", "mk": None}
    _, x = ws.record_of("nfl", {"fc": {"f1": {"m": "sm-1", "po": .4, "pu": .6, "pp": 0, "mu": 38.0}}}, m, q, {})
    assert x["av"] == "av_out"
    real = {"index": {("underdog", x["rid"]): x}}
    assert json.loads(next(iter(lists.build("nfl", real, source(now), now)["cards"].values()))[0])["scout"]["hold"]["short"] == "Ruled out"
    monkeypatch.setenv("SCOUT_LISTED_RULED_OUT", "0")
    assert json.loads(next(iter(lists.build("nfl", snap, source(now), now)["cards"].values()))[0])["scout"]["hold"]["short"] == "Player stats"


# ---------------------------------------------------------------- ST-9
def _tennis(player, match, opponent="", platform="prizepicks"):
    from tests.test_expansion_main_board import source
    doc = source("tennis")
    o = dict(doc["offers"][0], player=player, team=player, opponent=opponent, match=match, platform=platform)
    facts = doc["research"][wx._key(doc["offers"][0])]
    return wx._record(o, facts)


def test_st9_doubles_row_names_both_pairs_in_one_order():
    a = _tennis("Kucmov A / Laboutkova A", "Brooks M / Salden L")
    b = _tennis("Brooks M / Salden L", "Kucmov A / Laboutkova A")
    assert a["event"]["label"] == b["event"]["label"] == "Brooks M / Salden L \u00b7 Kucmov A / Laboutkova A"
    assert a["player"]["opponent"] == "Brooks M / Salden L" and b["player"]["opponent"] == "Kucmov A / Laboutkova A"
    assert a["event"]["teams"] == ["Kucmov A / Laboutkova A", "Brooks M / Salden L"]
    # singles (the feed already joins both names), an existing opponent, and Underdog are unchanged
    single = _tennis("Ekaterina Alexandrova", "Joanna Garland \u00b7 Ekaterina Alexandrova", opponent="Joanna Garland")
    assert single["event"]["label"] == "Joanna Garland \u00b7 Ekaterina Alexandrova" and single["player"]["opponent"] == "Joanna Garland"
    ud = _tennis("Kucmov A / Laboutkova A", "Brooks M / Salden L", platform="underdog")
    assert ud["event"]["label"] == "Brooks M / Salden L" and ud["player"]["opponent"] == ""


# ---------------------------------------------------------------- NS-8 / NS-1
def _ns_offer(**kw):
    now = datetime.now(timezone.utc)
    o = {"sport": "valorant", "platform": "prizepicks", "offer_id": "pp1", "event_id": "valorant:prizepicks:1",
         "player_id": "valorant:prizepicks:p1", "player": "DaviH", "role": "G", "team": "LOUD", "teams": [],
         "opponent": "100 Thieves", "match": "100 Thieves MAPS 1-2", "stat": "kills", "label": "MAPS 1-2 Kills",
         "scope": "maps1_2", "line": 26.5, "variant": "standard", "start": (now + timedelta(hours=2)).isoformat(),
         "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}}, "revision": "r1",
         "observed_at": now.isoformat()}
    o.update(kw)
    return o


def _ns_row(o, pending=False):
    now = datetime.now(timezone.utc).isoformat()
    return {"row_id": "n-" + o["offer_id"], "offer": o, "no_forecast": "no_forecast",
            "quote": {**({"missing_reason": "refresh_pending"} if pending else {}), "observed_at": o["observed_at"],
                      "evaluated_at": now}}


def test_ns8_one_label_and_team_order_per_match():
    a = _ns_offer()
    b = _ns_offer(offer_id="pp2", player="Zellsis", team="100 Thieves", opponent="LOUD", match="LOUD MAPS 1-2")
    ra, rb = wn._bare_record(_ns_row(a), "valorant"), wn._bare_record(_ns_row(b), "valorant")
    assert ra["event"]["label"] == rb["event"]["label"] == "100 Thieves vs LOUD"
    assert ra["event"]["teams"] == rb["event"]["teams"] == ["100 Thieves", "LOUD"]
    assert ra["player"]["team"] == "LOUD" and rb["player"]["opponent"] == "LOUD"      # the player's own fields unchanged
    # a feed matchup text and its listed order are kept
    ud = _ns_offer(platform="underdog", team="100T", opponent="SEN", teams=["SEN", "100T"], match="SEN @ 100T")
    r = wn._bare_record(_ns_row(ud), "valorant")
    assert r["event"]["label"] == "SEN vs 100T" and r["event"]["teams"] == ["SEN", "100T"]   # launch 2.7: written as in the other esports
    assert ra["player"]["role"] == "" and ra["market"]["stat_label"] == "Kills" and ra["market"]["stat"] == "kills" and ra["market"]["period_label"] == "Maps 1-2"
    assert ra["key"].endswith("|kills|maps1_2|26.5")                         # launch 2.7: words only, the key is the same
    assert wn._event_label(_ns_offer(opponent="")) == "100 Thieves MAPS 1-2"


def test_ns1_refresh_pending_row_has_no_status_label(monkeypatch):
    rec = wn._bare_record(_ns_row(_ns_offer(), pending=True), "valorant")
    # a pending quote may still have a saved forecast (member.py ns-sweep-1212): never "Updating", never "No forecast"
    assert rec["scout"]["hold"]["short"] == "Line only" and rec["scout"]["validation"]["label"] == "Line only"
    assert "No forecast" not in _texts(rec)
    assert wn._bare_record(_ns_row(_ns_offer()), "valorant")["scout"]["hold"]["short"] == "No forecast"   # not pending: as before
    assert not any(w in _texts(rec) for w in STATUS)
    assert all(rec["scout"][k] is None for k in ("side", "grade", "units", "p_side", "projection")) and not rec["slip_ok"]
    monkeypatch.setenv("SCOUT_NO_STATUS_LABELS", "0")
    assert wn._bare_record(_ns_row(_ns_offer(), pending=True), "valorant")["scout"]["hold"]["short"] == "Updating"


# ---------------------------------------------------------------- ST-1
def _soccer():
    from tests.test_expansion_main_board import source
    doc = source("soccer")
    o = doc["offers"][0]
    return o, doc["research"][wx._key(o)]


def test_st1_history_row_waiting_row_and_price_point_are_definite(monkeypatch):
    o, facts = _soccer()
    rec = wx._record(o, facts)
    # the soccer fixture's history is regulation time for a full-match line: the reason never claims "this period"
    assert facts["scope"] != o["scope"]
    assert rec["scout"]["hold"] == {"short": "Research", "reason": "Past results at this stat."}
    assert rec["scout"]["validation"]["label"] == "Research"
    wait = wx._waiting(o)["rec"]
    assert wait["scout"]["hold"]["short"] == "Line only" and "No forecast" not in _texts(wait)
    p = {"projection": 2.4, "model_version": "m", "made_at": "2026-12-20T00:00:00Z", "offer_revision": "r",
         "published_at": "2026-12-20T00:01:00Z"}
    point = wx._record(o, facts)
    wx._apply_point(point, p)
    assert point["scout"]["hold"] == {"short": "Model estimate", "reason": "No grade for this line."}
    assert point["scout"]["projection"] == 2.4 and point["price_pending"] and not point["slip_ok"]
    for r in (rec, wait, point):
        assert not any(w in _texts(r) for w in STATUS), _texts(r)
        assert r["scout"]["side"] is None and r["scout"]["grade"] is None
    # Dota keeps its own path (dw-1211)
    assert wx._record(dict(o, sport="dota"), facts)["scout"]["hold"]["short"] == "Player research"
    # rollback: the old wording, same rows
    monkeypatch.setenv("SCOUT_NO_STATUS_LABELS", "0")
    assert wx._record(o, facts)["scout"]["hold"]["short"] == "Player research"
    assert wx._waiting(o)["rec"]["scout"]["hold"]["short"] == "Updating"
    old = wx._record(o, facts)
    wx._apply_point(old, p)
    assert old["scout"]["hold"]["short"] == "Checking price"


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_st1_no_board_record_carries_a_status_label(sport, monkeypatch):
    """Board-level guard: a normal build and a quote-only (research timeout) build of each sport."""
    from tests.test_expansion_main_board import source
    doc = source(sport)
    monkeypatch.setattr(wx.remote, "call", lambda srv, path, q, **kw: (doc, None))
    wx.reset()
    for quote_only in (False, True):
        if quote_only:
            def call(srv, path, q, **kw):
                if q.get("research"):
                    raise ws.Down(path + " 503")
                return doc, None
            monkeypatch.setattr(wx.remote, "call", call)
            wx.reset()
        status, body = wx._build(None, sport)
        recs = json.loads(body)["records"]
        assert status == 200 and recs
        for r in recs:
            assert not any(w in _texts(r) for w in STATUS), (quote_only, _texts(r))


def test_hub_js_prints_no_status_label_on_rows():
    web = Path(__file__).resolve().parents[1] / "web"
    js = (web / "upgrade-hub.js").read_text(encoding="utf-8")
    assert '<span role="status">Updating</span>' not in js
    assert "Checking the updated price." not in js
    # the v3 card keeps hiding the soccer / tennis history chip under its new wording
    v3 = (web / "v3" / "player.js").read_text(encoding="utf-8")
    assert "researchRow(r) && />\\s*Research\\s*</.test(st.pick" in v3
    assert "researchRow(r) && /^Research$/.test(hold.textContent.trim())" in v3


# ---------------------------------------------------------------- review follow-ups
def test_hub_failed_refresh_keeps_view_only_rows_as_info():
    js = (Path(__file__).resolve().parents[1] / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "const failedView=!!R.boards[r.sport]?.refreshFailed&&(infoOnly(r)||notOffered(r)||C.oneSided(r)||!!r.extra);" in js
    assert "disabled>${failedView?'Info':add[0]}</button>" in js


def test_dota_cold_row_names_past_results_only_when_its_card_has_them(monkeypatch):
    import workspace_dota as d
    monkeypatch.setattr(d._TL, "cold", True, raising=False)

    def row(oid):
        return {"market": {"stat": "kills"}, "offer": {"platform": "underdog", "offer_id": oid},
                "scout": {"grade": None, "hold": None, "validation": None}, "history": {"l5": None, "l10": None, "l20": None}}
    shown, held = d._hold_cold([row("a"), row("b")], {}, {"a": [{"value": 7}]})
    assert held == {("underdog", "a"), ("underdog", "b")}
    by = {r["offer"]["offer_id"]: r["scout"]["hold"] for r in shown}
    assert by["a"] == {"short": "Research", "reason": "The current line and past results."}
    assert by["b"] == {"short": "Line only", "reason": "The app lists this line."}
    assert not any(w in json.dumps(by) for w in STATUS)


def test_st1_history_at_another_scope_never_claims_this_period():
    o, facts = _soccer()
    same = wx._record(o, dict(facts, scope=o["scope"]))
    assert same["scout"]["hold"] == {"short": "Research", "reason": "Past results at this stat and period."}
    rec = wx._record(o, facts)
    assert facts["scope"] != o["scope"]
    assert rec["scout"]["hold"] == {"short": "Research", "reason": "Past results at this stat."}
    assert "regulation time" in rec["scout"]["validation"]["detail"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
