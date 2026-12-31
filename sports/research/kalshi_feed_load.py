"""How much the Kalshi stream costs at full size: python -m sports.research.kalshi_feed_load <empty folder> [markets] [messages a second] [seconds]

A made-up exchange on 127.0.0.1 (sports/tests/kalshi_fake_server.py), the feed in its own process as on the server. No request leaves this
machine and the real data folder is not touched."""
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

CHILD = """
import json, sys, threading, time
from sports import kalshi_feed as kf
class Plain:
    def __init__(self, env=None): pass
    def headers(self, now=None): return ["KALSHI-ACCESS-KEY: made-up-key-0001"]
kf.Signer = Plain
f = kf.Feed()
def report():
    while True:
        time.sleep(1)
        print(json.dumps({"cpu": time.process_time(), "at": time.time(), **f.n, "live": f.state, "subscribed": len(f.live), "waiting": len(f.pending)}), flush=True)
threading.Thread(target=report, daemon=True).start()
kf.run(url=sys.argv[1], feed=f, find=False)
"""


def main(folder, n=10000, rate=1000, seconds=120):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise SystemExit("the folder is not empty")
    os.environ["SPORTS_DATA_DIR"] = str(folder)
    from sports import config, kalshi, kalshi_feed as kf, scheduler
    from sports.tests.kalshi_fake_server import FakeKalshi, event
    assert Path(config.DATA_DIR).resolve() == folder.resolve()
    codes = ["ATL", "BOS", "CHI", "DAL", "DEN", "DET", "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NYK", "OKC"]
    day = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%y%b%d").upper()
    f, per = kf.Feed(), max(1, n // (len(kalshi.SERIES["nba"]) * 8))
    for s in kalshi.SERIES["nba"]:
        f.found(s, [event(s, day + codes[2 * g] + codes[2 * g + 1], per, [(f"Player {chr(65 + i)}", f"{codes[2 * g]}P{i}") for i in range(20)]) for g in range(8)], time.time())
    f.flush()
    names = sorted(f.book)
    with FakeKalshi() as server:
        p = subprocess.Popen([sys.executable, "-c", CHILD, server.url], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
        rows, peak, sent = [], 0, 0

        async def push(k, bid):
            for ws in server.live:
                for i in range(k):
                    await ws.send_str(server.price(names[(push.i + i) % len(names)], None, bid))
            push.i += k
        push.i = 0
        try:
            t0 = time.time()
            ready = None
            while time.time() - t0 < seconds + 90:
                row = json.loads(p.stdout.readline())
                peak = max(peak, scheduler.rss_mb(p.pid) or 0)
                if ready is None and row["prices"] >= len(names):
                    ready = row
                    print(f"{len(names)} markets priced {row['at'] - t0:.0f} s after the start, {row['cpu']:.1f} s of CPU", flush=True)
                if ready:
                    rows.append(row)
                    asyncio.run_coroutine_threadsafe(push(rate, 30 + sent % 40), server.loop).result(30)
                    sent += 1
                    if row["at"] - ready["at"] > seconds:
                        break
        finally:
            p.kill()
    a, b = rows[0], rows[-1]
    t, size = b["at"] - a["at"], sum(x.stat().st_size for x in folder.glob("kalshi_feed.db*")) / 1e6
    print(f"{(b['messages'] - a['messages']) / t:.0f} messages a second for {t:.0f} s: CPU {100 * (b['cpu'] - a['cpu']) / t:.1f}% of one core, "
          f"peak memory {peak:.0f} MB, {(b['writes'] - a['writes']) / t:.0f} rows a second written, store {size:.1f} MB, malformed {b['malformed']}")
    c0 = time.process_time()
    state, got = kf.read(("nba",))
    print(f"read(): {len(got)} markets, {1000 * (time.process_time() - c0):.0f} ms")


if __name__ == "__main__":
    main(sys.argv[1], *map(int, sys.argv[2:]))
