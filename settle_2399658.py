"""settle-2399658 (owner 2026-12-20 "No more shadow tests. I want actual results."): a one-time, committed settlement
correction for ONE match - HLTV 2399658 (Eternal Fire vs Nuclear TigeRES, 2026-10-17).

Why: map 2 (mapstatsid 241953, a 29-round overtime map) was stored from a page captured at 24 rounds, so every pick on this
match settled 1-8 kills / headshots short (research/esports_accuracy_2026_10_25/RESULTS.md: 19 first-forecast units,
3 outcome flips). Fix 7f1fe19 makes settlement wait on such a map, but picks already settled were never re-read - the
production write had been held since 2026-10-25. Backfills ship as committed code (owner 2026-12-11), so this module runs
once from the server start on the live service, never by hand.

Rules:
- only picks already settled / pushed whose match is this one: the BO3.gg slug, hltv-2399658, or a stored HLTV result for
  2399658. All of them are Maps 1-2 lines (scope 12); another scope is listed, never written.
- HLTV is read by this match id directly (hltv._player_ids + hltv._series_rows, exactly as hltv.settle_totals does for an
  hltv-<id> pick): picklog.scope_result cannot re-find a BO3.gg-slug pick of October any more (the canonical match lookup
  answers "no HLTV match of these teams within 3 h", dry run 2026-12-20), so it would skip every row.
- identity check: HLTV's map 1 (complete on 2026-10-17) must equal the map 1 the stored settlement used, else skipped.
  A map still incomplete, a missing player, an HLTV blip: retried, never written - never a void from here.
- the new outcome is picklog._outcome on HLTV's Maps 1-2 total, the same rule settlement uses; the write is
  compare-and-set on the stored outcome, so a re-run (or a row changed meanwhile) writes nothing twice. Every write is
  appended to picklog.CORRECTIONS (settlement_corrections.jsonl: old + new, the file learning checks) and the stored
  result gets the new per-map detail plus `recheck_2399658` (the old outcome and when).
- SCOUT_SETTLE_2399658=0 turns the job off (nothing read, nothing written); it is not an undo - each correction's old
  values are in the corrections file and the row's result. A done-marker next to picks.db records the per-row
  before / after; /admin/settle_2399658.json shows it (or a dry run before it has run).
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

import picklog

HLTV_MATCH = 2399658
SLUGS = ("eternal-fire-vs-nuclear-tigeres-17-10-2026", f"hltv-{HLTV_MATCH}")
START_DELAY_S = 180          # after boot: the board, preload and settlement threads come first
RETRY_S = 1800               # HLTV unreachable / scoreboard not complete: try again this much later
MAX_TRIES = 48               # a day of retries, then the marker records what is left
_RUN_LOCK = threading.Lock()


def enabled(env=None):
    return (os.environ if env is None else env).get("SCOUT_SETTLE_2399658", "1").strip() != "0"


def marker_path():
    return picklog.DB.parent / "settle_2399658.json"


def _candidates():
    con = picklog._read_db()
    try:
        return [dict(r) for r in con.execute(
            "SELECT * FROM picks WHERE status IN ('settled', 'push') AND (match_slug IN (?, ?) OR result LIKE ?) ORDER BY id",
            (*SLUGS, f'%"hltv_match": {HLTV_MATCH}%'))]
    finally:
        con.close()


def _stored(r):
    try:
        d = json.loads(r.get("result") or "{}")
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def _hltv_maps(cur, r):
    """("ok", Maps 1-2 rows) | ("retry", reason) | ("skip", reason): this player's rows of HLTV match 2399658."""
    import hltv
    rows = []
    for team in picklog._settle_teams(r):
        ids = hltv._player_ids(cur, r["player"], team)
        rows = hltv._series_rows(cur, ids, "2000-01-01", "AND mo.matchid = %(mid)s", {"mid": HLTV_MATCH}) if ids else []
        if rows:
            break
    m12 = sorted(rows, key=lambda x: x["number"])[:2]
    if [x["number"] for x in m12] != [1, 2]:
        return "retry", "player's Maps 1-2 not in HLTV for this match"
    if any(x.get("partial") for x in m12):
        return "retry", "HLTV map scoreboard incomplete (captured before the map finished)"
    return "ok", m12


def _plan_row(r, cur):
    base = {"id": r["id"], "player": r["player"], "prop": r["prop"], "scope": r.get("scope") or "12", "line": r["line"],
            "pick": r["pick"], "was": {"status": r["status"], "actual": r["actual"], "hit": r["hit"]}}
    if base["scope"] != "12":
        return dict(base, action="skip", reason=f"scope {base['scope']} (this job corrects Maps 1-2 lines only)")
    key = "headshots" if r["prop"] == "hs" else "kills"
    try:
        st, got = _hltv_maps(cur, r)
    except Exception as e:                            # a failed lookup never proves anything: try again later
        return dict(base, action="retry", reason=f"HLTV read failed ({type(e).__name__})")
    if st != "ok":
        return dict(base, action=st, reason=got)
    old = _stored(r).get("per_map") or []
    m1 = [got[0]["kills"], got[0]["headshots"]]
    if not old or list(old[0])[:2] != m1:
        return dict(base, action="skip", reason=f"identity: HLTV map 1 {m1} != stored map 1 {old[:1]}")
    if any(x[key] is None for x in got):
        return dict(base, action="retry", reason=f"HLTV {key} not read yet")
    # actual_maps keeps the settlement's own shape: the map names (picklog.scope_result / settle_totals), never per-map dicts
    status, maps_json, actual, hit = picklog._outcome(r, sum(x[key] for x in got), [x.get("map") for x in got])
    now = {"status": status, "actual": actual, "hit": hit}
    if (status, actual, hit) == (r["status"], r["actual"], r["hit"]):
        return dict(base, action="same", now=now)
    # identity "hltv id": one of the labels readers accept (forecast_feedback.cs2_rounds); the job is named in recheck_2399658
    return dict(base, action="fix", now=now, maps=maps_json, flip=hit != r["hit"],
                hltv={"source": "hltv", "rounds": [x["rounds"] for x in got], "won": [x["won"] for x in got],
                      "per_map": [[x["kills"], x["headshots"]] for x in got], "maps_used": [1, 2],
                      "hltv_match": HLTV_MATCH, "identity": "hltv id"})


def _write(row, stamp):
    """Compare-and-set: only while the pick still holds the outcome the plan read. True when written."""
    with picklog._LOCK:
        con = picklog._db()
        try:
            got = con.execute("SELECT status, actual, hit, result FROM picks WHERE id = ?", (row["id"],)).fetchone()
            if got is None or (got[0], got[1], got[2]) != (row["was"]["status"], row["was"]["actual"], row["was"]["hit"]):
                return False
            try:
                result = json.loads(got[3] or "{}")
            except (TypeError, ValueError):
                result = {}
            result = result if isinstance(result, dict) else {}
            result.update(row["hltv"])
            result["recheck_2399658"] = {"was": row["was"], "at": stamp, "reason": "map 2 stored before it finished (fix 7f1fe19)"}
            con.execute("UPDATE picks SET status = ?, actual_maps = ?, actual = ?, hit = ?, result = ? WHERE id = ?",
                        (row["now"]["status"], row["maps"], row["now"]["actual"], row["now"]["hit"],
                         json.dumps(result, default=str), row["id"]))
            con.commit()
        finally:
            con.close()
        with open(picklog.CORRECTIONS, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": row["id"], "player": row["player"], "prop": row["prop"], "scope": row["scope"],
                                "line": row["line"], "pick": row["pick"], "old": row["was"], "new": row["now"],
                                "maps_used": [1, 2], "hltv_match": HLTV_MATCH, "corrected_at": stamp,
                                "reason": "settle-2399658: map 2 stored before it finished (fix 7f1fe19)"}, default=str) + "\n")
        return True


def run(apply=False):
    """Plan (and with apply=True write) the correction. Returns a report; never raises on a single row."""
    with _RUN_LOCK:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cands = _candidates()
        if not cands:
            rows = []
        else:
            import hltv
            con = hltv._connect()
            try:
                with con.cursor() as cur:
                    rows = [_plan_row(r, cur) for r in cands]
            finally:
                con.close()
        if apply:
            for row in rows:
                if row["action"] == "fix":
                    row["written"] = _write(row, stamp)
        public = [{k: v for k, v in row.items() if k not in ("maps", "hltv")} for row in rows]
        count = lambda a: sum(1 for x in rows if x["action"] == a)
        return {"hltv_match": HLTV_MATCH, "at": stamp, "applied": bool(apply), "candidates": len(rows),
                "fix": count("fix"), "same": count("same"), "retry": count("retry"), "skip": count("skip"),
                "written": sum(1 for x in rows if x.get("written")),
                "outcome_flips": [x for x in public if x["action"] == "fix" and x.get("flip")], "rows": public}


def report():
    """/admin/settle_2399658.json: the done-marker, or a dry run (read-only) before the job has finished."""
    p = marker_path()
    if p.exists():
        try:
            return dict(json.loads(p.read_text(encoding="utf-8")), source="marker")
        except (OSError, ValueError):
            pass
    return dict(run(apply=False), source="dry-run", enabled=enabled())


def run_once(sleep=time.sleep):
    """Server start (live service only): apply once, retrying while HLTV is unreachable or the scoreboard is incomplete;
    then write the done-marker. Off with SCOUT_SETTLE_2399658=0; a marker means done (nothing read)."""
    if not enabled() or marker_path().exists():
        return None
    sleep(START_DELAY_S)
    out, fixed = None, {}
    for i in range(MAX_TRIES):
        try:
            out = run(apply=True)
        except Exception as e:                        # the pick log or HLTV unavailable: next try
            out = {"error": type(e).__name__}
        fixed.update({x["id"]: x for x in out.get("rows") or [] if x.get("written")})
        if out.get("error") is None and out.get("retry") == 0:
            break
        if i + 1 < MAX_TRIES:
            sleep(RETRY_S)
    # never sealed on a no-op: rows were found but none written and some skipped or still waiting -> no marker, the next
    # start reads again
    sealed = out is not None and out.get("error") is None and not (fixed == {} and (out.get("skip") or out.get("retry")))
    if out is not None and out.get("error") is None:
        out["tries"] = i + 1
        out["written_all"] = [fixed[k] for k in sorted(fixed)]   # every row this job corrected, across tries
        out["outcome_flips_all"] = [x for x in out["written_all"] if x.get("flip")]
    if sealed:
        tmp = marker_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, marker_path())
    return out
