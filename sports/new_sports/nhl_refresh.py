"""Independently dated NHL game facts for complete, current standard inventories.

The worker sees the full official proof. The quote reader sees only completed
games, their original cutoff and a binding to one exact provider market. A
new worker generation supersedes *all* these facts, including on a refusal.
"""
import hashlib
import json
import re

from offer_contracts import new_sports_prices as wire, nhl_period
from . import member as m


NAME = ".nhl-standard-games-v1.bin"
SWITCH = "SCOUT_NHL_HISTORY_1228"
LIMIT = 3 * 1024 * 1024
LIFE = 20 * 60   # since the worker read, never since a price change
BAD = (KeyError, ValueError, TypeError, AttributeError, IndexError, OSError, OverflowError, RecursionError)
IDS = ("event_id", "player_id")
ROLES = {"F": ("C", "L", "R"), "D": ("D",), "LW": ("L",), "RW": ("R",), "C": ("C",), "G": ("G",)}
FIELDS = tuple(k for k in m.OFFER_KEYS if k not in ("line", "sides", "revision", "observed_at"))
UD_PLAYER = re.compile(r"nhl:underdog:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def _key(o):
    # Include offer ID, provider IDs, team, role, opponent, period and start.
    # Display names alone and retired/relisted IDs can never find a match.
    return wire.digest([o[k] for k in FIELDS])


def _games(row, link, at):
    o = row["offer"]
    if "forecast" in row:
        if (o["scope"] != "full_game" or o["stat"] in ("pp_skater_fantasy", "fantasy_points")
                or row["identity"]["source"] != "nhl" or not row["identity"]["proof_sha256"]
                or row["join"]["forecast_receipt_id"] != row["forecast"]["id"]
                or row["join"]["offer_revision"] != o["revision"]
                or any(row["identity"][k] != link[k] for k in IDS)):
            return
        games = [[g["event_id"], g["start"], None, g["value"]] for g in row["history"]["games"]]
        log = dict(link, stat=o["stat"], scope=o["scope"], games=games)
    else:
        raw = row["research_log"]
        # A pending quote is eligible only when this very worker resolved
        # today's skater and read the games himself (nhl_pending.observe).
        pending = row["quote"].get("missing_reason") == "refresh_pending"
        if ((pending and wire.ts(raw["history_at"]) != at)
                or (not pending and (row["quote"].get("missing_reason") or raw.get("history_at")))
                or any(raw[k] != link[k] for k in IDS)
                or any(raw[k] != o[k] for k in ("stat", "scope"))
                or any(raw.get(k) for k in ("schedule_difference", "prior_only", "participants",
                                             "late_roster_at", "pregame_at", "pp_final", "nhl_1p"))):
            return
        games = raw["games"]
        log = dict(link, stat=o["stat"], scope=o["scope"], games=games)
        if raw.get("verified_splits") is True:
            log["verified_splits"] = True
        if o["scope"] != "full_game" and not (o["platform"] == wire.UD and o["scope"] == "first_period"
                and o["stat"] == "shots_on_goal" and log.get("verified_splits")):
            return
        if o["stat"] == "pp_skater_fantasy":
            from offer_contracts import nhl_market
            if not nhl_market.checked(row):
                return
            log["skater"] = raw["skater"]  # exact offer-bound scoring parts, never resealed
    if not 0 < len(games) <= m.HISTORY_MAX:
        return
    seen = {link["event_id"]}
    for eid, start, opponent, value in games:
        when = wire.ts(start)
        if (not nhl_period.OFFICIAL.fullmatch(eid) or eid in seen or when >= at or not m._num(value)
                or opponent is not None and type(opponent) not in (str, int)):
            return
        seen.add(eid)
        at = when
    return log


class Proofs:
    """Worker only. Capture the clocks before the full proof is discarded."""
    def __init__(self):
        self.verified = {}
        self.links = {}

    def observe(self, row, proof, at, receipt=None):
        from .settle import identity_problem
        try:
            o = row["offer"]
            facts = proof["proof"]
            if (proof["source"] != "nhl" or identity_problem(o, proof, at=at)
                    or not all(nhl_period.OFFICIAL.fullmatch(proof[k]) for k in IDS)
                    or facts.get("roster_basis") or facts.get("delayed_slot")):
                return
            for k in IDS:
                key = (k, o[k])
                if self.links.setdefault(key, proof[k]) != proof[k]:
                    self.links[key] = None
            if (wire.ts(proof["source_start"]) != wire.ts(o["start"])
                    or o["platform"] == wire.PP and not all(nhl_period.PROVIDER.fullmatch(o[k]) for k in IDS)
                    or o["platform"] == wire.UD and not (UD_PLAYER.fullmatch(o["player_id"])
                        and re.fullmatch(r"nhl:underdog:[1-9][0-9]*", o["event_id"]))
                    or proof["role"] not in ROLES.get(o["role"], ())
                    or not proof["team_id"] or not proof["opponent_id"]
                    or str(proof["team_id"]) == str(proof["opponent_id"])):
                return
            if "forecast" in row:
                # A game in the worker's own rate inputs must already have
                # been known to the original forecast in this exact scope.
                made = wire.ts(receipt["forecast_at"])
                games = [g for g in receipt["inputs"] if "rate" in g["used_for"]]
                if (len({g["event_id"] for g in games}) != len(games)
                        or any(g["scope"] != o["scope"] or not wire.ts(g["start"]) < wire.ts(g["known_at"]) <= made
                               for g in games)):
                    return
            oldest = min(wire.ts(facts[k]) for k in ("event_observed_at", "player_observed_at"))
            self.verified[row["row_id"]] = (_key(o), oldest, {k: proof[k] for k in IDS})
        except BAD:
            return

    def publish(self, directory, doc):
        from .nhl_pp_facts import _publish
        at, source = wire.ts(doc["built_at"]), doc["source"]["last_success"]
        evaluated = m._instant(doc["built_at"])
        records = {}
        free = LIMIT - 1024
        source_at = wire.ts(source) if source else None
        rows = doc["rows"] if source_at is not None and 0 <= at - source_at < m.SOURCE_MAX_AGE_S else ()
        for row in rows:
            try:
                rid, o = row["row_id"], row["offer"]
                key, oldest, link = self.verified[rid]
                meta = row.get("join") or row["quote"]
                feed = doc["feeds"][o["platform"]]
                if (key != _key(o) or rid != wire.rid(o) or not wire.valid(o) or o["variant"] != "standard"
                        or row.get("source_lock") or row.get("inferred_roster") or row.get("price_ladder_only")
                        or not 0 <= at - oldest < m.SOURCE_MAX_AGE_S
                        or any(self.links.get((k, o[k])) != link[k] or
                               row.get("link", {}).get(k, link[k]) != link[k] for k in IDS)
                        or feed["state"] != "ok" or wire.ts(feed["at"]) != wire.ts(o["observed_at"])
                        or not m._offer_ok("nhl", o["platform"], o, evaluated, {})
                        or wire.ts(meta["evaluated_at"]) != at or wire.ts(meta["expires_at"]) <= at
                        or meta.get("quote_observed_at", meta.get("observed_at")) != o["observed_at"]
                        or meta.get("quote_fresh", meta.get("fresh")) is not True):
                    continue
                log = _games(row, link, at)
                if log:
                    stop = min(at + LIFE, min(oldest, source_at) + m.SOURCE_MAX_AGE_S)
                    # Preserve exactly the official identifiers visible on the
                    # original card. A provider-only ID stays provider-only.
                    linked = IDS if "forecast" in row else [k for k in IDS if k in row.get("link", {})]
                    data = [key, wire.ts(o["observed_at"]), stop, wire.digest(o["revision"]),
                            wire.digest([o["line"], o["sides"]]), linked, log]
                    size = len(m._canon(data)) + len(rid) + 6
                    if size <= free:
                        records[rid] = data
                        free -= size
            except BAD:
                continue
        _publish(directory / NAME, m._canon([doc["built_at"], records]).encode())
        return len(records)


def restore(directory, doc, generation, now):
    """Serve facts only with a complete live capture. No database, model or prior quote reads."""
    try:
        at = wire.ts(generation)
        if not 0 <= now.timestamp() - at < LIFE:
            return
        with (directory / NAME).open("rb") as f:
            checksum, raw = f.read(32), f.read(LIMIT)
        if len(raw) + 32 > LIMIT or checksum != hashlib.sha256(raw).digest():
            return
        checked, records = json.loads(raw)
        if checked != generation or not isinstance(records, dict) or not 0 < len(records) <= m.MAX_ROWS:
            return
        free = m.MAX_BYTES - 512 - len(m._canon(doc))
    except BAD:
        return
    added = linked_rows = 0
    quote_only = doc.get("analysis_at") is None
    for row in doc["rows"]:
        if free < 256:
            break
        try:
            o, q, rid = row["offer"], row["quote"], row["row_id"]
            if (q.get("missing_reason") != "refresh_pending" or row.get("source_lock")
                    or "forecast" in row or "link" in row):
                continue
            if quote_only and "research_log" in row or not quote_only and "research_log" not in row:
                continue
            key, previous, stop, revision, price, linked, log = records[rid]
            seen = wire.ts(o["observed_at"])
            # Evidence must remain valid for the entire life of this live quote,
            # including cached cards. Price changes require a new revision.
            same = price == wire.digest([o["line"], o["sides"]])
            if (key != _key(o) or not wire.valid(o) or rid != wire.rid(o)
                    or not previous <= seen <= now.timestamp() < wire.ts(q["expires_at"]) < stop <= at + LIFE
                    or same != (revision == wire.digest(o["revision"])) or not same and previous == seen
                    or not all(nhl_period.OFFICIAL.fullmatch(log[k]) for k in IDS)
                    or any(log[k] != o[k] for k in ("stat", "scope"))):
                continue
            extra = {"link": {k: log[k] for k in linked}} if linked else {}
            history = dict(log, history_at=checked)
            if quote_only:
                extra["research_log"] = history
            elif not extra or row["research_log"] != history:
                # A fresh worker's normal _past checks remain authoritative.
                # Only the missing original link may be attached in this case.
                continue
            if "skater" in log:
                from offer_contracts import nhl_market
                if not same or not nhl_market.checked(dict(row, **extra)):
                    continue
            size = len(m._canon(extra))
            if size <= free:
                row.update(extra)
                free -= size
                added += 1
                linked_rows += bool(linked)
        except BAD:
            continue
    if linked_rows:
        doc["counts"]["nhl_verified_links"] = linked_rows
    if added and quote_only:
        doc["analysis_at"] = checked
        doc["counts"].update(nhl_verified_history=added, pending_history=added)
