"""rc-1 hook end to end: forecast_league("nfl") on the packaged real 2026 history and the committed NFL artifact, with
SPORTS_NFL_ROLE_CAPTURE off and on. Every forecast record, every saved input row and the run output (apart from the
capture's own summary key) must be byte-identical; with the flag on the capture writes team / player / offer rows and a
complete heartbeat with no errors."""
import gzip
import json
import shutil
import sqlite3

import pytest

from sports import config, identity, store
from sports.contracts import Event, Membership, Player, Team
from sports.model import datasets, forward, rc1
from sports.tests import helpers as h

HIST_GZ = forward.ART_DIR / "history_ds1_2026-10-23.db.gz"
GAME, EVENT = "2026_08_ARI_DAL", "nfl:espn:401873024"
START, AT = "2026-11-01T18:00:00Z", "2026-10-30T15:00:00Z"
STATS = ("rec", "rec_yds", "rush_att", "rush_yds", "pass_yds")


@pytest.fixture(scope="module")
def hist_file(tmp_path_factory):
    if not HIST_GZ.exists():
        pytest.skip("packaged history not present")
    p = tmp_path_factory.mktemp("rc1nfl") / "history.db"
    with gzip.open(HIST_GZ, "rb") as s, open(p, "wb") as d:
        shutil.copyfileobj(s, d)
    return p


def _players(hcon, team):
    """Top 4 2026 opportunity players of a team with exactly one ESPN id."""
    rows = hcon.execute(
        "SELECT p.player_id, i.espn_id, SUM(p.targets + p.carries + p.pass_att) o FROM nfl_pg p JOIN nfl_ids i ON "
        "i.gsis_id = p.player_id WHERE p.team = ? AND p.season = 2026 AND i.espn_id IS NOT NULL AND i.espn_id != '' "
        "GROUP BY p.player_id HAVING COUNT(DISTINCT i.espn_id) = 1 ORDER BY o DESC LIMIT 4", (team,)).fetchall()
    return [(r[0], str(r[1]).split(".")[0]) for r in rows]


def _world(scon, hcon):
    g = hcon.execute("SELECT home, away FROM games WHERE game_id = ?", (GAME,)).fetchone()
    tid = {g[0]: identity.team_id("nfl", "6"), g[1]: identity.team_id("nfl", "22")}
    for abbr, t in tid.items():
        store.put(scon, Team(team_id=t, league="nfl", abbr=abbr, name=abbr, observed_at=h.T0, known_at=h.T0))
    store.put(scon, Event(event_id=EVENT, league="nfl", season=2026, season_type="regular", home_team_id=tid[g[0]],
                          away_team_id=tid[g[1]], start_utc=START, start_source="espn", status="scheduled",
                          observed_at=h.T0, known_at=h.T0))
    n = 0
    for abbr in (g[0], g[1]):
        for gsis, espn in _players(hcon, abbr):
            pid = f"nfl:player:espn:{espn}"
            store.put(scon, Player(player_id=pid, league="nfl", name=f"P{espn}", observed_at=h.T0, known_at=h.T0))
            store.put(scon, Membership(player_id=pid, team_id=tid[abbr], valid_from="2026-08-01T00:00:00Z",
                                       observed_at=h.T0, known_at=h.T0))
            for st, line in zip(STATS, (3.5, 40.5, 8.5, 30.5, 220.5)):
                n += 1
                store.put(scon, h.offer(oid=f"pp:{espn}:{st}", line=line, stat=st, source_stat=st, league="nfl",
                                        event_id=EVENT, player_id=pid, player_name=f"P{espn}", player_key=f"p{espn}",
                                        team=abbr, listed_start_utc=START, observed_at="2026-10-30T12:00:00Z"))
    return n


def _run(base, hist, monkeypatch, flag):
    data = base / ("on" if flag else "off")
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(datasets, "db_path", lambda: hist)
    if flag:
        monkeypatch.setenv(rc1.FLAG, "1")
    else:
        monkeypatch.delenv(rc1.FLAG, raising=False)
    hcon = datasets.connect(hist)
    try:
        with store.opened(data / "canonical.db") as scon:
            n = _world(scon, hcon)
            out = forward.forecast_league(scon, hcon, "nfl", AT, log=lambda *x: None)
            fcs = scon.execute("SELECT record_id, kind, payload FROM records WHERE kind = 'forecast' ORDER BY record_id"
                               ).fetchall()
            fcs = [(r[0], r[1], bytes(r[2])) for r in fcs]
    finally:
        hcon.close()
    icon = sqlite3.connect(data / "model" / "forecasts.db")
    inputs = icon.execute("SELECT forecast_id, model_version, league, market, offer_record_id, artifact_sha, forecast_at, "
                          "row_json, market_json, pmf_lo, pmf_json, policy_json FROM inputs ORDER BY forecast_id").fetchall()
    icon.close()
    return n, out, fcs, inputs, data


def test_nfl_forecast_league_identical_with_capture_on(tmp_path, monkeypatch, hist_file):
    hist = tmp_path / "history.db"
    shutil.copyfile(hist_file, hist)
    n, off, fcs_off, in_off, d_off = _run(tmp_path, hist, monkeypatch, False)
    n2, on, fcs_on, in_on, d_on = _run(tmp_path, hist, monkeypatch, True)
    assert n == n2 and n >= 20
    assert off["written"].get("sm-1", 0) >= 10, off
    assert fcs_on == fcs_off and len(fcs_off) >= 10                 # every forecast record byte-identical
    assert in_on == in_off                                         # every saved input row identical
    assert "capture_rc1" not in off and not (d_off / "model" / "role_capture.db").exists()
    cap = on.pop("capture_rc1")
    assert {k: v for k, v in on.items()} == {k: v for k, v in off.items()}
    assert cap["complete"] is True and not cap["errors"], cap
    assert cap["offers_seen"] == off["written"]["sm-1"] and cap["written_offers"] == cap["offers_seen"]
    assert cap["inserted"]["offer"] == cap["offers_seen"] and cap["inserted"]["team"] == 2
    assert cap["inserted"]["player"] >= 4
    offs = rc1.export("offer", 0, 5000, path=d_on / "model" / "role_capture.db")
    assert {o["payload"]["model_version"] for o in offs} == {"sm-1"}
    assert all(o["payload"]["artifact_version"].startswith("sm-1:") for o in offs)
    teams = rc1.export("team", 0, 10, path=d_on / "model" / "role_capture.db")
    assert all(t["payload"]["games"] and all(g["known_at"] <= AT for g in t["payload"]["games"]) for t in teams)
    runs = rc1.export("runs", 0, 10, path=d_on / "model" / "role_capture.db")
    assert len(runs) == 1 and runs[0]["summary"]["complete"] is True and runs[0]["written_at"] >= AT
    # the admin run summary carries the capture only when the flag is on
    from sports.model import fwd
    base = {"started_at": "x", "artifacts": {}, "history": {}, "training": {}}
    assert "rc1_capture" not in fwd._summary(dict(base, leagues={"nfl": off}))
    assert fwd._summary(dict(base, leagues={"nfl": dict(on, capture_rc1=cap)}))["rc1_capture"] == cap


def test_capture_recorder_failure_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv(rc1.FLAG, "1")

    def boom(*a, **k):
        raise RuntimeError("cannot build")
    monkeypatch.setattr(rc1, "Recorder", boom)
    rec = forward._rc1_recorder("nfl", None, AT)
    rec.add(object(), "rid", object(), {}, START)
    out = rec.close()
    assert out["complete"] is False and out["errors"] == {"recorder": 1} and "cannot build" in out["error_samples"][0]
    monkeypatch.delenv(rc1.FLAG)
    assert forward._rc1_recorder("nfl", None, AT) is None
