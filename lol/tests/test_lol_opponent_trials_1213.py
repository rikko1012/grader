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
    for v in ("lpf-2", "lpf-3"):
        assert lc._row(AT, dict(f, model_version=v), a) is None
        assert lc._row(AT, dict(f, model_version=v, inputs={"lpf1": {"version": v, "artifact": "a"}}), a) is not None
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
    # Separate event time and elapsed time. The slow-IO/partial cursor path
    # is exercised with an exhausted budget in its own test below.
    tick = SimpleNamespace(monotonic=lambda: 0.0)
    monkeypatch.setattr(lc, "time", tick)
    monkeypatch.setattr(lc.trial, "time", tick)

    def clock():
        return h.ts(now[0])

    hist = SimpleNamespace(by_player={"3": a})
    with closing(sqlite3.connect(tmp_path / "lol.db")) as c:
        c.execute(
            "CREATE TABLE lol_settlements(id INTEGER PRIMARY KEY,unit_key,sid,pid,stat,scope,status,actual,settled_at)"
        )
        # A process stopped while setting up the schema can leave an empty file.
        (tmp_path / h.FILE).touch()
        assert not h.due(tmp_path, "dota", clock())
        saved = lc.observe(c, hist, [(AT, f)], clock=clock)
        assert saved["saved"] == 1, saved
        now[0] = END
        c.execute(
            "INSERT INTO lol_settlements VALUES(1,'prizepicks|x|11.5','9','3','kills_assists','maps_1_2','graded',14,?)",
            (END,),
        )
        assert lc.observe(c, hist, [], clock=clock)["revisions"] == 1
        assert list(h.rows(tmp_path / h.FILE))[0]["actual"] == 14
        assert lc.observe(c, hist, [], clock=clock) == {}
        now[0] = LATER
        c.execute(
            "INSERT INTO lol_settlements VALUES(2,'prizepicks|x|11.5','9','3','kills_assists','maps_1_2','rule_unverified',NULL,?)",
            (LATER,),
        )
        assert lc.observe(c, hist, [], clock=clock)["revisions"] == 1
        assert list(h.rows(tmp_path / h.FILE))[0]["actual"] is None


def test_roll_back_all_first_run_tables_on_setup_failure(tmp_path, monkeypatch):
    # SQLite commits each bare DDL separately. A failed first write used to
    # leave a file that other workers assumed already contained cursor tables.
    def fail(db):
        db.execute("CREATE TABLE incomplete(id INTEGER)")
        raise sqlite3.OperationalError("fault during schema setup")

    with monkeypatch.context() as m:
        m.setattr(h, "_schema", fail)
        assert h.write(tmp_path, [("unused",)]) == {"error": "OperationalError"}
    with closing(sqlite3.connect(tmp_path / h.FILE)) as c:
        assert c.execute("SELECT name FROM sqlite_master WHERE name='incomplete'").fetchone() is None


def test_budget_exhaustion_must_retry_same_cursor(tmp_path):
    p = h.forecast(
        sport="lol",
        platform="prizepicks",
        stat="kills_assists",
        period="maps1_2",
        event="e",
        player="p",
        version="m",
        ref=("a", "b"),
        line=3.5,
        base=3.7,
        made=AT,
        start=START,
        meetings=h.sample("e", "team", [], AT),
    )
    out = h.write(tmp_path, [p], cursor=("lol", 1), clock=lambda: h.ts(AT), budget=0)
    assert out["partial"] and out["saved"] == 0
    with closing(sqlite3.connect(tmp_path / h.FILE)) as c:
        assert c.execute("SELECT * FROM cursors").fetchone() is None
    ok = h.write(tmp_path, [p], cursor=("lol", 1), clock=lambda: h.ts(AT), budget=3)
    assert ok["saved"] == 1
    r = h.resolved("lol", ("a", "b"), 4, END)
    skip = h.write(tmp_path, outcomes=[r], cursor=("lol", 2), clock=lambda: h.ts(LATER), budget=0)
    assert skip["partial"] and skip["revisions"] == 0
    with closing(sqlite3.connect(tmp_path / h.FILE)) as c:
        assert c.execute("SELECT pos FROM cursors WHERE k='lol'").fetchone() == (1,)
    assert (
        h.write(tmp_path, outcomes=[r], cursor=("lol", 2), clock=lambda: h.ts(LATER), budget=3)["revisions"]
        == 1
    )
    assert list(h.rows(tmp_path / h.FILE))[0]["actual"] == 4
