"""A real early NBA pass can receive a later starter confirmation before the next full pass."""
import copy
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from sports import nba_lineups as feed, nba_rotation as rotation, nba_rotation_recheck as recheck, snapshots
from sports.model import fwd, fwdrec
from sports.tests import test_fwd1214 as fx, test_nba_starters_1215 as official
from sports.tests.test_fwd1214 import hist  # noqa: F401

TIP = official.TIP
CHECK = "2026-03-18T01:42:00Z"
SIGHTED = "2026-03-18T01:36:00Z"
EARLY = "2026-03-18T01:31:00Z"


def fixture(tmp_path, monkeypatch, hist, issued=EARLY):
    case = official._setup(monkeypatch, tmp_path)
    for name in ("SPORTS_NBA_ROTATION", "SPORTS_SHADOW_NMR1", "SPORTS_NBA_ROTATION_RECHECK",
                 "SPORTS_NBA_ROTATION_STARTERS"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(snapshots, "_rss_mb", lambda: 105)
    monkeypatch.setattr(fwd, "history_path", lambda: hist)
    assert official._capture(case)["written"] == 1
    db = official.job.db_path()
    fx._news(db, "nba", [], reads=("2026-03-18T01:03:00Z", SIGHTED))
    # Full forward and build paths use the same archived data, at different cutoffs.
    def run(at, name):
        last = feed.iso(feed.utc(at) + timedelta(seconds=8))
        for key, value in dict(runs=(at,), clock=(last,), board_now=last, seen="2026-03-18T01:02:00Z").items():
            monkeypatch.setitem(fx.LEAGUES["nba"], key, value)
        monkeypatch.setattr(rotation, "now_utc", lambda: last)
        return fx._world(tmp_path, monkeypatch, hist, db, "nba", name, "1")

    early = run(issued, "before")
    after = run(CHECK, "after")
    src = early["dir"] / "model" / "nba-rotation.json"
    sealed = src.read_bytes()
    latest = json.loads((after["dir"] / "model" / "nba-rotation.json").read_bytes())["rows"]
    control = json.loads(sealed)["rows"]
    expected = {(r[2], r[3], r[4]): r[7] for r in latest.values()}
    assert len(control) == len(latest) == 6
    assert {r[7]["role"] for r in control.values()} == {"recent"}
    assert sum(r[7]["role"] == "starter" for r in latest.values()) == 4
    forecasts = json.loads(early["files"]["nba/forecasts.json"])["forecasts"]
    for f in forecasts.values():
        if "rotation" in f:
            f["projection_mean"] = f.pop("rotation")["control"]
    home, away = next(iter(control.values()))[9]
    event = SimpleNamespace(event_id=fx.EVN, league="nba", known_at=fx.KN, status="scheduled",
                            start_utc=fx.STARTN, home_team_id=home, away_team_id=away)
    def replay(at=CHECK, wall=CHECK):
        case.stamp[0] = feed.utc(wall)
        rows = copy.deepcopy(forecasts)
        n = rotation.attach(rows, {fx.EVN: (None, event)}, at, src=src)
        assert src.read_bytes() == sealed
        assert n == sum("rotation" in f for f in rows.values())
        for key, f in rows.items():
            base = forecasts[key]
            raw = {k: v for k, v in f.items() if k != "rotation"}
            raw["projection_mean"] = base["projection_mean"]
            assert raw == base
            if "rotation" in f:
                assert f["rotation"]["control"] == base["projection_mean"]
        return [(f, expected[(f["player_id"], f["stat"], f["line"])]) for f in rows.values() if "rotation" in f]
    return replay, db, event


@pytest.mark.parametrize("issued", [EARLY, "2026-03-18T01:09:00Z"])
def test_new_starter_matches_full_pass_on_both_sides_of_thirty_minutes(tmp_path, monkeypatch, hist, issued):
    replay, db, event = fixture(tmp_path, monkeypatch, hist, issued)
    calls = []
    read = fwdrec.read_availability

    def count(con, league, at, eid, start, ids, checked):
        assert con.in_transaction
        calls.append((league, eid, start, tuple(sorted(ids)), checked))
        return read(con, league, at, eid, start, ids, checked)

    monkeypatch.setattr(fwdrec, "read_availability", count)
    got = replay()
    assert len(got) == 6
    assert len(calls) == len(set(calls)) == 1
    for f, expected in got:
        point = f["rotation"]
        assert all(point[k] == v for k, v in expected.items())
        assert f["projection_mean"] == expected["mean"]
        if expected["role"] == "starter":
            assert point["at"] == CHECK and point["original_at"] == issued
            assert point["report_at"] == SIGHTED
            assert point["starter_at"] == feed.iso(official.SEEN)
        else:
            assert point["role"] == "recent" and "starter_at" not in point
            assert point["at"] == (issued if issued == EARLY else CHECK)

    # The next build sees a new injury. No cached teammate state or new role survives it.
    fx._news(db, "nba", [(fx.VASSELL, "injury", "league:nba", "", "2026-03-18T01:41:00Z", fx.OUT)])
    changed = replay()
    assert len(calls) > 1
    assert len(changed) == (6 if issued == EARLY else 0)
    assert all(row["rotation"]["role"] == "recent" for row, _ in changed)


def test_no_future_stale_withdrawn_moved_or_disabled_starters(tmp_path, monkeypatch, hist):
    replay, db, event = fixture(tmp_path, monkeypatch, hist)
    def no_update(*args):
        rows = replay(*args)
        assert len(rows) == 6
        assert all(row["rotation"]["role"] == "recent" and row["rotation"]["at"] == EARLY for row, _ in rows)

    no_update("2026-03-18T01:34:59Z")
    no_update(CHECK, fx.STARTN)
    no_update(CHECK, "2026-03-18T01:58:01Z")
    for flag in ("SPORTS_NBA_ROTATION_STARTERS", "SPORTS_NBA_ROTATION_RECHECK", "SPORTS_NBA_STARTERS_1215"):
        with monkeypatch.context() as ctx:
            ctx.setenv(flag, "0")
            no_update()
    with monkeypatch.context() as ctx:
        ctx.setattr(recheck, "BUDGET_S", 0)
        no_update()
    with monkeypatch.context() as ctx:
        def broken(*args):
            raise ValueError("malformed archived lineup")

        ctx.setattr(official.adapter, "_snapshot", broken)
        ctx.setattr(fwd, "open_history", lambda: pytest.fail("no lineup should avoid any box score read"))
        no_update()
    with monkeypatch.context() as ctx:
        ctx.setattr(snapshots, "_rss_mb", lambda: 400)
        no_update()
    with monkeypatch.context() as ctx:
        ctx.setattr(event, "start_utc", "2026-03-18T02:01:00Z")
        assert not replay()
    # A newer withdrawal has priority over earlier positive evidence.
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO news (sport,league,kind,scope,subject,event,observed_at,start_at,source,"
                    "content_hash,payload,version) SELECT sport,league,kind,scope,subject,event,?,start_at,source,"
                    "'withdrawal',?,version FROM news WHERE kind=?",
                    ("2026-03-18T01:40:00Z", json.dumps({"withdrawn": True}), feed.KIND))
    no_update()
