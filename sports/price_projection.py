"""Carry only a saved point while a fresh Underdog multiplier awaits a new grade.

No background re-fit, pick, probability, eligibility, line or price here. The
official forecast always wins. This small index is ephemeral and disposable.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import math
import os
import time
from types import SimpleNamespace

from . import expansion_board as board
from . import expansion_forecasts as fc
from . import expansion_research as research
from .contracts import now_utc, parse_utc
from .expansion_history import atomic_json
from .expansion_offers import finish

AGE = 600
QUOTE_AGE = 300
NAME = "projection-index.json"
MAX_BYTES = 1_500_000
MAX_INDEX = 5000
FLAG = "SCOUT_PRICE_REFRESH_PROJECTION"
_BAD = (OSError, ValueError, KeyError, TypeError, OverflowError, IndexError, AttributeError)


def enabled():
    return os.environ.get(FLAG, "1") != "0"


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _identity(offer, fact):
    """Exact immutable revision except for positive, active side multipliers.

    Validate the source hash before projecting out price fields. A side added,
    removed or relabelled, an unknown price, or ANY other nonvolatile field
    change (even a team alias) takes the ordinary path. History and research
    context are part of the join, including population and component inputs.
    """
    if (
        offer["sport"] not in ("soccer", "tennis")
        or offer["platform"] != "underdog"
        or offer.get("variant") != "balanced"
        or not offer["sides"]
        or not set(offer["sides"]) <= {"over", "under"}
    ):
        return
    if not fact or not all(fact["identity"].get(k) for k in ("event_id", "player_id", "competition")):
        return
    event = fact["event"]
    if (
        event["event_id"] != fact["identity"]["event_id"]
        or event["status"] != "scheduled"
        or parse_utc(event["start"]) != parse_utc(offer["start"])
    ):
        return
    clean = {k: v for k, v in offer.items() if k != "revision"}
    if finish(clean.copy())["revision"] != offer["revision"]:
        return
    for val in offer["sides"].values():
        mult = val.get("multiplier")
        if type(mult) not in (float, int) or not math.isfinite(mult) or mult <= 0:
            return
    neutral = {
        k: v for k, v in clean.items() if k not in ("observed_at", "source_updated_at", "ud_ids", "sides")
    }
    neutral["sides"] = {
        s: {k: v for k, v in val.items() if k != "multiplier"} for s, val in offer["sides"].items()
    }
    inputs = {k: v for k, v in fact.items() if k not in ("checked_at", "_member_start")}
    return _digest([neutral, inputs])


def _published(sport, at):
    path = board.root(sport) / "forecasts.json"
    st = path.stat()
    if st.st_size > 4_000_000:
        return {}
    saved = fc._saved(str(path), st.st_mtime_ns, st.st_size)
    return saved["forecasts"] if saved["sport"] == sport and saved["at"] == at else {}


def _same(f, offer, fact, at):
    point = f["projection"]
    return (
        f["identity"] == fact["identity"]
        and f["id"]
        and f["model_version"]
        and type(point) in (float, int)
        and math.isfinite(point)
        and point >= 0
        and all(f[k] == offer[k] for k in ("sport", "stat", "scope", "line", "platform", "offer_id", "start"))
        and parse_utc(f["made_at"]) <= at < parse_utc(offer["start"])
    )


def build(sport, now, *, budget_s=1.0):
    """Learner only. Recheck against the actual saved publication after commit.
    If the board changed during publication, never index a mismatching offer.
    """
    if not enabled():
        return {"state": "off"}
    started = time.monotonic()
    at = parse_utc(now)
    saved = _published(sport, now)
    status, data = board.board(SimpleNamespace(query={"sport": sport}))
    if status != 200 or not saved:
        return {"state": "unavailable"}
    facts = research.saved(sport).get("players", {})
    rows, skipped = {}, 0
    state = "ok"
    for i, o in enumerate(data["offers"]):
        if i % 32 == 0 and time.monotonic() - started >= budget_s:
            state = "budget"
            break
        try:
            if o["platform"] != "underdog" or o["sport"] != sport:
                continue
            f = saved.get(fc.offer_key(o))
            if not f or f["offer_revision"] != o["revision"]:
                continue
            fact = facts.get(research.key(o))
            if (
                not fact
                or not _same(f, o, fact, at)
                or not 0 <= (at - parse_utc(o["observed_at"])).total_seconds() < QUOTE_AGE
                or (fact.get("checked_at") and parse_utc(fact["checked_at"]) > at)
            ):
                continue
            tag = _identity(o, fact)
            if tag:
                rows[tag] = [o["revision"], f["id"], o["observed_at"]]
                if len(rows) >= MAX_INDEX:
                    state = "capacity"
                    break
        except _BAD:
            skipped += 1
    root = {"sport": sport, "at": now, "rows": rows}
    if len(json.dumps(root, separators=(",", ":")).encode()) > MAX_BYTES:
        return {"state": "capacity"}
    atomic_json(board.root(sport) / NAME, root)
    return {"state": state, "indexed": len(rows), "skipped": skipped}


@lru_cache(maxsize=2)
def _read(path, stamp, size):
    return json.loads(path.read_text(encoding="utf8"))


def attach(sport, data, now=None):
    """Attach view-only projections in their own namespace. A corrupt, expired,
    unavailable or torn index never removes even one exact forecast or line.
    """
    if not enabled() or not data.get("forecasts_at"):
        return data
    try:
        at = parse_utc(data["forecasts_at"])
        clock = parse_utc(now or now_utc())
        if not 0 <= (clock - at).total_seconds() < AGE:
            return data
        path = board.root(sport) / NAME
        st = path.stat()
        if st.st_size > MAX_BYTES:
            return data
        doc = _read(path, st.st_mtime_ns, st.st_size)
        if doc["at"] != data["forecasts_at"] or doc["sport"] != sport or data["sport"] != sport:
            return data
        saved = _published(sport, doc["at"])
        if not saved or not doc["rows"]:
            return data
        points = {}
        for o in data["offers"]:
            try:
                k = fc.offer_key(o)
                if o["platform"] != "underdog" or o["sport"] != sport or k in data["forecasts"]:
                    continue
                fact = data["research"].get(research.key(o))
                tag = _identity(o, fact)
                if not tag or tag not in doc["rows"]:
                    continue
                rev, fid, previous = doc["rows"][tag]
                seen = parse_utc(o["observed_at"])
                if (
                    o["revision"] == rev
                    or not parse_utc(previous) < seen
                    or not 0 <= (at - parse_utc(previous)).total_seconds() < QUOTE_AGE
                    or not 0 <= (clock - seen).total_seconds() < QUOTE_AGE
                    or not clock < parse_utc(o["start"])
                ):
                    continue
                f = saved.get(fc.offer_key(dict(o, revision=rev)))
                if not f or f["id"] != fid or f["offer_revision"] != rev or not _same(f, o, fact, at):
                    continue
                points[k] = {
                    **{
                        a: f[a]
                        for a in (
                            "identity",
                            "projection",
                            "model_version",
                            "made_at",
                            "line",
                            "stat",
                            "scope",
                            "start",
                        )
                    },
                    **(
                        {"component_model": "first_half_goals", "sample": f["sample"]}
                        if f.get("component_model") == "first_half_goals"
                        else {}
                    ),
                    "offer_revision": o["revision"],
                    "published_at": doc["at"],
                }
            except _BAD:
                continue
        return {**data, "model_points": points} if points else data
    except _BAD:
        return data
