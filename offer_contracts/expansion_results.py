"""Result identities shared by the sports worker and the receipt reader.

Only the named platform, sport, prop and period can use each rule. The
forecast and quote stay frozen. No other fantasy formula is interchangeable.
"""
from datetime import datetime
import math
import re


# PrizePicks soccer scoring guide and US Open Faria/Alcaraz preview.
# These weights are pinned against the sealed forecasting model by tests.
PP_OUTFIELD = {"goals": 10.0, "assists": 5.0, "shots": 1.0, "shots_on_target": 1.0, "passes_attempted": 0.05,
               "chances_created": 0.5, "clearances": 1.0, "tackles": 1.0, "attempted_dribbles": 1.0, "crosses": 0.5,
               "yellow_cards": -1.0, "red_cards": -2.0, "fouls": -0.5}
PP_GOALIE = {"start": 5.0, "saves": 2.0, "goals_conceded": -2.0, "clean_sheet": 5.0}
PP_TENNIS = {"played": 10.0, "games_won": 1.0, "games_lost": -1.0, "sets_won": 3.0,
             "sets_lost": -3.0, "aces": 0.5, "double_faults": -0.5}
RULES = {
    "fantasy_goalie": ("prizepicks", "soccer", "fantasy_goalie", "full_game", "regulation"),
    "first_half_goals": ("underdog", "soccer", "goals", "first_half", "regulation"),
    "fantasy_tennis": ("prizepicks", "tennis", "fantasy_tennis", "full_game", "full_game"),
}
_HASH = re.compile("[0-9a-f]{64}")


def required(f):
    """A missing or mislabelled component must never fall back to a raw count."""
    return (f.get("component_model") in RULES or f.get("stat") in ("fantasy_tennis", "fantasy_goalie")
            or (f.get("stat"), f.get("scope")) == ("goals", "first_half"))


def _format(f, tour):
    values = [d["best_of"] for d in (f.get("context_used") or {}, f.get("format_rule") or {}) if "best_of" in d]
    thin = f.get("thin_model") or {}
    if thin:
        if thin.get("version") != "thin-t2" or thin.get("group") not in (tour + "|3", tour + "|5"):
            raise ValueError("unknown format")
        values.append(int(thin["group"][-1]))
    if not values or any(type(v) is not int or v != values[0] for v in values):
        raise ValueError("unknown or conflicting formats")
    if values[0] not in ((3, 5) if tour == "atp" else (3,)):
        raise ValueError("unsupported format")
    return values[0]


def evidence(f):
    """The exact proof a final review and its saved receipt must both carry."""
    try:
        model = f.get("component_model")
        if model not in RULES:
            return None
        fields = ("platform", "sport", "stat", "scope", "history_scope")
        if (tuple(f[k] for k in fields) != RULES[model] or f["model_version"] != "expansion-components-v1"
                or f.get("settlement_scope") not in (None, "regulation") or f.get("settle_scopes")
                or not _HASH.fullmatch(f["id"]) or not _HASH.fullmatch(f["offer_revision"])
                or not isinstance(f["offer_id"], str) or not f["offer_id"].strip()
                or type(f["line"]) not in (float, int) or not math.isfinite(f["line"])
                or f["side"] not in ("over", "under")):
            return None
        made, start = [datetime.fromisoformat(f[k].replace("Z", "+00:00")) for k in ("made_at", "start")]
        if not made.tzinfo or not start.tzinfo or made >= start:
            return None
        ident = f["identity"]
        comp, eid, pid = (ident[k] for k in ("competition", "event_id", "player_id"))
        league = "soccer" if f["sport"] == "soccer" else comp
        if ((f["sport"] == "tennis") != (comp in ("atp", "wta"))
                or not re.fullmatch(r"[a-z0-9._-]+", comp)
                or not re.fullmatch(rf"{league}:espn:{re.escape(comp)}:[0-9]+:[0-9]+", eid)
                or not re.fullmatch(rf"{league}:player:espn:[0-9]+", pid)):
            return None
        best = _format(f, comp) if f["sport"] == "tennis" else None
        return {"rule": model, "forecast_id": f["id"], "offer_id": f["offer_id"], "revision": f["offer_revision"],
                "platform": f["platform"], "sport": f["sport"], "stat": f["stat"], "scope": f["scope"],
                "event_id": eid, "player_id": pid, "start": f["start"], "best_of": best}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
