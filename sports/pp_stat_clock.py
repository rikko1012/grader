"""Confirm the +10 minute NBA clock used by three individual PP markets.

The regular scheduled fixture is always the earlier lock. The only evidence
shared between players is timing. Never borrow a stat, identity or price.
"""
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
import os
import re

from . import pp_wager

SECONDARY = frozenset(("Offensive Rebounds", "Defensive Rebounds", "Dunks"))
BASE = frozenset(("Points", "Rebounds", "Assists"))
BAD = (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError)
MARKETS = {"19": "Points", "20": "Assists", "22": "Rebounds", "385": "Dunks", "403": "Offensive Rebounds"}


def typed_market(offer, attrs, rel):
    """Retain only a verified link, never the other markets' price or terms."""
    edge = rel.get("stat_type")
    link = edge.get("data") if isinstance(edge, dict) else None
    sid = link.get("id") if isinstance(link, dict) and link.get("type") == "stat_type" else None
    return (isinstance(sid, str) and sid in MARKETS and MARKETS[sid] == offer[5] == offer[6]
            and offer[1][1].isdigit() and offer[4][1].isdigit()
            and attrs.get("discount") is None and attrs.get("flash_sale_line_score") is None
            and attrs.get("allowed_wager_types") in (None, "under_or_over")
            and attrs.get("group_key") == f"{offer[2][1]}-{sid}-{attrs['game_id']}-{offer[4][1]}-false")


def _isolated_quotes(obs, candidates, conflicts, basis, typed_basis, rejected):
    """Some players have no ordinary market. Prove only the clock convention.

    Require the same exact market on two other scheduled games that day.
    Each witness must have its own two independently typed regulation-start
    markets. No inference from an alternate, another stat or a prior slate.
    The individual offer and game still have to pass _identity themselves.
    """
    witnesses = defaultdict(set)
    targets = []
    valid = {name for sid, name in MARKETS.items() if obs.nba_market_labels.get(sid) == name}
    for game, quotes in candidates.items():
        league, fixture, duration, start, away, home = game
        if game in conflicts or fixture not in obs.nba_tip_games:
            continue
        clock = datetime.fromisoformat(start.replace("Z", "+00:00"))
        for key, actor, stat, kind in quotes:
            if (key not in obs.nba_market_keys or actor[-1] or kind != "standard"
                    or stat not in valid or (game, actor, stat) in rejected):
                continue
            bucket = league, duration, clock.date(), clock.utcoffset(), stat
            identity = frozenset((fixture, obs.nba_clocks[fixture], away, home, *actor[:3]))
            if len(typed_basis.get((game, actor), set()) & valid) >= 2:
                witnesses[bucket].add(identity)
            elif not basis.get((game, actor)):
                targets.append((key, bucket, identity))
    for key, bucket, target in targets:
        if not 2 <= len(witnesses[bucket]) <= 64:
            continue
        independent = (w for w in witnesses[bucket] if w.isdisjoint(target))
        if any(w.isdisjoint(v) for w, v in combinations(independent, 2)):
            yield key


def _identity(obs, refs, entry, kind, ids):
    from . import listed
    key, league, person, game, dur, stat, label, line, raw, sides, pre = entry
    if (not pre or stat != label or (stat not in SECONDARY and stat not in BASE)
            or ids[key] != 1 or not 0 < (listed.num(line) or 0) < 5000
            or refs[league] != "NBA" or listed.DURATIONS.get(refs[dur]) != "full_game"
            or not obs.nba_clocks.get(game)):
        return
    start, state, away, home, cross, parent = refs[game]
    name, team, pos, flagged, tab = refs[person]
    if (state != "scheduled" or cross or parent != "NBA" or tab != "NBA" or team not in (away, home)
            or not away or not home or away == home or listed.atom(name,160) != name
            or any(c in name for c in "+/&,") or len(name.split()) < 2 or listed.atom(pos,50) != pos
            or not re.fullmatch(r"[A-Z]{2,5}", team)):
        return
    original = datetime.fromisoformat(start.replace("Z","+00:00"))
    at = datetime.fromisoformat(raw.replace("Z","+00:00"))
    delay = (at-original).total_seconds()
    if (not original.tzinfo or not at.tzinfo or original.microsecond or original.second
            or at.date() != original.date() or delay != (600 if stat in SECONDARY else 0)):
        return
    opp = home if team == away else away
    if kind != "standard":
        if (kind != "demon" or stat != "Offensive Rebounds" or set(sides) != {"over"} or flagged is not False
                or not obs.nba_early or any(refs[x] != obs.refs.get(x) for x in entry[1:5])):
            return
        stamps = obs.nba_period_clocks
    elif flagged is True:
        if (person not in obs.nba_single_ids or pp_wager.is_combo(True,name,team,away,home,stat)
                or os.getenv("SPORTS_PP_FLAGGED_ANCHOR_1226","1") != "1"):
            return
        stamps = obs.nba_flagged_clocks
    elif flagged is False:
        stamps = obs.nba_clocks
    else:
        return
    if (stamps.get(key) != (obs.nba_clocks[game],opp)
            or (kind == "standard" and set(sides) != {"over","under"})):
        return
    if flagged:
        native = obs.nba_flagged_ids[person]
    else:
        native, exact = obs.nba_player_ids[person]
        if exact != name:
            return
    fixture = (league, game, dur, start, away, home)
    actor = (person, native, name, team, pos, flagged)
    return fixture, actor


def confirmed(obs):
    if os.getenv("SPORTS_PP_NBA_STAT_CLOCK_1229", "1") != "1":
        return set()
    ids = Counter(t[0] for t in obs.buffer)
    ids.update(t[0] for _, t in obs.ladder_buffer or ())
    basis, candidates, identities = defaultdict(set), defaultdict(list), {}
    conflicts = set()
    typed_basis = defaultdict(set)
    seen, rejected = set(), set()
    market_clock = (bool(obs.nba_market_keys) and os.getenv("SPORTS_PP_NBA_MARKET_TIP_1230", "1") == "1")

    def collect(refs, kind, t):
        try:
            resolved = _identity(obs, refs, t, kind, ids)
            if not resolved:
                return
            game, player = resolved
            if market_clock and kind == "standard" and not player[-1]:
                token = game, player, t[5]
                start = datetime.fromisoformat(game[3].replace("Z", "+00:00"))
                at = datetime.fromisoformat(t[8].replace("Z", "+00:00"))
                if token in seen or at.utcoffset() != start.utcoffset():
                    rejected.add(token)
                    typed_basis[game, player].discard(t[5])
                elif (t[5] in BASE and t[0] in obs.nba_market_keys and game[1] in obs.nba_tip_games):
                    typed_basis[game, player].add(t[5])
                seen.add(token)
            for token in (player[0], player[1], player[2]):
                if identities.setdefault((game, token), player) != player:
                    conflicts.add(game)
            if t[5] in BASE:
                basis[game,player].add(t[5])
            elif len(candidates[game]) < 256:
                candidates[game].append((t[0],player,t[5],kind))
            else:
                conflicts.add(game)
        except BAD:
            return

    for t in obs.buffer:
        if t[0] in obs.nba_clocks or t[0] in obs.nba_flagged_clocks:
            collect(obs.refs,"standard",t)
    for kind,t in obs.ladder_buffer or ():
        if t[0] in obs.nba_period_clocks and t[5] == "Offensive Rebounds":
            collect(obs.ladder_refs,kind,t)

    accepted = set()
    for game, quotes in candidates.items():
        if game in conflicts:
            continue
        # A witness has its own ordinary full-game line on the earlier clock.
        # An unanchored player, alternate or malformed combo cannot be a witness.
        by_team, by_stat = defaultdict(set), defaultdict(set)
        for _, actor, stat, kind in quotes:
            if kind == "standard" and not actor[-1] and basis.get((game,actor)):
                by_team[actor[3]].add(actor)
                by_stat[stat].add(actor)
        if len(by_team) != 2:
            continue
        for key, actor, stat, kind in quotes:
            own = basis.get((game,actor), ())
            if kind == "standard" and not actor[-1] and own:
                # This is already an ordinary two-market clock match. Keep
                # its proof available after the lock for the inventory audit.
                accepted.add(key)
                continue
            if (actor[-1] and len(own) < 2) or (kind != "standard" and not own):
                continue
            if not any(p != actor for p in by_stat[stat]):
                continue
            if all(any(p != actor for p in side) for side in by_team.values()):
                accepted.add(key)
    if market_clock:
        accepted.update(_isolated_quotes(obs, candidates, conflicts, basis, typed_basis, rejected))
    return accepted
