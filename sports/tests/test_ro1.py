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


def _stamps(hcon, lg, lag_h=5):
    """A fixture ledger: every final game's box first seen lag_h hours after its start (what ro1_box_seen would hold had
    the recorder run then). Box reads count a game only through such a stamp, never through its start time."""
    from datetime import timedelta
    return {gid: ro1._iso(ro1._dt(st) + timedelta(hours=lag_h)) for gid, st in
            hcon.execute("SELECT game_id, start_utc FROM games WHERE league = ? AND status = 'final'", (lg,))}


def _box(hcon, lg, **kw):
    return ro1.Box(hcon, lg, seen=_stamps(hcon, lg, **kw))


def test_snapshot_is_point_in_time_and_missing_is_unknown(tmp_path):
    hcon = _hist(tmp_path)
    ncon = ro1.news_con(_news(tmp_path / "pgn.db"))
    news, box = ro1.News(ncon, LG), _box(hcon, LG)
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
    assert reads["injury_list_last_change_at"] == "2026-01-31T18:00:00Z" and reads["game_injury_last_change_at"] is None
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
    news, box = ro1.News(ro1.news_con(tmp_path / "pgn.db"), "nfl"), _box(hcon, "nfl", lag_h=7)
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
    early = ro1.snapshot("nfl", news, _box(hcon, "nfl", lag_h=7), "nfl:player:espn:9", "G1", "nfl:espn:77", start,
                         "2026-10-11T19:00:00Z", "KC")
    assert early[0]["prev_game"]["value"]["game_id"] == "g4"                  # g5 (Oct 11 17:00) not yet known


def test_stale_list_is_not_evidence_of_not_listed(tmp_path):
    hcon = _hist(tmp_path)
    ncon = ro1.news_con(_news(tmp_path / "pgn.db", extra_after=False))
    news, box = ro1.News(ncon, LG), _box(hcon, LG)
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


def _stores(fid="fc-1", made=AT, served=()):
    """(scon, icon) fakes: the canonical store knows `fid` at `made`; forecasts.db saved inputs hold `fid` for offer
    rid1 plus any `served` (forecast_id, forecast_at) rows of the same offer."""
    scon = sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT, known_at TEXT)")
    scon.execute("INSERT INTO records VALUES (?, ?)", (fid, made))
    icon = sqlite3.connect(":memory:")
    icon.execute("CREATE TABLE inputs (forecast_id TEXT, model_version TEXT, offer_record_id TEXT, forecast_at TEXT)")
    for f, at in ((fid, made),) + tuple(served):
        icon.execute("INSERT INTO inputs VALUES (?, 'sm-1', 'rid1', ?)", (f, at))
        scon.execute("INSERT INTO records VALUES (?, ?)", (f, at))
    return scon, icon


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
        scon, icon = _stores()
        rec = ro1.Recorder(LG, hcon, at, "smsha", path=sdb, news_path=news)
        assert rec.market(scon, "points", [item[:5] + ("unchanged", _fc(at))], _events(), icon) == want, at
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
    scon, icon = _stores()
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "smsha", path=sdb, news_path=news)
    assert rec.market(scon, "points", [item[:5] + ("unchanged", _fc("2026-01-31T21:30:00Z"))], _events(), icon) == 0
    out = rec.close()
    assert out["unchanged_inputs"] == 1 and out["written"] == {"revision": 0, "update": 0}
    snap = ro1.snapshot(LG, ro1.News(ro1.news_con(news), LG), _box(hcon, LG), P0, P0, EV, START,
                        "2026-01-31T21:30:00Z", "NY")
    assert snap[4]["injury_list_last_change_at"] == "2026-01-31T21:15:00Z"     # the read moved; the inputs did not
    # an archived live revision (no known_at in the hot store) is counted, never guessed
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "smsha", path=sdb, news_path=news)
    rec.market(scon, "points", [("r", _offer("pp:9"), ("g", P0), "NY", "fc-gone", "unchanged", _fc(AT))], _events(),
               icon)
    assert rec.close()["no_made_at"] == 1
    meta = dict(sqlite3.connect(sdb).execute("SELECT k, v FROM ro1_meta").fetchall())
    assert meta["no_made_at"] == "1" and meta["unchanged_inputs"] == "1"      # every counter persisted at close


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
    scon, icon = _stores()
    rec = ro1.Recorder(LG, hcon, "2026-01-31T22:30:00Z", "smsha", path=tmp_path / "s.db", news_path=news)
    n = rec.market(scon, "points", [("rid1", _offer(), ("g", P0), "NY", "fc-1", "unchanged",
                                     _fc("2026-01-31T22:30:00Z"))], _events(), icon)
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


# ------------------------------------------------------------------------------------- review round 2 rules
def _lineup_news(path):
    """Fresh league list (P1 Out only), NY PG depth P2 (1) over P0 (2); at 20:00 a game read with LINEUP rows only:
    P2 confirmed active (no injury entry), P0 a starter flag only."""
    con = core.connect(path)
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {(P1, ""): {"name": "P1", "status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"}},
                 observed_at="2026-01-31T18:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY",
                 {(P2, ""): {"team": "NY", "pos": "PG", "depth": 1}, (P0, ""): {"team": "NY", "pos": "PG", "depth": 2}},
                 observed_at="2026-01-20T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "lineup", f"event:{LG}:1",
                 {(P2, "1"): {"starter": True, "active": True, "did_not_play": False}, (P0, "1"): {"starter": True}},
                 observed_at="2026-01-31T20:00:00Z", start_at=START)
    con.close()
    return path


def test_active_lineup_row_never_turns_a_teammate_unknown_and_starter_only_row_is_not_active(tmp_path):
    hcon = _hist(tmp_path)
    news_p = _lineup_news(tmp_path / "pgn.db")
    news, box = ro1.News(ro1.news_con(news_p), LG), _box(hcon, LG)
    inputs, missing, _, role, reads = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NY")
    mate = inputs["higher_rank_teammates"]["value"][0]
    # P2: no injury entry on a fresh list + an active lineup row -> not out (was unknown), raw flags kept
    assert mate["player_id"] == P2 and mate["out"] is False and mate["lineup"]["active"] is True
    assert role["higher_rank_out"] is False
    assert role["teammates_out_share"] is not None and role["teammates_out_share"] > 0     # P1 out, nobody unknown
    # own starter-only lineup row: starter known, inactive UNKNOWN (never a definite "not inactive")
    assert role["starter_now"] is True and role["inactive"] is None
    # only lineup rows were read for this game: no game injury list read -> unknown, never "not_listed"
    assert "game_injury" in missing and reads["game_injury_last_change_at"] is None
    assert reads["lineup_last_change_at"] == "2026-01-31T20:00:00Z"
    # a real game injury list read (without P0) -> not_listed, evidence = that list's change time
    con = core.connect(news_p)
    core.observe(con, "sports", LG, "game_injury", f"event:{LG}:1", {(P1, "1"): {"status": "Out"}},
                 observed_at="2026-01-31T20:30:00Z", start_at=START, full=True)
    core.observe(con, "sports", LG, "game_injury", f"event:{LG}:1", {}, observed_at="2026-01-31T20:45:00Z",
                 start_at=START, full=True)                    # list emptied: tombstone row = still a read
    con.close()
    news = ro1.News(ro1.news_con(news_p), LG)
    inputs, missing, _, _, reads = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NY")
    assert inputs["game_injury"]["value"] == "not_listed" and "game_injury" not in missing
    assert reads["game_injury_last_change_at"] == "2026-01-31T20:45:00Z"
    assert inputs["game_injury"]["evidence"] == "reads.game_injury_last_change_at"
    # the same read more than EVENT_MAX_AGE_H old is not evidence
    late_start, late_at = "2026-02-01T12:00:00Z", "2026-02-01T03:00:00Z"
    stale = ro1.snapshot(LG, news, box, P0, P0, EV, late_start, late_at, "NY")
    assert "game_injury" in stale[1]


def test_unknown_team_key_is_unknown_never_zero_games_missed(tmp_path):
    hcon = _hist(tmp_path)
    news, box = ro1.News(ro1.news_con(_news(tmp_path / "pgn.db", extra_after=False)), LG), _box(hcon, LG)
    inputs, missing, _, role, _ = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NYK")   # canonical abbr mismatch
    assert "team_games_missed" in missing and "team_games_missed" not in inputs and "team_change" not in inputs
    assert role["team_games_missed"] is None and role["team_change"] is None
    assert box.unknown_teams == {"NYK"}


def test_superseded_revision_is_never_linked(tmp_path):
    """Inputs A -> B -> A within one offer revision: store._put hands back A's id for the third run, but the board serves
    B (newest forecast_at per offer). ro-1 must not link a row to A then."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    sdb = tmp_path / "shadow.db"
    item = ("rid1", _offer(), ("g", P0), "NY", "fc-A", "unchanged", _fc("2026-01-31T22:00:00Z"))
    scon, icon = _stores("fc-A", AT, served=[("fc-B", "2026-01-31T21:30:00Z")])
    rec = ro1.Recorder(LG, hcon, "2026-01-31T22:00:00Z", "s", path=sdb, news_path=news)
    assert rec.market(scon, "points", [item], _events(), icon) == 0
    out = rec.close()
    assert out["superseded_link"] == 1 and ro1.rows(sdb) == []
    # A is the served (newest) one -> linked; no forecasts.db -> never guessed
    scon, icon = _stores("fc-A", AT, served=[("fc-0", "2026-01-31T20:00:00Z")])
    rec = ro1.Recorder(LG, hcon, "2026-01-31T22:00:00Z", "s", path=sdb, news_path=news)
    assert rec.market(scon, "points", [item], _events(), icon) == 2           # revision (as of AT) + update
    rec.close()
    rec = ro1.Recorder(LG, hcon, "2026-01-31T22:00:00Z", "s", path=tmp_path / "x.db", news_path=news)
    assert rec.market(scon, "points", [item], _events(), None) == 0 and rec.close()["link_unverified"] == 1


def test_league_depth_is_one_scan_and_keeps_a_traded_player_on_his_new_team(tmp_path):
    con = core.connect(tmp_path / "pgn.db")
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY", {(P0, ""): {"team": "NY", "pos": "PG", "depth": 2}},
                 observed_at="2026-01-20T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:BOS", {(P0, ""): {"team": "BOS", "pos": "SG", "depth": 1}},
                 observed_at="2026-01-25T10:00:00Z", full=True)
    core.observe(con, "sports", LG, "depth", f"team:{LG}:NY", {(P2, ""): {"team": "NY", "pos": "PG", "depth": 1}},
                 observed_at="2026-01-26T10:00:00Z", full=True)          # NY drops him later: tombstone in NY
    con.close()
    ncon = ro1.news_con(tmp_path / "pgn.db")
    scans = []
    ncon.set_trace_callback(lambda q: scans.append(q) if "kind = 'depth' AND league" in q else None)
    news = ro1.News(ncon, LG)
    at = "2026-01-27T00:00:00Z"
    assert set(news.team_depth(f"team:{LG}:BOS", at)) == {P0}              # his NY tombstone never hides him
    assert set(news.team_depth(f"team:{LG}:NY", at)) == {P2}
    assert len(scans) == 1                                                 # every team chart: one scan per as-of
    assert set(news.team_depth(f"team:{LG}:NY", "2026-01-21T00:00:00Z")) == {P0}


def test_worst_case_snapshot_fits_the_cap():
    """12 higher-ranked + 12 out + 12 unknown teammates with realistic ids / designations (the heavy-absence rows that
    matter most for ro-1) stay under MAX_SNAPSHOT_BYTES, so their inputs are never truncated."""
    pid = "nba:player:espn:{}"
    t = "2026-01-31T18:00:00Z"
    desig = {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10", "espn_date": "2026-01-31T17:45Z"}
    mates = [{"player_id": pid.format(4432000 + i), "depth": i + 1, "depth_news_id": 1234567 + i, "desig": desig,
              "status_news_id": 2234567 + i, "lineup": {"starter": False, "active": False, "did_not_play": True},
              "lineup_news_id": 3234567 + i, "out": True, "observed_at": t} for i in range(12)]
    outs = [{"player_id": pid.format(4433000 + i), "min": 31.123, "desig": desig, "status_news_id": 2234567 + i,
             "lineup_news_id": 3234567 + i, "observed_at": t} for i in range(12)]
    unk = [{"player_id": pid.format(4434000 + i), "min": 21.456, "desig": dict(desig, fantasy_status="GTD"),
            "status_news_id": 2234567 + i, "observed_at": t} for i in range(12)]
    inj = {"value": {"status": "Day-To-Day", "fantasy_status": "GTD", "type": "Ankle", "detail": "Sprain " * 8,
                     "return_date": "2026-02-02", "espn_date": t}, "src_kind": "pgn1:injury", "news_id": 1, "observed_at": t}
    inputs = {"injury": inj, "game_injury": dict(inj, src_kind="pgn1:game_injury"),
              "lineup": {"value": {"starter": True, "active": True, "did_not_play": False}, "src_kind": "pgn1:lineup",
                         "news_id": 9, "observed_at": t},
              "depth": {"value": {"team": "NY", "pos": "PG", "depth": 13, "role": "backup (PG)"}, "src_kind": "pgn1:depth",
                        "news_id": 3, "observed_at": t, "scope": "team:nba:NY"},
              "depth_prev_game": {"value": {"team": "NY", "pos": "PG", "depth": 13}, "src_kind": "pgn1:depth",
                                  "news_id": 3, "observed_at": t, "at": t},
              "higher_rank_teammates": {"value": mates, "src_kind": "pgn1:depth+injury+lineup", "news_id": None,
                                        "observed_at": t},
              "prev_game": {"value": {"game_id": "nba:espn:401810000", "team": "NY"}, "src_kind": "box",
                            "game_id": "nba:espn:401810000", "observed_at": t},
              "team_games_missed": {"value": 3, "src_kind": "box:games", "game_id": None, "observed_at": t},
              "team_change": {"value": {"from": "BOS", "to": "NY", "first_game_with_team": t}, "src_kind": "box",
                              "game_id": "nba:espn:401810000", "observed_at": t},
              "starter_prev": {"value": 1, "src_kind": "box", "game_id": "nba:espn:401810000", "observed_at": t},
              "min_recent": {"value": {"l3": 33.333, "l10": 31.111, "n": 10}, "src_kind": "box",
                             "game_id": "nba:espn:401810000", "observed_at": t},
              "teammates_out": {"value": {"out": outs, "unknown": unk, "out_min_share": 0.4123,
                                          "unknown_min_share": 0.2345, "rotation_games": 10, "list_fresh": True},
                                "src_kind": "pgn1:injury+lineup x box:minutes", "news_id": None, "observed_at": t}}
    role = {k: None for k in ("injury_out", "starter_now", "inactive", "depth_rank", "depth_pos", "depth_rank_prev",
                              "higher_rank_out", "team_games_missed", "team_change", "starter_prev",
                              "teammates_out_share")}
    body = {"inputs": inputs, "missing": ["snap_share"], "unverified": [], "role": role}
    size = sum(len(json.dumps(body[k], sort_keys=True, separators=(",", ":"), default=str)) for k in body)
    assert 6000 < size < ro1.MAX_SNAPSHOT_BYTES, size                   # the old 6,000 B cap truncated exactly these


def test_a_held_shadow_db_lock_costs_at_most_one_short_wait(tmp_path, monkeypatch):
    """Another shadow recorder holding the shadow.db write lock: ro-1 waits BUSY_MS once, then skips the rest of the run
    (the shared shadow.db() helper would wait 30 s per market). Constructor + 4 markets + close timed together."""
    import time as _t
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    sdb = tmp_path / "shadow.db"
    ro1.db(sdb).close()                                                    # tables exist (a normal later run)
    monkeypatch.setenv("SPORTS_RO1_MAX_S", "60")
    lock = sqlite3.connect(sdb, timeout=0)
    lock.execute("BEGIN IMMEDIATE")
    try:
        t0 = _t.monotonic()
        rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=news, n_markets=4)
        for mk in ("points", "rebounds", "assists", "threes"):
            rec.market(None, mk, [("rid1", _offer(f"pp:{mk}"), ("g", P0), "NY", f"fc-{mk}", "inserted", _fc(AT))],
                       _events())
        out = rec.close()
        took = _t.monotonic() - t0
    finally:
        lock.rollback()
        lock.close()
    assert out["dead"] == "lock" and out["lock_skipped"] == 4 and out["written"] == {"revision": 0, "update": 0}
    assert took < 2 * ro1.BUSY_MS / 1000 + 3, took                          # one market wait + one close flush
    assert ro1.rows(sdb) == []


def test_each_market_gets_a_share_of_the_run_budget(tmp_path, monkeypatch):
    """A slow first market (catch-up) cannot starve the later ones: market i gets (budget left) / (markets left)."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db", extra_after=False)
    clock = {"t": 0.0}

    def tick():
        clock["t"] += 0.01
        return clock["t"]
    monkeypatch.setattr(ro1, "_clock", tick)
    monkeypatch.setenv("SPORTS_RO1_MAX_S", "1")
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "b.db", news_path=news, n_markets=4)
    got = []
    for mk in ("points", "rebounds", "assists", "threes"):
        items = [(f"r{mk}{i}", _offer(f"{mk}:{i}"), ("g", P0), "NY", f"fc-{mk}-{i}", "inserted", _fc(AT))
                 for i in range(60)]
        got.append(rec.market(None, mk, items, _events()))
    out = rec.close()
    assert all(g > 0 for g in got), got                                    # every market wrote rows
    assert out["time_skipped"] > 0 and sum(got) + out["time_skipped"] == 240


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
    with monkeypatch.context() as m, store.opened(d / "canonical.db") as scon:
        if raise_in:                                  # this world only: the next world runs unpatched
            m.setattr(ro1, raise_in, lambda *a, **k: 1 / 0)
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
    # the ledger and the cursor raising: counted, the recorder carries on, the forecasts and board never move
    booms = [_world(tmp_path, monkeypatch, f"boom_{f}", "1", news, fitted, raise_in=f)
             for f in ("stamp_box", "load_cursor", "save_cursor")]
    for b in booms:
        assert b["res"]["shadow_ro1"]["errors"] >= 1 and b["ro1"], b["res"]["shadow_ro1"]
    assert off["res"]["written"].get("sm-1") == 2                     # the world forecasts something
    assert any(k.endswith(".json") and b"fc-" in v for k, v in off["files"].items())   # the board shows that forecast
    assert on["ro1"], "the flag-on run must actually write ro-1 rows, or this test proves nothing"
    assert [r["capture"] for r in on["ro1"]] == ["revision", "revision", "update", "update"]
    linked = {r["sm1_forecast_id"] for r in on["ro1"]}
    assert len(linked) == 2 and linked <= {f[0] for f in on["fcs"]}  # the exact stored sm-1 revisions
    assert off["ro1"] == [] and "shadow_ro1" not in off["res"]
    assert boom["res"]["shadow_ro1"]["errors"] >= 1 and boom["ro1"] == []
    for w in [on, boom] + booms:
        assert w["fcs"] == off["fcs"]                                  # forecast ids, payloads, revisions, times
        assert w["inputs"] == off["inputs"]                            # saved model inputs
        assert w["files"] == off["files"]                              # every served board file, byte for byte
        assert w["summary"] == off["summary"]
        for k in ("written", "unchanged", "skipped", "no_forecast", "why_none"):
            assert w["res"][k] == off["res"][k] and w["res2"][k] == off["res2"][k], k


def _slate_news(path, n_players=300, n_teams=30, history=0):
    """A slate archive; history = extra league-level change rows per subject (older than the slate), so the archive is
    as big as months of pgn-1 changes (league list + depth scans read every one of them)."""
    con = core.connect(path)
    teams = [f"T{t}" for t in range(n_teams)]
    if history:
        rows = []
        for h in range(history):
            at = f"2026-01-{1 + h * 18 // history:02d}T{h % 24:02d}:00:00Z"
            for i in range(n_players):
                sub = f"nba:player:espn:{1000 + i}"
                pay = json.dumps({"status": "Day-To-Day", "fantasy_status": "GTD", "type": "Ankle", "h": h})
                rows.append(("sports", LG, "injury", f"league:{LG}", sub, "", at, None, "t", f"i{h}{i}", pay, "pgn-1"))
                t = teams[(i // 10) % n_teams]
                dep = json.dumps({"team": t, "pos": "PG" if i % 10 < 5 else "SG", "depth": (i + h) % 5 + 1})
                rows.append(("sports", LG, "depth", f"team:{LG}:{t}", sub, "", at, None, "t", f"d{h}{i}", dep, "pgn-1"))
        con.executemany("INSERT INTO news (sport, league, kind, scope, subject, event, observed_at, start_at, source, "
                        "content_hash, payload, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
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
    """Measured cost on a realistic slate: 300 players on 15 games, 20 offers each (6,000 offers), on an archive of
    ~120k change rows. Pass 1 = first sight (every offer 'inserted'); pass 2 = the STEADY STATE 30 min later (every
    offer 'unchanged': made_at lookup, served-revision check, an as-of-now snapshot, no new news -> no rows). Time, peak
    Python memory, league scans per as-of, and FILE_OVERHEAD (counted bytes vs the real file) pinned."""
    news = _slate_news(tmp_path / "pgn.db", history=200)
    events = {f"nba:espn:{g}": SimpleNamespace(start_utc=START) for g in range(15)}

    def items(status, at):
        return [(f"r{i}", SimpleNamespace(platform="prizepicks" if i % 2 else "underdog", offer_id=f"pp:{i}",
                                          event_id=f"nba:espn:{(i % 300) // 20}",
                                          player_id=f"nba:player:espn:{1000 + i % 300}", stat="points",
                                          line=10.5 + i % 7),
                 ("g", f"nba:player:espn:{1000 + i % 300}"), "NY", f"fc-{i}", status, _fc(at)) for i in range(6000)]
    tracemalloc.start()
    rec = ro1.Recorder(LG, fitted, AT, "s", path=tmp_path / "cost.db", news_path=news)
    scans = []
    rec.ncon.set_trace_callback(lambda q: scans.append(q) if "event = ''" in q else None)
    rec.market(None, "points", items("inserted", AT), events)
    in_market = len(scans)
    out = rec.close()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert out["written"]["revision"] == 6000 and out["errors"] == 0 and out["time_skipped"] == 0
    assert in_market <= 2                                              # league list + league depth: one scan each
    assert out["cursor"]["used"] is False and len(scans) - in_market == 2   # close: the cursor's one-time build
    assert peak < 50_000_000 and out["spent_s"] < 30
    con = sqlite3.connect(tmp_path / "cost.db")
    assert con.execute("SELECT COUNT(*) FROM ro1_snapshots").fetchone()[0] == 300     # one per player, shared
    con.close()
    size = (tmp_path / "cost.db").stat().st_size
    ratio = size / out["bytes_written_total"]
    assert 0.8 <= ratio <= 1.1, ratio                                  # counted bytes = file growth (FILE_OVERHEAD)
    # steady state: 6,000 unchanged live revisions 30 min later
    later = "2026-01-31T21:30:00Z"
    scon = sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT PRIMARY KEY, known_at TEXT)")
    scon.executemany("INSERT INTO records VALUES (?, ?)", [(f"fc-{i}", AT) for i in range(6000)])
    icon = sqlite3.connect(":memory:")
    icon.execute("CREATE TABLE inputs (forecast_id TEXT, model_version TEXT, offer_record_id TEXT, forecast_at TEXT)")
    icon.execute("CREATE INDEX inputs_offer ON inputs (offer_record_id)")
    icon.executemany("INSERT INTO inputs VALUES (?, 'sm-1', ?, ?)", [(f"fc-{i}", f"r{i}", AT) for i in range(6000)])
    tracemalloc.start()
    rec = ro1.Recorder(LG, fitted, later, "s", path=tmp_path / "cost.db", news_path=news)
    scans2 = []
    rec.ncon.set_trace_callback(lambda q: scans2.append(q) if "GROUP BY" in q else None)
    rec.market(scon, "points", items("unchanged", later), events, icon)
    out2 = rec.close()
    peak2 = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert out2["unchanged_inputs"] == 6000 and out2["written"] == {"revision": 0, "update": 0}
    # incremental: the steady state never rescans the archive - cursor state + rows above its mark only
    assert out2["cursor"] == {"used": True, "full_reads": 0, "delta_reads": 2}
    # (trace SQL is expanded; the cursor save's id-range query - rows above the old mark only - is not a rescan)
    assert not [q for q in scans2 if "event = ''" in q and "observed_at <=" in q and " AND id > " not in q]
    assert out2["errors"] == 0 and out2["superseded_link"] == 0 and out2["time_skipped"] == 0
    assert peak2 < 50_000_000 and out2["spent_s"] < 30
    print(json.dumps({"offers": 6000, "players": 300, "archive_rows": 120000 + 600,
                      "first_sight_s": out["spent_s"], "steady_state_s": out2["spent_s"],
                      "peak_py_mb": round(max(peak, peak2) / 1e6, 2), "bytes_counted": out["bytes_written_total"],
                      "db_file_bytes": size, "file_over_counted": round(ratio, 3),
                      "file_bytes_per_offer_row": round(size / 6000)}))


def test_step0_audit_is_read_only_counts_only(tmp_path, monkeypatch, fitted):
    import hashlib
    # RSS belongs to the whole pytest process, including previous suites.
    # Exercise the real 400 MB boundary deterministically. The next test
    # covers a process over the limit and must still see a partial audit.
    monkeypatch.setattr(ro1, "_rss_mb", lambda: 400.0)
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
    assert "stopped_over_memory" not in nba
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


def test_audit_stops_over_its_memory_cap_with_a_partial_result_and_writes_nothing(tmp_path, monkeypatch, fitted):
    import hashlib
    news = _news(tmp_path / "pgn.db")
    _world(tmp_path, monkeypatch, "on", "1", news, fitted)
    d = tmp_path / "on"
    files = [news, d / "canonical.db", d / "model" / "forecasts.db"]
    before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    monkeypatch.setattr(ro1, "_rss_mb", lambda: 401.0)  # just over the real limit
    res = ro1.audit(data_dir=d, news_path=news, since="2026-01-01T00:00:00Z", leagues=("nba",), max_mb=400)
    nba = res["leagues"]["nba"]
    assert nba["stopped_over_memory"] == {"rss_mb": 401.0, "props_done": 0} and nba["props"]["n"] == 0
    assert nba["truncated"] is False and nba["identities"] == 2
    monkeypatch.setattr(ro1, "_rss_mb", lambda: 50.0)              # under the cap: runs, but cut at 1 identity
    cut = ro1.audit(data_dir=d, news_path=news, since="2026-01-01T00:00:00Z", leagues=("nba",), max_props=1)
    assert cut["leagues"]["nba"]["truncated"] is True and cut["leagues"]["nba"]["props"]["n"] == 1
    assert [hashlib.sha256(f.read_bytes()).hexdigest() for f in files] == before          # nothing written


# ------------------------------------------------------------- owner correction 4: timestamps, cursor, restart, caps
def _clock_at(monkeypatch, t):
    """The ledger's wall clock (its stamp time AFTER the read) pinned for a test."""
    monkeypatch.setattr(ro1, "_now", lambda: t)


def test_box_rows_are_never_backdated_to_the_game_date(tmp_path, monkeypatch):
    """history.db keeps no first-fetch time. A box game counts for an as-of only through the ro-1 ledger's first sight
    of its content: the catch-up revision row (as of an old made_at) gets NO box input although the rows sit in
    history.db and every game started weeks earlier; the next run's update row has them, observed_at = the stamp,
    source_at = the game start."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db", extra_after=False)
    sdb = tmp_path / "shadow.db"
    item = ("rid1", _offer(), ("g", P0), "NY", "fc-1", "inserted", _fc(AT))
    _clock_at(monkeypatch, "2026-01-31T21:00:40Z")                   # this run's reads happen after its forecast_at
    rec = ro1.Recorder(LG, hcon, AT, "smsha", path=sdb, news_path=news)
    assert rec.market(None, "points", [item], _events()) == 1
    out = rec.close()
    assert out["box_stamped"] == 40 and out["box_ledger_games"] == 40
    r0 = ro1.rows(sdb)[0]
    assert {"prev_game", "team_games_missed", "starter_prev", "min_recent", "teammates_out"} <= set(r0["missing"])
    assert not {"prev_game", "team_games_missed", "min_recent", "starter_prev"} & set(r0["inputs"])
    note = [u for u in r0["unverified"] if u["name"] == "box_unstamped"]
    assert note and note[0]["value"]["games"] > 0 and "timing-unverified" in note[0]["timing"]
    assert r0["role"]["team_games_missed"] is None and r0["role"]["starter_prev"] is None
    # next run: the same live revision, stamps now before the as-of -> one update row with the box inputs
    _clock_at(monkeypatch, "2026-01-31T21:30:40Z")
    scon, icon = _stores()
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "smsha", path=sdb, news_path=news)
    assert rec.market(scon, "points", [item[:5] + ("unchanged", _fc("2026-01-31T21:30:00Z"))], _events(), icon) == 1
    assert rec.close()["box_stamped"] == 0                             # content unchanged: no new stamp
    r1 = ro1.rows(sdb)[1]
    assert r1["capture"] == "update" and r1["as_of"] == "2026-01-31T21:30:00Z"
    pg = r1["inputs"]["prev_game"]
    assert pg["observed_at"] == "2026-01-31T21:00:40Z"                # first sight, never the game date
    assert pg["source_at"] == "2026-01-18T00:00:00Z" and pg["source_at"] != pg["observed_at"]
    assert r1["inputs"]["min_recent"]["observed_at"] == "2026-01-31T21:00:40Z"
    assert r1["inputs"]["teammates_out"]["observed_at"] == "2026-01-31T21:00:40Z"   # its rotation games' stamp
    assert r1["role"]["team_games_missed"] == 0 and not [u for u in r1["unverified"] if u["name"] == "box_unstamped"]
    assert ro1.check_times(r1["inputs"], r1["as_of"], START) is None
    con = sqlite3.connect(sdb)
    for sql in ("UPDATE ro1_box_seen SET first_seen_at = '2000-01-01T00:00:00Z'", "DELETE FROM ro1_box_seen"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(sql)
    con.close()


def test_a_corrected_box_gets_a_new_stamp_and_is_unverified_before_it(tmp_path, monkeypatch):
    """A re-parsed / corrected box (history.db rewrites in place) is NEW content: a new ledger row at the later read; an
    as-of between the two sights cannot use the game (its current content was not in our store yet)."""
    hcon = _hist(tmp_path)
    sdb = tmp_path / "s.db"
    monkeypatch.setattr(ro1, "RESTAMP_DAYS", 100000)                   # the fixture games count as recent
    con = ro1.db(sdb)
    _clock_at(monkeypatch, "2026-01-20T00:00:00Z")
    seen, st = ro1.stamp_box(con, hcon, LG, "2025-01-01T00:00:00Z")
    assert st["stamped"] == 40 and seen["nba:espn:9039"] == "2026-01-20T00:00:00Z"
    assert ro1.stamp_box(con, hcon, LG, "2025-01-01T00:00:00Z")[1]["stamped"] == 0      # unchanged: nothing new
    hcon.execute("UPDATE nba_pg SET min = 40 WHERE game_id = 'nba:espn:9039' AND player_id = ?", (P0,))
    _clock_at(monkeypatch, "2026-01-31T20:00:00Z")
    seen, st = ro1.stamp_box(con, hcon, LG, "2025-01-01T00:00:00Z")
    assert st["stamped"] == 1 and seen["nba:espn:9039"] == "2026-01-31T20:00:00Z"
    assert con.execute("SELECT COUNT(*) FROM ro1_box_seen WHERE game_id = 'nba:espn:9039'").fetchone()[0] == 2
    con.close()
    news = ro1.News(ro1.news_con(_news(tmp_path / "pgn.db", extra_after=False)), LG)
    box = ro1.Box(hcon, LG, seen=seen)
    before = ro1.snapshot(LG, news, box, P0, P0, EV, START, "2026-01-31T19:00:00Z", "NY")
    assert before[0]["prev_game"]["value"]["game_id"] == "nba:espn:9038"   # 9039's current content: not yet seen
    assert [u["value"]["games"] for u in before[2] if u["name"] == "box_unstamped"] == [1]
    after = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NY")
    assert after[0]["prev_game"]["value"]["game_id"] == "nba:espn:9039"
    assert after[0]["prev_game"]["observed_at"] == "2026-01-31T20:00:00Z"


def test_source_time_is_kept_but_availability_is_our_first_observation(tmp_path):
    """ESPN dates an entry (source_at) before the forecast, but our collector first read it after: the entry is NOT
    available at the forecast (no backdating); at a later as-of it is, with both times stored side by side."""
    p = _news(tmp_path / "pgn.db", extra_after=False)
    con = core.connect(p)
    core.observe(con, "sports", LG, "injury", f"league:{LG}",
                 {(P1, ""): {"name": "P1", "status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"},
                  (P0, ""): {"name": "P0", "status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10",
                             "espn_date": "2026-01-30T10:00Z"}},
                 observed_at="2026-01-31T22:00:00Z", full=True)
    core.observe(con, "sports", LG, "game_injury", f"event:{LG}:1",
                 {(P0, "1"): {"status": "Out", "type": "Knee", "espn_date": "2026-01-31T09:00Z"}},
                 observed_at="2026-01-31T22:05:00Z", start_at=START, full=True)
    con.close()
    hcon = _hist(tmp_path)
    news, box = ro1.News(ro1.news_con(p), LG), _box(hcon, LG)
    early = ro1.snapshot(LG, news, box, P0, P0, EV, START, AT, "NY")
    assert early[0]["injury"]["value"]["fantasy_status"] == "GTD" and early[3]["injury_out"] is False
    assert early[0]["injury"]["source_at"] is None and early[0]["injury"]["source_at_why"]
    assert "game_injury" in early[1]
    late = ro1.snapshot(LG, news, box, P0, P0, EV, START, "2026-01-31T22:30:00Z", "NY")
    inj, gi = late[0]["injury"], late[0]["game_injury"]
    assert inj["source_at"] == "2026-01-30T10:00Z" and inj["observed_at"] == "2026-01-31T22:00:00Z"
    assert gi["source_at"] == "2026-01-31T09:00Z" and gi["observed_at"] == "2026-01-31T22:05:00Z"
    assert late[3]["injury_out"] is True
    for name, v in late[0].items():                                     # every input names both times
        assert "source_at" in v and "observed_at" in v, name
        assert v["source_at"] is not None or v.get("source_at_why"), name
    # availability is observed_at alone: a source time after the as-of never rejects, an observation after it always does
    assert ro1.check_times({"x": {"observed_at": "2026-01-31T20:00:00Z", "source_at": "2026-02-05T00:00:00Z"}},
                           AT, START) is None
    assert ro1.check_times({"x": {"observed_at": "2026-01-31T21:00:01Z", "source_at": "2026-01-01T00:00:00Z"}},
                           AT, START) == "x"


_KILL_SCRIPT = r'''
import os, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from sports.model import ro1
from sports.tests import test_ro1 as T
tmp, kill_after = Path(sys.argv[2]), int(sys.argv[3])
hcon = T._hist(tmp / "h")
ro1.BATCH_ROWS = 3
real, calls = ro1.Recorder._write, {"n": 0}
def write(self, *a, **k):
    calls["n"] += 1
    if calls["n"] > kill_after:
        os._exit(9)                       # a hard kill mid-batch: no rollback, no close, no flush
    return real(self, *a, **k)
ro1.Recorder._write = write
rec = ro1.Recorder(T.LG, hcon, T.AT, "s", path=tmp / "shadow.db", news_path=tmp / "pgn.db")
rec.market(None, "points", T._kill_items(), T._events())
rec.close()
'''


def _kill_items():
    return [(f"rid{i}", _offer(f"pp:{i}"), ("g", P0), "NY", f"fc-{i}", "inserted", _fc(AT)) for i in range(10)]


def test_killed_mid_run_leaves_no_partial_rows_and_a_rerun_converges(tmp_path):
    """A hard kill (os._exit) after 8 of 10 writes, batches of 3: only the two committed batches (6 rows) exist, each
    with its snapshot and its bytes in ro1_meta; the cursor never moved; the rerun writes exactly the 4 missing rows
    (no duplicate); a replay of the same run writes nothing."""
    import subprocess
    import sys
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[2]
    (tmp_path / "h").mkdir()
    _news(tmp_path / "pgn.db")
    script = tmp_path / "kill.py"
    script.write_text(_KILL_SCRIPT, encoding="utf-8")
    r = subprocess.run([sys.executable, str(script), str(root), str(tmp_path), "8"], cwd=str(root),
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 9, r.stderr[-2000:]
    sdb = tmp_path / "shadow.db"
    con = sqlite3.connect(sdb)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT COUNT(*) FROM ro1_inputs").fetchone()[0] == 6
    assert con.execute("SELECT COUNT(*) FROM ro1_inputs i LEFT JOIN ro1_snapshots s ON s.inputs_sha = i.inputs_sha "
                       "WHERE s.inputs_sha IS NULL").fetchone()[0] == 0
    killed_bytes = int(dict(con.execute("SELECT k, v FROM ro1_meta").fetchall())["bytes_written"])
    assert killed_bytes > 0 and con.execute("SELECT COUNT(*) FROM ro1_cursor").fetchone()[0] == 0
    stamps = con.execute("SELECT COUNT(*) FROM ro1_box_seen").fetchone()[0]
    assert stamps == 40                                                # its own committed transaction at start
    con.close()
    hcon = datasets.connect(tmp_path / "h" / "history.db")             # the killed run's history, unchanged
    rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=tmp_path / "pgn.db")
    assert rec.market(None, "points", _kill_items(), _events()) == 4
    out = rec.close()
    assert out["written"] == {"revision": 4, "update": 0} and out["box_stamped"] == 0
    con = sqlite3.connect(sdb)
    n, distinct = con.execute("SELECT COUNT(*), COUNT(DISTINCT sm1_forecast_id || offer_key || as_of) FROM "
                              "ro1_inputs").fetchone()
    assert n == distinct == 10
    assert con.execute("SELECT COUNT(*) FROM ro1_cursor").fetchone()[0] == 1
    con.close()
    rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=tmp_path / "pgn.db")   # the same run replayed
    assert rec.market(None, "points", _kill_items(), _events()) == 0
    rec.close()
    assert len(ro1.rows(sdb)) == 10


def test_rollback_restores_the_in_memory_totals(tmp_path, monkeypatch):
    """A lock in the middle of a batch: the open batch is rolled back AND the in-memory written / bytes totals come back
    to what the database holds (they used to stay incremented)."""
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    sdb = tmp_path / "s.db"
    monkeypatch.setattr(ro1, "BATCH_ROWS", 3)
    rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=news)
    real, calls = ro1.Recorder._write, {"n": 0}

    def write(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 5:
            raise sqlite3.OperationalError("database is locked")
        return real(self, *a, **k)
    monkeypatch.setattr(ro1.Recorder, "_write", write)
    n = rec.market(None, "points", _kill_items(), _events())
    db_bytes = ro1._meta(rec.con, "bytes_written")
    out = rec.close()
    assert out["dead"] == "lock" and n == 3 and out["written"] == {"revision": 3, "update": 0}
    assert out["bytes_written_total"] == db_bytes and len(ro1.rows(sdb)) == 3


def test_per_run_row_and_byte_caps_are_hit_and_counted(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path / "pgn.db")
    monkeypatch.setenv("SPORTS_RO1_RUN_ROWS", "2")
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "a.db", news_path=news)
    assert rec.market(None, "points", _kill_items(), _events()) == 2
    out = rec.close()
    assert out["run_capped"] == 8 and out["run_rows"] == 2
    meta = dict(sqlite3.connect(tmp_path / "a.db").execute("SELECT k, v FROM ro1_meta").fetchall())
    assert meta["run_capped"] == "8"
    monkeypatch.delenv("SPORTS_RO1_RUN_ROWS")
    monkeypatch.setenv("SPORTS_RO1_RUN_MB", "0.000001")                  # 1 byte: the first row passes, then capped
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "b.db", news_path=news)
    assert rec.market(None, "points", _kill_items(), _events()) == 1
    out = rec.close()
    assert out["run_capped"] == 9 and out["run_bytes"] > 1
    # a new run starts a new per-run allowance (the total cap SPORTS_RO1_MAX_MB is the cross-run bound)
    rec = ro1.Recorder(LG, hcon, AT, "s", path=tmp_path / "b.db", news_path=news)
    assert rec.market(None, "points", _kill_items(), _events()) == 1
    rec.close()


def _diff_runs(tmp_path, monkeypatch, cursor):
    """A scripted week of archive changes, ro-1 run after each, cursor on or off. Covers: a teammate ruled out, a depth
    change, a list going stale (freshness expiry, no new row at all), a tombstone, a row inserted AFTER the cursor was
    saved with an observed_at BEFORE it (late writer), and a later event."""
    monkeypatch.setenv("SPORTS_RO1_CURSOR", "1" if cursor else "0")
    _clock_at(monkeypatch, "2026-01-20T00:00:00Z")
    hcon = _hist(tmp_path)
    p = tmp_path / "pgn.db"
    _lineup_news(p)
    start = "2026-02-04T00:00:00Z"
    events = {EV: SimpleNamespace(start_utc=start)}
    sdb = tmp_path / f"s{int(cursor)}.db"
    steps = [
        ("2026-01-31T21:00:00Z", None),
        ("2026-01-31T23:00:00Z", lambda c: (core.observe(c, "sports", LG, "injury", f"league:{LG}", {
            (P1, ""): {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"},
            (P2, ""): {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"}},
            observed_at="2026-01-31T22:00:00Z", full=True),
            core.observe(c, "sports", LG, "injury", f"league:{LG}", {     # already in the archive, observed AFTER
                (P1, ""): {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-20"}},   # the next 2 runs
                observed_at="2026-02-01T13:00:00Z", full=False))),
        ("2026-02-01T12:00:00Z", lambda c: core.observe(c, "sports", LG, "depth", f"team:{LG}:NY", {
            (P0, ""): {"team": "NY", "pos": "PG", "depth": 1}, (P2, ""): {"team": "NY", "pos": "PG", "depth": 2}},
            observed_at="2026-02-01T11:00:00Z", full=True)),
        ("2026-02-02T23:00:00Z", None),                              # list unchanged > 24 h: stale, no new row
        ("2026-02-03T01:00:00Z", lambda c: core.observe(c, "sports", LG, "injury", f"league:{LG}", {
            (P2, ""): {"status": "Out", "fantasy_status": "OUT", "return_date": "2026-02-10"}},
            observed_at="2026-02-03T00:30:00Z", full=True)),         # P1 tombstoned, list fresh again
        ("2026-02-03T03:00:00Z", lambda c: core.observe(c, "sports", LG, "injury", f"league:{LG}", {
            (P0, ""): {"status": "Day-To-Day", "fantasy_status": "GTD"}},
            observed_at="2026-02-03T00:45:00Z", full=False)),        # late writer: observed before the saved cursor
    ]
    reads = []
    for i, (at, change) in enumerate(steps):
        if change:
            c = core.connect(p)
            change(c)
            c.close()
        status = "inserted" if i == 0 else "unchanged"
        scon, icon = _stores()
        rec = ro1.Recorder(LG, hcon, at, "s", path=sdb, news_path=p)
        items = [("rid1", _offer(), ("g", P0), "NY", "fc-1", status, _fc(at)),
                 ("rid2", SimpleNamespace(platform="underdog", offer_id="u:2", event_id=EV, player_id=P2,
                                          stat="points", line=9.5), ("g", P2), "NY", "fc-2", status, _fc(at))]
        icon.execute("INSERT INTO inputs VALUES ('fc-2', 'sm-1', 'rid2', ?)", (AT,))
        scon.execute("INSERT INTO records VALUES ('fc-2', ?)", (AT,))
        rec.market(scon, "points", items, events, icon)
        reads.append(rec.close()["cursor"])
    keep = ("league", "event_id", "player_id", "offer_key", "sm1_forecast_id", "made_at", "as_of", "capture",
            "inputs_sha", "inputs", "missing", "unverified", "role", "reads")
    return [{k: r[k] for k in keep} for r in ro1.rows(sdb)], reads


def test_cursor_and_full_read_write_identical_rows(tmp_path, monkeypatch):
    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    on, on_reads = _diff_runs(tmp_path / "on", monkeypatch, True)
    off, off_reads = _diff_runs(tmp_path / "off", monkeypatch, False)
    assert on == off
    caps = [r["capture"] for r in on]
    assert caps.count("revision") == 2 and caps.count("update") >= 6, caps   # the script really moves the inputs
    roles = [(r["player_id"], r["as_of"], r["role"]["injury_out"]) for r in on if r["player_id"] == P0]
    assert (P0, "2026-02-02T23:00:00Z", None) in roles                   # freshness expiry seen without a new row
    p1 = {r["as_of"]: [m["desig"]["return_date"] for m in r["inputs"]["teammates_out"]["value"]["out"]
                       if m["player_id"] == P1] for r in on if r["player_id"] == P0 and "teammates_out" in r["inputs"]}
    assert p1["2026-02-01T12:00:00Z"] == ["2026-02-10"] and p1["2026-02-02T23:00:00Z"] == ["2026-02-20"]
    assert any(r["role"]["higher_rank_out"] is True for r in on if r["player_id"] == P0)
    assert all(not x["used"] for x in off_reads) and all(x["delta_reads"] == 0 for x in off_reads)
    assert not on_reads[0]["used"] and all(x["used"] and x["full_reads"] == 0 and x["delta_reads"] > 0
                                           for x in on_reads[1:])


def test_cursor_resets_when_the_archive_is_replaced(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    p = _news(tmp_path / "pgn.db", extra_after=False)
    sdb = tmp_path / "s.db"
    rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=p)
    rec.close()
    assert sqlite3.connect(sdb).execute("SELECT news_hw FROM ro1_cursor").fetchone()[0] > 0
    p.unlink()
    for suf in ("-wal", "-shm"):
        (tmp_path / f"pgn.db{suf}").unlink(missing_ok=True)
    _lineup_news(p)                                                    # a rebuilt archive: ids restart
    rec = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "s", path=sdb, news_path=p)
    out = rec.close()
    assert out["cursor_reset"] == 1 and out["cursor"]["used"] is False
    con = ro1.db(sdb)
    base, reset = ro1.load_cursor(con, ro1.news_con(p), LG)
    assert reset is False and base.as_of == "2026-01-31T21:30:00Z"     # rebuilt from the new archive at close
    assert set(base.rows["injury"]) == {(f"league:{LG}", P1)}
    con.close()


def test_cursor_never_moves_backwards(tmp_path):
    """A rerun with an OLDER forecast_at (manual replay) must not rewrite the cursor: the mark was computed for the later
    as-of, so pairing it with the earlier one would admit rows observed after that earlier time."""
    hcon = _hist(tmp_path)
    p = _news(tmp_path / "pgn.db")                                    # rows observed at 22:00 and 23:10 too
    sdb = tmp_path / "s.db"
    ro1.Recorder(LG, hcon, "2026-01-31T23:30:00Z", "s", path=sdb, news_path=p).close()
    con = sqlite3.connect(sdb)
    first = con.execute("SELECT as_of, news_hw FROM ro1_cursor").fetchone()
    con.close()
    rec = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=p)
    assert rec.base.as_of == "2026-01-31T23:30:00Z"
    snap = ro1.snapshot(LG, rec.news, rec.box, P0, P0, EV, START, AT, "NY")
    assert snap[3]["injury_out"] is False and rec.news.full_reads >= 1      # older as-of: full read, never the delta
    rec.close()
    con = sqlite3.connect(sdb)
    assert con.execute("SELECT as_of, news_hw FROM ro1_cursor").fetchone() == first
    con.close()


def test_unstamped_team_game_makes_games_missed_unknown_not_low(tmp_path):
    """P0 sat out NY's last game (no box row of his) and that game's box was first seen by ro-1 AFTER the as-of: the
    count would read 0 with a valid observed_at if the game were silently dropped. It is unknown instead, with a
    timing-unverified note; once the stamp is before the as-of the count is 1."""
    hcon = _hist(tmp_path)
    hcon.execute("DELETE FROM nba_pg WHERE game_id = 'nba:espn:9039' AND player_id = ?", (P0,))
    hcon.commit()
    news = ro1.News(ro1.news_con(_news(tmp_path / "pgn.db", extra_after=False)), LG)
    seen = _stamps(hcon, LG)
    seen["nba:espn:9039"] = "2026-01-31T21:00:30Z"                     # first seen just after AT
    inputs, missing, unverified, role, _ = ro1.snapshot(LG, news, ro1.Box(hcon, LG, seen=seen), P0, P0, EV, START, AT,
                                                        "NY")
    assert inputs["prev_game"]["value"]["game_id"] == "nba:espn:9038"
    assert "team_games_missed" in missing and "team_games_missed" not in inputs and role["team_games_missed"] is None
    assert [u["value"]["games"] for u in unverified if u["name"] == "team_games_unstamped"] == [1]
    assert not [u for u in unverified if u["name"] == "box_unstamped"]   # his own rows are all stamped
    later = ro1.snapshot(LG, news, ro1.Box(hcon, LG, seen=seen), P0, P0, EV, START, "2026-01-31T21:30:00Z", "NY")
    assert later[3]["team_games_missed"] == 1 and later[0]["team_games_missed"]["observed_at"] == "2026-01-31T21:00:30Z"


# ------------------------------------------------------------------------- combined-1204 review (2026-12-04)
class _InjectAfterMin:
    """A pgn-1 connection whose first MIN(id) query lets a writer commit right after it answers (what pgn-1, a LIGHT job
    beside model-forward, can do between two autocommit SELECTs: each has its own WAL snapshot)."""

    class _Rows:
        def __init__(self, rows):
            self.rows = rows

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def __iter__(self):
            return iter(self.rows)

    def __init__(self, con, write):
        self.con, self.write, self.done = con, write, False

    def execute(self, sql, *a):
        cur = self.con.execute(sql, *a)
        if "MIN(id)" in sql and not self.done:
            rows = cur.fetchall()
            self.done = True
            self.write()
            return self._Rows(rows)
        return cur

    def __getattr__(self, k):
        return getattr(self.con, k)


def test_cursor_mark_ignores_a_row_committed_between_its_two_reads(tmp_path):
    """A depth change observed AFTER the as-of, committed between _mark's reads, must not become the mark: the cursor's
    state rows would then carry post-as-of depth (undetectable: league_depth keeps no change time). MAX(id) is read first,
    the first late row is looked for at or below it, and the state-row query also requires observed_at <= as_of."""
    p = _news(tmp_path / "pgn.db", extra_after=False)              # every row observed at or before AT
    base_max = sqlite3.connect(p).execute("SELECT MAX(id) FROM news").fetchone()[0]

    def late():
        c = core.connect(p)
        core.observe(c, "sports", LG, "depth", f"team:{LG}:NY", {(P2, ""): {"team": "NY", "pos": "PG", "depth": 1}},
                     observed_at="2026-01-31T22:30:00Z", full=True)          # P0 dropped from the chart AFTER AT
        c.close()

    ncon = _InjectAfterMin(ro1.news_con(p), late)
    hw, _ = ro1._mark(ncon, 0, AT)
    assert hw == base_max
    assert sqlite3.connect(p).execute("SELECT MAX(id) FROM news").fetchone()[0] > base_max   # the late row is there
    con = ro1.db(tmp_path / "s.db")
    con.execute("BEGIN IMMEDIATE")
    assert ro1.save_cursor(con, ro1.news_con(p), LG, AT, None) is True
    con.commit()
    assert con.execute("SELECT news_hw FROM ro1_cursor").fetchone()[0] == base_max
    assert not con.execute("SELECT 1 FROM ro1_cursor_rows WHERE observed_at > ?", (AT,)).fetchall()
    base, _ = ro1.load_cursor(con, ro1.news_con(p), LG)
    full = ro1.News(ro1.news_con(p), LG).team_depth(f"team:{LG}:NY", AT)
    assert ro1.News(ro1.news_con(p), LG, base).team_depth(f"team:{LG}:NY", AT) == full
    assert P0 in json.dumps(full, default=str)                        # the read at AT still lists P0 (depth 2)
    con.close()


def test_overlapping_runs_never_move_the_cursor_back(tmp_path):
    """Two model-forward runs overlap (a manual `fwd run` beside the scheduled one): both load the same cursor, the NEWER one
    closes first. The older one must not rewrite the cursor to its as-of under the newer run's state rows: it is skipped
    and counted (cursor_stale); its counters are still flushed."""
    hcon = _hist(tmp_path)
    p = _news(tmp_path / "pgn.db")                                    # rows observed at 22:00 and 23:10 too
    sdb = tmp_path / "s.db"
    ro1.Recorder(LG, hcon, "2026-01-31T16:00:00Z", "s", path=sdb, news_path=p).close()        # C0
    a = ro1.Recorder(LG, hcon, AT, "s", path=sdb, news_path=p)                                  # F1 = 21:00
    b = ro1.Recorder(LG, hcon, "2026-01-31T23:30:00Z", "s", path=sdb, news_path=p)            # F2 = 23:30
    assert a.base.as_of == b.base.as_of == "2026-01-31T16:00:00Z"
    assert b.close()["cursor_stale"] == 0
    con = sqlite3.connect(sdb)
    newer = con.execute("SELECT as_of, news_hw FROM ro1_cursor").fetchone()
    con.close()
    out = a.close()
    assert out["cursor_stale"] == 1 and out["errors"] == 0
    con = sqlite3.connect(sdb)
    assert con.execute("SELECT as_of, news_hw FROM ro1_cursor").fetchone() == newer == ("2026-01-31T23:30:00Z", newer[1])
    assert dict(con.execute("SELECT k, v FROM ro1_meta").fetchall()).get("cursor_stale") == "1"
    assert not con.execute("SELECT 1 FROM ro1_cursor_rows WHERE observed_at > ?", (newer[0],)).fetchall()
    con.close()


def test_a_start_up_failure_is_reported_not_silent(tmp_path, monkeypatch):
    """ro-1 failing to start (shadow.db lock / permissions) used to return None - the same as switched off - so fwd's
    ro1_capture could not show it. Now the recorder is a stub that captures nothing and reports the error at close."""
    monkeypatch.setattr(ro1, "db", lambda *a, **k: (_ for _ in ()).throw(PermissionError("denied")))
    rec = forward._ro1_recorder(None, "nba", AT, "x")
    assert rec is not None and rec.market(None, "points", [], {}) == 0
    out = rec.close()
    assert out["enabled"] is True and out["error"] == "PermissionError: denied" and out["errors"] == 1
    monkeypatch.setenv("SPORTS_SHADOW_RO1", "0")
    assert forward._ro1_recorder(None, "nba", AT, "x") is None                 # off stays None (no report)


def test_cursor_rebuilds_when_a_large_archive_is_replaced_by_a_smaller_one(tmp_path):
    """A replaced pgn-1 archive restarts its ids: the stored mark (from the old, larger archive) fails load_cursor's check
    and must not be read as a newer cursor by the save's stale check - the cursor is rebuilt from the new archive at close
    (cursor_stale 0), not skipped every run until the new archive outgrows the old mark."""
    hcon = _hist(tmp_path)
    p = tmp_path / "pgn.db"
    _news(p)
    c = core.connect(p)
    for i in range(40):                                               # make the old archive's mark large
        core.observe(c, "sports", LG, "depth", f"team:{LG}:BOS{i}", {(f"nba:player:espn:x{i}", ""): {"team": "BOS", "pos": "C",
                                                                                                  "depth": 1}},
                     observed_at="2026-01-20T10:00:00Z", full=True)
    c.close()
    sdb = tmp_path / "s.db"
    ro1.Recorder(LG, hcon, "2026-01-31T23:30:00Z", "s", path=sdb, news_path=p).close()
    old_hw = sqlite3.connect(sdb).execute("SELECT news_hw FROM ro1_cursor").fetchone()[0]
    p.unlink()
    for suf in ("-wal", "-shm"):
        (tmp_path / f"pgn.db{suf}").unlink(missing_ok=True)
    _lineup_news(p)                                                    # a smaller rebuilt archive: ids restart
    new_max = sqlite3.connect(p).execute("SELECT MAX(id) FROM news").fetchone()[0]
    assert new_max < old_hw
    out = ro1.Recorder(LG, hcon, "2026-01-31T21:30:00Z", "s", path=sdb, news_path=p).close()
    assert out["cursor_reset"] == 1 and out["cursor_stale"] == 0 and out["errors"] == 0
    con = ro1.db(sdb)
    base, reset = ro1.load_cursor(con, ro1.news_con(p), LG)
    assert reset is False and base.as_of == "2026-01-31T21:30:00Z" and base.hw <= new_max     # rebuilt from the new archive
    assert not con.execute("SELECT 1 FROM ro1_cursor_rows WHERE news_id > ?", (new_max,)).fetchall()
    con.close()
