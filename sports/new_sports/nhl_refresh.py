"""Independently dated NHL game facts for complete, current standard inventories.

The worker sees the full official proof. The quote reader sees only completed
games, their original cutoff and a binding to one exact provider market. A
new worker generation supersedes *all* these facts, including on a refusal.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
import time

from offer_contracts import new_sports_prices as wire, nhl_period
from . import member as m


NAME = ".nhl-standard-games-v1.bin"
MARKS_NAME = ".nhl-standard-games-marks-v1.bin"
SWITCH = "SCOUT_NHL_HISTORY_1228"
CARRY_SWITCH = "SPORTS_NHL_DEFERRED_CARRY_0101"
MARK_SWITCH = "SPORTS_NHL_CARRY_MARK_0101"
RESTART_SWITCH = "SPORTS_NHL_RESTART_0101"
PENDING_CARRY_SWITCH = "SPORTS_NHL_PENDING_CARRY_0101"
_TRANSIENT_MISSING_REASONS = frozenset(("quote_differs", "forecast_stale", "other_model"))
LIMIT = 3 * 1024 * 1024
MARK_LIMIT = 64 * 1024
MAX_NEW_ROWS = 20_000
CARRY_BUDGET_S = 2.0
CARRY_OWN_S = 1.0    # a late build stops reading AT form_deadline, and only then needs this
CARRY_CPU_S = 0.35
UNSTAMPED = "9999-12-31T23:59:59+00:00"
LIFE = 20 * 60   # since the worker read, never since a price change
BAD = (KeyError, ValueError, TypeError, AttributeError, IndexError, OSError, OverflowError, RecursionError)
IDS = ("event_id", "player_id")
ROLES = {"F": ("C", "L", "R"), "D": ("D",), "LW": ("L",), "RW": ("R",), "C": ("C",), "G": ("G",)}
FORWARD_ROLES = {"F": ("C", "L", "R"), "C": ("C", "L", "R"), "LW": ("C", "L", "R"), "RW": ("C", "L", "R"), "D": ("D",), "G": ("G",)}
FIELDS = tuple(k for k in m.OFFER_KEYS if k not in ("line", "sides", "revision", "observed_at"))
UD_PLAYER = re.compile(r"nhl:underdog:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def restart_enabled(env=None):
    src = os.environ if env is None else env
    return (src.get(RESTART_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and os.getenv(RESTART_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no"))


def pending_carry_enabled(env=None):
    """SPORTS_NHL_PENDING_CARRY_0101 (default ON): carry verified histories on wall-time cutoffs
    for withheld pending rows (un shots_on_goal, points/goals/assists, pr shots_on_goal) and
    non-refusal transient missing_reason rows, keeping original read_at/stop and facts only."""
    src = os.environ if env is None else env
    return (src.get(PENDING_CARRY_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and os.getenv(PENDING_CARRY_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and mark_enabled(env))


def _role_ok(o, role, *, broad=True):
    """Exact position match for precise markets (1P SOG, PP fantasy/PPP) and D/G;
    for non-precise full-game forward markets (first_goal_scorer, UD PPP, +/-, etc.),
    allow any forward slot (C/LW/RW <-> C/L/R), matching member_research.py."""
    if not broad:
        return role in ROLES.get(o.get("role"), ())
    from offer_contracts import nhl_market
    if nhl_market.precise(o.get("platform"), o.get("stat"), o.get("scope")):
        return role in ROLES.get(o.get("role"), ())
    return role in FORWARD_ROLES.get(o.get("role"), ())


def carry_enabled(env=None):
    src = os.environ if env is None else env
    return (src.get(CARRY_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and os.getenv(CARRY_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and src.get(SWITCH, "1") == "1"
            and src.get("SCOUT_QUOTE_HISTORY", "1") != "0"
            and src.get("SCOUT_RESEARCH_1220", "1") != "0")


def mark_enabled(env=None):
    src = os.environ if env is None else env
    return (src.get(MARK_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and os.getenv(MARK_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")
            and carry_enabled(env))


def _valid_store_mark(mk):
    return (isinstance(mk, dict)
            and type(mk.get("obs_max_rowid")) is int and mk["obs_max_rowid"] >= 0
            and type(mk.get("corr_max_rowid")) is int and mk["corr_max_rowid"] >= 0
            and (mk.get("corr_at") is None or isinstance(mk.get("corr_at"), str))
            and type(mk.get("imp_max_rowid")) is int and mk["imp_max_rowid"] >= 0
            and type(mk.get("unstamped")) is bool)


def _read_store_mark(db_path, cutoff_iso):
    """Capture append-only high-water marks for one store in O(log N) page reads."""
    if not db_path.is_file():
        return None
    con = None
    try:
        from . import source_archive, store
        con = source_archive.ra._ro(db_path)
        con.execute("PRAGMA busy_timeout=100")
        con.execute("BEGIN")
        tables, indexes = set(), set()
        for name, kind in con.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'index')"):
            (tables if kind == "table" else indexes).add(name)
        if "observations" not in tables:
            return None
        row = con.execute("SELECT rowid, observed FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
        if row is None:
            obs_max = 0
        else:
            if store._instant(row[1]) > cutoff_iso:
                return None
            obs_max = int(row[0])
        if "import_availability_corrections" in tables:
            crow = con.execute(
                "SELECT rowid, corrected_at FROM import_availability_corrections ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            corr_max, corr_at = (int(crow[0]), str(crow[1])) if crow else (0, None)
        else:
            corr_max, corr_at = 0, None
        if "import_availability" in tables:
            irow = con.execute(
                "SELECT rowid, imported_at FROM import_availability ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            if irow:
                imp_max = int(irow[0])
                unstamped = (irow[1] == UNSTAMPED or store._instant(irow[1]) > cutoff_iso)
            else:
                imp_max, unstamped = 0, False
            if not unstamped:
                if "import_availability_unstamped" in indexes:
                    unstamped = con.execute(
                        f"SELECT 1 FROM import_availability INDEXED BY import_availability_unstamped "
                        f"WHERE imported_at='{UNSTAMPED}' LIMIT 1"
                    ).fetchone() is not None
                else:
                    unstamped = con.execute(
                        f"SELECT 1 FROM (SELECT imported_at FROM import_availability ORDER BY rowid DESC LIMIT 64) "
                        f"WHERE imported_at='{UNSTAMPED}' LIMIT 1"
                    ).fetchone() is not None
        else:
            imp_max, unstamped = 0, False
        return {
            "obs_max_rowid": obs_max,
            "corr_max_rowid": corr_max,
            "corr_at": corr_at,
            "imp_max_rowid": imp_max,
            "unstamped": bool(unstamped),
        }
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def capture_build_mark(directory, as_of):
    """Capture high-water marks for history.db and splits/history.db before the first read."""
    try:
        from . import store
        cutoff_iso = store._instant(as_of)
    except (ValueError, TypeError, AttributeError):
        return None
    box = _read_store_mark(directory / "history.db", cutoff_iso)
    split = _read_store_mark(directory / "splits" / "history.db", cutoff_iso)
    if box is None and split is None:
        return None
    return {"box": box, "split": split}


def load_marks(directory):
    """Read saved build marks next to .nhl-standard-games-v1.bin. Never raises."""
    try:
        with (directory / MARKS_NAME).open("rb") as f:
            checksum, raw = f.read(32), f.read(MARK_LIMIT)
        if len(raw) + 32 > MARK_LIMIT or checksum != hashlib.sha256(raw).digest():
            return {}
        parsed = json.loads(raw)
        if not isinstance(parsed, list) or len(parsed) != 2 or parsed[0] != 1 or not isinstance(parsed[1], dict):
            return {}
        out = {}
        for ts, entry in parsed[1].items():
            if not isinstance(ts, str) or not isinstance(entry, dict):
                continue
            wire.ts(ts)
            box = entry.get("box")
            split = entry.get("split")
            if (box is None or _valid_store_mark(box)) and (split is None or _valid_store_mark(split)):
                out[ts] = {"box": box, "split": split}
        return out
    except BAD:
        return {}


def load_saved(directory):
    """Read verified saved records from the last completed NHL build. Never raises."""
    try:
        with (directory / NAME).open("rb") as f:
            checksum, raw = f.read(32), f.read(LIMIT)
        if len(raw) + 32 > LIMIT or checksum != hashlib.sha256(raw).digest():
            return None, {}
        parsed = json.loads(raw)
        if (not isinstance(parsed, list) or len(parsed) != 2
                or not isinstance(parsed[0], str) or not isinstance(parsed[1], dict)
                or len(parsed[1]) > m.MAX_ROWS):
            return None, {}
        wire.ts(parsed[0])
        return parsed[0], parsed[1]
    except BAD:
        return None, {}


def _unpack_record(checked, rec):
    if not isinstance(rec, list) or len(rec) not in (7, 8):
        return None
    key, previous, stop, revision, price, linked, log = rec[:7]
    read_at = rec[7] if len(rec) == 8 else checked
    if (not isinstance(read_at, str) or not isinstance(log, dict)
            or not isinstance(linked, list) or any(k not in IDS for k in linked)):
        return None
    read_ts = wire.ts(read_at)
    if (type(stop) not in (int, float) or type(previous) not in (int, float)
            or stop > read_ts + LIFE + 1e-6):
        return None
    return key, previous, stop, revision, price, linked, log, read_at, read_ts


def saved_ages(directory):
    """Scheduling hints only: {row_id: (read_ts, stop)} so oldest records are read first."""
    checked, records = load_saved(directory)
    if not checked or not records:
        return {}
    ages = {}
    for rid, rec in records.items():
        try:
            unpacked = _unpack_record(checked, rec)
            if unpacked:
                ages[rid] = (unpacked[8], unpacked[2])
        except BAD:
            continue
    return ages


def _key(o):
    # Include offer ID, provider IDs, team, role, opponent, period and start.
    # Display names alone and retired/relisted IDs can never find a match.
    return wire.digest([o[k] for k in FIELDS])


def _games(row, link, at, *, carried_at=None):
    o = row["offer"]
    if "forecast" in row:
        if (carried_at is not None or o["scope"] != "full_game" or o["stat"] in ("pp_skater_fantasy", "fantasy_points")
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
        # today's skater and read the games himself (nhl_pending.observe), or
        # when carried_at verifies a delta-checked carry of that pending row.
        reason = row["quote"].get("missing_reason")
        pending = reason == "refresh_pending"
        transient_ok = pending_carry_enabled() and reason in _TRANSIENT_MISSING_REASONS
        if carried_at is not None:
            if (not (reason is None or pending or transient_ok)
                    or raw.get("history_at") != carried_at or wire.ts(carried_at) > at):
                return
            at = wire.ts(carried_at)
        elif ((pending and wire.ts(raw["history_at"]) != at)
                or (not pending and ((reason is not None and not transient_ok) or raw.get("history_at")))):
            return
        if (any(raw[k] != link[k] for k in IDS)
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
        self.carried = {}
        self.links = {}
        self.board_source = self.board = None
        self.carry_context = None
        self.mark_enabled = None
        self.restart_enabled = None
        self.build_mark = None
        self.repricing = None

    def mark_on(self):
        return bool(self.mark_enabled) if self.mark_enabled is not None else mark_enabled()

    def restart_on(self):
        return bool(self.restart_enabled) if self.restart_enabled is not None else restart_enabled()

    def capture_mark(self, directory, as_of):
        if self.build_mark is None and self.mark_on():
            self.build_mark = capture_build_mark(directory, as_of)

    def observe_carried(self, row, proof, orig_read_at, orig_stop, orig_log, linked):
        try:
            o = row["offer"]
            facts = proof["proof"]
            if (proof["source"] != "nhl"
                    or not all(nhl_period.OFFICIAL.fullmatch(proof[k]) for k in IDS)
                    or facts.get("roster_basis") or facts.get("delayed_slot")):
                return
            for k in IDS:
                key = (k, o[k])
                if self.links.setdefault(key, proof[k]) != proof[k]:
                    self.links[key] = None
            oldest = min(wire.ts(facts[k]) for k in ("event_observed_at", "player_observed_at"))
            self.carried[row["row_id"]] = (
                _key(o), oldest, {k: proof[k] for k in IDS}, orig_read_at, orig_stop, orig_log, list(linked)
            )
        except BAD:
            return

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
                    or not _role_ok(o, proof["role"], broad=self.restart_on())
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
                if rid in self.verified:
                    key, oldest, link = self.verified[rid]
                    carried_entry = None
                elif rid in self.carried:
                    key, oldest, link, orig_read_at, orig_stop, orig_log, orig_linked = self.carried[rid]
                    carried_entry = (orig_read_at, orig_stop, orig_log, orig_linked)
                else:
                    continue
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
                if carried_entry is not None:
                    orig_read_at, orig_stop, orig_log, orig_linked = carried_entry
                    orig_read_ts = wire.ts(orig_read_at)
                    reason = row["quote"].get("missing_reason")
                    reason_ok = (reason is None or (pending_carry_enabled()
                                                    and (reason == "refresh_pending" or reason in _TRANSIENT_MISSING_REASONS)))
                    if ("forecast" in row or not reason_ok
                            or not orig_read_ts <= at < wire.ts(meta["expires_at"]) < orig_stop <= orig_read_ts + LIFE
                            or orig_stop > min(oldest, source_at) + m.SOURCE_MAX_AGE_S):
                        continue
                    log = _games(row, link, at, carried_at=orig_read_at)
                    if not log or log != orig_log:
                        continue
                    linked = [k for k in IDS if k in row.get("link", {})]
                    if linked != [k for k in orig_linked if k in IDS]:
                        continue
                    data = [key, wire.ts(o["observed_at"]), orig_stop, wire.digest(o["revision"]),
                            wire.digest([o["line"], o["sides"]]), linked, log, orig_read_at]
                else:
                    log = _games(row, link, at)
                    if not log:
                        continue
                    stop = min(at + LIFE, min(oldest, source_at) + m.SOURCE_MAX_AGE_S)
                    read_at = doc["built_at"]
                    if self.board and rid in self.board.used:
                        # Re-observing the same price cannot restart the independent game clock.
                        stop = min(stop, self.board.used[rid])
                        if carry_enabled() and self.board.previous < at:
                            read_at = datetime.fromtimestamp(self.board.previous, timezone.utc).isoformat()
                    # Preserve exactly the official identifiers visible on the
                    # original card. A provider-only ID stays provider-only.
                    linked = IDS if "forecast" in row else [k for k in IDS if k in row.get("link", {})]
                    data = [key, wire.ts(o["observed_at"]), stop, wire.digest(o["revision"]),
                            wire.digest([o["line"], o["sides"]]), linked, log]
                    if read_at != doc["built_at"]:
                        data.append(read_at)
                size = len(m._canon(data)) + len(rid) + 6
                if size <= free:
                    records[rid] = data
                    free -= size
            except BAD:
                continue
        _publish(directory / NAME, m._canon([doc["built_at"], records]).encode())
        if self.mark_on():
            try:
                used_reads = {rec[7] if len(rec) == 8 else doc["built_at"] for rec in records.values()}
                existing = load_marks(directory)
                if self.build_mark is not None:
                    existing[doc["built_at"]] = self.build_mark
                if self.board and self.board.used:
                    prev_iso = datetime.fromtimestamp(self.board.previous, timezone.utc).isoformat()
                    if prev_iso in used_reads and prev_iso not in existing:
                        for k, v in list(existing.items()):
                            if abs(wire.ts(k) - self.board.previous) < 1e-4:
                                existing[prev_iso] = v
                                break
                kept_marks = {ts: existing[ts] for ts in sorted(used_reads) if ts in existing}
                encoded_marks = m._canon([1, kept_marks]).encode()
                if len(encoded_marks) + 32 <= MARK_LIMIT:
                    _publish(directory / MARKS_NAME, encoded_marks)
            except BAD:
                pass
        if self.board:
            self.board.save(directory, doc, records)
        if self.repricing is not None:
            try:
                self.repricing.publish(directory, doc, records, self.links)
            except BAD + (ImportError,):
                pass  # The next worker requires an exact publication stamp.
        return len(records)


def _fresh_origin(base, row, record, at, checked):
    """Require the worker's exact row, even if its quote or model timer ended.

    A refusal, missing row, changed game log or different generation cannot
    authorize a new read. Only completed full-game values have their own clock.
    """
    unpacked = _unpack_record(checked, record)
    if not unpacked:
        return False
    key, previous, stop, revision, price, linked, log, read_at, read_ts = unpacked
    o = row["offer"]
    feed = base["feeds"][o["platform"]]
    meta = row.get("join") or row["quote"]
    source = wire.ts(base["source"]["last_success"])
    if (base["version"] != m.VERSION or base["sport"] != "nhl" or o["scope"] != "full_game"
            or o["variant"] != "standard" or o.get("pair") or not wire.valid(o)
            or row.get("source_lock") or row.get("inferred_roster") or row.get("price_ladder_only")
            or key != _key(o) or row["row_id"] != wire.rid(o) or previous != wire.ts(o["observed_at"])
            or price != wire.digest([o["line"], o["sides"]]) or revision != wire.digest(o["revision"])
            or feed["state"] != "ok" or wire.ts(feed["at"]) != previous
            or not 0 <= at - previous < m.QUOTE_MAX_AGE_S
            or not source <= at or not read_ts <= at < stop <= min(read_ts + LIFE, source + m.SOURCE_MAX_AGE_S)
            or meta.get("quote_fresh", meta.get("fresh")) is not True
            or meta.get("quote_observed_at", meta.get("observed_at")) != o["observed_at"]
            or not wire.ts(meta["evaluated_at"]) == at < wire.ts(meta["expires_at"])):
        return False
    if "forecast" in row:
        if len(record) != 7:
            return False
        model = base["model"]
        if (row["forecast"]["version"] != model["version"] or meta["model_version"] != model["version"]
                or row["forecast"]["artifact_sha256"] != model["artifact_sha256"]
                or meta["artifact_sha256"] != model["artifact_sha256"]):
            return False
        original = {k: row["identity"][k] for k in IDS}
        carried_at = None
    else:
        original = row.get("link", {})
        # A row proved from the saved board pages also keeps its older read time,
        # but its own log has no history_at. Only a carried log names that time.
        carried_at = read_at if len(record) == 8 and "history_at" in row["research_log"] else None
    return (original == {k: log[k] for k in linked}
            and _games(row, {k: log[k] for k in IDS}, at, carried_at=carried_at) == log)


def _check_db_fresh(history, db_path, pid_reads, cutoff_iso, deadline):
    """Return subset of pids verified to have no newer observation, game, or import.

    Uses covering indexes only (zero table payload reads). Fails closed on any
    DB error, missing table, active availability correction, or deadline stop.
    """
    if not pid_reads or not db_path.is_file():
        return set()
    con = None
    close_con = False
    try:
        rate_snap = getattr(history, "rate_snapshot", None)
        if callable(rate_snap):
            con = rate_snap(db_path)
        if con is None:
            from . import source_archive
            con = source_archive.ra._ro(db_path)
            close_con = True
            con.execute("PRAGMA busy_timeout=100")
            con.execute("BEGIN")
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "observations" not in names:
            return set()
        min_read = min(pid_reads.values())
        if "import_availability_corrections" in names:
            corr = con.execute("SELECT MAX(corrected_at) FROM import_availability_corrections").fetchone()
            if corr and corr[0] and corr[0] > min_read:
                return set()
        has_import = "import_availability" in names
        verified = set()
        pids = list(pid_reads)
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 512)
        try:
            for i in range(0, len(pids), 64):
                if time.monotonic() >= deadline:
                    break
                chunk = pids[i:i + 64]
                marks = ",".join("?" * len(chunk))
                obs_rows = dict(con.execute(
                    "SELECT player, MAX(observed) FROM observations INDEXED BY revision_latest "
                    "WHERE sport='nhl' AND player IN (" + marks + ") GROUP BY player",
                    chunk,
                ).fetchall())
                if time.monotonic() >= deadline:
                    break
                start_rows = dict(con.execute(
                    "SELECT player, MAX(start) FROM observations INDEXED BY player_history "
                    "WHERE sport='nhl' AND player IN (" + marks + ") AND start<? GROUP BY player",
                    (*chunk, cutoff_iso),
                ).fetchall())
                if time.monotonic() >= deadline:
                    break
                newly_imported = set()
                if has_import:
                    chunk_min = min(pid_reads[p] for p in chunk)
                    newly_imported = {
                        r[0] for r in con.execute(
                            "SELECT DISTINCT o.player FROM observations o INDEXED BY revision_latest "
                            "JOIN import_availability i ON i.revision=o.revision "
                            "WHERE o.sport='nhl' AND o.player IN (" + marks + ") "
                            "AND i.imported_at>? AND i.imported_at<=?",
                            (*chunk, chunk_min, cutoff_iso),
                        ).fetchall()
                    }
                    if time.monotonic() >= deadline:
                        break
                for pid in chunk:
                    orig_iso = pid_reads[pid]
                    orig_ts = wire.ts(orig_iso)
                    max_obs = obs_rows.get(pid)
                    max_start = start_rows.get(pid)
                    if (max_obs and max_start and wire.ts(max_obs) <= orig_ts and wire.ts(max_start) < orig_ts
                            and pid not in newly_imported):
                        verified.add(pid)
        finally:
            con.set_progress_handler(None, 0)
        return verified
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        return set()
    finally:
        if close_con and con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _valid_saved_log(log, o, orig_read_ts):
    games = log.get("games")
    if (not isinstance(games, list) or not 0 < len(games) <= m.HISTORY_MAX
            or not all(nhl_period.OFFICIAL.fullmatch(str(log.get(k) or "")) for k in IDS)
            or log.get("stat") != o["stat"] or log.get("scope") != o["scope"]
            or any(log.get(k) for k in ("point", "schedule_difference", "prior_only", "participants",
                                        "late_roster_at", "pregame_at", "pp_final", "nhl_1p", "history_at"))):
        return False
    if o["scope"] != "full_game" and not (
            o["platform"] == wire.UD and o["scope"] == "first_period"
            and o["stat"] == "shots_on_goal" and log.get("verified_splits") is True):
        return False
    seen = {log["event_id"]}
    before = orig_read_ts
    for item in games:
        if not isinstance(item, list) or len(item) != 4:
            return False
        eid, start, opponent, value = item
        when = wire.ts(start)
        if (not nhl_period.OFFICIAL.fullmatch(str(eid)) or eid in seen or when >= before
                or not m._num(value) or opponent is not None and type(opponent) not in (str, int)):
            return False
        seen.add(eid)
        before = when
    return True


def _check_store_marks(history, db_path, store_kind, pids_by_read, marks, deadline, cpu_deadline, cpu_clock):
    """Per-read-time append-only delta check: asks only for rowid > saved mark.

    Returns (confirmed, reasons) where confirmed[read_at] is the subset of
    pids_by_read[read_at] with no newer rows, and reasons[read_at] records why
    a wholly rejected read_at was refused (no_mark, new_rows, timed_out, db_error).
    Already-confirmed read times are preserved when time or CPU runs out.
    """
    confirmed, reasons = {}, {}
    pending = {}
    for read_at, pids in pids_by_read.items():
        if not pids:
            continue
        entry = marks.get(read_at)
        mk = entry.get(store_kind) if isinstance(entry, dict) else None
        if not _valid_store_mark(mk):
            reasons[read_at] = "no_mark"
        elif mk["unstamped"]:
            reasons[read_at] = "no_mark"
        else:
            pending[read_at] = (mk, set(pids))
    if not pending:
        return confirmed, reasons
    if time.monotonic() >= deadline or cpu_clock() >= cpu_deadline:
        for read_at in pending:
            reasons[read_at] = "timed_out"
        return confirmed, reasons
    if not db_path.is_file():
        for read_at in pending:
            reasons[read_at] = "db_error"
        return confirmed, reasons
    con = None
    close_con = False
    try:
        rate_snap = getattr(history, "rate_snapshot", None)
        if callable(rate_snap):
            cand = rate_snap(db_path)
            if cand is not None and cand.in_transaction:
                con = cand
        if con is None:
            from . import source_archive
            con = source_archive.ra._ro(db_path)
            close_con = True
            con.execute("PRAGMA busy_timeout=100")
            con.execute("BEGIN")
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline or cpu_clock() >= cpu_deadline), 512)
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "observations" not in tables:
                for read_at in pending:
                    reasons[read_at] = "db_error"
                return confirmed, reasons
            now_obs_max = int(con.execute("SELECT COALESCE(MAX(rowid), 0) FROM observations").fetchone()[0])
            if "import_availability_corrections" in tables:
                crow = con.execute(
                    "SELECT rowid, corrected_at FROM import_availability_corrections ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                now_corr = (int(crow[0]), str(crow[1])) if crow else (0, None)
            else:
                now_corr = (0, None)
            if "import_availability" in tables:
                now_imp_max = int(con.execute("SELECT COALESCE(MAX(rowid), 0) FROM import_availability").fetchone()[0])
            else:
                now_imp_max = 0
            ordered_reads = sorted(
                pending,
                key=lambda ra: (abs(now_obs_max - pending[ra][0]["obs_max_rowid"]), ra),
            )
            for idx, read_at in enumerate(ordered_reads):
                mk, pids = pending[read_at]
                if time.monotonic() >= deadline or cpu_clock() >= cpu_deadline:
                    for rem in ordered_reads[idx:]:
                        reasons[rem] = "timed_out"
                    break
                if (now_obs_max < mk["obs_max_rowid"]
                        or now_corr != (mk["corr_max_rowid"], mk["corr_at"])
                        or now_imp_max < mk["imp_max_rowid"]):
                    reasons[read_at] = "new_rows"
                    continue
                obs_delta = now_obs_max - mk["obs_max_rowid"]
                imp_delta = now_imp_max - mk["imp_max_rowid"]
                if obs_delta > MAX_NEW_ROWS or imp_delta > MAX_NEW_ROWS:
                    reasons[read_at] = "new_rows"
                    continue
                dirty = set()
                try:
                    if obs_delta > 0:
                        dirty.update(
                            r[0] for r in con.execute(
                                "SELECT DISTINCT player FROM observations WHERE rowid > ?",
                                (mk["obs_max_rowid"],),
                            ).fetchall()
                        )
                    if imp_delta > 0:
                        dirty.update(
                            r[0] for r in con.execute(
                                "SELECT DISTINCT o.player FROM import_availability i "
                                "JOIN observations o ON o.revision = i.revision WHERE i.rowid > ?",
                                (mk["imp_max_rowid"],),
                            ).fetchall()
                        )
                    confirmed[read_at] = pids - dirty
                except sqlite3.OperationalError as exc:
                    code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
                    if (code == sqlite3.SQLITE_INTERRUPT or "interrupt" in str(exc).lower()
                            or time.monotonic() >= deadline or cpu_clock() >= cpu_deadline):
                        for rem in ordered_reads[idx:]:
                            reasons[rem] = "timed_out"
                    else:
                        for rem in ordered_reads[idx:]:
                            reasons[rem] = "db_error"
                    break
        finally:
            con.set_progress_handler(None, 0)
        return confirmed, reasons
    except sqlite3.OperationalError as exc:
        code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
        why = ("timed_out" if (code == sqlite3.SQLITE_INTERRUPT or "interrupt" in str(exc).lower()
                               or time.monotonic() >= deadline or cpu_clock() >= cpu_deadline)
               else "db_error")
        for read_at in pending:
            if read_at not in confirmed and read_at not in reasons:
                reasons[read_at] = why
        return confirmed, reasons
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        for read_at in pending:
            if read_at not in confirmed and read_at not in reasons:
                reasons[read_at] = "db_error"
        return confirmed, reasons
    finally:
        if close_con and con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _roster_index(players, events):
    """Build O(1) lookup tables equivalent to nhl_position.unique_roster once per carry pass."""
    from . import identity
    ev_by_id, ev_dup = {}, set()
    for e in events:
        eid = e.get("id")
        if eid in ev_by_id:
            ev_dup.add(eid)
        else:
            ev_by_id[eid] = e
    p_by_id, p_dup, p_by_team_name = {}, set(), {}
    for p in players:
        pid = p.get("id")
        if pid in p_by_id:
            p_dup.add(pid)
        else:
            p_by_id[pid] = p
        p_by_team_name.setdefault((p.get("team_id"), identity.key(p.get("name") or "")), []).append(p)
    return p_by_id, p_dup, p_by_team_name, ev_by_id, ev_dup


def _unique_roster_indexed(o, proof, roster_idx):
    """Exact O(1) equivalent of nhl_position.unique_roster(o, proof, players, events)."""
    from . import identity
    p_by_id, p_dup, p_by_team_name, ev_by_id, ev_dup = roster_idx
    pid, eid = proof["player_id"], proof["event_id"]
    if pid in p_dup or eid in ev_dup:
        return False
    player = p_by_id.get(pid)
    event = ev_by_id.get(eid)
    if player is None or event is None:
        return False
    name = identity.key(o["player"])
    if not name or identity.key(player.get("name") or "") != name:
        return False
    same_name = p_by_team_name.get((proof["team_id"], name), ())
    if any(p is not player for p in same_name):
        return False
    return (player.get("id") == pid and player.get("role") == proof["role"]
            and not player.get("roster_basis") and player.get("team_id") == proof["team_id"]
            and event.get("status") == "scheduled" and event.get("source") == "nhl"
            and event.get("start") == o["start"])


def carry_deferred(directory, deferred_rows, as_of, room, events, players, memo, history, path,
                   split_db, split_ready, proofs, locks, failed_pids, *, board=None, deadline=None,
                   form_deadline=None, cpu_left=None, cpu_clock=None, stats=None):
    """Carry verified saved histories for rows deferred ONLY for time.

    Never carries grade, chance, stake, price, odds, or projection; never extends
    the original read time or stop; requires current roster/fixture verification
    and no newer finished game or revision for that player.
    """
    if not deferred_rows or room < 200 or proofs is None:
        return 0, room
    if proofs.carry_context is not None:
        source_at, feeds, enabled = proofs.carry_context
        if not enabled:
            return 0, room
    else:
        if not carry_enabled() or not proofs.board_source:
            return 0, room
        source_at, ud_feed = proofs.board_source
        feeds = {wire.UD: ud_feed} if isinstance(ud_feed, dict) else {}
    mark_on = proofs.mark_on()
    t_start = time.monotonic()
    cpu_fn = cpu_clock or time.process_time
    cpu_start = cpu_fn() if mark_on else 0.0
    cpu_budget = (CARRY_CPU_S if cpu_left is None else min(CARRY_CPU_S, max(0.0, cpu_left))) if mark_on else 0.0
    cpu_deadline = cpu_start + cpu_budget

    def record_stats(n_candidates, refused):
        if mark_on and stats is not None:
            stats["nhl_carry_candidates"] = n_candidates
            stats["nhl_carry_ms"] = max(0, int(1000 * (time.monotonic() - t_start)))
            for src_key, stat_key in (
                ("new_rows", "nhl_carry_new_rows"),
                ("no_mark", "nhl_carry_no_mark"),
                ("timed_out", "nhl_carry_timed_out"),
                ("db_error", "nhl_carry_db_error"),
                ("no_saved", "nhl_carry_no_saved"),
                ("skip_quote", "nhl_carry_skip_quote"),
                ("skip_identity", "nhl_carry_skip_identity"),
            ):
                if refused[src_key]:
                    stats[stat_key] = refused[src_key]

    refused = {"new_rows": 0, "no_mark": 0, "timed_out": 0, "db_error": 0,
               "no_saved": 0, "skip_quote": 0, "skip_identity": 0}
    try:
        at = wire.ts(as_of)
        evaluated = m._instant(as_of)
    except BAD:
        return 0, room
    if source_at is None or not 0 <= at - source_at < m.SOURCE_MAX_AGE_S:
        if mark_on:
            n_elig = sum(1 for r in deferred_rows if "forecast" not in r and "research_log" not in r
                         and not r.get("price_ladder_only"))
            refused["skip_quote"] = n_elig
            record_stats(0, refused)
        return 0, room
    checked, saved = load_saved(directory)
    if not checked or not saved:
        if mark_on:
            n_elig = sum(1 for r in deferred_rows if "forecast" not in r and "research_log" not in r
                         and not r.get("price_ladder_only"))
            refused["no_saved"] = n_elig
            record_stats(0, refused)
        return 0, room
    if deadline is not None:
        stop_clock = deadline
    elif mark_on:
        stop_clock = t_start + CARRY_BUDGET_S
        if form_deadline is not None:
            stop_clock = min(stop_clock, max(form_deadline, t_start + CARRY_OWN_S))
    else:
        stop_clock = t_start + 0.35
    from offer_contracts import nhl_market
    from . import identity, nhl_position, splits, store
    from .settle import identity_problem

    def _saved_candidate_left(rows_slice):
        return sum(
            1 for r in rows_slice
            if (r.get("row_id") in saved and "forecast" not in r and "research_log" not in r
                and not r.get("price_ladder_only") and not r.get("source_lock") and not r.get("inferred_roster")
                and (board is None or r.get("row_id") not in board.used))
        )

    if mark_on and (time.monotonic() >= stop_clock or cpu_budget <= 0.0 or cpu_fn() >= cpu_deadline):
        left = _saved_candidate_left(deferred_rows)
        refused["timed_out"] = left
        record_stats(left, refused)
        return 0, room

    roster_idx = _roster_index(players, events) if mark_on else None
    candidates = []
    box_reads, split_reads = {}, {}
    box_by_read, split_by_read = {}, {}
    prep_timed_out = 0
    for idx, row in enumerate(deferred_rows):
        if time.monotonic() >= stop_clock or (mark_on and cpu_fn() >= cpu_deadline):
            if mark_on:
                prep_timed_out = _saved_candidate_left(deferred_rows[idx:])
            break
        try:
            rid = row.get("row_id")
            if ("forecast" in row or "research_log" in row or row.get("price_ladder_only")
                    or (board is not None and rid in board.used)):
                continue
            if rid not in saved:
                refused["no_saved"] += 1
                continue
            if row.get("source_lock") or row.get("inferred_roster"):
                refused["skip_quote"] += 1
                continue
            o, q = row["offer"], row.get("quote")
            reason = q.get("missing_reason") if isinstance(q, dict) else None
            reason_ok = reason is None or (pending_carry_enabled() and reason in _TRANSIENT_MISSING_REASONS)
            if (not isinstance(q, dict) or q.get("fresh") is not True or not reason_ok
                    or q.get("history_requirement") or q.get("evaluated_at") != as_of
                    or q.get("observed_at") != o.get("observed_at")
                    or o.get("variant") != "standard" or rid != wire.rid(o) or not wire.valid(o)
                    or (o["platform"], o["event_id"]) in locks):
                refused["skip_quote"] += 1
                continue
            feed = feeds.get(o["platform"])
            seen = wire.ts(o["observed_at"])
            exp = wire.ts(q["expires_at"])
            start_ts = wire.ts(o["start"])
            if (not isinstance(feed, dict) or feed.get("state") != "ok" or wire.ts(feed["at"]) != seen
                    or not m._offer_ok("nhl", o["platform"], o, evaluated, {})):
                refused["skip_quote"] += 1
                continue
            unpacked = _unpack_record(checked, saved[rid])
            if not unpacked:
                refused["skip_quote"] += 1
                continue
            key, previous, stop, revision, price, linked, log, orig_read_at, orig_read_ts = unpacked
            same = price == wire.digest([o["line"], o["sides"]])
            if (key != _key(o) or not orig_read_ts <= at < exp < stop <= orig_read_ts + LIFE
                    or not previous <= seen <= at or exp > min(start_ts, seen + m.QUOTE_MAX_AGE_S)
                    or stop > source_at + m.SOURCE_MAX_AGE_S
                    or same != (revision == wire.digest(o["revision"])) or (not same and previous == seen)
                    or not _valid_saved_log(log, o, orig_read_ts)):
                refused["skip_quote"] += 1
                continue
            pid, eid = log["player_id"], log["event_id"]
            if pid in failed_pids or any(row.get("link", {}).get(k, log[k]) != log[k] for k in IDS):
                refused["skip_identity"] += 1
                continue
            needs_split = bool(log.get("verified_splits") or splits.supported("nhl", o))
            if needs_split and not split_ready:
                refused["skip_identity"] += 1
                continue
            if o["stat"] == nhl_market.STAT and (not same or not nhl_market.eligible(o)):
                refused["skip_quote"] += 1
                continue
            proof = identity.resolve(o, events, players, now=as_of, memo=memo)
            if not proof.get("resolved"):
                refused["skip_identity"] += 1
                continue
            facts = proof["proof"]
            unique_ok = (_unique_roster_indexed(o, proof, roster_idx) if roster_idx is not None
                         else nhl_position.unique_roster(o, proof, players, events))
            if (proof["source"] != "nhl" or proof.get("checked_at") != as_of
                    or identity_problem(o, proof, at=as_of)
                    or facts.get("roster_basis") or facts.get("delayed_slot")
                    or proof["player_id"] != pid or proof["event_id"] != eid
                    or wire.ts(proof["source_start"]) != start_ts
                    or not _role_ok(o, proof["role"], broad=proofs.restart_on())
                    or (nhl_market.precise(o["platform"], o["stat"], o["scope"]) and proof["role"] == "G")
                    or not proof["team_id"] or not proof["opponent_id"]
                    or str(proof["team_id"]) == str(proof["opponent_id"])
                    or any(proofs.links.get((k, o[k]), proof[k]) != proof[k] for k in IDS)
                    or not unique_ok):
                refused["skip_identity"] += 1
                continue
            oldest = min(wire.ts(facts[k]) for k in ("event_observed_at", "player_observed_at"))
            if not 0 <= at - oldest < m.SOURCE_MAX_AGE_S or stop > oldest + m.SOURCE_MAX_AGE_S:
                refused["skip_quote"] += 1
                continue
            if mark_on:
                box_by_read.setdefault(orig_read_at, set()).add(pid)
                if needs_split:
                    split_by_read.setdefault(orig_read_at, set()).add(pid)
            else:
                orig_iso = store._instant(orig_read_at)
                box_reads[pid] = min(box_reads.get(pid, orig_iso), orig_iso)
                if needs_split:
                    split_reads[pid] = min(split_reads.get(pid, orig_iso), orig_iso)
            candidates.append((row, proof, orig_read_at, stop, log, linked, needs_split))
        except BAD:
            continue
    if not mark_on:
        if not candidates or time.monotonic() >= stop_clock:
            return 0, room
        cutoff_iso = store._instant(as_of)
        fresh_box = _check_db_fresh(history, path, box_reads, cutoff_iso, stop_clock)
        if not fresh_box:
            return 0, room
        fresh_split = (_check_db_fresh(history, split_db, split_reads, cutoff_iso, stop_clock)
                       if split_reads and time.monotonic() < stop_clock else set())
        carried = 0
        for row, proof, orig_read_at, stop, log, linked, needs_split in candidates:
            if room < 200 or time.monotonic() >= stop_clock:
                break
            try:
                pid = log["player_id"]
                if pid not in fresh_box or (needs_split and pid not in fresh_split):
                    continue
                o = row["offer"]
                if any(proofs.links.get((k, o[k]), proof[k]) != proof[k] for k in IDS):
                    continue
                carried_log = dict(log, history_at=orig_read_at)
                add_link = {k: log[k] for k in linked} if linked and not row.get("link") else None
                if add_link and not all(row.get("link", {}).get(k, add_link[k]) == add_link[k] for k in add_link):
                    continue
                if o["stat"] == nhl_market.STAT:
                    probe_row = dict(row, research_log=carried_log, **({"link": add_link} if add_link else {}))
                    if not nhl_market.checked(probe_row):
                        continue
                needed = len(m._canon(carried_log).encode()) + 40
                if add_link:
                    needed += len(m._canon(add_link).encode()) + 12
                if needed > room:
                    continue
                row["research_log"] = carried_log
                if add_link:
                    row["link"] = add_link
                proofs.observe_carried(row, proof, orig_read_at, stop, log, [k for k in IDS if k in row.get("link", {})])
                room -= needed
                carried += 1
            except BAD:
                continue
        return carried, room

    total_candidates = len(candidates) + prep_timed_out
    refused["timed_out"] += prep_timed_out
    if not candidates:
        record_stats(total_candidates, refused)
        return 0, room
    now_mono = time.monotonic()
    db_deadline = (stop_clock - 0.04) if (stop_clock - now_mono) > 0.08 else stop_clock
    marks = load_marks(directory)
    confirmed_box, reasons_box = _check_store_marks(
        history, path, "box", box_by_read, marks, db_deadline, cpu_deadline, cpu_fn,
    )
    split_needed = {
        ra: pids & confirmed_box[ra]
        for ra, pids in split_by_read.items()
        if ra in confirmed_box and (pids & confirmed_box[ra])
    }
    if split_needed:
        confirmed_split, reasons_split = _check_store_marks(
            history, split_db, "split", split_needed, marks, db_deadline, cpu_deadline, cpu_fn,
        )
    else:
        confirmed_split, reasons_split = {}, {}
    carried = 0
    for idx, (row, proof, orig_read_at, stop, log, linked, needs_split) in enumerate(candidates):
        try:
            pid = log["player_id"]
            if orig_read_at not in confirmed_box:
                refused[reasons_box.get(orig_read_at, "no_mark")] += 1
                continue
            if pid not in confirmed_box[orig_read_at]:
                refused["new_rows"] += 1
                continue
            if needs_split:
                if orig_read_at not in confirmed_split:
                    refused[reasons_split.get(orig_read_at, "no_mark")] += 1
                    continue
                if pid not in confirmed_split[orig_read_at]:
                    refused["new_rows"] += 1
                    continue
            if time.monotonic() >= stop_clock or cpu_fn() >= cpu_deadline:
                refused["timed_out"] += 1
                continue
            if room < 200:
                continue
            o = row["offer"]
            if any(proofs.links.get((k, o[k]), proof[k]) != proof[k] for k in IDS):
                continue
            carried_log = dict(log, history_at=orig_read_at)
            add_link = {k: log[k] for k in linked} if linked and not row.get("link") else None
            if add_link and not all(row.get("link", {}).get(k, add_link[k]) == add_link[k] for k in add_link):
                continue
            if o["stat"] == nhl_market.STAT:
                probe_row = dict(row, research_log=carried_log, **({"link": add_link} if add_link else {}))
                if not nhl_market.checked(probe_row):
                    continue
            needed = len(m._canon(carried_log).encode()) + 40
            if add_link:
                needed += len(m._canon(add_link).encode()) + 12
            if needed > room:
                continue
            row["research_log"] = carried_log
            if add_link:
                row["link"] = add_link
            proofs.observe_carried(row, proof, orig_read_at, stop, log, [k for k in IDS if k in row.get("link", {})])
            room -= needed
            carried += 1
        except BAD:
            continue
    record_stats(total_candidates, refused)
    return carried, room


def carry_pending_unresolved(directory, pending_hockey, as_of, room, events, players, memo,
                             history, path, proofs, locks, failed_pids, *,
                             deadline=None, form_deadline=None, cpu_left=None, cpu_clock=None,
                             stale_only=False):
    """SPORTS_NHL_PENDING_CARRY_0101: carry verified saved histories for withheld pending
    or forecast-stale NHL rows (un shots_on_goal, points/goals/assists full_game, pr shots_on_goal)
    left unseen in pending_hockey.wait / _later / _stale_carry (wall-time cutoff or on-time build
    without a sibling box read).

    Facts only (missing_reason='refresh_pending', original history_at & orig_stop);
    never carries forecast, chance, letter, stake, projection, point, or old price,
    and requires an O(log N) append-only delta-mark check confirming zero new rows.
    """
    if (not pending_carry_enabled() or pending_hockey is None or proofs is None
            or not proofs.mark_on() or room < 200):
        return 0, room
    if stale_only:
        if not getattr(pending_hockey, "_stale_carry", None):
            return 0, room
    elif not pending_hockey.wait and not pending_hockey._later and not getattr(pending_hockey, "_timed_out", None):
        return 0, room
    if proofs.carry_context is not None:
        source_at, feeds, enabled = proofs.carry_context
        if not enabled:
            return 0, room
    else:
        if not carry_enabled() or not proofs.board_source:
            return 0, room
        source_at, ud_feed = proofs.board_source
        feeds = {wire.UD: ud_feed} if isinstance(ud_feed, dict) else {}
    t_start = time.monotonic()
    cpu_fn = cpu_clock or time.process_time
    cpu_start = cpu_fn()
    cpu_budget = CARRY_CPU_S if cpu_left is None else min(CARRY_CPU_S, max(0.0, cpu_left))
    cpu_deadline = cpu_start + cpu_budget
    try:
        at = wire.ts(as_of)
        evaluated = m._instant(as_of)
    except BAD:
        return 0, room
    if source_at is None or not 0 <= at - source_at < m.SOURCE_MAX_AGE_S:
        return 0, room
    checked, saved = load_saved(directory)
    if not checked or not saved:
        return 0, room
    if deadline is not None:
        stop_clock = deadline
    else:
        stop_clock = t_start + CARRY_BUDGET_S
        if form_deadline is not None:
            stop_clock = min(stop_clock, max(form_deadline, t_start + CARRY_OWN_S))
    if time.monotonic() >= stop_clock or cpu_budget <= 0.0 or cpu_fn() >= cpu_deadline:
        return 0, room
    from . import identity, nhl_pending
    from .settle import identity_problem

    max_pending_done = 192
    slots_left = max(0, max_pending_done - len(pending_hockey.done))
    if not slots_left:
        return 0, room
    existing_rids = {r.get("row_id") for r in pending_hockey.done}
    if stale_only:
        existing_rids.update(getattr(pending_hockey, "reverified", ()))
    roster_idx = _roster_index(players, events)
    work_items = []
    if stale_only:
        for pid, bindings in list(pending_hockey._stale_carry.items()):
            for binding in bindings:
                work_items.append(("stale", pid, binding))
    else:
        for tag, bucket in ((False, pending_hockey.wait), (True, pending_hockey._later),
                            ("timed_out", getattr(pending_hockey, "_timed_out", {}))):
            for pid, bindings in list(bucket.items()):
                for binding in bindings:
                    work_items.append((tag, pid, binding))
    candidates = []
    box_by_read = {}
    for is_later, pid_hint, binding in work_items:
        if time.monotonic() >= stop_clock or cpu_fn() >= cpu_deadline:
            break
        try:
            rid, o, prior = binding
            if rid in existing_rids or rid not in saved:
                continue
            if o.get("variant") != "standard" or rid != wire.rid(o) or not wire.valid(o):
                continue
            if (o["platform"], o["event_id"]) in locks:
                continue
            feed = feeds.get(o["platform"])
            seen = wire.ts(o["observed_at"])
            start_ts = wire.ts(o["start"])
            exp = min(start_ts, seen + m.QUOTE_MAX_AGE_S)
            if (not isinstance(feed, dict) or feed.get("state") != "ok" or wire.ts(feed["at"]) != seen
                    or not m._offer_ok("nhl", o["platform"], o, evaluated, {})):
                continue
            unpacked = _unpack_record(checked, saved[rid])
            if not unpacked:
                continue
            key, previous, stop, revision, price, linked, log, orig_read_at, orig_read_ts = unpacked
            same = price == wire.digest([o["line"], o["sides"]])
            if (key != _key(o) or not orig_read_ts <= at < exp < stop <= orig_read_ts + LIFE
                    or not previous <= seen <= at or exp > min(start_ts, seen + m.QUOTE_MAX_AGE_S)
                    or stop > source_at + m.SOURCE_MAX_AGE_S
                    or same != (revision == wire.digest(o["revision"])) or (not same and previous == seen)
                    or not _valid_saved_log(log, o, orig_read_ts)):
                continue
            pid, eid = log["player_id"], log["event_id"]
            if pid in failed_pids or pid != pid_hint or eid != prior[0] or pid != prior[1]:
                continue
            if log.get("verified_splits"):
                continue  # pending_hockey only stages full-game box-backed markets
            proof = identity.resolve(o, events, players, now=as_of, memo=memo)
            if not proof.get("resolved"):
                continue
            facts = proof["proof"]
            if (tuple(proof[k] for k in nhl_pending._FIELDS) != prior
                    or proof["source"] != "nhl" or proof.get("checked_at") != as_of
                    or identity_problem(o, proof, at=as_of)
                    or facts.get("roster_basis") or facts.get("delayed_slot")
                    or proof["player_id"] != pid or proof["event_id"] != eid
                    or wire.ts(proof["source_start"]) != start_ts
                    or not proof["team_id"] or not proof["opponent_id"]
                    or str(proof["team_id"]) == str(proof["opponent_id"])
                    or any(proofs.links.get((k, o[k]), proof[k]) != proof[k] for k in IDS)
                    or not _unique_roster_indexed(o, proof, roster_idx)):
                continue
            oldest = min(wire.ts(facts[k]) for k in ("event_observed_at", "player_observed_at"))
            if not 0 <= at - oldest < m.SOURCE_MAX_AGE_S or stop > oldest + m.SOURCE_MAX_AGE_S:
                continue
            box_by_read.setdefault(orig_read_at, set()).add(pid)
            candidates.append((is_later, pid_hint, binding, rid, o, proof, orig_read_at, stop, log, linked))
        except BAD:
            continue
    if not candidates:
        return 0, room
    now_mono = time.monotonic()
    db_deadline = (stop_clock - 0.04) if (stop_clock - now_mono) > 0.08 else stop_clock
    marks = load_marks(directory)
    confirmed_box, _ = _check_store_marks(
        history, path, "box", box_by_read, marks, db_deadline, cpu_deadline, cpu_fn,
    )
    carried = 0
    for is_later, pid_hint, binding, rid, o, proof, orig_read_at, stop, log, linked in candidates:
        if room < 200 or len(pending_hockey.done) >= max_pending_done:
            break
        if time.monotonic() >= stop_clock or cpu_fn() >= cpu_deadline:
            break
        try:
            pid = log["player_id"]
            if orig_read_at not in confirmed_box or pid not in confirmed_box[orig_read_at]:
                continue
            if any(proofs.links.get((k, o[k]), proof[k]) != proof[k] for k in IDS):
                continue
            pending_row = m._bare_row("nhl", rid, o, evaluated, pending=True)
            is_pp = o["platform"] == wire.PP
            add_link = {k: log[k] for k in IDS} if is_pp else ({k: log[k] for k in linked} if linked else None)
            if add_link:
                pending_row["link"] = add_link
            pending_row["research_log"] = dict(log, history_at=orig_read_at)
            needed = len(m._canon(pending_row).encode()) + 16
            if needed > room:
                continue
            if is_later in (True, "stale", "timed_out"):
                pending_hockey.done.append(pending_row)
            else:
                pending_hockey.done.insert(pending_hockey._primary, pending_row)
                pending_hockey._primary += 1
                del pending_hockey.done[max_pending_done:]
            bucket = (pending_hockey._stale_carry if is_later == "stale"
                      else pending_hockey._timed_out if is_later == "timed_out"
                      else pending_hockey._later if is_later else pending_hockey.wait)
            rem = [b for b in bucket.get(pid_hint, ()) if b is not binding]
            if rem:
                bucket[pid_hint] = rem
            else:
                bucket.pop(pid_hint, None)
            proofs.observe_carried(
                pending_row, proof, orig_read_at, stop, log,
                [k for k in IDS if k in pending_row.get("link", {})],
            )
            existing_rids.add(rid)
            room -= needed
            carried += 1
        except BAD:
            continue
    return carried, room


def restore(directory, doc, generation, now, *, base=None, captures=None):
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
        quote_only = doc.get("analysis_at") is None
        if not quote_only:
            if not base or doc["analysis_at"] != generation or base["built_at"] != generation:
                return
            original = {r["row_id"]: r for r in base["rows"]}
            if len(original) != len(base["rows"]):
                return
        free = m.MAX_BYTES - 512 - len(m._canon(doc))
    except BAD:
        return
    restored = linked_rows = 0
    for row in doc["rows"]:
        if free < 256:
            break
        try:
            o, q, rid = row["offer"], row["quote"], row["row_id"]
            if (rid not in records or q.get("missing_reason") != "refresh_pending" or row.get("source_lock")
                    or "forecast" in row or "link" in row or row.get("price_ladder_only") or row.get("inferred_roster")
                    or (captures is not None and rid not in captures[o["platform"]][1])):
                continue
            if quote_only and "research_log" in row:
                continue
            unpacked = _unpack_record(checked, records[rid])
            if not unpacked:
                continue
            key, previous, stop, revision, price, linked, log, read_at, read_ts = unpacked
            seen = wire.ts(o["observed_at"])
            # Evidence must remain valid for the entire life of this live quote,
            # including cached cards. Price changes require a new revision.
            same = price == wire.digest([o["line"], o["sides"]])
            if (key != _key(o) or not wire.valid(o) or rid != wire.rid(o)
                    or q["fresh"] is not True or q["observed_at"] != o["observed_at"]
                    or doc["feeds"][o["platform"]]["state"] != "ok" or wire.ts(doc["feeds"][o["platform"]]["at"]) != seen
                    or not read_ts <= at
                    or not previous <= seen <= wire.ts(q["evaluated_at"]) <= now.timestamp() < wire.ts(q["expires_at"]) < stop <= min(at, read_ts) + LIFE
                    or wire.ts(q["expires_at"]) > min(wire.ts(o["start"]), seen + m.QUOTE_MAX_AGE_S)
                    or same != (revision == wire.digest(o["revision"])) or not same and previous == seen
                    or not all(nhl_period.OFFICIAL.fullmatch(log[k]) for k in IDS)
                    or any(log[k] != o[k] for k in ("stat", "scope"))):
                continue
            extra = {"link": {k: log[k] for k in linked}} if linked else {}
            history = dict(log, history_at=read_at)
            if "research_log" not in row:
                if not quote_only and not _fresh_origin(base, original[rid], records[rid], at, checked):
                    continue
                extra["research_log"] = history
            elif not extra or row["research_log"] != history:
                # Never replace a log already supplied by the normal price pass.
                continue
            if "skater" in log:
                from offer_contracts import nhl_market
                if not same or not nhl_market.checked(dict(row, **extra)):
                    continue
            size = len(m._canon(extra))
            if size <= free:
                row.update(extra)
                free -= size
                restored += int("research_log" in extra)
                linked_rows += bool(linked)
        except BAD:
            continue
    if linked_rows:
        doc["counts"]["nhl_verified_links"] = linked_rows
    if restored:
        doc["analysis_at"] = checked
        doc["counts"]["nhl_verified_history"] = restored
        doc["counts"]["pending_history"] = doc["counts"].get("pending_history", 0) + restored
