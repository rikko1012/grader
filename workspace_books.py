"""Extra books in the board's book toggle (Phase 4, one flag per provider in book_providers.json, all default off).

Selecting an extra book shows that book's lines for players already on the board. Nothing is recomputed:
  - same exact line as a PrizePicks / Underdog row -> that row's saved side, chance, projection and letter, unchanged; no stake
    (stakes are set for the pick'em entry the forecast was graded for);
  - any other line -> Grader's chance at THAT line, read from the same saved projection distribution of that player / stat / maps
    (line_chance: CS2 grader dist, LoL saved NB), labelled as Grader's chance at that line, with no letter and no stake; when the
    saved distribution does not reproduce the board's own chance, the line and price only.
  - every line -> L5 / L10 / L20 (and H2H / Season with SCOUT_BOARD_H2H) counted from the player's game log at the line shown
    (audit 2026-11-05 A2/B4), and the board player's research doc (history, stats, H2H, Ask) through line_doc().
Matching is exact: normalised player name + stat + period; two board players with that name need the exact team too, otherwise
the line is left out and counted as ambiguous. Never fuzzy.
Rows are display-only research lines: they cannot be added to a Grader slip (one book per slip; slips are PrizePicks / Underdog).

For 700 members: one build per (sport, book) every TTL s through srv.shared; members never trigger a provider request
(book_providers' own poller, or the sports service, collects every price). This module imports no lol or sports package."""
import copy
import hashlib
import itertools
import json
import math
import os
import re
import statistics
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import book_providers as bp
import dabble_resume
from game_day import game_day

TTL = 30
# ready-1223: past its 30 s a tab's last answer is served at once for up to this long while one build replaces it. A tab took 4-11 s to
# build live (Dec 23), on the member who happened to open it. A started game's row is left out by the hub's own clock.
TAB_STALE_S = 270
PICKEM = ("underdog", "prizepicks")
PREF = ("underdog", "prizepicks")
GAME_PERIODS = ("full_game", "game")
ONE_SIDED_LABELS = ("Over only", "Under only")     # a pick'em line offering one side only (LoL os-1, sports cap-2)
# cap-3 (owner 2026-11-08: "these are only A's cause they're probbaly -1000 odd props") on an extra book whose payout follows
# the price (kind != "pickem": FanDuel / BetRivers / The Odds API books). The rule is sports/board_view.price_cap, mirrored here
# because this module imports no sports package (tests/test_sports_cap3_hub.py keeps the constants and the answers equal): a
# side and letter only when the line's no-vig chance of that side is <= CAP_MAX_SIDE_MARKET - its own two decimal prices
# first, else the board's market chance at that same line, else held. Held = no side, no letter, no stake, no p_side (so the
# hub's Grader-chance sort puts it last); chances and projection stay; the hub board's own held book row says the same.
CAP_VERSION = "cap-3"
CAP_MAX_SIDE_MARKET = 0.65
CAP_TEXT = "Grader grades lines priced near even."
CAP_HOLD_LABEL = "Model estimate"                  # = workspace_sports.HOLD_LABEL: the hub board's label for a held book row
_PARSED = {}
_PARSE_LOCKS, _PARSE_NO = {}, itertools.count(1)       # one lock per sport; a number per parsed board, never used twice


def _per(period):
    return "game" if period in GAME_PERIODS else period


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if isinstance(t, (int, float)) else (t or None)


def _ts(s):
    if isinstance(s, (int, float)):
        return float(s)
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def quote_time(value):
    """A finite quote clock in Unix seconds. Missing or malformed boundaries fail closed."""
    try:
        t = None if isinstance(value, bool) else _ts(value)
        return t if t is not None and 0 < t < 253402300800 else 0
    except (OverflowError, OSError, ValueError):
        return 0


def _sha(*parts):
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def snap(srv, sport):
    import workspace_api as api
    if sport == "cs2":
        return api.snapshot(srv)
    if sport == "lol":
        return api._adapter("lol").snapshot(srv)
    return api._adapter(sport).snapshot(srv, sport)


def records(srv, sport):
    """(records, snapshot) of one sport's shared board, parsed once per board build: the first caller parses it, the others wait for that
    list. Thirty Genie questions on a new NBA board held thirty copies of it, 2 GB (2026-12-25)."""
    s = snap(srv, sport)
    if not s or s.get("body") is None:
        return None, None
    import self_audit
    g = self_audit.gen()                          # sa-1221: one re-parse per hold change (switch off: None, never changes)
    seen = _PARSED.get(sport)
    if _is_of(seen, s, g):
        return seen[1], s
    with _PARSE_LOCKS.setdefault(sport, threading.RLock()):
        c = _PARSED.get(sport)
        if c is not seen:                         # parsed while this caller waited: by now its own board may be the older one
            s = snap(srv, sport) or s
        if s.get("body") is None:
            return None, None
        if _is_of(c, s, g):
            return c[1], s
        return _parse(sport, s["body"], g), s


def _is_of(c, s, g):
    return bool(c) and c[0] is s.get("body") and (len(c) < 3 or c[2] == g)


def number(sport, recs):
    """The number of this parsed board, or None when it is not the one kept now. For copies made from it: they hold no board in memory."""
    c = _PARSED.get(sport)
    return c[3] if c and len(c) > 3 and c[1] is recs else None


def _parse(sport, body, g):
    import self_audit
    import spent                                  # spent-1223: equal parts of the rows kept once (61 MB of parsed NBA lines are 25)
    recs = spent.share(self_audit.hide_records(sport, json.loads(body).get("records") or []))   # held lines: no chance / letter on any app
    _PARSED[sport] = (body, recs, g, next(_PARSE_NO))
    da = sys.modules.get("distinct_api")
    if da is not None:                            # community-1223: its index of the old records must not hold a second board in memory
        da.drop_old(sport, recs)
    return recs


def reset():
    _PARSED.clear()
    _LINES.clear()
    _BY_ID.clear()
    _BY_PROP.clear()
    cards = sys.modules.get("card_books")                    # what the cards keep is made from the same boards and tabs
    for d in (cards._IDX, cards._EXTRA, cards._BOARD, cards._TAIL, cards._LISTED) if cards else ():
        d.clear()


# audit-matching-1210: one exact spelling table for NBA / NFL names (sports/player_aliases.json "groups": each group is one
# verified player, its first spelling the key). Read as a file - this module imports no sports package. A name in no group is
# itself; the team / match rule below still decides. Never fuzzy: e.g. Dabble's "Alexandre Sarr" is the board's "Alex Sarr",
# Dabble's "Robert Williams" the board's "Robert Williams III" (both checked on 2026-12-10, see that file's "evidence").
ALIAS_SPORTS = ("nba", "nfl")
_ALIAS_FILE = Path(__file__).resolve().parent / "sports" / "player_aliases.json"
_ALIAS = None


def _aliases():
    global _ALIAS
    if _ALIAS is None:
        try:
            groups = json.loads(_ALIAS_FILE.read_text(encoding="utf-8")).get("groups") or []
        except (OSError, ValueError):
            groups = []
        _ALIAS = {bp.norm(n): bp.norm(g[0]) for g in groups if g for n in g if bp.norm(n)}
    return _ALIAS


def name_key(norm_name, sport):
    """A normalised player name -> the one key of its verified spelling group (NBA / NFL only); unchanged otherwise."""
    return _aliases().get(norm_name, norm_name) if sport in ALIAS_SPORTS else norm_name


def subjects(recs):
    """(normalised name, stat, period) -> {(event id, team): [records]}"""
    out = {}
    for r in recs:
        try:
            k = (name_key(bp.norm(r["player"]["name"]), r.get("sport")), r["market"]["stat"], _per(r["market"]["period"]))
            sk = (r["event"]["id"], bp.norm(r["player"].get("team")))
        except (KeyError, TypeError):
            continue
        out.setdefault(k, {}).setdefault(sk, []).append(r)
    return out


# Full names and abbreviations listed together in the Dabble CS2/LoL
# details fixtures. Only compare verified clubs here, never expand a player name.
_CLUB_CODES = {"cs2": {"navi": "natusvincere", "prv": "parivision"},
               "lol": {"blg": "bilibiligaming", "dk": "dpluskia"}}


def _event_team(sport, team):
    if sport in ALIAS_SPORTS and team:
        from workspace_sports import team_code
        return team_code(sport, team).lower()
    return _CLUB_CODES.get(sport, {}).get(team, team)


def _same_event(recs, o, tol):
    """Every row we might copy must agree on the fixture, including its clock."""
    start = o.get("event_start")
    if type(start) not in (int, float) or not math.isfinite(start):
        return False
    sport = o.get("sport")
    teams = {_event_team(sport, t) for t in o.get("event_teams") or () if t}
    clubs = teams.copy()
    for r in recs:
        e = r.get("event") or {}
        t = _ts(e.get("start_utc"))
        if (t is None or not math.isfinite(t) or (sport and r.get("sport") and r["sport"] != sport)):
            return False
        board = {_event_team(sport, bp.norm(v)) for v in e.get("teams") or () if v}
        clubs.update(board)
        clubs.add(_event_team(sport, bp.norm(r["player"].get("team"))))
        # A missing opponent can use the team and clock. A contradictory
        # opponent must not match, even if both fixtures start together.
        if len(clubs) > 2:
            return False
        # Existing matchid.WINDOW_H and lol.odds.MATCH_WINDOW_H permit
        # a delayed series only with affirmative evidence of both teams.
        delay = 3 * 3600 if sport in ("cs2", "lol") and len(teams) == 2 and teams == board else tol
        if abs(t - start) > delay:
            return False
    return bool(recs)


def _dabble_club(recs, team, o):
    """An abbreviated player's club counts only on a fully confirmed Dabble esports fixture."""
    sport = o.get("sport")
    if o.get("provider") != "dabble" or sport not in _CLUB_CODES or not team:
        return False
    club = _event_team(sport, team)
    if club != _event_team(sport, o.get("team_norm")):
        return False
    pair = {_event_team(sport, t) for t in o.get("event_teams") or () if t}
    if len(pair) != 2 or club not in pair:
        return False
    return all(r.get("sport") == sport and
               {_event_team(sport, bp.norm(t)) for t in (r.get("event") or {}).get("teams") or () if t} == pair
               for r in recs)


def match(subj, o, rule=None):
    """-> (records, None) or (None, reason). Exact name; the team decides only between two players of the same name.
    With a provider match rule (book_providers.json "match", Dabble), the offer's team must be the board player's team and its
    fixture the board's match, even when only one board player has the name: a namesake or a later fixture never copies a read."""
    found = subj.get((name_key(o["player_norm"], o.get("sport")), o["stat"], _per(o["period"])))
    if not found:
        return None, "player not on the board"
    if rule and rule.get("team") == "not listed":
        # dfs-2 (EPICK lists no player team): the board player's team must be one of the offer's game's two teams AND that game
        # must be the board's match (NFL slates share kickoffs: a start alone never decides); two board players of that name
        # in that match are left out (never a guess between them)
        sport = o.get("sport")
        teams = {_event_team(sport, t) for t in o.get("event_teams") or () if t}
        in_game = {k: v for k, v in found.items() if k[1] and _event_team(sport, k[1]) in teams}
        if not in_game:
            return None, "team not in this game"
        same = [v for v in in_game.values() if _same_event(v, o, rule.get("start_tolerance_s", 5400))]
        if not same:
            return None, "another match"
        if len(same) > 1:
            return None, "two board players share this name"
        return same[0], None
    if rule:
        if not o.get("team_norm"):
            return None, "team missing"
        same_team = {k: v for k, v in found.items() if k[1] and (k[1] == o["team_norm"] or _dabble_club(v, k[1], o))}
        if not same_team:
            return None, "team does not match"
        tol = rule.get("start_tolerance_s", 5400)
        same = [v for v in same_team.values() if _same_event(v, o, tol)]
        if not same:
            return None, "another match"
        if len(same) > 1:
            return None, "two board players share this name"
        return same[0], None
    if len(found) == 1:
        return next(iter(found.values())), None
    same_team = [v for (eid, team), v in found.items() if team and team == o.get("team_norm")]
    if len(same_team) == 1:
        return same_team[0], None
    return None, "two board players share this name"


def _pref(r):
    return PREF.index(r["offer"]["platform"]) if r["offer"]["platform"] in PREF else len(PREF)


def _pick_base(recs, line, nearest=True):
    """(board record, same line?): the same standard line on PrizePicks / Underdog, else (esports) the nearest standard line of that
    player, whose saved distribution the chance at this line is read from; NBA / NFL keep the board's first record (unchanged)."""
    std = [r for r in recs if (r["market"].get("line_type") or "standard") == "standard"]
    same = sorted((r for r in std if r["offer"].get("line") == line), key=_pref)
    if same:
        return same[0], True
    if not nearest:
        return recs[0], False
    try:
        near = sorted(std, key=lambda r: (abs(float(r["offer"].get("line")) - float(line)), _pref(r)))
    except (TypeError, ValueError):
        near = []
    return (near[0] if near else recs[0]), False


def _windows():
    """The hit-rate windows a board row shows: L5 / L10 / L20, and H2H / Season with SCOUT_BOARD_H2H."""
    import workspace_h2h
    return ("l5", "l10", "l20") + (("h2h", "season") if workspace_h2h.board_enabled() else ())


def own_po(over, under):
    """P(Over) from a book line's own two decimal prices, de-vigged (= sports/board_view.own_chance for a book), or None."""
    a = (over or {}).get("price") if (over or {}).get("offered") else None
    b = (under or {}).get("price") if (under or {}).get("offered") else None
    if not (isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 1 and b > 1):
        return None
    io, iu = 1.0 / a, 1.0 / b
    return io / (io + iu)


def cap_held(kind, side, po=None, market=None):
    """cap-3 (= sports/board_view.price_cap): True when this extra-book line's side is not priced near even. A pick'em book or
    a line with no side is never held. market = {"p_over", "p_under"} at this same line, used only without own prices."""
    if kind == "pickem" or not side:
        return False
    if po is not None:
        m = po if side == "over" else 1.0 - po
    elif market and isinstance(market.get("p_over"), (int, float)) and isinstance(market.get("p_under"), (int, float)):
        m = market["p_over"] if side == "over" else market["p_under"]
    else:
        m = None
    return m is None or m > CAP_MAX_SIDE_MARKET + 1e-12


def _cap3(r, kind, over, under, market):
    """Apply cap-3 to one derived record's Grader block in place (display only: the board's saved chances never change)."""
    if not cap_held(kind, r["scout"].get("side"), own_po(over, under), market):
        return
    hold_row(r)


def hold_row(r, version=CAP_VERSION):
    """cap-3's held row, in place: no side, letter or stake; the hold's label and sentence (the hub shows "Priced far from even").
    Also dfs-1's price hold on a Sleeper / Dabble side (dfs_platforms.price_held)."""
    s = r["scout"]
    s.pop("letter_held", None)
    s.pop("units_model", None)                  # ua-1: no stake here, so no model stake either
    s.update(side=None, p_side=None, grade=None, units=None, stake_reason=None,
             hold={"label": CAP_HOLD_LABEL, "reason": CAP_TEXT},
             validation={"kind": "research", "label": CAP_HOLD_LABEL, "detail": CAP_TEXT},
             read_rev="x-" + _sha(s.get("read_rev"), version)[:16])


def derive(pid, label, kind, sport, recs, line, over, under, source_at, observed_at, offer_key, read=None, variant=None, dfs=None):
    """One display record for an extra book's line, built from the board's own records of that player and market.
    read(base record, line) -> (chance at this line or None, history at this line or None): line_chance + the game log.
    dfs (dfs-1, SCOUT_DFS_<PLATFORM>=1 only; None = main's display line exactly): board_row(base record) -> the CS2 board's saved
    grade of that record or None; the row is then graded as its own pick'em platform row (dfs_platforms.grade)."""
    base, is_same = _pick_base(recs, line, nearest=sport in ("cs2", "lol"))
    if is_same and ((base.get("scout") or {}).get("hold") or {}).get("label") in ONE_SIDED_LABELS:
        is_same = False             # os-1 / cap-2: an "Over only" app line's label is that app's, never copied to another book
    same = [base] if is_same else []
    chance, hist = None, None
    # NBA / NFL: a same-line row keeps the board's own counts (snapshot job) and reads the game log only for a window the board
    # row is missing; another line reads it for every window (card-why 2026-11-06)
    sports_same = sport not in ("cs2", "lol") and is_same
    gaps = [w for w in _windows() if not ((base.get("history") or {}).get(w) or {}).get("n")] if sports_same else []
    if read is not None and (not sports_same or gaps):
        try:
            chance, hist = read(base, line)
        except Exception:                          # noqa: BLE001 - a failed read shows the line without them, never a wrong number
            chance, hist = None, None
    r = dict(base, market=dict(base["market"]), scout=copy.deepcopy(base["scout"]))
    if "history" in base and isinstance(base["history"], dict):
        r["history"] = dict(base["history"])
    if not is_same:                                # truth-1231: those counts belong to the base row's own number
        r.pop("history_newest", None)
        r.pop("history_basis", None)
    # A different app has different entry terms, even when the threshold matches.
    r.pop("parity", None)
    m = r["market"]
    # Preserve provider classification; price/chance cannot establish a main line.
    m["line_type"] = ("standard" if kind == "pickem" or variant in ("main", "standard", "balanced")
                      else "alternate" if variant in ("alternate", "ladder_rung") else "book line")
    r["key"] = ".".join(str(x) for x in (sport, r["event"]["id"], r["player"]["key"], m["stat"], m["period"], line, pid))
    r["offer"] = {"platform": pid, "platform_label": label, "offer_id": "x-" + _sha(pid, offer_key)[:24],
                  "revision": "x-" + _sha(line, over.get("payout"), under.get("payout"), over.get("price"), under.get("price"),
                                           over.get("offered"), under.get("offered"))[:16],
                  "revision_kind": "exact", "line": line, "seen_at": _iso(observed_at), "source_at": _iso(source_at),
                  "over": {k: over.get(k) for k in ("offered", "payout", "price")}, "under": {k: under.get(k) for k in ("offered", "payout", "price")},
                  "moved_from": None, "moved_at": None, "slip": False}
    if same:
        s = r["scout"]
        s["units"] = None
        s.pop("units_model", None)              # ua-1: one stake per line - the entry's own row carries it
        s["stake_reason"] = f"Same line and saved chance as {base['offer']['platform_label']}; stakes are set for that entry only."
        if hist and sports_same:                   # NBA / NFL: the board's own counts stay; only its empty windows are filled
            bh = dict(base.get("history") or {})
            r["history"] = dict(bh, **{w: hist.get(w) for w in gaps if hist.get(w)})
        elif hist:                                 # the saved L10 at this exact line stays; L5 / L20 / H2H / Season from the game log
            bh = base.get("history") or {}
            r["history"] = dict(hist, l10=bh.get("l10") or hist.get("l10"), avg=bh["avg"] if bh.get("avg") is not None else hist.get("avg"))
    elif sport == "cs2" and m.get("stat") == "hs" and (base.get("player") or {}).get("role_change") and base["scout"].get("chance_withheld"):
        # rf-1205 holds the player's headshot distribution, not just one app's
        # line. Keep the copied hold and count history at the new threshold.
        chance = None
        r["scout"].update(forecast_at=None, read_rev="x-" + _sha(line, base["scout"].get("read_rev"), "role-held")[:16])
        r["history"] = hist or {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}
        r["market_chance"] = None
    else:
        c = chance or {}
        r["scout"] = {"side": c.get("side"), "read_rev": ("x-" + _sha(line, c.get("side"), c.get("p_over"), c.get("p_under"))[:16]) if chance else "x-none",
                      "p_side": c.get("p_side"), "p_over": c.get("p_over"), "p_under": c.get("p_under"), "p_push": c.get("p_push"),
                      "projection": base["scout"].get("projection"), "range80": base["scout"].get("range80"), "grade": None, "units": None,
                      "stake_reason": None, "hold": None, "model_version": base["scout"].get("model_version"),
                      "forecast_at": base["scout"].get("forecast_at") if chance else None, "validation": base["scout"].get("validation"),
                      **({"line_chance": True} if chance else {})}
        r["history"] = hist or {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None}
        r["market_chance"] = None
    v_ = r["scout"].get("validation")
    if isinstance(v_, dict) and str(v_.get("detail") or "").startswith("Grader grade. Stake from the grade"):
        r["scout"]["validation"] = dict(v_, detail="Grader grade.")   # ua-1: this copy has no stake, so no stake table either
    if dfs is not None:                               # dfs-1: graded by the live rules of the PrizePicks / Underdog row (flag on only)
        import dfs_platforms
        dfs_platforms.grade(r, base, bool(same), sport, dfs(base))
    if sport in ("cs2", "lol") and r["scout"].get("grade"):
        import letter_containment as lc               # lc-1: a held letter is never shown on an extra book's line either
        if lc.contained(sport, m.get("stat")):
            r["scout"].update(grade=None, letter_held=True, units=None)
            r["scout"].pop("units_model", None)
    # cap-3: a sportsbook line priced far from even shows no side or letter (its own prices first; the board's market chance
    # only at the same line it was read at)
    _cap3(r, kind, over, under, base.get("market_chance") if same else None)
    if dfs is not None:                               # dfs-1: the same hold on a Sleeper / Dabble side its own payout prices past 65%
        import dfs_platforms
        if dfs_platforms.price_held(pid, r):
            r["scout"].pop("offer_fact", None)
            hold_row(r, dfs_platforms.HOLD_VERSION)
    r["state"] = {"kind": "ok", "reason": None}
    pc = bp.providers().get(pid) or {}
    r["extra"] = {"provider": pid, "kind": kind, "same_line_as": base["offer"]["platform_label"] if same else None,
                  # the board line whose player research doc this line opens (line_doc), and whether its chance is read at this line
                  "base": {"platform": base["offer"]["platform"], "offer_id": base["offer"].get("offer_id"), "line": base["offer"].get("line")},
                  "line_chance": bool(chance) and not same,
                  # Dabble: its per-side number is its own unit, never decimal odds (book_providers.json price_note)
                  "price_comparable": pc.get("price_comparable", True), "price_label": pc.get("price_label"),
                  # Splash publishes a chance per side, not a price: shown in the site's 0.1% chance format
                  "price_chance": pc.get("implied_chance") == "price"}
    if dfs is not None:
        import dfs_platforms
        dfs_platforms.mark(r, pid)
    import payout_modifiers
    payout_modifiers.attach(r)                        # pmod-1: THIS book's modifier / break-even (the copied board block is dropped first)
    return r


# ------------------------------------------------------------------------------------------------- sports-service books

def quote_stale_after(feed, recs, now):
    """Seconds after which a sports-service book quote is stale. With a "ladder" in the provider's feed config (the
    sports books worker's own fetch schedule, sports/books/schedule.py LADDERS["direct"], the SPORTS_BOOKS_LADDER default): 2 x the fetch interval for a
    game that far from its start, at least stale_min_s - the same rule the sports service applies, so a quote is never
    hidden between two scheduled fetches. Without a ladder or a known start: the fixed stale_after_s."""
    fixed = feed["stale_after_s"]
    ladder = feed.get("ladder")
    starts = [_ts((r.get("event") or {}).get("start_utc")) for r in recs or ()]
    starts = [x for x in starts if x is not None]
    if not ladder or not starts:
        return fixed
    hours = (min(starts) - now) / 3600.0
    if hours <= 0:
        return fixed
    for max_h, every_min in ladder:
        if hours <= max_h:
            return max(feed.get("stale_min_s", 1200), 2 * 60 * every_min)
    return fixed


def platform_of(pid, platform):
    p = bp.providers()[pid]
    if p.get("platform_prefix"):
        return isinstance(platform, str) and platform.startswith(p["platform_prefix"])
    return platform in (p.get("platforms") or ())


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x > 1 else None


def quote_attachments(s, pid=None):
    """Yield all attached revisions, including ties, without modifying the snapshot."""
    for (p, rid), x in (s.get("index") or {}).items():
        if p not in PICKEM:
            continue
        same, other = x.get("books") or ([], [])
        for b in list(same) + list(other):
            plat = b.get("platform")
            if pid is not None and not platform_of(pid, plat):
                continue
            k = (plat, x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"), b.get("line"))
            if b.get("line") is None:
                continue
            yield k, b, x


def book_quotes(s, pid=None):
    """Newest complete revision per (platform, event, player, stat, period, line)."""
    chosen = {}
    for k, b, x in quote_attachments(s, pid):
        previous = chosen.get(k)
        stamp = _ts(b.get("seen_at"))
        prior_stamp = _ts(previous[1].get("seen_at")) if previous else None
        if previous is None or (stamp is not None and (prior_stamp is None or stamp > prior_stamp)):
            chosen[k] = (k, b, x)
    return list(chosen.values()), s.get("props") or {}


def _recs_of(s, props, x):
    recs = []
    for key in props.get((x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"))) or []:
        y = (s.get("index") or {}).get(key)
        if y and y.get("rec"):
            recs.append(json.loads(y["rec"]))
    return recs


# bt-1210 (QA 2026-12-10 books-2; SCOUT_BOOK_TAB_OWN, default on, "0" = main's tab exactly). A sportsbook tab (FanDuel,
# BetRivers, Unibet AU, Bovada ...) showed the PrizePicks / Underdog base grade copied onto the book's line, so the tab and the All
# board disagreed on side, letter and chance for the same book and line, and it showed letters on prices the All board holds as
# "Price too old" (po-1204). With the flag on a tab row reads the All board's OWN record of that book and line (its side, chance,
# letter, stake and every hold, exactly as the All board prints it); a quote the board has no record of (the board's row cap left it
# out) gets the same po-1204 price-age hold at the same limit and text (workspace_sports' constants, one copy). Nothing is graded here.
OWN_VERSION = "bt-1210"
PRICE_OLD_SHORT = "Price too old"                 # = workspace_sports.HOLD_SHORT["price_old"]


def own_on():
    import os
    return os.environ.get("SCOUT_BOOK_TAB_OWN", "1").strip().lower() not in ("0", "false", "off", "no")


def own_records(s, pid):
    """{(platform, event, player key, stat, scope, line): [index rows]} of this book's own records on the sports board."""
    out = {}
    for (plat, _), x in (s.get("index") or {}).items():
        if plat in PICKEM or not platform_of(pid, plat) or not x.get("rec"):
            continue
        line = x.get("l")
        if line is None:
            try:
                line = json.loads(x["rec"])["offer"].get("line")
            except (KeyError, TypeError, ValueError):
                continue
        out.setdefault((plat, x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"), line), []).append(x)
    return out


def use_own(r, xs, variant=None):
    """bt-1210: the board's own record of this book and line replaces the derived read (scout + market chance), in place. The
    derived envelope (offer id, extra, slip: False, history) stays, so the card and the not-addable rule are unchanged."""
    x = next((y for y in xs if y.get("variant") == variant), xs[0])
    own = json.loads(x["rec"])
    r["scout"] = copy.deepcopy(own["scout"])
    r["market_chance"] = own.get("market_chance")
    r["extra"].update(line_chance=False, own_record=True)
    return r


def price_old(r, seen, now):
    """bt-1210: po-1204's price-age hold on a derived book row the board has no record of, in place (= workspace_sports
    price_age_hub + withhold_record: no side, letter, stake or chance; projection kept). -> True when held."""
    import workspace_sports as ws
    if not ws.price_age_hub_on() or seen is None or now - seen <= ws.price_max_age_s():
        return False
    s_ = r["scout"]
    for k in ("letter_held", "units_model", "shown", "chance_basis", "offer_fact", "no_stake", "featured", "line_chance"):
        s_.pop(k, None)
    s_.update(side=None, p_side=None, p_over=None, p_under=None, p_push=None, grade=None, units=None, stake_reason=None,
              chance_withheld=True, hold={"label": ws.HOLD_LABEL, "reason": ws.PRICE_AGE_TEXT, "short": PRICE_OLD_SHORT},
              validation={"kind": "research", "label": ws.HOLD_LABEL, "detail": ws.PRICE_AGE_TEXT},
              read_rev="x-" + _sha(s_.get("read_rev"), ws.PRICE_AGE_VERSION)[:16])
    r["extra"]["line_chance"] = False
    return True


def display_book_quotes(s, pid):
    """Include a book's own board quotes, not just its nearest pick'em comparison.

    A comparison can select an alternate nearest the pick'em line. It must not
    erase the actual main quote when the member opens that sportsbook's board.
    """
    quotes, props = book_quotes(s, pid)
    selected = {k: (k, b, x) for k, b, x in quotes}
    for (plat, _), x in (s.get("index") or {}).items():
        if plat in PICKEM or not platform_of(pid, plat) or not x.get("rec"):
            continue
        rec = json.loads(x["rec"])
        o = rec["offer"]
        k = (plat, x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"), o.get("line"))
        if o.get("line") is None:
            continue
        b = {"platform": plat, "line": o["line"], "variant": x.get("variant"), "seen_at": o.get("seen_at"),
             "over": o.get("over", {}).get("price") if o.get("over", {}).get("offered") else None,
             "under": o.get("under", {}).get("price") if o.get("under", {}).get("offered") else None}
        old = selected.get(k)
        if old is None or (_ts(b["seen_at"]) or 0) >= (_ts(old[1].get("seen_at")) or 0):
            selected[k] = (k, b, x)
    return list(selected.values()), props


# ---------------------------------------------------------------------------------------------------------------- build

def _serves(sport, pid):
    import book_tabs
    return book_tabs.serves(sport, pid)


def build(srv, sport, pid, now=None):
    """-> (status, doc). The display records of one extra book on one sport, with coverage and feed freshness."""
    if pid == "draftkings":
        import workspace_draftkings
        return workspace_draftkings.build(srv, sport, now)
    now = time.time() if now is None else now
    p = bp.providers()[pid]
    label, kind = p["label"], p["kind"]
    recs, s = records(srv, sport)
    if recs is None:
        return 503, {"error": "board_unavailable"}
    out, cov = [], {"offers": 0, "matched": 0, "same_line": 0, "stale": 0, "reasons": {}}
    ages, cut_doc = [], None

    def miss(why):
        cov["reasons"][why] = cov["reasons"].get(why, 0) + 1
    feed_state, feed_at, stale_after = "ok", None, p["feed"]["stale_after_s"]
    subj = None
    if p["source"] == "direct":
        st = bp.state(pid)
        feed_state = bp.freshness(st, p["feed"], now)
        feed_at = st["at"]
        subj = subjects(recs)
        read = reader(srv, sport, s)
        dfs = _dfs_board_row(srv, sport, s) if _dfs_on(pid) else None
        for o in bp.offers(pid, sport, now):
            cov["offers"] += 1
            got, why = match(subj, o, p.get("match"))
            if got is None:
                miss(why)
                continue
            if pid == "dabble":
                deadline = dabble_resume.expiry(o, stale_after)
                if now >= deadline:
                    cov["stale"] += 1
                    continue
            cov["matched"] += 1
            if "ladder" in o:
                # hs-1 (HotStreak): a ladder of alternate lines per player and stat - the rung at the board's own standard line
                # (Underdog first, then PrizePicks: _pick_base's order) when HotStreak lists it, else its app's default line
                std = sorted((r_ for r_ in got if (r_["market"].get("line_type") or "standard") == "standard"), key=_pref)
                o = bp.ladder_pick(o, [r_["offer"].get("line") for r_ in std])
                k_ = "ladder_board_line" if o["rung"] == "board" else "ladder_default_line"
                cov[k_] = cov.get(k_, 0) + 1
            r = derive(pid, label, kind, sport, got, o["line"], o["over"], o["under"], o.get("source_at"), o["observed_at"],
                       (o["subject_id"], o["raw_stat"], o["line"], o["game_id"]), read=read, **({"dfs": dfs} if dfs else {}))
            if pid == "dabble":
                r["offer"]["expires_at"] = _iso(deadline)
            elif pid == "kalshi_props" and (bp.kalshi_newest() or bp.state(pid).get("stream_grades")):
                r["extra"]["contract"] = o["subject_id"]
                if o.get("closes") and o["closes"] < o["event_start"]:
                    r["offer"]["expires_at"] = _iso(o["closes"])  # trading ends before the game: this copy of the tab ends the row then
            cov["line_chance"] = cov.get("line_chance", 0) + bool(r["extra"].get("line_chance"))
            cov["with_history"] = cov.get("with_history", 0) + bool((r.get("history") or {}).get("l5"))
            cov["same_line"] += r["extra"]["same_line_as"] is not None
            if o.get("source_at"):
                ages.append(now - o["source_at"])
            out.append(r)
    elif p["source"] == "thunderpick" and sport == "cs2":
        # tp-props-1: Thunderpick's Map 1 player kill lines from its poller's latest answer (tp_props; no request here). Matched to
        # the board player of the SAME canonical match; derive() reads the Grader chance at that line and applies cap-3.
        import tp_props
        feed_state, feed_at = tp_props.feed_state(now=now)
        offers, tcov = tp_props.snapshot(now=now)
        for k_, v_ in (tcov.get("skipped") or {}).items():
            cov["reasons"][k_] = cov["reasons"].get(k_, 0) + v_
        cov["feed_player_markets"] = tcov.get("player_markets", 0)
        cov["alternate_rungs"] = tcov.get("alternate_rungs", 0)
        subj = subjects(recs)
        read = reader(srv, sport, s)
        for o in offers:
            cov["offers"] += 1
            got, why = tp_props.match_board(subj, o, name_key)
            if got is None:
                miss(why)
                continue
            cov["matched"] += 1
            r = derive(pid, label, kind, sport, got, o["line"], o["over"], o["under"], None, o["observed_at"],
                       (o["source_event_id"], o["player_norm"], o["period"], o["line"]), read=read)
            r["extra"].update(market_chance_over=o["p_over_market"], margin=o["margin"], rungs=o["rungs"], tp_version=tp_props.VERSION)
            cov["line_chance"] = cov.get("line_chance", 0) + bool(r["extra"].get("line_chance"))
            cov["same_line"] += r["extra"]["same_line_as"] is not None
            out.append(r)
    elif sport in ("nba", "nfl"):
        quotes, props = display_book_quotes(s, pid)
        read = reader(srv, sport, s)
        newest = read_at = None
        own = own_records(s, pid) if own_on() else None
        recs_memo = {}
        for k, b, x in quotes:
            cov["offers"] += 1
            t = quote_time(b.get("seen_at"))
            if 0 < t <= now:
                read_at = t if read_at is None or t > read_at else read_at
            pk = (x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"))
            got = recs_memo.get(pk)
            if got is None:
                got = recs_memo[pk] = _recs_of(s, props, x)
            if not 0 < t <= now or now - t > quote_stale_after(p["feed"], got, now):
                cov["stale"] += 1
                continue
            newest = t if newest is None or t > newest else newest
            if not got:
                miss("market not on the board")
                continue
            cov["matched"] += 1
            r = _quote_row(pid, label, kind, sport, got, k, b, t, now, read, own, cov)
            ages.append(now - t)
            out.append(r)
        import book_tabs
        # The two groups are collected independently. Only matched, unexpired
        # extra rows can clear the tab's stale status. Each keeps its own lock.
        latest_extra = book_tabs.more(srv, sport, pid, now, recs, s, read, out, cov, ages)
        feed_at = max(newest or 0, latest_extra or 0) or None
        # audit-nbacap-1210: this book's rows the board's row cap left out are paged on this tab (cut_page), counted here
        n_cut = len(_cut_eligible(s, pid, p, now, {k for k, _, _ in quotes}))
        if n_cut:
            cut_doc = {"loaded": len(out), "available": len(out) + n_cut, "next": 0, "page": CUT_PAGE}
        if not quotes and latest_extra is None:
            feed_state = "empty"
        elif feed_at is None:
            # health-1 (qa-1210): every quote is past its freshness limit. at = the newest quote read (the stale feed's last good read,
            # as a direct book's 'stale' at is), so the tab says "Book · checked N min ago" instead of an empty tab with no time
            feed_state, feed_at = "stale", read_at
    elif p["source"] == "sports_service" and _serves(sport, pid):      # all-props-1222: NHL, soccer, college, ...
        import book_tabs
        out, cov, feed_state, feed_at, ages = book_tabs.build(srv, sport, pid, now, recs, s)
    else:
        feed_state = "not_offered"
    # Count unique (player/stat/period, event/team) pairs. Direct books
    # already built this exact index from the current board for matching.
    if subj is None:
        subj = subjects(recs)
    board_subjects = sum(len(group) for group in subj.values())
    covered = len({(r["event"]["id"], r["player"]["key"], r["market"]["stat"], _per(r["market"]["period"])) for r in out})
    cov.update(board_subjects=board_subjects, covered_subjects=covered,
               coverage_pct=round(100.0 * covered / board_subjects, 1) if board_subjects else None,
               median_staleness_s=round(statistics.median(ages), 1) if ages else None)
    doc = {"sport": sport, "book": pid, "label": label, "kind": kind, "rules": p.get("rules") or {},
           "feed": {"state": feed_state, "at": _iso(feed_at), "stale_after_s": stale_after},
           "platforms": {pid: {"label": label, "short": p.get("short"), "slip": False, "kind": kind,
                                 "price_comparable": p.get("price_comparable", True), "price_label": p.get("price_label"),
                                 "price_chance": p.get("implied_chance") == "price",
                                 **({"graded": True} if p["source"] == "direct" and _dfs_on(pid) else {})}},
           "records": out if feed_state in ("ok",) or p["source"] != "direct" else [], "coverage": cov}
    if cut_doc:
        doc["cut"] = cut_doc
    return 200, doc


def _quote_row(pid, label, kind, sport, got, k, b, t, now, read, own, cov):
    """One sports-service book quote as this tab's row (derive + bt-1210's own record, else po-1204's age hold)."""
    over = {"offered": _num(b.get("over")) is not None, "payout": _num(b.get("over")), "price": _num(b.get("over"))}
    under = {"offered": _num(b.get("under")) is not None, "payout": _num(b.get("under")), "price": _num(b.get("under"))}
    r = derive(pid, label, kind, sport, got, b.get("line"), over, under, None, t, k, read=read, variant=b.get("variant"))
    if own is not None:                    # bt-1210: the All board's own read of this book and line, else po-1204's age hold
        if own.get(k):
            use_own(r, own[k], b.get("variant"))
            cov["own_record"] = cov.get("own_record", 0) + 1
        elif price_old(r, t, now):
            cov["price_old"] = cov.get("price_old", 0) + 1
    plat = b.get("platform")
    if plat != pid:                        # The Odds API: each book keeps its own name
        r["offer"]["platform_label"] = (b.get("platform_label") or plat) + " · The Odds API"
    cov["same_line"] += r["extra"]["same_line_as"] is not None
    import payout_modifiers
    payout_modifiers.attach(r)             # pmod-1: rebuilt after use_own / price_old changed the side or withheld the chance
    return r


# ------------------------------------------------------------------------------------- rows the board's cap left out
# audit-nbacap-1210 (live audit 2026-12-10 ~18:30Z: the NBA board held 7,000 rows and left 7,261 book quotes out - BetRivers 403,
# Bovada 2,554, FanDuel 305, Polymarket 3,331, Unibet 668). The main board stays at MAX_RECORDS (memory, browser payload); a
# sportsbook's own tab reads that book's left-out rows from the snapshot's compressed copy (workspace_sports._cut_pack), CUT_PAGE
# rows per read with an offset cursor, each built exactly as a row the board kept (the board's own record of that line, holds
# included). Only rows this tab would show: the book's quote is fresh, its prop is on the board, and the tab does not already
# list that line. One shared build per (sport, book, cursor) every TTL s.
CUT_PAGE = 250
CUT_PAGES_MAX = 400                                # cursor bound: 100,000 rows, far above any slate


def _sports_platforms(s, pid):
    return [plat for plat in ((s or {}).get("cut") or {}) if platform_of(pid, plat)]


def _shown_keys(s, pid):
    """(platform, event, player key, stat, scope, line) of every line this book's tab lists from the board itself."""
    quotes, _ = book_quotes(s, pid)
    keys = {k for k, _, _ in quotes}
    for (plat, _), x in (s.get("index") or {}).items():
        if plat not in PICKEM and platform_of(pid, plat):
            keys.add((plat, x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"), x.get("l")))
    return keys


def _cut_eligible(s, pid, p, now, shown):
    """[(key, doc, market, quote, view)] of this book's left-out rows its tab would show, most useful first (cheap: no record
    is built). A stale quote, a prop with no line on the board, or a line the tab already lists is not counted."""
    import workspace_sports as ws
    if not s or not s.get("cut"):
        return []
    props, out, seen = s.get("props") or {}, [], set(shown)
    for plat in _sports_platforms(s, pid):
        rows, view = ws.cut_rows(s, plat)
        for d, m, q in rows:
            if q.get("l") is None:
                continue
            scope = (m.get("k") or "").rsplit("|", 1)[-1] or "full_game"
            k = (plat, m.get("e"), ws._norm(m.get("pid")), m.get("st"), scope, q.get("l"))
            if k in seen or (m.get("e"), k[2], m.get("st"), scope) not in props:
                continue
            t = quote_time(q.get("t"))
            ev = (d.get("events") or {}).get(m.get("e")) or {}
            if not 0 < t <= now or now - t > quote_stale_after(p["feed"], [{"event": {"start_utc": ev.get("start_utc")}}], now):
                continue
            seen.add(k)
            out.append((k, d, m, q, view))
    return out


def cut_page(srv, sport, pid, cursor):
    """(status, body bytes): CUT_PAGE of this book's left-out rows from offset `cursor` on its tab, with the count."""
    def compute():
        p = bp.providers()[pid]
        if p.get("source") != "sports_service" or sport not in ("nba", "nfl"):
            return 404, json.dumps({"error": "not found"}).encode()
        doc = build_cut_page(srv, sport, pid, cursor)
        if doc is None:
            return 503, json.dumps({"error": "board_unavailable"}).encode()
        return 200, json.dumps(doc, default=str, separators=(",", ":")).encode()
    import units_all
    return srv.shared(("ws_books_cut", sport, pid, cursor, units_all.key()) + (() if own_on() else ("own-off",)), compute, ttl=TTL)


def build_cut_page(srv, sport, pid, cursor, now=None, limit=CUT_PAGE):
    """-> {sport, book, records, cut: {available_cut, next}} or None when the sport's board is unavailable."""
    import workspace_sports as ws
    now = time.time() if now is None else now
    p = bp.providers()[pid]
    label, kind = p["label"], p["kind"]
    recs, s = records(srv, sport)
    if recs is None:
        return None
    elig = _cut_eligible(s, pid, p, now, _shown_keys(s, pid))
    page = elig[cursor:cursor + limit]
    props, read, cov, out = s.get("props") or {}, reader(srv, sport, s), {"same_line": 0}, []
    recs_memo = {}
    now_dt = datetime.fromtimestamp(now, timezone.utc)
    for k, d, m, q, view in page:
        q = ws.price_age_hub(sport, q, now_dt)[0] if ws.price_age_hub_on() else q    # po-1204 at this read's clock
        rec, x = ws.record_of(sport, d, m, q, view)
        ws.board_parity.attach(rec)
        pk = (x.get("e"), x.get("pkey"), x.get("st"), x.get("scope"))
        got = recs_memo.get(pk)
        if got is None:
            got = recs_memo[pk] = _recs_of(s, props, x)
        if not got:
            continue
        o = rec["offer"]
        b = {"platform": k[0], "line": o["line"], "variant": x.get("variant"), "seen_at": o.get("seen_at"),
             "over": o.get("over", {}).get("price") if o.get("over", {}).get("offered") else None,
             "under": o.get("under", {}).get("price") if o.get("under", {}).get("offered") else None}
        own = {k: [{"variant": x.get("variant"), "rec": json.dumps(rec, default=str, separators=(",", ":")).encode()}]} if own_on() else None
        out.append(_quote_row(pid, label, kind, sport, got, k, b, _ts(o.get("seen_at")), now, read, own, cov))
    nxt = cursor + len(page)
    return {"sport": sport, "book": pid, "label": label, "records": out,
            "cut": {"cursor": cursor, "available_cut": len(elig), "next": nxt if nxt < len(elig) else None, "page": CUT_PAGE}}


def cut_record(srv, sport, pid, oid):
    """The tab row with this offer id among the book's left-out rows (a card opened from a paged row), or None."""
    p = bp.providers().get(pid) or {}
    if p.get("source") != "sports_service" or sport not in ("nba", "nfl") or not str(oid).startswith("x-"):
        return None
    recs, s = records(srv, sport)
    if recs is None or not s.get("cut"):
        return None
    elig = _cut_eligible(s, pid, p, time.time(), _shown_keys(s, pid))
    for n, (k, *_rest) in enumerate(elig):
        if "x-" + _sha(pid, k)[:24] == oid:
            doc = build_cut_page(srv, sport, pid, n, limit=1)
            hit = next((r for r in (doc or {}).get("records") or [] if r["offer"]["offer_id"] == oid), None)
            if hit is not None:
                return hit
    return None


def _dfs_on(pid):
    import dfs_platforms
    return dfs_platforms.on(pid)


def _dfs_board_row(srv, sport, s):
    """dfs-1: board_row(base record) -> the CS2 board's saved grade of that record (its stake cap), else None."""
    def board_row(base):
        if sport != "cs2":
            return None
        o = (base or {}).get("offer") or {}
        x = ((s or {}).get("index") or {}).get((o.get("platform"), str(o.get("offer_id"))))
        return (getattr(srv, "BOARD", None) or {}).get((x or {}).get("id")) if x else None
    return board_row


# ------------------------------------------------------------------------------------- the game log and the saved distribution

HISTORY_BUDGET_S = 1.0                            # one build reads uncached CS2 game logs this long at most; the rest come from the cache


def _hist_of(ser, line, opponent):
    """L5 / L10 / L20 / avg (and H2H / Season with SCOUT_BOARD_H2H) at this line from one newest-first game log, or None."""
    import workspace_h2h
    if not ser or not isinstance(line, (int, float)):
        return None

    def tally(n):
        w = ser[:n]
        o = sum(1 for g in w if g["value"] > line)
        u = sum(1 for g in w if g["value"] < line)
        return {"over": o, "under": u, "push": len(w) - o - u, "n": len(w)}
    last = [g["value"] for g in ser[:10]]
    out = {"l5": tally(5), "l10": tally(10), "l20": tally(20), "avg": round(sum(last) / len(last), 1), "recent": None}
    if workspace_h2h.board_enabled():
        # NBA / NFL seasons cross the calendar year: the season of the newest played game, as the board's own SZN column counts it
        season = _sports_season(ser, line) if ser and "season" in ser[0] else workspace_h2h.board_season(ser, line)
        out.update(h2h=workspace_h2h.board_h2h(ser, opponent, line), season=season)
    return out


def series_of(srv, sport, s, base, budget=None):
    """(newest-first game log of this board record's player / stat / maps, the board's index row); (None, row) when not known now.
    CS2: the HLTV year workspace_api reads for /line (cached and shared); past `budget` only what is already cached. LoL: the
    snapshot's own series (no I/O)."""
    o = (base or {}).get("offer") or {}
    x = ((s or {}).get("index") or {}).get((o.get("platform"), str(o.get("offer_id"))))
    if x is None:
        return None, None
    if sport == "cs2":
        import workspace_api as api
        peek = budget is not None and time.monotonic() > budget
        try:
            doc = api._history(srv, x, full=True, peek=peek) or {}
        except Exception:                          # noqa: BLE001 - no game log now: the counts are left out, never zero
            doc = {}
        ser = [g for g in doc.get("ser") or [] if isinstance(g.get("value"), (int, float))]
        return (ser or None), x
    if sport == "lol":
        import workspace_lol
        return (workspace_lol.series_values(((s or {}).get("series") or {}).get(x.get("pid")), x.get("stat"), x.get("scope"),
                                            workspace_lol._bo((x.get("member") or {}).get("best_of"))) or None), x
    if sport in ("nba", "nfl"):
        return sports_series(srv, sport, x, budget), x
    return None, x


def sports_series(srv, lg, x, budget=None):
    """NBA / NFL (card-why 2026-11-06): the player's newest-first played games for this stat (full game only), each with its
    season, from the SAME shared player file the research card reads (workspace_sports._player, one upstream read per player
    per PLAYER_TTL for every member). Past `budget` only what is already cached; None when not known now (no counts shown)."""
    import workspace_api as api
    import workspace_sports as ws
    pid, stat = x.get("pid"), x.get("st")
    if x.get("scope") != "full_game" or not stat or not ws._PID_RE.match(str(pid or "")):
        return None
    try:
        if budget is not None and time.monotonic() > budget:
            doc = api._peek_shared(srv, ("ws_sp_file", "/api/sports/history", lg, pid))
        else:
            doc = ws._player(srv, lg, pid, "/api/sports/history")
    except Exception:                              # noqa: BLE001 - no game log now: the counts are left out, never zero
        doc = None
    out = []
    for g in (doc or {}).get("games") or []:
        v = (g.get("values") or {}).get(stat)
        if g.get("played") and isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append({"date": game_day(g.get("start_utc"), lg), "opponent": g.get("opponent") or "", "value": v, "season": g.get("season"),
                        "_n": len((doc or {}).get("games") or [])})
    return out or None


def _sports_season(ser, line):
    """{over, under, push, n, season} over the newest played game's season, or None when the saved file may not hold the whole
    season (the file keeps the newest RESEARCH_MAX_GAMES games: a full file of one season could be cut short)."""
    import workspace_sports as ws
    season = ser[0].get("season") if ser else None
    if season is None:
        return None
    vals = [g["value"] for g in ser if g.get("season") == season]
    full = (ser[0].get("_n") or 0) >= ws.RESEARCH_MAX_GAMES and all(g.get("season") == season for g in ser)
    if not vals or full:
        return None
    return {"over": sum(v > line for v in vals), "under": sum(v < line for v in vals), "push": sum(v == line for v in vals), "n": len(vals), "season": str(season)}


def chance_of(srv, sport, x, line):
    """Grader's chance at this line from the board row's saved distribution (line_chance), or None."""
    import line_chance
    if x is None:
        return None
    if sport == "cs2":
        import workspace_api as api
        if api._role_held(x):
            return None
        g = (getattr(srv, "BOARD", None) or {}).get(x.get("id")) or {}
        if not g.get("dist"):
            return None
        return line_chance.cs2_at(dict(x, dist=g["dist"], perf_on=g.get("perf_on")), line)
    if sport == "lol":
        return line_chance.lol_at(x.get("lam"), x.get("nb"), x.get("fc_line") if x.get("fc_line") is not None else x.get("line"),
                                  x.get("po"), x.get("pu"), line)
    return None


def reader(srv, sport, s):
    """read(base record, line) for derive(): (chance at the line, history at the line). One read budget per build."""
    budget = time.monotonic() + HISTORY_BUDGET_S

    def read(base, line):
        try:
            ln = float(line)
        except (TypeError, ValueError):
            return None, None
        ser, x = series_of(srv, sport, s, base, budget)
        opp = (base.get("player") or {}).get("opponent")
        hist = _hist_of(ser, ln, opp)
        if sport == "cs2" and hist and "h2h" in hist and x is not None:   # the CS2 card's H2H rule (roster core, h2h_core)
            import workspace_api as api
            hh = api._core_h2h(srv, x, opp, ln, board=True, peek=time.monotonic() > budget)
            hist["h2h"] = None if hh is api.CORE_PENDING else hh                  # core not read yet: no count, never a name-only one
        return chance_of(srv, sport, x, ln), hist
    return read


_BY_ID = {}                                       # (sport, pid) -> (original bytes, {offer id: byte range})
_ID_LOCKS = {}                                    # one lock per supported sport / provider
_BY_PROP = {}                                     # (sport, pid) -> (body bytes, {prop key: [line rows]}) of the last book board parsed


def _prop_key(r):
    e, p, m = r.get("event") or {}, r.get("player") or {}, r.get("market") or {}
    return "|".join(str(x) for x in (e.get("id"), p.get("key"), m.get("stat"), m.get("period")))


def prop_lines(srv, sport, rec):
    """Every enabled direct extra book's (Sleeper, Dabble) current lines for this board record's event / player / stat / period:
    [{"platform", "platform_label", "line", "line_type", "over", "under"}] (over / under: is that side offered). Site audit 2026-11-06 N9: the Ask tab's "better line elsewhere" answer
    named only the board's own books. Read from each book's shared board build, indexed once per build (no request per question);
    a book whose feed is not current lists nothing (its lines are off the board too)."""
    key, out = _prop_key(rec), []
    for pid in bp.enabled_ids():
        p = bp.providers().get(pid) or {}
        if p.get("source") != "direct" or sport not in (p.get("sports") or ()) or p.get("board_only"):
            continue                               # dfs-2 boards (Splash, EPICK) stay on their own tab only
        try:
            st, body = board(srv, sport, pid)
        except Exception:                          # noqa: BLE001 - one book failing never hides the others
            continue
        if st != 200:
            continue
        now = time.time()
        out.extend({k: v for k, v in x.items() if k != "lock"} for x in _props_of(sport, pid, body).get(key, ()) if x["lock"] is None or x["lock"] > now)
    return out


_PROP_LOCK = threading.Lock()


def _note_props(sport, pid, body, doc):
    """The prop index of one book board build, made inside board()'s single-flight compute (review of N9: every Ask question
    arriving just after a rebuild parsed the whole book board again, one parse per concurrent request)."""
    idx = {}
    if (doc.get("feed") or {}).get("state") == "ok":
        for r in doc.get("records") or ():
            if (r.get("event") or {}).get("status") == "started":
                continue
            o = r.get("offer") or {}
            idx.setdefault(_prop_key(r), []).append({"platform": o.get("platform"), "platform_label": o.get("platform_label"),
                                                     "line": o.get("line"), "line_type": (r.get("market") or {}).get("line_type") or "standard",
                                                     **{s: (o.get(s) or {}).get("offered") is True for s in ("over", "under")},
                                                     "lock": _lock_epoch(r)})
    _BY_PROP[(sport, pid)] = (body, idx)


def _props_of(sport, pid, body):
    """The prop index of this body: the one noted at build; a body this process did not note (after reset) is parsed once, by one
    thread, while the others wait for that copy."""
    c = _BY_PROP.get((sport, pid))
    if c and c[0] is body:
        return c[1]
    with _PROP_LOCK:
        c = _BY_PROP.get((sport, pid))
        if not c or c[0] is not body:
            _note_props(sport, pid, body, json.loads(body))
            c = _BY_PROP[(sport, pid)]
        return c[1]


def _id_offsets(body):
    """Walk our book JSON one record at a time. No second board tree is kept.

    Use the standard decoder to find the end of each value, including embedded
    arrays and strings. The normal wire format is ASCII. UTF-8 bodies need a
    character-to-byte adjustment for names containing non-ASCII characters.
    """
    text = body.decode("utf-8")
    ascii_only = text.isascii()
    read = json.JSONDecoder().raw_decode
    space = json.decoder.WHITESPACE.match
    i = space(text, 0).end()

    def after(pos, expected):
        if text[pos:pos + 1] != expected:
            raise ValueError("invalid book board")
        return space(text, pos + 1).end()

    i = after(i, "{")
    while text[i:i + 1] != "}":
        name, i = read(text, i)
        i = after(space(text, i).end(), ":")
        if name == "records":
            break
        _, i = read(text, i)
        i = space(text, i).end()
        if text[i:i + 1] != "}":
            i = after(i, ",")
    else:
        return {}
    i = after(i, "[")
    index = {}
    prev = byte = 0
    while text[i:i + 1] != "]":
        rec, end = read(text, i)
        if ascii_only:
            lo, hi = i, end
        else:
            lo = byte + len(text[prev:i].encode())
            hi = lo + len(text[i:end].encode())
            prev, byte = end, hi
        index[rec["offer"]["offer_id"]] = (lo, hi)
        i = space(text, end).end()
        if text[i:i + 1] != "]":
            i = after(i, ",")
    return index


def record_by_id(srv, sport, pid, oid):
    """(status, record or None) of one extra-book line on the shared book board."""
    st, body = board(srv, sport, pid)
    if st != 200:
        return st, None
    key = (sport, pid)
    c = _BY_ID.get(key)
    if not c or c[0] is not body:
        import background_turn
        with _ID_LOCKS.setdefault(key, threading.Lock()):
            c = _BY_ID.get(key)
            if not c or c[0] is not body:
                with background_turn.allocation(max(8, math.ceil(6 * len(body) / 1e6))) as admitted:
                    if not admitted:
                        return 503, None
                    c = _BY_ID[key] = (body, _id_offsets(body))
    span = c[1].get(oid)
    # Only the requested record is mutable and belongs to this caller alone.
    hit = json.loads(body[span[0]:span[1]]) if span is not None else None
    if hit is None and sport in ("nba", "nfl"):
        hit = cut_record(srv, sport, pid, oid)     # audit-nbacap-1210: a row paged in from the cap's left-out rows
    return 200, hit


def line_doc(srv, sport, pid, oid):
    """(status, doc): an extra book's line opens the board player's research doc (history, stats, H2H, books, Ask) at its OWN line.
    The record is the extra line's own (its line and price, and Grader's chance at that line or none); the history series is the
    player's game log, so every count is at the line shown. No letter and no stake (unchanged rule)."""
    import workspace_api as api
    import workspace_h2h
    st, rec = record_by_id(srv, sport, pid, oid)
    if st != 200:
        return 503, {"error": "line_unavailable"}
    if rec is None:
        return 404, {"error": "not found"}
    if (rec.get("extra") or {}).get("line_only"):      # all-props-1222: a stat no app lists has no app card to open
        import book_tabs
        return 200, book_tabs.card(rec)
    base = (rec.get("extra") or {}).get("base") or {}
    got = api._line_for(srv, sport, base.get("platform"), str(base.get("offer_id")))
    api.std_ready(srv, sport)
    got = got if got is None else api._held_card(sport, base.get("platform"), str(base.get("offer_id")), got)   # sa-1221
    if got is None or got[0] != 200:
        return 404, {"error": "not found"}
    doc = json.loads(got[1])
    recs, s = records(srv, sport)
    idx_entry = ((s or {}).get("index") or {}).get((base.get("platform"), str(base.get("offer_id"))))
    if idx_entry and idx_entry.get("rec"):
        brec = idx_entry["rec"] if isinstance(idx_entry["rec"], dict) else json.loads(idx_entry["rec"])   # the newer leagues keep it parsed
    else:
        brec = next((r for r in recs or [] if r["offer"]["platform"] == base.get("platform") and str(r["offer"].get("offer_id")) == str(base.get("offer_id"))), None)
    ser, bx = series_of(srv, sport, s, brec) if brec else (None, None)
    line, same = rec["offer"]["line"], bool((rec.get("extra") or {}).get("same_line_as"))
    h = rec.get("history_newest") or rec.get("history") or {}
    hist = dict(doc.get("history") or {}, tally=h.get("l10"))
    if h.get("avg") is not None:
        hist["avg"] = h["avg"]
    if ser:
        hist["series"] = [{k: v for k, v in g.items() if not k.startswith("_") and k != "season"} for g in ser[:20]]
    doc["history"] = hist
    if not same:
        doc["forecast"] = None                     # no forecast was saved at this line; a chance shown is read from the distribution
    old = doc.get("h2h")
    if ser and sport == "cs2" and bx is not None:     # the CS2 card's H2H rule (roster core, h2h_core), at this line
        doc["h2h"] = api._core_h2h(srv, bx, rec["player"].get("opponent"), line, team_core=True)
    elif ser:
        doc["h2h"] = workspace_h2h.h2h(ser, rec["player"].get("opponent"), line)
    elif old:
        vals = [g["value"] for g in old.get("series") or [] if isinstance(g.get("value"), (int, float))]
        doc["h2h"] = dict(old, over=sum(v > line for v in vals), under=sum(v < line for v in vals), push=sum(v == line for v in vals))
    o = rec["offer"]
    doc["books"] = list(doc.get("books") or []) + [{"platform": o["platform"], "platform_label": o["platform_label"], "row_id": o["offer_id"], "key": rec["key"],
                                                    "line": line, "line_type": "standard", "over": o["over"], "under": o["under"], "seen_at": o.get("seen_at"),
                                                    "scout_side": rec["scout"].get("side"), "p_side": rec["scout"].get("p_side"),
                                                    # dfs-1: a graded platform row's card shows the board row's own letter
                                                    "grade": rec["scout"].get("grade") if (rec.get("extra") or {}).get("graded") else None}]
    if o.get("expires_at"):
        doc["books"][-1]["expires_at"] = o["expires_at"]
    doc["market"] = {"available": False, "reason": f"{o['platform_label']} prices are not used for a market chance."}
    doc["record"] = rec
    doc.pop("grade_inputs", None)                  # "Behind the grade" is the board line's own block: this line has no letter or stake
    doc.pop("line_vs_usual", None)                 # lu-1: the board line's usual line is its own platform's; this book's line is not compared with it
    return 200, doc


_LINES = {}                                       # (sport, pid) -> (body, state, lock epochs, feed at[, built, valid until, counters])
HEALTHY = ("ok", "empty", "not_offered")          # feed states whose record count is a real answer (0 included)


def _lock_epoch(r):
    """First hard boundary. A declared but unreadable time cannot authorize a quote.
    None means no time supplied, while zero means definitely closed.
    """
    event, offer = r.get("event") or {}, r.get("offer") or {}
    if (not isinstance(event, dict) or not isinstance(offer, dict)
            or event.get("started") or event.get("locked")
            or event.get("status") not in (None, "scheduled", "pregame", "upcoming")):
        return 0.0
    end = None
    previous = None
    for raw in (event.get("start_utc"), event.get("lock_utc"), offer.get("expires_at")):
        if raw is None or raw == previous:
            continue
        try:
            t = _ts(raw)
        except (OverflowError, OSError, TypeError, ValueError):
            return 0.0
        if t is None or isinstance(raw, bool) or not 0 < t < 253402300800:
            return 0.0
        previous = raw
        end = min(end, t) if end is not None else t
    if offer.get("platform") == "dabble" and offer.get("seen_at") is not None:
        try:
            seen = _ts(offer["seen_at"])
        except (OverflowError, OSError, TypeError, ValueError):
            return 0.0
        if seen is None or not 0 < seen < 253402300800:
            return 0.0
        end = min(end, seen + 900) if end is not None else seen + 900
    return end


def _app_deadline(record, now=None):
    """First hard end of an NBA/NFL pick'em price, in UTC epoch seconds.

    A listing confirmation doesn't refresh an older payout. Retain the
    event boundary for older snapshots with no quote field, but reject
    invalid supplied clocks. Callers with a read clock also reject future
    observations and already expired lines.
    """
    import workspace_sports as ws
    end = _lock_epoch(record)
    if not end:
        return 0.0
    offer = record.get("offer") or {}
    if any(offer.get(k) for k in ("closed", "locked", "suspended")):
        return 0.0
    for raw, lifetime in ((offer.get("seen_at"), ws.STALE_S), (record.get("inventory_until"), 0)):
        if raw is None:
            continue
        try:
            t = _ts(raw)
        except (OverflowError, TypeError, OSError, ValueError):
            return 0.0
        if t is None or isinstance(raw, bool) or not 0 < t < 253402300800:
            return 0.0
        if lifetime and now is not None and t > now:
            return 0.0
        end = min(end, t + lifetime)
    return end if now is None or now < end else 0.0


def comparison_ref(oid):
    """Only a sealed board reference is suitable for the optional counter."""
    return (isinstance(oid, str) and re.fullmatch(r"s-[0-9a-f]{24}", oid) is not None
            and os.getenv("SCOUT_BOOK_UNION_1228", "1") == "1")


def comparison_refs(sport, pid, n, now):
    """Subset of this open count the board can see as comparisons too.

    Sparse indices reference the lock epochs already counted by open_lines.
    Never make another board read or hold a second copy of a quote.
    """
    if not n or sport not in ("nba", "nfl"):
        return ()
    c = _LINES.get((sport, pid))
    if not c or len(c) < 8 or c[1] != "ok":
        return ()
    clocks = c[2]
    if sum(1 for t in clocks if t is None or t > now) != n:
        return ()
    return [oid for i, oid in c[7] if clocks[i] is None or clocks[i] > now]


def _note_lines(sport, pid, body, doc, *, restored=False):
    feed = doc.get("feed") or {}
    locks = [_lock_epoch(r) for r in doc.get("records") or []]
    note = (body, feed.get("state"), locks, feed.get("at"))
    # Only a real build can stamp a summary. Recounting an old cached body
    # cannot give it a new lifetime. Never hold a second body or any records.
    cov = doc.get("coverage") or {}
    if not restored and "board_subjects" in cov and "covered_subjects" in cov:
        built = time.time()
        counters = {k: cov[k] for k in ("offers", "matched", "same_line", "stale", "with_history",
                    "line_chance", "board_subjects", "covered_subjects", "coverage_pct", "median_staleness_s")
                    if k in cov and (cov[k] is None or type(cov[k]) in (float, int))}
        end = min((t for t in locks if t is not None and t > built), default=built + TTL)
        stamp = _ts(feed.get("at"))
        if stamp and type(feed.get("stale_after_s")) in (float, int):
            end = min(end, stamp + feed["stale_after_s"])
        note += (built, min(end, built + TTL), counters)
    if sport in ("nba", "nfl") and pid in ("fanduel", "betrivers", "unibet_au", "bovada"):
        # An older cached board may predate the link. Treat it as unlinked.
        refs = [(i, oid) for i, r in enumerate(doc.get("records") or [])
                if (oid := (r.get("extra") or {}).get("comparison_ref"))
                and comparison_ref(oid) and r.get("sport") == sport
                and r["offer"].get("platform") == pid
                and r["offer"].get("offer_id") == "x-" + _sha(pid, oid)[:24]]
        if refs:
            note += ((0, 0, {}) if len(note) == 4 else ()) + (refs,)
    _LINES[(sport, pid)] = note


def withdrawn(pid):
    """A verified withdrawal beats a cached quote. The poller stays enabled."""
    return pid == "epick" and bp.state(pid).get("withdrawn") is True


def board(srv, sport, pid):
    """Shared single-flight copy: (status, body bytes). Each build also notes its feed state and record lock times, so open_lines
    counts without parsing the body again."""
    def compute():
        st, doc = build(srv, sport, pid)
        body = json.dumps(doc, default=str, separators=(",", ":")).encode()
        if st == 200:
            _note_lines(sport, pid, body, doc)
            _note_props(sport, pid, body, doc)
        return st, body
    import dfs_platforms
    import units_all
    # bt-1210 rollback (SCOUT_BOOK_TAB_OWN=0) builds under its own key, so a toggle never serves the other copy
    key = ("ws_books", sport, pid, units_all.key()) + (() if own_on() else ("own-off",)) + dfs_platforms.key(pid)
    if pid == "dabble":
        return bp.shared_with_dabble(srv, key, compute, (sport,), ttl=TTL)
    if withdrawn(pid):
        return 404, b'{"error":"not found"}'
    result = srv.shared(key, compute, ttl=TTL, stale=TAB_STALE_S)
    return (404, b'{"error":"not found"}') if withdrawn(pid) else result


def open_lines(srv, sport, pid, now=None):
    """Lines of one extra book on one sport whose match has not started (the hub board's own started rule: status started, or lock /
    start time passed), or None when that is unknown right now: the board build failed (e.g. 503 while the sport's board snapshot is
    missing) or the feed is not healthy (starting, failing, stale). None is never the same as 0 (transient-failure rule)."""
    now = time.time() if now is None else now
    if _serves(sport, pid):                        # all-props-1222: counted from the matched rows, no 3 MB tab built for a number
        import book_tabs
        return book_tabs.open_count(srv, sport, pid, now)
    if pid == "draftkings":
        import workspace_draftkings
        return workspace_draftkings.open_count(srv, sport, now)
    st, body = board(srv, sport, pid)
    if st != 200:
        return None
    c = _LINES.get((sport, pid))
    if not c or c[0] is not body:                  # a body built before this process noted it: parse once and note it
        _note_lines(sport, pid, body, json.loads(body), restored=True)
        c = _LINES[(sport, pid)]
    if c[1] not in HEALTHY:
        return None
    return sum(1 for t in c[2] if t is None or t > now)


def feed_note(sport, pid):
    """(feed state, feed at ISO) noted beside the last good build of this book and sport (open_lines makes / reads that build), or
    (None, None). audit-books-1210: the Sportsbooks page's coverage table says why a book shows nothing (its feed state) and when it
    was last read (a direct feed's last good read, a sports-service book's newest quote read). No build and no parse here."""
    c = _LINES.get((sport, pid))
    return (c[1], c[3]) if c and len(c) > 3 else (None, None)


def coverage(srv, sports=("cs2", "lol", "nba", "nfl"), *, now=None):
    """Admin only. Never create a tab or parse member data for a diagnostic."""
    now = time.time() if now is None else now
    out = {}
    for pid in bp.enabled_ids():
        provider = bp.providers()[pid]
        for sport in provider["sports"]:
            if sport not in sports:
                continue
            note = _LINES.get((sport, pid))
            by_sport = out.setdefault(pid, {})
            by_sport[sport] = {"error": "no_recent_summary"}
            if not note or len(note) < 7 or note[1] not in HEALTHY or not note[4] <= now < note[5]:
                continue
            if provider.get("source") == "direct":
                state = bp.state(pid)
                if (state.get("withdrawn") or _iso(state.get("at")) != note[3]
                        or bp.freshness(state, provider["feed"], now) != note[1]):
                    continue
            by_sport[sport] = dict(note[6], measured_at=_iso(note[4]))
    return out
