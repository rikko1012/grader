"""et-1: what a member can do with a line the every-line layer graded (grade_every, ap-2): slip, link, My picks, result.

Owner, Dec 23 2026: "we need to have every single player prop available with a model grade and stake no expectations".

THE NUMBERS. The slip and the receipt carry the grade, chance and stake of the board, worked out here from the server's own copy
(grade_every's reads). What the phone sends is only compared with them: a different grade, stake, side or chance refuses the leg and
offers the current one. Prop of the Day, alerts and posts never come here: they still choose from the tested grades. Auto-build does for
the newer sports alone (gen-1, picked): a leg it generated there is held to more than a member's own (Grader's side, both sides offered,
the standard line, a result Grader can read). For the seven released sports a generated leg on such a line stays refused.

THE RECEIPT keeps payload.every = {version, mark, how, settles, why}, the shown grade and stake, and the model's own letter apart
(forecast_grade) with units_model 0. A line without a letter of its own is stored with model_version = the layer's version.

THE RESULT comes from one of three places, fixed when the pick is tracked (never worked out from a name later):
  offer / forecast  the settlement every other pick of that sport uses (NBA / NFL offers, saved forecasts)
  box               the final box score, by the game and player ids the sports service bound to the line before the start
                    or verified Underdog esports map totals by the pregame DLTV / LoL data center identities
  none              no box score carries it: two-player lines, players not matched to a box score. Said on the receipt, never "pending"

Off switch: SCOUT_EVERY_TRACK=0 (each leg is checked, tracked and refused as before)."""
import hashlib
import json
import math
import os
import re
import time

import grade_every
from history_point import offer_stats, ud_esports

VERSION = "et-1"
NO_ID = "every"                           # receipts.forecast_id of a pick with no saved forecast: no reader's forecast id looks like it
BOX = "box"
ESPORTS = ("cs2", "lol", "dota")          # their own checks also read the freshness of the forecast service: kept, see _esport
BOX_SPORTS = ("nba", "nfl", "wnba", "cbb", "cfb", "mlb", "nhl")
ITEMS, CALLS, WAIT_S = 40, 6, 5400        # one read per 40 picks, at most 6 a pass, first asked 90 minutes after the start
_LEAGUE_EVENT = re.compile(r"^(nba|nfl):espn:(\d{1,20})$")
_LEAGUE_PLAYER = re.compile(r"^(nba|nfl):player:espn:(\d{1,20})$")
_SOURCE_ID = re.compile(r"^(wnba|cbb|cfb|mlb):espn:\d{1,20}$|^nhl:nhl:\d{1,20}$|^mlb:mlb:\d{1,20}$")
STARTERS = {("mlb", None): ("pitcher_strikeouts", "pitcher_outs", "earned_runs", "hits_allowed", "walks_allowed"),
            ("nhl", "prizepicks"): ("saves", "goals_allowed")}         # new_sports.settle holds these: no starter rule is published for the app
OPEN_ENDED = ("valorant", "cod")
_STAT = re.compile(r"^[a-z0-9_]{1,60}$")
PAIR = "Two-player lines are not scored in My picks."
UNMATCHED = "No box score carries this line, so My picks cannot score it."
NO_LOG = "Grader saved no forecast of its own for this line, so My picks cannot score it."
NO_LOG_PICK = -1
NO_RULE = "The app publishes no scoring rule Grader can apply to this line, so My picks cannot score it."
SOCCER_HALF = "No box score splits soccer halves, so My picks cannot score this line."
STARTER = "The app publishes no rule for a pitcher or goalie who does not start, so My picks cannot score this line."
EXTRA_TIME = "Extra time counts on this line and the box score does not carry it, so My picks cannot score it."


def on():
    return grade_every.enabled() and os.environ.get("SCOUT_EVERY_TRACK", "1").strip().lower() not in ("0", "off", "false", "no")


def _wa():
    import workspace_api
    return workspace_api


# ------------------------------------------------------------------------------------------------------------------- the line
def _find(srv, sport, book, rid):
    """{"rec", "snap", "x", "listing", "key"} of one board row, None when it is not there, False when the board cannot be read."""
    mod = _wa()._adapter(sport)
    snap = mod.snapshot(srv, sport)
    if sport in ("nba", "nfl"):
        import workspace_listings as wl
        if str(rid).startswith("i-"):
            view = wl.view(srv, sport, snap)
            if view is None:
                return False
            entry = (view.get("cards") or {}).get((book, rid))
            return {"rec": json.loads(entry[0]), "snap": view, "x": None, "listing": True, "key": entry[2] if len(entry) > 2 else None} if entry else None
        if snap is None:
            return False
        x = snap["index"].get((book, rid)) or snap["index"].get((book, (snap.get("alias") or {}).get((book, rid))))
        if x is None or "rec" not in x or wl.gone(sport, book, x["rid"]):
            return None
        x = wl.current_primary(sport, snap, book, x)
        if x is None:
            return False
        rec = json.loads(x["rec"])
        return {"rec": rec, "snap": snap, "x": x, "listing": False, "key": None}
    if snap is None:
        return False
    x = snap["index"].get((book, rid))
    if x is None:
        return False if (book, rid) in (snap.get("pending") or ()) else None
    return {"rec": x["rec"], "snap": snap, "x": x, "listing": False, "key": None}


def one_side(rec):
    """A soccer line Underdog sells on Grader's side alone, with a stake and a result that can be read (slip_ok). Its letter is the soccer
    model's own, so it carries no mark of the every-line layer; it goes on a slip by the same rule as the marked ones beside it."""
    sc, o = rec.get("scout") or {}, rec.get("offer") or {}
    offered = [s for s in ("over", "under") if (o.get(s) or {}).get("offered")]
    return (rec.get("sport") == "soccer" and o.get("platform") == "underdog" and rec.get("slip_ok") is True and offered == [sc.get("side")]
            and not sc.get("hold") and not sc.get("chance_withheld"))


def _personal_only(rec):
    """A named population estimate can be logged by hand with 0U. It never supplies EV or a generated pick."""
    sc = rec.get("scout") or {}
    return (sc.get("ga") == grade_every.MARK and rec.get("manual_track") is not False
            and sc.get("ap") in ("usual", "model", "model+books", "books", "payout", "share", "form")
            and sc.get("no_stake") in grade_every.RESEARCH_ONLY_REASONS and sc.get("units") == 0
            and rec.get("research_only") is True and rec.get("slip_ok") is False
            and not sc.get("hold") and not sc.get("letter_held") and not sc.get("chance_withheld")
            and not sc.get("std") and not rec.get("extra") and not rec.get("price_ladder_only"))


def member_record(srv, sport, rec, snap=None, *, personal=False, facts_only=False, generated=False):
    """The record as the board shows it (held rows first, as _member_body does), or None when the every-line layer left it alone."""
    if rec.get("price_ladder_only"):
        return None
    import self_audit
    if grade_every.mark(sport) is None:                       # after a restart: this sport's board has not been graded yet
        _warm(srv, sport, snap)
    if self_audit.held_record(sport, rec):
        rec = self_audit.hide(json.loads(json.dumps(rec, default=str)), self_audit.holds_of(sport).get(self_audit.rkey(rec)))
    new = grade_every.member_row(sport, rec)
    sc = new.get("scout") or {}
    # A member can record a supported 0U research line without accepting
    # it for Auto-build. Only a fresh server-side decision sets manual.
    # Show the same research side in a tracked slip and when comparing a
    # proposed replacement. Neither call feeds expected value or the builder.
    if (facts_only and on() and _personal_only(new) and sport in ("nba", "nfl")
            and new.get("inventory_only") and sc.get("read_rev") == "line-only"
            and sc.get("no_stake") == "unmatched_forecast" and not new.get("view_only")):
        return new
    if (personal and on() and _personal_only(new)) or (sc.get("ga") == grade_every.MARK and (sc.get("sizing") or {}).get("manual") is True):
        return new
    if generated and sc.get("ga") == grade_every.MARK and (sc.get("units") or 0) == 0:
        import slip_quality as sq                             # the generator's own leg: a letter the price check alone put at 0U (letters rule)
        if sq.price_zero(sc):
            return new
    return new if (sc.get("ga") == grade_every.MARK or one_side(new)) and (sc.get("units") or 0) > 0 else None


def _warm(srv, sport, snap):
    wa = _wa()
    if sport in ("nba", "nfl"):
        wa._league_board(srv, sport)
    elif snap and snap.get("body"):
        wa._member_body(sport, snap["body"], snap)


class MemberBoard:
    """distinct_core.Board for the slip's facts and the watch on tracked picks: the rows an app lists beside the board are found too,
    and a row is read as members see it (seen). Before, a tracked first quarter line was called "no longer listed" while the board
    showed it, and Grader's side was compared with the copy only the pickers read."""

    def __init__(self, srv, sport, board):
        self.srv, self.sport, self.board, self._out = srv, sport, board, {}
        self.by_ident, self.by_label, self.events, self.by_offer = board.by_ident, board.by_label, board.events, self

    def get(self, key):
        rec = self.board.by_offer.get(key)
        if rec is not None or not str(key[1]).startswith("i-"):
            return rec
        if key not in self._out:
            self._out[key] = _find(self.srv, self.sport, *key)
        return self._out[key]["rec"] if self._out[key] else None

    def unread(self, key):
        """The app's list could not be read just now: nothing is said about this line."""
        return self._out.get(key) is False

    def seen(self, rec):
        if grade_every.mark(self.sport) is None:
            return rec
        try:
            return member_record(self.srv, self.sport, rec, facts_only=True) or rec
        except Exception:                                    # noqa: BLE001 - the row as it is
            return rec


def member_board(srv, sport, board, snap=None):
    """board itself with the layer off. After a restart the sport's grades are made first (once, shared with the board's own readers);
    when they cannot be made the rows are read as they are, never a silent sport."""
    if board is None or not on():
        return board
    if grade_every.mark(sport) is None:
        try:
            _warm(srv, sport, snap)
        except Exception:                                    # noqa: BLE001 - a board blip
            pass
    return MemberBoard(srv, sport, board)


# ------------------------------------------------------------------------------------------------------------------- the check
def _side_p(sc, side):
    return sc.get("p_over") if side == "over" else sc.get("p_under")


def shown(rec, side):
    """What the slip prints for this side: Grader's grade and stake on its own side, the chance on either."""
    sc = rec["scout"]
    on_side = sc.get("side") == side
    return {"grade": sc.get("grade") if on_side else None, "units": sc.get("units") if on_side else None, "p": _side_p(sc, side),
            "side": sc.get("side"), "projection": sc.get("projection"), "stake_reason": sc.get("stake_reason") if on_side else None,
            "version": grade_every.VERSION}


def chance(srv, leg):
    """The chance the board shows for one slip leg this layer graded, None for any other leg: the slip's advice never offers a line
    with a smaller chance as a "replacement" of it."""
    if not on():
        return None
    sport, book, rid = leg["sport"], leg["book"], leg["row_id"]
    try:
        if sport in ("cs2", "lol"):
            snap = _wa().snapshot(srv) if sport == "cs2" else _wa()._adapter("lol").snapshot(srv)
            x = ((snap or {}).get("index") or {}).get((book, rid))
            rec = x and (_wa().record_of(x) if sport == "cs2" else json.loads(x["rec"]))
        else:
            got = _find(srv, sport, book, rid)
            snap, rec = (got["snap"], got["rec"]) if got else (None, None)
        new = rec and member_record(srv, sport, rec, snap, facts_only=True)
        return _side_p(new["scout"], leg["side"]) if new else None
    except (KeyError, TypeError, ValueError):                 # advice is extra: a row it cannot read has none
        return None


def _changed(leg, now):
    """The slip's copy is not what the board shows now. An older page sends no grade or stake: then the chance alone decides."""
    p = leg.get("shown_p")
    if p is None or now["p"] is None or abs(p - now["p"]) > _wa().DISPLAY_MAX_GAP:
        return True
    if "shown_grade" in leg and leg["shown_grade"] != now["grade"]:
        return True
    return leg.get("shown_units") is not None and abs(leg["shown_units"] - (now["units"] or 0)) > 1e-9


HELD = "This line is on hold."


def _now_text(now, side):
    word = _wa().SIDE_WORD[side]
    lead = f"{now['grade']} {word}" if now["grade"] else word
    tail = f", {now['units']:g}U" if now["units"] else ""
    return f"Grader's read changed: now {lead} {now['p'] * 100:.1f}%{tail}."


def check(srv, leg, now, *, generated=False):
    """One member's leg on a line this layer graded -> run_check's leg result, or None: not such a line, the sport's own check
    decides as before."""
    sport, book, side = leg["sport"], leg["book"], leg["side"]
    if not on() or sport in ESPORTS or book not in ("prizepicks", "underdog"):
        return None
    wa = _wa()
    _pr, _n = wa._pr, wa._n
    got = _find(srv, sport, book, leg["row_id"])
    if not got:
        if got is False and str(leg["row_id"]).startswith("i-"):
            return {"ok": False, "problems": [_pr(1, "retry", "Grader could not check this line just now.", retry=True)], "current": None}
        return None                                           # the sport's own check names it
    snap, x = got["snap"], got["x"]
    if got["rec"].get("price_ladder_only"):
        return {"ok": False, "problems": [_pr(2, "not_gradable", "Comparison only. Check the complete entry payout in the app.")], "current": None}
    rec = member_record(srv, sport, got["rec"], snap, personal=True, generated=generated)
    if rec is None or (sport in ("nba", "nfl") and not rec["scout"].get("ap")):
        return None                                           # NBA / NFL own letters keep their own check (manual_track)
    o, label = rec["offer"], rec["offer"].get("platform_label") or book
    problems, ts = [], now.timestamp()
    if got["listing"]:
        fresh = snap["at"] <= ts + 60 and ts < snap["stop"]
    else:
        fresh = ((snap.get("feeds") or {}).get(book) or {}).get("state") == "ok" and ts - snap["at"] <= 120
    if not fresh:
        problems.append(_pr(1, "board_failed", f"Grader could not read the {wa.rules.SPORT.get(sport, sport)} board just now.", retry=True))
    lock = wa._ts(rec["event"].get("lock_utc") or rec["event"].get("start_utc"))
    if lock is None:
        problems.append(_pr(0, "start_unknown", "No start time on the feed for this line."))
    elif lock <= now or (x or {}).get("started"):
        problems.append(_pr(0, "locked", "Match started." if sport == "soccer" else "Game started."))
    moved = float(leg["line"]) != float(o["line"])
    if o["revision"] != leg.get("rev") or moved:
        problems.append(_pr(1, "moved", f"Line moved from {_n(leg['line'])} to {_n(o['line'])}." if moved else f"This offer changed on {label}.", swap=True))
    if not (o.get(side) or {}).get("offered"):
        problems.append(_pr(1, "side", f"{wa.SIDE_WORD[side]} is not offered on {label}."))
    view = shown(rec, side)
    if view["p"] is None or _changed(leg, view):
        import self_audit                                     # a held line: the numbers read here can still be the ones the hold hides
        held = self_audit.held_record(sport, got["rec"])      # nothing to use instead while it is held: no "Use current offer" beside it
        problems.append(_pr(2, "display_mismatch", HELD if held else _now_text(view, side), **({} if held else {"swap": True})))
    return _answer(rec, leg, got, view, problems)


def picked(srv, leg, now):
    """gen-1: check() for a leg the generator chose in a newer sport. None = not a line this layer graded, or no longer the standard line:
    then the sport's own check decides (it takes only its model's own slip letters)."""
    wa = _wa()
    got = _find(srv, leg["sport"], leg["book"], leg["row_id"])
    import slip_quality as sq
    if got and (got["rec"].get("price_ladder_only") or sq.source_exclusion(got["rec"], got.get("x"), letters=True)):
        return {"ok": False, "problems": [wa._pr(2, "not_gradable", NOT_NOW)], "current": None}
    rec = grade_every.member_row(leg["sport"], got["rec"]) if got else None
    if rec and sq.source_exclusion(rec, letters=True):
        return {"ok": False, "problems": [wa._pr(2, "not_gradable", NOT_NOW)], "current": None}
    side_line = bool(rec) and bool((rec.get("scout") or {}).get("std"))
    res = None if side_line else check(srv, leg, now, generated=True)
    if side_line:
        return {"ok": False, "problems": [wa._pr(1, "side", "This is no longer the standard line for the prop.")], "current": None}
    # A zero-unit decision often means check() has no every-line record.
    # Do not fall through to a sport whose own letter still allows the leg.
    sc = (rec or {}).get("scout") or {}
    if sc.get("sizing") and sc.get("no_stake") and not sq.price_zero(sc):
        return {"ok": False, "problems": [wa._pr(2, "not_gradable", sc.get("stake_reason") or NOT_NOW)], "current": None}
    if res is None:
        return None
    if not rec:
        return {"ok": False, "problems": [wa._pr(1, "retry", NOT_NOW, retry=True)], "current": None}
    if _personal_only(rec) or _personal_only(res.get("_x") or {}):
        return {"ok": False, "problems": [wa._pr(2, "not_gradable", NOT_NOW)], "current": None}
    o, extra = rec["offer"], []
    if leg["side"] != rec["scout"].get("side"):
        extra.append(wa._pr(2, "not_gradable", "Grader grades the other side of this line."))
    if not all((o.get(s) or {}).get("offered") for s in ("over", "under")):
        extra.append(wa._pr(1, "side", f"{o.get('platform_label') or leg['book']} offers one side only on this line now."))
    if not scored(rec, res["_every"]):
        extra.append(wa._pr(2, "not_gradable", res["_every"]["why"] or UNMATCHED))
    return dict(res, ok=res["ok"] and not extra, problems=res["problems"] + extra)


NO_LETTER = "The board no longer shows a B or better with a stake on this line."
NOT_NOW = "This line cannot go on a generated slip right now."


def board_pick(srv, leg, snap, feeds, now):
    """gen-2: the final check of a leg the generator took from the board's letters in a released sport. None = the line is a pick by the
    sport's own live letter (or is not on the board): the sport's own automated check decides, as before. The base is the check a member's own
    add gets; on top of it the leg has to be what the board shows this moment and what the pool may hold (gen_sports.board_row)."""
    import gen_sports
    import slip_quality as sq
    wa, sport, book, rid = _wa(), leg["sport"], leg["book"], leg["row_id"]
    if sport == "cs2":
        snap = snap or wa.snapshot(srv)
    else:
        snap = wa._sport_snap(srv, sport)
    x = ((snap or {}).get("index") or {}).get((book, rid))
    raw = gen_sports.raw_of(sport, x) if x is not None else None
    if x is None:
        if sport not in gen_sports.LISTED or not str(rid).startswith("i-"):
            return None
        got = _find(srv, sport, book, rid)                    # a line only the app's newest list has
        if not got:
            return check(srv, leg, now)
        raw = got["rec"]
    if (raw and raw.get("price_ladder_only")) or sq.source_exclusion(raw, x, letters=True):
        return {"ok": False, "problems": [wa._pr(2, "not_gradable", NOT_NOW)], "current": None}
    snap = dict(snap or {})
    if not gen_sports.needs_board(sport, raw, now):
        # A previously eligible leg can have a changed payout without
        # moving its line or losing its letter. Check the same offer again.
        import offer_sizing
        if sq.priced(letters=True):
            current = grade_every.member_row(sport, raw)
            s = (offer_sizing.for_selection(current, raw) or {}).get("scout") or {}
            if s.get("sizing") and s.get("no_stake"):
                return {"ok": False, "problems": [wa._pr(2, "not_gradable", s.get("stake_reason") or NOT_NOW)], "current": None}
        return None
    if grade_every.mark(sport) is None:                       # after a restart: this sport's board has not been graded yet
        _warm(srv, sport, snap)
    if sport in ESPORTS:
        res = esport(srv, leg, wa._own_check(srv, leg, snap, feeds, now))
    else:
        res = check(srv, leg, now, generated=True) or wa._own_check(srv, leg, snap, feeds, now)
    if not isinstance(res.get("current"), dict):
        return res
    seen, side, problems = grade_every.member_row(sport, raw), leg["side"], list(res["problems"])
    rec, _why = gen_sports.board_row(sport, x, raw, snap)
    codes = {p["code"] for p in problems}
    if (seen.get("scout") or {}).get("std"):
        problems.append(wa._pr(1, "side", "This is no longer the standard line for the prop."))
    elif not gen_sports.letter_ok(gen_sports.checked_layer(seen, x), letters=True):
        problems.append(wa._pr(2, "not_gradable", NO_LETTER))
    elif side != seen["scout"]["side"]:
        problems.append(wa._pr(2, "not_gradable", "Grader grades the other side of this line."))
    else:
        view = shown(seen, side)
        if "display_mismatch" not in codes and _changed(leg, view):
            problems.append(wa._pr(2, "display_mismatch", _now_text(view, side), swap=True))
        if res["current"].get("no_result"):
            problems.append(wa._pr(2, "not_gradable", res["current"]["no_result"]))
        elif rec is None or sq.exclusion(rec, now, None, True, letters=True) not in (None, "started"):
            problems.append(wa._pr(2, "not_gradable", NOT_NOW))
        res = dict(res, current=dict(res["current"], shown=view))
    return dict(res, ok=not problems, problems=problems)


def _answer(rec, leg, got, view, problems):
    sport, side = rec["sport"], leg["side"]
    sc, o, ev, pl, m = rec["scout"], rec["offer"], rec["event"], rec["player"], rec["market"]
    settle = settle_of(rec, got, side)
    team, name, event = pl.get("team") or "", pl.get("name") or "", ev["id"]
    if sport in ("soccer", "tennis"):
        import workspace_expansion as we
        team, name = we.slip_team(rec), we.rule_name(pl)
    return {"ok": not problems, "problems": problems,
            "current": {"row_id": o["offer_id"], "line": o["line"], "rev": o["revision"], "read_rev": sc.get("read_rev"), "scout_side": sc.get("side"),
                        "p_side": view["p"], "forecast_id": settle["forecast_id"], "forecast_at": sc.get("forecast_at"),
                        "model_version": sc.get("model_version"), "start_utc": ev.get("start_utc"), "lock_utc": ev.get("lock_utc") or ev.get("start_utc"),
                        "shown": view, **({} if settle["kind"] else {"no_result": settle["why"]})},
            "_x": rec, "_every": settle, "_open": links(rec, got, side),
            "_ident": {"nick": pl["key"], "prop": m["stat"], "scope": m["period"], "match_slug": event, "match_key": event, "platform": o["platform"],
                       "line": o["line"], "side": side},
            "_rule": {"sport": sport, "book": o["platform"], "team": f"{sport}:{team}" if team else "", "nick": name, "side": side,
                      "event": event if sport in ("nba", "nfl") else f"{sport}|{event}"},
            "_ev": {"name": name, "sport": sport, "match": event, "line": o["line"], "multiplier": (o.get(side) or {}).get("payout"),
                    "on_side": side == sc.get("side"), "p": None if _personal_only(rec) else view["p"],
                    "tag": sc.get("model_version"), "prop": m["stat"], "scope": m["period"],
                    "line_type": m.get("line_type") or "standard"}}


def links(rec, got, side):
    """{"pp": the PrizePicks builder's pick, "ud": Underdog's link to this market}. Only ids the feed gave with this very line."""
    import workspace_sports as ws
    o, x, sport = rec["offer"], got["x"], rec["sport"]
    if got["listing"]:
        pp = o["platform"] == "prizepicks" and got["key"]
        return {"ud": None, "pp": {"book": "prizepicks", "projection_id": str(got["key"]), "side": side, "line": o["line"], "odds_type": "standard"} if pp else None}
    mod = ws if sport in ("nba", "nfl") else _wa()._adapter(sport)
    return {"ud": mod.entry_link(x, side), "pp": mod.entry_projection(x, side)}


# ------------------------------------------------------------------------------------------------------------------- where its result comes from
def settle_of(rec, got, side):
    """{"kind", "ref", "key", "forecast_id", "why"}: kind None = no result can be read for this line, why says so."""
    sport, x, o, m = rec["sport"], got["x"], rec["offer"], rec["market"]
    line, app = o["line"], o["platform"]

    def none(why):
        return {"kind": None, "ref": None, "forecast_id": fid or NO_ID, "why": why,
                "key": f"every|none|{sport}|{app}|{o['offer_id']}|{side}|{line}"}

    def box(event, player):
        ref = {"kind": BOX, "sport": sport, "platform": app, "event": event, "player": player, "stat": m["stat"], "scope": m["period"],
               "side": side, "line": line, "row_id": o["offer_id"]}
        return {"kind": BOX, "ref": ref, "forecast_id": fid or NO_ID, "why": None, "key": box_key(ref)}
    fid = None
    if rec.get("price_ladder_only"):
        return none(NO_RULE)
    if sport in ("nba", "nfl"):
        fid = (x or {}).get("fid")
        if not offer_stats.contract(sport, app, m["stat"], m["period"], m.get("stat_label"), rec["player"].get("role")):
            return none(NO_RULE)
        if x is not None and x.get("g"):
            import workspace_sports as ws
            oid = ws.offer_id(x["r"], x["p"])
            return {"kind": "offer", "forecast_id": fid or NO_ID, "why": None, "key": f"{sport}|{x['p']}|{oid}|{side}|{x['l']}",
                    "ref": {"league": sport, "platform": x["p"], "offer_id": oid, "side": side, "line": x["l"], "team": x["team"],
                            "multiplier": (o.get(side) or {}).get("payout")}}
        if ":combo:" in str(rec["event"]["id"]) or " + " in str(rec["player"].get("name")):
            return none(PAIR)
        event, player = str(rec["event"]["id"]), str(rec["player"].get("id"))
        # the card's own game log is the proof that this stat and period can be read from a box score
        if (_league_ids(sport, event, player) and _STAT.fullmatch(m["stat"]) and (rec.get("history") or {}).get("l10")):
            return box(event, player)
        return none(UNMATCHED)
    if sport in ("soccer", "tennis"):
        import workspace_expansion as we
        f = (x or {}).get("forecast") or {}
        fid = f.get("id")
        if not fid or (f.get("line") is not None and f["line"] != line):
            return none(UNMATCHED)
        proof = we.result_evidence(f, x.get("offer"), rec)
        if sport == "soccer" and f.get("history_scope") in we.UNSETTLED_SOCCER_SCOPES:
            return none(SOCCER_HALF)
        if (we.expansion_results.required(f) or f.get("component_model") in we._unsettled_components()) and not proof:
            return none(SOCCER_HALF if f.get("component_model") == "first_half_goals" else UNMATCHED)
        if f.get("settlement_scope") == "regulation_plus_extra_time":
            return none(EXTRA_TIME)
        return {"kind": "forecast", "forecast_id": fid, "why": None, "key": f"{sport}|{fid}|{side}|{line}",
                "ref": {"sport": sport, "forecast_id": fid, "platform": app, "offer_id": x["offer"]["offer_id"], "side": side, "line": line,
                        **({"result_evidence": proof} if proof else {})}}
    row = (x or {}).get("row") or {}
    fid = (row.get("forecast") or {}).get("id")
    if sport in ("cfb", "cbb", "wnba", "mlb", "nhl") and not fid:
        from offer_contracts import physical_results
        if not physical_results.allowed(sport,app,m["stat"],m["period"]):
            return none(UNMATCHED)
    if sport in ("cfb", "cbb", "wnba", "mlb"):
        from offer_contracts import pp_final, cfb_pairs
        if m["stat"] in pp_final.ALL and (fid or not pp_final.matches(row, rec)):
            return none(UNMATCHED)
        if sport == "cfb" and m["stat"] in cfb_pairs.LABELS:
            targets = cfb_pairs.bound(row, rec)
            if fid or not targets:
                return none(UNMATCHED)
            out = box(*targets)
            out["ref"]["start"] = row["offer"]["start"]
            out["key"] = box_key(out["ref"])
            return out
    if sport == "nhl":
        from offer_contracts import nhl_market
        if nhl_market.precise(app, m["stat"], m["period"]) and (fid or not nhl_market.matches(row, rec)):
            return none(UNMATCHED)
    if fid:
        return {"kind": "forecast", "forecast_id": fid, "why": None, "key": f"{sport}|{fid}|{side}|{line}",
                "ref": {"sport": sport, "forecast_id": fid, "platform": app, "offer_id": str(row["offer"]["offer_id"]), "side": side, "line": line}}
    log = row.get("research_log") or {}
    if any(m["stat"] in v for (s, a), v in STARTERS.items() if s == sport and a in (None, app)):
        return none(STARTER)
    if (sport in BOX_SPORTS and (log.get("stat"), log.get("scope")) == (m["stat"], m["period"]) and log.get("games")
            and not any(log.get(k) for k in ("participants", "schedule_difference", "prior_only", "late_roster_at"))
            and _SOURCE_ID.match(str(log.get("event_id"))) and _SOURCE_ID.match(str(log.get("player_id")))
            and str(log["event_id"]).startswith(sport + ":") and str(log["player_id"]).startswith(sport + ":") and _STAT.match(m["stat"])):
        out = box(log["event_id"], log["player_id"])
        out["ref"]["start"] = row["offer"]["start"]
        return out
    return none(UNMATCHED)


def scored(rec, settle):
    """gen-1: Grader can say how this line ends. A result source alone is not enough: sports/new_sports/settle.py keeps a pick open for ever
    where the app publishes no rule for it - pitchers and PrizePicks goalies who may not start, and on PrizePicks the esports whose series
    can run past the maps of the line. The generator leaves those out; a member can still track one."""
    if not settle or not settle["kind"]:
        return False
    sport, app = rec["sport"], rec["offer"]["platform"]
    if any(rec["market"]["stat"] in v for (s, a), v in STARTERS.items() if s == sport and a in (None, app)):
        return False
    return not (sport in OPEN_ENDED and app == "prizepicks")


def _league_ids(sport, event, player):
    if not isinstance(event, str) or not isinstance(player, str):
        return False
    e, p = _LEAGUE_EVENT.fullmatch(event), _LEAGUE_PLAYER.fullmatch(player)
    return bool(e and p and e[1] == p[1] == sport)


def _valid_box(ref):
    sport = ref.get("sport")
    if sport in ("cfb", "cbb", "wnba", "mlb", "nhl"):
        from offer_contracts import pp_final, cfb_pairs, physical_results
        if not physical_results.allowed(sport,ref.get("platform"),ref.get("stat"),ref.get("scope")):
            return False
        if isinstance(ref.get("stat"), str) and ref["stat"] in pp_final.ALL:
            return pp_final.result_key(sport, ref.get("platform"), ref.get("event"), ref.get("player"),
                                       ref["stat"], ref.get("scope"))
        if str(ref.get("stat")) in cfb_pairs.LABELS or str(ref.get("player")).startswith("cfb:espn-pair:"):
            return bool(sport == "cfb" and ref.get("start") and cfb_pairs.result_key(ref.get("platform"), ref.get("event"), ref.get("player"),
                                                                  ref.get("stat"),ref.get("scope")))
        if not all(str(ref.get(k)).startswith(sport+":") and _SOURCE_ID.fullmatch(str(ref[k])) for k in ("event","player")):
            return False
    if sport == "nhl":
        from offer_contracts import nhl_market
        if nhl_market.precise(ref.get("platform"), ref.get("stat"), ref.get("scope")):
            return nhl_market.result_key(ref.get("platform"), ref.get("event"), ref.get("player"),
                                         ref.get("stat"), ref.get("scope"))
    if sport in ("lol", "dota"):
        return ud_esports.valid(ref, sport)
    if sport not in ("nba", "nfl"):
        return True
    return (
        _league_ids(sport, ref.get("event"), ref.get("player"))
        and ref.get("platform") in ("prizepicks", "underdog")
        and isinstance(ref.get("stat"), str) and isinstance(ref.get("scope"), str)
        and offer_stats.can_settle(sport, ref["platform"], ref["stat"], ref["scope"])
    )


def box_key(ref):
    key = "every|" + "|".join(str(ref[k]) for k in ("sport", "platform", "event", "player", "stat", "scope", "side", "line"))
    if ref["sport"] == "cfb" and str(ref.get("player")).startswith("cfb:espn-pair:"):
        key += "|" + hashlib.sha256(json.dumps([ref.get("row_id"),ref.get("start")]).encode()).hexdigest()[:24]
    if ref["sport"] in ("lol", "dota"):
        terms = [ref.get(k) for k in ("row_id", "revision", "offer_event", "offer_player", "start_utc",
                                      "graded_by", "posted", "team", "best_of")]
        key += "|" + hashlib.sha256(json.dumps(terms).encode()).hexdigest()[:24]
    return key


def same_box(receipt, watch):
    """workspace_rechecks.same_leg for a box reference: every field of the receipt it settles, and the key they make."""
    ref = watch["ref"]
    try:
        return (ref["kind"] == BOX and _valid_box(ref) and ref["sport"] == receipt["sport"] and ref["platform"] == receipt["platform"] and ref["side"] == receipt["side"]
                and type(ref["line"]) in (int, float) and ref["line"] == receipt["line"] and ref["row_id"] == receipt["row_id"]
                and box_key(ref) == watch["settle_key"] == receipt["settle_key"])
    except (KeyError, TypeError):
        return False


# ------------------------------------------------------------------------------------------------------------------- the receipt
def receipt_fields(rec, leg, res, e):
    sc, o, ev, pl, m, side = rec["scout"], rec["offer"], rec["event"], rec["player"], rec["market"], leg["side"]
    s, now = res["_every"], res["current"]["shown"]
    own = sc.get("model_version") if sc.get("model_version") != grade_every.VERSION else None
    layer = bool(sc.get("ap"))                                # False: the model's own letter, only its stake is this layer's
    return {"sport": rec["sport"], "row_id": o["offer_id"], "offer_rev": o["revision"], "side": side, "line": o["line"],
            "line_type": m.get("line_type") or "standard", "pick_id": None, "forecast_id": s["forecast_id"], "match_slug": ev["id"], "match_id": ev["id"],
            "match_key": ev["id"], "nick": pl["key"], "prop": m["stat"], "scope": m["period"], "start_utc": ev.get("lock_utc") or ev.get("start_utc"),
            "model_version": grade_every.VERSION if layer else own, "settle_key": s["key"], "settle_ref": s["ref"],
            "payload": {"player": pl.get("name"), "team": pl.get("team"), "opponent": pl.get("opponent"), "matchup": ev.get("label"),
                        "competition": ev.get("competition_label") or ev.get("competition"), "stat_label": m.get("stat_label"),
                        "period_label": m.get("period_label"), "platform_label": o.get("platform_label"), "scout_side": sc.get("side"),
                        "on_side": side == sc.get("side"), "displayed_p": now["p"], "grade": now["grade"], "units": now["units"], "units_model": 0.0,
                        "stake_reason": now["stake_reason"], "research": True, "hold": None, "projection": sc.get("projection"),
                        "forecast_p": None if layer else now["p"], "forecast_at": sc.get("forecast_at"), "forecast_grade": None if layer else now["grade"],
                        "forecast_units": 0.0, "l10": (rec.get("history") or {}).get("l10"), "feed_at": o.get("seen_at"),
                        "rules_version": e.get("rules_version"), "entry_type": e.get("entry_type"), "every": mark_of(sc, s, own)}}


def mark_of(sc, settle=None, own=None):
    """payload.every: which layer the shown grade and stake came from, so these results can be told apart later."""
    out = {"version": grade_every.VERSION, "mark": grade_every.MARK, "how": sc.get("ap") or "own"}
    if sc.get("no_stake") in grade_every.RESEARCH_ONLY_REASONS:
        out["no_stake"] = sc["no_stake"]
    if own:
        out["model"] = own
    if settle is not None:
        out["settles"] = bool(settle["kind"])
        if settle["why"]:
            out["why"] = settle["why"]
    return out


# ------------------------------------------------------------------------------------------------------------------- CS2, LoL, Dota 2
_OURS = ("display_mismatch", "chance_withheld", "not_gradable", "side")     # what the sport's check says about its own chance or side
NO_PICK = ("no_forecast", "forecast_mismatch")


def esport(srv, leg, res):
    """The sport's own answer with the board's grade, chance and stake on a line this layer graded. Every fact it found stays (moved,
    started, stale, a forecast still being saved). Without a saved forecast only an exact pregame fantasy source can give a result."""
    sport, side, x = leg["sport"], leg["side"], res.get("_x")
    if not on() or x is None or not isinstance(res.get("current"), dict):
        return res
    wa = _wa()
    if sport == "cs2":
        rec, snap, fid = wa.record_of(x), wa.snapshot(srv), (res.get("_fc") or {}).get("id")
    else:
        snap = wa._adapter(sport).snapshot(srv) if sport == "lol" else wa._adapter(sport).snapshot(srv, sport)
        rec = json.loads(x["rec"]) if sport == "lol" else x["rec"]
        fid = x["fid"] if sport == "lol" else (x.get("est") or {}).get("forecast_id")
    rec = member_record(srv, sport, rec, snap, personal=True)
    if rec is None:
        return res
    view, layer = shown(rec, side), bool(rec["scout"].get("ap"))
    if sport == "dota" and not layer and rec["scout"].get("ga"):                         # gen-2: a letter the sport opened without a stake of its own (its row says slip_ok False)
        import gen_sports
        layer = gen_sports.board_on()
    if not layer:                                             # the model's own letter: its own check stands, the slip prints the stake too
        return dict(res, current=dict(res["current"], shown=view), _shown=rec)
    why = NO_LOG
    if sport == "cs2" and any(p["code"] in NO_PICK for p in res["problems"]):
        fid = None
    if sport == "dota" and fid and not wa._adapter("dota").settleable(x["rec"], x["est"]):
        fid, why = None, NO_RULE                              # its result could never be decided: said now, not pending for ever
    problems = [p for p in res["problems"] if p["code"] not in _OURS + NO_PICK]
    if not (rec["offer"].get(side) or {}).get("offered"):
        problems.append(wa._pr(1, "side", f"{wa.SIDE_WORD[side]} is not offered on {rec['offer'].get('platform_label')}."))
    if view["p"] is None or _changed(leg, view):
        problems.append(wa._pr(2, "display_mismatch", _now_text(view, side), swap=True))
    o = rec["offer"]
    settle = {"kind": "forecast" if fid else None, "ref": None, "forecast_id": fid or NO_ID, "why": None if fid else why,
              "key": f"every|none|{sport}|{o['platform']}|{o['offer_id']}|{side}|{o['line']}"}
    source = x.get("fantasy_result")
    if (not fid and sport in ("dota", "lol") and sport == rec.get("sport")
            and leg["book"] == o["platform"] and leg["row_id"] == o["offer_id"] and ud_esports.binds(rec, source)):
        ref = dict(source, side=side)
        settle = dict(kind=BOX, ref=ref, forecast_id=NO_ID, why=None, key=box_key(ref))
    now = dict(res["current"], shown=view, scout_side=view["side"], p_side=view["p"], **({} if settle["kind"] else {"no_result": why}))
    ev = dict(res["_ev"], on_side=side == view["side"], p=None if sport == "cs2" or _personal_only(rec) else view["p"])
    return dict(res, ok=not problems, problems=problems, current=now, _ev=ev, _shown=rec, _settle=settle)


def esport_fields(own, leg, res, e):
    """The receipt of such a leg: own() makes the sport's own fields (its result reference is the sport's), the shown numbers and the
    layer's mark are written over them. Lines without a forecast keep a verified box source or an explicit reason."""
    rec, s = res["_shown"], res.get("_settle")
    if s is not None and (not s["kind"] or s["kind"] == BOX):
        # the store wants a pick number on every CS2 receipt; NO_LOG_PICK is no pick's number, so nothing is ever read for it
        return dict(receipt_fields(rec, leg, dict(res, _every=s), e), **({"pick_id": NO_LOG_PICK} if rec["sport"] == "cs2" else {}))
    f, sc, now = own(), rec["scout"], res["current"]["shown"]
    layer, was = bool(sc.get("ap")), f["payload"]
    extra = {"every": mark_of(sc, None, f.get("model_version"))}
    if layer:
        extra.update(grade=now["grade"], units=now["units"], units_model=0.0, stake_reason=now["stake_reason"], displayed_p=now["p"],
                     scout_side=now["side"], on_side=leg["side"] == now["side"], projection=now["projection"], forecast_units=0.0)
    return dict(f, payload=dict(was, **extra), **({"model_version": grade_every.VERSION} if layer else {}))


# ------------------------------------------------------------------------------------------------------------------- results
def leg_result(value, side, line):
    if value == line:
        return "push"
    return "hit" if (value > line if side == "over" else value < line) else "miss"


def settle(srv, sport, rows, now=None):
    """{settle_key: result} of due box picks: the player's number in that game's final box score, against the pick's own line and side.
    Not final, not in the box or not readable = no answer, the pick stays as it is. A read that fails raises."""
    import workspace_sports as ws
    ts, due = (time.time() if now is None else now), {}
    for w in rows:
        ref, start = w.get("ref") or {}, _wa()._ts(w.get("start_utc"))
        if (ref.get("kind") == BOX and ref.get("sport") == sport and start is not None and start.timestamp() + WAIT_S <= ts
                and _valid_box(ref) and ref.get("side") in ("over", "under")
                and type(ref.get("line")) in (int, float) and math.isfinite(ref["line"])
                and w.get("settle_key") == box_key(ref)):
            item = [ref["platform"], ref["event"], ref["player"], ref["stat"], ref["scope"], ref.get("start") or w["start_utc"]]
            due.setdefault(json.dumps(item), []).append(w)
    out, keys = {}, sorted(due)                               # one game's picks travel together
    if len(keys) > ITEMS * CALLS:                             # games that never finish must not keep the others from being asked
        at = int(ts // 300) * ITEMS * CALLS % len(keys)
        keys = keys[at:] + keys[:at]
    for i in range(0, min(len(keys), ITEMS * CALLS), ITEMS):
        part = keys[i:i + ITEMS]
        doc, _ = ws.call(srv, "/api/sports/results/values", {"sport": sport, "items": "[" + ",".join(part) + "]"})
        got = doc.get("values") or []
        if doc.get("sport") != sport or len(got) != len(part):
            raise ws.Down("results answer does not match its question")
        for k, a in zip(part, got):
            state, value = (a or {}).get("status"), (a or {}).get("value")
            if state != "void" and (state != "final" or type(value) not in (int, float) or not math.isfinite(value)):
                continue
            if (sport in ("nba", "nfl") and due[k][0]["ref"]["stat"] in offer_stats.EXACT
                    and a.get("source") != json.loads(k)[:5]):
                continue
            # Older services did not echo ordinary boxes. Never consume a
            # present but mismatched identity, even for a legacy market.
            if sport in ("cfb", "cbb", "wnba", "mlb", "nhl") and "source" in a and a["source"] != json.loads(k):
                continue
            if sport == "nhl":
                from offer_contracts import nhl_market
                item = json.loads(k)
                if nhl_market.precise(item[0], item[3], item[4]) and a.get("source") != item:
                    continue
            if sport in ("cfb", "cbb", "wnba", "mlb"):
                from offer_contracts import pp_final, cfb_pairs
                item = json.loads(k)
                if (item[3] in pp_final.ALL or sport == "cfb" and item[3] in cfb_pairs.LABELS) and a.get("source") != item:
                    continue
            for w in due[k]:
                res = "void" if state == "void" else leg_result(value, w["ref"]["side"], w["ref"]["line"])
                actual = None if state == "void" else value
                out[w["settle_key"]] = {"result": res, "actual": actual, "source": "box score", "settled_at": a.get("at"), "final": True,
                                        "mark": ws._hash("box", res, actual)}
    return out


def reader(sport, read, srv_of):
    """One sport's settler with the box picks answered here and every other reference by the sport's own reader, unchanged. One
    side failing never costs the other its results."""
    def both(rows):
        box = [w for w in rows if (w.get("ref") or {}).get("kind") == BOX]
        rest = [w for w in rows if (w.get("ref") or {}).get("kind") != BOX] if box else rows
        out, err = {}, None
        if rest or not box:
            try:
                out.update(read(rest) or {})
            except Exception as e:
                err = e
        if box and srv_of():
            try:
                out.update(settle(srv_of(), sport, box))
            except Exception as e:
                err = err or e
        if err is not None and not out:
            raise err
        return out
    if hasattr(read, "page"):
        both.page = read.page
    return both
