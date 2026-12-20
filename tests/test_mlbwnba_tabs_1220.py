"""mw-1220 (mlb-wnba-1220): the MLB / WNBA member tabs stay hidden until lines post, and member publishing stays its own switch
(SCOUT_NEWSPORT_MEMBER_<SPORT>; SPORTS_MLB / SPORTS_WNBA never publish a sport). Web side only: imports no sports module."""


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
