"""rvs-1 (REGISTER.md A16): NFL rush attempts = team volume x player share, prospective sealed shadow recorder.
Point-in-time availability (observed_at), unknown is never healthy, redistribution conserves the rotation budget, a
missing input is an abstention with its reason, rows are append-only / pregame-only / sealed, and sm-1 (forecasts and
board) is byte-identical with the recorder off, on, or failing. The Dec 13 replay reports whatever the numbers are."""
import gzip
import json
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

import pregame_news as pgn
from sports import config, identity, store
from sports.contracts import Event, Membership, OfferSnapshot, Player, SideQuote, Team
from sports.model import datasets, dists, forward, fwd, rvs1

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).resolve().parent / "fixtures" / "rvs1_dec13.json"
PARAMS = rvs1.load()["params"]


# ------------------------------------------------------------------------------------------------- Dec 13 fixture
def _news_db(path, rows, reads=()):
    con = pgn.connect(path)
    for sub, kind, scope, event, at, payload in rows:
        con.execute("INSERT INTO news (sport, league, kind, scope, subject, event, observed_at, start_at, source, "
                    "content_hash, payload, version) VALUES ('sports','nfl',?,?,?,?,?,?,?,?,?,'pgn-1')",
                    (kind, scope, f"nfl:player:espn:{sub}" if ":" not in str(sub) else sub, event, at,
                     payload.pop("_start", None) if isinstance(payload, dict) else None, "test", "h", json.dumps(payload)))
    for at in reads:                                   # an unchanged report read: only last_seen_at moves
        con.execute("INSERT OR REPLACE INTO current VALUES ('sports','injury','league:nfl',?, '', 'h', 0, ?, ?)",
                    (f"read:{at}", at, at))
    con.commit()
    con.close()
    return path


@pytest.fixture(scope="module")
def dec13(tmp_path_factory):
    d = json.loads(FIX.read_text(encoding="utf-8"))
    tmp = tmp_path_factory.mktemp("rvs1_dec13")
    h = sqlite3.connect(tmp / "h.db")
    h.execute("CREATE TABLE games (league, game_id, season, start_utc, home, away, status, spread_home, total_line, "
              "odds_source, observed_at, espn_id)")
    h.execute("CREATE TABLE nfl_tg (game_id, team, opp, home, plays, carries)")
    h.execute("CREATE TABLE nfl_pg (game_id, team, player_id, espn_id, name, position, carries, offense_snaps)")
    assert all(g[1] < "2026-12-13" for g in d["games"])                   # week 14 is not in the fixture
    h.executemany("INSERT INTO games VALUES ('nfl',?,2026,?,?,?,'final',NULL,NULL,NULL,NULL,?)",
                  [(g[0], g[1], g[2], g[3], g[0]) for g in d["games"]])
    h.executemany("INSERT INTO nfl_tg VALUES (?,?,?,?,?,?)", d["nfl_tg"])
    h.executemany("INSERT INTO nfl_pg VALUES (?,?,?,?,?,?,?,NULL)", d["nfl_pg"])
    h.commit()
    news = _news_db(tmp / "pgn.db", [list(r[:5]) + [dict(r[5])] for r in d["news"]])
    return {"bx": rvs1.Boxes(h), "news": news}


CASES = {   # player: (team, opp, home, ds1 id, ESPN game, line, actual carries)
    "monangai": ("CHI", "MIA", 0, "E4608686", "401873111", 18.5, 21),
    "taylor": ("IND", None, None, "E4242335", "401873114", 18.5, 31),
    "hubbard": ("CAR", None, None, "E4241416", "401873115", 20.0, 31),
}
START13 = "2026-12-13T18:00:00Z"
OPP13 = {"IND": ("PHI", 0), "CAR": ("NO", 1)}   # Dec 13 schedule: IND @ PHI, NO @ CAR


def _replay(dec13, who, at, line=None):
    team, opp, home, pid, game, off_line, actual = CASES[who]
    if opp is None:
        opp, home = OPP13[team]
    ncon = sqlite3.connect(dec13["news"])
    try:
        r = rvs1.forecast(dec13["bx"], PARAMS, {"team": team, "opp": opp, "home": home, "player_id": pid,
                                                "start_utc": START13}, at, line,
                          lambda ids: rvs1.read_availability(ncon, at, f"nfl:espn:{game}", START13, ids))
    finally:
        ncon.close()
    if r["ok"]:
        po, pu, pp = dists.line_probs(r["pmf"], r["lo"], off_line)
        r["under"] = pu / (po + pu)
    return r


def test_dec13_schedule_in_fixture_is_only_prior_games():
    d = json.loads(FIX.read_text(encoding="utf-8"))
    assert max(g[1] for g in d["games"]) < "2026-12-13T00:00:00Z" and not d["position_unknown"]


def test_dec13_chicago_swift_out_observed_before_the_forecast(dec13):
    """Swift's Out was first observed 17:03:30Z (11:03 CT); the live forecast ran 17:22:06Z (11:22 CT)."""
    before = _replay(dec13, "monangai", "2026-12-13T17:03:29Z")           # one second before the observation
    after = _replay(dec13, "monangai", "2026-12-13T17:22:06Z")
    assert before["ok"] and after["ok"]
    assert before["components"]["share"]["availability"]["state"] == "known"
    assert before["components"]["share"]["teammates_out"] == []           # not yet observed: never used
    outs = after["components"]["share"]["teammates_out"]
    assert [o["name"] for o in outs] == ["D'Andre Swift"]
    assert outs[0]["observed_at"] == "2026-12-13T17:03:30Z" and outs[0]["ruling"] == "av_out"
    assert outs[0]["first_observed_at"] == "2026-12-13T17:03:30Z"
    assert outs[0]["source"]["kind"] == "injury" and outs[0]["source"]["archive_row"] > 0
    assert after["share_after"] > after["share_before"] == pytest.approx(before["share_after"])
    assert after["team_volume"] == pytest.approx(before["team_volume"])   # the teammate moves the share only
    m = after["components"]["mean"]
    assert m["value"] == pytest.approx(m["before_redistribution"] + m["teammate_component"])
    assert "line_missing" in after["flags"]                               # no stored pregame game line in the fixture
    # the frozen numbers of this replay (artifact 8d9dbe8c8d8ae108), reported as they are: still under the 18.5 line
    assert after["mean"] == pytest.approx(REPLAY["monangai_after"], abs=0.05)
    assert before["mean"] == pytest.approx(REPLAY["monangai_before"], abs=0.05)


def test_dec13_taylor_and_hubbard_are_not_teammate_cases(dec13):
    saved = _replay(dec13, "taylor", "2026-12-11T18:57:21Z")              # the saved sm-1 forecast's own time
    late = _replay(dec13, "taylor", "2026-12-13T17:22:06Z")
    assert saved["ok"] and saved["components"]["share"]["teammates_out"] == []      # McGowan ruled out Dec 12 17:41Z
    assert [o["name"] for o in late["components"]["share"]["teammates_out"]] == ["Seth McGowan"]
    assert late["components"]["share"]["teammates_out"][0]["observed_at"] <= "2026-12-13T17:22:06Z"
    # the deciding row is the newest re-statement (17:03Z); his ruling was FIRST observed Dec 12 17:41:50Z
    assert late["components"]["share"]["teammates_out"][0]["first_observed_at"] == "2026-12-12T17:41:50Z"
    hub = _replay(dec13, "hubbard", "2026-12-13T13:44:21Z")
    assert hub["ok"] and hub["components"]["share"]["teammates_out"] == []          # his Out teammate is a tight end
    assert saved["mean"] == pytest.approx(REPLAY["taylor_saved"], abs=0.05)
    assert late["mean"] == pytest.approx(REPLAY["taylor_late"], abs=0.05)
    assert hub["mean"] == pytest.approx(REPLAY["hubbard"], abs=0.05)
    # honest read: all three stay well below the actual 31 / 31 - team volume / game script, not a teammate
    assert late["mean"] < 31 and hub["mean"] < 31


# sm-1 said 11.43 / 15.36 / 18.87; actual 21 / 31 / 31. rvs-1 (no stored pregame game line -> line_missing):
REPLAY = {"monangai_before": 7.84, "monangai_after": 12.11, "taylor_saved": 13.22, "taylor_late": 16.59, "hubbard": 21.36}


# ----------------------------------------------------------------------------------------------------- availability
def test_stale_or_missing_report_is_unknown_never_healthy(dec13, tmp_path):
    at = "2026-12-13T17:22:06Z"
    none = rvs1.forecast(dec13["bx"], PARAMS, {"team": "CHI", "opp": "MIA", "home": 0, "player_id": "E4608686",
                                               "start_utc": START13}, at, None, None)
    assert none["ok"] and "availability_unknown" in none["flags"]
    sh = none["components"]["share"]
    assert sh["basis"] == "own_appearances_unconditional" and sh["before"] == sh["after"] == sh["own_share"]
    assert sh["redistribution"] is None and sh["teammates_out"] == []
    # a ruling observed 3 days ago and NO read since: the report is stale -> unknown, the old ruling moves nothing
    stale = _news_db(tmp_path / "stale.db", [("4259545", "injury", "league:nfl", "", "2026-12-10T12:00:00Z",
                                              {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-12-19",
                                               "espn_date": "2026-12-10T11:00Z"})])
    ncon = sqlite3.connect(stale)
    av = rvs1.read_availability(ncon, at, "nfl:espn:401873111", START13, ["4259545", "4608686"])
    assert av["state"] == "unknown" and av["why"] == "report_stale" and av["players"]["4259545"]["out"] == "av_out"
    r = rvs1.forecast(dec13["bx"], PARAMS, {"team": "CHI", "opp": "MIA", "home": 0, "player_id": "E4608686",
                                            "start_utc": START13}, at, None, lambda ids: av)
    ncon.close()
    assert r["ok"] and "availability_unknown" in r["flags"] and r["share_after"] == r["share_before"]
    assert r["components"]["share"]["teammates_out"] == []
    # the same archive with an unchanged read 20 minutes before the forecast is fresh -> the ruling counts
    fresh = _news_db(tmp_path / "fresh.db", [("4259545", "injury", "league:nfl", "", "2026-12-10T12:00:00Z",
                                              {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-12-19",
                                               "espn_date": "2026-12-10T11:00Z"})], reads=["2026-12-13T17:02:00Z"])
    ncon = sqlite3.connect(fresh)
    av2 = rvs1.read_availability(ncon, at, "nfl:espn:401873111", START13, ["4259545", "4608686"])
    ncon.close()
    assert av2["state"] == "known" and av2["players"]["4259545"]["out"] == "av_out"
    assert rvs1.read_availability(None, at, "nfl:espn:1", START13, ["1"])["state"] == "unknown"


def test_questionable_and_bare_out_are_not_rulings_and_lineup_needs_this_game(tmp_path):
    at = "2026-12-13T17:00:00Z"
    db = _news_db(tmp_path / "n.db", [
        ("1", "injury", "league:nfl", "", "2026-12-13T16:00:00Z", {"status": "Questionable", "fantasy_status": "QUESTIONABLE",
                                                                  "return_date": "2026-12-13", "espn_date": "2026-12-13T15:00Z"}),
        ("2", "injury", "league:nfl", "", "2026-12-13T16:00:00Z", {"status": "Out", "espn_date": "2026-12-13T15:00Z"}),
        ("3", "lineup", "event:nfl:77", "77", "2026-12-13T16:40:00Z", {"active": False, "_start": START13}),
        ("4", "lineup", "event:nfl:77", "77", "2026-12-13T16:40:00Z", {"active": False, "_start": "2026-12-14T18:00:00Z"}),
        ("5", "injury", "league:nfl", "", "2026-12-13T17:00:01Z", {"status": "Out", "fantasy_status": "OUT",
                                                                  "return_date": "2026-12-20", "espn_date": "2026-12-13T16:59Z"}),
    ])
    ncon = sqlite3.connect(db)
    av = rvs1.read_availability(ncon, at, "nfl:espn:77", START13, ["1", "2", "3", "4", "5"])
    ncon.close()
    p = av["players"]
    assert p["1"]["out"] is None and p["2"]["out"] is None
    assert p["3"]["out"] == "av_inactive" and p["3"]["out_observed_at"] == "2026-12-13T16:40:00Z"
    assert p["4"]["out"] is None and av["lineup_schedule_mismatch"] is True        # another scheduled start
    assert p["5"]["out"] is None and p["5"]["listed"] is False                     # observed one second after `at`
    assert av["newest_observed"] <= at


# --------------------------------------------------------------------------------------------------- redistribution
def test_redistribution_conserves_the_rotation_budget():
    rng = np.random.default_rng(1214)
    for _ in range(300):
        n = int(rng.integers(2, 6))
        rot = {f"p{i}": float(q) for i, q in enumerate(rng.uniform(0.03, 0.7, n))}
        out = {f"p{i}" for i in range(1, n) if rng.random() < 0.4}
        wo = (int(rng.integers(0, 4)), float(rng.uniform(0.1, 0.9)))
        al = rvs1.allocate(rot, float(rng.uniform(0.5, 0.95)), "p0", out, PARAMS, wo if wo[0] else (0, None))
        assert sum(al["after"].values()) + al["unassigned"] == pytest.approx(al["budget"], abs=1e-9)
        assert al["unassigned"] >= -1e-12 and set(al["after"]) == set(rot) - out
        assert all(0 <= v <= PARAMS["cap"] + 1e-12 for v in al["after"].values())
        assert sum(al["present"].values()) <= max(al["budget"], 0) + 1e-9
        if not out:
            assert al["after"] == pytest.approx(al["present"]) and al["vacated"] == 0
        elif not wo[0]:
            assert al["after"]["p0"] >= al["present"]["p0"] - 1e-12        # a teammate out never lowers the share
    # shares that sum above the team's RB budget (different game sets) are scaled to it: no 106.6%
    al = rvs1.allocate({"a": 0.6, "b": 0.5}, 0.8, "a", set(), PARAMS)
    assert sum(al["present"].values()) == pytest.approx(0.8)


# --------------------------------------------------------------------------------------------- missing inputs, PMF
def test_missing_inputs_abstain_with_a_reason_and_never_a_made_up_value(dec13):
    bx = dec13["bx"]
    row = {"team": "CHI", "opp": "MIA", "home": 0, "start_utc": START13}
    at = "2026-12-13T17:22:06Z"
    assert rvs1.forecast(bx, PARAMS, dict(row, player_id="E4431611"), at)["reason"] == "not_a_back"       # the QB
    assert rvs1.forecast(bx, PARAMS, dict(row, player_id="nobody"), at)["reason"] == "player_history_short"
    assert rvs1.forecast(bx, PARAMS, dict(row, player_id="E4608686", opp="ZZZ"), at)["reason"] == "opponent_history_short"
    early = rvs1.forecast(bx, PARAMS, dict(row, player_id="E4608686", start_utc="2026-09-14T17:00:00Z"),
                          "2026-09-14T12:00:00Z")
    assert early["ok"] is False and early["reason"] in ("team_window_short", "player_history_short")
    for r in (early,):
        assert "pmf" not in r and "mean" not in r
    out = rvs1.forecast(bx, PARAMS, dict(row, player_id="E4259545"), at,
                        avail_fn=lambda ids: {"state": "known", "players": {"4259545": {"out": "av_out"}},
                                              "newest_observed": at, "report_read_at": at})
    assert out["ok"] is False and out["reason"] == "target_ruled_out"
    # a missing game line is a flag and its own coefficients, and a present line changes the volume
    a = rvs1.forecast(bx, PARAMS, dict(row, player_id="E4608686"), at)
    b = rvs1.forecast(bx, PARAMS, dict(row, player_id="E4608686"), at, {"team_spread": -16.5, "implied_total": 28.0})
    assert "line_missing" in a["flags"] and "line_missing" not in b["flags"]
    assert a["components"]["team_volume"]["team_spread"] is None and a["team_volume"] != b["team_volume"]
    assert b["components"]["team_volume"]["game_script_effect"] == pytest.approx(
        b["team_volume"] - b["components"]["team_volume"]["without_game_script"])


def test_pmf_is_on_the_sm1_grid_and_smooth_in_the_mean():
    lo, ks = dists.grid("rush_att")
    p, lo2, _ = rvs1.pmf_of(15.238, PARAMS["alpha"])
    assert lo2 == lo and len(p) == len(ks) and abs(p.sum() - 1) < 1e-12 and (p >= 0).all()
    under = [dists.line_probs(rvs1.pmf_of(m, PARAMS["alpha"])[0], lo, 18.5)[1] for m in np.arange(10, 22, 0.01)]
    assert all(x >= y for x, y in zip(under, under[1:]))                  # more carries never raises the Under


def test_artifact_is_frozen_and_tamper_refuses(tmp_path):
    a = json.loads(rvs1.ARTIFACT.read_text(encoding="utf-8"))
    assert a["sha"] == "8d9dbe8c8d8ae108" and a["cutoff"] == "2026-10-23T00:00:00Z"
    assert "prop line is never an input" in a["source"]
    a["params"]["rho"] += 0.01
    (tmp_path / "x.json").write_text(json.dumps(a))
    assert rvs1.load(tmp_path / "x.json") is None and rvs1.load(tmp_path / "none.json") is None
    assert rvs1.digest(json.loads((Path(rvs1.__file__).parent / "artifacts" / "rvs1_nfl.json").read_text())["params"])
    # only the forward job's shadow hook imports rvs-1; no member-facing module does
    users = sorted(str(p.relative_to(ROOT / "sports")).replace("\\", "/") for p in (ROOT / "sports").rglob("*.py")
                   if "tests" not in p.parts and p.name != "rvs1.py" and "rvs1" in p.read_text(encoding="utf-8"))
    # + fwdrec.py (fr-1: queues rvs-1 rows for settlement, read-only) and rvs2.py (reuses allocate / _glm / _game_line):
    # both are shadow-only modules reached from the forward job alone
    assert users == ["model/forward.py", "model/fwd.py", "model/fwdrec.py", "model/rvs2.py"]


# ------------------------------------------------------------------------------------------ forward job (packaged ds-1)
EV, GAME, START = "nfl:espn:401873036", "2026_08_CHI_SEA", "2026-11-03T01:15:00Z"
AT, AT2, K = "2026-11-02T20:00:00Z", "2026-11-02T20:45:00Z", "2026-10-24T00:00:00Z"
PLAYERS = (("4259545", "D'Andre Swift", "3", 15.5, "prizepicks"), ("4608686", "Kyle Monangai", "3", 9.5, "prizepicks"),
           ("4431611", "Caleb Williams", "3", 4.5, "prizepicks"), ("4887558", "Emanuel Wilson", "26", 14.5, "underdog"))


@pytest.fixture(scope="module")
def hist(tmp_path_factory):
    gz = forward.ART_DIR / "history_ds1_2026-10-23.db.gz"
    if not gz.exists():
        pytest.skip("packaged history not present")
    db = tmp_path_factory.mktemp("rvs1_hist") / "h.db"
    with gzip.open(gz, "rb") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return db


@pytest.fixture(scope="module")
def news(tmp_path_factory):
    out = {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-11-08", "espn_date": "2026-11-02T19:00Z"}
    act = {"status": "Active", "espn_date": "2026-11-02T20:20Z"}
    return _news_db(tmp_path_factory.mktemp("rvs1_news") / "pgn.db", [
        ("4259545", "injury", "league:nfl", "", "2026-11-02T19:30:00Z", out),
        ("4259545", "injury", "league:nfl", "", "2026-11-02T20:30:00Z", act)])      # observed AFTER the first forecast


def _store_world(scon):
    for abbr, tid in (("CHI", "3"), ("SEA", "26")):
        store.put(scon, Team(team_id=identity.team_id("nfl", tid), league="nfl", abbr=abbr, name=abbr, observed_at=K,
                             known_at=K))
    store.put(scon, Event(event_id=EV, league="nfl", season=2026, season_type="regular",
                          home_team_id=identity.team_id("nfl", "26"), away_team_id=identity.team_id("nfl", "3"),
                          start_utc=START, start_source="espn", status="scheduled", observed_at=K, known_at=K))
    for k, (eid, name, tid, line, platform) in enumerate(PLAYERS):
        pid = identity.player_id("nfl", eid)
        store.put(scon, Player(player_id=pid, league="nfl", name=name, observed_at=K, known_at=K))
        store.put(scon, Membership(player_id=pid, team_id=identity.team_id("nfl", tid), valid_from="2026-09-01T00:00:00Z",
                                   observed_at=K, known_at=K))
        store.put(scon, OfferSnapshot(
            platform=platform, offer_id=f"{platform}:{k}", market_id=None, league="nfl", event_id=EV, event_ref="CHI @ SEA",
            player_id=pid, player_name=name, player_key=name.lower(), team="CHI", stat="rush_att",
            source_stat="Rush Attempts", scope="full_game", line=line,
            sides=(SideQuote("over", True), SideQuote("under", True)), variant="standard", promotional=False,
            availability="open", rule_version="test", listed_start_utc=START, listed_time_kind="start",
            source_updated_at=None, observed_at="2026-11-02T18:00:00Z", source_time_unknown=True,
            known_at="2026-11-02T18:00:00Z"))


def _world(tmp_path, monkeypatch, hist, news, name, flag, *, boom=None, clock=None, runs=(AT, AT2), board=True):
    from sports import snapshots
    d = tmp_path / name
    d.mkdir()
    logs = []
    art = forward.load_artifact("nfl")
    one = dict(art, markets={"rush_att": art["markets"]["rush_att"]})    # one market = one feature frame per run
    with monkeypatch.context() as m:
        m.setattr(config, "DATA_DIR", d)
        m.setattr(forward, "load_artifact", lambda sport: one)
        m.setitem(forward.SPORT_MARKETS, "nfl", ["rush_att"])
        for k in ("SPORTS_SHADOW", "SPORTS_SHADOW_NRM1", "SPORTS_SHADOW_RO1"):
            m.setenv(k, "0")                                              # rvs-1 depends on none of them
        m.setenv("SPORTS_SHADOW_RVS1", flag)
        m.setenv("SPORTS_NEWS_DB", str(news))
        m.setattr(snapshots, "now_utc", lambda: "2026-11-02T21:00:00Z")
        times = iter(clock or ["2026-11-02T20:00:07Z", "2026-11-02T20:00:08Z", "2026-11-02T20:45:07Z",
                               "2026-11-02T20:45:08Z"] + ["2026-11-02T20:59:00Z"] * 20)
        m.setattr(rvs1, "_now", lambda: next(times))
        if boom:
            m.setattr(rvs1, boom, lambda *a, **k: 1 / 0)
        hcon = datasets.connect(hist)
        res, secs = [], []
        with store.opened(d / "canonical.db") as scon:
            _store_world(scon)
            for at in runs:
                t = time.time()
                res.append(forward.forecast_league(scon, hcon, "nfl", at, log=logs.append))
                secs.append(time.time() - t)
            fcs = [tuple(r) for r in scon.execute("SELECT record_id, revision, content_hash, payload, known_at FROM "
                                                  "records WHERE kind = 'forecast' ORDER BY record_id")]
            summary = snapshots.build(scon, "nfl", now="2026-11-02T21:00:00Z") if board else None
        hcon.close()
    icon = sqlite3.connect(d / "model" / "forecasts.db")
    inputs = [tuple(r)[:-1] for r in icon.execute("SELECT * FROM inputs ORDER BY forecast_id")]
    icon.close()
    files = {}
    if board:
        files = {str(f.relative_to(d / "snapshots")).replace("\\", "/"): f.read_bytes()
                 for f in sorted((d / "snapshots").rglob("*")) if f.is_file()}
        man = json.loads(files.pop("nfl/manifest.json"))
        for k in ("build_s", "build_rss_mb", "build_stage_s"):
            man.pop(k, None)
        files["nfl/manifest.json (timing removed)"] = json.dumps(man, sort_keys=True).encode("utf-8")
        summary = {k: v for k, v in summary.items() if k not in ("build_s", "stage_s", "mem", "rss_mb", "peak_rss_mb")}
    return {"res": res, "fcs": fcs, "inputs": inputs, "files": files, "summary": summary, "logs": logs, "secs": secs,
            "shadow": d / "model" / "shadow.db"}


@pytest.fixture(scope="module")
def worlds(tmp_path_factory, hist, news):
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("rvs1_worlds")
    try:
        yield {"off": _world(tmp, mp, hist, news, "off", "0"), "on": _world(tmp, mp, hist, news, "on", "1"),
               "boom": _world(tmp, mp, hist, news, "boom", "1", boom="forecast"),
               "boom2": _world(tmp, mp, hist, news, "boom2", "1", boom="Boxes")}
    finally:
        mp.undo()


def _rows(db):
    con = sqlite3.connect(db)
    rows = [(json.loads(a), json.loads(b)) for a, b in con.execute("SELECT row_json, detail_json FROM rvs1_rows ORDER BY "
                                                                   "issued, batch_id, seq")]
    seals = con.execute("SELECT batch_id, registered, sealed, digest, n FROM rvs1_seals ORDER BY sealed").fetchall()
    con.close()
    return rows, seals


def test_flag_off_and_any_rvs1_error_leave_forecasts_and_board_byte_identical(worlds):
    off, on = worlds["off"], worlds["on"]
    assert off["res"][0]["written"].get("sm-1") == 4 and "shadow_rvs1" not in off["res"][0]
    assert not off["shadow"].exists() or not sqlite3.connect(off["shadow"]).execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'rvs1_rows'").fetchone()
    assert any(b"fc-" in v for v in off["files"].values())               # the board shows those forecasts
    assert on["res"][0]["shadow_rvs1"]["written"] >= 2, on["res"][0]["shadow_rvs1"]
    for name in ("boom", "boom2"):
        s = worlds[name]["res"][0]["shadow_rvs1"]
        assert s["errors"] >= 1 and s["written"] == 0, s
    assert worlds["boom2"]["res"][0]["shadow_rvs1"]["error"].startswith("ZeroDivisionError")
    for w in (on, worlds["boom"], worlds["boom2"]):
        assert w["fcs"] == off["fcs"]                                    # ids, revisions, payloads, times
        assert w["inputs"] == off["inputs"]
        assert w["files"] == off["files"]                                # every served board file, byte for byte
        assert w["summary"] == off["summary"]
        for a, b in zip(w["res"], off["res"]):
            for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
                assert a[k] == b[k], k


def test_recorder_rows_components_and_point_in_time_availability(worlds):
    on = worlds["on"]
    rows, seals = _rows(on["shadow"])
    first = {r["player"].rsplit(":", 1)[-1]: (r, d) for r, d in rows if r["forecast_at"] == AT}
    assert set(first) == {p[0] for p in PLAYERS}                          # every offer with an sm-1 forecast has a row
    fc_ids = {f[0] for f in on["fcs"]}
    for r, d in first.values():
        assert r["baseline_forecast_id"] in fc_ids and r["issued"] == "2026-11-02T20:00:07Z" > r["forecast_at"]
        assert r["known"] <= r["issued"] < r["start"] == START and r["baseline_at"] == AT
        assert r["version"].startswith("sm-1:") and r["candidate_version"] == "rvs-1:8d9dbe8c8d8ae108"
    swift, mon, qb, sea = (first[p[0]] for p in PLAYERS)
    assert swift[0]["candidate"] is None and swift[0]["missing"] == "target_ruled_out"
    assert qb[0]["candidate"] is None and qb[0]["missing"] == "not_a_back"
    sh = mon[1]["components"]["share"]
    assert [o["name"] for o in sh["teammates_out"]] == ["D'Andre Swift"]
    assert sh["teammates_out"][0]["observed_at"] == "2026-11-02T19:30:00Z" and sh["after"] > sh["before"]
    assert mon[1]["components"]["team_volume"]["line_missing"] is False   # nflverse line stored Oct 23, before AT
    assert len(mon[1]["pmf"]) == 51 and abs(sum(mon[1]["pmf"]) - 1) < 1e-9
    assert mon[0]["candidate"] == pytest.approx(float(np.dot(mon[1]["pmf"], np.arange(51))))
    assert sea[0]["candidate"] is not None and sea[1]["components"]["share"]["teammates_out"] == []
    # second run 20:45: the report now lists Swift Active (observed 20:30) -> new rows only where the content changed
    second = {r["player"].rsplit(":", 1)[-1]: (r, d) for r, d in rows if r["forecast_at"] == AT2}
    assert set(second) == {"4259545", "4608686"}                           # QB and the Seattle back: unchanged, not re-stored
    assert second["4259545"][0]["candidate"] is not None
    assert second["4608686"][1]["components"]["share"]["teammates_out"] == []
    assert second["4608686"][0]["candidate"] < mon[0]["candidate"]
    assert second["4608686"][0]["baseline_forecast_id"] == mon[0]["baseline_forecast_id"]   # the same live sm-1 revision
    s2 = on["res"][1]["shadow_rvs1"]
    assert s2["unchanged"] == 2 and s2["written"] == 2 and len(seals) == 2


def _contract_checks(r, registration, now):
    """The field checks of the forward review contract's seal() (re-implemented; no import from that branch)."""
    def inst(s):
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        assert t.tzinfo is not None
        return t

    def number(x):
        return type(x) in (float, int) and np.isfinite(x)
    for k in ("sport", "event", "player", "stat", "period", "platform", "offer", "revision", "version",
              "candidate_version", "protocol"):
        assert isinstance(r.get(k), str) and r[k].strip(), k
    assert "baseline_over" not in r and "candidate_over" not in r and r.get("basis") != "decisive_published"
    assert inst(registration) <= inst(r["issued"]) <= now < inst(r["start"])
    assert all(inst(r[k]) <= inst(r["issued"]) for k in ("known", "baseline_at"))
    assert number(r["line"]) and number(r["baseline"]) and "actual" not in r
    if r.get("candidate") is None:
        assert r.get("missing")
    else:
        assert number(r["candidate"]) and not r.get("missing")


def test_export_rows_pass_the_contract_checks_and_the_digest_is_reproducible(worlds, monkeypatch):
    on = worlds["on"]
    ex = rvs1.export("2026-11-01T00:00:00Z", path=on["shadow"])
    assert ex["protocol"] == rvs1.PROTOCOL and len(ex["batches"]) == 2
    ex = json.loads(json.dumps(ex, sort_keys=True, allow_nan=False))      # exactly what the CLI prints
    now = datetime.fromisoformat("2026-11-02T20:59:00+00:00")
    keys = set()
    for b in ex["batches"]:
        assert rvs1.digest({"registered": b["registered"], "sealed": b["sealed"], "forecasts": b["forecasts"]}) == b["digest"]
        assert b["count"] == len(b["forecasts"]) and b["registered"] == "2026-12-14T07:56:27Z"
        seen = set()
        for r in b["forecasts"]:
            # the registration is Dec 14 and this fixture's game is Nov 2: checked against a registration before it
            _contract_checks(r, "2026-11-01T00:00:00Z", now)
            assert r["period"] == "full_game" and r["protocol"] == rvs1.PROTOCOL and r["registration"] == rvs1.REGISTRATION
            assert r["timing_unresolved"] is True and r["actual_start"] is None
            assert r["display_at"] is None and r["display_receipt"] is None
            assert r["issued"] <= b["sealed"] < r["start"]
            assert 0 <= r["raw_baseline_push"] <= 1 and 0 < r["raw_baseline_over"] < 1
            if r["candidate"] is not None:
                assert 0 < r["raw_candidate_over"] < 1 and 0 <= r["raw_candidate_push"] <= 1
            ident = tuple(r[k] for k in ("sport", "event", "player", "stat", "period", "platform", "offer"))
            assert ident not in seen                                      # one row per offer in a batch
            seen.add(ident)
            keys.add(r["revision"])
    assert keys == {"1"}
    ex["batches"][0]["forecasts"][0]["line"] += 1                         # any edit breaks the digest
    b = ex["batches"][0]
    assert rvs1.digest({"registered": b["registered"], "sealed": b["sealed"], "forecasts": b["forecasts"]}) != b["digest"]
    assert rvs1.export("2026-11-03T00:00:00Z", path=on["shadow"])["batches"] == []
    reg = json.loads('{"id": "rvs-1-rush-att-dec14-v1", "registered": "2026-12-14T07:56:27Z"}')
    assert reg["id"] == rvs1.PROTOCOL_ID and reg["registered"] == rvs1.REGISTRATION
    monkeypatch.setattr(config, "DATA_DIR", on["shadow"].parent.parent)
    st = rvs1.status()
    assert st["rows"] == 6 and st["batches"] == 2 and st["missing"] == {"not_a_back": 1, "target_ruled_out": 1}
    cmp_ = rvs1.compare()
    assert cmp_["n"] == 4 and cmp_["with_candidate"] == 3


def test_rows_and_seals_are_append_only_and_the_seal_log_has_no_player_info(worlds):
    on = worlds["on"]
    con = sqlite3.connect(on["shadow"])
    for sql in ("UPDATE rvs1_rows SET candidate = 1", "DELETE FROM rvs1_rows", "UPDATE rvs1_seals SET digest = 'x'",
                "DELETE FROM rvs1_seals"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(sql)
    n = con.execute("SELECT COUNT(*) FROM rvs1_rows").fetchone()[0]
    seals = con.execute("SELECT batch_id, digest, n FROM rvs1_seals ORDER BY sealed").fetchall()
    con.close()
    assert n == 6 and [s[2] for s in seals] == [4, 2]
    lines = [x for x in on["logs"] if isinstance(x, dict) and "rvs1_seal" in x]
    assert [(x["rvs1_seal"], x["digest"], x["rows"]) for x in lines] == seals
    for x in lines:
        assert set(x) == {"rvs1_seal", "digest", "rows", "sealed"}
        text = json.dumps(x)
        for eid, name, *_ in PLAYERS:
            assert eid not in text and name.split()[-1] not in text and "player" not in text


def test_a_row_at_or_after_the_scheduled_start_is_not_written_or_sealed(tmp_path, monkeypatch, hist, news):
    late = _world(tmp_path, monkeypatch, hist, news, "late", "1", clock=[START] * 9, runs=(AT,), board=False)
    s = late["res"][0]["shadow_rvs1"]
    assert s["not_pregame"] == 4 and s["written"] == 0 and s["sealed_batches"] == 0 and not s["abstained"]
    rows, seals = _rows(late["shadow"])
    assert rows == [] and seals == []
    assert late["res"][0]["written"].get("sm-1") == 4                     # sm-1 unaffected
    # ready before the start, but the seal clock reads the start: rows are dropped, nothing unsealed is stored
    edge = _world(tmp_path, monkeypatch, hist, news, "edge", "1", clock=["2026-11-03T01:14:59Z", START], runs=(AT,),
                  board=False)
    assert _rows(edge["shadow"]) == ([], []) and edge["res"][0]["shadow_rvs1"]["not_pregame"] == 4


def test_added_time_is_stamped_and_small(worlds, tmp_path, monkeypatch):
    on, off = worlds["on"], worlds["off"]
    s = on["res"][0]["shadow_rvs1"]
    assert set(s["steps_s"]) == {"boxes_s", "forecast_s", "write_s"} and 0 < s["seconds"] < 5.0
    print("\nrvs-1 added seconds per forward run on the fixture (packaged ds-1, 4 offers):",
          [r["shadow_rvs1"]["seconds"] for r in on["res"]], [r["shadow_rvs1"]["steps_s"] for r in on["res"]],
          "| forecast_league seconds on:", [round(x, 2) for x in on["secs"]], "off:", [round(x, 2) for x in off["secs"]])
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)                     # the _run stamp carries it beside steps_s
    fwd._stamp_run(["nfl"], "t", True, {"nfl": 1.0}, {"nfl_rvs1": s["seconds"]})
    run = fwd.league_stamps()["_run"]
    assert set(run["steps_s"]) == {"nfl"} and run["shadow_s"] == {"nfl_rvs1": round(s["seconds"], 2)}


def test_row_cap_and_a_locked_file_are_counted_and_never_raise(tmp_path, monkeypatch, hist, news):
    monkeypatch.setenv("SPORTS_RVS1_MAX_ROWS", "5")
    w = _world(tmp_path, monkeypatch, hist, news, "cap", "1", board=False)
    a, b = (r["shadow_rvs1"] for r in w["res"])
    assert a["written"] + sum(a["abstained"].values()) == 4 and b["cap_skipped"] == 2 and b["written"] == 0
    assert len(_rows(w["shadow"])[0]) == 4 and w["res"][1]["written"] == w["res"][1]["written"]
    monkeypatch.setattr(rvs1, "db", lambda path=None: 1 / 0)
    w = _world(tmp_path, monkeypatch, hist, news, "locked", "1", runs=(AT,), board=False)
    s = w["res"][0]["shadow_rvs1"]
    assert s["errors"] == 1 and s["written"] == 0 and w["res"][0]["written"].get("sm-1") == 4
