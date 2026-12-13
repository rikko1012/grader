"""Distinguish a pre-lock correction to a reciprocal CoD schedule from an
unchanged quote. Never edit the historical forecast or extend an expired lock.
"""

from collections import defaultdict
import json
import os
import sqlite3
import time

from . import cod_slots
from .identity import instant


def enabled():
    return os.environ.get("SCOUT_COD_CLOCK_RECHECK_1213", "1").lower().strip() in ("1", "on", "true", "yes")


def verified(offers, events, players, now):
    """Only full, exact, current rosters on the same scheduled start qualify."""
    groups = defaultdict(list)
    for o in offers:
        if (o.get("sport") == "cod" and o.get("platform") in ("prizepicks", "underdog")
                and o.get("stat") == "kills" and o.get("variant") == "standard"):
            groups[o["platform"], o.get("event_id"), o.get("start")].append(o)
    slots = {}
    for group in groups.values():
        try:
            candidate = cod_slots._candidate(group, events, players, now, series_start=True)
            if candidate:
                for key, proof in candidate["proof"].items():
                    slots[key] = (proof, candidate["title"], candidate["tournament"])
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
            continue
    return slots


def changes(path, offers, events, players, now):
    """Return only new scheduled times proved before *both* starts.

    This function is advisory. The normal worker independently resolves and
    recomputes the forecast. A busy or missing ledger disables early retries.
    """
    if not enabled() or not path.is_file() or not 8 <= len(offers) <= 800:
        return {}
    from contextlib import closing
    from . import member, forecast, settle

    revised = {}
    try:
        end = time.monotonic() + 1.25
        slots = verified(offers, events, players, now)
        if not slots:
            return revised
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.075)) as db:
            for o in offers:
                if time.monotonic() >= end:
                    break
                if o.get("stat") != "kills" or o.get("variant") != "standard":
                    continue
                if cod_slots.person(o) not in slots:
                    continue
                fresh, title, tournament = slots[cod_slots.person(o)]
                for fid, payload in member._receipts_for(db, "cod", o["platform"], o["offer_id"]):
                    old = json.loads(payload)
                    if (old.get("version") != forecast.VERSION or old.get("artifact_sha256") != forecast.ARTIFACT_SHA256
                            or not member.quote_matches(o, old)):
                        continue
                    # A refusal remains the newest decision. Do not search past it.
                    if old.get("status") != "ok":
                        break
                    ident = old["identity"]
                    pair = (ident.get("proof") or {}).get("paired_slot")
                    if (old.get("quote") or {}).get("fresh") is not True or not pair or pair[4:6] != [title, tournament]:
                        break
                    when = instant(now)
                    if not (instant(old["captured_at"]) < instant(fresh["proof"]["event_observed_at"]) <= when
                            < instant(ident["source_start"]) < instant(o["start"])):
                        break
                    if (settle.identity_problem(o, ident, at=old["forecast_at"])
                            or settle.identity_problem(o, fresh, at=now)
                            or old.get("evidence") != "prospective"
                            or (old.get("shadow") or {}).get("clock") != "wall"
                            or any(ident[k] != fresh[k] for k in ("event_id", "player_id", "team_id", "opponent_id", "source"))
                            or old["event_id"] != fresh["event_id"] or old["player_id"] != fresh["player_id"]):
                        break
                    _, qh, _ = forecast.quote_of(o, when)
                    if old["quote_hash"] == qh:
                        revised[qh] = (fresh, fid, ident["source_start"])
                    break
    except (sqlite3.Error, ValueError, OSError, KeyError, TypeError, IndexError, OverflowError, AttributeError):
        return {}
    return revised


def bind(result, confirmation, written):
    """The evidence detail participates in capture's immutable receipt key.
    An updated schedule changes neither model inputs nor forecast values.
    """
    if not confirmation or result.get("sport") != "cod" or result.get("status") != "ok":
        return result
    fresh, fid, earlier = confirmation
    if (fresh != result.get("identity") or result.get("detail") is not None
            or instant(result["start_at"]) != instant(fresh["source_start"])
            or not instant(result["forecast_at"]) <= instant(written) < instant(earlier)):
        return result
    return dict(result, detail={"clock_update": "cod-prelock-1", "previous_id": fid,
                                "previous_start": earlier, "verified_start": fresh["source_start"]})
