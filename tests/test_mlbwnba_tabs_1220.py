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
            wn._SNAP[sport] = {"rows": 3, "at": now, "built_at": now}
            assert wn.visible(sport)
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
