"""Opt-in exception for one independently verified N0 ranking transition.

Process startup only. No wildcard, no database writes to HLTV. The durable
branch is separate from hltv_store, including its timed cache pruning.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC

import hltv_store

SWITCH = "CS2_N0_KEEP_2400942_1215"
ACTIVE = os.environ.get(SWITCH, "").strip() == "1"
PIN = ContextVar("n0_2400942_projection", default=None)
MATCH = 2400942
RULE = "n0-r4"
BASE = "711a9caa40c5"
VERIFIED_AT = 1796412024.744191
BASE_IDS = "c136a0b19dae7e9b6615c40a8814b9d5b099dbdb16a35d1db54573b7c1fc5f86"
CAPTURE = "76cb73b1a060ae55572bd3724a8eb76730450a8d6d07be89877064cc0c883a9b"
IMPACT = "f7d6c9317e0c86b0cdc0e057d5c90f2e2f69af912677129af025066101652b28"
CASE = "N0-2400942-20261215-v1"
DAY = "2026-12-04"
RETAINED = "2026-12-04T13:23:33.163587+00:00"
RANKS = {("2026-12-03", 8536): 148, ("2026-12-03", 12152): 198, (DAY, 8536): 146, (DAY, 12152): 201}
SCORES = {
    (1, 8536): (12152, 13, 6),
    (1, 12152): (8536, 6, 13),
    (2, 8536): (12152, 13, 7),
    (2, 12152): (8536, 7, 13),
}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def members(record):
    return digest([sorted(record["pre"]), sorted(record["late_in"])])


class Refusal(ValueError):
    """The authorized incident or its durable history cannot be verified."""


def require(ok, reason):
    if not ok:
        raise Refusal(reason)


def original(old):
    require(
        old
        and old.get("rule") == RULE
        and old.get("sha") == BASE
        and old.get("verified_at") == VERIFIED_AT
        and MATCH in old["late_in"]
        and members(old) == BASE_IDS
        and not old.get("carried_pre")
        and not old.get("carried_in"),
        "exact verified N0 baseline required",
    )
    return old


def _proof():
    return digest(
        [CASE, BASE_IDS, MATCH, RETAINED, sorted(RANKS.items()), sorted(SCORES.items()), CAPTURE, IMPACT]
    )


_MAPS = """
SELECT mo.date, mm.number, t.teamid, o.teamid, t.score, o.score, ps.playerid, ps.k
FROM match_overview mo
JOIN match_maps mm ON mm.matchid=mo.matchid
JOIN matches t ON t.matchid=mo.matchid AND t.mapid=mm.mapid AND t.sideid=0
JOIN matches o ON o.matchid=t.matchid AND o.mapid=t.mapid AND o.sideid=0 AND o.teamid<>t.teamid
JOIN player_stats ps ON ps.matchid=t.matchid AND ps.mapid=t.mapid AND ps.teamid=t.teamid AND ps.sideid=0
WHERE mo.matchid=%s LIMIT 21
"""


def evidence(cur, late):
    """Same read-only repeatable-read snapshot as the raw membership verdict."""
    targets = [(why, str(snap)) for mid, why, snap in late if mid == MATCH]
    if len(targets) == 1 and targets[0][0] == "in":
        return None  # no exception needed
    if targets != [("outside_top", DAY)]:
        return None  # normal loss reporting will refuse it
    cur.execute("SELECT min(fetched_at) FROM raw_pages WHERE matchid=%s", (MATCH,))
    retained = cur.fetchone()[0]
    require(
        retained is not None
        and retained.tzinfo is not None
        and retained.astimezone(UTC).isoformat() == RETAINED,
        "different retained observation",
    )
    cur.execute(
        """SELECT date,teamid,rank FROM team_rankings WHERE teamid=ANY(%s)
                   AND date IN (%s,%s) LIMIT 5""",
        ([8536, 12152], "2026-12-03", DAY),
    )
    ranks = cur.fetchall()
    require(len(ranks) == 4 and {(str(d), t): r for d, t, r in ranks} == RANKS, "different ranking transition")
    cur.execute(_MAPS, (MATCH,))
    teams = {k: set() for k in SCORES}
    rows = cur.fetchall()
    require(len(rows) == 20, "incomplete scoreboards")
    for day, m, t, opp, a, b, p, k in rows:
        require(
            str(day) == DAY and SCORES.get((m, t)) == (opp, a, b) and p and k is not None and k >= 0,
            "different participants, date, scores or missing kills",
        )
        teams[m, t].add(p)
    require(
        all(len(ids) == 5 for ids in teams.values())
        and all(teams[i, 8536].isdisjoint(teams[i, 12152]) for i in (1, 2)),
        "ambiguous players",
    )
    return _proof()


@contextmanager
def snapshot(cur):
    if not ACTIVE:
        yield
        return
    cur.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    try:
        cur.execute("SET LOCAL lock_timeout = '200ms'")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute("SET LOCAL idle_in_transaction_session_timeout = '6s'")
        yield
    finally:
        cur.execute("ROLLBACK")


def candidate(live, old, new, why, proof):
    """Authorize exactly the named loss. Every other change still faces the native shrink guard."""
    if old.get("incident"):
        require(
            old["incident"] == CASE
            and old["incident_hash"] == _proof()
            and old["members_sha256"] == members(old),
            "unexpected branch authority",
        )
    else:
        original(old)
    require(
        old["rule"] == new["rule"] == live.INPUT_RULE == RULE
        and live.OLD_TOP_N == 200
        and live.INPUT_REV == "N0"
        and live.BACKFILL_FROM == "2026-10-12 21:27:00+00"
        and live.NEW_FROM == "2026-10-12",
        "N0 rule changed",
    )
    require(
        not set(new["pre"]) & set(new["late_in"]) and not (new.get("carried_in") or new.get("carried_pre")),
        "overlapping or previously modified evaluation",
    )
    result = new
    if live._shrunk(old, new):
        lost = live._lost_detail(old, new, why)
        require(
            lost["seed_n"] == 0
            and lost["in_n"] == 1
            and lost["in"] == [{"matchid": MATCH, "now": "outside_top"}]
            and MATCH in old["late_in"]
            and proof == _proof(),
            "only the verified ranking transition may be retained",
        )
        sha = hashlib.sha256(json.dumps([new["sha"], [], [MATCH]]).encode()).hexdigest()[:12]
        result = dict(
            new,
            late_in=frozenset(new["late_in"]) | {MATCH},
            carried_in=frozenset({MATCH}),
            carried_pre=frozenset(),
            db_sha=new["sha"],
            sha=sha,
        )
    require(
        not live._shrunk(old, result) and MATCH in result["late_in"],
        "another verified game or seed would disappear",
    )
    return dict(result, incident=CASE, incident_hash=_proof(), members_sha256=members(result))


def _path():
    return hltv_store.DB_PATH.with_name("perf_n0_2400942.sqlite3")


def _pack(value):
    def encode(s):
        if isinstance(s, (set, frozenset)):
            return sorted(s)
        raise TypeError("unexpected N0 value")

    return json.dumps(value, default=encode, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _unpack(row):
    value = json.loads(row[0])
    require(digest(value) == row[1], "corrupt N0 branch")
    for field in ("pre", "late_in", "carried_in", "carried_pre"):
        if field in value:
            value[field] = frozenset(value[field])
    return value


def _read(con):
    data = {
        name: _unpack((body, checksum))
        for name, body, checksum in con.execute("SELECT name,body,checksum FROM state")
    }
    root = original(data["original"])
    current = data["active"]
    require(
        current["incident"] == CASE
        and current["incident_hash"] == _proof()
        and current["members_sha256"] == members(current)
        and current["rule"] == RULE
        and root["pre"] <= current["pre"]
        and root["late_in"] <= current["late_in"] | current["pre"]
        and MATCH in current["late_in"]
        and current["verified_at"] >= VERIFIED_AT,
        "inconsistent N0 branch",
    )
    latest = con.execute("SELECT receipt,checksum FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    require(latest is not None, "missing N0 history")
    audit = json.loads(latest[0])
    require(
        digest(audit) == latest[1]
        and audit["after"] == current["sha"]
        and audit["members"] == current["members_sha256"]
        and audit["evidence"] == _proof(),
        "different N0 audit receipt",
    )
    return root, current


def read_branch():
    path = _path()
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as con:
        con.execute("BEGIN")
        return _read(con)


def commit(root, base, new):
    """Persist before publication. A concurrent newer branch always wins this comparison."""
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0.2, isolation_level=None)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute("CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, body TEXT, checksum TEXT)")
            con.execute(
                "CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, receipt TEXT, checksum TEXT)"
            )

            def save(name, value):
                payload = _pack(value)
                con.execute(
                    "INSERT OR REPLACE INTO state VALUES (?,?,?)", (name, payload, digest(json.loads(payload)))
                )

            if con.execute("SELECT 1 FROM state LIMIT 1").fetchone():
                _, current = _read(con)
                require(
                    current["sha"] == base["sha"] and members(current) == members(base),
                    "N0 branch advanced during evaluation",
                )
            else:
                original(base)
                save("original", original(root))
            require(
                set(base["pre"]) <= set(new["pre"])
                and set(base["late_in"]) <= set(new["pre"]) | set(new["late_in"]),
                "verified membership changed before publication",
            )
            save("active", new)
            if base["sha"] != new["sha"] or base.get("members_sha256") != new["members_sha256"]:
                row = con.execute("SELECT checksum FROM audit ORDER BY id DESC LIMIT 1").fetchone()
                proof = {
                    "case": CASE,
                    "evidence": _proof(),
                    "previous": row[0] if row else BASE_IDS,
                    "at": new["verified_at"],
                    "before": base["sha"],
                    "raw": new.get("db_sha", new["sha"]),
                    "after": new["sha"],
                    "carried": sorted(new.get("carried_in", ())),
                    "members": new["members_sha256"],
                    "additions": sorted((new["pre"] | new["late_in"]) - (base["pre"] | base["late_in"])),
                }
                con.execute("INSERT INTO audit(receipt,checksum) VALUES (?,?)", (_pack(proof), digest(proof)))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise


def start_render():
    """Web entrypoint only, before importing picklog or any projection module.

    Respect an explicit setting. Only the inspected disk may opt in implicitly.
    The ordinary loader remains authoritative on a new or unrelated disk.
    Never reset an existing branch if the disk cannot be read.
    """
    global ACTIVE
    if os.environ.get("RENDER", "").lower() != "true" or SWITCH in os.environ:
        return
    if os.environ.get("CS2_N0_RESUME_1210", "").strip().lower() in ("1", "yes", "true", "on"):
        return
    if not _path().is_file():
        try:
            stored = hltv_store.load(("perf_n0", "N0", RULE), max_age_days=60)
            original(stored[1] if stored else None)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, OSError, sqlite3.Error):
            # No proof at startup. Keep the ordinary loader.
            return
    os.environ[SWITCH] = "1"
    ACTIVE = True


def evaluate(memory):
    """Return the native loader's result tuple. No active record is visible until commit."""
    import perf_live as live

    fallback = None
    refused = None
    try:
        durable = read_branch()
        if durable:
            root, base = durable
        else:
            stored = hltv_store.load(live.STORE_KEY, max_age_days=live.STORE_MAX_AGE_DAYS)
            root = base = original(stored[1] if stored else None)
        require(memory is None or not live._shrunk(memory, base), "durable N0 branch behind memory")
        fallback = (base["verified_at"], base)
        require(not live.resume_on(), "disable broad N0 resume before using the named incident")
        new = live._load_n0()
        why = new.pop("_why", None) or {}
        proof = new.pop("_incident_proof", None)
        if live._shrunk(base, new):
            refused = live._lost_detail(base, new, why)
        out = candidate(live, base, new, why, proof)
        out["verified_at"] = time.time()
        commit(root, base, out)
        return out, None, None, None
    except Exception as exc:  # noqa: BLE001 - all loader failures must release waiters and preserve the last verified set
        err = live.Shrunk(f"N0 incident refused: {exc}") if isinstance(exc, Refusal) else exc
        return None, err, fallback, refused


def rollback_copy():
    """A cold start after pruning may need the protected original, never the active branch."""
    pair = read_branch()
    return (pair[0]["verified_at"], pair[0]) if pair else None


@contextmanager
def pin(get):
    """A projection, including the two team round-share reads, uses one revision."""
    if not ACTIVE or PIN.get() is not None:
        yield
        return
    token = PIN.set(get())
    try:
        yield
    finally:
        PIN.reset(token)


def cache_suffix(get):
    if not ACTIVE:
        return ()
    record = get()
    return (CASE, record.get("members_sha256") or members(record))
