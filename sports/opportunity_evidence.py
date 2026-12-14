"""PG-05B private replay by original NFL forecast ID, independent of offer-cache coverage.

Always return an explicit disposition. A verified model input is not a tradable
offer and a missing injury report does not say the player was healthy.
"""
from contextlib import ExitStack, closing
from datetime import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import time

from . import paired_evidence as pe

SCHEMA = "pg05b-opportunity-1"
EXTRA = ("offense_pct1", "player_id", "game_id", "team", "opp", "start_utc",
         "qb_change_lag", "plays_l6", "npass_l6")
LIMIT = 16


def _ts(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not when.tzinfo:
        raise ValueError()
    return when.timestamp()


def _news(db, player, event, when, start=None):
    if db is None:
        return {"state": "archive_missing"}
    from .opportunity_news import raw_event
    # Sports news stores the ESPN number. The original forecast uses nfl:espn:<id>.
    game = raw_event(event)
    kinds = {"depth": ("pos", "depth", "role", "team"), "injury": ("status", "fantasy_status"),
             "game_injury": ("status", "team"), "lineup": ("active", "starter", "did_not_play")}
    found = set()
    out = []
    # The archive is a change log. Respect removals at the cutoff. No raw
    # reports or medical details leave the owner process.
    for i, r in enumerate(db.execute(
        "SELECT kind,scope,event,observed_at,start_at,CASE WHEN length(payload)<4096 THEN payload END AS data "
        "FROM news WHERE sport='sports' AND league='nfl' AND subject=? AND event IN ('',?) "
        "AND observed_at<=? ORDER BY observed_at DESC,id DESC LIMIT 129",
        (player, game, when),
    )):
        if i >= 128:
            return {"state": "truncated"}
        group = (r["kind"],r["scope"],r["event"])
        if group in found or r["kind"] not in kinds:
            continue
        if _ts(r["observed_at"]) > _ts(when):
            continue
        if r["kind"] in ("lineup", "game_injury"):
            if not game or r["event"] != game or r["scope"] != "event:nfl:" + game:
                return {"state":"incomplete"}
            if start and (not r["start_at"] or _ts(r["start_at"]) != _ts(start)):
                return {"state":"schedule_mismatch"}
        found.add(group)
        data = pe._safe_json(r["data"])
        if not data:
            return {"state": "incomplete"}
        if data.get("absent"):
            continue
        out.append(dict(kind=r["kind"], at=r["observed_at"],
                        **{k:data[k] for k in kinds[r["kind"]] if k in data and
                           type(data[k]) in (bool,str,int,float) and len(str(data[k]))<=32}))
    return dict(state="as_of" if out else "no_observation", evidence=out)


def _display(db, fc, rid, start):
    if db is None:
        return None
    r = db.execute(
        "SELECT side,grade,chance,basis,p_push,shown_at,platform FROM shown_as "
        "WHERE forecast_id=? AND record_id=? AND league='nfl' AND source='board' AND stat=? AND line=? "
        "AND kind='first' ORDER BY seq LIMIT 1",
        (fc["forecast_id"], rid, fc["stat"], fc["line"]),
    ).fetchone()
    if (r and r["platform"] in ("prizepicks","underdog") and
            _ts(fc["forecast_at"]) <= _ts(r["shown_at"]) < _ts(start)):
        return dict(r)


def _support(x, line):
    mass = pe._safe_json(x["pmf_json"], list)
    lo = x["pmf_lo"]
    if not (type(lo) is int and mass and len(mass) <= 1600 and
            all(type(v) in (float,int) and 0 <= v <= 1 for v in mass) and
            abs(math.fsum(mass) - 1) < 1e-6):
        return None
    return dict(lo=lo, hi=lo + len(mass) - 1, peak=max(mass), at_floor=mass[0],
                over=math.fsum(v for i,v in enumerate(mass) if lo+i>line),
                under=math.fsum(v for i,v in enumerate(mass) if lo+i<line))


def _one(fid, main, inputs, news, shown, cache, *, with_shadow=False, shadow_db=None):
    fc = pe._record(main, "forecast", fid)
    if not fc:
        return dict(state="forecast_offline")
    if (fc.get("forecast_id") != fid or fc.get("league") != "nfl" or fc.get("model_version") != "sm-1" or
            not all(fc.get(k) for k in ("event_id","player_id","artifact_version","forecast_at","stat","scope"))):
        return dict(state="wrong_identity")
    doc = pe._only(fc, "event_id player_id stat scope line forecast_at artifact_version data_version "
                  "calibration_version grade_policy_version p_over p_push p_under projection_mean reason_codes".split())
    x = inputs.execute(
        "SELECT offer_record_id,forecast_at,artifact_sha,market,row_json,pmf_lo,pmf_json FROM inputs "
        "WHERE forecast_id=? AND league='nfl' AND model_version='sm-1' AND length(row_json)<65536 "
        "AND COALESCE(length(pmf_json),0)<65536", (fid,),
    ).fetchone()
    if not x:
        return dict(doc, state="no_saved_input")
    row = pe._safe_json(x["row_json"])
    rid = x["offer_record_id"]
    if (not row or not rid or not x["artifact_sha"] or x["forecast_at"] != fc["forecast_at"]
            or x["market"] != fc["stat"] or fc["artifact_version"].split("+")[0] != "sm-1:"+x["artifact_sha"]
            or fc.get("offer_snapshot_ids") != [rid]):
        return dict(doc, state="input_mismatch")
    digest = hashlib.sha256(json.dumps(row, sort_keys=True, default=float).encode()).hexdigest()
    if fc.get("data_version") != "ds-1:" + digest[:16]:
        return dict(doc, state="unverified_features")
    if not row.get("start_utc") or _ts(row["start_utc"]) <= _ts(fc["forecast_at"]):
        return dict(doc, state="not_pregame")
    fields = {k:row[k] for k in pe.FEATURES + list(EXTRA)
              if k in row and type(row[k]) in (int,float,str) and len(str(row[k]))<=64}
    o = pe._quote(main,rid,cache)
    exact = bool(o and o.get("platform") in ("underdog","prizepicks") and
                 all(o.get(k) == fc[k] for k in ("league","event_id","player_id","stat","scope","line")))
    if with_shadow:
        from .model import opportunity_shadow
        doc["parallel"] = opportunity_shadow.read(shadow_db, fc, rid, o if exact or not o else False, row["start_utc"])
    return dict(doc, state="verified_input", features=fields, support=_support(x,fc["line"]),
                offer_available=exact, display_first=_display(shown,fc,rid,row["start_utc"]),
                news=_news(news,fc["player_id"],fc["event_id"],fc["forecast_at"],row["start_utc"]))


def admin(req, root):
    if req.role != "admin":
        return 403, {"error":"admin_only"}
    if os.environ.get("SPORTS_ROLE_REPLAY_1213","1") != "1":
        return 404, {"error":"off"}
    q = req.query or {}
    if "players" in q:
        from .opportunity_news import audit
        return audit(req)
    with_shadow = set(q) == {"ids","parallel"} and q["parallel"] == "1"
    if with_shadow and os.environ.get("SPORTS_ROLE_COMPARE_1214", "1") != "1":
        return 404, {"error":"off"}
    if (not with_shadow and set(q) != {"ids"}) or not isinstance(q["ids"],str) or len(q["ids"]) > LIMIT * 28:
        return 400, {"error":"invalid_ids"}
    ids = q["ids"].split(",")
    if not (1 <= len(ids) == len(set(ids)) <= LIMIT and all(re.fullmatch(r"fc-[0-9a-f]{24}", x) for x in ids)):
        return 400, {"error":"invalid_ids"}
    from . import paired_cache

    with ExitStack() as stack:
        try:
            end = time.monotonic() + 1.2
            main = pe._ro(stack, root/"canonical.db", end)
            inputs = pe._ro(stack, root/"model"/"forecasts.db", end)
            if inputs is None or main is None:
                raise FileNotFoundError()
            feedback = pe._ro(stack, root/"model"/"shown.db", end)
            if feedback and not feedback.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                                 "AND name='shown_as'").fetchone():
                feedback = None
            # Reuse the single read-only archive reader (including its configured path).
            from . import availability
            news = availability._news_con()
            if news is not None:
                stack.enter_context(closing(news))
                news.execute("PRAGMA busy_timeout=60")
                news.set_progress_handler(lambda: int(time.monotonic() >= end), 2000)
                pe._cut(news)
            cache, _ = paired_cache.view(stack, root, end)
            shadow_db = None
            if with_shadow:
                shadow_db = pe._ro(stack, root/"model"/"shadow.db", end)
                if shadow_db and not shadow_db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='shadow_forecasts'"
                        ).fetchone():
                    shadow_db = None
            rows = []
            for fid in ids:
                if time.monotonic() >= end:
                    raise TimeoutError()
                try:
                    d = pe._valid(_one(fid, main, inputs, news, feedback, cache,
                                       with_shadow=with_shadow, shadow_db=shadow_db))
                    if len(json.dumps(d, allow_nan=False)) > 8192:
                        d = dict(state="oversize")
                except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError):
                    d = dict(state="malformed")
                rows.append(dict(forecast_id=fid, **d))
            return 200, dict(schema=SCHEMA, rows=rows, release_allowed=False)
        except (OSError, sqlite3.Error, TimeoutError):
            return 503, {"error":"role_evidence_unavailable"}
