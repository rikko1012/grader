"""ro-1 input CAPTURE (plan role_model_1204 sections 4-6, proposed A15): point-in-time pgn-1 + box inputs linked to the
exact live sm-1 revision, missing = unknown, write-time leakage check, append-only, change-only, bounded, off switch -
and ZERO effect on forecasts and the board (byte-identical with SPORTS_SHADOW_RO1 off and on)."""
import json
import sqlite3
import tracemalloc
from types import SimpleNamespace

import pytest

import pregame_news as core
from sports import config, store
from sports.model import datasets, forward, ro1

LG = "nba"
EV = "nba:espn:1"
START = "2026-02-01T00:00:00Z"
AT = "2026-01-31T21:00:00Z"
P0, P1, P2 = "nba:player:espn:0", "nba:player:espn:1", "nba:player:espn:2"


def _news(path, extra_after=True):
    """A pgn-1 archive: injury list (P1 Out, P0 Questionable), depth (P0 rank 2 behind P2 at PG), a lineup read, and
    rows observed AFTER the forecast time that must never be used."""
    con = core.connect(path)
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {(P1, ""): {"name": "P1", "status": "Out", "fantasy_status": "OUT", "type": "Knee", "return_date": "2026-02-10"},
                  (P0, ""): {"name": "P0", "status": "Day-To-Day", "fantasy_status": "GTD", "type": "Ankle"}},
                 observed_at="2026-01-31T15:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY",
                 {(P2, ""): {"team": "NY", "pos": "PG", "depth": 1, "role": "starter (PG)"},
                  (P0, ""): {"team": "NY", "pos": "PG", "depth": 2, "role": None}},
                 observed_at="2026-01-20T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {(P1, ""): {"name": "P1", "status": "Out", "fantasy_status": "OUT", "type": "Knee", "return_date": "2026-02-10"},
                  (P0, ""): {"name": "P0", "status": "Day-To-Day", "fantasy_status": "GTD", "type": "Ankle"},
                  (P2, ""): {"name": "P2", "status": "Out", "fantasy_status": "OUT", "type": "Illness", "return_date": "2026-02-10"}},
                 observed_at="2026-01-31T18:00:00Z", full=True)
    if extra_after:                                   # after AT: P0 ruled Out, lineup says P0 inactive
        core.observe(con, "sports", LG, "injury", f"league:{LG}",
                     {(P1, ""): {"name": "P1", "status": "Out", "fantasy_status": "OUT", "type": "Knee", "return_date": "2026-02-10"},
                      (P0, ""): {"name": "P0", "status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"}},
                     observed_at="2026-01-31T22:00:00Z", full=True)
        core.observe(con, "sports", LG, "lineup", f"event:{LG}:1",
                     {(P0, "1"): {"starter": False, "active": False, "did_not_play": True}},
                     observed_at="2026-01-31T23:10:00Z", start_at=START)
    con.close()
    return path


def _hist(tmp_path):
    from sports.tests.test_model import _hist as model_hist
    return model_hist(tmp_path)


def test_snapshot_is_point_in_time_and_missing_is_unknown(tmp_path):
    hcon = _hist(tmp_path)
    ncon = ro1.news_con(_news(tmp_path / "pgn.db"))
    news, box = ro1.News(ncon, LG), ro1.Box(hcon, LG)
    inputs, missing, unverified, role, reads = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NY")
    # injury as of AT = GTD, never the 22:00 Out; change-only archive: observed_at = the LAST CHANGE (15:00), not the
    # 18:00 re-read that found it unchanged (age = time since the entry last changed)
    assert inputs["injury"]["value"]["fantasy_status"] == "GTD" and inputs["injury"]["observed_at"] == "2026-01-31T15:00:00Z"
    assert role["injury_out"] is False
    # the 23:10 lineup row is after AT -> lineup unknown (missing), never "active"
    assert "lineup" in missing and role["starter_now"] is None and role["inactive"] is None
    assert "game_injury" in missing                                  # no read of this event at all before AT
    # depth rank 2 behind P2 (Out at 18:00) -> higher-ranked teammate out
    assert role["depth_rank"] == 2 and role["higher_rank_out"] is True
    mates = inputs["higher_rank_teammates"]["value"]
    assert [m["player_id"] for m in mates] == [P2] and mates[0]["out"] is True
    # box history: previous game known, nothing missed, NBA rotation teammates out (P1 Out) share > 0
    assert inputs["prev_game"]["value"]["team"] == "NY" and role["team_games_missed"] == 0
    assert 0 < role["teammates_out_share"] < 1
    assert {o["player_id"] for o in inputs["teammates_out"]["value"]["out"]} == {P1, P2}
    assert ro1.check_times(inputs, AT, START, reads) is None
    assert reads["injury_list_last_change_at"] == "2026-01-31T18:00:00Z" and reads["event_last_change_at"] is None
    assert unverified == []                                           # NBA: no snap inputs
    # a later as-of sees the later rows (Out, inactive)
    later = ro1.snapshot(LG, news, box, P0, P0, EV, START, "2026-01-31T23:20:00Z", "NY")
    assert later[3]["injury_out"] is True and later[3]["inactive"] is True
    # no archive at all -> every pgn-1 input unknown, never healthy / zero
    empty = ro1.snapshot(LG, ro1.News(None, LG), box, P0, P0, EV, START, AT, "NY")
    assert {"injury", "lineup", "game_injury", "depth"} <= set(empty[1])
    assert empty[3]["injury_out"] is None and empty[3]["higher_rank_out"] is None
    assert empty[3]["teammates_out_share"] is None                    # statuses unknown -> share unknown, not 0
    ncon.close()


def _nfl_hist(path):
    """KC games every 7 days; G1 (ESPN 9) played weeks 1-4 for LV, 5-6 for KC, missed KC's week 7 game."""
    con = datasets.connect(path)
    from datetime import datetime, timedelta
    t0 = datetime(2026, 9, 6, 17, 0)
    for w in range(7):
        s = (t0 + timedelta(days=7 * w)).strftime("%Y-%m-%dT%H:%M:%SZ")
        con.execute("INSERT INTO games (league, game_id, season, week, start_utc, home, away, status) VALUES "
                    "('nfl', ?, 2026, ?, ?, 'KC', 'DEN', 'final')", (f"g{w}", w + 1, s))
        con.execute("INSERT INTO games (league, game_id, season, week, start_utc, home, away, status) VALUES "
                    "('nfl', ?, 2026, ?, ?, 'LV', 'SEA', 'final')", (f"h{w}", w + 1, s))
        if w < 4:
            con.execute("INSERT INTO nfl_pg (game_id, player_id, team, position, offense_pct, offense_snaps) VALUES "
                        "(?, 'G1', 'LV', 'WR', 0.9, 60)", (f"h{w}",))
        elif w < 6:
            con.execute("INSERT INTO nfl_pg (game_id, player_id, team, position, offense_pct, offense_snaps) VALUES "
                        "(?, 'G1', 'KC', 'WR', 0.3, 20)", (f"g{w}",))
    con.commit()
    return con


def test_nfl_snapshot_box_inputs_and_unverified_snaps(tmp_path):
    hcon = _nfl_hist(tmp_path / "nfl.db")
    pg = core.connect(tmp_path / "pgn.db")
    core.observe(pg, "sports", "nfl", "depth", "team:nfl:KC",
                 {("nfl:player:espn:9", ""): {"team": "KC", "pos": "WR", "depth": 1},
                  ("nfl:player:espn:8", ""): {"team": "KC", "pos": "WR", "depth": 2}},
                 observed_at="2026-10-01T00:00:00Z", full=True)
    pg.close()
    news, box = ro1.News(ro1.news_con(tmp_path / "pgn.db"), "nfl"), ro1.Box(hcon, "nfl")
    at, start = "2026-10-25T12:00:00Z", "2026-10-25T17:00:00Z"
    inputs, missing, unverified, role, reads = ro1.snapshot("nfl", news, box, "nfl:player:espn:9", "G1", "nfl:espn:77",
                                                            start, at, "KC")
    assert role["team_games_missed"] == 1 and inputs["prev_game"]["value"]["team"] == "KC"
    assert role["team_change"] is True and inputs["team_change"]["value"]["from"] == "LV"
    assert role["depth_rank"] == 1 and role["higher_rank_out"] is False     # nobody ranked above him: none out
    assert inputs["higher_rank_teammates"]["value"] == []
    # snap share: recorded ONLY as timing-unverified, never as a verified input
    assert "snap_share" not in inputs and unverified[0]["name"] == "snap_share"
    assert "timing-unverified" in unverified[0]["timing"] and role["snap_shift_unverified"] < 0
    assert {"injury", "lineup", "game_injury"} <= set(missing)               # no archive rows: unknown
    assert ro1.check_times(inputs, at, start, reads) is None
    # a game that ended less than KNOWN_AFTER_H (6 h) before the as-of is not known yet
    early = ro1.snapshot("nfl", news, ro1.Box(hcon, "nfl"), "nfl:player:espn:9", "G1", "nfl:espn:77", start,
                         "2026-10-11T19:00:00Z", "KC")
    assert early[0]["prev_game"]["value"]["game_id"] == "g4"                  # g5 (Oct 11 17:00) not yet known


def test_stale_list_is_not_evidence_of_not_listed(tmp_path):
    hcon = _hist(tmp_path)
    ncon = ro1.news_con(_news(tmp_path / "pgn.db", extra_after=False))
    news, box = ro1.News(ncon, LG), ro1.Box(hcon, LG)
    far = "2026-02-05T21:00:00Z"                                      # list unchanged for > 24 h
    inputs, missing, _, role, _ = ro1.snapshot(LG, news, box, "nba:player:espn:5", "nba:player:espn:5", EV,
                                            "2026-02-06T00:00:00Z", far, "NY")
    assert "injury" in missing and role["injury_out"] is None
    fresh = ro1.snapshot(LG, news, box, "nba:player:espn:5", "nba:player:espn:5", EV, START, AT, "NY")
    assert fresh[0]["injury"]["value"] == "not_listed" and fresh[3]["injury_out"] is False
    assert fresh[0]["injury"]["observed_at"] is None and fresh[4]["injury_list_last_change_at"] <= AT   # read time unhashed
    ncon.close()


def test_write_time_check_rejects_any_input_after_as_of():
    ok = {"injury": {"value": 1, "observed_at": "2026-01-31T18:00:00Z"}}
    assert ro1.check_times(ok, AT, START) is None
    bad = {"injury": {"value": 1, "observed_at": "2026-01-31T21:00:01Z"}}
    assert ro1.check_times(bad, AT, START) == "injury"
    nested = {"teammates_out": {"value": [{"observed_at": "2026-01-31T22:00:00Z"}], "observed_at": None}}
    assert ro1.check_times(nested, AT, START) == "teammates_out"
    assert ro1.check_times(ok, START, START) == "as_of_not_before_start"
    assert ro1.check_times(ok, AT, START, {"injury_list_last_change_at": "2026-01-31T21:05:00Z"}) ==         "injury_list_last_change_at"


def test_ruled_out_is_the_av1_designation_rule():
    g = "2026-02-01T00:00:00Z"                                         # US date 2026-01-31
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"}, g) is True
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "IR", "return_date": "2026-03-01"}, g) is True
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "OUT", "return_date": "2026-01-31"}, g) is False  # back
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "QUESTIONABLE"}, g) is False   # NFL early-week "Out"
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "IR-R", "return_date": "2026-03-01"}, g) is False
    assert ro1.ruled_out({"status": "Out"}, g) is None                 # bare "Out", no designation: not a ruling
    assert ro1.ruled_out({"status": "Out", "fantasy_status": "OUT"}, g) is None          # no return date: unknown
    assert ro1.ruled_out(None, g, {"active": False}) is True and ro1.ruled_out(None, g) is None


class _Fc(SimpleNamespace):
    pass


def _fc(at, po=0.6):
    return _Fc(forecast_at=at, p_over=po, p_under=1 - po, p_push=0.0, p_over_given_no_push=po,
               p_under_given_no_push=1 - po, projection_mean=18.0, chosen_side="over")


def _offer(oid="pp:1", line=17.5):
    return SimpleNamespace(platform="prizepicks", offer_id=oid, event_id=EV, player_id=P0, stat="points", line=line)


def _events():
    return {EV: SimpleNamespace(start_utc=START)}


def test_recorder_revision_then_change_only_updates_append_only(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    sdb = tmp_path / "shadow.db"
    item = ("rid1", _offer(), ("g", P0), "NY", "fc-1", "inserted", _fc(AT))
    rec = ro1.Recorder(LG, hcon, AT, "smsha", path=sdb, news_path=news)
    assert rec.market(None, "points", [item], _events()) == 1
    out = rec.close()
    assert out["written"] == {"revision": 1, "update": 0} and out["errors"] == 0
    # the same revision seen again later, nothing new -> no row; after the 22:00 Out -> one update row
    for at, want in (("2026-01-31T21:30:00Z", 0), ("2026-01-31T22:30:00Z", 1), ("2026-01-31T23:00:00Z", 0)):
        scon = sqlite3.connect(":memory:")
        scon.execute("CREATE TABLE records (record_id TEXT, known_at TEXT)")
        scon.execute("INSERT INTO records VALUES ('fc-1', ?)", (AT,))
        rec = ro1.Recorder(LG, hcon, at, "smsha", path=sdb, news_path=news)
        assert rec.market(scon, "points", [item[:5] + ("unchanged", _fc(at))], _events()) == want, at
        rec.close()
    rows = ro1.rows(sdb)
    assert [r["capture"] for r in rows] == ["revision", "update"]
    assert all(r["sm1_forecast_id"] == "fc-1" and r["made_at"] == AT for r in rows)   # linked to the live revision
    assert rows[0]["as_of"] == AT and rows[1]["as_of"] == "2026-01-31T22:30:00Z"
    assert rows[0]["role"]["injury_out"] is False and rows[1]["role"]["injury_out"] is True
    assert rows[1]["inputs"]["injury"]["age_s"] == 1800                 # age derived at read: as_of - observed_at
    assert rows[0]["ro1_chances"] is None and rows[0]["artifact_sha"] is None   # development data: no artifact
    assert rows[0]["base_chances"]["p_over"] == 0.6 and rows[0]["guard_live"]["basis"] == "raw_sm1"
    con = sqlite3.connect(sdb)
    for sql in ("UPDATE ro1_inputs SET line = 1", "DELETE FROM ro1_inputs", "UPDATE ro1_snapshots SET league = 'x'",
                "DELETE FROM ro1_snapshots"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(sql)
    con.close()


def test_unrelated_list_change_writes_no_rows(tmp_path):
    """Change-only must survive a busy league report: an entry of a player on ANOTHER team changes (the league list's
    last-change time moves) -> no new row for P0. The read time sits in the row's `reads`, outside the hashed inputs."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db", extra_after=False)
    sdb = tmp_path / "shadow.db"
    item = ("rid1", _offer(), ("g", P0), "NY", "fc-1", "inserted", _fc(AT))
    rec = ro1.Recorder(LG, hcon, AT, "smsha", path=sdb, news_path=news)
    assert rec.market(None, "points", [item], _events()) == 1
    rec.close()
    con = core.connect(news)
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {("nba:player:espn:105", ""): {"name": "B5", "status": "Day-To-Day", "fantasy_status": "GTD"}},
                 observed_at="2026-01-31T21:15:00Z", full=False)
    con.close()
    scon = sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT, known_at TEXT)")
    scon.execute("INSERT INTO records VALUES ('fc-1', ?)", (AT,))
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "smsha", path=sdb, news_path=news)
    assert rec.market(scon, "points", [item[:5] + ("unchanged", _fc("2026-01-31T21:30:00Z"))], _events()) == 0
    out = rec.close()
    assert out["unchanged_inputs"] == 1 and out["written"] == {"revision": 0, "update": 0}
    snap = ro1.snapshot(LG, ro1.News(ro1.news_con(news), LG), ro1.Box(hcon, LG), P0, P0, EV, START,
                        "2026-01-31T21:30:00Z", "NY")
    assert snap[4]["injury_list_last_change_at"] == "2026-01-31T21:15:00Z"     # the read moved; the inputs did not
    # an archived live revision (no known_at in the hot store) is counted, never guessed
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "smsha", path=sdb, news_path=news)
    rec.market(scon, "points", [("r", _offer("pp:9"), ("g", P0), "NY", "fc-gone", "unchanged", _fc(AT))], _events())
    assert rec.close()["no_made_at"] == 1


def test_traded_player_keeps_his_new_team_depth_row(tmp_path):
    con = core.connect(tmp_path / "pgn.db")
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY", {(P0, ""): {"team": "NY", "pos": "PG", "depth": 2}},
                 observed_at="2026-01-20T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:BOS", {(P0, ""): {"team": "BOS", "pos": "SG", "depth": 1}},
                 observed_at="2026-01-25T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY", {(P2, ""): {"team": "NY", "pos": "PG", "depth": 1}},
                 observed_at="2026-01-26T10:00:00Z", full=True)          # NY drops him later: a tombstone in NY
    con.close()
    news = ro1.News(ro1.news_con(tmp_path / "pgn.db"), LG)
    d = news.depth_of(P0, "2026-01-27T00:00:00Z")
    assert d["p"]["team"] == "BOS" and d["scope"] == f"team:{LG}:BOS"
    assert news.depth_of(P0, "2026-01-21T00:00:00Z")["p"]["team"] == "NY"
    assert news.depth_of(P0, "2026-01-19T00:00:00Z") is None


def test_unchanged_revision_first_seen_late_is_recorded_as_of_its_own_made_at(tmp_path):
    """Turn-on case: a live revision made at AT, first seen by ro-1 at 22:30 -> a revision row as of AT (point-in-time,
    never 22:30 inputs under the AT revision) plus an update row as of 22:30 because the news changed."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    scon = sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT, known_at TEXT)")
    scon.execute("INSERT INTO records VALUES ('fc-1', ?)", (AT,))
    rec = ro1.Recorder(LG, hcon, "2026-01-31T22:30:00Z", "smsha", path=tmp_path / "s.db", news_path=news)
    n = rec.market(scon, "points", [("rid1", _offer(), ("g", P0), "NY", "fc-1", "unchanged",
                                     _fc("2026-01-31T22:30:00Z"))], _events())
    rec.close()
    rows = ro1.rows(tmp_path / "s.db")
    assert n == 2 and [(r["capture"], r["as_of"]) for r in rows] == [("revision", AT),
                                                                      ("update", "2026-01-31T22:30:00Z")]
    assert rows[0]["inputs"]["injury"]["observed_at"] <= AT and rows[0]["role"]["injury_out"] is False


def test_budget_time_and_errors_never_raise(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    item = ("rid1", _offer(), ("g", P0), "NY", "fc-1", "inserted", _fc(AT))
    monkeypatch.setenv("SPORTS_RO1_MAX_MB", "0")
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "a.db", news_path=news)
    assert rec.market(None, "points", [item], _events()) == 0 and rec.close()["budget_skipped"] == 1
    monkeypatch.setenv("SPORTS_RO1_MAX_MB", "300")
    monkeypatch.setenv("SPORTS_RO1_MAX_S", "0")
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "b.db", news_path=news)
    assert rec.market(None, "points", [item], _events()) == 0 and rec.close()["time_skipped"] == 1
    monkeypatch.delenv("SPORTS_RO1_MAX_S")
    monkeypatch.setattr(ro1, "snapshot", lambda *a, **k: 1 / 0)
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "c.db", news_path=news)
    assert rec.market(None, "points", [item], _events()) == 0
    out = rec.close()
    assert out["errors"] == 1 and "ZeroDivisionError" in out["skipped"]["points"]
    m = dict(sqlite3.connect(tmp_path / "c.db").execute("SELECT k, v FROM ro1_meta").fetchall())
    assert m.get("errors") == "1"


def test_off_switch_and_leagues(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_SHADOW_RO1", "0")
    assert forward._ro1_recorder(None, "nba", AT, "x") is None
    monkeypatch.delenv("SPORTS_SHADOW_RO1")
    assert ro1.enabled()                                              # default on: capture only
    assert forward._ro1_recorder(None, "soccer", AT, "x") is None


def test_never_imported_by_member_facing_code():
    """Only the forward job's shadow hook (and this module) may import ro1."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    users = sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*.py")
                   if "tests" not in p.parts and p.name != "ro1.py"
                   and ("import ro1" in p.read_text(encoding="utf-8") or "model.ro1" in p.read_text(encoding="utf-8")))
    assert users == ["model/forward.py"]


# ------------------------------------------------------------------------------------- end to end: zero effect
K = "2026-01-30T00:00:00Z"                     # every world record known before the forecast and the board build


def _store_world(scon):
    """test_model's two-team world, with every record known at K (so the board build at 22:40 sees it)."""
    from sports.contracts import Membership, Player, Team
    from sports import identity
    from sports.tests import helpers as h
    from sports.tests.test_model import TEAMS
    for abbr, eid in TEAMS:
        store.put(scon, Team(team_id=identity.team_id("nba", eid), league="nba", abbr=abbr, name=abbr,
                             observed_at=K, known_at=K))
    for side, (abbr, eid) in enumerate(TEAMS):
        for j in range(8):
            pid = f"nba:player:espn:{side * 100 + j}"
            store.put(scon, Player(player_id=pid, league="nba", name=f"P{side}{j}", observed_at=K, known_at=K))
            store.put(scon, Membership(player_id=pid, team_id=identity.team_id("nba", eid),
                                       valid_from="2025-10-01T00:00:00Z", observed_at=K, known_at=K))
    store.put(scon, h.event(start=START, observed_at=K, known_at=K))
    for oid, line in (("pp:1", 17.5), ("pp:2", 12.5)):
        store.put(scon, h.offer(oid=oid, line=line, player_id=P0, observed_at="2026-01-31T20:00:00Z",
                                listed_start_utc=START))


def _world(tmp_path, monkeypatch, name, flag, news_path, hcon, raise_in=None):
    from sports import snapshots
    d = tmp_path / name
    d.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", d)
    monkeypatch.setenv("SPORTS_SHADOW_RO1", flag)
    monkeypatch.setenv("SPORTS_NEWS_DB", str(news_path))
    monkeypatch.setattr(snapshots, "now_utc", lambda: "2026-01-31T22:40:00Z")   # built_at is wall clock otherwise
    if raise_in:
        monkeypatch.setattr(ro1, raise_in, lambda *a, **k: 1 / 0)
    with store.opened(d / "canonical.db") as scon:
        _store_world(scon)
        res = forward.forecast_league(scon, hcon, "nba", AT, log=lambda *x: None)
        res2 = forward.forecast_league(scon, hcon, "nba", "2026-01-31T22:30:00Z", log=lambda *x: None)
        fcs = [tuple(r) for r in scon.execute("SELECT record_id, revision, content_hash, payload, known_at FROM records "
                                              "WHERE kind = 'forecast' ORDER BY record_id")]
        board = snapshots.build(scon, "nba", now="2026-01-31T22:40:00Z")
    icon = sqlite3.connect(d / "model" / "forecasts.db")
    inputs = [tuple(r)[:-1] for r in icon.execute("SELECT * FROM inputs ORDER BY forecast_id")]   # last col = wall clock
    icon.close()
    sp = d / "model" / "shadow.db"
    ro_rows = ro1.rows(sp) if sp.exists() else []
    files = {str(f.relative_to(d / "snapshots")).replace("\\", "/"): f.read_bytes()
             for f in sorted((d / "snapshots").rglob("*")) if f.is_file()}
    man = json.loads(files.pop("nba/manifest.json"))                # its build timing / RSS are process measurements
    clock = {k: man.pop(k) for k in ("build_s", "build_rss_mb", "build_stage_s")}
    assert set(clock) == {"build_s", "build_rss_mb", "build_stage_s"}
    files["nba/manifest.json (timing removed)"] = json.dumps(man, sort_keys=True).encode("utf-8")
    summary = {k: v for k, v in board.items() if k not in ("build_s", "stage_s", "mem", "rss_mb", "peak_rss_mb")}
    return {"res": res, "res2": res2, "fcs": fcs, "inputs": inputs, "files": files, "summary": summary,
            "ro1": ro_rows}


@pytest.fixture
def fitted(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    monkeypatch.setattr(datasets, "db_path", lambda: tmp_path / "history.db")
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setattr(forward, "ART_DIR", art)
    cfg = {"markets": {mk: {"market": mk, "half_lives": [5, 20], "features": ["nba.home"], "family": fam,
                            "cal": [1.0, 1.05]} for mk, fam in (("points", "negbin"), ("rebounds", "mixture"),
                                                                ("assists", "poisson"), ("threes", "ratio"))}}
    (art / "model_config_nba.json").write_text(json.dumps(cfg))
    forward.fit("nba", hcon, as_of="2026-01-31T20:00:00Z")
    return hcon


def test_forecasts_and_board_are_byte_identical_with_capture_off_and_on(tmp_path, monkeypatch, fitted):
    news = _news(tmp_path / "pgn.db")
    off = _world(tmp_path, monkeypatch, "off", "0", news, fitted)
    on = _world(tmp_path, monkeypatch, "on", "1", news, fitted)
    boom = _world(tmp_path, monkeypatch, "boom", "1", news, fitted, raise_in="snapshot")
    assert off["res"]["written"].get("sm-1") == 2                     # the world forecasts something
    assert any(k.endswith(".json") and b"fc-" in v for k, v in off["files"].items())   # the board shows that forecast
    assert on["ro1"], "the flag-on run must actually write ro-1 rows, or this test proves nothing"
    assert [r["capture"] for r in on["ro1"]] == ["revision", "revision", "update", "update"]
    linked = {r["sm1_forecast_id"] for r in on["ro1"]}
    assert len(linked) == 2 and linked <= {f[0] for f in on["fcs"]}  # the exact stored sm-1 revisions
    assert off["ro1"] == [] and "shadow_ro1" not in off["res"]
    assert boom["res"]["shadow_ro1"]["errors"] >= 1 and boom["ro1"] == []
    for w in (on, boom):
        assert w["fcs"] == off["fcs"]                                  # forecast ids, payloads, revisions, times
        assert w["inputs"] == off["inputs"]                            # saved model inputs
        assert w["files"] == off["files"]                              # every served board file, byte for byte
        assert w["summary"] == off["summary"]
        for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
            assert w["res"][k] == off["res"][k] and w["res2"][k] == off["res2"][k], k


def _slate_news(path, n_players=300, n_teams=30):
    con = core.connect(path)
    teams = [f"T{t}" for t in range(n_teams)]
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {(f"nba:player:espn:{1000 + i}", ""): {"status": "Out" if i % 3 else "Day-To-Day",
                                                       "fantasy_status": "OUT" if i % 3 else "GTD",
                                                       "return_date": "2026-02-10"} for i in range(0, n_players, 2)},
                 observed_at="2026-01-31T18:00:00Z", full=True)
    for t, abbr in enumerate(teams):
        core.observe(con, "sports", LG, "depth", f"team:{LG}:{abbr}",
                     {(f"nba:player:espn:{1000 + t * 10 + k}", ""): {"team": abbr, "pos": "PG" if k < 5 else "SG",
                                                                   "depth": k % 5 + 1} for k in range(10)},
                     observed_at="2026-01-20T10:00:00Z", full=True)
    con.close()
    return path


def test_run_cost_is_bounded(tmp_path, fitted):
    """Measured cost of one recorder pass on a realistic slate: 300 players on 15 games, 20 offers each (6,000 offers):
    time, peak Python memory, and that the league list is read once (no cache thrash)."""
    news = _slate_news(tmp_path / "pgn.db")
    events = {f"nba:espn:{g}": SimpleNamespace(start_utc=START) for g in range(15)}
    items = [(f"r{i}", SimpleNamespace(platform="prizepicks" if i % 2 else "underdog", offer_id=f"pp:{i}",
                                       event_id=f"nba:espn:{(i % 300) // 20}",
                                       player_id=f"nba:player:espn:{1000 + i % 300}", stat="points",
                                       line=10.5 + i % 7),
              ("g", f"nba:player:espn:{1000 + i % 300}"), "NY", f"fc-{i}", "inserted", _fc(AT)) for i in range(6000)]
    tracemalloc.start()
    rec = ro1.Recorder(LG, fitted, AT, "s", path=tmp_path / "cost.db", news_path=news)
    league_reads = []
    rec.ncon.set_trace_callback(lambda q: league_reads.append(q) if "scope = ?" in q and "'injury'" in q else None)
    rec.market(None, "points", items, events)
    out = rec.close()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert out["written"]["revision"] == 6000 and out["errors"] == 0 and out["time_skipped"] == 0
    assert len(league_reads) <= 2                                      # one list read per as-of time (rows + last)
    assert peak < 50_000_000 and out["spent_s"] < 30
    snaps = sqlite3.connect(tmp_path / "cost.db").execute("SELECT COUNT(*) FROM ro1_snapshots").fetchone()[0]
    assert snaps == 300                                                # one snapshot per player, shared by offers
    size = (tmp_path / "cost.db").stat().st_size
    print(json.dumps({"offers": 6000, "players": 300, "spent_s": out["spent_s"], "peak_py_mb": round(peak / 1e6, 2),
                      "bytes_counted": out["bytes_written_total"], "db_file_bytes": size,
                      "file_bytes_per_offer_row": round(size / 6000)}))


def test_step0_audit_is_read_only_counts_only(tmp_path, monkeypatch, fitted):
    import hashlib
    news = _news(tmp_path / "pgn.db")
    _world(tmp_path, monkeypatch, "on", "1", news, fitted)
    d = tmp_path / "on"
    files = [news, d / "canonical.db", d / "model" / "forecasts.db"]
    before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    res = ro1.audit(data_dir=d, news_path=news, since="2026-01-01T00:00:00Z", leagues=("nba",))
    assert [hashlib.sha256(f.read_bytes()).hexdigest() for f in files] == before          # nothing written
    assert res["read_only"] and res["outcomes_read"] is False
    nba = res["leagues"]["nba"]
    assert nba["rows_per_kind"]["injury"]["total"] >= 3 and "lineup" in nba["rows_per_kind"]
    p = nba["props"]
    assert p["n"] == 2                                                # two PrizePicks identities, last revision each
    s = p["share_all"]
    assert s["depth_at_made"] == 1 and s["injury_listed_at_made"] == 1 and s["injury_list_fresh_24h"] == 1
    assert s["own_lineup_prestart"] == 1 and s["own_lineup_at_made"] == 0          # lineup read 23:10, last revision 21:00
    assert s["made_after_first_lineup"] == 0 and s["own_starter_flag_prestart"] == 1
    g = nba["games"]
    assert g["n"] == 1 and g["with_lineup_prestart"] == 1 and g["starter_filled_prestart"] == 1
    assert g["first_lineup_lead_min"]["q50"] == 50.0
    assert ro1.audit(data_dir=d, news_path=tmp_path / "none.db")["news_archive"] is False
