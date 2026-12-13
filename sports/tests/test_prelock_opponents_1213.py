from contextlib import closing
import sqlite3
import pytest
from forecast_feedback import opponents as h

OLDER = "2026-01-01T00:00:00Z"
VERIFIED = "2026-01-01T06:00:00Z"
AT = "2026-02-01T03:04:05Z"
START = "2026-02-01T15:30:00Z"
END = "2026-02-01T20:30:00Z"
LATER = "2026-02-02T00:00:00Z"


def example(ref="offer", sport="nhl", stat="hits", period="full_game", **other):
    p = dict(
        sport=sport,
        platform="prizepicks",
        stat=stat,
        period=period,
        event=2,
        player=44,
        version="v",
        ref=ref,
        line=8.5,
        base=7,
        made=AT,
        start=START,
        meetings=h.sample(2, 9, [(1, OLDER, VERIFIED, 18)], AT),
    )
    return h.forecast(**dict(p, **other))


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.delenv(h.CONTROL, raising=False)
    monkeypatch.delenv("SCOUT_SETTLED_FEEDBACK", raising=False)


def test_raw_support_capture_revisions_and_ready_cursor(tmp_path):
    def ts(v):
        return lambda: h.ts(v)

    p = example()
    assert p[7:11] == (7, 8, 1, 18)
    assert h.write(tmp_path, [p], clock=ts(AT), links={p[1]: ("test", "888")})["saved"] == 1
    assert h.write(tmp_path, [p, example("new", line=9)], clock=ts(AT))["saved"] == 0
    assert h.due(tmp_path, "test", h.ts(AT)) == []
    assert h.due(tmp_path, "test", h.ts(END)) == [(p[1], "888")]
    k = h.resolved("nhl", "offer", 3, END)
    assert h.write(tmp_path, outcomes=[k], clock=ts(AT))["revisions"] == 0
    path = tmp_path / h.FILE
    data = list(h.rows(path))
    assert len(data) == 1 and data[0]["line"] == 8.5 and data[0]["actual"] is None
    r = h.write(tmp_path, outcomes=[k, k], clock=ts(END), checked=[p[1]], cursor=("test", 10))
    assert r["revisions"] == 1 and r["bytes"] < h.CAP
    assert not h.due(tmp_path, "test", h.ts(END) + 599)
    assert h.due(tmp_path, "test", h.ts(END) + 600)
    assert (
        h.write(
            tmp_path,
            outcomes=[h.resolved("nhl", "offer", None, LATER), k],
            clock=ts(LATER),
            cursor=("test", 3),
        )["revisions"]
        == 1
    )
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT pos FROM cursors").fetchone() == (10,)
        assert c.execute("SELECT actual FROM results ORDER BY id").fetchall() == [(3,), (None,)]
    data = list(h.rows(path))
    assert len(data) == 1 and data[0]["actual"] is None and data[0]["base"] == 7


def test_pregame_timing_kill_switch_and_budget(tmp_path, monkeypatch):
    p = example()
    for flag in (h.CONTROL, "SCOUT_SETTLED_FEEDBACK"):
        monkeypatch.setenv(flag, "0")
        assert h.write(tmp_path, [p]) == {} and not (tmp_path / h.FILE).exists()
        monkeypatch.delenv(flag)
    assert h.write(tmp_path, [p, p], clock=lambda: h.ts(START))["late"] == 2
    assert not list(h.rows(tmp_path / h.FILE))
    r = h.write(tmp_path, [p], cursor=("trial", 22), budget=0)
    assert r["partial"] and not r["saved"]
    with closing(sqlite3.connect(tmp_path / h.FILE)) as c:
        assert c.execute("SELECT pos FROM cursors").fetchone() is None
    with pytest.raises(ValueError):
        example(start=AT)
    with pytest.raises(ValueError):
        example(line=float("nan"))
    with pytest.raises(ValueError):
        example(sport="soccer")
    x = (1, OLDER, VERIFIED, 0)
    assert h.sample(2, 99, [x], AT)[:2] == (1, 0)
    for group in ([x, x], [(2, OLDER, VERIFIED, 1)], [(1, OLDER, LATER, 2)], [(1, OLDER, OLDER, 8)]):
        with pytest.raises(ValueError):
            h.sample(2, 99, group, AT)


def test_large_history_uses_ten_most_recent_only():
    games = [(i, f"2026-01-{i:02d}T00:00:00Z", AT, i) for i in range(1, 16)]
    assert h.sample(20, "abc", games, AT)[:2] == (10, 105)


def test_reserve_or_locked_input_cannot_escape(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(h.shutil, "disk_usage", lambda path: SimpleNamespace(free=4))
    assert h.write(tmp_path, [example()]) == {"error": "reserve"}
    assert not (tmp_path / h.FILE).exists()


def test_nhl_and_valorant_match_exact_prestart_observations():
    from sports.new_sports import opponent_trials as t

    proof = dict(player_id="p", event_id="e", team_id="t", opponent_id="o", source_start=START, resolved=True)
    q = dict(fresh=True, sides={"over": {}, "under": {}}, variant="standard")
    r = dict(
        sport="nhl",
        market="hits",
        period="full_game",
        version="x",
        artifact_sha256="abc",
        status="ok",
        availability_mode="observed",
        platform="prizepicks",
        offer_id="a",
        player_id="user",
        event_id="new",
        quote=q,
        identity=proof,
        projection=7,
        line=8.5,
        forecast_at=AT,
        start_at=START,
    )
    row = dict(
        sport="nhl",
        event_id="h",
        opponent="o",
        player_id="p",
        known_at=VERIFIED,
        scope="full_game",
        start=OLDER,
        stats={"hits": 5},
        context={},
    )
    z = t.prediction(
        r, [row, row, dict(row, event_id="later", known_at=LATER), dict(row, event_id="other", opponent="b")]
    )
    assert z[9:11] == (1, 5)
    assert t.resolution(r, dict(status="loss", value=3, settled_at=END)) == (z[1], 3, h.ts(END))
    for alt in (dict(q, variant=None), dict(q, sides={"over": {}}), dict(q, fresh=False)):
        assert t.prediction(dict(r, quote=alt), [row]) is None
    v = dict(r, sport="valorant", market="deaths", period="maps1_2")
    vals = [
        dict(
            row,
            sport="valorant",
            scope=f"map{i}",
            team="t",
            stats=dict(deaths=5 + i),
            context=dict(opponent_id="o", map_name=str(i), map_position=i),
        )
        for i in (1, 2)
    ]
    assert t.prediction(v, vals)[9:11] == (1, 13)
    assert t.prediction(v, vals[:1])[9] == 0
    vals[0]["context"]["opponent_id"] = "different"
    assert t.prediction(v, vals)[9] == 0
    assert t.resolution(v, dict(status="void", settled_at=END))[1] is None
    assert t.resolution(v, dict(status="pending")) is None
