"""CS2 Maps 1-2. Match-price evidence and shared exposure, independent of prop price."""
import math
import os
from collections import defaultdict

import cs2_cm3


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def apply(d, recheck=None):
    """Applied once after matching a series price, before the distribution and grade.
    Leave the underlying cm-2 fit intact for replay. Share the same revised kill
    expectation between kills and the conditional headshot distribution.
    """
    if os.getenv("CS2_MATCH_CONTEXT", "1") != "1" or d.get("scope") != "12":
        return
    prop = d.get("prop")
    pf = d.get("perf")
    if (prop not in ("kills", "hs") or not isinstance(pf, dict) or pf.get("version") not in cs2_cm3.VERSIONS
            or pf.get("error") or pf.get("match_context") or d.get("hltv_transient")):
        return
    price = d.get("p_team_market")
    pv = d.get("odds_provenance") or {}
    if not isinstance(pv, dict):
        return
    age = pv.get("quote_age_s")
    if recheck is not None:
        if (not isinstance(recheck, dict) or recheck.get("result") not in ("changed", "confirmed")
                or recheck.get("transient") or recheck.get("blip")
                or recheck.get("found_selected") != pv.get("selected")
                or recheck.get("used_selected") != pv.get("selected")
                or not pv.get("sig") or recheck.get("found_sig") != pv["sig"]
                or recheck.get("used_sig") != pv["sig"]):
            return
        age = recheck.get("quote_age_s")
    if (d.get("market_quality") not in ("HARD", "SOFT") or not _finite(price) or not .30 < price < .70
            or pv.get("selected") not in ("thunderpick", "polymarket", "oddspapi")
            or pv.get("blip") or not _finite(age) or not 0 <= age <= 900):
        return
    rec = pf.get("cm2_live") or {}
    if not isinstance(rec, dict) or rec.get("model") not in ("cm-2", "cm-2-rounds-1"):
        return
    features = rec.get("features")
    kills, base, sd = pf.get("lambda_kills"), pf.get("lambda"), pf.get("sd")
    if (not isinstance(features, (tuple, list)) or len(features) != 14
            or not all(_finite(x) for x in features)
            or not all(_finite(x) and x > 0 for x in (kills, base, sd)) or kills != rec.get("lambda")):
        return
    share = pf.get("hs_per_kill") if prop == "hs" else 1.
    if not _finite(share) or not 0 < share <= 1 or not math.isclose(base, kills * share):
        return
    from cm2 import FIT
    # Log-link effects add. Retain the first 2.5 log points of suppression
    # and ease at most half the excess when the win market is near even.
    term = sum(FIT["coef"][i] * (features[i] - FIT["mean"][i]) / FIT["std"][i] for i in (2, 13))
    closeness = max(0., 1 - abs(price - .5) / .2)
    shift = min(2., kills * .5 * closeness * max(0., -term - .025))
    if shift < 1e-8:
        return
    total = kills + shift
    adjusted = total * share
    # Do not mutate a shared perf cache or a previously logged forecast.
    d["perf"] = dict(pf, lambda_kills=total, sd=sd * math.sqrt(max(1., adjusted) / max(1., base)),
                     match_context=dict(version="match-context-1", source=pv["selected"], price=price,
                                        age_s=age, opponent_log_effect=term, base_kills=kills,
                                        delta_kills=shift, base_mean=base),
                     **{"lambda": adjusted})


def common_exposure(rows, current_unoffered=None):
    """A full verified 5 vs 5 all on one side is one match-level risk.
    Don't count repeated lines, alternate variants, other books or periods.
    """
    groups = defaultdict(dict)
    for row in rows:
        # A currently graded standard line can expose a common direction even if
        # that side was never sold. It cannot receive a stake. Exclude stale sides.
        unavailable = row.get("unavailable") or row.get("available") is False
        observed = current_unoffered and row.get("unavailable") == current_unoffered
        if (row.get("prop") != "kills" or row.get("scope") != "12" or (unavailable and not observed)
                or row.get("hltv_retry") or row.get("shadow")
                or row.get("state") in ("SCOUT", "UNAVAILABLE") or row.get("side") not in ("More", "Less")
                or row.get("odds_type") in ("goblin", "demon")
                or row.get("line_type") not in (None, "", "standard")):
            continue
        key = exposure_key(row)
        who = row.get("player_id") or row.get("nick")
        team = row.get("team_name") or row.get("team")
        if not key or not who or not team:
            continue
        players = groups[key]
        pid = str(who).strip().casefold()
        value = (str(team).strip().casefold(), row["side"])
        players[pid] = value if players.get(pid, value) == value else None
    risks = {}
    for key, players in groups.items():
        if len(players) != 10 or None in players.values():
            continue
        teams = [v[0] for v in players.values()]
        sides = {v[1] for v in players.values()}
        if len(sides) == 1 and len(set(teams)) == 2 and teams.count(teams[0]) == 5:
            risks[key] = next(iter(sides))
    return risks


def exposure_key(row):
    event = row.get("match_id") or row.get("match_slug")
    if event and row.get("start") and row.get("book"):
        return row["book"], str(event), row["start"]
