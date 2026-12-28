"""Short-lived CBB facts for a renewed, unchanged PrizePicks market.

Only the worker can resolve against the current ESPN roster, schedule and
completed boxes. Member reads bind those facts to the exact worker generation
and offer. No previous model result, jersey or roster detail is serialized.
"""
import hashlib
import json
import os
import re

from offer_contracts import new_sports_prices as wire
from . import member as m
from .cbb_pending import _ESPN

NAME = ".cbb-verified-games-v1.bin"
SWITCH = "SPORTS_CBB_QUOTE_LINKS_1228"
LIMIT = 1_600_000
LIFE = 20 * 60
IDS = ("event_id", "player_id")
FIELDS = tuple(k for k in m.OFFER_KEYS if k != "observed_at")
BAD = (KeyError, TypeError, ValueError, AttributeError, IndexError, OSError, OverflowError, RecursionError)


def enabled(env):
    return all(e.get(k, "1") == "1" for e in (env, os.environ)
               for k in (SWITCH, "SPORTS_CBB_PENDING_LOGS", "SCOUT_QUOTE_HISTORY",
                         "SCOUT_NEWSPORT_CURRENT_QUOTES", "SCOUT_RESEARCH_1220"))


def _key(o):
    return wire.digest([o.get(k) for k in FIELDS])


def transitions(doc, now):
    """Reconsider the same complete capture when its analysis ages out."""
    due, cutoff = False, float("inf")
    for row in (doc or {}).get("rows", ()):
        try:
            if "forecast" in row and row["offer"]["platform"] == wire.PP:
                expires = wire.ts(row["join"]["forecast_confirmed_at"]) + m.FORECAST_MAX_AGE_S
                if expires <= now.timestamp():
                    due = True
                else:
                    cutoff = min(cutoff, expires)
        except BAD:
            continue
    return due, cutoff


def _valid(o):
    return (o["sport"] == "cbb" and o["platform"] == wire.PP and wire.valid(o)
            and o["variant"] == "standard" and o["scope"] == "full_game"
            and all(re.fullmatch(r"cbb:prizepicks:[1-9][0-9]*", o[k]) for k in IDS)
            and not o.get("pair") and set(o["sides"]) == {"over", "under"}
            and all(side == {"multiplier": None} for side in o["sides"].values()))


def _games(log, o, at):
    if (not all(_ESPN.fullmatch(log[k]) for k in IDS)
            or (log["stat"], log["scope"]) != (o["stat"], o["scope"])
            or not 0 < len(log["games"]) <= m.HISTORY_MAX or wire.ts(log["history_at"]) != at):
        return False
    seen = {log["event_id"]}
    for eid, start, club, value in log["games"]:
        if (not _ESPN.fullmatch(eid) or eid in seen or wire.ts(start) >= at
                or club is not None and type(club) not in (str, int)
                or not m._num(value) or value < 0 or int(value) != value):
            return False
        seen.add(eid)
        at = wire.ts(start)
    return True


class Proofs:
    def __init__(self):
        self.records = {}

    def observe(self, row, proof, at):
        """Called only after Pending.collect independently verified all three sources."""
        from .settle import identity_problem
        o, log = row["offer"], row["research_log"]
        if (not _valid(o) or identity_problem(o, proof, at=at)
                or any(proof[k] != log[k] for k in IDS) or not _games(log, o, wire.ts(at))):
            return
        oldest = min(wire.ts(proof["proof"][k]) for k in ("event_observed_at", "player_observed_at"))
        self.records[row["row_id"]] = (_key(o), oldest, log)

    def publish(self, directory, doc):
        from .nhl_pp_facts import _publish
        at, source = wire.ts(doc["built_at"]), doc["source"]["last_success"]
        records, links, anchors = {}, {}, set()
        left = LIMIT - 1024
        if (not source or not 0 <= at - wire.ts(source) < m.SOURCE_MAX_AGE_S
                or doc["feeds"].get(wire.PP, {}).get("state") != "ok"
                or any(doc["counts"].get(k) for k in ("research_unavailable", "duplicate_offer",
                                                       "not_examined_budget", "over_byte_cap", "over_row_cap"))):
            return 0
        feed = wire.ts(doc["feeds"][wire.PP]["at"])
        # Only already canonical rows authorize a link. A pending sibling
        # must independently prove its own games and both of the same IDs.
        for row in doc["rows"]:
            o = row["offer"]
            if o["platform"] != wire.PP or "forecast" not in row:
                continue
            identity = row["identity"]
            for k in IDS:
                key = (k, o[k])
                if links.setdefault(key, identity[k]) != identity[k]:
                    links[key] = None
            if (row["row_id"] in self.records and identity["source"] == "espn"
                    and all(identity[k] == self.records[row["row_id"]][2][k] for k in IDS)):
                anchors.add(tuple(o[k] for k in IDS))
        for row in doc["rows"]:
            try:
                rid, o = row["row_id"], row["offer"]
                key, oldest, log = self.records[rid]
                q = row.get("join") or row["quote"]
                if (key != _key(o) or not _valid(o) or rid != wire.rid(o) or feed != wire.ts(o["observed_at"])
                        or not 0 <= at - feed < m.QUOTE_MAX_AGE_S or not 0 <= at - oldest < m.SOURCE_MAX_AGE_S
                        or row.get("source_lock") or row.get("inferred_roster") or row.get("price_ladder_only")
                        or tuple(o[k] for k in IDS) not in anchors or any(links.get((k, o[k])) != log[k] for k in IDS)
                        or wire.ts(q["evaluated_at"]) != at or not at < wire.ts(q["expires_at"])
                        or q.get("quote_fresh", q.get("fresh")) is not True
                        or q.get("quote_observed_at", q.get("observed_at")) != o["observed_at"]
                        or ("forecast" not in row and (row.get("research_log") != log
                            or q.get("missing_reason") != "refresh_pending"))):
                    continue
                stop = min(at + LIFE, min(oldest, wire.ts(source)) + m.SOURCE_MAX_AGE_S)
                payload = [key, wire.digest(row), stop, log]
                size = len(m._canon(payload).encode()) + len(rid) + 6
                if size <= left:
                    records[rid] = payload
                    left -= size
            except BAD:
                continue
        _publish(directory / NAME, m._canon([doc["built_at"], source, records]).encode())
        return len(records)


def restore(directory, doc, prior, now):
    """Return copy-on-write rows and preserve each live quote's own expiry."""
    try:
        generation = prior["built_at"]
        at = wire.ts(generation)
        if not 0 <= now.timestamp() - at < LIFE:
            return doc
        with (directory / NAME).open("rb") as f:
            checksum, raw = f.read(32), f.read(LIMIT)
        if len(raw) + 32 > LIMIT or checksum != hashlib.sha256(raw).digest():
            return doc
        checked, source, records = json.loads(raw)
        if (checked != generation or source != prior["source"]["last_success"]
                or not 0 <= at - wire.ts(source) < m.SOURCE_MAX_AGE_S
                or not isinstance(records, dict) or not 0 < len(records) <= m.MAX_ROWS):
            return doc
        free = m.MAX_BYTES - 512 - len(m._canon(doc).encode())
        old = {r["row_id"]: r for r in prior["rows"]}
        feed = doc["feeds"][wire.PP]
        if len(old) != len(prior["rows"]) or feed["state"] != "ok":
            return doc
    except BAD:
        return doc
    rows, added, restored = list(doc["rows"]), 0, 0
    for i, row in enumerate(rows):
        try:
            rid, o = row["row_id"], row["offer"]
            if (rid not in records or "forecast" in row or row.get("source_lock") or row.get("link")
                    or row["quote"].get("missing_reason") != "refresh_pending" or row.get("price_ladder_only")):
                continue
            key, binding, stop, log = records[rid]
            q, seen = row["quote"], wire.ts(o["observed_at"])
            origin = old[rid].get("identity") or old[rid]["research_log"]
            if (not _valid(o) or key != _key(o) or rid != wire.rid(o) or binding != wire.digest(old[rid])
                    or any(log[k] != origin[k] for k in IDS) or old[rid].get("source_lock")
                    or wire.ts(feed["at"]) != seen or q["observed_at"] != o["observed_at"] or q["fresh"] is not True
                    or not wire.ts(old[rid]["offer"]["observed_at"]) <= seen <= wire.ts(q["evaluated_at"]) <= now.timestamp()
                    or not now.timestamp() < wire.ts(q["expires_at"]) < stop <= min(at + LIFE, wire.ts(source) + m.SOURCE_MAX_AGE_S)
                    or wire.ts(q["expires_at"]) > min(wire.ts(o["start"]), seen + m.QUOTE_MAX_AGE_S)
                    or not _games(log, o, at)
                    or set(log) != {"event_id", "player_id", "stat", "scope", "games", "history_at"}
                    or "research_log" in row and row["research_log"] != log):
                continue
            extra = {"link": {k: log[k] for k in IDS}}
            if "research_log" not in row:
                extra["research_log"] = log
            size = len(m._canon(extra).encode())
            if size <= free:
                rows[i] = dict(row, **extra)
                free -= size
                added += 1
                restored += int("research_log" in extra)
        except BAD:
            continue
    if not added:
        return doc
    counts = dict(doc["counts"], cbb_verified_links=added)
    if restored:
        counts["pending_history"] = counts.get("pending_history", 0) + restored
    return dict(doc, rows=rows, counts=counts, analysis_at=generation)
