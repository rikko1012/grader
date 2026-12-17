"""Clocked, independent sportsbook comparisons on the extra NBA/NFL workloads.

This module owns an optional annotation, after the native content-key and
before sealing. No forecasts, outcomes, eligibility, UI or switch changes.
The comparison has its own registration and never claims these controls
were published. No re-query of the main offer store or new connections.
"""

from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import datetime as dt
import json
import os
from pathlib import Path
import time

from . import market_rivals as mr, paired_trials as pt
from .market_snapshot import Market, Reference, finite, present

VERSION = "volume-prices-1"
REGISTERED = "2026-12-14T21:29:58Z"
PROTOCOL = "40c88b11c264e4d7fcd502c4784284ecafde454e7edcc7795cbb2a465ee6d2fc"
FILE = Path(__file__).with_name("volume_prices_1214.json")
NBA = frozenset("pra pr pa ra steals blocks stocks turnovers".split())
NFL = frozenset("targets pass_att pass_cmp pass_td pass_int rush_rec_yds pass_rush_yds".split())
YARDS = frozenset({"pass_rush_yds", "rush_rec_yds"})
SUPPORT = {"nba": ("n8r1", "n8r-1:", NBA), "nfl": ("nop1", "nop-1:", NFL)}
IDS = ("sport", "event", "player", "stat", "period", "platform", "offer", "revision")
LIMIT = 12_000
MAX_STUDY_S = 2.5
TTL = 900
_PRICES = ContextVar("optional_volume_prices", default=None)


def enabled():
    return os.getenv("SPORTS_VOLUME_PRICES", "1") == "1" and os.getenv("SPORTS_MARKET_RIVALS", "1") == "1"


@dataclass
class Prices:
    sport: str
    cutoff: str
    targets: dict
    sources: dict
    events: set


def collect(window, at):
    """Read just the already materialized current slate. A changed/incomplete
    read cannot be stitched together by reaching into a different revision.
    """
    if (
        not enabled()
        or window is None
        or window.stamp is None
        or window.league not in SUPPORT
        or mr._at(at) < mr._at(REGISTERED)
    ):
        return None
    sport = window.league
    sources = defaultdict(list)
    targets = {}
    for rid, o in window.rows:
        if o.league != sport or o.stat not in SUPPORT[sport][2] or o.scope != "full_game":
            continue
        if rid not in window.by_id:
            return None
        seen, source = window.by_id[rid]
        if o.platform in ("prizepicks", "underdog"):
            targets[rid] = (o, seen, source)
        elif o.platform not in ("unibet_au", "pointsbet_au", "hardrockbet"):
            # Deliberately keep suspended offers to invalidate an older relay.
            sources[o.event_id, o.player_id, o.stat].append((rid, o, seen, source))
    if not targets or len(targets) + sum(map(len, sources.values())) > LIMIT:
        return None
    if mr._sha(json.loads(FILE.read_bytes())) != PROTOCOL:
        raise ValueError("volume_registration_mismatch")
    return Prices(sport, at, targets, sources, {o.event_id for o, _, _ in targets.values()})


@contextmanager
def current(prices):
    """Bind to this one native recorder call, even across exceptions. No
    cross-job cache and no change to the hash of the statistical model file.
    """
    token = _PRICES.set(prices)
    try:
        yield
    finally:
        _PRICES.reset(token)


def begin(recorder):
    view = _PRICES.get()
    if (
        not enabled()
        or not view
        or view.cutoff != recorder.forecast_at
        or not recorder.con
        or SUPPORT[view.sport][0] != recorder.PREFIX
    ):
        return None
    return Trial(recorder, view)


def _id(row):
    return mr._sha(
        [
            row[k]
            for k in (
                *IDS,
                "line",
                "known",
                "issued",
                "forecast_at",
                "start",
                "candidate",
                "raw_candidate_over",
                "raw_candidate_push",
                "candidate_version",
                "protocol",
                "offer_record_id",
            )
        ]
    )


def _offer(row, data):
    # The shared quote reader changed its treatment of separately listed
    # alternates. Keep legacy receipts readable but out of new price fits.
    basis = data.get("price_basis", "legacy")
    population = "first_regular" + ("" if basis == "legacy" else "_" + basis)
    c = pt.Cohort(
        row["sport"],
        row["stat"],
        row["period"],
        row["platform"],
        row["variant"],
        VERSION,
        row["candidate_version"],
        data["route"],
        "raw_decisive",
        data["rules"],
        population,
    )
    key = Market(c.sport, row["event"], row["player"], c.stat, c.scope, row["line"], c.variant, c.settlement)
    prices = tuple(map(tuple, data["prices"]))
    ref = Reference(key, c.platform, data["as_of"], prices, tuple(sorted(data["drops"].items())))
    known = max(mr._at(row["known"]), data["target_known"], max((q[4] for q in prices), default=0))
    independent = data["route"] == "without_game_price"
    count = row["candidate"] if independent and c.stat not in YARDS and row["line"] >= 0 else None
    return pt.Offer(
        c,
        row["offer_record_id"],
        key.event,
        key.player,
        key.line,
        data["lock"],
        ref.as_of,
        known,
        row["raw_candidate_over"],
        row["raw_candidate_over"] if independent else None,
        count,
        ref,
    )


def previous(row, res, settled_at, day):
    """Verify the native pair and the exact version before it can train a fit."""
    d = row.get("volume_prices") or {}
    if (
        d.get("protocol") != PROTOCOL
        or d.get("version") != VERSION
        or d.get("price_basis", "legacy") not in ("legacy", mr.PRICE_BASIS)
        or d.get("identity") != _id(row)
        or d.get("signature") != mr._sha({k: v for k, v in d.items() if k != "signature"})
        or row.get("environment") != "production"
        or row.get("first_observation") is not True
        or res.get("status") != "played"
        or res.get("timing_unresolved") is not False
        or res.get("scheduled_start_changed")
        or res.get("scheduled_start") != row["start"]
        or res.get("event_start_at_result") != row["start"]
        or not res.get("actual_start")
        or any(row[k] != res.get(k) for k in (*IDS, "line", "issued", "protocol", "candidate_version"))
        or not finite(res.get("actual"))
        or res["actual"] == row["line"]
    ):
        return None
    o = _offer(row, d)
    stamp = mr._at(settled_at)
    # ESPN's schedule is not evidence of a real tip or kickoff time. The
    # native archive supplies two dated sightings instead. Require a still
    # scheduled revision at/after sealing followed by an in-play/final one.
    clock = res["actual_start"]
    if not isinstance(clock, dict):
        return None
    before, opened = clock.get("not_started_source"), clock.get("first_live_source")
    if (
        not isinstance(before, dict)
        or not isinstance(opened, dict)
        or not present(before.get("record_id"))
        or not present(opened.get("record_id"))
        or before["record_id"] == opened["record_id"]
        or opened.get("status") not in ("in_progress", "final")
    ):
        return None
    try:
        seen = mr._at(clock["not_started_seen_at"])
        live = mr._at(clock["first_live_observed_at"])
        if not (
            mr._at(res["sealed"]) <= seen < live <= stamp
            and mr._at(before["observed_at"]) <= seen < mr._at(res["available"])
        ):
            return None
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    if not (
        mr._at(REGISTERED)
        <= o.at
        <= mr._at(row["issued"])
        <= mr._at(res["sealed"])
        < min(o.start, d["valid_until"])
        and o.start < mr._at(res["available"]) <= stamp < mr._at(day)
    ):
        return None
    return pt.Outcome(o, res["actual"], stamp)


def _history(con, prefix, day):
    from . import stat_revisions as settled_stats
    if prefix == "n8r1":
        resolve = settled_stats.review(con, before=day)
        sql = """SELECT r.row_json,t.result_json,t.settled_at
               FROM fwd_results t INDEXED BY fwd_results_settled
               JOIN n8r1_rows r ON r.row_id=t.row_id
               WHERE t.cohort='n8r1' AND t.settled_at<? AND t.status='played' AND t.timing_unresolved=0"""
    elif prefix == "nop1":
        sql = """SELECT r.row_json,t.result_json,t.settled_at
               FROM nop1_results t INDEXED BY nop1_results_settled
               JOIN nop1_rows r ON r.row_id=t.row_id
               WHERE t.settled_at<? AND t.status='played' AND t.timing_unresolved=0"""
    else:
        raise ValueError("volume cohort")
    out = defaultdict(dict)
    for j, k, s in con.execute(
        sql + " ORDER BY t.settled_at DESC, t.rowid DESC LIMIT ?", (day, mr.MAX_HISTORY)
    ):
        try:
            result = json.loads(k)
            if prefix == "n8r1":
                result, s = resolve(result, s)
            e = previous(json.loads(j), result, s, day)
            if e is None:
                continue
            row = e.offer
            key = row.event, row.player
            per = out[row.cohort]
            if (key in per and row.at < per[key].offer.at) or (key not in per and len(per) < mr.PER_COHORT):
                per[key] = e
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            continue
    return out


class Trial:
    def __init__(self, worker, prices):
        self.worker = worker
        self.view = prices
        self.stats = Counter()
        self.elapsed = 0.0
        self.fits = {}
        self.history = None
        self.day = dt.datetime.fromtimestamp(mr._at(prices.cutoff), dt.timezone.utc).strftime(
            "%Y-%m-%dT00:00:00Z"
        )

    def attach(self, row, o, context):
        if self.elapsed >= MAX_STUDY_S:
            self.stats["time_budget"] += 1
            return
        before = time.monotonic()
        try:
            data = self._capture(row, o, context)
            if data is not None:
                data["signature"] = mr._sha(data)
                row["volume_prices"] = data
                self.stats[data["reason"] or "consensus"] += 1
        except Exception as exc:
            self.stats["skipped_" + type(exc).__name__] += 1
        finally:
            self.elapsed += time.monotonic() - before

    def _capture(self, row, o, context):
        ctx = self.view
        rid = row["offer_record_id"]
        if (
            row.get("environment") != "production"
            or row.get("first_observation") is not True
            or not finite(row.get("candidate"))
            or not pt.probability(row.get("raw_candidate_over"))
            or not pt.probability(row.get("raw_candidate_push"))
            or row["raw_candidate_push"] >= 1
            or not mr._ordinary(o)
            or not present(row.get("revision"))
            or not row["candidate_version"].startswith(SUPPORT[ctx.sport][1])
        ):
            self.stats["outside_population"] += 1
            return None
        native, seen, updated = ctx.targets[rid]
        if (
            native != o
            or row["forecast_at"] != ctx.cutoff
            or tuple(row[k] for k in (*IDS[:-1], "line", "variant"))
            != (
                o.league,
                o.event_id,
                o.player_id,
                o.stat,
                o.scope,
                o.platform,
                str(o.offer_id),
                o.line,
                o.variant,
            )
        ):
            self.stats["identity"] += 1
            return None
        cutoff = mr._at(ctx.cutoff)
        issued = mr._at(row["issued"])
        start = mr._at(row["start"])
        if o.listed_time_kind == "start":
            start = min(start, mr._at(o.listed_start_utc))
        target = mr._terms(o, seen, updated)
        checked = target["observed_at"]
        origin = target.get("source_updated_at")
        if (
            not mr._at(REGISTERED) <= cutoff <= issued < start
            or target["known_at"] > cutoff
            or mr._at(row["known"]) > cutoff
            or (origin is not None and mr._at(origin) > checked)
            or issued >= checked + TTL
            or issued >= cutoff + TTL
        ):
            self.stats["unconfirmed_timing"] += 1
            return None
        qs = ctx.sources.get((o.event_id, o.player_id, o.stat), ())
        ref, proof, drops = mr.quote_bundle(o, qs, cutoff, start)
        valid_until = min(checked + TTL, cutoff + TTL, *(q[5] for q in ref.prices))
        if issued >= valid_until:
            self.stats["expired_at_issue"] += 1
            return None
        line_used = ctx.sport == "nfl" and context is not None
        if line_used and mr._at(context) > cutoff:
            raise ValueError("future game price")
        d = dict(
            version=VERSION,
            model=row["candidate_version"],
            protocol=PROTOCOL,
            price_basis=mr.PRICE_BASIS,
            identity=_id(row),
            route="with_game_price" if line_used else "without_game_price",
            rules=o.rule_version,
            target_known=target["known_at"],
            as_of=cutoff,
            lock=start,
            valid_until=valid_until,
            prices=[list(p) for p in ref.prices],
            reason=ref.reason,
            source_hash=proof,
            drops=drops,
            before=self.day,
        )
        offer = _offer(row, d)
        c = offer.cohort
        if c not in self.fits:
            if self.history is None:
                self.history = _history(self.worker.con, self.worker.PREFIX, self.day)
            train = [t for t in self.history.get(c, {}).values() if t.offer.event not in ctx.events]
            sha = mr._sha(
                sorted(
                    (
                        x.offer.key,
                        x.offer.at,
                        x.offer.control,
                        x.offer.market_p,
                        x.offer.count_mean,
                        x.offer.line,
                        x.actual,
                        x.known,
                    )
                    for x in train
                )
            )
            self.fits[c] = sha, pt._fit(train)
        d["training_hash"], predict = self.fits[c]
        forecasts = list(predict(offer))
        d["estimates"] = {p.name: p.p for p in forecasts if p.p is not None}
        d["points"] = {p.name: p.mu for p in forecasts if p.mu is not None}
        d["unavailable"] = {p.name: p.why for p in forecasts if p.why}
        d["prior"] = {
            p.name: [p.prior_offers, p.prior_events]
            for p in forecasts
            if p.name in ("calibrated", "hybrid", "market_residual", "line_residual")
        }
        return d
