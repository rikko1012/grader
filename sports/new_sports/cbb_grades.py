"""cbb-1 (grades-cbb-1220): college basketball player-prop projection + grade gate, NBA-style structure.

Projection (same shape as the NBA / deployment-2 basketball family, fitted to college box scores):
  expected minutes   recency-weighted, winsorized minutes from the player's last games, mixed over starter / bench role
  component rates    per-minute pts / reb / ast / fg3m / stl / blk / tov, recency weighted per component and shrunk toward
                     the position's population rate (k = PRIOR_MIN minutes)
  opponent           each component rate x the opponent's allowed-per-minute vs the league (shrunk by OPP_K minutes)
  distribution       negative binomial on the summed count, variance = D x mean, D per stat from population residuals
Inputs are box-score rows in the history-store payload shape (sports.new_sports.store.history), newest first, already cut
to games that started before the forecast. Missing is never zero: a game counts only with minutes and every component.

Grades (SPORTS_CBB_GRADES, default ON, "0" = rollback to the ns-gp-1 "Model estimate" rows):
  the walk-forward test of 2026-12-20 (cs2_scout_ops/logs/upgrade_1220/grades_cbb, PROTOCOL.md sha a001990d) decides which
  markets carry letters (LETTER_STATS) and which model's chance is shown (SHOWN). Every other CBB row with a decided chance
  shows "Lean Over/Under" on the model's own offered side at 0U, never a slip leg. Nothing here makes a request.
"""
from __future__ import annotations

import math
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

VERSION = "cbb-1"
FLAG = "SPORTS_CBB_GRADES"
PARTS = {"points": ("pts",), "rebounds": ("reb",), "assists": ("ast",), "threes": ("fg3m",), "pra": ("pts", "reb", "ast"),
         "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast"), "steals": ("stl",), "blocks": ("blk",),
         "stocks": ("stl", "blk"), "turnovers": ("tov",)}
COMPONENTS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")
HALF = {"ast": 8, "reb": 11, "tov": 9}            # recency half-life in games per component (deployment-2); others 16
HALF_DEFAULT = 16
MIN_GAMES = 5
WINDOW = 20
PRIOR_MIN = 80.0
OPP_K = 1600.0                                      # ~8 games of opposing minutes
OPP_CLAMP = (0.75, 1.33)
POP_DAYS = 120
GAP_S = 12 * 3600                                   # a game counts only when it started 12 h before the forecast
TAIL = 1e-12

# Decided by the 2026-12-20 walk-forward test (REPORT.md beside PROTOCOL.md): 1,310 real lines, 45 games, Dec 15-20.
# cbb-1 (with SHRINK) beat the live ns-base-3 chance (+2.1 points, log loss 0.715 vs 0.727) -> shown; no market passed the
# letter rule (>= 100 picks, >= 54.2%, game-grouped CI low >= 50%, 3 of 4 blocks, both sides >= 50%) -> no letters yet.
LETTER_STATS: frozenset = frozenset()
# per-stat shrink of the chance toward 50% (sides unchanged), fitted on all 1,310 real lines (grades_cbb/shrink_final.json)
SHRINK = {"assists": 0.751, "blocks": 0.979, "pa": 0.612, "points": 0.555, "pr": 0.608, "pra": 0.546, "ra": 0.802,
          "rebounds": 0.572, "steals": 0.983, "stocks": 1.016, "threes": 0.895, "turnovers": 0.992}
LEAN_WHY = "Shown as Lean: on past results, college lines on this stat have not won often enough for a letter."
PRIORS_FILE = "cbb1-priors.json"
PRIORS_MAX_AGE_S = 6 * 3600
MAX_SECONDS = 6.0


def on(env=None):
    """Default ON; "0" = off. A passed env without the switch falls back to the process environment."""
    v = (env or {}).get(FLAG)
    if v is None:
        v = os.environ.get(FLAG)
    return (v or "1").strip() != "0"


def _t(v):
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _pos(row):
    p = str(((row.get("context") or {}).get("position")) or "?")[:1].upper()
    return p if p in "GFC" else "?"


def usable(row):
    s = row.get("stats") or {}
    m = s.get("min")
    return _num(m) and 0 < m <= 70 and all(_num(s.get(c)) for c in COMPONENTS)


def fit_priors(rows, as_of, stats=tuple(PARTS)):
    """Population inputs from box rows that started before as_of - GAP_S and within POP_DAYS: per-position per-minute rates,
    league and per-opponent allowed per-minute rates, and the per-stat dispersion of player-level predictions.
    `rows` is a list, or a callable returning a fresh iterator (two streaming passes; rows are never all held in memory)."""
    src = rows if callable(rows) else (lambda: iter(rows))
    cut = _t(as_of) - timedelta(seconds=GAP_S)
    lo = cut - timedelta(days=POP_DAYS)

    def use():
        for r in src():
            if usable(r) and lo <= _t(r["start"]) < cut:
                yield r
    pos = defaultdict(lambda: defaultdict(float))
    opp = defaultdict(lambda: defaultdict(float))
    lg = defaultdict(float)
    ids = {}                                        # ESPN opponent team id -> the abbreviation the table is keyed by
    per = defaultdict(lambda: [0, 0.0] + [0.0] * len(COMPONENTS))   # player -> games, minutes, component totals
    n = 0
    for r in use():
        n += 1
        s, p = r["stats"], _pos(r)
        pos[p]["min"] += s["min"]
        lg["min"] += s["min"]
        o = str(r.get("opponent") or "")
        oid = (r.get("context") or {}).get("opponent_id")
        if oid is not None and o:
            ids[str(oid)] = o
        if o:
            opp[o]["min"] += s["min"]
        t = per[r.get("player_id")]
        t[0] += 1
        t[1] += s["min"]
        for k, c in enumerate(COMPONENTS):
            pos[p][c] += s[c]
            lg[c] += s[c]
            t[2 + k] += s[c]
            if o:
                opp[o][c] += s[c]
    if lg["min"] <= 0:
        return None
    league = {c: lg[c] / lg["min"] for c in COMPONENTS}
    position = {p: {c: (v[c] + 400.0 * league[c]) / (v["min"] + 400.0) for c in COMPONENTS} for p, v in pos.items()}
    opponent = {}
    for o, v in opp.items():
        f = {}
        for c in COMPONENTS:
            if league[c] > 0:
                f[c] = min(OPP_CLAMP[1], max(OPP_CLAMP[0], (v[c] + OPP_K * league[c]) / (v["min"] + OPP_K) / league[c]))
        opponent[o] = f
    # dispersion: method of moments on each player's own-average prediction (players with >= MIN_GAMES games)
    idx = {c: 2 + k for k, c in enumerate(COMPONENTS)}
    num, den = defaultdict(float), defaultdict(float)
    for r in use():
        t = per[r.get("player_id")]
        if t[0] < MIN_GAMES or t[1] <= 0:
            continue
        for st in stats:
            tot = sum(t[idx[c]] for c in PARTS[st])
            if tot <= 0:
                continue
            mu = r["stats"]["min"] * tot / t[1]
            if mu > 0:
                y = sum(r["stats"][c] for c in PARTS[st])
                num[st] += (y - mu) ** 2
                den[st] += mu
    disp = {st: (max(1.0001, num[st] / den[st]) if den[st] > 0 else 1.0001) for st in stats}
    return {"version": VERSION, "as_of": cut.isoformat(), "league": league, "position": position, "opponent": opponent,
            "ids": ids, "dispersion": disp, "rows": n}


def _w(i, half):
    return 2.0 ** (-i / half)


def project(history, stat, priors, *, opponent=None, as_of=None):
    """history: the player's box rows newest first. -> {"mean", "minutes", "games", "D", ...} or {"skip": reason}."""
    if stat not in PARTS or not priors:
        return {"skip": "stat_not_graded"}
    cut = _t(as_of) - timedelta(seconds=GAP_S) if as_of else None
    games = [r for r in history if usable(r) and (cut is None or _t(r["start"]) < cut)
             and not (r.get("context") or {}).get("ejected")][:WINDOW]
    if len(games) < MIN_GAMES:
        return {"skip": "insufficient_history", "games": len(games)}
    mins = [g["stats"]["min"] for g in games]
    # minutes: starter / bench mixture when the role is tagged on at least 4 recent games, else all games
    tagged = [(i, g) for i, g in enumerate(games[:12]) if type((g.get("context") or {}).get("starter")) is bool]

    def dur(items):
        vals = sorted(m for _, m in items)
        mid = vals[len(vals) // 2]
        spread = max(4.0, 2.5 * sorted(abs(m - mid) for _, m in items)[len(vals) // 2])
        ws = [(_w(i, 6), max(mid - spread, min(mid + spread, m))) for i, m in items]
        return sum(w * m for w, m in ws) / sum(w for w, _ in ws)
    if len(tagged) >= 4:
        p = sum(_w(i, 4) * int(g["context"]["starter"]) for i, g in tagged) / sum(_w(i, 4) for i, _ in tagged)
        minutes = 0.0
        for role, share in ((True, p), (False, 1 - p)):
            same = [(i, g["stats"]["min"]) for i, g in tagged if g["context"]["starter"] is role]
            if same and share > 0:
                minutes += share * dur(same)
            elif share > 0:
                minutes += share * dur([(i, g["stats"]["min"]) for i, g in tagged])
    else:
        p = None
        minutes = dur(list(enumerate(mins[:10])))
    pos = priors["position"].get(_pos(games[0])) or priors["league"]
    opp = priors["opponent"].get(str(opponent)) if opponent else None
    comps = {}
    for c in PARTS[stat]:
        h = HALF.get(c, HALF_DEFAULT)
        num = sum(_w(i, h) * g["stats"][c] for i, g in enumerate(games))
        den = sum(_w(i, h) * g["stats"]["min"] for i, g in enumerate(games))
        rate = (num + PRIOR_MIN * pos[c]) / (den + PRIOR_MIN)
        if opp and c in opp:
            rate *= opp[c]
        comps[c] = rate * minutes
    mean = sum(comps.values())
    return {"model": VERSION, "mean": mean, "minutes": minutes, "games": len(games), "start_share": p,
            "D": priors["dispersion"].get(stat, 1.0001), "opponent_used": bool(opp),
            "components": {k: round(v, 4) for k, v in comps.items()}}


def _nb_cdf_table(mean, d, upto):
    """P(Y <= k) for k = 0..upto, negative binomial with variance d x mean (Poisson when d ~ 1)."""
    out, acc = [], 0.0
    if d <= 1.0001:
        pk = math.exp(-mean)
        for k in range(upto + 1):
            if k:
                pk *= mean / k
            acc += pk
            out.append(min(1.0, acc))
        return out
    r, q = mean / (d - 1.0), 1.0 / d                  # success prob q, size r: mean r(1-q)/q = mean
    pk = q ** r
    for k in range(upto + 1):
        if k:
            pk *= (k - 1 + r) / k * (1 - q)
        acc += pk
        out.append(min(1.0, acc))
    return out


def chances(mean, d, line):
    """(p_over, p_under, p_push) at the line; sums to 1."""
    if not (_num(mean) and mean > 0 and _num(line)):
        return None
    fl = math.floor(line)
    cdf = _nb_cdf_table(mean, max(1.0001, d), int(fl))
    le = cdf[int(fl)]
    lt = cdf[int(fl) - 1] if fl >= 1 else 0.0
    if line == fl:
        p_over, p_push, p_under = 1 - le, le - lt, lt
    else:
        p_over, p_push, p_under = 1 - le, 0.0, le
    p_over, p_under, p_push = (max(0.0, v) for v in (p_over, p_under, p_push))
    s = p_over + p_under + p_push
    return p_over / s, p_under / s, p_push / s


def side_of(p_over, p_under):
    return "over" if p_over > p_under else "under" if p_under > p_over else None


def grade_row(stat, p_over, p_under, p_push, offered, platform, variant="standard", env=None):
    """The CBB member policy for one row under SPORTS_CBB_GRADES: letters (shared policy) only on LETTER_STATS, else a Lean on
    the model's own offered side at 0U (view only). None when the flag is off (caller keeps ns-gp-1)."""
    if not on(env):
        return None
    d = p_over + p_under
    if not (d > 0):
        return None
    po, pu = p_over / d, p_under / d
    side = side_of(po, pu)
    base = {"policy": VERSION, "letters": False, "letter": None, "stake_units": 0.0, "slip_ok": False, "chosen_side": None,
            "chosen_p": None, "label": "Model estimate", "chances": {s: (po if s == "over" else pu) for s in offered}}
    if side is None or side not in offered:
        return base
    if stat in LETTER_STATS:
        from gradecore import policy
        g = policy.grade_offer(po, pu, tuple(s for s in ("over", "under") if s in offered), platform, variant=variant)
        gr = g["grade"]
        letter = gr.letter if gr is not None else None
        if letter is not None:
            return dict(base, letters=True, letter=letter, stake_units=gr.stake_units, slip_ok=True,
                        chosen_side=g["chosen_side"], chosen_p=g["chosen_p"], label=g["label"])
    p = po if side == "over" else pu
    return dict(base, letter="Lean", chosen_side=side, chosen_p=p, label="Lean " + side.capitalize(), why=LEAN_WHY)


def shown(stat, mean, d, line):
    """cbb-1's member chance at the line: negative binomial, then the per-stat SHRINK toward 50% on the decided chance.
    -> (p_over, p_under, p_push) summing to 1, or None."""
    c = chances(mean, d, line)
    if c is None:
        return None
    po, pu, pp = c
    dec = po + pu
    if dec <= 0:
        return None
    q = min(max(po / dec, 1e-6), 1 - 1e-6)
    s = SHRINK.get(stat, 1.0)
    q = 1.0 / (1.0 + math.exp(-s * math.log(q / (1 - q))))
    return q * dec, (1 - q) * dec, pp


# ----- serving: the member snapshot builder (sports.new_sports.member.build) calls attach() for CBB only -----

FIELDS = ("min", *COMPONENTS)


def store_rows(path, since):
    """A callable streaming the latest copy per (event, player) of the CBB full-game box rows that started at or after `since`
    (live store + archived segments, read-only; SQLite's json_extract, one compact row at a time). Each call opens its own read."""
    cols = [f"json_extract(payload, '$.stats.{k}')" for k in FIELDS]
    sql = ("SELECT player, start, opponent, position, opponent_id, dnp, " + ", ".join(f"s{i}" for i in range(len(FIELDS))) +
           " FROM (SELECT player, start, json_extract(payload, '$.opponent') AS opponent,"
           " json_extract(payload, '$.context.position') AS position, json_extract(payload, '$.context.opponent_id') AS opponent_id,"
           " json_extract(payload, '$.context.did_not_play') AS dnp, " +
           ", ".join(f"{c} AS s{i}" for i, c in enumerate(cols)) +
           ", ROW_NUMBER() OVER (PARTITION BY event, player ORDER BY observed DESC, rowid DESC) AS rn"
           " FROM observations WHERE sport='cbb' AND scope='full_game' AND start>=?) WHERE rn=1")

    def stream():
        from . import source_archive
        # live + sealed archive segments (ns-src-archive-1), the same read-through every history reader uses
        with source_archive.view(path, "history", "sport=? AND start>=?", ("cbb", since), start_from=since) as con:
            for row in con.execute(sql, (since,)):
                if row[5]:
                    continue
                yield {"player_id": row[0], "start": row[1], "opponent": row[2],
                       "stats": dict(zip(FIELDS, row[6:])), "context": {"position": row[3], "opponent_id": row[4]}}
    return stream


def priors_cached(sport_dir, now, counts):
    """The population priors, refitted at most every PRIORS_MAX_AGE_S from the history store and kept beside it."""
    import json
    from pathlib import Path
    p = Path(sport_dir) / PRIORS_FILE
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if doc.get("version") == VERSION and 0 <= (now - _t(doc["built_at"])).total_seconds() <= PRIORS_MAX_AGE_S:
            return doc
    except (OSError, ValueError, KeyError, TypeError):
        pass
    hist = Path(sport_dir) / "history.db"
    if not hist.is_file():
        return None
    since = (now - timedelta(days=POP_DAYS + 1)).isoformat()
    doc = fit_priors(store_rows(hist, since), (now + timedelta(seconds=GAP_S)).isoformat())
    if not doc:
        return None
    doc["built_at"] = now.isoformat()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)
    counts["cbb1_priors_refit"] = doc["rows"]
    return doc


def attach(sport_dir, doc, now, env=None, room=10 ** 9, seconds=MAX_SECONDS, counts=None, clock=None):
    """Background only. Each joined CBB row of this build gets cbb-1's chance ("cbb1") and the cbb-1 policy (letters only on
    LETTER_STATS, else Lean on the model's own offered side at 0U). A row the time / byte budget does not reach, or with too
    little history, keeps its ns-gp-1 policy unchanged. Never raises into the build."""
    import json
    import time
    from pathlib import Path
    from . import store
    counts = doc.setdefault("counts", {}) if counts is None else counts
    clock = clock or time.monotonic
    if not on(env) or doc.get("sport") != "cbb":
        return 0
    pri = priors_cached(sport_dir, now, counts)       # a refit (at most every PRIORS_MAX_AGE_S) is outside the row budget
    if not pri:
        counts["cbb1_unavailable"] = "no_priors"
        return 0
    t0 = clock()
    hist = Path(sport_dir) / "history.db"
    done = skipped = opp_used = 0
    at = now.isoformat()
    with store.history_batch() as read:
        cache = {}
        for row in doc.get("rows") or []:
            f, o = row.get("forecast"), row.get("offer") or {}
            if not f or o.get("stat") not in PARTS or o.get("scope") != "full_game" or o.get("variant") != "standard":
                continue
            if row.get("inferred_roster"):              # ns-gp-1 withholds roster-inferred rows ("Research only"): kept as is
                counts["cbb1_inferred_roster"] = counts.get("cbb1_inferred_roster", 0) + 1
                continue
            if clock() - t0 > seconds or room < 512:
                counts["cbb1_limited"] = 1
                break
            pid = (row.get("identity") or {}).get("player_id")
            try:
                if pid not in cache:
                    cache[pid] = read(hist, "cbb", pid, 40, as_of=at)
                opp = pri["ids"].get(str((row.get("identity") or {}).get("opponent_id")))
                pr = project(cache[pid], o["stat"], pri, opponent=opp, as_of=at)
                ch = shown(o["stat"], pr["mean"], pr["D"], float(o["line"])) if "mean" in pr else None
            except Exception:                         # one bad history never blocks the rest
                ch = None
            if ch is None:
                skipped += 1
                continue
            sides = tuple(s for s in ("over", "under") if s in (o.get("sides") or {}))
            pol = grade_row(o["stat"], ch[0], ch[1], ch[2], sides, o.get("platform"), o.get("variant"), env)
            if pol is None:
                continue
            add = {"model": VERSION, "mean": round(pr["mean"], 3), "p_over": ch[0], "p_under": ch[1], "p_push": ch[2],
                   "minutes": round(pr["minutes"], 1), "games": pr["games"], "opponent": bool(pr["opponent_used"])}
            cost = len(json.dumps(add)) + max(0, len(json.dumps(pol)) - len(json.dumps(row.get("policy") or {}))) + 16
            if cost > room:
                counts["cbb1_limited"] = 1
                break
            row["cbb1"] = add
            row["policy"] = pol
            room -= cost
            done += 1
            if pr["opponent_used"]:
                opp_used += 1
    counts["cbb1"] = done
    counts["cbb1_opponent"] = opp_used                 # rows whose ESPN opponent id mapped to the opponent table
    if skipped:
        counts["cbb1_skipped"] = skipped
    counts["cbb1_ms"] = round(1000 * (clock() - t0))
    return done


def regrade(row, env=None):
    """The current cbb-1 policy of a stored row (read-time re-check: regate / validate), or None when it is not a cbb-1 row or
    the switch is off (the caller then uses ns-gp-1)."""
    c, o = row.get("cbb1"), row.get("offer") or {}
    if not c or (row.get("policy") or {}).get("policy") != VERSION or not on(env):
        return None
    sides = tuple(s for s in ("over", "under") if s in (o.get("sides") or {}))
    try:
        return grade_row(o["stat"], c["p_over"], c["p_under"], c["p_push"], sides, o.get("platform"), o.get("variant"), env)
    except (KeyError, TypeError, ValueError):
        return None
