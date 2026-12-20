"""cs2-balance-1220 step 1 (PREREG section 3 / 9): read-only pulls from the live esports service.

    python pull.py hltv        # /admin/hltv_export, 3 windows (overlap 2026-10-06..11-05, 11-06..12-06, 12-07..12-18)
    python pull.py picks       # /admin/picks.json, all ids <= 53085, paged 1,000, /health between pages
    python pull.py fcompact    # /admin/forecasts_page.json?compact=1, ids <= 312583, paged 2,000 (id / pick_id / kind map)
    python pull.py finputs     # /admin/forecasts_page.json?inputs=1 for the kind=first forecasts of the needed picks only

One call at a time, ~1 s apart, /health between pages. Resumable (each page is its own file). The admin token is read from
cs2_scout_ops/.admin_token and never printed. Raw pulls are written OUTSIDE the repo (DATA dir below)."""
import gzip
import json
import os
import sys
import time
import urllib.request

TOKEN_FILE = "C:/Users/tikic/cs2_scout_ops/.admin_token"
BASE = "https://cs2-scout.onrender.com"
DATA = "C:/Users/tikic/cs2_scout_ops/data/cs2_balance_1220"
PICKS_CUT = 53085
FC_CUT = 312583
WINDOWS = [("2026-10-06", "2026-11-05"), ("2026-11-06", "2026-12-06"), ("2026-12-07", "2026-12-18")]
HOLD_FROM, HOLD_TO = "2026-11-07", "2026-12-20"      # generous match-start window for the forecasts we need (canonical start is
                                                       # applied later in data.py)


def _tok():
    return open(TOKEN_FILE).read().strip()


def get(path, timeout=240, tries=4):
    t = _tok()
    for i in range(tries):
        try:
            req = urllib.request.Request(BASE + path, headers={"X-Admin-Token": t, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return json.loads(b.decode("utf-8"))
        except Exception as e:                                  # noqa: BLE001
            msg = str(e).replace(t, "<token>")[:200]
            print("retry", i, path.split("?")[0], msg, flush=True)
            time.sleep(10 * (i + 1))
    raise RuntimeError("failed " + path.split("?")[0])


def health():
    try:
        get("/health", timeout=60, tries=2)
    except Exception:                                           # noqa: BLE001
        pass
    time.sleep(0.3)


def wgz(path, obj):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def rgz(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def pull_hltv():
    d = os.path.join(DATA, "hltv")
    os.makedirs(d, exist_ok=True)
    for a, b in WINDOWS:
        out = os.path.join(d, f"hltv_export_{a}_{b}.json.gz")
        if os.path.exists(out):
            continue
        j = get(f"/admin/hltv_export?from={a}&to={b}", timeout=400)
        wgz(out, j)
        print("hltv", a, b, len(j.get("rows", [])), flush=True)
        health()


def pull_picks():
    d = os.path.join(DATA, "picks")
    os.makedirs(d, exist_ok=True)
    after = 0
    while True:
        out = os.path.join(d, f"picks_after_{after:06d}.json.gz")
        if os.path.exists(out):
            j = rgz(out)
        else:
            j = get(f"/admin/picks.json?after={after}&cutoff={PICKS_CUT}&limit=1000")
            if j.get("cutoff_id") != PICKS_CUT:
                raise RuntimeError("cutoff changed")
            wgz(out, j)
            print("picks after", after, len(j["picks"]), flush=True)
            health()
        if j["done"] or not j["picks"]:
            break
        after = j["next_after"]


def pull_fcompact():
    d = os.path.join(DATA, "fcompact")
    os.makedirs(d, exist_ok=True)
    after = 0
    while True:
        out = os.path.join(d, f"fc_after_{after:06d}.json.gz")
        if os.path.exists(out):
            j = rgz(out)
        else:
            j = get(f"/admin/forecasts_page.json?after={after}&cutoff={FC_CUT}&limit=2000&compact=1")
            # keep the join keys only (no grade / outcome fields)
            j["rows"] = [{k: r.get(k) for k in ("id", "pick_id", "kind", "logged_at", "match_start")} for r in j["rows"]]
            wgz(out, j)
            print("fcompact after", after, len(j["rows"]), flush=True)
            health()
        if j["done"] or not j["rows"]:
            break
        after = j["next_after"]


def picks_all():
    d = os.path.join(DATA, "picks")
    rows = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".json.gz"):
            rows += rgz(os.path.join(d, f))["picks"]
    seen = {}
    for r in rows:
        seen[r["id"]] = r
    return [seen[k] for k in sorted(seen)]


def fc_all():
    d = os.path.join(DATA, "fcompact")
    rows = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".json.gz"):
            rows += rgz(os.path.join(d, f))["rows"]
    return rows


def needed_forecast_ids():
    """kind=first forecasts of every picks row that is CS2 kills / HS Maps 1-2 with a listed start in the generous window (any book,
    any line type, any status: MB-1 needs every board player's first-grade lambda)."""
    need_p = set()
    for r in picks_all():
        if r.get("prop") in ("kills", "hs") and str(r.get("scope") or "12") == "12":
            st = str(r.get("match_start") or "")[:10]
            if HOLD_FROM <= st <= HOLD_TO:
                need_p.add(r["id"])
    ids = sorted(r["id"] for r in fc_all() if r.get("kind") == "first" and r.get("pick_id") in need_p)
    return ids, need_p


GAP = 40
KEEP_INPUT = ("prop", "line", "line_type", "scope", "recent_avg", "recent_n", "environment", "is_standin", "roster_confirmed")


def slim(r):
    inp = r.get("inputs") or {}
    keep = {k: r.get(k) for k in ("id", "pick_id", "kind", "logged_at", "match_start", "line", "pick", "p_pick", "p_more",
                                   "lambda", "model_version")}
    keep["inputs"] = {k: inp.get(k) for k in KEEP_INPUT}
    pf = dict(inp.get("perf") or {})
    pf.pop("g7", None)
    pf.pop("perf2", None)
    keep["inputs"]["perf"] = pf
    return keep


def pull_finputs():
    d = os.path.join(DATA, "finputs")
    os.makedirs(d, exist_ok=True)
    ids, need_p = needed_forecast_ids()
    print("needed first forecasts", len(ids), "of picks", len(need_p), flush=True)
    have = set()
    for f in os.listdir(d):
        if f.endswith(".json.gz"):
            have |= {r["id"] for r in rgz(os.path.join(d, f))["rows"]}
    todo = [i for i in ids if i not in have]
    print("todo", len(todo), flush=True)
    calls = 0
    while todo:
        start = todo[0]
        # a page from start: extend over needed ids while the gap to the next one is <= GAP and the page stays <= 500 rows
        k = 1
        while k < len(todo) and todo[k] - todo[k - 1] <= GAP and todo[k] - start < 500:
            k += 1
        last = todo[k - 1]
        lim = last - start + 1
        j = get(f"/admin/forecasts_page.json?after={start - 1}&cutoff={FC_CUT}&limit={lim}&inputs=1")
        want = set(todo[:k])
        rows = [slim(r) for r in j["rows"] if r["id"] in want]
        wgz(os.path.join(d, f"fi_{start:06d}_{last:06d}.json.gz"), {"rows": rows})
        got = {r["id"] for r in rows}
        missing = want - got
        if missing:
            print("missing", len(missing), "in", start, last, flush=True)
        todo = [i for i in todo[k:]]
        calls += 1
        if calls % 10 == 0:
            print("finputs calls", calls, "left", len(todo), flush=True)
        health()
    print("finputs done", calls, flush=True)


if __name__ == "__main__":
    {"hltv": pull_hltv, "picks": pull_picks, "fcompact": pull_fcompact, "finputs": pull_finputs}[sys.argv[1]]()
