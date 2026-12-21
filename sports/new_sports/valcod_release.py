"""valcod-release-1220: the NS-REL-3 release evaluator for Valorant and CoD, and the VAL_GRADES / COD_GRADES letter switches.

Until now nothing in the repo produced an NS-REL-3 artifact (schema ns-release-eval-1), so gradecore.new_sports_policy could
never authorise a single new-sport letter however the forward record looked. This module is that missing producer, for the
two esports titles only, and it changes no rule of the frozen protocol:

  evaluate()   one bounded pass in the shadow worker (sports/new_sports/shadow.py, tagged valcod-1220, every CYCLE_S):
               1. index: forecast receipts of valorant / cod (live store, read-only, rowid cursor, bounded pages) go through
                  gradecore.new_sports_protocol.select_captures one by one - version, artifact, forward window, wall clock,
                  quote freshness, lead time - and the latest capture per selection key is kept in a small private index
                  (valcod-release-v2.db) with only what scoring needs: probabilities, the receipt's own rate inputs reduced to
                  the protocol baseline values (one value per series = sum over the scoped maps, newest 20), the resolved
                  event and player, provider identities, start, exact inputs hash, offered sides and cohort. Chosen from
                  capture fields only, before any outcome is read.
               2. score: per cohort (sport, platform, variant, stat, scope) every selected capture is joined to the LATEST
                  settlement receipt of each offered side (live + sealed archive, one read snapshot). Decided = every offered side
                  agrees on one outcome; void / pending / rule_unverified / settlement_conflict / forecast_refused:<status> /
                  baseline_insufficient_history are counted and excluded, as the protocol lists them.
                  Pass metrics as NS-REL-3 defines them: 3-outcome Brier of the model and of the empirical-at-line-1
                  baseline (add-one over the outcomes possible at the line) per offer, the paired difference with an
                  event-clustered 95% bootstrap CI (gradecore.projection_study.interval, 2000 reps, seed 7); calibration of
                  the decided chance q = p_side / (p_over + p_under) for every offered side of every non-push decided offer,
                  pooled in the >= 57% region and per protocol bin, each with its event-clustered CI; Over and Under reported
                  separately. Reported only (no pass rule): log loss of model and baseline (outcomes at probability 0 counted),
                  projection MAE / bias of the model and of the baseline mean, and decided offers by settlement rule basis.
                  Thresholds 1-5 are evaluated; verdict eligible_for_owner_review only when all pass. Only a COMPLETE pass
                  (index current, settlements read, every cohort scored) is published; otherwise the summary says why.
               3. write: every cohort's look (<root>/valcod-release-v2-looks/<cohort>.json, digest = protocol.body_digest).
                  <root>/valcod-release-v2/ holds ONLY cohorts with STREAK_K (3) consecutive complete eligible looks, each >= 24 h
                  and >= 50 settled offers after the previous counted one (evaluator-side stability rule; the protocol is
                  unchanged). Rewritten on every complete passing look; a complete failing look resets the streak and removes
                  the file. A constant-size summary (valcod-release-v2-summary.json) is read by the sports ops route: per cohort
                  the counts, the threshold results, passing looks and what is still missing (settled offers / events).
                  Also reported, not gated: Brier difference on the offers settled with a registered assumption vs the rest.
  env_for()    VAL_GRADES / COD_GRADES (default "1"; "0" = rollback; SCOUT_VALCOD_RELEASE=0 also stops them): for a Valorant /
               CoD row whose cohort gate file is younger than STALE_S (6 h), the policy env names THIS cohort's own artifact, so gradecore.new_sports_policy re-derives it (every threshold, digest, protocol sha,
               cohort, model version and artifact sha) exactly as it would an owner-named artifact. A non-passing or missing
               artifact gives no letter: the switch can only ever authorise a cohort that passed NS-REL-3 on its own forward
               record. No other sport is touched; an owner-named SCOUT_NEWSPORTS_EVAL_ARTIFACT is used when this cohort
               has no eligible artifact. NOTE: the protocol's verdict reads "eligible_for_owner_review"; with the switch on,
               a released cohort shows letters without a separate owner review of the artifact (owner rule "no shadow -
               ship live", 2026-12-20). Member visibility of the sport still needs SCOUT_NEWSPORT_MEMBER_VALORANT /
               SCOUT_NEWSPORT_MEMBER_COD. Turning off the sport, worker, provider capture or its settlement rules with
               "0" withdraws letters on the affected rows, including previously built member snapshots.

Evidence class: prospective forward captures only (the protocol's rule); nothing replayed, nothing retrospective.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from gradecore import new_sports_protocol as protocol

TAG = "valcod-release-1220-v2"
ASSUMED = "registered_assumption"       # valcod_settle.ASSUMED (rule basis of the PrizePicks assumption)
SPORTS = ("valorant", "cod")
SWITCH = {"valorant": "VAL_GRADES", "cod": "COD_GRADES"}
# A new namespace is the migration. Never inherit a selection, cursor, passing streak, summary or authority from v1,
# which joined settlements by offer id and line alone. Reindex the original immutable live + sealed receipts.
INDEX = "valcod-release-v2.db"
SUMMARY = "valcod-release-v2-summary.json"
FOLDER = "valcod-release-v2"
LOOKS = "valcod-release-v2-looks"
SUMMARY_MAX = 256 * 1024
CYCLE_S = 1800
HELD_RETRY_S = 300                      # a held (incomplete) pass retries at most every 5 min, never on every shadow run
# Release stability (review 2026-12-20, evaluator-side only; the frozen protocol is unchanged). A cohort's artifact goes to
# the gate folder only after STREAK_K consecutive COMPLETE eligible looks, each at least STREAK_GAP_S after the previous
# counted one and with at least STREAK_NEW more settled offers. Any complete failing look resets the streak and withdraws
# the gate file. This limits letters from a lucky look among many 30-minute re-tests; it is not a formal correction for
# repeated looks.
STREAK_K = 3
STREAK_GAP_S = 24 * 3600
STREAK_NEW = 50
STALE_S = 6 * 3600                      # a gate file older than this authorises nothing (stalled / switched-off evaluator)
RELEASE_SWITCH = "SCOUT_VALCOD_RELEASE"
ROOT_ENV = "_SCOUT_VALCOD_ROOT"         # member.board passes its root to regate through env (no signature change)
PAGE = 400
BASELINE_N = 20
REPS, SEED = 2000, 7
_SAFE = re.compile(r"[^a-z0-9_.-]+")
_wall = time.time                       # wall clock (tests patch this; a supplied `now` marks the look supplied_clock)


# ---------------------------------------------------------------- switches + gate env

def grades_on(sport, env=None):
    """The sport's letter switch AND the evaluator switch (SCOUT_VALCOD_RELEASE=0 stops new looks, so it also stops letters)."""
    env = os.environ if env is None else env
    name = SWITCH.get(sport)
    return bool(name) and all(str(env.get(k, "1")).strip() == "1" for k in (name, RELEASE_SWITCH))


def _platform_on(platform, env=None):
    """An explicit pause of the upstream worker, app collector or settlement rule withdraws that authority."""
    from .valcod_settle import on
    env = os.environ if env is None else env
    if not on(platform, env):
        return False
    source = env.get("SCOUT_NEW_SPORTS_" + platform.upper(), env.get("SCOUT_NEW_SPORTS_HISTORY", "1"))
    return str(source).strip() == "1" and str(env.get("SCOUT_NEW_SPORTS_SHADOW", "1")).strip() == "1"


def _root(root, env):
    if root is not None:
        return Path(root)
    if env is not None and env.get(ROOT_ENV):
        return Path(env[ROOT_ENV])
    from .member import _default_root
    return Path(_default_root())


def _fresh(st, now=None):
    return 0 <= (_wall() if now is None else now) - st.st_mtime < STALE_S


def cohort_name(sport, platform, variant, stat, scope):
    parts = [str(x or "").lower() for x in (sport, platform, variant, stat, scope)]
    return ".".join(_SAFE.sub("_", p) for p in parts)


def artifact_path(root, sport, platform, variant, stat, scope):
    return Path(root) / FOLDER / (cohort_name(sport, platform, variant, stat, scope) + ".json")


def _authority(path, st, now):
    """Authority bound to the checked join and rules, with a fresh evaluation even if an old file was copied or touched.
    The shared gradecore gate separately re-derives the exact cohort, model, digest and every threshold."""
    from gradecore import new_sports_policy as nsp
    from .valcod_settle import OVERLAY_ID
    if not _fresh(st, now):
        return False
    doc = nsp.load(path)
    if not doc or doc.get("producer") != TAG or doc.get("settle_rules") != OVERLAY_ID:
        return False
    try:
        at = protocol._t(doc["evaluated_at"]).timestamp()
        checks = doc["passing_looks"]
        settled = doc["counts"]["settled_offers"]
        return (0 <= now - at < STALE_S and isinstance(checks, list) and len(checks) == STREAK_K
                and type(settled) is int
                and all(type(t) is int and type(n) is int and 0 < t <= at and protocol.MIN_SETTLED <= n <= settled
                        for t, n in checks)
                and all(t1 - t0 >= STREAK_GAP_S and n1 - n0 >= STREAK_NEW
                        for (t0, n0), (t1, n1) in zip(checks, checks[1:])))
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        return False


def env_for(root, sport, offer, env=None):
    """Select this cohort's release proof. Never accept an old automatic look as an owner-named evaluation."""
    from gradecore import new_sports_policy as nsp
    env = os.environ if env is None else env
    if sport not in SPORTS:
        return env
    art = (env.get(nsp.ARTIFACT_ENV) or "").strip()
    off = {**dict(env), nsp.ARTIFACT_ENV: ""} if art else env
    if not grades_on(sport, env) or not isinstance(offer, dict) or not _platform_on(offer.get("platform"), env):
        return off
    try:
        p = artifact_path(_root(root, env), sport, offer.get("platform"), offer.get("variant"), offer.get("stat"),
                          offer.get("scope"))
        try:
            st = p.stat()
        except FileNotFoundError:
            if art and str((nsp.load(art) or {}).get("producer", "")).startswith("valcod-release-"):
                return off
            return env
        if not _authority(p, st, _wall()):
            return off
        return {**dict(env), nsp.ARTIFACT_ENV: str(p)}
    except Exception:                                   # unavailable or malformed release data cannot grant a letter
        return off


_PRINTS = {}
PRINT_S = 5.0


def fingerprint(root, sport, env=None):
    """(name, mtime_ns, size) of this sport's FRESH cohort artifacts - part of member.board's cache key so a new, changed,
    withdrawn or expired (STALE_S) artifact re-gates the encoded board. Only an empty result may be cached. With any
    authority present, even the encoded board must notice immediately when evidence expires or is withdrawn."""
    if sport not in SPORTS or not grades_on(sport, env):
        return ()
    root = _root(root, env)
    directory = Path(root) / FOLDER
    k = (str(root), sport)
    out = []
    try:
        stamp = directory.stat().st_mtime_ns
        hit = _PRINTS.get(k)
        if hit is not None and stamp == hit[1] and time.monotonic() - hit[0] < PRINT_S:
            return ()
        found = False
        with os.scandir(directory) as it:
            for e in it:
                if e.name.startswith(sport + ".") and e.name.endswith(".json"):
                    found = True
                    st = e.stat()
                    if _authority(e.path, st, _wall()):
                        out.append((e.name, st.st_mtime_ns, st.st_size))
        if not found:
            _PRINTS[k] = (time.monotonic(), stamp)
    except OSError:
        pass
    return tuple(sorted(out))


def board_env(root, sport, env):
    """member.board: env carrying the board's root for regate's per-cohort artifact lookup (Valorant / CoD only)."""
    if sport not in SPORTS or not grades_on(sport, env):
        return env
    return {**dict(env), ROOT_ENV: str(root)}


def board_key(root, sport, env):
    """member.board: extra cache-key element (a tuple to append)."""
    if sport not in SPORTS:
        return ()
    return (grades_on(sport, env), _platform_on("prizepicks", env), _platform_on("underdog", env),
            fingerprint(root, sport, env))


# ---------------------------------------------------------------- pure scoring helpers

def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def baseline_values(receipt):
    """The protocol baseline sample: the receipt's own inputs with 'rate' in used_for; esports = one value per series, the sum
    over the scoped map positions, only series where every scoped position is present; newest first, at most 20."""
    from .settle import positions
    try:
        scoped = positions(receipt.get("period"))
    except ValueError:
        return []
    rows = [i for i in (receipt.get("inputs") or []) if isinstance(i, dict) and "rate" in (i.get("used_for") or ())
            and _num(i.get("value"))]
    out = []
    if scoped is None:
        seen = set()
        for i in rows:
            if i.get("event_id") not in seen:
                seen.add(i.get("event_id"))
                out.append((str(i.get("start") or ""), float(i["value"])))
    else:
        by = defaultdict(dict)
        for i in rows:
            m = re.fullmatch(r"map(\d)", str(i.get("scope") or ""))
            if m:
                by[i.get("event_id")].setdefault(int(m[1]), i)
        for maps in by.values():
            if all(p in maps for p in scoped):
                out.append((str(maps[scoped[0]].get("start") or ""), float(sum(maps[p]["value"] for p in scoped))))
    out.sort(key=lambda t: t[0], reverse=True)
    return [v for _, v in out[:BASELINE_N]]


def baseline_probs(values, line):
    """empirical-at-line-1: add-one over the outcomes possible at the line (push only on a whole line). None under 5 values."""
    if len(values) < 5 or not _num(line):
        return None
    whole = float(line).is_integer()
    m = 3 if whole else 2
    n = len(values)
    over = (sum(v > line for v in values) + 1) / (n + m)
    under = (sum(v < line for v in values) + 1) / (n + m)
    push = (sum(v == line for v in values) + 1) / (n + m) if whole else 0.0
    return {"over": over, "under": under, "push": push}


def brier(p, outcome):
    return sum((p[k] - (1.0 if k == outcome else 0.0)) ** 2 for k in ("over", "under", "push"))


def log_loss(p, outcome):
    """Natural log loss; None when the observed outcome had probability 0 (reported as a count, never skipped silently)."""
    v = p.get(outcome) or 0.0
    return -math.log(v) if v > 0 else None


def _interval(values, events):
    from gradecore.projection_study import interval
    return interval(values, events, reps=REPS, seed=SEED)


def score_cohort(cohort, items, now_source="wall_clock"):
    """items: [{'event', 'sides', 'probs', 'baseline', 'status', 'outcome', 'reason'}] (one per selected capture, the outcome
    already joined). -> the NS-REL-3 artifact body (no digest)."""
    excl = Counter()
    decided = []
    for it in items:
        if it["status"] != "ok":
            excl["forecast_refused:" + str(it["status"])] += 1
            continue
        st = it.get("settled")
        if st != "decided":
            excl[st or "pending"] += 1
            continue
        if it.get("baseline") is None:
            excl["baseline_insufficient_history"] += 1
            continue
        decided.append(it)
    events = sorted({it["event"] for it in decided})
    ll = {"model": [log_loss(it["probs"], it["outcome"]) for it in decided],
          "baseline": [log_loss(it["baseline"], it["outcome"]) for it in decided]}
    proj = {}
    for who, key in (("model", "projection"), ("baseline", "baseline_projection")):
        errs = [it[key] - it["value"] for it in decided if _num(it.get(key)) and _num(it.get("value"))]
        proj[who] = {"n": len(errs), "mae": sum(abs(e) for e in errs) / len(errs) if errs else None,
                     "bias": sum(errs) / len(errs) if errs else None}
    bases = Counter(b for it in decided for b in (it.get("bases") or ["none"]))
    deltas = [brier(it["probs"], it["outcome"]) - brier(it["baseline"], it["outcome"]) for it in decided]
    ev = [it["event"] for it in decided]
    bd = _interval(deltas, ev) if deltas else {"mean": None, "ci95": None}
    rows = []                                           # (q, hit, event, side)
    for it in decided:
        if it["outcome"] == "push":
            continue
        p = it["probs"]
        d = p["over"] + p["under"]
        if d <= 0:
            continue
        for side in it["sides"]:
            q = p[side] / d
            rows.append((q, 1.0 if it["outcome"] == side else 0.0, it["event"], side))

    def cal(sel):
        if not sel:
            return {"n": 0, "mean_q": None, "observed": None, "gap": None, "ci95": None}
        n = len(sel)
        mq = sum(r[0] for r in sel) / n
        ob = sum(r[1] for r in sel) / n
        ci = _interval([r[1] - r[0] for r in sel], [r[2] for r in sel])
        return {"n": n, "mean_q": mq, "observed": ob, "gap": ob - mq, "ci95": ci["ci95"]}

    region = [r for r in rows if r[0] >= protocol.CAL_REGION]
    bins = []
    for lo, hi in protocol.CAL_BINS:
        sel = [r for r in region if lo <= r[0] < hi or (hi == 1.0 and r[0] == 1.0)]
        bins.append({"low": lo, "high": hi, **cal(sel)})
    pooled = cal(region)
    # reported only (no pass rule): Brier difference on the offers an assumed rule helped settle vs the rest. Not a gate:
    # for PrizePicks the no-assumption subset is the no-map-3 / no-overtime sample, biased by construction.
    by_basis = {}
    for label, sel in (("registered_assumption", [it for it in decided if ASSUMED in (it.get("bases") or ())]),
                       ("no_assumption", [it for it in decided if ASSUMED not in (it.get("bases") or ())])):
        dd = [brier(it["probs"], it["outcome"]) - brier(it["baseline"], it["outcome"]) for it in sel]
        ci = _interval(dd, [it["event"] for it in sel]) if dd else {"mean": None, "ci95": None}
        by_basis[label] = {"n": len(sel), "events": len({it["event"] for it in sel}), "brier_delta_mean": ci["mean"],
                           "brier_delta_ci95": ci["ci95"]}
    sides = {}
    for s in ("over", "under"):
        mine = [it for it in decided if s in it["sides"]]
        sr = [r for r in rows if r[3] == s]
        sides[s] = {"offers": len(mine), "wins": sum(1 for r in sr if r[1] == 1.0), "decided_non_push": len(sr),
                    "brier_delta_mean": (sum(brier(it["probs"], it["outcome"]) - brier(it["baseline"], it["outcome"])
                                             for it in mine) / len(mine)) if mine else None,
                    "calibration_region": cal([r for r in sr if r[0] >= protocol.CAL_REGION])}
    cal_ok = (pooled["n"] >= protocol.CAL_MIN_REGION and pooled["gap"] is not None and abs(pooled["gap"]) <= protocol.CAL_TOL
              and all(b["n"] < protocol.CAL_MIN_BIN or (b["gap"] is not None and abs(b["gap"]) <= protocol.CAL_TOL
                                                       and b["ci95"] is not None and b["ci95"][0] <= protocol.CAL_TOL
                                                       and b["ci95"][1] >= -protocol.CAL_TOL) for b in bins))
    thresholds = [
        {"id": 1, "rule": "settled_offers >= 300", "value": len(decided), "pass": len(decided) >= protocol.MIN_SETTLED},
        {"id": 2, "rule": "events >= 60", "value": len(events), "pass": len(events) >= protocol.MIN_EVENTS},
        {"id": 3, "rule": "Brier difference CI upper < 0", "value": bd["ci95"],
         "pass": bool(bd["ci95"]) and bd["ci95"][1] < 0},
        {"id": 4, "rule": "calibration >= 57% within 5 points", "value": pooled["gap"], "pass": bool(cal_ok)},
        {"id": 5, "rule": "over and under reported separately", "value": sorted(sides), "pass": True},
    ]
    ok = all(t["pass"] for t in thresholds)
    return {"schema": protocol.ARTIFACT_SCHEMA, "protocol": protocol.PROTOCOL, "protocol_sha256": protocol.PROTOCOL_SHA256,
            "producer": TAG, "now_source": now_source, "kind": "look",
            "verdict": protocol.ELIGIBLE if ok else "not_eligible",
            "cohort": {**cohort, "model_version": protocol.MODEL_VERSION,
                       "model_artifact_sha256": protocol.MODEL_ARTIFACT_SHA256},
            "counts": {"selected": len(items), "settled_offers": len(decided), "events": len(events),
                       "exclusions": dict(sorted(excl.items())),
                       # decided offers by the basis of the settlement rules they used (registered_assumption = PrizePicks
                       # scoped-maps / overtime assumption, valcod_settle) - countable separately, as the receipts record it
                       "settled_by_rule_basis": dict(sorted(bases.items()))},
            "metrics": {"brier_delta": {"mean": bd["mean"], "ci95": bd["ci95"], "reps": REPS, "seed": SEED},
                        "log_loss": {who: {"mean": (sum(v for v in vals if v is not None) / len(vals))
                                           if vals and all(v is not None for v in vals) else None,
                                           "zero_probability_outcomes": sum(v is None for v in vals)}
                                     for who, vals in ll.items()},
                        "projection": proj,
                        "calibration": {"pooled": pooled, "bins": bins}, "sides": sides,
                        "by_settlement_basis": by_basis},
            "thresholds": thresholds}


def finish(body, evaluated_at):
    doc = dict(body, evaluated_at=evaluated_at)
    doc["digest"] = protocol.body_digest(doc)
    return doc


# ---------------------------------------------------------------- index (capture fields only)

def _index(db):
    db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS chosen(key TEXT PRIMARY KEY, sport TEXT NOT NULL, written TEXT NOT NULL,"
               " rid TEXT NOT NULL, data TEXT NOT NULL)")


def _meta(db, k, default=None):
    row = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return json.loads(row[0]) if row else default


def _physical_inputs(r, offer, prefix):
    """The full-game baseline must use only this source's pregame, distinct game observations."""
    from . import forecast, settle
    ident = r["identity"]
    checked = protocol._t(ident["checked_at"])
    if any((checked - protocol._t(ident["proof"][k])).total_seconds() > settle.IDENTITY_MAX_AGE_S
           for k in ("event_observed_at", "player_observed_at")):
        return False
    provider = f'{r["sport"]}:{r["platform"]}:'
    if any(not offer[k].startswith(provider) or not offer[k][len(provider):].strip()
           for k in ("event_id", "player_id")):
        return False
    field, units = forecast.exposure_field(r["sport"], r["market"])
    if units is None or len(r["prior"]) != 1 or not r["inputs"]:
        return False
    prior, = r["prior"]
    if (prior["exposure_field"] != field or prior["mode"] is not None
            or protocol._t(prior["last_start"]) >= protocol._t(r["forecast_at"])):
        return False
    seen = {ident["event_id"]}
    through = protocol._t(prior["known_through"])
    for row in r["inputs"]:
        event = row["event_id"]
        known = protocol._t(row["known_at"])
        if (not event.startswith(prefix) or not event[len(prefix):].strip() or event in seen
                or row["scope"] != "full_game" or row["mode"] is not None or "rate" not in row["used_for"]
                or not _num(row["value"]) or row["value"] < 0
                or not protocol._t(row["start"]) < protocol._t(row["observed_at"]) <= known):
            return False
        seen.add(event)
        through = max(through, known)
    # inputs_hash covers the inputs, not the probabilities. Check the saved distribution as well.
    pmf = r["pmf"]
    if (not pmf or not all(_num(p) and 0 <= p <= 1 for p in pmf) or abs(sum(pmf) - 1) > 1e-6
            or through != protocol._t(r["inputs_known_through"]) or through != protocol._t(r["fitted_through"])):
        return False
    return all(abs(r["outcome_probs"][k] - p) <= 1e-6 for k, p in forecast.at_line(pmf, r["line"]).items())


def _capture_proof(r, offer):
    """Keep the source and provider identities that the offer id alone cannot prove.

    This is evaluated on the selected capture, before reading any result. A bad proof is a refusal, so it cannot make
    the evaluator fall back to an older, more convenient capture of the same market.
    """
    from . import forecast, member, settle
    sport = r["sport"]
    source = {"valorant": "vlr", "cod": "breakingpoint", "cbb": "espn", "cfb": "espn",
              "wnba": "espn", "nhl": "nhl", "mlb": "mlb"}[sport]
    ident = r["identity"]
    made, written = protocol._t(r["forecast_at"]), protocol._t(r["captured_at"])
    if (member.join_problem(offer, r, written) or ident.get("source") != source
            or settle.identity_problem(offer, ident, at=made, max_age_s=settle.IDENTITY_MAX_AGE_S)
            or ident["proof"].get("roster_basis") or bool(settle.positions(r["period"])) != (sport in settle.ESPORTS)
            or r["platform"] not in settle.PLATFORMS or r["market"] not in settle.MARKETS[sport]
            or not offer["sides"] or set(offer["sides"]) - {"over", "under"}
            or not offer["variant"] or not offer["revision"] or not _num(r["line"])):
        return None
    prefix = f"{sport}:{source}:"
    if any(not isinstance(ident[k], str) or not ident[k].startswith(prefix) or not ident[k][len(prefix):].strip()
           for k in ("event_id", "player_id")):
        return None
    if any(not isinstance(offer[k], str) or not offer[k].strip() for k in ("event_id", "player_id")):
        return None
    if sport not in settle.ESPORTS and not _physical_inputs(r, offer, prefix):
        return None
    start, source_start = protocol._t(r["start_at"]), protocol._t(ident["source_start"])
    if (min(start, source_start) - written).total_seconds() < protocol.MIN_LEAD_S:
        return None
    q, qhash, known = forecast.quote_of(offer, made)
    if q != r["quote"] or qhash != r["quote_hash"] or known != r["quote_known_at"]:
        return None
    # The saved shadow inputs hash binds the resolved pair, exact line, start, quote revision and scoped source history.
    inputs = forecast._digest({"inputs": r["inputs"], "prior": r["prior"], "version": r["version"],
                               "artifact": r["artifact_sha256"], "mode": r["availability_mode"], "quote_hash": qhash,
                               "offer": [sport, r["platform"], r["offer_id"], r["market"], r["period"], r["line"],
                                         r["event_id"], r["player_id"], r["start_at"]]})
    if (r["inputs_hash"] != inputs or protocol._t(r["inputs_known_through"]) > made
            or any(protocol._t(i["known_at"]) > made or protocol._t(i["start"]) >= made for i in r["inputs"])
            or any(protocol._t(p["known_through"]) > made for p in r["prior"])):
        return None
    return {"player": r["player_id"], "provider_event": offer["event_id"], "provider_player": offer["player_id"],
            "inputs_hash": inputs, "start": max(start, source_start).timestamp()}


def compact(payload, rid):
    """-> (selection key json, sport, captured_at, data) for one receipt payload, or None when the protocol does not select it
    (counted by the caller from the returned reason)."""
    r = dict(payload, id=rid)
    chosen, counts = protocol.select_captures((r,))
    if not chosen:
        return None, next((k for k, v in counts.items() if k != "selected" and v), "not_selected")
    key, r = next(iter(chosen.items()))
    q = r.get("quote") or {}
    offer = (r.get("shadow") or {}).get("offer") or {}
    probs = r.get("outcome_probs") or {}
    data = {"sport": r.get("sport"), "platform": r.get("platform"), "variant": q.get("variant") or offer.get("variant"),
            "stat": r.get("market"), "scope": r.get("period"), "offer_id": str(r.get("offer_id")),
            # settle.offer_key spells the line as str(float) (settle.number): the same spelling here
            "line": float(r["line"]) if _num(r.get("line")) else None,
            "sides": list(key[7]), "event": (r.get("identity") or {}).get("event_id") or r.get("event_id"),
            "status": r.get("status"),
            "probs": {k: probs.get(k) for k in ("over", "under", "push")} if r.get("status") == "ok" else None,
            "projection": r.get("projection") if _num(r.get("projection")) else None,
            "baseline_values": baseline_values(r)}
    if data["status"] == "ok":
        try:
            bound = _capture_proof(r, offer)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
            bound = None
        if bound is None:
            data["status"] = "unverified_capture"
        else:
            data.update(bound)
    return (json.dumps(list(key), separators=(",", ":")), r.get("sport"), r["captured_at"], data), None


def _take(db, rows, skipped):
    """Index (rid, payload) forecast rows: keep the latest selected capture per selection key."""
    for rid, payload in rows:
        try:
            got, why = compact(json.loads(payload), rid)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            got, why = None, "malformed_receipt"
        if got is None:
            skipped[why] += 1
            continue
        key, sport, written, data = got
        prev = db.execute("SELECT written,rid FROM chosen WHERE key=?", (key,)).fetchone()
        if prev is None or (protocol._t(written), rid) > (protocol._t(prev[0]), prev[1]):
            db.execute("INSERT OR REPLACE INTO chosen VALUES(?,?,?,?,?)",
                       (key, sport, written, rid, json.dumps(data, separators=(",", ":"))))


def _league_page(con, sport, pos, page, pending):
    """Batch ordered IDs, never payloads. forecast_offer starts with sport, not (sport, rowid):
    a one-league ORDER BY rowid otherwise re-sorts the remaining full receipts on every page.
    Keep at most 4,096 integers across pages. Only a committed page advances the durable cursor.
    The source retains its highest rowid and forbids updates, so a vanished receipt means a
    rotation. Restart from the previous commit; the manifest carries the rotated receipts.
    """
    if not pending:
        pending.extend(r[0] for r in con.execute(
            "SELECT rowid FROM forecasts WHERE sport=? AND rowid>? ORDER BY rowid LIMIT 4096", (sport, pos)))
    ids = pending[:page]
    if not ids:
        return []
    del pending[:len(ids)]
    sql = "SELECT rowid,id,payload FROM forecasts NOT INDEXED WHERE rowid IN (%s) ORDER BY rowid"
    rows = con.execute(sql % ",".join("?" * len(ids)), ids).fetchall()
    if len(ids) != len(rows):
        raise sqlite3.OperationalError("forecast archive rotated during release read")
    return rows


def update_index(root, db, *, deadline, clock=time.monotonic, page=None, sports=SPORTS):
    """Live forecast rows past the rowid cursor, then every sealed forecast segment not yet read (once each: segments are
    immutable; rows the live pass already saw are re-read idempotently). -> state 'behind' until both are done."""
    from . import forecast, receipt_archive as ra
    # Callers use an independent index and cursor per physical league.
    placeholders = ",".join("?" for _ in sports)
    page = page or PAGE
    src = Path(root) / forecast.DB_NAME
    if not src.exists():
        return {"state": "no_forecast_store"}
    pos = _meta(db, "cursor", 0)
    skipped = Counter(_meta(db, "skipped", {}))
    done_segs = set(_meta(db, "segments", []))
    read = 0
    with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
        con.execute("PRAGMA busy_timeout=500")
        pending = []
        while clock() < deadline:
            if len(sports) == 1:
                rows = _league_page(con, sports[0], pos, page, pending)
            else:
                rows = con.execute(f"SELECT rowid,id,payload FROM forecasts WHERE rowid>? AND sport IN ({placeholders}) ORDER BY rowid LIMIT ?",
                                   (pos, *sports, page)).fetchall()
            if not rows:
                break
            with db:
                pos = rows[-1][0]
                read += len(rows)
                _take(db, [(rid, payload) for _, rid, payload in rows], skipped)
                db.execute("INSERT OR REPLACE INTO meta VALUES('cursor',?)", (json.dumps(pos),))
                db.execute("INSERT OR REPLACE INTO meta VALUES('skipped',?)", (json.dumps(dict(skipped)),))
        if len(sports) == 1:
            # Covering index only. Counts are receipts, not unique offers or eligible selections.
            more = con.execute("SELECT COUNT(*) FROM forecasts WHERE sport=? AND rowid>?", (sports[0], pos)).fetchone()[0]
        else:
            more = con.execute(f"SELECT 1 FROM forecasts WHERE rowid>? AND sport IN ({placeholders}) LIMIT 1", (pos, *sports)).fetchone()
        segs = [e for e in ra.manifest(con, "forecasts") if e.get("segment_id") not in done_segs]
    seg_read, seg_pos = 0, dict(_meta(db, "segment_cursor", {}))
    for e in segs:                                      # sealed captures (archived before the first pass or while it was off)
        if more or clock() >= deadline:
            break
        sid = e["segment_id"]
        finished = False
        with closing(ra._open_segment(ra._root_of(src), e)) as seg:
            while clock() < deadline:                   # paged by _rowid, the deadline checked per page
                after = int(seg_pos.get(sid, 0))
                rows = seg.execute(f"SELECT _rowid,id,payload FROM seg_rows WHERE _rowid>? AND sport IN ({placeholders})"
                                   " ORDER BY _rowid LIMIT ?", (after, *sports, page)).fetchall()
                with db:
                    if rows:
                        # idempotent for rows the live pass saw (not_selected may count them twice)
                        _take(db, [(rid, payload) for _, rid, payload in rows], skipped)
                        seg_pos[sid] = rows[-1][0]
                        read += len(rows)
                    if len(rows) < page:
                        finished = True
                        done_segs.add(sid)
                        seg_pos.pop(sid, None)
                        db.execute("INSERT OR REPLACE INTO meta VALUES('segments',?)", (json.dumps(sorted(done_segs)),))
                    db.execute("INSERT OR REPLACE INTO meta VALUES('segment_cursor',?)", (json.dumps(seg_pos),))
                    db.execute("INSERT OR REPLACE INTO meta VALUES('skipped',?)", (json.dumps(dict(skipped)),))
                if finished:
                    break
        if not finished:
            break
        seg_read += 1
    behind = bool(more) or seg_read < len(segs)
    info = {"state": "behind" if behind else "current", "read": read, "cursor": pos, "segments_read": seg_read}
    if len(sports) == 1:
        info.update(live_remaining=more, segments_remaining=len(segs) - seg_read)
    return info


# ---------------------------------------------------------------- settlement join

def side_key(data, side):
    """settle.offer_key of one offered side of a selected capture."""
    return "|".join(str(x) for x in (data["sport"], data["platform"], data["offer_id"], side, data["line"]))


def latest_receipts(spath, keys, *, deadline=None, clock=time.monotonic):
    """{offer_key: latest settlement receipt payload} over the live store and its sealed archive segments, from ONE read
    snapshot: one IN query per 400 keys on the live table and on each sealed segment. Keys with no receipt are absent."""
    from . import receipt_archive as ra
    out, keys = {}, sorted(set(keys))
    spath = Path(spath)
    if not keys or not spath.exists():
        return out
    with closing(ra._ro(spath)) as con:
        con.execute("BEGIN")
        try:
            best = {}
            cols = "offer_key,seq,settled_at,status,payload"

            def consider(rows):
                for k, seq, at, status, payload in rows:
                    prior = best.get(k)
                    if prior is None or seq > prior[0]:
                        best[k] = (seq, at, status, payload)
                    elif seq == prior[0] and prior[1:] != (at, status, payload):
                        best[k] = (seq, None, None, None)  # conflicting copies of the same correction

            for i in range(0, len(keys), 400):
                part = keys[i:i + 400]
                q = f"SELECT {cols} FROM receipts WHERE offer_key IN (%s)" % ",".join("?" * len(part))
                consider(con.execute(q, part))
            if ra.manifest(con, "receipts"):           # sealed segments: one scan per segment per 400 keys
                for i in range(0, len(keys), 400):
                    if deadline is not None and clock() >= deadline:
                        raise TimeoutError("archive lookup budget")
                    part = keys[i:i + 400]
                    where = "offer_key IN (%s)" % ",".join("?" * len(part))
                    consider(ra._lookup(con, ra._root_of(spath), "receipts", cols, where, part))
        finally:
            con.rollback()
    for k, (seq, at, status, payload) in best.items():
        try:
            last = json.loads(payload)
            if (last["offer_key"], last["seq"], last["settled_at"], last["status"]) == (k, seq, at, status):
                out[k] = last
        except (KeyError, ValueError, TypeError):
            continue
    return out


def decided_facts(data, latest):
    """(value, rule bases) of a decided capture's latest receipts (value from the first offered side)."""
    value, bases = None, set()
    for side in data["sides"]:
        last = latest.get(side_key(data, side)) or {}
        if value is None and _num(last.get("value")):
            value = last["value"]
        for r in last.get("rules_applied") or []:
            if isinstance(r, dict) and isinstance(r.get("basis"), str):
                bases.add(r["basis"])
    return value, sorted(bases)


def _physical_rules(data, last):
    """Require the exact rule sequence of the ns-settle-1 full-game branch, including push evidence."""
    from . import settle
    sport, platform, stat = data["sport"], data["platform"], data["stat"]
    if ("settle_overlay" in last or last.get("participation") is not None
            or data["scope"] != "full_game" or stat not in settle.MARKETS[sport]):
        return False
    names = ["played"]
    starter = stat in settle.STARTER_STATS.get(sport, ())
    if sport == "nhl" and platform == "underdog":
        if stat == "shots_on_goal":
            names.append("nhl_shots_definition")
        if starter:
            names.append("nhl_goalie_started")
        names.append("nhl_ice_time")
    elif starter:
        return False  # no verified pitcher / goalie start rule for this platform
    names.append("overtime_in_box_total")
    rules = settle.RULES[platform]
    if (any(rules[n]["outcome"] != settle.GRADE for n in names)
            or last["rules_applied"] != [{"rule": n, **rules[n]} for n in names]):
        return False
    expected = (None, None, None, None)
    if last["status"] == "push":
        tie = rules["tie_on_line"]
        if tie["outcome"] != settle.PUSH:
            return False
        expected = ("tie_on_line", "tie_on_line", tie["basis"], tie["ref"])
    return (last["reason"], last["rule"], last["rule_basis"], last["rule_ref"]) == expected


def _verified(data, side, last, as_of):
    """The latest side receipt must prove this precise pregame forecast and a known, post-start result."""
    from . import settle, valcod_settle
    try:
        expected = {"sport": data["sport"], "platform": data["platform"], "offer_id": data["offer_id"],
                    "player_id": data["player"], "event_id": data["event"], "line": data["line"], "side": side,
                    "provider_event_id": data["provider_event"], "provider_player_id": data["provider_player"],
                    "stat": data["stat"], "scope": data["scope"], "offer_key": side_key(data, side)}
        if not _num(last["line"]) or any(last[k] != v for k, v in expected.items()):
            return False
        shadow = last["shadow"]
        at = protocol._t(last["settled_at"]).timestamp()
        if (shadow["clock"] != "wall" or shadow["forecast_inputs_hash"] != data["inputs_hash"]
                or not data["start"] < at <= as_of):
            return False
        value = last["value"]
        if not _num(value) or value < 0:
            return False
        out = "over" if value > data["line"] else "under" if value < data["line"] else "push"
        if last["outcome"] != out or last["status"] != ("push" if out == "push" else "win" if out == side else "loss"):
            return False
        # The settlement engine names every scoped map and the rules used. Reject missing or mixed map evidence,
        # old or missing overlay stamps and assumptions no longer recognised by this rule set.
        revisions = last["revisions"]
        esports = data["sport"] in settle.ESPORTS
        scopes = [f"map{n}" for n in settle.positions(data["scope"])] if esports else ["full_game"]
        if [x["scope"] for x in revisions] != scopes:
            return False
        for x in revisions:
            observed, known = (protocol._t(x[k]).timestamp() for k in ("observed_at", "known_at"))
            if not isinstance(x["revision"], str) or not x["revision"] or not data["start"] < observed <= known <= at:
                return False
        if not esports:
            return _physical_rules(data, last)
        rules = last["rules_applied"]
        names = [r["rule"] for r in rules]
        if not {"played", "esports_scope_exact"} <= set(names):
            return False
        overlay = valcod_settle.overlay_for(data, {})
        if bool(set(names) & overlay.keys()) != ("settle_overlay" in last):
            return False
        for rule in rules:
            name = rule["rule"]
            source = overlay.get(name) or settle.RULES[data["platform"]][name]
            if source["outcome"] != settle.GRADE or rule != {"rule": name, **source}:
                return False
        return True
    except (TypeError, KeyError, ValueError, AttributeError, OverflowError, OSError):
        return False


def outcome_of(data, latest, *, as_of=None, env=None):
    """-> (settled, outcome): ('decided', 'over'|'under'|'push') | ('void', None) | ('pending', None) |
    ('rule_unverified', None) | ('settlement_conflict', None), from the latest receipt of each offered side."""
    from . import settle
    from .valcod_settle import withdrawn
    as_of = _wall() if as_of is None else as_of
    outs, status, evidence = set(), [], set()
    for side in data["sides"]:
        last = latest.get(side_key(data, side))
        if not last or last.get("settle_version") != settle.VERSION:
            return "pending", None
        if withdrawn(last, env):                        # rollback or obsolete rules
            return "rule_unverified", None
        st = last.get("status")
        if st == "pending":
            return ("rule_unverified" if last.get("reason") == "rule_unverified" else "pending"), None
        if st == "void":
            status.append("void")
            continue
        if st in ("win", "loss", "push"):
            if not _verified(data, side, last, as_of):
                return "settlement_conflict", None
            revisions = tuple(x["revision"] for x in last["revisions"])
            if data["sport"] not in settle.ESPORTS:
                revisions = tuple((x["revision"], x["observed_at"], x["known_at"]) for x in last["revisions"])
            evidence.add((last["value"], revisions))
            outs.add(last.get("outcome"))
            status.append(st)
            continue
        return "pending", None
    if "void" in status:
        return ("void", None) if all(s == "void" for s in status) else ("settlement_conflict", None)
    if len(evidence) != 1 or len(outs) != 1 or not outs <= {"over", "under", "push"}:
        return "settlement_conflict", None
    return "decided", next(iter(outs))


def _write_summary(root, summary):
    blob = json.dumps(summary, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    if len(blob) > SUMMARY_MAX:
        summary["cohorts"] = {k: {kk: v.get(kk) for kk in ("verdict", "settled_offers", "events", "missing",
                                                              "passing_looks", "letters")}
                              for k, v in (summary.get("cohorts") or {}).items()}
        blob = json.dumps(summary, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    tmp = Path(root) / (SUMMARY + ".part")
    tmp.write_text(blob, encoding="utf-8")
    os.replace(tmp, Path(root) / SUMMARY)


def _write_json(path, doc):
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def _streak(prev, eligible, at, settled):
    """-> the cohort's new streak [[as_of, settled_offers], ...] (at most STREAK_K entries) after one complete look."""
    if not eligible:
        return []
    prev = [list(x) for x in (prev or [])][-STREAK_K:]
    # Retractions, re-graded voids or a clock reversal invalidate the old sample milestones.
    if prev and (prev[-1][1] > settled or prev[-1][0] > at):
        prev = []
    if not prev or (at - prev[-1][0] >= STREAK_GAP_S and settled - prev[-1][1] >= STREAK_NEW):
        prev.append([int(at), int(settled)])
    return prev[-STREAK_K:]


def evaluate(root, *, seconds=20.0, now=None, clock=time.monotonic, force=False, env=None):
    """One bounded pass: index -> score -> write. -> short status for the run report.
    A pass that runs out of time (index still behind, settlement read or scoring over budget) writes the summary with that
    state, keeps the previous complete look's cohorts and gate files, and retries after HELD_RETRY_S; it never scores a
    partial index, so no verdict ever comes from part of the forward record. A supplied `now` (tests, replays) writes looks
    marked supplied_clock (the gate refuses them) and never touches the streaks or the gate folder."""
    from . import settle, valcod_settle
    root = Path(root)
    t_end = clock() + max(1.0, float(seconds))
    last = read(root)
    wall = _wall() if now is None else now
    age = wall - (last.get("as_of") or 0)
    switches = {s: grades_on(s, env) for s in SPORTS}
    inputs = {p: _platform_on(p, env) for p in settle.PLATFORMS}
    current = (last.get("switches") == switches and last.get("inputs") == inputs
               and last.get("settle_rules") == valcod_settle.OVERLAY_ID)
    if not force and current and last.get("complete") and 0 <= age < CYCLE_S:
        return "recent"
    if not force and current and last and not last.get("complete") and 0 <= age < HELD_RETRY_S:
        return "held_recent"
    when = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(wall))
    base = {"producer": TAG, "protocol": protocol.PROTOCOL, "model": protocol.MODEL_VERSION, "as_of": int(wall),
            "evaluated_at": when, "switches": switches, "inputs": inputs,
            "settle_rules": valcod_settle.OVERLAY_ID,
            "release_rule": {"looks": STREAK_K, "gap_hours": STREAK_GAP_S / 3600, "new_settled": STREAK_NEW,
                             "stale_hours": STALE_S / 3600}}

    def held(state, idx, skipped=None):
        _write_summary(root, {**base, "complete": False, "state": state, "index": idx,
                              "not_selected": skipped if skipped is not None else last.get("not_selected", {}),
                              "cohorts": last.get("cohorts", {}), "cohorts_as_of": last.get("cohorts_as_of"),
                              "letters_authorised": last.get("letters_authorised", [])})
        return {"state": state, "index": idx}

    with closing(sqlite3.connect(root / INDEX, timeout=1)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        _index(db)
        idx = update_index(root, db, deadline=t_end - 4, clock=clock)
        skipped = _meta(db, "skipped", {})
        if idx.get("state") != "current":
            return held("indexing" if idx.get("state") == "behind" else idx["state"], idx, skipped)
        groups = defaultdict(list)
        for sport, data in db.execute("SELECT sport,data FROM chosen"):
            d = json.loads(data)
            groups[(d["sport"], d["platform"], d["variant"], d["stat"], d["scope"])].append(d)
    spath = root / settle.DB_NAME
    wanted = [side_key(d, s) for ds in groups.values() for d in ds if d["status"] == "ok" for s in d["sides"]]
    try:
        latest = latest_receipts(spath, wanted, deadline=t_end - 2, clock=clock)
    except TimeoutError:
        return held("budget_settlements", idx, skipped)
    supplied = now is not None
    docs = {}
    for key in sorted(groups, key=lambda k: tuple(str(x) for x in k)):
        if clock() >= t_end:
            return held("budget_scoring", idx, skipped)
        items = []
        for d in groups[key]:
            it = {"event": d["event"], "sides": d["sides"], "status": d["status"], "probs": d["probs"]}
            if d["status"] == "ok":
                it["baseline"] = baseline_probs(d["baseline_values"], d["line"])
                settled, outcome = outcome_of(d, latest, as_of=wall, env=env)
                it["settled"], it["outcome"] = settled, outcome
                if settled == "decided":
                    it["value"], it["bases"] = decided_facts(d, latest)
                    it["projection"] = d.get("projection")
                    vals = d["baseline_values"]
                    it["baseline_projection"] = sum(vals) / len(vals) if vals else None
            items.append(it)
        body = score_cohort(dict(zip(protocol.COHORT_KEYS, key)), items,
                            now_source="supplied_clock" if supplied else "wall_clock")
        docs[cohort_name(*key)] = finish(body, when)
    # complete look: every cohort's look to LOOKS. The gate folder holds exactly the cohorts whose streak reached STREAK_K
    # (rewritten on every complete passing look, so its age means something); a failing look resets the streak and removes
    # the file, so its letters stop at the next board read.
    looks, gate = root / LOOKS, root / FOLDER
    looks.mkdir(parents=True, exist_ok=True)
    for name, doc in docs.items():
        _write_json(looks / (name + ".json"), doc)
    published, streaks = set(), {}
    if not supplied:
        gate.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(root / INDEX, timeout=1)) as db:
            old = _meta(db, "streaks", {}) if _meta(db, "rules") == valcod_settle.OVERLAY_ID else {}
            for name, doc in docs.items():
                c = doc["cohort"]
                eligible = (doc["verdict"] == protocol.ELIGIBLE and switches[c["sport"]] and inputs[c["platform"]])
                streaks[name] = _streak(old.get(name), eligible, wall, doc["counts"]["settled_offers"])
                if len(streaks[name]) >= STREAK_K:
                    authority = finish({**doc, "settle_rules": valcod_settle.OVERLAY_ID,
                                        "passing_looks": streaks[name]}, when)
                    _write_json(gate / (name + ".json"), authority)
                    published.add(name)
            with db:
                db.execute("INSERT OR REPLACE INTO meta VALUES('rules',?)", (json.dumps(valcod_settle.OVERLAY_ID),))
                db.execute("INSERT OR REPLACE INTO meta VALUES('streaks',?)",
                           (json.dumps({k: v for k, v in streaks.items() if v}),))
        for f in gate.glob("*.json"):
            if f.stem not in published and f.name.split(".", 1)[0] in SPORTS:
                f.unlink(missing_ok=True)
    cohorts = {}
    for name, doc in docs.items():
        c, m = doc["counts"], doc["metrics"]
        st = streaks.get(name) or []
        cohorts[name] = {"verdict": doc["verdict"], "selected": c["selected"], "settled_offers": c["settled_offers"],
                         "events": c["events"], "exclusions": c["exclusions"],
                         "settled_by_rule_basis": c["settled_by_rule_basis"],
                         "by_settlement_basis": m["by_settlement_basis"],
                         "missing": {"settled_offers": max(0, protocol.MIN_SETTLED - c["settled_offers"]),
                                     "events": max(0, protocol.MIN_EVENTS - c["events"])},
                         "brier_delta": m["brier_delta"]["mean"], "brier_delta_ci95": m["brier_delta"]["ci95"],
                         "calibration_gap": m["calibration"]["pooled"]["gap"],
                         "projection": m["projection"],
                         "sides": {s: {k: v for k, v in m["sides"][s].items() if k != "calibration_region"}
                                   for s in ("over", "under")},
                         "failed": [t["id"] for t in doc["thresholds"] if not t["pass"]],
                         "passing_looks": len(st), "letters": name in published}
    _write_summary(root, {**base, "complete": True, "state": "published", "index": idx, "not_selected": skipped,
                          "clock": "supplied" if supplied else "wall", "cohorts": cohorts, "cohorts_as_of": when,
                          "letters_authorised": sorted(published)})
    return {"state": "published", "cohorts": len(cohorts), "eligible": sum(d["verdict"] == protocol.ELIGIBLE
                                                                           for d in docs.values()),
            "letters": len(published), "index": idx}


def read(root):
    """Constant-size read of the last summary (ops route). {} when missing / unreadable / oversized."""
    try:
        p = Path(root) / SUMMARY
        if p.stat().st_size > SUMMARY_MAX:
            return {}
        doc = json.loads(p.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--seconds", type=float, default=60.0)
    a = ap.parse_args(argv)
    if a.root:
        root = Path(a.root)
    else:
        from ..config import DATA_DIR
        root = DATA_DIR / "new_sports"
    print(json.dumps(evaluate(root, seconds=a.seconds, force=True), default=str))
    print(json.dumps(read(root), default=str)[:20000])


if __name__ == "__main__":
    main()
