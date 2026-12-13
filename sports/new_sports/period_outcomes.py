"""Official numeric endpoints of the PG-09 prospective test, unrelated to account settlement."""

from collections import defaultdict
from . import cod_extra, research, splits
from .period_model import SOURCES, instant, digest, target, same_game_result


def aligned(person, rec, whole, evidence):
    """Reject reschedules, DNP, reversed teams and stale or retracting sources."""
    sport = rec["sport"]
    if any(p.get("context",{}).get("did_not_play") for p in whole):
        return "did_not_play"
    if any(p.get("context",{}).get("completed") is not True for p in whole):
        return "not_final"
    if any(not same_game_result(p, person, sport, SOURCES[sport], evidence)
           or instant(p["observed_at"]) <= instant(rec["issued_at"])
           or instant(p["start"]) != instant(rec["start"]) for p in whole):
        return "revision_or_start"
    if sport == "cfb":
        if (not rec.get("team_tag") or not rec.get("opponent_tag")
                or any((p["team"], p["opponent"]) != (rec["team_tag"],rec["opponent_tag"])
                or str(p["context"].get("opponent_id")) != rec["opponent"] for p in whole)):
            return "teams"
    elif any((str(p["team"]), str(p["opponent"])) != (rec["team"],rec["opponent"]) for p in whole):
        return "teams"
    if sport == "cod" and any(p["context"].get("title_id") != rec["title"] for p in whole):
        return "game_version"


def numeric(rec, boxes, details, scores, observed):
    """Work only from the latest event revisions available at the time of checking."""
    sport, stat, scope = rec["sport"], rec["stat"], rec["scope"]
    eid, people = rec["event"], rec["players"]
    clock = instant(observed)
    by_person = defaultdict(list)
    proof = []
    for p in boxes:
        if p["event_id"] == eid and p["player_id"] in people:
            if sport == "cod" or p["scope"] == "full_game":
                by_person[p["player_id"]].append(p)

    def receipt(state, value=None):
        return {"status": state, "result": value, "evidence": digest(proof)}

    if clock <= instant(rec["start"]):
        return receipt("upcoming")
    if len(people) != (2 if stat == "combo_kills" else 1) or len(set(people)) != len(people):
        return receipt("participants")
    for pid in people:
        rows = by_person.get(pid, [])
        if not rows:
            return receipt("unmatched")
        proof.append(sorted(str(p.get("_revision")) for p in rows))
        if len({p["scope"] for p in rows}) != len(rows):
            return receipt("ambiguous")
        problem = aligned(pid, rec, rows, clock)
        if problem:
            return receipt(problem)
    person = people[0]
    base = by_person[person][0]
    if sport == "cod":
        if scope == "series":
            proof.append(scores.get(eid))
        # Same map validation as input history. The future fixture is now the observation.
        bound = {"event_id":None, "player_id":person, "partner":people[-1]}
        vals = cod_extra.card(rec, bound, by_person.get, rec["title"], observed, scores)
        if len(vals) != 1 or vals[0]["event_id"] != eid:
            return receipt("missing_maps_or_score")
        value = vals[0]["value"]
    elif splits.supported(sport,rec):
        extra = [r for r in details if r["event_id"] == eid and r["player_id"] == person and r["scope"] == splits.SCOPE]
        if not extra:
            return receipt("missing_split")
        if len(extra) != 1:
            return receipt("ambiguous")
        x = extra[0]
        proof.append(str(x.get("_revision")))
        if (not same_game_result(x,person,sport,SOURCES[sport],clock)
                or x["context"].get("base") != splits.binding(base)
                or instant(x["start"]) != instant(base["start"])
                or (x["team"], x["opponent"]) != (base["team"],base["opponent"])):
            return receipt("split_revision")
        value = x["stats"].get(scope+":"+stat)
    else:
        if scope != "full_game":
            return receipt("wrong_scope")
        fields = research.MARKETS[sport].get(stat) or research.LOG_ONLY.get(sport,{}).get(stat)
        if not fields or not all(target(stat,base["stats"].get(k)) for k in fields):
            return receipt("unrecorded")
        value = sum(base["stats"][k] for k in fields)
    if not target(stat,value):
        return receipt("unrecorded")
    return receipt("final",value)
