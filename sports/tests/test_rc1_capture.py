"""rc-1 NFL role / availability capture: default OFF, writes only its own file, point-in-time inputs (history known
before forecast_at, news observed before forecast_at), change-only rows, never raises into the forecast run, size cap,
retention, paged read path."""
import json
import sqlite3
from pathlib import Path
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


def test_size_cap_skips_and_counts_never_deletes(tmp_path, monkeypatch):
    """No retention: old rows stay. At the data cap new revisions are skipped and counted (run incomplete); past the
    heartbeat headroom not even a heartbeat is added - only meta counters move, so the file stops growing."""
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None)
    rec.add(_offer(offer_id="old"), "r0", _fc("f0"), dict(UROW), "2025-01-01T18:00:00Z")
    rec.close()
    assert len(_rows(db, "offer")) == 1
    monkeypatch.setenv(rc1.FLAG + "_MAX_MB", "0.000001")
    rec = rc1.Recorder(hcon, "2026-11-20T15:15:00Z", path=db, news_db=None)
    rec.add(_offer(offer_id="new"), "r1", _fc("f1"), UROW, START)
    out = rec.close()
    assert out["capped"] and out["capped_skips"] >= 1 and out["inserted"] == {} and out["complete"] is False
    s = sqlite3.connect(db)
    assert s.execute("SELECT COUNT(*) FROM rc1_runs").fetchone()[0] == 2      # heartbeat inside the headroom
    assert int(s.execute("SELECT v FROM meta WHERE k = 'capped_skips'").fetchone()[0]) >= 1
    s.close()
    monkeypatch.setattr(rc1, "HEARTBEAT_HEADROOM_MB", 0)
    size = {}
    for i in range(3):
        rec = rc1.Recorder(hcon, f"2026-11-20T16:{i:02d}:00Z", path=db, news_db=None)
        rec.add(_offer(offer_id=f"n{i}"), "r", _fc(), UROW, START)
        rec.close()
        s = sqlite3.connect(db)
        s.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size[i] = (s.execute("SELECT COUNT(*) FROM rc1_rows").fetchone()[0],
                   s.execute("SELECT COUNT(*) FROM rc1_runs").fetchone()[0],
                   int(s.execute("SELECT v FROM meta WHERE k = 'capped_runs'").fetchone()[0]))
        s.close()
    assert size[0][:2] == size[2][:2] and size[2][2] == 3                     # no row, no heartbeat; counted
    assert [p["offer_id"] for _, p, *_ in _rows(db, "offer")] == ["old"]       # nothing deleted, ever
    src = Path(rc1.__file__).read_text(encoding="utf-8")
    import re
    assert not re.search(r"DELETE\s+FROM", src, re.I)                         # no SQL delete anywhere


def test_key_absent_from_a_run_starts_a_new_revision(tmp_path):
    """A revision's [first_seen_at, last_seen_at] never spans a run at which the key was not written."""
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    for at, with_offer in (("2026-11-20T15:00:00Z", True), ("2026-11-20T15:30:00Z", False),
                           ("2026-11-20T16:00:00Z", True)):
        rec = rc1.Recorder(hcon, at, path=db, news_db=None)
        if with_offer:
            rec.add(_offer(), "rid1", _fc(), UROW, START)
        else:
            rec.add(_offer(offer_id="other"), "rid2", _fc(), UROW, START)
        rec.close()
    offs = [(p["offer_id"], a, b) for _, p, a, b in _rows(db, "offer")]
    assert [x for x in offs if x[0] == "pp1"] == [("pp1", "2026-11-20T15:00:00Z", "2026-11-20T15:00:00Z"),
                                                   ("pp1", "2026-11-20T16:00:00Z", "2026-11-20T16:00:00Z")]


def test_add_is_memory_only_and_close_has_a_budget(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    ticks = iter(range(0, 10 ** 6, 40))                         # every clock read advances 40 s
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None, clock=lambda: next(ticks))
    for i in range(5):
        rec.add(_offer(offer_id=f"o{i}"), f"r{i}", _fc(), UROW, START)
    assert not db.exists()                                     # no I/O inside the forecast loop
    monkeypatch.setenv(rc1.FLAG + "_BUDGET_S", "100")
    out = rec.close()
    assert out["budget_skips"] >= 1 and out["complete"] is False and out["written_offers"] < 5
    s = sqlite3.connect(db)
    summ = json.loads(s.execute("SELECT summary FROM rc1_runs").fetchone()[0])
    s.close()
    assert summ["complete"] is False and summ["elapsed_s"] > 0


def test_lock_breaker_rolls_back_and_never_waits_long(tmp_path):
    import time as _t
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    rc1.Recorder(hcon, AT, path=db, news_db=None).close()
    holder = sqlite3.connect(db, timeout=0)
    holder.execute("BEGIN EXCLUSIVE")                           # another writer holds the capture file
    rec = rc1.Recorder(hcon, "2026-11-20T15:15:00Z", path=db, news_db=None)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    t0 = _t.monotonic()
    out = rec.close()
    assert _t.monotonic() - t0 < 15
    assert out["complete"] is False and out["errors"]
    holder.rollback()
    holder.close()
    assert _rows(db, "offer") == []


def test_news_read_error_is_unknown_and_not_cached(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    news = _news(tmp_path, monkeypatch)
    calls = {"n": 0}
    real = core.as_of

    def flaky(*a, **k):
        calls["n"] += 1
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(core, "as_of", flaky)
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=news)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    out = rec.close()
    assert out["news_status"] == "unknown" and "error" in out["news_reason"]
    assert calls["n"] == rc1.NEWS_ERR_MAX                      # bounded: stops reading after NEWS_ERR_MAX errors
    assert _rows(db, "player")[0][1]["news"] == "unknown"
    monkeypatch.setattr(core, "as_of", real)                   # next run reads again (nothing cached across runs)
    rec = rc1.Recorder(hcon, "2026-11-20T15:15:00Z", path=db, news_db=news)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    assert rec.close()["news_status"] == "ok"
    assert [n["kind"] for n in _rows(db, "player")[-1][1]["news"]] == ["depth"]


def test_outcomes_export_pages_captured_settlements(tmp_path, capsys, monkeypatch):
    from sports import store
    from sports.contracts import Settlement
    hcon = _hist(tmp_path)
    db = tmp_path / "rc.db"
    rec = rc1.Recorder(hcon, AT, path=db, news_db=None)
    rec.add(_offer(), "rid1", _fc(), UROW, START)
    o2 = _offer(offer_id="pp2")
    o2.event_id = "nfl:espn:402"
    rec.add(o2, "rid2", _fc(), dict(UROW), START)
    rec.close()
    sp = tmp_path / "canonical.db"
    with store.opened(sp) as scon:
        for oid, ev, rev, val in (("pp1", "nfl:espn:401", 1, 4.0), ("pp1", "nfl:espn:401", 2, 7.0),
                                  ("zz", "nfl:espn:401", 1, 1.0), ("pp2", "nfl:espn:402", 1, 3.0)):
            st = Settlement(settlement_id=f"s{oid}{rev}", platform="prizepicks", offer_id=oid, side="over", line=5.5,
                            event_id=ev, player_id="nfl:player:espn:111", stat="rec",
                            status="win" if val > 5.5 else "loss", outcome="over" if val > 5.5 else "under",
                            source_value=val, source="espn", source_ref="x", rule_version="t", revision=rev,
                            supersedes=f"s{oid}{rev - 1}" if rev > 1 else None, settled_at="2026-11-24T04:00:00Z")
            store.put(scon, st)
    rows, last = rc1.outcomes("", 1, path=db, store_path=sp)
    assert last == "nfl:espn:401" and [(r["offer_id"], r["revision"], r["source_value"]) for r in rows] == \
        [("pp1", 2, 7.0)]                                       # current revision only; uncaptured offer left out
    rows, last = rc1.outcomes(last, 10 ** 6, path=db, store_path=sp)
    assert last == "nfl:espn:402" and [r["offer_id"] for r in rows] == ["pp2"]
    assert rc1.outcomes(last, 5, path=db, store_path=sp) == ([], None)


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
    """Nothing member-facing imports rc1: only forward.py (the writer hook) and fwd.py (the admin run summary,
    GET /api/sports/admin/model/learning) reference it."""
    from pathlib import Path
    root = Path(rc1.__file__).resolve().parents[2]
    users = [p for p in (root / "sports").rglob("*.py") if "tests" not in p.parts and p.name != "rc1.py"
             and "rc1" in p.read_text(encoding="utf-8", errors="ignore")]
    assert sorted(p.name for p in users) == ["forward.py", "fwd.py"]           # fwd: the admin run summary only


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
