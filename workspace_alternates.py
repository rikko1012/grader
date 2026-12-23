"""every-line-1223: PrizePicks' goblins and demons on the boards of the newer leagues, one row per line the app lists.

Owner, Dec 23 2026: "we need to have every single player prop available with a model grade and stake no expectations".

The sports service sends them beside the board, one entry per prop with its lines under it (sports/new_sports/alternates.py). Here each
line becomes a row: the match, player and past games of the prop's own standard line where the board has one (else the past games the
sports service found), the line's own number, side and kind (goblin / demon), so the app's payout rule for those kinds applies.
grade_every then gives it a side, a grade and a stake like any other one-sided line. Never a slip leg: no model letter is made for it.

MEMORY. The rows live in the board's answer only. An index entry (Line) keeps the prop and the line's five values and makes its row
when somebody opens it, so 2,600 college football lines hold about 3 MB beside the answer. Off: SCOUT_PP_ALL_LINES=0 (both services)."""
import time
from datetime import datetime, timezone

import research_trends
from scout_flags import pp_all_lines

VARIANTS = ("goblin", "demon")
QUOTE_MAX_AGE_S = 300               # = workspace_newsports.QUOTE_MAX_AGE_S
MAX_LINES = 6000                    # per sport; the most seen was 2,641 (college football, Dec 23 2026)
_SIDES = {1: ("over",), 2: ("under",), 3: ("over", "under")}


def on():
    return pp_all_lines.on()


def tally(games, line, scope, scope_label):
    """The windows of a game log at this line, as workspace_newsports._past_tally; games: newest first, checked by the caller."""
    values = [g["value"] for g in games]
    h = {"scope": scope, "scope_label": scope_label, "recent": None, "avg": sum(values[:10]) / len(values[:10]) if values else None}
    for size in (5, 10, 20):
        xs = values[:size]
        h[f"l{size}"] = ({"n": len(xs), "over": sum(v > line for v in xs), "under": sum(v < line for v in xs),
                          "push": sum(v == line for v in xs)} if xs else None)
    h.update(research_trends.fields(games, line, h["l10"]))
    return h


class Line(dict):
    """One goblin or demon in a board index: reads like the other entries ("rec", "row", "offer"), made when asked."""
    __slots__ = ("prop", "line")
    KEYS = ("rec", "row", "offer")

    def __init__(self, prop, line):
        super().__init__()
        self.prop, self.line = prop, line

    def __getitem__(self, k):
        if k not in self.KEYS:
            raise KeyError(k)
        return getattr(self.prop, k)(self.line)

    def get(self, k, default=None):
        return self[k] if k in self.KEYS else default

    def __contains__(self, k):
        return k in self.KEYS

    def __iter__(self):
        return iter(self.KEYS)

    def __len__(self):
        return len(self.KEYS)

    def __bool__(self):
        return True

    def keys(self):
        return self.KEYS

    def items(self):
        return [(k, self[k]) for k in self.KEYS]

    def values(self):
        return [self[k] for k in self.KEYS]


_LAST = (None, None)


class Prop:
    """One player's stat in one match: what its lines share."""
    __slots__ = ("sport", "o", "at", "expires", "link", "log", "meetings", "lock")

    def __init__(self, sport, o, at, expires, link, log, meetings, lock):
        self.sport, self.o, self.at, self.expires = sport, o, at, expires
        self.link, self.log, self.meetings, self.lock = link, log, meetings, lock

    def shared(self):
        """(checked past games, the row its lines are copies of). Only the last prop's is kept: a prop's lines stand together."""
        global _LAST
        last = _LAST
        if last[0] is self:
            return last[1]
        import workspace_newsports as wn
        row = self.row(["", 0.0, "demon", 1, ""])
        games = wn._past_games(row, self.sport)
        base = wn._bare_record(row, self.sport, games)
        reason, short = (("Past results at this stat and period.", "Research") if games else ("The app lists this line.", "Line only"))
        base["scout"].update(hold={"short": short, "reason": reason}, validation={"kind": "no_forecast", "label": short, "detail": reason})
        if self.lock:
            base["event"]["lock_utc"] = self.lock
        _LAST = (self, (games, base))
        return games, base

    def offer(self, x):
        rid, line, variant, sides, rev = x
        return {**self.o, "sport": self.sport, "platform": "prizepicks", "offer_id": rid, "line": line, "variant": variant,
                "sides": {s: {"multiplier": None} for s in _SIDES[sides]}, "revision": rev, "observed_at": self.at}

    def row(self, x):
        import workspace_newsports as wn
        out = {"row_id": wn.row_id(self.sport, "prizepicks", x[0]), "offer": self.offer(x), "no_forecast": "no_forecast",
               "quote": {"observed_at": self.at, "evaluated_at": self.at, "expires_at": self.expires, "fresh": True}}
        for k in ("link", "meetings"):
            if getattr(self, k):
                out[k] = getattr(self, k)
        if self.log:
            out["research_log"] = self.log
        return out

    def rec(self, x):
        import workspace_newsports as wn
        rid, line, variant, sides, rev = x
        (games, b), open_ = self.shared(), _SIDES[sides]
        key = b["key"].rsplit("|", 1)[0] + "|" + str(line)
        out = {**b, "key": key, "event": dict(b["event"]), "player": dict(b["player"]), "market": dict(b["market"], line_type=variant),
               "offer": dict(b["offer"], offer_id=wn.row_id(self.sport, "prizepicks", rid), revision=rev, line=line,
                             over={"offered": "over" in open_, "payout": None, "price": None},
                             under={"offered": "under" in open_, "payout": None, "price": None}),
               "scout": dict(b["scout"], hold=dict(b["scout"]["hold"]), validation=dict(b["scout"]["validation"])),
               "history": tally(games, line, self.o["scope"], b["market"]["period_label"]), "state": dict(b["state"])}
        return out


def _log(row, rec):
    """The past games of a board row in research_log form, or None."""
    if "forecast" not in row:
        got = row.get("research_log")
        return got if isinstance(got, dict) and got.get("games") and not got.get("prior_only") else None
    games = [[g.get("event_id"), g.get("start"), g.get("opponent") or "", g.get("value")]
             for g in ((row.get("history") or {}).get("games") or [])[:20]]
    return {"player_id": rec["player"]["id"], "event_id": rec["event"]["id"], "stat": row["offer"]["stat"],
            "scope": row["offer"]["scope"], "games": games} if games else None


def add(sport, doc, records, index, props, now=None, ends=None):
    """Put the sport's goblins and demons on the board being built -> (rows added, last time one can be taken, rows left out by reason)."""
    import workspace_newsports as wn
    now = time.time() if now is None else now
    alt, left = doc.get("alternates"), {}
    if not on() or not isinstance(alt, dict) or not isinstance(alt.get("props"), list):
        return 0, 0, left

    def out(why, n=1):
        left[why] = left.get(why, 0) + n
    at = wn._ts(alt.get("at"))
    if at is None or not 0 <= now - at <= QUOTE_MAX_AGE_S:
        out("alternates_old", len(alt["props"]))
        return 0, 0, left
    # what the board already knows: the match and player behind the app's own numbers, and each prop's past games
    who, lock, logs = {}, {}, {}
    for (book, _), x in index.items():
        rec, row = x["rec"], x["row"]
        o = row["offer"]
        if book == "prizepicks":
            for k, v in (("event_id", rec["event"]["id"]), ("player_id", rec["player"]["id"])):
                who.setdefault((k, o[k]), set()).add(v)
        e = rec["event"]
        lock[e["id"]] = min(lock.get(e["id"], e["lock_utc"]), e["lock_utc"], key=lambda t: wn._ts(t) or 0)
        k = e["id"], rec["player"]["id"], o["stat"], o["scope"]
        if k not in logs or (logs[k][0] is None):
            logs[k] = _log(row, rec), row.get("meetings")
    n, until = 0, 0
    for p in alt["props"]:
        try:
            o, log = p["o"], p.get("log")
            start = wn._ts(o["start"])
            if not str(o["event_id"]).startswith(sport + ":") or not str(o["player_id"]).startswith(sport + ":") or start is None:
                out("cross_sport", len(p["l"]))
                continue
            link = {k: next(iter(who[k, o[k]])) for k in ("event_id", "player_id") if len(who.get((k, o[k])) or ()) == 1}
            link = {k: v for k, v in link.items() if v != o[k]}          # the app's own number is not a verified one
            if log:
                if any(k in link and link[k] != log.get(k) for k in ("event_id", "player_id")):
                    log = None
                else:
                    link = {k: log[k] for k in ("event_id", "player_id")}
            ids = link.get("event_id") or o["event_id"], link.get("player_id") or o["player_id"], o["stat"], o["scope"]
            sib, meets = logs.get(ids) or (None, None)
            end = min(start, at + QUOTE_MAX_AGE_S, wn._ts(lock.get(ids[0])) or start)
            if end <= now:
                out("expired", len(p["l"]))
                continue
            prop = Prop(sport, dict(o), alt["at"], datetime.fromtimestamp(end, timezone.utc).isoformat(), link, sib or log, meets,
                        lock.get(ids[0]))
            prop.shared()                                                  # a prop that cannot be read is left out here, with its reason
            pk = ids[0], ids[1], o["stat"], o["scope"]
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            out("malformed", len(p["l"]) if isinstance(p, dict) and isinstance(p.get("l"), list) else 1)
            continue
        for x in p["l"]:
            if n >= MAX_LINES:
                out("over_line_cap")
                continue
            if (not isinstance(x, list) or len(x) != 5 or x[2] not in VARIANTS or x[3] not in _SIDES or not wn._num(x[1])
                    or not isinstance(x[0], str) or not isinstance(x[4], str) or not x[4]):
                out("malformed")
                continue
            k = "prizepicks", wn.row_id(sport, "prizepicks", x[0])
            if k in index:
                continue
            entry = index[k] = Line(prop, x)
            records.append(entry["rec"])
            props.setdefault(pk, []).append(k)
            n += 1
            until = max(until, end)
            if ends is not None:
                ends.append(end)
    return n, until, left
