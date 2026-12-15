"""n8r-1. Prospective opportunity projections for eight NBA research markets.

Only pairs to a real nba8-1 control computed in this native run. No input to
the member estimator, grade, recommendation, player profile or receipt.
"""
from __future__ import annotations

import hashlib
from itertools import chain
import json
import math
from pathlib import Path
import shutil
import time
from types import SimpleNamespace

import numpy as np

from . import fwdrec, nba8, nmr1
from .. import capabilities, store

VERSION = "n8r-1"
REGISTRATION = "2026-12-14T16:33:12Z"
PROTOCOL = "01f659397b27b0eb05cda8fa177f734a53032d94ad41efea093a3470090e4bbd"
PROTOCOL_ID = "opportunity-1214-supplement-1"
COMPONENTS = {"pts":"points", "reb":"rebounds", "ast":"assists"}
MAX_RECORDS = 1600
MAX_SECONDS = 4.0


def _version(art, role):
    h = hashlib.sha256((art["sha"] + role["sha"] + PROTOCOL).encode())
    for path in (__file__, nmr1.__file__, nba8.__file__):
        h.update(Path(path).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:24]


def _skip(reason, ctx=None):
    partial = ctx or {}
    return dict(ok=False,reason=reason,components={},flags=list(partial.get("flags") or ()),
                box_known_at=partial.get("box_known_at"),
                availability_observed_at=partial.get("availability_observed_at"))


def joint(market, src, c, art, params):
    """Freeze one distribution per player/game/stat before consulting the line."""
    if not c.get("ok"):
        return _skip(c.get("reason") or "missing_context", c)
    minutes = c["minutes"]
    if not math.isfinite(minutes) or minutes <= 0 or not src.get("in_pop"):
        return _skip("outside_joint_population", c)
    prev = src["ew_min"]
    if not math.isfinite(prev) or prev <= 0:
        return _skip("missing_previous_minutes", c)
    means, details = {}, {}
    for stat in nba8.MARKETS[market]:
        if stat in COMPONENTS:
            # Same opportunity-adjusted means as the primary nmr-1 comparison.
            # They already include minutes and redistribution. Do not add either twice.
            col = COMPONENTS[stat]
            sp = params["stats"][col]
            factor = 1.0 + float(sp["theta"]) * c["x"][nmr1.CHANNEL[col]]
            rate = c["rates"][stat] * float(sp["level"]) * factor
            source = "rotation_and_redistribution"
        else:
            # Steals, blocks and turnovers keep nba8's shrunk per-minute rate.
            rate = src["mu"][stat] / prev
            source = "rotation_only"
        mean = minutes * rate
        if not math.isfinite(mean) or mean < 0:
            return _skip("invalid_component", c)
        means[stat] = [mean]
        details[stat] = {"source":source, "before":src["mu"][stat], "rate":rate, "after":mean}
    pmf = nba8.pmf(art,market,means,src["pos_g"])[0]  # shared minutes & fitted component correlations
    if not np.isfinite(pmf).all() or np.any(pmf < 0) or abs(float(pmf.sum())-1) > 1e-8:
        return _skip("invalid_joint_distribution", c)
    return dict(ok=True,pmf=pmf,lo=0,mean=float(pmf @ np.arange(len(pmf))),
                model_mean=sum(v[0] for v in means.values()),flags=list(c.get("flags") or ()),
                components={"component_rates":details, "position":src["pos_g"], "minutes_before":prev,
                            "minutes":c["components"]["minutes"],
                            "teammates":c["components"]["teammates"]},
                box_known_at=c["box_known_at"],availability_observed_at=c["availability_observed_at"])


class Recorder(fwdrec.Recorder):
    PREFIX, VERSION, SPORT, ENV = "n8r1", VERSION, "nba", "SPORTS_SHADOW_N8R1"
    MARKETS = tuple(nba8.MARKETS)
    PROTOCOLS = {"*":{"hash":PROTOCOL,"registration":REGISTRATION,"id":PROTOCOL_ID}}

    def _display(self, stat, base):
        # These are research baselines even if another path enables a live stat later.
        return dict(control="research", raw_pc1_over=None, pc1_version=None, cal_mi_on=None,
                    stored_control_at=base.stored_control_at)

    def _over_cap(self, n_new, new_bytes):
        stored = self.con.execute("SELECT v FROM n8r1_meta WHERE k='bytes'").fetchone()
        return ((stored[0] if stored else 0) + new_bytes > 64_000_000
                or super()._over_cap(n_new,new_bytes))


def _match(r, o, art, upcoming, now):
    # Comparability is per exact offered identity, not just the same display name or line.
    if not o or not capabilities.nba8_tested(o) or r["artifact_sha"] != art["sha"]:
        return False
    return (r["event_id"] == o.event_id and r["player_id"] == o.player_id and r["stat"] == o.stat
            and r["platform"] == o.platform and r["line"] == o.line
            and r["event_start"] == upcoming["start_utc"]
            and r["forecast_at"] == now and fwdrec._dt(now) < fwdrec._dt(r["event_start"]))


def _context(parent, u, start, event_id):
    if not parent._ready:
        parent._prepare()
        parent._ready = True
    key = (u["game_id"], u["player_id"])
    if key not in parent._core:
        # Reuse the same verified pregame inputs as nmr-1, including its report cutoff.
        parent._candidate("points", u, start, event_id)
    return parent._core[key]


def _current_controls(con, records, at, art, end, counts, limit):
    """Recompute unchanged nba8 PMFs in this pass. A previous row alone is never proof.
    The stored clock stays intact, and the new control is saved in the sealed pair.
    Stop reading at the job's budget and rotate through a long slate on the next pass.
    """
    if not records or limit <= 0:
        return
    from . import forward, dists

    if not forward._nba8_recheck_on():
        return
    key = "joint_cursor"
    old = con.execute("SELECT v FROM n8r1_meta WHERE k=?", (key,)).fetchone()
    offset = (int(old[0]) if old else 0) % len(records)
    checked = 0
    projections = {}
    for i in range(min(len(records), limit)):
        if time.monotonic() >= end:
            break
        sid, rid, scanned, src = records[(i + offset) % len(records)]
        checked += 1
        if scanned != at:
            counts["invalid_scan"] += 1
            continue
        cursor = con.execute(
            """SELECT shadow_id,artifact_sha,stat,event_id,player_id,offer_record_id,
              platform,line,forecast_at,event_start,projection_mean,p_over,p_under,p_push,factors_json
              FROM shadow_forecasts WHERE shadow_id=? AND model_version=? AND league='nba'""",
            (sid, nba8.VERSION),
        )
        raw = cursor.fetchone()
        if raw is None:
            counts["missing_control"] += 1
            continue
        r = dict(zip([c[0] for c in cursor.description], raw))
        if (
            rid != r["offer_record_id"]
            or r["artifact_sha"] != art["sha"]
            or r["stat"] not in nba8.MARKETS
            or not fwdrec._dt(r["forecast_at"])
            or not fwdrec._dt(r["forecast_at"]) <= fwdrec._dt(at) < fwdrec._dt(r["event_start"])
            or forward._sha([nba8.VERSION, art["sha"], rid, float(r["line"]), forward._sha(src)])[:24] != sid
        ):
            counts["invalid_control"] += 1
            continue
        if fwdrec._dt(r["forecast_at"]) == fwdrec._dt(at):
            # Already covered by the current-insert pass.
            continue
        try:
            factors = json.loads(r["factors_json"])
            if not all(factors[k] == src[k] for k in ("pos_g", "prior_n", "l10_min", "ew_min", "in_pop", "mu")):
                raise ValueError("changed factors")
            pv = (r["event_id"], r["player_id"], r["stat"], forward._sha(src))
            if pv not in projections:
                pmf = forward.nba8_pmf_from_row(art, r["stat"], src)
                projections[pv] = (pmf, float(dists.mean_of(pmf[None, :], np.arange(len(pmf), dtype=float))[0]))
            pmf, mean = projections[pv]
            over, under, push = dists.line_probs(pmf, 0, r["line"])
            values = dict(projection_mean=mean, p_over=over, p_under=under, p_push=push)
            if not all(
                math.isfinite(v) and math.isclose(v, r[k], rel_tol=0, abs_tol=1e-10) for k, v in values.items()
            ):
                raise ValueError("stored value cannot be reproduced")
        except (ValueError, TypeError, ArithmeticError, KeyError):
            counts["inconsistent_control"] += 1
            continue
        counts["recomputed"] += 1
        yield dict(r, **values, stored_control_at=r["forecast_at"], forecast_at=at)
    if checked:
        con.execute("INSERT OR REPLACE INTO n8r1_meta VALUES(?,?)", (key, (offset + checked) % len(records)))
        con.commit()
    # _capture starts with the full queue deferred in case the pass never starts.
    # After a scan, only unvisited items are still waiting, even if a check failed.
    counts["recheck_deferred"] = len(records) - checked


def _refresh_time(meta, moment):
    seen = fwdrec._dt(meta.get("last_seen_at") or meta.get("observed_at"))
    first = fwdrec._dt(meta.get("observed_at"))
    if not seen or not first or not first <= seen <= moment or meta.get("late"):
        return False
    return (moment - seen).total_seconds() < 900


def _capture(parent, recorder, up, art, deadline, rechecked=None):
    con, at = recorder.con, recorder.forecast_at
    rows = {(x["game_id"], x["player_id"]): x for x in up}
    cur = con.execute(
        """
        SELECT shadow_id,artifact_sha,stat,event_id,player_id,offer_record_id,platform,line,forecast_at,
               event_start,projection_mean,p_over,p_under,p_push,factors_json
        FROM shadow_forecasts INDEXED BY shadow_model_progress
        WHERE model_version=? AND forecast_at=? LIMIT ?
    """,
        (nba8.VERSION, at, MAX_RECORDS + 1),
    )
    cols = [c[0] for c in cur.description]
    controls = [dict(zip(cols, r)) for r in cur]
    cache, pending = {}, {}
    recorder.c.update(
        controls=len(controls),
        mismatched=0,
        skipped_limit=0,
        rechecks=len(rechecked or ()),
        recheck_deferred=len(rechecked or ()),
        recomputed=0,
        invalid_scan=0,
        missing_control=0,
        invalid_control=0,
        inconsistent_control=0,
        stale_control=0,
    )
    refreshed = _current_controls(con, rechecked, at, art, deadline, recorder.c, MAX_RECORDS - len(controls))
    for i, r in enumerate(chain(controls, refreshed)):
        if i < len(controls) and (i >= MAX_RECORDS or time.monotonic() >= deadline):
            recorder.c["skipped_limit"] = len(controls) - i
            break
        stat = r["stat"]
        if stat not in recorder.MARKETS:
            continue
        rid, event, pid = r["offer_record_id"], r["event_id"], r["player_id"]
        u = rows.get((event, pid))
        o = store.get(recorder.scon, rid) if u else None
        if not u or not _match(r, o, art, u, at):
            recorder.c["mismatched"] += 1
            continue
        meta = {} if "stored_control_at" in r else fwdrec._offer_meta(recorder.scon, rid)
        if "stored_control_at" in r:
            meta = store.row_meta(recorder.scon, rid) or {}
            if not _refresh_time(meta, fwdrec._dt(fwdrec._now())):
                recorder.c["stale_control"] += 1
                continue
        if not (fwdrec._dt(meta.get("observed_at")) and fwdrec._dt(meta["observed_at"]) <= fwdrec._dt(at)):
            recorder.c["future_input"] += 1
            continue
        base = SimpleNamespace(
            forecast_id=r["shadow_id"],
            artifact_version="research:nba8-1:" + art["sha"],
            forecast_at=at,
            stored_control_at=r.get("stored_control_at", at),
            projection_mean=r["projection_mean"],
            p_over=r["p_over"],
            p_under=r["p_under"],
            p_push=r["p_push"],
        )
        key = (event, pid, stat)
        if key not in cache:
            try:
                ctx = _context(parent, u, r["event_start"], event)
                src = json.loads(r["factors_json"])
                cache[key] = joint(stat, src, ctx, art, parent.art["params"])
            except (ValueError, KeyError, ArithmeticError, TypeError) as e:
                recorder.c["errors"] += 1
                cache[key] = _skip("component_error:" + type(e).__name__)
        pending.setdefault(stat, []).append((rid, o, u, r["event_start"], cache[key], base, meta))
    for mk, items in pending.items():
        recorder._write(mk, items)


def run(parent, up, *, path=None, budget=MAX_SECONDS, rechecked=None):
    """Caller isolates failures. No second copy of the NBA box history."""
    if (not Recorder.enabled() or not parent or not parent.art or not parent.con
            or not capabilities.nba_stats8_shadow_on()):
        return {}
    art = nba8.load()
    if not art or nba8.artifact_sha(art) != art.get("sha"):
        return {"error":"unverified_joint_artifact"}
    if fwdrec._dt(parent.forecast_at) < fwdrec._dt(REGISTRATION):
        return {"status":"before_registration"}
    folder = fwdrec._path(path).parent
    if shutil.disk_usage(folder).free < 512*1024**2:
        return {"paused":"disk_reserve"}
    start = time.monotonic()
    recorder = Recorder(parent.scon,parent.hcon,parent.forecast_at,path=path,
                        art={"sha":_version(art,parent.art)}, log=parent.log)
    try:
        if recorder.con is not None:
            _capture(parent,recorder,up,art,start+budget,rechecked)
    finally:
        recorder.seconds += time.monotonic()-start
        report = recorder.close()
    return report
