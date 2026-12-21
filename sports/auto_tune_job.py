"""auto-tune-1221 on the sports service: the daily self-refit of the shown chances (gradecore/autotune.py) for NBA, NFL, soccer,
tennis and the new sports (NHL, MLB, WNBA, CBB, CFB, Valorant, CoD), as the scheduler job `auto-tune` (a child process).

    python -m sports.auto_tune_job run [--force]   what the scheduler runs (exits 0 at once unless due)
    python -m sports.auto_tune_job status          the admin view (also GET /api/sports/admin/auto_tune)

Started ON DEMAND by the scheduler (trigger(): once per game-day, retried at most every 30 min while not due).
Due: AUTO_TUNE on; once per game-day per sport (autotune.daily keeps the per-sport day); after today's grades-daily finished
(model/daily_state.json last_day = today) or after AUTO_TUNE_AFTER_UTC_H (13) UTC; never while grades-daily's calibration
attempt is running or the model scorecard is behind (sports.model.daily.scorecard_hold). The scheduler never runs it beside
grades-daily / settle-post / model-report (shared model-daily lock) or model-forward (exclusive).

Rows (read-only, last WINDOW_DAYS days, the RAW chance each hook receives):
  NBA / NFL   model/learning.db scorecard (sm-1, PrizePicks / Underdog, superseded = 0, win / loss, no push): the last
              forecast per (event, platform, offer, stat, line) - the cal-mi row rule (sports/model/cal.py
              _learning_winners) on a bounded window; key "<stat>|full_game" (board_view.calibrated's key).
  soccer /    expansion/<sport>/forecasts.db: each forecast's latest review (over / under; push and no-answer dropped), the
  tennis      last per (event, player, stat, period, platform, line); the chance AFTER px-1 (offer_contracts.expansion_px,
              the layer offer_contracts.expansion_cal_tier receives); lines whose payout is not published skipped (the hook
              never maps them); projection - actual logged as the projection bias.
  new sports  new_sports/forecast-receipts.db + settlement-receipts.db, hot AND sealed (receipt_archive), full identity
              and the favoured side's own receipt only (new_sport_rows; review 2); key "<market>|<period>@<version>~<artifact>"
              (gradecore.autotune.ns_key, review 3).
Every row carries ev (the real event id), known (when its result became known) and cls (its line class); a reader's
refused rows are counted by reason and logged with the day's step (review 2).
Writes only <SPORTS_DATA_DIR>/auto_tune/ (gradecore.autotune.default_dir).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gradecore import autotune as at

NEW_SPORTS = ("nhl", "mlb", "wnba", "cbb", "cfb", "valorant", "cod")
AFTER_ENV = "AUTO_TUNE_AFTER_UTC_H"


def after_hour():
    try:
        return max(0, min(23, int(os.environ.get(AFTER_ENV, "13"))))
    except ValueError:
        return 13


def _ro(path):
    p = Path(path)
    if not p.exists():
        return None
    con = sqlite3.connect(Path(p.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    return con


def _cutoff(now):
    return (now - timedelta(days=at.WINDOW_DAYS + 1)).strftime("%Y-%m-%dT%H:%M:%S")


def _favoured(po, pu):
    try:
        po, pu = float(po), float(pu)
    except (TypeError, ValueError):
        return None
    if not (po >= 0 and pu >= 0) or po + pu <= 0:
        return None
    q = po / (po + pu)
    return ("over", q) if q >= 0.5 else ("under", 1 - q)


# ------------------------------------------------------------------------------------------------------------ NBA / NFL
def _variant_of(scon, rid, memo):
    """The offer record's stored line type (OfferSnapshot.variant: standard / goblin / demon / balanced / alternate /
    one_sided ...) through sports.store.get (hot or archived), or None when it cannot be read (= class unknown)."""
    if scon is None or not rid:
        return None
    if rid in memo:
        return memo[rid]
    v = None
    try:
        from . import store
        rec = store.get(scon, rid)
        v = rec.get("variant") if isinstance(rec, dict) else getattr(rec, "variant", None)
    except Exception:                                   # noqa: BLE001 - not a typed record: read the stored dict itself
        try:
            from . import store
            x = scon.execute("SELECT payload FROM records WHERE record_id = ?", (rid,)).fetchone()
            doc = store._unpack(x[0]) if x else None
            v = doc.get("variant") if isinstance(doc, dict) else None
        except Exception:                               # noqa: BLE001
            v = None
    memo[rid] = v if isinstance(v, str) and v else None
    return memo[rid]


def sm1_rows(learning, inputs, league, now, store=None, counts=None):
    """Settled sm-1 rows of one league in the window (see the module note). Memory ~ one tuple per chosen prop. review 2:
    each row carries its event id (ev, the judge's cluster), the settlement time (known) and its line class (cls, from the
    offer record; a row whose class cannot be read is dropped and counted - specials are never pooled with standard lines)."""
    counts = {} if counts is None else counts
    lcon = _ro(learning)
    if lcon is None:
        at._count(counts, "source_unavailable")
        return []
    from .model.cal import _offer_id
    icon = _ro(inputs)
    scon = _ro(store) if store else None
    if icon is None or scon is None:
        at._count(counts, "source_unavailable")
    if scon is not None:
        scon.row_factory = sqlite3.Row
    memo = {}
    last = {}
    try:
        q = ("SELECT forecast_id, league, stat, event_id, platform, line, p_over, p_under, status, value, forecast_at, "
             "settled_at FROM scorecard WHERE superseded = 0 AND model_version = 'sm-1' AND settled_at >= ?")
        for fid, lg, st, ev, plat, line, po, pu, status, value, fat, sat in lcon.execute(q, (_cutoff(now),)):
            if lg != league or plat not in ("prizepicks", "underdog") or value is None or line is None \
                    or status not in ("win", "loss") or float(value) == float(line) or po is None or pu is None:
                continue
            rid = None
            if icon is not None:
                x = icon.execute("SELECT offer_record_id FROM inputs WHERE forecast_id = ?", (fid,)).fetchone()
                rid = x[0] if x else None
            key = (ev, plat, _offer_id(rid, plat) if rid else fid, st, float(line))
            cur = last.get(key)
            if cur is None or (fat or "") > (cur[5] or ""):
                last[key] = (st, float(line), po, pu, float(value), fat, sat, ev, rid, fid)
        out = []
        for st, line, po, pu, value, fat, sat, ev, rid, fid in last.values():
            fv = _favoured(po, pu)
            if fv is None:
                continue
            variant = _variant_of(scon, rid, memo)
            if variant is None:
                at._count(counts, "class_unknown")
                continue
            side, p = fv
            won = (value > line) if side == "over" else (value < line)
            out.append({"key": f"{st}|full_game", "side": side, "p": p, "y": 1 if won else 0, "t": fat or sat,
                        "known": sat or fat, "ev": ev, "cls": at.line_class(variant), "actual": value,
                        "rid": f"sm1:{fid}"})             # review 3: the seen ledger keys on the forecast, not on p
    finally:
        lcon.close()
        for c in (icon, scon):
            if c is not None:
                c.close()
    return out


def sm1_seed(league):
    """Today's shown NBA / NFL chance (sports/board_view.calibrated_base: pc-1 / cal-tier / ac-2, without a market chance)."""
    from . import board_view

    def seed(key, side, q):
        stat = key.split("|")[0] if key else None
        if stat is None:
            return None
        po = q if side == "over" else 1 - q
        ca = board_view.calibrated_base(league, stat, po, 1 - po, 0.0, "sm-1", None)
        if not ca:
            return None
        live = ca["po"] + ca["pu"]
        return None if live <= 0 else (ca["po"] / live if side == "over" else ca["pu"] / live)
    try:                                                # the markets cal-tier serves on its own (review 2026-12-21)
        from gradecore import cal_tier
        block = cal_tier.live(league)
        seed.keys = tuple((block or {}).get("keys") or ())
    except Exception:                                   # noqa: BLE001
        seed.keys = ()
    return seed


# ------------------------------------------------------------------------------------------------------- soccer / tennis
def expansion_rows(sport, now, counts=None):
    from . import expansion_board as boards
    from offer_contracts import expansion_px, expansion_reliability as reliability
    counts = {} if counts is None else counts
    con = _ro(boards.root(sport) / "forecasts.db")
    if con is None:
        at._count(counts, "source_unavailable")
        return []
    last = {}
    try:
        cur = con.cursor()
        # review 2 (E): selected by the REVIEW's time (when the result became known), so a late review of an older forecast
        # and a corrected review (a later row) are in; the latest review of each forecast decides
        cur.execute("SELECT f.payload, json_extract(r.payload, '$.outcome'), json_extract(r.payload, '$.actual'), r.made_at "
                    "FROM reviews r JOIN forecasts f ON f.id = r.forecast_id "
                    "WHERE r.rowid = (SELECT max(x.rowid) FROM reviews x WHERE x.forecast_id = r.forecast_id) "
                    "AND r.made_at >= ?", (_cutoff(now),))
        while True:
            batch = cur.fetchmany(500)
            if not batch:
                break
            for payload, outcome, actual, known in batch:
                if outcome not in ("over", "under"):
                    continue
                try:
                    f = json.loads(payload)
                except ValueError:
                    continue
                if f.get("letter_basis") == "chance_payout_unknown":
                    continue                            # the hook never maps a line whose payout is not published
                ident = f.get("identity") or {}
                cls = at.line_class(f.get("variant") if f.get("variant") is not None else f.get("odds_type"))
                if cls != at.STD:
                    continue                            # the hook maps standard lines only (STANDARD variants)
                if not ident.get("event_id"):
                    at._count(counts, "no_event")
                    continue
                key = "\x1f".join(map(str, (ident.get("event_id"), ident.get("player_id"), f.get("stat"), f.get("scope"),
                                            f.get("platform"), f.get("line"))))   # one flat string: ~3x less memory
                old = last.get(key)
                if old is not None and str(old[0]) >= str(f.get("made_at")):
                    continue
                try:
                    g = expansion_px.correct(f, lambda p: None)
                except (KeyError, TypeError, ValueError):
                    continue
                if reliability.protected(g) or reliability.applies(g):
                    last[key] = (f.get("made_at"), None)    # the hook never maps a row the reliability hold withholds (and
                    continue                                # the latest revision decides: an older shown one is not used)
                try:
                    po, pu = float(g["p_over"]), float(g["p_under"])
                except (KeyError, TypeError, ValueError):
                    continue
                fv = _favoured(po, pu)
                if fv is None:
                    last[key] = (f.get("made_at"), None)
                    continue
                last[key] = (f.get("made_at"), (sys.intern(f"{f.get('stat')}|{f.get('scope')}"), fv[0] == "over", fv[1],
                                                outcome == fv[0], g.get("projection"), actual, known,
                                                sys.intern(str(ident.get("event_id"))), f.get("id")))
    finally:
        con.close()
    out = []
    while last:                                         # popped as built: the dedupe map and the rows never both peak
        made, row = last.popitem()[1]
        if row is None:
            continue
        key, over, p, won, proj, actual, known, ev, fid = row
        out.append({"key": key, "side": "over" if over else "under", "p": p, "y": 1 if won else 0, "t": made,
                    "known": known or made, "ev": f"{sport}:{ev}", "proj": proj, "actual": actual,
                    **({"rid": f"exp:{fid}"} if fid else {})})   # review 3: a px-1 re-map of p is not a new row
    out.reverse()
    return out


def cal_tier_seed(sport):
    from gradecore import cal_tier
    block = cal_tier.live(sport)
    if not block:
        return None

    def seed(key, side, q):
        return cal_tier.side_chance(sport, key, q, block=block) if key else None
    seed.keys = tuple(block.get("keys") or ())          # every market cal-tier serves gets its own first table
    return seed


# ------------------------------------------------------------------------------------------------------------ new sports
def _segment_rows(con, path, table, cols, where, params):
    """Archived (sealed) rows of `table` matching `where`, in the segments listed by `con`'s snapshot (receipt_archive)."""
    from .new_sports import receipt_archive
    return receipt_archive._lookup(con, receipt_archive._root_of(path), table, cols, where, params)


def _hot_and_sealed(path, table, cols, where, params, counts):
    """{id: row} of the hot (live) table plus its sealed archive segments, read in ONE snapshot. review 2 (C): archive parity -
    an id present twice with different bytes is dropped and counted (archive_mismatch), never guessed."""
    from .new_sports import receipt_archive
    out, bad = {}, set()
    con = _ro(path)
    if con is None:
        at._count(counts, "source_unavailable")
        return out
    try:
        con.execute("BEGIN")
        live = con.execute(f"SELECT {cols} FROM {table} WHERE {where}", params).fetchall()
        try:
            sealed = _segment_rows(con, path, table, cols, where, params)
        except receipt_archive.ArchiveCorrupt:
            at._count(counts, "archive_unreadable")
            raise  # A missing sealed correction can turn a hot loss into a win. Retry this sport only.
        for row in list(live) + list(sealed):
            rid = row[0]
            if rid in out and out[rid] != row:
                bad.add(rid)
            out.setdefault(rid, row)
    finally:
        con.close()
    for rid in bad:
        out.pop(rid, None)
    at._count(counts, "archive_mismatch", len(bad))
    return out


def _inst(v):
    try:
        return at._t(v) if v else None
    except Exception:                                   # noqa: BLE001
        return None


def _receipt_problem(r, made, start, now):
    """Recheck the same version, evidence clock, identity and probability mass as the member join.
    Rebuild the recorded offer, never consult today's lines. A valid hash alone cannot bind provider IDs."""
    from .new_sports import forecast, member, settle
    q = r.get("quote")
    if not isinstance(q, dict) or not isinstance(q.get("sides"), dict) or not q.get("offer_id"):
        return "malformed_quote"
    captured = _inst(r.get("captured_at"))
    if captured is None or not made <= captured < start or captured > now:
        return "not_prospective"
    offer = dict(q, sport=r["sport"], observed_at=r.get("quote_known_at"))
    try:
        quote, digest, _ = forecast.quote_of(offer, made)
        if not quote["fresh"] or q.get("fresh") is not True or digest != r.get("quote_hash"):
            return "stale_or_changed_quote"
        problem = member.join_problem(offer, r, made)
        if problem:
            return problem
        if settle.identity_problem(offer, r["identity"], at=made):
            return "identity_not_bound"
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return "malformed_forecast"
    return None


def new_sport_rows(root, sport, now, counts=None):
    """Settled new-sport forecasts (review 2, C + E). Forecast receipts AND settlement receipts are read hot + sealed (the
    archive read-through), for the calibration window by settlement time. A row needs the FULL identity, as
    sports/new_sports/member.settle_answers: the forecast is the last one made before the start for its (platform, offer,
    line, event, player, stat, period, model version / artifact, line class); its favoured side was OFFERED on the quote;
    the latest settlement receipt OF THAT SIDE (never the other side's) names the same sport, platform, offer, side, line,
    event, player, stat and period, is a current-version settlement (settle_version), decided win / loss with a consistent
    outcome, not decided by a withdrawn rule, and was settled STRICTLY after the forecast (parsed instants, never strings).
    Anything else is dropped and counted by reason (counts). The row's `known` is the settlement receipt's time, so a late
    arrival or a correction (a new receipt, later seq) is new to the judge."""
    from .new_sports import settle
    from .new_sports.history import number
    from .new_sports.valcod_settle import withdrawn
    counts = {} if counts is None else counts
    root = Path(root)
    fpath, spath = root / "forecast-receipts.db", root / settle.DB_NAME
    if not fpath.exists() or not spath.exists():
        at._count(counts, "source_unavailable")
        return []
    lo = (now - timedelta(days=at.WINDOW_DAYS + 31)).strftime("%Y-%m-%d")   # a lenient text pre-filter; parsed below
    fz = _hot_and_sealed(fpath, "forecasts", "id, payload", "sport = ? AND status = 'ok' AND forecast_at >= ?", (sport, lo),
                         counts)                        # payloads are parsed one by one and reduced to a small tuple
    last = {}
    for fid, payload in fz.values():
        try:
            r = json.loads(payload)
        except ValueError:
            at._count(counts, "malformed_forecast")
            continue
        if not isinstance(r, dict):
            at._count(counts, "malformed_forecast")
            continue
        made, start = _inst(r.get("forecast_at")), _inst(r.get("start_at"))
        ident = r.get("identity") if isinstance(r.get("identity"), dict) else {}
        if r.get("sport") != sport or r.get("status", "ok") != "ok" or made is None or start is None:
            at._count(counts, "malformed_forecast")
            continue
        if not made < start or made > now:
            at._count(counts, "not_prospective")
            continue
        quote = r.get("quote") if isinstance(r.get("quote"), dict) else {}
        variant = quote.get("variant") if quote.get("variant") is not None else r.get("variant")
        ident_t = (ident.get("event_id"), ident.get("player_id"), r.get("market"), r.get("period"), r.get("version"),
                   r.get("artifact_sha256"), at.line_class(variant), start, quote.get("event_id"), quote.get("player_id"))
        if None in (r.get("platform"), r.get("line")) or None in ident_t[:5]:
            at._count(counts, "identity_incomplete")
            continue
        # one settled offer is one row: the LAST pre-start forecast of (platform, offer, line) - whatever its model version
        key = (r.get("platform"), str(r.get("offer_id")), number(r.get("line")))
        old = last.get(key)
        if old is None or made > old[0] or (made == old[0] and str(fid) > str(old[1])):
            problem = _receipt_problem(r, made, start, now)
            if problem:
                at._count(counts, problem)
                # Never let an older valid forecast stand in for the last invalid one.
                last[key] = (made, fid, None, None, None)
                continue
            p = r["outcome_probs"]
            last[key] = (made, fid, ident_t, (p.get("over"), p.get("under")), tuple(sorted(quote.get("sides") or ()))
                         if isinstance(quote.get("sides"), dict) else None)
    fz = None
    prefix = f"{sport}|"
    sz = _hot_and_sealed(spath, "receipts", "id, offer_key, seq, payload", "offer_key >= ? AND offer_key < ? AND settled_at >= ?",
                         (prefix, sport + "}", lo), counts)     # receipts are never backdated: the latest seq of a key in
                                                                # the window is its latest
    latest = {}
    for rid, okey, seq, payload in sz.values():
        cur = latest.get(okey)
        if cur is None or seq > cur[0]:
            latest[okey] = (seq, rid, payload)
    sz = None
    out = []
    for (plat, oid, line), (made, fid, ident_t, probs, sides) in last.items():
        if ident_t is None:
            continue
        ev, pid, stat, period, ver, art, cls, start, provider_event, provider_player = ident_t
        fv = _favoured(*probs)
        if fv is None:
            at._count(counts, "no_chance")
            continue
        side, q = fv
        if not sides or side not in sides:
            at._count(counts, "side_not_offered")       # the exact offered side, never the other side's receipt
            continue
        okey = settle.offer_key({"sport": sport, "platform": plat, "offer_id": oid, "side": side, "line": line})
        hit = latest.get(okey)
        if hit is None:
            continue                                    # not settled yet: not a row, not a mismatch
        try:
            rec = json.loads(hit[2])
        except ValueError:
            at._count(counts, "malformed_settlement")
            continue
        if rec.get("status") not in ("win", "loss") or rec.get("outcome") not in ("over", "under"):
            continue                                    # pending / push / void: no row
        if (rec.get("sport") != sport or rec.get("platform") != plat or str(rec.get("offer_id")) != oid
                or rec.get("side") != side or number(rec.get("line")) != line or rec.get("event_id") != ev
                or rec.get("player_id") != pid or rec.get("stat") != stat or rec.get("scope") != period
                or rec.get("provider_event_id") != provider_event or rec.get("provider_player_id") != provider_player
                or rec.get("offer_key", okey) != okey):
            at._count(counts, "identity_mismatch")
            continue
        if rec.get("settle_version") != settle.VERSION:
            at._count(counts, "settle_version")
            continue
        if withdrawn(rec):
            at._count(counts, "withdrawn_rule")
            continue
        if (rec["status"] == "win") != (rec["outcome"] == side):
            at._count(counts, "outcome_inconsistent")
            continue
        settled = _inst(rec.get("settled_at"))
        if settled is None or not settled > made:
            at._count(counts, "settled_before_forecast")
            continue
        if settled < start or settled > now:
            at._count(counts, "settlement_out_of_window")
            continue
        # review 3 (C): the market key carries the forecast's model version and artifact (gradecore.autotune.ns_key, the
        # key new_sports_policy.grade looks up), so one version's results never tune another version's chances
        out.append({"key": at.ns_key(stat, period, ver, art), "side": side, "p": q, "y": 1 if rec["outcome"] == side else 0,
                    "t": made.isoformat(), "known": settled.isoformat(), "ev": f"{sport}:{ev}", "cls": cls,
                    "rid": hit[1]})
    return out


# ------------------------------------------------------------------------------------------------------------ the run
def _paths():
    from . import config
    from .model import daily
    return config.DATA_DIR, daily.paths()


def due(now, dp=None):
    """-> (True, None) or (False, why). Cheap: two small json reads."""
    from .model import daily
    if not at.enabled():
        return False, "AUTO_TUNE off"
    dp = dp or daily.paths()
    st = daily._read_json(dp["state"]) or {}
    day = daily.game_day(now)
    if st.get("attempt_day") == day and (st.get("cal_attempt") or {}).get("status") == "running":
        return False, "grades-daily is fitting"
    if st.get("last_day") != day and now.hour < after_hour():
        return False, f"waiting for today's grades-daily (or {after_hour():02d}:00 UTC)"
    held = daily.scorecard_hold(now, dp)
    if held:
        return False, held
    return True, None


RETRY_S = 1800
MAX_TRIES = 3                                           # review 2026-12-21: a sport that keeps failing gets 3 runs a game-day,
                                                        # not a heavy run every 30 min all day (the rest wait for tomorrow)
TRIGGER_MEMO_S = 10.0
BOOT_QUIET_S = 1800.0                                   # no refit in the scheduler's first 30 min (the deploy catch-up rush;
_T0 = time.time()                                       # replay: a refit owed at boot perturbed model-report / settle)
_TRIG = {"t": 0.0, "v": False}


def _age_s(iso, now):
    try:
        t = datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return (now - t).total_seconds()


def trigger(now=None):
    """The scheduler's on-demand check (sports/scheduler.auto_tune_due): True when today's refit is owed - AUTO_TUNE on, the
    run marker in auto_tune/state.json is not today's, no attempt in the last RETRY_S, and today's grades-daily finished or
    it is past AUTO_TUNE_AFTER_UTC_H. Two tiny json reads, memoised TRIGGER_MEMO_S. Never raises."""
    t = time.time()
    if now is None and not _TRIG["v"] and t - _TRIG["t"] < TRIGGER_MEMO_S:
        return False                                    # only "not owed" is memoised: True is re-read every time, so a
                                                        # child that just wrote its run marker is never started again
    v = False
    if now is None and t - _T0 < BOOT_QUIET_S:
        _TRIG.update(t=t, v=False)
        return False
    try:
        if at.enabled():
            from . import config
            now = now or datetime.now(timezone.utc)
            day = at.game_day(now)
            run = (at._read_json(at.default_dir() / "state.json") or {}).get("_run") or {}
            age = _age_s(run.get("at"), now)
            if run.get("day") != day and (age is None or age >= RETRY_S):
                ds = at._read_json(config.DATA_DIR / "model" / "daily_state.json") or {}
                v = ds.get("last_day") == day or now.hour >= after_hour()
    except Exception:                                   # noqa: BLE001 - a trigger never breaks the scheduler
        v = False
    _TRIG.update(t=t, v=v)                              # stays True until the child writes its run marker (a child that
    return v                                            # dies first is backed off by the scheduler, 30 s doubling to 15 min)


def _mark_run(now, day=None):
    """auto_tune/state.json "_run": when the last child started (the trigger waits RETRY_S after it) and the game-day whose
    refit finished for every sport (the trigger is then quiet until the next game-day)."""
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    run = dict(state.get("_run") or {})
    run["at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if day:
        run["day"] = day
    state["_run"] = run
    at._atomic(d / "state.json", state)
    return run


def _count_try(now):
    """One more full attempt for this game-day (a due run). -> the count."""
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    run = dict(state.get("_run") or {})
    day = at.game_day(now)
    n = int(run.get("tries", 0)) + 1 if run.get("tries_day") == day else 1
    run.update(tries_day=day, tries=n)
    state["_run"] = run
    at._atomic(d / "state.json", state)
    return n


def sports_list():
    lg = [x for x in os.environ.get("SPORTS_LEAGUES", "nba nfl").split() if x in ("nba", "nfl")]
    return lg + ["soccer", "tennis"] + list(NEW_SPORTS)


def run(now=None, force=False, log=print):
    now = now or datetime.now(timezone.utc)
    if not at.enabled():
        return {"ran": False, "why": "AUTO_TUNE off"}
    ok, why = (True, None) if force else due(now)
    _mark_run(now)
    if not ok:
        return {"ran": False, "why": why}
    base, dp = _paths()
    tries = _count_try(now)
    d = at.default_dir()
    state = at._read_json(d / "state.json") or {}
    day = at.game_day(now)
    out = {"ran": True, "day": day, "sports": {}, "try": tries}
    t0 = time.time()
    for sport in sports_list():
        if not at.enabled(sport):
            out["sports"][sport] = {"skip": f"AUTO_TUNE_{sport.upper()}=0"}
            continue
        if not force and (state.get(sport) or {}).get("last_day") == day:
            out["sports"][sport] = {"skip": "done today"}
            continue
        dropped = {}
        try:
            if sport in ("nba", "nfl"):
                rows = sm1_rows(dp["learning"], dp["inputs"], sport, now, store=dp.get("store"), counts=dropped)
                seed = sm1_seed(sport)
            elif sport in ("soccer", "tennis"):
                rows, seed = expansion_rows(sport, now, counts=dropped), cal_tier_seed(sport)
            else:
                rows, seed = new_sport_rows(Path(base) / "new_sports", sport, now, counts=dropped), None
                if dropped.get("archive_mismatch"):
                    raise ValueError("inconsistent sealed receipt copy")
        except Exception as e:                          # noqa: BLE001 - one sport's read never stops the others
            out["sports"][sport] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            continue
        # An absent source cannot certify that this sport has no history left.
        res = at.daily(sport, rows, d=d, now=now, seed=seed, force=force, dropped=dropped,
                       read_complete=not dropped.get("source_unavailable"))
        out["sports"][sport] = {k: res.get(k) for k in ("event", "live", "prev", "rows", "why", "error", "reverted", "dropped")
                                if res.get(k) is not None}
        if res.get("judge"):
            out["sports"][sport]["judge"] = res["judge"].get("verdict")
        del rows
    out["run_s"] = round(time.time() - t0, 1)
    errors = any("error" in v for v in out["sports"].values())
    if not errors or tries >= MAX_TRIES:
        _mark_run(now, day)                             # every sport done (or MAX_TRIES used): the trigger rests until tomorrow
    return out


def admin_view():
    return at.status()


def http_admin(req):
    """GET /api/sports/admin/auto_tune (ADMIN): the full status."""
    return 200, at.status()


def http_served(req):
    """GET /api/sports/auto_tune: the live soccer / tennis versions (tables only) the web service applies to member rows.
    Read every 10 min by the web service's auto-tune thread, never by a member page."""
    from . import web
    if not at.enabled():
        return 200, {"version": at.VERSION, "sports": {}, "on": []}  # off here = off on the web service too
    on = tuple(s for s in ("soccer", "tennis") if at.enabled(s))

    def build():
        ptr = at._pointer(at.default_dir())
        return {"version": at.VERSION, "sports": at.served_blocks(on), "on": list(on),
                "pointers": {s: ptr[s] for s in on if s in ptr}}   # null = reverted: the web service drops it (merge_remote)
    return 200, web.cached(("auto_tune_served", on, at._mtime(at.default_dir() / "current.json")), build, ttl=60)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.auto_tune_job")
    ap.add_argument("cmd", choices=["run", "status"])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(admin_view(), indent=1, default=float))
        return 0
    res = run(force=a.force)
    print(json.dumps(res, indent=1, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
