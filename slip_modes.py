"""Auto-build modes bm-1 (owner 2026-12-17: "add a correlation slip button to auto-build etc different ways for people to automatically
build using our props"). Pure functions: which legs a mode may use and how they are combined. No I/O but load_table (one JSON file),
no grader, no sport code. A mode never changes a grade, chance, side, projection or stake: it only changes WHICH pool legs go together.

Modes (MODES): corr, game, around, soon, watch, mixed. "Top picks" is not here: it is slip_quality.build, called as it always was.

The pair table (slip_correlation.json, contract corr-1) lists pairs of props in ONE game whose chosen sides were measured to land
together more often than two unrelated picks. How a row is read for two legs a, b of one game:
  - it matches when sport, period and team relation (team = teammates, opp = opponents) agree and each leg has its stat and, where the
    row names one, its role; a row's a / b order is irrelevant; role null = any role; a two-part role ("IGL · AWPer") has both parts;
  - FOR: the two legs' sides stand as the row says (same / opposite), its lift, holdout lift and holdout interval are above zero, and its
    rho is at least LINK_RHO. A weaker row joins nothing (NBA has only those on 2026-12-17, so NBA has no correlated picks);
  - AGAINST: the row is listed for the other side relation (at any rho), or its own lift is below zero for these sides. Any AGAINST row
    wins over every FOR row, whatever roles they name: a pair the table lists as working against itself is never on a slip.
A role the leg does not carry is no match, never a guess.
Rules of a corr / game slip (checked again on every finished slip by slip_problems):
  - at least one FOR pair;
  - legs that share a game are connected through FOR pairs (QB-WR1 and QB-WR2 connect all three), with no AGAINST pair among them;
  - an Over and an Under of one game only as a FOR pair (slip_quality keeps every other same-match leg on one side);
  - every other rule of slip_quality.problems and the platform's entry rules. Legs from other games fill what the pairs leave open.
Order: more FOR pairs first, then their rho, then slip_quality's own per-leg order (with its reuse penalty). Search: bounded
(GROUP_BEAM / COMBO_NODES)."""
import json
import math
import os

import slip_quality as sq
import workspace_rules as rules

VERSION = "bm-1"
TABLE_NAME = "slip_correlation.json"
MODES = ("corr", "game", "around", "soon", "watch", "mixed")
PAIR_MODES = ("corr", "game")
WINDOWS = (1, 3, 6)                 # hours: the "Starting soon" choices
WATCH_MAX = 100                     # the hub keeps at most 100 watched players
GAME_LEGS = 28                      # legs of one game and side that enter the group search
GROUP_BEAM, GROUP_BEAM_ONE = 20, 60     # groups kept per size and game (one chosen game: wider)
PROP_LINES, TEAM_LEGS = 2, 8        # ... of which at most this many lines of one prop and side, and this many sure places per team
FILL_PER_GAME, FILL_MAX = 3, 80     # unpaired legs from other games that may complete a slip
COMBO_NODES = 6000                  # per slip
LINK_RHO = 0.10                     # a listed pair joins two legs only from this rho up (decided 2026-12-17; never lowered for a sport)
PAIR_W, RHO_W = 1000.0, 100.0       # one more listed pair outranks every rho, and rho outranks the per-leg order
TABLE_MAX_BYTES, TABLE_MAX_ROWS = 4_000_000, 5000


def enabled():
    """SCOUT_BUILD_MODES, read per request. Default on; "0" = the page and answers of before."""
    return os.environ.get("SCOUT_BUILD_MODES", "1").strip() != "0"


# ---------------------------------------------------------------------------------------------------------------- the pair table

def _norm(s):
    return " ".join(str(s or "").lower().split())


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class Table:
    """The checked pair table, indexed for lookups. Rows keep their own fields."""

    def __init__(self, doc):
        self.version, self.as_of, self.rows = doc["version"], doc.get("as_of"), doc["pairs"]
        self.index, self.stats = {}, {}
        for r in self.rows:
            ss = frozenset((_norm(r["a"]["stat"]), _norm(r["b"]["stat"])))
            self.index.setdefault((r["sport"], _norm(r["period"]), r["rel"], ss), []).append(r)
            self.stats.setdefault((r["sport"], _norm(r["period"])), set()).update(ss)

    def sports(self):
        """Sports with a pair that can join two legs."""
        return tuple(sorted({r["sport"] for r in self.rows if _joins(r)}))

    def relation(self, a, b):
        """-> ("for" | "against" | None, row or None) for two legs of ONE game."""
        period = _norm(a["period"])
        if a["sport"] != b["sport"] or period != _norm(b["period"]):
            return None, None
        rel = "team" if _team(a) == _team(b) else "opp"
        rows = self.index.get((a["sport"], period, rel, frozenset((_norm(a["stat"]), _norm(b["stat"])))))
        sides = "same" if a["side"] == b["side"] else "opposite"
        hit = None
        for r in rows or ():
            if not (_end(r["a"], a) and _end(r["b"], b) or _end(r["a"], b) and _end(r["b"], a)):
                continue
            if (r["sides"] != sides and _works(r)) or (r["sides"] == sides and r["lift"] < 0):
                return "against", r
            if r["sides"] == sides and _joins(r) and (hit is None or r["rho"] > hit["rho"]):
                hit = r
        return ("for", hit) if hit else (None, None)


def _works(r):
    return r["lift"] > 0 and r["holdout_lift"] > 0 and r["holdout_ci"][0] > 0


def _joins(r):
    return _works(r) and r["rho"] >= LINK_RHO


def pair_id(r):
    """A row's stable name in the log: sport|period|rel|sides|stat:role|stat:role."""
    return "|".join([r["sport"], r["period"], r["rel"], r["sides"]] + [f"{e['stat']}:{e.get('role') or '*'}" for e in (r["a"], r["b"])])


def _end(end, leg):
    if _norm(end["stat"]) != _norm(leg["stat"]):
        return False
    want = end.get("role")
    if want is None:
        return True
    have = _norm(leg.get("role"))
    return _norm(want) == have or _norm(want) in [p.strip() for p in have.split("·")]


def _team(l):
    return _norm(l.get("team"))


def check_table(doc):
    """None when the document follows the corr-1 contract, else what is wrong (server log only)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("version"), str) or not doc["version"].startswith("corr-"):
        return "no corr- version"
    rows = doc.get("pairs")
    if not isinstance(rows, list) or len(rows) > TABLE_MAX_ROWS:
        return "pairs is not a list of a usable size"
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or not isinstance(r.get("sport"), str) or r.get("rel") not in ("team", "opp") or r.get("sides") not in ("same", "opposite"):
            return f"pair {i}: sport, rel or sides"
        if not isinstance(r.get("period"), str) or not r["period"]:
            return f"pair {i}: period"
        for k in ("a", "b"):
            e = r.get(k)
            if not isinstance(e, dict) or not isinstance(e.get("stat"), str) or not e["stat"] or not (e.get("role") is None or (isinstance(e["role"], str) and e["role"])):
                return f"pair {i}: end {k}"
        if not _num(r.get("rho")) or not -1 <= r["rho"] <= 1 or not _num(r.get("lift")) or r["lift"] <= -1 or not _num(r.get("holdout_lift")):
            return f"pair {i}: rho or lift"
        ci = r.get("holdout_ci")
        if not isinstance(ci, list) or len(ci) != 2 or not all(_num(x) for x in ci) or ci[0] > ci[1]:
            return f"pair {i}: holdout_ci"
        if not _num(r.get("n_games")) or r["n_games"] <= 0:
            return f"pair {i}: n_games"
    return None


_LOADED = {}                        # {path: ((mtime_ns, size), Table or None)}: the one table file in use


def load_table(path):
    """The checked Table at `path`, or None (missing, unreadable or outside the contract). Read again only when the file changes."""
    path = str(path)
    try:
        st = os.stat(path)
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        _LOADED.pop(path, None)
        return None
    hit = _LOADED.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    table, why = None, None
    try:
        if st.st_size > TABLE_MAX_BYTES:
            raise ValueError("file too large")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        why = check_table(doc)
        table = None if why else Table(doc)
    except (OSError, ValueError, RecursionError) as e:
        why = f"{type(e).__name__}: {e}"
    if why:
        print(f"slip_modes: {TABLE_NAME} not used ({str(why)[:160]})", flush=True)
    if len(_LOADED) > 4:
        _LOADED.clear()
    if table is not None:
        table.stamp = stamp
    _LOADED[path] = (stamp, table)
    return table


def pair_sports(table, platform, sports=sq.SPORTS):
    """The given sports in which this platform takes same-game legs AND the table has a pair a slip can hold."""
    have = table.sports() if table else ()
    return tuple(s for s in sports if s in have and sq.same_match_allowed(platform, s))


def _game(l):
    return (l["sport"], l["event"])


def slip_problems(legs, table, mode, platform, entry_type=None, game=None):
    """Every rule a finished corr / game slip breaks ([] = it passes): slip_quality.problems plus the pair rules above."""
    out = list(sq.problems(legs, platform, entry_type, same_match=True, opposite_ok=True))
    links, n_for, by_game = {i: set() for i in range(len(legs))}, 0, {}
    for i, a in enumerate(legs):
        by_game.setdefault(_game(a), set()).add(i)
        for j in range(i + 1, len(legs)):
            b = legs[j]
            if _game(a) != _game(b):
                continue
            kind = table.relation(a, b)[0]
            if kind == "against":
                out.append(f"{a['player']} and {b['player']} are listed as working against each other.")
            elif kind == "for":
                n_for += 1
                links[i].add(j)
                links[j].add(i)
            elif a["side"] != b["side"]:
                out.append(f"{a['player']} and {b['player']} share a game on opposite sides with no listed pair.")
    if not n_for:
        out.append("No listed pair on this slip.")
    for members in by_game.values():
        seen, todo = set(), [min(members)]
        while todo:
            i = todo.pop()
            if i not in seen:
                seen.add(i)
                todo.extend(links[i] - seen)
        if seen != members:
            out.append("Same-game legs with no listed pair connecting them.")
    if mode == "game" and set(by_game) != {tuple(game or ())}:
        out.append("Not all legs are from the chosen game.")
    return out


# ---------------------------------------------------------------------------------------------------------------- words

_PASS = {"pass_yds", "pass_cmp", "pass_att", "pass_td", "pass_rush_yds"}
_CATCH = {"rec", "rec_yds", "targets", "rush_rec_yds", "rec_td"}
_POINTS = {"points", "pra", "pr", "pa", "threes", "fgm"}
_CATCHER = {"wr": "their receiver", "te": "their tight end", "rb": "their running back"}


def stat_words(l):
    """'Receiving yards' -> 'receiving yards'; a label with its own capitals or signs (PRA, Pts+Reb) stays as it is."""
    t = str(l.get("stat_label") or l.get("stat") or "")
    return t.lower() if t and all(w.isalpha() and (w.islower() or w.istitle()) for w in t.replace("-", " ").split()) else t


def _of(name):
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _family(a, b, team):
    """The plain reason two linked legs go together, by pair family. over / under: the pair's shared side; a mixed pair names both."""
    sport, sa, sb = a["sport"], _norm(a["stat"]), _norm(b["stat"])
    stats, over = {sa, sb}, a["side"] == "over"
    if a["side"] != b["side"]:
        if sport == "nfl" and team:
            qb = a if sa in _PASS else b
            return "more passing leaves fewer runs" if qb["side"] == "over" else "more running leaves fewer passes"
        if sport == "nfl":
            return "the team that is ahead runs more and the other team runs less"
        if sport == "soccer":
            gk = a if "goalie" in sa or "save" in sa else b
            return "a goal for one team counts against the other team's goalkeeper" if gk["side"] == "under" else "fewer goals help the other team's goalkeeper"
        if sport in ("lol", "dota"):
            if stats == {"deaths"}:
                return "the team that loses the fights dies more and the other team dies less"
            return "a team that wins its fights gets the kills and dies less" if team else "when one team wins the fights, the other gets fewer kills"
        return "one tends to go up when the other goes down"
    if sport == "nfl" and team and stats <= _PASS | _CATCH:
        if stats & _PASS and stats & _CATCH:
            return "every catch counts for both" if over else "fewer catches hold both down"
        return "more passing gives both more chances" if over else "less passing gives both fewer chances"
    if sport == "nba" and team and "assists" in stats and stats & _POINTS:
        return "an assist needs a teammate's basket"
    if sport == "cs2":
        if team:
            return "teammates play the same rounds, so more rounds give both more chances" if over else "teammates play the same rounds, so fewer rounds give both fewer chances"
        what = "kills" if stats == {"kills"} else "headshots" if stats == {"hs"} else "kills and headshots"
        return f"long matches raise both teams' {what}" if over else f"short matches hold down both teams' {what}"
    if sport in ("lol", "dota"):
        if not team and "deaths" in stats and stats & {"kills", "assists"}:
            return "a kill or assist for one team is a death for the other"
        if team and stats == {"kills", "assists"}:
            return "an assist needs a teammate's kill"
        return "long games give both more time" if over else "short games give both less time"
    if sport == "soccer" and not team and any("save" in x for x in stats):
        return "a save needs a shot on target"
    return "they are teammates in the same game" if team else "both teams share the pace of one game"


def pair_text(a, b):
    """One sentence for a linked pair, in plain words: a tendency and what ties the two. Never a number."""
    team, who = _team(a) == _team(b), ""
    if a["sport"] == "nfl" and team and _norm(b["stat"]) in _PASS and _norm(a["stat"]) not in _PASS:
        a, b = b, a                                                 # the quarterback reads first
    why = _family(a, b, team)
    if a["sport"] == "nfl" and team and _norm(a["stat"]) in _PASS:
        who = _CATCHER.get(_norm(b.get("role")), "their teammate") + " "
    if a["side"] != b["side"]:
        x, y = ((l, "Over" if l["side"] == "over" else "Under") for l in (a, b))
        return f"{_of(x[0]['player'])} {stat_words(x[0])} {x[1]} and {who}{_of(y[0]['player'])} {stat_words(y[0])} {y[1]} tend to hit together: {why}."
    move = "rise" if a["side"] == "over" else "fall"
    return f"{_of(a['player'])} {stat_words(a)} and {who}{_of(b['player'])} {stat_words(b)} tend to {move} together: {why}."


PAYOUT_NOTE = "The app sets the payout for same-game picks."
PP_CLOSED = "Grader builds these slips on Underdog for your sports. Choose Underdog under Platform."


def _names(sports):
    n = [sq.SPORT_LABEL.get(s, s) for s in sports]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " or " + n[-1] if n else "these sports"


def _or(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def leg_words(l):
    return f"{l['player']} {'Over' if l['side'] == 'over' else 'Under'} {l['line']} {stat_words(l)}"


# why a chosen prop cannot anchor a batch: slip_quality.exclusion's codes and the route's own, in member words
AROUND_WHY = {
    "sharp_disagree": "Sportsbook prices disagree with this side. Choose another pick.",
    "zero_signal": "Settled results show no reliable advantage in this market. Choose another pick.",
    "gone": "That pick is no longer on the board. Choose another one.",
    "held": "Grader is holding its read on that pick right now. Choose another one.",
    "contained": "Grader gives no letter on that pick right now. Choose another one.",
    "feed": "The app's board is not answering right now, so that pick cannot be checked. Try again in a minute.",
    "stale": "The app's board is not answering right now, so that pick cannot be checked. Try again in a minute.",
    "started": "That game has started or starts within 2 minutes. Choose a later game.",
    "side": "The app does not offer Grader's side on that pick. Choose another line.",
    "settle": "That pick cannot be settled from a saved forecast. Choose another one.",
    "no_forecast": "That pick has no saved forecast to settle from. Choose another line.",
    "chance": "Grader has no model estimate for that pick. Choose another one.",
    "degenerate": "The projection is too far from the line to use that pick. Choose another line.",
    "team": "The app gives no team for that player, so its two-team rule cannot be checked. Choose another one.",
    "grade": "That pick is a Lean or below the letter grades Auto-build uses. Choose a pick with a letter grade.",
    "stake": "The CS2 model holds that pick at 0 units. Choose another one.",
    "no_stake": "That pick is at 0 units on the board. Choose another one.",
    "role_change": "That player just changed role, so their headshot lines stay out of slips. Choose another line.",
    "platform": "That pick is on another app. Choose its app under Platform.",
    "sport": "Auto-build does not use that sport.",
    "invalid": "That pick could not be read from the board. Choose another one."}
AROUND_FILTER = {
    "side": "That pick is outside your Overs / Unders choice. Set Pick side to Either side.",
    "market": "Its market is unticked under More filters. Tick it to build around that pick.",
    "excluded": "That line changed while the batch was being checked. Build again to use the current line.",
    "awp_hs": "AWPer headshots is set to Leave out. Set it to Allow to build around that pick.",
    "line_rule": "Your Goblins setting leaves that line out. Change Goblins to build around that pick."}


STANDARD_ONLY = "Grader builds from standard lines only. Choose the standard line of that prop."      # gen-1: there is no goblin setting any more


def around_why(code, filtered=False):
    if code == "line_rule" and sq.gen_all_on():
        return STANDARD_ONLY
    return (AROUND_FILTER if filtered else AROUND_WHY).get(code) or AROUND_WHY.get(code) or "Auto-build cannot use that pick right now. Choose another one."


# ---------------------------------------------------------------------------------------------------------------- search (corr / game)

class _Links:
    """FOR / AGAINST bit masks between the legs of one game (one player's two legs, and an Over with an Under that no FOR row joins, rule
    each other out). rho: {(i, j): the joining row's rho}."""

    def __init__(self, legs, table):
        n = len(legs)
        link, bad, rho = [0] * n, [0] * n, {}
        for i in range(n):
            for j in range(i + 1, n):
                kind, row = ("against", None) if legs[i]["pkey"] == legs[j]["pkey"] else table.relation(legs[i], legs[j])
                if kind is None:
                    if legs[i]["side"] == legs[j]["side"]:
                        continue
                    kind = "against"
                if kind == "for":
                    rho[i, j] = rho[j, i] = row["rho"]
                m = link if kind == "for" else bad
                m[i] |= 1 << j
                m[j] |= 1 << i
        self.legs, self.link, self.bad, self.rho = legs, link, bad, rho


def _trim(legs, table):
    """The best legs of one game that have a listed partner, each kept with its best partner (about GAME_LEGS)."""
    legs = [l for l in legs if _norm(l["stat"]) in table.stats.get((l["sport"], _norm(l["period"])), ())]
    legs.sort(key=sq.order_key)
    per, some = {}, []
    for l in legs:                                          # many lines of one prop never push the rest of the game out
        k = (l["pkey"], l["stat"], l["period"], l["side"])
        per[k] = per.get(k, 0) + 1
        if per[k] <= PROP_LINES:
            some.append(l)
    g = _Links(some[:5 * GAME_LEGS], table)
    keep = set()
    for t in {_team(l) for l in g.legs}:                    # each team keeps its best linked legs: a slip needs both teams
        for i in [i for i in range(len(g.legs)) if g.link[i] and _team(g.legs[i]) == t][:TEAM_LEGS]:
            keep.add(i)
            keep.add((g.link[i] & -g.link[i]).bit_length() - 1)
    for i in range(len(g.legs)):
        if len(keep) >= GAME_LEGS:
            break
        if g.link[i]:
            keep.add(i)
            keep.add((g.link[i] & -g.link[i]).bit_length() - 1)       # legs are best first: the lowest bit is the best partner
    return [g.legs[i] for i in sorted(keep)]


def _grow(g, score, max_k, beam, goblin_cap, st):
    """Connected groups of 2..max_k legs of one game -> {k: [(value, legs)]}, best first. score(leg) None = not usable now."""
    legs = g.legs
    sc = [score(l) for l in legs]
    gob = [1 if l.get("line_type") == "goblin" else 0 for l in legs]
    team = [_team(l) for l in legs]
    keys = [l["key"] for l in legs]
    allowed = sum(1 << i for i, s in enumerate(sc) if s is not None)
    level = [(s, 1 << i, g.link[i] & allowed, g.bad[i], gob[i], (i,)) for i, s in enumerate(sc) if s is not None]
    out = {}
    for k in range(2, max_k + 1):
        seen, nxt = set(), []
        for val, mask, reach, bad, gb, idx in level:
            todo = reach & ~mask & ~bad
            while todo:
                bit = todo & -todo
                todo ^= bit
                m2 = mask | bit
                if m2 in seen:
                    continue
                seen.add(m2)
                st["nodes"] += 1
                j = bit.bit_length() - 1
                if goblin_cap is not None and gb + gob[j] > goblin_cap:
                    continue
                pairs = sum(PAIR_W + RHO_W * g.rho[j, i] for i in idx if (j, i) in g.rho)
                nxt.append((val + sc[j] + pairs, m2, (reach | g.link[j]) & allowed, bad | g.bad[j], gb + gob[j], idx + (j,)))
        if not nxt:
            break
        nxt.sort(key=lambda t: (-t[0], sorted(keys[i] for i in t[5])))
        two = [t for t in nxt if len({team[i] for i in t[5]}) > 1]          # a whole slip from one game needs both teams
        one = [t for t in nxt if len({team[i] for i in t[5]}) == 1]
        if len(two) > beam or len(one) > beam:
            st["cut"] = True
        level = sorted(two[:beam] + one[:beam], key=lambda t: -t[0])
        out[k] = [(t[0], [legs[i] for i in t[5]]) for t in level]
    return out


def _combine(groups, size, opts, table, taken, goblin_cap, st):
    """The best valid slip from whole groups of different games: most listed pairs, then the per-leg order. groups: {k: [(value,
    legs)]} best first; k = 1 the unpaired legs that may complete a slip."""
    platform, et, mix, mode, game = opts["platform"], opts.get("entry_type"), opts.get("mix") or "any", opts["mode"], opts.get("game")
    top = {k: v[0][0] for k, v in groups.items() if v}
    ub = [0.0] + [-math.inf] * size
    for r in range(1, size + 1):
        ub[r] = max([top[k] + ub[r - k] for k in top if k <= r], default=-math.inf)
    best = {"v": -math.inf, "legs": None}
    nodes = [0]

    def ok(chosen):
        if frozenset(l["key"] for l in chosen) in taken or (mix == "mixed" and len({l["sport"] for l in chosen}) < 2):
            return False
        return not slip_problems(chosen, table, mode, platform, et, game)

    def dfs(k_at, i_at, left, val, chosen, games_, players, gb):
        for k in range(min(k_at, left), 0, -1):
            if k == 1 and not chosen:
                return                                              # a slip starts from a listed pair
            rows = groups.get(k) or ()
            for i in range(i_at if k == k_at else 0, len(rows)):
                v, legs = rows[i]
                if val + v + ub[left - k] <= best["v"]:
                    break
                nodes[0] += 1
                if nodes[0] > COMBO_NODES:
                    st["cut"] = True
                    return
                if _game(legs[0]) in games_ or any((l["sport"], l["pkey"]) in players for l in legs):
                    continue
                if chosen and legs[0]["sport"] != chosen[0]["sport"] and (platform == "underdog" or mix == "single"):
                    continue
                g2 = gb + sum(1 for l in legs if l.get("line_type") == "goblin")
                if goblin_cap is not None and g2 > goblin_cap:
                    continue
                now = chosen + legs
                if left == k:
                    if ok(now):
                        best["v"], best["legs"] = val + v, now
                else:
                    dfs(k, i + 1, left - k, val + v, now, games_ | {_game(legs[0])}, players | {(l["sport"], l["pkey"]) for l in legs}, g2)
                if nodes[0] > COMBO_NODES:
                    return

    dfs(size, 0, size, 0.0, [], frozenset(), frozenset(), 0)
    st["nodes"] += nodes[0]
    return best["legs"]


def _candidates(legs, opts):
    """The platform's legs a corr / game slip may hold: the member's line rule, one maps scope."""
    lines = opts.get("lines") or "all"
    return sq.scope_choice([l for l in legs if l["book"] == opts["platform"] and sq.line_ok(l, lines)])[0]


def _linked(cands, table):
    """{(sport, event): _Links} of every game with a listed pair, in the sports whose same-game picks the app takes."""
    by = {}
    for l in cands:
        if sq.same_match_allowed(l["book"], l["sport"]):
            by.setdefault(_game(l), []).append(l)
    trimmed = {k: _trim(v, table) for k, v in by.items()}
    return {k: _Links(v, table) for k, v in trimmed.items() if v}


class _Uses:
    """What the batch has used so far, by the member's reuse rule."""

    def __init__(self, opts):
        self.by_player = bool(opts.get("no_repeat_players"))
        self.no_repeat = bool(opts.get("no_repeat")) or self.by_player
        self.props, self.players, self.taken = {}, {}, set()

    def blocked(self, l):
        return self.no_repeat and ((l["sport"], l["pkey"]) in self.players if self.by_player else l["prop"] in self.props)

    def count(self, l):
        return 0 if self.no_repeat else self.props.get(l["prop"], 0) + self.players.get((l["sport"], l["pkey"]), 0)

    def add(self, legs, skip=None):
        self.taken.add(frozenset(l["key"] for l in legs))
        for l in legs:
            if l is not skip:
                self.props[l["prop"]] = self.props.get(l["prop"], 0) + 1
                self.players[(l["sport"], l["pkey"])] = self.players.get((l["sport"], l["pkey"]), 0) + 1


def build_pairs(legs, opts, table):
    """One corr / game batch. legs: the ranked pool after the member's filters; opts: slip_quality.build's plus mode and game
    (sport, event). -> slip_quality.build's shape, each slip with its pairs."""
    platform, et, mode, size, count = opts["platform"], opts.get("entry_type"), opts["mode"], int(opts["size"]), int(opts["count"])
    cap = sq.max_goblins(opts.get("lines") or "all")
    cands = _candidates(legs, opts)
    if mode == "game":
        cands = [l for l in cands if _game(l) == tuple(opts["game"])]
    ranked_n = sum(1 for l in legs if l["book"] == platform)
    links = _linked(cands, table)
    used, slips, st = _Uses(opts), [], {"nodes": 0, "cut": False}
    beam = GROUP_BEAM_ONE if len(links) <= 2 else GROUP_BEAM

    def score(l):
        return None if used.blocked(l) else sq._score(l, used.count)

    grown = {k: _grow(g, score, size, beam, cap, st) for k, g in links.items()}
    while len(slips) < count:
        groups = {}
        for got in grown.values():
            for k, rows in got.items():
                groups.setdefault(k, []).extend(rows)
        for rows in groups.values():
            rows.sort(key=lambda t: (-t[0], sorted(l["key"] for l in t[1])))
        if mode == "corr":
            fill, per, n = [], {}, {}
            one = platform == "underdog" or opts.get("mix") == "single"       # a slip is one sport: each sport gets its own reserve
            for s, l in sorted(((score(l), l) for l in cands if not used.blocked(l)), key=lambda t: (-t[0], t[1]["key"])):
                k = l["sport"] if one else None
                if per.get(_game(l), 0) < FILL_PER_GAME and n.get(k, 0) < FILL_MAX:
                    per[_game(l)] = per.get(_game(l), 0) + 1
                    n[k] = n.get(k, 0) + 1
                    fill.append((s, [l]))
            groups[1] = fill
        got = _combine(groups, size, opts, table, used.taken, cap, st)
        if not got:
            break
        reused = any(used.count(l) for l in got)
        used.add(got)
        slips.append(_pair_slip(sorted(got, key=lambda l: l["rank"]), table, mode, platform, et, ranked_n, reused))
        hit = {_game(l) for l in got}                               # only the games this slip used rank differently now
        for k, g in links.items():
            if k in hit:
                grown[k] = _grow(g, score, size, beam, cap, st)
    sq.autobuild_entry.audit_inputs(slips, platform, et, size, linked=True)
    short = _pair_shortage(cands, links, slips, opts, table, used) if len(slips) < count else None
    other = None if slips or mode != "corr" or opts.get("probe") else _other_app(legs, opts, table)
    if other and not links and any(s in pair_sports(table, platform) for s in opts.get("sports") or ()):
        here, there = rules.LABEL.get(platform, platform), rules.LABEL.get(other, other)
        short = f"No two eligible legs of one game on {here} match a pair Grader lists right now. {there} has some for your sports: choose {there} under Platform."
    return {"slips": slips, "shortage": short, **({"other_app": other} if other else {}), "search": {"nodes": st["nodes"], "exact": not st["cut"], "node_limit": COMBO_NODES, "pool_cap": GAME_LEGS}}


def _other_app(legs, opts, table):
    """The other app, when it can build at least one correlated slip from the same sports and settings now (real board 2026-12-17:
    PrizePicks had no linked NFL legs while Underdog filled the batch from CS2). Found by building that one slip."""
    for p, et in (("prizepicks", "power"), ("underdog", "standard")):
        if p != opts["platform"] and build_pairs(legs, dict(opts, platform=p, entry_type=et, count=1, probe=True), table)["slips"]:
            return p
    return None


def _pair_slip(legs, table, mode, platform, et, ranked_n, reused):
    pairs = []
    for i, a in enumerate(legs):
        for j in range(i + 1, len(legs)):
            if _game(a) == _game(legs[j]):
                kind, row = table.relation(a, legs[j])
                if kind == "for":
                    pairs.append({"a": i, "b": j, "text": pair_text(a, legs[j]), "id": pair_id(row), "rel": row["rel"], "lift": row["lift"], "rho": row["rho"],
                                  "stats": [a["stat"], legs[j]["stat"]], "table": table.version})
    n, games_ = len(pairs), len({_game(l) for l in legs})
    ranks = ", ".join(str(l["rank"]) for l in legs)
    why = (f"{n} {'pair that moves' if n == 1 else 'pairs that move'} together, from {games_} {'game' if games_ == 1 else 'games'}. "
           f"Selected legs rank {ranks} of {ranked_n}{', with a penalty for repeats' if reused else ''}.")
    return {"platform": platform, "entry_type": et, "legs": legs, "all_hit": sq.all_hit(legs), "payout": sq.payout(platform, et, legs),
            "same_match": True, "why": why, "mode": mode, "pairs": pairs, "payout_note": PAYOUT_NOTE}


def _cap(x):
    return x[:1].upper() + x[1:]


def _smaller(opts):
    """Whether one pick fewer is an entry the app takes (2 picks at least, 3 on Flex)."""
    return int(opts["size"]) > (3 if opts.get("entry_type") == "flex" else sq.MIN_PICKS)


def _narrowed(opts):
    """Whether the member's own filters left something out, so widening them can help (the side has its own advice)."""
    lines = (opts["platform"] == "prizepicks" and (opts.get("lines") or "all") != "all"           # goblins and demons are PrizePicks lines
             and not (sq.gen_all_on() and opts["lines"] == "standard"))                       # gen-1: the generator's own rule, nothing to widen
    return lines or bool(opts.get("stats")) or bool(opts.get("filtered"))


def _more(fix):
    """Only advice that can be followed reaches here; with none left, the board itself has to change."""
    return f"To get more, {_or(fix[:3])}." if fix else "Try again closer to game time."


def _pair_shortage(cands, links, slips, opts, table, used):
    platform, size, mode, got = opts["platform"], int(opts["size"]), opts["mode"], len(slips)
    label, sports = rules.LABEL.get(platform, platform), tuple(opts.get("sports") or ())
    can = pair_sports(table, platform)
    if not any(s in can for s in sports):
        other = next((p for p in sq.PLATFORMS if p != platform and any(s in pair_sports(table, p) for s in sports)), None)
        return (f"Grader has no correlated picks for {_names(sports)} on {label}."
                + (f" Choose {rules.LABEL.get(other, other)} under Platform, where it does." if other else f" Tick {_names(can)} to build correlated slips." if can else ""))
    if not cands:
        fix = (["pick another game"] if mode == "game" else ["tick more sports"] if any(s not in sports for s in can) else []) \
            + (["set Pick side to Either side"] if opts.get("side", "any") != "any" else []) + (["widen your filters"] if _narrowed(opts) else [])
        return f"No eligible legs on {label} with these settings right now. {_more(fix)}"
    if not links:
        return (f"No two eligible legs of {'one game' if mode == 'corr' else 'the chosen game'} on {label} match a pair Grader lists right now. "
                + _cap(_or((["allow more markets"] if opts.get("stats") else []) + (["choose either side"] if opts.get("side", "any") != "any" else [])
                           + (["tick more sports"] if mode == "corr" and any(s not in sports for s in can) else []) + ["use Top picks"])) + ".")
    fix = (["allow repeats across slips"] if used.no_repeat else []) + (["choose fewer picks per slip"] if _smaller(opts) else [])
    if size == 2 and not any(_team(g.legs[i]) != _team(g.legs[j]) for g in links.values() for i, j in g.rho):
        fix.insert(0, "choose 3 or more picks per slip")       # only teammates are linked: a 2-pick slip of them is one team, refused
    if opts.get("side", "any") != "any":
        fix.append("set Pick side to Either side")
    if mode == "game":
        fix.append("pick another game")
    elif any(s not in sports for s in can):
        fix.append("tick more sports")
    if _narrowed(opts):
        fix.append("widen your filters")
    what = "in this game" if mode == "game" else f"on {label}"
    rep = " without repeating a player" if used.by_player else " without repeating a prop" if used.no_repeat else ""
    return (f"Grader found {got or 'no'} {size}-pick {'slip' if got == 1 else 'slips'} {what} whose same-game picks are joined by a listed pair{rep}. "
            f"{_more(fix)}")


def games(legs, opts, table):
    """The games of one platform a one-game slip can come from: [{id, sport, label, start, legs, max}], soonest first. max = the most
    picks one slip can hold there under the pair rules (both teams on it)."""
    out, cap = {}, sq.max_goblins(opts.get("lines") or "all")
    first = {}
    cands = _candidates(legs, opts)
    for l in cands:
        first.setdefault(_game(l), l)
    for k, g in _linked(cands, table).items():
        grown = _grow(g, lambda l: sq._score(l, lambda _l: 0), sq.MAX_PICKS, GROUP_BEAM_ONE, cap, {"nodes": 0, "cut": False})
        top = max([n for n, rows in grown.items() if any(len({_team(l) for l in r[1]}) > 1 for r in rows)], default=0)
        if top >= 2:
            l = first[k]
            out[k] = {"id": f"{k[0]}|{k[1]}", "sport": k[0], "label": l["event_label"], "start": l["start"], "legs": len(g.legs), "max": top}
    return sorted(out.values(), key=lambda x: (str(x["start"]), x["id"]))


# ---------------------------------------------------------------------------------------------------------------- the other modes

def keeps(leg, opts, now):
    """Whether a pool leg belongs to a soon / watch / game batch (every other mode keeps all). opts: window (hours), watch (player keys)
    or game (sport, event)."""
    if opts["mode"] == "soon":
        t = sq._ts(leg["start"])
        return t is not None and (t - now).total_seconds() <= opts["window"] * 3600
    if opts["mode"] == "game":
        return _game(leg) == tuple(opts["game"])
    if opts["mode"] == "watch":
        return f"{leg['sport']}|{leg['pkey']}" in opts["watch"]
    return True


def build_around(legs, opts, anchor):
    """Every slip holds `anchor` (a pool leg) plus the best other legs in slip_quality's own order and rules. The anchor is on every slip
    by request, so the reuse rules apply to the other legs only."""
    platform, et, size, count = opts["platform"], opts.get("entry_type"), int(opts["size"]), int(opts["count"])
    mix, same = opts.get("mix") or "any", bool(opts.get("same_match"))
    cap = sq.max_goblins(opts.get("lines") or "all")
    one = platform == "underdog" or mix == "single"             # every leg is the anchor's sport: the others would only crowd the search
    mine = [l for l in legs if l["book"] == platform]
    cands = [l for l in mine if sq.line_ok(l, opts.get("lines") or "all") and (l["sport"], l["pkey"]) != (anchor["sport"], anchor["pkey"])
             and (not one or l["sport"] == anchor["sport"])]
    used, slips, nodes, exact = _Uses(opts), [], 0, True
    screen = sq.autobuild_entry.screen(platform, et, size, [anchor, *cands])
    eligible = screen.candidates(cands) if screen else cands
    while len(slips) < count:
        free = sq.scope_choice([l for l in eligible if not used.blocked(l)])[0]
        got, n, ex = sq._best_slip(free, size, platform, et, same, mix, used.count, used.taken, cap, must=anchor, screen=screen)
        nodes, exact = nodes + n, exact and ex
        if not got:
            break
        reused = any(used.count(l) for l in got if l is not anchor)
        used.add(got, skip=anchor)
        got = sorted(got, key=lambda l: l["rank"])
        tail = sq.why_line(got, len(mine), False, reused, exact=False).split(". ", 1)[1]
        if screen:
            tail += screen.note(got)
        slips.append({"platform": platform, "entry_type": et, "legs": got, "all_hit": sq.all_hit(got), "payout": sq.payout(platform, et, got),
                      "same_match": len({_game(l) for l in got}) < len(got), "why": f"Built around {leg_words(anchor)}. {tail}", "mode": "around"})
    sq.autobuild_entry.audit_inputs(slips, platform, et, size, screen)
    short = None
    if len(slips) < count:
        label, name = rules.LABEL.get(platform, platform), sq.SPORT_LABEL.get(anchor["sport"], anchor["sport"])
        others = {_game(l) for l in cands if same or _game(l) != _game(anchor)}
        fix = (["allow repeats across slips"] if used.no_repeat else []) + (["choose fewer picks per slip"] if _smaller(opts) and others else []) \
            + (["set Sport mix to Any mix"] if mix != "any" else []) + (["widen your filters"] if _narrowed(opts) else [])
        if not same and len(others) < size - 1:
            k = len(others)
            head = (f"A {size}-pick slip around {anchor['player']} needs legs from {size - 1} other {name + ' ' if one else ''}{'game' if size == 2 else 'games'} on {label}; "
                    f"{k or 'none'} {'has' if k == 1 else 'have'} an eligible leg right now.")
        else:
            k = len(slips)
            head = f"Grader found {k or 'no'} {size}-pick {'slip' if k == 1 else 'slips'} with {leg_words(anchor)} on {label} for these settings."
        short = f"{head} {_more(fix)}"
        if screen and len(cands) >= size - 1 and exact and (same or len(others) >= size - 1):
            short = screen.shortage(short, bool(slips))
    return {"slips": slips, "shortage": short, "search": {"nodes": nodes, "exact": exact, "node_limit": sq.NODE_LIMIT, "pool_cap": sq.POOL_CAP}}


def build(legs, opts, table=None, anchor=None):
    """One batch of opts["mode"] from the ranked pool (the route has applied the member's filters and keeps())."""
    mode = opts["mode"]
    if mode in PAIR_MODES:
        return build_pairs(legs, opts, table)
    if mode == "around":
        return build_around(legs, opts, anchor)
    out = sq.build(legs, opts)
    for s in out["slips"]:
        s["mode"] = mode
    if out["shortage"]:
        mine = [l for l in legs if l["book"] == opts["platform"]]
        n, label = len(mine), rules.LABEL.get(opts["platform"], opts["platform"])
        legs_ = f"{n or 'No'} eligible {'leg' if n == 1 else 'legs'} on {label}"
        rest = out["shortage"] + " " if n >= int(opts["size"]) else ""          # with too few legs the first sentence says it all
        fewer = ["choose fewer picks per slip"] if len({_game(l) for l in mine}) >= 2 and _smaller(opts) else []     # one leg, or one game, fills no slip
        sports = ["tick more sports"] if set(sq.SPORTS) - set(opts.get("sports") or ()) else []
        if mode == "soon":
            h = opts["window"]
            longer = next((w for w in WINDOWS if w > h), None)
            out["shortage"] = (f"{legs_} {'starts' if n == 1 else 'start'} within {h} {'hour' if h == 1 else 'hours'}. {rest}"
                               + _more(([f"choose {longer} hours"] if longer else []) + fewer + sports))
        elif mode == "watch":
            # the plain sentence counts the whole app ("right now"); here the few legs are the watchlist's
            out["shortage"] = (f"{legs_} {'comes' if n == 1 else 'come'} from players you watch. "
                               + _more(["star more players on the board"] + fewer + ["try the other app"]))
        elif mode == "mixed":
            out["shortage"] += " " + _more(sports + fewer)
    return out
