"""esgaps-1211: the esports maintenance gaps left by the Dec 11 audit.

1. The CS2 Underdog read backs off (bounded) on consecutive failures, honours a provider Retry-After (capped), resets on a
   success and stays under the member-facing stale limit (comparison.STALE_MIN); the last good read keeps its own time.
2. esports_backup: a consistent online snapshot of the LoL data center / Dota journals (a writer keeps committing and is
   never blocked), served in bounded, sha-checked chunks behind the admin token; the pulled bytes are identical and the
   rebuilt file passes integrity_check with the same row counts and the same logical dump.
3. ops_freshness: the external collectors' watermarks the grader CAN read (HLTV scraper, Dota collector) fire and clear.
No grading change. This file must not import lol (lol isolation)."""
import hashlib
import http.client
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import pytest

ADMIN = "B" * 40


# =========================================================================================== 1. Underdog backoff

class _Resp:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


@pytest.fixture
def ud(monkeypatch):
    import underdog
    monkeypatch.setattr(underdog, "_BOARD", {"at": 0.0, "rows": [], "error": None})
    monkeypatch.setattr(underdog, "_log_moves", lambda rows: None)
    monkeypatch.setattr(underdog, "_opening", lambda rows, now=None: None)
    underdog._BUSY[0] = False
    yield underdog
    underdog._BUSY[0] = False


def test_underdog_backoff_is_bounded_keeps_last_good_time_and_resets(ud, monkeypatch):
    import comparison
    import requests
    good = time.time() - 2000                                          # the board is already stale: the backoff applies
    rows = [{"id": "L1", "player": "jame", "prop": "kills", "seen_at": "2026-12-11T00:00:00+00:00"}]
    ud._BOARD.update(at=good, rows=rows, error=None)

    def down(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", down)
    waits = []
    for _ in range(6):
        ud._BUSY[0] = True
        ud._refresh()
        assert ud._BOARD["at"] == good and ud._BOARD["rows"][0]["seen_at"] == "2026-12-11T00:00:00+00:00"
        assert ud._BOARD["error"] and not ud._BUSY[0]
        waits.append(ud.next_wait())
    assert waits[0] == ud.REFRESH                                      # the first retry is unchanged
    assert waits == sorted(waits) and waits[1] > ud.REFRESH and max(waits) == ud.BACKOFF_MAX
    stale_s = comparison.STALE_MIN * 60                                  # the member-facing "Underdog feed not fresh" limit
    assert ud.STALE_S == stale_s and ud.BACKOFF_MAX < stale_s and ud.RETRY_AFTER_MAX < stale_s
    ud._BOARD["at"] = time.time() - 60                                   # a fresh board keeps the old REFRESH cadence
    assert ud.next_wait() == ud.REFRESH
    ud._BOARD["at"] = good

    # inside the backoff board() starts no read; past it, exactly one
    calls = []
    monkeypatch.setattr(ud, "_refresh", lambda: (calls.append(1), ud._BUSY.__setitem__(0, False)))
    t = time.time()
    ud._BOARD.update(at=t - 2000, tried=t - ud.REFRESH - 5)               # stale board, inside the backoff
    ud.board()
    assert calls == [] and not ud._BUSY[0]
    ud._BOARD.update(tried=t - ud.BACKOFF_MAX - 5)
    ud.board(wait=True)
    assert calls == [1]


def test_underdog_outage_timeline_keeps_old_cadence_until_stale_and_rereads_a_recovered_feed(ud, monkeypatch):
    """board_forever asks every 60 s. The feed fails from t=0 (last good read) until t=1500, then recovers."""
    import requests
    clock = [0.0]
    monkeypatch.setattr(ud.time, "time", lambda: 1_800_000_000.0 + clock[0])
    t0 = 1_800_000_000.0
    ud._BOARD.update(at=t0, rows=[], error=None)
    attempts, ok_at = [], []

    def get(*a, **k):
        attempts.append(clock[0])
        if clock[0] < 1500:
            raise requests.ConnectionError("down")
        ok_at.append(clock[0])
        return _Resp({"over_under_lines": []})
    monkeypatch.setattr(requests, "get", get)
    for step in range(1, 60):                                           # one hour of 60 s polls
        clock[0] = step * 60.0
        ud.board(wait=True)
    before_stale = [a for a in attempts if a <= ud.STALE_S]
    assert before_stale == [360.0, 720.0]                               # the pre-change cadence: REFRESH (strictly after 300 s)
    gaps = [b - a for a, b in zip(attempts, attempts[1:]) if b <= 1500]
    assert max(gaps) <= ud.BACKOFF_MAX + 60 and any(g > ud.REFRESH + 60 for g in gaps)   # backed off, bounded
    assert ok_at and ok_at[0] - 1500 <= ud.BACKOFF_MAX + 60             # a recovered feed is read again within the bound
    after = [a for a in attempts if a > ok_at[0]]
    assert all(b - a <= ud.REFRESH + 60 for a, b in zip([ok_at[0]] + after, after))   # success reset the cadence


def test_underdog_retry_after_is_honoured_and_capped_then_success_resets(ud, monkeypatch, gate_clock):
    import requests

    def limited(after):
        def get(*a, **k):
            r = requests.Response()
            r.status_code = 429
            r.headers["Retry-After"] = after
            raise requests.HTTPError("429", response=r)
        return get
    monkeypatch.setattr(requests, "get", limited("450"))
    ud._BUSY[0] = True
    ud._refresh()
    assert ud.next_wait() == 450                                          # honoured
    monkeypatch.setattr(requests, "get", limited("100000"))
    ud._BUSY[0] = True
    ud._refresh()
    assert ud.next_wait() == ud.RETRY_AFTER_MAX                           # bounded
    monkeypatch.setattr(requests, "get", limited("soon"))
    ud._BUSY[0] = True
    ud._refresh()
    assert ud.next_wait() == ud.BACKOFF_MAX                               # unreadable header: the plain backoff
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp({"over_under_lines": []}))
    t0 = time.time()
    ud._BUSY[0] = True
    ud._refresh()
    assert ud._BOARD["error"] is None and ud._BOARD["at"] >= t0 and ud.next_wait() == ud.REFRESH
    assert ud._BOARD["fails"] == 0


def test_ops_feed_underdog_shows_consecutive_failures(ud, monkeypatch):
    import requests
    import server
    monkeypatch.setattr(server, "_OPS", {"at": 0.0, "out": None})
    ud._BOARD.update(at=time.time() - 30, rows=[], error=None)
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")))
    for _ in range(2):
        ud._BUSY[0] = True
        ud._refresh()
    c = server.ops_checks(now=datetime.now(timezone.utc))["checks"]["feed_underdog"]
    assert c["consecutive_failures"] == 2 and c["next_read_wait_s"] == ud.next_wait() and c["state"] == "warn"


# =========================================================================================== 2. backup export / restore

def _wal_db(path, n=2000, pad=200):
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS ev (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS ev_body ON ev(body)")
    con.executemany("INSERT INTO ev(body) VALUES (?)", [(f"row-{i}-" + "x" * pad,) for i in range(n)])
    con.execute("INSERT OR REPLACE INTO meta VALUES ('k', 'v')")
    con.commit()
    return con


def _dump_sha(path):
    con = sqlite3.connect(sqlite_uri(path), uri=True)
    try:
        h = hashlib.sha256()
        for ln in con.iterdump():
            h.update(ln.encode("utf-8") + b"\n")
        return h.hexdigest()
    finally:
        con.close()


def sqlite_uri(path):
    from pathlib import Path
    return Path(path).resolve().as_uri() + "?mode=ro&immutable=1"


def _counts(path):
    con = sqlite3.connect(sqlite_uri(path), uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}
    finally:
        con.close()


@pytest.fixture
def bk(monkeypatch, tmp_path):
    import esports_backup as eb
    data = tmp_path / "data"
    (data / "lol" / "center").mkdir(parents=True)
    (data / "dota" / "forecast").mkdir(parents=True)
    monkeypatch.setenv("CS2_DATA_DIR", str(data))
    monkeypatch.setenv("LOL_CENTER_DB", str(data / "lol" / "center" / "lol.db"))
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(data / "dota" / "forecast"))
    monkeypatch.setattr(eb, "FREE_MARGIN", 0)
    eb.reset()
    yield eb, data
    eb.reset()


def _wait_job(eb, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        j = eb.status()["job"]
        if j and j["state"] in ("ready", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("snapshot did not finish")


def test_backup_targets_are_a_fixed_allowlist(bk):
    eb, data = bk
    import server
    names = {t["name"] for t in eb.status()["targets"]}
    assert names == {"lol/lol.db", "lol/line_usual.db", "dota/lines.db", "dota/aliases.db", "dota/forecasts.db",
                     "dota/forecasts_c2.db", "dota/fantasy.db", "dota/dota_pp_lines.jsonl"}
    assert eb.target_path("lol/lol.db") == data / "lol" / "center" / "lol.db"
    for bad in ("../picks.db", "picks.db", "lol/../../picks.db", "/etc/passwd", "", None):
        assert eb.target_path(bad) is None
    os.environ.pop("LOL_CENTER_DB")
    assert eb.target_path("lol/lol.db").parent == server.LOL_CENTER          # the grader's own LoL center folder


@pytest.mark.parametrize("packed", ["1", "0"])
def test_snapshot_is_consistent_while_a_writer_keeps_committing(bk, monkeypatch, tmp_path, packed):
    monkeypatch.setenv("ESPORTS_BACKUP_PACKED", packed)
    eb, data = bk
    src = data / "lol" / "center" / "lol.db"
    con = _wal_db(src, n=20000, pad=400)                                    # ~10 MB, several hundred backup steps
    con.close()
    monkeypatch.setattr(eb, "STEP_PAGES", 64)
    monkeypatch.setattr(eb, "RATE_MB_S", 40.0)                              # slow enough that many commits land mid-copy
    stop, lat, wrote = threading.Event(), [], [0]

    first_commit = threading.Event()

    def writer():
        w = sqlite3.connect(str(src), timeout=10)
        while not stop.is_set():
            t0 = time.perf_counter()
            w.execute("INSERT INTO ev(body) VALUES (?)", ("live-" + "y" * 400,))
            w.commit()
            lat.append(time.perf_counter() - t0)
            wrote[0] += 1
            if wrote[0] == 1:
                first_commit.set()
            time.sleep(0.002)
        w.close()
    th = threading.Thread(target=writer)
    th.start()
    try:
        assert first_commit.wait(10), "writer never committed before snapshot"
        st, body = eb.start({"name": "lol/lol.db"})
        assert st == 202 and body["state"] == "running"
        assert eb.start({"name": "lol/lol.db"})[0] == 429                   # one snapshot at a time
        j = _wait_job(eb)
    finally:
        stop.set()
        th.join()
    assert j["state"] == "ready", j
    assert j["restarts"] == 0 and j["quick_check"] == "ok" and wrote[0] > 50
    snap = tmp_path / "raw.db"
    eb.unpack_to(snap)
    ids = [r[0] for r in sqlite3.connect(sqlite_uri(snap), uri=True).execute("SELECT id FROM ev ORDER BY id")]
    assert ids == list(range(1, len(ids) + 1)) and len(ids) == j["tables"]["ev"]   # one point in time: a contiguous prefix
    assert 20000 < len(ids) < 20000 + wrote[0] + 1
    assert max(lat) < 0.5, max(lat)                                          # the writer was never held up
    assert hashlib.sha256(snap.read_bytes()).hexdigest() == j["sha256"] and snap.stat().st_size == j["bytes"]


def _http(port, method, path, body=None, token=True):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"Accept-Encoding": "gzip"}
    if token:
        h["X-Admin-Token"] = ADMIN
    if body is not None:
        body = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    b, hd = r.read(), dict(r.getheaders())
    if hd.get("Content-Encoding") == "gzip":                                  # admin JSON may be gzipped; raw ranges never are
        import gzip
        b = gzip.decompress(b)
    c.close()
    return r.status, b, hd


@pytest.fixture
def srv(bk, monkeypatch):
    import server
    monkeypatch.setattr(server, "ADMIN_TOKEN", ADMIN)
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def _pull(port, chunk):
    st, b, _ = _http(port, "GET", "/admin/storage/backup_status")
    j = json.loads(b)["job"]
    out, off = bytearray(), 0
    while off < j["bytes"]:
        st, part, h = _http(port, "GET", f"/admin/storage/backup_range?id={j['id']}&offset={off}&length={chunk}")
        assert st == 200 and h.get("Content-Encoding") == "identity" and h["Content-Type"] == "application/octet-stream"
        assert h["X-Sha256"] == hashlib.sha256(part).hexdigest() and int(h["X-Offset"]) == off and len(part) <= chunk
        out += part
        off += len(part)
    return j, bytes(out)


@pytest.mark.parametrize("name", ["lol/lol.db", "dota/forecasts.db"])
def test_export_restore_round_trip_is_byte_identical(srv, bk, tmp_path, name):
    eb, data = bk
    src = eb.target_path(name)
    _wal_db(src, n=3000).close()
    st, b, _ = _http(srv, "POST", "/admin/storage/backup_snapshot", {"name": name})
    assert st == 202, b
    j = _wait_job(eb)
    assert j["state"] == "ready" and j["name"] == name
    j, blob = _pull(srv, 64 * 1024)
    assert hashlib.sha256(blob).hexdigest() == j["sha256"] and len(blob) == j["bytes"]
    ch = j["chunk_bytes"]                                                    # the per-piece sha list the puller reuses by
    assert j["chunks"] == [hashlib.sha256(blob[i:i + ch]).hexdigest() for i in range(0, len(blob), ch)]
    out = tmp_path / "restored.db"
    out.write_bytes(blob)
    con = sqlite3.connect(sqlite_uri(out), uri=True)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    assert _counts(out) == _counts(src) == j["tables"]
    assert _dump_sha(out) == _dump_sha(src)                                  # the same logical content
    assert hashlib.sha256(out.read_bytes()).hexdigest() == j["sha256"]       # reading it changed no byte
    snap = eb.snapshot_path()
    assert snap.exists()
    st, b, _ = _http(srv, "POST", "/admin/storage/backup_release", {"id": j["id"]})
    assert st == 200 and not snap.exists() and eb.status()["job"]["state"] == "released"


def test_jsonl_journal_snapshot_stops_at_the_last_full_line(srv, bk):
    eb, data = bk
    p = eb.target_path("dota/dota_pp_lines.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    full = b"".join(json.dumps({"id": str(i), "line": i + 0.5}).encode() + b"\n" for i in range(500))
    p.write_bytes(full + b'{"id": "torn"')
    assert eb.start({"name": "dota/dota_pp_lines.jsonl"})[0] == 202
    j = _wait_job(eb)
    assert j["state"] == "ready" and j["tables"] == {"lines": 500}
    j, blob = _pull(srv, 4096)
    assert blob == full and j["sha256"] == hashlib.sha256(full).hexdigest()


def test_backup_routes_need_the_admin_token_and_ranges_are_bounded(srv, bk):
    eb, data = bk
    _wal_db(eb.target_path("dota/lines.db"), n=500).close()
    for path in ("/admin/storage/backup_status", "/admin/storage/backup_range?id=x&offset=0&length=10",
                 "/admin/storage/backup_status?token=wrong"):
        assert _http(srv, "GET", path, token=False)[0] == 403, path
    for path in ("/admin/storage/backup_snapshot", "/admin/storage/backup_release"):
        assert _http(srv, "POST", path, {"name": "dota/lines.db", "id": "x"}, token=False)[0] == 403, path
        assert _http(srv, "POST", path + "?token=" + ADMIN, {"name": "dota/lines.db", "id": "x"}, token=False)[0] == 403
    assert eb.status()["job"] is None                                       # nothing was started without the token
    assert _http(srv, "POST", "/admin/storage/backup_snapshot", {"name": "../picks.db"})[0] == 404
    assert _http(srv, "POST", "/admin/storage/backup_snapshot", {"name": "dota/aliases.db"})[0] == 404    # not there
    assert _http(srv, "GET", "/admin/storage/backup_range?id=x&offset=0&length=10")[0] == 409               # no snapshot
    assert _http(srv, "POST", "/admin/storage/backup_snapshot", {"name": "dota/lines.db"})[0] == 202
    j = _wait_job(eb)
    st, part, h = _http(srv, "GET", f"/admin/storage/backup_range?id={j['id']}&offset=0&length={64 * 1024 * 1024}")
    assert st == 200 and len(part) == min(j["bytes"], eb.RANGE_MAX)
    assert _http(srv, "GET", f"/admin/storage/backup_range?id=other&offset=0&length=10")[0] == 409
    assert _http(srv, "GET", f"/admin/storage/backup_range?id={j['id']}&offset={j['bytes'] + 1}&length=10")[0] == 416
    assert _http(srv, "GET", f"/admin/storage/backup_range?id={j['id']}&offset=-1&length=10")[0] == 400


def test_snapshot_refuses_low_disk_and_expires(bk, monkeypatch):
    eb, data = bk
    _wal_db(eb.target_path("dota/lines.db"), n=500).close()
    monkeypatch.setattr(eb, "FREE_MARGIN", 10 ** 18)
    st, body = eb.start({"name": "dota/lines.db"})
    assert st == 507 and eb.status()["job"] is None
    monkeypatch.setattr(eb, "FREE_MARGIN", 0)
    assert eb.start({"name": "dota/lines.db"})[0] == 202
    j = _wait_job(eb)
    snap = eb.snapshot_path()
    assert snap.exists() and not snap.name.endswith(".tmp") and ".cache" not in snap.parts
    eb._JOB["finished_ts"] = time.time() - eb.SNAP_TTL_S - 1
    eb.expire()
    assert not snap.exists() and eb.status()["job"]["state"] == "expired"


def test_snapshot_time_budget_aborts_cleanly(bk, monkeypatch):
    eb, data = bk
    _wal_db(eb.target_path("lol/lol.db"), n=5000, pad=400).close()
    monkeypatch.setattr(eb, "STEP_PAGES", 8)
    monkeypatch.setattr(eb, "SNAP_MAX_S", 0.0)
    assert eb.start({"name": "lol/lol.db"})[0] == 202
    j = _wait_job(eb)
    assert j["state"] == "failed" and "budget" in j["error"]
    assert not list((data / eb.SNAP_SUB).glob("*"))                          # no partial file left behind
    w = sqlite3.connect(str(eb.target_path("lol/lol.db")), timeout=1)         # and no lock left on the source
    w.execute("INSERT INTO meta VALUES ('after', 'x')")
    w.commit()
    w.close()


def test_member_requests_are_not_stalled_while_a_snapshot_runs(srv, bk, monkeypatch):
    eb, data = bk
    _wal_db(eb.target_path("lol/lol.db"), n=60000, pad=500).close()           # ~40 MB
    monkeypatch.setattr(eb, "RATE_MB_S", 20.0)                              # keeps the copy running through the burst

    def burst():
        def one(_):
            t0 = time.perf_counter()
            st, _, _ = _http(srv, "GET", "/health", token=False)
            return st, time.perf_counter() - t0
        with ThreadPoolExecutor(max_workers=50) as ex:
            res = list(ex.map(one, range(200)))
        lat = sorted(x[1] for x in res)
        return [x[0] for x in res], lat[int(len(lat) * 0.95)]
    codes0, p95_0 = burst()
    assert _http(srv, "POST", "/admin/storage/backup_snapshot", {"name": "lol/lol.db"})[0] == 202
    codes1, p95_1 = burst()
    running = eb.status()["job"]["state"] == "running"
    j = _wait_job(eb, timeout=120)
    assert set(codes0) == set(codes1) == {200}
    assert running and j["state"] == "ready"
    assert p95_1 < max(0.5, 3 * p95_0), (p95_0, p95_1)


# =========================================================================================== 3. collector watermarks

def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def test_collector_watermark_checks_fire_and_clear():
    import ops_freshness as of
    now = time.time()
    started = now - 10 * 86400
    fresh = {"hltv": {"schedule": {"at": _iso(now - 600)}, "state": {"at": _iso(now - 600)},
                      "match_pages": {"at": _iso(now - 3600)}, "mapstats": {"at": _iso(now - 3600)}},
             "dota": {"series": {"at": _iso(now - 900)}, "state": {"observable": False, "reason": "no updated_at column"},
                      "pp_snapshots": {"at": _iso(now - 300)}}}
    out = of.collector_checks(fresh, now, started, hltv_on=True, dota_on=True)
    assert {k: v["state"] for k, v in out.items()} == {
        "hltv_collector_schedule": "ok", "hltv_collector_state": "ok", "hltv_collector_match_pages": "ok",
        "hltv_collector_mapstats": "ok", "dota_collector_series": "ok", "dota_collector_state": "ok",
        "dota_collector_pp_snapshots": "ok"}
    assert out["dota_collector_state"]["observable"] is False
    old = json.loads(json.dumps(fresh))
    old["hltv"]["schedule"]["at"] = _iso(now - 7 * 3600)                    # past hltv.SCHEDULE_MAX_AGE_H
    old["dota"]["series"]["at"] = _iso(now - 7 * 3600)
    out = of.collector_checks(old, now, started, hltv_on=True, dota_on=True)
    assert out["hltv_collector_schedule"]["state"] == "warn" and out["dota_collector_series"]["state"] == "warn"
    assert out["hltv_collector_schedule"]["last_success_at"] == old["hltv"]["schedule"]["at"]   # the true time, as read
    err = {"hltv": {"error": "OperationalError"}, "dota": {"series": {"error": "QueryCanceled"}}}
    out = of.collector_checks(err, now, started, hltv_on=True, dota_on=True)
    assert out["hltv_collector_schedule"]["state"] == "warn" and out["dota_collector_series"]["state"] == "warn"
    out = of.collector_checks(fresh, now, started, hltv_on=True, dota_on=True)  # recovered: clear
    assert all(v["state"] == "ok" for v in out.values())
    off = of.collector_checks({}, now, started, hltv_on=False, dota_on=False)
    assert all(v["state"] == "ok" and v["enabled"] is False for v in off.values())


class _Cur:
    """A read-only Postgres stand-in: answers the watermark reader's statements from `tables`."""

    def __init__(self, db):
        self.db, self.sql, self._r = db, [], None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, args=None):
        self.sql.append(q)
        s = " ".join(q.split())
        if self.db.get("fail"):
            raise RuntimeError("canceling statement due to statement timeout")
        if s.startswith("SET "):
            self._r = None
        elif "FROM pg_indexes" in s:
            self._r = [(t, d) for t, d in self.db["indexes"] if t in (args[1] if args else [])]
        elif "information_schema.columns" in s:
            self._r = [(c,) for c in self.db.get("columns", {}).get(args[1], [])]
        elif "to_regclass" in s:
            self._r = [(self.db.get("tables", {}).get(args[0], True),)]
        else:
            key = next(k for k in self.db["answers"] if k in s)
            self._r = [(self.db["answers"][key],)]

    def fetchall(self):
        return self._r

    def fetchone(self):
        return self._r[0] if self._r else None


class _Con:
    def __init__(self, db):
        self.cur = _Cur(db)
        self.closed = False

    def cursor(self):
        return self.cur

    def close(self):
        self.closed = True


def test_collector_watermark_reader_uses_only_indexed_bounded_reads_and_keeps_last_on_failure(monkeypatch):
    import ops_freshness as of
    t1 = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    hdb = {"indexes": [("raw_pages", "CREATE UNIQUE INDEX raw_pages_pkey ON public.raw_pages USING btree (matchid)"),
                       ("upcoming_matches", "CREATE UNIQUE INDEX upcoming_matches_pkey ON public.upcoming_matches USING btree (matchid)")],
           "answers": {"FROM upcoming_matches": t1, "FROM scraper_state": t1, "FROM raw_pages": t1}}
    con = _Con(hdb)
    got = of.read_hltv_watermarks(con)
    assert got["schedule"]["at"] == t1.isoformat() and got["state"]["at"] == t1.isoformat()
    assert got["match_pages"]["at"] == t1.isoformat() and got["match_pages"]["bounded_by"] == "matchid"
    assert got["mapstats"]["observable"] is False and "index" in got["mapstats"]["reason"]   # no index: never a full scan
    assert not any("mapstats_pages" in q and "max(" in q for q in con.cur.sql)
    raw = [q for q in con.cur.sql if "FROM raw_pages" in q and "max(" in q][0]
    assert "ORDER BY matchid DESC LIMIT" in " ".join(raw.split())
    assert any(q.strip().upper().startswith("SET STATEMENT_TIMEOUT") for q in con.cur.sql)

    ddb = {"indexes": [("series", "CREATE UNIQUE INDEX series_pkey ON dota.series USING btree (series_id)"),
                       ("prop_line_snapshots", "CREATE INDEX pls_obs ON dota.prop_line_snapshots USING btree (observed_at DESC)")],
           "columns": {"scraper_state": ["key", "value", "updated_at"]},
           "answers": {"FROM dota.series": t1, "FROM dota.scraper_state": t1, "FROM dota.prop_line_snapshots": t1}}
    got = of.read_dota_watermarks(_Con(ddb))
    assert got["series"]["at"] == got["state"]["at"] == got["pp_snapshots"]["at"] == t1.isoformat()
    assert got["pp_snapshots"]["bounded_by"] == "observed_at"

    # cached read: a failed refresh keeps the last values with their own times and says so
    monkeypatch.setattr(of, "_WM", {"at": 0.0, "val": None})
    state = {"h": hdb, "d": ddb}
    val = of.collector_watermarks(time.time(), hltv_con=lambda: _Con(state["h"]), dota_con=lambda: _Con(state["d"]))
    assert val["hltv"]["schedule"]["at"] == t1.isoformat()
    state["h"] = dict(hdb, fail=True)
    val2 = of.collector_watermarks(time.time() + of.WM_TTL + 1, hltv_con=lambda: _Con(state["h"]), dota_con=lambda: _Con(state["d"]))
    assert val2["hltv"]["schedule"]["at"] == t1.isoformat() and val2["hltv"]["schedule"]["error"]
    assert val2["hltv"]["schedule"]["kept_from"] == val["hltv"]["read_at"]
    val3 = of.collector_watermarks(time.time() + of.WM_TTL + 2, hltv_con=lambda: _Con(state["h"]), dota_con=lambda: _Con(state["d"]))
    assert val3 is val2                                                       # cached: no DB read on every /health


def test_collector_watermarks_reach_health_ops(monkeypatch):
    import ops_freshness as of
    import server
    now = time.time()
    monkeypatch.setitem(server.STATS, "since", now - 10 * 86400)
    monkeypatch.setattr(server, "_OPS", {"at": 0.0, "out": None})
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    wm = {"hltv": {"schedule": {"at": _iso(now - 9 * 3600)}}, "dota": {}}
    monkeypatch.setattr(of, "collector_watermarks", lambda now_ts, **k: wm)
    monkeypatch.setattr(of, "_hltv_configured", lambda: True)
    c = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"]
    assert c["hltv_collector_schedule"]["state"] == "warn"
    wm["hltv"]["schedule"]["at"] = _iso(now - 60)
    monkeypatch.setattr(server, "_OPS", {"at": 0.0, "out": None})
    c = server.ops_checks(now=datetime.fromtimestamp(now, timezone.utc))["checks"]
    assert c["hltv_collector_schedule"]["state"] == "ok"
