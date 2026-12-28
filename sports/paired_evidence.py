"""PG-04. Bounded private replays of *saved* sports forecasts, no live computation.

Only athlete / offer facts. No arbitrary query, filenames, raw source blobs, or user records.
Walk the append cursor, not a time index scan. Consumers must pin the first upper bound,
resolve latest corrections by both ids, and reject ambiguous or unavailable evidence.
"""

import json
import math
import re
from contextlib import ExitStack, closing
from collections import Counter
import sqlite3
import time
import zlib

from . import direct_proof

SCHEMA = "pg-paired-inputs-1"
MAX_ROWS = 180
SCAN = 1600
MAX_BYTES = 880_000
TIME_BUDGET = 1.2
FEATURES = (
    "season week position prior_n l3_snap l6_targets l6_carries l6_pass_att "
    "team_spread home implied_total total_line dome opp_plays_l6 rest_days "
    "absent_share absent_share_lag l5_min l10_min l5_fga_pm starter_lag starter_rate10 "
    "opp_pace_l10 pace_l10 spread_abs"
).split()


def _cut(db):
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA cache_size=-512")
    db.row_factory = sqlite3.Row
    db.execute("BEGIN")
    return db


def _ro(stack, path, deadline):
    if not path.is_file():
        return None
    db = stack.enter_context(
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.060))
    )
    db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2000)
    return _cut(db)


def _only(r, keys):
    return {k: r.get(k) for k in keys}


def _safe_json(s, kind=dict):
    if not s or len(s) > 65536:
        return None
    try:
        v = json.loads(s)
    except (ValueError, UnicodeError, TypeError):
        return None
    return v if isinstance(v, kind) else None


def _decode(row):
    if not row:
        return {}
    blob = row[0]
    if isinstance(blob, bytes):
        try:
            d = zlib.decompressobj()
            blob = d.decompress(blob, 65537)
            if not d.eof:
                return {}
        except zlib.error:
            return {}
    return _safe_json(blob) or {}


def _record(db, kind, rid):
    return _decode(
        db.execute(
            "SELECT payload FROM records WHERE record_id=? AND kind=? AND length(payload)<=65536 AND late=0",
            (rid, kind),
        ).fetchone()
    )


def _valid(d):
    if isinstance(d, float) and not math.isfinite(d):
        return None
    if isinstance(d, dict):
        return {k: _valid(v) for k, v in d.items()}
    if isinstance(d, (list, tuple)):
        return [_valid(v) for v in d]
    return d


def _fixture(db, event, at):
    info = _decode(
        db.execute(
            "SELECT payload FROM records WHERE kind='event' AND event_id=? AND late=0 AND known_at<=? AND length(payload)<=65536 "
            "ORDER BY known_at DESC,rid DESC LIMIT 1",
            (event, at),
        ).fetchone()
    )
    return info.get("start_utc") if info.get("event_id") == event else None


def _side(q):
    # Exchange records keep prices in bid/ask, never in the sportsbook price field.
    # Keep the original side and revision, including when _offer packs a cold quote.
    side = _only(q, "side offered price price_format multiplier".split())
    if side["price_format"] != "exchange_yes_no":
        return side
    for key in ("bid", "ask"):
        price = q.get(key)
        if type(price) not in (int, float) or not 0 <= price <= 1:
            continue
        if key == "ask" and price < side.get("bid", 0):
            # A crossed quote is not a usable price on either side of this book.
            return _only(q, "side offered price price_format multiplier".split())
        side[key] = price
        size = q.get(key + "_size")
        if type(size) in (int, float) and 0 <= size < math.inf:
            side[key + "_size"] = size
    return side


def _book(d):
    z = _only(
        d,
        "platform league event_id player_id stat scope line variant availability rule_version observed_at source_updated_at known_at promotional".split(),
    )
    z["sides"] = [
        _side(q)
        for q in (d.get("sides") or ())
        if isinstance(q, dict)
    ][:2]
    return z


def _offer(target):
    return {
        **_book(target),
        **_only(target, "offer_id team player_name listed_start_utc listed_time_kind".split()),
    }


def _quote(db, record_id, cache):
    hot = _record(db, "offer", record_id)
    if hot or cache is None:
        return hot
    from . import paired_cache

    return paired_cache.lookup(cache, record_id)


def _bundle(inputs, revision, at, league):
    # Exact saved bundle only. A nearest-line, related-day, or different-revision price is not the reference.
    snapshot = inputs.execute(
        "SELECT market_json FROM inputs INDEXED BY inputs_offer WHERE offer_record_id=? AND "
        "forecast_at=? AND league=? AND model_version='mc-1' AND length(market_json)<=65536 LIMIT 2",
        (revision, at, league),
    ).fetchall()
    if len(snapshot) != 1:
        return "absent" if not snapshot else "ambiguous"
    sources = _safe_json(snapshot[0][0])
    if not sources or len(sources) > 24:
        return "invalid_or_oversized"
    return sources


def _prices(db, inputs, inp, fc, cache=None):
    sources = _bundle(inputs, inp["offer_record_id"], fc["forecast_at"], fc["league"])
    if not isinstance(sources, dict):
        return {"state": sources}
    result = []
    for source, ref in sorted(sources.items()):
        if not isinstance(ref, list) or len(ref) != 3 or not isinstance(ref[0], str):
            return {"state": "invalid"}
        q = _quote(db, ref[0], cache)
        if q and (q.get("platform") != source or q.get("line") != ref[1]):
            return {"state": "mismatch"}
        result.append({"source": source, "id": ref[0], "quote": _book(q) if q else None})
    return {"state": "stored", "sources": result}


def _row(r, main, inputs, shown, with_pmf, cache=None, *, direct=False):
    fc = _record(main, "forecast", r["forecast_id"])
    z = dict(r)
    if not fc:
        return dict(z, reason="no_online_forecast")
    if any(
        fc.get(k) != r[k]
        for k in ("forecast_id", "league", "stat", "event_id", "model_version", "forecast_at", "line")
    ):
        return dict(z, reason="forecast_mismatch")
    version = fc.get("artifact_version")
    if not version or not fc.get("player_id") or not fc.get("scope"):
        return dict(z, reason="incomplete_identity")
    z.update(
        _only(
            fc,
            "player_id scope artifact_version data_version calibration_version grade_policy_version "
            "projection_mean projection_median reason_codes sides_available".split(),
        )
    )
    z["start"] = _fixture(main, r["event_id"], r["forecast_at"])
    if shown:
        sh = shown.execute(
            "SELECT league,stat,line,p_over,p_under,p_push,mode,cal_version,shown_at FROM shown WHERE forecast_id=?",
            (r["forecast_id"],),
        ).fetchone()
        if sh and all(sh[k] == r[k] for k in ("league", "stat", "line")):
            z["display_evidence"] = dict(sh)
    inp = None
    if inputs:
        inp = inputs.execute(
            "SELECT league,offer_record_id,artifact_sha,forecast_at,market,row_json,pmf_lo,pmf_json "
            "FROM inputs WHERE forecast_id=? AND model_version='sm-1' AND length(row_json)<=65536",
            (r["forecast_id"],),
        ).fetchone()
    if not inp:
        return dict(z, reason="no_retained_inputs")
    if (
        inp["forecast_at"] != fc["forecast_at"]
        or inp["league"] != fc["league"]
        or inp["market"] != fc["stat"]
        or not inp["artifact_sha"]
        or version.split("+")[0] != "sm-1:" + inp["artifact_sha"]
        or list(fc.get("offer_snapshot_ids") or ()) != [inp["offer_record_id"]]
    ):
        return dict(z, reason="input_mismatch")
    target = _quote(main, inp["offer_record_id"], cache)
    if not target:
        return dict(z, reason="no_online_offer")
    if (
        any(target.get(k) != fc.get(k) for k in ("league", "event_id", "player_id", "stat", "line", "scope"))
        or target.get("platform") != r["platform"]
    ):
        return dict(z, reason="offer_mismatch")
    z["revision"] = inp["offer_record_id"]
    z["offer"] = _offer(target)
    row = _safe_json(inp["row_json"]) or {}
    z["features"] = {
        k: row[k] for k in FEATURES if type(row.get(k)) in (int, float, str) and len(str(row[k])) <= 64
    }
    z["market"] = _prices(main, inputs, inp, fc, cache)
    if direct:
        z["direct"] = direct_proof.document(inputs, inp, fc, lambda key: _quote(main, key, cache), _book)
    if with_pmf:
        pmf = _safe_json(inp["pmf_json"], list)
        if pmf and len(pmf) <= 1600 and all(type(x) in (int, float) and 0 <= x <= 1 for x in pmf):
            z.update(pmf=pmf, lo=inp["pmf_lo"])
    return z


def _arg(v):
    if not isinstance(v, str) or not v.isascii() or not v.isdecimal() or len(v) > 18:
        raise ValueError("invalid cursor")
    return int(v)


def page(root, league, params):
    if league not in ("nba", "nfl"):
        raise ValueError("invalid sport")
    end = time.monotonic() + TIME_BUDGET
    before = _arg(params["before"]) if "before" in params else None
    with_pmf = params.get("pmf", "0")
    if with_pmf not in ("0", "1") or params.get("archive", "0") not in ("0", "1"):
        raise ValueError("bad pmf selection")
    direct = params.get("direct", "0")
    if direct not in ("0", "1") or (direct == "1" and not direct_proof.enabled()):
        raise ValueError("invalid supplemental prices")
    threshold = params.get("band", "all")
    if threshold not in ("all", "extremes", "high"):
        raise ValueError("bad band")
    high = {"all": 0, "extremes": 0.85, "high": 0.70}[threshold]
    with ExitStack() as stack:
        learn = _ro(stack, root / "model" / "learning.db", end)
        main = _ro(stack, root / "canonical.db", end)
        if not learn or not main:
            raise FileNotFoundError("no ledger")
        inputs = _ro(stack, root / "model" / "forecasts.db", end)
        shown = _ro(stack, root / "model" / "shown.db", end)
        cache = report = None
        if params.get("archive") == "1":
            from . import paired_cache

            cache, report = paired_cache.view(stack, root, end, direct=direct == "1")
        last = learn.execute("SELECT COALESCE(MAX(rowid),0) FROM scorecard").fetchone()[0]
        cursor = min(last + 1, before) if before is not None else last + 1
        q = learn.execute(
            "SELECT rowid as seq,forecast_id,settlement_id,model_version,league,stat,event_id,platform,line,side,"
            "p_over,p_under,p_push,status,outcome,value,forecast_at,settled_at,superseded FROM scorecard WHERE rowid<? ORDER BY rowid DESC LIMIT ?",
            (cursor, SCAN),
        )
        rows = []
        n = 0
        size = 0
        tally = Counter()
        for r in q:
            if len(rows) >= MAX_ROWS or time.monotonic() > end - 0.075:
                break
            if r["league"] != league or r["model_version"] != "sm-1":
                tally["other"] += 1
            elif r["superseded"]:
                tally["superseded"] += 1
            elif r["p_over"] is None or r["p_under"] is None or r["p_over"] + r["p_under"] <= 0:
                tally["incomplete_mass"] += 1
            elif max(r["p_over"], r["p_under"]) < high * (r["p_over"] + r["p_under"]):
                tally["below_band"] += 1
            else:
                try:
                    result = _valid(
                        _row(r, main, inputs, shown, with_pmf == "1", cache, direct=direct == "1")
                    )
                    cost = len(json.dumps(result, allow_nan=False)) + 2
                    if cost > 100000:
                        result = dict(r, reason="over_budget")
                        cost = len(json.dumps(result)) + 2
                except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
                    result = dict(r, reason="malformed")
                    cost = len(json.dumps(result)) + 2
                if size + cost > MAX_BYTES:
                    break
                size += cost
                rows.append(result)
                tally[result.get("reason", "paired")] += 1
            n += 1
            cursor = r["seq"]
        else:
            if n < SCAN:
                cursor = 0
        if cursor and n == 0:
            raise TimeoutError("no progress")
        return dict(
            schema=SCHEMA,
            league=league,
            band=threshold,
            before=before,
            upper_rowid=last,
            scanned=n,
            counts=dict(tally),
            rows=rows,
            next_before=cursor or None,
            **({"price_proof": "direct-1"} if direct == "1" else {}),
            **({"recovery": report} if report else {}),
        )


def _display_page(root, q):
    """Read immutable first-display clocks on exact forecast keys for private replay.

    A scorecard join alone cannot establish that a particular app/line was shown
    before lock. Return all firsts separately. A correction invalidates that pair
    for this audit, even where it backdates the advertised display time.
    """
    league = q.get("league")
    raw = q["display_ids"]
    if (
        set(q) != {"league", "display_ids"}
        or league not in ("nba", "nfl")
        or not isinstance(raw, str)
        or len(raw) > 48 * 28
    ):
        raise ValueError("invalid display request")
    ids = raw.split(",")
    if len(ids) > 48 or len(set(ids)) != len(ids) or not all(re.fullmatch(r"fc-[a-f0-9]{24}", f) for f in ids):
        raise ValueError("invalid forecast ids")
    end = time.monotonic() + TIME_BUDGET
    with ExitStack() as stack:
        conn = _ro(stack, root / "model" / "shown.db", end)
        if conn is None:
            raise FileNotFoundError("no display ledger")
        marks = ",".join("?" for _ in ids)
        # Query by indexed ids in a single SQLite snapshot. No player/user data,
        # notes, free-text reasons, or source documents belong in this response.
        saved = conn.execute(
            "SELECT forecast_id,stat,line,shown_at,cal_version,p_over,p_under,p_push "
            f"FROM shown WHERE league=? AND forecast_id IN ({marks})",
            (league, *ids),
        )
        snapshots = {r["forecast_id"]: dict(r) for r in saved}
        records = conn.execute(
            "SELECT forecast_id,record_id,platform,stat,line,kind,side,grade,chance,basis,"
            "p_over,p_under,p_push,shown_at,written_at,offered,versions "
            "FROM shown_as INDEXED BY shown_as_fid WHERE source='board' AND league=? "
            f"AND forecast_id IN ({marks}) ORDER BY seq LIMIT ?",
            (league, *ids, MAX_ROWS + 1),
        ).fetchall()
        if len(records) > MAX_ROWS:
            raise ValueError("smaller batch required")
        changed = {(r["forecast_id"], r["record_id"]) for r in records if r["kind"] != "first"}
        firsts = []
        for record in records:
            if record["kind"] != "first":
                continue
            item = dict(record)
            item["corrected"] = (item["forecast_id"], item["record_id"]) in changed
            item["offered"] = _safe_json(item["offered"], list)
            versions = _safe_json(item["versions"]) or {}
            item["versions"] = _only(versions, "as gp pbasis cal cf sm3 conf shadow".split())
            firsts.append(item)
        result = dict(schema="pg-display-clocks-1", league=league, saved=snapshots, firsts=firsts)
        if len(json.dumps(result, ensure_ascii=True, allow_nan=False)) > MAX_BYTES:
            raise ValueError("smaller batch required")
        if time.monotonic() >= end:
            raise TimeoutError("display deadline")
        return result


def admin(req, root):
    if req.role != "admin":
        return 403, {"error": "admin_only"}
    q = req.query or {}
    try:
        if "display_ids" in q:
            return 200, _display_page(root, q)
        return 200, page(root, q.get("league"), q)
    except ValueError:
        return 400, {"error": "invalid_evidence_query"}
    except (sqlite3.Error, OSError, TimeoutError):
        return 503, {"error": "evidence_unavailable"}
