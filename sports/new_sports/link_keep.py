"""A hockey or college football line keeps its proven player, game and past games through a pass that did not get to it.

Every pass links every line again: about 1,130 hockey and 960 college PrizePicks goblin/demon groups, 3 s for each sport, and
the ordinary lines before them. What the clock left over went out with no link at all, and the next document replaced the good
one (Dec 27: 773 hockey lines of the 12:17:50 pass, every line behind the fourth game; 459 college lines at 11:50:50).
member.build has no earlier document to look at, by design.

Two halves. No request, no database read, nothing for the pass to wait for:
 * the pass notes the lines it REACHED and found without a match (Said -> a small file beside the snapshot). A line that ran
   out of time or space, or whose page could not be read, is not among them;
 * the reader of the snapshot (current_quotes) remembers the lines a document proved. A line that stands bare in a newer
   document gets its own proof back only while all of this holds: the very same offer (id, revision, line, sides, player,
   teams, start), no pass since said "no match", the same known start lock, no other line of that player or game now bound
   to somebody else, and no more than LIFE seconds since a pass proved it.
A pass this process never saw (restart, a gap in the list) = nothing is remembered. A line without games stays without.

The first-period proof is sealed to the time it was checked. It is checked again here, with its own source times, and sealed
to this answer; the 15 minutes still count from the pass that read the games.

College football: the PrizePicks goblin/demon groups only. Its ordinary lines were never lost and stay as they are.

SPORTS_NHL_LINK_KEEP_1227 and SPORTS_CFB_LINK_KEEP_1227, each on its own: "1" (default); "0" = as before, no file, no memory;
"full" (hockey) = no first-period line is kept.
"""
import json
import os
from pathlib import Path

from offer_contracts import new_sports_prices as wire, nhl_period

SWITCH = {"nhl": "SPORTS_NHL_LINK_KEEP_1227", "cfb": "SPORTS_CFB_LINK_KEEP_1227"}
OFFICIAL = {"nhl": "nhl:nhl:", "cfb": "cfb:espn:"}       # ids of the league's own source, never a book's
NAME = ".pass-answers-v1.json"
LIFE = 900              # since the pass that read the games
PASSES = 8              # answers of earlier passes, for a reader that did not see each document
LIMIT = 1_000_000
MAIN = ("sport", "platform", "offer_id", "event_id", "player_id", "player", "role", "team", "team_name", "teams", "opponent",
        "opponent_name", "match", "stat", "label", "scope", "line", "variant", "start", "sides", "revision")
OTHER = ("schedule_difference", "participants", "late_roster_at", "prior_only", "pregame_at", "history_at")
BAD = (TypeError, AttributeError, ValueError, OSError, KeyError, IndexError, OverflowError)


def mode(sport, env=None):
    value = (os.environ if env is None else env).get(SWITCH[sport], "1")
    return value if value in ("1", "full") else "0"


# ---------------------------------------------------------------- the pass

class Said:
    """The lines one build really looked at. Holds references only."""

    def __init__(self):
        self.rows, self.open, self.people, self.unread = [], set(), {}, set()

    def tried(self, row):
        self.rows.append(row)

    def player(self, row, pid):
        self.people[id(row)] = pid

    def misread(self, pid):
        self.unread.add(pid)        # a page that failed to open is not an empty history

    def no_room(self, row):
        self.open.add(id(row))

    def stopped(self):
        if self.rows:
            self.open.add(id(self.rows[-1]))        # the line the error came from

    def none(self):
        return sorted({r["row_id"] for r in self.rows
                       if "research_log" not in r and "forecast" not in r and id(r) not in self.open
                       and self.people.get(id(r)) not in self.unread})

    def publish(self, directory, built):
        """Written before the snapshot itself. Without it the reader keeps nothing."""
        path = Path(directory) / NAME
        try:
            passes = [p for p in _passes(path) if 0 < wire.ts(built) - wire.ts(p[0]) < LIFE][1 - PASSES:]
            data = json.dumps([*passes, [built, self.none()]], separators=(",", ":")).encode()
            if len(data) > LIMIT:
                data = json.dumps([[built, self.none()]], separators=(",", ":")).encode()
            tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, path)
            finally:
                if tmp.exists():
                    tmp.unlink()
        except BAD:
            pass


def _passes(path):
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(LIMIT + 1))
        return [p for p in data if isinstance(p[0], str) and isinstance(p[1], list)]
    except BAD:
        return []


# ---------------------------------------------------------------- the reader

class _Line:
    __slots__ = ("offer", "link", "log", "at", "lock", "who")

    def __init__(self, offer, link, log, at, lock, who):
        self.offer, self.link, self.log, self.at, self.lock, self.who = offer, link, log, at, lock, who


class _Memory:
    def __init__(self, sport):
        self.sport = sport
        self.directory = self.doc = self.built = None
        self.lines = {}

    def follow(self, directory, doc):
        """Take over one new document of the pass, once."""
        if doc is self.doc and directory == self.directory:
            return
        built, at = doc["built_at"], wire.ts(doc["built_at"])
        passes = _passes(Path(directory) / NAME)
        stamps = [p[0] for p in passes]
        old, refused = {}, set()
        if directory == self.directory and self.built in stamps and built in stamps:
            a, b = stamps.index(self.built), stamps.index(built)
            if a <= b:
                old = self.lines
                refused = {rid for _, none in passes[a + 1:b + 1] for rid in none}
        fresh, listed, games, people = {}, {}, {}, {}

        def bound(platform, event, player, ids):
            if ids.get("event_id"):
                games.setdefault((platform, event), set()).add(ids["event_id"])
            if ids.get("player_id"):
                people.setdefault((platform, event, player), set()).add(ids["player_id"])

        for row in doc["rows"]:
            o = row["offer"]
            who = o["platform"], o["event_id"], o["player_id"]
            if "forecast" in row:
                bound(*who, row.get("identity") or {})
                continue
            bound(*who, row.get("link") or {})
            if self.sport != "nhl":
                bound(*who, row.get("research_log") or {})
                continue
            offer, lock, log = [o.get(k) for k in MAIN], row.get("source_lock"), row.get("research_log")
            listed[row["row_id"]] = offer, lock
            if log and _sound(self.sport, log, o):
                bound(*who, log)
                fresh[row["row_id"]] = _Line(offer, row.get("link"), log, wire.ts(row["quote"]["evaluated_at"]), lock, who)
        block = (doc.get("research_prices") or {}).get(wire.PP) or {}
        for compact, _, proof in wire.groups(self.sport, block.get("other", ())):
            o = dict(zip(wire.OFFER, compact))
            rid = _rid(self.sport, o)
            _, checked, lock, log = proof or (None,) * 4
            who = wire.PP, o["event_id"], o["player_id"]
            listed[rid] = compact, lock
            if log and _sound(self.sport, log, o):
                bound(*who, log)
                fresh[rid] = _Line(compact, None, log, wire.ts(checked), lock, who)
        # A proven line that now has no match: his other lines need a proof of this pass, and so does a game with no line left.
        away = {old[rid].who for rid in refused if rid in old}
        nobody = {w for w in away if w not in people}
        nogame = {w[:2] for w in away if w[:2] not in games}
        lines = {}
        for rid, line in old.items():
            if rid in fresh or rid in refused or listed.get(rid) != (line.offer, line.lock) or not 0 <= at - line.at < LIFE:
                continue
            who, log = line.who, line.log
            if (who in nobody or who[:2] in nogame or games.get(who[:2], {log["event_id"]}) != {log["event_id"]}
                    or people.get(who, {log["player_id"]}) != {log["player_id"]}):
                continue
            lines[rid] = line
        lines.update(fresh)
        self.directory, self.doc, self.built, self.lines = directory, doc, built, lines


_MEMORY = {sport: _Memory(sport) for sport in SWITCH}


def _sound(sport, log, o):
    return (all(str(log[k]).startswith(OFFICIAL[sport]) for k in ("event_id", "player_id"))
            and (log["scope"], log["stat"]) == (o["scope"], o["stat"])
            and isinstance(log["games"], list) and 0 < len(log["games"]) <= 20 and not any(log.get(k) for k in OTHER))


def _rid(sport, o):
    return wire.rid(dict(sport=sport, platform=wire.PP, offer_id=o["offer_id"]))


def _current(line, now):
    return (0 <= now - line.at < LIFE and not (line.lock and wire.ts(line.lock) <= now)
            and wire.ts(line.log["games"][0][1]) < line.at)


def _proof(sport, compact, line, seen, now, period):
    """The four fields the board already reads, with the checks it makes itself (a refused proof would cost the line)."""
    checked = wire.iso(max(wire.ts(seen), now - 5))         # the board's clock may be a moment behind this one
    if period:
        o = wire.unpack(sport, seen, compact)
        evidence = line.log["nhl_1p"][1]
        log = dict(line.log)
        log["nhl_1p"] = [nhl_period.seal(o, log, checked, evidence), evidence]
        if not nhl_period.checked(o, log, checked):
            return
    else:
        log = dict(line.log, history_at=wire.iso(line.at))
    return [wire.digest([sport, seen, compact, checked, line.lock, log]), checked, line.lock, log]


def _row(row, line):
    o, link, log = row["offer"], row.get("link"), line.log
    if ("forecast" in row or "quote" not in row or row.get("research_log") or row.get("nhl_position_form")
            or row.get("source_lock") != line.lock or [o.get(k) for k in MAIN] != line.offer
            or any(log.get(k, v) != v for k, v in (link or {}).items())):
        return
    return dict(row, research_log=dict(log, history_at=wire.iso(line.at)), **({"link": line.link} if line.link else {}))


def keep(sport, directory, prior, result, now, room, *, env=None):
    """`result` as it is, or a copy with the proofs of the lines the pass did not reach. Under the caller's lock."""
    how, memory = mode(sport, env), _MEMORY[sport]
    if how == "0" or not prior or not result:
        memory.__init__(sport)
        return result
    try:
        memory.follow(str(directory), prior)
        return _fill(memory, result, now.timestamp(), room, how)
    except BAD:
        memory.__init__(sport)          # an unreadable document proves nothing about the last one
        return result


def _fill(memory, result, now, room, how):
    from .member import _canon
    sport, lines = memory.sport, memory.lines
    block = (result.get("research_prices") or {}).get(wire.PP)
    rows, others, used = {}, {}, 0
    scope = wire.OFFER.index("scope")
    for i, row in enumerate(result["rows"]):
        line = lines.get(row["row_id"])
        if line and "research_log" not in row and _current(line, now):
            new = _row(row, line)
            if new:
                rows[i] = new
    full = period = 0
    for i, item in enumerate(block["other"] if block else ()):
        compact, prices, proof = item
        late = sport == "nhl" and compact[scope] == "first_period"
        if proof and proof[3] and not (late and how == "1" and now - wire.ts(proof[1]) > 60):
            continue            # a first-period proof ends 180 s after its check: it is checked again before that
        if late and how != "1":
            continue
        line = lines.get(_rid(sport, dict(zip(wire.OFFER, compact))))
        if not line or line.offer != compact or line.lock != (proof[2] if proof else None) or not _current(line, now):
            continue
        try:
            new = _proof(sport, compact, line, block["seen"], now, late)
        except BAD:
            continue
        if new:
            others[i] = [compact, prices, new]
            if not (proof and proof[3]):
                full, period = full + (not late), period + late
    if not rows and not others:
        return result
    # An optional log never costs a line its place, here or on the board.
    size = len(json.dumps([x[2] for x in others.values()]))             # with spaces: never less than what is sent
    used = size + len(json.dumps([r["research_log"] for r in rows.values()])) + 120 * len(rows)
    if used > room - len(json.dumps(result)) - 4096 and used > room - len(_canon(result).encode()) - 4096:
        return result
    if others and size + len(json.dumps(block)) > wire.MAX_WIRE:
        others, full, period = {}, 0, 0
    out = dict(result, rows=[rows.get(i, r) for i, r in enumerate(result["rows"])], counts=dict(result.get("counts") or {}))
    if others:
        block = dict(block, other=[others.get(i, x) for i, x in enumerate(block["other"])])
        out["research_prices"] = dict(result["research_prices"], **{wire.PP: block})
    sent = [x[0][scope] == "first_period" for x in (block or {}).get("other", ()) if x[2] and x[2][3]]
    if "nhl_pp_sent_logs" in out["counts"]:
        out["counts"].update(nhl_pp_sent_logs=len(sent), nhl_pp_1p_sent_logs=sum(sent))
    out["counts"].update({sport + "_pp_links_kept": full}, **({"nhl_links_kept": len(rows), "nhl_pp_1p_links_kept": period}
                                                             if sport == "nhl" else {}))
    return out
