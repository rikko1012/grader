"""700 members at once on the tracking route sh-2 touches (Codex decision 2026-12-03 B / G): POST /api/sports/picks/track
now builds the pick's as-shown block (sports/picks.as_shown_at_track: the cached grade marks + arithmetic, no new store,
file or lock) inside the existing bounded read-only store pool, then GET /api/sports/picks/mine reads it back. No 500,
every tracked pick carries its as-shown block on the excluding-pushes basis, and no request is turned away (0 x 503 on
both routes). The board's grade_marks.json is seeded (a pb-1 mark on the tracked record), so the marks read on the
track path runs under the load too. Fixture world only (slip_world); an NBA whole line with a 5% push chance
(cal_quote stub). In-process web.dispatch, not HTTP (the HTTP load700 suites cover the board / card routes).

Admission (track-busy 2026-12-03): live, these routes are reached only through sports/service.Server, which runs at most
SPORTS_SERVICE_THREADS requests at once (a connection waits SPORTS_SERVICE_QUEUE_MS for a slot, else the canned 503);
the other members queue in the listen backlog (1,024). The 700 members are admitted the same way here (_admitted), so
at most THREADS threads reach the store pool, as live. Was: 700 threads straight into web.dispatch, ~696 of them waiting
on the 4-slot pool's 1 s DB_WAIT_S at once - a shape the live service cannot produce; its tail crossed 1 s on slow CI
runners (2 of the 6 sports jobs with a junit record of it on 2026-12-03, both the ~655 s runs: 3 and 5 x 503). A canned
503 counts as a refusal."""
import json
import threading

import pytest

from sports import grade_rules, picks, service, snapshots, store, web
from sports.tests import slip_world as w

N = 700


@pytest.fixture
def world(monkeypatch):
    con = store.connect()
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(picks, "clock", lambda: w.NOW)
    legs = w.world(con, [("h1", "T1", 1, "over", 0.61)])
    rid, f = legs["h1"]
    ca = {"po": 0.52, "pu": 0.43, "pp": 0.05, "raw": [0.52, 0.43, 0.05], "v": "cal-mi-1:abc", "mode": "S", "src": "file",
          "f": f.forecast_id}
    monkeypatch.setattr(picks, "cal_quote", lambda lg, r, fid: dict(ca))
    gm = snapshots.snap_root() / "nba" / "grade_marks.json"
    gm.parent.mkdir(parents=True, exist_ok=True)
    gm.write_text(json.dumps({"marks": {rid: {"ln": "over", "gr": "Lean", "gr0": "C", "pb": True, "n4": "n4s-1",
                                              "pe": True}}}), encoding="utf-8")
    monkeypatch.setattr(grade_rules, "_MARKS", {})
    yield con, rid, f
    con.close()


def _req(path, body=None, member="m0"):
    return web.Request(path=path, method="POST" if body is not None else "GET", query={},
                       body=json.dumps(body).encode() if body is not None else b"", member=member, role="member")


CANNED = (503, {"error": "sports_busy"})                 # service.BUSY_RESPONSE: no slot within QUEUE_S (by identity)


def _admitted(fn, n=N, threads=None):
    """Run fn(0..n-1) as n simultaneous members admitted like service.Server.process_request: ONE accept loop takes the
    queued connections in order, waits at most service.QUEUE_S for one of service.THREADS slots (else the canned 503),
    and runs the request on its own thread, which frees the slot when it ends. -> results in member order."""
    slots = threading.BoundedSemaphore(threads or service.THREADS)
    out, workers = [None] * n, []

    def run(i):
        try:
            out[i] = fn(i)
        finally:
            slots.release()
    for i in range(n):
        if not slots.acquire(timeout=service.QUEUE_S):
            out[i] = CANNED
            continue
        t = threading.Thread(target=run, args=(i,), daemon=True)
        t.start()
        workers.append(t)
    for t in workers:
        t.join()
    return out


def test_700_members_track_and_read_back_as_shown_picks(world):
    con, rid, f = world
    item = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
            "shown": {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}, "surface": "board"}

    def track(i):
        code, body, _ = web.dispatch(_req("/api/sports/picks/track", {"picks": [item]}, member=f"m{i}"))
        return code, json.loads(body)

    res = _admitted(track)
    codes = [c for c, _ in res]
    assert codes.count(200) == N, (codes.count(503), codes.count(500), sum(1 for r in res if r is CANNED))
    ok = [b for c, b in res if c == 200]
    assert all(r["ok"] for b in ok for r in b["results"])
    picks.drain()
    pc = picks.connect()
    try:
        assert picks.ingest(pc)["picks"] == len(ok)
        rows = [json.loads(p) for (p,) in pc.execute("SELECT payload FROM picks")]
    finally:
        pc.close()
    want = round(0.52 / 0.95, 6)
    assert len(rows) == N and all(r["as_shown"]["basis"] == "excl_push" and r["as_shown"]["chance"] == want
                                  and r["as_shown"]["reason"] == "pb" for r in rows)          # the seeded mark was read

    def mine(i):
        code, body, _ = web.dispatch(_req("/api/sports/picks/mine", member=f"m{i}"))
        return code, json.loads(body)

    got = _admitted(mine)
    assert [c for c, _ in got].count(200) == N
    read = [p for c, b in got if c == 200 for p in b.get("picks") or []]
    assert read and all(p["chance_basis"] == "excl_push" and p["p_side"] == want and p["p_push"] == 0.05 for p in read)
    print(f"\nLOAD700 track: {codes.count(200)} x 200, {codes.count(503)} x 503 (pool busy); mine: "
          f"{sum(1 for c, _ in got if c == 200)} x 200, {sum(1 for c, _ in got if c == 503)} x 503")
