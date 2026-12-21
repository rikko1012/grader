"""NBA and men's college basketball only. Live expected totals, frozen probability receipts."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from sports import nba_rotation as nba
from sports.new_sports import cbb_rotation as college, member, shadow, store, workload
from sports.tests import test_fwd1214 as nba_fx
from sports.tests import test_new_sports_member_1211 as board
from sports.tests import test_new_sports_shadow_1211 as college_fx
from sports.tests.test_fwd1214 import hist, news_nba  # noqa: F401


def test_real_hoops_worker(tmp_path, monkeypatch, hist, news_nba):
    monkeypatch.setattr(nba, "now_utc", lambda: "2026-03-17T20:46:00Z")
    monkeypatch.setenv("SPORTS_NBA_ROTATION", "1")
    run = nba_fx._world(tmp_path, monkeypatch, hist, news_nba, "nba", "basketball", "1")
    data = json.loads((run["dir"] / "model" / "nba-rotation.json").read_bytes())
    assert run["res"][0]["rotation"]["rows"] > 0
    assert run["res"][1]["rotation"]["rows"] == len(data["rows"]) >= 3
    assert data["as_of"] == nba_fx.ATN2
    forecasts = json.loads(run["files"]["nba/forecasts.json"])["forecasts"]
    sealed, _ = nba_fx._rows(run["shadow"], "nmr1")
    found = {key: f for key, f in forecasts.items() if "rotation" in f}
    assert found
    for key, f in found.items():
        row = next(r for r, _ in reversed(sealed) if r["offer_record_id"] == f["offer_record_id"])
        assert key == row["baseline_forecast_id"]
        assert row["candidate"] == pytest.approx(f["projection_mean"], abs=1e-6)
        assert row["baseline"] == f["rotation"]["control"]
        assert row["candidate_version"] == f["rotation"]["model"]
        assert row["raw_baseline_push"] == f["p_push"]
        assert f["model_version"] == "sm-1"
    monkeypatch.setenv("SPORTS_NBA_ROTATION", "0")
    old = nba_fx._world(tmp_path, monkeypatch, hist, news_nba, "nba", "control", "1")
    assert old["fcs"] == run["fcs"] and old["inputs"] == run["inputs"]
    assert not (old["dir"] / "model" / "nba-rotation.json").exists()
    doc = json.loads(run["files"]["nba/board.json"])
    linked = {q["f"] for m in doc["markets"] for q in m["q"] if q.get("f") in found}
    assert linked
    for fid in linked:
        compact = doc["fc"][fid]
        assert compact["mu"] == found[fid]["projection_mean"]
        assert compact["rotation"] == found[fid]["rotation"]
    original = json.loads(old["files"]["nba/forecasts.json"])["forecasts"]
    assert original.keys() == forecasts.keys()
    for fid in original:
        source = dict(forecasts[fid])
        if "rotation" in source:
            source["projection_mean"] = source.pop("rotation")["control"]
        assert source == original[fid]


def college_world(root, *, tags=True):
    board.clock()
    now, sport = board.NOW, "cbb"
    start = now + timedelta(hours=26)
    books = [college_fx.offer(oid=str(index), stat=stat, sport=sport, start=start,
                              observed_at=board.iso(now - timedelta(seconds=20)))
             for index, stat in enumerate((*college.STATS, "rebounds"))]
    college_fx.build(root, books, at=now, start=start, sport=sport)
    games = []
    for player in ["p1"] + [f"q{j}" for j in range(13)]:
        for i in range(12):
            g = college_fx.game(player, i, pts=20 if i < 4 else 11, sport=sport,
                                start=now-timedelta(days=2*i+1))
            g["stats"].update(fouls=5 if i == 2 else 1, min=28 if i < 4 else 19)
            if tags:
                g["context"]["starter"] = i < 5
            games.append(g)
    store.append(root / sport / "history.db", games)
    # Deterministic fixture generation inside the full suite. The worker's
    # real process memory limit is checked in the isolated worker suite.
    out = shadow.run(root, env={shadow.ENV_FLAG: "1"}, rss=lambda: 1.0)
    assert out["capture"].get("inserted:ok") == len(books), out["capture"]
    board.source_ok(root, sport)
    return college_fx.receipts(root)


def test_cbb_complete_receipt(tmp_path):
    receipts = college_world(tmp_path)
    on = member.build(tmp_path, "cbb", env=board.on("cbb"))
    off = member.build(tmp_path, "cbb", env=dict(board.on("cbb"), SPORTS_CBB_ROTATION="0"))
    assert on["counts"]["rows"] == off["counts"]["rows"] == 5
    assert on["counts"].get("rotation") == 4, on["counts"]
    for row, old in zip(on["rows"], off["rows"]):
        assert row["forecast"] == old["forecast"]
        assert row["policy"] == old["policy"]
        assert "rotation" not in old
        stat = row["offer"]["stat"]
        if stat not in college.STATS:
            assert "rotation" not in row
            continue
        receipt = next(r for r in receipts if r["market"] == stat)
        rows = store.history(tmp_path / "cbb" / "history.db", "cbb", receipt["player_id"],
                             500, as_of=receipt["forecast_at"])
        expected = workload.candidate(receipt, rows)
        assert row["rotation"]["mean"] == expected["candidate"] != receipt["projection"]
        assert row["rotation"]["minutes"] == expected["evidence"]["minutes"]
        assert row["rotation"]["five_fouls"] == 1
        assert row["rotation"]["games"] == 12
        assert not row["policy"]["slip_ok"] and row["policy"]["stake_units"] == 0


def test_cbb_missing_roles_leaves_estimate(tmp_path):
    college_world(tmp_path, tags=False)
    doc = member.build(tmp_path, "cbb", env=board.on("cbb"))
    assert doc["counts"]["rows_joined"] == 5
    assert all("rotation" not in r for r in doc["rows"])


def test_college_rotation_limits_cold_history_to_the_receipt(tmp_path, monkeypatch):
    receipts = college_world(tmp_path)
    player = receipts[0]["player_id"]
    # Additional old games stay in the database and must not be decoded.
    store.append(tmp_path / "cbb" / "history.db", [
        college_fx.game("p1", j, pts=34, sport="cbb", start=board.NOW - timedelta(days=2*j+1))
        for j in range(20, 75)])
    original = store.history
    queries = []

    def observe(path, sport, pid, *args, **kwargs):
        result = original(path, sport, pid, *args, **kwargs)
        if pid == player and kwargs.get("_cbb_events"):
            queries.append((len(result), set(kwargs["_cbb_events"])))
        return result

    monkeypatch.setattr(store, "history", observe)
    doc = member.build(tmp_path, "cbb", env=board.on("cbb"))
    assert doc["counts"]["rotation"] == 4
    assert queries == [(12, {g["event_id"] for g in receipts[0]["inputs"]})]
    assert doc["counts"]["rotation_games_read"] == 12
    assert doc["counts"]["rotation_history_reads"] == 1


def test_college_inputs_rank_imports_and_corrections_before_selecting(tmp_path):
    from contextlib import closing
    path = tmp_path / "cbb" / "history.db"
    now = board.NOW
    early = college_fx.game("p1", 0, pts=5, sport="cbb", start=now-timedelta(days=4))
    early.update(observed_at=board.iso(now-timedelta(days=2)), known_at=board.iso(now-timedelta(days=2)))
    new = dict(early, stats=dict(early["stats"], pts=24), observed_at=board.iso(now-timedelta(days=1)),
               known_at=board.iso(now-timedelta(days=1)))
    other = dict(early, event_id="cbb:other")
    store.append(path, [early, new, other])
    with closing(store.open_store(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE event=? "
                    "ORDER BY observed DESC LIMIT 1", ((now+timedelta(hours=1)).isoformat(), early["event_id"]))
    with store.history_batch() as lookup:
        for delta, expected in [(0,5), (2,24)]:
            at = board.iso(now+timedelta(hours=delta))
            args = (path, "cbb", early["player_id"], 40)
            inputs = lookup(*args, as_of=at, _cbb_events=(early["event_id"],))
            assert [r for r in lookup(*args, as_of=at) if r["event_id"] == early["event_id"]] == inputs
            assert len(inputs) == 1 and inputs[0]["stats"]["pts"] == expected


def test_cbb_event_filter_never_promotes_a_game_past_the_original_cap(tmp_path):
    path = tmp_path / "cbb" / "history.db"
    games = [college_fx.game("p1", j, pts=5, sport="cbb", start=board.NOW-timedelta(days=j+1))
             for j in range(501)]
    store.append(path, games)
    pid, oldest = games[0]["player_id"], games[-1]["event_id"]
    with store.history_batch() as lookup:
        at = board.iso(board.NOW+timedelta(days=1))
        args = (path, "cbb", pid, 40)
        filtered = lookup(*args, as_of=at, _cbb_events=(oldest,))
        assert filtered == lookup(*args, as_of=at)
        assert len(filtered) == 40 and all(g["event_id"] != oldest for g in filtered)


@pytest.mark.parametrize("remaining,expected", [(35, 32), (4, 16), (12, 20)])
def test_cbb_slow_read_uses_only_spare_time_and_leaves_every_line(tmp_path, monkeypatch, remaining, expected):
    from contextlib import contextmanager
    path = tmp_path / "history.db"
    path.touch()
    ticks = [0.]
    monkeypatch.setattr(college, "time", SimpleNamespace(monotonic=lambda: ticks[0]))

    @contextmanager
    def batch():
        def read(*args, **kwargs):
            ticks[0] += 0.25
            return [{"_revision": r} for r in ("a", "b", "c")]
        yield read

    monkeypatch.setattr(store, "history_batch", batch)
    monkeypatch.setattr(workload, "candidate", lambda *_: {"candidate": 16, "evidence": {
        "minutes": 32, "appearances": 3, "recent_start_share": .6, "five_foul_games": 0}})
    jobs = {str(i): ("ev", "cbb:" + str(i), "points", "t", .4, ("a","b","c"), ("1","2","3"))
            for i in range(32)}
    rows = [{"forecast": {"id": fid}} for fid in jobs]
    doc = {"sport": "cbb", "rows": rows, "counts": {}}
    college.attach(path, doc, jobs, 1_000_000, remaining)
    assert doc["counts"]["rotation"] == expected
    assert len(doc["rows"]) == 32 and ticks[0] <= remaining
    assert bool(doc["counts"].get("rotation_limited")) == (expected < 32)


def test_cbb_batched_history_does_not_mix_clocks_or_reorder_offers(tmp_path, monkeypatch):
    from contextlib import contextmanager

    path = tmp_path / "history.db"
    path.touch()
    calls, scored = [], []

    @contextmanager
    def batch():
        def read(path, sport, player, limit, as_of):
            calls.append((player, as_of, limit))
            return [{"_revision": f"{player}-{as_of}-{i}"} for i in range(min(50, limit))]
        yield read

    def candidate(f, history):
        assert all(x["_revision"].startswith(f["player_id"] + "-" + f["forecast_at"]) for x in history)
        scored.append((f["player_id"], f["forecast_at"], f["market"]))
        return {"candidate": 15.25, "evidence": {"minutes": 32, "appearances": 3,
                "recent_start_share": 0.9, "five_foul_games": 0}}

    monkeypatch.setattr(store, "history_batch", batch)
    monkeypatch.setattr(workload, "candidate", candidate)
    jobs, rows = {}, []
    for at in ("early", "late"):
        for book in ("pp", "ud"):
            for i in range(14):
                player = "cbb:" + str(i)
                key = at + "-" + book + "-" + player
                ids = tuple(f"{player}-{at}-{j}" for j in (0, 1, 45 if i == 0 else 2))
                jobs[key] = ("game", player, "points", at, .4, ids)
                rows.append({"forecast": {"id": key}})
    doc = {"sport": "cbb", "rows": rows, "counts": {}}
    college.attach(path, doc, jobs, 1000000, 4)
    assert len(calls) == 30 and sum(k == 500 for _, _, k in calls) == 2
    assert len(scored) == 28 and doc["counts"]["rotation"] == 56
    assert [r["forecast"]["id"] for r in doc["rows"]] == list(jobs)
    assert all(r["rotation"]["mean"] == 15.25 for r in doc["rows"])
    rows[0]["rotation"]["mean"] = 1
    assert rows[14]["rotation"]["mean"] == 15.25


@pytest.mark.parametrize("changed", [
    "league", "model_version", "artifact_version", "forecast_id", "event_id", "player_id",
    "stat", "scope", "offer_record_id", "offer_snapshot_ids", "input_snapshot_ids", "for_revision",
    "projection_mean", "line", "sides_available", "confirmed_at",
])
def test_nba_wrong_revision_and_timing(tmp_path, monkeypatch, changed):
    at, start = nba_fx.ATN, nba_fx.STARTN
    evt = SimpleNamespace(status="scheduled", start_utc=start)
    events = {"ev": (None, evt)}
    f = {"forecast_id": "id", "event_id": "ev", "player_id": "pid", "model_version": "sm-1",
         "league": "nba", "scope": "full_game", "artifact_version": nba.BASE, "offer_record_id": "rid",
         "offer_snapshot_ids": ["rid"], "input_snapshot_ids": ["rid"], "line": 15.5, "stat": "points",
         "projection_mean": 17.4, "sides_available": ["over", "under"], "forecast_at": at}
    point = {"model": nba.MODELS[1], "minutes": 31.22, "mean": 16.39, "games": 10, "role": "starter"}
    src = tmp_path / "live.json"
    monkeypatch.setattr(nba, "now_utc", lambda: at)
    monkeypatch.setenv("SPORTS_NBA_ROTATION", "1")
    nba.publish({"id": ["rid", "ev", "pid", "points", 15.5, start, 17.4, point]}, at, dest=src)
    for clock, expected in ((at, 1), ("2026-03-17T19:59:59Z", 0), ("2026-03-17T20:30:01Z", 0)):
        assert nba.attach({"id": dict(f)}, events, clock, src=src) == expected
    wrong = dict(f)
    wrong[changed] = nba_fx.ATN2 if changed == "confirmed_at" else "wrong"
    assert nba.attach({"id": wrong}, events, at, src=src) == 0 and "rotation" not in wrong
    evt.start_utc = nba_fx.ATN2
    assert nba.attach({"id": f}, events, at, src=src) == 0
    evt.start_utc = start
    monkeypatch.setenv("SPORTS_NBA_ROTATION", "0")
    assert nba.attach({"id": f}, events, at, src=src) == 0


def test_old_or_faulty_lineups_never_mark_a_starter():
    point = {"ok": True, "box_known_at": nba_fx.KN, "mean": 15.3, "flags": [],
             "components": {"minutes": {"value": 26, "own_games": 12, "role": {
                 "basis": "pregame_lineup", "starter": True, "observed_at": nba_fx.ATN2}},
                 "teammates": {"basis": "no_absence_information"}}}
    assert nba._point(point, nba.MODELS[1], nba_fx.ATN) is None
    actual = nba._point(point, nba.MODELS[1], nba_fx.ATN2)
    assert actual["role"] == "starter" and "out" not in actual
    for flag in ("target_not_in_recent_rotation", "team_changed", "teammate_id_unmapped"):
        assert nba._point(dict(point, flags=[flag]), nba.MODELS[1], nba_fx.ATN2) is None
    assert nba._point(dict(point, mean=float("nan")), nba.MODELS[1], nba_fx.ATN2) is None


def test_cbb_failed_projection_keeps_all_joined_offers(tmp_path, monkeypatch):
    college_world(tmp_path)
    monkeypatch.setattr(workload, "candidate", lambda *args: 1/0)
    doc = member.build(tmp_path, "cbb", env=board.on("cbb"))
    assert doc["counts"]["rotation_errors"] == 4 and doc["counts"]["rows_joined"] == 5
    assert not any(r.get("rotation") for r in doc["rows"])


@pytest.mark.parametrize("old", [
    {"b": "gate", "t": "held", "v": "vg-1"},
    {"ln": "over", "gr": "Lean", "pe": False, "v": "cf-2"},
    {"ln": "over", "gr": "Lean", "pb": True, "v": "cf-2"},
])
def test_projected_minutes_cannot_release_a_hold_or_stake(monkeypatch, old):
    from sports import board_view, snapshots
    q = dict(forecast_id="f", platform="prizepicks", record_id="o", line=11.5, observed_at=nba_fx.ATN)
    row = dict(stat="points", event_id="event", key="k", player_id="pid", quotes=[q])
    f = dict(forecast_id="f", model_version="sm-1", projection_mean=14, p_over=.6, p_under=.4, p_push=0,
             rotation=dict(control=12))
    calls = []

    def check(league, stat, po, pu, mu, *a, **kw):
        calls.append(mu)
        return (dict(old) if mu == 12 else {"ln": "over", "gr": "B", "v": "cf-2"}), None

    monkeypatch.setattr(board_view, "quote_x", check)
    snapshots.guard_row("nba", row, {"f": f}, None, nba_fx.ATN)
    assert calls == [14, 12] and old.items() <= q["x"].items()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
