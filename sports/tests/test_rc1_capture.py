"""rc-1 NFL role / availability capture: default OFF, writes only its own file, point-in-time inputs (history known
before forecast_at, news observed before forecast_at), change-only rows, never raises into the forecast run, size cap,
retention, paged read path."""
import json
import sqlite3
from types import SimpleNamespace

import pregame_news as core
import pytest

from sports import config
from sports.model import datasets, forward, rc1

AT = "2026-11-20T15:00:00Z"
START = "2026-11-23T18:00:00Z"


def _hist(tmp_path):
    con = datasets.connect(tmp_path / "history.db")
    games = [("2026_08_KC_BUF", 2026, "2026-11-02T18:00:00Z", "2026-11-03T00:00:00Z"),
             ("2026_09_KC_DEN", 2026, "2026-11-09T18:00:00Z", "2026-11-10T00:00:00Z"),
             ("2026_10_KC_LV", 2026, "2026-11-16T18:00:00Z", "2026-11-16T23:59:00Z"),
             ("2026_11_KC_LAC", 2026, "2026-11-19T18:00:00Z", "2026-11-21T00:00:00Z"),   # known AFTER forecast_at
             ("2025_10_KC_BUF", 2025, "2025-11-16T18:00:00Z", "2025-11-17T00:00:00Z")]   # other season
    for gid, season, start, known in games:
        con.execute("INSERT INTO games (league, game_id, season, season_type, start_utc, home, away, status, source, "
                    "observed_at, known_at) VALUES ('nfl',?,?,'REG',?,'KC',?,'final','test',?,?)",
                    (gid, season, start, gid[-3:].strip("_"), known, known))
        con.execute("INSERT INTO nfl_tg (game_id, team, targets, carries, pass_att) VALUES (?,?,?,?,?)",
                    (gid, "KC", 35.0, 25.0, 37.0))
        for pid, espn, pos, t, c, pa in (("00-0001", "111", "WR", 9.0, 0.0, 0.0), ("00-0002", "222", "RB", 3.0, 18.0, 0.0),
                                         ("00-0003", "333", "QB", 0.0, 3.0, 37.0), ("00-0004", "444", "OL", 0.0, 0.0, 0.0)):
            con.execute("INSERT INTO nfl_pg (game_id, player_id, espn_id, position, team, season, targets, carries, "
                        "pass_att, rec, rec_yds, rush_yds, pass_yds, offense_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (gid, pid, espn, pos, "KC", season, t, c, pa, t * 0.6, t * 8, c * 4, pa * 7, 0.8))
    con.execute("INSERT INTO files (name, fetched_at) VALUES ('stats_player_week_2026.csv', '2026-11-20T06:00:00Z')")
    con.commit()
    return con


def _news(tmp_path, monkeypatch):
    p = tmp_path / "news.db"
    monkeypatch.setenv("PREGAME_NEWS", "1")
    con = core.connect(p)
    core.observe(con, "sports", "nfl", "injury", "league:nfl",
                 {("nfl:player:espn:222", ""): {"status": "questionable", "type": "ankle"}},
                 observed_at="2026-11-20T12:00:00Z", full=True)
    core.observe(con, "sports", "nfl", "injury", "league:nfl",                         # AFTER forecast_at: invisible
                 {("nfl:player:espn:222", ""): {"status": "out", "type": "ankle"}},
                 observed_at="2026-11-20T16:00:00Z", full=True)
    core.observe(con, "sports", "nfl", "depth", "team:nfl:KC",
                 {("nfl:player:espn:111", ""): {"pos": "WR", "depth": 1}}, observed_at="2026-11-20T10:00:00Z", full=True)
    con.execute("UPDATE current SET last_seen_at = '2026-11-20T14:45:00Z'")
    con.commit()
    con.close()
    return p


def _offer(line=5.5, offer_id="pp1"):
    return SimpleNamespace(platform="prizepicks", offer_id=offer_id, event_id="nfl:espn:401", player_id="nfl:player:espn:111",
                           stat="rec", scope="game", line=line, variant="standard", promotional=False,
                           listed_start_utc=START, offered_sides=lambda: ("over", "under"))


def _fc(fid="f1"):
    return SimpleNamespace(forecast_id=fid, model_version="sm-1", artifact_version="sm-1:abc", p_over=0.41, p_under=0.59,
                           p_push=0.0, chosen_side="under", projection_mean=5.1)


UROW = {"player_id": "00-0001", "team": "KC", "opp": "LAC", "home": 1, "season": 2026, "week": 12,
        "season_type": "REG", "position": "WR", "start_utc": START}


def _rows(db, kind=None):
    s = sqlite3.connect(db)
    q = "SELECT kind, payload, first_seen_at, last_seen_at FROM rc1_rows" + (" WHERE kind = ?" if kind else "")
    out = [(k, rc1.payload_of(p), a, b) for k, p, a, b in s.execute(q, (kind,) if kind else ())]
    s.close()
    return out


def test_flag_default_off_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(rc1.FLAG, raising=False)
    hcon = _hist(tmp_path)
    assert not rc1.enabled() and forward._rc1_recorder("nfl", hcon, AT) is None
    for v in ("0", "false", "", "maybe"):
        monkeypatch.setenv(rc1.FLAG, v)
        assert forward._rc1_recorder("nfl", hcon, AT) is None
    monkeypatch.setenv(rc1.FLAG, "1")
    assert forward._rc1_recorder("nba", hcon, AT) is None                      # NFL only
    assert not (config.DATA_DIR / "model" / "role_capture.db").exists()
    rec = forward._rc1_recorder("nfl", hcon, AT)
    assert isinstance(rec, rc1.Recorder)
    rec.close()
    assert (config.DATA_DIR / "model" / "role_capture.db").exists()            # its own file, nothing else


def test_point_in_time_inputs_and_change_only(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path, monkeypatch)
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=news)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    s1 = rec.close()
    assert s1["inserted"] == {"team": 2, "player": 1, "offer": 1} and not s1["errors"], s1
    assert s1["news_status"] == "ok"
    team = [p for k, p, *_ in _rows(db, "team") if p["team"] == "KC"][0]
    gids = [g["game_id"] for g in team["games"]]
    assert gids == ["2026_10_KC_LV", "2026_09_KC_DEN", "2026_08_KC_BUF"]     # known before AT, this season only
    assert set(team["players"]) == {"00-0001", "00-0002", "00-0003"}          # no-opportunity OL left out
    rb = team["players"]["00-0002"]["news"]
    assert [n["news"]["status"] for n in rb if n["kind"] == "injury"] == ["questionable"]   # the later "out" unseen
    pl = _rows(db, "player")[0][1]
    assert [h["game_id"] for h in pl["hist"]] == gids and pl["hist"][0]["tot"] == [35.0, 25.0, 37.0]
    assert [n["kind"] for n in pl["news"]] == ["depth"]
    off = _rows(db, "offer")[0][1]
    assert off["forecast_id"] == "f1" and off["line"] == 5.5 and off["variant"] == "standard"
    assert off["p_over"] == 0.41 and off["sides"] == ["over", "under"] and off["gsis_id"] == "00-0001"
    # identical second run -> no new state rows, validity extended, one more heartbeat
    at2 = "2026-11-20T15:15:00Z"
    rec = rc1.Recorder(hcon, at2, path=db, news_db=news)
    rec.add(_offer(), "rid1", _fc("f1b"), UROW, START)
    s2 = rec.close()
    assert s2["inserted"] == {} and s2["unchanged"] == {"team": 2, "player": 1, "offer": 1}, s2
    assert _rows(db, "offer")[0][1]["forecast_id"] == "f1"                    # first forecast of the unchanged revision
    assert all(b == at2 for *_, b in _rows(db))
    # a moved line -> exactly one new offer row
    rec = rc1.Recorder(hcon, "2026-11-20T15:30:00Z", path=db, news_db=news)
    rec.add(_offer(line=6.5), "rid2", _fc("f2"), UROW, START)
    assert rec.close()["inserted"] == {"offer": 1}
    s = sqlite3.connect(db)
    assert s.execute("SELECT COUNT(*) FROM rc1_runs").fetchone()[0] == 3
    s.close()


def test_missing_news_is_unknown_never_none(tmp_path):
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=tmp_path / "absent.db")
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    out = rec.close()
    assert out["news_status"] == "unknown" and "missing" in out["news_reason"]
    assert not (tmp_path / "absent.db").exists()                               # read-only: never created
    team = [p for k, p, *_ in _rows(db, "team") if p["team"] == "KC"][0]
    assert all(d["news"] == "unknown" for d in team["players"].values())
    assert _rows(db, "player")[0][1]["news"] == "unknown"


def test_stale_injury_report_flagged(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path, monkeypatch)
    rec = rc1.Recorder(hcon, "2026-11-22T15:00:00Z", path=tmp_path / "rc.db", news_db=news)
    assert rec.close()["news_status"] == "stale"


def test_errors_are_swallowed(tmp_path):
    rec = rc1.Recorder(None, AT, path=tmp_path / "rc.db", news_db=tmp_path / "none.db")
    rec.add(_offer(), "rid1", _fc(), UROW, START)                             # no history connection: counted, no raise
    rec.add(None, None, None, None, None)
    out = rec.close()
    assert out["errors"] and out["offers_seen"] == 2
    bad = rc1.Recorder(None, AT, path=tmp_path / "dir_not_file" / "x" / ".." , news_db=None)
    bad.add(_offer(), "r", _fc(), UROW, START)
    bad.close()                                                                # never raises


def test_size_cap_and_retention(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    from datetime import datetime, timezone
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    old = dict(UROW)
    rec.add(_offer(offer_id="old"), "r0", _fc("f0"), old, "2026-01-01T18:00:00Z")
    rec.close()
    assert len(_rows(db, "offer")) == 1
    monkeypatch.setenv(rc1.FLAG + "_MAX_MB", "0.000001")
    rec = rc1.Recorder(hcon, "2026-11-20T15:15:00Z", path=db, news_db=None, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    rec.add(_offer(offer_id="new"), "r1", _fc("f1"), UROW, START)
    out = rec.close()
    assert out["capped"] and out["capped_skips"] >= 1 and out["inserted"] == {}
    s = sqlite3.connect(db)
    assert s.execute("SELECT COUNT(*) FROM rc1_runs").fetchone()[0] == 2      # heartbeat still written
    assert int(s.execute("SELECT v FROM meta WHERE k = 'capped_skips'").fetchone()[0]) >= 1
    s.close()
    monkeypatch.delenv(rc1.FLAG + "_MAX_MB")
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None, now=datetime(2026, 7, 1, tzinfo=timezone.utc))
    out = rec.close()
    assert out["retention_deleted"] >= 1                                       # start 2026-01-01 < now - 150 days
    assert all(p["offer_id"] != "old" for _, p, *_ in _rows(db, "offer"))


def test_export_is_paged_and_capped(tmp_path, capsys, monkeypatch):
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    for i in range(3):
        rec = rc1.Recorder(hcon, f"2026-11-20T15:{10 + i}:00Z", path=db, news_db=None)
        rec.add(_offer(line=5.5 + i), f"r{i}", _fc(f"f{i}"), UROW, START)
        rec.close()
    p1 = rc1.export("offer", 0, 2, path=db)
    p2 = rc1.export("offer", p1[-1]["id"], 2, path=db)
    assert [r["payload"]["line"] for r in p1 + p2] == [5.5, 6.5, 7.5] and len(p2) == 1
    assert len(rc1.export("runs", 0, 10 ** 9, path=db)) == 3                   # limit clamped, never unbounded
    with pytest.raises(ValueError):
        rc1.export("everything", path=db)
    monkeypatch.setattr(rc1, "db_path", lambda: db)
    assert rc1.main(["export", "--kind", "team", "--limit", "1"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["kind"] == "team"
    st = rc1.status(db)
    assert st["rows"]["offer"]["rows"] == 3 and st["runs"]["n"] == 3


def test_not_read_by_member_surfaces():
    """Nothing member-facing imports rc1: only forward.py (the writer hook) references it."""
    from pathlib import Path
    root = Path(rc1.__file__).resolve().parents[2]
    users = [p for p in (root / "sports").rglob("*.py") if "tests" not in p.parts and p.name != "rc1.py"
             and "rc1" in p.read_text(encoding="utf-8", errors="ignore")]
    assert [p.name for p in users] == ["forward.py"]


def test_player_history_is_season_to_date(tmp_path):
    """rp-1's efficiency term sums EVERY prior game of the season: the player row is not cut at the team row's 8."""
    hcon = _hist(tmp_path)
    for i in range(12):
        gid = f"2026_0{i % 7}X_KC_{i}"
        start = f"2026-10-{1 + i:02d}T18:00:00Z"
        hcon.execute("INSERT INTO games (league, game_id, season, season_type, start_utc, home, away, status, source, "
                     "observed_at, known_at) VALUES ('nfl',?,2026,'REG',?,'KC','ZZZ','final','test',?,?)",
                     (gid, start, start, start))
        hcon.execute("INSERT INTO nfl_tg (game_id, team, targets, carries, pass_att) VALUES (?,?,?,?,?)",
                     (gid, "KC", 30.0, 20.0, 33.0))
        hcon.execute("INSERT INTO nfl_pg (game_id, player_id, espn_id, position, team, season, targets, carries, "
                     "pass_att, rec, rec_yds, rush_yds, pass_yds) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (gid, "00-0001", "111", "WR", "KC", 2026, 5.0, 0.0, 0.0, 3.0, 30.0, 0.0, 0.0))
    hcon.commit()
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    rec.close()
    pl = _rows(db, "player")[0][1]
    team = [p for k, p, *_ in _rows(db, "team") if p["team"] == "KC"][0]
    assert len(pl["hist"]) == 15 and len(team["games"]) == rc1.LAST_N
