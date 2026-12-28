"""Validate current research context without consulting odds or fitting a model."""

from datetime import datetime
import hashlib
import json


# Shared by the sports worker and the member view. This explicit league
# whitelist never applies to a cup by a team or league name match.
REGULATION_LEAGUES = frozenset({'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'bra.1', 'por.1', 'sco.1', 'tur.1'})


def binding(offer):
    """Line changes share histories. A changed opponent, role or kickoff cannot."""
    sport, app = offer.get("sport"), offer.get("platform")
    if sport not in ("soccer", "tennis") or app not in ("prizepicks", "underdog"):
        return
    prefix = f"{sport}:{app}:"
    if not all(str(offer.get(k) or "").startswith(prefix) for k in ("event_id", "player_id")):
        return
    fields = ("sport", "platform", "event_id", "player_id", "player", "opponent", "team", "teams",
              "team_aliases", "team_names", "start", "tour", "competition", "competition_code", "role",
              "scope", "stat", "pickem_stat")
    data = json.dumps([offer.get(k) for k in fields], separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()[:24]


def matches(offer, research):
    stamp = research.get("fixture_binding")
    return stamp is None or stamp == binding(offer)


def _clock(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("missing timezone")
    return t.timestamp()


def substitute(offer, research, now):
    """A lineup-specific ESPN decision for a start-required provider scope.

    PrizePicks DNPs, Reboots and Ties and Underdog article 11006231.
    Second-half action is separate. No inference from minutes or a generic roster.
    """
    if (offer.get("sport") != "soccer" or offer.get("platform") not in ("prizepicks", "underdog")
            or offer.get("scope") not in ("full_game", "first_half", "regulation")):
        return False
    try:
        ident = research["identity"]
        event = research["event"]
        if not (ident["event_id"] == event["event_id"] and event["status"] == "scheduled"
                and matches(offer, research)):
            return False
        start = min(_clock(offer["start"]), _clock(event["start"]))
        checked = _clock(research["checked_at"])
        if not checked <= now < start:
            return False
        states = set()
        for r in research.get("context_rows", ()):
            if (r.get("source") == "espn" and r.get("starter") in ("yes", "no")
                    and r.get("player_id") == ident["player_id"] and r.get("event_id") == ident["event_id"]
                    and _clock(r["known_at"]) <= checked):
                states.add(r["starter"])
        return states == {"no"}
    except (AttributeError, IndexError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return False


def best_of(offer, research, now):
    """Use the same established singles rule as the full-match count model."""
    ctx = research.get("context") or {}
    if offer.get("sport") != "tennis":
        return ctx.get("best_of")
    try:
        if ctx.get("format_known_at") and _clock(ctx["format_known_at"]) > now:
            return
        direct = ctx.get("best_of")
        if direct is not None:
            return direct if type(direct) is int and direct in (3, 5) else None
        if offer.get("scope") != "full_game" or research.get("doubles"):
            return
        rule = research.get("format_rule") or {}
        comp = (research.get("identity") or {}).get("competition")
        expected = {"atp": "atp_non_major_best_of_three", "wta": "wta_singles_best_of_three"}.get(comp)
        if (expected and rule.get("basis") == expected and rule.get("best_of") == 3
                and _clock(rule["known_at"]) <= now and matches(offer, research)):
            return 3
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return


def stale(offer, research, forecast, now, published_at=None, fresh_seconds=None):
    """A saved revision cannot override a changed fixture or a corrected format."""
    if not matches(offer, research) or substitute(offer, research, now):
        return True
    try:
        made = _clock(forecast["made_at"])
        if not made <= now < _clock(offer["start"]):
            return True
        if published_at is not None:
            issued = _clock(published_at)
            if not made <= issued <= now or (fresh_seconds is not None and now - issued >= fresh_seconds):
                return True
        if "event" in research:
            event = research["event"]
            if (event["event_id"] != research["identity"]["event_id"] or event["status"] != "scheduled"
                    or _clock(event["start"]) <= now):
                return True
        if offer["sport"] != "tennis":
            return False
        context = research.get("context") or {}
        used = forecast.get("context_used") or {}
        if "best_of" in used and best_of(offer, research, made) != used["best_of"]:
            return True
        if used.get("surface") and (used["surface"] != context.get("surface")
                or context.get("surface_known_at") and _clock(context["surface_known_at"]) > made):
            return True
        return False
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return True
