"""PG-05C. Offline, dated soccer minutes trial. Never written to the member journal.

Input is a verified scripts.grading_corpus stream (one complete store per competition).
The forecast path never consumes result, participation or opponent data from its fixture.
Each trained response has its own source. Exposure is always an actual FotMob minute.
"""

from collections import Counter, defaultdict
from datetime import timedelta
from functools import lru_cache
import hashlib
import math
import statistics

from sports.projection_candidates import soccer as model

COMPETITIONS = frozenset("eng.1 esp.1 ita.1 ger.1 fra.1 bra.1".split())
SOURCES = {
    **dict.fromkeys("shots shots_on_target goals assists saves fouls".split(), "espn"),
    **dict.fromkeys("passes_attempted tackles crosses clearances attempted_dribbles".split(), "fotmob"),
}
COLUMNS = ("prior_minutes", "starter")
VERSION = "pg05c-minute-1"


class Excluded(ValueError):
    pass


def _observed(d):
    """Inputs are visible only when their latest source/observation clock permits."""
    return max(
        model.time(d[field])
        for field in ("known_at", "observed_at", "source_updated_at", "as_of")
        if field in ("known_at", "observed_at") or d.get(field)
    )


def _at(index, key, cut):
    # The entire relevant revision stream is indexed, including no-longer-valid facts.
    # A later invalidation must not allow the old value to resurface.
    for t, _, _, d in reversed(index.get(key, ())):
        if t <= cut:
            return t, d
    raise Excluded("unobserved")


def _stat(index, key, cut, unit):
    when, d = _at(index, key, cut)
    val = d.get("value")
    if (
        d.get("final") is not True
        or d.get("participation") != "played"
        or d.get("includes_overtime") != "no"
        or d.get("unit") != unit
        or type(val) not in (float, int)
        or not math.isfinite(val)
        or val < 0
        or (unit == "count" and int(val) != val)
        or (unit == "minutes" and not 0 < val <= 90)
    ):
        raise Excluded("invalid_" + unit)
    return when, val, d.get("source_ref")


def midnight(cut):
    return model.time(cut).replace(hour=0, minute=0, second=0, microsecond=0)


class Evidence:
    """One self-contained verified study corpus. Use one instance per history snapshot."""

    def __init__(self, rows):
        self.games = defaultdict(list)
        self.lineups = defaultdict(list)
        self.values = defaultdict(list)
        self.players = defaultdict(set)
        self.members = defaultdict(set)
        for comp, rev, rid, d in rows:
            event = d["event_id"]
            if (
                comp not in COMPETITIONS
                or d["league"] != "soccer"
                or not event.startswith("soccer:espn:" + comp + ":")
                or type(rev) is not int
                or type(rid) is not int
                or rev < 1
                or rid < 1
            ):
                raise ValueError("invalid source or competition")
            kind = d["kind"]
            if kind == "event":
                bucket = self.games[comp, event]
            elif kind == "context" and d["context_kind"] == "starter" and d["source"] == "espn":
                pid = d["subject_id"]
                if not pid.startswith("soccer:player:espn:"):
                    raise ValueError("invalid lineup identity")
                bucket = self.lineups[comp, event, pid]
            elif kind == "stat" and d.get("scope") == "regulation" and d.get("participant_type") == "player":
                pid = d["participant_id"]
                stat = d["stat"]
                if not pid.startswith("soccer:player:espn:"):
                    raise ValueError("invalid stat identity")
                if d["source"] != ("fotmob" if stat == "minutes" else SOURCES.get(stat)):
                    continue
                bucket = self.values[comp, event, pid, stat]
                if stat == "minutes":
                    self.players[comp, pid].add(event)
                    self.members[comp, event].add(pid)
            else:
                continue
            bucket.append((_observed(d), rev, rid, d))
        for index in (self.games, self.lineups, self.values):
            for records in index.values():
                records.sort(key=lambda rec: rec[:3])
                if any(a[:3] == b[:3] or a[1] > b[1] for a, b in zip(records, records[1:])):
                    raise ValueError("ambiguous revisions")
        # Limits belong to the corpus instance, not the lifetime of the process.
        self._trained = lru_cache(maxsize=64)(self._fit)

    def _game(self, comp, event, cut, status):
        known, match = _at(self.games, (comp, event), cut)
        if (
            match["status"] != status
            or match.get("start_source") != "espn"
            or match.get("reschedules")
            or not match.get("start_utc")
        ):
            raise Excluded("fixture_" + status)
        start = model.time(match["start_utc"])
        if status == "final" and not start < known <= cut:
            raise Excluded("fixture_time")
        if status == "scheduled" and not cut < start:
            raise Excluded("started")
        # Reject ambiguous schedule changes known by this particular cutoff only.
        if any(
            t <= cut and (not earlier.get("start_utc") or model.time(earlier["start_utc"]) != start)
            for t, _, _, earlier in self.games[comp, event]
        ):
            raise Excluded("changed_start")
        return known, start

    def _minutes(self, comp, event, pid, cut, start):
        t, val, ref = _stat(self.values, (comp, event, pid, "minutes"), cut, "minutes")
        if not ref or t <= start:
            raise Excluded("minute_provenance")
        return t, val, ref

    def features(self, comp, event, pid, cut):
        cut = model.time(cut)
        try:
            fixture, start = self._game(comp, event, cut, "scheduled")
        except Excluded as exc:
            raise Excluded("no_pregame_fixture") from exc
        try:
            t, lineup = _at(self.lineups, (comp, event, pid), cut)
        except Excluded as exc:
            raise Excluded("no_pregame_lineup") from exc
        if lineup.get("status") != "source_listed" or lineup.get("present") not in ("yes", "no"):
            raise Excluded("lineup_unconfirmed")
        prior = []
        for other in self.players.get((comp, pid), ()):
            if other == event:
                continue
            try:
                end, at = self._game(comp, other, cut, "final")
                m, v, _ = self._minutes(comp, other, pid, cut, at)
            except Excluded:
                continue
            if at < cut:
                prior.append((at, other, max(m, end), v))
        prior = sorted(prior, reverse=True)[:10]
        if not prior:
            raise Excluded("no_prior_minutes")
        feats = dict(
            prior_minutes=statistics.mean(v for _, _, _, v in prior), starter=int(lineup["present"] == "yes")
        )
        return dict(
            event_id=event,
            player_id=pid,
            start_at=start.isoformat(),
            forecast_at=cut.isoformat(),
            features=feats,
            prior_n=len(prior),
            features_known_at=max(t, fixture, max(row[2] for row in prior)).isoformat(),
        )

    def training(self, comp, market, day):
        if comp not in COMPETITIONS or market not in SOURCES:
            raise ValueError("unregistered cohort")
        cutoff = midnight(day)
        rows = []
        audit = Counter()
        for (league, event), players in sorted(self.members.items()):
            if league != comp:
                continue
            try:
                final, start = self._game(comp, event, cutoff, "final")
            except Excluded:
                continue
            for pid in sorted(players):
                try:
                    known, minutes, ref = self._minutes(comp, event, pid, cutoff, start)
                    t, actual, source_ref = _stat(self.values, (comp, event, pid, market), cutoff, "count")
                    if t <= start or not source_ref or (SOURCES[market] == "fotmob" and source_ref != ref):
                        raise Excluded("count_provenance")
                    if SOURCES[market] == "espn" and str(source_ref) != event.split(":")[3]:
                        raise Excluded("count_provenance")
                    entry = self.features(comp, event, pid, start - timedelta(minutes=30))
                    if model.time(entry["start_at"]) != start:
                        raise Excluded("changed_start")
                except Excluded as exc:
                    audit[str(exc)] += 1
                    continue
                rows.append(
                    dict(
                        **entry,
                        sport="soccer",
                        competition=comp,
                        period="regulation",
                        market=market,
                        source=SOURCES[market],
                        minutes=minutes,
                        actual=actual,
                        rate_per_90=90.0 * actual / minutes,
                        result_known_at=max(t, known, final).isoformat(),
                    )
                )
                audit["included"] += 1
        return rows, audit

    def _fit(self, comp, market, day):
        rows, _ = self.training(comp, market, day)
        if len({r["event_id"] for r in rows}) < 2:
            return None
        if len(rows) <= len(COLUMNS) + 1 or not any(r["actual"] for r in rows):
            return None
        if any(len({r["features"][col] for r in rows}) < 2 for col in COLUMNS):
            return None
        return model.fit(
            rows,
            market=market,
            period="regulation",
            columns=COLUMNS,
            fitted_at=day.isoformat(),
            max_minutes=90,
            ridge=1.0,
        )

    def forecast(self, offer):
        """Only the pregame subset of a receipt is read. Settlement is a later, independent join."""
        comp = offer["competition"]
        stat = offer["stat"]
        if offer.get("sport") != "soccer" or comp not in COMPETITIONS:
            raise Excluded("competition")
        if stat not in SOURCES:
            raise Excluded("unsupported_stat")
        # The exact v1.1 branch in expansion_forecasts uses no scope_rule
        # for these domestic leagues. This is a competition rule, not a
        # default for unknown competitions, versionless quotes, or cups.
        scope_fields = (offer.get("settlement_scope"), offer.get("extra_time"))
        if scope_fields == ("regulation", "none"):
            basis = "explicit_regulation"
        elif (
            scope_fields == (None, None)
            and offer.get("model_version") == "expansion-count-predictive-v1.1"
            and offer.get("scope") == "full_game"
        ):
            basis = "count_v1_1_domestic_regulation"
        else:
            raise Excluded("scope_unverified")
        if (
            offer.get("scope") not in ("regulation", "full_game")
            or offer.get("history_scope") != "regulation"
        ):
            raise Excluded("scope_unverified")
        if (
            offer.get("identity_ok") is not True
            or not offer.get("offer_revision")
            or not offer.get("offer_key")
            or not offer.get("model_version")
            or offer.get("platform") not in ("underdog", "prizepicks")
            or type(offer.get("line")) not in (float, int)
            or not math.isfinite(offer["line"])
            or offer["line"] < 0
        ):
            raise Excluded("missing_identity")
        cut = model.time(offer["made_at"])
        event = offer["event_id"]
        pid = offer["player_id"]
        x = self.features(comp, event, pid, cut)
        if model.time(x["start_at"]) != model.time(offer["start"]):
            raise Excluded("offer_fixture_mismatch")
        art = self._trained(comp, stat, midnight(cut))
        if art is None:
            raise Excluded("insufficient_training")
        seed = int(
            hashlib.sha256(
                repr((VERSION, comp, event, pid, stat, x["features_known_at"], art["sha256"])).encode()
            ).hexdigest()[:8],
            16,
        )
        from sports.model import soccer_bridge
        project, options = model.project, {}
        if soccer_bridge.enabled():
            project = soccer_bridge.project_samples
            options = dict(confirmed_starter=bool(x["features"]["starter"]), market=stat, period="regulation")
        result = project(
            art,
            x["features"],
            known_at=x["features_known_at"],
            forecast_at=x["forecast_at"],
            start_at=x["start_at"],
            draws=10000,
            seed=seed,
            **options,
        )
        samples = result.pop("samples")
        push = int((samples == offer["line"]).sum())
        if len(samples) == push:
            raise Excluded("all_push")
        return dict(
            **result,
            **x,
            sport="soccer",
            market=stat,
            competition=comp,
            source=SOURCES[stat],
            period="regulation",
            scope_basis=basis,
            version=VERSION,
            training_n=art["training_rows"],
            fitted_at=art["fitted_at"],
            rate_per_90=result["rate_per_minute"] * 90,
            offer_key=offer["offer_key"],
            offer_revision=offer["offer_revision"],
            line=offer["line"],
            platform=offer["platform"],
            production_version=offer["model_version"],
            p_over=int((samples > offer["line"]).sum()) / (len(samples) - push),
            p_push=push / len(samples),
            grade_eligible=False,
        )
