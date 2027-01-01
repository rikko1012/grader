"""cs2-personal-1231: a CS2 pick whose letter is shown at 0U can go on a member's own slip, at 0U.

CS2 kills letters are held from stakes by sel-1 (letter_containment) and shown by ga-1. A row that had a model stake before that hold
carries exposure_hold and slip_ok False, so the page offers no Add. This is a separate, explicit way in for the clean ones. It changes no
hold: exposure_hold, slip_ok, no_stake, grade, chance and stake stay as they are, so Auto-build, posts and alerts still leave the row out.

The board marks a row that qualifies (rec["personal_0u"]). The mark only draws the button. gate() proves every reason again, from the
server's own newest copy, each time a slip is checked or saved. While the switch is on, a row under any other hold is refused there too.

An accepted pick is worth 0U: no expected value, no slip header, no link into the app.
Off switch: SCOUT_CS2_PERSONAL_0U_1231=0 (no mark, no gate: as before)."""
import functools
import os
import time

import letter_containment as lc
import units_all

SWITCH = "SCOUT_CS2_PERSONAL_0U_1231"
MARK = "personal_0u"
# server._cap_same_result writes this only when the row had no reason of its own. Any other text is another hold.
ONLY_HELD = "This pick is held on the current board."
NOT_NOW = "This pick cannot go on a slip right now."
UPDATING = "Grader is updating this line. Check it again."
NO_EV = "A pick for your own slip has no expected value."
NO_LINK = "A pick for your own slip has no app link here."
_FLAGS = ("no_stake", "hold", "chance_withheld", "letter_held", "unavailable", "side_unavailable", "shadow", "hltv_retry", "ga")
UNKNOWN = "unknown"                                         # exposed(): the ten-player count of this match is not whole
_FROM_GRADE = ("nick", "player_id", "team_name", "opp_name", "match_slug", "settle_slug", "match_start")


def on():
    return os.environ.get(SWITCH, "1").strip().lower() not in ("0", "off", "false", "no")


def exposed(srv, rows, only=None):
    """{match: "More" / "Less" / UNKNOWN} of the matches of one app where a kills pick rests on a common lean. The one rule for the mark,
    the card and the check. rows: that app's board rows. only: read this one match alone.

    "More" / "Less": all ten players lean that way (common_exposure, the board's own rule). Read again here: a kills row held by sel-1 never
    gets that text from the board step, which stops at the first hold it finds.
    UNKNOWN: every player that is counted leans one way, and the count is not whole - another player of the match is known from the board,
    the app's own list or the newest grades and is not in it (his line moved, he is graded again, his side is gone, he is benched, no team).
    A match that never lists ten players is not refused for that: nobody is left out there."""
    from cs2_match_context import common_exposure
    matches = {}
    for x in rows:
        event = _event(x)
        if not event or only not in (None, event):
            continue
        m = matches.setdefault(event, {"rows": [], "leans": {}, "names": set(), "ties": set(), "left": False, "listed": False})
        m["rows"].append(x)
        m["ties"] |= _ties(x, whole=True)
        if _counted(srv, x):
            m["leans"].setdefault(str(x.get("player_id") or x.get("nick")).strip().casefold(), set()).add(x["side"])
            m["names"] |= _names(x)
    out, open_, ties = {}, [], {}
    for event, m in matches.items():
        risk = common_exposure(m["rows"], srv.SIDE_NOT_OFFERED)
        if risk:
            out[event] = next(iter(risk.values()))
        elif len(set().union(*m["leans"].values())) < 2:        # one way, or nobody counted at all
            open_.append(event)
            for t in m["ties"]:
                ties.setdefault(t, []).append(event)
    if not open_:
        return out
    known = _known(srv, rows)
    for x in known or ():
        for event in {e for t in _ties(x) for e in ties.get(t, ())}:
            m = matches[event]
            m["left"] = m["left"] or not _names(x) & m["names"]
            m["listed"] = m["listed"] or x.get("prop") == "kills" and (x.get("scope") or "12") == "12"
    for event in open_:
        m = matches[event]
        if known is None or len(m["leans"]) >= 10 or (m["left"] if m["leans"] else m["listed"]):
            out[event] = UNKNOWN
    return out


def _event(x):
    return str(x.get("match_id") or x.get("match_slug") or "")


def _counted(srv, x):
    """common_exposure counts this row (the same test, row by row), and its newest grade still says what the board copy says."""
    gone = x.get("unavailable") or x.get("available") is False
    if (x.get("prop") != "kills" or x.get("scope") != "12" or (gone and x.get("unavailable") != srv.SIDE_NOT_OFFERED) or x.get("hltv_retry")
            or x.get("shadow") or x.get("state") in ("SCOUT", "UNAVAILABLE") or x.get("side") not in ("More", "Less")
            or x.get("odds_type") in ("goblin", "demon") or x.get("line_type") not in (None, "", "standard")
            or not (x.get("player_id") or x.get("nick")) or not (x.get("team_name") or x.get("team"))):
        return False
    return not (_live(srv, x) or {}).get("role_benched") and not _changed(srv, x)


def _live(srv, x):
    got = (getattr(srv, "BOARD", None) or {}).get(x.get("id"))
    return got if isinstance(got, dict) else None


def _known(srv, rows):
    """Every row that tells of a player on this app: the board, the app's own list (with what its newest grade adds) and the newest grades of
    lines that are in neither. None: the app's list cannot be read, so nobody can say who is missing."""
    book = _book_of(rows)
    try:
        listed = (srv.prizepicks if book == "prizepicks" else srv.underdog).board().get("rows")
    except Exception:
        listed = None
    if not listed:
        return None
    out, seen = list(rows), {x.get("id") for x in rows}
    for r in listed:
        if r.get("id") not in seen:
            seen.add(r.get("id"))
            live = _live(srv, r)
            out.append(dict(r, **{k: live.get(k) for k in _FROM_GRADE}) if live else r)
    for rid, live in list((getattr(srv, "BOARD", None) or {}).items()):
        if rid not in seen and isinstance(live, dict) and (live.get("book") or ("prizepicks" if str(rid).startswith("pp:") else "underdog")) == book:
            out.append(live)
    return out


def _book_of(rows):
    return next((x.get("book") for x in rows if x.get("book")), "underdog")


def _word(v):
    return str(v or "").strip().casefold()


def _names(x):
    """Every way this row names its player: two rows are one player when they share one."""
    return {(k, _word(x.get(f))) for k, f in (("id", "player_id"), ("app", "ud_player_id"), ("name", "nick"), ("name", "player")) if _word(x.get(f))}


@functools.lru_cache(maxsize=4096)
def _at(text):
    from slip_builder import _ts
    t = _ts(text)
    return t and t.timestamp()


def _ties(x, whole=False):
    """What ties a row to its match: a match id or slug, the app's own match id, or a team (or the app's match title) at that start. A row
    with no start at all is tied by its team alone. whole: every tie, for the match itself."""
    out = {("match", _word(x.get(k))) for k in ("match_id", "match_slug", "settle_slug") if _word(x.get(k))}
    if _word(x.get("ud_match_id")):
        out.add(("app", _word(x["ud_match_id"])))
    starts = {_at(str(x[k])) for k in ("start", "match_start") if x.get(k)} - {None}
    teams = {_word(x.get(k)) for k in ("team", "team_name", "opponent", "opp_name", "matchup")} - {""}
    out |= {(t, s) for t in teams for s in starts}
    if whole or not starts:
        out |= {(t, None) for t in teams}
    return out


def why(srv, x, risks, now):
    """The first reason this board row may not go on a personal slip, or None. Anything missing is a reason. risks: exposed()."""
    import self_audit
    import workspace_api as api
    from cs2_match_context import exposure_key
    from slip_builder import lock_time
    side, full, book = api._side(x), x.get("units_full"), api._book(x)
    if side is None or x.get("state") in (None, "SCOUT", "UNAVAILABLE", "HELD") or x.get("p") is None:
        return "no_side"
    if not lc.contained("cs2", x.get("prop")) or not api._sel_opened(x):
        return "letter_held"                                # held by more than sel-1 (or by something else than a letter)
    if x.get("exposure_hold") != ONLY_HELD or x.get("cap_n"):
        return "other_hold"
    if any(x.get(k) for k in _FLAGS) or x.get("available") is False:
        return "unavailable"
    if api._role_held(x):
        return "role"
    if not units_all.positive(full) or not units_all.approved(dict(x, units=full, units_model=full)):
        return "not_approved"
    if not all(api._offered(x, k) for k in ("over", "under")):
        return "side"
    if api.line_type_of(x) != "standard" or x.get("alt") or x.get("odds_type") not in (None, "", "standard"):
        return "line_type"
    try:
        if float(x["graded_line"]) != float(x["line"]):
            return "moved"
    except (KeyError, TypeError, ValueError):
        return "moved"
    status = x.get("dstat")
    if not isinstance(status, (list, tuple)) or not status or status[0] != "ok":
        return "unconfirmed"                                # roster not confirmed, stand-in, long break, small sample
    live = _live(srv, x)
    if live is None or live.get("role_benched"):
        return "benched"
    lock = lock_time(x)
    if lock is None or lock.timestamp() <= now:
        return "started"
    if self_audit.held_key("cs2", book, x.get("id")):
        return "audit"
    if exposure_key(x) is None or not (x.get("player_id") or x.get("nick")) or not (x.get("team_name") or x.get("team")):
        return "exposure_unknown"
    lean = risks.get(_event(x))
    return None if lean is None else "exposure_unknown" if lean == UNKNOWN else "exposure"


def own(rec):
    """The mark, and the stake sentence of any other 0U letter: the row is not held from the member any more. The board row keeps its own."""
    rec[MARK] = True
    rec["scout"]["stake_reason"] = lc.GA_STAKE_TEXT
    return rec


def mark(srv, pairs):
    """The board build: rec["personal_0u"] = True on each row that qualifies. pairs = [(record, board row)]. The keys of those rows."""
    held = [(rec, x) for rec, x in pairs if x.get("exposure_hold") == ONLY_HELD] if on() else []
    risks, now, out = {}, time.time(), set()
    for rec, x in held:
        book = rec["offer"]["platform"]
        if book not in risks:
            risks[book] = exposed(srv, [y for r, y in pairs if r["offer"]["platform"] == book])
        if why(srv, x, risks[book], now) is None:
            own(rec)
            out.add((book, str(x.get("id"))))
    return frozenset(out)


def kept(rec, board, key):
    """The mark the published board gave this row, on a record made from it again (a kept card is compared with its row by it)."""
    if key in (board.get("personal") or ()):
        own(rec)
    return rec


def card(srv, rec, x, snap):
    """The same mark on one card, from the same board."""
    if on() and x.get("exposure_hold") == ONLY_HELD and why(srv, x, exposed(srv, _rows(snap, x), _event(x)), time.time()) is None:
        own(rec)
    return rec


def _rows(snap, x):
    import workspace_api as api
    book = api._book(x)
    return [y for (b, _), y in list(snap["index"].items()) if b == book]


def _text(reason, lean):
    """lean: the side the ten players lean to. It is not always this pick's own (a Map 1 pick on the other side)."""
    if reason == "exposure":
        word = "Over" if lean == "More" else "Under"
        return f"All 10 players in this match lean {word} on kills for Maps 1-2, so this pick cannot go on a slip."
    return NOT_NOW


def _changed(srv, x):
    """The newest grade of this line is not the one on the board copy: a hold may have come in between."""
    live = _live(srv, x)
    return live is not None and any(live.get(k) != x.get(k) for k in ("side", "graded_at", "graded_line"))


def _member(x):
    """The row as members read it: another line may be the prop's standard one, or the letter may be gone."""
    import grade_every
    import workspace_api as api
    rec = grade_every.member_row("cs2", api.record_of(x))
    s = rec["scout"]
    ok = (s.get("ga") == lc.GA_MARK and s.get("side") == api._side(x) and s.get("units") == 0 and rec["state"].get("kind") == "ok"
          and not any(s.get(k) for k in ("hold", "std", "letter_held", "chance_withheld"))
          and (s.get("offer_fact") or {}).get("actionable") is not False)
    return rec if ok else None


def held(leg, snap):
    """The row of this leg while a board hold is on it, for the automated paths (they never take one)."""
    x = ((snap or {}).get("index") or {}).get((leg["book"], leg["row_id"])) if on() else None
    return bool(x and x.get("exposure_hold"))


def _app_now(srv, x, feeds, now):
    """None while the app's own newest list has this very offer: its id, this line, the standard kind and both sides open. Else the problem.
    The board copy can be a few seconds older. The ordinary check reads the member's own side only, matches the player and the line and not
    the id, and counts a promo as standard. feeds: the lists this request has read already."""
    import workspace_api as api
    for side in ("over", "under"):
        hit = {}
        c = srv.slip_leg_check(api._feed_leg(x, side), feeds, now=now, hit=hit)
        if c and c.get("code") in ("retry", "regrade"):
            return api._pr(2, "personal_updating", UPDATING, retry=True)
        same = [r for r in hit.get("rows") or () if str(r.get("id")) == str(x.get("id"))]
        if c or not same or any(r.get("odds_type") not in (None, "", "standard") for r in same):
            return api._pr(2, "personal_side", NOT_NOW)
    return None


def gate(srv, leg, res, snap, now, feeds):
    """The sport's own answer for a member's own CS2 pick, with the holds of the board on top. A row with no board hold is not touched."""
    if not on() or not isinstance(res.get("current"), dict):
        return res
    import every_track
    import workspace_api as api
    x = snap["index"].get((leg["book"], leg["row_id"]))
    if not ((x or {}).get("exposure_hold") or (res.get("_x") or {}).get("exposure_hold")):
        return res
    if x is None:                                           # the board was built again during this check and the held row has left it
        return dict(res, ok=False, problems=res["problems"] + [api._pr(2, "personal_updating", UPDATING, retry=True)], _ev=dict(res["_ev"], p=None))
    problem, risks = None, exposed(srv, _rows(snap, x), _event(x))
    if _changed(srv, x):
        problem = api._pr(2, "personal_updating", UPDATING, retry=True)
    elif reason := why(srv, x, risks, now.timestamp()):
        problem = api._pr(2, "personal_" + reason, _text(reason, risks.get(_event(x))))
    elif api.offer_rev(x) != leg.get("rev") or api.read_rev(x) != leg.get("read_rev"):
        problem = api._pr(2, "personal_updating", UPDATING, retry=True)
    elif not res["problems"]:                               # refused already: one outage, one sentence, and no list is read twice
        problem = _app_now(srv, x, feeds, now)
    rec = None if problem else _member(x)
    if rec is None:
        problem = problem or api._pr(2, "personal_not_standard", NOT_NOW)
        return dict(res, ok=False, problems=res["problems"] + [problem], _ev=dict(res["_ev"], p=None))
    current = dict(res["current"])
    if leg["side"] == rec["scout"]["side"]:
        current["shown"] = dict(every_track.shown(rec, leg["side"]), units=0.0, stake_reason=lc.GA_STAKE_TEXT)
    return dict(res, current=current, _ev=dict(res["_ev"], p=None), _personal=True)
