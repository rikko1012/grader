"""Player history only for Vancouver's two identically named skaters."""
import re

from offer_contracts import new_sports_prices as wire
from . import identity, nhl_position

# PP 18550564 lists player 294902 as VAN D #25. The NHL's Dec 28 roster
# lists 8483678 as D #25 and 8480012 as C #40. Require both on each read.
DEFENCE = "nhl:nhl:8483678"
CENTRE = "nhl:nhl:8480012"
NAME = "Elias Pettersson"
# Dec 30 SEA @ VAN. These additional full-game lines use the same verified
# provider ID. The period tab has its own player ID and cannot use this map.
SHOTS = ("shots_on_goal", "Shots On Goal", "demon", 1.5)
HISTORY = {SHOTS, ("blocked_shots", "Blocked Shots", "goblin", .5), ("hits", "Hits", "goblin", 1.5)}


def defender(row, events, players, now):
    """Prove the specific PP player on one current official roster and exact fixture."""
    try:
        o, q = row["offer"], row["quote"]
        at = wire.ts(now)
        market = o["stat"], o["label"], o["variant"], o["line"]
        # The SEA @ VAN shots offer also arrived as PP mask 3. Keep both
        # unpriced sides intact for the original provider revision check.
        both = market == SHOTS and o["sides"] == {"over": {"multiplier": None}, "under": {"multiplier": None}}
        if (o["sport"] != "nhl" or o["platform"] != "prizepicks" or o["player_id"] != "nhl:prizepicks:294902"
                or (o["team"], o["role"], o["player"]) != ("VAN", "D", NAME)
                or o["scope"] != "full_game" or (set(o["sides"]) != {"over"} and not both)
                or (market[:3] != ("goals", "Goals", "demon") and market not in HISTORY)
                or not wire.valid(o) or row["row_id"] != wire.rid(o)
                or not nhl_position._revision(dict(o, source_description=o["opponent"]))
                or "forecast" in row or row.get("source_lock") or q.get("missing_reason") or not q["fresh"]
                or q["observed_at"] != o["observed_at"] or wire.ts(q["evaluated_at"]) != at
                or not 0 <= at - wire.ts(o["observed_at"]) < wire.LIFE or at >= wire.ts(q["expires_at"])):
            return
        pair = [p for p in players if p["id"] in (DEFENCE, CENTRE) or str(p["team_id"]) == "23" and (
            "eliaspettersson" in identity.player_keys(p, espn=False) or (p.get("context") or {}).get("jersey") in (25, 40))]
        if (len(pair) != 2 or len({p["observed_at"] for p in pair}) != 1
                or any(p["sport"] != "nhl" or p["name"] != NAME or str(p["team_id"]) != "23"
                       or p.get("roster_basis") for p in pair)
                or {(p["id"], p["role"], p["context"]["jersey"]) for p in pair} !=
                   {(DEFENCE, "D", 25), (CENTRE, "C", 40)}):
            return
        # Keep the ordinary resolver unchanged. Only the verified defence ID
        # can supply a game log. Recheck the official fixture and both clubs.
        memo = {}
        proof = identity.resolve(o, events, [p for p in pair if p["id"] == DEFENCE],
                                 now=now, start_tolerance_s=0, memo=memo)
        if not proof["resolved"] or proof["source"] != "nhl" or not re.fullmatch(r"nhl:nhl:[1-9][0-9]*", proof["event_id"]):
            return
        event, = [e for e in events if e["id"] == proof["event_id"]]
        catalog = memo[identity._INDEX]
        index, = [i for i, t in enumerate(event["teams"]) if str(t["id"]) == "23"]
        if identity._book_fixture(o, event, index, catalog.keys[id(event)], catalog.owners, ("VAN", "D", NAME)):
            return proof
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, OSError):
        return
