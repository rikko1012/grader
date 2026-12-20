"""research-1220 (owner Dec 20, PickFinder gap spec, track A2): the sport-agnostic part of the research data layer behind the
player-card tabs (Gamelog, Split filters, Role, Defense, Team form, Similar, Performance by odds, Matchup, Maps).

Pure functions only: no database, no network, no sport package import (root module: lol/tests/test_lol_isolation.py and
sports/tests/test_sports_isolation.py). Each sport module (research_cs2 / research_lol / research_dota, sports/research.py)
turns its own stored history into SERIES ROWS (the contract below) and these functions do the shared arithmetic, so every sport
answers the same JSON shapes (contracts: cs2_scout_ops/logs/upgrade_1220/research_api.md).

Display / research only: nothing here is a grade, chance, stake or projection input, and nothing is logged. The one number that
looks like a grade, the split chance, is computed by the sport module from the live grade's own saved distribution; it is
returned beside the official chance, never in place of it.

Series row (one per past series / game, newest first) - every field the split filter reads, missing = None (never 0):
  date "YYYY-MM-DD", id, opp, opp_rank (int), env "lan" | "online", bo (int), maps_won, maps_lost, maps_played (ints),
  result "W" | "L" | None, win_p (pre-match chance of the player's team, 0..1, or None), rounds (counted maps' rounds),
  high_round (bool), blowout (bool), event, tier, maps [..] (sport-specific), values {market key: number or None}.

Flag: RESEARCH_TABS_1220 (on unless "0"). Off: the research routes are the unknown-route answer and nothing else changes."""
import math
import os
import re

FLAG = "RESEARCH_TABS_1220"
MIN_SPLIT_MAPS = 8                 # the split sample warning: fewer than 8 maps (owner PDF "a warning under 8 maps")
BUCKETS = ((0.0, 0.2, "<20%"), (0.2, 0.4, "20-40%"), (0.4, 0.6, "40-60%"), (0.6, 0.8, "60-80%"), (0.8, 1.0000001, "80%+"))
ODDS_BAND = 0.10                   # "N% win rate at these odds": past series priced within 10 points of tonight's price
SOFT_PCT, TOUGH_PCT = 5.0, -5.0    # defense label: allowed >= +5% vs the league average = Soft, <= -5% = Tough, else Neutral
DEFENSE_MIN_MAPS = 10              # a team needs this many maps in the window for a rank and a label
PAYLOAD_BUDGET = 96 * 1024         # bytes of one uncompressed research answer before the oldest series are dropped
LASTS = {"5": 5, "10": 10, "15": 15, "20": 20, "all": None}


def on(env=None):
    env = os.environ if env is None else env
    return str(env.get(FLAG, "1")).strip() != "0"


# ------------------------------------------------------------------------------------------------------------- numbers

def num(v):
    """A finite float, else None (bools are not numbers)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def rnd(v, dp=1):
    v = num(v)
    return None if v is None else round(v, dp)


def mean(xs):
    xs = [x for x in (num(v) for v in xs) if x is not None]
    return sum(xs) / len(xs) if xs else None


def median(xs):
    xs = sorted(x for x in (num(v) for v in xs) if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def pct(a, b, dp=1):
    a, b = num(a), num(b)
    return None if a is None or not b else round(100.0 * a / b, dp)


# ------------------------------------------------------------------------------------------------------------- split filters
# Query parameters of /research?tab=split (and the client-side filter, which applies the same rules to the gamelog rows):
#   last=5|10|15|20|all            newest N series
#   stat=<market> lo=<n> hi=<n>    another market's value range (the histogram's slider); stat defaults to the line's market
#   won=2,1,0                      maps won (2 = won both, 1 = one, 0 = lost both - counted maps); any comma list
#   bo=1,3,5                       series length
#   env=lan|online
#   played=1,2,3                   maps played in the series
#   winp_lo / winp_hi              pre-match win chance of the player's team, 0..1 (rows without a price are left out)
#   rank_lo / rank_hi              opponent rank at the match date (rows without a rank are left out)
#   rounds_lo / rounds_hi          rounds of the counted maps
#   no_high=1 / no_blowout=1       leave out high-round / blowout series
#   opp=<name>                     exact opponent (normalised)
#   map=<key>                      series whose counted maps include this map
#   result=W|L
#   tier=S,A,B                     event tier
#   since=YYYY-MM-DD
_NUM_KEYS = ("lo", "hi", "winp_lo", "winp_hi", "rank_lo", "rank_hi", "rounds_lo", "rounds_hi")
_SET_KEYS = {"won": int, "bo": int, "played": int, "tier": str}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WORD_RE = re.compile(r"^[A-Za-z0-9 ._'&+-]{1,64}$")


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def parse_filters(q, markets=()):
    """The canonical filter dict of a request (unknown or malformed parameters are dropped, never an error). Its sorted items
    are the cache key of the split answer, so two members with the same filters share one computation."""
    f = {}
    last = str(q.get("last") or "").strip().lower()
    if last in LASTS:
        f["last"] = last
    stat = str(q.get("stat") or "").strip()
    if stat and stat in markets:
        f["stat"] = stat
    for k in _NUM_KEYS:
        v = num(q.get(k))
        if v is not None and abs(v) < 1e6:
            f[k] = v
    for k, cast in _SET_KEYS.items():
        raw = str(q.get(k) or "").strip()
        if not raw:
            continue
        vals = set()
        for part in raw.split(",")[:8]:
            part = part.strip()
            try:
                vals.add(cast(part) if cast is int else part.upper()[:2])
            except ValueError:
                continue
        if vals:
            f[k] = tuple(sorted(vals))
    env = str(q.get("env") or "").strip().lower()
    if env in ("lan", "online"):
        f["env"] = env
    res = str(q.get("result") or "").strip().upper()
    if res in ("W", "L"):
        f["result"] = res
    for k in ("no_high", "no_blowout"):
        if str(q.get(k) or "") == "1":
            f[k] = True
    for k in ("opp", "map"):
        v = str(q.get(k) or "").strip()
        if v and _WORD_RE.match(v):
            f[k] = norm(v)
    since = str(q.get("since") or "").strip()
    if _DATE_RE.match(since):
        f["since"] = since
    return f


def filter_key(f):
    return tuple(sorted((k, v) for k, v in f.items()))


SPLIT_KEYS = ("line", "last", "stat", "won", "bo", "played", "tier", "env", "result", "no_high", "no_blowout", "opp", "map", "since") + _NUM_KEYS


def snap_line(v, step=1.0):
    """A line on the values' own grid (step 1 for counts): a line on the grid stays (a push is possible), any other becomes
    the half step below it - 38.3 and 38.7 both settle exactly like 38.5 on whole-number values, so they share one answer."""
    v = num(v)
    if v is None or abs(v) >= 1e6:
        return None
    k = v / step
    if abs(k - round(k)) < 1e-9:
        return round(round(k) * step, 6)
    return round(math.floor(k) * step + step / 2, 6)


def canon_split_query(q, step=1.0, keep=()):
    """The split request with only the known parameters, its line and value ranges snapped to the values' grid (`step`; ranges
    on whole-number fields to whole numbers, the win-chance range to 0.01). The SAME dict is the cache key and the
    computation's input, so two requests that settle identically share one answer and a key never serves another request's
    numbers. On values that sit on the grid the snapped filters keep exactly the same series (lo rounds up, hi down)."""
    out = {}
    for k in SPLIT_KEYS + tuple(keep):
        v = q.get(k)
        if v is None or v == "":
            continue
        out[k] = v
    if "line" in out:
        ln = snap_line(out["line"], step)
        if ln is None:
            out.pop("line")
        else:
            out["line"] = ln
    for k, st, up in (("lo", step, True), ("hi", step, False), ("rank_lo", 1.0, True), ("rank_hi", 1.0, False),
                      ("rounds_lo", 1.0, True), ("rounds_hi", 1.0, False)):
        v = num(out.get(k))
        if k in out and (v is None or abs(v) >= 1e6):
            out.pop(k)
        elif v is not None:
            out[k] = round((math.ceil(v / st - 1e-9) if up else math.floor(v / st + 1e-9)) * st, 6)
    for k in ("winp_lo", "winp_hi"):
        v = num(out.get(k))
        if k in out and v is None:
            out.pop(k)
        elif v is not None:
            out[k] = round(v, 2)
    return {k: (str(v)[:64] if isinstance(v, str) else v) for k, v in out.items()}


def canon_key(cq):
    return tuple(sorted((k, str(v)) for k, v in cq.items()))


def _in(v, lo, hi):
    v = num(v)
    if v is None:
        return lo is None and hi is None
    return (lo is None or v >= lo) and (hi is None or v <= hi)


def apply_filters(series, f, market):
    """The series rows that pass every filter, newest first (the input order is kept). market: the line's market key (the
    stat-range slider defaults to it). A row whose value for the slider's market is missing never passes a range filter."""
    out = []
    stat = f.get("stat") or market
    for s in series:
        vals = s.get("values") or {}
        if ("lo" in f or "hi" in f) and not _in(vals.get(stat), f.get("lo"), f.get("hi")):
            continue
        if "won" in f and s.get("maps_won") not in f["won"]:
            continue
        if "bo" in f and s.get("bo") not in f["bo"]:
            continue
        if "played" in f and s.get("maps_played") not in f["played"]:
            continue
        if "tier" in f and str(s.get("tier") or "") not in f["tier"]:
            continue
        if "env" in f and s.get("env") != f["env"]:
            continue
        if "result" in f and s.get("result") != f["result"]:
            continue
        if ("winp_lo" in f or "winp_hi" in f) and not _in(s.get("win_p"), f.get("winp_lo"), f.get("winp_hi")):
            continue
        if ("rank_lo" in f or "rank_hi" in f) and not _in(s.get("opp_rank"), f.get("rank_lo"), f.get("rank_hi")):
            continue
        if ("rounds_lo" in f or "rounds_hi" in f) and not _in(s.get("rounds"), f.get("rounds_lo"), f.get("rounds_hi")):
            continue
        if f.get("no_high") and s.get("high_round"):
            continue
        if f.get("no_blowout") and s.get("blowout"):
            continue
        if "opp" in f and norm(s.get("opp")) != f["opp"]:
            continue
        if "map" in f and f["map"] not in {norm(k) for k in (s.get("counted_maps") or ())}:
            continue
        if "since" in f and str(s.get("date") or "") < f["since"]:
            continue
        out.append(s)
    n = LASTS.get(f.get("last") or "all")
    return out[:n] if n else out


def tally(values, line):
    """{n, over, under, push} of these values at a line (None line: counts only)."""
    vals = [v for v in (num(x) for x in values) if v is not None]
    line = num(line)
    if line is None:
        return {"n": len(vals), "over": None, "under": None, "push": None}
    o = sum(1 for v in vals if v > line)
    u = sum(1 for v in vals if v < line)
    return {"n": len(vals), "over": o, "under": u, "push": len(vals) - o - u}


def histogram(values, width=None, max_bins=24):
    """[[lo, hi, count], ...] of whole-number bins (width chosen so there are at most max_bins), or [] with no values."""
    vals = [v for v in (num(x) for x in values) if v is not None]
    if not vals:
        return []
    lo, hi = math.floor(min(vals)), math.floor(max(vals))
    width = width or max(1, math.ceil((hi - lo + 1) / max_bins))
    bins = {}
    for v in vals:
        b = lo + int((math.floor(v) - lo) // width) * width
        bins[b] = bins.get(b, 0) + 1
    return [[b, b + width - 1, bins[b]] for b in sorted(bins)]


def split_summary(all_series, kept, market, line, maps_of=None):
    """The split's numbers: n of m series, counted maps, average, median, Over / Under / Push at the line, the histogram of
    the slider's market, and the thin-sample flag (fewer than MIN_SPLIT_MAPS maps)."""
    vals = [(s.get("values") or {}).get(market) for s in kept]
    have = [v for v in vals if num(v) is not None]
    maps = sum((maps_of(s) if maps_of else int(s.get("maps_counted") or 0)) for s in kept if num((s.get("values") or {}).get(market)) is not None)
    t = tally(have, line)
    avg, med = mean(have), median(have)
    return {"n": len(have), "of": sum(1 for s in all_series if num((s.get("values") or {}).get(market)) is not None),
            "maps": maps, "thin": maps < MIN_SPLIT_MAPS, "min_maps": MIN_SPLIT_MAPS,
            "avg": rnd(avg), "median": rnd(med), "line": num(line), **{k: t[k] for k in ("over", "under", "push")},
            "diff": rnd(avg - num(line)) if avg is not None and num(line) is not None else None,
            "diff_pct": pct(avg - num(line), num(line)) if avg is not None and num(line) else None,
            "histogram": histogram(have), "ids": [s.get("id") for s in kept][:200]}


# ------------------------------------------------------------------------------------------------------------- role

def finish_distribution(ranks, size=5):
    """{"1": count, ..., "5": count, "n": maps} from per-map finish ranks (1 = most kills on the team)."""
    out = {str(i): 0 for i in range(1, size + 1)}
    n = 0
    for r in ranks:
        if isinstance(r, int) and 1 <= r <= size:
            out[str(r)] += 1
            n += 1
    out["n"] = n
    return out


def wins_losses(series, market, line):
    """The market's average in series wins and in losses (and the line), with counts."""
    w = [(s.get("values") or {}).get(market) for s in series if s.get("result") == "W"]
    l_ = [(s.get("values") or {}).get(market) for s in series if s.get("result") == "L"]
    w = [v for v in w if num(v) is not None]
    l_ = [v for v in l_ if num(v) is not None]
    return {"line": num(line), "win": {"n": len(w), "avg": rnd(mean(w)), **_ou(w, line)},
            "loss": {"n": len(l_), "avg": rnd(mean(l_)), **_ou(l_, line)}}


def _ou(vals, line):
    t = tally(vals, line)
    return {"over": t["over"], "under": t["under"], "push": t["push"]}


def blend(win_avg, loss_avg, p_win):
    """Expected value given tonight's win chance: p x (average in wins) + (1 - p) x (average in losses). None when any part is
    missing - never a guess."""
    a, b, p = num(win_avg), num(loss_avg), num(p_win)
    if a is None or b is None or p is None or not 0 <= p <= 1:
        return None
    return round(p * a + (1 - p) * b, 1)


# ------------------------------------------------------------------------------------------------------------- defense

def defense_label(pct_vs_league, maps):
    if pct_vs_league is None or (maps or 0) < DEFENSE_MIN_MAPS:
        return None
    if pct_vs_league >= SOFT_PCT:
        return "Soft"
    if pct_vs_league <= TOUGH_PCT:
        return "Tough"
    return "Neutral"


def defense_table(teams, stats):
    """teams: {team key: {"name", "maps", "player_maps", <stat>: total allowed, <stat>_n: player-maps with that stat}};
    stats: the stat keys. -> {"league": {stat: per player per map}, "teams": {key: {name, maps, stats: {stat: {allowed,
    league, pct, rank, of, label}}}}}. allowed = the stat the team's opponents recorded, per opposing player per map. Rank 1 =
    allows the most (softest); a team under DEFENSE_MIN_MAPS maps gets no rank and no label."""
    league = {}
    for st in stats:
        tot = sum(num(t.get(st)) or 0.0 for t in teams.values())
        n = sum(int(t.get(st + "_n") or 0) for t in teams.values())
        league[st] = tot / n if n else None
    per = {}
    for key, t in teams.items():
        row = {}
        for st in stats:
            n = int(t.get(st + "_n") or 0)
            row[st] = (num(t.get(st)) / n) if n and num(t.get(st)) is not None else None
        per[key] = row
    ranks = {}
    for st in stats:
        ok = [(per[k][st], k) for k, t in teams.items() if per[k][st] is not None and int(t.get("maps") or 0) >= DEFENSE_MIN_MAPS]
        ok.sort(key=lambda x: (-x[0], x[1]))
        ranks[st] = ({k: i + 1 for i, (_, k) in enumerate(ok)}, len(ok))
    out = {}
    for key, t in teams.items():
        s = {}
        for st in stats:
            a, lg = per[key][st], league[st]
            p = round(100.0 * (a - lg) / lg, 1) if a is not None and lg else None
            rk, of = ranks[st]
            s[st] = {"allowed": rnd(a, 2), "league": rnd(lg, 2), "pct": p, "rank": rk.get(key), "of": of,
                     "label": defense_label(p, t.get("maps"))}
        out[key] = {"name": t.get("name"), "maps": int(t.get("maps") or 0), "stats": s}
    return {"league": {st: rnd(v, 2) for st, v in league.items()}, "teams": out}


# ------------------------------------------------------------------------------------------------------------- odds

def bucket_of(p):
    p = num(p)
    if p is None or not 0 <= p <= 1:
        return None
    for lo, hi, label in BUCKETS:
        if lo <= p < hi:
            return label
    return None


def by_odds(series, market, tonight_p=None):
    """Performance by odds: the market's average in each win-chance bucket of the player's team vs the average over every
    series with a price; coverage = series with a stored pre-match price / all series with a value."""
    rows = [s for s in series if num((s.get("values") or {}).get(market)) is not None]
    priced = [s for s in rows if num(s.get("win_p")) is not None]
    base = mean((s["values"][market] for s in priced))
    out, tonight = [], bucket_of(tonight_p)
    for lo, hi, label in BUCKETS:
        b = [s for s in priced if bucket_of(s.get("win_p")) == label]
        avg = mean(s["values"][market] for s in b)
        out.append({"bucket": label, "lo": lo, "hi": min(hi, 1.0), "n": len(b), "avg": rnd(avg),
                    "vs_avg": rnd(avg - base) if avg is not None and base is not None else None,
                    "vs_avg_pct": pct(avg - base, base) if avg is not None and base else None, "tonight": label == tonight})
    return {"market": market, "avg": rnd(base), "buckets": out, "tonight_bucket": tonight, "tonight_p": rnd(tonight_p, 3),
            "coverage": {"with_price": len(priced), "series": len(rows)}}


def odds_record(series, tonight_p, band=ODDS_BAND, cap=20):
    """"N% win rate at these odds (k/n series)": the team's past series priced within `band` of tonight's price."""
    p = num(tonight_p)
    if p is None:
        return None
    near = [s for s in series if num(s.get("win_p")) is not None and abs(s["win_p"] - p) <= band and s.get("result") in ("W", "L")]
    k = sum(1 for s in near if s["result"] == "W")
    return {"band": band, "n": len(near), "won": k, "pct": pct(k, len(near)) if near else None,
            "series": [{"id": s.get("id"), "date": s.get("date"), "opp": s.get("opp"), "win_p": rnd(s.get("win_p"), 3),
                        "result": s.get("result"), "score": s.get("score")} for s in near[:cap]]}


def no_vig(prices, kind):
    """[p_a, p_b] without the margin: decimal odds -> 1/o normalised; chances (an exchange) -> normalised to sum 1."""
    try:
        if kind == "decimal":
            inv = [1.0 / float(o) for o in prices]
        else:
            inv = [float(x) for x in prices]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if len(inv) != 2 or any(not math.isfinite(v) or v <= 0 for v in inv):
        return None
    t = sum(inv)
    return [round(inv[0] / t, 4), round(inv[1] / t, 4)]


def series_scores(p_series, bo=3):
    """Exact-score chances and expected maps from a series win chance, assuming independent maps with one per-map chance q
    solved from the series price (BO3: P = q^2 (3 - 2q); BO5: P = q^3 (10 - 15q + 6q^2)). basis "derived": not a book's
    exact-score price."""
    p = num(p_series)
    if p is None or not 0 < p < 1 or bo not in (3, 5):
        return None
    need = 2 if bo == 3 else 3

    def win(q):
        tot = 0.0
        for lost in range(need):
            tot += math.comb(need - 1 + lost, lost) * q ** need * (1 - q) ** lost
        return tot
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if win(mid) < p else (lo, mid)
    q = (lo + hi) / 2
    scores, exp = {}, 0.0
    for lost in range(need):
        pa = math.comb(need - 1 + lost, lost) * q ** need * (1 - q) ** lost
        pb = math.comb(need - 1 + lost, lost) * (1 - q) ** need * q ** lost
        scores[f"{need}-{lost}"] = round(pa, 4)
        scores[f"{lost}-{need}"] = round(pb, 4)
        exp += (need + lost) * (pa + pb)
    return {"basis": "derived", "p_map": round(q, 4), "scores": scores, "expected_maps": round(exp, 3), "bo": bo}


# ------------------------------------------------------------------------------------------------------------- payload

def budget(doc, key="series", limit=PAYLOAD_BUDGET, dumps=None):
    """Drop the oldest entries of doc[key] (newest first) until the JSON fits `limit` bytes; doc["trimmed"] counts them."""
    import json
    dumps = dumps or (lambda d: json.dumps(d, separators=(",", ":"), default=str))
    rows = doc.get(key)
    if not isinstance(rows, list):
        return doc
    size = len(dumps(doc))
    cut = 0
    while size > limit and rows:
        drop = max(1, len(rows) // 8)
        del rows[-drop:]
        cut += drop
        size = len(dumps(doc))
    if cut:
        doc["trimmed"] = doc.get("trimmed", 0) + cut
    return doc
