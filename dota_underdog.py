"""dota_underdog.py - Underdog Fantasy's Dota 2 pick'em lines for the Dota member board (display only).

One public request (no login): api.underdogfantasy.com/v1/over_under_lines?sport_id=DOTA, the feed underdog.py reads for
CS2 (sport_id=CS). Self-contained on purpose: underdog.py, lol/ and the CS2 paths are not touched, and the Dota research
path (dota_projection_*) never imports this module.

A member request never waits on Underdog. board() returns the board in memory at once; when it is older than REFRESH it
starts ONE background read (single flight: 700 members at once start one read, and a failed read is not retried before
REFRESH either). A failed read keeps the last good board; feed() says how old it is with the CS2 Underdog words:
'ok', then 'stale' after comparison.STALE_MIN minutes, 'failed' once nothing usable is left, 'loading' before the first read.

Lines (2026-12-03 check, 212 lines): 'Kills on Maps 1+2' (kills_on_maps_1_2) and 'Fantasy Points in Games 1+2'
(fantasy_points_on_games_1_2), every one balanced and listing the Over ('higher') only. Sides follow the rule of
underdog.py (2026-10-21 audit #9, the LoL parser's rule for the same API): an option present with status None / 'active'
is offered; a missing or suspended side is not. An Under is never made up; it shows when Underdog lists it.
"""
import os
import re
import threading
import time
from datetime import datetime, timezone
from history_point import ud_prices

URL = "https://api.underdogfantasy.com/v1/over_under_lines?sport_id=DOTA"
HEADERS = {"Origin": "https://underdogfantasy.com", "Referer": "https://underdogfantasy.com/",
           "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/140.0.0.0 Safari/537.36", "Accept": "application/json"}
REFRESH = 5 * 60            # as underdog.REFRESH (CS2): one read per 5 minutes at most, a failed one included
TIMEOUT = (4, 8)            # connect, read (s) - a background read, never a member's wait
STALE_MIN = 15              # comparison.STALE_MIN: a board older than this is 'stale' (a test pins the two equal)
KEEP_MIN = 90               # prizepicks.STALE_MIN: the last good board is shown (as stale) this long, then dropped
BUSY_MAX = 120              # a read still running after this long no longer blocks the next one (its answer is ignored)
FAILED = "Grader could not read this feed just now"     # workspace_api._feed_state's words

# The two stats Underdog lists for Dota, by EXACT stat code and label. Kills lands on the stat / period the PrizePicks Dota
# rows use for Maps 1-2 kills ('MAPS 1-2 Kills', 'Maps 1-2'), so dota_history.attach reads Maps 1 and 2 of each series.
# Fantasy points: HISTORY = False here (not a kills stat). Its history comes from the owner-confirmed Underdog scoring
# (dota_history.UD_FANTASY, owner 2026-12-03) when SCOUT_DOTA_CARD_DATA is on (workspace_dota._ud_part / history_supported);
# with it off the card says 'History unavailable for this scoring format', as before.
STATS = {("kills_on_maps_1_2", "kills on maps 1+2"): ("MAPS 1-2 Kills", "Maps 1-2", True),
         ("kills_on_maps_1_2_3", "kills on maps 1+2+3"): ("MAPS 1-3 Kills", "Maps 1-3", True),
         ("fantasy_points_on_games_1_2", "fantasy points in games 1+2"): ("MAPS 1-2 Fantasy Points", "Maps 1-2", False),
         ("fantasy_points_on_games_1_2_3", "fantasy points in games 1+2+3"): ("MAPS 1-3 Fantasy Points", "Maps 1-3", False)}
HISTORY_STATS = {stat for stat, _p, h in STATS.values() if h}

_B = {"at": 0.0, "tried": 0.0, "body": None, "seen": None, "error": None, "busy": 0.0, "gen": 0}
_LOCK = threading.Lock()


def enabled():
    """SCOUT_DOTA_UD (default on, owner 2026-12-03 'Extend Dota lines to UD also'); '0' = today's PrizePicks-only board."""
    return os.environ.get("SCOUT_DOTA_UD", "1") != "0"


def reset():
    with _LOCK:
        _B.update(at=0.0, tried=0.0, body=None, seen=None, error=None, busy=0.0, gen=_B["gen"] + 1,
                  fails=0, retry_after=0.0, held=False, warm=None)


def _fetch():
    """The one network call (tests replace it)."""
    import requests
    import feedgate
    # feeds-noblock-1221: through the web service's shared Underdog gate (FEEDGATE=0 = the plain read as before)
    r = feedgate.wrap_get(requests.get, "web")(URL, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    body = r.json()
    if not isinstance(body, dict) or not isinstance(body.get("over_under_lines"), list):
        raise ValueError("unexpected Underdog response")
    return body


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


RETRY_AFTER_MAX = 3600.0


def _retry_after(e):
    raw = str(((getattr(getattr(e, "response", None), "headers", None) or {}).get("Retry-After")) or 0).strip()
    try:
        v = float(raw)
    except (TypeError, ValueError):
        try:
            from email.utils import parsedate_to_datetime
            v = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return 0.0
    return max(0.0, min(v, RETRY_AFTER_MAX))


def remember(body, seen):
    try:
        import dota_restart
        dota_restart.save(body, seen)
    except Exception:
        pass  # Optional handoff. A capture must keep its normal result.


def _refresh(gen):
    try:
        body = _fetch()
        parse(body, 0)                      # a body this parser cannot read is a failed read, never an empty board
        with _LOCK:
            if gen == _B["gen"]:
                now = time.time()
                _B.update(at=now, body=body, seen=stamp(now), error=None, fails=0, retry_after=0.0, held=False, warm=None)
            else:
                return
        remember(body, stamp(now))
    except Exception as e:                  # keep the last good board; the next read waits next_wait()
        with _LOCK:
            if gen == _B["gen"]:
                if getattr(e, "held", False) and hasattr(e, "until"):
                    # (feeds-noblock-1221: a shared-gate "not now" sent nothing and is not a failed read)
                    _B["held"] = True
                    _B["retry_after"] = max(0.0, float(e.wait))
                else:
                    _B["held"] = False
                    _B["fails"] = _B.get("fails", 0) + 1
                    _B["retry_after"] = _retry_after(e)
                    _B["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        with _LOCK:
            if gen == _B["gen"]:
                _B["busy"] = 0.0


def _next_wait():
    n = _B.get("fails", 0)
    if _B.get("held") and not n:
        return max(1.0, _B.get("retry_after") or 0.0)
    wait = REFRESH if n <= 1 else min(1800, REFRESH * 2 ** min(10, n - 1))
    return max(wait, _B.get("retry_after") or 0.0)


def begin_cold():
    """Overlap the first member-triggered price read with independent PP history.
    Return True to tell this build it already had its one chance to refresh.
    """
    with _LOCK:
        if _B["tried"] or _B["at"] or _B["busy"]:
            return False
    board()
    return True


def board(now=None, *, refresh=True):
    """{'at', 'body', 'seen', 'error'} in memory now. Starts at most one background read when the last read or attempt is
    older than REFRESH; never waits for it."""
    now = time.time() if now is None else now
    with _LOCK:
        body = _B["body"]
        if _B.get("warm"):
            import dota_restart
            body = dota_restart.current(_B, now)
            if not body:
                _B.update(at=0.0, seen=None, body=None, warm=None)
        busy = _B["busy"] and now - _B["busy"] < BUSY_MAX
        start = refresh and not busy and now - max(_B["at"], _B["tried"]) > _next_wait()
        if start:
            _B["gen"] += 1
            _B.update(busy=now, tried=now)
            gen = _B["gen"]
        out = {k: _B[k] for k in ("at", "seen", "error", "tried")}
        out["body"] = body
    if start:
        threading.Thread(target=_refresh, args=(gen,), daemon=True, name="dota-underdog").start()
    return out


def feed(b, now):
    """The Underdog feed state with the words of the other feeds, and whether its lines can be shown."""
    if not b["at"]:
        if b["error"]:
            return {"state": "failed", "at": None, "error": FAILED}, False
        return {"state": "loading", "at": None, "error": None}, False
    age = now - b["at"]
    if age > KEEP_MIN * 60:
        return {"state": "failed", "at": b["seen"], "error": FAILED}, False
    state = "ok" if age <= STALE_MIN * 60 else "stale"
    return {"state": state, "at": b["seen"], "error": FAILED if b["error"] else None}, True


def _sides(title):
    import re
    parts = re.split(r"\s+(?:@|vs\.?)\s+", title or "", maxsplit=1)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", "")


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def parse(body, now, adjusted=None, *, grading_only=None):
    """Underdog's Dota body -> line rows for scheduled matches (scheduled_at > now). Only the two exact stats, balanced lines
    paying 1.0x on every offered side (Underdog's standard line), and only the sides Underdog offers.

    adjusted (Codex 2026-12-03 decision 1, for the capture branch claude/dota-capture-1203): pass a list and every line that
    passes the same filters (id, status None/'active', the two exact stats, a number, a named player with a team, a match not
    started, at least one offered side) but is NOT the standard line - line_type other than None/'balanced', or an offered side
    whose multiplier is not 1.0 - is appended to it instead of being dropped. Such a row has the regular row's keys plus
    'line_type' (Underdog's value as listed), and sides = {'over'|'under': {'multiplier': float or None}}: Underdog's own
    per-side pick multiplier exactly as listed (None when Underdog lists none; never filled in as 1.0). It is a per-pick
    multiplier, not an entry payout. The returned list (the default board) never contains these rows, with or without
    adjusted; without it they are dropped as before.

    grading_only is the capture journal's separate sink for explicit unsupported
    grading rules. These rows are never returned or priced as ordinary offers."""
    apps = {a.get("id"): a for a in body.get("appearances") or [] if isinstance(a, dict)}
    players = {p.get("id"): p for p in body.get("players") or [] if isinstance(p, dict)}
    games = {g.get("id"): g for g in body.get("games") or [] if isinstance(g, dict)}
    rows = []
    # A repeated line ID with an incompatible grading rule cannot inherit
    # another copy's ordinary price or join an active ladder.
    conflicting = {str(item["id"]) for item in body.get("over_under_lines") or []
                   if isinstance(item, dict) and item.get("id")
                   and ((item.get("over_under") or {}).get("appearance_stat") or {}).get("graded_by")
                   not in (None, "high_score")}
    for ln in body.get("over_under_lines") or []:
        if not isinstance(ln, dict) or not ln.get("id") or ln.get("status") not in (None, "active"):
            continue
        standard = ln.get("line_type") in (None, "balanced")
        if not standard and adjusted is None:
            continue                                   # an adjusted line pays differently: not the standard line
        st = (ln.get("over_under") or {}).get("appearance_stat") or {}
        known = STATS.get((str(st.get("stat") or "").lower(), " ".join(str(st.get("display_stat") or "").lower().split())))
        if not known:
            continue
        stat, period, _h = known
        line = _num(ln.get("stat_value"))
        app = apps.get(st.get("appearance_id")) or {}
        pl = players.get(app.get("player_id")) or {}
        g = games.get(app.get("match_id")) or {}
        if (any(row.get("sport_id") not in (None, "DOTA") for row in (pl, g, app, ln, st, ln.get("over_under") or {}))
                or ln.get("live_event") or g.get("status") not in (None, "scheduled")
                or app.get("match_type") not in (None, "Game") or st.get("match_type") not in (None, "Game")
                or (st.get("match_id") is not None and str(st["match_id"]) != str(app.get("match_id")))):
            continue
        other_rule = st.get("graded_by") not in (None, "high_score")
        if not other_rule and str(ln["id"]) in conflicting:
            continue
        if other_rule and (grading_only is None or not isinstance(st["graded_by"], str)
                           or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", st["graded_by"])):
            continue
        if "Fantasy" in stat and ln.get("non_discounted_stat_value") is not None:
            continue
        name = " ".join(str(x).strip() for x in (pl.get("first_name"), pl.get("last_name")) if x and str(x).strip())
        if line is None or not name or not app.get("player_id") or app.get("match_id") is None:
            continue
        try:
            start = datetime.fromisoformat(str(g.get("scheduled_at")).replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        if start.timestamp() <= now:
            continue                                   # started (or past) matches are dropped, as the PrizePicks rows
        title = g.get("full_team_names_title") or g.get("title") or ""
        away, home = _sides(title)                     # 'A vs B' = away vs home (checked on the 2026-12-03 rosters)
        team = home if app.get("team_id") == g.get("home_team_id") else away if app.get("team_id") == g.get("away_team_id") else ""
        opp = away if team and team == home else home if team and team == away else ""
        if not team or not opp:
            continue
        active = ud_prices.active_options(ln)
        offered = {"over" if side == "higher" else "under": value[0] for side, value in (active or {}).items()}
        if not offered:
            continue                                   # nothing offered
        row = {"line_id": str(ln["id"]), "match_id": str(app["match_id"]), "player_id": str(app["player_id"]),
               "player": name, "team": team, "opponent": opp, "match": f"{away} vs {home}", "start": start, "stat": stat, "period": period,
               "line": line}
        if other_rule:
            grading_only.append({**row, "graded_by": st["graded_by"],
                                 "sides": {s: {"multiplier": m} for s, m in offered.items()}})
            continue
        if not standard or any(m is not None and m != 1.0 for m in offered.values()):
            if adjusted is not None:                   # a boosted / discounted side or line: kept apart for capture, never the board
                adjusted.append({**row, "line_type": ln.get("line_type"), "sides": {s: {"multiplier": m} for s, m in offered.items()}})
            continue
        rows.append({**row, "sides": {s: ({"multiplier": m} if m is not None else {}) for s, m in offered.items()}})
    return rows
