"""Single offered side on ordinary Underdog esports markets, point error only.

Original model forecasts are immutable. A separate first-quote journal records
only the side actually offered. It has no probability, entry EV or stake path.
"""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import opportunity as op, single_offer

SPORTS = frozenset(("cs2", "lol", "dota"))
REGISTERED = "2026-12-14T21:43:41Z"
PROTOCOL = "d4fdf3f758110ab9fa1637b4b0574fe506edcbbccc260e4bfd33cca1485a7700"
STORE = "esport-side-1214"
VERSION = op.version("esports-one-1", __file__, single_offer.__file__, op.__file__)
TTL = {"lol": 900, "dota": 1800, "cs2": 1800}


def enabled(sport):
    return (
        sport in SPORTS
        and op.on(sport)
        and single_offer.enabled()
        and os.getenv("SCOUT_ESPORTS_ONE_SIDE", "1") != "0"
    )


def journal(root, sport, has_new):
    if not enabled(sport):
        return None
    folder = Path(root) / STORE
    if not has_new and not (folder / op.FILE).is_file():
        return None
    folder.mkdir(exist_ok=True)
    return folder


def ordinary(v):
    # Exactly what the native UD adapter considers a standard quote. Missing
    # multipliers are never assigned a value. No price is inferred from a side.
    return v is None or str(v) in ("1", "1.0")


def dota_side(doc):
    """Require the source keys from this exact immutable native forecast."""
    source = doc.get("one_way_source") or {}
    i, sides = doc["identity"], doc.get("offered_sides")
    if (
        sides not in (["over"], ["under"])
        or i.get("platform") != "underdog"
        or source.get("variant") != "standard"
        or source.get("graded_by") not in (None, "high_score")
        or source.get("promotional")
        or any(
            source.get(k) != i.get(k) or i.get(k) is None
            for k in ("platform", "offer_id", "revision", "event_id", "player_id", "stat", "scope", "line")
        )
        or not source.get("state_id")
        or source["state_id"] != doc["provenance"]["offer"].get("state_id")
    ):
        return None
    side = sides[0]
    raw = source.get("sides")
    if not isinstance(raw, dict) or set(raw) != {"over", "under"}:
        return None
    for key, value in raw.items():
        if (
            not isinstance(value, dict)
            or value.get("offered") is not (key == side)
            or not ordinary(value.get("payout"))
            or (key != side and value.get("payout") is not None)
        ):
            return None
    return side


def league_side(f):
    sides = f.get("sides")
    if (
        f.get("platform") != "underdog"
        or f.get("odds_type") not in ("standard", "balanced")
        or f.get("market_type") != "single"
        or f.get("promotional")
        or not isinstance(sides, dict)
        or len(sides) != 1
    ):
        return None
    key, terms = next(iter(sides.items()))
    if (
        not isinstance(terms, dict)
        or not terms
        or terms.get("status") not in (None, "active")
        or terms.get("offered", True) is not True
        or not ordinary(terms.get("payout_multiplier"))
    ):
        return None
    return {"higher": "over", "lower": "under"}.get(key)


def cs_side(q):
    if q.get("feed_odds_type") != "standard" or q.get("promotional"):
        return None
    for side, other in (("over", "under"), ("under", "over")):
        if (
            q.get(side + "_available") is True
            and q.get(other + "_available") is False
            and ordinary(q.get("payout_" + side))
            and q.get("payout_" + other) is None
        ):
            return side
    return None


def valid(row):
    return (
        row.get("single_protocol") == PROTOCOL
        and row.get("protocol") == op.PROTOCOL
        and row["sport"] in SPORTS
        and row["platform"] == "underdog"
        and not row.get("promotional")
        and row.get("variant") in ("standard", "balanced")
        and row.get("flags") == [single_offer.FLAG]
        and row.get("sides_offered") in (["over"], ["under"])
        and row.get("side_multiplier") is None
        and all(
            k not in row
            for k in (
                "tail_protocol",
                "tail",
                "chance",
                "stake",
                "units",
                "p_over",
                "p_under",
                "ev",
                "raw_candidate_over",
                "raw_baseline_over",
                "candidate_over",
                "baseline_over",
            )
        )
        and "+esports-one-1@" in row["candidate_version"]
        and op.ts(REGISTERED) <= op.ts(row["baseline_at"]) == op.ts(row["known"])
        and op.ts(row["quote_at"]) <= op.ts(row["known"]) < op.ts(row["quote_until"])
        and op.ts(row["quote_until"]) == op.ts(row["quote_at"]) + TTL[row["sport"]]
    )


def tag(row, side, observed, variant="standard"):
    tagged = dict(
        row,
        single_protocol=PROTOCOL,
        variant=variant,
        flags=[single_offer.FLAG],
        sides_offered=[side],
        side_multiplier=None,
        quote_at=op.iso(op.ts(observed)),
        quote_until=op.iso(op.ts(observed) + TTL[row["sport"]]),
    )
    if not valid(tagged) or len(op.encode(tagged)) > 6000:
        raise ValueError("invalid esports single-side receipt")
    return tagged


def cs_prediction(res, verdict, model, at, event):
    # Reuse the identical registered candidate & official final resolver
    # without changing the existing candidate's source fingerprint.
    from . import cs2_rounds as m

    if not enabled("cs2") or verdict.get("state") != "GRADE" or not str(event).startswith("hltv:"):
        return None
    gi, g = res.get("grader_inputs") or {}, res.get("grade") or {}
    b, nm = res["book"], res["next_match"]
    q = b["quote"]
    side = cs_side(q)
    if (
        not side
        or b["book"] != "underdog"
        or not b.get("market_id")
        or str(nm.get("bo")).lower() not in ("3", "bo3")
        or g.get("prop") not in ("kills", "hs")
        or (g.get("scope") or "12") != "12"
        or gi.get("prop") != g["prop"]
        or (gi.get("scope") or "12") != "12"
        or gi.get("line") != g.get("line")
        or g.get("line_type") != "standard"
        or not q.get("board_at")
        or not nm.get("start")
        or not b.get("start")
    ):
        return None
    made, start, listed = map(op.ts, (at, nm["start"], b["start"]))
    if (
        abs(start - listed) > 1800
        or not 0 <= made - op.ts(q["board_at"]) < 1800
        or made + 2 >= min(start, listed)
        or (nm.get("hltv_match") and event != "hltv:" + str(nm["hltv_match"]))
    ):
        return None
    pid = res["player_block"]["player"]["id"]
    slug = nm.get("slug") or "hltv-" + str(nm["hltv_match"])
    locator = [slug, b["book"], str(b["market_id"]), str(pid), g["prop"], g["line"], event, start]
    pv = (res.get("odds") or {}).get("provenance") or {}
    revision = op.digest(
        [b["market_id"], g["line"], b["start"], {k: v for k, v in q.items() if k != "anchors"}]
    )
    row = op.prediction(
        sport="cs2",
        stat=g["prop"],
        platform=b["book"],
        event=event,
        player=pid,
        period="maps12",
        line=g["line"],
        offer=b["market_id"],
        revision=revision,
        base=g["lambda_final"],
        model=model,
        variant=m.VERSION + "+" + VERSION,
        start=op.iso(min(start, listed)),
        known=at,
        baseline_at=at,
        ref=locator,
        locator=locator,
        result=m.candidate(gi, pv, made, g["lambda_final"]),
    )
    return tag(row, side, q["board_at"])


def collect(queue, res, verdict, model):
    if (
        len(queue) >= 2500
        or (res.get("book") or {}).get("book") != "underdog"
        or not enabled("cs2")
        or not cs_side(res["book"].get("quote") or {})
    ):
        return
    import veto_serve

    row = cs_prediction(res, verdict, model, op.now(), veto_serve.match_id_of(res))
    if row:
        queue.append(row)


def finish(queue, path):
    from . import cs2_rounds as m

    path = Path(path)
    root = journal(path.parent, "cs2", bool(queue))
    if root is None:
        return {}
    checked, outcomes = [], []
    due = op.due(root, "cs2", limit=64)
    if due and path.is_file():
        end = time.monotonic() + 0.15
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as con:
            for ref, locator in due:
                if time.monotonic() >= end:
                    break
                try:
                    result = m._resolve(con, locator)
                    if result and result[1] == ref:
                        outcomes.append(result)
                except (ValueError, TypeError, IndexError, KeyError, AttributeError):
                    pass
                checked.append(ref)
    return op.write(root, queue, outcomes, checked=checked, budget=0.25)
