"""NBA expected totals for the four nmr-1 markets.

The forward worker reuses the in-memory player-game calculation from this
pass. No inference, history scan or dependency on the research database at
request time. A single bounded, replaceable file joins exactly to the native
sm-1 receipts. The immutable probability forecasts remain replayable.
"""
import json
import math
import os
from pathlib import Path

from . import config
from .contracts import now_utc, parse_utc

MARKETS = ("points", "rebounds", "assists", "threes")
BASE = "sm-1:5ec8adf73a6dad18"
MODEL = "nmr-1:92b96882d1b7c7a5"
MODELS = (MODEL, MODEL + "+nba_starters_v1")
MAX_BYTES = 6 * 1024 * 1024
MAX_ROWS = 12000
MAX_AGE_S = 30 * 60
RECHECK_LIMIT_S = 90 * 60  # age of the exact sm-1 link, never of a displayed point


def enabled():
    return os.environ.get("SPORTS_NBA_ROTATION", "1").strip().lower() in ("1", "true", "on", "yes")


def path():
    return config.DATA_DIR / "model" / "nba-rotation.json"


def _number(x, limit):
    return type(x) in (int, float) and math.isfinite(x) and 0 < x <= limit


def _valid(point):
    return (point["model"] in MODELS and _number(point["mean"], 200)
            and _number(point["minutes"], 42) and point["role"] in ("starter", "bench", "recent")
            and type(point["games"]) is int and 5 <= point["games"] <= 20
            and (point.get("out") is None or (type(point["out"]) is int and 0 <= point["out"] <= 30)))


def _point(result, model, at):
    if not result or not result.get("ok") or not result.get("box_known_at"):
        return
    c = result["components"]
    m, team = c["minutes"], c["teammates"]
    role = m["role"]
    confirmed = role.get("basis") == "pregame_lineup"
    if confirmed and (type(role.get("starter")) is not bool or not role.get("observed_at")):
        return
    if not confirmed and role.get("basis") != "recent_starter_rate":
        return
    if any(t and parse_utc(t) > parse_utc(at) for t in (
            result["box_known_at"], result.get("availability_observed_at"), role.get("observed_at"))):
        return
    if {"target_not_in_recent_rotation", "team_changed", "teammate_id_unmapped"} & set(result["flags"]):
        return
    point = {"model": model, "mean": round(float(result["mean"]), 6),
             "minutes": round(float(m["value"]), 2), "games": m["own_games"],
             "role": ("starter" if role["starter"] else "bench") if confirmed else "recent"}
    # A first-pass starter and a later refresh need the same observation
    # identity. It is distinct from both the forecast and the board build.
    if confirmed and role["starter"] and model == MODELS[1]:
        point["starter_at"] = role["observed_at"]
    if team.get("basis") == "rotation_state_known":
        point["out"] = len(team["teammates_out"])
    if _valid(point):
        return point


def collect(rows, recorder, market, items, events):
    """Only current standard two-sided offers. No log lookups or cross-book joins."""
    if market not in MARKETS or not enabled() or not recorder.art:
        return
    model = recorder.VERSION + ":" + recorder.art["sha"]
    if model not in MODELS:
        return
    at = recorder.forecast_at
    for rid, offer, u, stored_id, fc in items:
        if len(rows) >= MAX_ROWS:
            break
        try:
            if (not stored_id or offer.league != "nba" or offer.platform not in ("prizepicks", "underdog")
                    or offer.scope != "full_game" or offer.stat != market or offer.promotional
                    or offer.variant not in ("standard", "balanced") or offer.availability != "open"
                    or set(offer.offered_sides()) != {"over", "under"}
                    or not (fc.artifact_version == BASE or fc.artifact_version.startswith(BASE + "+"))
                    or fc.forecast_at != at or tuple(fc.input_snapshot_ids) != (rid,)
                    or tuple(fc.offer_snapshot_ids) != (rid,) or fc.player_id != offer.player_id
                    or fc.event_id != offer.event_id or fc.stat != market or fc.line != offer.line
                    or u["game_id"] != offer.event_id or u["player_id"] != offer.player_id):
                continue
            start = events[offer.event_id].start_utc
            if not parse_utc(offer.observed_at) <= parse_utc(at) < parse_utc(start):
                continue
            result = recorder._cache.get((market, u["game_id"], u["player_id"]))
            point = _point(result, model, at)
            if point:
                rows[stored_id] = [rid, offer.event_id, offer.player_id, market, offer.line,
                                   start, fc.projection_mean, point,
                                   {k: u.get(k) for k in ("team", "opp", "home", "prev_started_utc")},
                                   [events[offer.event_id].home_team_id, events[offer.event_id].away_team_id]]
        except (KeyError, AttributeError, IndexError, ValueError, OverflowError, TypeError):
            continue


def publish(rows, at, *, dest=None):
    from .model.pipeline import _atomic_write
    dest = Path(dest) if dest else path()
    doc = {"as_of": at, "built_at": now_utc(), "rows": rows}
    if len(rows) > MAX_ROWS or len(json.dumps(doc, allow_nan=False).encode()) > MAX_BYTES:
        raise ValueError("NBA rotation snapshot too large")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(dest, doc)
    return {"rows": len(rows), "built_at": doc["built_at"]}


def attach(forecasts, events, now, *, src=None):
    """Discard stale, rescheduled and replayed output, including changed revisions."""
    src = Path(src) if src else path()
    if not enabled() or not src.is_file():
        return 0
    with src.open("rb") as fh:
        data = fh.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return 0
    doc = json.loads(data)
    if not isinstance(doc.get("rows"), dict) or len(doc["rows"]) > MAX_ROWS:
        return 0
    at, built, clock = map(parse_utc, (doc["as_of"], doc["built_at"], now))
    age = (clock - at).total_seconds()
    if not at <= built <= clock or age > RECHECK_LIMIT_S:
        return 0
    refresh = age > MAX_AGE_S
    # A starter can be confirmed between two scheduled runs, even when
    # the original point is still fresh. Never infer a reserve from absence.
    starters = os.environ.get("SPORTS_NBA_ROTATION_STARTERS", "1") == "1"
    pending = {}
    n = 0
    for fid, row in doc["rows"].items():
        f = forecasts.get(fid)
        if not f or f.get("league") != "nba" or f.get("model_version") != "sm-1":
            continue
        try:
            rid, eid, pid, market, line, start, base, point = row[:8]
            event = events[eid][1]
            if (not _valid(point) or f.get("for_revision") or market not in MARKETS
                    or f["scope"] != "full_game" or f["artifact_version"] != BASE
                    or f["forecast_id"] != fid or f["offer_record_id"] != rid
                    or f["offer_snapshot_ids"] != [rid] or f["input_snapshot_ids"] != [rid]
                    or (f["event_id"], f["player_id"], f["stat"], f["line"]) != (eid, pid, market, line)
                    or f["projection_mean"] != base or event.status != "scheduled"
                    or event.start_utc != start or clock >= parse_utc(start)
                    or set(f["sides_available"]) != {"over", "under"}
                    or max(parse_utc(f["forecast_at"]), parse_utc(f.get("confirmed_at") or f["forecast_at"])) != at):
                continue
            if len(row) == 10:
                context, teams = row[8:]
                if [event.home_team_id, event.away_team_id] != teams:
                    continue
            elif len(row) != 8 or refresh:
                continue
            if refresh:
                pending[fid] = (f, event, context, point)
                continue
            # Only the materialized view changes. The historical forecast id,
            # distribution and calibration refer to the native probability model.
            f["rotation"] = dict(point, at=doc["as_of"], control=base)
            f["projection_mean"] = point["mean"]
            n += 1
            if (starters and len(row) == 10 and point.get("model") == MODELS[1]
                    and point["role"] in ("recent", "starter") and (parse_utc(start) - clock).total_seconds() <= 3600):
                pending[fid] = (f, event, context, point)
        except (KeyError, AttributeError, IndexError, ValueError, OverflowError, TypeError):
            continue
    if pending and os.environ.get("SPORTS_NBA_ROTATION_RECHECK", "1") == "1":
        from .nba_rotation_recheck import renew
        # Net change includes expired renewals and superseded starters.
        n += renew(pending, now, doc["as_of"])
    return n
