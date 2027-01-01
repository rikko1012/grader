"""cut-1231 (SCOUT_LEAGUE_CUT_1231, default on; "0" = every read as before): instead of "board_starting", the finished board without what
changed since it was made.

Every real change in the document of the sports service retires the finished board of that league at once (league_ready._why_not, hold_rev):
one withdrawn line or one new game log is enough. The reader waits up to 9 s for the next one (wait(): less when the finished one would be
too old by then), and on a busy evening the next one is overtaken too. Then, and only then, serve() takes the finished answer and takes out
of it, line by line, whatever is not certain any more. Where nothing can be sent the reader waits MORE_S longer for the next board.

  leaves   the line itself: withdrawn, another number, price, side, market, start or lock, another player or game, a new hold, or a clock of
           its own that ended. Every price-only row (Novig, sportsbooks) of a player something happened to leaves too, except beside a line
           of his with the same stat and period that stays open (NARROW), and every one of a game that got another start or another club on
           any line: the comparison step takes no price for a game its lines disagree on.
  closed   the lines whose grade may have been read from it, and every "A + B" line with him. The app still offers them: they stay
           listed, without side, letter, chance or stake (grade_every._without_donor).

Whose grade that is (narrow-1231, SCOUT_LEAGUE_NARROW_1231, default on; "0" = every line of the player in every league):
  NARROW   the lines of the same player and stat, every app, number and period. grade_every shares numbers only inside one prop
           (person / prop_key: player, game, stat, period), reads a football quarter or half from the same stat's full game (_parts) and an
           "A + B" line from both players (_both_players); nothing is read from a pair. What another stat of his does to a line (points
           from goals and assists) is worked out by the sports service: it stands in the line's own record, and note() compares every
           record. Regraded on saved boards of these three leagues without lines, with moved lines and with other games: no line of another
           stat changed. ALL his lines close when the change is about him: a hold, another state, start, name, team or id, or two players
           of one name in one team, where one line says whose the others are.
  others   every line of the player, as before: no saved board to prove it on (WNBA, MLB, COD), or one stat only (Valorant).

Nothing is graded, no number is worked out and no clock moves. Every other line keeps its bytes. What left an answer never comes back into
it, also when the app returns to the first number: the line returns with the next complete board.

note() writes down with every publication what changed against the one before it. The chain of those notes from the board the answer was made
from to the board of this moment must be whole, else the answer is refused, as before. So it is when a switch, a self-audit hold or a price
source changed, when the board is workspace_ready.BOARD_S old (110 s), when a clock ended that no line here explains, or when most lines
would leave. All of it is asked again at the moment of delivery.

One line that cannot be read counts as gone, and so does what hangs on it. When more than a few cannot be read, or anything else here fails,
the league goes by the rules of before for OFF_S (failed): nothing here may raise to a member or keep a board from him that he had before."""
import itertools
import json
import math
import os
import threading
import time

LEAGUES = ("cfb", "cbb", "nhl", "wnba", "mlb", "valorant", "cod")       # what workspace_newsports publishes
NARROW = ("nhl", "cfb", "cbb")                                              # regraded on real boards: a line hangs on its own stat only
TAIL = ("exchange_rows", "novig_rows", "comparison_rows")
PAIR = "+"               # in place of a stat: only the "A + B" lines
STEPS = 12               # publications an answer may be behind (one comes every 20 s or so; an answer is dead after 110 s)
MOST = .75               # more than this share of the lines would leave: the next complete board is the better answer
AHEAD_S = 5.0            # clocks that end within this time are over now: one copy, not one a second
WAIT_S = 4.0             # after the 9 s for the next board; the page gives up at 15 s
MORE_S = 4.0             # ... so a reader for whom nothing can be cut waits for the next board until 13 s
AHEAD_COPY_S = 3.0       # the copy is made this long before the wait ends: on a starved machine it takes seconds
AGAIN_S = 2.0            # a refused copy is not tried again for this long (or until the next publication)
_PUBS = itertools.count(1)
_GUARD = threading.Lock()
OFF_S, _OFF = 600.0, {}
FEW, FEW_SHARE = 20, .05     # so many lines that cannot be read are skipped. More: the format is another one (as in board_nowait)
STATS = {"unreadable": 0, "sent": 0, "made": 0, "lines": 0, "removed": 0, "closed": 0, "letters": 0, "letters_kept": 0, "last_ms": None, "most_ms": 0,
         "errors": 0, "refused": {}, "ended": {}, "build_s": {}}


def on(sport=None):
    """`sport`: one of LEAGUES, and not given up (failed). Without: the switch alone."""
    return ((sport is None or sport in LEAGUES and time.monotonic() >= _OFF.get(sport, -math.inf))
            and os.environ.get("SCOUT_LEAGUE_CUT_1231", "1").strip().lower() not in ("0", "false", "off", "no"))


def narrow(sport):
    return sport in NARROW and os.environ.get("SCOUT_LEAGUE_NARROW_1231", "1").strip().lower() not in ("0", "false", "off", "no")


def failed(sport):
    """Something nobody thought of: the rules of before for OFF_S."""
    with _GUARD:
        STATS["errors"] += 1
        _OFF[sport] = time.monotonic() + OFF_S


def _skipped(bad, of):
    """`bad` of `of` lines could not be read. Raises when that is no longer a single odd one."""
    if bad:
        with _GUARD:
            STATS["unreadable"] += bad
        if bad > max(FEW, FEW_SHARE * of):
            raise ValueError(f"{bad} of {of} cannot be read")


def reset():
    _OFF.clear()
    with _GUARD:
        STATS.update(unreadable=0, sent=0, made=0, lines=0, removed=0, closed=0, letters=0, letters_kept=0, last_ms=None, most_ms=0, errors=0,
                     refused={}, ended={}, build_s={})


def _count(where, *names):
    with _GUARD:
        d = STATS[where]
        for n in names[:-1]:
            d = d.setdefault(n, {})
        d[names[-1]] = d.get(names[-1], 0) + 1


def built(sport, seconds):
    """How long one complete board took (admin page): last, longest, how many."""
    with _GUARD:
        last = STATS["build_s"].get(sport) or {"most": 0, "n": 0}
        STATS["build_s"][sport] = {"last": round(seconds, 1), "most": round(max(last["most"], seconds), 1), "n": last["n"] + 1}


def state():
    with _GUARD:
        return {"on": on(), "narrow": [s for s in NARROW if narrow(s)],
                "given_up": [s for s in LEAGUES if on() and not on(s)], **{k: json.loads(json.dumps(v)) if isinstance(v, dict) else v for k, v in STATS.items()}}


# ------------------------------------------------------------------------------------------- what one publication changed (the publisher)

_CLOCKS = ("history_until", "inventory_until")
_LATER = ("forecast_at", "projection_at")                    # the same forecast, confirmed again
_HELD = ("source_hold", "chance_withheld", "letter_held", "reliability")


def _who(rec):
    p = rec.get("player") or {}
    return str(p.get("name") or ""), str(p.get("key") or ""), str(p.get("id") or "")


def _differ(a, b, but=()):
    return a != b and any(a.get(k) != b.get(k) for k in a.keys() | b.keys() if k not in but)


def _kind(p, x):
    """"out" = this is not the offer any more that was printed; "read" = the same offer, something known or said about it changed; None."""
    a, b = p["rec"], x["rec"]
    if x.get("until", math.inf) < p.get("until", math.inf):
        return "out"                                         # it ends earlier than the printed line says
    if a is b or a == b:
        return None
    if _differ(a["offer"], b["offer"], ("seen_at", "expires_at")) or a["market"] != b["market"] or a["state"] != b["state"]:
        return "out"
    e, f, was, now = a["event"], b["event"], a["player"], b["player"]
    if any(e.get(k) != f.get(k) for k in ("start_utc", "lock_utc", "status")) or any(was.get(k) != now.get(k) for k in ("name", "team", "opponent")):
        return "out"
    if (e.get("id"), was.get("id"), was.get("key")) != (f.get("id"), now.get("id"), now.get("key")) and e.get("id_kind") == "canonical":
        return "out"                                         # an app's own id that found its official one is the same player ("read" below)
    s, t = a["scout"], b["scout"]
    if a.get("slip_ok") and not b.get("slip_ok") or not s.get("hold") and t.get("hold") or any(t.get(k) and t.get(k) != s.get(k) for k in _HELD):
        return "out"
    for k in _CLOCKS:
        if b.get(k) is not None and (a.get(k) is None or b[k] < a[k]):
            return "read"
    if any((s.get(k) or t.get(k)) and not (s.get(k) and t.get(k) and s[k] <= t[k]) for k in _LATER) or _differ(s, t, _LATER):
        return "read"
    return "read" if _differ(a, b, (*_CLOCKS, "offer", "scout")) else None


def _him(a, b):
    """Is it the player or his game that changed between these two records of one offer, not only this line? (scout.hold is no hold here:
    it is the sentence every ungraded line of these leagues carries, "Model estimate from 12 completed games".)"""
    e, f, was, now, s, t = a["event"], b["event"], a["player"], b["player"], a["scout"], b["scout"]
    return (a["state"] != b["state"] or any(t.get(k) and t.get(k) != s.get(k) for k in _HELD)
            or any(e.get(k) != f.get(k) for k in ("id", "start_utc", "lock_utc", "status"))
            or any(was.get(k) != now.get(k) for k in ("name", "team", "opponent", "id", "key")))


def _stat(rec):
    return str((rec.get("market") or {}).get("stat"))


def _twins(sport, touched, *boards):
    """The touched players whose name, team and start also belong to another official id: there one line decides whose the others are
    (grade_every.person, bindings)."""
    import grade_every as ge
    def group(rec):
        p = rec["player"]
        return ge._name(sport, p.get("name") or ""), str(p.get("team") or "").strip().upper()
    ids, whole, known = {}, [], []
    for rec in touched:
        try:
            ids[group(rec)] = set()
            known.append(rec)
        except Exception:                                    # noqa: BLE001 - nobody can tell whose namesake he is
            whole.append(_who(rec))
    for board in boards:
        for x in board.values():
            try:
                if (some := ids.get(group(x["rec"]))) is not None and (one := ge._person_id(sport, x["rec"]["player"])):
                    some.add(one)
            except Exception:                                # noqa: BLE001 - it says nothing about anybody
                continue
    return whole + [_who(rec) for rec in known if len(ids[group(rec)]) > 1]


def _game(x):
    """The game of a line, and what quote_identity.Fixtures reads of it: two different answers in one game = no price rows for that game."""
    e, p, o = x["rec"]["event"], x["rec"]["player"], (x.get("row") or {}).get("offer") or {}
    return e.get("id"), (e.get("start_utc"), e.get("lock_utc"), e.get("id_kind"), frozenset(map(str, e.get("teams") or ())),
                         frozenset(((p.get("team"), o.get("team_name")), (p.get("opponent"), o.get("opponent_name")))))


def _named(x):
    """The player of a line that cannot be read, all he has, as far as it still says who he is."""
    try:
        return {_who(x["rec"])}
    except Exception:                                        # noqa: BLE001
        return set()


def _game_of(x):
    try:
        one = x["rec"]["event"].get("id")
        hash(one)
        return {one}
    except Exception:                                        # noqa: BLE001
        return set()


def _changes(before, after, sport=None):
    """(the offers that left, what something happened to, the games with a new start or club), or None = most of the board is another one.
    The second: (name, key, id, stat) of a player, or (name, key, id) = all he has."""
    out, people, touched, moved, games, bad = set(), set(), [], [], set(), 0
    for k, p in before.items():
        x = after.get(k)
        if x is p:
            continue
        try:
            kind = "out" if x is None else _kind(p, x)
            if kind is None:
                continue
            whole = x is not None and _him(p["rec"], x["rec"])
            both = [one["rec"] for one in ((p, x) if x is not None else (p,))]
            his = {_who(rec) if whole else (*_who(rec), _stat(rec)) for rec in both}
            game = None if x is None else _game(x)
            hash(game)
        except Exception:                                    # noqa: BLE001 - it is gone, and nothing else he has is certain
            bad += 1
            out.add(k)
            people |= _named(p) | _named(x)
            games |= _game_of(p) | _game_of(x)
            continue
        if kind == "out":
            out.add(k)
        people |= his
        touched += both
        if x is not None:
            moved.append(game)
    _skipped(bad, len(before))
    if len(out) > MOST * len(before):
        return None
    bad = 0
    for k, x in after.items():
        if k in before:
            continue
        try:
            his, game = (*_who(x["rec"]), _stat(x["rec"])), _game(x)
            hash(game)
        except Exception:                                    # noqa: BLE001
            bad += 1
            people |= _named(x)
            games |= _game_of(x)
            continue
        people.add(his)                                      # a new line can move the chance of his others
        touched.append(x["rec"])
        moved.append(game)
    if narrow(sport):
        people.update(_twins(sport, touched, before, after))
    now = set(moved)
    ids = {g[0] for g in now}
    for x in before.values():
        try:
            if x["rec"]["event"].get("id") in ids:
                now.discard(_game(x))
        except Exception:                                    # noqa: BLE001 - counted above, unless it is the same unread line as ever
            continue
    _skipped(bad, len(after))
    return frozenset(out), frozenset(people), frozenset(games | {g[0] for g in now})


def note(sport, previous, publication):
    """(under the publisher's lock) The number of this publication and what changed on the way to it. Never in the way of a board."""
    publication.pop("pub", None)
    publication.pop("log", None)
    if not on(sport):
        return
    try:
        last = (previous or {}).get("pub")
        if last and previous["body"] is publication["body"]:
            publication.update(pub=last, log=previous["log"])        # the same bytes
            return
        log = (*previous["log"], (last, next(_PUBS), _changes(previous["index"], publication["index"], sport)))[-STEPS:] if last else ()
        publication.update(pub=log[-1][1] if log else next(_PUBS), log=log)
    except Exception:                                        # noqa: BLE001 - no note = answers from before it are refused, as they were
        failed(sport)
        publication.update(pub=next(_PUBS), log=())


def _since(snap, pub):
    """All that changed between the publication `pub` and this one. None = not known."""
    out, people, games, at = set(), set(), set(), pub
    for before, after, changes in snap["log"]:
        if before == at:
            if changes is None:
                return None
            out |= changes[0]
            people |= changes[1]
            games |= changes[2]
            at = after
    return (out, people, games) if at == snap["pub"] else None


# ----------------------------------------------------------------------------------------------------------- what an answer was made from

def made(sport, snap, retry, proof_until, price_rows_until):
    """What league_ready keeps beside a finished answer: numbers only. {} = this answer is never cut."""
    if not on(sport) or not snap.get("pub") or not snap.get("built_at") or snap.get("price_due") is None:
        return {}
    import workspace_newsports as wn
    try:
        ends = {snap["price_due"], snap.get("history_until", math.inf), retry, proof_until or math.inf}
        return {"pub": snap["pub"], "graded_at": snap["at"], "built_at": snap["built_at"], "doc_end": snap["built_at"] + wn.SNAPSHOT_MAX_AGE_S,
                "ends": tuple(x for x in ends if x < math.inf), "tail_until": price_rows_until}
    except Exception:                                        # noqa: BLE001 - the board itself is finished and goes out
        failed(sport)
        return {}


def ended(sport, e, now):
    """For the admin page: which clock ended a finished board that was "too old"."""
    if on(sport) and "pub" in e and not e.get("ended"):       # once a board, not once a reader
        e["ended"] = True
        why = ("document" if now >= e["doc_end"] else "price rows" if now >= e["tail_until"] else
               "a line or its evidence" if any(now >= x for x in e["ends"]) else "other")
        _count("ended", sport, why)


# ----------------------------------------------------------------------------------------------------------------- the lines of an answer

def _time(v):
    from market_column import _stamp
    return v if type(v) in (int, float) else _stamp(v) or 0.0          # a clock nobody can read is over


class _Lines:
    """Where every line of the answer lies, whose it is, and its two clocks: the line's own end, and the end of its use as evidence."""

    def __init__(self, sport, body, e):
        import grade_every as ge
        text = body.decode("ascii")                          # one byte per character: a place in the text is a place in the body
        read, self.sport, self.up, self.names, people = json.JSONDecoder().raw_decode, sport, {}, [], {}
        self.fields, self.key, self.span, self.end, self.proof, self.who, self.stat, self.period = [], [], [], [], [], [], [], []
        self.pair, self.game, self.narrow, self.bad = [], [], narrow(sport), 0
        if text[:1] != "{":
            raise ValueError("not a board")
        i = 1
        while True:
            a = i
            name, i = read(text, i)
            if type(name) is not str or text[i] != ":":
                raise ValueError("not a board")
            i += 1
            if name != "records" and name not in TAIL:
                _, i = read(text, i)
                self.fields.append((name, a, i, None))
            else:
                if text[i] != "[":
                    raise ValueError("not a board")
                i, first = i + 1, len(self.key)
                while text[i] != "]":
                    rec, j = read(text, i)
                    self._line(ge, rec, e, people)
                    self.span.append((i, j))
                    if text[j] not in ",]":
                        raise ValueError("not a board")
                    i = j + (text[j] == ",")
                i += 1
                self.fields.append((name, a, i, (first, len(self.key))))
            if text[i] == "}":
                break
            if text[i] != ",":
                raise ValueError("not a board")
            i += 1
        if i + 1 != len(text):
            raise ValueError("not a board")
        _skipped(self.bad, len(self.key))
        self.names = [frozenset(map(self._find, x)) for x in self.names]

    def _line(self, ge, rec, e, people):
        try:
            line = self._read(ge, rec, e)
            hash((line[0], *line[3:]))
        except Exception:                                    # noqa: BLE001 - over, so it leaves, and his others close
            self.bad += 1
            line = ("", ""), 0.0, 0.0, next(iter(_named({"rec": rec})), ("", "", "")), None, None, None
        key, end, proof, person, stat, period, game = line
        n = people.get(person)
        if n is None:
            n = people[person] = len(self.names)
            self.names.append(self._person(ge, person))
            self.pair.append(" + " in person[0])
        self.key.append(key)
        self.end.append(end)
        self.proof.append(proof)
        self.who.append(n)
        self.stat.append(stat)
        self.period.append(period)
        self.game.append(game)

    def _read(self, ge, rec, e):
        """(app and id, its end, its end as evidence, the player, stat, period, game)"""
        o, ev, s = rec["offer"], rec.get("event") or {}, rec.get("scout") or {}
        end = min([_time(v) for v in (o.get("expires_at"), rec.get("expires_at"), *(rec.get(k) for k in _CLOCKS)) if v is not None]
                  # a start behind the document is not this line's end (the later maps of a running series)
                  + [t for v in (ev.get("start_utc"), ev.get("lock_utc")) if v is not None and (t := _time(v)) > e["built_at"]], default=0.0)
        proof = min([_time(v) for k in ("donor_until", "exchange_until", "alternate_until", "stake_until") if (v := s.get(k)) is not None],
                    default=math.inf)
        return ((o["platform"], o["offer_id"]), end, min(proof, ge._donor_until(rec, e["graded_at"]) or math.inf), _who(rec),
                _stat(rec) if self.narrow else None, rec["market"].get("period"), ev.get("id"))

    def _tokens(self, ge, person):
        name, key, pid = person
        parts = name.split(" + ")
        return [("n", x) for part in parts if (x := ge._name(self.sport, part))], [("k", key)] * bool(key) + [("i", pid)] * bool(pid), len(parts) > 1

    def _person(self, ge, person):
        """Every spelling, key and id of one player is one player. A pair hangs on both its players and never makes them one."""
        names, ids, pair = self._tokens(ge, person)
        for x in names + ids:
            self.up.setdefault(x, x)
        own = ids if pair else names + ids
        for x in own[1:]:
            self.up[self._find(own[0])] = self._find(x)
        return names + ids

    def _find(self, x):
        up = self.up
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    def called(self, people):
        """{(player, stat), or (player, None) = all he has}"""
        import grade_every as ge
        hit = set()
        for p in people:
            names, ids, pair = self._tokens(ge, p[:3])
            stat = p[3] if self.narrow and len(p) > 3 else None
            hit.update((self._find(x), PAIR if pair and stat is not None else stat) for x in names + ids if x in self.up)
        return hit

    def ended(self, n):
        """The same for a line of this answer that is over."""
        stat = PAIR if self.narrow and self.pair[self.who[n]] else self.stat[n]
        return {(x, stat) for x in self.names[self.who[n]]}


def _shut(ge, raw):
    """The line as the app offers it, without anything a grade gave it. None = it carries nothing of the kind."""
    rec = json.loads(raw)
    s = rec.get("scout") or {}
    if not any(s.get(k) for k in ("side", "grade", "units", "std", "model_grade")) and s.get("p_side") is None and s.get("projection") is None:
        return None
    return json.dumps(ge._without_donor(rec), separators=(",", ":")).encode()


class Refused(Exception):
    """Nothing of this answer can be sent; the reason is for the admin page."""


def _cut(sport, body, e, changed, feeds, now):
    """-> (the copy's bytes, its end, lines removed, lines closed, price rows removed)"""
    import grade_every as ge
    out, people, games = changed
    t, soon = _Lines(sport, body, e), now + AHEAD_S
    if any(x <= soon and not any(abs(x - y) <= 1 for some in (t.end, t.proof) for y in some) for x in e["ends"]):
        raise Refused("a clock ended that no line explains")
    over = [k in out or t.end[n] <= soon or t.proof[n] <= soon for n, k in enumerate(t.key)]
    hit = t.called(people)
    for n in range(len(over)):
        if over[n]:
            hit |= t.ended(n)
    his = {x for x, _ in hit}                                # everybody something happened to
    touched = [not his.isdisjoint(x) for x in t.names]
    shut = [touched[who] and (t.pair[who] or any((x, None) in hit or (x, t.stat[n]) in hit for x in t.names[who])) for n, who in enumerate(t.who)]
    # A price row of another book hangs on a line of the same player, stat and period (quote_identity). Of a touched player it stays only
    # while such a line does.
    first, last = next((span for name, *_, span in t.fields if name == "records"), (0, 0))
    listed = {(x, t.stat[n], t.period[n]) for n in range(first, last) if touched[t.who[n]] and not shut[n] for x in t.names[t.who[n]]}
    for n in (*range(first), *range(last, len(shut))):
        shut[n] = shut[n] or touched[t.who[n]] and not any((x, t.stat[n], t.period[n]) in listed for x in t.names[t.who[n]])
    until, total, removed, closed, rows, letters, kept, bad = math.inf, 0, 0, 0, 0, 0, 0, 0
    fields, parts, lost = {}, [b'{"partial":1'], []                     # where a field lies in `parts`; the lines that left
    for name, a, z, span in t.fields:
        if span is None:
            fields[name] = len(parts)
            parts.append(b"," + body[a:z])
            continue
        tail, some, run = name != "records", [], None
        for n in range(*span):
            (i, j), new = t.span[n], None
            graded = not tail and b'"grade":"' in body[i:j]
            letters += graded
            if t.key[n] in out or t.end[n] <= soon or tail and (
                    shut[n] or t.game[n] in games or t.proof[n] <= soon or e["tail_until"] <= soon):
                new = b""
                removed += not tail
                rows += tail
                if not tail:
                    lost.append((i, j))
            elif shut[n]:
                try:
                    new = _shut(ge, body[i:j])
                    closed += new is not None
                except Exception:                            # noqa: BLE001 - what cannot be closed leaves
                    bad += 1
                    new = b""
                    removed += not tail
                    rows += tail
                    if not tail:
                        lost.append((i, j))
            if new is None:                                  # neighbours that stay go over in one piece, byte for byte
                run = (run[0] if run else i, j)
                kept += graded
            else:
                if run:
                    some.append(body[run[0]:run[1]])
                    run = None
                if new:
                    some.append(new)
            if new != b"":
                until = min(until, t.end[n], math.inf if shut[n] else t.proof[n])
        if run:
            some.append(body[run[0]:run[1]])
        if not tail:
            if not some or removed > MOST * (span[1] - span[0]):
                raise Refused("most lines changed")
            total = span[1] - span[0]
        if some:
            parts.append(b',"' + name.encode() + b'":[' + b",".join(some) + b"]")
            if tail:
                until = min(until, e["tail_until"])
    _skipped(bad, len(t.key))
    _facts(body, t, fields, parts, lost, feeds)
    parts.append(b"}")
    with _GUARD:                                             # of the last copy
        STATS.update(lines=total, removed=removed, closed=closed, letters=letters, letters_kept=kept)
    return b"".join(parts), min([until, *(x for x in e["ends"] if x > soon)]), removed, closed, rows


def _facts(body, t, fields, parts, lost, feeds):
    """The counts beside the lines follow them. A feed keeps the older time it was read at, but not a better state than it has now."""
    where = {name: body[a:z].split(b":", 1)[1] for name, a, z, span in t.fields if span is None and name in ("feeds", "coverage")}
    if "feeds" in where:
        was = json.loads(where["feeds"])
        now = {k: feeds[k] if (feeds.get(k) or {}).get("state", "ok") != "ok" else v for k, v in was.items()}
        if now != was:
            parts[fields["feeds"]] = b',"feeds":' + json.dumps(now, separators=(",", ":")).encode()
    if "coverage" in where and lost:
        c = json.loads(where["coverage"])
        recs = [r if isinstance(r := json.loads(body[i:j]), dict) else {} for i, j in lost]

        def known(r):
            h = r.get("history")
            l10 = h.get("l10") if isinstance(h, dict) else None
            return bool(isinstance(l10, dict) and l10.get("n"))
        read = sum(map(known, recs))
        for k, n in (("current_offers", len(recs)), ("with_history", read), ("pending_history", len(recs) - read)):
            if type(c.get(k)) is int:
                c[k] = max(0, c[k] - n)
        if any(r.get("price_ladder_only") for r in recs):
            c.pop("period_prices", None)                     # a ladder count is only valid on the capture that proved it
        parts[fields["coverage"]] = b',"coverage":' + json.dumps(c, separators=(",", ":")).encode()


# --------------------------------------------------------------------------------------------------------------------------- the readers

def _against(sport, e, snap, now):
    """Why nothing of this answer may be sent at this moment, or None."""
    import league_ready as lr
    import workspace_newsports as wn
    import workspace_ready as wr
    if not e or not e.get("pub"):
        return "not a cut answer"
    if not snap or snap.get("body") is None or not snap.get("pub") or snap["at"] < e["snap_at"] or sport not in wn.enabled():
        return "no board"
    if not 0 <= now - e["snap_at"] < wr.BOARD_S or now < e["at"] or now >= e["doc_end"] or now >= snap["built_at"] + wn.SNAPSHOT_MAX_AGE_S:
        return "too old"
    if snap["pub"] == e["pub"] and e.get("nhl_retired"):
        return "retired"
    if snap.get("price_flags") != wn._price_flags(sport):
        return "switch or hold"
    same, have, _ = lr._sources(sport, now)
    return "switch or hold" if same != e["same"] else None if e["have"] <= have else "price source gone"


def current(sport, e, now):
    """The short copy of this answer that is right at this moment, if there is one. Nothing is made."""
    import league_ready as lr
    cut, snap = e.get("cut"), lr._slot(sport)
    ok = on(sport) and cut and not _against(sport, e, snap, now) and cut["pub"] == snap["pub"] and cut["from"] <= now < cut["until"]
    return cut if ok else None


def _copy(srv, sport, e, snap, now):
    import league_ready as lr
    import membudget
    changed = _since(snap, e["pub"])
    if changed is None:
        raise Refused("changes not known")
    t0 = time.perf_counter()
    with membudget.optional_turn(max(64, 8 * (1 + e["size"] // (1024 * 1024)))) as allowed:
        if not allowed:
            raise Refused("no memory")
        body, until, removed, closed, rows = _cut(sport, lr._text(srv, e), e, changed, snap.get("feeds") or {}, now)
        if snap["pub"] == e["pub"] and not removed and not closed and not rows:
            raise Refused("nothing changed")                 # what ended this answer is not something a line can leave for
        etag, br = srv.compress_br(body, "application/json")
    ms = round((time.perf_counter() - t0) * 1000)
    with _GUARD:
        STATS.update(made=STATS["made"] + 1, last_ms=ms, most_ms=max(ms, STATS["most_ms"]))
    return {"etag": etag, "br": br, "gz": None, "raw": None if br else body, "size": len(body), "lock": threading.Lock(),
            "pub": snap["pub"], "from": now, "until": until}


def _serve(srv, sport, e, stop, ahead=False):
    """ahead: only see to it that the copy is there when the wait ends. Nothing is sent and nobody is waited for."""
    import league_ready as lr
    while True:
        snap, now = lr._slot(sport), time.time()
        why = _against(sport, e, snap, now)
        if why:
            raise Refused(why)
        with _GUARD:                                         # a few dictionary reads: one maker, everybody else waits for one event
            job, got, no = e.get("cutting"), e.get("cut"), e.get("uncut")
            if got and got["pub"] == snap["pub"] and got["from"] <= now < got["until"]:
                if lr._slot(sport) is snap:                  # still the board of this moment
                    STATS["sent"] += not ahead
                    return got
                continue
            if no and no[0] == snap["pub"] and 0 <= now - no[1] < AGAIN_S:
                raise Refused(no[2])
            if time.monotonic() >= stop:
                raise Refused("still changing")
            mine = job is None
            if ahead and not mine:
                return None
            if mine:
                job = e["cutting"] = threading.Event()
        if not mine:
            job.wait(max(0.0, stop - time.monotonic()))
            continue
        try:
            e["cut"] = _copy(srv, sport, e, snap, now)
            lr._trim()
        except Exception as x:                               # noqa: BLE001 - not proved = not sent
            if not isinstance(x, Refused):
                failed(sport)
            e.pop("cut", None)
            e["uncut"] = snap["pub"], now, x.args[0] if isinstance(x, Refused) else "error"
        finally:
            with _GUARD:
                e.pop("cutting", None)
            job.set()


def wait(srv, sport, e, run):
    """board_handoff.wait_first() for a reader whose kept answer `e` was retired: FIRST_WAIT_S at most, and no longer than `e` can still be
    cut. Its copy is made shortly before the wait ends. NotYet = the next board is not there."""
    import board_handoff as bh
    import board_nowait
    import league_ready as lr
    import workspace_ready as wr
    t0, now = time.monotonic(), time.time()
    try:
        why = _against(sport, e, lr._slot(sport), now)
    except Exception:                                        # noqa: BLE001
        failed(sport)
        why = "error"
    if why:
        return bh.wait_first(run)
    spare = min(AHEAD_COPY_S, max(1.0, (STATS["last_ms"] or 0) / 500))                # twice the last copy
    end = t0 + max(0.0, min(board_nowait.time_left(bh.FIRST_WAIT_S), min(e["snap_at"] + wr.BOARD_S, e["doc_end"]) - now - spare))
    if run.wait(max(0.0, end - AHEAD_COPY_S - t0)):
        return None
    try:
        _serve(srv, sport, e, end, ahead=True)
    except Refused:                                          # said and counted when the wait is over
        pass
    except Exception:                                        # noqa: BLE001 - this reader waits on, as before
        failed(sport)
    if not run.wait(max(0.0, end - time.monotonic())):
        bh.STATS["asked_again"] += 1
        raise bh.NotYet()


def serve(srv, sport, answers, stop=None):
    """The best of these finished answers without what changed since, for league_ready.send(); None = "board_starting", as before."""
    stop, seen = time.monotonic() + WAIT_S if stop is None else stop, []
    for e in answers:
        if e is None or any(e is x for x in seen) or not on(sport):
            continue
        seen.append(e)
        try:
            return _serve(srv, sport, e, stop)
        except Refused as x:
            _count("refused", x.args[0])
        except Exception:                                    # noqa: BLE001
            failed(sport)
    return None
