"""Show a confirmed Underdog Maps 1–2 offer when only the provisional model knows the player.

Never expose that forecast. Evidence is captured by the normal grader. All
reads below use the in-memory feed or the completed publication.
"""
from datetime import datetime, timezone
import re
import time

BOOK = "underdog"
REASON = "The available match history does not qualify for a grade."
_FIELDS = ("id", "ud_player_id", "ud_match_id", "player", "team", "opponent", "start",
           "prop", "scope", "line", "higher", "lower", "price_higher", "price_lower",
           "over_available", "under_available", "alt")
_INFO = ("nick", "player_id", "team_name", "opp_name", "match_start", "settle_slug", "bo", "event")
FRESH_S = 600


def _time(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("missing time zone")
    return dt.timestamp()


def _terms(r):
    return {key: r.get(key) for key in _FIELDS}


def _results(pb, before):
    # Only the verified HLTV series already used for this stat and scope.
    series = []
    for entry in (pb.get("recent_form") or {}).get("series", ())[:10]:
        values = entry.get("values") or ()
        if (entry.get("source") != "HLTV" or len(values) != 2 or
                any(type(v) is not int or v < 0 for v in values) or sum(values) != entry.get("total")
                or not entry.get("date") or entry["date"] >= before):
            continue
        series.append(dict(date=entry["date"], opponent=entry.get("opponent"),
                           maps=entry.get("maps"), values=values, value=sum(values)))
    return series


def bind(shadow, row, graded, pb):
    """Add only an identity receipt to the private row, never a display grade."""
    try:
        if ((row.get("book") or BOOK) != BOOK or row.get("alt") is not False or row.get("scope") != "12"
                or row.get("prop") not in ("kills", "hs") or pb.get("data_source") != "hltv"
                or not row.get("id") or not row.get("ud_player_id") or not row.get("ud_match_id")
                or not row.get("team") or not row.get("opponent") or not row.get("player")
                or not graded.get("opp_name") or not graded.get("player_id")
                or (pb.get("player") or {}).get("id") != graded["player_id"]
                or (pb["player"].get("nick") or "").casefold() != graded["nick"].casefold()
                or row["player"].casefold() != graded["nick"].casefold()
                or row["team"].casefold() != graded["team_name"].casefold()
                or _time(row["start"]) != _time(graded["match_start"])
                or not re.fullmatch(r"hltv-[1-9][0-9]*", graded.get("settle_slug") or "")):
            return
        before = datetime.fromtimestamp(_time(row["start"]), timezone.utc).date().isoformat()
        shadow["research"] = dict(terms=_terms(row), facts={k: graded.get(k) for k in _INFO},
                                  series=_results(pb, before))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return  # Missing evidence can never interrupt the grader or lift its hold.


def display(rec):
    """Use an allowlist. Reapplying after a general board pass is safe."""
    sc = dict(side=None, grade=None, p_side=None, p_over=None, p_under=None, p_push=None,
              units=0., units_model=0., projection=None, read_rev=None, forecast_at=None, model_version=None,
              no_stake="cs2_history", stake_reason=REASON,
              hold=dict(label="View only", short="No grade", reason=REASON, code="cs2_history"),
              validation=dict(kind="research", label="View only", detail=REASON))
    keep = {k: rec[k] for k in ("sport","key","event","market","offer","player","history") if k in rec}
    out = dict(keep, scout=sc, cs2_research_only=True, research_only=True, view_only=True,
               slip_ok=False, pick_ok=False, manual_track=False, state=dict(kind="held",reason=REASON),
               market_chance=None, parity=None)
    return rec if out == rec else out


def _feed(srv, now):
    # Do not call board(): a stale cache can start a provider refresh.
    feed = dict(getattr(getattr(srv, "__dict__", {}).get(BOOK), "_BOARD", {}) or {})
    at = feed.get("at") or 0
    if (feed.get("error") or feed.get("held") or not 0 <= now-at < FRESH_S
            or (feed.get("tried") or 0) > at):
        return {}
    return feed


def _current(srv, row, now):
    g = srv.BOARD.get(row["id"]) or {}
    info = g.get("research") or {}
    if (g.get("state") != "SHADOW" or g.get("shadow") is not True or g.get("side")
            or g.get("book") != BOOK or g.get("graded_line") != row.get("line")
            or not 0 <= now-g["at"] < srv.BOARD_EVERY + FRESH_S
            or any(info["terms"].get(k) != row.get(k) for k in _FIELDS) or not now < _time(row["start"])
            or not 0 <= now-_time(row["seen_at"]) < FRESH_S
            or not any(row.get(s+"_available") is True for s in ("over","under"))):
        return None
    return info


def cards(srv, doc, index, record_of):
    """Publish only alongside a current graded teammate on this same game.
    Never register a research-only row in a slip, pricing or forecast index.
    """
    now = time.time()
    feed = _feed(srv, now)
    if not feed or not doc or feed["at"] != doc.get("updated") or doc.get("error"):
        return {}
    # Keep only unmatched, already-bound receipts. Do not copy the whole
    # provider or build a second index of the active graded board.
    pending, peers = {}, set()
    board = getattr(srv, "BOARD", {})
    for r in feed.get("rows") or ():
        rid = r.get("id") if isinstance(r, dict) else None
        if not isinstance(rid, str) or (BOOK, rid) in index or not (board.get(rid) or {}).get("research"):
            continue
        if rid in pending:
            pending[rid] = None
            continue
        pending[rid] = None
        try:
            info = _current(srv, r, now)
            if not info:
                continue
            f = info["facts"]
            peer = (r["ud_match_id"],r["start"],r["team"],r["opponent"],
                    f["team_name"],f["opp_name"],f["settle_slug"])
            peers.add(peer)
            pending[rid] = (peer, info, r)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    if not peers:
        return {}
    # Eliminate each needed peer as soon as one real graded quote confirms it.
    for (book, _), x in index.items():
        if not peers:
            break
        if book == BOOK and x.get("side"):
            peers.discard((x.get("ud_match_id"), x.get("start"), x.get("team"), x.get("opponent"),
                           x.get("team_name"), x.get("opp_name"), x.get("settle_slug")))
    found = {}
    for item in pending.values():
        if not item or item[0] in peers:
            continue
        _, info, r = item
        f = info["facts"]
        try:
            x = dict(_terms(r), **{k: f[k] for k in _INFO}, seen_at=r["seen_at"], book=BOOK,
                     lock_at=r["start"], unavailable=REASON)
            rec = display(record_of(x))
            until = min(_time(r["start"]), feed["at"] + FRESH_S, _time(r["seen_at"]) + FRESH_S,
                        board[r["id"]]["at"] + srv.BOARD_EVERY + FRESH_S)
            rec["offer"]["expires_at"] = datetime.fromtimestamp(until, timezone.utc).isoformat()
            values = [s["value"] for s in info["series"]]
            # Use the same three-series minimum for an on-board tally as _board_l10.
            if len(values) >= 3:
                rec["history"].update(l10={"n":len(values), "over":sum(v > r["line"] for v in values),
                    "under":sum(v < r["line"] for v in values), "push":values.count(r["line"])},
                    avg=round(sum(values)/len(values), 1))
            found[BOOK, r["id"]] = (rec, info, feed["at"])
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return found


def card(srv, entry):
    """Short-lived read of factual history. No saved or fallback projection."""
    rec, info, stamp = entry
    now = time.time()
    feed = _feed(srv, now)
    if feed.get("at") != stamp:
        return None
    try:
        matches = (r for r in feed.get("rows") or () if r.get("id") == info["terms"]["id"])
        row = next(matches, None)
        if row is None or next(matches, None) is not None or _current(srv, row, now) is not info:
            return None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    history = dict(tally=rec["history"]["l10"], avg=rec["history"]["avg"], series=info["series"])
    return dict(record=display(rec), history=history, books=[], context={}, h2h=None, forecast=None,
                market=None, map_chances=None, cs2_card=None, veto=None)
