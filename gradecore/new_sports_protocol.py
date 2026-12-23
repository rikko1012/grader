"""NS-REL-3: the frozen evaluation protocol for the seven hidden new sports (ns-base-3). Registered before ANY forward
forecast is scored. Human text: gradecore/new_sports_protocol_1211.md (it quotes PROTOCOL_SHA256).

PROTOCOL_DOC is literals only (no clock, no imports) and its canonical JSON sha256 is PROTOCOL_SHA256; a test pins the hex,
so any edit is a new protocol. Nothing here imports sports code (the live sports never read it).

Also here, because the gate must re-derive rather than trust a verdict:
  select_captures(receipts)  the one scored capture per (offer identity, line, side set), from capture fields only
  artifact_problems(doc, cohort)  every reason a release-evaluation artifact does NOT satisfy this protocol for `cohort`
"""
import hashlib
import json
import math
from datetime import datetime, timezone

from . import autoswitch

PROTOCOL = "NS-REL-3"
ARTIFACT_SCHEMA = "ns-release-eval-1"
ELIGIBLE = "eligible_for_owner_review"
MODEL_VERSION = "ns-base-3"
# sports/new_sports/forecast.py ARTIFACT_SHA256 at the commit below (a sports-side test checks they are equal).
MODEL_ARTIFACT_SHA256 = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"
# ns-base-2 (NS-REL-2, sha 3a5f8b70f7df7e0a7615cc2b165071f3057bb062d9030dbb3c195573208a52b3): superseded by ns-base-3 before any scoring.
SUPERSEDED_ARTIFACT_SHA256 = "1c9dae34475bab456447676e98306827c0a744f1e6c689394be926c3e8f9dbe8"
MODEL_REGISTRATION = {"commit": "77fc5975edff8b011bac4b118815523754179c78",
                      "committed_at": "2026-12-11T14:02:38+00:00",
                      "evidence": "git show -s --format=%cI 77fc5975edff8b011bac4b118815523754179c78 "
                                  "(branch claude/source-archive-1211); the commit that introduced this ARTIFACT_SHA256",
                      "change": "population_rows reads the live history store plus its sealed archive segments "
                                "(source_archive.view, ns-src-archive-1); numerically identical to ns-base-2 when nothing "
                                "is archived (sports/tests/test_new_sports_forecast_ns3_1211.py golden)",
                      "supersedes": {"version": "ns-base-2", "artifact_sha256": SUPERSEDED_ARTIFACT_SHA256,
                                     "protocol": "NS-REL-2", "protocol_sha256": "3a5f8b70f7df7e0a7615cc2b165071f3057bb062d9030dbb3c195573208a52b3",
                                     "note": "never scored; its receipts stay ns-base-2 (other_model), not relabelled"}}
MIN_LEAD_S = 600
QUOTE_FRESH_S = 1800                 # per offer: quote age at forecast_at (forecast_at - quote_known_at)
# Registered figures: part of PROTOCOL_DOC, whose hash names every forecast scored under it, so they stay. They are information,
# not a wait (owner 2026-12-22): better() and calibrated() below count a small sample by its size.
MIN_SETTLED, MIN_EVENTS = 300, 60
CAL_REGION, CAL_TOL, CAL_MIN_REGION, CAL_MIN_BIN = 0.57, 0.05, 100, 30
CAL_BINS = [[0.57, 0.62], [0.62, 0.67], [0.67, 0.72], [0.72, 1.0]]
COHORT_KEYS = ("sport", "platform", "variant", "stat", "scope")
THRESHOLD_IDS = (1, 2, 3, 4, 5)

PROTOCOL_DOC = {
    "protocol": PROTOCOL,
    "doc": "gradecore/new_sports_protocol_1211.md",
    "scope": "shadow evaluation of ns-base-3 for wnba, cbb, cfb, mlb, nhl, valorant, cod; member visibility is a separate "
             "owner decision (per-sport board flags)",
    "model": {"version": MODEL_VERSION, "artifact_sha256": MODEL_ARTIFACT_SHA256, "registration": MODEL_REGISTRATION,
              "settle_version": "ns-settle-1", "kind": "baseline; no advanced factors"},
    "forward_window": {"first_forecast_at": MODEL_REGISTRATION["committed_at"],
                       "rule": "only captures with forecast_at >= first_forecast_at count; nothing earlier, nothing replayed"},
    "what_is_scored": {
        "forecast_receipts": "sports.new_sports.forecast.capture rows (forecast-receipts.db) with version, artifact_sha256 "
                             "equal to model, availability_mode observed, evidence prospective, shadow.clock wall",
        "selection_key": ["sport", "platform", "event_id", "player_id", "stat", "scope", "line", "sides"],
        "selection_rule": "per key, the capture with the latest captured_at among those with forecast_at <= captured_at "
                          "<= start - min_lead_s; ties broken by receipt id; chosen from capture fields only, before any "
                          "outcome is read",
        "min_lead_s": MIN_LEAD_S,
        "quote_freshness": {"max_age_s": QUOTE_FRESH_S,
                            "rule": "per offer, not per snapshot: age = forecast_at - quote_known_at must be within "
                                    "[0, max_age_s] (exactly max_age_s is fresh) and quote.fresh true; a stale or unknown-age "
                                    "capture is excluded before selection (counted stale_quote / quote_age_unknown)"},
        "status_scored": "ok; any other forecast status is counted as forecast_refused:<status> and not scored",
    },
    "cohorts": {"keys": list(COHORT_KEYS), "pooling": "none: every sport x platform x variant x stat x scope is its own "
                                                      "cohort and is evaluated and authorised alone"},
    "settlement": {
        "receipts": "sports.new_sports.settle.record rows (settlement-receipts.db), the latest receipt per offered side "
                    "known at evaluation time",
        "outcome": "decided = win | loss | push on every offered side with one agreed outcome (over / under / push); "
                   "sides disagreeing -> excluded settlement_conflict",
        "exclusions_reported_with_counts": ["void", "pending", "rule_unverified", "settlement_conflict",
                                            "forecast_refused:<status>", "baseline_insufficient_history"],
    },
    "baseline": {
        "name": "empirical-at-line-1 (market-free; NOT 50/50)",
        "history": "the receipt's own inputs with used_for containing 'rate' (the player's last <= 20 usable rows of the exact "
                   "stat, known before forecast_at); esports scopes: one value per series = sum over the scoped map "
                   "positions, only series where every scoped position is present",
        "probabilities": "add-one over outcomes possible at the line: over = (n_over + 1) / (n + m), under = (n_under + 1) "
                         "/ (n + m), push = (n_push + 1) / (n + m) on a whole line else 0; m = 3 on a whole line, else 2",
        "projection": "mean of the same values",
        "min_values": 5,
        "below_min": "offer excluded as baseline_insufficient_history (counted)",
    },
    "metrics": {
        "distribution_study": {"module": "gradecore.distribution_study", "brier": "3-outcome (over, under, push)",
                               "log_loss": "natural log; an observed outcome at probability 0 is reported, not skipped"},
        "projection_study": {"module": "gradecore.projection_study", "report": ["mae", "bias"],
                             "pass_rule": "none (reported only)"},
        "ci": {"method": "gradecore.projection_study.interval (event-clustered bootstrap over resolved event_id)",
               "reps": 2000, "seed": 7, "level": 0.95},
        "sides": "over and under are each reported separately; there is NO side-balance requirement",
    },
    "pass_rules": [
        {"id": 1, "rule": "settled_offers >= min", "min": MIN_SETTLED,
         "count": "selected, ok-status, decided (win/loss/push) offers in the cohort"},
        {"id": 2, "rule": "events >= min", "min": MIN_EVENTS, "count": "distinct resolved event_id among them"},
        {"id": 3, "rule": "paired Brier difference (model - baseline) per offer, event-clustered 95% CI upper bound < 0"},
        {"id": 4, "rule": "calibration in the stated >= 57% region",
         "chance": "decided chance of a side, q = p_side / (p_over + p_under), every offered side of every non-push "
                   "decided offer; hit = outcome equals that side",
         "region": CAL_REGION, "bins": CAL_BINS, "min_region_n": CAL_MIN_REGION, "min_bin_n": CAL_MIN_BIN,
         "tolerance": CAL_TOL,
         "decision": "region n >= min_region_n (else FAIL, never vacuous) AND |pooled observed - pooled mean q| <= tolerance "
                     "AND for every bin with n >= min_bin_n: |observed - mean q| <= tolerance AND its 95% event-clustered "
                     "CI overlaps [-tolerance, +tolerance]; bins under min_bin_n are reported, not judged; pooled and "
                     "every bin are reported with their CIs"},
        {"id": 5, "rule": "over and under reported separately (counts, Brier, calibration bins); presence required, "
                          "no balance requirement"},
    ],
    "gate": {
        "artifact_schema": ARTIFACT_SCHEMA,
        "artifact_names": "protocol, protocol_sha256 (this protocol), now_source wall_clock, kind look, verdict "
                          "eligible_for_owner_review, cohort {sport, platform, variant, stat, scope, model_version, "
                          "model_artifact_sha256}, counts, metrics, thresholds (all ids, each pass), digest",
        "re_derived_by_gate": "every threshold is re-checked from the artifact's own counts and metrics; a pass flag alone "
                              "is never trusted",
        "scope": "an artifact authorises exactly its one cohort and model artifact; nothing else",
        "env": "SCOUT_NEWSPORTS_EVAL_ARTIFACT names the artifact file (gradecore.new_sports_policy)",
    },
}


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False)


PROTOCOL_SHA256 = hashlib.sha256(canonical(PROTOCOL_DOC).encode()).hexdigest()


def body_digest(doc):
    body = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def _t(value):
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timezone required")
    return d.astimezone(timezone.utc)


# ---------------------------------------------------------------- capture selection (capture fields only)

def _sides(r):
    sides = ((r.get("quote") or {}).get("sides")) or {}
    return tuple(sorted(s for s in sides if s in ("over", "under")))


def selection_key(r):
    return (r.get("sport"), r.get("platform"), r.get("event_id"), r.get("player_id"), r.get("market"), r.get("period"),
            r.get("line"), _sides(r))


def select_captures(receipts):
    """-> (chosen {key: receipt}, counts {reason: n}). Takes forecast receipt payloads only: there is no outcome argument.
    Applies the version / artifact / forward-window / clock / lead-time rules; status is NOT filtered here (refusals are
    counted by the evaluator as forecast_refused:<status>)."""
    first = _t(MODEL_REGISTRATION["committed_at"])
    chosen, counts = {}, {}

    def skip(why):
        counts[why] = counts.get(why, 0) + 1

    for r in receipts:
        try:
            if r.get("version") != MODEL_VERSION or r.get("artifact_sha256") != MODEL_ARTIFACT_SHA256:
                skip("other_model"); continue
            if r.get("availability_mode") != "observed" or r.get("evidence") != "prospective":
                skip("not_prospective"); continue
            if (r.get("shadow") or {}).get("clock") != "wall":
                skip("supplied_clock"); continue
            made, written, start = _t(r["forecast_at"]), _t(r["captured_at"]), _t(r["start_at"])
        except (KeyError, TypeError, ValueError):
            skip("malformed_receipt"); continue
        if made < first:
            skip("before_registration"); continue
        try:
            age = (made - _t(r["quote_known_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            skip("quote_age_unknown"); continue
        if not 0 <= age <= QUOTE_FRESH_S or (r.get("quote") or {}).get("fresh") is not True:
            skip("stale_quote"); continue
        if not made <= written or (start - written).total_seconds() < MIN_LEAD_S:
            skip("inside_lead_window"); continue
        key = selection_key(r)
        prev = chosen.get(key)
        if prev is None or (written, str(r.get("id", ""))) > (_t(prev["captured_at"]), str(prev.get("id", ""))):
            chosen[key] = r
    counts["selected"] = len(chosen)
    return chosen, counts


# ---------------------------------------------------------------- artifact re-derivation (used by the gate)

def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _ci(v):
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(x) for x in v) and v[0] <= v[1]


def better(mean, ci, events):
    """The model beat the baseline: its Brier interval, widened for few matches (Student t), still lies below 0. No number of
    offers or matches has to pass first, and two or three good matches do not pass."""
    b = autoswitch.widen(mean, ci, events)
    return bool(b) and b[1] < 0


def calibrated(pooled, bins):
    """Stated against won at 57% and up, within CAL_TOL, the pooled gap counted by its size. Bins of CAL_MIN_BIN and more are
    judged on their own as before."""
    if not (_num(pooled.get("n")) and pooled["n"] > 0 and _num(pooled.get("gap"))
            and abs(autoswitch.shrink(pooled["gap"], pooled["n"])) <= CAL_TOL):
        return False
    return all(b["n"] < CAL_MIN_BIN or (_num(b.get("gap")) and abs(b["gap"]) <= CAL_TOL and _ci(b.get("ci95"))
                                        and b["ci95"][0] <= CAL_TOL and b["ci95"][1] >= -CAL_TOL) for b in bins)


def artifact_problems(doc, cohort):
    """-> [] when `doc` is an intact, passing NS-REL-3 evaluation of exactly `cohort` (dict with COHORT_KEYS plus
    model_version and model_artifact_sha256), else the reasons. Never raises: anything malformed is a reason."""
    try:
        return _problems(doc, cohort)
    except Exception:                                   # noqa: BLE001 - malformed input fails closed
        return ["malformed release evaluation"]


def _problems(doc, cohort):
    if not isinstance(doc, dict):
        return ["no release evaluation"]
    out = []
    if doc.get("schema") != ARTIFACT_SCHEMA:
        out.append("not a new-sports release evaluation")
    if not isinstance(doc.get("protocol"), str) or doc.get("protocol") != PROTOCOL \
            or doc.get("protocol_sha256") != PROTOCOL_SHA256:
        out.append("evaluation protocol is not registered")
    if not isinstance(doc.get("digest"), str) or doc.get("digest") != body_digest(doc):
        out.append("artifact digest does not match its contents")
    if doc.get("now_source") != "wall_clock":
        out.append("evaluated with a supplied clock")
    c = doc.get("cohort")
    want = dict(cohort or {})
    if not isinstance(c, dict) or any(not isinstance(want.get(k), str) or c.get(k) != want.get(k) for k in COHORT_KEYS):
        out.append("evaluated cohort differs from the offer's")
    if not isinstance(c, dict) or c.get("model_version") != MODEL_VERSION or want.get("model_version") != MODEL_VERSION:
        out.append("evaluated model version differs from the forecast's")
    if not isinstance(c, dict) or c.get("model_artifact_sha256") != MODEL_ARTIFACT_SHA256 \
            or want.get("model_artifact_sha256") != MODEL_ARTIFACT_SHA256:
        out.append("evaluated model artifact differs from the forecast's")
    rows = doc.get("thresholds")
    ids = [r.get("id") for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    if doc.get("kind") != "look" or doc.get("verdict") != ELIGIBLE or not isinstance(rows, list) \
            or sorted(i for i in ids if isinstance(i, int)) != list(THRESHOLD_IDS) or len(ids) != len(rows) \
            or not all(r.get("pass") is True for r in rows):
        out.append("release evaluation has not passed")
    counts = doc.get("counts") if isinstance(doc.get("counts"), dict) else {}
    settled, events = counts.get("settled_offers"), counts.get("events")
    if not (_num(settled) and settled > 0 and _num(events) and events > 0):
        out.append("no settled result")
    m = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
    brier = m.get("brier_delta") if isinstance(m.get("brier_delta"), dict) else {}
    if not (_ci(brier.get("ci95")) and _num(events) and better(brier.get("mean"), brier["ci95"], events)):
        out.append("Brier difference interval does not exclude zero")
    cal = m.get("calibration") if isinstance(m.get("calibration"), dict) else {}
    pooled = cal.get("pooled") if isinstance(cal.get("pooled"), dict) else {}
    bins = cal.get("bins")
    shaped = (isinstance(bins, list) and len(bins) == len(CAL_BINS)
              and all(isinstance(b, dict) and b.get("low") == lo and b.get("high") == hi and _num(b.get("n"))
                      for b, (lo, hi) in zip(bins, CAL_BINS)))
    if not (shaped and calibrated(pooled, bins)):
        out.append("calibration in the >= 57% region not shown within 5 points")
    sides = m.get("sides") if isinstance(m.get("sides"), dict) else {}
    if not all(isinstance(sides.get(s), dict) for s in ("over", "under")):
        out.append("over and under are not reported separately")
    return list(dict.fromkeys(out))
