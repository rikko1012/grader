"""ns-stats-1: exact forecast forms for new-sport stats that ns-base-3 (forecast.py) refuses. Shadow + "Model estimate" only.

Why a sibling module: forecast.py's ARTIFACT_SHA256 hashes its own source text and tables (UNSUPPORTED, MISSING_EXPOSURE,
research.MARKETS). Editing it would move every ns-base-3 receipt to "other_model". This module leaves forecast.py, its
artifact and its receipts untouched and records its own VERSION / ARTIFACT_SHA256 in every receipt it writes.

Switch: SCOUT_NEWSPORTS_STATS_ESTIMATES (default OFF). OFF, nothing calls this module (shadow.py and member.py behave exactly
as before). ON, shadow.py forecasts the stats in FORMS with this module and member.py joins these receipts as "Model
estimate". Letters / stakes never come from here: gradecore.new_sports_policy authorises only NS-REL-3's model version
(ns-base-3), so every ns-stats-1 row is withheld (no letter, no stake, no slip leg).

Covered (FORMS), each with the frozen form below; exposure x rate shrunk toward the population group as in ns-base-3:
  cfb pass_yds        pass attempts -> yards per attempt; gamma-Poisson (negative binomial) count of yards
  cfb rush_yds        rush attempts -> yards per attempt; same form
  cfb pass_rush_yds   pass_att + rush_att -> the SUMMED series' own rate (pra precedent: the exact sum of both recorded
                      components is the series; no convolution, so no independence assumption)
  cfb field_goals     per game (attempts are not stored) -> count, negative binomial / Poisson
  cfb extra_points    per game -> count, negative binomial / Poisson
  nhl plus_minus      TOI minutes -> Skellam (on-ice goals for minus against): mean per minute shrunk to the role group,
                      variance per minute fitted on the group's within-player residuals; lambda+- = e (v +- mu) / 2
  nhl penalty_minutes TOI minutes -> hurdle: P(any PIM) = e x per-minute rate (shrunk), and given any, the group's exact
                      empirical positive-PIM values (2, 4, 5, 7, 10, ...): never a Poisson on minutes
Yards and plus/minus are SIGNED: the target is the exact recorded value (negative values kept, never clipped or dropped);
pmfs carry `pmf_offset` (the value of pmf[0]); at_line is forecast.at_line on the shifted line (push only on whole lines,
over = 1 - under - push). A negative-binomial form needs a positive mean (refused otherwise) and a line >= 0.

Excluded (EXCLUDED, with the reason recorded in the artifact): rec, rec_yds, rush_rec_yds (a 0-catch game has no receiving
row in the stored box, so the history is conditional on >= 1 catch while the platforms settle 0 catches as 0; measured >= 7.1%
of receiver games and 47.6% of RB games lack the group), longest_* (no per-play data stored), kicking_points (3 x FG + XP:
lumpy in steps of 3 and FG / XP are not independent), and everything else forecast.py refuses that is not listed above.

Gates: every gate of ns-base-3 (market, period, start, prospective, quote age / freshness, identity proof, population sport)
runs first by calling forecast.forecast itself; only its 'distribution_unsupported' / 'missing_exposure' answer for a stat
in FORMS proceeds here. Missing is never zero (a game counts only when every component and every exposure field is
recorded). Thin history -> 'insufficient_history'; thin population -> 'insufficient_population'.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from collections import Counter
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from . import forecast, store
from .catalog import NEW_SPORTS
from .history import number
from .research import MARKETS
from .settle import instant

VERSION = "ns-stats-1"
SWITCH = "SCOUT_NEWSPORTS_STATS_ESTIMATES"
BASE_REFUSALS = ("distribution_unsupported", "missing_exposure")   # ns-base-3's answer for every stat in FORMS
# sport -> stat -> (form, exposure fields summed (() = one game), exposure unit name)
FORMS = {
    "cfb": {"pass_yds": ("negbin", ("pass_att",), "pass_att"),
            "rush_yds": ("negbin", ("rush_att",), "rush_att"),
            "pass_rush_yds": ("negbin", ("pass_att", "rush_att"), "pass_att+rush_att"),
            "field_goals": ("negbin", (), "game"),
            "extra_points": ("negbin", (), "game")},
    "nhl": {"plus_minus": ("skellam", ("minutes",), "minutes"),
            "penalty_minutes": ("hurdle", ("minutes",), "minutes")},
}
# prior strength in exposure units (ns-base-3's K where the unit is the same; the summed-attempt unit is new)
K = {"pass_att": forecast.K["pass_att"], "rush_att": forecast.K["rush_att"], "pass_att+rush_att": 60.0,
     "game": forecast.K["game"], "minutes": forecast.K["minutes"]}
EXCLUDED = {
    "cfb": {"rec": "0-catch games are not stored (no receiving row); history conditional on >= 1 catch",
            "rec_yds": "0-catch games are not stored (no receiving row); history conditional on >= 1 catch",
            "rush_rec_yds": "47.6% of RB games have no receiving row; the summed series is not recorded on them",
            "longest_rush": "no per-play data stored", "longest_reception": "no per-play data stored",
            "longest_completion": "no per-play data stored",
            "kicking_points": "3 x FG + XP: lumpy total, FG and XP not independent"},
}
SKELLAM_SD = 12                                   # Skellam support: each Poisson leg to mean + 12 sd + 20
NB_TAIL, NB_MAX_BINS = 1e-9, 1 << 15               # negbin support: doubled until all but NB_TAIL is held

_ART = {"version": VERSION, "base_artifact_sha256": forecast.ARTIFACT_SHA256, "switch": SWITCH,
        "forms": {s: {m: [f, list(e), u] for m, (f, e, u) in sorted(v.items())} for s, v in sorted(FORMS.items())},
        "k": K, "excluded": EXCLUDED, "base_refusals": list(BASE_REFUSALS), "skellam_sd": SKELLAM_SD,
        "nb_tail": NB_TAIL, "nb_max_bins": NB_MAX_BINS,
        "source_sha256": hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()}
ARTIFACT_SHA256 = hashlib.sha256(json.dumps(_ART, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enabled(env=None):
    env = os.environ if env is None else env
    return (env.get(SWITCH) or "").strip() == "1"


def covers(sport, stat):
    return stat in FORMS.get(sport, {})


# ---------------------------------------------------------------- exact values (pure)

def usable(sport, stat, row):
    """(target, exposure) when every component and every exposure field is recorded and exposure > 0, else None.
    Signed targets stay signed; nothing is ever zero-filled."""
    form, fields, _ = FORMS[sport][stat]
    st = row.get("stats") or {}
    vals = [number(st.get(p)) for p in MARKETS[sport][stat]]
    if any(v is None for v in vals):
        return None
    y = sum(vals)
    if fields:
        ex = [number(st.get(f)) for f in fields]
        if any(v is None for v in ex):
            return None
        e = sum(ex)
    else:
        e = 1.0
    if e <= 0 or (form == "hurdle" and y < 0):
        return None
    return y, e


# ---------------------------------------------------------------- forms (pure)

def poisson(lam, n_max):
    return forecast._poisson(lam, n_max)


def skellam_pmf(lam_plus, lam_minus):
    """(offset, pmf) of X - Y, X ~ Poisson(lam_plus), Y ~ Poisson(lam_minus) independent."""
    def n(lam):
        return int(math.ceil(lam + SKELLAM_SD * math.sqrt(max(lam, 1.0)) + forecast.SUPPORT_PAD))
    a, b = poisson(lam_plus, n(lam_plus)), poisson(lam_minus, n(lam_minus))
    pmf = forecast.convolve(a, list(reversed(b)))
    return -(len(b) - 1), pmf


def negbin_mix(rate, exposures, disp):
    """forecast.per_unit_pmf('count', ...) with its support doubled until the mixture holds all but NB_TAIL (a small mean
    with a large dispersion - e.g. a QB's rushing yards - is too skewed for mean + 12 sd). None when NB_MAX_BINS is not
    enough."""
    hi = rate * max(exposures)
    n_max = forecast._support(hi, hi * max(disp, 1.0))
    while True:
        mixed = [0.0] * (n_max + 1)
        for e in exposures:
            part = forecast._negbin(e * rate, disp, n_max) if disp > 1.0 + 1e-9 else forecast._poisson(e * rate, n_max)
            for i, v in enumerate(part):
                mixed[i] += v / len(exposures)
        if sum(mixed) >= 1.0 - NB_TAIL:
            return mixed
        if n_max >= NB_MAX_BINS:
            return None
        n_max = min(2 * n_max, NB_MAX_BINS)


def mix(parts):
    """Equal-weight mixture of (offset, pmf) parts -> (offset, pmf)."""
    lo = min(o for o, _ in parts)
    hi = max(o + len(p) for o, p in parts)
    out = [0.0] * (hi - lo)
    for o, p in parts:
        for i, v in enumerate(p):
            out[o - lo + i] += v / len(parts)
    return lo, out


def at_line(offset, pmf, line):
    """forecast.at_line on the shifted line: pmf[i] is the value offset + i."""
    return forecast.at_line(pmf, line - offset)


def trim(offset, pmf):
    """Signed forms (offset < 0): drop leading bins holding under TAIL / 2 in total. Then the right tail exactly as
    forecast.trim. A pmf starting at 0 is never cut on the left."""
    total, first = 0.0, 0
    for i, v in enumerate(pmf):
        if total + v >= forecast.TAIL / 2:
            first = i
            break
        total += v
    if offset >= 0:
        first = 0
    kept = forecast.trim(pmf[first:])
    return offset + first, kept


# ---------------------------------------------------------------- population prior (as of; rows already filtered)

def prior(population, sport, stat, group):
    form = FORMS[sport][stat][0]
    per_player = {}
    for r in population:
        if r.get("sport") != sport or not forecast.scope_ok(sport, r):
            continue
        if forecast.prior_group(sport, stat, r) != group:
            continue
        u = usable(sport, stat, r)
        if u is None:
            continue
        per_player.setdefault(r["player_id"], []).append((u, r))
    rows = [u for v in per_player.values() for u, _ in v]
    if len(rows) < forecast.MIN_POP_ROWS or len(per_player) < forecast.MIN_POP_PLAYERS:
        return None
    sy, se = sum(y for y, _ in rows), sum(e for _, e in rows)
    out = {"group": list(group), "rows": len(rows), "players": len(per_player), "form": form}
    if form == "hurdle":
        pos = Counter(y for y, _ in rows if y > 0)
        npos = sum(pos.values())
        if npos == 0:
            return None
        out["rate"] = npos / se                                         # games with any PIM per minute
        out["severity"] = [[v, pos[v] / npos] for v in sorted(pos)]     # exact positive values, empirical shares
        out["dispersion"] = None
    else:
        out["rate"] = sy / se
        # within-player residuals (players with >= DISPERSION_MIN_GAMES games), as forecast.prior: negbin -> variance /
        # mean over positive player means; skellam -> residual variance per exposure unit (signed series)
        num = den = res = res_e = 0.0
        for games in per_player.values():
            if len(games) < forecast.DISPERSION_MIN_GAMES:
                continue
            py, pe = sum(y for (y, _), _ in games), sum(e for (_, e), _ in games)
            rp = py / pe
            for (y, e), _ in games:
                m = e * rp
                res += (y - m) ** 2
                res_e += e
                if m > 0:
                    num += (y - m) ** 2
                    den += m
        if form == "negbin":
            out["dispersion"] = max(1.0, num / den) if den > 0 else 1.0
        else:
            if res_e <= 0:
                return None
            out["variance_rate"] = res / res_e
            out["dispersion"] = None
    known = [r["known_at"] for v in per_player.values() for _, r in v]
    starts = [r["start"] for v in per_player.values() for _, r in v]
    refs = sorted((str(r["player_id"]), str(r["event_id"]), str(r.get("scope")), str(r.get("_revision")))
                  for v in per_player.values() for _, r in v)
    h = hashlib.sha256()
    for ref in refs:
        h.update(json.dumps(ref, separators=(",", ":")).encode() + b"\n")
    out.update({"known_through": max(known, key=instant), "first_start": min(starts, key=instant),
                "last_start": max(starts, key=instant),
                "population_fingerprint": {"sha256": h.hexdigest(), "count": len(refs),
                                           "key": ["player_id", "event_id", "scope", "revision"],
                                           "unrevisioned": sum(1 for x in refs if x[3] == "None"),
                                           "refs": [list(x) for x in refs[:forecast.POP_REF_CAP]]}})
    return out


# ---------------------------------------------------------------- the forecast (pure)

def _stamp(res):
    """A base (ns-base-3) result re-stamped as this model's: same gates and fields, this version / artifact."""
    return {**res, "version": VERSION, "artifact_sha256": ARTIFACT_SHA256}


def forecast_one(offer, identity, player_rows, population, *, forecast_at, mode="observed", cache=None):
    """One offered line of a stat in FORMS -> forecast dict (the ns-base-3 receipt shape plus pmf_offset)."""
    cache = {} if cache is None else cache
    sport, stat = offer.get("sport"), offer.get("stat")
    base = forecast.forecast(offer, identity, player_rows, population, forecast_at=forecast_at, mode=mode, cache=cache)
    if not covers(sport, stat) or base["status"] not in BASE_REFUSALS or base.get("detail") is not None:
        return _stamp(base)
    form, fields, unit = FORMS[sport][stat]
    at = instant(forecast_at)
    line = number(offer.get("line"))
    pid = identity["player_id"]
    base = {k: v for k, v in base.items() if k not in ("status", "detail")}

    def refuse(status, **kw):
        return _stamp({**base, "status": status, "projection": None, "outcome_probs": None, "pmf": None, **kw})

    def available(r):
        if r.get("sport") != sport or r.get("player_id") != pid or instant(r["start"]) >= at:
            return False
        if mode == "replay_event_start":
            return instant(r["start"]) + timedelta(hours=forecast.REPLAY_LAG_H) <= at
        return instant(r["known_at"]) <= at

    mine = sorted((r for r in player_rows if available(r) and forecast.scope_ok(sport, r)),
                  key=lambda r: instant(r["start"]), reverse=True)
    if mine and fields and all(any(number((g.get("stats") or {}).get(f)) is None for f in fields) for g in mine):
        return refuse("missing_exposure", detail="+".join(fields))
    use = [(g, u) for g in mine for u in [usable(sport, stat, g)] if u is not None]
    if len(use) < forecast.MIN_GAMES:
        return refuse("insufficient_history", usable_games=len(use), min_games=forecast.MIN_GAMES)
    group = forecast.prior_group(sport, stat, use[0][0])
    priors = cache.setdefault("ns_stats_priors", {})
    key = (sport, stat, group)
    if key not in priors:
        priors[key] = prior(cache["pop"], sport, stat, group)
    pr = None if priors[key] is None else json.loads(json.dumps(priors[key]))
    if pr is None:
        return refuse("insufficient_population")
    rate_games = use[:forecast.RATE_WINDOW]
    k = K[unit]
    exposures = [u[1] for _, u in use[:forecast.EXPOSURE_WINDOW]]
    if form == "hurdle":
        sy = sum(1.0 for _, u in rate_games if u[0] > 0)
    else:
        sy = sum(u[0] for _, u in rate_games)
    se = sum(u[1] for _, u in rate_games)
    rate = (sy + k * pr["rate"]) / (se + k)
    if form == "negbin":
        if rate <= 0:
            return refuse("distribution_unsupported", detail="non-positive mean")
        if line < 0:
            return refuse("distribution_unsupported", detail="negative line on a non-negative form")
        offset, pmf = 0, negbin_mix(rate, exposures, pr["dispersion"])
        if pmf is None:
            return refuse("distribution_unsupported", detail="support too wide")
    elif form == "skellam":
        v = pr["variance_rate"]
        if not v > abs(rate):
            return refuse("distribution_unsupported", detail="variance not above the mean")
        offset, pmf = mix([skellam_pmf(e * (v + rate) / 2, e * (v - rate) / 2) for e in exposures])
    else:                                                               # hurdle
        if max(exposures) * rate > 1:
            return refuse("distribution_unsupported", detail="any-PIM chance above 1")
        if any(v != int(v) for v, _ in pr["severity"]):
            return refuse("distribution_unsupported", detail="non-integer recorded value")
        top = int(max(v for v, _ in pr["severity"]))
        parts = []
        for e in exposures:
            p = [0.0] * (top + 1)
            p[0] = 1.0 - e * rate
            for val, share in pr["severity"]:
                p[int(val)] += e * rate * share
            parts.append((0, p))
        offset, pmf = mix(parts)
    offset, pmf = trim(offset, pmf)
    probs = at_line(offset, pmf, line)
    projection = sum((offset + i) * p for i, p in enumerate(pmf))
    inputs = [{"event_id": g["event_id"], "scope": g["scope"], "start": g["start"], "known_at": g["known_at"],
               "observed_at": g.get("observed_at"), "revision": g.get("_revision"), "value": u[0], "exposure": u[1],
               "used_for": ["rate"] + (["exposure"] if i < forecast.EXPOSURE_WINDOW else []), "mode": None}
              for i, (g, u) in enumerate(rate_games)]
    priors_out = [{**pr, "mode": None, "exposure_field": unit, "distribution": form,
                   "raw_rate": sy / se, "shrunk_rate": rate, "player_exposure_total": se}]
    known = [i["known_at"] for i in inputs] + [pr["known_through"]]
    through = max(known, key=instant)
    if mode == "observed" and instant(through) > at:
        raise AssertionError("future input leakage")
    out = {**base, "version": VERSION, "artifact_sha256": ARTIFACT_SHA256, "status": "ok", "projection": projection,
           "outcome_probs": probs, "pmf": [round(x, 12) for x in pmf], "pmf_offset": offset, "inputs": inputs,
           "prior": priors_out, "k": [{"mode": None, "k": k, "units": unit, "weight_on_prior": k / (se + k)}],
           "inputs_known_through": through, "fitted_through": through, "form": form,
           "conditional_on": "participation; every component and exposure field recorded in the final box"}
    out["inputs_hash"] = forecast._digest({"inputs": inputs, "prior": priors_out, "version": VERSION,
                                           "artifact": ARTIFACT_SHA256,
                                           "offer": [sport, offer.get("platform"), str(offer.get("offer_id")), stat,
                                                     offer.get("scope"), line, identity["event_id"], pid,
                                                     offer.get("start")],
                                           "quote_hash": base["quote_hash"], "mode": mode})
    return out


def forecast_from_history(root, offer, identity, *, forecast_at, title_id=None, mode="observed"):
    """As forecast.forecast_from_history; shares forecast._POP_CACHE so one population is loaded per sport and time."""
    sport = offer.get("sport")
    if sport not in NEW_SPORTS:
        return _stamp(forecast.forecast(offer, identity, [], [], forecast_at=forecast_at, mode=mode))
    path = Path(root) / sport / "history.db"
    rows = []
    if identity and identity.get("resolved") and str(identity.get("player_id", "")).startswith(sport + ":"):
        if mode == "observed":
            rows = store.history(path, sport, identity["player_id"], 500, as_of=forecast_at)
        else:
            rows = store.history(path, sport, identity["player_id"], 500)
    try:
        stamp = (str(path), path.stat().st_mtime_ns, instant(forecast_at).isoformat(), mode)
    except OSError:
        stamp = None
    if stamp is not None and stamp in forecast._POP_CACHE:
        pop, memo = forecast._POP_CACHE[stamp]
        forecast._POP_CACHE.move_to_end(stamp)
    else:
        pop, memo = forecast.population_rows(path, sport, forecast_at, mode=mode), {}
        if stamp is not None:
            forecast._POP_CACHE[stamp] = (pop, memo)
            while len(forecast._POP_CACHE) > 2:
                forecast._POP_CACHE.popitem(last=False)
    return forecast_one(offer, identity, rows, pop, forecast_at=forecast_at, mode=mode, cache=memo)


# ---------------------------------------------------------------- prospective receipts (same table, own version)

def capture(path, result, *, captured_at):
    """forecast.capture's rules for this model's receipts (same append-only forecasts table). -> 'inserted' | 'duplicate'."""
    if result.get("version") != VERSION or result.get("availability_mode") != "observed" \
            or result.get("evidence") != "prospective" or result.get("artifact_sha256") != ARTIFACT_SHA256:
        raise ValueError("only strict as-of forecasts of this exact version and artifact are captured")
    if result.get("status") == "ok" and (result.get("quote") or {}).get("fresh") is not True:
        raise ValueError("an ok forecast needs a fresh quote")
    made, start, written = instant(result["forecast_at"]), instant(result["start_at"]), instant(captured_at)
    if not made <= written < start:
        raise ValueError("forecast receipts are prospective only")
    if not result.get("quote_hash"):
        raise ValueError("forecast receipt needs the quote it was made for")
    body = {**result, "captured_at": written.isoformat(), "member_visible": False}
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    rid = "nss-" + forecast._digest([VERSION, result["artifact_sha256"], result["sport"], result["platform"],
                                     result["offer_id"], result["event_id"], result["player_id"], result["market"],
                                     result["period"], result["line"], result["quote_hash"], result.get("inputs_hash"),
                                     result["status"], result.get("detail"), result.get("usable_games")])[:32]
    with closing(forecast._connect(path)) as con, con:
        n = con.execute("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (rid, VERSION, result["sport"], result["platform"], result["offer_id"], result["event_id"],
                         result["player_id"], result["market"], result["period"], result["line"], result["forecast_at"],
                         result["start_at"], result.get("inputs_hash"), result["status"], payload)).rowcount
    return "inserted" if n else "duplicate"
