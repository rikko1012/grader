"""700 members at once on the tracking route sh-2 touches (Codex decision 2026-12-03 B / G): POST /api/sports/picks/track
now builds the pick's as-shown block (sports/picks.as_shown_at_track: the cached grade marks + arithmetic, no new store,
file or lock) inside the existing bounded read-only store pool, then GET /api/sports/picks/mine reads it back. No 500,
every tracked pick carries its as-shown block on the excluding-pushes basis, every busy answer is the pool's own 503.
Fixture world only (slip_world); an NBA whole line with a 5% push chance (cal_quote stub)."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from sports import picks, store, web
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
    yield con, rid, f
    con.close()


def _req(path, body=None, member="m0"):
    return web.Request(path=path, method="POST" if body is not None else "GET", query={},
                       body=json.dumps(body).encode() if body is not None else b"", member=member, role="member")


def test_700_members_track_and_read_back_as_shown_picks(world):
    con, rid, f = world
    item = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id,
            "shown": {"p_over": 0.52, "p_under": 0.43, "p_push": 0.05}, "surface": "board"}

    def track(i):
        code, body, _ = web.dispatch(_req("/api/sports/picks/track", {"picks": [item]}, member=f"m{i}"))
        return code, json.loads(body)

    with ThreadPoolExecutor(max_workers=N) as ex:
        res = list(ex.map(track, range(N)))
    codes = [c for c, _ in res]
    assert 500 not in codes and set(codes) <= {200, 503}
    assert all(b.get("error") == "sports_busy" for c, b in res if c == 503)
    ok = [b for c, b in res if c == 200]
    assert len(ok) >= N // 2 and all(r["ok"] for b in ok for r in b["results"])
    picks.drain()
    pc = picks.connect()
    try:
        assert picks.ingest(pc)["picks"] == len(ok)
        rows = [json.loads(p) for (p,) in pc.execute("SELECT payload FROM picks")]
    finally:
        pc.close()
    want = round(0.52 / 0.95, 6)
    assert rows and all(r["as_shown"]["basis"] == "excl_push" and r["as_shown"]["chance"] == want for r in rows)

    def mine(i):
        code, body, _ = web.dispatch(_req("/api/sports/picks/mine", member=f"m{i}"))
        return code, json.loads(body)

    with ThreadPoolExecutor(max_workers=N) as ex:
        got = list(ex.map(mine, range(N)))
    assert 500 not in [c for c, _ in got]
    read = [p for c, b in got if c == 200 for p in b.get("picks") or []]
    assert read and all(p["chance_basis"] == "excl_push" and p["p_side"] == want and p["p_push"] == 0.05 for p in read)
    print(f"\nLOAD700 track: {codes.count(200)} x 200, {codes.count(503)} x 503 (pool busy); mine: "
          f"{sum(1 for c, _ in got if c == 200)} x 200, {sum(1 for c, _ in got if c == 503)} x 503")
