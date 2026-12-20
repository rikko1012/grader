"""A3(c): pull the slim fields of the CS2 pick log + each pick's FIRST forecast quote through the paged admin exports
(cs2_scout_ops/opsget.py - the token never passes through here). Read-only, one page at a time, 1 s apart.
usage: python pull.py <out dir>   ->  <out>/picks.jsonl, <out>/first_quotes.jsonl"""
import json
import subprocess
import sys
import time
from pathlib import Path

OPS = "C:/Users/tikic/cs2_scout_ops/opsget.py"
PICK_KEYS = ("id", "book", "line_type", "prop", "scope", "status", "hit", "result", "match_slug", "match_start", "test",
             "pick", "p_pick", "units", "grade", "line", "model_version", "player")


def get(path):
    out = subprocess.run([sys.executable, OPS, "esports", path], capture_output=True, timeout=300)
    return json.loads(out.stdout)


def pull(kind, path, key, keep, out):
    after, cutoff, n = 0, None, 0
    with open(out, "w", encoding="utf-8") as f:
        while True:
            q = f"{path}?limit=2000&after={after}" + (f"&cutoff={cutoff}" if cutoff else "")
            d = get(q)
            cutoff = d["cutoff_id"]
            for r in d.get(key) or ():
                x = keep(r)
                if x is not None:
                    f.write(json.dumps(x) + "\n")
                    n += 1
            after = d["next_after"]
            print(kind, after, cutoff, n, flush=True)
            if d.get("done"):
                return n
            time.sleep(1)


def keep_pick(r):
    return {k: r.get(k) for k in PICK_KEYS}


def keep_first(r):
    if r.get("kind") != "first":
        return None
    q = r.get("quote")
    try:
        q = json.loads(q) if isinstance(q, str) else q
    except ValueError:
        q = None
    q = q or {}
    return {"pick_id": r.get("pick_id"), "fid": r.get("id"), "p_pick": r.get("p_pick"), "pick": r.get("pick"),
            "grade": r.get("grade"), "units": r.get("units"),
            "payout_over": q.get("payout_over"), "payout_under": q.get("payout_under"), "price_over": q.get("price_over"),
            "price_under": q.get("price_under"), "feed_odds_type": q.get("feed_odds_type"),
            "over_available": q.get("over_available"), "under_available": q.get("under_available"), "has_quote": bool(q)}


if __name__ == "__main__":
    o = Path(sys.argv[1])
    o.mkdir(parents=True, exist_ok=True)
    print("picks", pull("picks", "admin/picks.json", "picks", keep_pick, o / "picks.jsonl"))
    print("first", pull("forecasts", "admin/forecasts_page.json", "rows", keep_first, o / "first_quotes.jsonl"))
