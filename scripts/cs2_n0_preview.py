"""Read-only diagnostics for the specific 4 December N0 refusal.

No settings, forecast jobs, cache access or database writes. The database mode
needs a dedicated, preconfigured connection. The archive mode works offline.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

import perf_live as live

MATCH = 2400942
TEAMS = (8536, 12152)
BASE = "711a9caa40c5"
PRE = 8597
LATE = 1150
DAY = "2026-12-04"
LIMIT = 100_000


class Stop(ValueError):
    """The evidence no longer describes this incident."""


def _require(ok, reason):
    if not ok:
        raise Stop(reason)


def _body(path):
    if path.suffix == ".gz":
        with gzip.open(path) as f:
            return json.load(f)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def status(doc):
    s = doc.get("perf_input", doc)
    refusal = s["last_refused"]
    _require(
        s["revision"] == live.INPUT_REV == "N0"
        and s["rule"] == live.INPUT_RULE == "n0-r4"
        and s["old_top_n"] == live.OLD_TOP_N == 200
        and s["stale"] is True
        and s["resume_switch"] is False
        and s["backfill_from"] == live.BACKFILL_FROM
        and s["new_from"] == live.NEW_FROM
        and s["matches_in_n0"] == PRE + LATE
        and s["counts"]["in"] == LATE
        and s["pinned"].startswith(f"N0/n0-r4:pre={PRE};late_in={LATE};")
        and f";sha={BASE};STALE " in s["pinned"]
        and refusal["old_sha"] == BASE
        and refusal["seed_n"] == 0
        and refusal["seed"] == []
        and refusal["in_n"] == 1
        and refusal["in"] == [{"matchid": MATCH, "now": "outside_top"}]
        and s["carried"] == {"pre": [], "in": []}
        and s["evaluated_at"] < refusal["at"],
        "different verified set, active switch or different refusal",
    )
    return s


def _hash(x):
    return hashlib.sha256(json.dumps(x).encode()).hexdigest()[:12]


def _evaluation(pre, rows):
    mids = {r[0] for r in rows}
    _require(len(mids) == len(rows) and not mids.intersection(pre), "overlapping match evaluations")
    sha = _hash([sorted(pre), sorted((m, w) for m, w, *_ in rows)])
    return {
        "pre": frozenset(pre),
        "late_in": frozenset(m for m, w, *_ in rows if w == "in"),
        "sha": sha,
        "rule": live.INPUT_RULE,
        "counts": dict(Counter(r[1] for r in rows)),
    }


def _check_baseline(old):
    _require(
        old.get("rule") == live.INPUT_RULE
        and old.get("sha") == BASE
        and len(set(old["pre"])) == PRE
        and len(set(old["late_in"])) == LATE
        and MATCH in old["late_in"]
        and not set(old["pre"]).intersection(old["late_in"]),
        "baseline does not match the stored verified set",
    )


def compare(old, fresh, why):
    """Stricter preview than the general resume switch. Only this one loss is permitted."""
    _check_baseline(old)
    _require(
        fresh["rule"] == old["rule"]
        and set(fresh["pre"]) == set(old["pre"])
        and not set(fresh["late_in"]).intersection(fresh["pre"])
        and set(old["late_in"]) - set(fresh["late_in"]) == {MATCH}
        and why.get(MATCH) == "outside_top",
        "another match changed or no longer a rank-only refusal",
    )
    merged = live._carry(old, fresh, why)
    _require(
        not live._shrunk(old, merged)
        and not merged.get("carried_pre")
        and merged.get("carried_in") == {MATCH}
        and set(old["late_in"]) <= set(merged["late_in"]),
        "candidate is not a strict preservation of verified membership",
    )
    return merged


def _reconstruct(s, pre, rows):
    """Reconstruction can lose overwritten fetch times. Accept only an exact native digest match."""
    before = s["evaluated_at"]
    initial = [(m, w) for m, w, _, f in rows if m != MATCH and f is not None and f.timestamp() <= before]
    initial.append((MATCH, "in"))
    old = _evaluation(pre, initial)
    if old["sha"] != BASE:
        return None
    _check_baseline(old)
    return old


def _loss_evidence(teams, ranks, maps):
    _require(teams == set(TEAMS), "unexpected clubs on the carried match")
    for d, prior in (("2026-12-03", (148, 198)), (DAY, (146, 201))):
        _require(
            tuple(ranks.get((d, t)) for t in TEAMS) == prior,
            "ranking history differs from the recorded boundary",
        )
    _require(
        maps == {1: {8536: (13, 6), 12152: (6, 13)}, 2: {8536: (13, 7), 12152: (7, 13)}},
        "the recorded two-map match is incomplete or changed",
    )


def _dated_sql():
    # Preserve the exact production classification and return the current raw observation clock as well.
    q = live._LATE_SQL
    for old, new in (
        ("mo.date AS md, dd.snap", "mo.date AS md, dd.snap, l.f AS fetched"),
        ("l.snap\nFROM late", "l.snap, l.fetched\nFROM late"),
        ("'no_raw_page', NULL::date FROM", "'no_raw_page', NULL::date, NULL::timestamptz FROM"),
    ):
        _require(q.count(old) == 1, "production N0 SQL changed")
        q = q.replace(old, new)
    return q


_TARGET_SQL = """
SELECT mo.date, mm.number, t.teamid, o.teamid, t.score, o.score,
       count(*),count(distinct ps.playerid),count(ps.k),min(ps.k)
FROM match_overview mo
JOIN match_maps mm ON mm.matchid=mo.matchid
JOIN matches t ON t.matchid=mo.matchid AND t.mapid=mm.mapid AND t.sideid=0
JOIN matches o ON o.matchid=t.matchid AND o.mapid=t.mapid AND o.sideid=0 AND o.teamid<>t.teamid
JOIN player_stats ps ON ps.matchid=t.matchid AND ps.mapid=t.mapid AND ps.teamid=t.teamid AND ps.sideid=0
WHERE mo.matchid=%s
GROUP BY mo.date,mm.number,t.teamid,o.teamid,t.score,o.score LIMIT 5
"""


def _snapshot(query, s, *, runtime=None):
    seeds = query(live._PRE_SQL, live._W, LIMIT)
    pre = frozenset(r[0] for r in seeds)
    _require(len(seeds) == len(pre) == PRE, "changed count of seed matches")
    rows = query(_dated_sql(), live._W, LIMIT)
    fresh = _evaluation(pre, rows)
    _require(
        not any(fresh["counts"].get(k, 0) for k in ("no_raw_page", "no_teams", "no_snapshot")),
        "incomplete raw data, team or snapshot",
    )
    why = {m: w for m, w, *_ in rows if w != "in"}
    _require(why.get(MATCH) == "outside_top", "match is absent or no longer outside_top")
    target = next(r for r in rows if r[0] == MATCH)
    _require(target[3] is not None and target[2] is not None, "missing current rank and fetch clocks")
    rank_query = """SELECT date,teamid,rank FROM team_rankings
                  WHERE teamid=ANY(%s) AND date IN (%s,%s) LIMIT 5"""
    rr = query(rank_query, (list(TEAMS), "2026-12-03", DAY), 4)
    maps = defaultdict(dict)
    team_ids = set()
    for day, idx, t, other, a, b, n, np, nk, mk in query(_TARGET_SQL, (MATCH,), 4):
        _require(
            str(day) == DAY and {t, other} == set(TEAMS) and n == np == nk == 5 and mk >= 0,
            "incomplete map or different contestants",
        )
        maps[idx][t] = (a, b)
        team_ids.add(t)
    _loss_evidence(team_ids, {(str(d), t): r for d, t, r in rr}, dict(maps))
    old = _reconstruct(s, pre, rows)
    same = s["last_refused"]["new_sha"] == fresh["sha"]
    result = {
        "control_sha": BASE,
        "control_matches": PRE + LATE,
        "db_sha": fresh["sha"],
        "db_counts": fresh["counts"],
        "named_loss": MATCH,
        "rank_date": str(target[2]),
        "retained_fetch": target[3].isoformat(),
        "verified_digest_reconstructed": old is not None,
        "exact_refusal_replayed": same,
        "state": "blocked",
        "live_action": False,
    }
    if old is None and not same:
        result["reason"] = (
            "No exact baseline and the current evaluation changed. Require a matching refusal receipt."
        )
        return result, None, None
    # A matching service refusal identifies every ID absent from the new evaluation.
    # This suffices for the exact AFTER set, never for inferring unobserved BEFORE IDs.
    if old:
        merged = compare(old, fresh, why)
    else:
        merged = dict(fresh, late_in=fresh["late_in"] | {MATCH}, sha=_hash([fresh["sha"], [], [MATCH]]))
    n = len(merged["pre"]) + len(merged["late_in"])
    _require(n >= PRE + LATE, "fresh set is smaller than the verified set")
    result.update(
        state="membership_preview_only",
        candidate_matches=n,
        candidate_sha=merged["sha"],
        carried=[MATCH],
        added=n - PRE - LATE,
        dropped=0,
    )
    if runtime is not None:
        import perf_n0_2400942 as incident

        _require(old is not None and same, "contemporaneous receipt and exact baseline required")
        proof = incident.evidence(runtime, [(m, w, snap) for m, w, snap, _ in rows])
        candidate = incident.candidate(live, dict(old, verified_at=s["evaluated_at"]), fresh, why, proof)
        _require(
            candidate["sha"] == merged["sha"]
            and candidate["late_in"] == merged["late_in"]
            and candidate["pre"] == merged["pre"],
            "runtime and offline comparison diverge",
        )
        result["runtime_proof"] = {
            "case": candidate["incident"],
            "decision": candidate["incident_hash"],
            "members_sha256": candidate["members_sha256"],
            "writes": False,
        }
    return result, old, merged


def _read_only(connection, report, *, clock=time.monotonic, visitor=None, runtime=False):
    """Dedicated idle autocommit connection only. Six seconds idle cap and bounded result sets."""
    s = status(report)
    _require(
        connection.autocommit is True and connection.get_transaction_status() == 0,
        "dedicated idle connection required",
    )
    deadline = clock() + 12
    with connection.cursor() as cur:
        cur.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            cur.execute("SET LOCAL lock_timeout = '200ms'")
            cur.execute("SET LOCAL statement_timeout = '5s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout = '6s'")

            def query(sql, params, max_rows):
                _require(clock() < deadline, "preview time budget reached")
                cur.execute(sql, params)
                rows = cur.fetchmany(max_rows + 1)
                _require(len(rows) <= max_rows, "preview row budget reached")
                return rows

            class GuardedCursor:
                def execute(self, sql, params):
                    self.rows = query(sql, params, 21)

                def fetchall(self):
                    return self.rows

                def fetchone(self):
                    return self.rows[0]

            report, old, merged = _snapshot(query, s, runtime=GuardedCursor() if runtime else None)
            if visitor:
                cur.execute("SET LOCAL jit = off")
                _require(
                    old is not None and merged is not None and report["exact_refusal_replayed"],
                    "require a contemporaneous exact receipt and recovered baseline",
                )
                return visitor(query, report, old, merged)
            return report
        finally:
            cur.execute("ROLLBACK")


def inspect(connection, report, *, clock=time.monotonic):
    return _read_only(connection, report, clock=clock)


def inspect_runtime(connection, report, *, clock=time.monotonic):
    """Exercise the incident proof against a reconstructed control. No application or disk writes."""
    return _read_only(connection, report, clock=clock, runtime=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("postgres",))
    parser.add_argument("status", type=Path)
    args = parser.parse_args()
    doc = _body(args.status)
    status(doc)
    from contextlib import closing

    import psycopg2

    try:
        with closing(psycopg2.connect("", connect_timeout=5, application_name="n0_readonly_preview")) as con:
            con.autocommit = True
            out = inspect(con, doc)
    except psycopg2.Error as error:
        raise SystemExit(f"Read-only preview failed ({type(error).__name__})") from None
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0 if out["state"] != "blocked" else 2


if __name__ == "__main__":
    raise SystemExit(main())
