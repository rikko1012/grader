"""Exact research series for regular props outside the fitted market set.

Read ESPN final boxes and the *same* game's play log off the member path. A
partial game, ambiguous player or disagreement with a recorded total can never
supply a period estimate. These numbers are not settlement or training records.
"""

from collections import Counter, defaultdict
import json
from math import isfinite

from history_point import fantasy, offer_stats

NFL_FIELDS = {
    "rush_yds": "rushing.rushingYards",
    "rush_att": "rushing.rushingAttempts",
    "rush_td": "rushing.rushingTouchdowns",
    "longest_rush": "rushing.longRushing",
    "pass_att": "passing.passingAttempts",
    "pass_cmp": "passing.completions",
    "pass_yds": "passing.passingYards",
    "pass_td": "passing.passingTouchdowns",
    "pass_int": "passing.interceptions",
    "sacks_taken": "passing.sacks",
    "passer_rating": "passing.QBRating",
    "rec": "receiving.receptions",
    "rec_td": "receiving.receivingTouchdowns",
    "rec_yds": "receiving.receivingYards",
    "targets": "receiving.receivingTargets",
    "longest_reception": "receiving.longReception",
    "tackles": "defensive.totalTackles",
    "solo_tackles": "defensive.soloTackles",
    "sacks": "defensive.sacks",
    "punts": "punting.punts",
    "punts_inside_20": "punting.puntsInside20",
    "kicking_points": "kicking.totalKickingPoints",
    "field_goals": "kicking.fieldGoalsMade",
    "fg_att": "kicking.fieldGoalAttempts",
    "xp_att": "kicking.extraPointAttempts",
    "extra_points": "kicking.extraPointsMade",
    "fumbles_lost": "fumbles.fumblesLost",
    "defensive_ints": "interceptions.interceptions",
}
NBA_FIELDS = {
    **{k: k for k in ("points", "assists", "rebounds", "steals", "blocks", "turnovers")},
    "threes": "threePointFieldGoalsMade",
}
NBA_SUMS = {
    "pra": ("points", "rebounds", "assists"),
    "pa": ("points", "assists"),
    "pr": ("points", "rebounds"),
    "ra": ("rebounds", "assists"),
    "stocks": ("steals", "blocks"),
}
NFL_SUMS = {
    "rush_rec_yds": ("rush_yds", "rec_yds"),
    "pass_rush_yds": ("pass_yds", "rush_yds"),
    "rush_rec_td": ("rush_td", "rec_td"),
    "pass_rush_rec_td": ("rush_td", "rec_td", "pass_td"),
}
CATEGORIES = ("points", "rebounds", "assists", "steals", "blocks")
PERIODS = {"q1": (1,), "q2": (2,), "q3": (3,), "q4": (4,), "first_half": (1, 2), "second_half": (3, 4)}
RECEIVED = ("Passing Touchdown", "Pass Reception")
THROWN = (*RECEIVED, "Pass Incompletion", "Pass Interception Return", "Interception Return Touchdown")
RAN = ("Rush", "Rushing Touchdown")
SNAP = frozenset((*THROWN, *RAN, "Sack"))


def number(x):
    return type(x) in (int, float) and isfinite(x)


def add_components(league, stats):
    for k, terms in (NFL_SUMS if league == "nfl" else NBA_SUMS).items():
        if all(v in stats for v in terms):
            stats[k] = sum(stats[v] for v in terms)


def box(league, facts):
    fields = NFL_FIELDS if league == "nfl" else NBA_FIELDS
    stats = {k: facts[f] for k, f in fields.items() if number(facts.get(f))}
    if league == "nfl":
        if "tackles" in stats and "solo_tackles" in stats and stats["tackles"] >= stats["solo_tackles"]:
            stats["defensive_assists"] = stats["tackles"] - stats["solo_tackles"]
        if "pass_cmp" in stats and stats.get("pass_att", 0) > 0:
            stats["completion_pct"] = round(100 * stats["pass_cmp"] / stats["pass_att"], 2)
        if "rush_yds" in stats and stats.get("rush_att", 0) > 0:
            stats["yards_per_carry"] = round(stats["rush_yds"] / stats["rush_att"], 2)
    elif all(k in stats for k in CATEGORIES):
        tens = sum(stats[k] >= 10 for k in CATEGORIES)
        stats["double_double"] = int(tens >= 2)
        stats["triple_double"] = int(tens >= 3)
    add_components(league, stats)
    return stats


def valid_plays(plays, expected):
    """Only complete ordered logs with unique play identities can produce splits."""
    if not plays or len(plays) != expected:
        return False
    if {1, 2, 3, 4} - {p.get("period") for p in plays}:
        return False
    if len({p.get("play_id") for p in plays}) != len(plays) or not all(
        p.get("play_id") and type(p.get("period")) is int for p in plays
    ):
        return False
    return all(number(p.get("seq")) and p["period"] > 0 for p in plays) and all(
        a["seq"] < b["seq"] and a["period"] <= b["period"] for a, b in zip(plays, plays[1:])
    )


def _presence(appeared, roles, period):
    for role in ("passer", "receiver", "rusher"):
        for athlete in roles.get(role, ()):
            appeared[athlete].add(period)


def _clean_before(total, series, part, flagged, by_q, extra):
    """A later bad yardage must not erase a player's verified first carry or Q1.

    The event feed reports the *play's* net gain on some accepted penalties
    and lost fumbles. Only use earlier, unchanged snaps. Never use a yardage
    inferred by subtraction in any result. The final totals, designation,
    count, and TD ledger must allow exactly one exceptional play.
    """
    if len(flagged) != 1:
        return
    i = flagged[0]
    q, _, scored = series[i]
    yards = total.get(part + "_yds")
    if (scored or not number(yards) or int(yards) != yards
            or any(y != int(y) or abs(y) > 99 for _, y, _ in series)):
        return
    rest = [v for idx, (_,v,_) in enumerate(series) if idx != i]
    balance = yards - sum(rest)
    if not -99 <= balance <= 99:
        return
    longest = total.get({"rush":"longest_rush","rec":"longest_reception","pass":"longest_completion"}[part])
    if (longest is not None and longest != max([balance, *rest])) or (part == "rush" and longest is None):
        return
    if part == "rush" and i > 0:
        extra[offer_stats.FIRST_RUSH] = series[0][1]
        if i >= 5:
            extra["first_5_rush"] = sum(p[1] for p in series[:5])
    if part == "rec" and i > 0:
        extra["first_reception_yds"] = series[0][1]
    for scope, periods in PERIODS.items():
        if max(periods) >= q:
            continue
        section = [p for p in series[:i] if p[0] in periods]
        by_q[scope][{"rush":"rush_att","rec":"rec","pass":"pass_cmp"}[part]] = len(section)
        by_q[scope][part + "_yds"] = sum(p[1] for p in section)
        by_q[scope][part + "_td"] = sum(p[2] for p in section)


def _first_carry(total, series, recoveries, flagged):
    """Return the observed first carry only. The later recovery has no usable split."""
    if not series or len(recoveries) != 1 or len(series) + 1 != total.get("rush_att"):
        return
    before, self_fumble, net = recoveries[0]
    if (not before or 0 in flagged or not number(net) or net != int(net) or abs(net) > 99
            or sum(td for _, _, td in series) != total.get("rush_td")
            or any(y != int(y) or abs(y) > 99 for _, y, _ in series)):
        return
    # Use the recorded net only to cross-check a self-recovery. For an
    # aborted exchange the rusher recovered another player's fumble. All
    # regular yards must already agree with the box. Never subtract a gain.
    yards = [y for _, y, _ in series]
    if self_fumble:
        yards.append(net)
    if sum(yards) == total.get("rush_yds") and max(yards) == total.get("longest_rush"):
        return series[0][1]


def football(plays, boxes, *, with_fantasy=False, parts=False):
    # Use provider roles, never text abbreviations. Bind counts AND yardage
    # to the official final before assigning anything to a quarter.
    log = defaultdict(lambda: defaultdict(list))
    anomalies = defaultdict(list)
    rush_recoveries = defaultdict(list)
    pass_recoveries, interceptions = Counter(), Counter()
    checked = None
    appeared = defaultdict(set)
    first_td = None
    for p in plays:
        kind = p["type"]
        td = "Touchdown" in (kind or "") or str(p.get("scoring_type")).lower() == "touchdown"
        fumble = kind in ("Fumble Recovery (Own)", "Fumble Recovery (Opponent)")
        if not td and not fumble and kind not in RAN and kind not in THROWN and not (with_fantasy and kind == "Sack"):
            continue
        roles = defaultdict(list)
        for a in json.loads(p["athletes"] or "[]"):
            if a.get("id"):
                roles[a.get("role")].append(str(a["id"]))

        def single(k):
            return roles[k][0] if len(roles[k]) == 1 else None

        # A terminal recovery can hide an earlier play type. Preserve only
        # an untouched first rush or the count of pass attempts needed to
        # validate quarter yardage. No recovery net enters any statistic.
        if kind in ("Pass Interception Return", "Interception Return Touchdown"):
            interceptions[single("passer")] += 1
        if (kind == "Fumble Recovery (Own)" and not td and not p.get("scoring")
                and not p.get("penalty") and not roles["lateral"] and not roles["receiver"]
                and not roles["kicker"] and not roles["punter"] and not roles["scorer"]
                and single("fumbler") and single("recoverer")):
            if checked is None:
                checked = valid_plays(plays, len(plays))
            carrier, passer = single("rusher"), single("passer")
            if (checked and carrier == single("recoverer") and not roles["passer"]
                    and not roles["returner"] and not roles["passDefender"]):
                rush_recoveries[carrier].append((len(log[carrier]["rush"]), single("fumbler") == carrier, p.get("yards")))
            if (checked and passer and not roles["rusher"] and single("recoverer") != passer
                    and single("fumbler") == single("passDefender") == single("returner") != passer):
                pass_recoveries[passer] += 1

        # A completion can be filed under its terminal fumble. Require a
        # unique passer and receiver on the same play. A recovery on a run,
        # sack, lateral or special team play cannot establish a reception.
        if fumble:
            if (td or p.get("scoring") or p.get("penalty") or not single("passer") or not single("receiver")
                    or single("passer") == single("receiver") or roles["rusher"] or roles["lateral"]
                    or single("fumbler") not in (single("receiver"), single("passer"))):
                continue
            if checked is None:
                checked = valid_plays(plays, len(plays))
            if not checked:
                continue
            kind = "Pass Reception"
        if td and first_td is None:
            first_td = single("scorer") or False
        if with_fantasy and kind in SNAP:
            _presence(appeared, roles, p["period"])
        y = p.get("yards")
        if not number(y):
            continue
        q = p["period"]
        if kind in RAN and single("rusher"):
            if p.get("penalty"):
                anomalies[single("rusher"), "rush"].append(len(log[single("rusher")]["rush"]))
            log[single("rusher")]["rush"].append((q, y, int(kind == "Rushing Touchdown")))
        if kind in THROWN and single("passer"):
            log[single("passer")]["attempt"].append((q, int(kind in RECEIVED)))
            if kind in RECEIVED:
                if fumble or p.get("penalty"):
                    anomalies[single("passer"), "pass"].append(len(log[single("passer")]["pass"]))
                log[single("passer")]["pass"].append((q, y, int(kind == "Passing Touchdown")))
        if kind in RECEIVED and single("receiver"):
            if fumble or p.get("penalty"):
                anomalies[single("receiver"), "rec"].append(len(log[single("receiver")]["rec"]))
            log[single("receiver")]["rec"].append((q, y, int(kind == "Passing Touchdown")))

    out = {}
    for pid, total in boxes.items():
        groups = log.get(pid, {})
        if not any(k in total for k in ("rush_att", "pass_att", "targets", "rec")):
            continue
        extra = {}
        if first_td:
            extra["first_td_scorer"] = int(first_td == pid)
        by_q = defaultdict(dict)
        for part, check in (("rush", "rush_att"), ("rec", "rec"), ("pass", "pass_cmp")):
            series = groups.get(part, ())
            yds = part + "_yds"
            scores = part + "_td"
            if (
                len(series) != total.get(check)
                or sum(p[2] for p in series) != total.get(scores)
            ):
                continue
            if sum(p[1] for p in series) != total.get(yds):
                flagged = anomalies.get((pid, part))
                if flagged:
                    if checked is None:
                        checked = valid_plays(plays, len(plays))
                    if checked and (part != "pass" or total.get("pass_att") == len(groups.get("attempt", ()))):
                        _clean_before(total, series, part, flagged, by_q, extra)
                continue
            if part == "pass" and series:
                extra["longest_completion"] = max(r[1] for r in series)
            if part == "rush" and series and all(y == int(y) for _, y, _ in series):
                extra[offer_stats.FIRST_RUSH] = series[0][1]
            if part == "rush" and len(series) >= 5:
                extra["first_5_rush"] = sum(r[1] for r in series[:5])
            if part == "rec" and series:
                extra["first_reception_yds"] = series[0][1]
            attempts = groups.get("attempt", ())
            if (
                part == "pass"
                and len(attempts) == total.get("pass_att")
                and sum(v for _, v in attempts) == len(series)
            ):
                if len(attempts) >= 10:
                    extra["first_10_cmp"] = sum(v for _, v in attempts[:10])
                streak = longest = 0
                for _, v in attempts:
                    streak = streak + 1 if v else 0
                    longest = max(streak, longest)
                extra["consecutive_cmp"] = longest
            for scope, periods in PERIODS.items():
                period = [r for r in series if r[0] in periods]
                by_q[scope][check] = len(period)
                by_q[scope][yds] = sum(r[1] for r in period)
                by_q[scope][scores] = sum(r[2] for r in period)
        if pid in rush_recoveries and offer_stats.FIRST_RUSH not in extra:
            carry = _first_carry(total, groups.get("rush"), rush_recoveries[pid], anomalies.get((pid, "rush"), ()))
            if carry is not None:
                extra[offer_stats.FIRST_RUSH] = carry
        for name, key, low, n in (
            (offer_stats.PASS_20, "pass_yds", 20, 4),
            ("q25_pass", "pass_yds", 25, 4),
            (offer_stats.PASS_30, "pass_yds", 30, 4),
            ("q5_rush", "rush_yds", 5, 4),
            ("q1_reception", "rec", 1, 4),
            ("h25_rush", "rush_yds", 25, 2),
            ("h25_rec", "rec_yds", 25, 2),
            ("h100_pass", "pass_yds", 100, 2),
        ):
            periods = ("q1", "q2", "q3", "q4") if n == 4 else ("first_half", "second_half")
            if all(key in by_q[v] for v in periods):
                if name in (offer_stats.PASS_20, offer_stats.PASS_30):
                    # Never call a game with no pass attempts a zero. Omit a
                    # game if folding overtime into Q4 would change the count.
                    final_q = by_q["q4"][key]
                    overtime = sum(y for q, y, _ in groups.get("pass", ()) if q > 4)
                    attempts = groups.get("attempt", ())
                    recovered = (pass_recoveries[pid] == 1 and not interceptions[pid]
                                 and total.get("pass_int") == 1 and len(attempts) + 1 == total.get("pass_att"))
                    if (not attempts or (not recovered and len(attempts) != total.get("pass_att"))
                            or sum(v for _, v in attempts) != len(groups.get("pass", ()))
                            or any(y != int(y) for _, y, _ in groups.get("pass", ()))
                            or (final_q >= low) != (final_q + overtime >= low)):
                        continue
                extra[name] = sum(by_q[v][key] >= low for v in periods)
        for stats in by_q.values():
            add_components("nfl", stats)
        out[pid] = {"full_game": extra, **by_q}
    if with_fantasy:
        football_scores(plays, boxes, out, appeared=appeared, parts=parts)
    return out


def basketball(plays, boxes, starters, parts=False):
    from . import nba_observed as nba

    extra = nba.extra_enabled() and nba.enabled() and any(
        nba.PP_SCORE in item or nba.KEYS["fg2m"] in item for item in boxes.values()
    )
    bad_finish = set()
    observed = defaultdict(set)
    for pid in starters:
        observed[pid].add(1)
    totals = defaultdict(Counter)
    qtr = defaultdict(lambda: defaultdict(Counter))

    def add(pid, quarter, key, n=1):
        totals[pid][key] += n
        qtr[pid][quarter][key] += n

    for p in plays:
        participants = [str(x["id"]) for x in json.loads(p["athletes"] or "[]") if x.get("id")]
        if not participants:
            continue
        q = p["period"]
        for pid in participants:
            observed[pid].add(q)
        who = participants[0]
        text = p.get("text")
        text = text.lower() if isinstance(text, str) else ""
        if extra:
            kind = p.get("type")
            kind = kind.lower() if isinstance(kind, str) else ""
            if "turnover" in kind or kind == "traveling":
                add(who, q, "turnovers")
                if len(participants) == 2 and " steals" in text:
                    add(participants[1], q, "steals")
            if p.get("shooting") and not p.get("scoring") and len(participants) == 2 and " blocks " in text:
                add(participants[1], q, "blocks")
            if p.get("scoring") and p.get("shooting") and p.get("score_value") == 2:
                add(who, q, "twos")
                if not kind or not text or ("dunk" in kind) != ("dunk" in text):
                    bad_finish.add(who)
                elif "dunk" in kind:
                    add(who, q, "dunks")
        if p.get("scoring") and p["score_value"] in (1, 2, 3) and p.get("shooting"):
            add(who, q, "points", p["score_value"])
            if p["score_value"] == 3:
                add(who, q, "threes")
            if len(participants) == 2 and "assist" in text:
                add(participants[1], q, "assists")
        elif p.get("type") in ("Defensive Rebound", "Offensive Rebound"):
            add(who, q, "rebounds")
    out = {}
    for pid, box_stats in boxes.items():
        bound = [k for k in ("points", "assists", "rebounds", "threes") if totals[pid][k] == box_stats.get(k)]
        out[pid] = {}
        for scope, periods in PERIODS.items():
            if not observed[pid].intersection(periods):
                continue
            vals = {k: sum(qtr[pid][i][k] for i in periods) for k in bound}
            add_components("nba", vals)
            out[pid][scope] = vals
        if extra:
            # Use every period, including overtime, to reconcile to the final.
            # A stat from a different period can never fill in a missed event.
            if (nba.DUNKS in nba.ADDED and pid not in bad_finish
                    and totals[pid]["twos"] == box_stats.get(nba.KEYS["fg2m"])
                    and "points" in bound and "threes" in bound and observed[pid]):
                out[pid]["full_game"] = {nba.DUNKS: totals[pid]["dunks"]}
            half = out[pid].get("first_half")
            six = ("points", "rebounds", "assists", "blocks", "steals", "turnovers")
            if half is not None and nba.PP_SCORE in box_stats and all(
                totals[pid][k] == box_stats.get(k) for k in six
            ):
                first = {k: sum(qtr[pid][i][k] for i in (1, 2)) for k in six}
                half[nba.PP_SCORE] = nba.fantasy(first)
                if parts:
                    half["_parts"] = [first[k] for k, _, _ in fantasy.NBA]
    return out


def reconcile(boxes, players, teams):
    """A sparse field is zero only if the entire nonnegative team total has
    already been assigned to reported players. Missing logs never count.
    """
    valid = {}
    for club, team in teams.items():
        ids = {pid for pid, r in players.items() if r["team_id"] == club}
        other = team["opp"]
        totals = team["stats"]
        against = teams.get(other, {}).get("stats", {})
        if not ids or not against or other == club or teams[other].get("opp") != club:
            continue

        def complete(key, expected):
            values = [boxes[p][key] for p in ids if key in boxes[p]]
            return (
                number(expected)
                and expected >= 0
                and int(expected) == expected
                and all(v >= 0 and int(v) == v for v in values)
                and sum(values) == expected
            )

        rush = complete("rush_att", totals.get("rushingAttempts"))
        rec = complete("rec", totals.get("completions"))
        passers = complete("pass_att", totals.get("passingAttempts"))
        picks = complete("defensive_ints", against.get("interceptions"))
        lost = complete("fumbles_lost", totals.get("fumblesLost"))
        for pid in ids:
            x = boxes[pid]
            if picks and "tackles" in x:
                x.setdefault("defensive_ints", 0)
            elif not picks:
                x.pop("defensive_ints", None)
            offensive = any(x.get(k, 0) > 0 for k in ("pass_att", "rush_att", "targets", "rec"))
            if not offensive:
                continue
            if lost:
                x.setdefault("fumbles_lost", 0)
            else:
                x.pop("fumbles_lost", None)
            if rush and not x.get("rush_att") and not x.get("rush_yds"):
                for field in ("rush_td", "rush_att", "rush_yds"):
                    x.setdefault(field, 0)
            if rec and not x.get("rec") and not x.get("rec_yds"):
                for field in ("rec_td", "rec", "rec_yds"):
                    x.setdefault(field, 0)
            if passers and not x.get("pass_att") and not x.get("pass_yds"):
                for field in ("pass_td", "pass_att", "pass_cmp", "pass_yds", "pass_int"):
                    x.setdefault(field, 0)
            add_components("nfl", x)
            valid[pid] = True
    return valid


def _valid_offense(stats):
    for k in ("rush_att", "pass_att", "pass_cmp", "targets"):
        if k in stats and (not number(stats[k]) or stats[k] < 0 or int(stats[k]) != stats[k]):
            return False
    attempts, catches = stats.get("pass_att", 0), stats.get("pass_cmp", 0)
    return (
        stats["pass_td"] <= catches <= attempts - stats["pass_int"]
        and (catches > 0 or stats["pass_yds"] == 0)
        and stats["rush_td"] <= stats.get("rush_att", 0)
        and (stats.get("rush_att", 0) > 0 or stats["rush_yds"] == 0)
        and stats["rec_td"] <= stats["rec"] <= stats.get("targets", stats["rec"])
        and (stats["rec"] > 0 or stats["rec_yds"] == 0)
        and stats["rush_td"] + stats["rec_td"] == stats["rush_rec_td"]
    )


def football_scores(plays, boxes, extra, *, appeared=None, parts=False):
    """NFL fantasy from the same final box and verified scoring events.

    PrizePicks full PPR and Underdog Pick'em half PPR have different fumble
    and special-teams rules. See docs/period-inventory.md for provider sources.
    """
    # Split the scoring extras out of the normal yards. An interception, fumble,
    # conversion or special score must be attached to its actual play/period.
    import re

    scores = defaultdict(lambda: defaultdict(Counter))
    bad = set()
    collect_presence = appeared is None
    if collect_presence:
        appeared = defaultdict(set)
    unknown_conversions = False
    tds = defaultdict(Counter)
    lengths, unverified = defaultdict(list), set()
    for p in plays:
        kind = p["type"] or ""
        td = p.get("scoring_type") == "touchdown" or "Touchdown" in kind
        kick = kind in ("Field Goal Good", "Field Goal Missed", "Blocked Field Goal")
        interception = kind in ("Pass Interception Return", "Interception Return Touchdown")
        snap = collect_presence and kind in SNAP
        if not (td or kick or interception or "Fumble" in kind or snap):
            continue
        roles = defaultdict(list)
        for a in json.loads(p["athletes"] or "[]"):
            if a.get("id"):
                roles[a.get("role")].append(str(a["id"]))

        def only(role):
            rr = roles[role]
            return rr[0] if len(rr) == 1 else None

        q = p["period"]
        text = (p.get("text") or "").upper()
        if snap:
            _presence(appeared, roles, q)
        if interception:
            scores[only("passer")][q]["pass_int"] += 1
        if "Fumble" in kind and ("Opponent" in kind or "Opp" in kind):
            scores[only("fumbler")][q]["fumbles_lost"] += 1
            if any(part in text.partition("FUMBLE")[0] for part in ("PUNT", "KICK", "FIELD GOAL")):
                bad.add(only("fumbler"))
        if kick:
            kicker = only("kicker")
            entry = scores[kicker][q]
            entry["fg_att"] += 1
            if p.get("penalty") or not kicker or (kind == "Field Goal Good" and only("scorer") != kicker):
                unverified.add(kicker)
            if kind == "Field Goal Good":
                length = p.get("yards")
                if not number(length) or length != int(length) or not 10 <= length <= 85:
                    bad.add(kicker)
                else:
                    entry["fg"] += 1
                    lengths[kicker].append(int(length))
                    entry["kick"] += 5 if length >= 50 else 4 if length >= 40 else 3
                    if parts:
                        entry["fg_50_plus" if length >= 50 else "fg_40_49" if length >= 40 else "fg_0_39"] += 1
            else:
                entry["kick"] -= 1
        if not td:
            continue
        scorer = only("scorer")
        if kind in ("Passing Touchdown", "Rushing Touchdown"):
            tds[scorer]["rush_rec_td"] += 1
            if kind == "Passing Touchdown":
                tds[only("passer")]["pass_td"] += 1
        elif kind in (
            "Kickoff Return Touchdown",
            "Punt Return Touchdown",
            "Field Goal Return Touchdown",
        ):
            if not scorer:
                unknown_conversions = True
            scores[scorer][q]["return_points"] += 6
            if parts:
                scores[scorer][q]["return_td"] += 1
        elif kind == "Fumble Recovery (Own)":
            if not scorer:
                unknown_conversions = True
            elif any(part in text.partition("TOUCHDOWN")[0] for part in ("PUNT", "KICK", "FIELD GOAL")):
                bad.add(scorer)
            else:
                scores[scorer][q]["extra"] += 6
                if parts:
                    scores[scorer][q]["recovery_td"] += 1
        elif kind not in (
            "Interception Return Touchdown",
            "Sack Opp Fumble Recovery",
            "Fumble Recovery (Opponent)",
        ):
            # Ambiguous recoveries or other scoring are not silently ignored.
            if scorer:
                bad.add(scorer)
            else:
                unknown_conversions = True
        if re.search(r"(?:TWO|2)[ -]POINT (?:CONVERSION|ATTEMPT)", text):
            if "ATTEMPT SUCCEEDS" in text or "ATTEMPT IS GOOD" in text:
                actors = {only("patScorer")}
                if " PASS " in text.split("CONVERSION")[-1]:
                    actors.add(only("patPasser"))
                if None in actors:
                    unknown_conversions = True
                for pid in actors:
                    scores[pid][q]["extra"] += 2
                    if parts:
                        scores[pid][q]["two_pt"] += 1
            elif "ATTEMPT FAILS" not in text:
                unknown_conversions = True
        elif only("kicker") or only("patScorer"):
            pid = only("kicker") or only("patScorer")
            e = scores[pid][q]
            e["xp_att"] += 1
            if re.search(r"EXTRA POINT (?:IS )?GOOD", text):
                e["xp"] += 1
                e["kick"] += 1
            elif "NO GOOD" in text or "BLOCKED" in text or "MISSED" in text:
                e["kick"] -= 1
            else:
                bad.add(pid)

    for pid, stats in boxes.items():
        if pid in bad:
            continue
        events = scores[pid]

        def counts(periods):
            # Counter addition discards negative values. A missed kick must
            # still reduce the total even when another quarter is positive.
            result = Counter()
            for q in periods:
                result.update(events[q])
            return result

        full = counts(list(events))

        def save(scope, value, stat=offer_stats.PP_NFL):
            extra.setdefault(pid, {}).setdefault(scope, {})[stat] = round(value, 2)

        if "field_goals" in stats:
            if not all(
                number(stats.get(k)) and stats[k] == full[v]
                for k, v in (
                    ("field_goals", "fg"),
                    ("fg_att", "fg_att"),
                    ("extra_points", "xp"),
                    ("xp_att", "xp_att"),
                )
            ):
                continue
            if parts and pid not in unverified and full["fg_att"]:
                # Retain exact made distances and half counts only after the
                # final attempts, makes, PATs and corresponding roles agree.
                halves = [counts((1, 2)), counts((3, 4))]
                extra.setdefault(pid, {}).setdefault("full_game", {})["_fg"] = [
                    lengths[pid], [h["fg"] if h["fg_att"] or h["xp_att"] else None for h in halves],
                    any(q > 4 and s["fg"] for q, s in events.items())]
            for scope in ("full_game", "first_half", "q1"):
                period = full if scope == "full_game" else counts(PERIODS[scope])
                if period["fg_att"] or period["xp_att"]:
                    save(scope, period["kick"])
                    if parts:
                        extra[pid][scope]["_parts"] = [
                            period["fg_0_39"], period["fg_40_49"], period["fg_50_plus"], period["xp"],
                            period["fg_att"] - period["fg"], period["xp_att"] - period["xp"]]
            continue
        keys = ("pass_yds", "pass_td", "rush_yds", "rush_td", "rec", "rec_yds", "rec_td")
        if (
            unknown_conversions
            or not any(stats.get(k, 0) > 0 for k in ("rush_att", "pass_att", "rec", "targets"))
            or not all(number(stats.get(k)) and stats[k] == int(stats[k])
                       and (k.endswith("_yds") or stats[k] >= 0)
                       for k in (*keys, "pass_int", "fumbles_lost", "rush_rec_td"))
            or not _valid_offense(stats)
            or not all(full[k] == stats.get(k) for k in ("pass_int", "fumbles_lost"))
            or not all(tds[pid][k] == stats.get(k) for k in ("pass_td", "rush_rec_td"))
        ):
            continue

        def save_offense(scope, d, events):
            # Keep integer hundredths through the last operation. A catch
            # and a lost fumble each count differently on the two books.
            common = (4 * d["pass_yds"] + 400 * d["pass_td"]
                      + 10 * (d["rush_yds"] + d["rec_yds"])
                      + 600 * (d["rush_td"] + d["rec_td"])
                      + 100 * (events["extra"] - events["pass_int"]))
            pp = common + 100 * (d["rec"] - events["fumbles_lost"] + events["return_points"])
            save(scope, pp / 100)
            if parts:
                # The UD vector drops the last column, a return TD. Never
                # derive either event count from a residual fantasy score.
                extra[pid][scope]["_parts"] = [
                    d[k] if k in keys else events[k] for k, _, _ in fantasy.PP_OFFENSE]
            if scope == "full_game":
                ud = common + 50 * d["rec"] - 200 * events["fumbles_lost"]
                save(scope, ud / 100, offer_stats.UD_POINTS)

        save_offense("full_game", stats, full)
        for scope in ("first_half", "q1"):
            qs = PERIODS[scope]
            detail = extra.get(pid, {}).get(scope, {})
            if all(k in detail for k in keys) and appeared[pid].intersection(qs):
                save_offense(scope, detail, counts(qs))


# Backwards-compatible name for offline consumers of the PrizePicks routine.
pp_scores = football_scores
