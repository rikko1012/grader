from contextlib import closing
from types import SimpleNamespace
import sqlite3
import pytest
from forecast_feedback import opponents as h
from lol.center import opponent_trials as lc

OLDER = "2026-01-01T00:00:00Z"
VERIFIED = "2026-01-01T06:00:00Z"
AT = "2026-02-01T03:04:05Z"
START = "2026-02-01T15:30:00Z"
END = "2026-02-01T20:30:00Z"
LATER = "2026-02-02T00:00:00Z"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.delenv(h.CONTROL, raising=False)
    monkeypatch.delenv("SCOUT_SETTLED_FEEDBACK", raising=False)


def test_lol_scoreboard_revisions_and_maps(tmp_path, monkeypatch):
    f = dict(
        platform="prizepicks",
        stat="kills_assists",
        scope="12",
        tid="1",
        opp_tid="2",
        pid="3",
        sid="9",
        model_version="m",
        fit_sha="a1",
        market_key="x",
        line=11.5,
        odds_type="standard",
        sides={"higher": {"offered": True}, "lower": {"offered": True}},
        series_start=START,
        **{"lambda": 12.5},
    )
    g = dict(
        match_key="8",
        player_id="3",
        opponent_id="2",
        team_id="1",
        game_number=1,
        played_at=OLDER,
        kills=3,
        assists=2,
    )
    a = [g, dict(g, game_number=2, assists=5)]
    assert lc._row(AT, f, a)[9:11] == (1, 13)
    boosted = dict(f, model_version="lpf-1")
    assert lc._row(AT, boosted, a) is None
    ca = lc._row(AT, dict(boosted, inputs={"lpf1": {"version": "lpf-1", "artifact": "a"}}), a)
    cb = lc._row(AT, dict(boosted, inputs={"lpf1": {"version": "lpf-1", "artifact": "b"}}), a)
    assert ca[0] != cb[0] and ca[3] != cb[3]
    assert lc._row(AT, f, a + [g])[9] == 0
    assert lc._row(AT, f, a[:1])[9] == 0
    assert lc._row(AT, dict(f, sides={"higher": {"offered": True}}), a) is None
    assert lc._row(AT, dict(f, odds_type="demon"), a) is None
    now = [AT]
    orig = h.write
    monkeypatch.setattr(h, "write", lambda *a, **kw: orig(*a, clock=lambda: h.ts(now[0]), **kw))
    hist = SimpleNamespace(by_player={"3": a})
    with closing(sqlite3.connect(tmp_path / "lol.db")) as c:
        c.execute(
            "CREATE TABLE lol_settlements(id INTEGER PRIMARY KEY,unit_key,sid,pid,stat,scope,status,actual,settled_at)"
        )
        assert lc.observe(c, hist, [(AT, f)])["saved"] == 1
        now[0] = END
        c.execute(
            "INSERT INTO lol_settlements VALUES(1,'prizepicks|x|11.5','9','3','kills_assists','maps_1_2','graded',14,?)",
            (END,),
        )
        assert lc.observe(c, hist, [])["revisions"] == 1
        assert list(h.rows(tmp_path / h.FILE))[0]["actual"] == 14
        assert lc.observe(c, hist, []) == {}
        now[0] = LATER
        c.execute(
            "INSERT INTO lol_settlements VALUES(2,'prizepicks|x|11.5','9','3','kills_assists','maps_1_2','rule_unverified',NULL,?)",
            (LATER,),
        )
        assert lc.observe(c, hist, [])["revisions"] == 1
        assert list(h.rows(tmp_path / h.FILE))[0]["actual"] is None
