"""mw-1220 (mlb-wnba-1220): the MLB / WNBA member tabs stay hidden until lines post, and member publishing stays its own switch
(SCOUT_NEWSPORT_MEMBER_<SPORT>; SPORTS_MLB / SPORTS_WNBA never publish a sport). Web side only: imports no sports module."""
import json


def test_mlb_and_wnba_tabs_hidden_until_lines_post(monkeypatch):
    import time
    import workspace_newsports as wn
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_MLB", "1")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_WNBA", "1")
    now = time.time()
    try:
        for sport in ("mlb", "wnba"):
            wn._SNAP[sport] = {"rows": 0, "at": now, "built_at": now}
            assert not wn.visible(sport)                 # switch on, snapshot fresh, no lines: no tab
            wn._SNAP[sport] = {"rows": 3, "at": now, "built_at": now, "open_until": now + 30}
            assert wn.visible(sport)
            wn._SNAP[sport]["open_until"] = now
            assert not wn.visible(sport)                 # lock beats a fresh cached count
            wn._SNAP[sport]["open_until"] = now + 30
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_MLB", "0")
        assert not wn.visible("mlb")                     # member publishing stays its own switch
    finally:
        wn.reset()


def test_a_row_with_the_mw1_chance_renders_as_model_estimate():
    """A snapshot row whose shown chance is mw-1's (forecast.shown_model) renders as the usual Model estimate: mw-1's chance,
    no letter, no stake, never a slip leg (web adapter only; the sports side writes the row)."""
    import workspace_newsports as wn
    row = {"row_id": "n-" + "a" * 24,
           "offer": {"sport": "wnba", "platform": "prizepicks", "offer_id": "o1", "event_id": "wnba:prizepicks:g", "player_id": "p",
                     "player": "Player", "team": "AAA", "opponent": "BBB", "teams": ["AAA", "BBB"], "match": "AAA @ BBB",
                     "stat": "pra", "label": "PRA", "scope": "full_game", "line": 25.5, "variant": "standard",
                     "revision": "r1", "start": "2027-06-20T23:00:00+00:00", "observed_at": "2027-06-20T15:00:00+00:00",
                     "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}}},
           "identity": {"event_id": "wnba:espn:E", "player_id": "wnba:espn:P3"},
           "forecast": {"id": "nsf-" + "b" * 32, "version": "ns-base-3", "artifact_sha256": "x", "forecast_at": "2027-06-20T14:00:00+00:00",
                        "p_over": 0.4, "p_under": 0.6, "p_push": 0.0, "projection": 24.1, "shown_model": "mw-1",
                        "base": {"p_over": 0.7, "p_under": 0.3, "p_push": 0.0, "projection": 27.0}, "sample": 10,
                        "matchup": {"opp": "BBB", "opp_factor": 0.953}},
           "policy": {"policy": "ns-gp-1", "letters": False, "letter": None, "stake_units": 0, "slip_ok": False,
                      "chosen_side": None, "chosen_p": None, "label": "Model estimate"},
           "history": {}}
    rec = wn._record(row, "wnba")
    sc = rec["scout"]
    assert sc["grade"] is None and sc["units"] is None and rec["slip_ok"] is False
    assert sc["side"] == "under" and abs(sc["p_under"] - 0.6) < 1e-9 and sc["projection"] == 24.1
    assert "hit rate" not in json.dumps(rec).lower()
    # review 5/6: the record names the model that made the shown chance, its own sample, and the matchup input
    assert sc["projection_model"] == "mw-1" and sc["matchup"] == {"opp": "BBB", "opp_factor": 0.953}
    assert sc["model_version"] == "ns-base-3"                     # the receipt join stays the receipt model
    assert "from 10 completed games" in sc["hold"]["reason"]


def test_mw1_matchup_context_rows_omit_unknown_parts():
    """The detail context lists only the matchup parts mw-1 used (no placeholder, no 0)."""
    import workspace_newsports as wn
    src = open(wn.__file__, encoding="utf-8").read()
    hunk = src[src.index("# mw-1220 (mlb-wnba-1220): the matchup that moved"):]
    hunk = hunk[:hunk.index("# /mw-1220")]
    assert '"Opposing starter"' in hunk and '"Park adjustment"' in hunk and "_num(mu.get(k)) and mu[k] > 0" in hunk
    assert 'f"vs {h}HP"' in hunk and '"Matchup research"' in hunk


def test_mw1_card_detail_lists_the_matchup_and_hand_split(monkeypatch):
    """The card detail (line_doc) executes the mw-1220 hunk on an MLB mw-1 row: the probable starter, opponent / park
    adjustment, the starter's throwing hand and the vs RHP / LHP research rows - known parts only (no L split here: none shown)."""
    import workspace_newsports as wn
    row = {"row_id": "n-" + "c" * 24,
           "offer": {"sport": "mlb", "platform": "prizepicks", "offer_id": "o2", "event_id": "mlb:prizepicks:g", "player_id": "p",
                     "player": "Hitter", "team": "NYY", "opponent": "BOS", "teams": ["NYY", "BOS"], "match": "NYY @ BOS",
                     "stat": "hits", "label": "Hits", "scope": "full_game", "line": 0.5, "variant": "standard",
                     "revision": "r2", "start": "2027-06-20T23:00:00+00:00", "observed_at": "2027-06-20T15:00:00+00:00",
                     "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}}},
           "identity": {"event_id": "mlb:mlb:900001", "player_id": "mlb:mlb:H1"},
           "forecast": {"id": "nsf-" + "c" * 32, "version": "ns-base-3", "artifact_sha256": "x",
                        "forecast_at": "2027-06-20T14:00:00+00:00", "p_over": 0.62, "p_under": 0.38, "p_push": 0.0,
                        "projection": 1.02, "shown_model": "mw-1", "sample": 40,
                        "base": {"p_over": 0.58, "p_under": 0.42, "p_push": 0.0, "projection": 0.95, "sample": 52},
                        "matchup": {"opp_factor": 1.032, "opp_sp": "mlb:mlb:605400", "opp_sp_name": "Home Starter",
                                    "opp_sp_throws": "L", "park_factor": 0.972, "home_team": "111",
                                    "split": {"R": {"games": 31, "avg": 0.968}}}},
           "policy": {"policy": "ns-gp-1", "letters": False, "letter": None, "stake_units": 0, "slip_ok": False,
                      "chosen_side": None, "chosen_p": None, "label": "Model estimate"},
           "history": {}}
    monkeypatch.setattr(wn, "_row_problem", lambda *a, **k: None)
    monkeypatch.setitem(wn._SNAP, "mlb", {"props": {}, "index": {("prizepicks", row["row_id"]): {"rec": wn._record(row, "mlb"),
                                                                                                    "row": row}}})
    code, card = wn.line_doc(None, "mlb", "prizepicks", row["row_id"])
    assert code == 200
    ctx = {c["label"]: c["value"] for c in card["context"]["rows"]}
    assert ctx["Opposing starter"] == "Home Starter" and ctx["Opposing starter throws"] == "Left"
    assert ctx["Opponent adjustment"] == "+3.2%" and ctx["Park adjustment"] == "-2.8%"
    assert ctx["vs RHP"] == "0.97 per game in 31 starts" and "vs LHP" not in ctx
    assert ctx["Forecast sample"] == "40 completed games"
    assert card["forecast"]["projection_model"] == "mw-1" and card["forecast"]["model_version"] == "ns-base-3"
    text = json.dumps(card).lower()
    assert "hit rate" not in text and " he " not in text and " his " not in text
    # a total made by the workload read names its own games; the chance keeps the base forecast's (cards audit, Dec 31, 2026)
    rec = wn._SNAP["mlb"]["index"][("prizepicks", row["row_id"])]["rec"]
    rec["scout"].update(workload_games=12, projection_model="workload")
    ctx = {c["label"]: c["value"] for c in wn.line_doc(None, "mlb", "prizepicks", row["row_id"])[1]["context"]["rows"]}
    assert rec["scout"]["p_side"] and ctx["Forecast sample"] == "12 completed games" and ctx["Chance sample"] == "40 completed games"
    rec["scout"]["workload_games"] = 40
    ctx = {c["label"]: c["value"] for c in wn.line_doc(None, "mlb", "prizepicks", row["row_id"])[1]["context"]["rows"]}
    assert ctx["Forecast sample"] == "40 completed games" and "Chance sample" not in ctx

    # PC-07: a forecast card's games carry the opponent and home / away of the stored box, and nothing where there is none
    item = wn._SNAP["mlb"]["index"][("prizepicks", row["row_id"])]
    item["row"]["history"] = {"games": [{"event_id": f"mlb:mlb:{i}", "start": f"2027-06-1{i}T23:00:00+00:00", "value": i} for i in (3, 2, 1)]}
    before = wn.line_doc(None, "mlb", "prizepicks", row["row_id"])[1]
    item["teams"] = {"mlb:mlb:3": ["139", True], "mlb:mlb:2": ["999999", None]}
    after = wn.line_doc(None, "mlb", "prizepicks", row["row_id"])[1]
    assert [(g["opponent"], g.get("home")) for g in after["history"]["series"]] == [("TB", True), ("", None), ("", None)]
    assert after["record"] == before["record"] and after["forecast"] == before["forecast"]
    import player_research
    import time
    drawn = player_research.for_line(None, after)["series"]
    assert [(g.get("opponent") or "", g.get("home")) for g in drawn] == [("TB", True), ("", None), ("", None)]
    monkeypatch.setattr(wn, "_row_problem", lambda *a, **k: None)
    logs = player_research._logs(item, "mlb", time.time())
    assert [(g.get("opponent"), g.get("home")) for g in logs] == [("TB", True), (None, None), (None, None)]
    assert wn.met({"teams": {"g": ["2132", True]}}, "g", "cbb") == {"home": True}           # a bare number is never shown as a club
    assert wn.met({"teams": {"g": ["UNCA", None]}}, "g", "cbb") == {"opponent": "UNCA"}
    assert [(g["date"], g["value"]) for g in after["history"]["series"]] == [(g["date"], g["value"]) for g in before["history"]["series"]]
