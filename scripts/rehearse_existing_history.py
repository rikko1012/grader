"""Rehearse the existing-sport history handoff on COPIES of downloaded GitHub artifacts (never a production store).

  python -m scripts.rehearse_existing_history --artifacts <dir> --work <empty scratch dir> [--scenario ...]

<artifacts> holds unzipped history artifacts as <label>/ folders: nba_new, nfl_new, nfl_old, soccer_new, tennis_new,
tennis_old (sport-history-backfill.yml artifacts history-<sport>). Every store is copied into <work> first; the
"production" side is a copy too (an older artifact standing in for the service's own collection, or an empty store).
The transport runs in process: sender -> route verification + spool -> worker drain, exactly the production code
paths, with the network hop removed. Prints one JSON report.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts import upload_existing_history as sender
from sports import existing_history_handoff as hh


class Transport:
    def __init__(self, work, exp, games):
        self.spool, self.exp, self.games = Path(work) / "spool", Path(exp) if exp else None, Path(games) if games else None
        self.posts = 0

    def send(self, body=None, packet_id=None, family=None):
        if body is not None:
            self.posts += 1
            packet = hh.decode(body)
            d = self.spool / packet["family"]
            state = hh.status(body["id"], packet["family"], d)
            if state["state"] != "not_received":
                return state
            hh.flush(body, d)
            return {"id": body["id"], "state": "accepted_not_committed"}
        hh.drain(family, self.spool / family, seconds=60, games_path=self.games, expansion_root=self.exp)
        return hh.status(packet_id, family, self.spool / family)

    def run(self, root, sport, budget=3600):
        t0 = time.monotonic()
        out = sender.upload(root, sport, seconds=budget, send=self.send, pause=lambda s: None)
        out["seconds"] = round(time.monotonic() - t0, 1)
        out["posts"] = self.posts
        return out


def canon_digest(path):
    """Logical row set of a canonical store (hot + archived) - file hashes change on any write."""
    from sports import store
    con = store.connect(path, read_only=True)
    h = hashlib.sha256()
    n = 0
    for r in con.execute("SELECT kind, record_id, source, source_key, revision, content_hash, known_at, late "
                         "FROM records_all ORDER BY kind, source, source_key, revision"):
        h.update(repr(tuple(r)).encode())
        n += 1
    con.close()
    return n, h.hexdigest()[:16]


def games_digest(path, league):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    out = {}
    for t in ("sports_game_games", "sports_game_teams", "sports_game_players", "sports_game_plays_z",
              "sports_game_derived"):
        h = hashlib.sha256()
        n = 0
        for r in con.execute(f"SELECT * FROM {t} WHERE league = ? ORDER BY 1, 2, 3", (league,)):
            h.update(repr(tuple(r)).encode())
            n += 1
        out[t] = [n, h.hexdigest()[:16]]
    out["staged_left"] = _staged(con)
    con.close()
    return out


def _staged(con):
    """Packets still pending (staged, not activated) in one target file."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'history_handoff_staged'").fetchone():
        return 0
    return con.execute("SELECT COUNT(*) FROM history_handoff_staged").fetchone()[0]


def sport_digest(exp, sport):
    stores = sorted((Path(exp) / sport).glob("*/canonical.db"))
    rows, h, staged = 0, hashlib.sha256(), 0
    for p in stores:
        n, d = canon_digest(p)
        rows += n
        h.update(f"{p.parent.name}:{n}:{d}".encode())
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        staged += _staged(con)
        con.close()
    return {"stores": len(stores), "rows": rows, "digest": h.hexdigest()[:16], "staged_left": staged}


def copy_runner(artifacts, label, work, name):
    dst = Path(work) / name
    shutil.copytree(Path(artifacts) / label, dst)
    return dst


def receipts(work, family):
    out = {}
    for p in (Path(work) / "spool" / family / "receipts").glob("*.json"):
        s = json.loads(p.read_text())["state"]
        out[s] = out.get(s, 0) + 1
    return out


def sample_reads(exp, runner, comp, cut, n=20):
    """Serving reader (expansion_history._history) for players sampled from the newest artifact rows."""
    from sports import expansion_history as history
    src = sqlite3.connect((Path(runner) / "expansion" / "tennis" / comp / "canonical.db").as_uri() + "?mode=ro", uri=True)
    picks = src.execute("SELECT DISTINCT player_id, stat FROM records WHERE kind = 'stat' AND stat IS NOT NULL "
                        "ORDER BY rid DESC LIMIT ?", (n,)).fetchall()
    src.close()
    path = Path(exp) / "tennis" / comp / "canonical.db"
    out = []
    for pid, stat in picks:
        history._history.cache_clear()
        out.append([(g["event_id"], g["value"]) for g in
                    history._history(str(path), ("r", cut, time.time()), pid, stat, "full_game", cut)])
    history._history.cache_clear()
    return out


def scenario_tennis(artifacts, work):
    """old artifact = production; new artifact imported: new identities appended, nothing changed, rerun adds 0."""
    work = Path(work) / "tennis"
    prod = copy_runner(artifacts, "tennis_old", work, "prod")
    runner = copy_runner(artifacts, "tennis_new", work, "runner")
    exp = prod / "expansion"
    before = sport_digest(exp, "tennis")
    old_rows = {p.parent.name: canon_digest(p) for p in sorted((exp / "tennis").glob("*/canonical.db"))}
    t = Transport(work, exp, None)
    start = datetime.now(timezone.utc)
    cut_before = (start - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pre = sample_reads(exp, runner, "atp_challenger", cut_before)
    first = t.run(runner, "tennis")
    after = sport_digest(exp, "tennis")
    second = Transport(work, exp, None).run(runner, "tennis")
    again = sport_digest(exp, "tennis")
    # production rows untouched: every pre-import row still there unchanged (row set before is a subset)
    kept = {}
    for comp, (n, _d) in old_rows.items():
        con = sqlite3.connect(exp / "tennis" / comp / "canonical.db")
        orig = sqlite3.connect((Path(artifacts) / "tennis_old" / "expansion" / "tennis" / comp / "canonical.db").as_uri()
                               + "?mode=ro", uri=True)
        a = set(orig.execute("SELECT record_id, content_hash, known_at, payload FROM records"))
        b = set(con.execute("SELECT record_id, content_hash, known_at, payload FROM records"))
        kept[comp] = {"prod_rows_before": len(a), "unchanged_after": len(a & b), "added": len(b - a)}
        con.close()
        orig.close()
    post_same_cut = sample_reads(exp, runner, "atp_challenger", cut_before)
    post_after = sample_reads(exp, runner, "atp_challenger",
                              (datetime.now(timezone.utc) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    checks = {"sampled_player_stats": len(pre), "games_visible_before_import_cut_pre": sum(map(len, pre)),
              "identical_at_pre_import_cut": pre == post_same_cut,
              "games_visible_after_import": sum(map(len, post_after))}
    return {"before": before, "first_run": first, "after": after, "receipts": receipts(work, "tennis"),
            "per_store": kept, "second_run": second, "after_second_run": again,
            "second_run_zero_duplicates": again == after, "reader": checks}


def scenario_tennis_reverse(artifacts, work):
    """new artifact = production; OLDER artifact imported: must add nothing (never regress newer state)."""
    work = Path(work) / "tennis_reverse"
    prod = copy_runner(artifacts, "tennis_new", work, "prod")
    runner = copy_runner(artifacts, "tennis_old", work, "runner")
    exp = prod / "expansion"
    before = sport_digest(exp, "tennis")
    run = Transport(work, exp, None).run(runner, "tennis")
    after = sport_digest(exp, "tennis")
    return {"before": before, "run": run, "after": after, "unchanged": before == after,
            "receipts": receipts(work, "tennis")}


def _shape_conflict_and_correction(exp):
    """On the production COPY only: one identity gets a production correction (r2, newer: the artifact must not
    regress it) and one other identity's r1 holds different content (a true conflict)."""
    from sports import store
    from sports.contracts import from_dict
    path = exp / "tennis" / "wta" / "canonical.db"
    con = store.connect(path)
    a, b = con.execute("SELECT record_id, payload FROM records WHERE kind = 'stat' AND revision = 1 AND event_id IN "
                       "(SELECT event_id FROM records WHERE kind='stat' GROUP BY event_id HAVING COUNT(*) > 4) "
                       "ORDER BY rid LIMIT 2").fetchall()
    corr = from_dict(store._unpack(a[1]))
    corr = type(corr).from_dict(dict(corr.to_dict(), value=(corr.value or 0) + 1,
                                     known_at="2026-12-11T09:00:00Z", observed_at="2026-12-11T09:00:00Z"))
    store.put(con, corr)
    con.execute("DELETE FROM records WHERE record_id = ?", (b[0],))         # fixture shaping on the copy
    con.commit()
    bad = from_dict(store._unpack(b[1]))
    bad = type(bad).from_dict(dict(bad.to_dict(), value=(bad.value or 0) + 7))
    store.put(con, bad)
    con.close()
    return a[0], b[0]


def scenario_tennis_conflict(artifacts, work):
    work = Path(work) / "tennis_conflict"
    prod = copy_runner(artifacts, "tennis_old", work, "prod")
    runner = copy_runner(artifacts, "tennis_new", work, "runner")
    exp = prod / "expansion"
    corrected, conflicted = _shape_conflict_and_correction(exp)
    wta = exp / "tennis" / "wta" / "canonical.db"
    before = canon_digest(wta)
    run = Transport(work, exp, None).run(runner, "tennis")
    after = canon_digest(wta)
    reports = [json.loads(p.read_text()) for p in (Path(work) / "spool" / "tennis" / "reports").glob("*.json")]
    return {"wta_before": before, "run": run, "wta_after": after, "wta_unchanged": before == after,
            "receipts": receipts(work, "tennis"), "held_reports": [
                {"store": r["store"], "rows_in_packet": r["rows"], "conflict_count": r["conflict_count"],
                 "reason": r["conflicts"][0]["reason"], "identity_kind": r["conflicts"][0]["identity"][0]}
                for r in reports],
            "correction_identity": corrected.split(":r")[0][-40:]}


def scenario_games(artifacts, work, sport, drop=25):
    """nfl: production = older artifact minus `drop` games (+ one production correction read later); nba: production
    = empty game store. Import the newer artifact."""
    from sports.games import store as gstore
    work = Path(work) / ("games_" + sport)
    runner = copy_runner(artifacts, sport + "_new", work, "runner")
    prod = work / "prod"
    prod.mkdir(parents=True)
    path = prod / "games.db"
    shaped = {}
    if sport == "nfl":
        shutil.copy2(Path(artifacts) / "nfl_old" / "games.db", path)
        con = sqlite3.connect(path)
        evs = [r[0] for r in con.execute("SELECT event_id FROM sports_game_games WHERE league = 'nfl' "
                                         "ORDER BY start DESC LIMIT ?", (drop,))]
        for t in ("sports_game_games", "sports_game_teams", "sports_game_players", "sports_game_plays_z",
                  "sports_game_derived"):
            con.executemany(f"DELETE FROM {t} WHERE league = 'nfl' AND event_id = ?", [(e,) for e in evs])
        corr = con.execute("SELECT event_id FROM sports_game_games ORDER BY start LIMIT 1").fetchone()[0]
        con.execute("UPDATE sports_game_games SET attendance = COALESCE(attendance, 0) + 1, "
                    "fetched_at = '2026-12-11T09:00:00Z' WHERE event_id = ?", (corr,))
        con.commit()
        con.close()
        shaped = {"dropped_games": len(evs), "production_correction_event": corr}
    else:
        gstore.connect(path).close()
    before = games_digest(path, sport)
    t = Transport(work, None, path)
    first = t.run(runner, sport)
    after = games_digest(path, sport)
    second = Transport(work, None, path).run(runner, sport)
    again = games_digest(path, sport)
    con = sqlite3.connect(path)
    led = con.execute("SELECT COUNT(*), MIN(imported_at), SUM(source_ended_at < imported_at) FROM history_handoff_games"
                      ).fetchone()
    gate = con.execute("SELECT COUNT(*) FROM sports_game_games g JOIN history_handoff_games h USING (league, event_id) "
                       "WHERE g.ended_at IS h.source_ended_at AND g.fetched_at IS h.source_fetched_at").fetchone()[0]
    sample = con.execute("SELECT h.event_id, p.athlete_id FROM history_handoff_games h JOIN sports_game_players p "
                         "USING (league, event_id) ORDER BY h.event_id LIMIT 1").fetchone()
    con.close()
    db = gstore.connect(path)
    from sports.games import factors
    t_imp = datetime.fromisoformat(led[1].replace("Z", "+00:00")) if led[1] else None
    elig = {}
    if t_imp:
        from sports.line_vs_usual import GameStore
        elig = {"league_games_before_import": len(factors.LeagueData(db, sport, t_imp - timedelta(seconds=1)).games),
                "league_games_after_import": len(factors.LeagueData(db, sport, t_imp + timedelta(minutes=1)).games)}
        for label, at in (("before_import", t_imp - timedelta(seconds=1)), ("after_import", t_imp + timedelta(minutes=1))):
            gs = GameStore(sport, at)
            gs.db = db
            rows_ = gs.player_rows(sample[1], at.isoformat(), limit=1000)
            elig[f"line_vs_usual_sample_{label}"] = {"game_visible": gs.game(sample[0]) is not None,
                                                     "player_rows_has_game": any(r["event"] == sample[0] for r in rows_),
                                                     "played_flags": len(gs.played({sample[1]}, {sample[0]}))}
    db.close()
    return {"shaped": shaped, "before": before, "first_run": first, "after": after,
            "receipts": receipts(work, "games"), "ledger_games": led[0], "source_times_verbatim": gate,
            "factor_reader": elig, "second_run": second, "second_run_zero_duplicates": again == after}


def scenario_soccer(artifacts, work, budget_mb):
    """Empty production expansion root; the whole soccer artifact imported (budget raised for the rehearsal)."""
    work = Path(work) / "soccer"
    runner = copy_runner(artifacts, "soccer_new", work, "runner")
    exp = work / "prod" / "expansion"
    (exp / "soccer").mkdir(parents=True)
    os.environ["SCOUT_EXPANSION_HISTORY_MB"] = str(budget_mb)
    src = sport_digest(runner / "expansion", "soccer")
    first = Transport(work, exp, None).run(runner, "soccer")
    after = sport_digest(exp, "soccer")
    second = Transport(work, exp, None).run(runner, "soccer")
    again = sport_digest(exp, "soccer")
    return {"budget_mb": budget_mb, "source": src, "first_run": first, "after": after,
            "receipts": receipts(work, "soccer"), "second_run": second, "second_run_zero_duplicates": again == after}


def scenario_soccer_default_budget(artifacts, work):
    """The same with the default 512 MB history budget: the import must stop under 90 % and keep packets queued."""
    work = Path(work) / "soccer_budget"
    runner = copy_runner(artifacts, "soccer_new", work, "runner")
    exp = work / "prod" / "expansion"
    (exp / "soccer").mkdir(parents=True)
    os.environ.pop("SCOUT_EXPANSION_HISTORY_MB", None)
    run = Transport(work, exp, None).run(runner, "soccer", budget=900)
    from sports.expansion_history import stored_size
    return {"run": run, "stored_mb": round(stored_size(exp / "soccer") / 1e6, 1),
            "pending": len(list((Path(work) / "spool" / "soccer" / "pending").glob("*.json"))),
            "receipts": receipts(work, "soccer")}


KILL_CHILD = r"""
import sys, time
from pathlib import Path
from sports import existing_history_handoff as hh
marker = Path(sys.argv[3])
def hook(n):
    if n == 40:
        marker.write_text('inside')
        time.sleep(600)
hh._after_insert = hook
hh.drain('tennis', Path(sys.argv[1]), seconds=60, expansion_root=Path(sys.argv[2]))
"""


def scenario_kill(artifacts, work):
    """A worker process killed in the middle of a packet transaction: nothing partial, then an exact resume."""
    work = Path(work) / "kill"
    runner = copy_runner(artifacts, "tennis_new", work, "runner")
    for name in ("prod", "ref"):
        (work / name / "expansion" / "tennis").mkdir(parents=True)
    spool = work / "spool" / "tennis"
    # queue the first packets of the artifact without draining them
    posts = []

    def send(body=None, packet_id=None, family=None):
        if body is not None:
            hh.flush(body, spool)
            posts.append(body["id"])
            return {"id": body["id"], "state": "accepted_not_committed"}
        return hh.status(packet_id, family, spool)
    sender.upload(runner, "tennis", seconds=3, send=send, pause=lambda s: None)
    exp = work / "prod" / "expansion"
    ref_spool = work / "ref_spool" / "tennis"
    shutil.copytree(spool / "pending", ref_spool / "pending")
    marker = work / "marker"
    child = subprocess.Popen([sys.executable, "-c", KILL_CHILD, str(spool), str(exp), str(marker)],
                             cwd=str(Path(__file__).resolve().parent.parent))
    for _ in range(600):
        if marker.exists():
            break
        time.sleep(0.1)
    inside = marker.exists()
    child.kill()
    child.wait()
    rows_after_kill = sport_digest(exp, "tennis")
    pending_after_kill = len(list((spool / "pending").glob("*.json")))
    for d, e in ((spool, exp), (ref_spool, work / "ref" / "expansion")):
        while list((d / "pending").glob("*.json")):
            hh.drain("tennis", d, seconds=60, expansion_root=e)

    def rowset(root):
        out = set()
        for p in sorted((root / "tennis").glob("*/canonical.db")):
            c = sqlite3.connect(p)
            out |= {(p.parent.name,) + tuple(r) for r in c.execute(
                "SELECT record_id, content_hash, payload, revision, late FROM records")}
            c.close()
        return out
    a, b = rowset(exp), rowset(work / "ref" / "expansion")
    return {"queued_packets": len(posts), "killed_inside_transaction": inside,
            "after_kill": rows_after_kill, "pending_after_kill": pending_after_kill,
            "rows_after_resume": len(a), "rows_uninterrupted_reference": len(b), "resume_equals_reference": a == b,
            "receipts": receipts(work, "tennis")}


def scenario_corrupt(artifacts, work):
    """Corrupt / oversized sources and packets are refused before any write."""
    work = Path(work) / "corrupt"
    runner = copy_runner(artifacts, "tennis_new", work, "runner")
    out = {}
    path = runner / "expansion" / "tennis" / "atp" / "canonical.db"
    data = bytearray(path.read_bytes())
    data[len(data) // 2: len(data) // 2 + 8192] = b"\x00" * 8192
    path.write_bytes(bytes(data))
    for p in Path(str(path) + "-wal"), Path(str(path) + "-shm"):
        if p.exists():
            p.unlink()
    exp = work / "prod" / "expansion"
    (exp / "tennis").mkdir(parents=True)
    t = Transport(work, exp, None)
    try:
        t.run(runner, "tennis", budget=600)
        out["corrupt_source_store"] = "NOT REFUSED"
    except (sqlite3.DatabaseError, ValueError) as exc:
        out["corrupt_source_store"] = "refused: " + type(exc).__name__
    out["stores_written_before_corrupt_one"] = sport_digest(exp, "tennis")
    con = sqlite3.connect((Path(artifacts) / "tennis_new" / "expansion" / "tennis" / "atp" / "canonical.db").as_uri()
                          + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    wire = [hh.canonical_wire(r) for r in con.execute("SELECT * FROM records WHERE kind = 'event' ORDER BY rid LIMIT 3")]
    con.close()
    body = hh.pack("tennis", "tennis", "atp", wire)
    cases = {"flipped_payload_byte": dict(body, packet=body["packet"][:100] + ("A" if body["packet"][100] != "A" else "B")
                                          + body["packet"][101:]),
             "wrong_checksum": dict(body, id="0" * 64),
             "oversized_packet": dict(body, packet="A" * (hh.MAX_PACKED + 4))}
    for name, b in cases.items():
        try:
            hh.decode(b)
            out[name] = "NOT REFUSED"
        except (ValueError, KeyError, TypeError) as exc:
            out[name] = "refused: " + type(exc).__name__
    big = wire * 3000                                   # > 1 MB raw
    try:
        hh.pack("tennis", "tennis", "atp", big)
        out["oversized_raw"] = "NOT REFUSED"
    except ValueError as exc:
        out["oversized_raw"] = "refused: " + type(exc).__name__
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifacts", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--scenario", nargs="*", default=["tennis", "tennis_reverse", "tennis_conflict", "games_nfl",
                                                      "games_nba", "kill", "corrupt", "soccer", "soccer_budget"])
    p.add_argument("--soccer-budget-mb", type=int, default=4096)
    a = p.parse_args()
    from sports import config
    a.work.mkdir(parents=True, exist_ok=True)
    if any(a.work.iterdir()):
        raise SystemExit("work directory must be empty")
    config.DATA_DIR = a.work / "data"                   # nothing can resolve to a production path
    os.environ["SCOUT_EXPANSION_DATA_DIR"] = str(a.work / "data" / "expansion")
    os.environ.pop("SPORTS_DB_DSN", None)
    hashes = {}
    for f in sorted(a.artifacts.glob("*/integrity.json")):
        doc = json.loads(f.read_text())
        hashes[f.parent.name] = {x["path"]: x["sha256"][:16] for x in doc["files"] if x["path"].endswith(".db")
                                 and ("canonical" not in x["path"] or "/atp/" in x["path"] or "/eng.1/" in x["path"])}
    report = {"artifact_sha256_prefix": hashes, "scenarios": {}}
    fns = {"tennis": scenario_tennis, "tennis_reverse": scenario_tennis_reverse,
           "tennis_conflict": scenario_tennis_conflict, "games_nfl": lambda r, w: scenario_games(r, w, "nfl"),
           "games_nba": lambda r, w: scenario_games(r, w, "nba"), "kill": scenario_kill, "corrupt": scenario_corrupt,
           "soccer": lambda r, w: scenario_soccer(r, w, a.soccer_budget_mb),
           "soccer_budget": scenario_soccer_default_budget}
    for name in a.scenario:
        t0 = time.monotonic()
        try:
            report["scenarios"][name] = fns[name](a.artifacts, a.work)
        except Exception as exc:                        # noqa: BLE001 - a rehearsal failure is a finding
            report["scenarios"][name] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        report["scenarios"][name]["wall_s"] = round(time.monotonic() - t0, 1)
        print(json.dumps({name: report["scenarios"][name]}, default=str), flush=True)
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
