"""An optional price comparison on a current CFB card. No offer or scoring contract."""
import os
import re

from . import new_sports_prices as wire

FIELD = "cfb_fantasy_prices"
TITLE = "Fantasy Score"
VERSION = "cfb-pp-fantasy-prices-1"
MAX_PLAYERS = 32
MAX_BYTES = 24576
ROLES = ("QB", "RB", "WR", "TE")
KINDS = ("standard", "goblin", "demon")
ERRORS = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, OSError)


def enabled():
    return os.getenv("SPORTS_CFB_PP_FANTASY_1229", "1") == "1" and wire.enabled(wire.PP)


def witness(o):
    """A specific, already admitted standard. A name or price match cannot substitute."""
    if (o["sport"] == "cfb" and o["platform"] == wire.PP and o["variant"] == "standard"
            and o["scope"] == "full_game" and o["role"] in ROLES and not o.get("pair")
            and o["label"] != TITLE and wire.valid(o)):
        return wire.digest([VERSION, o["observed_at"], wire.pack(o)])


def seal(seen, end, anchors, lines):
    return [end, anchors, lines, wire.digest([VERSION, seen, end, anchors, lines])]


def checked(item, seen, now):
    """One standard plus at most one observed quote per alternate type."""
    end, anchors, lines, stamp = item
    if not (isinstance(item, list) and isinstance(anchors, list) and 1 <= len(anchors) <= 24
            and all(re.fullmatch("[0-9a-f]{32}", p) for p in anchors) and anchors == sorted(set(anchors))
            and isinstance(lines, list) and 1 <= len(lines) <= min(wire.MAX_PRICES, 3)
            and wire.ts(seen) <= now < wire.ts(end) <= wire.ts(seen) + wire.LIFE
            and stamp == wire.digest([VERSION, seen, end, anchors, lines])):
        return False
    amounts = {}
    for oid, kind, line, direction in lines:
        if (not re.fullmatch(r"[1-9][0-9]{0,19}", oid) or kind not in KINDS or kind in amounts
                or not wire.number(line) or line <= 0
                or not (direction == "over" or direction is None and kind == "standard")):
            return False
        amounts[kind] = line
    return (lines[0][1] == "standard" and len({v[0] for v in lines}) == len(lines)
            and amounts.get("goblin", 0) < amounts["standard"] < amounts.get("demon", float("inf")))


def index(block, now):
    """No duplicate quote IDs or rival receipts for the same parent card."""
    try:
        items = block.get(FIELD)
        if (not enabled() or not isinstance(items, list) or not 0 < len(items) <= MAX_PLAYERS
                or block["sport"] != "cfb" or block["platform"] != wire.PP):
            return {}
        output, ids = {}, set()
        for item in items:
            if not checked(item, block["seen"], now):
                continue
            for quote in item[2]:
                if quote[0] in ids:
                    return {}
                ids.add(quote[0])
            for parent in item[1]:
                if parent in output:
                    return {}
                output[parent] = item
        return output
    except ERRORS:
        return {}


def bind(block, records, now):
    """Keep this receipt off the selectable record, properties and entry indices."""
    lookup = index(block, now)
    if lookup:
        for (app, _), x in records.items():
            if app != wire.PP:
                continue
            try:
                item = lookup.get(witness(x["offer"]))
                if item:
                    x[FIELD] = item
            except ERRORS:
                continue


def display(snap, x, now, until):
    """Recheck the parent, receipt and both clocks when serving a card."""
    try:
        item, row, record = x[FIELD], x["row"], x["rec"]
        o, public = row["offer"], record["offer"]
        seen = o["observed_at"]
        feed = snap["feeds"][wire.PP]
        identity = row["identity"] if "forecast" in row else row.get("link") or o
        # A bare card can have only the event linked. Match _bare_record's
        # native player key, never a history player's ID or a name match.
        if "forecast" not in row and set(identity) == {"event_id"}:
            event = identity["event_id"]
            log = row.get("research_log")
            if (not re.fullmatch(r"cfb:espn:[1-9][0-9]{0,19}", event)
                    or not all(re.fullmatch(r"cfb:prizepicks:[1-9][0-9]{0,19}", o[k])
                               for k in ("event_id", "player_id"))
                    or log is not None and (log["event_id"] != event or log.get("schedule_difference"))):
                return
            identity = dict(event_id=event, player_id=o["player_id"])
        if (not enabled() or not checked(item, seen, now) or witness(o) not in item[1]
                or feed["state"] != "ok" or wire.ts(feed["at"]) != wire.ts(seen)
                or row["row_id"] != wire.rid(o) or record["sport"] != "cfb"
                or public["platform"] != wire.PP or public["revision"] != o["revision"]
                or public["seen_at"] != seen or public["offer_id"] != row["row_id"]
                or record["market"]["line_type"] != "standard" or record["market"]["stat"] != o["stat"]
                or record["market"]["period"] != "full_game" or record.get("price_ladder_only")
                or identity["event_id"] != record["event"]["id"] or record["event"]["start_utc"] != o["start"]
                or identity["player_id"] != record["player"]["id"] or record["player"]["key"] != identity["player_id"]
                or record["player"]["team"] != o["team"] or record["player"]["opponent"] != o["opponent"]
                or public["line"] != o["line"] or record["player"]["name"] != o["player"]):
            return
        end = min(wire.ts(item[0]), until, x.get("until", until), wire.ts(o["start"]),
                  wire.ts(record["event"]["lock_utc"]), wire.ts(public.get("expires_at") or o["start"]))
        if now < end:
            return dict(label=TITLE, scope="full_game", platform=wire.PP, seen_at=seen, expires_at=wire.iso(end),
                        row_id=row["row_id"], revision=o["revision"], player_id=record["player"]["id"],
                        event_id=record["event"]["id"], prices=[
                            dict(line_type=kind, line=line, direction=direction) for _, kind, line, direction in item[2]])
    except ERRORS:
        return
