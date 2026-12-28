"""Dispatcher for `python -m sports.worker train <job>` model jobs (study / fit / forecast / learn / snapshot / books)
and the read-only API snapshot writer. Worker process only."""
from __future__ import annotations

import json
import os
import tempfile
import time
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
        views, pmfs, pol, order, rows, full_at = {}, {}, {}, [], {}, time.time()
        if scon is not None:
            events = {e.event_id: e for _, e in store.events(scon, lg)}
            up = sorted(eid for eid, ev in events.items() if ev.start_utc and ev.start_utc > now)
            from . import forward_slate                       # sports-fast-1223: the league run's own copy of the slate
            current = forward_slate.current(scon, lg, up, now_utc())
            if current is None:
                current = current_offer_ids(scon, lg, up)
            # fwd-tail-1212: only the forecast rows stored since the last snapshot are read (see _forecast_winners);
            # the winners' payloads are read by rowid and become Forecasts in the order the full read found them.
            win = _forecast_winners(scon, lg, up, current, as_of=now)
            del current
            # sports-fast-1223: a forecast shown by the last snapshot is taken from it (_shown), not read again
            order = [(w[3], w[4]) for w in win]
            rows, pmfs, full_at = _shown(lg, [w[3] for w in win])
            for fid, eid in order:
                if fid in rows:
                    ev = events.get(eid)
                    rows[fid]["event_start_utc"] = ev.start_utc if ev else None
            for fc in _payload_forecasts(scon, [w[2] for w in win if w[3] not in rows]):
                views[fc.forecast_id] = (fc, events.get(fc.event_id))
            ids = list(views)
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
        for fid, (fc, ev) in views.items():
            rows[fid] = view(fc, (pol.get(fid) or (None,))[0], ev)
        out["leagues"][lg] = {"forecasts": len(order)}
        _atomic_write(api_dir() / f"forecasts_{lg}.json", {"written_at": now, "league": lg,
                                                           "forecasts": [rows[fid] for fid, _ in order]})
        _atomic_write(api_dir() / f"pmf_{lg}.json", {"written_at": now, "pmf": {f: pmfs[f] for f, _ in order if f in pmfs}})
        _shown_mark(lg, full_at)
        del views, pmfs, pol, rows, order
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
    sc = bands = None
    if os.environ.get("SPORTS_MODEL_REPORT_ONCE_1228", "1") == "1":
        try:
            sc, bands = learning.admin_sections()
        except Exception:                                            # noqa: BLE001
            pass  # Preserve independent sections if one store or computation fails.
    try:
        if sc is None:
            sc = learning.scorecard()
        gates, diag = learning.forward_gate(scored=sc), learning.diagnostics(200)
    except Exception as e:                                           # noqa: BLE001 - snapshot stays writable
        sc, gates, diag = [], [], [{"error": str(e)[:200]}]
    try:
        if bands is None:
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


# sports-fast-1223: a stored forecast, its saved policy and its saved PMF never change, yet every snapshot read all of
# them again (~2,000 payloads and ~2,000 rows of the 3 GB saved-inputs file, 89.9 s for both leagues live). A forecast
# the last snapshot already showed is taken from its two files. Used only while both files are byte for byte the ones
# that snapshot wrote and the code that shapes a row is the same; every SHOWN_FULL_H hours all of it is read again.
# A row without a saved policy is always read again (audit-1215 #0 can heal it). SPORTS_SNAPSHOT_SHOWN=0: off.
SHOWN_FULL_H = 4.0


def _shown_on():
    return os.environ.get("SPORTS_SNAPSHOT_SHOWN", "1").strip().lower() not in ("0", "false", "off", "no")


def _shown_path(league):
    return config.DATA_DIR / "model" / f"snapshot_shown_{league}.json"


def _shown_sig(league):
    """What the kept rows depend on besides immutable records: the shaping code and the two files as last written."""
    import hashlib
    from ..contracts import schema
    code = hashlib.sha256()
    for f in (__file__, store.__file__, schema.__file__):
        code.update(Path(f).read_bytes())
    files = []
    for name in (f"forecasts_{league}.json", f"pmf_{league}.json"):
        st = (api_dir() / name).stat()
        files.append([name, st.st_size, st.st_mtime_ns])
    return {"code": code.hexdigest(), "trim": PMF_TRIM, "files": files}


def _shown(league, fids):
    """-> ({forecast id: its row}, {forecast id: its PMF}, time of the last full read) from the last snapshot."""
    try:
        if not _shown_on():
            raise ValueError("off")
        mark = json.loads(_shown_path(league).read_text(encoding="utf-8"))
        if mark["sig"] != _shown_sig(league) or not 0 <= time.time() - mark["full_at"] < SHOWN_FULL_H * 3600:
            raise ValueError("not the last snapshot's")
        want = set(fids)
        rows = json.loads((api_dir() / f"forecasts_{league}.json").read_text(encoding="utf-8"))["forecasts"]
        rows = {r["forecast_id"]: r for r in rows if r["forecast_id"] in want and r["policy"] is not None}
        pmfs = json.loads((api_dir() / f"pmf_{league}.json").read_text(encoding="utf-8"))["pmf"]
        return rows, {f: p for f, p in pmfs.items() if f in rows}, mark["full_at"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, {}, time.time()


def _shown_mark(league, full_at):
    try:
        if _shown_on():
            _atomic_write(_shown_path(league), {"sig": _shown_sig(league), "full_at": full_at})
    except OSError:
        pass                                                 # the next snapshot reads everything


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
# A confirmation can change the winning forecast without inserting a record.
# Only the small current-candidate index is cached. The mutable stamps are
# deliberately never cached, and are looked up again for competing rows only.
# Bound the index per league. Large slates spill into the streaming comparator.
KEEP_V = 2
_KEEP_LIMIT = 40000


def keep_path(league):
    return config.DATA_DIR / "model" / f"snapshot_keep_{league}.json"


def _keep_cache_on():
    return os.environ.get("SPORTS_SNAPSHOT_KEEP_CACHE", "1").strip().lower() not in ("0", "false", "off", "no")


def _keep_load(scon, league, top):
    try:
        path = keep_path(league)
        if path.stat().st_size > 24 * 1024 * 1024:
            return None
        c = json.loads(path.read_text(encoding="utf-8"))
        if c.get("v") != KEEP_V or c.get("league") != league or int(c["max_rid"]) > top:
            return None
        keys = c["keys"]
        if not isinstance(keys, list) or len(keys) > _KEEP_LIMIT or c["n"] != len(keys):
            return None
        if any(not isinstance(k, list) or len(k) != 8 or not isinstance(k[5], int)
               or k[5] < 1 or k[5] > c["max_rid"] or not all(isinstance(x, str) for x in k[:5] + k[6:])
               for k in keys):
            return None
        if any(not isinstance(c[x], list) or not all(isinstance(i, str) for i in c[x]) for x in ("current", "events")):
            return None
        row = scon.execute("SELECT record_id FROM records WHERE rid = ?", (int(c["max_rid"]),)).fetchone()
        return c if row is not None and row[0] == c.get("anchor") else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None


def _stored_input_key(row):
    """Hash a stored forecast in place without inflating every superseded record.

    Match Forecast.hash_payload(), including its defaults and the kind field.
    A JSON sequence has the same encoding for a tuple as for a list.
    """
    from dataclasses import MISSING, fields
    payload = {"kind": store.Forecast.KIND}
    for field in fields(store.Forecast):
        if field.name in store.Forecast.HASH_EXCLUDE or field.name == "forecast_at":
            continue
        if field.name in row:
            payload[field.name] = row[field.name]
        elif field.default is not MISSING:
            payload[field.name] = field.default
        else:
            return None  # No usable input key can be inferred.
    return store.forecast_input_digest(payload)


def _candidate_index(scon, league, up, current, top):
    """Immutable columns only. Never use a previous winner as evidence that a competing forecast disappeared."""
    covered, since = set(), 0
    c = _keep_load(scon, league, top) if _keep_cache_on() else None
    if c is not None:
        since, then = int(c["max_rid"]), set(c["current"])
        reopened = set()
        back = (sorted(r for r, rid in current.items() if rid <= since and r not in then)
                if isinstance(current, dict) else sorted(current - then))       # a new revision is not a returning one
        for part in _chunks(back, 400):
            for rid, eid in scon.execute(f"SELECT rid, event_id FROM records WHERE record_id IN "
                                         f"({','.join('?' * len(part))})", part):
                if rid <= since:
                    reopened.add(eid)
        covered = (set(c["events"]) & set(up)) - reopened
        for row in c["keys"]:
            if row[0] in covered and row[1] in current:
                yield row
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
                yield [r["event_id"], osi[0], d["model_version"], d["forecast_at"], r["known_at"], r["rid"],
                       _stored_input_key(d) or "", d["forecast_id"]]


def _rank_candidates(scon, rows, as_of, active):
    """Re-check only exact (input key, forecast id) pairs within the snapshot cutoff."""
    import sqlite3
    from itertools import islice
    from .. import snapshots
    it = iter(rows)
    while batch := list(islice(it, 380)):
        stamps = {}
        if active:
            keys = sorted({r[6] for r in batch})
            try:
                stamps = {k: (fid, t) for k, fid, t in scon.execute(
                    "SELECT input_key, forecast_id, confirmed_at FROM forecast_keys WHERE rowid IN ("
                    "SELECT rowid FROM forecast_keys WHERE input_key IN (" + ",".join("?" for _ in keys) + "))", keys)}
            except sqlite3.OperationalError as err:
                # Old stores before migration 9 have no confirmations. A transient
                # interruption must not replace a good snapshot with a stale one.
                if not any(s in str(err) for s in ("no such column: confirmed_at", "no such table: forecast_keys")):
                    raise
                active = False
        for row in batch:
            fid, confirm = stamps.get(row[6], (None, None))
            if fid != row[7] or not isinstance(confirm, str) or confirm > as_of:
                confirm = None
            yield row, snapshots.fresh_key(row[3], confirm)


def _forecast_winners(scon, league, up, current, as_of=None):
    """Keep the same exact forecast and ladder as the board. Never modify an issued forecast."""
    from itertools import chain, islice
    from .. import snapshots

    as_of = as_of or now_utc()
    confirmed = snapshots.confirmed_select_on() and os.environ.get(
        "SPORTS_CONFIRMED_LADDER_1215", "1").strip().lower() not in {"off", "false", "0", "no"}
    top = scon.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
    rows = _candidate_index(scon, league, up, current, top)
    index = list(islice(rows, _KEEP_LIMIT + 1))
    fits = len(index) <= _KEEP_LIMIT
    if fits:
        # A singleton cannot change winner. Avoid random database reads for it.
        from collections import Counter
        counts = Counter((r[1], r[2]) for r in index)
        one = (r for r in index if counts[r[1], r[2]] == 1)
        multiple = (r for r in index if counts[r[1], r[2]] > 1)
        ranked = chain(_rank_candidates(scon, one, as_of, False),
                       _rank_candidates(scon, multiple, as_of, confirmed))
    else:
        ranked = _rank_candidates(scon, chain(index, rows), as_of, confirmed)
    st = {}
    for row, freshness in ranked:
        eid, offer, version, fat, known, rid, _, fid = row
        key, pos, first = (offer, version), (known, rid), (eid, known, rid)
        cur = st.get(key)
        if cur is None:
            st[key] = [fat, pos, first, freshness, fid, eid]
            continue
        if freshness > cur[3] or (freshness == cur[3] and pos < cur[1]):
            cur[0], cur[1], cur[3], cur[4], cur[5] = fat, pos, freshness, fid, eid
        if first < cur[2]:
            cur[2] = first
    if fits and _keep_cache_on():
        try:
            keep_path(league).parent.mkdir(parents=True, exist_ok=True)
            anchor = scon.execute("SELECT record_id FROM records WHERE rid = ?", (top,)).fetchone()
            _atomic_write(keep_path(league), {
                "v": KEEP_V, "league": league, "max_rid": top, "anchor": anchor[0] if anchor else None,
                "events": sorted(up), "current": sorted(current), "keys": index, "n": len(index)})
        except OSError:
            pass  # No optional cache. Next run reads the canonical rows.
    return [(k, s[0], s[1][1], s[4], s[5]) for k, s in sorted(st.items(), key=lambda kv: kv[1][2])]


def _winner_forecasts(scon, league, up, current, as_of=None):
    """The kept Forecasts (write_snapshot's keep rule), in first-met order."""
    return _payload_forecasts(scon, [w[2] for w in _forecast_winners(scon, league, up, current, as_of=as_of)])


def _payload_forecasts(scon, rids):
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
