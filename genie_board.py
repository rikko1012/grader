"""What Ask Genie says about more than the open line: a team, a game, a player's other props, a whole board (workspace_genie has the words).

One small copy per sport, made once from the rows members read (grade_every.member_rows) and shared by everybody: plain names and numbers
only, never a board row, so no old board stays in memory. A question reads the copy; nothing is parsed or graded for it again."""
import heapq
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import grade_every
import workspace_genie as genie

LABELS = {"cs2": "CS2", "lol": "LoL", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis", "dota": "Dota 2", "wnba": "WNBA", "cbb": "CBB",
          "cfb": "CFB", "mlb": "MLB", "nhl": "NHL", "valorant": "Valorant", "cod": "CoD"}
RANK = {g: i for i, g in enumerate(reversed(grade_every.RANK))}       # D is the lowest: under a Lean
_KEPT, _LOCKS, _LOCK = {}, {}, threading.Lock()                       # sport -> ((parsed board number, graded board number), Board)
SAME_START_S = 3600                                                   # one game under two apps' ids: starts at most this far apart
_ET = ZoneInfo("America/New_York")
_SPLIT = re.compile(r" (?:@|at|vs\.?|v|·) ", re.I)


class Row:
    __slots__ = ("sport", "name", "who", "both", "team", "side_of", "game", "stat", "skey", "line", "label", "period", "app", "app_label", "oid", "side", "grade", "chance",
                 "projection", "avg", "std", "start", "lock", "rank", "restriction", "identity", "sold")


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def chance_of(s, side):
    """The chance every surface prints: without the pushes on a record that says so."""
    d = s.get("shown") or {}
    src = d if d.get("basis") == "excl_push" and d.get("p_push") and _num(d["p_push"]) else s
    return _num(src.get("p_" + side)) if side in ("over", "under") else None


_SAYS_PART = re.compile(r"^[12]H |^[1-4]Q | on maps? \d", re.I)              # "Kills on Maps 1+2", "1H Pass Yards": the part is in the name already


def _row(r, sport, now):
    """One member row as the few facts an answer names, or None for one nobody can take."""
    offer, s, mk, pl, ev = (r.get(k) or {} for k in ("offer", "scout", "market", "player", "event"))
    line, name = _num(offer.get("line")), str(pl.get("name") or "").strip()
    if (r.get("stale") or offer.get("stale") or offer.get("started") or offer.get("available") is False
            or offer.get("suspended") or offer.get("closed") or offer.get("locked")
            or line is None or not name or grade_every.closed(r, now)):
        return None
    if not any(genie._offers(offer, k) is True for k in ("over", "under")):
        return None
    x, per = Row(), str(mk.get("period_label") or "").strip()
    label = str(mk.get("stat_label") or mk.get("stat") or "").strip()
    baseline = genie.prior_only(s)
    held = bool(baseline or s.get("hold") or s.get("chance_withheld") or (s.get("offer_fact") or {}).get("actionable") is False and not grade_every.sold_letter(s))
    side = s.get("side") if not held and s.get("side") in ("over", "under") else None
    if side and genie._offers(offer, side) is not True:                  # the side its app does not take is no pick
        side = None
    x.sport, x.name, x.team, x.both = sport, name, str(pl.get("team") or "").strip(), " + " in name
    x.who = grade_every._name(sport, name) or name.lower()
    x.stat = " ".join(w for w in ("" if per.lower() in ("full game", "full match") or label.lower().startswith(per.lower()) or _SAYS_PART.search(label) else per, label) if w)
    x.skey = (str(mk.get("stat") or label).strip().lower(), str(mk.get("period") or per).strip().lower())
    x.label, x.period = label, genie.period_of(per) or genie.period_of(label)
    x.line, x.oid = offer["line"], str(offer.get("offer_id"))
    x.app = str(offer.get("platform") or "").split(":")[-1].lower()
    x.app_label = offer.get("platform_label") or x.app
    x.side = side
    x.grade = None if not side or not s.get("grade") else "Lean" if s.get("letter_held") else s["grade"]      # as the board prints a letter it holds
    x.chance = None if (s.get("offer_fact") or {}).get("chance_withheld") else chance_of(s, side)      # its other side would give the held one away
    if x.chance is not None and not 0 <= x.chance <= 1:
        x.chance = None
    x.sold = grade_every.sold_letter(s)                                  # os-l1: a letter for reading, never one of the best
    x.restriction = ("Research only" if r.get("slip_ok") is False or r.get("view_only") or r.get("inventory_only")
                     else "No stake" if s.get("units") == 0 or s.get("no_stake") else None)
    x.projection = None if baseline else _num(s.get("projection"))
    x.avg = _num((r.get("history") or {}).get("avg"))
    x.std = bool(s.get("std"))
    x.start, x.lock = grade_every._epoch(ev.get("start_utc")), grade_every._epoch(ev.get("lock_utc") or ev.get("start_utc"))
    x.identity = (ev.get("id"), ev.get("start_utc"), pl.get("id"), x.oid, offer.get("revision"), s.get("read_rev"))
    x.rank = (RANK.get(x.grade, -1), x.chance or 0.0)
    x.game = x.side_of = None
    return x


def _sides(ev, pl=None):
    """The two teams of an event, in small letters: its own list, else its label."""
    t = [str(v).strip().lower() for v in ev.get("teams") or () if v]
    if len(t) != 2:
        t = [v.strip().lower() for v in _SPLIT.split(str(ev.get("label") or "")) if v.strip()]
    if len(t) != 2 and pl and pl.get("team") and pl.get("opponent"):
        t = [str(pl["team"]).strip().lower(), str(pl["opponent"]).strip().lower()]
    return frozenset(t) if len(t) == 2 else frozenset()


class Board:
    def __init__(self, sport, recs, now):
        self.sport, self.rows, evs = sport, [], {}
        ids = {}
        for r in recs:
            try:
                x = _row(r, sport, now)
            except Exception:                                         # noqa: BLE001 - one odd row is left out
                continue
            if x is None:
                continue
            pid = str((r.get("player") or {}).get("id") or "")
            if ":player:" in pid and not x.both:                          # one person under two apps' spellings ("Alisson", "Alisson Becker")
                x.who = ids.setdefault(pid, x.who)
            ev = r.get("event") or {}
            x.game = str(ev.get("id") or ev.get("label") or "")
            e = evs.setdefault(x.game, {"start": x.start, "sides": set(), "who": set(), "teams": set()})
            e["sides"].add(_sides(ev, r.get("player")))
            if not x.both:
                e["who"].add(x.who)
                e["teams"].add(x.team.lower())
            self.rows.append(x)
        self.game_of = self._games(evs)
        self.games, self.pairs = {}, {}
        for x in self.rows:
            x.game = self.game_of[x.game]
            self.games.setdefault(x.game, []).append(x)
        for k, e in evs.items():
            self.pairs.setdefault(self.game_of[k], set()).update(p for p in e["sides"] if p)
        self.alias = {}
        for g, rows in self.games.items():
            self._teams(g, rows)
        for x in self.rows:
            x.side_of = self.alias.get((x.game, x.team.lower()), x.team.lower())
        self.stats, self.labels, self.apps = {}, {}, {}
        for x in self.rows:
            self.stats.setdefault(x.skey, x.stat)
            self.labels.setdefault(x.skey, (x.label, x.period))
            self.apps.setdefault(x.app, x.app_label)
        self.top = sorted((x for x in self.rows if x.grade and not x.sold and x.chance is not None), key=lambda x: x.rank, reverse=True)

    @staticmethod
    def _games(evs):
        """{event id: one id for the game}: two apps' ids of one game are joined by its teams, or by the players they share."""
        up = {k: k for k in evs}

        def root(k):
            while up[k] != k:
                k = up[k]
            return k
        order = sorted((k for k in evs if evs[k]["start"] is not None), key=lambda k: evs[k]["start"])
        for i, a in enumerate(order):
            for b in order[i + 1:]:
                x, y = evs[a], evs[b]
                if y["start"] - x["start"] > SAME_START_S:
                    break
                same, team = len(x["who"] & y["who"]), x["teams"] & y["teams"]
                if any(p and (p in y["sides"] or any(_alike(p, q) for q in y["sides"])) for p in x["sides"]) or same >= 2 or same and team:
                    up[root(b)] = root(a)
        return {k: root(k) for k in evs}

    def _teams(self, g, rows):
        """One name per team of a game: "IC" and "IC x Insanity" list the same players. The two sides of one event are never one team."""
        of, against = {}, self.pairs.get(g) or ()
        for x in rows:
            if not x.both and x.team:
                of.setdefault(x.who, []).append(x.team.lower())
        for names in of.values():
            for b in names[1:]:
                a = self.alias.get((g, names[0]), names[0])
                b = self.alias.get((g, b), b)
                if a != b and frozenset((a, b)) not in against:
                    for k, v in list(self.alias.items()):
                        if k[0] == g and v == b:
                            self.alias[k] = a
                    self.alias[(g, b)] = a
        self._two(g, rows, against)

    def _two(self, g, rows, against):
        """A game has two sides, whatever each app calls them: "Liverpool" and "Liverpool FC", "Man City" and "Manchester City". Each further
        pair of names is laid on the first one the way more of its words fit; a pair that fits both ways alike is left as it is."""
        at = lambda n: self.alias.get((g, n), n)
        seen = sorted({x.team.lower() for x in rows if not x.both and x.team})
        pairs = sorted(tuple(sorted(p)) for p in against if len(p) == 2)
        first = next((p for p in pairs if p[0] in seen and p[1] in seen and at(p[0]) != at(p[1])), None)
        if first is None:
            return
        a, b = at(first[0]), at(first[1])

        def join(name, to):
            old = at(name)
            if old != to and old not in (a, b):
                for k, v in list(self.alias.items()):
                    if k[0] == g and v == old:
                        self.alias[k] = to
                self.alias[(g, old)] = self.alias[(g, name)] = to
        for c, d in pairs:
            here, cross = (_fit(first[0], c) + _fit(first[1], d), _fit(first[0], d) + _fit(first[1], c))
            if at(c) in (a, b) or at(d) in (a, b):                       # one side is known already, so the other one is too
                here, cross = (1, 0) if at(c) == a or at(d) == b else (0, 1)
            if here != cross:
                join(c, a if here > cross else b)
                join(d, b if here > cross else a)
        for n in seen:                                                    # a name no event lists as a side ("Bristol C")
            x, y = _fit(first[0], n), _fit(first[1], n)
            if at(n) not in (a, b) and x != y and not any(n in p for p in pairs):
                join(n, a if x > y else b)

    def of(self, rec):
        """(game, team) of the open card on this board; None for what it does not know."""
        ev, pl = rec.get("event") or {}, rec.get("player") or {}
        g, team = self.game_of.get(str(ev.get("id") or ev.get("label") or "")), str(pl.get("team") or "").strip().lower()
        if g is None:                                                 # a line only an app's own tab lists
            mine, at = _sides(ev, pl), grade_every._epoch(ev.get("start_utc"))
            g = next((k for k, v in self.pairs.items() if mine and at is not None and any(mine == p or _alike(mine, p) for p in v)
                      and abs((self.games[k][0].start or 0) - at) <= SAME_START_S), None)
        return g, self.alias.get((g, team), team)


def _alike(a, b):
    """{LA, SEA} and {LAR, SEA}: one team is the same, the other one's short name begins the longer one."""
    x, y = a - b, b - a
    return len(x) == len(y) == 1 and bool(a & b) and (next(iter(x)).startswith(next(iter(y))) or next(iter(y)).startswith(next(iter(x))))


def _fit(a, b):
    """How many words of one team's name begin a word of the other's: "man city" and "manchester city" share two."""
    x, y = ([w for w in re.split(r"[^\w]+", n) if w and w not in ("fc", "afc", "cf", "sc", "the")] for n in (a, b))
    return sum(any(v.startswith(w) or w.startswith(v) for v in y) for w in x)


def _graded(sport):
    """False while nobody has graded this board: its rows still carry letters members do not see."""
    return not (grade_every.enabled() and grade_every.standard_line.on()) or grade_every.mark(sport) is not None


def load(srv, sport):
    """The shared copy of one sport's board as members read it, or None when it could not be read."""
    import workspace_api
    import workspace_books
    try:
        recs, _ = workspace_books.records(srv, sport)
        if recs is None:
            return None
        workspace_api.std_ready(srv, sport)
        if not _graded(sport):
            return None
        with _LOCK:
            lock = _LOCKS.setdefault(sport, threading.Lock())
        key = (workspace_books.number(sport, recs), grade_every.mark(sport))
        hit = _KEPT.get(sport)
        if key[0] is not None and hit and hit[0] == key:
            return hit[1]
        with lock:
            hit = _KEPT.get(sport)
            if key[0] is not None and hit and (hit[0] == key or hit[0][0] > key[0]):       # made meanwhile, from this board or a newer one
                return hit[1]
            made = Board(sport, grade_every.member_rows(sport, recs), time.time())
            if key[0] is not None:
                _KEPT[sport] = (key, made)
            return made
    except Exception as e:                                            # noqa: BLE001 - a board blip: the answer says it was not read
        print("[genie-board]", sport, "not read:", type(e).__name__, flush=True)
        return None


# ------------------------------------------------------------------------------------------------------------------ one question

def _day_end(t):
    """The end of the evening of this moment, US Eastern: six in the morning after it."""
    d = datetime.fromtimestamp(t, _ET)
    return (datetime(d.year, d.month, d.day, 6, tzinfo=_ET) + timedelta(days=1)).timestamp()


def _day(t):
    d = datetime.fromtimestamp(t, timezone.utc).astimezone(_ET)
    return f"{d:%a, %b} {d.day}"


def _said(x, line=True, day=None):
    out = {"player": x.name, "team": x.team, "sport": LABELS.get(x.sport, x.sport.upper()), "stat": x.stat, "side": x.side.capitalize() if x.side else None,
           "line": x.line, "app": x.app_label, "projection": x.projection, "avg": x.avg, "grade": x.grade, "chance": x.chance, "day": day}
    if line:
        import hashlib
        out["_key"] = hashlib.sha256(repr(x.identity).encode()).hexdigest()[:24]
    if line and x.restriction:
        out["restriction"] = x.restriction
    if not line:
        out.update(dict.fromkeys(("side", "line", "app", "grade", "chance")))
    return {k: v for k, v in out.items() if v is not None}


def _first(rows, n, key, now):
    """The first n different rows of a list in order of rank; a D only where nothing better is listed."""
    seen, out = set(), []
    for x in rows:
        if x.grade == "D" and out:
            break
        if (x.lock is None or x.lock > now) and key(x) not in seen:
            seen.add(key(x))
            out.append(x)
            if len(out) == n:
                break
    return out


def _rank(rows, key, now, by_chance):
    if by_chance:
        # A chance question is a lookup, including a clearly labelled research
        # row. A higher grade is only a tiebreaker for the same shown chance.
        out, seen = [], set()
        for x in sorted(rows, key=lambda r: (round(r.chance * 100, 1), r.rank), reverse=True):
            if (x.lock is None or x.lock > now) and key(x) not in seen:
                out.append(x)
                seen.add(key(x))
                if len(out) == 4:
                    break
        return out
    return _first(sorted(rows, key=lambda x: x.rank, reverse=True), 4, key, now)


def _one_line(rows, card):
    """The row that speaks for one player's stat: the open card's own, else the standard line of the card's app, else the best graded one.
    (row, False) where only other lines of the prop are listed: its projection stands, its line does not."""
    std = [x for x in rows if not x.std]
    if not std:
        return rows[0], False
    return max(std, key=lambda x: ((x.app, x.oid) == card, x.app == card[0], x.rank)), True


def _players(rows, board, ask, card, skey, now):
    """(what they are ranked by, the stat, the players) of one team or game, one line each and one stat for all."""
    by = {}
    for x in rows:
        if not x.both and (x.lock is None or x.lock > now):
            by.setdefault(x.skey, {}).setdefault((x.side_of, x.who), []).append(x)
    if ask["period"]:
        by = {k: v for k, v in by.items() if board.labels[k][1] == ask["period"]}
    if ask["parts"]:
        by = {k: v for k, v in by.items() if genie.names_stat(ask["parts"], board.labels[k][0])}
        k = skey if skey in by else max(by, key=lambda k: (k[1] == skey[1], len(by[k])), default=None)
    else:                                                             # nobody to compare with: the stat most of them have, never two in one list, and
        size = lambda k: max(x.line for v in by[k].values() for x in v)              # a yes or no prop (0.5 touchdowns) last
        k = skey if len(by.get(skey) or ()) > 1 else max(by, key=lambda k: (size(k) > 1, len(by[k]), size(k)), default=None)
    if k is None:
        return None, ask["stat"], []
    got = [_one_line(v, card) for v in by[k].values()]
    rank = next((a for a in ("projection", "avg") if all(getattr(x, a) is not None for x, _ in got)), None)
    got.sort(key=lambda v: (getattr(v[0], rank) if rank else 0, v[0].rank), reverse=True)
    return rank, board.stats[k], [_said(x, line) for x, line in got[:5]]


def context(srv, sport, rec, question, need, allowed=None):
    """What the answer to one board question may name. allowed: the sports this member may open (None = all)."""
    ask, now = genie.board_ask(question, sport), time.time()
    pl, ev, mk, offer = (rec.get(k) or {} for k in ("player", "event", "market", "offer"))
    card = (str(offer.get("platform") or "").split(":")[-1].lower(), str(offer.get("offer_id")))
    skey = (str(mk.get("stat") or mk.get("stat_label") or "").strip().lower(), str(mk.get("period") or mk.get("period_label") or "").strip().lower())
    ctx = {"notes": {}, "stat": " ".join(w for w in (ask["period"], ask["stat"]) if w), "side": ask["side"], "app": ask["app"][1] if ask["app"] else None}
    by_chance = bool(genie._CHANCE_LIST.search(genie._plain(question)))
    if by_chance:
        ctx["order"] = "chance"
    unread = lambda sp: f"The {LABELS.get(sp, sp.upper())} board could not be read just now. Try again in a moment."
    side, app = (ask["side"] or "").lower(), ask["app"][0] if ask["app"] else None

    def fits(board):
        """Which rows are of the stat, side and app the question names."""
        stats = {k for k, (label, per) in board.labels.items() if (not ask["parts"] or genie.names_stat(ask["parts"], label)) and (not ask["period"] or per == ask["period"])
                 } if ask["parts"] or ask["period"] else None
        return lambda x: (not side or x.side == side) and (stats is None or x.skey in stats) and (not app or x.app == app or x.app.startswith(app + "_"))

    here = need & {"team", "match", "player_props"}
    board = load(srv, sport) if here else None
    if here and board is None:
        ctx["notes"].update(dict.fromkeys(here, unread(sport)))
        here = set()
    game, team = board.of(rec) if here else (None, "")
    rows, both = (board.games.get(game) or []) if here else [], " + " in str(pl.get("name") or "")
    if "team" in here:
        if ask["team"] == "other" and not both and len({x.side_of for x in rows if not x.both and x.team}) > 2:
            ctx["notes"]["team"] = "The apps name the teams of this match in different ways, so the other team's props cannot be told apart here."
        elif both:
            ctx["notes"]["team"] = "This pick is on two players together, so there is no one team to compare."
        else:
            other = ask["team"] == "other"
            mine = [x for x in (rows if game is not None else board.rows) if not x.both and x.team and (x.side_of != team if other else x.side_of == team)] if team and (game is not None or not other) else []
            ctx["team"] = str((pl.get("opponent") if other else pl.get("team")) or (mine[0].team if mine else "the other team" if other else "this team")).strip()
            ok = fits(board)
            ctx["team_by"], ctx["team_stat"], ctx["team_players"] = _players((x for x in mine if ok(x)), board, ask, card, skey, now)
            ctx["team_top"] = [_said(x) for x in _rank((x for x in mine if x.grade and not x.sold and x.chance is not None and ok(x)), lambda x: x.who, now, by_chance)]
    if "match" in here:
        label = str(ev.get("label") or "").strip()
        ctx["match"] = label if _SPLIT.search(label) or not (pl.get("team") and pl.get("opponent")) or both else f"{pl['team']} vs {pl['opponent']}"
        ctx["match"] = ctx["match"] or "this match"
        ok = fits(board)
        ctx["match_by"], ctx["match_stat"], ctx["match_players"] = _players((x for x in rows if ok(x)), board, ask, card, skey, now)
        ctx["match_top"] = [_said(x) for x in _rank((x for x in rows if x.grade and not x.sold and x.chance is not None and ok(x)), lambda x: (x.who, x.skey), now, by_chance)]
    if "player_props" in here:
        who, by = grade_every._name(sport, str(pl.get("name") or "")) or str(pl.get("name") or "").lower(), {}
        for x in board.rows:
            if x.who == who and x.skey != skey and (x.game == game or x.side_of == team) and (x.lock is None or x.lock > now) and (not app or x.app.startswith(app)):
                by.setdefault(x.skey, []).append(x)
        got = sorted((_one_line(v, card)[0] for v in by.values()), key=lambda x: x.rank, reverse=True)
        ctx["player_other"] = [_said(x) for x in got[:5]]
    if "board_top" in need:
        _board_top(srv, sport, ask, ctx, allowed, fits, unread, now)
    return ctx


def _board_top(srv, sport, ask, ctx, allowed, fits, unread, now):
    import workspace_api
    import workspace_books
    multi = ask["all"] and not ask["sport"]
    if multi:                                                         # the boards in memory and graded, that this member may open
        sports = [sp for sp in dict.fromkeys((sport, *workspace_api.READ_SPORTS, *workspace_api.NEW_SPORTS))
                  if (allowed is None or sp in allowed) and (sp == sport or workspace_books._PARSED.get(sp) and _graded(sp))]
    else:
        sports = [ask["sport"] or sport]
        if allowed is not None and sports[0] not in allowed:
            ctx["notes"]["board_top"] = f"The {LABELS.get(sports[0], sports[0].upper())} board is not available on this page."
            return
    boards = [b for b in (load(srv, sp) for sp in sports) if b is not None]
    if not boards:
        ctx["notes"]["board_top"] = unread(sports[0])
        return
    names = [LABELS.get(b.sport, b.sport.upper()) for b in boards]
    ctx["board_scope"] = "the " + (", ".join(names[:-1]) + " and " + names[-1] + " boards" if len(names) > 1 else names[0] + " board")
    ctx["multi_sport"], end, key = multi, _day_end(now), lambda x: (x.sport, x.who, x.skey)
    kept = [(b, fits(b)) for b in boards]

    def best(until, since=None):
        def selected(b, ok):
            # Bind each board's own predicate, including its market labels.
            return (x for x in b.top if ok(x) and (until is None or x.start is not None and x.start < until and (since is None or x.start >= since)))
        lists = [selected(b, ok) for b, ok in kept]
        if ctx.get("order") == "chance":
            return _rank((x for group in lists for x in group), key, now, True)
        return _first(heapq.merge(*lists, key=lambda x: x.rank, reverse=True), 4, key, now)
    days = (ask["weekday"] - datetime.fromtimestamp(end - 86400, _ET).weekday()) % 7 if ask["weekday"] is not None else 1 if ask["tomorrow"] else 0
    tonight = ask["tonight"] or ask["weekday"] is not None and not days      # today by its name is today
    if days and not tonight:
        since = end + (days - 1) * 86400
        top = best(since + 86400, since)
        ctx["board_scope"] += " for tomorrow" if ask["weekday"] is None else f" for {_day(since + 3600)}"
        ctx["board_top"] = [_said(x) for x in top]
        return
    top = best(end if tonight else None)
    if not top and tonight:
        later = min((x.start for b, ok in kept for x in b.top if x.start is not None and x.start >= end and ok(x)), default=None)
        if later is not None:
            top, ctx["board_day"] = best(_day_end(later), later), _day(later)
    ctx["board_top"] = [_said(x, day=_day(x.start) if not ctx.get("board_day") and x.start is not None and x.start >= end else None) for x in top]
