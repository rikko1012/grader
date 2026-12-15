"""Private CFB receiving comparison, frozen before the first prospective capture."""

from collections import Counter

from forecast_feedback import opportunity as op

from . import period_model as proof
from . import splits

MARKETS = frozenset({"rec", "rec_yds", "rec_td"})
PERIODS = frozenset({"full_game", "first_half", "q1"})
PASS = ("pass_att", "pass_cmp", "pass_yds", "pass_td")
CATCH = ("rec", "rec_yds", "rec_td")


def _complete(stats, fields):
    return all(splits.whole(stats.get(k)) and (k.endswith("_yds") or stats[k] >= 0) for k in fields)


def team_box(boxes, event, start, team, tag, opponent, cutoff):
    """Check the two-team event and independently sum its observed passing and receiving lines.

    Output is small enough to cache per team and event. Never reconstruct an
    omitted receiver from a missing row, or credit only the starting passer.
    """
    if not boxes or len(boxes) >= 2000 or not tag or not opponent or tag == opponent:
        return None
    totals, receivers, ids, revisions, tags = Counter(), {}, set(), [], set()
    owners = {tag: set(), opponent: set()}
    for r in boxes:
        pid = r["player_id"]
        if (
            r["event_id"] != event
            or r["scope"] != "full_game"
            or not pid.startswith("cfb:espn:")
            or not proof.same_game_result(r, pid, "cfb", "espn", cutoff)
            or pid in ids
            or proof.instant(r["start"]) != proof.instant(start)
            or {r["team"], r["opponent"]} != {tag, opponent}
        ):
            return None
        ids.add(pid)
        tags.add(r["team"])
        revisions.append((pid, r["_revision"], r["known_at"]))
        if r["context"].get("opponent_id") is not None:
            owners[r["opponent"]].add(str(r["context"]["opponent_id"]))
        if r["team"] != tag:
            continue
        stats = r["stats"]
        # A partial passer/receiver line, a lateral with yardage but no
        # recorded catch, and impossible scoring counts cannot prove volume.
        if any(k in stats for k in PASS):
            if (
                not _complete(stats, PASS)
                or not stats["pass_td"] <= stats["pass_cmp"] <= stats["pass_att"]
                or (not stats["pass_cmp"] and stats["pass_yds"])
            ):
                return None
            totals.update({k: stats[k] for k in PASS})
        if any(k in stats for k in CATCH):
            if (
                not _complete(stats, CATCH)
                or stats["rec_td"] > stats["rec"]
                or (not stats["rec"] and stats["rec_yds"])
            ):
                return None
            totals.update({k: stats[k] for k in CATCH})
            receivers[pid] = ({k: stats[k] for k in CATCH}, splits.binding(r))
    if (
        tags != {tag, opponent}
        or owners[tag] - {str(team)}
        or len(owners[opponent]) > 1
        or str(team) in owners[opponent]
        or totals["pass_cmp"] != totals["rec"]
        or totals["rec"] <= 0
    ):
        return None
    return {"totals": dict(totals), "receivers": receivers, "revisions": op.digest(sorted(revisions))}


def _period_row(rec, pid, eid, at, start, opponent, held, splits_by_event):
    """Check the companion reception count in the exact same period."""
    stats, binding = held
    scope, stat = rec["scope"], rec["stat"]
    if scope == "full_game":
        return stats["rec"], stats[stat], None
    detail = splits_by_event.get(eid)
    if (
        not detail
        or detail["event_id"] != eid
        or detail["scope"] != splits.SCOPE
        or detail["context"].get("base") != binding
        or (detail["team"], detail["opponent"]) != (rec["team_tag"], opponent)
        or proof.instant(detail["start"]) != proof.instant(start)
        or not proof.same_game_result(detail, pid, "cfb", "espn", at)
    ):
        return None
    catches = detail["stats"].get(scope + ":rec")
    observed = detail["stats"].get(scope + ":" + stat)
    if (
        not splits.whole(catches)
        or not 0 <= catches <= stats["rec"]
        or not splits.whole(observed)
        or (not catches and observed != 0)
        or (stat == "rec_td" and not 0 <= observed <= min(catches, stats[stat]))
    ):
        return None
    return catches, observed, detail["_revision"]


def estimate(rec, log, load, details=()):
    """Use only the control's own prior event IDs, at the same cutoff."""
    if (
        rec["sport"] != "cfb"
        or len(rec["players"]) != 1
        or rec["scope"] not in PERIODS
        or rec["stat"] not in MARKETS
        or not rec["team_tag"]
        or not rec["opponent_tag"]
    ):
        return op.skip("unsupported_scope")
    if len(log) > 20 or len({g[0] for g in log}) != len(log):
        return op.skip("invalid_log")
    selected = {r["event_id"]: r for r in details}
    if len(selected) != len(details):
        return op.skip("ambiguous_splits")
    pid = rec["players"][0]
    at = previous = proof.instant(rec["as_of"])
    sample, audit, omitted = [], [], Counter()
    for eid, start, rival, value in log:
        if (
            eid == rec["event"]
            or not eid.startswith("cfb:espn:")
            or proof.instant(start) >= previous
            or not splits.whole(value)
        ):
            return op.skip("invalid_log")
        previous = proof.instant(start)
        box = load(eid, start, rec["team"], rec["team_tag"], rival)
        if not box or pid not in box["receivers"]:
            omitted["unverified_team_or_receiver"] += 1
            continue
        totals = box["totals"]
        stat = rec["stat"]
        paired = {"rec": "pass_cmp", "rec_yds": "pass_yds", "rec_td": "pass_td"}[stat]
        if totals[stat] != totals[paired]:
            omitted["unmatched_team_totals"] += 1
            continue
        fact = _period_row(rec, pid, eid, at, start, rival, box["receivers"][pid], selected)
        if not fact:
            omitted["no_exact_period_catches"] += 1
            continue
        catches, observed, split_revision = fact
        if observed != value:
            return op.skip("log_revision_changed")
        sample.append((totals["pass_att"], totals["pass_cmp"], catches, observed))
        audit.append((eid, box["revisions"], split_revision))
    evidence = {
        "games": len(sample),
        "omitted": dict(omitted),
        "team_revisions": op.digest(audit),
        "observed_catches": sum(x[2] for x in sample),
    }
    if len(sample) < 3:
        return op.skip("short_verified_team_history", **evidence)
    if evidence["observed_catches"] < 3:
        return op.skip("short_period_receptions", **evidence)
    team_weights = [2 ** (-i / 4) for i in range(len(sample))]
    share_weights = [2 ** (-i / 3) for i in range(len(sample))]
    attempts = sum(w * x[0] for w, x in zip(team_weights, sample)) / sum(team_weights)
    completion = sum(x[1] for x in sample) / sum(x[0] for x in sample)
    share = sum(w * x[2] for w, x in zip(share_weights, sample)) / sum(
        w * x[1] for w, x in zip(share_weights, sample)
    )
    rate = sum(x[3] for x in sample) / evidence["observed_catches"]
    return op.estimate(
        attempts * completion * share * rate,
        **evidence,
        expected_attempts=round(attempts, 6),
        completion_rate=round(completion, 6),
        period_share=round(share, 6),
        per_catch=round(rate, 6),
    )
