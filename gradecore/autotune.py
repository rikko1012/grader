"""auto-tune-1221: the grader re-fits its own shown chances every day from settled results, on the server, with no person or PC
involved (owner 2026-12-21: "Nothing is ever locked. You constantly improve, upgrade, and update yourself autonomously every day"
/ "Simply build it into our site & app").

Once per game-day and per sport, a server job (sports service: sports/auto_tune_job.py; web service: auto_tune_web.py) reads the
picks whose result became KNOWN in the last WINDOW_DAYS days (the model's favoured side, its RAW chance as the hook receives it,
won or lost; pushes and voids dropped) and writes a new immutable version auto-<sport>-<YYYY-MM-DD> that grading uses from the
next cycle.

Row contract: key, side, p (raw favoured chance), y, t, ev (the REAL event id - a match / game / series), known (when the
result became known: the settlement / review receipt time; a correction is a later receipt), cls (line class: standard, or
demon / goblin / alt / any named special type). Rows without an event id are dropped and counted.

    tables             one monotone map per market, side and line class ("<stat>|<period>|<side>", "<key>#<cls>|<side>")
                       and a pooled one per side and class ("*|over", "*#demon|under"). Standard and special lines are never
                       in one table (review 2, F).
    target at a knot   (W x (x + mean(won - p)) + PRIOR x prior) / (W + PRIOR), W = rows near the knot weighted by a
                       HALF_LIFE_DAYS half-life on their known-at time.
    prior (review 2,B) FIXED: the baseline = the layer that serves without auto-tune (pc-1 / cal-tier / ec-1 sampled on the
                       grid, rebuilt each day from that layer, else the raw chance) for the pooled map; for a market, that
                       baseline pulled toward a LEAVE-MARKET-OUT pool (the same side and class, every other market's rows in the
                       window). Yesterday's fit is NEVER the prior - it only bounds the step - so a result is counted once
                       (while it sits in the window), never compounded day after day.
    bounded            every knot moves at most AUTO_TUNE_MAX_STEP (0.02) from what served yesterday, then weighted pool-
                       adjacent-violators (never decreasing) and [50%, 99%].
    served             gradecore.cal_tier.apply_table: + TIE x (q - 50%) keeps the board order, never under 50% (the side never
                       flips), never over 99%. A graded side under 50% reads the other side's map: 1 - c_other(1 - p).
                       ONLY a market's own table serves (review 2, A): a market with no own rows has none, and the layer that
                       served before auto-tune answers for it, so pooled shrinkage noise never moves it.
    stakes (review 2,A) the map may change only the SHOWN chance / letter. Where a hook can keep them apart (the new-sports
                       gate) the stake, slip eligibility and holds read min(raw, tuned); where one number is both (NBA / NFL
                       board, LoL, soccer / tennis) the tuned favoured chance may only be LOWER than the layer without it
                       (no_higher); CS2 keeps its own rule (units = min(model stake, units at the shown chance)).

review 3: the map can only LOWER what drives a stake everywhere (the new-sports gate grades raw and tuned and keeps the lower
grade on the chosen side; a higher tuned chance is carried in the record's auto_tune field only), never moves a chance at or
above KEEP_ABOVE (the 95% POTD / slip guard), and new-sports keys carry the model version and artifact (ns_key).

Judge (automatic revert): before each new fit, the rows whose result became known AFTER the live version's known-at cursor,
or that this service FIRST SAW after the version was fitted (<dir>/seen/<sport>.json, review 3: a result stored late with an
older as-of time, a corrected outcome, a reader with no settlement time - CS2 / LoL), are scored under the live map and under the map it replaced, same raw chances, mean log
loss; one EVENT is one cluster (review 2, D). A paired gap over REVERT_Z cluster-robust SE across >= REVERT_MIN_CLUSTERS events
-> the pointer goes back to the previous version (None = the layer that served before auto-tune, exactly).

Files (<dir>/, dir = AUTO_TUNE_DIR, else $SPORTS_DATA_DIR/auto_tune, else $CS2_DATA_DIR/auto_tune - the same on the writer and
every reader of one service): versions/auto-<sport>-<day>.json (immutable, sha), current.json {sport: version | null},
log.jsonl (every fit / judge / revert with before / after and the rows each reader dropped, by reason), state.json, remote.json
(the web service's copy of the sports service's soccer / tennis versions, pulled every 10 min). KEEP versions per sport.

Switches: DEFAULT OFF. AUTO_TUNE=1 turns it on (neither service sets it by default; unset / "0" = every live() is None, the jobs
exit, every chance prints exactly as before). AUTO_TUNE_<SPORT>=0 turns one sport off. AUTO_TUNE_MAX_STEP (default 0.02, at
most 0.05). Serving cost: one dict lookup + one interpolation; files are re-checked at most every CHECK_S seconds.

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

VERSION = "auto-tune-2"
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
FUTURE_SLACK_H = 0.0                                    # never consume evidence dated after the fit
SEED_POOLED = "\x00other"                               # the old layer's answer for a market it has no own table for
KEEP_ABOVE = 0.95                                       # review 3: a chance at or above this (potd / slip_quality DEGENERATE_P,
                                                        # the extreme-chance guards) is never moved - lowering it could take a
                                                        # row under a guard that keeps it out of POTD / Auto-build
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


def _load(force=False, *, check_pointer=False):
    """{sport: live version doc} for this service's dir (local current.json first, then remote.json). Cached; the two small
    files are re-checked at most every CHECK_S seconds, the immutable version files only when current.json changes."""
    now = time.time()
    if not force and not check_pointer and _cache["dir"] is not None and now - _cache["t"] < CHECK_S:
        return _cache["blocks"]                         # the hot path: no path, no stat, no env read
    d = default_dir()
    key = (_mtime(d / "current.json"), _mtime(d / "remote.json"))
    if not force and _cache["dir"] == str(d) and key == _cache["key"]:
        _cache["t"] = now
        return _cache["blocks"]
    blocks = {}
    cur = _read_json(d / "current.json") or {}
    pointers = (cur.get("sports") or {}) if isinstance(cur, dict) else {}
    for sport, name in pointers.items():
        doc = read_version(d, name) if name else None
        if doc and doc.get("sport") == sport:
            blocks[sport] = doc
    rem = _read_json(d / "remote.json") or {}
    for sport, doc in ((rem.get("sports") or {}) if isinstance(rem, dict) else {}).items():
        doc = valid_block(doc)
        if sport in pointers and pointers[sport] is None:
            continue                                    # explicit local expiry / revert beats an older remote copy
        if sport not in blocks and doc and doc.get("sport") == sport:
            blocks[sport] = doc
    _cache.update(dir=str(d), t=now, key=key, blocks=blocks, reads=_cache["reads"] + 1)
    return blocks


def reset_cache():
    _cache.update(dir=None, t=0.0, key=None, blocks={})


def policy_block(sport):
    """Recheck the two file pointers once per member decision, not once per row.
    A worker can publish between the snapshot and a slip check inside CHECK_S."""
    if not enabled(sport):
        return None
    try:
        return _load(check_pointer=True).get(sport)
    except Exception:
        return None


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
STD = "std"
_STD_NAMES = ("", "std", "standard", "balanced", "none", "null")   # Underdog "balanced" = its standard line


def line_class(v):
    """review 2 (F): the line class of a row / an offer. Standard lines are one class; every special type (demon, goblin,
    alt, any other named type) is its own class and is never pooled with standard lines or with another type."""
    s = str(v if v is not None else "").strip().lower()
    return STD if s in _STD_NAMES else s.replace("|", "_").replace("#", "_")


def gname(key, side, cls=STD):
    """The table name of a market (key) or of the pooled map (key "*") for one side and line class."""
    cls = line_class(cls)
    return f"{key}|{side}" if cls == STD else f"{key}#{cls}|{side}"


def _gparts(g):
    """table name -> (key, side, cls)."""
    head, side = g.rsplit("|", 1)
    key, _, cls = head.partition("#")
    return key, side, (cls or STD)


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


def table_for(tables, key, side, cls=STD, pooled=False):
    """(name, table): the market's OWN table for this side and line class. review 2 (A): a market with no own table gets
    None when serving (the layer that served before auto-tune answers for it, so shrinkage noise in the pooled map never
    moves it); pooled=True (scoring / the admin view) falls back to the class's pooled map."""
    tables = tables or {}
    if key is not None and key != "*":
        k = gname(key, side, cls)
        if k in tables:
            return k, tables[k]
        if not pooled:
            return k, None
    k = gname("*", side, cls)
    return k, tables.get(k)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def side_chance(sport, key, side, p_side, block=None, cls=STD, pooled=False):
    """The shown chance of `side` ("over" / "under") given its raw no-push chance p_side, or None when the layer does not
    apply (off, no version, no own table for this market and line class). A side under 50% reads the other side's map
    from the other side: 1 - c_other(1 - p). Never flips a side."""
    d = block if block is not None else live(sport)
    if not d or side not in ("over", "under") or not _num(p_side) or not 0.0 <= p_side <= 1.0:
        return None
    tables = d.get("tables") or {}
    if p_side >= 0.5:
        _, t = table_for(tables, key, side, cls, pooled)
        return None if not t else round(ct.apply_table(t, p_side), 6)
    _, t = table_for(tables, key, "under" if side == "over" else "over", cls, pooled)
    return None if not t else round(1.0 - ct.apply_table(t, 1.0 - p_side), 6)


def adjust_three(sport, key, po, pu, pp=0.0, block=None, cls=STD):
    """(P(Over), P(Under), P(push)) -> the shown three (push mass unchanged; the favoured side stays favoured), or None."""
    try:
        po, pu, pp = float(po), float(pu), float(pp or 0.0)
    except (TypeError, ValueError):
        return None
    live_mass = po + pu
    if not all(math.isfinite(v) for v in (po, pu, pp)) or live_mass <= 0 or po < 0 or pu < 0:
        return None
    c = side_chance(sport, key, "over", po / live_mass, block, cls)
    if c is None:
        return None
    return live_mass * c, live_mass * (1.0 - c), pp


def no_higher(tuned, base):
    """review 2 (A): where one number is both the shown chance and the stake / hold / eligibility input (the NBA / NFL board,
    LoL), the daily map may only LOWER the favoured side's chance against the layer that serves without it. tuned / base:
    (P(Over), P(Under), P(push)) or None. -> the three to use (tuned when it is not higher, else base), or None (= base)."""
    if tuned is None or base is None:
        return tuned if base is None else None
    try:
        to, tu = float(tuned[0]), float(tuned[1])
        bo, bu = float(base[0]), float(base[1])
    except (TypeError, ValueError, IndexError):
        return None
    if to + tu <= 0 or bo + bu <= 0:
        return None
    fav_over = bo >= bu
    t_fav = (to if fav_over else tu) / (to + tu)
    b_fav = (bo if fav_over else bu) / (bo + bu)
    if b_fav >= KEEP_ABOVE - 1e-12:
        return None                                     # review 3: never moved out from under a high-chance guard
    return tuned if t_fav <= b_fav + 1e-12 else None


def ns_key(stat, scope, model_version, artifact_sha256):
    """review 3 (C): the new-sports market key carries the forecast's model version and artifact, so a version's map is fitted
    only on that version's own settled forecasts and serves only that version (the reader and the gate build the same key)."""
    def clean(v, n=None):
        s = str(v if v is not None else "-").replace("|", "_").replace("#", "_").replace("@", "_")
        return s[:n] if n else s
    return f"{stat}|{scope}@{clean(model_version)}~{clean(artifact_sha256, 16)}"


# ============================================================================================================ fitting
def _t(s):
    try:
        x = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return x if x.tzinfo else x.replace(tzinfo=timezone.utc)


def _day_end(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(days=1, hours=10)


def _known(r):
    """When the row's result became known (settlement / review receipt time); the row's own time when the reader has none."""
    return _t(r["known"]) if r.get("known") is not None else _t(r.get("t"))


def clean_rows(rows, counts=None):
    """Keep usable rows: key str, side over / under, 0.5 <= p <= 1, y 0 / 1, a readable time t, a real event id ev (review 2,
    D: the judge clusters on it). Rows without one are dropped and counted (counts["no_event"]). The line class is
    normalised (cls) and the known-at time parsed."""
    out = []
    for r in rows or []:
        p, y, side = r.get("p"), r.get("y"), r.get("side")
        if side not in ("over", "under") or not _num(p) or not 0.5 <= p <= 1.0 or y not in (0, 1, 0.0, 1.0):
            _count(counts, "unusable")
            continue
        if _t(r.get("t")) is None or _known(r) is None:
            _count(counts, "no_time")
            continue
        if r.get("ev") in (None, "", "None"):
            _count(counts, "no_event")
            continue
        out.append(dict(r, cls=line_class(r.get("cls")), ev=str(r["ev"])))
    return out


def _count(counts, why, n=1):
    if counts is not None:
        counts[why] = counts.get(why, 0) + n


def window(rows, day, days=WINDOW_DAYS, now=None):
    """Rows whose result became known in the fit window (review 2, E: selected by known-at, so a late arrival or a
    correction of an old forecast is in); with now, rows known after now are dropped (a future-dated row
    would set the cursor past every later row and the judge would never see a new row again)."""
    lo = _day_end(day) - timedelta(days=days)
    hi = None if now is None else now + timedelta(hours=FUTURE_SLACK_H)
    return [r for r in rows if _known(r) >= lo and (hi is None or _known(r) <= hi)]


def _iso(x):
    # full precision: a cut truncated to the second would re-judge the newest fitted row as "new" (leakage)
    return None if x is None else x.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _weight(r, end):
    age = max(0.0, (end - _known(r)).total_seconds() / 86400.0)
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
    """{group: [W, S, Q] per GRID knot} for the pooled "*|side" (per line class) and each "<key>|side" (per line class)."""
    acc = {}
    for r in rows:
        w = _weight(r, end)
        cls = r.get("cls") or STD
        for g in (gname("*", r["side"], cls), gname(r["key"], r["side"], cls)):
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
    """The map of today's shown layer (the layer that serves without auto-tune), sampled on GRID: seed(key, side, q) -> its
    shown chance of that side (or None = raw). Standard lines only: a special line class has no seed (its base is the raw
    chance). Market tables equal to the pooled one are left out (the pooled one answers for them)."""
    out = {}
    extra = set()
    try:
        extra = {k for k in (getattr(seed, "keys", None) or ()) if isinstance(k, str)}
    except Exception:                                   # noqa: BLE001
        extra = set()
    for key in [None] + sorted({k for k in keys if k is not None} | extra):
        for side in ("over", "under"):
            name = gname("*" if key is None else key, side)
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
    return {k: t for k, t in out.items() if k.startswith("*|") or t != out.get(f"*|{k.rsplit('|', 1)[1]}")}


def _base_table(base, g):
    """The fixed baseline (the pre-auto-tune layer) of group g: its own table, else its class's pooled one, else None (raw)."""
    base = base or {}
    if g in base:
        return base[g]
    _, side, cls = _gparts(g)
    return base.get(gname("*", side, cls))


def _bounded(target_y, prev_t, wts, step):
    prev_y = [_interp(prev_t, x) for x in GRID] if prev_t else identity_table()["y"]
    z = [p + min(max(y - p, -step), step) for y, p in zip(target_y, prev_y)]
    z = ct._pav(z, wts)
    return [round(min(max(v, FLOOR), CEIL), 6) for v in z]


def _shrink(cells, prior_served, prior=PRIOR):
    """Per knot: (W x (x + mean(won - p)) + PRIOR x prior) / (W + PRIOR) and the knot weight W + PRIOR."""
    ys, wts = [], []
    for x, (w, s, q), pr in zip(GRID, cells, prior_served):
        ys.append((w * (x + (s - q) / w) + prior * pr) / (w + prior) if w > 0 else pr)
        wts.append(w + prior)
    return ys, wts


def fit_tables(rows, day, prev_tables, step=None, prior=PRIOR, base_tables=None, carry=None):
    """{group: table} - see the module note.

    review 2 (B): the PRIOR is fixed - the baseline (base_tables: the pre-auto-tune layer, or the raw chance) for the pooled
    map, and for a market the baseline pulled toward a LEAVE-MARKET-OUT pool (the same side and line class, every other
    market's rows in the window). Yesterday's map (prev_tables) is used ONLY to bound the step, so a result is counted once
    (in the window it sits in) and never re-enters as yesterday's fit. Only markets with own rows in the window have a
    table; any other market has none (served by the layer before auto-tune). carry: unused (kept for callers)."""
    step = max_step() if step is None else step
    end = _day_end(day)
    acc = _accumulate(rows, end)
    prev_tables = prev_tables or {}
    base_tables = base_tables if base_tables is not None else prev_tables   # a first version: prev_tables IS the baseline
    out = {}

    def base_served(g):
        t = _base_table(base_tables, g)
        return [shown_at(t, x) for x in GRID]

    def prev_of(g):
        # what served yesterday: the group's own table, else (a market new today) the baseline layer that answered for it
        return prev_tables.get(g) or _base_table(base_tables, g)

    pooled = sorted({g for g in acc if g.startswith("*")} | {gname("*", s) for s in ("over", "under")})
    for g in pooled:
        cells = acc.get(g) or [[0.0, 0.0, 0.0] for _ in GRID]
        ys, wts = _shrink(cells, base_served(g), prior)
        out[g] = {"x": list(GRID), "y": _bounded([v - TIE * (x - FLOOR) for v, x in zip(ys, GRID)], prev_of(g), wts, step)}
    for g in sorted(k for k in acc if not k.startswith("*")):
        _, side, cls = _gparts(g)
        cells = acc[g]
        pool = acc.get(gname("*", side, cls)) or [[0.0, 0.0, 0.0] for _ in GRID]
        lmo = [[max(0.0, a - b) for a, b in zip(pc, mc)] for pc, mc in zip(pool, cells)]
        lmo = [[w, s, q] if w > 1e-9 else [0.0, 0.0, 0.0] for w, s, q in lmo]
        prior_served, _ = _shrink(lmo, base_served(g), prior)
        ys, wts = _shrink(cells, prior_served, prior)
        out[g] = {"x": list(GRID), "y": _bounded([v - TIE * (x - FLOOR) for v, x in zip(ys, GRID)], prev_of(g), wts, step)}
    # a market whose rows have all left the window has no table any more: the layer before auto-tune answers for it again
    # (its map had already decayed toward that baseline - the prior - as its rows aged; carry is kept for the signature only)
    return out


def _ll(c, y):
    c = min(max(c, EPS), 1 - EPS)
    return -(y * math.log(c) + (1 - y) * math.log(1 - c))


def _chance(r, tables, base):
    """The shown chance of a row's favoured side under `tables` (own market table), else the baseline layer (base), else raw."""
    p = float(r["p"])
    for tb, pooled in ((tables, False), (base, True)):
        if tb:
            c = side_chance(None, r["key"], r["side"], p, {"tables": tb}, r.get("cls") or STD, pooled)
            if c is not None:
                return c
    return p


def score(rows, tables, base=None):
    """Mean log loss, mean stated chance and hit rate of rows under tables (the favoured side's shown chance)."""
    if not rows:
        return None
    cs = [_chance(r, tables, base) for r in rows]
    n = len(rows)
    return {"n": n, "log_loss": round(sum(_ll(c, float(r["y"])) for c, r in zip(cs, rows)) / n, 6),
            "stated": round(sum(cs) / n, 4), "hit": round(sum(float(r["y"]) for r in rows) / n, 4)}


def diagnostics(rows, prev_tables, tables, base=None):
    """Before / after per side (Over / Under balance) and per market | side | class; projection bias where rows carry one."""
    out = {"sides": {}, "markets": {}}
    n = len(rows) or 1
    for side in ("over", "under"):
        rs = [r for r in rows if r["side"] == side]
        out["sides"][side] = {"n": len(rs), "share": round(len(rs) / n, 4),
                              "before": score(rs, prev_tables, base), "after": score(rs, tables, base)}
    by = {}
    for r in rows:
        by.setdefault(gname(r["key"], r["side"], r.get("cls") or STD), []).append(r)
    for g, rs in sorted(by.items()):
        bias = [float(r["proj"]) - float(r["actual"]) for r in rs if _num(r.get("proj")) and _num(r.get("actual"))]
        a, b = score(rs, prev_tables, base), score(rs, tables, base)
        out["markets"][g] = {"n": len(rs), "hit": a["hit"], "stated_before": a["stated"], "stated_after": b["stated"],
                             "projection_bias": round(sum(bias) / len(bias), 4) if bias else None}
    return out


def _cursor(doc):
    """The known-at cursor of a version (review 2, E): rows whose result became known after it are new to the judge."""
    return _t(doc.get("known_to")) if doc.get("known_to") else _t(doc.get("data_to"))


def _rid(r, *, legacy=False):
    """A settled row's identity INCLUDING its outcome (a correction is a new row): the reader's own id (rid: a forecast /
    receipt id) when it has one, so a re-derived chance (a px-1 re-map) never makes old rows look new; else its fields."""
    if not legacy and r.get("rid") is not None:
        body = ["rid", str(r["rid"]), int(r["y"])]
    else:
        body = [r.get("key"), r.get("side"), r.get("cls") or STD, str(r.get("ev")), str(r.get("t")), round(float(r["p"]), 6),
                int(r["y"])]
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()[:16]


def _seen_path(d, sport):
    return Path(d) / "seen" / f"{sport}.json"


def mark_seen(d, sport, rows, now):
    """review 3 (E): when this service FIRST saw each settled row (<dir>/seen/<sport>.json, pruned to today's rows). A row
    read for the first time after a version was fitted is new evidence for the judge whatever its known-at says (a result
    stored late with an as-of time before the cursor, a corrected outcome, a reader with no settlement time - CS2 / LoL).
    Sets r["seen"] on each row and returns the ledger to write. No / unreadable ledger = every row's own known-at (capped
    at now), i.e. exactly the known-at cursor."""
    doc = _read_json(_seen_path(d, sport))
    old = doc.get("h") if isinstance(doc, dict) and isinstance(doc.get("h"), dict) else None
    at_s = _iso(now)
    led = {}
    for r in rows:
        k = _rid(r)
        s = (old or {}).get(k)
        if s is None and old and r.get("rid") is not None and not doc.get("receipt_ids"):
            # Upgrade an existing ledger once without rejudging the entire training set.
            s = old.get(_rid(r, legacy=True))
        if not isinstance(s, str) or _t(s) is None:
            s = at_s if old is not None else _iso(min(_known(r), now))
        led[k] = s
        r["seen"] = s
    return led


def judge(rows, doc):
    """The live version vs the map it replaced on rows whose result became known after its cursor, or that were first
    seen after it was fitted (late arrivals and corrections included). -> {"verdict": keep|worse|no_rows, ...}."""
    cut = _cursor(doc)
    seen_to = _t(doc.get("seen_to")) if doc.get("seen_to") else None
    new = [r for r in rows if cut is None or _known(r) > cut
           or (seen_to is not None and _t(r.get("seen")) is not None and _t(r["seen"]) > seen_to)]
    if not new:
        return {"verdict": "no_rows", "n": 0}
    base = doc.get("base_tables") or {}
    prev_tables = doc.get("prev_tables") or base
    cur, prev = score(new, doc["tables"], base), score(new, prev_tables, base)
    # review 2026-12-21: "worse" = the paired per-row log-loss gap is above REVERT_Z standard errors, not any gap.
    # review 2 (D): one EVENT (a match / game, by its real id) is one cluster - five props of one game, or one prop on two
    # platforms, are one piece of evidence, never five.
    clusters = {}
    for r in new:
        a, b = _chance(r, doc["tables"], base), _chance(r, prev_tables, base)
        c = clusters.setdefault(str(r["ev"]), [0.0, 0])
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


def build(sport, day, rows, prev_tables, prev_name, now=None, step=None, name=None, base_tables=None, carry=None):
    """A new version doc (validated). base_tables: the fixed baseline (the pre-auto-tune layer); None = prev_tables (a first
    version: prev_tables IS the baseline). carry: the live version's tables (markets kept when they have no rows today)."""
    if base_tables is None:
        base_tables = prev_tables or {}
    tables = fit_tables(rows, day, prev_tables, step, base_tables=base_tables, carry=carry)
    name = name or f"auto-{sport}-{day}"
    known = [_known(r) for r in rows]
    doc = {"version": VERSION, "name": name, "sport": sport, "day": day,
           "fitted_at": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "data_from": _iso(min((_t(r["t"]) for r in rows), default=None)),
           "data_to": _iso(max((_t(r["t"]) for r in rows), default=None)),     # parsed, not a string max (mixed formats)
           "known_to": _iso(max(known, default=None)),                          # the judge's cursor (known-at, parsed)
           "seen_to": _iso(now or datetime.now(timezone.utc)),                  # ... and first-seen (review 3, E)
           "rows": len(rows), "events": len({r["ev"] for r in rows}),
           "max_step": max_step() if step is None else step, "window_days": WINDOW_DAYS,
           "half_life_days": HALF_LIFE_DAYS, "prior": PRIOR, "prior_rule": "fixed baseline + leave-market-out pool",
           "prev": prev_name, "prev_tables": prev_tables or {},
           "base_tables": base_tables, "tables": tables,
           "diag": diagnostics(rows, prev_tables, tables, base_tables)}
    doc["sha"] = _sha({"name": name, "tables": tables})
    if valid_block(doc) is None:
        raise ValueError("built an invalid version")
    return doc


def _before_after(prev_tables, tables):
    """The pooled side maps' shown chance at each knot, before and after (the admin page's table)."""
    return {g: {"x": list(GRID), "before": [round(shown_at(prev_tables.get(g) or _base_table(prev_tables, g), x), 4)
                                            for x in GRID],
                "after": [round(shown_at(t, x), 4) for x in GRID]}
            for g, t in tables.items() if g.startswith("*")}


# ============================================================================================================ daily run
def game_day(now):
    return (now - timedelta(hours=10)).date().isoformat()


def _pointer(d):
    cur = _read_json(Path(d) / "current.json")
    return dict((cur or {}).get("sports") or {}) if isinstance(cur, dict) else {}


def _set_pointer(d, sport, name, now, expected=None):
    ptr = _pointer(d)
    if expected is not None and ptr != expected:
        raise ValueError("pointer changed or unreadable during expiry")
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


def _expired(cur, day, cleaned, counts, read_complete):
    """Only after the entire fitted known-at range leaves the window. A missing input is not an empty season."""
    cut = _t(cur.get("known_to"))
    lo = _day_end(day) - timedelta(days=WINDOW_DAYS)
    if cut is None or cut >= lo or any(counts.values()):
        return False
    # SQL readers may prefilter all previous results. Only a successful read can vouch for that empty list.
    if not cleaned:
        return read_complete is True
    # Full-history readers must still cover the old cursor. Future-only rows cannot prove expiry.
    return cut <= max(_known(r) for r in cleaned) < lo


def daily(sport, rows, d=None, now=None, seed=None, force=False, log=None, dropped=None, read_complete=None):
    """One sport's daily step: judge the live version, then refit (or revert). rows: the sport's settled rows (row contract:
    key, side, p = raw favoured chance, y, t, ev = the real event id, known = when the result became known, cls = the line
    class; optional proj / actual). dropped: the reader's own {reason: count} of rows it refused (logged with ours).
    read_complete=True certifies that all sources were read, even when the SQL window returned no rows.
    -> what happened (also appended to log.jsonl)."""
    d = Path(d or default_dir())
    now = now or datetime.now(timezone.utc)
    day = game_day(now)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    state = _read_json(d / "state.json") or {}
    st = dict(state.get(sport) or {})
    if st.get("last_day") == day and not force:
        return {"sport": sport, "ran": False, "why": f"already ran for game-day {day}"}
    counts = dict(dropped or {})
    if rows is None:
        read_complete = False
    cleaned = [] if read_complete is False else clean_rows(rows, counts)
    rows = window(cleaned, day, now=now)
    seen = mark_seen(d, sport, rows, now)                # review 3 (E): first-seen ledger, written below whatever happens
    ptr = _pointer(d)
    cur_name = ptr.get(sport)
    cur = read_version(d, cur_name) if cur_name else None
    out = {"sport": sport, "ran": True, "day": day, "at": at, "rows": len(rows), "live": cur_name}
    if counts:
        out["dropped"] = counts
    try:
        if read_complete is False:
            out.update(event="skip", why="settlement source unavailable")
            st.update(last_day=day, last_event="skip")
            return out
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
                if not rows and cur["sport"] == sport and _expired(cur, day, cleaned, counts, read_complete):
                    _set_pointer(d, sport, None, now, expected=ptr)
                    out.update(event="expire", prev=cur_name, live=None, why="all settled results left the fit window")
                    st.update(last_day=day, last_event="expire", last_error=None)
                    return out
                out.update(event="skip", why="no result became known since the live version's cursor")
                st.update(last_day=day, last_event="skip")      # one check (and one log line) per game-day
                return out
        if not rows:
            out.update(event="skip", why="no settled rows in the window")
            st.update(last_day=day, last_event="skip")
            return out
        # review 2 (B): the baseline is rebuilt every day from the layer that serves without auto-tune (fixed: never
        # yesterday's fit); yesterday's map only bounds the step
        base = seed_tables({r["key"] for r in rows if (r.get("cls") or STD) == STD}, seed)
        if cur is not None:
            prev_tables, prev_name, carry = cur["tables"], cur_name, cur["tables"]
        else:
            prev_tables, prev_name, carry = base, None, None
        name = f"auto-{sport}-{day}"
        k = 2
        while version_path(d, name).exists():
            name = f"auto-{sport}-{day}-r{k}"
            k += 1
        doc = build(sport, day, rows, prev_tables, prev_name, now, name=name, base_tables=base, carry=carry)
        _atomic(version_path(d, name), doc)
        _set_pointer(d, sport, name, now)
        _prune(d, sport, {name, prev_name})
        out.update(event="fit", live=name, prev=prev_name, sha=doc["sha"], data_to=doc["data_to"], known_to=doc["known_to"],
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
        try:
            # Preserve the previous ledger when a skipped read supplies no evidence.
            if seen or out.get("event") == "expire":
                _atomic(_seen_path(d, sport), {"version": VERSION, "sport": sport, "at": at, "h": seen, "receipt_ids": True})
        except OSError as e:                            # a lost ledger = the known-at cursor only (never a wrong grade)
            out["seen_error"] = type(e).__name__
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
        if s in ptrs and ptrs[s] is None:
            continue                                    # reverted or expired: even a stale block cannot override null
        if valid_block(got.get(s)) and got[s].get("sport") == s:
            out[s] = got[s]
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
