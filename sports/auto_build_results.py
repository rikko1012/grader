"""Stat and side reliability from original full-game Results representatives.

This is a read-only, optional reduction of the same representatives that feed
the public chance bands. Verify price terms without pricing or ranking a pick.
A missing proof leaves the caller's fallback in force.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import lzma
import math
import os
import re
import sqlite3
import time
import zlib
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from offer_contracts import ab_display
from . import archive, auto_build_archive, identity, store
from .contracts import from_dict
from .model import GRADE_POLICY_VERSION, MODEL_VERSION, shown

VERSION = "ab-results-2"
MAX_PROPS = 4096
MAX_DAYS = 42
SECONDS = 6
STANDARD = frozenset({("prizepicks", "standard"), ("underdog", "balanced"), ("underdog", "standard")})


class _Unverified(ValueError):
    pass


def _need(valid, reason):
    if not valid:
        raise _Unverified(reason)


def _instant(value):
    at = datetime.fromisoformat(str(value))
    _need(at.tzinfo is not None, "clock")
    return at.astimezone(UTC)


def _iso(at):
    return at.isoformat().replace("+00:00", "Z")


def _numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def _models(league):
    """The same artifact hash and per-market calibration used by model.forward."""
    path = Path(__file__).parent / "model" / "artifacts" / f"sm1_{league}.json"
    data = json.loads(path.read_bytes())
    markets = data["markets"]
    code = hashlib.sha256(json.dumps(markets, sort_keys=True, default=float).encode()).hexdigest()[:16]
    _need(
        data["sport"] == league and data["model_version"] == MODEL_VERSION == "sm-1" and data["sha"] == code,
        "unknown_model",
    )
    return {
        stat: (f"sm-1:{code}", f"cal-1:{m['cal'][0]:g},{m['cal'][1]:g}", _instant(data["fitted_at"]))
        for stat, m in markets.items()
    }


def _proof(row, facts, models):
    """Verify the first display independently of reconstructed or corrected grades."""
    snapshot = row["as_shown"]
    side = row["lean"]
    versions = facts["versions"]
    _need(
        row["stat"] in models
        and facts["source"] == "board"
        and facts["kind"] == "first"
        and facts["forecast_id"] == row["forecast_id"]
        and facts["stat"] == row["stat"]
        and facts["line"] == row["line"]
        and facts["side"] == side
        and facts["platform"] in row["platforms"]
        and facts["offered"] == [True, True]
        and all(x is True for x in facts["offered"])
        and facts["grade"] in ("A", "B", "C", "Lean")
        and not facts.get("correction_seq")
        and not facts.get("corrected")
        and all(
            facts.get(k) == snapshot.get(k)
            for k in (
                "record_id",
                "platform",
                "side",
                "grade",
                "chance",
                "basis",
                "p_push",
                "reason",
                "shown_at",
            )
        ),
        "display_changed",
    )
    _need(
        versions.get("as") == shown.AS_VERSION == "sh-2"
        and versions.get("conf") == "cf-2"
        and versions.get("gp") == GRADE_POLICY_VERSION
        and not versions.get("shadow")
        and versions.get("sm3") in (None, "sm3-1", "sm3-2")
        and facts.get("reason") in (None, "cf", "pe", "pb"),
        "display_version",
    )
    cal = versions.get("cal")
    fallback = facts.get("reason") == "cf"
    _need(
        ab_display.supported(cal, facts["league"], row["stat"], versions.get("sm3"))
        and (cal != ab_display.NFL_RECEIVING or not fallback)
        and (versions.get("cf") == "cf-1" if fallback else not versions.get("cf"))
        and (not fallback or (cal and facts["grade"] == "Lean")),
        "display_version",
    )
    po, pu, push = facts["p_over"], facts["p_under"], facts["p_push"]
    _need(
        all(
            _numeric(v) and 0 <= v <= 1
            for v in (po, pu, push, facts["p_win"], facts["p_loss"], facts["chance"])
        )
        and abs(po + pu + push - 1) <= 0.000052
        and po + pu > 0,
        "display_mass",
    )
    win, lose = (po, pu) if side == "over" else (pu, po)
    basis = facts["basis"]
    _need(
        basis in ("incl_push", "excl_push")
        and (
            basis != "excl_push"
            or (facts["league"] == "nba" and versions.get("pbasis") == "pb-2" and push > 0)
        ),
        "display_basis",
    )
    conditional = win / (po + pu)
    stated = conditional if basis == "excl_push" else win
    _need(
        abs(facts["p_win"] - win) <= 0.000051
        and abs(facts["p_loss"] - lose) <= 0.000051
        and abs(facts["chance"] - stated) <= 0.000051
        and 0.5 <= conditional <= 1,
        "display_chance",
    )
    return conditional, cal, fallback


def _terms(offer):
    """The two actual side quotes, never a default payout for a missing price."""
    sides = offer.sides
    _need(all(s.price is None and s.bid is None and s.ask is None for s in sides), "price_terms")
    if offer.platform == "prizepicks" and all(
        s.price_format == "none" and s.multiplier is None for s in sides
    ):
        return "no_modifier"
    _need(
        all(s.price_format == "payout_multiplier" and _numeric(s.multiplier) and s.multiplier == 1 for s in sides),
        "price_terms",
    )
    return "1x/1x"


def _profile(row, facts, fc, offer, version):
    """No shifted offer, inferred side, alternate payout or mismatched player."""
    platform = facts["platform"]
    fid = row["forecast_id"]
    rid = facts["record_id"]
    at = _instant(row["forecast_at"])
    _need(
        fc.model_version == row["model"] == MODEL_VERSION
        and (fc.artifact_version, fc.calibration_version) == version[:2]
        and fc.grade_policy_version == GRADE_POLICY_VERSION
        and at >= version[2],
        "forecast_version",
    )
    _need(
        fc.forecast_id == fid == "fc-" + fc.content_hash()[:24]
        and tuple(fc.offer_snapshot_ids) == (rid,)
        and tuple(fc.input_snapshot_ids) == (rid,)
        and fc.scope == offer.scope == "full_game"
        and fc.league == offer.league == facts["league"]
        and fc.player_id == offer.player_id == row["player_id"]
        and fc.player_key == offer.player_key
        and fc.event_id == offer.event_id == row["event_id"]
        and fc.stat == offer.stat == row["stat"]
        and fc.line == offer.line == row["line"]
        and _numeric(offer.line)
        and fc.forecast_at == row["forecast_at"],
        "identity",
    )
    _need(
        (platform, offer.variant) in STANDARD
        and platform == offer.platform
        and offer.team
        and offer.offer_id
        and offer.availability == "open"
        and offer.promotional is False
        and offer.listed_time_kind == "start"
        and len(offer.sides) == len(fc.sides_available) == 2
        and set(fc.sides_available) == {"over", "under"}
        and {s.side for s in offer.sides if s.offered is True} == {"over", "under"},
        "offer",
    )
    # Only the revision varies within an exact ID. Do not compile a new
    # regular expression for every distinct immutable offer.
    prefix = f"offer:{platform}:{offer.offer_id}:r"
    suffix = ":" + offer.content_hash()[:10]
    _need(
        isinstance(rid, str)
        and len(rid) > len(prefix) + len(suffix)
        and rid.startswith(prefix)
        and rid.endswith(suffix)
        and re.fullmatch(r"[1-9]\d*", rid[len(prefix) : -len(suffix)]),
        "offer_hash",
    )
    _need(
        _instant(offer.observed_at) <= _instant(offer.known_at) <= at
        and _instant(fc.observed_at)
        <= _instant(fc.known_at)
        <= at
        <= _instant(facts["shown_at"])
        <= _instant(facts["written_at"])
        < _instant(offer.listed_start_utc),
        "offer_clock",
    )
    if not facts["versions"].get("cal") or facts.get("reason") == "cf":
        _need(
            abs(fc.p_over - facts["p_over"]) <= 0.000001 and abs(fc.p_under - facts["p_under"]) <= 0.000001,
            "raw_chance",
        )
    _need(abs(fc.p_push - facts["p_push"]) <= 0.000051, "push_mass")
    if facts["versions"].get("cal") == ab_display.NFL_RECEIVING:
        from .model import nflpa

        # Replay the original main-line correction from this exact immutable
        # forecast. A matching version string alone is not evidence.
        corrected = nflpa.adjust(fc.stat, fc.p_over, fc.p_under, fc.p_push, fc.projection_mean, fc.line, True, ())
        _need(
            at >= ab_display.FIRST_FORECAST and corrected and not corrected.get("calfb")
            and corrected["v"] == ab_display.NFL_RECEIVING
            and abs(corrected["po"] - facts["p_over"]) <= 0.000001
            and abs(corrected["pu"] - facts["p_under"]) <= 0.000001,
            "display_correction",
        )
    return offer.platform, offer.variant, _terms(offer), facts["versions"].get("sm3")


def _history(con, kind, column, key, limit):
    # Indexed canonical facts only. Restrict dynamic names to internal fixed pairs.
    _need(
        (kind, column) in (("event", "event_id"), ("membership", "player_id"), ("team", "source_key")),
        "history_key",
    )
    index = {"team": "records_ident", "event": "records_event", "membership": "records_player"}[kind]
    statements = con.execute(
        f"SELECT payload, known_at, source, source_key FROM records INDEXED BY {index} "
        f"WHERE kind=? AND {column}=? AND source=? AND late=0 ORDER BY revision DESC LIMIT ?",
        (kind, key, "canonical" if kind == "team" else "espn", limit + 1),
    ).fetchall()
    _need(len(statements) <= limit, "ambiguous_history")
    values = []
    for payload, known, source, source_key in statements:
        record = from_dict(store._unpack(payload))
        when = _instant(known)
        _need(
            record.KIND == kind
            and record.identity() == (source, source_key)
            and (not record.known_at or _instant(record.known_at) == when)
            and (not record.observed_at or _instant(record.observed_at) <= when),
            "history_identity",
        )
        values.append((when, record))
    return values


def _teams(con, league, cutoff):
    """Resolve an offer's dated team against the pregame roster and both teams on the schedule."""
    read = lru_cache(maxsize=512)(lambda kind, field, key: _history(con, kind, field, key, 128))

    def at_clock(kind, field, key, at):
        return next((v for when, v in read(kind, field, key) if when <= at), None)

    def confirm(offer, at, displayed, written):
        eid, pid = offer.event_id, offer.player_id
        game = at_clock("event", "event_id", eid, at)
        final = at_clock("event", "event_id", eid, cutoff)
        _need(
            game
            and final
            and game.league == final.league == league
            and game.event_id == final.event_id == eid
            and game.status == "scheduled"
            and final.status == "final"
            and not game.reschedules
            and not final.reschedules
            and game.start_source == final.start_source == "espn"
            and (game.home_team_id, game.away_team_id) == (final.home_team_id, final.away_team_id)
            and game.home_team_id
            and game.away_team_id
            and game.home_team_id != game.away_team_id,
            "schedule",
        )
        start = _instant(game.start_utc)
        listed = _instant(offer.listed_start_utc)
        _need(
            start == _instant(final.start_utc)
            and abs((listed - start).total_seconds()) <= 900
            and at <= displayed <= written < min(start, listed),
            "start",
        )
        # A trade can close an earlier interval. Confirm the same roster at
        # forecast, first display and pregame lock, ignoring post-lock updates.
        memberships = read("membership", "player_id", pid)

        def teams_at(clock, *, exclusive=False):
            history = {}
            for known, m in memberships:
                available = known < clock if exclusive else known <= clock
                if available and m.source == "espn" and m.player_id == pid:
                    history.setdefault(m.identity(), m)
            return {
                m.team_id
                for m in history.values()
                if _instant(m.valid_from) <= start and (not m.valid_to or start < _instant(m.valid_to))
            }

        active = teams_at(at)
        _need(
            len(active) == 1
            and active <= {game.home_team_id, game.away_team_id}
            and active
            == teams_at(displayed)
            == teams_at(written)
            == teams_at(min(start, listed), exclusive=True),
            "membership",
        )
        teams = []
        for tid in (game.home_team_id, game.away_team_id):
            team = at_clock("team", "source_key", tid, at)
            _need(
                team
                and team.league == league
                and team.team_id == tid
                and re.fullmatch(league + r":team:espn:[1-9][0-9]*", tid),
                "teams",
            )
            teams.append({"id": tid.rsplit(":", 1)[1], "abbr": team.abbr})
        names = identity.Teams(league, teams)
        _need(
            len(names.by_abbr) == 2 and names.resolve(offer.team, start.date().isoformat()) in active,
            "offer_team",
        )
        return start

    return confirm


def _settled(con, row, offer, start, cutoff):
    """Only the shown side, exact stored line and latest authoritative settlement are admissible."""
    side = row["lean"]
    key = (offer.platform, f"{offer.offer_id}|{side}")
    result = con.execute(
        "SELECT payload,known_at,revision,record_id FROM records WHERE kind='settlement' AND late=0 "
        "AND source=? AND source_key=? ORDER BY revision DESC LIMIT 1",
        key,
    ).fetchone()
    _need(result, "settlement_missing")
    raw, known, revision, rid = result
    s = from_dict(store._unpack(raw))
    _need(
        s.KIND == "settlement"
        and s.identity() == key
        and s.source == "espn"
        # Delayed responses increment the append-only index, never the
        # authoritative supersession chain. Verify this exact saved payload.
        and 1 <= s.revision <= revision
        and rid == f"settlement:{key[0]}:{key[1]}:r{revision}:{s.content_hash()[:10]}"
        and s.event_id == offer.event_id
        and s.player_id == offer.player_id
        and s.stat == offer.stat
        and s.line == offer.line
        and s.source_ref
        and s.side == side
        and s.status in ("win", "loss", "push")
        and _numeric(s.source_value)
        and s.source_value == row["actual"]
        and s.outcome == row["outcome"],
        "settlement_identity",
    )
    actual = s.source_value
    outcome = "over" if actual > offer.line else "under" if actual < offer.line else "push"
    status = "push" if outcome == "push" else "win" if outcome == side else "loss"
    _need(outcome == s.outcome and s.status == status == row["lean_result"], "settlement_value")
    through = _instant(s.settled_at)
    _need(
        start < through <= _instant(s.known_at) == _instant(known) <= cutoff
        and start < _instant(s.observed_at) <= _instant(known),
        "settlement_time",
    )
    return through


def _clock(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError("auto-build proof budget")


def _records(con, ids, kind, deadline, sample):
    """Bounded indexed hot reads. Cold offers stream by file, never through the shared archive LRU."""
    ids = list(dict.fromkeys(ids))
    hits = set()
    columns = "league,event_id,player_id,stat,known_at"

    def matches(record, values):
        return record.KIND == kind and tuple(values) == (
            record.league,
            record.event_id,
            record.player_id,
            record.stat,
            record.known_at,
        )

    for i in range(0, len(ids), 128):
        _clock(deadline)
        part = ids[i : i + 128]
        query = (
            f"SELECT record_id,payload,{columns} FROM records INDEXED BY records_rid WHERE kind=? AND late=0 AND record_id IN ("
            + ",".join("?" * len(part))
            + ")"
        )
        for rid, payload, *indexed in con.execute(query, (kind, *part)):
            hits.add(rid)
            rec = from_dict(store._unpack(payload))
            if matches(rec, indexed):
                yield rid, rec
    if kind != "offer" or len(hits) == len(ids):
        return
    sample.stage = "archive_index"
    cold = {}
    for rid in ids:
        if rid not in hits:
            _clock(deadline)
            number = archive._archived_rid(con, rid)
            if number is not None:
                cold[number] = rid
    metadata = {}
    numbers = list(cold)
    for i in range(0, len(numbers), 128):
        _clock(deadline)
        part = numbers[i : i + 128]
        # The view spans hot records and both archive formats. A kind filter
        # makes SQLite choose the league indexes and walk ALL offers for every
        # 128 requested ids. Seek each primary key first, then require exactly
        # the same kind, eligibility and immutable revision before decoding.
        query = (
            f"SELECT rid,record_id,kind,late,{columns} FROM records_meta_all "
            "WHERE rid IN (" + ",".join("?" * len(part)) + ")"
        )
        for number, rid, row_kind, late, *indexed in con.execute(query, part):
            if row_kind == kind and late == 0 and cold.get(number) == rid:
                metadata[number] = indexed
    sample.stage = "archive"
    for number, payload in auto_build_archive.read(con, sample.league, metadata, cold, deadline):
        _clock(deadline)
        offer = from_dict(store._unpack(payload))
        if matches(offer, metadata[number]):
            yield cold[number], offer


def _summaries(units):
    """A deciding event contributes one equal-weight average within each exact cell."""
    grouped = defaultdict(lambda: defaultdict(list))
    for dimensions, eid, status, conditional, through in units:
        grouped[dimensions][eid].append((status, conditional, through))
    out = []
    for dimensions, events in grouped.items():
        wins = losses = pushes = 0
        printed, observed = [], []
        through = None
        for points in events.values():
            event = []
            for status, chance, settled in points:
                through = max(through or settled, settled)
                if status == "push":
                    pushes += 1
                    continue
                wins += status == "win"
                losses += status == "loss"
                event.append((chance, int(status == "win")))
            if event:
                printed.append(math.fsum(p for p, _ in event) / len(event))
                observed.append(sum(w for _, w in event) / len(event))
        n = len(printed)
        if not n:
            continue
        model, stat, side, period, band, artifact, calibration, basis, display, fallback, terms = dimensions
        platform, variant, payout_terms, sm3 = terms
        out.append(
            {
                "model": model,
                "stat": stat,
                "side": side,
                "period": period,
                "band": band,
                "artifact": artifact,
                "calibration": calibration,
                "shown_basis": basis,
                "display_cal": display,
                "uncalibrated": fallback,
                "platform": platform,
                "variant": variant,
                "payout_terms": payout_terms,
                "sm3": sm3,
                "matches": n,
                "n": wins + losses,
                "wins": wins,
                "losses": losses,
                "pushes": pushes,
                "printed": round(math.fsum(printed) / n, 8),
                "observed": round(math.fsum(observed) / n, 8),
                "through": _iso(through),
            }
        )
    return sorted(
        out,
        key=lambda r: (
            r["stat"],
            r["side"],
            r["band"],
            r["shown_basis"],
            r["display_cal"] or "",
            r["uncalibrated"],
            r["platform"],
            r["variant"],
            r["payout_terms"],
            r["sm3"] or "",
        ),
    )


class Reliability:
    """Use only the public one-per-prop selections. Never revisit alternate lines after seeing the result."""

    def __init__(self, league, now, bands):
        self.enabled = league in ("nba", "nfl") and os.getenv("SPORTS_AUTO_BUILD_RESULTS", "1") == "1"
        try:
            self.at = _instant(now)
        except (ValueError, TypeError):
            self.enabled = False
        self.league, self.bands = league, bands
        self.heap = []
        self.scanned = 0
        self.rejected = Counter()
        self.progress = dict(offers=0, price_vetoes=0, forecast_candidates=0, display_ids=0,
                             forecasts=0, settlements=0, verified=0, batches=0)

    def add(self, row):
        if not self.enabled or row.get("model") != MODEL_VERSION or row.get("status") != "settled":
            return
        if not row.get("as_shown") or row.get("lean") not in ("over", "under"):
            return
        self.scanned += 1
        try:
            born = _instant(row["forecast_at"])
            _need(
                0 < (self.at - born).total_seconds() <= MAX_DAYS * 86400
                and born < _instant(row["settled_at"]) <= self.at,
                "outside_window",
            )
            _need(
                re.fullmatch(self.league + r":espn:[1-9][0-9]*", row["event_id"])
                and re.fullmatch(self.league + r":player:espn:[1-9][0-9]*", row["player_id"])
                and re.fullmatch(r"fc-[0-9a-f]{24}", row["forecast_id"])
                and row["as_shown"]["record_id"]
                and row["as_shown"]["platform"] in ("prizepicks", "underdog"),
                "unverified_identity",
            )
            _need(
                row["as_shown"]["side"] == row["lean"] and not row["as_shown"].get("corrected"),
                "display_changed",
            )
            # The string tiebreak and sequence avoid ever comparing row dictionaries.
            item = (born, row["forecast_id"], self.scanned, row)
            if len(self.heap) < MAX_PROPS:
                heapq.heappush(self.heap, item)
            else:
                heapq.heappushpop(self.heap, item)
                self.rejected["bounded_window"] += 1
        except _Unverified as exc:
            self.rejected[str(exc)] += 1
        except (TypeError, KeyError, ValueError, OverflowError, AttributeError):
            self.rejected["invalid"] += 1

    def _units(self, con, deadline):
        models = _models(self.league)
        team = _teams(con, self.league, self.at)
        selected = {}
        for _, fid, _, r in sorted(self.heap):
            key = (r["event_id"], r["player_id"], r["stat"], r["model"], r["as_shown"]["platform"])
            if key in selected:
                self.rejected["duplicate_prop"] += 1
                continue
            selected[key] = r
        self.heap.clear()
        rows = {r["forecast_id"]: r for r in selected.values()}
        # Only this bounded set is rechecked. The immutable offer ID is needed because
        # the later settlement may refer to a different line for the same provider key.
        ids = [r["as_shown"]["record_id"] for r in rows.values()]
        self.stage = "offers"
        offers = {}
        for rid, offer in _records(con, ids, "offer", deadline, self):
            offers[rid] = offer
            self.progress["offers"] += 1
        _clock(deadline)
        self.stage = "prices"
        # Selection and the one-per-platform tie break have already finished.
        # Keep one player's proofs together in the build-local history LRU.
        all_ids = []
        for pos, (fid, r) in enumerate(rows.items()):
            if pos % 128 == 0:
                _clock(deadline)
            snapshot = r["as_shown"]
            offer = offers.get(snapshot["record_id"])
            # Reject-only shortcut after selection. An ineligible original price
            # cannot be repaired by reading its forecast or a later quote.
            if offer and offer.platform == snapshot["platform"]:
                try:
                    _terms(offer)
                except _Unverified as exc:
                    self.rejected[str(exc)] += 1
                    self.progress["price_vetoes"] += 1
                    continue
                except (AttributeError, TypeError, OverflowError):
                    pass  # Leave malformed records to the full checks below.
            all_ids.append(fid)
        all_ids.sort(key=lambda fid: (rows[fid]["player_id"], rows[fid]["event_id"]))
        self.progress["forecast_candidates"] = len(all_ids)
        for i in range(0, len(all_ids), 128):
            _clock(deadline)
            fids = all_ids[i : i + 128]
            self.stage = "displays"
            shown_rows = shown.as_shown_many(fids)
            self.progress["display_ids"] += len(fids)
            _clock(deadline)
            self.stage = "forecasts"
            for fid, fc in _records(con, fids, "forecast", deadline, self):
                self.progress["forecasts"] += 1
                _clock(deadline)
                row = rows[fid]
                try:
                    self.stage = "proof"
                    facts = shown_rows.get(fid)
                    _need(facts and facts["league"] == self.league, "missing_display")
                    p, display, fallback = _proof(row, facts, models)
                    offer = offers.get(facts["record_id"])
                    _need(offer, "missing_offer")
                    version = models[row["stat"]]
                    terms = _profile(row, facts, fc, offer, version)
                    _clock(deadline)
                    self.stage = "roster"
                    start = team(
                        offer,
                        _instant(row["forecast_at"]),
                        _instant(facts["shown_at"]),
                        _instant(facts["written_at"]),
                    )
                    _clock(deadline)
                    self.stage = "outcome"
                    self.progress["settlements"] += 1
                    through = _settled(con, row, offer, start, self.at)
                    self.progress["verified"] += 1
                    band = next(label for lo, hi, label in self.bands if lo <= p < hi)
                    dims = (
                        row["model"],
                        row["stat"],
                        row["lean"],
                        fc.scope,
                        band,
                        *version[:2],
                        facts["basis"],
                        display,
                        fallback,
                        terms,
                    )
                    yield dims, row["event_id"], row["lean_result"], p, through
                except _Unverified as exc:
                    self.rejected[str(exc)] += 1
                except (TypeError, KeyError, ValueError, OverflowError, AttributeError, StopIteration):
                    self.rejected["invalid"] += 1
                _clock(deadline)
                self.stage = "forecasts"
            self.progress["batches"] += 1
        if self.progress["forecasts"] < len(all_ids):
            self.rejected["missing_forecast"] += len(all_ids) - self.progress["forecasts"]
        self.stage = "summary"

    def result(self, con, *, until=None):
        if not self.enabled or not self.scanned:
            return {}
        # Omit the whole comparison on an incomplete read. Never report whichever
        # rows happened to come back first as a comprehensive matched sample.
        self.stage = "setup"
        failure = None
        try:
            start = time.monotonic()
            deadline = start + SECONDS
            if until is not None and SECONDS > 0 and os.getenv("SPORTS_AB_RESUME_1215", "1") == "1":
                # Only the warm scheduled build may use idle headroom. Keep the
                # original six-second window on cold starts and one-off reads.
                # A nearly full NBA sample can take longer than a minute to
                # verify on disk. Borrow only from this league's existing
                # idle window. Other jobs, cold reads and row caps stay fixed.
                limit = 120 if self.league == "nba" and self.scanned > MAX_PROPS // 2 else 60
                deadline = max(deadline, min(until, start + limit))
            cells = _summaries(self._units(con, deadline))
            _clock(deadline)
        except (
            sqlite3.Error,
            OSError,
            EOFError,
            ValueError,
            TypeError,
            LookupError,
            OverflowError,
            AttributeError,
            shown.AsShownReadError,
            lzma.LZMAError,
            zlib.error,
        ) as exc:
            # Publish only a bounded cause and location. Never send exception text.
            reason = (
                "timeout"
                if isinstance(exc, TimeoutError)
                else ("database" if isinstance(exc, sqlite3.Error) else "unreadable")
            )
            failure = {"stage": self.stage, "type": reason}
            cells = []
            self.rejected = Counter(incomplete_read=self.scanned)
        audit = {
            "scanned": self.scanned,
            "accepted": self.scanned - sum(self.rejected.values()),
            "rejected": dict(sorted(self.rejected.items())),
            "max_props": MAX_PROPS,
            "days": MAX_DAYS,
        }
        if failure:
            audit["failure"] = failure
            audit["progress"] = dict(self.progress, elapsed_ms=round((time.monotonic() - start) * 1000))
        return {
            "auto_build": {
                "version": VERSION,
                "sport": self.league,
                "as_of": _iso(self.at),
                "basis": "as_shown_decided",
                "cells": cells,
                "audit": audit,
            }
        }
