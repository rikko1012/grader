"""fwd-tail-1212: on 74383961 the first live model-forward run still died at 900.1 s - leagues 564 s, then the shadow
counts 200 s, then write_snapshot (> 136 s) was killed, so the forecasts the run made were never published.
  * write_snapshot carries its keep rule between runs (snapshot_keep_<league>.json) and reads only forecasts stored
    since the last snapshot - same kept forecasts, same order, same bytes (SPORTS_SNAPSHOT_KEEP_CACHE=0: full read);
  * fwd.run publishes snapshot + run record before the optional shadow counts (a slow tail can't cost the run), and
    stamps each count's seconds;
  * snapshot files are encoded in one shot (C encoder) instead of streamed through the Python one - same bytes;
  * sn1.progress answers its join from a covering index instead of the PMF-carrying sn1_inputs rows (same counts).
No network; test fixtures only."""
import json
import sqlite3
import zlib

import pytest

from sports import store
from sports.model import fwd, pipeline
from sports.tests.test_fwd_speed_1212 import AT, _poly, _run, world  # noqa: F401 - fixture

EV = "nba:espn:1"
FILES = ("forecasts_nba.json", "pmf_nba.json", "forecasts_nfl.json", "pmf_nfl.json")


def _copy(path, minutes, *, old_offer=False, n=None, tag="c"):
    """Raw copies of stored forecasts (forecast_at moved by `minutes`, new id) - the superseded / newer rows that pile
    up live between snapshots. old_offer: on an offer revision id that is not current."""
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(records)") if r[1] != "rid"]
    ix = {c: i for i, c in enumerate(cols)}
    rows = con.execute(f"SELECT {','.join(cols)} FROM records WHERE kind = 'forecast' AND record_id NOT LIKE 'fc-x%' "
                       f"ORDER BY rid").fetchall()[:n]
    from datetime import datetime, timedelta
    for r in rows:
        p = json.loads(zlib.decompress(r[ix["payload"]]))
        at = (datetime.strptime(p["forecast_at"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(minutes=minutes)) \
            .strftime("%Y-%m-%dT%H:%M:%SZ")
        fid = f"fc-x{tag}{minutes}-{p['forecast_id'][3:]}"
        p.update(forecast_at=at, forecast_id=fid, known_at=at, observed_at=at)
        if old_offer:
            p["offer_snapshot_ids"] = ["offer:old:" + p["offer_snapshot_ids"][0]] + list(p["offer_snapshot_ids"][1:])
        v = list(r)
        v[ix["record_id"]] = v[ix["source_key"]] = fid
        v[ix["known_at"]] = v[ix["observed_at"]] = at
        v[ix["content_hash"]] = "x" + fid
        v[ix["payload"]] = zlib.compress(json.dumps(p, separators=(",", ":")).encode(), 6)
        con.execute(f"INSERT INTO records ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", v)
    con.commit()
    con.close()
    return len(rows)


def _snap(monkeypatch, cache):
    monkeypatch.setenv("SPORTS_SNAPSHOT_KEEP_CACHE", "1" if cache else "0")
    pipeline.write_snapshot(now=AT, include_reports=False)
    return {f: (pipeline.api_dir() / f).read_bytes() for f in FILES}


@pytest.fixture
def piled(world, tmp_path, monkeypatch):       # noqa: F811
    hcon, make = world
    db = tmp_path / "canonical.db"
    scon = make(db)
    _run(scon, hcon, monkeypatch)
    for j, pid in enumerate(("nba:player:espn:0", "nba:player:espn:1", "nba:player:espn:100")):
        store.put(scon, _poly(pid, 15.5, f"poly:{j}", bid=0.40, ask=0.44))        # the quote moved: new revision
    _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    scon.close()
    for k in (30, 60, 90):                                                         # older runs' forecasts
        _copy(db, -k)
    _copy(db, -45, old_offer=True)                                                 # an older line's revision
    monkeypatch.setattr(store, "db_path", lambda: db)
    return db


def test_a_second_snapshot_reads_only_forecasts_stored_since_the_first(piled, monkeypatch):
    monkeypatch.setenv("SPORTS_SNAPSHOT_SHOWN", "0")     # with it on (the default): 0, then the five (below)
    _snap(monkeypatch, True)
    n = sqlite3.connect(piled).execute("SELECT COUNT(*) FROM records WHERE kind = 'forecast'").fetchone()[0]
    kept = json.loads((pipeline.api_dir() / "forecasts_nba.json").read_text(encoding="utf-8"))["forecasts"]
    unpacked = []
    real = store._unpack


    def unpack(b):                                       # forecast payloads decoded (events / offers not counted)
        d = real(b)
        if isinstance(d, dict) and "forecast_id" in d:
            unpacked.append(d["forecast_id"])
        return d
    monkeypatch.setattr(store, "_unpack", unpack)
    _snap(monkeypatch, True)
    assert n > 4 * len(kept)
    assert len(unpacked) == len(kept)                    # main: every stored forecast of a not-started event
    _copy(piled, 120, n=5, tag="new")                    # five newer forecasts since: read those five + the kept
    unpacked.clear()
    _snap(monkeypatch, True)
    assert len(unpacked) == len(kept) + 5
    monkeypatch.delenv("SPORTS_SNAPSHOT_SHOWN")          # sports-fast-1223: the rows it showed come from its own files
    _snap(monkeypatch, True)
    unpacked.clear()
    _snap(monkeypatch, True)
    assert unpacked == []
    _copy(piled, 240, n=5, tag="newer")
    _snap(monkeypatch, True)
    assert len(unpacked) == 5


def test_the_carried_rule_shows_the_same_bytes_as_a_full_read(piled, monkeypatch):
    first = _snap(monkeypatch, False)
    assert first == _snap(monkeypatch, True)             # first run: full read, writes the carry file
    assert first == _snap(monkeypatch, True)             # carried, nothing new
    _copy(piled, 120, n=5, tag="new")                    # newer forecasts win
    _copy(piled, -200, n=7, tag="old")                   # older ones arrive late (higher rowid): never win
    _copy(piled, 0, n=3, tag="tie")                      # same forecast_at as a kept one, later row: never wins
    full = _snap(monkeypatch, False)
    assert full != first
    p = pipeline.keep_path("nba")
    carry = json.loads(p.read_text(encoding="utf-8"))
    assert carry["events"] and carry["keys"]
    assert _snap(monkeypatch, True) == full              # carried from the first, plus the rows since


def test_an_offer_revision_current_again_reads_its_event_in_full(piled, monkeypatch):
    full = _snap(monkeypatch, False)
    _snap(monkeypatch, True)
    p = pipeline.keep_path("nba")
    c = json.loads(p.read_text(encoding="utf-8"))
    gone = c["current"][0]                               # as if it was not current at the last snapshot
    c["current"] = c["current"][1:]
    c["keys"] = [k for k in c["keys"] if k[1] != gone]
    p.write_text(json.dumps(c), encoding="utf-8")
    assert _snap(monkeypatch, True) == full
    c = json.loads(p.read_text(encoding="utf-8"))
    c["anchor"] = "another store"                        # a restored / replaced store: read in full
    c["keys"] = []
    p.write_text(json.dumps(c), encoding="utf-8")
    assert _snap(monkeypatch, True) == full


def _stub_run(monkeypatch):
    import contextlib
    from sports.model import forward
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.setattr(fwd, "verify_artifacts", lambda: {"state": "ok"})
    monkeypatch.setattr(fwd, "install_history", lambda: {"state": "present"})
    monkeypatch.setattr(fwd, "refresh_nba", lambda now: {"state": "ok"})
    monkeypatch.setattr(fwd, "refresh_nfl", lambda now: {"state": "ok"})
    monkeypatch.setattr(fwd, "open_history", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(fwd, "_trim", lambda: None)

    @contextlib.contextmanager
    def opened():
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE forecast_keys (x)")
        yield con
        con.close()
    monkeypatch.setattr(store, "opened", opened)
    monkeypatch.setattr(forward, "forecast_league",
                        lambda scon, hcon, lg, forecast_at=None, log=None: {"league": lg, "written": {}})


def test_the_run_is_published_before_the_shadow_counts(monkeypatch):
    from sports.model import shadow
    from sports.tests.test_fwd_league_order import Killed
    _stub_run(monkeypatch)
    order, published = [], []
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: order.append("snapshot") or {"leagues": {}})
    monkeypatch.setattr(pipeline, "publish_run", lambda s: order.append("publish") or published.append(s))

    def l2(lg, hcon, now):
        order.append(f"l2 {lg}")
        raise Killed()                                   # the 900 s kill lands in the counts
    monkeypatch.setattr(shadow, "l2_check", l2)
    with pytest.raises(Killed):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert order[:3] == ["snapshot", "publish", "l2 nba"]   # main: counts first, snapshot never reached
    assert fwd.run_record_path().exists() and published[0]["snapshot"] == {"leagues": {}}
    st = fwd.league_stamps()["_run"]
    assert st["complete"] is True and {"setup", "nba", "nfl", "snapshot"} <= set(st["steps_s"])


def test_each_count_is_timed_and_the_record_is_rewritten_with_the_counts(monkeypatch):
    from sports.model import nflv2, shadow, sn1
    _stub_run(monkeypatch)
    published = []
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: {"leagues": {}})
    monkeypatch.setattr(pipeline, "publish_run", lambda s: published.append(s))
    monkeypatch.setattr(shadow, "l2_check", lambda lg, hcon, now: {"state": f"waiting {lg}"})
    monkeypatch.setattr(nflv2, "h2_check", lambda hcon, now: {"state": "h2"})
    monkeypatch.setattr(sn1, "load", lambda: None)
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert published[0]["sm2_l2"] is None and published[-1]["sm2_l2"] == {"nba": {"state": "waiting nba"},
                                                                          "nfl": {"state": "waiting nfl"}}
    assert published[-1]["nflv2_h2"] == {"state": "h2"} and published[-1]["sn1_heldout"]["state"] == "no sn-1 artifact"
    rec = json.loads(fwd.run_record_path().read_text(encoding="utf-8"))
    assert rec["sm2_l2"]["nfl"] == {"state": "waiting nfl"}
    steps = fwd.league_stamps()["_run"]["steps_s"]
    assert {"counts_l2_nba", "counts_l2_nfl", "counts_h2", "counts_sn1", "counts", "snapshot"} <= set(steps)


def test_sn1_progress_reads_a_covering_index_and_counts_the_same(tmp_path, monkeypatch):
    from sports.model import sn1
    p = tmp_path / "shadow.db"
    con = sn1.db(p)
    for i in range(60):
        sid = f"s{i}"
        g, pl = f"g{i % 4}", f"p{i % 7}"
        stat = sn1.MARKETS[i % len(sn1.MARKETS)]
        con.execute("INSERT INTO shadow_forecasts (shadow_id, model_version, stat, line, platform, forecast_at, "
                    "event_start) VALUES (?,?,?,?,?,?,?)", (sid, sn1.VERSION, stat, 10.5 + i % 3,
                                                           ("prizepicks", "underdog", "other")[i % 3],
                                                           f"2026-11-0{1 + i % 3}T10:00:00Z", "2026-11-05T00:00:00Z"))
        con.execute("INSERT INTO sn1_inputs (shadow_id, ds1_game_id, ds1_player_id, sm1_pmf_json) VALUES (?,?,?,?)",
                    (sid, g, pl, json.dumps([0.01] * 500)))
    con.commit()
    con.close()
    h = sqlite3.connect(":memory:")
    h.execute("CREATE TABLE games (league TEXT, game_id TEXT, status TEXT)")
    h.executemany("INSERT INTO games VALUES ('nfl', ?, ?)", [("g0", "final"), ("g1", "final"), ("g2", "scheduled")])
    got = sn1.progress(h, shadow_path=p)
    c = sqlite3.connect(p)
    assert c.execute("SELECT name FROM sqlite_master WHERE name = 'sn1_inputs_keys'").fetchone()   # main: no index
    plan = c.execute("EXPLAIN QUERY PLAN SELECT DISTINCT i.ds1_game_id, f.stat, i.ds1_player_id, f.line FROM "
                     "shadow_forecasts f JOIN sn1_inputs i INDEXED BY sn1_inputs_keys ON i.shadow_id = f.shadow_id "
                     "WHERE f.model_version = ?", (sn1.VERSION,)).fetchall()
    assert any("COVERING INDEX sn1_inputs_keys" in r[-1] for r in plan)
    c.execute("DROP INDEX sn1_inputs_keys")              # the original join (no index) counts the same
    c.commit()
    keys = c.execute("SELECT DISTINCT i.ds1_game_id, f.stat, i.ds1_player_id, f.line FROM shadow_forecasts f JOIN "
                     "sn1_inputs i ON i.shadow_id = f.shadow_id WHERE f.model_version = ? AND f.forecast_at < "
                     "f.event_start AND f.event_start > ? AND f.platform IN ('prizepicks', 'underdog')",
                     (sn1.VERSION, got["first_recorded"] or "")).fetchall()
    c.close()
    keys = [k for k in keys if k[0] in ("g0", "g1")]
    assert got["games"] == len({k[0] for k in keys}) == 2
    assert {mk: v["props"] for mk, v in got["book"].items()} == \
        {mk: sum(1 for k in keys if k[1] == mk) for mk in sn1.MARKETS}


def test_snapshot_files_are_encoded_in_one_shot_with_the_same_bytes(tmp_path, monkeypatch):
    import datetime
    obj = {"a": [1.0, 0.1, 1e-12, 123456789.123, -0.0, None, True], "ü": "naïve ✓", 3: {"d": datetime.date(2026, 1, 2)},
           "nested": [{"x": (1, 2)}, []], "big": list(range(50))}
    want = json.dumps(obj, separators=(",", ":"), default=str)

    def streamed(*a, **k):
        raise AssertionError("streamed through the pure-Python encoder")
    monkeypatch.setattr(json, "dump", streamed)          # main: json.dump(obj, fh, ...)
    pipeline._atomic_write(tmp_path / "x.json", obj)
    assert (tmp_path / "x.json").read_bytes() == want.encode("utf-8")


def test_a_revision_that_stops_being_current_leaves_the_carried_snapshot(world, tmp_path, monkeypatch):  # noqa: F811
    from sports.tests import helpers as h
    hcon, make = world
    db = tmp_path / "canonical.db"
    scon = make(db)
    _run(scon, hcon, monkeypatch)
    monkeypatch.setattr(store, "db_path", lambda: db)
    _snap(monkeypatch, True)                              # carry file written with the 15.5 revisions
    from sports.tests.test_fwd_speed_1212 import SEEN
    store.put(scon, h.offer(platform="prizepicks", oid="prizepicks:0", line=16.5, player_id="nba:player:espn:0",
                            observed_at=SEEN, listed_start_utc="2026-02-01T00:00:00Z"))   # the line moved
    scon.close()
    assert _snap(monkeypatch, True) == _snap(monkeypatch, False)
