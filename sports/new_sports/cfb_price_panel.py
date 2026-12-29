"""Optional CFB price comparisons after all ordinary and period prices fit."""
from collections import defaultdict
import re

from offer_contracts import cfb_fantasy_prices as panel, new_sports_prices as wire
from . import college_fixture, offers, price_options


def _ref(p, k):
    ref = p["relationships"][k]["data"]
    if ref["type"] != k or not re.fullmatch(r"[1-9][0-9]{0,19}", str(ref["id"])):
        raise ValueError("invalid source reference")
    return str(ref["id"])


def _price(p, o, inc):
    """Use only literal sides. An unspecified standard is just a number."""
    a = p["attributes"]
    pid, gid = _ref(p, "new_player"), _ref(p, "game")
    person, game = inc["new_player", pid], inc["game", gid]["attributes"]
    player, meta = person["attributes"], game["metadata"]
    kind, direction = a["odds_type"], a.get("allowed_wager_types")
    if not (p["type"] == "projection" and a["league_ppid"] == "NCAAFB" and a["event_type"] == "team"
            and _ref(p, "league") == _ref(person, "league") == str(player["league_id"]) == "15"
            and _ref(p, "stat_type") == "14" and _ref(p, "duration") == "11" and _ref(p, "projection_type") == "1"
            and inc["league", "15"]["attributes"]["name"] == player["league"] == meta["league_name"] == "CFB"
            and inc["projection_type", "1"]["attributes"]["name"] == a["projection_type"] == a["stat_type"]
            == a["stat_display_name"] == panel.TITLE
            and player["combo"] is False and player["display_name"] == player["name"] == o["player"]
            and not re.search(r"[+/&]", player["name"]) and player["position"] == o["role"] in panel.ROLES
            and re.fullmatch(r"NCAAFB_player_[A-Za-z0-9_-]{1,100}", player["ppid"])
            and re.fullmatch(r"NCAAFB_game_[A-Za-z0-9_-]{1,100}", a["game_id"])
            and a["group_key"] == f"{pid}-14-{a['game_id']}-11-false"
            and a["description"] == o["opponent"] and meta["game_id"] == a["game_id"]
            and a["status"] == "pre_game" and game["status"] == meta["status"] == "scheduled"
            and game["is_live"] is a["is_live"] is a["in_game"] is a["is_promo"] is False
            and game.get("end_time") is None and a.get("end_time") is None
            and not a.get("discount") and a.get("flash_sale_line_score") is None
            and offers.utc(a["start_time"]) == o["start"]
            and offers._physical_terms("cfb", p, inc, set(), o["start"], required=True)
            and a["adjusted_odds"] is (kind != "standard")):
        raise ValueError("unverified CFB comparison")
    return [str(p["id"]), kind, a["line_score"], direction]


def capture(parsed, audit, body, seen):
    """Prove a whole group against the same complete receipt as its parent cards."""
    try:
        if not panel.enabled() or audit.get("price_capacity"):
            return
        data = body["data"]
        candidates = defaultdict(list)
        for p in data:
            a = p["attributes"]
            if a.get("stat_type") == panel.TITLE or a.get("projection_type") == panel.TITLE:
                candidates[_ref(p, "game"), _ref(p, "new_player")].append(p)
        if not 0 < len(candidates) <= panel.MAX_PLAYERS:
            return
        inc = {(p["type"], str(p["id"])): p for p in body["included"]}
        raw = {str(p["id"]): p for p in data}
        if len(inc) != len(body["included"]) or len(raw) != len(data):
            return
        unique = set(inc)
        included = {k:v["attributes"] for k, v in inc.items()}
        parents = defaultdict(list)
        for o in parsed["offers"]:
            key = o["event_id"].rsplit(":", 1)[-1], o["player_id"].rsplit(":", 1)[-1]
            if key not in candidates or o["observed_at"] != seen:
                continue
            witness = panel.witness(o)
            p = raw[o["offer_id"]]
            if (witness and _ref(p, "projection_type") == "2" and p["attributes"]["projection_type"] == "Single Stat"
                    and inc["projection_type", "2"]["attributes"]["name"] == "Single Stat"
                    and _ref(p, "league") == "15" and _ref(p, "duration") == "11"
                    and p["attributes"]["league_ppid"] == "NCAAFB"
                    and price_options._contract(o, raw, included)):
                parents[key].append((o, witness))
        items, count = [], 0
        now = wire.ts(seen)
        for key, group in candidates.items():
            if not parents[key] or len(group) > 3:
                continue
            try:
                o, _ = parents[key][0]
                rel = group[0]["relationships"]
                name = college_fixture.opponent_label(o, rel["game"]["data"], rel["new_player"]["data"],
                                                       inc, unique, offers.utc)
                if not name or name != o.get("opponent_name"):
                    continue
                lines = sorted((_price(p, o, inc) for p in group), key=lambda v:panel.KINDS.index(v[1]))
                end = wire.iso(min(now+wire.LIFE, wire.ts(o["start"])))
                item = panel.seal(seen, end, sorted(token for _, token in parents[key]), lines)
                if panel.checked(item, seen, now):
                    items.append(item)
                    count += len(lines)
            except panel.ERRORS:
                continue
        if not items:
            return
        block = parsed.get("research_prices") or dict(sport="cfb", platform=wire.PP, seen=seen, main={}, other=[])
        if (block["seen"] != seen or block["sport"] != "cfb" or block["platform"] != wire.PP
                or len(block["other"]) + len(items) > wire.MAX_GROUPS
                or len(block["main"]) + len(block["other"]) + len(items) > wire.ladders.MAX_GROUPS
                or parsed["excluded"].get("alternate_line", 0) + count > wire.ladders.LIMIT
                or len(price_options._encode(items)) > panel.MAX_BYTES):
            return
        updated = dict(block, **{panel.FIELD:items})
        if (len(price_options._encode(updated)) > wire.MAX_WIRE
                or len(price_options._encode(dict(parsed, research_prices=updated))) + 1024 >= 16*1024*1024):
            return
        # Keep the exact raw totals and primary parity. These remain excluded
        # from inventory; only the reason changes for published comparisons.
        reason = "unsupported_market_period"
        detail = next((why for row, why in zip(audit["market_counts"], audit["market_exclusions"])
                       if row[:2] == ["raw_fantasy_score", "full_game"]), None)
        if not detail or min(detail.get(reason, 0), parsed["excluded"].get(reason, 0)) < count:
            return
        for reasons in (detail, parsed["excluded"]):
            reasons["comparison_only"] = count
            reasons[reason] -= count
            if not reasons[reason]:
                del reasons[reason]
        parsed["research_prices"] = updated
    except panel.ERRORS:
        return


def attach(block, current, doc, previous, now, room):
    """Spend only leftover bytes. No receipt can renew an expired price or lock."""
    try:
        available = panel.index(block, now)
        if not available or room <= 0:
            return 0
        locks = [price_options._locks(source) for source in (
            doc, previous, dict(sport="cfb", research_prices={wire.PP:current}))]
        groups = {}
        for row in doc["rows"]:
            o = row["offer"]
            if o["platform"] != wire.PP or o.get("observed_at") != block["seen"] or o.get("role") not in panel.ROLES:
                continue
            item = available.get(panel.witness(o))
            if item:
                end, parents, lines, stamp = item
                until = min(wire.ts(end), wire.ts(o["start"]),
                            *(wire.ts(d[o["event_id"]]) for d in locks if o["event_id"] in d))
                if now < until:
                    groups[stamp] = panel.seal(block["seen"], wire.iso(until), parents, lines)
        if groups:
            payload = {panel.FIELD:list(groups.values())}
            cost = len(price_options._encode(payload))
            if cost <= min(room, panel.MAX_BYTES):
                current.update(payload)
                return cost
    except panel.ERRORS:
        pass
    return 0
