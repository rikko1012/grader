"""NBA and men's college basketball only. Live expected totals, frozen probability receipts."""
import copy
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
    import workspace_sports as ws
    doc = json.loads(run["files"]["nba/board.json"])
    for market in doc["markets"]:
        for q in market["q"]:
            compact = doc["fc"].get(q.get("f"), {})
            if not compact.get("rotation"):
                continue
            rec, x = ws.record_of("nba", doc, market, q, {})
            s = rec["scout"]
            assert s["projection"] == x["mu"] == compact["rotation"]["mean"]
            assert s["projection_model"] == compact["rotation"]["model"]
            assert s["rotation"]["minutes"] == compact["rotation"]["minutes"]
            assert not s["units"]
            if (q.get("x") or {}).get("b"):
                assert s["grade"] is None and not s["side"] and not x.get("ab_profile")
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
        import workspace_newsports as ws
        live, base = ws._record(row, "cbb"), ws._record(old, "cbb")
        assert live["scout"]["projection"] == expected["candidate"]
        assert live["scout"]["projection_model"] == college.MODEL
        assert live["scout"]["read_rev"] != base["scout"]["read_rev"]
        for key in ("grade", "side", "p_over", "p_under", "p_push", "p_side", "units"):
            assert live["scout"][key] == base["scout"][key]
        assert not live["slip_ok"]
        assert row["rotation"]["games"] == 12
        assert not row["policy"]["slip_ok"] and row["policy"]["stake_units"] == 0


def test_cbb_missing_roles_leaves_estimate(tmp_path):
    college_world(tmp_path, tags=False)
    doc = member.build(tmp_path, "cbb", env=board.on("cbb"))
    assert doc["counts"]["rows_joined"] == 5
    assert all("rotation" not in r for r in doc["rows"])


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


def test_cbb_controls_and_one_sided_lines(tmp_path, monkeypatch):
    import workspace_newsports as ws
    college_world(tmp_path)
    doc = member.build(tmp_path, "cbb", env=board.on("cbb"))
    row = next(r for r in doc["rows"] if "rotation" in r)
    r = copy.deepcopy(row)
    side = "under" if r["forecast"]["p_over"] > r["forecast"]["p_under"] else "over"
    r["offer"]["sides"] = {side: r["offer"]["sides"][side]}
    rec = ws._record(r, "cbb")
    assert rec["scout"]["side"] is None and rec["scout"]["grade"] is None and not rec["slip_ok"]
    assert rec["scout"]["projection"] == row["rotation"]["mean"]
    for lg in ("wnba", "mlb", "cfb", "nhl", "cod", "valorant"):
        other = copy.deepcopy(row)
        other["offer"]["sport"] = lg
        assert "rotation" not in ws._record(other, lg)["scout"]
    for patch in ({"minutes": 0}, {"mean": float("inf")}, {"model": "future"}, {"games": 2}):
        r = dict(row, rotation=dict(row["rotation"], **patch))
        assert ws._record(r, "cbb")["scout"]["projection"] == row["forecast"]["projection"]
    monkeypatch.setitem(ws._SNAP, "cbb", {"props": {}, "index": {
        (row["offer"]["platform"], row["row_id"]): {"rec": ws._record(row, "cbb"), "row": row}}})
    code, card = ws.line_doc(None, "cbb", row["offer"]["platform"], row["row_id"])
    assert code == 200
    assert card["forecast"]["projection"] == card["record"]["scout"]["projection"] == row["rotation"]["mean"]
    assert card["forecast"]["rotation"]["minutes"] == row["rotation"]["minutes"]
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
