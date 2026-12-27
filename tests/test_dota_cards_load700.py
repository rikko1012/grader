"""dota-cards-1203: 700 members at once opening Dota line CARDS with player_data (SCOUT_DOTA_CARD_DATA default on): PrizePicks
kills, PrizePicks fantasy (the sentence only), Underdog kills and Underdog fantasy (the owner-confirmed formula over last hits),
over the REAL batched history read against a fake read-only database (20 ms per statement, ~a year of rows per player, last hits
recorded). The shared board is expired every 0.1 s. No 5xx, every card has its player data and the right history, every database
read is ONE connection with exactly five SELECTs, and reads stay shared (never one per member)."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_underdog as du
import server
import whop_auth
import workspace_api
import workspace_dota as wd
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.dota_loopback import initial_connect
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import shifted
from tests.test_dota_player_data import lane_map
from tests.test_dota_player_data_load700 import big_queue, _get  # noqa: F401
from tests.test_dota_cards import fantasy_feed


def test_700_members_open_dota_cards_with_player_data(big_queue, env, monkeypatch):
    import psycopg2
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("DOTA_READ_DSN", "dbname=fake")
    monkeypatch.delenv("SCOUT_DOTA_UD", raising=False)
    monkeypatch.delenv("SCOUT_DOTA_CARD_DATA", raising=False)
    now = datetime.now(timezone.utc)
    names = ["Player"] + sorted({r["player"] for r in du.parse(shifted(), time.time())})
    players = [(i, n, 1 + i % 5, 1000 + i // 5) for i, n in enumerate(names)]
    year = []                                                # ~ a year per player: 100 series x 2 maps
    for pid, *_ in players:
        for s in range(100):
            ended = now - timedelta(days=3 + s * 3)
            for m in (1, 2):
                year.append((pid * 1000 + s, m, ended, 5 + m, 3, 8, "Hero", 500, 600, 1000 + pid // 5, 1000 + pid // 5,
                             "Team", "Opp", pid * 10000 + s * 10 + m, 1 + pid % 5, None, 30, 25, True, pid, 200 + m))
    early = [(1000 + t, 900 + k, now - timedelta(days=k + 1), k % 2 == 0, 400 - 50 * k, 3, 2, 1, 1)
             for t in range(len(players) // 5 + 1) for k in range(20)]
    lanes = lane_map(1)
    lock = threading.Lock()
    box = {"conns": 0, "stmts": []}

    def connect(*a, **k):
        assert "default_transaction_read_only=on" in k["options"]
        with lock:
            box["conns"] += 1
        mine = []

        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a):
                with lock:
                    box["stmts"].append(len(mine))
            def execute(s, sql, params=None):
                time.sleep(0.02)                             # a real round trip per statement
                mine.append(sql)
                s.out = (([("table", "game_player_lanes"), ("column", "game_player_lanes.fetched_at")]
                          + [("column", "games." + c) for c in ("radiant_gold_lead_10", "radiant_kills_10", "dire_kills_10")])
                         if "information_schema" in sql else players if "FROM dota.players" in sql
                         else early if "AS gold_lead" in sql else lanes if "game_player_lanes l" in sql
                         else [r for r in year if r[19] in set(params["ids"])])
            def fetchall(s): return s.out

        class Con:
            def set_session(s, **k): assert k.get("readonly") is True
            def cursor(s): return Cur()
            def close(s): pass
        return Con()
    monkeypatch.setattr(psycopg2, "connect", connect)
    doc = feed()
    doc["data"] += fantasy_feed()["data"]
    monkeypatch.setattr(dota_history, "board", lambda max_age=0: (json.loads(json.dumps(doc)), now.isoformat()))
    monkeypatch.setattr(du, "_fetch", lambda: shifted())
    import dota_pp_direct
    monkeypatch.setattr(dota_pp_direct, "enabled", lambda: False)
    wd.reset()
    _get(env.port, "board?sport=dota")
    for t in threading.enumerate():
        if t.name.startswith("dota-underdog"):
            t.join(20)
    server._RESULTS.clear()
    st, b = _get(env.port, "board?sport=dota")
    for t in threading.enumerate():
        if t.name.startswith("dota-underdog"):
            t.join(20)
    server._RESULTS.clear()
    st, b = _get(env.port, "board?sport=dota")
    recs = json.loads(b)["records"]
    assert st == 200 and {r["offer"]["platform"] for r in recs} == {"prizepicks", "underdog"}
    pick = [next(r for r in recs if r["offer"]["platform"] == p and s in r["market"]["stat"])
            for p in ("prizepicks", "underdog") for s in ("Kills", "Fantasy")]
    # Underdog fantasy, per series: maps 1+2 of (3*(5+m) + 2*8 - 3 + 0.02*(200+m)) = 18+16-3+4.02 + 21+16-3+4.04 = 73.06
    ud_fp = next(r for r in pick if r["offer"]["platform"] == "underdog" and "Fantasy" in r["market"]["stat"])
    assert ud_fp["history"]["l10"]["n"] == 10 and ud_fp["history"]["avg"] == 73.06
    paths = ["board?sport=dota"] + [f"line?sport=dota&book={r['offer']['platform']}&id={r['offer']['offer_id']}" for r in pick]
    box.update(conns=0, stmts=[])
    stop = threading.Event()

    def swing():
        while not stop.is_set():
            server._RESULTS.clear()
            time.sleep(0.1)

    refused = []

    def member(i):
        out = []
        h = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            initial_connect(h, i, refused)
            for p in paths:
                h.request("GET", API + p, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "identity"})
                x = h.getresponse()
                body = x.read()
                ok = x.status
                if p.startswith("line") and x.status == 200:
                    d = json.loads(body)
                    pd, hist, stat = d.get("player_data"), d["history"], d["record"]["market"]["stat"]
                    if "Fantasy" in stat and d["record"]["offer"]["platform"] == "prizepicks":
                        good = pd and pd["games"] == [] and hist.get("unavailable") == wd.HISTORY_UNAVAILABLE
                    elif "Fantasy" in stat:
                        good = (pd and pd["games"] and pd["games"][0].get("fp") is not None and "unavailable" not in hist
                                and [g["value"] for g in hist["series"][:2]] == [73.06, 73.06])
                    else:
                        good = pd and pd["games"] and hist["series"]
                    ok = 200 if good else 599
                out.append(ok)
        finally:
            h.close()
        return out
    sw = threading.Thread(target=swing, daemon=True)
    t1 = time.time()
    sw.start()
    codes = []
    try:
        with ThreadPoolExecutor(max_workers=700) as ex:
            for out in ex.map(member, range(700)):
                codes.extend(out)
    finally:
        stop.set()
        sw.join(5)
    took = time.time() - t1
    swings = max(1, round(took / 0.1))
    print(f"\nload700 dota cards: {dict((k, codes.count(k)) for k in set(codes))} players {len(players)} "
          f"rows {len(year)} db reads {box['conns']} statements/read {sorted(set(box['stmts']))} took {took:.1f}s")
    print(f"Pre-request loopback refusals {len(refused)}, members affected {len(set(refused))}")
    assert len(codes) == 700 * len(paths)
    assert set(codes) == {200}, {k: codes.count(k) for k in set(codes)}
    assert set(box["stmts"]) <= {5}, box["stmts"]                 # one batched read: five SELECTs, never one per player
    assert box["conns"] <= 2 * swings + 4, (box["conns"], took)   # shared rebuilds, never one read per member
    assert took < 55, took
    workspace_api.reset()
