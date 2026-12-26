"""Bounded worker-only review writer for saved soccer and tennis forecasts.

Forecast generation and its frozen source stay in expansion_forecasts. Reuse
its queue, result rules and first-review identity. Source failures advance
the rotation without settling a pick. A corrected doubles total links to
the last review because that feed reuses the same fixture ID indefinitely.
"""

import json
import lzma
import math
import sqlite3
import time
import zlib
from contextlib import closing
from offer_contracts import expansion_results

from . import expansion_doubles as doubles
from . import expansion_forecasts as fc
from . import soccer_subvoid as subvoid
from . import store
from .contracts import now_utc, parse_utc

READ_ERRORS = (
    OSError,
    sqlite3.Error,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,
    EOFError,
    lzma.LZMAError,
    zlib.error,
)
MAX_STATS = 2000


def stat_reader(sport):
    """Check ownership once per unchanged competition file/WAL within one pass."""
    from . import expansion_history
    from .expansion_research import _checked_paths

    checked = _checked_paths(fc.boards.root(sport).parent, expansion_history)

    def read(comp, eid, now, previous=None):
        owner, league = fc.COMPETITIONS[comp]
        if owner != sport:
            raise ValueError("wrong sport")
        path = checked(comp)
        with closing(store.connect(path, read_only=True)) as source:
            rows = store._latest_rows(source, "stat", "event_id=?", [eid], now, MAX_STATS + 1)
        if len(rows) > MAX_STATS:
            raise ValueError("incomplete result set")
        signature = fc.digest([row["record_id"] for row in rows]) if previous is not None else None
        if signature is not None and signature == previous:
            return signature, None
        by_key = {}
        for row in rows:
            obs = store._rec(row)
            if (
                obs.KIND != "stat"
                or obs.event_id != eid
                or obs.league != league
                or obs.known_at > now
                or obs.participant_id != row["player_id"]
                or obs.stat != row["stat"]
                or obs.identity() != (row["source"], row["source_key"])
                or type(obs.final) is not bool
                or obs.value is not None
                and (type(obs.value) not in (int, float) or not math.isfinite(obs.value))
            ):
                raise ValueError("stat identity mismatch")
            by_key.setdefault((obs.participant_id, obs.stat, obs.scope), []).append((row, obs))
        return signature, by_key

    return read


def _write(c, f, now, actual, result_ids, known_at, participation=None, previous=None, void_rule=None, proof=None):
    key = [f["id"], result_ids]
    if previous is not None:
        key.extend([previous, actual])
    outcome = (
        None if actual is None else "push" if actual == f["line"] else "over" if actual > f["line"] else "under"
    )
    report = {
        "forecast_id": f["id"],
        "actual": actual,
        "outcome": outcome,
        "won": None if outcome in (None, "push") else outcome == f["side"],
        "projection_error": None if actual is None else f["projection"] - actual,
        "result_ids": result_ids,
        "known_at": known_at,
        "kind": "model_evaluation",
        "book_settlement": False,
    }
    if participation is not None:
        report["participation"] = participation
    if void_rule is not None:
        report["void_rule"] = void_rule
    if proof is not None:
        report["result_evidence"] = proof
    if previous is not None:
        report["supersedes"] = previous
    return c.execute(
        "INSERT OR IGNORE INTO reviews VALUES (?,?,?,?)", (fc.digest(key), f["id"], now, fc.encode(report))
    ).rowcount


def _stat_review(c, f, by_key, now):
    # Match the frozen count/component rules, including opt-in FotMob
    # minutes, alternative scopes and superseded non-participation.
    # soccer-subvoid-1220: a substitute who came on is void on the start-rule platforms (soccer_subvoid.sub_void), first.
    proof = expansion_results.evidence(f)
    if expansion_results.required(f) and not proof:
        return 0
    sub_rows = subvoid.sub_void(f, by_key)
    if sub_rows:
        actual, candidates = None, sub_rows
    elif proof:
        from . import expansion_exact_results
        actual, candidates = expansion_exact_results.actual(proof, by_key, now)
        if not candidates and proof["sport"] == "soccer":
            candidates = fc._did_not_play(f, by_key)
    elif f.get("component_model"):
        actual, candidates = fc.stats.actual(f, by_key)
        if not candidates:
            candidates = fc._did_not_play(f, by_key)
    else:
        candidates = []
        for scope in f.get("settle_scopes") or [f["history_scope"]]:
            candidates = by_key.get((f["identity"]["player_id"], f["stat"], scope), [])
            if candidates:
                break
        zero = False
        if (
            not candidates
            and f["stat"] in fc.FM_ZERO_STATS
            and f["history_scope"] == "regulation"
            and fc.fm_zero_settle_on()
        ):
            candidates = [
                (r, o)
                for r, o in by_key.get((f["identity"]["player_id"], "minutes", "regulation"), [])
                if o.source == "fotmob"
            ]
            zero = bool(candidates)
        if not candidates:
            candidates = fc._did_not_play(f, by_key)
            actual = None
        elif zero:
            valid = all(
                o.final and o.participation == "played" and o.value is not None and 0 < o.value <= 90
                for _, o in candidates
            )
            actual = 0.0 if valid else None
        else:
            values = {o.value for _, o in candidates}
            valid = (
                all(
                    o.final and o.participation == "played" and o.value is not None and math.isfinite(o.value)
                    for _, o in candidates
                )
                and len(values) == 1
            )
            actual = next(iter(values)) if valid else None
    if not candidates:
        return fc._supersede_void(c, f, by_key, now)
    if proof and actual is None:
        # Only an explicit, post-start ESPN lineup marker can void these.
        if proof["sport"] != "soccer" or any(
            o.source != "espn" or o.source_ref != proof["event_id"].split(":")[-2]
            or o.event_id != proof["event_id"] or o.participant_id != proof["player_id"]
            or not parse_utc(proof["start"]) < parse_utc(o.observed_at) <= parse_utc(o.known_at) <= parse_utc(now)
            for _, o in candidates
        ):
            return 0
    result_ids = sorted(r["record_id"] for r, _ in candidates)
    skip, previous = subvoid.sub_flip(c, f, by_key, actual, result_ids, bool(sub_rows))
    if skip:
        return 0
    known = max(o.known_at for _, o in candidates)
    if proof and actual is not None:
        known = max([known] + [row["last_seen_at"] for row, _ in candidates
                               if "last_seen_at" in row.keys() and row["last_seen_at"]], key=parse_utc)
    return _write(
        c,
        f,
        now,
        actual,
        result_ids,
        known,
        sorted({str(o.participation) for _, o in candidates}),
        previous=previous,
        void_rule=subvoid.SUB_RULE if sub_rows else None,
        proof=proof,
    )


def _doubles_review(c, f, fixture, now):
    ident = f["identity"]
    eid, comp = ident["event_id"], ident["competition"]
    if (
        fixture["event_id"] != eid
        or fixture["tour"] != comp
        or comp not in ("atp", "wta")
        or not eid.startswith(f"{comp}:espn:{comp}_doubles:")
        or f["stat"] not in doubles.STATS
        or len(fixture["sides"]) != 2
        or len({s["id"] for s in fixture["sides"]}) != 2
        or ident["player_id"] not in {s["id"] for s in fixture["sides"]}
    ):
        raise ValueError("doubles identity mismatch")
    if fixture["status"] != "final":
        return 0
    actual = fixture.get(f["stat"])
    if actual is None:
        return 0
    if type(actual) is not int or actual <= 0:
        raise ValueError("invalid doubles total")
    observed = parse_utc(fixture["observed_at"])
    if observed > parse_utc(now):
        raise ValueError("future doubles result")
    last = c.execute(
        "SELECT id, made_at, payload FROM reviews WHERE forecast_id=? ORDER BY rowid DESC LIMIT 1", (f["id"],)
    ).fetchone()
    if last is not None:
        prior = json.loads(last["payload"])
        if prior["forecast_id"] != f["id"] or prior["result_ids"] != [eid]:
            raise ValueError("doubles review identity mismatch")
        if prior["actual"] == actual:
            return 0
        if observed < parse_utc(last["made_at"]):
            raise ValueError("stale doubles correction")
    return _write(c, f, now, actual, [eid], now, previous=last["id"] if last else None)


def _queue(c, now):
    events = fc._settle_queue(c, now)
    if not fc.settle_rotation_on():
        return events
    # A failed final check is still due even if 'checked' has crossed
    # CORRECTION_DAYS. These are rechecks, behind the first-result tier.
    retries = c.execute(
        "SELECT * FROM review_retry WHERE start<? ORDER BY at, start LIMIT ?", (now, fc.SETTLE_EVENTS)
    ).fetchall()
    if not retries:
        return events
    pending = {(r["competition"], r["event_id"]) for r in events}
    first, later = [], []
    for event in events:
        try:
            start = parse_utc(event["start"])
            at = parse_utc(event["at"]) if event["at"] else None
            due = at is None or (
                (at - start).total_seconds() < fc.RESULT_LAG_S <= (parse_utc(now) - start).total_seconds()
            )
        except (TypeError, ValueError):
            due = False
        (first if due else later).append(event)
    later.extend(r for r in retries if (r["competition"], r["event_id"]) not in pending)
    later.sort(key=lambda r: (r["at"] or "", r["start"] or ""))
    return (first + later)[: fc.SETTLE_EVENTS]


def _mark(c, comp, eid, now, failed):
    key = comp + "|" + eid
    c.execute("INSERT OR REPLACE INTO checked VALUES (?,?)", (key, now))
    if not failed:
        c.execute("DELETE FROM review_retry WHERE event_key=?", (key,))
        return
    # Only retain failed attempts that would otherwise cause retirement.
    # Other events remain visible to the original rotation without extra state.
    start = c.execute(
        "SELECT MIN(start) FROM forecasts WHERE competition=? AND event_id=?", (comp, eid)
    ).fetchone()[0]
    try:
        expired = (parse_utc(now) - parse_utc(start)).days >= fc.CORRECTION_DAYS
    except (TypeError, ValueError, AttributeError):
        return
    if (
        expired
        and c.execute(
            """SELECT 1 FROM forecasts f JOIN reviews r ON f.id=r.forecast_id
            WHERE f.competition=? AND f.event_id=? LIMIT 1""",
            (comp, eid),
        ).fetchone()
    ):
        c.execute("INSERT OR REPLACE INTO review_retry VALUES (?,?,?,?,?)", (key, comp, eid, start, now))


def _event(c, sport, comp, eid, now, by_key):
    # The transaction serializes checking the last doubles value with its
    # append. An invalid fixture or payload rolls the whole event back.
    with c:
        c.execute("BEGIN IMMEDIATE")
        fixture = None
        if by_key is None:
            if sport != "tennis":
                raise ValueError("wrong sport")
            fixture = doubles.load(fc.boards.root(sport))[eid]
        added = 0
        for row in c.execute("SELECT id,payload FROM forecasts WHERE competition=? AND event_id=?", (comp, eid)):
            f = json.loads(row["payload"])
            if f["id"] != row["id"] or f["identity"]["event_id"] != eid or f["identity"]["competition"] != comp:
                raise ValueError("forecast identity mismatch")
            if by_key is None:
                added += _doubles_review(c, f, fixture, now)
            else:
                added += _stat_review(c, f, by_key, now)
        _mark(c, comp, eid, now, False)
    return added


def settle(sport, now=None, budget_s=3, *, queue_limit=None):
    """Run the existing bounded rotation, committing progress one event at a time."""
    # Empty stores have no saved reviews and bootstrap through their owner.
    if not (fc.boards.root(sport) / "forecasts.db").exists():
        return fc.settle(sport, now, budget_s=budget_s)
    now = now or now_utc()
    deadline = time.monotonic() + budget_s
    read = stat_reader(sport)
    added = unread = visited = 0
    with closing(fc.connect(sport)) as c:
        c.execute("CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)")
        c.execute("""CREATE TABLE IF NOT EXISTS review_retry(
            event_key TEXT PRIMARY KEY, competition TEXT, event_id TEXT, start TEXT, at TEXT)""")
        before = time.monotonic()
        rows = _queue(c, now)
        queue_s = round(time.monotonic() - before, 4)
        # A slow queue must not consume the whole visit window. Borrow only
        # measured time beyond half the normal allowance, within this cycle.
        extra = 0.
        if rows and queue_limit is not None and budget_s > 0:
            extra = max(0., min(queue_limit-deadline, budget_s, queue_s-.5*budget_s))
            deadline += extra
        for event in rows:
            if time.monotonic() >= deadline:
                break
            visited += 1
            comp, eid = event["competition"], event["event_id"]
            try:
                by_key = None if "_doubles:" in eid else read(comp, eid, now)[1]
            except READ_ERRORS:
                pass
            else:
                try:
                    added += _event(c, sport, comp, eid, now, by_key)
                    continue
                except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
                    pass
            # Never treat operational errors writing the review DB as a
            # failed source read. They still reach the worker's stage guard.
            with c:
                _mark(c, comp, eid, now, True)
            unread += 1
    report = {"added": added, "queued": len(rows), "queue_s": queue_s, "visited": visited, "unread": unread}
    if extra:
        report["queue_extension_s"] = round(extra, 4)
    return report
