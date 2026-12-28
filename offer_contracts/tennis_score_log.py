"""Card-only counts from completed singles scorecards and canonical serve boxes.

No fixture link, history input, odds or forecast. Only a reviewed PrizePicks
Total Games athlete and an alternate on the same current pair are eligible.
"""
import hashlib
import json

from . import expansion_context as context, tennis_player_log as log

_BREAKS = "breakpoints_won"
_STATS = frozenset(("games_won", "sets_played", "tie_breakers_played", _BREAKS))
_BAD = (ValueError, KeyError, IndexError, AttributeError, TypeError, OSError, OverflowError)
stamp = log._stamp


def _scores(left, right, total):
    # Same ordinary full sets and stop-on-match-point rule as sports.expansion.
    if (not isinstance(left, list) or not isinstance(right, list) or not 2 <= len(left) == len(right) <= 5
            or any(type(v) not in (float, int) or v not in range(8) for v in left + right)
            or any(not (max(a, b) == 6 and min(a, b) <= 4 or max(a, b) == 7 and min(a, b) in (5, 6))
                   for a, b in zip(left, right))
            or sum(left) + sum(right) != total):
        return
    wins = [a > b for a, b in zip(left, right)]
    target = 3 if len(wins) > 3 or len(wins) == 3 and len(set(wins)) == 1 else 2
    if wins.count(wins[-1]) != target or wins.count(not wins[-1]) >= target:
        return
    return dict(games_won=sum(left), sets_played=len(left),
                tie_breakers_played=sum(min(a, b) == 6 and max(a, b) == 7 for a, b in zip(left, right)))


def retain(o, block, fixtures):
    """Record only the finals that independently reconcile to this athlete's verified total."""
    try:
        if (o.get("platform") != "prizepicks" or o.get("stat") != "games_played"
                or not log.athlete(o) or block.get("proof")):
            return
        pid, when = block["athlete"], stamp(block["as_of"])
        cards = {}
        for g in log.games(o, block, when):
            eid = g["event_id"]
            m = fixtures.get(eid) or {}
            if (g["source"] != "espn" or not log.tour_event(eid, pid[:3])
                    or m.get("event_id") != eid or m.get("competition") != pid[:3]
                    or m.get("status") != "final" or m.get("source_status") != "STATUS_FINAL"
                    or any(m.get(k) for k in ("canceled", "doubles", "is_double", "retired", "walkover"))
                    or m.get("start") != g["date"] or m.get("known_at") and stamp(m["known_at"]) > when):
                continue
            people = m["participants"]
            other, = [p for p in people if p["id"] != pid]
            rival = other["id"]
            if (len(people) != 2 or not log._TOUR_PLAYER.fullmatch(rival) or rival[:3] != pid[:3]
                    or {(p["id"], p["name"]) for p in people} != {(pid, o["player"]), (rival, g["opponent"])}
                    or set(m["set_scores"]) != {pid, rival}):
                continue
            a, b = m["set_scores"][pid], m["set_scores"][rival]
            if _scores(a, b, g["value"]):
                cards[eid] = [rival, list(map(int, a)), list(map(int, b))]
        if cards and len(json.dumps(cards)) <= 4096:
            block["final_sets"] = cards
    except _BAD:
        return


def _unlinked(facts, o, now):
    return (facts.get("fixture_binding") == context.binding(o) and facts.get("scope") == "full_game"
            and 0 <= now - stamp(facts["checked_at"]) < 1200
            and not any(facts.get(k) for k in ("identity", "event", "games", "error", "schedule_history",
                                               "draw_withdrawn", "doubles", "ingest_ramp", "current_draw_link")))


def _revision(o):
    # The same immutable PP projection checked by expansion_offers.finish and ladder._read.
    raw = {k:v for k,v in o.items() if k not in ("observed_at", "source_updated_at", "revision")}
    return hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _alternate(o):
    return (o["stat"] in _STATS and o["label"] in log._LABELS[o["stat"]]
            and (o["variant"] == "demon" or o["stat"] == _BREAKS and o["variant"] == "goblin")
            and set(o["sides"]) == {"over"} and o["platform"] == "prizepicks")


def _paired(o, anchor, block):
    return (_alternate(o) and anchor["stat"] == "games_played" and log.athlete(anchor)
            and not block.get("proof") and block.get("final_sets")
            and context.binding(dict(anchor, stat=o["stat"])) == context.binding(o)
            and o.get("match") == anchor.get("match") and o["offer_id"] != anchor["offer_id"])


def break_player(o, facts, anchor, entry, now):
    """Only a fresh, unresolved, reviewed Total Games sibling can request this stat."""
    block = entry.get("athlete_log")
    if (block and not block.get("serve_breaks") and o["stat"] == _BREAKS and _paired(o, anchor, block)
            and _unlinked(entry, anchor, now) and _unlinked(facts, o, now)
            and 0 <= now - stamp(o["observed_at"]) < 300 and anchor["observed_at"] == o["observed_at"]
            and log.games(anchor, block, now)):
        return block["athlete"]


def serve_boxes(anchor, block, rows, now):
    """Join only explicit theScore counts to the reviewed athlete's ESPN finals."""
    boxes = {}
    finals = {g["event_id"]: g for g in log.games(anchor, block, now)}
    for row in rows:
        eid = row["event_id"]
        if eid not in block["final_sets"] or eid not in finals:
            continue
        g = finals[eid]
        value = row["value"]
        if (eid in boxes or row["source"] != "thescore" or row["date"] != g["date"]
                or type(value) not in (int, float) or value not in range(sum(block["final_sets"][eid][1]) + 1)
                or not stamp(g["date"]) < stamp(row["known_at"]) <= stamp(block["as_of"])):
            return {}
        boxes[eid] = [block["final_sets"][eid][0], g["date"], row["known_at"], value]
    return boxes


def _games(o, anchor, block, now):
    if not _paired(o, anchor, block):
        return []
    scores = block["final_sets"]
    if not isinstance(scores, dict) or not 0 < len(scores) <= 20:
        return []
    boxes = block.get("serve_breaks") if o["stat"] == _BREAKS else None
    if o["stat"] == _BREAKS and (not isinstance(boxes, dict) or not boxes or not boxes.keys() <= scores.keys()):
        return []
    out = []
    checked = 0
    for g in log.games(anchor, block, now):
        eid = g["event_id"]
        if eid not in scores:
            continue
        rival, a, b = scores[eid]
        if (not log._TOUR_PLAYER.fullmatch(rival) or rival == block["athlete"]
                or rival[:3] != block["athlete"][:3] or g["source"] != "espn"
                or not log.tour_event(eid, rival[:3])):
            return []
        counts = _scores(a, b, g["value"])
        if not counts:
            return []
        checked += 1
        # This scorecard was checked at as_of. Never backdate that check.
        if boxes is not None:
            if eid not in boxes:
                continue  # Scores alone never imply a break count, including zero.
            other, date, known, value = boxes[eid]
            if (other != rival or date != g["date"] or not stamp(date) < stamp(known) <= stamp(block["as_of"])
                    or type(value) not in (int, float) or value not in range(counts["games_won"] + 1)):
                return []
            out.append(dict(g, value=value, source="thescore", known_at=block["as_of"]))
        else:
            out.append(dict(g, value=counts[o["stat"]], known_at=block["as_of"]))
    return out if checked == len(scores) else []


def attach(doc, index, cards, key, now):
    """Only already admitted standalone ladder rows. No alternate can become a primary offer."""
    try:
        src = doc["sources"]["prizepicks"]
        checked = stamp(src["checked_at"])
        if (src["ok"] is not True or src.get("combined") is not True or src.get("carried")
                or not 0 <= round(now - checked, 6) < 300 or not 0 <= now - stamp(doc["research_at"]) < 1200):
            return
        anchors, revisions = {}, {}
        for item in index.values():
            o = item["offer"]
            block = item.get("athlete_log") or {}
            if not block.get("final_sets") or o.get("stat") != "games_played":
                continue
            k = context.binding(o)
            anchors[k] = None if k in anchors else item
        if not anchors:
            return
        for o in doc["offers"]:
            if o["platform"] == "prizepicks":
                native = o["offer_id"]
                revisions[native] = None if native in revisions else o
        for item in cards.values():
            o, r = item["offer"], item["rec"]
            if (not r.get("price_ladder_only") or o.get("stat") not in _STATS or item.get("forecast")
                    or r.get("slip_ok") is not False or r.get("view_only") is not True
                    or r["event"]["status"] != "scheduled" or r["event"]["id_kind"] != "prizepicks"):
                continue
            a = anchors.get(context.binding(dict(o, stat="games_played")))
            if (not a or a.get("forecast") or not a["rec"].get("view_only")
                    or a["rec"]["event"]["status"] != "scheduled"):
                continue
            primary, block = a["offer"], a["athlete_log"]
            end = min(checked + 300, stamp(o["start"]), stamp(r["event"]["lock_utc"]),
                      stamp(a["rec"]["event"]["lock_utc"]), stamp(block["as_of"]) + 1200)
            if not now < end or stamp(block["as_of"]) > stamp(doc["research_at"]):
                continue
            start = max(checked, stamp(doc["research_at"]))
            for quote in (primary, o):
                raw = revisions.get(quote["offer_id"])
                facts = doc["research"].get(key(quote), {})
                if (not raw or not _revision(raw) == raw["revision"] == quote["revision"] == _revision(quote)
                        or stamp(raw["observed_at"]) != checked or stamp(quote["observed_at"]) != checked
                        or not _unlinked(facts, quote, now)):
                    break
                # A delayed player-log read cannot extend either original review.
                start = max(start, stamp(facts["checked_at"]))
                end = min(end, stamp(facts["checked_at"]) + 1200)
            else:
                games = _games(o, primary, block, now)
                if games:
                    item["score_log"] = (games, start, end, o["revision"], context.binding(o))
    except _BAD:
        return


def read(item, now):
    try:
        games, start, end, revision, binding = item["score_log"]
        o, r = item["offer"], item["rec"]
        if (start <= now < end and revision == o["revision"] == r["offer"]["revision"]
                and r.get("price_ladder_only") and r["event"]["status"] == "scheduled"
                and binding == context.binding(o) and _alternate(o) and _revision(o) == revision
                and r.get("slip_ok") is False):
            return games, end
    except _BAD:
        pass
    return [], 0
