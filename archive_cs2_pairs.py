"""Recheck native two-map receipts against existing completed player-card batches."""
import json
import logging
import os

# Only the two Maps 1-2 indexes can hold pending rows. Count the ASCII
# payload and a conservative allowance for the list, keys and indexes.
PAIR_BYTES = 8 * 1024 * 1024
_log = logging.getLogger(__name__)


def pair_receipt(detail, stat, event):
    """Recognize the two native receipt formats. Neither proves a result by itself."""
    from cs2_peer_legacy import unique
    try:
        doc = json.loads(detail, object_pairs_hook=unique)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("schedule"), dict):
        return None
    if set(doc) == {"schedule"}:
        return doc
    # picklog._settle_hltv attaches extra evidence on a delayed HS settlement.
    # Never use a secondary feed as history. Every count must be independently
    # available on the final HLTV boards and match in order at display time.
    if (stat != "hs" or set(doc) != {"schedule", "hltv_match", "headshot_sources", "per_map"}
            or type(doc["hltv_match"]) is not int or str(doc["hltv_match"]) != str(event)):
        return None
    sources, pairs = doc["headshot_sources"], doc["per_map"]
    if (not isinstance(sources, list) or len(sources) != 2
            or any(s not in ("hltv", "cito", "cs2observer") for s in sources)
            or sources == ["hltv", "hltv"] or not isinstance(pairs, list) or len(pairs) != 2):
        return None
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(v) is not int for v in pair)
                or not 0 <= pair[1] <= pair[0] < 10**8):
            return None
    return doc


class Index(dict):
    """Only proven direct calls are dictionary entries. These private
    candidates require a fresh scoreboard every time they are considered."""
    def __init__(self, at):
        super().__init__()
        self.pairs = {}
        self.at = at
        self.room = PAIR_BYTES

    def log_size(self, market):
        # Once per build, never per member read. Do not log players, events,
        # or payloads. Count after dropping conflicting pregame calls.
        if market is not None and market[1] != "12":
            return
        rows = sum(len(calls) for events in self.pairs.values() for calls in events.values())
        # Production emits warnings by default. Signal the final eighth of
        # capacity while there is still space to finish building the index.
        _log.log(logging.WARNING if self.room <= PAIR_BYTES // 8 else logging.INFO,
                 "cs2_pair_index market=%s rows=%d room_bytes=%d overflow=%s",
                 market[0] if market else "all", rows, max(0, self.room), self.room < 0)

    def defer(self, r, push, m, event):
        if self.room < 0 or os.getenv("SCOUT_CS2_PAIR_CALLS", "1") != "1":
            return
        try:
            if (m["on_board"] != 1 or m["scope"] != "12" or m["book"] not in ("underdog", "prizepicks")
                    or not m["actual_maps"] or len(m["actual_maps"]) > 512
                    or not m["detail"] or len(m["detail"]) > 2048
                    or pair_receipt(m["detail"], m["stat"], event) is None):
                return
            # A compact copy of the thin joined public row, never a full export or game.
            keys = ("match", "p", "p_raw", "cal_v", "over", "actual", "line", "prop", "scope", "start",
                    "logged", "forecast_id", "book")
            data = json.dumps([{k: r[k] for k in keys if k in r}, push, m], separators=(",", ":"), allow_nan=False)
            self.room -= len(data) + 768
            if self.room < 0:
                # A partial index might accept one half of a duplicate.
                # Discard this optional layer and leave verified records alone.
                self.pairs.clear()
                return
            self.pairs.setdefault((str(m["player_id"]), m["stat"]), {}).setdefault(int(event), []).append(data)
        except (ValueError, TypeError, RecursionError):
            return


def snapshot(index, pid, stat):
    rows = getattr(index, "pairs", {}).get((str(pid), stat), {})
    if not rows or os.getenv("SCOUT_CS2_PAIR_CALLS", "1") != "1":
        return {}, ()
    import matchid
    import player_research_cs2 as cards
    import research_focus
    if not research_focus.enabled():
        return {}, ()
    # team_key() can start a refresh. Use the already-built name table
    # only as a veto, never as a substitute for a historical team.
    names = matchid._S.get("index")
    games = {}
    for mid in rows:
        gen, game = cards.call_game(mid)
        if game and names and any(matchid._resolve(names, name)[0] != f"team:{tid}"
                                  for name, tid in zip(game["names"], game["teams"])):
            gen, game = None, None
        games[mid] = gen, game
    return games, tuple((mid, gen) for mid, (gen, _) in games.items())


def confirmed(m, event, game, at):
    """Same verified result, schedule and exact identity gates as Similar.
    Keep a missing or contradictory proof out of the verified count."""
    import research_cs2 as R
    import research_focus as F
    from scope import scope_total
    try:
        pid, mid = int(m["player_id"]), int(event)
        start, stamp = F._utc(m["start"]), F._utc(m["settled_at"])
        if (game.get("_completed") is not True or game["mid"] != mid or m["scope"] != "12"
                or not stamp or not start or not start <= stamp <= at or start.date().isoformat() != game["date"]
                or not F._num(m["lambda"]) or m["lambda"] < 0 or not F._num(m["actual"])
                or len({row["id"] for row in game["maps"]}) != len(game["maps"])
                or len(game["teams"]) != 2 or len(set(game["teams"])) != 2
                or not all(type(t) is int and t > 0 for t in game["teams"])):
            return None
        maps, checks = [], []
        for n, row in enumerate(game["maps"][:2], 1):
            player = row["players"][pid]
            team = player["team"]
            if (type(row["n"]) is not int or row["n"] != n or type(row["id"]) is not int or row["id"] <= 0
                    or R.map_key(row["name"]) in ("", "unknown", "default", "tbd", "forfeit")
                    or R._norm(player["name"]) != R._norm(m["nick"])
                    or sum(R._norm(x["name"]) == R._norm(m["nick"]) for x in row["players"].values()) != 1):
                return None
            i = game["teams"].index(team)
            own, opp = game["names"][i], game["names"][1-i]
            if (not R._norm(own) or not R._norm(opp) or R._norm(own) != R._norm(m["team"])
                    or R._norm(opp) != R._norm(m["opponent"])):
                return None
            kills, hs = player["kills"], player.get("hs")
            if type(kills) is not int or kills < 0 or (hs is not None and (type(hs) is not int or not 0 <= hs <= kills)):
                return None
            maps.append([n, R.map_key(row["name"]), kills, None, None, R.verified_hs(kills, hs),
                         row["score"][i], row["score"][1-i]])
            checks.append(dict(number=n, kills=kills, headshots=hs))
        if len(maps) != 2 or scope_total(checks, "12", m["stat"]) != (m["actual"], [1, 2]):
            return None
        # The revision being shown must predate both advertised starts.
        # _call already bounds first_logged <= logged < the actual start.
        p = dict(m, logged_at=m["logged"], result=m["detail"])
        if F._pair_evidence(R, p, event, {"maps": maps}, m["stat"], start):
            return m["actual"]
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError, RecursionError):
        pass
    return None
