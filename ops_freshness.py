"""Success-age (freshness) checks for every periodic esports grader stage (esm-1211, the esports side of Codex's
sports/AUTOMATED_MAINTENANCE_1211.md contract). server.ops_checks adds these to /health "ops" beside its existing checks.

Each check reads the TRUE time of the stage's last successful output, never a heartbeat that moves on failure, and alerts
when that time is older than the stage's limit - also when the process keeps running or exits 0 without output:
  - ok   : last success within warn_s (or the stage is switched off / on demand - nothing is expected of it);
  - warn : older than warn_s, or (fail_s None) older than anything;
  - fail : older than fail_s, or no success recorded at all once the start-up grace has passed (missing is not "fresh").
During the start-up grace after a (re)start a missing or old stamp reads "starting" (ok): stamps from before a deploy survive on
disk and in-memory stamps begin empty. Nothing here writes, refreshes a timestamp, calls a provider or changes a grade; each
source is one in-memory read or one small file / read-only SQLite read, and one failing source only turns its own check to warn.

Limits are about three times each stage's cadence plus its worst-case run time; they never loosen an existing threshold."""
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

RANK = {"ok": 0, "warn": 1, "fail": 2}
MAX_STATUS_BYTES = 4 * 1024 * 1024           # a status file larger than this is not read (unreadable = warn)
_OFF = {"0", "off", "false", "no"}

# (warn_s, fail_s, grace_s) per stage. fail_s None = warn only (evaluation jobs no member row depends on)
LIMITS = {
    # CS2
    "cs2_preload": (2 * 3600, 6 * 3600, 2 * 3600),             # PRELOAD_EVERY 30 min + a full roster regrade
    "cs2_settle": (3600, 3 * 3600, 3600),                      # SETTLE_EVERY 15 min
    "cs2_learning": (3 * 3600, 24 * 3600, 3 * 3600),           # CYCLE_S 15 min + child up to 30 min + admission refusals
    "cs2_letters": (13 * 3600, 25 * 3600, 3600),               # letter_containment REFRESH_S 6 h
    "cs2_identity": (3600, 6 * 3600, 900),                      # matchid sources (on demand: alerts only with a recorded error)
    # LoL data center (child process)
    "lol_worker": (300, 900, 900),                             # status.json heartbeat every 60 s (liveness only)
    "lol_markets": (900, 1800, 900),                           # LOL_ARCHIVE_EVERY 120 s; check_leg's own limit is 15 min
    "lol_ingest": (2 * 3600, 6 * 3600, 2 * 3600),              # Leaguepedia live sweep every 30 min
    "lol_riot": (2 * 3600, 6 * 3600, 2 * 3600),                # LoL Esports live read every 30 min
    "lol_forecasts": (2700, 7200, 2700),                       # build loop every 600 s + lpf-1 child up to 600 s
    "lol_settle": (2700, 7200, 2700),
    "lol_calibration": (26 * 3600, None, 25 * 3600),           # lc-1 autofit once a UTC day from 06:00
    # Dota (forecast worker child + the grader's PrizePicks read)
    "dota_worker": (300, 900, 900),                            # status.json every CAPTURE_EVERY 60 s (liveness only)
    "dota_capture": (1800, 3600, 1800),                        # last ok read listed in the last pass (LISTED_MAX_AGE 900 s)
    "dota_forecast_pass": (2400, 5400, 2400),                  # PASS_EVERY 300 s, a pass is killed after 1800 s
    "dota_history": (2 * 3600, 24 * 3600, 2400),               # MAPS_EVERY 1800 s; a cached copy is used up to MAPS_MAX_AGE 24 h
    "dota_pp_direct": (600, 1800, 660),                        # REFRESH 120 s; the board turns 'stale' at FRESH_S 1800 s
    # tracked legs (all sports' workspace legs, Dota's included)
    "workspace_settle": (1800, 7200, 1800),                    # workspace_store SETTLE_EVERY 120 s
    # esgaps-1211: EXTERNAL collectors' own watermarks (hltv-scraper, Dota collector - repos outside this one). Their cadence is
    # not defined here, so these warn only (fail_s None) and never change a grade; limits are assumptions stated per row.
    "hltv_collector_schedule": (6 * 3600, None, 1800),         # upcoming_matches.scraped_at; hltv.SCHEDULE_MAX_AGE_H = 6 h
    # hltv_scraper.pipeline.refresh_roles checks every 20 h. Allow two ordinary
    # 2 h scans for a retry. The real listings clock above still alerts at 6 h.
    "hltv_collector_state": (24 * 3600, None, 1800),           # role refresh only
    "hltv_collector_match_pages": (48 * 3600, None, 1800),     # newest raw_pages.fetched_at (event-driven: new match pages)
    "hltv_collector_mapstats": (48 * 3600, None, 1800),        # newest mapstats_pages.fetched_at (event-driven)
    "dota_collector_series": (6 * 3600, None, 1800),           # newest dota.series.scraped_at (assumed: every DLTV sweep)
    "dota_collector_state": (6 * 3600, None, 1800),            # newest dota.scraper_state.updated_at, when that column exists
    "dota_collector_pp_snapshots": (2 * 3600, None, 1800),     # newest dota.prop_line_snapshots.observed_at (research/eval input)
}


def ts(v):
    """ISO string (with or without Z / offset) or epoch seconds -> epoch seconds, else None."""
    if v in (None, "", 0):
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def age_check(last, now_ts, warn_s, fail_s=None, *, enabled=True, started=None, grace_s=0, **extra):
    """One success-age check. last: the stage's last SUCCESS time (ISO / epoch / None). started: when the owning process (re)started
    (epoch / ISO) - the start-up grace runs from there. Never alters `last`: the true source time is reported as given."""
    base = dict(extra, warn_s=warn_s, fail_s=fail_s)
    if not enabled:
        return dict(base, state="ok", enabled=False, last_success_at=last, age_s=None)
    t = ts(last)
    age = round(now_ts - t) if t is not None else None
    st = ts(started)
    in_grace = st is not None and now_ts - st < grace_s
    if age is None:
        state = "fail"
    elif fail_s is not None and age > fail_s:
        state = "fail"
    elif age > warn_s:
        state = "warn"
    else:
        state = "ok"
    out = dict(base, state=state, enabled=True, last_success_at=last, age_s=age)
    if state != "ok" and in_grace:
        out.update(state="ok", starting=True, would_be=state)
    if age is None:
        out["missing"] = True
    return out


def limit_check(name, last, now_ts, *, enabled=True, started=None, **extra):
    warn_s, fail_s, grace_s = LIMITS[name.split(":")[0]]
    return age_check(last, now_ts, warn_s, fail_s, enabled=enabled, started=started, grace_s=grace_s, **extra)


def worst(*states):
    return max(states, key=lambda s: RANK.get(s, 1))


def read_json(path, cap=MAX_STATUS_BYTES):
    """A status file written by a worker -> dict, or raises (a missing / corrupt / oversized file is an unknown state)."""
    p = Path(path)
    if p.stat().st_size > cap:
        raise ValueError("status file too large")
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("status file is not an object")
    return doc


def _err(e):
    return type(e).__name__


def _guard(out, name, fn):
    try:
        res = fn()
        if isinstance(res, dict) and "state" in res:
            out[name] = res
        elif isinstance(res, dict):
            out.update(res)
    except Exception as e:                          # a check that cannot read its source is an unknown state, never ok
        out[name] = {"state": "warn", "error": _err(e)}


# ------------------------------------------------------------------------------------------------------------------ CS2

def cs2_checks(preload_on, preload_status, learning_on, learning_last_at, letters_job, matchid_status, now_ts, started,
               letters_on=True):
    out = {}
    ps = preload_status or {}
    out["cs2_preload"] = limit_check("cs2_preload", ps.get("last_pass"), now_ts, enabled=preload_on, started=started,
                                     errors=ps.get("errors"))
    out["cs2_settle"] = limit_check("cs2_settle", ps.get("settle_last_pass"), now_ts, enabled=preload_on, started=started,
                                    errors=ps.get("settle_errors", 0))
    out["cs2_learning"] = limit_check("cs2_learning", learning_last_at, now_ts, enabled=learning_on, started=started)
    job = letters_job or {}
    ok_at = job.get("ok_at") or {}
    checks = {s: limit_check("cs2_letters", ok_at.get(s), now_ts, started=started) for s in (job.get("sports") or ok_at)}
    if not letters_on:                               # SCOUT_LETTER_CONTAINMENT off: its verdicts reach no member page - warn only
        for c in checks.values():
            if c["state"] == "fail":
                c.update(state="warn", would_be="fail")
    out["cs2_letters"] = {"state": worst("ok", *(c["state"] for c in checks.values())), "sports": checks,
                          "errors": job.get("errors") or None, "runs": job.get("runs")}
    srcs = {}
    for name, s in (matchid_status or {}).items():
        if not isinstance(s, dict) or "ok" not in s:
            continue
        # on demand: an idle source is not stale; a source whose refreshes are failing is, once its last success is old
        c = limit_check("cs2_identity", s.get("ok_at"), now_ts, started=started, error=s.get("error"))
        if not s.get("error") and c["state"] != "ok":
            c.update(state="ok", idle=True)
        srcs[name] = c
    out["cs2_identity"] = {"state": worst("ok", *(c["state"] for c in srcs.values())), "sources": srcs}
    return out


def learning_last_cycle_at(db_path):
    """The learning cycle's own stored output time (meta last_cycle.at, written by the child only when a cycle completes) -
    read-only; a child that exits 0 without writing leaves this old."""
    import sqlite_ro
    p = Path(db_path)
    if not p.exists():
        return None
    con = sqlite_ro.ro_connect(p, timeout=1)
    try:
        r = con.execute("SELECT v FROM meta WHERE k = 'last_cycle'").fetchone()
    finally:
        con.close()
    v = json.loads(r[0]) if r and r[0] else None
    return v.get("at") if isinstance(v, dict) else None


# ------------------------------------------------------------------------------------------------------------------ LoL

def lol_checks(status, sup, now_ts, env, server_started):
    """status: the worker's status.json (dict) or an Exception (unreadable); sup: server.LOL_SUP."""
    env = os.environ if env is None else env
    sup = sup or {}
    if env.get("LOL_DATA", "1") == "0" or sup.get("disabled"):
        return {"lol_worker": dict(state="ok", enabled=False)}
    proc = sup.get("proc")
    running = bool(proc is not None and proc.poll() is None)
    out = {}
    st = status if isinstance(status, dict) else {}
    hb = limit_check("lol_worker", st.get("at"), now_ts, started=server_started, running=running, starts=sup.get("starts"),
                     last_exit=sup.get("last_exit"), unreadable=_err(status) if isinstance(status, Exception) else None)
    if not running and hb["state"] == "ok" and not hb.get("starting"):
        hb["state"] = "warn"                         # the supervisor is between restarts (backoff); the heartbeat will age
    out["lol_worker"] = hb
    # stage stamps held in the worker's memory start empty after each worker restart: grace from the later start
    wstart = max([x for x in (ts(server_started), ts(sup.get("started_at")), ts(st.get("started_at"))) if x is not None], default=None)
    arch = env.get("LOL_ARCHIVE", "1") != "0"
    for p in ("underdog", "prizepicks"):
        m = ((st.get("markets") or {}).get(p) or {})
        out[f"lol_markets_{p}"] = limit_check("lol_markets", (m.get("last_ok") or {}).get("polled_at"), now_ts, enabled=arch,
                                              started=server_started, last_poll=m.get("last_poll"))
    out["lol_ingest"] = limit_check("lol_ingest", (st.get("ingest") or {}).get("live_sweep"), now_ts,
                                    enabled=env.get("LOL_LP", "1") != "0", started=server_started)
    out["lol_riot"] = limit_check("lol_riot", st.get("riot_live_at"), now_ts, enabled=env.get("LOL_LE", "1") != "0",
                                  started=server_started, error=(st.get("riot") or {}).get("error"))
    out["lol_forecasts"] = limit_check("lol_forecasts", (st.get("forecasts") or {}).get("at"), now_ts, started=wstart)
    out["lol_settle"] = limit_check("lol_settle", (st.get("settled") or {}).get("at"), now_ts, started=wstart)
    lc = st.get("lc1_autofit") or {}
    lc_ok = lc.get("at") if lc and not lc.get("error") and lc.get("code") in (None, 0) else None
    out["lol_calibration"] = limit_check("lol_calibration", lc_ok, now_ts, started=wstart,
                                         enabled=env.get("LOL_CAL_AUTOFIT", "1").strip().lower() not in _OFF,
                                         last_result_error=bool(lc.get("error")))
    if lc.get("error") and out["lol_calibration"].get("starting"):
        # audit-1215 #31: a failed autofit is known, not 'not run yet' - the start-up grace never masks it (warn: this stage
        # is warn-only in LIMITS; outside the grace the missing success reads as before)
        out["lol_calibration"].update(state="warn", starting=False)
    return out


# ----------------------------------------------------------------------------------------------------------------- Dota

def dota_checks(job_on, admin, pp_on, pp_status, ud_on, now_ts, server_started):
    """admin: dota_forecast_worker.admin_status() (or an Exception); pp_status: dota_pp_direct.status()."""
    out = {}
    pp = pp_status or {}
    out["dota_pp_direct"] = limit_check("dota_pp_direct", pp.get("observed_at"), now_ts, enabled=pp_on, started=server_started,
                                        last_error=bool(pp.get("last_error")))
    if not job_on:
        out["dota_worker"] = dict(state="ok", enabled=False)
        return out
    adm = admin if isinstance(admin, dict) else {}
    sup = adm.get("supervisor") or {}
    st = adm.get("status") or {}
    hb = limit_check("dota_worker", st.get("updated_at"), now_ts, started=server_started, running=sup.get("running"),
                     starts=sup.get("starts"), last_exit=sup.get("last_exit"),
                     unreadable=_err(admin) if isinstance(admin, Exception) else None)
    if not sup.get("running") and hb["state"] == "ok" and not hb.get("starting"):
        hb["state"] = "warn"
    out["dota_worker"] = hb
    wstart = max([x for x in (ts(server_started), ts(sup.get("started_at"))) if x is not None], default=None)
    lp = st.get("last_pass") or {}
    fp = limit_check("dota_forecast_pass", lp.get("finished_at"), now_ts, started=wstart,
                     failed=lp.get("failed"), refused=lp.get("refused"), errors=lp.get("errors") or None)
    if (lp.get("failed") or lp.get("refused")) and fp["state"] == "ok" and not fp.get("starting"):
        fp["state"] = "warn"                         # finished_at is stamped on a failed / refused pass too: not a success
    out["dota_forecast_pass"] = fp
    listed = lp.get("listed") or {}
    for p, on in (("prizepicks", pp_on), ("underdog", ud_on)):
        c = limit_check("dota_capture", (listed.get(p) or {}).get("read_at"), now_ts, enabled=on, started=wstart)
        if c.get("missing") and c["state"] == "fail" and lp.get("finished_at"):
            # the pass saw no successful read within LISTED_MAX_AGE (900 s): those offers are excluded from forecasts; the true
            # last-ok time is not in the status, so this is a warning (the PrizePicks read has its own check, dota_pp_direct)
            c.update(state="warn", no_ok_read_within_s=900)
        out[f"dota_capture_{p}"] = c
    maps = lp.get("maps") or {}
    needed = any((listed.get(p) or {}).get("offers") for p in listed) and not (lp.get("failed") or lp.get("refused"))
    if not maps and not needed:                      # an idle pass (nothing listed) does not load the maps: nothing expected
        out["dota_history"] = dict(state="ok", idle=True, enabled=True, last_success_at=None)
    else:
        out["dota_history"] = limit_check("dota_history", maps.get("read_at"), now_ts, started=wstart,
                                          from_cache=maps.get("from_cache"))
    return out


# ------------------------------------------------------------------------------------------------------ tracked legs

def workspace_settle_check(store, now_ts):
    """The workspace store's settle thread (opened on the first allowed request; None = not opened, nothing expected)."""
    if store is None:
        return dict(state="ok", enabled=False)
    opened = getattr(store, "opened_at", None)
    c = limit_check("workspace_settle", getattr(store, "settle_ok_at", None), now_ts, started=opened)
    sports = {s: limit_check("workspace_settle", t, now_ts, started=opened)
              for s, t in (getattr(store, "settle_sport_ok_at", None) or {}).items()}
    failing = getattr(store, "settle_sport_failing", None) or {}
    for s in failing:
        sports.setdefault(s, limit_check("workspace_settle", None, now_ts, started=opened))
        sports[s]["error"] = failing[s]
    c["sports"] = sports
    c["state"] = worst(c["state"], *(x["state"] for x in sports.values()))
    return c


# ---------------------------------------------------------------------------------------------- external collectors
# esgaps-1211. What the grader can SEE of the collectors that run outside this repo, read-only, in the HLTV / Dota Postgres:
# the newest time each one wrote. A watermark is read only through an index (max() of an indexed column, or the newest rows of
# an indexed key) under a 2 s statement timeout - never a full scan; with no usable index it is reported as not observable
# (state ok, observable False, the reason), not guessed. Cached WM_TTL; a failed read keeps the last values with their own
# true times and flags the error (warn). The collectors' process health, queue depth, provider errors and run logs are not in
# these databases and stay unobservable from here.

WM_TTL = 600
WM_TIMEOUT_MS = 2000
WM_BOUND_ROWS = 500                  # newest rows of an indexed key that are looked at when the time column has no index
_WM = {"at": 0.0, "val": None}

HLTV_SPECS = (  # (name, schema, table, time column, indexed key the newest rows are read by)
    ("schedule", "public", "upcoming_matches", "scraped_at", None),       # small table: the grader already reads max() of it
    ("state", "public", "scraper_state", "updated_at", None),             # small key/value table
    ("match_pages", "public", "raw_pages", "fetched_at", "matchid"),
    ("mapstats", "public", "mapstats_pages", "fetched_at", "mapstatsid"),
)
DOTA_SPECS = (
    ("series", "dota", "series", "scraped_at", "series_id"),
    ("state", "dota", "scraper_state", "updated_at", None),
    ("pp_snapshots", "dota", "prop_line_snapshots", "observed_at", None),
)
SMALL_TABLES = {("public", "upcoming_matches"), ("public", "scraper_state"), ("dota", "scraper_state")}


def _lead_cols(indexdefs):
    """{leading column of each btree index}. 'CREATE INDEX x ON s.t USING btree (col DESC, ...)' -> 'col'."""
    import re
    out = set()
    for d in indexdefs:
        m = re.search(r"USING\s+btree\s*\(\s*\"?([A-Za-z_][A-Za-z0-9_]*)", d or "")
        if m:
            out.add(m.group(1))
    return out


def _iso_any(v):
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _read_specs(con, specs):
    out = {}
    with con.cursor() as cur:
        cur.execute(f"SET statement_timeout = {WM_TIMEOUT_MS}")
        by_schema = {}
        for _, schema, table, _, _ in specs:
            by_schema.setdefault(schema, []).append(table)
        idx = {}
        for schema, tables in by_schema.items():
            cur.execute("SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = %s AND tablename = ANY(%s)", (schema, tables))
            for t, d in cur.fetchall() or []:
                idx.setdefault(t, []).append(d)
        for name, schema, table, col, key in specs:
            q = f"{schema}.{table}" if schema != "public" else table
            try:
                if schema != "public":
                    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"{schema}.{table}",))
                    if not (cur.fetchone() or [False])[0]:
                        out[name] = {"observable": False, "reason": f"{q} does not exist"}
                        continue
                if col == "updated_at" and schema != "public":
                    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
                                (schema, table))
                    if col not in {r[0] for r in cur.fetchall() or []}:
                        out[name] = {"observable": False, "reason": f"{q} has no {col} column"}
                        continue
                lead = _lead_cols(idx.get(table, []))
                if col in lead or (schema, table) in SMALL_TABLES:
                    # The other state keys are written by migrations or fallback
                    # listings. Neither is evidence that player roles were updated.
                    where = " WHERE key = 'roles_refreshed_at'" if (schema, table) == ("public", "scraper_state") else ""
                    cur.execute(f"SELECT max({col}) FROM {q}{where}")
                    out[name] = {"at": _iso_any((cur.fetchone() or [None])[0]), "bounded_by": col if col in lead else "small table"}
                elif key and key in lead:
                    cur.execute(f"SELECT max({col}) FROM (SELECT {col} FROM {q} ORDER BY {key} DESC LIMIT {WM_BOUND_ROWS}) t")
                    out[name] = {"at": _iso_any((cur.fetchone() or [None])[0]), "bounded_by": key}
                else:
                    out[name] = {"observable": False, "reason": f"no index on {q}.{col}" + (f" or {key}" if key else "")
                                 + " (a full scan is never run for a health check)"}
            except Exception as e:                     # this watermark only; the others are still read
                out[name] = {"error": _err(e)}
                try:
                    if not getattr(con, "autocommit", True):
                        con.rollback()
                except Exception:
                    pass
    return out


# The map-stats page can stay shut while match pages still open (since Dec 21, 2026).
# So: played maps whose match page has been on file for more than a day and which still have no headshot count. A day without matches
# leaves nothing waiting. Measured Dec 24, 2026: over the 3,000 maps from Oct 29 to Dec 21 not one waited a day (99% came within 7 minutes).
# Match IDs are not in the order of play, hence the 2,000 rows. Check every recorded player on each map.
HS_FLAG = "SCOUT_WATCH_HEADSHOTS"
HS_WAIT_H = 24
HS_LOOK, HS_WRONG = 3, 10
HS_ROWS = 2000
HS_SQL = f"""SELECT count(*), min(t.seen) FROM (
  SELECT mm.matchid, mm.mapid, mm.number, mm.mapstatsid,
         COALESCE(rp.earliest_known_at, rp.fetched_at, sq.found_at, mo.date::timestamptz) AS seen
  FROM match_maps mm JOIN match_overview mo ON mo.matchid=mm.matchid
  LEFT JOIN raw_pages rp ON rp.matchid = mm.matchid
  LEFT JOIN scrape_queue sq ON sq.matchid = mm.matchid
  WHERE mm.mapstatsid IS NOT NULL OR mo.source='cito' ORDER BY mm.matchid DESC LIMIT {HS_ROWS}) t
WHERE t.seen < now() - interval '{HS_WAIT_H} hours'
  AND NOT (SELECT count(*) > 0 AND bool_and(
             CASE WHEN h.playerid IS NOT NULL THEN h.k=ps.k AND h.hs BETWEEN 0 AND ps.k
                  ELSE f.hs IS NOT NULL END IS TRUE)
           FROM player_stats ps
           LEFT JOIN map_headshots h ON h.mapstatsid=t.mapstatsid AND h.matchid=t.matchid AND h.playerid=ps.playerid
           LEFT JOIN feed_map_hs f ON f.matchid=t.matchid AND f.mapid=t.mapid AND f.number=t.number
             AND f.playerid=ps.playerid AND f.teamid=ps.teamid AND f.k=ps.k AND f.hs BETWEEN 0 AND ps.k
           WHERE ps.matchid=t.matchid AND ps.mapid=t.mapid AND ps.sideid=0)"""


def headshots_on(env=None):
    return ((os.environ if env is None else env).get(HS_FLAG) or "1").strip().lower() not in _OFF


def _read_headshots(con):
    try:
        with con.cursor() as cur:
            cur.execute(f"SET statement_timeout = {WM_TIMEOUT_MS}")
            cur.execute(HS_SQL)
            n, since = cur.fetchone()
        return {"waiting": int(n), "since": _iso_any(since)}
    except Exception as e:
        try:
            if not getattr(con, "autocommit", True):
                con.rollback()
        except Exception:
            pass
        return {"error": _err(e)}


def read_hltv_watermarks(con):
    out = _read_specs(con, HLTV_SPECS)
    if headshots_on():
        out["headshots"] = _read_headshots(con)
    return out


def headshots_check(got, on=True):
    """got: {"waiting", "since"} | {"error"} | None (the database was not read)."""
    src = "Maps with missing or conflicting headshot counts"
    if not on or not headshots_on():
        return dict(state="ok", enabled=False, source=src)
    if not got or got.get("error"):
        return dict(state="warn", error=(got or {}).get("error") or "not read", source=src)
    n = got["waiting"]
    return dict(state="warn" if n >= HS_LOOK else "ok", waiting=n, waiting_since=got.get("since"), after_h=HS_WAIT_H, look=HS_LOOK, wrong=HS_WRONG,
                source=src)


def read_dota_watermarks(con):
    return _read_specs(con, DOTA_SPECS)


def _hltv_configured():
    import hltv
    return bool(hltv.dsn())


def _hltv_con():
    import hltv                                         # the pooled read-only connection (breaker respected, never tripped
    return hltv._connect()                              # by a statement timeout); its statement timeout is reset on return


def _dota_con():
    import hltv
    import psycopg2                                     # as dota_history.board: its own short read-only session
    con = psycopg2.connect(os.environ.get("DOTA_READ_DSN") or hltv.dsn(), connect_timeout=5)
    con.set_session(readonly=True, autocommit=True)
    return con


def collector_watermarks(now_ts, hltv_con=None, dota_con=None, hltv_on=True, dota_on=True):
    """{'hltv': {name: {...}}, 'dota': {...}} cached WM_TTL. A failed read keeps the last values (their own times) + the error."""
    if _WM["val"] is not None and now_ts - _WM["at"] < WM_TTL:
        return _WM["val"]
    prev = _WM["val"] or {}
    val = {}
    for side, on, opener, reader in (("hltv", hltv_on, hltv_con or _hltv_con, read_hltv_watermarks),
                                     ("dota", dota_on, dota_con or _dota_con, read_dota_watermarks)):
        if not on:
            continue
        t0 = time.time()
        try:
            con = opener()
            try:
                got = reader(con)
            finally:
                con.close()
            err = None
        except Exception as e:
            got, err = {}, _err(e)
        old = prev.get(side) or {}
        for name, _, _, _, _ in (HLTV_SPECS if side == "hltv" else DOTA_SPECS):
            g = got.get(name) or ({"error": err} if err else None)
            if g is None:
                continue
            if g.get("error") and (old.get(name) or {}).get("at"):          # keep the last good time, never a refreshed one
                g = dict(g, at=old[name]["at"], kept_from=old[name].get("kept_from") or old.get("read_at"))
            got[name] = g
        got["read_at"] = datetime.fromtimestamp(now_ts, timezone.utc).isoformat(timespec="seconds")
        got["took_ms"] = round((time.time() - t0) * 1000)
        val[side] = got
    _WM.update(at=now_ts, val=val)
    return val


def collector_checks(wm, now_ts, started, hltv_on=True, dota_on=True):
    """The external collectors' watermark checks (warn only). wm: collector_watermarks()."""
    out = {}
    for side, on, specs in (("hltv", hltv_on, HLTV_SPECS), ("dota", dota_on, DOTA_SPECS)):
        got = (wm or {}).get(side) or {}
        for name, schema, table, col, _ in specs:
            key = f"{side}_collector_{name}"
            w = got.get(name) or ({"error": got["error"]} if got.get("error") else {})
            src = f"{schema}.{table}.{col}"
            if key == "hltv_collector_state":
                src += " (roles_refreshed_at)"
            if not on:
                out[key] = dict(state="ok", enabled=False, source=src)
                continue
            if w.get("observable") is False:
                out[key] = dict(state="ok", enabled=True, observable=False, reason=w.get("reason"), source=src)
                continue
            c = limit_check(key, w.get("at"), now_ts, started=started, source=src, bounded_by=w.get("bounded_by"),
                            read_at=got.get("read_at"))
            if c["state"] == "fail":                     # warn only: a missing watermark is unknown, not an outage proven here
                c.update(state="warn", would_be="fail")
            if w.get("error"):
                c.update(error=w["error"], kept_from=w.get("kept_from"))
                if c["state"] == "ok" and not c.get("starting"):
                    c["state"] = "warn"                  # an unreadable watermark is an unknown state, never ok
            out[key] = c
    return out


# ----------------------------------------------------------------------------------------------------------- wiring

def collect(srv, now):
    """All the freshness checks for server.ops_checks (srv: the server module)."""
    now_ts = now.timestamp()
    started = srv.STATS.get("since")
    env = os.environ
    out = {}

    def cs2():
        import learning
        import letter_containment as lc
        import matchid
        learning_on = env.get("LEARNING", "1") != "0"
        try:
            last = learning_last_cycle_at(learning.DB_PATH) if learning_on else None
            lerr = None
        except (OSError, ValueError, sqlite3.Error) as e:
            last, lerr = None, _err(e)
        job = {"ok_at": dict(lc._JOB.get("ok_at") or {}), "errors": lc._JOB.get("errors"), "runs": lc._JOB.get("runs"),
               "sports": list(lc.SPORTS)}
        res = cs2_checks(srv.PRELOAD, srv.PRELOAD_STATUS, learning_on, last, job, matchid.status(), now_ts, started,
                         letters_on=lc.enabled())
        if lerr:
            res["cs2_learning"] = dict(res["cs2_learning"], state=worst(res["cs2_learning"]["state"], "warn"), error=lerr)
        if learning_on:
            res["cs2_learning"]["last_error"] = bool(learning.STATE.get("last_error"))
        return res
    _guard(out, "cs2_freshness", cs2)

    def lol():
        if env.get("LOL_DATA", "1") == "0":
            return lol_checks({}, srv.LOL_SUP, now_ts, env, started)
        try:
            status = read_json(Path(srv.LOL_CENTER) / "status.json")
        except (OSError, ValueError) as e:
            status = e
        return lol_checks(status, srv.LOL_SUP, now_ts, env, started)
    _guard(out, "lol_freshness", lol)

    def dota():
        import dota_pp_direct
        import dota_underdog
        job_on = env.get("SCOUT_DOTA_FORECAST_JOB") == "1"
        admin = None
        if job_on:
            try:
                admin = __import__("dota_forecast_worker").admin_status()
            except Exception as e:
                admin = e
        pp_on = env.get("SCOUT_DOTA_ENABLED") == "1" and dota_pp_direct.enabled()
        return dota_checks(job_on, admin, pp_on, dota_pp_direct.status() if pp_on else {}, dota_underdog.enabled(),
                           now_ts, started)
    _guard(out, "dota_freshness", dota)

    def ws():
        import workspace_api
        return workspace_settle_check(workspace_api._ST.get("store"), now_ts)
    _guard(out, "workspace_settle", ws)

    def collectors():
        hltv_on = _hltv_configured()
        dota_on = hltv_on and (env.get("SCOUT_DOTA_ENABLED") == "1" or env.get("SCOUT_DOTA_FORECAST_JOB") == "1")
        wm = collector_watermarks(now_ts, hltv_on=hltv_on, dota_on=dota_on)
        return {**collector_checks(wm, now_ts, started, hltv_on=hltv_on, dota_on=dota_on),
                "hltv_headshots": headshots_check((wm.get("hltv") or {}).get("headshots"), hltv_on)}
    _guard(out, "collector_watermarks", collectors)
    return out
