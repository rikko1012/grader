"""fr-1: the shared kit of the prospective SHADOW recorders nmr-1 (NBA, sports/model/nmr1.py) and rvs-2 (NFL,
sports/model/rvs2.py), and the kickoff / settlement step for every sealed forward cohort (rvs-1, rvs-2, nmr-1).

It follows rvs-1 (sports/model/rvs1.py, REGISTER A16) field for field and never edits or writes an rvs-1 table:
  issued        the wall clock when both frozen predictions of the batch are ready (never backdated)
  start         the scheduled start read when the row is made; immutable afterwards (the row is never rewritten)
  known         the newest input time of the row (offer first seen, newest public box, newest availability row,
                game line); a row whose `known` or `baseline_at` is after `issued` is not written (future_input)
  baseline      the stored sm-1 forecast's MODEL mean, baseline_at / baseline_forecast_id / version from that stored
                record (version = its artifact_version, never relabelled here)
  raw_*         raw research probabilities only (raw_baseline_over / raw_candidate_over, push mass apart). The recorder
                has no verified as-shown chance, so it never writes baseline_over / candidate_over, display_at or
                display_receipt. raw_pc1_over is the model-only printed-chance calibration (pc-1) of the SAME sm-1
                chance, recomputed here; cal_mi_on says whether the board blends the book chance into the displayed
                chance of that stat (cal-mi-1). The chance members actually saw is joined at settlement from shown.db
                by baseline_forecast_id (read-only) and kept beside the result, never beside the candidate.
  missing       an abstention: candidate null + the reason. Never a made-up value.
  seal          one batch per recorder market call: sha256 of {"registered", "sealed", "forecasts"} (contract digest);
                one log line with the batch, digest and row count - no player, no event.
Append-only: UPDATE / DELETE on <prefix>_rows / _seals / _detail and on fwd_results abort by trigger.

Protocol. A cohort's market is REGISTERED only when its entry in the recorder's PROTOCOLS constant carries a protocol
hash and a registration time. Until then rows are still recorded and sealed locally with protocol "UNREGISTERED" and
registration null (the review contract accepts any non-empty protocol string, so the refusal lives here):
export(..., for_review=True) raises ProtocolUnregistered for such a market and never returns a batch whose rows are
UNREGISTERED or were issued before the registration. Rows recorded before a registration are DEVELOPMENT rows: they can
never join a review cohort (the contract needs registration <= issued).

Bounds (the forward job has 900 s and an 850 MB reservation): rows per market call MAX_ROWS_PER_RUN, total rows and
bytes per cohort (SPORTS_<P>_MAX_ROWS / _MAX_MB; over it nothing is written, counted cap_skipped), a 2 s lock wait on
shadow.db, the components + PMF of a forecast stored ONCE per distinct content (<prefix>_detail) and not per offer row,
one indexed probe per unchanged offer. Settlement: a pending queue with an index on the start, at most SETTLE_EVENTS
events and SETTLE_ROWS rows per run inside SETTLE_S seconds; every store read is an indexed identity lookup.

Kickoff / settlement (settle()). For queued rows whose scheduled start has passed it reads the game data the service
already stores (sports.store: ESPN event revisions and final box stat observations, each with its own observed_at):
  actual start  ESPN publishes no kickoff / tip time in the stored records, and the schedule is never used as one. What
                IS verified is a bracket: `not_started_seen_at` = the newest sighting (last_seen_at) of a stored event
                revision with status scheduled, and `first_live_observed_at` = the first observed revision in progress
                or final - each with its store record id. actual_start.value stays null.
  timing        timing_unresolved = False only when not_started_seen_at >= the batch's `sealed` and >= the row's
                `issued` (we saw the game NOT started after the seal). Otherwise True, with the reason.
  result        status played (every box part final, participation played; actual = their sum; available = the newest
                first-observed time of those records), void (did not play / inactive, or the game postponed /
                cancelled), else retry regularly and move to daily follow-up after GIVE_UP_DAYS.
Results go to fwd_results (append-only, one row per sealed row); the forecast rows are never touched.

    python -m sports.model.fwdrec status
    python -m sports.model.fwdrec export --cohort nmr1|rvs2 --since ISO [--for-review]
    python -m sports.model.fwdrec results --cohort rvs1|rvs2|nmr1 --since ISO [--include-unresolved]
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from .. import config, research_recorders
from . import trial_queue
from forecast_feedback import recheck_results

# Only the forecast runner supplies this optional annotation factory for a single pass.
_price_writer = ContextVar("forecast_price_writer", default=None)

VERSION = "fr-1"
UNREGISTERED = "UNREGISTERED"
TARGETS = ("prizepicks", "underdog")
PERIOD = "full_game"
IDENTITY = ("sport", "event", "player", "stat", "period", "platform", "offer", "revision")
REPORT_MAX_AGE_H = 24
MAX_ROWS_PER_RUN = 3000         # rows per recorder market call
MAX_ROWS = 400000               # stored rows per cohort
MAX_MB = 400                    # counted payload megabytes per cohort (row + detail JSON)
BUSY_S = 2.0
SETTLE_EVENTS, SETTLE_ROWS, SETTLE_S, GIVE_UP_DAYS, RVS1_INGEST = 60, 1500, 20.0, 10, 2000
_ON = {"1", "true", "yes", "on"}
_STATUS = {"out": "out", "injured reserve": "injured_reserve", "suspension": "suspended", "suspended": "suspended"}
COHORTS = {"rvs1": "nfl", "rvs2": "nfl", "nmr1": "nba", "n8r1": "nba"}


class ProtocolUnregistered(RuntimeError):
    pass


def _quote(o):
    """The exact quote of one offer revision: every side with its availability and price, the variant, and the flags
    that keep nonstandard and one-sided offers apart. Read only when the row is built (never by a candidate)."""
    sides = []
    for q in getattr(o, "sides", None) or ():
        sides.append({"side": q.side, "offered": bool(q.offered), "price": getattr(q, "price", None),
                      "price_format": getattr(q, "price_format", None), "multiplier": getattr(q, "multiplier", None)})
    offered = sorted(x["side"] for x in sides if x["offered"])
    variant, promo = getattr(o, "variant", None), bool(getattr(o, "promotional", False))
    flags = []
    # The native Underdog adapter calls a regular quote "balanced".
    ordinary = variant == "standard" or (o.platform == "underdog" and variant == "balanced")
    if not ordinary or promo:
        flags.append("nonstandard_offer")
    if offered != ["over", "under"]:
        flags.append("one_sided_offer")
    return {"quote": {"line": float(o.line), "sides": sides, "source_stat": getattr(o, "source_stat", None),
                      "source_updated_at": getattr(o, "source_updated_at", None)},
            "sides_offered": offered, "variant": variant, "promotional": promo, "_offer_flags": flags}


def _offer_meta(scon, rid):
    """The stored offer revision's number and first observation time. One primary-key read of the two columns (the
    forward job's own guard already read the full bookkeeping row once; this never repeats that read); an archived
    row falls back to store.row_meta."""
    try:
        r = scon.execute("SELECT revision, observed_at FROM records WHERE record_id = ?", (rid,)).fetchone()
        if r is not None:
            return {"revision": r[0], "observed_at": r[1]}
    except Exception:                                   # noqa: BLE001 - fall back to the store's reader
        pass
    from .. import store
    return store.row_meta(scon, rid) or {}


def environment():
    """'production' only on the deployed service (Render sets RENDER_SERVICE_ID); anything else is a non-production
    row, flagged `non_production`, so a workstation or CI row can never be read as forward evidence."""
    return "production" if os.environ.get("RENDER_SERVICE_ID") else "non_production"


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=float).encode("utf-8")).hexdigest()


def digest(obj):
    """The forward review contract's digest: sha256 of the JSON with sort_keys, separators (',', ':'), no NaN."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s):
    t = _dt(s)
    return t.timestamp() if t else None


def raw_event(event_id):
    s = str(event_id or "").rsplit(":", 1)[-1]
    return s if s.isdigit() else None


def _dec(po, pu):
    d = po + pu
    return float(po / d) if d > 0 else None


def _path(path=None):
    return Path(path) if path else config.DATA_DIR / "model" / "shadow.db"


def _env_int(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


# ------------------------------------------------------------------------------------------- pregame availability
def report_read_at(ncon, league, at):
    """The newest league-report read known at `at`: the newest archived change or the newest unchanged sighting."""
    a = ncon.execute("SELECT MAX(observed_at) FROM news WHERE sport = 'sports' AND event = '' AND observed_at <= ? AND "
                     "kind = 'injury' AND scope = ?", (at, f"league:{league}")).fetchone()[0]
    b = ncon.execute("SELECT MAX(last_seen_at) FROM current WHERE sport = 'sports' AND kind = 'injury' AND "
                     "scope = ? AND last_seen_at <= ?", (f"league:{league}", at)).fetchone()[0]
    return max([x for x in (a, b) if x], default=None)


def read_availability(ncon, league, at, event_id, start_utc, espn_ids, read_at=False):
    """Point-in-time availability from the pgn-1 archive (rvs1.read_availability for any league): ONLY rows with
    observed_at <= at. -> {"state": "known" | "unknown", "why", "report_read_at", "players": {espn id: {...}},
    "newest_observed", "lineup_flags"}. players[..]["out"] is the availability.ruling code (the definite-Out bar of the
    live hold: Questionable / Doubtful / a bare Out never count) or None; ["lineup"] the game-day flags of THIS game
    (starter / active / did_not_play) when archived for this scheduled start."""
    from .. import availability
    res = {"state": "unknown", "why": "archive_unavailable", "report_read_at": None, "players": {},
           "newest_observed": None, "lineup_flags": False}
    if ncon is None:
        return res
    raw = raw_event(event_id)
    if read_at is False:
        read_at = report_read_at(ncon, league, at)
    res["report_read_at"] = read_at
    t_at = _dt(at)
    fresh = bool(read_at and _dt(read_at) is not None and _dt(read_at) >= t_at - timedelta(hours=REPORT_MAX_AGE_H))
    subs = {f"{league}:player:espn:{e}": e for e in espn_ids if e}
    latest, since = {}, {}
    ids = sorted(subs)

    def rec_of(pj):
        return SimpleNamespace(present="yes", status=_STATUS.get(str(pj.get("status") or "").strip().lower(), "other"),
                               as_of=pj.get("espn_date"))
    for k in range(0, len(ids), 200):
        part = ids[k:k + 200]
        for r in ncon.execute(
                "SELECT id, subject, kind, scope, event, observed_at, start_at, payload FROM news WHERE sport = 'sports' "
                f"AND subject IN ({','.join('?' * len(part))}) AND observed_at <= ? AND kind IN ('injury', 'lineup') "
                "ORDER BY observed_at, id", part + [at]):
            if r[2] == "injury" and (r[3] != f"league:{league}" or r[4]):
                continue
            if r[2] == "lineup" and (raw is None or str(r[4]) != raw or r[3] != f"event:{league}:{raw}"):
                continue
            latest[(r[1], r[2])] = r
            if r[2] == "injury":
                try:
                    pj = json.loads(r[7])
                except ValueError:
                    pj = None
                ok = (isinstance(pj, dict) and not pj.get("absent")
                      and availability.ruling(rec_of(pj), pj, start_utc) is not None)
                since[r[1]] = (since.get(r[1]) or r[5]) if ok else None
    newest, mismatch = read_at, False
    for sub, eid in subs.items():
        inj, lu = latest.get((sub, "injury")), latest.get((sub, "lineup"))
        p_inj = p_lu = None
        if inj is not None:
            try:
                p_inj = json.loads(inj[7])
            except ValueError:
                p_inj = None
            if not isinstance(p_inj, dict) or p_inj.get("absent"):
                p_inj = None
        if lu is not None:
            try:
                p_lu = json.loads(lu[7])
            except ValueError:
                p_lu = None
            if not isinstance(p_lu, dict) or p_lu.get("absent"):
                p_lu = None
            elif _dt(lu[6]) is None or _dt(lu[6]) != _dt(start_utc):
                p_lu, mismatch = None, True
        code = availability.ruling(rec_of(p_inj) if p_inj else None, p_inj, start_utc, p_lu)
        by = (lu if code == "av_inactive" else inj) if code else None
        info = {"out": code, "listed": p_inj is not None, "status": (p_inj or {}).get("status"),
                "fantasy_status": (p_inj or {}).get("fantasy_status"), "return_date": (p_inj or {}).get("return_date"),
                "injury_observed_at": inj[5] if p_inj else None, "lineup_observed_at": lu[5] if p_lu else None,
                "lineup_row": lu[0] if p_lu else None,
                "lineup": {k: p_lu.get(k) for k in ("active", "starter", "did_not_play")} if p_lu else None,
                "out_observed_at": by[5] if by is not None else None,
                "out_since": (since.get(sub) if code and code != "av_inactive" else (by[5] if by is not None else None)),
                "out_source": {"archive_row": by[0], "kind": by[2], "scope": by[3]} if by is not None else None}
        res["players"][eid] = info
        for x in (info["injury_observed_at"], info["lineup_observed_at"]):
            if x and (newest is None or x > newest):
                newest = x
        res["lineup_flags"] = res["lineup_flags"] or p_lu is not None
    res["newest_observed"] = newest
    if mismatch:
        res["lineup_schedule_mismatch"] = True
    if fresh or res["lineup_flags"]:
        res["state"], res["why"] = "known", ("fresh_league_report" if fresh else "game_day_lineup_flags")
    else:
        res["why"] = "no_report_read" if not read_at else "report_stale"
    return res


def news_con():
    from .. import availability
    try:
        return availability._news_con()
    except Exception:                                   # noqa: BLE001 - an unreadable archive = unknown
        return None


# ---------------------------------------------------------------------------------------------------------- storage
def schema(p):
    ao = "".join(
        f"CREATE TRIGGER IF NOT EXISTS {p}_{t}_no_{w} BEFORE {w.upper()} ON {p}_{t} "
        f"BEGIN SELECT RAISE(ABORT, '{p} {t} are append-only'); END;\n"
        for t in ("rows", "seals", "detail") for w in ("update", "delete"))
    return f"""
CREATE TABLE IF NOT EXISTS {p}_rows (row_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, seq INTEGER NOT NULL,
  offer_record_id TEXT, event TEXT, player TEXT, stat TEXT, platform TEXT, line REAL, issued TEXT, start TEXT,
  candidate REAL, missing TEXT, row_json TEXT NOT NULL, detail_sha TEXT, content_sha TEXT);
CREATE INDEX IF NOT EXISTS {p}_rows_batch ON {p}_rows (batch_id, seq);
CREATE TABLE IF NOT EXISTS {p}_detail (detail_sha TEXT PRIMARY KEY, detail_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS {p}_seals (batch_id TEXT PRIMARY KEY, protocol TEXT, registered TEXT, sealed TEXT NOT NULL,
  digest TEXT NOT NULL, n INTEGER NOT NULL, forecast_at TEXT, stat TEXT, version TEXT, candidate_version TEXT);
CREATE INDEX IF NOT EXISTS {p}_seals_sealed ON {p}_seals (sealed);
CREATE TABLE IF NOT EXISTS {p}_last (offer_record_id TEXT PRIMARY KEY, content_sha TEXT NOT NULL, row_id TEXT);
CREATE TABLE IF NOT EXISTS {p}_meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL);
{ao}""" + SETTLE_SCHEMA


SETTLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS fwd_pending (cohort TEXT NOT NULL, row_id TEXT NOT NULL, event TEXT NOT NULL,
  start TEXT NOT NULL, PRIMARY KEY (cohort, row_id));
CREATE INDEX IF NOT EXISTS fwd_pending_start ON fwd_pending (start, event);
CREATE TABLE IF NOT EXISTS fwd_results (cohort TEXT NOT NULL, row_id TEXT NOT NULL, event TEXT, stat TEXT,
  settled_at TEXT NOT NULL, status TEXT NOT NULL, timing_unresolved INTEGER NOT NULL, result_json TEXT NOT NULL,
  PRIMARY KEY (cohort, row_id));
CREATE INDEX IF NOT EXISTS fwd_results_settled ON fwd_results (cohort, settled_at);
CREATE TABLE IF NOT EXISTS fwd_cursor (k TEXT PRIMARY KEY, v INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS fwd_results_no_update BEFORE UPDATE ON fwd_results
  BEGIN SELECT RAISE(ABORT, 'forward results are append-only'); END;
CREATE TRIGGER IF NOT EXISTS fwd_results_no_delete BEFORE DELETE ON fwd_results
  BEGIN SELECT RAISE(ABORT, 'forward results are append-only'); END;
""" + trial_queue.SCHEMA + recheck_results.SCHEMA


def db(prefix=None, path=None):
    import sqlite3
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=BUSY_S, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(schema(prefix) if prefix else SETTLE_SCHEMA)
    return con


def _ro(path=None):
    import sqlite3
    p = _path(path)
    if not p.exists():
        return None
    return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def _has(con, table):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone())


def _stable(x):
    """Detail content without the times of the newest UNCHANGED report read (else every run would store it again)."""
    if isinstance(x, dict):
        return {k: _stable(v) for k, v in x.items() if k != "report_read_at"}
    if isinstance(x, (list, tuple)):
        return [_stable(v) for v in x]
    return x


def _forecast_content(row):
    """Only IDs and refresh clocks are disposable. The original published
    receipt stays sealed, including its original id, price facts and time.
    Any different model, probability, price, evidence or hold remains distinct.
    """
    ignored = {"issued", "known", "input_cutoff", "forecast_at", "baseline_at",
               "baseline_forecast_id", "first_observation", "rivals", "line_feedback", "line_feedback_error",
               "count_continuity", "count_continuity_error", "receiving_volume", "receiving_volume_error",
               "qb_workload", "qb_workload_error", "count_distribution", "count_distribution_error",
               "price_law", "price_law_error", "price_law_exclusion", "p1_reference", "offer_response", "offer_response_error"}
    return "v2:" + _sha({k:v for k,v in row.items() if k not in ignored})[:32]


def _offer_diagnostic(row, obj, baseline, counters):
    if row.get("environment") != "production" or row.get("first_observation") is not True:
        return row
    try:
        from forecast_feedback import offer_response
        estimate = offer_response.predict(row, obj, baseline)
        if estimate is not None:
            json.dumps(estimate, allow_nan=False)
            counters["offer_response"] = counters.get("offer_response", 0) + 1
            return dict(row, offer_response=estimate)
    except Exception as exc:
        counters["offer_response_errors"] = counters.get("offer_response_errors", 0) + 1
        return dict(row, offer_response_error=type(exc).__name__[:45])
    return row


def _count_diagnostic(row, counters):
    """First-receipt research only. Sealed with the quote, outside the refresh key."""
    if (row.get("environment") != "production"
            or os.environ.get("SPORTS_COUNT_CONTINUITY", "1").strip().lower() not in _ON):
        return row
    try:
        from forecast_feedback import opportunity
        if not opportunity.on(row["sport"]):
            return row
        from . import count_continuity
        annotation = count_continuity.predict(row)
        if annotation is None:
            return row
        json.dumps(annotation, allow_nan=False)
        return dict(row, count_continuity=annotation)
    except Exception as exc:  # the primary recorder keeps working and exposes a bounded failure count
        counters["count_continuity_errors"] = counters.get("count_continuity_errors", 0) + 1
        return dict(row, count_continuity_error=type(exc).__name__[:45])


def _same_receipt(con, prefix, last, content):
    if last is None:
        return False
    if last[0].startswith("v2:"):
        return last[0] == content
    # A pre-upgrade comparison must retain its original hash and integrity.
    existing = con.execute(f"SELECT row_json FROM {prefix}_rows WHERE row_id=?", (last[1],)).fetchone()
    return bool(existing and _forecast_content(json.loads(existing[0])) == content)


def _receiving_candidate(recorder, urow, event, volume):
    """One optional trial per NFL pass. Freeze player distributions before reading lines."""
    try:
        from . import receiving_volume as rv
        if not rv.enabled(recorder.forecast_at):
            return volume
        if not hasattr(recorder, "_receiving"):
            try:
                recorder._receiving = rv.Trial(recorder.hcon, recorder.forecast_at, recorder.art)
            except rv.Missing as exc:
                recorder._receiving = str(exc)
            except Exception as exc:
                recorder._receiving = "setup:" + type(exc).__name__[:45]
        trial = recorder._receiving
        value = trial if isinstance(trial, str) else trial.predict(urow, event, volume)
        return dict(volume, _receiving=value)
    except Exception as exc:
        return dict(volume, _receiving="projection:" + type(exc).__name__[:45])


def _receiving_diagnostic(row, projection, base, offer, counters):
    try:
        from . import receiving_volume as rv
        value = rv.annotate(row, projection, base, offer)
        if value is None:
            return row
        json.dumps(value, allow_nan=False)
        return dict(row, receiving_volume=value)
    except Exception as exc:
        counters["receiving_volume_errors"] = counters.get("receiving_volume_errors", 0) + 1
        return dict(row, receiving_volume_error=type(exc).__name__[:45])


class Recorder:
    """Base of the nmr-1 / rvs-2 recorders: one per forecast_league call; market() after sm-1 wrote (and committed) a
    market. A subclass sets PREFIX / VERSION / SPORT / MARKETS / PROTOCOLS / ENV and implements _prepare() (once per
    run: boxes, the one report read) and _candidate(market, urow, start, event_id) -> the forecast dict
    {"ok", "reason" | "mean", "pmf", "lo", "model_mean", "components", "flags", "box_known_at",
    "availability_observed_at", "line_at"}. _candidate never receives the offer: the prop line and every market quote are
    read only in _row, after every candidate of the call is frozen. Never raises; writes only <PREFIX>_* and fwd_pending."""

    PREFIX = VERSION = SPORT = ENV = None
    MARKETS = ()
    PROTOCOLS = {}          # market -> {"id": str, "hash": str | None, "registration": iso | None}

    @classmethod
    def enabled(cls):
        default = research_recorders.default() if cls.ENV in research_recorders.FWDREC_ENVS else "1"
        return os.environ.get(cls.ENV, default).strip().lower() in _ON

    @classmethod
    def protocol(cls, market):
        """(protocol string written on the row, registration | None). UNREGISTERED until the constant has both."""
        p = cls.PROTOCOLS.get(market) or cls.PROTOCOLS.get("*") or {}
        if p.get("hash") and p.get("registration"):
            return str(p["hash"]), str(p["registration"])
        return UNREGISTERED, None

    @classmethod
    def protocol_id(cls, market):
        return (cls.PROTOCOLS.get(market) or cls.PROTOCOLS.get("*") or {}).get("id")

    def __init__(self, scon, hcon, forecast_at, path=None, art=None, log=None):
        self.scon, self.hcon, self.forecast_at, self.log, self.art = scon, hcon, forecast_at, log, art
        self.c = {"written": 0, "abstained": {}, "unchanged": 0, "not_pregame": 0, "future_input": 0, "errors": 0,
                  "sealed_batches": 0, "cap_skipped": 0, "run_capped": 0, "pre_registration": 0}
        self.error, self.seconds, self.steps, self.con, self._ready = None, 0.0, {}, None, False
        self._cache = {}
        self._line_fit = None
        if self.art:
            t0 = time.time()
            try:
                self.con = db(self.PREFIX, path)
                writer = _price_writer.get()
                if self.PREFIX in ("n8r1", "nop1") and writer is not None:
                    try:
                        self.rivals = writer(self)
                    except Exception as exc:
                        self.c["volume_prices_error"] = type(exc).__name__
                if self.PREFIX in ("nmr1","rvs2") and environment()=="production":
                    try:
                        from forecast_feedback import line_worker
                        self._line_fit = line_worker,line_worker.prepare(_path(path),self.SPORT,_ts(forecast_at))
                    except Exception:
                        self.c["line_fit_deferred"] = 1
            except Exception as e:                       # noqa: BLE001 - a locked / unreadable file: counted, no rows
                self.c["errors"] += 1
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
            self.seconds += time.time() - t0

    _law_inputs = None

    # -- subclass hooks
    def _prepare(self):
        raise NotImplementedError

    def _candidate(self, market, urow, start, event_id):
        raise NotImplementedError

    def _finish(self):
        pass

    def market(self, market, items, events):
        """items: [(offer record id, offer, upcoming row, stored sm-1 record id, the sm-1 Forecast built this run)]."""
        if self.art is None or self.con is None or market not in self.MARKETS or not items:
            return 0
        t0 = time.time()
        try:
            return self._market(market, items, events)
        except Exception as e:                           # noqa: BLE001 - shadow never breaks sm-1
            self.c["errors"] += 1
            self.error = f"{type(e).__name__}: {str(e)[:160]}"
            try:
                self.con.rollback()
            except Exception:                            # noqa: BLE001
                pass
            return 0
        finally:
            self.seconds += time.time() - t0

    def _add(self, k, t):
        self.steps[k] = round(self.steps.get(k, 0.0) + (time.time() - t), 3)

    def _market(self, market, items, events):
        from .. import store
        at = self.forecast_at
        if not self._ready:
            t = time.time()
            self._prepare()
            self._ready = True
            self._add("prepare_s", t)
            if self.PREFIX in ("nmr1", "rvs2") and environment() == "production":
                try:
                    from . import pregame_witness
                    pregame_witness.capture(self, events)
                except Exception:
                    self.c["clock_capture_error"] = 1
        t = time.time()
        if len(items) > MAX_ROWS_PER_RUN:
            self.c["run_capped"] += len(items) - MAX_ROWS_PER_RUN
        todo = []
        for rid, o, urow, sm1_rid, fcx in items[:MAX_ROWS_PER_RUN]:
            if o.platform not in TARGETS:
                continue
            ev = events.get(o.event_id)
            start = ev.start_utc if ev else None
            if not start or _dt(start) is None or _dt(at) >= _dt(start):
                self.c["not_pregame"] += 1
                continue
            gk = (market, urow["game_id"], urow["player_id"])
            if gk not in self._cache:                    # the candidate is frozen here, before any offer is read
                try:
                    res = self._candidate(market, urow, start, o.event_id)
                except Exception as e:                   # noqa: BLE001 - one player never stops the rest
                    self.c["errors"] += 1
                    res = {"ok": False, "reason": f"error:{type(e).__name__}", "components": {}, "flags": []}
                if self.PREFIX == "rvs2" and market == "rec_yds" and environment() == "production":
                    res = _receiving_candidate(self, urow, ev, res)
                if self.PREFIX == "rvs2" and market == "pass_yds" and environment() == "production":
                    try:
                        from . import qb_workload
                        res = qb_workload.prepare(self, urow, ev, res)
                    except Exception as exc:  # noqa: BLE001 - preserve the existing signed control
                        res = dict(res, _qb_error=type(exc).__name__[:45])
                self._cache[gk] = res
            todo.append((rid, o, urow, start, self._cache[gk], sm1_rid, fcx))
        self._add("forecast_s", t)
        t = time.time()
        pending = []
        for rid, o, urow, start, res, sm1_rid, fcx in todo:
            base = store.get(self.scon, sm1_rid) if sm1_rid else None
            base = base if base is not None else fcx
            meta = _offer_meta(self.scon, rid)
            pending.append((rid, o, urow, start, res, base, meta))
        self._add("read_s", t)
        t = time.time()
        n = self._write(market, pending)
        self._add("write_s", t)
        return n

    def _display(self, stat, base):
        """Model-only printed-chance calibration of the stored sm-1 chance (pc-1) + whether cal-mi blends the book into
        the displayed chance of this stat. Neither is a candidate input; None when it cannot be recomputed."""
        out = {"raw_pc1_over": None, "pc1_version": None, "cal_mi_on": None}
        try:
            from . import cal, chance_cal
            ca = chance_cal.adjust(self.SPORT, stat, base.p_over, base.p_under, base.p_push)
            if ca:
                out["raw_pc1_over"], out["pc1_version"] = _dec(ca["po"], ca["pu"]), ca.get("v")
            out["cal_mi_on"] = bool(cal.market_on(self.SPORT, stat))
        except Exception:                                # noqa: BLE001
            pass
        return out

    def _row(self, market, rid, o, urow, start, res, base, meta, issued):
        from . import dists
        known = [meta.get("observed_at"), res.get("box_known_at"), res.get("availability_observed_at"),
                 res.get("line_at")]
        known = max([x for x in known if x], key=lambda s: _dt(s), default=None)
        proto, reg = self.protocol(market)
        row = {"sport": self.SPORT, "event": o.event_id, "player": o.player_id, "stat": market, "period": PERIOD,
               "platform": o.platform, "offer": str(o.offer_id), "revision": str(meta.get("revision")),
               "line": float(o.line), "issued": issued, "start": start, "known": known,
               "forecast_at": self.forecast_at, "baseline": float(base.projection_mean),
               "baseline_at": base.forecast_at, "baseline_forecast_id": base.forecast_id,
               "version": str(base.artifact_version), "candidate_version": f"{self.VERSION}:{self.art['sha']}",
               "protocol": proto, "registration": reg, "protocol_id": self.protocol_id(market),
               "raw_baseline_over": _dec(base.p_over, base.p_under), "raw_baseline_push": float(base.p_push),
               **self._display(market, base),
               "display_at": None, "display_receipt": None, "actual_start": None, "timing_unresolved": True,
               # the registration's "eligible" list: exact quote, side availability, source revision, input cutoff,
               # lock, and the nonstandard / one-sided controls kept apart by flag
               "offer_record_id": rid, "input_cutoff": known, "lock": start, **_quote(o)}
        row["environment"] = environment()             # the registration's non-production control
        row["flags"] = sorted(set(res.get("flags") or []) | set(row.pop("_offer_flags"))
                              | ({"non_production"} if row["environment"] != "production" else set()))
        detail = {"components": res.get("components"), "ds1": [urow["game_id"], urow["player_id"]], "stat": market}
        if res.get("ok") and res.get("point_only"):
            if self.SPORT != "nfl" or market != "rush_yds":
                raise ValueError("unregistered point-only market")
            row.update(candidate=float(res["mean"]), point_only=True)
            detail.update(model_mean=res["model_mean"])
        elif res.get("ok"):
            po, pu, pp = dists.line_probs(res["pmf"], res["lo"], o.line)
            row.update(candidate=float(res["mean"]), raw_candidate_over=_dec(po, pu), raw_candidate_push=float(pp))
            detail.update(pmf_lo=res["lo"], pmf=[round(float(x), 10) for x in res["pmf"]],
                          model_mean=res["model_mean"])
        else:
            row.update(candidate=None, missing=str(res.get("reason") or "unknown"))
        row["components_sha"] = _sha(_stable(detail))[:24]
        return row, detail

    def _over_cap(self, n_new, new_bytes):
        p = self.PREFIX.upper()
        n = self.con.execute(f"SELECT MAX(rowid) FROM {self.PREFIX}_rows").fetchone()[0] or 0
        b = (self.con.execute(f"SELECT v FROM {self.PREFIX}_meta WHERE k = 'bytes'").fetchone() or (0,))[0]
        return (n + n_new > _env_int(f"SPORTS_{p}_MAX_ROWS", MAX_ROWS)
                or b + new_bytes > _env_int(f"SPORTS_{p}_MAX_MB", MAX_MB) * 1_000_000)

    def _write(self, market, pending):
        if not pending:
            return 0
        P = self.PREFIX
        # The optional third comparator can only read a completed board
        # before issuance. It never changes either original prediction.
        p1 = None
        if P == "n8r1" and environment() == "production":
            try:
                from . import nba_p1_receipt
                p1 = nba_p1_receipt.prepare(self, market, pending)
            except Exception:  # noqa: BLE001 - no diagnostic can break the native seal
                self.c["p1_unavailable"] = self.c.get("p1_unavailable", 0) + 1
        issued = _now()                                   # both frozen predictions are ready now: never backdated
        rows = []
        for rid, o, urow, start, res, base, meta in pending:
            if _dt(issued) >= _dt(start):
                self.c["not_pregame"] += 1
                continue
            reg = self.protocol(market)[1]
            if reg and _dt(issued) < _dt(reg):           # never a row issued before its registration
                self.c["pre_registration"] += 1
                continue
            row, detail = self._row(market, rid, o, urow, start, res, base, meta, issued)
            if (not row["known"] or _dt(row["known"]) > _dt(issued) or _dt(row["baseline_at"]) is None
                    or _dt(row["baseline_at"]) > _dt(issued) or not row["revision"] or row["revision"] == "None"):
                self.c["future_input"] += 1
                continue
            content = _forecast_content(row)
            last = self.con.execute(f"SELECT content_sha,row_id FROM {P}_last WHERE offer_record_id = ?", (rid,)).fetchone()
            if _same_receipt(self.con, P, last, content):
                self.c["unchanged"] += 1
                continue
            row["first_observation"] = last is None      # "first pregame observation" per offer and model pair
            if p1 is not None and last is None:
                try:
                    row = p1.attach(row)
                except Exception:  # noqa: BLE001 - retain the entire original pair
                    self.c["p1_error"] = self.c.get("p1_error", 0) + 1
            if last is None and getattr(self, "rivals", None) is not None:
                self.rivals.attach(row, o, base)  # primary pair and update key are already frozen
            if last is None and self._line_fit:
                worker, model = self._line_fit
                row = worker.annotate(model, row)
            if last is None and P in ("nmr1", "rvs2"):
                row = _count_diagnostic(row, self.c)
                row = _offer_diagnostic(row, o, base, self.c)
                if self._law_inputs is not None:
                    try:
                        from forecast_feedback import price_fit
                        row = price_fit.attach(self, row, o, base, res, tuple(detail["ds1"]))
                    except Exception as exc:
                        # A distribution without two measurable tails cannot
                        # support a price. Keep the original receipt and count
                        # the exclusion separately from malformed data.
                        if type(exc) is ValueError and exc.args in (("unresolved tail",), ("degenerate PMF",)):
                            why = "unresolved_tail" if exc.args[0] == "unresolved tail" else "degenerate_mass"
                            row = dict(row, price_law_exclusion=why)
                            self.c["price_law_excluded"] = self.c.get("price_law_excluded", 0) + 1
                        else:
                            row = dict(row, price_law_error=type(exc).__name__[:45])
            if last is None and P == "rvs2" and market == "rec_yds" and "_receiving" in res:
                row = _receiving_diagnostic(row, res["_receiving"], base, o, self.c)
            if last is None and P == "rvs2" and market == "pass_yds":
                try:
                    if "_qb_error" in res:
                        row = dict(row, qb_workload_error=res["_qb_error"])
                    elif "_qb" in res:
                        from . import qb_workload
                        info = qb_workload.annotate(row, res["_qb"], base, o)
                        if info is not None:
                            json.dumps(info, allow_nan=False)
                            row = dict(row, qb_workload=info)
                except Exception as exc:  # noqa: BLE001 - preserve the existing signed control
                    row = dict(row, qb_workload_error=type(exc).__name__[:45])
            rows.append((rid, row, detail, content))
        if not rows:
            return 0
        packed = [(rid, row, json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False),
                   json.dumps(detail, sort_keys=True, separators=(",", ":"), default=float), content)
                  for rid, row, detail, content in rows]
        have = set()
        shas = sorted({r[1]["components_sha"] for r in packed})
        for k in range(0, len(shas), 400):
            part = shas[k:k + 400]
            have.update(x[0] for x in self.con.execute(
                f"SELECT detail_sha FROM {P}_detail WHERE detail_sha IN ({','.join('?' * len(part))})", part))
        new_detail = {}
        for rid, row, rj, dj, content in packed:
            if row["components_sha"] not in have:
                new_detail[row["components_sha"]] = dj
        nbytes = sum(len(r[2]) for r in packed) + sum(len(v) for v in new_detail.values())
        over_cap = self._over_cap(len(packed), nbytes)
        priority_fields = (("p1_reference",) if P == "n8r1" else
                           ("price_law", "price_law_error", "price_law_exclusion",
                            "count_distribution", "count_distribution_error"))
        if over_cap and any(any(k in v[1] for k in priority_fields) for v in packed):
            # The new diagnostics may use spare room, never displace a control.
            for _, row, _, _ in rows:
                for key in priority_fields:
                    row.pop(key, None)
            packed = [(rid, row, json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False), dj, key)
                      for rid, row, _, dj, key in packed]
            nbytes = sum(len(r[2]) for r in packed) + sum(len(v) for v in new_detail.values())
            field = "p1_no_space" if P == "n8r1" else "distribution_no_space"
            self.c[field] = self.c.get(field, 0) + len(packed)
            over_cap = self._over_cap(len(packed), nbytes)
        if over_cap and P == "rvs2" and market == "pass_yds" and any(
                "qb_workload" in r[1] or "qb_workload_error" in r[1] for r in packed):
            # Never crowd an existing research control out of its own storage budget.
            for rid, row, detail, content in rows:
                row.pop("qb_workload", None)
                row.pop("qb_workload_error", None)
            packed = [(rid, row, json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False), dj, key)
                      for rid, row, _, dj, key in packed]
            nbytes = sum(len(r[2]) for r in packed) + sum(len(v) for v in new_detail.values())
            self.c["qb_workload_no_space"] = self.c.get("qb_workload_no_space", 0) + len(packed)
            over_cap = self._over_cap(len(packed), nbytes)
        if over_cap:
            self.c["cap_skipped"] += len(packed)
            return 0
        sealed = _now()
        keep = [r for r in packed if _dt(sealed) < _dt(r[1]["start"])]
        self.c["not_pregame"] += len(packed) - len(keep)
        if not keep:
            return 0
        # Recheck expiries at the batch seal. Keep both the serialized row
        # and the digest consistent if a price expired while the batch ran.
        for index, (rid, row, raw, detail_json, content) in enumerate(keep):
            pricing = row.get("price_law")
            if p1 is not None and "p1_reference" in row and (
                    _ts(sealed) - _ts(row["p1_reference"]["seen"]) > nba_p1_receipt.AGE):
                row.pop("p1_reference")
                self.c["p1_expired"] = self.c.get("p1_expired", 0) + 1
                updated = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
                keep[index] = (rid, row, updated, detail_json, content)
                nbytes += len(updated) - len(raw)
            elif pricing and not price_fit.alive_through(pricing, _ts(sealed), _ts(row["start"])):
                row.pop("price_law")
                row["price_law_error"] = "expired_by_seal"
                updated = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
                keep[index] = (rid, row, updated, detail_json, content)
                nbytes += len(updated) - len(raw)
        proto, reg = self.protocol(market)
        # The wall clock has second precision. A real late change or a
        # same-second A-B-A revision must never reuse a sealed row id.
        previous = self.con.execute(f"SELECT max(rowid) FROM {P}_rows").fetchone()[0] or 0
        batch = _sha([self.VERSION, self.art["sha"], market, self.forecast_at, sealed,
                      previous, [entry[4] for entry in keep]])[:20]
        dg = digest({"registered": reg, "sealed": sealed, "forecasts": [r[1] for r in keep]})
        for sha, dj in new_detail.items():
            self.con.execute(f"INSERT OR IGNORE INTO {P}_detail VALUES (?,?)", (sha, dj))
        for seq, (rid, row, rj, dj, content) in enumerate(keep):
            row_id = _sha([batch, seq, rid])[:24]
            self.con.execute(f"INSERT INTO {P}_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (row_id, batch, seq, rid, row["event"], row["player"], row["stat"], row["platform"],
                              row["line"], row["issued"], row["start"], row["candidate"], row.get("missing"), rj,
                              row["components_sha"], content))
            self.con.execute(f"INSERT OR REPLACE INTO {P}_last VALUES (?,?,?)", (rid, content, row_id))
            self.con.execute("INSERT OR IGNORE INTO fwd_pending VALUES (?,?,?,?)", (P, row_id, row["event"], row["start"]))
            if row["candidate"] is None:
                self.c["abstained"][row["missing"]] = self.c["abstained"].get(row["missing"], 0) + 1
            else:
                self.c["written"] += 1
        self.con.execute(f"INSERT INTO {P}_seals VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (batch, proto, reg, sealed, dg, len(keep), self.forecast_at, market, keep[0][1]["version"],
                          keep[0][1]["candidate_version"]))
        self.con.execute(f"INSERT INTO {P}_meta VALUES ('bytes', ?) ON CONFLICT (k) DO UPDATE SET v = v + excluded.v",
                         (nbytes,))
        self.con.commit()
        self.c["sealed_batches"] += 1
        if self.log is not None:
            try:                                          # one line, no player names or ids: checkable independently
                self.log({f"{P}_seal": batch, "digest": dg, "rows": len(keep), "sealed": sealed, "stat": market,
                          "protocol": proto})
            except Exception:                             # noqa: BLE001
                pass
        return len(keep)

    def _capacity(self):
        p = self.PREFIX
        n = self.con.execute(f"SELECT MAX(rowid) FROM {p}_rows").fetchone()[0] or 0
        used = (self.con.execute(f"SELECT v FROM {p}_meta WHERE k='bytes'").fetchone() or (0,))[0]
        cap = _env_int(f"SPORTS_{p.upper()}_MAX_MB", getattr(self, "MB_DEFAULT", MAX_MB))*1_000_000
        if p == "n8r1":
            cap = min(cap, 64_000_000)
        rows = _env_int(f"SPORTS_{p.upper()}_MAX_ROWS", getattr(self, "ROW_DEFAULT", MAX_ROWS))
        status = "full" if self.c["cap_skipped"] or n>=rows or used>=cap else (
            "near" if n>=.8*rows or used>=.8*cap else "ok")
        return dict(rows=n, tracked_bytes=used, row_cap=rows, byte_cap=cap, state=status)

    def close(self):
        if self.con is not None:
            try:
                self.c["capacity"] = self._capacity()
                if self.c["capacity"]["state"] != "ok" and self.log is not None:
                    self.log({"forward_capacity":self.PREFIX, **self.c["capacity"],
                              "batch_skips": self.c["cap_skipped"]})
            except Exception:
                self.c.setdefault("capacity", {"state":"unknown"})
        try:
            self._finish()
        except Exception:                                 # noqa: BLE001
            pass
        if self.con is not None:
            self.con.close()
        if getattr(self, "rivals", None) is not None:
            self.c["market_rivals"] = dict(self.rivals.stats)
        out = {"model_version": self.VERSION, "artifact": (self.art or {}).get("sha"), "enabled": self.enabled(),
               **self.c, "seconds": round(self.seconds, 3), "steps_s": self.steps,
               "protocols": {m: self.protocol(m)[0] if self.protocol(m)[0] == UNREGISTERED else "registered"
                             for m in self.MARKETS}}
        if self.error:
            out["error"] = self.error
        return out


# ----------------------------------------------------------------------------------------------------------- export
def _cohort_cls(cohort):
    if cohort == "n8r1":
        from . import n8r1
        return n8r1.Recorder
    if cohort == "nmr1":
        from . import nmr1
        return nmr1.Recorder
    if cohort == "rvs2":
        from . import rvs2
        return rvs2.Recorder
    raise ValueError(f"unknown cohort {cohort!r}")


def export(cohort, since, path=None, for_review=False, stat=None):
    """Sealed batches of nmr-1 / rvs-2 with sealed >= since, each with its rows in sealed order and its digest
    (read-only). A reader recomputes digest({"registered", "sealed", "forecasts"}).
    for_review=True is the seal-for-review export: it raises ProtocolUnregistered while any requested market of the
    cohort has no protocol hash in the recorder's PROTOCOLS constant, and returns only batches sealed under exactly the
    registered protocol at or after its registration (development rows never join a review cohort)."""
    cls = _cohort_cls(cohort)
    markets = [stat] if stat else list(cls.MARKETS)
    reg = {m: cls.protocol(m) for m in markets}
    if for_review:
        missing = [m for m in markets if reg[m][0] == UNREGISTERED]
        if missing:
            raise ProtocolUnregistered(
                f"{cls.VERSION}: no registered protocol for {', '.join(missing)} - set the protocol hash and "
                f"registration time in {cls.__module__}.PROTOCOLS (never invented here)")
    out = {"cohort": cohort, "model_version": cls.VERSION, "since": since, "for_review": bool(for_review),
           "protocols": {m: {"protocol": reg[m][0], "registration": reg[m][1],
                             "id": cls.protocol_id(m)} for m in markets}, "batches": []}
    con = _ro(path)
    if con is None:
        return out
    P = cls.PREFIX
    try:
        if not _has(con, f"{P}_seals"):
            return out
        for b, proto, registered, sealed, dg, n, st in con.execute(
                f"SELECT batch_id, protocol, registered, sealed, digest, n, stat FROM {P}_seals WHERE sealed >= ? "
                "ORDER BY sealed, batch_id", (since,)).fetchall():
            if st not in markets:
                continue
            if for_review and (proto != reg[st][0] or registered != reg[st][1] or _dt(sealed) < _dt(reg[st][1])):
                continue
            rows = [json.loads(r[0]) for r in con.execute(f"SELECT row_json FROM {P}_rows WHERE batch_id = ? ORDER BY "
                                                          "seq", (b,))]
            out["batches"].append({"batch": b, "stat": st, "protocol": proto, "registered": registered,
                                   "sealed": sealed, "digest": dg, "count": n, "forecasts": rows})
    finally:
        con.close()
    return out


def status(path=None):
    out = {"kit": VERSION, "cohorts": {}}
    con = _ro(path)
    for cohort in ("nmr1", "rvs2", "n8r1"):
        cls = _cohort_cls(cohort)
        d = {"model_version": cls.VERSION, "enabled": cls.enabled(), "display": "never (shadow only)",
             "serving_switch": "not built", "protocols": {m: cls.protocol(m)[0] for m in cls.MARKETS}, "rows": 0}
        if con is not None and _has(con, f"{cls.PREFIX}_rows"):
            P = cls.PREFIX
            d["rows"] = con.execute(f"SELECT MAX(rowid) FROM {P}_rows").fetchone()[0] or 0
            d["batches"] = con.execute(f"SELECT COUNT(*) FROM {P}_seals").fetchone()[0]
            d["bytes"] = (con.execute(f"SELECT v FROM {P}_meta WHERE k = 'bytes'").fetchone() or (0,))[0]
        out["cohorts"][cohort] = d
    if con is not None:
        if _has(con, "fwd_results"):
            out["results"] = {f"{c}:{s}:{'unresolved' if u else 'timed'}": n for c, s, u, n in con.execute(
                "SELECT cohort, status, timing_unresolved, COUNT(*) FROM fwd_results GROUP BY 1, 2, 3")}
            out["pending"] = con.execute("SELECT COUNT(*) FROM fwd_pending").fetchone()[0]
            if _has(con, "trial_wait"):
                out["late_backlog"] = trial_queue.counts(con)
        con.close()
    return out


# ------------------------------------------------------------------------------------------- kickoff and settlement
def settle_enabled():
    return os.environ.get("SPORTS_FWD_SETTLE", "1").strip().lower() in _ON


def _event_facts(scon, event_id):
    """The stored ESPN event revisions of one game -> its timing facts (an indexed identity read; never the schedule)."""
    from .. import store
    revs = store.revisions(scon, "event", "espn", event_id)
    out = {"status": None, "start_utc": None, "not_started": None, "first_live": None, "final_at": None}
    for meta, ev in revs:
        if ev is None:
            continue
        seen = meta.get("last_seen_at") or meta.get("observed_at")
        if ev.status == "scheduled" and seen:
            if out["not_started"] is None or seen > out["not_started"]["seen_at"]:
                out["not_started"] = {"seen_at": seen, "record_id": meta["record_id"],
                                      "observed_at": meta.get("observed_at"), "status": ev.status,
                                      "start_utc": ev.start_utc}
        if ev.status in ("in_progress", "final") and meta.get("observed_at"):
            if out["first_live"] is None or meta["observed_at"] < out["first_live"]["observed_at"]:
                out["first_live"] = {"observed_at": meta["observed_at"], "record_id": meta["record_id"],
                                     "status": ev.status}
        if ev.status == "final" and meta.get("observed_at") and (out["final_at"] is None
                                                                  or meta["observed_at"] < out["final_at"]):
            out["final_at"] = meta["observed_at"]
        out["status"], out["start_utc"] = ev.status, ev.start_utc      # revisions are oldest first: the newest wins
    return out


def _timing(facts, issued, sealed):
    """(actual_start dict, timing_unresolved, reason). Verified only by a NOT-started sighting after the seal."""
    ns, fl = facts["not_started"], facts["first_live"]
    actual = {"value": None, "value_why": "the stored ESPN records carry no kickoff / tip time; never the schedule",
              "not_started_seen_at": ns["seen_at"] if ns else None,
              "not_started_source": {"record_id": ns["record_id"], "observed_at": ns["observed_at"]} if ns else None,
              "first_live_observed_at": fl["observed_at"] if fl else None,
              "first_live_source": {"record_id": fl["record_id"], "status": fl["status"]} if fl else None}
    if ns is None:
        return actual, True, "no_not_started_sighting"
    if ns.get("checkpoint_at"):
        actual["not_started_source"].update(checkpoint_at=ns["checkpoint_at"],
                                            conflicting_last_seen_at=ns["conflicting_last_seen_at"])
    if fl is not None and _dt(ns["seen_at"]) >= _dt(fl["observed_at"]):
        return actual, True, "sightings_inconsistent"
    if _dt(sealed) is None or _dt(issued) is None:
        return actual, True, "seal_time_unknown"
    if _dt(ns["seen_at"]) < _dt(sealed) or _dt(ns["seen_at"]) < _dt(issued):
        return actual, True, "not_started_sighting_before_seal"
    return actual, False, None


def _stat_result(scon, sport, event, player, stat):
    """-> (status | None, actual, available, sources, reason). None = not resolvable yet."""
    from .. import markets, store
    fam = "basketball" if sport == "nba" else "football"
    parts = (markets.MARKETS.get(fam, {}).get(stat) or {}).get("parts")
    if not parts:
        return None, None, None, [], "stat_not_mapped"
    obs = []
    for p in parts:
        key = f"{event}|{player}|{PERIOD}|{p}"
        rid = store.current_record_id(scon, "stat", "espn", key)
        o = store.get(scon, rid) if rid else None
        if o is None:
            return None, None, None, [], "stat_missing"
        meta = store.row_meta(scon, rid) or {}
        obs.append((o, rid, meta.get("observed_at") or o.observed_at))
    src = [{"record_id": rid, "observed_at": at, "stat": o.stat} for o, rid, at in obs]
    avail = max(at for _, _, at in obs)
    if not all(o.final for o, _, _ in obs):
        return None, None, None, src, "stat_not_final"
    if any(o.participation in ("did_not_play", "inactive") for o, _, _ in obs):
        return "void", None, avail, src, "did_not_play"
    if all(o.participation == "played" and o.value is not None for o, _, _ in obs):
        return "played", float(sum(o.value for o, _, _ in obs)), avail, src, None
    return None, None, None, src, "participation_unknown"


def _ingest_rvs1(con):
    """Queue new rvs-1 rows (read-only on rvs1_rows: a rowid-range read from the saved cursor, never a rescan)."""
    if not _has(con, "rvs1_rows"):
        return 0
    cur = (con.execute("SELECT v FROM fwd_cursor WHERE k = 'rvs1_rowid'").fetchone() or (0,))[0]
    rows = con.execute("SELECT rowid, row_id, event, start FROM rvs1_rows WHERE rowid > ? ORDER BY rowid LIMIT ?",
                       (cur, RVS1_INGEST)).fetchall()
    for _, row_id, event, start in rows:
        con.execute("INSERT OR IGNORE INTO fwd_pending VALUES ('rvs1', ?, ?, ?)", (row_id, event, start))
    if rows:
        con.execute("INSERT INTO fwd_cursor VALUES ('rvs1_rowid', ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v",
                    (rows[-1][0],))
    return len(rows)


def settle(scon, now=None, path=None, budget_s=SETTLE_S, max_events=SETTLE_EVENTS, max_rows=SETTLE_ROWS,
           *, only_events=None):
    """The bounded kickoff / settlement step (module docstring). Never raises; never rewrites a forecast row."""
    out = {"kit": VERSION, "enabled": settle_enabled(), "queued": 0, "events": 0, "played": 0, "void": 0,
           "timing_unresolved": 0, "waiting": {}, "gave_up": 0, "errors": 0, "seconds": 0.0}
    if not settle_enabled():
        return out
    t0 = time.time()
    now = now or _now()
    con = None
    try:
        if not _path(path).exists():
            return out
        con = db(None, path)
        if only_events is None:
            out["queued"] = _ingest_rvs1(con)
            con.commit()
            out["requeued"] = trial_queue.restore(con, now, max_rows) if budget_s > 0 and max_events > 0 else 0
            con.commit()
            out["late_backlog"] = trial_queue.counts(con)
            events = trial_queue.events(con, now, max_events)
        else:
            # A newly completed canonical box wakes this game's regular, due rows.
            # Do not reschedule anything else or advance the independent backfill cursor.
            events = list(dict.fromkeys(only_events))[:max(0, max_events)]
        done = 0
        for event in events:
            if time.time() - t0 > budget_s or done >= max_rows:
                out["budget_stopped"] = True
                break
            out["events"] += 1
            try:
                done += _settle_event(scon, con, event, now, max_rows - done, out)
                con.commit()
            except Exception as e:                       # noqa: BLE001 - one game never stops the rest
                con.rollback()
                out["errors"] += 1
                out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        room = budget_s - (time.time() - t0)
        if (only_events is None and room > .1 and max_rows > done and max_events > 0
                and os.getenv("SCOUT_TRIAL_RESULT_RECHECK", "1") == "1"):
            try:
                out["recheck"] = recheck_results.check(
                    scon, con, _stat_result, _now, cohorts=COHORTS, budget=room-.05, cap=max_rows-done)
                con.commit()
            except Exception as exc:  # separate transaction from all ordinary settlements
                con.rollback()
                out["recheck"] = {"error": type(exc).__name__}
    except Exception as e:                               # noqa: BLE001
        out["errors"] += 1
        out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        if con is not None:
            con.close()
        out["seconds"] = round(time.time() - t0, 3)
    return out


def _wait(out, why):
    out["waiting"][why] = out["waiting"].get(why, 0) + 1


def _settle_event(scon, con, event, now, room, out):
    facts = _event_facts(scon, event)
    try:
        from . import pregame_witness
        facts = pregame_witness.recover(scon, con, event, facts)
    except Exception:
        out["clock_recovery_error"] = out.get("clock_recovery_error", 0) + 1
    pend = trial_queue.pending(con, event, now, room)
    old = _iso(_dt(now) - timedelta(days=GIVE_UP_DAYS))
    void_game = facts["status"] in ("postponed", "cancelled")
    if facts["status"] != "final" and not void_game:
        for cohort, row_id, start in pend:
            trial_queue.defer(con, cohort, row_id, event, start, "event_not_final", now, aged=start < old)
            if start < old:                              # move to the bounded daily recheck
                con.execute("DELETE FROM fwd_pending WHERE cohort = ? AND row_id = ?", (cohort, row_id))
                out["gave_up"] += 1
            else:
                _wait(out, "event_not_final")
        return len(pend)
    stat_cache, shown_ids, made = {}, {}, []
    for cohort, row_id, start in pend:
        r = con.execute(f"SELECT r.row_json, s.sealed FROM {cohort}_rows r JOIN {cohort}_seals s ON s.batch_id = "
                        "r.batch_id WHERE r.row_id = ?", (row_id,)).fetchone()
        if r is None:
            con.execute("DELETE FROM fwd_pending WHERE cohort = ? AND row_id = ?", (cohort, row_id))
            continue
        row, sealed = json.loads(r[0]), r[1]
        if void_game:
            status, actual, avail, src, why = "void", None, facts["not_started"] and now, [], facts["status"]
            avail = now
        else:
            k = (row["player"], row["stat"])
            if k not in stat_cache:
                stat_cache[k] = _stat_result(scon, row["sport"], event, row["player"], row["stat"])
            status, actual, avail, src, why = stat_cache[k]
        if status is None:
            trial_queue.defer(con, cohort, row_id, event, start, why, now, aged=start < old)
            if start < old:
                con.execute("DELETE FROM fwd_pending WHERE cohort = ? AND row_id = ?", (cohort, row_id))
                out["gave_up"] += 1
            else:
                _wait(out, why)
            continue
        a_start, unresolved, t_why = _timing(facts, row["issued"], sealed)
        res = {**{k: row[k] for k in IDENTITY}, "line": row["line"], "status": status, "actual": actual,
               "available": avail, "result_observed_at": avail, "result_sources": src, "void_reason": why,
               "actual_start": a_start, "timing_unresolved": bool(unresolved), "timing_reason": t_why,
               "scheduled_start": row["start"], "event_start_at_result": facts["start_utc"],
               "scheduled_start_changed": bool(facts["start_utc"] and _dt(facts["start_utc"]) != _dt(row["start"])),
               "sealed": sealed, "issued": row["issued"], "version": row["version"],
               "candidate_version": row["candidate_version"], "protocol": row["protocol"],
               "baseline_forecast_id": row.get("baseline_forecast_id"), "as_shown": None}
        made.append((cohort, row_id, res))
        shown_ids[row.get("baseline_forecast_id")] = None
    if made:
        try:                                             # the chance members saw for the baseline forecast (read-only)
            from . import shown
            seen = shown.get_many([f for f in shown_ids if f])
        except Exception:                                # noqa: BLE001
            seen = {}
        for cohort, row_id, res in made:
            s = seen.get(res["baseline_forecast_id"])
            if s:
                res["as_shown"] = {"p_over": s["p_over"], "p_under": s["p_under"], "p_push": s["p_push"],
                                   "version": s.get("v"), "source": "shown.db (sh-1), first shown chance"}
            con.execute("INSERT OR IGNORE INTO fwd_results VALUES (?,?,?,?,?,?,?,?)",
                        (cohort, row_id, res["event"], res["stat"], now, res["status"], int(res["timing_unresolved"]),
                         json.dumps(res, sort_keys=True, separators=(",", ":"), allow_nan=False)))
            con.execute("DELETE FROM fwd_pending WHERE cohort = ? AND row_id = ?", (cohort, row_id))
            trial_queue.completed(con, cohort, row_id)
            out[res["status"]] += 1
            out["timing_unresolved"] += int(res["timing_unresolved"])
    return len(pend)


def export_results(cohort, since, path=None, include_unresolved=False):
    """Results in the review contract's result shape - the IDENTITY keys, line, status (played | void), actual,
    available - for rows settled at or after `since`. A row whose kickoff could not be verified as after its seal and
    `issued` (timing_unresolved) is counted and left out unless include_unresolved=True (then it carries the flag)."""
    if cohort not in COHORTS:
        raise ValueError(f"unknown cohort {cohort!r}")
    out = {"cohort": cohort, "since": since, "results": [], "timing_unresolved": 0}
    con = _ro(path)
    if con is None:
        return out
    try:
        if not _has(con, "fwd_results"):
            return out
        current = recheck_results.current(con)
        for rj, at in con.execute("SELECT result_json,settled_at FROM fwd_results WHERE cohort = ? AND settled_at >= ? ORDER BY "
                                 "settled_at, row_id", (cohort, since)):
            r, at = current(json.loads(rj), at)
            if r.get("correction_seq"):
                r["available"] = at
            if r["timing_unresolved"]:
                out["timing_unresolved"] += 1
                if not include_unresolved:
                    continue
            item = {**{k: r[k] for k in IDENTITY}, "line": r["line"], "status": r["status"], "available": r["available"]}
            if r["status"] == "played":
                item["actual"] = r["actual"]
            if include_unresolved:
                item["timing_unresolved"] = r["timing_unresolved"]
            out["results"].append(item)
    finally:
        con.close()
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m sports.model.fwdrec")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    e = sub.add_parser("export")
    e.add_argument("--cohort", required=True, choices=("nmr1", "rvs2", "n8r1"))
    e.add_argument("--since", required=True)
    e.add_argument("--stat")
    e.add_argument("--for-review", action="store_true")
    r = sub.add_parser("results")
    r.add_argument("--cohort", required=True, choices=sorted(COHORTS))
    r.add_argument("--since", required=True)
    r.add_argument("--include-unresolved", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(status(), indent=1, default=str))
    elif a.cmd == "export":
        print(json.dumps(export(a.cohort, a.since, for_review=a.for_review, stat=a.stat), sort_keys=True,
                         allow_nan=False))
    else:
        print(json.dumps(export_results(a.cohort, a.since, include_unresolved=a.include_unresolved), sort_keys=True,
                         allow_nan=False))


if __name__ == "__main__":
    main()
