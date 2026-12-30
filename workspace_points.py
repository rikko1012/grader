"""Display precomputed exact-stat point forecasts without making picks."""
import hashlib
import json
import math
import os

VERSION = "history-p1"


def attach(record, point):
    """Preserve every existing forecast and restriction, including unavailable sides."""
    if not isinstance(point, dict) or point.get("model") != VERSION:
        return
    sc, ev, offer = record.get("scout") or {}, record.get("event") or {}, record.get("offer") or {}
    value, n = point.get("projection"), point.get("n")
    if (record.get("stale") or record.get("dota_estimate") or ev.get("status") != "scheduled"
            or sc.get("chance_withheld") or sc.get("uncalibrated") or sc.get("side")
            or any(sc.get(k) is not None for k in ("grade","projection","p_side","p_over","p_under","forecast_at"))
            or not any((offer.get(s) or {}).get("offered") for s in ("over", "under"))
            or type(n) is not int or not 3 <= n <= 20
            or type(value) not in (float, int) or not math.isfinite(value)):
        return
    record["point_estimate"] = {k:point[k] for k in ("model","projection","n","through") if k in point}
    if record.get("sport")=="nfl" and record.get("inventory_only") and point.get("previous_clubs_only") is True:
        record["point_estimate"]["previous_clubs_only"] = True


# proj-1227: a sport model beside ns-base-3 for the lines that one does not forecast. The sports service puts its numbers for this very
# line on the row; the chance is the model's, the letter follows from it, the stake is always 0U. {model: (switch, sport, {(period, stat): words})}
_FIRST = ("His expected goals from the last {n} games, as a share of the goals expected in this game. "
          "The listed skaters of a game together never pass 100%.")
_SHOTS = "Ice time and first-period shots a minute from the last {n} games."
_YARDS = "Volume and yards a play from the last {n} games. Half of his games should land above the projection."
_TD = "Touches and touchdowns a touch from the last {n} games, and the opponent."
_SPAN = "Full-game volume from the last {n} games and the usual share of this period. Half of his games should land above the projection."
FORECASTS = {"nhl-first-1": ("SPORTS_PROJ_NHLFIRST_1227", "nhl", {("full_game", "first_goal_scorer"): _FIRST}),
             "nhl-shots1p-1": ("SPORTS_PROJ_NHL1P_1227", "nhl", {("first_period", "shots_on_goal"): _SHOTS}),
             "cfb-yards-1": ("SPORTS_PROJ_CFBYARDS_1227", "cfb", {("full_game", s): _YARDS for s in ("rush_yds", "rec_yds")}),
             "cfb-td-1": ("SPORTS_PROJ_CFBTD_1227", "cfb", {
                 ("full_game", "rush_rec_td"): _TD, ("first_half", "rec_td"): _TD, ("first_half", "rush_td"): _TD,
                 ("full_game", "first_td_scorer"): "His share of the touchdowns expected in this game, from the last {n} games. "
                                                   "The listed players of a game together never pass 100%."}),
             "cfb-span-1": ("SPORTS_PROJ_CFBPERIODS_1227", "cfb", {(p, s): _SPAN for p, s in (("first_half", "rush_yds"),)})}

# False: not proven on settled lines yet, so its rows carry no better letter than recent games alone can give (grade_every._no_better).
# True lifts that for the one part, and the limit below with it.
PROVEN = {"nhl-first-1": False, "nhl-shots1p-1": False, "cfb-yards-1": False, "cfb-td-1": False, "cfb-span-1": False}

# An unproven projection prints no pick this sure. From here on the whole prop keeps today's reading, on every app (the packet's `top` is the
# highest chance of a pick over the prop's standard lines): one prop, one source. Read as it is printed, 0.1% steps.
UNPROVEN_LIMIT = .60


def too_sure(model, p):
    return PROVEN.get(model) is False and round(p, 3) >= UNPROVEN_LIMIT


NO_STAKE = "The model gives this line no stake. Stake 0U."


def forecast(record, packet):
    """Set the record's model forecast from the packet of its row. -> True when it was used; a damaged or a too sure one leaves the row as it was."""
    try:
        switch, sport, lines = FORECASTS[packet["model"]]
        sc, m, o = record["scout"], record["market"], record["offer"]
        ps, n, mid = [packet[k] for k in ("p_over", "p_under", "p_push")], packet["games"], packet["projection"]
        fine = lambda v: type(v) in (int, float) and math.isfinite(v)
        if (str(os.environ.get(switch, "1")).strip().lower() in ("0", "false", "off", "no")
                or record["sport"] != sport or (m["period"], m["stat"]) not in lines
                or packet["stat"] != m["stat"] or packet.get("scope", "full_game") != m["period"] or packet["line"] != o["line"] or not isinstance(packet["at"], str)
                or not all(fine(p) and 0 <= p <= 1 for p in ps) or abs(sum(ps) - 1) > 1e-5 or ps[2] >= 1
                or not fine(packet.get("top", 0)) or not fine(mid) or mid < 0 or type(n) is not int or not 3 <= n <= 40
                or sc.get("side") or sc.get("grade") or sc.get("projection") is not None):
            return False
    except (KeyError, TypeError, AttributeError):
        return False
    decided = 1 - ps[2]
    over, under = ps[0] / decided, ps[1] / decided
    side = "over" if over > under else "under" if under > over else None
    side = side if side and o[side]["offered"] else None
    if too_sure(packet["model"], max(packet.get("top", 0), (over if side == "over" else under) if side else 0)):
        return False
    text = lines[m["period"], m["stat"]].format(n=n)
    rev = hashlib.sha256(json.dumps([packet["model"], mid, n, o["line"], ps]).encode()).hexdigest()[:20]
    sc.update(side=side, p_side=(over if side == "over" else under) if side else None, p_over=over, p_under=under, p_push=ps[2],
              projection=mid, read_rev="proj-" + rev, model_version=packet["model"], forecast_at=packet["at"],
              units=0.0, units_model=0.0, no_stake="model_zero", stake_reason=NO_STAKE,
              hold={"short": "Model estimate", "reason": text},
              validation={"kind": "model_estimate", "label": "Model estimate", "detail": text})
    return True
