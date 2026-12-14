"""Private first-offer comparison of the statistical, market and residual models.

Runs after the normal forecasts have been produced. It never changes the main
forecast, calibration, price choice, stored content key or member response.
Inputs are the quotes already in the forecast worker. Fit once per UTC day
and exact cohort per worker run, on completed, knowable, earlier matches.
"""
from __future__ import annotations

from collections import Counter
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import time

from gradecore import market_input as mi, paired_trials as pt
from gradecore.market_snapshot import Market, Reference

REGISTERED = "2026-12-14T16:33:12Z"
PROTOCOL = "01f659397b27b0eb05cda8fa177f734a53032d94ad41efea093a3470090e4bbd"
VERSION = "market-rivals-1"
FILE = Path(__file__).resolve().parents[2] / "gradecore" / "coverage_1214.json"
MAX_HISTORY = 3000                  # rows per league, streamed once, newest first
PER_COHORT = 500
COUNTS = frozenset(("pts", "points", "reb", "ast", "assists", "rebounds", "fg3m", "threes", "rec", "rush_att"))
FIELDS = ("league", "event_id", "player_id", "stat", "scope", "line", "platform",
          "rule_version", "observed_at", "known_at", "source_updated_at",
          "variant", "availability", "promotional")


def _sha(x):
    return hashlib.sha256(json.dumps(x, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _at(x):
    v = mi.instant(x)
    if not v or not math.isfinite(v) or v <= 0:
        raise ValueError("unverified_clock")
    return v


def _ordinary(o):
    return ((o.variant == 'standard' or o.platform == 'underdog' and o.variant == 'balanced')
            and o.promotional is False and o.availability == "open" and len(o.sides) == 2
            and sorted(s.side for s in o.sides if s.offered is True) == ["over", "under"])


def _terms(q, last=None, updated=None):
    payload = {name: getattr(q, name, None) for name in FIELDS}
    # Effective observation of the SAME revision only. A later sighting
    # cannot move an explicit provider timestamp forward.
    observed, known = _at(q.observed_at), _at(q.known_at)
    if known < observed:
        raise ValueError("availability_precedes_observation")
    if last is not None:
        observed = max(observed, _at(last))
    original = payload["source_updated_at"]
    if original is not None and _at(original) > _at(q.observed_at):
        raise ValueError("provider_after_observation")
    if updated is not None:
        payload["source_updated_at"] = max(_at(updated), _at(original) if original is not None else 0)
    payload["observed_at"] = observed
    payload["known_at"] = max(observed, known)
    payload["sides"] = [dict(side=s.side, offered=s.offered, price=s.price, price_format=s.price_format)
                        for s in q.sides]
    return payload


def quote_bundle(o, quotes, when, start):
    target = _terms(o)
    sources, provenance, errors = [], [], Counter()
    for rid, q, seen, source_at in quotes:
        if q.line != o.line or q.scope != o.scope:
            errors["different_market"] += 1
            continue
        try:
            terms = _terms(q, seen, source_at)
            if getattr(q, "listed_time_kind", None) == "start" and _at(q.listed_start_utc) <= _at(when):
                terms["availability"] = "suspended"
            if not rid:
                terms['rule_version'] = None
            provenance.append((str(rid), _sha(terms)))
        except (TypeError, ValueError, AttributeError):
            # Preserve a malformed newer revision as an invalid observation,
            # so this book cannot fall back to a superseded attractive price.
            errors["invalid_source"] += 1
            terms = {name: getattr(q, name, None) for name in FIELDS}
            terms.update(known_at=when, rule_version=None, sides=[])
        sources.append({"source": q.platform, "quote": terms})
    ref = mi.reference(target, sources, when, start)
    errors.update(dict(ref.drops))
    return ref, _sha(sorted(provenance)), dict(errors)


def _cohort(row, r):
    return pt.Cohort(row["sport"], row["stat"], row["period"], row["platform"], row["variant"],
                     r["model"], row["version"], r["route"], "raw_before_display_no_push",
                     r["settlement"], "first_regular_two_sided")


def _offer(row, r):
    cohort = _cohort(row, r)
    market = Market(cohort.sport, row["event"], row["player"], cohort.stat, cohort.scope, row["line"],
                    cohort.variant, cohort.settlement)
    ref = Reference(market, cohort.platform, _at(r["as_of"]), tuple(map(tuple, r["prices"])),
                    tuple(sorted(r["drops"].items())))
    known = max(_at(row["known"]), _at(r["target_known"]), _at(row["baseline_at"]),
                max((p[4] for p in ref.prices), default=0))
    return pt.Offer(cohort, row["offer_record_id"], row["event"], row["player"], row["line"], _at(r["start"]),
                    ref.as_of, known, row["raw_baseline_over"], row["raw_baseline_over"],
                    row["baseline"] if row["stat"] in COUNTS and row["baseline"] >= 0 else None, ref)

def _previous(row, result, settled_at, cutoff):
    m = row.get("rivals") or {}
    if (m.get("version") != VERSION or m.get("protocol") != PROTOCOL
            or row.get("first_observation") is not True or row.get("environment") != "production"
            or result.get("timing_unresolved") is not False or result.get("scheduled_start_changed") is not False
            or result.get("status") != "played" or row["version"] != result.get("version")
            or row["baseline_forecast_id"] != result.get("baseline_forecast_id")
            or any(row[k] != result.get(k) for k in ("event", "player", "stat", "line", "issued"))
            or m.get("signature") != _sha({k: v for k, v in m.items() if k != "signature"})):
        return None
    offer = _offer(row, m)
    available = _at(result["available"])
    resolved = _at(settled_at)
    if not (_at(REGISTERED) <= offer.at <= _at(row["issued"]) <= _at(result["sealed"]) < offer.start
            < available <= resolved < cutoff):
        return None
    if result["actual"] == offer.line:  # compare decisive outcomes only
        return None
    return pt.Outcome(offer, result["actual"], resolved)


def _history(con, prefix, day):
    # Bounded, indexed read. Never walk the forecast table. A result recorded
    # after the UTC training boundary cannot change a fit made for this day.
    assert prefix in ("nmr1", "rvs2")
    by = {}
    sql = f"""SELECT r.row_json, t.result_json, t.settled_at
               FROM fwd_results t INDEXED BY fwd_results_settled
               JOIN {prefix}_rows r ON r.row_id=t.row_id
               WHERE t.cohort=? AND t.settled_at<? AND t.status='played' AND t.timing_unresolved=0
               ORDER BY t.settled_at DESC, t.rowid DESC LIMIT ?"""
    cutoff = _at(day)
    for j, k, s in con.execute(sql, (prefix, day, MAX_HISTORY)):
        try:
            entry = _previous(json.loads(j), json.loads(k), s, cutoff)
            if entry is None:
                continue
            c, o = entry.offer.cohort, entry.offer
            # A busy quote changing repeatedly must not count as multiple
            # pieces of player evidence. Keep the earliest issued row in range.
            key = (o.event, o.player)
            bucket = by.setdefault(c, {})
            if key in bucket:
                if o.at < bucket[key].offer.at:
                    bucket[key] = entry
            elif len(bucket) < PER_COHORT:
                bucket[key] = entry
        except (KeyError, ValueError, TypeError, OverflowError, IndexError):
            continue
    return by


class Trial:
    def __init__(self, recorder, quotes, slate=()):
        self.slate = set(slate)
        self.recorder = recorder
        self.quotes = quotes
        self.day = dt.datetime.fromtimestamp(_at(recorder.forecast_at), dt.timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        self.history = None
        self.fits = {}
        self.elapsed = 0.0
        self.stats = Counter()

    def attach(self, row, o, base):
        # Called only on a native first observation, after the forecast content
        # key has been calculated. Book changes cannot generate more rows.
        if self.elapsed >= 2.5:
            self.stats["time_budget"] += 1
            return
        started = time.monotonic()
        try:
            data = self._record(row, o, base)
            if data is not None:
                data["signature"] = _sha(data)
                row["rivals"] = data
                self.stats["written_candidate"] += 1
                self.stats[data["reason"] or "consensus"] += 1
        except Exception as e:  # keep the original pregame pair if the optional trial fails
            self.stats["skipped_" + type(e).__name__] += 1
        finally:
            self.elapsed += time.monotonic() - started

    def _record(self, row, o, base):
        if row["first_observation"] is not True or not _ordinary(o):
            self.stats["outside_population"] += 1
            return None
        codes = set(base.reason_codes)
        if (base.model_version != "sm-1" or "statistical_only" not in codes
                or any(code.startswith(("pmf_cap:", "cal-mi", "mi-1")) for code in codes)):
            self.stats["not_independent"] += 1
            return None
        when = _at(row["forecast_at"])
        start = _at(row["start"])
        if o.listed_time_kind == "start":
            start = min(start, _at(o.listed_start_utc))
        if not _at(REGISTERED) <= when <= _at(row["issued"]) < start:
            self.stats["outside_window"] += 1
            return None
        inputs = self.quotes.get((o.event_id, o.player_id, o.stat), ())
        ref, digest, drops = quote_bundle(o, inputs, when, start)
        data = dict(version=VERSION, protocol=PROTOCOL, as_of=when, start=start, model=base.model_version,
                    target_known=_at(o.known_at), route=base.calibration_version or "raw",
                    settlement=o.rule_version, prices=[list(p) for p in ref.prices], source_hash=digest,
                    reason=ref.reason, drops=drops, before=self.day)
        offer = _offer(row, data)
        c = offer.cohort
        if self.slate and offer.event not in self.slate:
            self.stats["event_mismatch"] += 1
            return None
        key = c if self.slate else (c, offer.event)
        if key not in self.fits:
            if self.history is None:
                self.history = _history(self.recorder.con, self.recorder.PREFIX, self.day)
            samples = [x for x in self.history.get(c, {}).values() if x.offer.event not in self.slate
                       and x.offer.event != offer.event]
            train_sha = _sha(sorted((x.offer.key, x.offer.at, x.actual, x.known, x.offer.independent,
                                     x.offer.market_p, x.offer.count_mean, x.offer.line) for x in samples))
            self.fits[key] = (train_sha, pt._fit(samples))
        data["training_hash"], predict = self.fits[key]
        predicted = list(predict(offer))
        data["estimates"] = {p.name: p.p for p in predicted if p.p is not None}
        data["points"] = {p.name: p.mu for p in predicted if p.mu is not None}
        data["unavailable"] = {p.name: p.why for p in predicted if p.why}
        data["prior"] = {p.name: [p.prior_offers, p.prior_events] for p in predicted
                         if p.name in ("calibrated", "hybrid", "line_residual")}
        return data


def begin(recorder, quotes, slate=()):
    if (os.getenv("SPORTS_MARKET_RIVALS", "1") != "1" or recorder.PREFIX not in ("nmr1", "rvs2")
            or recorder.con is None or _at(recorder.forecast_at) < _at(REGISTERED)):
        return None
    if _sha(json.loads(FILE.read_bytes())) != PROTOCOL:
        recorder.c["rivals_error"] = "registration_mismatch"
        return None
    return Trial(recorder, quotes, slate)
