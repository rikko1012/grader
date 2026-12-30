"""Optional PP goalie histories from this worker's standard saves read.

Never fill a missing stat from saves. Re-run the ordinary price reader on
resident boxes with a new offer proof and an already pinned snapshot.
SPORTS_NHL_PP_GOALIES_1230=0 disables this finish.
"""
from math import isfinite

from offer_contracts import new_sports_prices as wire, nhl_period
from . import identity, research, splits
from .nhl_pp_facts import BAD

LABELS = {"minutes": "Time On Ice", "goals_allowed": "Goals Allowed"}
SAME = ("sport", "platform", "observed_at", *(k for k in wire.IDENTITY if k not in ("stat", "label")))
MAX_OFFERS = 12


def _saves(primary, clock, stop):
    """Require an independent active quote for this provider player and event."""
    saved = {}
    for i, row in enumerate(primary):
        if i % 64 == 0 and clock() >= stop:
            return {}
        o = row["offer"]
        if (o["platform"] == wire.PP and o["stat"] == "saves" and o.get("role") == "G"
                and o["scope"] == "full_game" and o.get("variant") == "standard" and o.get("label") == "Goalie Saves"):
            key = o["event_id"], o["player_id"]
            saved[key] = None if key in saved else row
    return saved


def _games(o, proof, boxes, checked):
    """Require explicit NHL goalie participation and both independently recorded stats."""
    at = wire.ts(checked)
    if (proof.get("resolved") is not True or proof["source"] != "nhl" or proof["sport"] != "nhl"
            or proof["role"] != "G" or proof["checked_at"] != checked
            or wire.ts(proof["source_start"]) != wire.ts(o["start"]) or at >= wire.ts(o["start"])
            or str(proof["team_id"]) == str(proof["opponent_id"])
            or not all(nhl_period.NUMBER.fullmatch(str(proof[k])) for k in ("team_id", "opponent_id"))
            or not all(nhl_period.OFFICIAL.fullmatch(proof[k]) and nhl_period.PROVIDER.fullmatch(o[k])
                       and proof["proof"]["provider_" + k] == o[k] for k in ("player_id", "event_id"))
            or proof["proof"].get("roster_basis") or proof["proof"].get("delayed_slot")
            or not all(0 <= at - wire.ts(proof["proof"][k]) <= 21600
                       for k in ("event_observed_at", "player_observed_at"))):
        return
    seen = {proof["event_id"]}
    for b in boxes:
        context, stats = b["context"], b["stats"]
        if (b["source"] != "nhl" or b["sport"] != "nhl" or b["player_id"] != proof["player_id"]
                or b["scope"] != "full_game" or b["event_id"] in seen or not nhl_period.OFFICIAL.fullmatch(b["event_id"])
                or not all(nhl_period.NUMBER.fullmatch(str(b[k])) for k in ("team", "opponent"))
                or str(b["team"]) == str(b["opponent"])
                or not wire.ts(b["start"]) < wire.ts(b["observed_at"]) <= wire.ts(b["known_at"]) <= at
                or context.get("role") != "goalie" or context.get("position") != "G"
                or context.get("completed") is not True or context.get("did_not_play")
                or context.get("participation") == "did_not_play"
                or type(stats.get("minutes")) not in (float, int) or not isfinite(stats["minutes"]) or stats["minutes"] <= 0
                or not all(splits.whole(stats.get(k)) and stats[k] >= 0 for k in ("saves", "goals_allowed", "shots_against"))
                or stats["saves"] + stats["goals_allowed"] != stats["shots_against"]):
            return
        seen.add(b["event_id"])
    games = research.nhl_price_reader()(boxes, o, proof, checked)
    return [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in games[:20]]


def seal(primary, tail, seen, checked, stop, clock, size):
    """After the period seal only. Fail closed for a changed source, lock, identity or clock."""
    try:
        history, path, rows, offset, late, events, players = tail
        start = clock()
        if start >= stop:
            return
        stop = min(stop, start + .020)
        view = history.nhl_fact_source(path, checked)
        if not view or not view[0] or not view[2]() or not 0 <= wire.ts(checked) - wire.ts(seen) < wire.LIFE:
            return
        saved = _saves(primary, clock, stop)
        if not saved:
            return
        memo, opened = {}, {}
        tried = 0
        for i in range(offset, len(rows)):
            if clock() >= stop or tried >= MAX_OFFERS:
                return
            row = rows[i]
            o = row["offer"]
            if (o["scope"] != "full_game" or o.get("role") != "G" or o["stat"] not in LABELS
                    or o["sport"] != "nhl" or o["platform"] != wire.PP or o["variant"] != "goblin"
                    or o["label"] != LABELS[o["stat"]] or set(o["sides"]) != {"over"}
                    or not wire.valid(o) or o["line"] <= 0 or not nhl_period.NUMBER.fullmatch(o["offer_id"])
                    or o["observed_at"] != seen or id(row) in late or row.get("source_lock")
                    or "forecast" in row or "research_log" in row or not row.get("_ladder_key")):
                continue
            prior = saved.get((o["event_id"], o["player_id"]))
            if not prior:
                continue
            tried += 1
            quote = prior.get("quote") or prior.get("join") or {}
            if (prior.get("source_lock") or not view[2]() or not wire.valid(prior["offer"])
                    or prior["offer"]["offer_id"] == o["offer_id"]
                    or quote.get("fresh", quote.get("quote_fresh")) is not True
                    or quote.get("missing_reason") == "refresh_pending" or wire.ts(quote["expires_at"]) <= wire.ts(checked)
                    or any(prior["offer"][k] != o[k] for k in SAME)):
                continue
            proof = identity.resolve(o, events, players, now=checked, memo=memo)
            links = [prior[k] for k in ("identity", "link", "research_log") if prior.get(k)]
            if (not links or not proof.get("resolved") or proof.get("role") != "G" or clock() >= stop
                    or any(link.get(k) != proof[k] for link in links for k in ("player_id", "event_id"))):
                continue
            pid = proof["player_id"]
            if pid not in opened:
                opened[pid] = history.warm_nhl(path, pid, as_of=checked)  # no SQL, including a miss
            boxes = opened[pid]
            if not boxes or len(boxes) > 40 or not view[2]() or clock() >= stop:
                continue
            games = _games(o, proof, boxes, checked)
            if not games or not view[2]() or clock() >= stop:
                continue
            log = dict(player_id=proof["player_id"], event_id=proof["event_id"], stat=o["stat"],
                       scope="full_game", games=games)
            extra = [wire.digest(["nhl", seen, wire.pack(o), checked, None, log]), checked, None, log]
            cost = size(extra) - size(None)
            if view[2]() and clock() < stop:
                yield row, extra, cost
    except BAD:
        return
