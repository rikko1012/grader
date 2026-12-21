"""auto-tune-1221: the grader re-fits its own shown chances every day from settled results, on the server, with no person or PC
involved (owner 2026-12-21: "Nothing is ever locked. You constantly improve, upgrade, and update yourself autonomously every day"
/ "Simply build it into our site & app").

Once per game-day and per sport, a server job (sports service: sports/auto_tune_job.py; web service: auto_tune_web.py) reads the
picks settled in the last WINDOW_DAYS days (the model's favoured side, its RAW chance as the hook receives it, won or lost; pushes
and voids dropped) and writes a new immutable version auto-<sport>-<YYYY-MM-DD> that grading uses from the next cycle:

    one monotone map per side ("*|over", "*|under") and one per market and side ("<stat>|<period>|<side>"), on a fixed knot GRID
    target at a knot   = shown chance that such picks actually won there: (W x (x + mean(won - p)) + PRIOR x prior) / (W + PRIOR)
                         W = rows near the knot weighted by a HALF_LIFE_DAYS half-life; prior = yesterday's map for the pooled
                         side table, the new pooled side table for a market table (no sample minimum: a thin market IS the pooled
                         table, shrinkage does what a gate did)
    bounded            every knot moves at most AUTO_TUNE_MAX_STEP (0.02) from yesterday's map, then weighted pool-adjacent-
                         violators (never decreasing) and [50%, 99%]; isotonic regression is non-expansive in the sup norm, so
                         the SHOWN chance at any q moves at most MAX_STEP a day (tests/test_auto_tune_1221.py checks a dense grid)
    served             gradecore.cal_tier.apply_table: + TIE x (q - 50%) keeps the board order, never under 50% (the side never
                         flips), never over 99%. A graded side under 50% reads the other side's map: 1 - c_other(1 - p).

Over / Under balance: separate Over and Under maps. If a sport's Unders win less than they state, the Under map shrinks toward
50% (fewer Under letters) without forcing a single Over (chance_cal.py: no side-flipping balance after the NFL intercept flipped
641 sides). Projection bias (mean projection - actual, per market and side) is logged where the rows carry a projection.

Judge (automatic revert): before each new fit, the rows settled AFTER the live version's data cut are scored under the live map
and under the map it replaced (prev_tables, stored in the version), same raw chances, mean log loss. Worse -> the pointer goes
back to the previous version (None = the layer that served before auto-tune, exactly), the version is logged "reverted" and no
new version is written that day. A tie or no new rows keeps it.

The first version of a sport steps from today's shown layer (the caller's seed: pc-1 / ec-1 / cal-tier sampled on the grid,
else the raw chance), so going live moves no shown chance by more than MAX_STEP either (re-knotting aside).

Files (<dir>/, dir = AUTO_TUNE_DIR, else $SPORTS_DATA_DIR/auto_tune, else $CS2_DATA_DIR/auto_tune - the same on the writer and
every reader of one service): versions/auto-<sport>-<day>.json (immutable, sha), current.json {sport: version | null},
log.jsonl (every fit / judge / revert with before / after), state.json, remote.json (the web service's copy of the sports
service's soccer / tennis versions, pulled every 10 min). KEEP versions per sport are kept (plus the live one and its previous).

Switches: AUTO_TUNE=1 turns it on (both services set it in DEFAULT_ON; Render "0" = off everywhere: every live() is None, the
jobs exit, every chance prints exactly as before). AUTO_TUNE_<SPORT>=0 turns one sport off. AUTO_TUNE_MAX_STEP (default 0.02,
at most 0.05). Serving cost: one dict lookup + one interpolation; files are re-checked at most every CHECK_S seconds.

Pure python (no numpy, no sport imports): the CS2 web server, the LoL worker, the sports service and the soccer / tennis member
app all read it.
"""
import hashlib
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cal_tier as ct

VERSION = "auto-tune-1"
FLAG = "AUTO_TUNE"
STEP_ENV = "AUTO_TUNE_MAX_STEP"
DIR_ENV = "AUTO_TUNE_DIR"
SPORTS = ("cs2", "lol", "dota", "nba", "nfl", "soccer", "tennis", "nhl", "mlb", "wnba", "cbb", "cfb", "valorant", "cod")
GRID = (0.525, 0.55, 0.575, 0.60, 0.625, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 0.99)
XS = (ct.FLOOR,) + GRID
FLOOR, CEIL, TIE = ct.FLOOR, ct.CEIL, ct.TIE
MAX_STEP = 0.02
STEP_CAP = 0.05
WINDOW_DAYS = 60
HALF_LIFE_DAYS = 21.0
PRIOR = 30.0
KEEP = 30
CHECK_S = 30.0
REVERT_Z = 2.0                                          # review 2026-12-21: a revert needs the paired loss gap > 2 SE
REVERT_MIN_CLUSTERS = 5                                 # ... over at least 5 distinct row times (one match / slate = one)
FUTURE_SLACK_H = 1.0                                    # a row timed past now + this is dropped (never freezes the judge)
SEED_POOLED = "\x00other"                               # the old layer's answer for a market it has no own table for
EPS = 1e-6
_OFF = ("0", "false", "no", "off")
_cache = {"dir": None, "t": 0.0, "key": None, "blocks": {}, "reads": 0}


# ============================================================================================================ switches
def enabled(sport=None):
    """True when AUTO_TUNE is on and, for a sport, AUTO_TUNE_<SPORT> is not "0"."""
    if os.environ.get(FLAG, "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    if sport is None:
        return True
    return os.environ.get(f"{FLAG}_{str(sport).upper()}", "1").strip().lower() not in _OFF


def max_step():
    try:
        v = float(os.environ.get(STEP_ENV, MAX_STEP))
    except ValueError:
        return MAX_STEP
    return min(max(v, 0.0), STEP_CAP) if math.isfinite(v) else MAX_STEP


def default_dir():
    v = (os.environ.get(DIR_ENV) or "").strip()
    if v:
        return Path(v)
    v = (os.environ.get("SPORTS_DATA_DIR") or "").strip()
    if v:
        return Path(v) / "auto_tune"
    return Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parents[1]) / "auto_tune"


# ============================================================================================================ files
def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def _read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _atomic(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=float), encoding="utf-8")
    os.replace(tmp, p)


def _append(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, separators=(",", ":"), default=float) + "\n")


def valid_block(doc):
    """The version doc when it is intact (tables valid, sha matches), else None. Never raises."""
    try:
        if not isinstance(doc, dict) or doc.get("version") != VERSION or doc.get("sport") not in SPORTS:
            return None
        tables = doc.get("tables")
        if not isinstance(tables, dict) or not any(k in tables for k in ("*|over", "*|under")):
            return None
        if not all(isinstance(k, str) and ct._table_ok(t) for k, t in tables.items()):
            return None
        if doc.get("sha") != _sha({"name": doc.get("name"), "tables": tables}):
            return None
        return doc
    except Exception:                                   # noqa: BLE001 - a broken file is no version
        return None


def version_path(d, name):
    return Path(d) / "versions" / f"{name}.json"


def read_version(d, name):
    if not name or not isinstance(name, str) or "/" in name or "\\" in name:
        return None
    return valid_block(_read_json(version_path(d, name)))


def _mtime(p):
    try:
        return Path(p).stat().st_mtime_ns
    except OSError:
        return None


def _load(force=False):
    """{sport: live version doc} for this service's dir (local current.json first, then remote.json). Cached; the two small
    files are re-checked at most every CHECK_S seconds, the immutable version files only when current.json changes."""
    now = time.time()
    if not force and _cache["dir"] is not None and now - _cache["t"] < CHECK_S:
        return _cache["blocks"]                         # the hot path: no path, no stat, no env read
    d = default_dir()
    key = (_mtime(d / "current.json"), _mtime(d / "remote.json"))
    if not force and _cache["dir"] == str(d) and key == _cache["key"]:
        _cache["t"] = now
        return _cache["blocks"]
    blocks = {}
    cur = _read_json(d / "current.json") or {}
    for sport, name in ((cur.get("sports") or {}) if isinstance(cur, dict) else {}).items():
        doc = read_version(d, name) if name else None
        if doc and doc.get("sport") == sport:
            blocks[sport] = doc
    rem = _read_json(d / "remote.json") or {}
    for sport, doc in ((rem.get("sports") or {}) if isinstance(rem, dict) else {}).items():
        doc = valid_block(doc)
        if sport not in blocks and doc and doc.get("sport") == sport:
            blocks[sport] = doc
    _cache.update(dir=str(d), t=now, key=key, blocks=blocks, reads=_cache["reads"] + 1)
    return blocks


def reset_cache():
    _cache.update(dir=None, t=0.0, key=None, blocks={})


def live(sport):
    """The sport's live version doc, or None (off, sport switched off, no / invalid / reverted version)."""
    if not enabled(sport):
        return None
    try:
        return _load().get(sport)
    except Exception:                                   # noqa: BLE001 - serving never raises
        return None


def tag(block):
    return f"{block['name']}:{block['sha'][:10]}" if block else None


# ============================================================================================================ the map
def _interp(t, q):
    """The table value at q WITHOUT the TIE term (apply_table = this + TIE x (q - 50%), clamped)."""
    q = min(max(float(q), FLOOR), 1.0)
    xs, ys = [FLOOR] + list(t["x"]), [FLOOR] + list(t["y"])
    if q >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if q <= xs[i]:
            x0, x1 = xs[i - 1], xs[i]
            return ys[i - 1] if x1 == x0 else ys[i - 1] + (ys[i] - ys[i - 1]) * (q - x0) / (x1 - x0)
    return ys[-1]


def shown_at(t, x):
    """The shown chance of table t at x (the raw chance when there is no table)."""
    return x if not t else ct.apply_table(t, x)


def identity_table():
    """The table whose shown chance is the raw chance itself."""
    return {"x": list(GRID), "y": [round(x - TIE * (x - FLOOR), 6) for x in GRID]}


def table_for(tables, key, side):
    """(name, table): the market | side table when there is one, else the pooled side table (else None)."""
    k = f"{key}|{side}"
    if key is not None and k in (tables or {}):
        return k, tables[k]
    k = f"*|{side}"
    return k, (tables or {}).get(k)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def side_chance(sport, key, side, p_side, block=None):
    """The shown chance of `side` ("over" / "under") given its raw no-push chance p_side, or None when the layer does not
    apply. A side under 50% reads the other side's map from the other side: 1 - c_other(1 - p). Never flips a side."""
    d = block if block is not None else live(sport)
    if not d or side not in ("over", "under") or not _num(p_side) or not 0.0 <= p_side <= 1.0:
        return None
    tables = d.get("tables") or {}
    if p_side >= 0.5:
        _, t = table_for(tables, key, side)
        return None if not t else round(ct.apply_table(t, p_side), 6)
    _, t = table_for(tables, key, "under" if side == "over" else "over")
    return None if not t else round(1.0 - ct.apply_table(t, 1.0 - p_side), 6)


def adjust_three(sport, key, po, pu, pp=0.0, block=None):
    """(P(Over), P(Under), P(push)) -> the shown three (push mass unchanged; the favoured side stays favoured), or None."""
    try:
        po, pu, pp = float(po), float(pu), float(pp or 0.0)
    except (TypeError, ValueError):
        return None
    live_mass = po + pu
    if not all(math.isfinite(v) for v in (po, pu, pp)) or live_mass <= 0 or po < 0 or pu < 0:
        return None
    c = side_chance(sport, key, "over", po / live_mass, block)
    if c is None:
        return None
    return live_mass * c, live_mass * (1.0 - c), pp


# ============================================================================================================ fitting
def _t(s):
    try:
        x = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return x if x.tzinfo else x.replace(tzinfo=timezone.utc)


def _day_end(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(days=1, hours=10)


def clean_rows(rows):
    """Keep usable rows: key str, side over / under, 0.5 <= p <= 1, y 0 / 1, a readable time t."""
    out = []
    for r in rows or []:
        p, y, side = r.get("p"), r.get("y"), r.get("side")
        if side not in ("over", "under") or not _num(p) or not 0.5 <= p <= 1.0 or y not in (0, 1, 0.0, 1.0):
            continue
        if _t(r.get("t")) is None:
            continue
        out.append(r)
    return out


def window(rows, day, days=WINDOW_DAYS, now=None):
    """Rows in the fit window; with now, rows timed after now + FUTURE_SLACK_H are dropped (a future-dated row would set the
    data cut past every later row and the judge would never see a new row again)."""
    lo = _day_end(day) - timedelta(days=days)
    hi = None if now is None else now + timedelta(hours=FUTURE_SLACK_H)
    return [r for r in rows if _t(r["t"]) >= lo and (hi is None or _t(r["t"]) <= hi)]


def _iso(x):
    # full precision: a cut truncated to the second would re-judge the newest fitted row as "new" (leakage)
    return None if x is None else x.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _weight(r, end):
    age = max(0.0, (end - _t(r["t"])).total_seconds() / 86400.0)
    return 0.5 ** (age / HALF_LIFE_DAYS)


def _split(p):
    """Linear binning: [(knot index in XS, share)] for raw chance p."""
    p = min(max(p, FLOOR), XS[-1])
    for i in range(1, len(XS)):
        if p <= XS[i]:
            a = (p - XS[i - 1]) / (XS[i] - XS[i - 1])
            return [(i - 1, 1 - a), (i, a)]
    return [(len(XS) - 1, 1.0)]


def _accumulate(rows, end):
    """{group: [W, S, Q] per GRID knot} for "*|side" and "<key>|side"."""
    acc = {}
    for r in rows:
        w = _weight(r, end)
        for g in (f"*|{r['side']}", f"{r['key']}|{r['side']}"):
            a = acc.setdefault(g, [[0.0, 0.0, 0.0] for _ in GRID])
            for i, s in _split(float(r["p"])):
                if i == 0 or s <= 0:
                    continue                            # the 50% knot is fixed at 50%
                c = a[i - 1]
                c[0] += w * s
                c[1] += w * s * float(r["y"])
                c[2] += w * s * float(r["p"])
    return acc


def _monotone(t):
    """A valid table on GRID from any table: sampled without TIE, made non-decreasing, clamped."""
    ys = [_interp(t, x) for x in GRID] if t else identity_table()["y"]
    ys = [min(max(v, FLOOR), CEIL) for v in ct._pav(ys, [1.0] * len(ys))]
    return {"x": list(GRID), "y": [round(v, 6) for v in ys]}


def seed_tables(keys, seed=None):
    """The map of today's shown layer, sampled on GRID: seed(key, side, q) -> its shown chance of that side (or None = raw)."""
    out = {}
    extra = set()
    try:
        extra = {k for k in (getattr(seed, "keys", None) or ()) if isinstance(k, str)}
    except Exception:                                   # noqa: BLE001
        extra = set()
    for key in [None] + sorted({k for k in keys if k is not None} | extra):
        for side in ("over", "under"):
            name = f"{'*' if key is None else key}|{side}"
            ys = []
            for x in GRID:
                v = None
                if seed is not None:
                    try:                                # the pooled table = the old layer's answer for a market it has no
                        v = seed(SEED_POOLED if key is None else key, side, x)    # table for (review 2026-12-21)
                    except Exception:                   # noqa: BLE001 - an unreadable layer seeds the raw chance
                        v = None
                v = v if _num(v) and 0.0 <= v <= 1.0 else x
                ys.append(max(v, FLOOR) - TIE * (x - FLOOR))
            out[name] = _monotone({"x": list(GRID), "y": ys})
    # a market whose seed equals the pooled one adds nothing
    return {k: t for k, t in out.items() if k.startswith("*|") or t != out.get(f"*|{k.rsplit('|', 1)[1]}")}


def _bounded(target_y, prev_t, wts, step):
    prev_y = [_interp(prev_t, x) for x in GRID] if prev_t else identity_table()["y"]
    z = [p + min(max(y - p, -step), step) for y, p in zip(target_y, prev_y)]
    z = ct._pav(z, wts)
    return [round(min(max(v, FLOOR), CEIL), 6) for v in z]


def fit_tables(rows, day, prev_tables, step=None, prior=PRIOR):
    """{group: table} - see the module note. prev_tables: yesterday's map (or the seed). rows: clean_rows(), in the window."""
    step = max_step() if step is None else step
    end = _day_end(day)
    acc = _accumulate(rows, end)
    prev_tables = prev_tables or {}
    out, served_target = {}, {}

    def target(cells, prior_served):
        ys, wts = [], []
        for x, (w, s, q), pr in zip(GRID, cells, prior_served):
            r = (w * (x + (s - q) / w) + prior * pr) / (w + prior) if w > 0 else pr
            ys.append(r)
            wts.append(w + prior)
        return ys, wts

    for side in ("over", "under"):
        g = f"*|{side}"
        prev_t = prev_tables.get(g)
        prior_served = [_interp(prev_t, x) + TIE * (x - FLOOR) if prev_t else x for x in GRID]
        cells = acc.get(g) or [[0.0, 0.0, 0.0] for _ in GRID]
        r, wts = target(cells, prior_served)
        served_target[side] = r
        out[g] = {"x": list(GRID), "y": _bounded([v - TIE * (x - FLOOR) for v, x in zip(r, GRID)], prev_t, wts, step)}
    for g in sorted(k for k in acc if not k.startswith("*|")):
        side = g.rsplit("|", 1)[1]
        prev_t = prev_tables.get(g) or prev_tables.get(f"*|{side}")
        r, wts = target(acc[g], served_target[side])
        out[g] = {"x": list(GRID), "y": _bounded([v - TIE * (x - FLOOR) for v, x in zip(r, GRID)], prev_t, wts, step)}
    for g, t in prev_tables.items():                    # a market not seen in the window keeps its last map
        if g not in out and ct._table_ok(t):
            out[g] = _monotone(t)
    return out


def _ll(c, y):
    c = min(max(c, EPS), 1 - EPS)
    return -(y * math.log(c) + (1 - y) * math.log(1 - c))


def score(rows, tables):
    """Mean log loss, mean stated chance and hit rate of rows under tables (the favoured side's shown chance)."""
    if not rows:
        return None
    b = {"tables": tables}
    cs = [side_chance(None, r["key"], r["side"], float(r["p"]), b) for r in rows]
    cs = [c if c is not None else float(r["p"]) for c, r in zip(cs, rows)]
    n = len(rows)
    return {"n": n, "log_loss": round(sum(_ll(c, float(r["y"])) for c, r in zip(cs, rows)) / n, 6),
            "stated": round(sum(cs) / n, 4), "hit": round(sum(float(r["y"]) for r in rows) / n, 4)}


def diagnostics(rows, prev_tables, tables):
    """Before / after per side (Over / Under balance) and per market | side; projection bias where rows carry one."""
    out = {"sides": {}, "markets": {}}
    n = len(rows) or 1
    for side in ("over", "under"):
        rs = [r for r in rows if r["side"] == side]
        out["sides"][side] = {"n": len(rs), "share": round(len(rs) / n, 4),
                              "before": score(rs, prev_tables), "after": score(rs, tables)}
    by = {}
    for r in rows:
        by.setdefault(f"{r['key']}|{r['side']}", []).append(r)
    for g, rs in sorted(by.items()):
        bias = [float(r["proj"]) - float(r["actual"]) for r in rs if _num(r.get("proj")) and _num(r.get("actual"))]
        a, b = score(rs, prev_tables), score(rs, tables)
        out["markets"][g] = {"n": len(rs), "hit": a["hit"], "stated_before": a["stated"], "stated_after": b["stated"],
                             "projection_bias": round(sum(bias) / len(bias), 4) if bias else None}
    return out


def judge(rows, doc):
    """The live version vs the map it replaced on rows settled after its data cut. -> {"verdict": keep|worse|no_rows, ...}."""
    cut = _t(doc.get("data_to"))
    new = [r for r in rows if cut is None or _t(r["t"]) > cut]
    if not new:
        return {"verdict": "no_rows", "n": 0}
    prev_tables = doc.get("prev_tables") or {"*|over": identity_table(), "*|under": identity_table()}
    cur, prev = score(new, doc["tables"]), score(new, prev_tables)
    # review 2026-12-21: "worse" = the paired per-row log-loss gap is above REVERT_Z standard errors, not any gap. A one-day
    # step of at most MAX_STEP is mostly noise on a day's rows: the bare rule reverted ~half of all days on perfectly
    # calibrated synthetic rows (29 of 60) and walked the pointer backwards through history.
    # Rows sharing a time (the same match / slate, the same prop on two platforms) are one cluster: the standard error is
    # cluster-robust and at least REVERT_MIN_CLUSTERS clusters are needed (duplicated rows on a thin day reverted ~22% of
    # days without it).
    clusters = {}
    for r in new:
        a = side_chance(None, r["key"], r["side"], float(r["p"]), {"tables": doc["tables"]})
        b = side_chance(None, r["key"], r["side"], float(r["p"]), {"tables": prev_tables})
        a = float(r["p"]) if a is None else a
        b = float(r["p"]) if b is None else b
        c = clusters.setdefault(_t(r["t"]), [0.0, 0])
        c[0] += _ll(a, float(r["y"])) - _ll(b, float(r["y"]))
        c[1] += 1
    n, g = len(new), len(clusters)
    mean = sum(c[0] for c in clusters.values()) / n
    se = (math.sqrt(sum((c[0] - mean * c[1]) ** 2 for c in clusters.values()) * g / (g - 1)) / n) if g > 1 else 0.0
    z = mean / se if se > 0 else None
    worse = g >= REVERT_MIN_CLUSTERS and mean > 1e-9 and (se == 0 or z > REVERT_Z)   # zero spread over >= 5 clusters
                                                                                       # = every cluster agrees: worse
    return {"verdict": "worse" if worse else "keep", "n": n, "clusters": g, "current": cur, "previous": prev,
            "gap": round(mean, 6), "z": None if z is None else round(z, 3), "z_needed": REVERT_Z}


def build(sport, day, rows, prev_tables, prev_name, now=None, step=None, name=None):
    """A new version doc (validated)."""
    tables = fit_tables(rows, day, prev_tables, step)
    name = name or f"auto-{sport}-{day}"
    doc = {"version": VERSION, "name": name, "sport": sport, "day": day,
           "fitted_at": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "data_from": _iso(min((_t(r["t"]) for r in rows), default=None)),
           "data_to": _iso(max((_t(r["t"]) for r in rows), default=None)),     # parsed, not a string max (mixed formats)
           "rows": len(rows), "max_step": max_step() if step is None else step, "window_days": WINDOW_DAYS,
           "half_life_days": HALF_LIFE_DAYS, "prior": PRIOR, "prev": prev_name, "prev_tables": prev_tables,
           "tables": tables, "diag": diagnostics(rows, prev_tables, tables)}
    doc["sha"] = _sha({"name": name, "tables": tables})
    if valid_block(doc) is None:
        raise ValueError("built an invalid version")
    return doc


def _before_after(prev_tables, tables):
    """The pooled side maps' shown chance at each knot, before and after (the admin page's table)."""
    return {g: {"x": list(GRID), "before": [round(shown_at(table_for(prev_tables, None, g[2:])[1], x), 4) for x in GRID],
                "after": [round(shown_at(t, x), 4) for x in GRID]}
            for g, t in tables.items() if g.startswith("*|")}


# ============================================================================================================ daily run
def game_day(now):
    return (now - timedelta(hours=10)).date().isoformat()


def _pointer(d):
    cur = _read_json(Path(d) / "current.json")
    return dict((cur or {}).get("sports") or {}) if isinstance(cur, dict) else {}


def _set_pointer(d, sport, name, now):
    ptr = _pointer(d)
    ptr[sport] = name
    _atomic(Path(d) / "current.json", {"version": VERSION, "sports": ptr, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")})


def _prune(d, sport, keep_names):
    vs = sorted(Path(d, "versions").glob(f"auto-{sport}-*.json"))
    for p in vs[:-KEEP]:
        if p.stem not in keep_names:
            try:
                p.unlink()
            except OSError:
                pass


def daily(sport, rows, d=None, now=None, seed=None, force=False, log=None):
    """One sport's daily step: judge the live version, then refit (or revert). rows: the sport's settled rows (row contract:
    key, side, p = raw favoured chance, y, t; optional proj / actual). -> what happened (also appended to log.jsonl)."""
    d = Path(d or default_dir())
    now = now or datetime.now(timezone.utc)
    day = game_day(now)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    state = _read_json(d / "state.json") or {}
    st = dict(state.get(sport) or {})
    if st.get("last_day") == day and not force:
        return {"sport": sport, "ran": False, "why": f"already ran for game-day {day}"}
    rows = window(clean_rows(rows), day, now=now)
    ptr = _pointer(d)
    cur_name = ptr.get(sport)
    cur = read_version(d, cur_name) if cur_name else None
    out = {"sport": sport, "ran": True, "day": day, "at": at, "rows": len(rows), "live": cur_name}
    try:
        if cur is not None:
            j = judge(rows, cur)
            out["judge"] = j
            if j["verdict"] == "worse" and st.get("last_event") == "revert":
                # review 2026-12-21: no back-to-back reverts - the day after a revert the restored version refits instead of
                # being judged again (a chain of reverts would walk the pointer back through history on noise)
                j["verdict"] = "keep"
                j["note"] = "worse, but the day after a revert: refit from the restored version"
            if j["verdict"] == "worse":
                prev_name = cur.get("prev")
                if prev_name and not read_version(d, prev_name):
                    # the version to go back to is unreadable: keep the live one rather than jump to the pre-auto layer
                    j["verdict"] = "keep"
                    j["note"] = f"worse, but {prev_name} is unreadable: kept"
            if j["verdict"] == "worse":
                back = cur.get("prev") or None
                _set_pointer(d, sport, back, now)
                out.update(event="revert", reverted=cur_name, live=back)
                st.update(last_day=day, last_event="revert", reverted=sorted(set(st.get("reverted") or []) | {cur_name}))
                return out
            if j["verdict"] == "no_rows":
                out.update(event="skip", why="nothing new settled since the live version's data cut")
                st.update(last_day=day, last_event="skip")      # one check (and one log line) per game-day
                return out
        if not rows:
            out.update(event="skip", why="no settled rows in the window")
            st.update(last_day=day, last_event="skip")
            return out
        if cur is not None:
            prev_tables, prev_name = cur["tables"], cur_name
        else:
            prev_tables = seed_tables({r["key"] for r in rows}, seed)
            prev_name = None
        name = f"auto-{sport}-{day}"
        k = 2
        while version_path(d, name).exists():
            name = f"auto-{sport}-{day}-r{k}"
            k += 1
        doc = build(sport, day, rows, prev_tables, prev_name, now, name=name)
        _atomic(version_path(d, name), doc)
        _set_pointer(d, sport, name, now)
        _prune(d, sport, {name, prev_name})
        out.update(event="fit", live=name, prev=prev_name, sha=doc["sha"], data_to=doc["data_to"],
                   sides={s: {"n": v["n"], "share": v["share"], "before": v["before"], "after": v["after"]}
                          for s, v in doc["diag"]["sides"].items()},
                   tables=_before_after(prev_tables, doc["tables"]))
        st.update(last_day=day, last_event="fit", last_error=None)
        return out
    except Exception as e:                              # noqa: BLE001 - a failed refit keeps the live version
        out.update(event="error", error=f"{type(e).__name__}: {str(e)[:200]}")
        st.update(last_error={"at": at, "error": out["error"]})
        return out
    finally:
        state = _read_json(d / "state.json") or {}
        state[sport] = st
        _atomic(d / "state.json", state)
        _append(d / "log.jsonl", out)
        reset_cache()
        if log:
            log(out)


def write_remote(sports_blocks, d=None, now=None):
    """The web service's copy of the sports service's versions (soccer / tennis). Invalid blocks are dropped; None (a failed
    read) keeps the last good copy; merge_remote decides which sports an answer may drop (a failed read never changes a
    grade)."""
    if sports_blocks is None:
        return None
    good = {s: b for s, b in sports_blocks.items() if valid_block(b) and b.get("sport") == s}
    d = Path(d or default_dir())
    old = _read_json(d / "remote.json") or {}
    if isinstance(old, dict) and old.get("sports") == good:
        return sorted(good)                             # unchanged: no rewrite (the runtime fingerprint stays put)
    _atomic(d / "remote.json", {"version": VERSION, "sports": good,
                                "fetched_at": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")})
    reset_cache()
    return sorted(good)


def merge_remote(answer, d=None):
    """The blocks to keep from one answer of the sports service's GET /api/sports/auto_tune (review 2026-12-21: the transient-
    failure rule). The answer lists the sports switched on there ("on") and their pointers ("pointers": sport -> version or
    null). A sport is dropped only when the answer says so (switched off there, or its pointer is null = reverted to the
    layer before auto-tune); a sport whose version is missing from the answer for any other reason (an unreadable file, a
    pointer read that failed) keeps the last good copy, so a blip on the sports service never changes a grade. An answer
    without "on" (an older sports service) is taken as it is."""
    if not isinstance(answer, dict) or not isinstance(answer.get("sports"), dict):
        return None
    got = answer["sports"]
    if not isinstance(answer.get("on"), list):
        return got
    on = set(answer["on"])
    ptrs = answer.get("pointers") if isinstance(answer.get("pointers"), dict) else {}
    old = ((_read_json(Path(d or default_dir()) / "remote.json") or {}).get("sports") or {})
    out = {}
    for s in sorted(set(got) | set(old) | on):
        if s not in on:
            continue                                    # switched off there: dropped
        if valid_block(got.get(s)) and got[s].get("sport") == s:
            out[s] = got[s]
        elif s in ptrs and ptrs[s] is None:
            continue                                    # reverted to the layer before auto-tune: dropped
        elif s in old:
            out[s] = old[s]                             # not answered for another reason: the last good copy stays
    return out


def served_blocks(sports, d=None):
    """{sport: live version doc} of `sports` from this dir's current.json (what the remote route hands the web service)."""
    d = Path(d or default_dir())
    out = {}
    for s, name in _pointer(d).items():
        if s in sports and name and enabled(s):
            doc = read_version(d, name)
            if doc:
                out[s] = {k: v for k, v in doc.items() if k != "diag"}
    return out


def status(d=None, tail=60):
    """Admin view (pure json): switches, the live version per sport with its before / after, state, the log's tail."""
    d = Path(d or default_dir())
    lines = []
    try:
        from collections import deque
        with open(d / "log.jsonl", encoding="utf-8") as f:
            lines = [json.loads(x) for x in deque(f, maxlen=tail)]
    except (OSError, ValueError):
        pass
    live_now = {}
    for s, name in _pointer(d).items():
        doc = read_version(d, name) if name else None
        live_now[s] = None if not doc else {
            "version": name, "tag": tag(doc), "fitted_at": doc.get("fitted_at"), "rows": doc.get("rows"),
            "data_from": doc.get("data_from"), "data_to": doc.get("data_to"), "prev": doc.get("prev"),
            "on": enabled(s), "sides": doc["diag"].get("sides"), "markets": doc["diag"].get("markets"),
            "tables": _before_after(doc.get("prev_tables") or {}, doc["tables"])}
    rem = _read_json(d / "remote.json") or {}
    return {"version": VERSION, "dir": str(d), "flag": {FLAG: os.environ.get(FLAG), "on": enabled(),
                                                         "off_sports": [s for s in SPORTS if enabled() and not enabled(s)],
                                                         STEP_ENV: max_step()},
            "rule": "daily refit per sport from settled results; each shown chance moves at most max_step a day; monotone; "
                    "never flips a side; Over and Under fitted apart; reverted automatically when the next settled results "
                    "score worse than the map it replaced",
            "live": live_now, "remote": {s: tag(valid_block(b)) for s, b in (rem.get("sports") or {}).items()},
            "remote_fetched_at": rem.get("fetched_at"), "state": _read_json(d / "state.json") or {}, "log": lines}
