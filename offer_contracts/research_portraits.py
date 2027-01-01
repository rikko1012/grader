"""An existing research log may identify a headshot, never an offer or forecast."""
import re


def roster_id(sport, row, *, allow_link=False):
    """member_research.attach requires identity.resolve before writing these logs.

    Only take its original single-player log. Exclude carried history and any
    disagreement with the quote's link. The member adapter validates the games.
    """
    source = {"cbb": "espn", "cfb": "espn", "nhl": "nhl"}.get(sport)
    log = row.get("research_log")
    if not source or not isinstance(log, dict) or "forecast" in row or row.get("identity"):
        return None
    o, link, quote = row.get("offer") or {}, row.get("link") or {}, row.get("quote") or {}
    if (o.get("sport") != sport or not o.get("stat") or not o.get("scope")
            or (log.get("stat"), log.get("scope")) != (o["stat"], o["scope"])
            or not isinstance(link, dict) or (link.get("player_id") and not allow_link)
            or not isinstance(quote, dict) or quote.get("fresh") is not True
            or quote.get("missing_reason") in ("refresh_pending", "identity_not_bound")
            or not isinstance(log.get("games"), list) or not log["games"]
            # A hockey row put off for time keeps its own verified games and their read time.
            or (sport != "nhl" and "history_at" in log)
            or any(k in log for k in ("participants", "schedule_difference", "late_roster_at", "prior_only"))):
        return None
    for k in ("player_id", "event_id"):
        key = log.get(k)
        if (not isinstance(key, str) or not re.fullmatch(rf"{sport}:{source}:[1-9][0-9]{{0,11}}", key)
                or link.get(k, key) != key):
            return None
    return log["player_id"]
