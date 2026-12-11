"""ns-base-3: the BASELINE exposure x rate count forecast for the seven hidden new sports. Shadow only, never shown.

What it is (and is not):
  - A baseline. Expected count = (exposure drawn from the player's own recent games) x (per-exposure rate shrunk toward the
    position / league rate). No matchup, lineup, pace, park, patch or opponent term. It exists so later candidates have a
    frozen, prospectively captured comparison, not because it is believed to be accurate.
  - Inputs are only rows AVAILABLE before the forecast time (store.history's as-of read for the player; the same
    observed / start / import-availability restrictions for the population prior). Every input is listed with its dates.
  - ns-base-3 = ns-base-2 + one change: population_rows reads the live history store AND its sealed archive segments
    (source_archive.view, ns-src-archive-1), ranking over the union with the unchanged SQL. With nothing archived it is
    numerically identical to ns-base-2 (golden test); with segments it equals the unarchived store.
  - Missing is never zero: a game counts only when both the target stat (every component) and the exposure are recorded.
  - Thin history -> status 'insufficient_history' (fewer than MIN_GAMES usable games); no confidence is invented.
  - Stats without a count model here (yards, longest-*, damage, plus/minus, kicking, defensive stats without snaps) ->
    'distribution_unsupported'; an exposure the source never records (CFB targets) -> 'missing_exposure'.

Families (exposure -> rate):
  basketball (wnba, cbb)  minutes -> per-minute rate of the summed target (pra is its own series, not a sum of forecasts)
  hockey (nhl)            skaters: TOI minutes -> per-minute rate; goalies: shots against -> save rate (binomial)
  baseball (mlb)          hitters: plate appearances -> per-PA rate; pitchers: batters faced -> per-BF rate
  football (cfb)          pass attempts -> completion / TD / INT rate; rush attempts -> rush TD rate; attempts per game
  valorant                rounds per map -> per-round rate, summed over the scoped maps (conditional on every map played)
  cod                     per map position: Search & Destroy rounds or respawn minutes -> mode-specific rate (title-exact)

Count distribution per exposure draw: binomial for at-most-one-per-unit stats, otherwise Poisson, widened to a negative
binomial by the population's within-player dispersion D (a dated input, recorded). The result is the equal-weight mixture
over the player's recent exposures, convolved across scoped maps. P(over / under / push) at the offered line sum to 1
exactly (push only on whole lines).

Frozen constants: EVERY behaviour-changing constant (k, windows, minimums, population cap, dispersion minimum, tail, replay
lag, start / quote / identity tolerances, the binomial / unsupported tables, research.MARKETS' stat components) plus this
module's own source text are hashed
into ARTIFACT_SHA256. There are no fitted parameters: each forecast estimates its rates from inputs known through its own
`inputs_known_through` (reported as `fitted_through`, per forecast). The model's registration time is NOT a constant here:
it is the commit time of the commit that introduced this ARTIFACT_SHA256, recorded with that commit's id in
gradecore/new_sports_protocol.py MODEL_REGISTRATION. Receipts (capture) are append-only, prospective only (forecast time
before the event start), member_visible False.

This is a BASELINE only. No advanced factor (matchup, lineup, pace, park, patch, opponent, role change) is implemented, and
nothing here is a claim of accuracy. Replay mode (REPLAY_LAG_H) is retrospective with unverified timing, never forward
evidence: its output is labelled evidence='retrospective_timing_unverified' and capture() refuses it.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import OrderedDict
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from . import source_archive, store
from .catalog import NEW_SPORTS
from .history import number
from .research import MARKETS
from .settle import IDENTITY_MAX_AGE_S, START_TOLERANCE_S, identity_problem, instant, positions

VERSION = "ns-base-3"
MIN_GAMES = 5                                      # usable player games (maps for esports) below this: insufficient
RATE_WINDOW = 20                                   # most recent usable games feeding the rate
EXPOSURE_WINDOW = 10                               # most recent exposures forming the exposure distribution
POPULATION_DAYS = 400
POPULATION_LIMIT = 60000
MIN_POP_ROWS, MIN_POP_PLAYERS = 50, 10
DISPERSION_MIN_GAMES = 5
TAIL = 1e-12
REPLAY_LAG_H = 12                                  # replay mode only (retrospective, timing unverified): known 12 h after start
QUOTE_FRESH_S = 1800                               # quote age at the forecast time above this (or unknown): refused
POP_REF_CAP = 25                                   # population revision references listed per prior (all are hashed)
SUPPORT_SD, SUPPORT_PAD = 12, 20                   # pmf support: mean + 12 sd + 20
MODES = ("observed", "replay_event_start")
EVIDENCE = {"observed": "prospective", "replay_event_start": "retrospective_timing_unverified"}

# k: prior strength in exposure units (minutes, PA, BF, shots against, attempts, rounds, games).
K = {"min": 60.0, "minutes": 120.0, "shots_against": 300.0, "plate_appearances": 60.0, "batters_faced": 100.0,
     "pass_att": 60.0, "rush_att": 30.0, "game": 3.0, "rounds": 100.0, "cod_minutes": 40.0}
# Stats with at most one per exposure unit (binomial); everything else counted is Poisson / NB.
BINOMIAL = {
    # pitcher_outs is NOT here: outs are not bounded by batters faced (double plays, pickoffs) -> unsupported below.
    "mlb": {"hits", "home_runs", "pitcher_strikeouts", "hits_allowed", "walks_allowed"},
    "nhl": {"saves", "goals_allowed"},
    "cfb": {"pass_cmp", "pass_td", "pass_int", "rush_td"},
    # Valorant deaths are NOT bounded by rounds (resurrection): counted (Poisson / NB) like kills.
    "valorant": {"first_kills", "first_deaths"},
    "cod": {"first_blood_count"},
}
UNSUPPORTED = {
    "cfb": {"pass_yds", "rush_yds", "rec_yds", "rush_rec_yds", "pass_rush_yds", "longest_rush", "longest_reception",
            "longest_completion", "kicking_points", "field_goals", "extra_points"},
    "nhl": {"plus_minus", "penalty_minutes"},
    "cod": {"damage", "hill_time"},
    "mlb": {"pitcher_outs"},
}
MISSING_EXPOSURE = {"cfb": {"rec": "targets", "rec_td": "targets", "tackles": "snaps", "solo_tackles": "snaps",
                            "sacks": "snaps"}}
MLB_PITCHER = {"pitcher_strikeouts", "pitcher_outs", "earned_runs", "hits_allowed", "walks_allowed"}
SND = "Search & Destroy"

def _source_sha256():
    """sha256 of this module's text with line endings normalised (identical on Windows and Render checkouts)."""
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


ARTIFACT = {"version": VERSION, "min_games": MIN_GAMES, "rate_window": RATE_WINDOW,
            "exposure_window": EXPOSURE_WINDOW, "population_days": POPULATION_DAYS, "population_limit": POPULATION_LIMIT,
            "min_pop": [MIN_POP_ROWS, MIN_POP_PLAYERS], "dispersion_min_games": DISPERSION_MIN_GAMES, "tail": TAIL,
            "replay_lag_h": REPLAY_LAG_H, "quote_fresh_s": QUOTE_FRESH_S, "pop_ref_cap": POP_REF_CAP, "support": [SUPPORT_SD, SUPPORT_PAD],
            "start_tolerance_s": START_TOLERANCE_S, "identity_max_age_s": IDENTITY_MAX_AGE_S, "modes": list(MODES),
            "k": K, "binomial": {s: sorted(v) for s, v in BINOMIAL.items()},
            "unsupported": {s: sorted(v) for s, v in UNSUPPORTED.items()}, "missing_exposure": MISSING_EXPOSURE,
            "mlb_pitcher": sorted(MLB_PITCHER), "cod_snd": SND, "source_sha256": _source_sha256(),
            # research.MARKETS decides which recorded components each stat sums (it lives in a shared file): hashed too.
            "markets": {s: {m: list(parts) for m, parts in sorted(MARKETS[s].items())} for s in sorted(NEW_SPORTS)}}
ARTIFACT_SHA256 = hashlib.sha256(json.dumps(ARTIFACT, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _digest(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- what to model for an (sport, stat, mode)

def exposure_field(sport, stat, mode=None):
    """-> (exposure field or 'game', k key) or raises KeyError-like refusals via a status string."""
    if stat in UNSUPPORTED.get(sport, ()):
        return "distribution_unsupported", None
    if stat in MISSING_EXPOSURE.get(sport, {}):
        return "missing_exposure", None
    if sport in ("wnba", "cbb"):
        return "min", "min"
    if sport == "nhl":
        return ("shots_against", "shots_against") if stat in ("saves", "goals_allowed") else ("minutes", "minutes")
    if sport == "mlb":
        return ("batters_faced", "batters_faced") if stat in MLB_PITCHER else ("plate_appearances", "plate_appearances")
    if sport == "cfb":
        if stat in ("pass_cmp", "pass_td", "pass_int"):
            return "pass_att", "pass_att"
        if stat == "rush_td":
            return "rush_att", "rush_att"
        if stat in ("pass_att", "rush_att"):
            return "game", "game"
        return "distribution_unsupported", None
    if sport == "valorant":
        return "rounds", "rounds"
    if sport == "cod":
        if mode is None:
            return "missing_game_mode", None
        if mode == SND:
            return "rounds", "rounds"
        if stat == "first_blood_count":
            return "distribution_unsupported", None
        return "minutes", "cod_minutes"
    return "distribution_unsupported", None


def prior_group(sport, stat, row):
    c = row.get("context") or {}
    if sport in ("wnba", "cbb"):
        return ("position", c.get("position"))
    if sport == "nhl":
        if stat in ("saves", "goals_allowed") or c.get("role") == "goalie":
            return ("role", "goalie")
        return ("role", "defense" if c.get("position") == "D" else "forward")
    if sport == "mlb":
        return ("role", "pitcher" if stat in MLB_PITCHER else "hitter")
    if sport == "cfb":
        return ("league", None)                    # ESPN college rows carry no position (checked 2026-12-11)
    if sport == "cod":
        return ("title_mode", f"{c.get('title_id')}|{c.get('mode')}")
    return ("league", None)


def scope_ok(sport, row):
    """The scope family a prior / history row must have: one map for esports, the full game otherwise."""
    scope = str(row.get("scope") or "")
    return bool(re.fullmatch(r"map\d", scope)) if sport in ("valorant", "cod") else scope == "full_game"


def _usable(sport, stat, field, row):
    """(target, exposure) when both are recorded and exposure > 0, else None. Never zero-fills."""
    vals = [number((row.get("stats") or {}).get(p)) for p in MARKETS[sport][stat]]
    if any(v is None for v in vals):
        return None
    y = sum(vals)
    e = 1.0 if field == "game" else number((row.get("stats") or {}).get(field))
    if e is None or e <= 0 or y < 0:
        return None
    return y, e


# ---------------------------------------------------------------- distributions (pure)

def _poisson(lam, n_max):
    if lam <= 0:
        return [1.0] + [0.0] * n_max
    return [math.exp(k * math.log(lam) - lam - math.lgamma(k + 1)) for k in range(n_max + 1)]


def _negbin(mean, disp, n_max):
    """mean, variance = disp * mean (disp > 1)."""
    if mean <= 0:
        return [1.0] + [0.0] * n_max
    r = mean / (disp - 1.0)
    p = 1.0 / disp                                  # success prob in the failures-count parameterisation
    lp, lq = math.log(p), math.log1p(-p)
    return [math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1) + r * lp + k * lq) for k in range(n_max + 1)]


def _binomial(n, q, n_max):
    n = int(round(n))
    q = min(max(q, 0.0), 1.0)
    out = [0.0] * (n_max + 1)
    for k in range(min(n, n_max) + 1):
        if q in (0.0, 1.0):
            out[k] = 1.0 if (k == 0 and q == 0.0) or (k == n and q == 1.0) else 0.0
        else:
            out[k] = math.exp(math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) + k * math.log(q)
                              + (n - k) * math.log1p(-q))
    return out


def _support(mean, var):
    return int(math.ceil(mean + SUPPORT_SD * math.sqrt(max(var, mean, 1.0)) + SUPPORT_PAD))


def per_unit_pmf(kind, rate, exposures, disp):
    """Equal-weight mixture over exposure draws."""
    means = [e * rate for e in exposures]
    hi = max(means) if means else 0.0
    n_max = max(_support(hi, hi * max(disp, 1.0)), int(max(exposures)) + 1 if kind == "binomial" else 0)
    mix = [0.0] * (n_max + 1)
    for e in exposures:
        if kind == "binomial":
            part = _binomial(e, rate, n_max)
        elif disp > 1.0 + 1e-9:
            part = _negbin(e * rate, disp, n_max)
        else:
            part = _poisson(e * rate, n_max)
        for i, v in enumerate(part):
            mix[i] += v / len(exposures)
    return mix


def convolve(a, b):
    out = [0.0] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        if x < 1e-300:
            continue
        for j, y in enumerate(b):
            out[i + j] += x * y
    return out


def trim(pmf):
    total, keep = 0.0, len(pmf)
    for i, v in enumerate(pmf):
        total += v
        if total >= 1.0 - TAIL:
            keep = i + 1
            break
    return pmf[:keep]


def at_line(pmf, line):
    """{'over','under','push'} summing to exactly 1 (over = 1 - under - push)."""
    under = sum(v for i, v in enumerate(pmf) if i < line)
    push = pmf[int(line)] if float(line).is_integer() and 0 <= int(line) < len(pmf) else 0.0
    under, push = min(max(under, 0.0), 1.0), min(max(push, 0.0), 1.0)
    over = max(0.0, 1.0 - under - push)
    return {"over": over, "under": under, "push": push}


# ---------------------------------------------------------------- the population prior (as of)

def population_rows(path, sport, at, *, mode="observed"):
    """Latest revision per (player, event, scope) of the sport, available before `at`, bounded. mode 'observed' applies
    store.history's restrictions (observed <= at, start < at, import availability <= at); 'replay_event_start' (never
    captured) treats a row as known REPLAY_LAG_H after its start."""
    if sport not in NEW_SPORTS:
        raise ValueError("unknown expansion sport")
    if mode not in MODES:
        raise ValueError("unknown availability mode")
    path = Path(path)
    if not path.exists():
        return []
    cut = instant(at)
    low = (cut - timedelta(days=POPULATION_DAYS)).isoformat()
    # live + archived segments (ns-base-3): segments are pruned by the same string comparison as `start>=?` below
    with source_archive.view(path, "history", "sport=? AND start>=?", (sport, low), start_from=low) as con:
        imported = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
        if mode == "observed":
            where, params = " AND observed<=? AND start<? AND start>=?", [cut.isoformat(), cut.isoformat(), low]
            if imported:
                where += (" AND NOT EXISTS (SELECT 1 FROM import_availability i WHERE i.revision=observations.revision"
                          " AND i.imported_at>?)")
                params.append(cut.isoformat())
        elif mode == "replay_event_start":
            where, params = " AND start<=? AND start>=?", [(cut - timedelta(hours=REPLAY_LAG_H)).isoformat(), low]
        else:
            raise ValueError("unknown availability mode")
        avail = ("(SELECT i.imported_at FROM import_availability i WHERE i.revision=observations.revision)"
                 if imported else "NULL")
        rows = con.execute("SELECT payload,imported_at,revision FROM (SELECT payload,start,revision," + avail + " AS imported_at,"
                           " ROW_NUMBER() OVER (PARTITION BY player,event,scope"
                           " ORDER BY observed DESC,rowid DESC) AS rn FROM observations WHERE sport=?" + where +
                           ") WHERE rn=1 ORDER BY start DESC LIMIT ?", [sport, *params, POPULATION_LIMIT]).fetchall()
    out = []
    for payload, imported_at, revision in rows:
        r = json.loads(payload)
        r["_revision"] = revision                # the stored source revision, as store.history reports it
        if imported_at:                      # effective availability, as store.history reports it
            r["source_known_at"], r["imported_at"] = r["known_at"], imported_at
            r["known_at"] = max(r["known_at"], imported_at, key=instant)
        out.append(r)
    return out


def prior(population, sport, stat, field, group, *, cod_mode=None, title_id=None):
    """Pooled rate and within-player dispersion of the group: rows of this sport, this scope family, this role group and
    with every component of this stat recorded (plus, for CoD, this mode and title). -> dict or None when too thin."""
    per_player = {}
    for r in population:
        if r.get("sport") != sport or not scope_ok(sport, r):
            continue
        if sport == "cod":
            c = r.get("context") or {}
            if c.get("mode") != cod_mode or c.get("title_id") != title_id:
                continue
        if prior_group(sport, stat, r) != group:
            continue
        u = _usable(sport, stat, field, r)
        if u is None:
            continue
        per_player.setdefault(r["player_id"], []).append((u, r))
    rows = [u for v in per_player.values() for u, _ in v]
    if len(rows) < MIN_POP_ROWS or len(per_player) < MIN_POP_PLAYERS:
        return None
    sy, se = sum(y for y, _ in rows), sum(e for _, e in rows)
    rate = sy / se
    num = den = 0.0
    for games in per_player.values():
        if len(games) < DISPERSION_MIN_GAMES:
            continue
        py, pe = sum(y for (y, _), _ in games), sum(e for (_, e), _ in games)
        rp = py / pe
        for (y, e), _ in games:
            m = e * rp
            if m > 0:
                num += (y - m) ** 2
                den += m
    disp = max(1.0, num / den) if den > 0 else 1.0
    known = [r["known_at"] for v in per_player.values() for _, r in v]
    starts = [r["start"] for v in per_player.values() for _, r in v]
    # Exact population provenance, bounded: sha256 over the sorted (player, event, scope, source revision) of every row
    # used, its count, and the first POP_REF_CAP of them. A corrected source row (new revision) changes the fingerprint.
    refs = sorted((str(r["player_id"]), str(r["event_id"]), str(r.get("scope")), str(r.get("_revision")))
                  for v in per_player.values() for _, r in v)
    h = hashlib.sha256()
    for ref in refs:
        h.update(json.dumps(ref, separators=(",", ":")).encode() + b"\n")
    return {"group": list(group), "rate": rate, "dispersion": disp, "rows": len(rows), "players": len(per_player),
            "known_through": max(known, key=instant), "first_start": min(starts, key=instant),
            "last_start": max(starts, key=instant),
            "population_fingerprint": {"sha256": h.hexdigest(), "count": len(refs),
                                       "key": ["player_id", "event_id", "scope", "revision"],
                                       "unrevisioned": sum(1 for x in refs if x[3] == "None"),
                                       "refs": [list(x) for x in refs[:POP_REF_CAP]]}}


# ---------------------------------------------------------------- the forecast (pure)

def _refuse(base, status, **kw):
    return {**base, "status": status, "projection": None, "outcome_probs": None, "pmf": None, **kw}


def quote_of(offer, forecast_at):
    """The offered quote exactly as shown: provider ids, start, offered sides with their prices / multipliers, source
    revision, variant, the platform's own update time and whether it was fresh at the forecast time. The capture time of the
    snapshot (observed_at) is kept but not hashed, so an unchanged quote re-read every minute is one quote."""
    observed = offer.get("observed_at")
    try:
        age = (instant(forecast_at) - instant(observed)).total_seconds() if observed else None
    except ValueError:
        age = None
    q = {"platform": offer.get("platform"), "offer_id": str(offer.get("offer_id")), "event_id": offer.get("event_id"),
         "player_id": offer.get("player_id"), "stat": offer.get("stat"), "scope": offer.get("scope"),
         "line": number(offer.get("line")), "start": offer.get("start"), "sides": offer.get("sides"),
         "revision": offer.get("revision"), "variant": offer.get("variant"),
         "source_updated_at": offer.get("source_updated_at"), "fresh": age is not None and 0 <= age <= QUOTE_FRESH_S}
    return q, _digest(q), observed


def forecast(offer, identity, player_rows, population, *, forecast_at, title_id=None, mode="observed", cache=None):
    """One offered line -> forecast dict. player_rows: the identity's player history available before forecast_at
    (store.history as_of). population: population_rows(...). title_id: CoD game title from pregame facts (required).
    cache: optional dict shared by calls with the SAME population, forecast_at and mode (speed only; same results)."""
    if mode not in MODES:
        raise ValueError("unknown availability mode")
    sport, stat, scope, line = offer.get("sport"), offer.get("stat"), offer.get("scope"), number(offer.get("line"))
    at = instant(forecast_at)
    quote, quote_hash, observed = quote_of(offer, at)
    ident = identity if isinstance(identity, dict) else {}
    base = {"version": VERSION, "artifact_sha256": ARTIFACT_SHA256, "fitted_through": None, "availability_mode": mode,
            "evidence": EVIDENCE[mode], "advanced_factors": "none (baseline)",
            "sport": sport, "platform": offer.get("platform"), "offer_id": str(offer.get("offer_id")), "market": stat,
            "period": scope, "line": line, "forecast_at": at.isoformat(), "start_at": offer.get("start"),
            "quote_known_at": observed, "quote": quote, "quote_hash": quote_hash, "event_id": ident.get("event_id"),
            "player_id": ident.get("player_id"), "identity": identity, "member_visible": False,
            "inputs": [], "prior": None, "k": None, "inputs_known_through": None, "inputs_hash": None}
    if sport not in NEW_SPORTS or line is None or stat not in MARKETS.get(sport, {}):
        return _refuse(base, "unsupported_market")
    try:
        scoped = positions(scope)
    except ValueError:
        return _refuse(base, "unsupported_period")
    if (scoped is not None) != (sport in ("valorant", "cod")):
        return _refuse(base, "unsupported_period")
    try:
        start = instant(offer["start"])
    except (KeyError, TypeError, ValueError):
        return _refuse(base, "unsupported_market", detail="offer start missing or without a timezone")
    if at >= start:
        return _refuse(base, "not_prospective")
    try:
        seen = instant(observed) if observed is not None else None
    except (TypeError, ValueError):
        seen = None
    if seen is None:
        return _refuse(base, "quote_age_unknown")            # no (readable) capture time: unknown age
    if seen > at:
        # A quote first seen after the forecast time cannot have been the quote this forecast was made for.
        return _refuse(base, "quote_after_forecast")
    if not quote["fresh"]:
        # Per offer: a fresh snapshot (built_at) does not prove each offer in it is fresh.
        return _refuse(base, "quote_stale", detail=f"quote age above {QUOTE_FRESH_S} s at the forecast time")
    problem = identity_problem(offer, identity, at=at, max_age_s=IDENTITY_MAX_AGE_S if mode == "observed" else None)
    if problem:
        return _refuse(base, problem[0], detail=problem[1])
    pid = identity["player_id"]

    def available(r):
        if r.get("sport") != sport or r.get("player_id") != pid or instant(r["start"]) >= at:
            return False
        if mode == "replay_event_start":
            return instant(r["start"]) + timedelta(hours=REPLAY_LAG_H) <= at
        return instant(r["known_at"]) <= at

    mine = sorted((r for r in player_rows if available(r)), key=lambda r: instant(r["start"]), reverse=True)
    cache = {} if cache is None else cache
    if cache.get("key") != (at.isoformat(), mode, id(population), sport):
        cache.clear()
        cache["key"] = (at.isoformat(), mode, id(population), sport)
        # A population is one sport's rows. Rows of another sport mean the caller joined the wrong store: refuse, never
        # silently drop or pool them.
        cache["foreign"] = sum(1 for r in population if r.get("sport") != sport)
        cache["pop"] = [r for r in population if (instant(r["start"]) + timedelta(hours=REPLAY_LAG_H) <= at
                                                  if mode == "replay_event_start"
                                                  else instant(r["known_at"]) <= at and instant(r["start"]) < at)]
        cache["priors"] = {}
    if cache["foreign"]:
        return _refuse(base, "population_sport_mismatch", detail=f"{cache['foreign']} rows of another sport")
    pop = cache["pop"]

    def prior_cached(rows, group, flat=False):
        key = (sport, stat, field, group, cod_mode, title_id, flat)
        if key not in cache["priors"]:
            cache["priors"][key] = prior(rows() if callable(rows) else rows, sport, stat, field, group,
                                         cod_mode=cod_mode, title_id=title_id)
        found = cache["priors"][key]
        return None if found is None else json.loads(json.dumps(found))

    # Which (mode, positions) to model. CoD: the mode of each scoped position comes from the player's own latest row at
    # that position in the same title; Valorant: one per-map model for every scoped map; others: full game.
    if sport == "cod":
        if title_id is None:
            return _refuse(base, "missing_game_title")
        legs = []
        for p in scoped:
            last = next((r for r in mine if r["scope"] == f"map{p}" and (r.get("context") or {}).get("title_id") == title_id), None)
            if last is None:
                return _refuse(base, "insufficient_history", detail=f"no map{p} history in title {title_id}")
            legs.append((last["context"].get("mode"), p))
    elif sport == "valorant":
        legs = [(None, p) for p in scoped]
    else:
        legs = [(None, None)]

    pmf, inputs, priors, ks, mean_total = [1.0], [], [], [], 0.0
    models = {}
    for cod_mode, p in legs:
        if cod_mode in models:
            part, leg_mean = models[cod_mode]
        else:
            field, kkey = exposure_field(sport, stat, cod_mode)
            if kkey is None:
                return _refuse(base, field)
            if sport == "cod":
                games = [r for r in mine if (r.get("context") or {}).get("mode") == cod_mode
                         and (r.get("context") or {}).get("title_id") == title_id]
            else:
                games = [r for r in mine if scope_ok(sport, r)]
            if games and field != "game" and all(number((g.get("stats") or {}).get(field)) is None for g in games):
                return _refuse(base, "missing_exposure", detail=field)
            usable = [(g, u) for g in games for u in [_usable(sport, stat, field, g)] if u is not None]
            if len(usable) < MIN_GAMES:
                return _refuse(base, "insufficient_history", usable_games=len(usable), min_games=MIN_GAMES)
            group = prior_group(sport, stat, usable[0][0])
            pr = prior_cached(pop, group)
            if pr is None and group[0] == "position":
                group = ("league", None)
                pr = prior_cached(lambda: [{**r, "context": {}} for r in pop if r.get("sport") == sport], ("position", None),
                                  flat=True)
                if pr is not None:
                    pr["group"] = ["league", None]
            if pr is None:
                return _refuse(base, "insufficient_population")
            rate_games = usable[:RATE_WINDOW]
            k = K[kkey]
            sy, se = sum(u[0] for _, u in rate_games), sum(u[1] for _, u in rate_games)
            rate = (sy + k * pr["rate"]) / (se + k)
            exposures = [u[1] for _, u in usable[:EXPOSURE_WINDOW]]
            kind = "binomial" if stat in BINOMIAL.get(sport, ()) else "count"
            if kind == "binomial" and rate > 1:
                return _refuse(base, "distribution_unsupported", detail="binomial rate above 1")
            part = per_unit_pmf(kind, rate, exposures, pr["dispersion"])
            leg_mean = rate * sum(exposures) / len(exposures)
            models[cod_mode] = (part, leg_mean)
            inputs.extend({"event_id": g["event_id"], "scope": g["scope"], "start": g["start"], "known_at": g["known_at"],
                           "observed_at": g.get("observed_at"), "revision": g.get("_revision"), "value": u[0],
                           "exposure": u[1],
                           "used_for": ["rate"] + (["exposure"] if i < EXPOSURE_WINDOW else []),
                           "mode": cod_mode} for i, (g, u) in enumerate(rate_games))
            priors.append({**pr, "mode": cod_mode, "exposure_field": field, "distribution": kind,
                           "raw_rate": sy / se, "shrunk_rate": rate, "player_exposure_total": se})
            ks.append({"mode": cod_mode, "k": k, "units": field, "weight_on_prior": k / (se + k)})
        pmf = trim(convolve(pmf, part))
        mean_total += leg_mean
    probs = at_line(pmf, line)
    known = [i["known_at"] for i in inputs] + [p["known_through"] for p in priors]
    through = max(known, key=instant)
    if mode == "observed" and instant(through) > at:
        raise AssertionError("future input leakage")       # cannot happen: every input is filtered above
    out = {**base, "status": "ok", "projection": mean_total, "outcome_probs": probs,
           "pmf": [round(v, 12) for v in pmf], "inputs": inputs, "prior": priors, "k": ks,
           "inputs_known_through": through, "fitted_through": through,
           "conditional_on": "every scoped map played" if scoped else "participation"}
    # Binds the inputs AND the exact quote shown (event, start, offered sides with prices / multipliers, source revision,
    # variant, freshness): a changed quote or a distinct market is never deduplicated into another forecast.
    out["inputs_hash"] = _digest({"inputs": inputs, "prior": priors, "version": VERSION, "artifact": ARTIFACT_SHA256,
                                  "offer": [sport, offer.get("platform"), str(offer.get("offer_id")), stat, scope, line,
                                            identity["event_id"], pid, offer.get("start")],
                                  "quote_hash": quote_hash, "mode": mode})
    return out


# ---------------------------------------------------------------- reading history as of the forecast time

_POP_CACHE: "OrderedDict[tuple, list]" = OrderedDict()


def forecast_from_history(root, offer, identity, *, forecast_at, title_id=None, mode="observed"):
    sport = offer.get("sport")
    if sport not in NEW_SPORTS:
        return forecast(offer, identity, [], [], forecast_at=forecast_at, title_id=title_id, mode=mode)
    path = Path(root) / sport / "history.db"
    rows = []
    if identity and identity.get("resolved") and str(identity.get("player_id", "")).startswith(sport + ":"):
        if mode == "observed":
            rows = store.history(path, sport, identity["player_id"], 500, as_of=forecast_at)
        else:
            rows = store.history(path, sport, identity["player_id"], 500)      # filtered by start in forecast()
    try:
        stamp = (str(path), path.stat().st_mtime_ns, instant(forecast_at).isoformat(), mode)
    except OSError:
        stamp = None
    if stamp is not None and stamp in _POP_CACHE:
        pop, memo = _POP_CACHE[stamp]
        _POP_CACHE.move_to_end(stamp)
    else:
        pop, memo = population_rows(path, sport, forecast_at, mode=mode), {}
        if stamp is not None:
            _POP_CACHE[stamp] = (pop, memo)
            while len(_POP_CACHE) > 2:
                _POP_CACHE.popitem(last=False)
    return forecast(offer, identity, rows, pop, forecast_at=forecast_at, title_id=title_id, mode=mode, cache=memo)


# ---------------------------------------------------------------- prospective receipts (append-only, shadow)

DB_NAME = "forecast-receipts.db"


def _connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=5)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY, version TEXT NOT NULL, sport TEXT NOT NULL,"
                " platform TEXT, offer_id TEXT, event_id TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL,"
                " forecast_at TEXT NOT NULL, start TEXT NOT NULL, inputs_hash TEXT, status TEXT NOT NULL, payload TEXT NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS forecast_offer ON forecasts(sport, platform, offer_id, forecast_at)")
    con.execute("CREATE TRIGGER IF NOT EXISTS forecasts_no_update BEFORE UPDATE ON forecasts"
                " BEGIN SELECT RAISE(ABORT, 'forecast receipts are append-only'); END")
    con.execute("CREATE TRIGGER IF NOT EXISTS forecasts_no_delete BEFORE DELETE ON forecasts"
                " BEGIN SELECT RAISE(ABORT, 'forecast receipts are append-only'); END")
    return con


def capture(path, result, *, captured_at):
    """Append one prospective receipt. Refuses replay output, a forecast made at / after the start, a capture written
    after the start, or a forecast time after the capture time. -> 'inserted' | 'duplicate'."""
    if result.get("version") != VERSION or result.get("availability_mode") != "observed" \
            or result.get("evidence") != "prospective" or result.get("artifact_sha256") != ARTIFACT_SHA256:
        raise ValueError("only strict as-of forecasts of this exact version and artifact are captured")
    if result.get("status") == "ok" and (result.get("quote") or {}).get("fresh") is not True:
        raise ValueError("an ok forecast needs a fresh quote")
    made, start, written = instant(result["forecast_at"]), instant(result["start_at"]), instant(captured_at)
    if not made <= written < start:
        raise ValueError("forecast receipts are prospective only")
    body = {**result, "captured_at": written.isoformat(), "member_visible": False}
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    # No forecast time in the id: an unchanged forecast (same inputs, same line) is stored once - the FIRST capture wins,
    # so a re-run every cycle cannot grow the store. A new input, line or status is a new receipt.
    # Complete identity even when inputs_hash is None (refused forecasts): sport, platform, offer, resolved event and player,
    # stat, period, line, the exact quote shown, and the refusal itself.
    if not result.get("quote_hash"):
        raise ValueError("forecast receipt needs the quote it was made for")
    rid = "nsf-" + _digest([VERSION, result["artifact_sha256"], result["sport"], result["platform"], result["offer_id"],
                            result["event_id"], result["player_id"], result["market"], result["period"], result["line"],
                            result["quote_hash"], result.get("inputs_hash"), result["status"], result.get("detail"),
                            result.get("usable_games")])[:32]
    with closing(_connect(path)) as con, con:
        n = con.execute("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (rid, VERSION, result["sport"], result["platform"], result["offer_id"], result["event_id"],
                         result["player_id"], result["market"], result["period"], result["line"], result["forecast_at"],
                         result["start_at"], result.get("inputs_hash"), result["status"], payload)).rowcount
    return "inserted" if n else "duplicate"


def default_path():
    from ..config import DATA_DIR
    return DATA_DIR / "new_sports" / DB_NAME
