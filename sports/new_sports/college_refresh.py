"""Completed college games for an identical, newly observed offer during a member build gap.

Only the worker sees ESPN identity evidence. It seals the games already
attached to bare rows, never a projection, forecast or supporting price.
One index belongs to one member publication. A renewal cannot seed another.
"""
import hashlib
import json
import os
import re

from offer_contracts import new_sports_prices as wire
from . import member as m

NAME = ".college-game-proof-1229.bin"
SWITCH = "SPORTS_COLLEGE_QUOTE_HISTORY_1229"
LIMIT = 384 * 1024
MAX = 3000
LIFE = 20 * 60  # same worker proof window as cbb_refresh, measured from the original check
BAD = (KeyError, TypeError, ValueError, AttributeError, IndexError, OSError, OverflowError, RecursionError)
IDS = ("event_id", "player_id")
ROLES = {"cfb": ("QB", "WR", "RB", "TE", "K"), "cbb": ("G", "F", "C")}
# Exact Underdog labels carried by the December 29 basketball board.
# Only reject contradictions. Never infer a stat, period or player from a label.
BASKETBALL = {"Pts + Rebs + Asts": "pra", "Points + Rebounds": "pr", "Rebounds + Assists": "ra",
              "Points + Assists": "pa", "3-Pointers Made": "threes", "Blocks": "blocks"}
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
FIELDS = ("event_id", "player_id", "stat", "scope", "games", "verified_splits")


def enabled(env):
    return all(e.get(k, "1") == "1" for e in (env, os.environ)
               for k in (SWITCH, "SCOUT_QUOTE_HISTORY", "SCOUT_NEWSPORT_CURRENT_QUOTES", "SCOUT_RESEARCH_1220"))


def _stamp(path):
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _sources(directory):
    # Discovery publishes calendar and roster pages by atomic replacement.
    # Any catalog change or new game data requires a new ordinary worker join.
    stamps = [_stamp(directory / name) for name in ("calendar", "rosters", "history.db")]
    for name in ("history.db-wal", "splits/history.db", "splits/history.db-wal"):
        try:
            stamp = _stamp(directory / name)
            # A read-only SQLite open may create a WAL with zero frames.
            stamps.append(None if name.endswith("-wal") and not stamp[2] else stamp)
        except FileNotFoundError:
            stamps.append(None)
    return stamps


def _generation(doc):
    return wire.digest([m.SCHEMA, m.VERSION, doc["sport"], doc["built_at"], doc["feeds"], doc["source"],
                        doc["model"], doc["protocol"], os.getenv("SPORTS_CFB_SUFFIX_1223", "1")])


def _seal(row, offer):
    log = row["research_log"]
    return wire.digest([offer, row["quote"], row.get("link"), [log.get(k) for k in FIELDS]])


class Proofs:
    def __init__(self, directory):
        self.directory, self.records = directory, {}
        try:
            self.sources = _sources(directory)
        except BAD:
            self.sources = None

    def observe(self, row, proof, at):
        """Only called after an independent worker resolution and a successful game log join."""
        if not self.sources or len(self.records) >= MAX:
            return
        try:
            from .settle import identity_problem
            o, q, log = row["offer"], row["quote"], row["research_log"]
            facts = proof["proof"]
            if (q.get("missing_reason") or proof["source"] != "espn" or proof["checked_at"] != at
                    or proof["role"] != o["role"] or o["role"] not in ROLES[o["sport"]]
                    or not proof["team_id"] or not proof["opponent_id"]
                    or str(proof["team_id"]) == str(proof["opponent_id"])
                    or facts.get("roster_basis") or "cbb_number" in facts
                    or wire.ts(proof["source_start"]) != wire.ts(o["start"])
                    or any(proof[k] != log[k] for k in IDS) or identity_problem(o, proof, at=at)):
                return
            oldest = min(wire.ts(facts[k]) for k in ("event_observed_at", "player_observed_at"))
            if 0 <= wire.ts(at) - oldest < m.SOURCE_MAX_AGE_S:
                self.records[row["row_id"]] = [_seal(row, o), oldest]
        except BAD:
            return

    def publish(self, doc):
        from .nhl_pp_facts import _publish
        try:
            if (not self.records or self.sources != _sources(self.directory)
                    or any(doc["counts"].get(k) for k in ("research_unavailable", "duplicate_conflict", "duplicate_offer",
                                                           "not_examined_budget", "over_byte_cap", "over_row_cap"))):
                return 0
            data = m._canon([_generation(doc), _stamp(self.directory / m.SNAPSHOT_NAME), self.sources, self.records]).encode()
            if len(data) + 32 <= LIMIT:
                _publish(self.directory / NAME, data)
                return len(self.records)
        except BAD:
            pass
        return 0


def key(directory, prior, env, now):
    try:
        age = now.timestamp() - wire.ts(prior["built_at"])
        if (enabled(env) and m.SNAPSHOT_MAX_AGE_S < age < LIFE and prior["version"] == m.VERSION
                and prior["schema"] == m.SCHEMA and prior["sport"] == directory.name):
            return _stamp(directory / NAME), _stamp(directory / m.SNAPSHOT_NAME), _sources(directory)
    except BAD:
        pass


def _log(row, at):
    """Revalidate the original, single-player market and the chronology on read."""
    from . import offers, splits, ud_periods
    o, log = row["offer"], row["research_log"]
    sport, app = o["sport"], o["platform"]
    prefix = sport + ":" + app + ":"
    person = UUID if app == wire.UD else r"[1-9][0-9]*"
    label = {"full_game": "", "q1": "1Q ", "first_half": "1H "}[o["scope"]]
    split = splits.supported(sport, o)
    titles = offers.PP_MARKETS[sport] if app == wire.PP else ud_periods._TITLES[sport]
    title = titles.get(o["label"][len(label):])
    if sport == "cbb" and app == wire.UD and not title:
        title = BASKETBALL.get(o["label"])
    if (set(row) - {"row_id", "offer", "quote", "no_forecast", "link", "research_log", "meetings", "sport_forecast"}
            or row["quote"].get("missing_reason")
            or set(log) - set(FIELDS) - {"point", "cfb_usage"} or set(o) != set(m.OFFER_KEYS)
            or not wire.valid(o) or o["variant"] != "standard" or o["role"] not in ROLES[sport]
            or not re.fullmatch(prefix + person, o["player_id"]) or not re.fullmatch(person, o["offer_id"])
            or not re.fullmatch(prefix + r"[1-9][0-9]*", o["event_id"]) or wire.rid(o) != row["row_id"]
            or not o["team_name"] or not o["opponent_name"] or o["match"] != " @ ".join(o["teams"])
            or not o["label"].startswith(label) or title != o["stat"]
            or (label and (app != wire.UD or not split)) or split != (log.get("verified_splits") is True)
            or (o["stat"], o["scope"]) != (log["stat"], log["scope"])
            or any(row.get("link", {}).get(k, log[k]) != log[k] for k in IDS)):
        return
    official = re.compile(sport + r":espn:[1-9][0-9]*")
    if not all(official.fullmatch(log[k]) for k in IDS) or not 0 < len(log["games"]) <= m.HISTORY_MAX:
        return
    seen = {log["event_id"]}
    for eid, start, opponent, value in log["games"]:
        when = wire.ts(start)
        if (not official.fullmatch(eid) or eid in seen or when >= at or (opponent is not None and type(opponent) not in (str, int))
                or not wire.number(value) or int(value) != value):
            return
        seen.add(eid)
        at = when
    return {k: log[k] for k in FIELDS if k in log}


def restore(directory, doc, prior, captures, now, stamp):
    """After every quote has a place, copy just game tuples to a new, pending row."""
    try:
        at, source = wire.ts(prior["built_at"]), wire.ts(prior["source"]["last_success"])
        if not 0 <= at - source < m.SOURCE_MAX_AGE_S or not m.SNAPSHOT_MAX_AGE_S < now.timestamp() - at < LIFE:
            return doc
        with (directory / NAME).open("rb") as f:
            checksum, raw = f.read(32), f.read(LIMIT)
        if len(raw) + 32 > LIMIT or checksum != hashlib.sha256(raw).digest():
            return doc
        generation, published, sources, records = json.loads(raw)
        if (generation != _generation(prior) or stamp[1:] != (published, sources)
                or not isinstance(records, dict) or not 0 < len(records) <= MAX):
            return doc
        old = {r["row_id"]: r for r in prior["rows"]}
        if len(old) != len(prior["rows"]):
            return doc
        free = m.MAX_BYTES - len(m._canon(doc).encode()) - 512
    except BAD:
        return doc
    rows, added = list(doc["rows"]), 0
    for i, row in enumerate(rows):
        if free < 200:
            break
        try:
            rid, o, q = row["row_id"], row["offer"], row["quote"]
            if (rid not in records or rid not in old or q.get("missing_reason") != "refresh_pending"
                    or set(row) != {"row_id", "offer", "quote", "no_forecast"}):
                continue
            before = old[rid]
            a, original, app = before["offer"], before["quote"], o["platform"]
            seal, oldest = records[rid]
            stop = min(at + LIFE, min(oldest, source) + m.SOURCE_MAX_AGE_S)
            capture, inventory = captures[app]
            feed = prior["feeds"][app]
            seen = capture.timestamp()
            if (feed["state"] != "ok" or feed["at"] != original["observed_at"] or a["observed_at"] != feed["at"]
                    or wire.ts(original["evaluated_at"]) != at or original["fresh"] is not True
                    or not wire.ts(a["observed_at"]) <= at < wire.ts(original["expires_at"])
                    or not at < seen <= wire.ts(q["evaluated_at"]) <= now.timestamp()
                    or not now.timestamp() < wire.ts(q["expires_at"]) < stop
                    or wire.ts(q["expires_at"]) > min(wire.ts(o["start"]), seen + m.QUOTE_MAX_AGE_S)
                    or wire.ts(doc["expires_at"]) >= stop or q["fresh"] is not True
                    or q["observed_at"] != o["observed_at"] or seen != wire.ts(o["observed_at"])
                    or any(inventory[rid].get(k) for k in ("pair", "source_lock", "inferred_roster", "price_ladder_only"))
                    or o != dict(a, observed_at=o["observed_at"])
                    or seal != _seal(before, dict(o, observed_at=a["observed_at"]))):
                continue
            log = _log(before, at)
            if log:
                log["history_at"] = prior["built_at"]
                size = len(m._canon(log).encode()) + 24
                if size <= free:
                    rows[i] = dict(row, research_log=log)
                    free -= size
                    added += 1
        except BAD:
            continue
    if not added or key(directory, prior, os.environ, now) != stamp:
        return doc
    counts = dict(doc["counts"], college_verified_logs=added)
    counts["pending_history"] = counts.get("pending_history", 0) + added
    return dict(doc, rows=rows, counts=counts, analysis_at=prior["built_at"])
