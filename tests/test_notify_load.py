"""notify-1227 load: 700 members with everything on and 50 stars each, 15,000 board rows, one drop and 300 settlements in one round. On GitHub only
(CI is set there): the owner's PC is slow and in use. The times are printed; the limits are far above them."""
import os
import threading
import time
import warnings

import pytest

import notify
import workspace_alerts as wa
from tests.test_notify import NOW, box, drop, iso, row, settle  # noqa: F401

pytestmark = pytest.mark.skipif(not os.environ.get("CI"), reason="load test: on GitHub only")
MEMBERS, ROWS, STARS, RESULTS = (int(x) for x in os.environ.get("NOTIFY_LOAD", "700,15000,50,300").split(","))


def test_a_round_for_700_members(box):  # noqa: F811
    feeds = {("nba", "prizepicks"): True, ("nba", "underdog"): True, ("nfl", "prizepicks"): True}
    stats, players = ("Points", "Rebounds", "Assists", "Threes", "Steals"), ROWS // 5
    rows = [row(f"P{i // 5} Name", 10.5 + i % 5, stat=stats[i % 5], sport="nba" if i % 3 else "nfl", offer=f"o{i}") for i in range(ROWS)]
    ids = [f"m{i:03d}" for i in range(MEMBERS)]
    keys = sorted({r["sport"] + "|" + r["player"]["key"] for r in rows})
    for i, m in enumerate(ids):
        box.on(m, NOW - 10, kinds={"saved": True, "potd": True}, tz="America/Chicago")
        assert box.store.put_state(m, 0, {"prefs": {"researchHub": {"watch": [keys[(i * 7 + k * 53) % len(keys)] for k in range(STARS)],
                                                                   "alerts": [{"name": "A", "filters": {"sport": "nba", "stat": "nba|points"}}]}}})["ok"]
    receipts = []

    def seed(con):
        for i in range(RESULTS):
            m, r = ids[i], f"r{i}"
            con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, legs, sports, scratch) VALUES(?,?,?,?,?,?,?,0)", (f"s{i}", m, iso(NOW), "prizepicks", "single", 1, '["nba"]'))
            receipts.append(r)
    box.store.submit(seed)
    legs = [dict(receipt_id=r, member=ids[i], slip_id=f"s{i}", leg_no=0, tracked_at=iso(NOW), sport="nba", platform="prizepicks", row_id=r, offer_rev="1", side="over", line=10.5,
                 line_type="standard", forecast_id=1, match_slug=r, match_key=r, nick="a", prop="Points", scope="full_game", scratch=0, payload="{\"player\": \"A B\", \"stat_label\": \"Points\"}",
                 settle_key=r) for i, r in enumerate(receipts)]
    box.store.submit(lambda con: con.executemany(f"INSERT INTO receipts({','.join(legs[0])}) VALUES({','.join(':' + k for k in legs[0])})", legs))
    took = {}

    def step(name, fn):
        t = time.perf_counter()
        out = fn()
        took[name] = took.get(name, 0) + time.perf_counter() - t
        return out

    def turn(board, at, tag):
        step(tag + " before", lambda: notify.before(box.root, box.store, at))
        sports, stars = step(tag + " wanted", lambda: notify.wanted(box.root, box.store, at))
        cursor = ""
        for _ in range(8):                                                             # 100 saved-filter members a round, as before
            got = step(tag + " look", lambda: notify.look(box.root, box.store, board, {"feeds": feeds, "held": []}, stars, lambda u: True, now=at, after=cursor, sports=sports))
            cursor = got["cursor"]
            if got["scanned"] < 100:
                break
        return step(tag + " flush", lambda: notify.flush(box.root, box.store, lambda u: True, now=at, gap=0, whop=box.whop, budget=600))
    turn(rows, NOW, "first")
    assert box.sent == []                                                              # a baseline, no flood
    drop(box, NOW + 60)
    for i, r in enumerate(receipts):
        settle(box, r, ("hit", "miss")[i % 2], 11, NOW + 100) if i < 5 else None
    box.store.submit(lambda con: con.executemany("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,1,'hit',11,?)", [(r, iso(NOW + 100)) for r in receipts[5:]]))
    moved = [row(r["player"]["name"], r["offer"]["line"] + (1 if i % 500 == 0 else 0), stat=r["market"]["stat_label"], sport=r["sport"], offer=r["offer"]["offer_id"]) for i, r in enumerate(rows)]
    out = turn(moved, NOW + 300, "busy")
    kinds = {k: sum(1 for _, n in box.sent if n["kind"] == k) for k in notify.KINDS}
    warnings.warn(f"notify load: {({k: round(v, 2) for k, v in took.items()})} {kinds}")      # stands in the run's summary
    assert out["sent"] == len(box.sent) == len({m for m, _ in box.sent}) == MEMBERS and out["left"] == 0      # one message each
    assert kinds["results"] == RESULTS and kinds["starred"] and kinds["drops"]
    assert took["busy before"] < 5 and took["busy look"] < 30 and took["busy flush"] < 60


def test_a_short_turn_goes_on_where_it_stopped(box, monkeypatch):  # noqa: F811
    for i in range(60):
        box.on(f"m{i:02d}")
    drop(box, NOW + 10)
    monkeypatch.setattr(wa, "cooldown_s", lambda: 900)
    monkeypatch.setattr(box, "whop", lambda *a: time.sleep(0.003) or box.sent.append(a[1:]) or "queued")
    rounds = 0
    while len(box.sent) < 60 and rounds < 80:
        notify.flush(box.root, box.store, lambda u: True, now=NOW + 300 + rounds, gap=0, whop=box.whop, budget=0.02)
        rounds += 1
    assert sorted(m for m, _ in box.sent) == [f"m{i:02d}" for i in range(60)] and rounds > 1


def test_100_members_switch_on_at_the_same_moment(box):  # noqa: F811
    bad = []

    def one(i):
        try:
            assert box.on(f"m{i}")["on"]
        except Exception as e:                              # noqa: BLE001
            bad.append(repr(e))
    ts = [threading.Thread(target=one, args=(i,)) for i in range(100)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not bad
