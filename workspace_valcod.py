"""valcod-context-1220 (web side): turn the sports snapshot's per-map facts (row["valcod"], sports/new_sports/valcod_context.py)
into the fields the member card's filters read, on Valorant / CoD line documents only. Data only - no UI here (the card and its
filter chips are Codex's player_research / v3 card); nothing here touches a chance, letter, stake or slip.

Added to each game of doc["history"]["series"] (only when the facts match the game's own event id and, where the game carries
per-map values, those values):
  agents      Valorant: the agent per listed map, in map order (player_research._card_row already reads 'agents' / 'agent')
  modes       CoD: the mode per listed map
  map_names   the map names in map order
  maps/values per-map names and values, only when every listed map has a value and they sum to the game's value
              (the exact rule player_research._card_row checks); rows that already carry per-map 'splits' keep theirs and
              each split gains 'map', 'agent' (Valorant) / 'mode' (CoD, only when the receipt had none) and 'rounds'
  rounds      total rounds over the listed maps (Valorant always; CoD only when every listed map is Search & Destroy)
  overtime    Valorant: a listed map went past 24 rounds (12-12)
  high_round  Valorant: a listed map reached 24+ rounds (13-11 or overtime); CoD: a Search & Destroy map reached 10+ rounds
  blowout     Valorant: a listed map ended in 18 or fewer rounds (13-5 or wider, margin 8+ as on the CS2 card); CoD: a Search & Destroy map ended in 7 or
              fewer rounds (6-1 or wider)
doc["filters"] = {"maps": [[name, maps]], "agents" | "modes": [[name, maps]], "flags": {"high_round": n, "blowout": n,
"overtime": n}} (counts of series). A flag is present only when its rounds are known: missing is never false.
Switch SCOUT_VALCOD_CONTEXT (default "1"; "0" = documents unchanged).
"""
import os

SPORTS = ("valorant", "cod")
SWITCH = "SCOUT_VALCOD_CONTEXT"
VAL_REGULATION = 24          # 13-11 is the longest regulation map; more rounds = overtime
VAL_BLOWOUT = 18             # 13-5 or wider: a margin of 8+ rounds, the CS2 card filter's blowout
COD_SND_HIGH = 10            # 6-4 / 6-5
COD_SND_BLOWOUT = 7          # 6-1 / 6-0
SND = "Search & Destroy"


def on(env=None):
    env = os.environ if env is None else env
    return str(env.get(SWITCH, "1")).strip() != "0"


def _num(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and v == v and abs(v) < 1e9


def _flags(sport, facts):
    out = {}
    if sport == "valorant":
        rounds = [f[3] for f in facts]
        if rounds and all(_num(r) for r in rounds):
            out["rounds"] = int(sum(rounds))
            out["overtime"] = any(r > VAL_REGULATION for r in rounds)
            out["high_round"] = any(r >= VAL_REGULATION for r in rounds)
            out["blowout"] = any(r <= VAL_BLOWOUT for r in rounds)
    else:
        snd = [f[3] for f in facts if f[2] == SND]
        if snd and all(_num(r) for r in snd):
            out["high_round"] = any(r >= COD_SND_HIGH for r in snd)
            out["blowout"] = any(r <= COD_SND_BLOWOUT for r in snd)
            if len(snd) == len(facts):
                out["rounds"] = int(sum(snd))
    return out


def enrich(sport, row, games, event_ids):
    """Add filter fields to `games` (the line doc's series, newest first) in place. `event_ids` = each game's provider event
    id in the same order (None where unknown). -> number of games enriched."""
    if sport not in SPORTS or not on():
        return 0
    block = row.get("valcod") if isinstance(row, dict) else None
    if not isinstance(block, dict) or block.get("v") != 1 or not isinstance(block.get("games"), dict):
        return 0
    stat = (row.get("offer") or {}).get("stat")
    if block.get("stat") != stat:
        return 0
    n = 0
    for game, eid in zip(games, event_ids):
        facts = block["games"].get(eid) if isinstance(eid, str) else None
        if not isinstance(facts, list) or not facts or not isinstance(game, dict):
            continue
        try:
            facts = [f for f in facts if isinstance(f, list) and len(f) == 5 and isinstance(f[0], int)]
            facts.sort(key=lambda f: f[0])
            splits = game.get("splits")
            if isinstance(splits, list) and splits:
                by = {f[0]: f for f in facts}
                if any(not isinstance(s, dict) or s.get("position") not in by for s in splits):
                    continue
                if any(_num(by[s["position"]][4]) and _num(s.get("value")) and abs(by[s["position"]][4] - s["value"]) > .0051
                       for s in splits):
                    continue                            # facts disagree with the receipt's own per-map values
                facts = [by[s["position"]] for s in splits]
                # the splits are the cached snapshot's own dicts: copy, never mutate shared data
                splits = game["splits"] = [dict(s) for s in splits]
                for s, f in zip(splits, facts):
                    if f[1]:
                        s["map"] = f[1]
                    if f[2]:
                        s.setdefault("agent" if sport == "valorant" else "mode", f[2])
                    if _num(f[3]):
                        s["rounds"] = f[3]
            else:
                values = [f[4] for f in facts]
                if (all(_num(v) for v in values) and _num(game.get("value"))
                        and abs(sum(values) - game["value"]) < .0051 and all(f[1] for f in facts)):
                    game["maps"], game["values"] = [f[1] for f in facts], values
            names = [f[1] for f in facts]
            if all(names):
                game["map_names"] = names
            who = [f[2] for f in facts]
            if all(who):
                game["agents" if sport == "valorant" else "modes"] = who
            game.update(_flags(sport, facts))
            n += 1
        except (TypeError, KeyError, ValueError):
            continue
    return n


def log_ids(row):
    """Event ids of an unjoined row's research_log games, in the order _past_games lists them."""
    try:
        return [g[0] if isinstance(g, (list, tuple)) and g else None
                for g in ((row.get("research_log") or {}).get("games") or [])[:20]]
    except (AttributeError, TypeError):
        return []


def raw_ids(row):
    """Event ids of a joined row's history games with a numeric value, in the order line_doc lists them."""
    try:
        return [g.get("event_id") for g in ((row.get("history") or {}).get("games") or [])[:20]
                if isinstance(g, dict) and _num(g.get("value"))]
    except (AttributeError, TypeError):
        return []


def apply(sport, row, games, event_ids):
    """enrich() then filters(): the one call workspace_newsports.line_doc makes. Never raises."""
    try:
        if sport not in SPORTS:
            return None
        enrich(sport, row, games, list(event_ids or []))
        return filters(sport, row, games)
    except Exception:                                   # noqa: BLE001 - research data never fails a card
        return None


def filters(sport, row, games):
    """doc["filters"] for the card: option counts from the snapshot block + series flag counts from the enriched games."""
    if sport not in SPORTS or not on():
        return None
    block = row.get("valcod") if isinstance(row, dict) else None
    if not isinstance(block, dict) or block.get("v") != 1 or block.get("stat") != (row.get("offer") or {}).get("stat"):
        return None
    f = block.get("filters") or {}
    key = "agents" if sport == "valorant" else "modes"
    out = {"maps": [x for x in f.get("maps") or [] if isinstance(x, list) and len(x) == 2][:20],
           key: [x for x in f.get(key) or [] if isinstance(x, list) and len(x) == 2][:30],
           "flags": {k: sum(1 for g in games if isinstance(g, dict) and g.get(k) is True)
                     for k in ("high_round", "blowout", "overtime" if sport == "valorant" else None) if k}}
    return out
