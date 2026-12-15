"""Dispatcher for `python -m sports.worker train <job>` model jobs (study / fit / forecast / learn / snapshot / books)
and the read-only API snapshot writer. Worker process only."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .. import config, flags, store
from ..contracts import now_utc

API_DIR_NAME = "api"
PMF_TRIM = 1e-9


def api_dir():
    p = config.DATA_DIR / "model" / API_DIR_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def _atomic_write(path, obj):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    # fwd-tail-1212: json.dumps (one shot: the C encoder) and one write - json.dump streams through the pure-Python
    # encoder (live-shaped fixture: 19.5 of 29 s of a snapshot). Same separators, same default: the same bytes.
    text = json.dumps(obj, separators=(",", ":"), default=str)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def run(a):
    from . import datasets, forward, learning, study
    if a.job == "study":
        hcon = datasets.connect(read_only=True)
        out = {}
        for sport in ([a.sport] if a.sport else ["nba", "nfl"]):
            phases = ["tune", "test"] if a.phase == "all" else [a.phase]
            for ph in phases:
                res = study.run(sport, hcon, ph)
                out[f"{sport}:{ph}"] = {m: r.get("gate_H", r.get("family")) for m, r in res["markets"].items()}
        return out
    if a.job == "fit":                                     # a CHALLENGER refit; the committed champion is untouched
        hcon = datasets.connect(read_only=True)
        return {s: learning.retrain(s, hcon) for s in ("nba", "nfl")}
    if a.job == "forecast":
        flags.require("SPORTS_INGEST")                    # writes the canonical store
        hcon = datasets.connect(read_only=True)
        with store.opened() as scon:
            out = {lg: forward.forecast_league(scon, hcon, lg) for lg in (a.leagues or ["nba", "nfl"])}
        out["snapshot"] = write_snapshot()
        return out
    if a.job == "learn":
        with store.opened() as scon:
            out = learning.on_settled(scon)
        hcon = datasets.connect(read_only=True)
        for sport, r in out["retrain"].items():
            if r.get("due"):
                out.setdefault("challengers", {})[sport] = learning.retrain(sport, hcon)
        out["snapshot"] = write_snapshot()
        return out
    if a.job == "snapshot":
        return write_snapshot()
    if a.job == "books":
        flags.require("SPORTS_INGEST")
        from ..books import sources
        with store.opened() as scon:
            return {lg: sources.ingest(scon, lg) for lg in (a.leagues or ["nba", "nfl"])}
    raise SystemExit(f"unknown model job {a.job}")


def write_snapshot(now=None, *, include_reports=True):
    """Precomputed answers for sports/api_model.py: forecasts of not-started events (latest per CURRENT offer revision x
    version) with their grade-policy output, PMFs of sm-1 / mi-1 (trimmed tails < 1e-9), registry, study summaries,
    scorecard.

    Bounded (Starter, 2026-10-24): reads only the forecasts of not-started events (records_event index), keeps those
    made for the CURRENT offer revision (the one board / card / slip read - store.CURRENT_SQL), and reads saved
    inputs only for the forecasts it keeps. Memory follows the current board, never the stored-forecast history."""
    from . import forward
    now = now or now_utc()
    out = {"written_at": now, "leagues": {}}
    try:
        scon = store.connect(read_only=True)
    except FileNotFoundError:
        scon = None
    icon = forward.inputs_db()
    for lg in ("nba", "nfl"):
        views, pmfs, pol = {}, {}, {}
        if scon is not None:
            events = {e.event_id: e for _, e in store.events(scon, lg)}
            up = sorted(eid for eid, ev in events.items() if ev.start_utc and ev.start_utc > now)
            current = current_offer_ids(scon, lg, up)
            # fwd-tail-1212: only the forecast rows stored since the last snapshot are read (see _forecast_winners);
            # the winners' payloads are read by rowid and become Forecasts in the order the full read found them.
            for fc in _winner_forecasts(scon, lg, up, current):
                views[(fc.offer_snapshot_ids[0], fc.model_version)] = (fc, events.get(fc.event_id))
            ids = [fc.forecast_id for fc, _ in views.values()]
            for part in _chunks(ids, 400):
                for r in icon.execute(f"SELECT forecast_id, policy_json, pmf_lo, pmf_json FROM inputs WHERE "
                                      f"forecast_id IN ({','.join('?' * len(part))})", part):
                    pol[r[0]] = (json.loads(r[1]) if r[1] else None, r[2], json.loads(r[3]) if r[3] else None)
            for fc, _ev in views.values():
                p = pol.get(fc.forecast_id)
                if p and p[2]:
                    lo, arr = p[1], p[2]
                    a0 = next((i for i, x in enumerate(arr) if x > PMF_TRIM), 0)
                    a1 = len(arr) - next((i for i, x in enumerate(reversed(arr)) if x > PMF_TRIM), 0)
                    pmfs[fc.forecast_id] = {"lo": lo + a0, "p": arr[a0:a1]}
        rows = [view(fc, (pol.get(fc.forecast_id) or (None,))[0], ev) for fc, ev in views.values()]
        out["leagues"][lg] = {"forecasts": len(rows)}
        _atomic_write(api_dir() / f"forecasts_{lg}.json", {"written_at": now, "league": lg, "forecasts": rows})
        _atomic_write(api_dir() / f"pmf_{lg}.json", {"written_at": now, "pmf": pmfs})
        del views, pmfs, pol, rows
    icon.close()
    if scon is not None:
        scon.close()
    if include_reports:
        write_reports(now=now)
    return out


def write_reports(now=None):
    """Historical admin reports, separate from latency-sensitive forecast publication.

    Keep their own timestamp: a queued or failed report must not make an old
    audit look newly computed just because current forecasts were published.
    """
    from .. import features
    from . import forward, learning
    now = now or now_utc()
    res_dir = Path(__file__).resolve().parents[1] / "research" / "results"
    studies = {}
    for p in sorted(res_dir.glob("model_study_*.json")):
        try:
            studies[p.stem] = summarize_study(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    try:
        sc = learning.scorecard()
        gates, diag = learning.forward_gate(scored=sc), learning.diagnostics(200)
    except Exception as e:                                           # noqa: BLE001 - snapshot stays writable
        sc, gates, diag = [], [], [{"error": str(e)[:200]}]
    try:
        bands = learning.grade_band_report()
    except Exception as e:                                           # noqa: BLE001
        bands = [{"error": str(e)[:200]}]
    try:
        from . import shadow
        shadow_state = shadow.status()
    except Exception as e:                                           # noqa: BLE001
        shadow_state = {"error": str(e)[:200]}
    try:
        from . import nflv2
        shadow_state = dict(shadow_state, nflv2=nflv2.status())     # sm-nfl-2 (REGISTER A6), admin only
    except Exception as e:                                           # noqa: BLE001
        shadow_state = dict(shadow_state, nflv2={"error": str(e)[:200]})
    _atomic_write(api_dir() / "model_meta.json", {
        "written_at": now, "registry": forward.registry(), "challengers": _runtime_challengers(), "artifacts": {s: _art_meta(forward.load_artifact(s))
                                                                         for s in ("nba", "nfl")},
        "features": features.with_effects(), "studies": studies})
    try:                                                             # daily grade check + containment (A9a)
        from . import daily
        grades = daily.admin_view()
    except Exception as e:                                           # noqa: BLE001
        grades = {"error": str(e)[:200]}
    _atomic_write(api_dir() / "admin_learning.json", {"written_at": now, "scorecard": sc, "forward_gate": gates,
                                                      "grade_bands": bands, "shadow": shadow_state,
                                                      "diagnostics": diag, "forecast_run": _last_forecast_run(),
                                                      "grades": grades})
    return {"written_at": now, "reports": ["model_meta.json", "admin_learning.json"]}


def _chunks(xs, n):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def current_offer_ids(scon, league, event_ids):
    """Record ids of the CURRENT revision (store.CURRENT_SQL) of every offer of these events - the same revision
    store.offers gives the board, the player card, the slip pool and new forecasts. Ids only (no payloads)."""
    from . import forward_read
    if forward_read.open_window(scon, league) and any(
            r[1] == "records_ident_rev" and r[2] for r in scon.execute("PRAGMA main.index_list(records)")):
        # Revision is unique within each source identity. Read the same event
        # batches in physical order, without a second B-tree seek per winner.
        out = set()
        for part in _chunks(event_ids, 400):
            heads = {}
            q = ("SELECT source,source_key,revision,record_id FROM records WHERE rid IN "
                 "(SELECT rid FROM records INDEXED BY records_event WHERE kind='offer' "
                 f"AND event_id IN ({','.join('?' * len(part))})) AND {store.CURRENT_SQL} AND league=?")
            for source, key, rev, rid in scon.execute(q, [*part, league]):
                prev = heads.get((source, key))
                if prev is None or rev > prev[0]:
                    heads[source, key] = (rev, rid)
            out.update(_newest_only(scon, heads))
        return out
    out = set()
    for part in _chunks(event_ids, 400):
        # model-forward 2026-11-11: the planner walked every league offer row for z and then scanned every offer for
        # r (records_feed_seen + an automatic index on z) - ~8 GB of reads per snapshot on a 3 GB store. Same rows:
        # z from the event index, then each identity's revision row by records_ident (CROSS JOIN keeps z outer).
        q = (f"SELECT r.record_id, r.source, r.source_key, r.revision FROM (SELECT source, source_key, MAX(revision) rv "
             f"FROM records INDEXED BY records_event "
             f"WHERE kind = 'offer' AND {store.CURRENT_SQL} AND league = ? AND event_id IN ({','.join('?' * len(part))}) "
             f"GROUP BY source, source_key) z CROSS JOIN records r WHERE r.kind = 'offer' AND r.source = z.source AND "
             f"r.source_key = z.source_key AND r.revision = z.rv")
        out.update(_newest_only(scon, {(x[1], x[2]): (x[3], x[0]) for x in scon.execute(q, [league] + list(part))}))
    return out


def _newest_only(scon, heads):
    """audit-1215 #58: {(source, source_key): (revision, record_id)} read through the event filter -> the record ids that
    are also the identity's newest current revision. An identity whose newest revision moved to another event (or one not
    upcoming) is not current here - snapshots._slate_offers' rule; filtering event_id before taking the newest revision
    resurrected the older one. One index seek per identity (records_current)."""
    q = f"SELECT MAX(revision) FROM records WHERE kind = 'offer' AND source = ? AND source_key = ? AND {store.CURRENT_SQL}"
    return {rid for (source, key), (rev, rid) in heads.items() if scon.execute(q, (source, key)).fetchone()[0] == rev}


# fwd-tail-1212: write_snapshot read and decompressed EVERY stored forecast of every not-started event each run (live
# 2026-12-13: > 136 s, cold, on a 16.9 GB store) to keep the latest per (current offer revision, model version), while
# each 30-min run adds only the forecasts whose inputs moved. The keep rule is now carried between runs in
# snapshot_keep_<league>.json: per kept key its winner (forecast_at, read position) and where the full read first met
# it, plus the store rowid it was computed up to, the events it covered and the offer ids current then. A run reads
# only rows stored after that rowid (forecasts are append-only; rowids are AUTOINCREMENT, never reused) and applies the
# same rule: latest forecast_at wins, a tie keeps the one met first; output in first-met order. The full read meets
# rows in records_event order (event_id, known_at, rowid), which is the position kept here. Read in full again (the
# rule unchanged) for: no / unreadable / other-store file (anchor row id differs), a not-started event the file did
# not cover, an event with an offer revision that is current now but existed and was not current then.
# SPORTS_SNAPSHOT_KEEP_CACHE=0: always read in full (same winners, same order).
KEEP_V = 1


def keep_path(league):
    return config.DATA_DIR / "model" / f"snapshot_keep_{league}.json"


def _keep_cache_on():
    return os.environ.get("SPORTS_SNAPSHOT_KEEP_CACHE", "1").strip().lower() not in ("0", "false", "off", "no")


def _keep_load(scon, league, top):
    try:
        c = json.loads(keep_path(league).read_text(encoding="utf-8"))
        if c.get("v") != KEEP_V or c.get("league") != league or int(c["max_rid"]) > top:
            return None
        row = scon.execute("SELECT record_id FROM records WHERE rid = ?", (int(c["max_rid"]),)).fetchone()
        return c if row is not None and row[0] == c.get("anchor") else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _forecast_winners(scon, league, up, current):
    """-> [(key, forecast_at, rid)] kept forecasts of these not-started events, in the order a full read of every
    stored forecast (records_event order) first meets their key; key = (current offer revision, model version)."""
    top = scon.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
    st, covered, since = {}, set(), 0
    c = _keep_load(scon, league, top) if _keep_cache_on() else None
    if c is not None:
        since, then = int(c["max_rid"]), set(c.get("current") or ())
        reopened = set()
        fresh = sorted(current - then)
        for part in _chunks(fresh, 400):
            for rid, eid in scon.execute(f"SELECT rid, event_id FROM records WHERE record_id IN "
                                         f"({','.join('?' * len(part))})", part):
                if rid <= since:
                    reopened.add(eid)
        covered = (set(c.get("events") or ()) & set(up)) - reopened
        for eid, osi0, mv, fat, wk, wr, fk, fr in c.get("keys") or ():
            if eid in covered and osi0 in current:      # a revision no longer current is not shown (as a full read)
                st[(osi0, mv)] = [fat, (wk, wr), (eid, fk, fr)]
    for cov, eids in ((False, [e for e in up if e not in covered]), (True, [e for e in up if e in covered])):
        lo = since if cov else 0
        for part in _chunks(eids, 400):
            for r in scon.execute(f"SELECT rid, event_id, known_at, payload FROM records WHERE kind = 'forecast' AND "
                                  f"event_id IN ({','.join('?' * len(part))}) AND rid > ? AND rid <= ?",
                                  list(part) + [lo, top]):
                d = store._unpack(r["payload"])
                osi = d.get("offer_snapshot_ids")
                if d.get("league") != league or not osi or osi[0] not in current:
                    continue
                key, fat, pos = (osi[0], d.get("model_version")), d.get("forecast_at"), (r["known_at"], r["rid"])
                first = (r["event_id"],) + pos
                s = st.get(key)
                if s is None:
                    st[key] = [fat, pos, first]
                    continue
                if fat > s[0] or (fat == s[0] and pos < s[1]):
                    s[0], s[1] = fat, pos
                if first < s[2]:
                    s[2] = first
    order = sorted(st.items(), key=lambda kv: kv[1][2])
    if _keep_cache_on():
        try:
            anchor = scon.execute("SELECT record_id FROM records WHERE rid = ?", (top,)).fetchone()
            _atomic_write(keep_path(league), {
                "v": KEEP_V, "league": league, "max_rid": top, "anchor": anchor[0] if anchor else None,
                "events": sorted(up), "current": sorted(current),
                "keys": [[s[2][0], k[0], k[1], s[0], s[1][0], s[1][1], s[2][1], s[2][2]] for k, s in order]})
        except Exception:                                            # noqa: BLE001 - next run reads in full
            pass
    return [(k, s[0], s[1][1]) for k, s in order]


def _winner_forecasts(scon, league, up, current):
    """The kept Forecasts (write_snapshot's keep rule), in first-met order."""
    win = _forecast_winners(scon, league, up, current)
    rids = [w[2] for w in win]
    pay = {}
    for part in _chunks(rids, 400):
        for r in scon.execute(f"SELECT rid, payload FROM records WHERE rid IN ({','.join('?' * len(part))})", part):
            pay[r["rid"]] = r["payload"]
    return [store.from_dict(store._unpack(pay[rid])) for rid in rids]


def _last_forecast_run():
    p = api_dir() / "forecast_run.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def publish_run(summary):
    """Put the latest forward run record into admin_learning.json (GET /api/sports/admin/model/learning)."""
    p = api_dir() / "admin_learning.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {"written_at": now_utc(), "scorecard": [], "forward_gate": [], "diagnostics": []}
    d["forecast_run"] = summary
    _atomic_write(p, d)


def _art_meta(a):
    if not a:
        return None
    return {"sha": a["sha"], "fitted_at": a["fitted_at"], "data_as_of": a["data_as_of"],
            "markets": {m: {"family": v["family"], "features": v["features"], "half_lives": v["half_lives"],
                            "cal": v["cal"], "fit_rows": v.get("fit_rows"), "fit_games": v.get("fit_games")}
                        for m, v in a["markets"].items()}}


def view(fc, policy, ev):
    return {"forecast_id": fc.forecast_id, "model_version": fc.model_version, "forecast_at": fc.forecast_at,
            "league": fc.league, "event_id": fc.event_id, "event_start_utc": ev.start_utc if ev else None,
            "player_id": fc.player_id, "player_key": fc.player_key, "stat": fc.stat, "scope": fc.scope,
            "line": fc.line, "offer_record_id": fc.offer_snapshot_ids[0] if fc.offer_snapshot_ids else None,
            "input_record_ids": list(fc.input_snapshot_ids), "artifact_version": fc.artifact_version,
            "data_version": fc.data_version, "calibration_version": fc.calibration_version,
            "projection_mean": fc.projection_mean, "projection_median": fc.projection_median,
            "p_over": fc.p_over, "p_under": fc.p_under, "p_push": fc.p_push,
            "p_over_given_no_push": fc.p_over_given_no_push, "p_under_given_no_push": fc.p_under_given_no_push,
            "sides_available": list(fc.sides_available), "chosen_side": fc.chosen_side, "grade": fc.grade,
            "stake_units": fc.stake_units, "reason_codes": list(fc.reason_codes), "research_only": fc.research_only,
            "policy": policy}


def summarize_study(res):
    out = {"sport": res.get("sport"), "phase": res.get("phase"), "generated_at": res.get("generated_at"),
           "markets": {}}
    for mk, r in (res.get("markets") or {}).items():
        if res.get("phase") == "test":
            t = r["test"]
            out["markets"][mk] = {
                "rows": t["rows"], "games": t["games"], "gate_H": r["gate_H"],
                "crps": {k: v["crps"]["mean"] for k, v in t["candidates"].items()},
                "crps_diff_vs_b1": t["paired_vs_b1"]["crps"], "crps_diff_vs_b0": t["paired_vs_b0"]["crps"],
                "mae": {k: v["ae"]["mean"] for k, v in t["candidates"].items()},
                "cov80": t["candidates"]["sm1"]["cov80"]["mean"],
                "calibration": {k: t["candidates"]["sm1"]["calibration"][k] for k in ("ece", "in_the_large")}}
        else:
            out["markets"][mk] = {"family": r.get("family"), "half_lives": r.get("half_lives"), "cal": r.get("cal"),
                                  "kept": (r.get("joint") or {}).get("features") if (r.get("joint") or {}).get("used")
                                  else [], "rows": r.get("rows")}
    return out


def _runtime_challengers():
    p = config.DATA_DIR / "model" / "challengers" / "registry_runtime.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("challengers", [])
    except (OSError, ValueError):
        return []
