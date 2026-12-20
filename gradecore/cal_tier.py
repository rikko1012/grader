"""cal-tier-1220: the printed chance per grade tier = the rate such chances have won (owner PDF 2026-12-20, "Calibration comes
first ... fix calibration per tier before adding features that show it"; the owner overrode the 2026-11-05 rollback for this).

One monotone map per sport (and per stat | period where the fit window holds MIN_STAT rows; else the sport's pooled table),
fitted on settled graded picks and tested walk-forward (cs2_scout_ops/logs/upgrade_1220/cal: PROTOCOL_cal-tier-1220.md, frozen
before the first result; v2 amendment before any fold was scored):

    q      = the chance of the model's favoured side, no push (>= 50% by construction)
    bins   = the sport's letter cuts + 50 / 60 / 65 / 70 / 75 / 80 / 90% (a bin under MIN_BIN fit rows joins the bin below)
    value  = (wins + PRIOR x mean q) / (n + PRIOR), then weighted pool-adjacent-violators (never decreasing), clamped [50%, 99%]
    c(q)   = piecewise linear through (50%, 50%) and the (mean q, value) points, flat beyond the last one,
             + TIE x (q - 50%) so the order of the board is kept; never under 50% (the side never flips), never over 99%

A graded side whose own chance is under 50% (a one-sided line where the model favours the side the app leaves out) prints
1 - c(1 - p): the same map read from the other side. Pushes keep their mass.

Letters are re-derived from the shown chance by each sport's existing letter rule; stakes are never raised (callers take
min(model stake, rule stake at the shown chance)). Only sports whose walk-forward test passed carry a table here (verdict
"pass"); every other sport returns None and prints exactly as before.

Switch: CAL_TIER_1220=1 (both services set it in DEFAULT_ON; Render "0" turns it off everywhere). Per sport:
CAL_TIER_1220_<SPORT>=0 (CS2, NBA, NFL, SOCCER, TENNIS, LOL, DOTA). Unset in tests / scripts: inert.
A sport whose test FAILED keeps its fitted tables in the artifact (for the owner's board preview) but is never served, unless
the owner names it in CAL_TIER_1220_OWNER_ON (comma list; unset = none) - the Dota owner-override pattern. Only OWNER_OK sports
can be named (cs2, soccer, tennis: their maps were fitted on the chance their hook receives and they missed on one rule); NFL (log
loss worse, fitted on pa-1b while board_view would read raw sm-1) and Dota (no hook) cannot. Only NBA passed (2026-12-20, v3).

Pure python (no numpy, no sport imports): the CS2 web server, the soccer / tennis member app and the sports service all read it.
"""
import hashlib
import json
import math
import os
import time
from pathlib import Path

VERSION = "cal-tier-1220"
FLAG = "CAL_TIER_1220"
SPORTS = ("cs2", "nba", "nfl", "soccer", "tennis", "lol", "dota")
PATH = Path(__file__).resolve().parent / "cal_tier_1220.json"
FLOOR, CEIL = 0.5, 0.99
TIE = 0.02
PRIOR = 30.0
MIN_BIN = 50
MIN_STAT = 800
BASE_EDGES = (0.50, 0.60, 0.65, 0.70, 0.75, 0.80, 0.90)
CUTS = {"esports": (0.55, 0.57, 0.63, 0.68, 0.74, 0.80),           # grader.grade_from_p (CS2, LoL, Dota)
        "sports": (0.5345, 0.5559, 0.60),                           # sports-gp-1 bands (NBA, NFL)
        "expansion": (0.55, 0.585, 0.62, 0.66, 0.72)}               # gradecore.policy.LETTER_CUTS (soccer, tennis)
CUT_FAMILY = {"cs2": "esports", "lol": "esports", "dota": "esports", "nba": "sports", "nfl": "sports",
              "soccer": "expansion", "tennis": "expansion"}
OWNER_ENV = "CAL_TIER_1220_OWNER_ON"
OWNER_OK = ("cs2", "soccer", "tennis")             # failed sports the owner switch may serve
CHECK_S = 30.0
_OFF = ("0", "false", "no", "off")
_cache = {"t": 0.0, "mt": None, "obj": None}


# ============================================================================================================ switches
def enabled(sport=None):
    """True when the layer is on (CAL_TIER_1220=1) and, for a sport, its own switch is not "0"."""
    if os.environ.get(FLAG, "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    if sport is None:
        return True
    return os.environ.get(f"{FLAG}_{str(sport).upper()}", "1").strip().lower() not in _OFF


# ============================================================================================================ artifact
def _sha(sports):
    return hashlib.sha256(json.dumps(sports, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def _table_ok(t):
    if not isinstance(t, dict):
        return False
    x, y = t.get("x"), t.get("y")
    return (isinstance(x, list) and isinstance(y, list) and len(x) == len(y) >= 1
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0.5 <= v <= 1 for v in x + y)
            and all(a < b for a, b in zip(x, x[1:])) and all(a <= b for a, b in zip(y, y[1:])))


def validate(obj):
    """-> obj, or raise ValueError."""
    if not isinstance(obj, dict) or obj.get("version") != VERSION or not isinstance(obj.get("sports"), dict):
        raise ValueError("not a cal-tier-1220 artifact")
    for s, d in obj["sports"].items():
        if s not in SPORTS or not isinstance(d, dict) or d.get("verdict") not in ("pass", "fail", "insufficient"):
            raise ValueError(f"bad sport block {s!r}")
        tables = d.get("tables") or {}
        if d["verdict"] == "pass" and "*" not in tables:
            raise ValueError(f"{s}: a passing sport needs its pooled table")
        keys = d.get("keys")
        if keys is not None and (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)):
            raise ValueError(f"{s}: bad keys")
        for k, t in tables.items():
            if not isinstance(k, str) or not _table_ok(t):
                raise ValueError(f"{s}: bad table {k!r}")
    if obj.get("sha") != _sha(obj["sports"]):
        raise ValueError("sha mismatch")
    return obj


def load(force=False, path=None):
    """The committed artifact (validated) or None. Cached; the file is re-checked every CHECK_S seconds."""
    p = Path(path) if path else PATH
    now = time.time()
    if path is None and not force and _cache["mt"] is not None and now - _cache["t"] < CHECK_S:
        return _cache["obj"]
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        mt = None
    if path is None and not force and mt is not None and mt == _cache["mt"]:
        _cache["t"] = now
        return _cache["obj"]
    obj = None
    if mt is not None:
        try:
            obj = validate(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            obj = None
    if path is None:
        _cache.update(t=now, mt=mt if mt is not None else 0, obj=obj)
    return obj


def reset_cache():
    _cache.update(t=0.0, mt=None, obj=None)


def tag(obj=None):
    obj = obj if obj is not None else load()
    return f"{VERSION}:{obj['sha']}" if obj else None


def owner_on():
    """The failed sports the owner turned on by name (CAL_TIER_1220_OWNER_ON)."""
    return {x.strip().lower() for x in os.environ.get(OWNER_ENV, "").split(",") if x.strip().lower() in OWNER_OK}


def live(sport, obj=None):
    """The sport's block when the layer is on for it and its test passed (or the owner named it), else None."""
    if not enabled(sport):
        return None
    obj = obj if obj is not None else load()
    d = ((obj or {}).get("sports") or {}).get(sport)
    if not d or not (d.get("tables") or {}).get("*"):
        return None
    return d if d.get("verdict") == "pass" or (d.get("verdict") == "fail" and sport in owner_on()) else None


# ============================================================================================================ the map
def apply_table(t, q):
    """c(q) for the favoured side's chance q (>= 50%)."""
    q = min(max(float(q), FLOOR), 1.0)
    xs, ys = [FLOOR] + list(t["x"]), [FLOOR] + list(t["y"])
    if q >= xs[-1]:
        v = ys[-1]
    else:
        lo, hi = 0, len(xs) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if xs[mid] <= q:
                lo = mid
            else:
                hi = mid
        x0, x1 = xs[lo], xs[hi]
        v = ys[lo] if x1 == x0 else ys[lo] + (ys[hi] - ys[lo]) * (q - x0) / (x1 - x0)
    return min(max(v + TIE * (q - FLOOR), FLOOR), CEIL)


def table_for(tables, key):
    """(key used, table): the stat | period table when fitted, else the pooled one."""
    if key is not None and key in (tables or {}):
        return key, tables[key]
    return "*", (tables or {}).get("*")


def side_chance(sport, key, p_side, obj=None, block=None):
    """The shown chance of the graded side given its model chance p_side (no push), or None when the layer does not apply
    (off, sport not passed, a stat | period outside the sport's tested keys, bad input). A side under 50% reads the map from
    the other side: 1 - c(1 - p)."""
    d = block if block is not None else live(sport, obj)
    if not d or not isinstance(p_side, (int, float)) or isinstance(p_side, bool) or not math.isfinite(p_side):
        return None
    if not 0.0 <= p_side <= 1.0:
        return None
    if d.get("keys") is not None and key not in d["keys"]:
        return None                                     # a stat | period the test never saw keeps its chance
    _, t = table_for(d.get("tables"), key)
    if not t:
        return None
    if p_side >= 0.5:
        return round(apply_table(t, p_side), 6)
    return round(1.0 - apply_table(t, 1.0 - p_side), 6)


def adjust_three(sport, key, po, pu, pp=0.0, obj=None, block=None):
    """(P(Over), P(Under), P(push)) -> the shown three (push mass unchanged; the favoured side stays favoured), or None."""
    try:
        po, pu, pp = float(po), float(pu), float(pp or 0.0)
    except (TypeError, ValueError):
        return None
    live_mass = po + pu
    if not all(math.isfinite(v) for v in (po, pu, pp)) or live_mass <= 0 or po < 0 or pu < 0:
        return None
    q_over = po / live_mass
    c = side_chance(sport, key, q_over, obj, block)
    if c is None:
        return None
    return live_mass * c, live_mass * (1.0 - c), pp


# ============================================================================================================ fitting
def edges_for(sport):
    cuts = CUTS[CUT_FAMILY[sport]]
    return sorted(set(round(v, 4) for v in tuple(cuts) + BASE_EDGES)) + [1.0001]


def _pav(vals, wts):
    """Weighted pool-adjacent-violators: the closest non-decreasing sequence."""
    blocks = [[v, w, 1] for v, w in zip(vals, wts)]
    out = []
    for b in blocks:
        out.append(b)
        while len(out) > 1 and out[-2][0] > out[-1][0]:
            v2, w2, c2 = out.pop()
            v1, w1, c1 = out.pop()
            w = w1 + w2
            out.append([(v1 * w1 + v2 * w2) / w, w, c1 + c2])
    res = []
    for v, _, c in out:
        res += [v] * c
    return res


def fit_table(q, y, sport, min_bin=MIN_BIN, prior=PRIOR):
    """One table from favoured-side chances q (>= 50%) and outcomes y (1 = that side won). None with no rows."""
    rows = [(float(a), float(b)) for a, b in zip(q, y) if a is not None and a >= 0.5]
    if not rows:
        return None
    edges = edges_for(sport)
    bins = [[lo, hi, []] for lo, hi in zip(edges, edges[1:])]
    for a, b in rows:
        for bn in bins:
            if bn[0] <= a < bn[1]:
                bn[2].append((a, b))
                break
    bins = [bn for bn in bins if bn[2]]
    i = len(bins) - 1                                   # thin bins join the bin below (the lowest joins the one above)
    while i >= 0 and len(bins) > 1:
        if len(bins[i][2]) < min_bin:
            j = i - 1 if i > 0 else 1
            bins[j][2] += bins[i][2]
            bins[j][0], bins[j][1] = min(bins[j][0], bins[i][0]), max(bins[j][1], bins[i][1])
            del bins[i]
            i = min(i, len(bins) - 1)
            continue
        i -= 1
    bins.sort(key=lambda bn: bn[0])
    xs, vals, wts = [], [], []
    for _, _, rs in bins:
        n = len(rs)
        mq = sum(a for a, _ in rs) / n
        xs.append(mq)
        vals.append((sum(b for _, b in rs) + prior * mq) / (n + prior))
        wts.append(n + prior)
    ys = [min(max(v, FLOOR), CEIL) for v in _pav(vals, wts)]
    xs = [round(v, 6) for v in xs]
    ys = [round(v, 6) for v in ys]
    keep_x, keep_y = [], []                             # strictly increasing x (equal means cannot happen in disjoint bins)
    for a, b in zip(xs, ys):
        if a > FLOOR and (not keep_x or a > keep_x[-1]):
            keep_x.append(a)
            keep_y.append(b)
    if not keep_x:
        return None
    return {"x": keep_x, "y": keep_y, "n": len(rows)}


def fit_tables(rows, sport, min_stat=MIN_STAT):
    """rows: [{"key": "<stat>|<period>", "q": favoured chance, "y": 0/1}] -> {"*": pooled, "<key>": own table (>= min_stat)}."""
    out = {}
    pooled = fit_table([r["q"] for r in rows], [r["y"] for r in rows], sport)
    if pooled:
        out["*"] = pooled
    by = {}
    for r in rows:
        by.setdefault(r["key"], []).append(r)
    for k, rs in sorted(by.items()):
        if k is None or k == "*" or len(rs) < min_stat:
            continue
        t = fit_table([r["q"] for r in rs], [r["y"] for r in rs], sport)
        if t:
            out[k] = t
    return out


def build(sports_blocks, fitted_at):
    """The artifact from {sport: {"verdict", "why", "input", "tables", "test"}} (an insufficient sport keeps no tables)."""
    sp = {}
    for s, d in sports_blocks.items():
        b = {k: d[k] for k in ("verdict", "why", "input", "keys", "test", "rows", "data_from", "data_to") if k in d}
        b["tables"] = d.get("tables") if d.get("verdict") in ("pass", "fail") else {}
        sp[s] = b
    obj = {"version": VERSION, "fitted_at": fitted_at,
           "rule": "shown chance = monotone map of the favoured side's chance fitted on settled graded picks (per stat | period "
                   "where 800+ rows, else the sport's pooled table); never under 50%; letters from each sport's existing rule; "
                   "stakes never above the model's own",
           "sports": sp}
    obj["sha"] = _sha(sp)
    return validate(obj)


def status():
    obj = load()
    return {"version": VERSION, "flag": {FLAG: os.environ.get(FLAG), "on": enabled(), OWNER_ENV: sorted(owner_on())}, "tag": tag(obj),
            "fitted_at": (obj or {}).get("fitted_at"),
            "sports": {s: {"verdict": d.get("verdict"), "why": d.get("why"), "input": d.get("input"), "on": live(s, obj) is not None,
                           "tables": sorted((d.get("tables") or {}).keys())}
                       for s, d in ((obj or {}).get("sports") or {}).items()}}
