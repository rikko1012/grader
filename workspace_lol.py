"""Research workspace, League of Legends: the member board, research, checks, settlement and results.

This module never imports lol (lol/tests/test_lol_isolation.py). It reads what the LoL worker writes, the way server.py does:
server.lol_member_board() for the member's own view of each line, the worker's board.json for the ids that view leaves out (those
stay on the server and never reach a page), and lol.db read-only for past games and settled results.

One snapshot per board.json write, single flight. Past games are read once per snapshot, one indexed read per player on the board,
behind one connection. Settlement is the LoL worker's own lol_settlements row for the receipt's platform, market and line: this
module only says which side of it the member took. The stake is the member row's own (ua-1 on: the grade's stake, Lean 0.5U, with the
model's own 0 kept as units_model; ua-1 off: 0 units)."""
import board_parity
import research_trends
import card_grade_inputs
import esports_stale
import hashlib
import letter_containment
import offer_sides
import workspace_h2h
import workspace_lol_fantasy
import workspace_points
from history_point import ud_esports, ud_prices
import json
import math
import os
import re
import sqlite3
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

PERIOD = {"Map 1": ("map1", "Map 1", (1,)), "Maps 1-2": ("maps12", "Maps 1-2", (1, 2)), "Maps 1-3": ("maps13", "Maps 1-3", (1, 2, 3))}
LETTERS = ("A+", "A", "A-", "B+", "B", "B-")
LABEL = {"underdog": "Underdog", "prizepicks": "PrizePicks"}
SIDE = {"Over": "over", "Under": "under"}
BOARD_TTL, RESULTS_TTL, FORECAST_TTL = 5, 300, 60
QUOTE_MAX_AGE_S = 900                   # lol/center/forecast.slip_check: a line not re-read within 15 minutes is not checked
HISTORY_DAYS = 400
HISTORY_GAMES = 90                      # games read per player: enough for 20 series of up to five games
SERIES_KEEP = 24
DB_SLOTS = 3
RESEARCH_KEYS = ("role", "opponent", "event", "best_of", "scope_games", "recent_games", "recent_per_game", "median", "team_win", "drivers",
                 # the classic LoL card's panels (owner 2026-11-09: the hub card shows them too) - the member board row's own values
                 "factors", "not_modelled", "line_type_note", "line_seen", "line_checked", "forecast_at", "range80")
_DB = threading.BoundedSemaphore(DB_SLOTS)


def _empty():
    return {"at": 0.0, "mtime": None, "body": None, "index": {}, "props": {}, "feeds": {}, "series": {}, "gen": 0}


_SNAP = _empty()


def reset():
    """Tests: forget the board."""
    _SNAP.clear()
    _SNAP.pop("publication_watch", None)
    _SNAP.update(_empty())
    with _MOVES_LOCK:
        _MOVES.clear()


class Down(Exception):
    """A LoL file could not be read. Nothing is decided on it: the caller keeps what it has."""


def _ts(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _hash(*fields):
    return hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:16]


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _open(srv, name="lol.db"):
    path = Path(srv.LOL_CENTER) / name
    if not path.exists():
        raise Down(name)
    import sqlite_ro                 # escaped read-only file URI (finding E)
    con = sqlite_ro.ro_connect(path, timeout=2)
    con.row_factory = sqlite3.Row
    return con


def _canonical(con, eid):
    """lol/center/store.canonical_id, read-only: the surviving id of an id that was merged."""
    seen = set()
    while eid and eid not in seen:
        seen.add(eid)
        r = con.execute("SELECT v FROM meta WHERE k = ?", (f"merged:{eid}",)).fetchone()
        if not r:
            return eid
        try:
            eid = json.loads(r[0])
        except ValueError:
            return eid
    return eid


def _value(stat, g):
    """lol/center/settle._value for one game."""
    if stat == "fantasy_points":
        cents = ud_esports.cents(*(g.get(k) for k in ("kills", "deaths", "assists", "cs")))
        return None if cents is None else cents / 100
    return g.get(stat)


def read_series(con, pids):
    """{pid: newest-first series of one player}, each {date, opponent, games: {game_n: stats}, best_of}. Remade and forfeited games and
    unfinished series are left out: a value here is one the settlement would have counted."""
    since = (datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    out, names = {}, {}
    if not pids:
        return out
    # Older card databases have no champion art or terminal scores. Require
    # exact series and slot identity whenever a game carries those columns.
    cols = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
            for t in ("c_player_games", "c_games", "c_series")}
    match = "g.gid = p.gid" + "".join(f" AND g.{k} = p.{k}" for k in ("sid", "game_n") if k in cols["c_games"])
    if "nullified" in cols["c_series"]:
        match += " AND NOT COALESCE(s.nullified, 0)"
    if "first_game_utc" in cols["c_series"]:
        match += (" AND julianday(p.start_utc)<julianday('now')"
                  " AND (s.first_game_utc IS NULL OR julianday(s.first_game_utc)<julianday('now'))")
    player_teams = {"tid", "opp_tid"} <= cols["c_player_games"]
    participants = ("p.tid" if player_teams else "NULL AS tid")
    for alias, table in (("s", "c_series"), ("g", "c_games")):
        for key in ("team1", "team2"):
            field = f"{alias}.{key}" if key in cols[table] else "NULL"
            participants += f", {field} AS {alias}_{key}"
    champ = "p.champion" if "champion" in cols["c_player_games"] else "NULL"
    scored = {"score1", "score2"} <= cols["c_series"]
    scores = "s.score1, s.score2" if scored else "NULL AS score1, NULL AS score2"
    sql = (f"SELECT p.sid, p.game_n, p.start_utc, p.kills, p.deaths, p.assists, p.cs, {champ} AS champion,"
           f" p.opp_tid, s.best_of, s.status, s.ff, g.remake, g.ff AS gff, {scores}, {participants} FROM c_player_games p "
           f"JOIN c_series s ON s.sid = p.sid JOIN c_games g ON {match} WHERE p.pid = ? AND p.start_utc >= ? "
           "ORDER BY p.start_utc DESC, p.sid DESC, p.game_n DESC, p.gid LIMIT ?")
    for pid in pids:
        rows = con.execute(sql, (pid, since, HISTORY_GAMES)).fetchall()
        by, order, seen = {}, [], set()
        for r in rows:
            if (r["status"] != "complete" or r["ff"] or r["gff"] or r["remake"]
                    or type(r["game_n"]) is not int or not 1 <= r["game_n"] <= 5):
                continue
            if player_teams:
                named = {r["tid"], r["opp_tid"]}
                pairs = [{r["s_team1"], r["s_team2"]}, {r["g_team1"], r["g_team2"]}]
                if any(pair != {None} and (len(named) != 2 or not all(named) or not all(pair)
                       or (pair != named and {_canonical(con, t) for t in pair} != {_canonical(con, t) for t in named}))
                       for pair in pairs):
                    continue
            if r["sid"] not in by:
                by[r["sid"]] = {"date": str(r["start_utc"])[:10], "opp": r["opp_tid"], "best_of": r["best_of"],
                                "sweep": (r["score1"], r["score2"]) in ((2, 0), (0, 2)), "games": {}}
                order.append(r["sid"])
            slot = (r["sid"], r["game_n"])
            if slot in seen:                 # two surviving game IDs for one map cannot identify the played one
                by[r["sid"]]["games"].pop(r["game_n"], None)
                continue
            seen.add(slot)
            by[r["sid"]]["games"][r["game_n"]] = {k: r[k] for k in ("kills", "deaths", "assists", "cs", "champion")}   # champion: card display only (cl-6)
        ser = [by[s] for s in order if by[s]["games"]][:SERIES_KEEP]
        for s in ser:
            o = s.pop("opp")
            if o not in names:
                n = con.execute("SELECT label FROM entities WHERE eid = ?", (_canonical(con, o),)).fetchone() if o else None
                names[o] = n[0] if n else ""
            s["opponent"] = names[o]
        out[pid] = ser
    return out


def series_values(series, stat, scope, best_of=None, champs=False):
    """Newest-first values of this stat on these maps: every game in scope that was played, the way a line settles. A best-of-one has
    no Maps 1-2, and Maps 1-3 needs a series that could reach three games. best_of = the LINE's series length: on a best-of-5 line games
    1-3 are always played, so only past series where all three were played count (a best-of-3 that ended 2-0 is a 2-game total and is
    left out); on a best-of-3 line (or unknown) a 2-0 best-of-3 still counts on two games, the way that line settles."""
    want = PERIOD[scope][2] if scope in PERIOD else None
    if want is None:
        return []
    out = []
    for s in series or []:
        games = {n: g for n, g in s["games"].items() if n in want}
        if len(want) == 3 and s.get("sweep") and 3 in games:
            continue
        if len(want) >= 2 and (s.get("best_of") == 1 or best_of == 1):
            continue
        if len(want) == 3 and (s.get("best_of") not in (3, 5) or best_of not in (None, 3, 5)):
            continue
        # A two-map sweep is the only complete short 1–3 result. A missing
        # middle game, substitution, or partial best-of-five is not a sweep.
        if len(games) != len(want) and not (
                len(want) == 3 and best_of in (None, 3) and s.get("best_of") == 3
                and set(games) == {1, 2} and s.get("sweep", True)):
            continue
        vals = [_value(stat, games[n]) for n in sorted(games)]
        if any(v is None for v in vals):
            continue
        total = sum(vals)
        out.append({"date": s["date"], "opponent": s.get("opponent") or "", "value": round(total, 2) if stat == "fantasy_points" else total, "values": vals, "maps": [f"Game {n}" for n in sorted(games)]})
        played = [games[n].get("champion") or None for n in sorted(games)] if champs else ()
        if any(played):                                 # cl-6, the card's line doc only: the champion he played in each counted game
            out[-1]["champs"] = played                  # (display only; the board, the books view and every tally never ask for it)
    return out


GRADE_ORDER = ("A+", "A", "A-", "B+", "B", "B-", "Lean Over", "Lean Under")     # the public record's LoL tier order


def _bo(v):
    """A line's series length as an int (5 / 3 / 1), or None when unknown."""
    try:
        return int(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _tally(values, line, n):
    w = values[:n]
    if not w:
        return None
    o = sum(1 for v in w if v["value"] > line)
    u = sum(1 for v in w if v["value"] < line)
    return {"over": o, "under": u, "push": len(w) - o - u, "n": len(w)}


def _payout(sides, name):
    for s in sides or []:
        if s.get("side") == name:
            try:
                return float(s["payout"]) if s.get("payout") is not None else None
            except (TypeError, ValueError):
                return None
    return None


def _offered(sides, name):
    return any(s.get("side") == name and s.get("offered") for s in sides or [])


def offer_rev(x, raw):
    if x.get("inventory_until"):
        link = raw["link"]
        return "d-" + _hash(x["key"], raw["line_id"], link["sid"], link["pid"], x["line"], x["sides"],
                            x["stat"], x["scope"], x["start"], x["best_of"], x["team"], x["opponent"], x["role"])
    return "d-" + _hash(x.get("platform"), raw.get("market_key"), x.get("line"), x.get("line_type"), x.get("sides"), x.get("start"))


def read_rev(x):
    return "r-" + _hash(x.get("pick_side"), x.get("p_over"), x.get("p_under"), x.get("grade"))


ONE_SIDED = ("Over only", "Under only")


def one_sided_reason(label):
    return f"{label}: Grader grades lines that offer both sides."


def record_of(x, raw, values):
    """One display record from one member row. Chances, grade and the 0U stake are the member row's own.
    os-1 (owner 2026-11-06, as sports cap-2): a line the book offers on one side only (server.lol_one_sided_label) keeps its
    line, price and Goblin / Demon tag and reads "Over only" / "Under only": no Grader chance, side, letter, stake or slip."""
    import units_all
    one = x.get("one_sided") if x.get("one_sided") in ONE_SIDED else None
    scope = x.get("scope")
    period, period_label, _ = PERIOD.get(scope, (_norm(scope) or "other", scope or "Other", ()))
    side = None if one else SIDE.get(x.get("pick_side"))
    link = raw.get("link") or {}
    sid = "lol-" + _hash(link.get("sid") or (x.get("match"), x.get("start")))    # the worker's own ids stay on the server, as on /api/lol/board
    who = x.get("player") or ""
    pkey = "p" + _hash(link.get("pid") or who)
    lt = {"Goblin": "goblin", "Demon": "demon"}.get(x.get("line_type"), "standard")
    grade = x.get("grade") if x.get("grade") in LETTERS and not one else None
    teams = sorted([str(x.get("team") or ""), str(x.get("opponent") or "")], key=str.lower)
    p_side = None if one else x.get("p_over") if side == "over" else x.get("p_under")
    key = ".".join(str(k) for k in ("lol", sid, pkey, x.get("stat"), period, x.get("line"))) + ("" if lt == "standard" else "." + lt)
    return {"sport": "lol", "key": key,
            "event": {"id": sid, "id_kind": "canonical" if link.get("sid") else "derived", "label": x.get("match") or " vs ".join(t for t in teams if t), "teams": teams, "competition": x.get("event") or "",
                      "best_of": x.get("best_of"), "start_utc": x.get("start"), "lock_utc": x.get("start"), "status": "scheduled"},
            "player": {"id": pkey, "key": pkey, "name": who, "team": x.get("team") or "", "opponent": x.get("opponent") or "", "role": x.get("role") or ""},
            "market": {"stat": x.get("stat"), "stat_label": x.get("stat_name") or x.get("stat"), "period": period, "period_label": period_label, "line_type": lt,
                       **({"promo": True} if x.get("line_type") == "Promo" else {})},         # std-1: a side line beside a standard one
            "offer": {"platform": x.get("platform"), "platform_label": x.get("platform_label") or x.get("platform"), "offer_id": x.get("key"), "revision": offer_rev(x, raw), "revision_kind": "derived", "line": x.get("line"),
                      "seen_at": x.get("line_checked") or x.get("line_seen"), "over": {"offered": _offered(x.get("sides"), "Over"), "payout": _payout(x.get("sides"), "Over"), "price": None},
                      "under": {"offered": _offered(x.get("sides"), "Under"), "payout": _payout(x.get("sides"), "Under"), "price": None}, "moved_from": None, "moved_at": None},
            "scout": ({"side": None, "read_rev": read_rev(dict(x, pick_side=None, p_over=None, p_under=None, grade=one)), "p_side": None, "p_over": None, "p_under": None, "p_push": None,
                       "projection": None, "range80": None, "grade": None, "units": None, "stake_reason": None, "hold": {"label": one, "reason": one_sided_reason(one)},
                       "model_version": None, "forecast_at": None, "validation": {"kind": "live", "label": one, "detail": one_sided_reason(one)}} if one else
                      {"side": side, "read_rev": read_rev(x), "p_side": p_side, "p_over": x.get("p_over"), "p_under": x.get("p_under"), "p_push": x.get("p_push"), "projection": x.get("projection"), "range80": x.get("range80"),
                       "grade": grade, "units": units_all.current_units(x) if ("units_model" in x or x.get("units") is None) else 0.0,
                       **({"units_model": x["units_model"]} if "units_model" in x else {}),
                       "stake_reason": x.get("stake_reason"), "hold": None, "model_version": x.get("model_version"), "forecast_at": x.get("forecast_at"), "validation": {"kind": "live"},
                       **({"letter_held": True} if x.get("letter_held") else {})}),
            "history": {**research_trends.workspace_fields(values, x.get("line")), "l5": _tally(values, x.get("line"), 5), "l10": _tally(values, x.get("line"), 10), "l20": _tally(values, x.get("line"), 20),
                        "avg": round(sum(v["value"] for v in values[:10]) / len(values[:10]), 1) if values else x.get("recent_per_game"), "recent": x.get("recent_games"),
                        **({"h2h": workspace_h2h.board_h2h(values, x.get("opponent"), x.get("line")),
                            "season": workspace_h2h.board_season(values, x.get("line"))} if workspace_h2h.board_enabled() else {})},
            "market_chance": None, "state": {"kind": "ok", "reason": None}}


def shown_board(body):
    """std-1: the classic LoL page's board (/api/lol/board, server.lol_member_board's bytes) with the letters members read on the main
    board: none on another line than the prop's standard one, a lower one where the side pays less. Every chance stays. The same bytes
    where nothing changes; server.lol_member_board itself keeps the model's letters for the main board, slips and the record."""
    import grade_every
    if not body or not grade_every.enabled() or not grade_every.reread("lol"):
        return body
    try:
        return _shown_board(body, grade_every)
    except Exception:                                          # never a missing page: the body goes out as it was
        traceback.print_exc()
        return body


def _shown_board(body, grade_every):
    doc = json.loads(body)
    rows, hit = doc.get("rows") or [], False

    def read(xs):
        recs = [record_of(x, {}, []) for x in xs]
        return [now if now is not was else None for was, now in zip(recs, grade_every.for_slips("lol", recs))]
    for x, rec in zip(rows, read(rows)):
        if rec is None:
            continue
        hit, sc = True, rec["scout"]
        x["grade"] = sc.get("grade")
        if sc.get("std"):
            x.pop("units_model", None)
            x.update(units=None, stake_reason=sc["hold"]["reason"])
        elif x.get("units"):                                   # a lower letter: its own stake, as on the main board
            x["units"], x["stake_reason"] = grade_every.lowered(rec, x["units"])
    bare = {x.get("key") for x in rows if x.get("grade") is None}
    for d in (doc.get("slips") or {}).values() if hit else ():
        d["recommended"] = [s for s in d.get("recommended") or [] if not any(lg.get("key") in bare for lg in s.get("legs") or [])]
    for t in doc.get("match_tables") or []:
        for m in t.get("markets") or []:
            ls = m.get("lines") or []
            who = {"player": m.get("player"), "team": m.get("team"), "stat": m.get("stat_name"), "scope": m.get("scope")}
            for ln, rec in zip(ls, read([dict(ln, **who, platform=str(ln.get("platform") or "").lower(), key=str(i)) for i, ln in enumerate(ls)])):
                if rec is not None:
                    hit, ln["grade"] = True, rec["scout"].get("grade")
    return json.dumps(doc).encode() if hit else body


def _scope_order(rec):
    """Maps 1-3, then Maps 1-2, then Map 1, then anything else (the CS2 board's workspace_api.scope_order)."""
    return {"maps13": 0, "maps12": 1, "map1": 2}.get(((rec or {}).get("market") or {}).get("period"), 3)


def _line_usual(b, member_row, fid=None):
    """lu-1: the LoL worker's "line vs usual" block (lol/center/line_usual_store.py, on its board.json row) for this exact line,
    or None. SCOUT_LINE_USUAL=0, another version, or a line that moved since the worker's cycle: None. Display only."""
    if not isinstance(b, dict) or os.environ.get("SCOUT_LINE_USUAL", "1") == "0" or b.get("version") != "lu-1":
        return None
    if {"Goblin": "goblin", "Demon": "demon"}.get(member_row.get("line_type"), "standard") != "standard":
        return None             # the usual line is a STANDARD-line rule: an alternate line never carries the block
    if "forecast_id" in b and b["forecast_id"] != fid:
        return None             # lu-2: reasons stay beside the exact forecast revision they were logged with (else none)
    try:
        return b if float(member_row.get("line")) == float(b.get("line")) else None
    except (TypeError, ValueError):
        return None


QUOTE_WAIT = "The book has a line. A matching forecast is still pending."


def _inventory(srv, r, key, board, now):
    """A confirmed current source quote, without a saved read or a receipt path."""
    terms, link = r.get("quote_only"), r.get("link")
    book, stat, scope = r.get("platform"), r.get("stat"), r.get("scope")
    line, bo, sides = r.get("line"), r.get("best_of"), r.get("sides")
    if (not isinstance(terms, dict) or not isinstance(link, dict) or r.get("forecast") or r.get("ud_fantasy")
            or terms.get("sport") != "lol" or terms.get("stat") != stat or terms.get("scope") != scope
            or stat not in ("kills", "assists", "deaths") or scope not in PERIOD
            or type(bo) is not int or bo not in (1, 3, 5) or {"Maps 1-2": 3, "Maps 1-3": 5}.get(scope, bo) != bo
            or link.get("status") != "matched" or not link.get("pid") or not link.get("sid")
            or not all(r.get(k) for k in ("line_id", "player", "team", "opponent"))
            or r.get("market_type") != "single" or book not in LABEL
            or r.get("odds_type") != ("balanced" if book == "underdog" else "standard")
            or type(line) not in (int, float) or not math.isfinite(line) or line < 0
            or not isinstance(sides, dict) or any(not isinstance(sides.get(k, {}), dict) for k in ("higher", "lower"))):
        return None
    if r.get("hold") and not (isinstance(r["hold"], dict) and r["hold"].get("v") == "lnk-1"
                              and terms.get("changed") is True):
        return None
    checked, cycle = r.get("quote_checked_at"), board.get("forecasts_at")
    if (not esports_stale.fresh(checked, QUOTE_MAX_AGE_S, now)
            or not esports_stale.fresh(cycle, esports_stale.LOL_FORECAST_MAX_AGE_S, now)
            or not esports_stale.lol_row_fresh(checked, board, now)
            or (board.get("feeds") or {}).get(book) != checked):
        return None
    start, posted = _ts(r.get("series_start")), _ts(terms.get("posted"))
    if not start or not posted:
        return None
    lock = min(start, posted)
    until = min(lock.timestamp(), esports_stale.lol_row_until(checked, board), esports_stale.ts(checked) + QUOTE_MAX_AGE_S)
    rows = srv._lol_sides(book, sides)
    if now >= until or not any(side["offered"] for side in rows):
        return None
    if book == "underdog":
        for k in ("higher", "lower"):
            side = sides.get(k)
            if not side or side.get("status") != "active":
                if side and side.get("status") is None:
                    return None
                continue
            try:
                v = float(side["payout_multiplier"])
            except (KeyError, TypeError, ValueError):
                return None
            if not math.isfinite(v) or v <= 0:
                return None
    return dict(key=key, platform=book, platform_label=LABEL[book], player=r["player"], role=r.get("role"),
                team=r["team"], opponent=r["opponent"], event=r.get("competition"), best_of=bo,
                start=lock.isoformat(), stat=stat, stat_name=stat.title(), scope=scope, line_type="Standard",
                line=line, sides=rows, line_checked=checked, line_seen=r.get("quote_seen_at"), inventory_until=until)


def _build(srv):
    path = Path(srv.LOL_CENTER) / "board.json"
    try:
        mt = (path.stat().st_mtime, letter_containment.key("lol"), _ua_key())   # lc-1 / ua-1: a containment or stake-flag change rebuilds once
    except OSError:
        raise Down("board.json") from None
    aged = any(f["state"] == "ok" and _ts(f["at"]) is not None and (datetime.now(timezone.utc) - _ts(f["at"])).total_seconds() > QUOTE_MAX_AGE_S for f in _SNAP["feeds"].values())
    # es-stale-1211: the server's member body (cached bytes) is rebuilt when board.json changes AND when one of its rows stops being
    # actionable (esports_stale.py): a new body object = a new snapshot, even with board.json unchanged (a stopped worker)
    body = srv.lol_member_board()
    if body is None:
        raise Down("member board")
    now = esports_stale.clock()
    if (_SNAP["mtime"] == mt and _SNAP["body"] is not None and not aged and _SNAP.get("src") is body
            and now < _SNAP.get("fantasy_until", float("inf"))):
        _SNAP["at"] = time.time()
        return 200, _SNAP["body"]
    member = json.loads(body)
    raw = {}
    bdoc = json.loads(path.read_text(encoding="utf-8"))
    fresh_board = {"forecasts_at": bdoc.get("forecasts_at")} if "forecasts_at" in bdoc else {}
    fantasy, extra, pending, until = {}, [], set(), float("inf")
    for r in bdoc.get("rows") or []:
        if r.get("market_key"):
            raw[srv._lol_key(r.get("platform"), r["market_key"])] = {"market_key": r["market_key"], "link": r.get("link") or {}, "fid": (r.get("forecast") or {}).get("id"), "line_id": r.get("line_id"),
                                                                     "fc_line": (r.get("forecast") or {}).get("line"), "market_type": r.get("market_type"), "stat": r.get("stat"), "ud_link": None,
                                                                     "nb": (r.get("forecast") or {}).get("nb_size"),
                                                                     "gi": card_grade_inputs.lol_inputs(r.get("forecast")),
                                                                     "lu": r.get("line_vs_usual"), "prices": r.get("price_ladder"),
                                                                     "price_anchor": (r.get("line"), r.get("scope"), r.get("quote_checked_at"))}
            if r.get("quote_only"):
                key = srv._lol_key(r.get("platform"), r["market_key"])
                pending.add(key)
                if row := _inventory(srv, r, key, bdoc, now):
                    extra.append(row)
                    until = min(until, row["inventory_until"])
            elif r.get("ud_fantasy"):
                key = srv._lol_key(r.get("platform"), r["market_key"])
                row = workspace_lol_fantasy.candidate(srv, r, key, bdoc, now)
                if row:
                    fantasy[key] = row, r["ud_fantasy"]
    pids, series, canon = sorted({r["link"]["pid"] for r in raw.values() if r["link"].get("pid")}), {}, {}
    try:
        con = _open(srv)
        try:
            canon = {p: _canonical(con, p) for p in pids}
            series = read_series(con, sorted(set(canon.values())))
            if fantasy:
                labels, teams = {}, {}

                def team_id(db, tid):
                    if tid not in teams:
                        teams[tid] = _canonical(db, tid)
                    return teams[tid]

                def team_name(tid):
                    if tid not in labels:
                        name = con.execute("SELECT label FROM entities WHERE eid=?", (team_id(con, tid),)).fetchone()
                        labels[tid] = name[0] if name else ""
                    return labels[tid]

                for key, (row, terms) in fantasy.items():
                    meta = raw[key]
                    sid, pid = meta["link"]["sid"], canon[meta["link"]["pid"]]
                    scope = row["fantasy_scope"]
                    games, point = workspace_lol_fantasy.history(con, pid, sid, row["best_of"], now, team_name,
                                                               scope=scope, canonical=team_id)
                    ref = ud_esports.source("lol", sid, pid, row["start"], scope=scope)
                    ref.update(posted=terms["posted"], team=terms["tid"], best_of=row["best_of"])
                    meta.update(verified_maps=games, point=point, fantasy_result=ref)
                    extra.append(row)
                    until = min(until, _ts(row["start"]).timestamp(), esports_stale.lol_row_until(row["line_checked"], bdoc))
        finally:
            con.close()
    except (Down, sqlite3.Error):               # the board stands without past games; hit rates are left out, never zero
        series = _SNAP.get("series") or {}
    records, index, props = [], {}, {}
    standard = [x for x in member.get("rows") or [] if x.get("stat") != ud_esports.LOL and x.get("key") not in pending]
    for x in standard + extra:
        r = raw.get(x.get("key"))
        if r is None or x.get("line") is None:
            continue
        pid = canon.get(r["link"].get("pid"), r["link"].get("pid"))
        values = (r["verified_maps"] if "verified_maps" in r else
                  series_values(series.get(pid), x.get("stat"), x.get("scope"), _bo(x.get("best_of"))))
        rec = board_parity.attach(offer_sides.apply(record_of(x, r, values)))     # os-3 (offer_sides) + 4.16 parity numbers, only while a SCOUT_PARITY_* row flag is on
        if x.get("inventory_until"):
            rec.update(inventory_only=True, inventory_until=x["inventory_until"], forecast_pending=True,
                       research_only=True, view_only=True, slip_ok=False)
            rec["scout"].update(side=None, p_side=None, p_over=None, p_under=None, p_push=None, grade=None,
                                units=None, projection=None, model_version=None, forecast_at=None,
                                read_rev="r-" + _hash("source", rec["offer"]["revision"]),
                                hold=dict(code="av_lol_forecast", short="Line only", label="Line only", reason=QUOTE_WAIT),
                                validation=dict(kind="live", label="Line only", detail=QUOTE_WAIT))
        if "verified_maps" in r:
            ref = ud_esports.bind_offer(rec, r["fantasy_result"])
            if not ud_esports.binds(rec, ref):
                continue
            rec.update(research_only=True, slip_ok=False)
            workspace_points.attach(rec, r.get("point"))
        import payout_modifiers
        payout_modifiers.attach(rec)              # pmod-1: this line's modifier and each side's own break-even (display only)
        records.append(rec)
        ix = {"rec": json.dumps(rec, default=str, separators=(",", ":")).encode(), "market_key": r["market_key"], "sid": r["link"].get("sid"), "pid": pid, "raw_pid": r["link"].get("pid"), "fid": r["fid"], "fc_line": r["fc_line"],
              "line": x.get("line"), "stat": x.get("stat"), "scope": x.get("scope"), "scope_digits": "".join(str(n) for n in PERIOD.get(x.get("scope"), ("", "", ()))[2]), "period": rec["market"]["period"], "platform": x.get("platform"), "start": x.get("start"), "checked": x.get("line_checked"),
              "over": rec["offer"]["over"]["offered"], "under": rec["offer"]["under"]["offered"], "rev": rec["offer"]["revision"], "read_rev": rec["scout"]["read_rev"], "po": x.get("p_over"), "pu": x.get("p_under"), "side": rec["scout"]["side"],
              "model": x.get("model_version"), "at": x.get("forecast_at"), "name": x.get("player") or "", "team": x.get("team") or "", "pkey": rec["player"]["key"], "lt": rec["market"]["line_type"], "ud": x.get("ud_app_link"),
              "eid": rec["event"]["id"], "projection_id": r.get("line_id"), "member": {k: x.get(k) for k in RESEARCH_KEYS},
              "nb": r.get("nb"), "lam": x.get("projection"),     # the saved NB (server side only): another book's line is read from it
              # "Behind the grade" (card_grade_inputs.py, server side only - never in the board body): the saved forecast's own inputs
              "gi": r.get("gi") or {}, "lean": str(x.get("grade") or "").startswith("Lean"),
              "fresh_board": fresh_board}      # es-stale-1211: the board's forecast-cycle time, for check_leg's actionable rule
        if "verified_maps" in r:
            ix.update(verified_maps=values, fantasy_result=ref)
        ix["portrait_linked"] = r["link"].get("status") == "matched" and r.get("market_type") == "single"
        if (ix["portrait_linked"] and ix["platform"] == "underdog" and ix["lt"] == "standard"
                and r.get("prices") and r["price_anchor"] == (ix["line"], ix["scope"], ix["checked"])):
            ix["prices"] = r["prices"]
        lu = _line_usual(r.get("lu"), x, r.get("fid"))
        if lu:
            ix["lu"] = lu                      # lu-1 card block, server side only (never in the board body)
        if x.get("inventory_until"):
            ix.update(fid=None, po=None, pu=None, nb=None, gi={}, inventory_until=x["inventory_until"])
            ix.pop("lu", None)
        elif rec["scout"].get("hold"):
            ix.update(fid=None, po=None, pu=None, one_sided=rec["scout"]["hold"]["label"])
        index[(x.get("platform"), x.get("key"))] = ix
        props.setdefault((ix["eid"], ix["pkey"], ix["stat"], ix["period"]), []).append((x.get("platform"), x.get("key")))
    records.sort(key=_scope_order)               # owner 2026-11-12: Maps 1-3, then Maps 1-2, then Map 1 (stable; workspace_api.scope_order)
    at = member.get("at")
    feeds = {}
    for p, label in LABEL.items():
        t = (member.get("feeds") or {}).get(label)
        if t:
            age = None if _ts(t) is None else (datetime.now(timezone.utc) - _ts(t)).total_seconds()
            feeds[p] = {"state": "stale" if age is None or age > QUOTE_MAX_AGE_S else "ok", "at": t, "error": None}
    out = json.dumps({"sport": "lol", "version": None, "board_at": at, "feeds": feeds, "records": records}, default=str, separators=(",", ":")).encode()
    if _SNAP["body"] == out and _SNAP.get("portrait_sources") == (bdoc.get("portrait_sources") or {}):
        out = _SNAP["body"]
    import publication_watch
    audit = publication_watch.advance(_SNAP, records, time.time())
    _SNAP.update(at=time.time(), mtime=mt, body=out, index=index, props=props, publication_watch=audit, feeds=feeds, series=series, gen=_SNAP["gen"] + 1, ua=_ua_key(), src=body,
                 portrait_sources=bdoc.get("portrait_sources") or {}, fantasy_until=until)
    return 200, out


def snapshot(srv):
    """The shared LoL snapshot, or None when no board has been read. A failed read keeps the last good copy."""
    try:
        srv.shared(("ws_lol", _ua_key()), lambda: _build(srv), ttl=BOARD_TTL)
        if _SNAP["body"] is not None and _SNAP.get("ua") != _ua_key():     # ua-1: the one snapshot slot was last built under the other stake flag (a toggle inside the TTL): one shared rebuild
            srv.shared(("ws_lol", _ua_key(), "again", _SNAP["gen"]), lambda: _build(srv), ttl=BOARD_TTL)
    except Exception:
        pass
    return _SNAP if _SNAP["body"] is not None else None


# ---------------------------------------------------------------------------------------------------------------- checks

def forecast_row(srv, fid):
    """The saved forecast, read once a minute across members. A locked or missing file is not an answer about the forecast."""
    def compute():
        if not _DB.acquire(timeout=1.0):
            return 200, {"state": "busy"}, 1
        try:
            con = _open(srv)
            try:
                r = con.execute("SELECT id, platform, market_key, sid, pid, stat, scope, line, market_type, forecast_at, series_start, model_version FROM lol_forecasts WHERE id = ?", (fid,)).fetchone()
                # the saved pid is the canonical id at save time; an identity merged since then follows its chain
                canon = _canonical(con, r["pid"]) if r and r["pid"] else None
            finally:
                con.close()
            return (200, {"state": "ok", **dict(r), "pid_canonical": canon}) if r else (200, {"state": "none"}, 5)
        except (Down, sqlite3.Error):
            return 200, {"state": "busy"}, 1
        finally:
            _DB.release()
    return srv.shared(("ws_lol_fc", fid), compute, ttl=FORECAST_TTL)[1]


def forecast_problem(srv, x, leg, pr, gap):
    def bad(code, text, **kw):
        return pr(2, code, text, **kw)
    if not x["fid"]:
        return bad("no_forecast", "No saved forecast for this line, so it cannot be tracked.")
    fc = forecast_row(srv, x["fid"])
    if fc.get("state") == "busy":
        return bad("forecast_pending", "The forecast for this line could not be read just now.", retry=True)
    if fc.get("state") != "ok":
        return bad("no_forecast", "No saved forecast for this line, so it cannot be tracked.")
    logged, start = _ts(fc.get("forecast_at")), _ts(fc.get("series_start"))
    same = (fc.get("platform") == x["platform"] and fc.get("market_key") == x["market_key"] and fc.get("sid") == x["sid"] and fc.get("pid") is not None and (fc.get("pid") in (x["pid"], x["raw_pid"]) or fc.get("pid_canonical") == x["pid"]) and fc.get("stat") == x["stat"]
            and str(fc.get("scope")) == x["scope_digits"] and float(fc.get("line")) == float(x["line"]) and logged is not None and start is not None and logged < start)
    if not same:
        return bad("forecast_mismatch", "The saved forecast does not match this line.")
    now_p, shown = (x["po"] if leg["side"] == "over" else x["pu"]), leg.get("shown_p")
    if leg.get("read_rev") != x["read_rev"] or shown is None or now_p is None or abs(shown - now_p) > gap:
        word = "Over" if leg["side"] == "over" else "Under"
        return bad("display_mismatch", f"Grader's read changed: now {word} {(now_p or 0) * 100:.1f}%.", swap=True)
    return None


def check_leg(srv, leg, now):
    from workspace_api import DISPLAY_MAX_GAP, SIDE_WORD, _n, _pr
    snap = snapshot(srv)
    book, side = leg["book"], leg["side"]
    if snap is None:
        return {"ok": False, "problems": [_pr(1, "retry", "Grader could not check this line just now.", retry=True)], "current": None}
    x = snap["index"].get((book, leg["row_id"]))
    label = LABEL.get(book, book)
    if x is None:
        return {"ok": False, "problems": [_pr(1, "gone", "This line is no longer on the board.")], "current": None}
    if x.get("inventory_until"):
        return {"ok": False, "problems": [_pr(1, "not_gradable", QUOTE_WAIT)], "current": None}
    problems = []
    checked = _ts(x["checked"])
    if checked is None or not -60 <= (now - checked).total_seconds() <= QUOTE_MAX_AGE_S:
        problems.append(_pr(1, "stale", "This line has not been re-read in the last 15 minutes.", retry=True))
    elif not esports_stale.lol_row_fresh(x["checked"], x.get("fresh_board"), esports_stale.clock()):
        # es-stale-1211: the worker's forecast cycle has not succeeded within its limit - the saved forecast is not re-confirmed
        problems.append(_pr(1, "forecast_old", "Grader's forecast for this line has not been re-checked recently.", retry=True))
    lock = _ts(x["start"])
    if lock is None:
        problems.append(_pr(0, "start_unknown", "No start time on the feed for this line."))
    elif lock <= now:
        problems.append(_pr(0, "locked", "Match started."))
    if x["rev"] != leg.get("rev") or float(leg["line"]) != float(x["line"]):
        moved = float(leg["line"]) != float(x["line"])
        problems.append(_pr(1, "moved", f"Line moved from {_n(leg['line'])} to {_n(x['line'])}." if moved else f"This offer changed on {label}.", swap=True))
    if not x[side]:
        problems.append(_pr(1, "side", f"{SIDE_WORD[side]} is not offered on {label}."))
    if x.get("one_sided"):                      # os-1: shown, never on a slip or tracked
        problems.append(_pr(1, "not_gradable", one_sided_reason(x["one_sided"])))
    fp = None if x.get("one_sided") else forecast_problem(srv, x, leg, _pr, DISPLAY_MAX_GAP)
    if fp:
        problems.append(fp)
    rec = json.loads(x["rec"])
    mult = rec["offer"][side]["payout"]
    p = x["po"] if side == "over" else x["pu"]
    return {"ok": not problems, "problems": problems,
            "current": {"row_id": leg["row_id"], "line": x["line"], "rev": x["rev"], "read_rev": x["read_rev"], "scout_side": x["side"], "p_side": p, "forecast_id": x["fid"], "forecast_at": x["at"], "model_version": x["model"],
                        "start_utc": x["start"], "lock_utc": x["start"]},
            "_x": x, "_ident": {"nick": x["pkey"], "prop": x["stat"], "scope": x["period"], "match_slug": x["eid"], "match_key": x["eid"], "platform": book, "line": x["line"], "side": side},
            "_rule": {"sport": "lol", "book": book, "team": f"lol:{x['team']}" if x["team"] else "", "nick": x["name"], "side": side, "event": x["eid"]},
            "_ev": {"name": x["name"], "sport": "lol", "match": x["eid"], "line": x["line"], "multiplier": mult, "on_side": side == x["side"], "p": p, "tag": x["model"], "prop": x["stat"], "scope": x["period"], "line_type": x['lt']}}


def payload(x, leg, res, e):
    rec = json.loads(x["rec"])
    on = leg["side"] == x["side"]
    return {"player": rec["player"]["name"], "team": rec["player"]["team"], "opponent": rec["player"]["opponent"], "matchup": rec["event"]["label"], "competition": rec["event"]["competition"],
            "stat_label": rec["market"]["stat_label"], "period_label": rec["market"]["period_label"], "platform_label": rec["offer"]["platform_label"], "scout_side": x["side"], "on_side": on,
            "displayed_p": x["po"] if leg["side"] == "over" else x["pu"], "grade": rec["scout"]["grade"], "units": rec["scout"].get("units") if "units_model" in rec["scout"] else 0.0, "stake_reason": rec["scout"]["stake_reason"],
            **({"units_model": rec["scout"]["units_model"]} if "units_model" in rec["scout"] else {}),      # ua-1: shown + model stake
            "projection": rec["scout"]["projection"],
            "forecast_p": rec["scout"]["p_side"], "forecast_at": x["at"], "forecast_grade": rec["scout"]["grade"], "forecast_units": 0.0, "l10": rec["history"]["l10"], "feed_at": rec["offer"]["seen_at"],
            "rules_version": e.get("rules_version"), "entry_type": e.get("entry_type")}


def receipt_fields(x, leg, res, e):
    side, unit = leg["side"], f"{x['platform']}|{x['market_key']}|{x['line']}"
    return {"sport": "lol", "row_id": leg["row_id"], "offer_rev": x["rev"], "side": side, "line": x["line"], "line_type": x["lt"], "pick_id": None, "forecast_id": x["fid"], "match_slug": x["eid"], "match_id": x["sid"],
            "match_key": x["eid"], "nick": x["pkey"], "prop": x["stat"], "scope": x["period"], "start_utc": x["start"], "model_version": x["model"], "payload": payload(x, leg, res, e),
            "settle_key": f"lol|{unit}|{side}", "settle_ref": {"unit": unit, "side": side}}


def entry_link(x, side):
    return x.get("ud")


def entry_projection(x, side):
    if x.get('platform')!='prizepicks':return None
    return {'book':'prizepicks','projection_id':x.get('projection_id'),'side':side,
            'line':x.get('line'),'odds_type':x.get('lt')}


# ---------------------------------------------------------------------------------------------------------------- settlement

def result_of(row, side):
    """(result, actual) of one side from one lol_settlements row. graded and push are the worker's own words; void and dnp remove the
    pick; rule_unverified and unsupported settle nothing here."""
    st = row["status"]
    if st == "push":
        return "push", row["actual"]
    if st in ("void", "dnp", "link_mismatch"):       # link_mismatch (2026-11-09): what an outdated series link settled as dnp
        return "void", None
    if st == "graded" and row["over_hit"] in (0, 1):
        over = row["over_hit"] == 1
        return ("hit" if over == (side == "over") else "miss"), row["actual"]
    return None, None


def settle(srv, rows):
    """The latest lol_settlements version per unit. A file that cannot be read raises, and every result stays as it was."""
    fantasy = [w for w in rows if w["ref"].get("kind") == "box"]
    rows = [w for w in rows if w["ref"].get("kind") != "box"]
    units = sorted({w["ref"]["unit"] for w in rows})
    if not units and not fantasy:
        return {}
    con = _open(srv)
    out = {}
    try:
        for w in fantasy:
            result = workspace_lol_fantasy.result(con, w, _canonical, _hash)
            if result:
                out[w["settle_key"]] = result
        latest = {}
        for i in range(0, len(units), 200):
            part = units[i:i + 200]
            for r in con.execute(f"SELECT unit_key, version, status, actual, over_hit, push, games, settled_at FROM lol_settlements WHERE unit_key IN ({','.join('?' * len(part))}) ORDER BY version", part):
                latest[r["unit_key"]] = r
    finally:
        con.close()
    for w in rows:
        r = latest.get(w["ref"]["unit"])
        if r is None:
            continue
        res, actual = result_of(r, w["ref"]["side"])
        out[w["settle_key"]] = {"result": res, "actual": actual, "actual_maps": r["games"], "source": "lol_settlements", "settled_at": r["settled_at"], "final": res is not None, "mark": _hash(r["version"], r["status"], r["actual"])}
    return out


# ---------------------------------------------------------------------------------------------------------------- line moves
# SCOUT_LINE_MOVE_NOTES (workspace_api._receipt_moves, wording only): a settled LoL receipt's opening and closing line, from the
# worker's append-only market_events. Opening = the market's first event, only when that event is its "open"; closing = the last
# line observed at or before the market's OWN close: the start_time of its latest listed (non-removed) event, so a delayed series
# (a "change" event carrying the new start_time) closes at its real start, never at the start a receipt saved when it was tracked.
# One indexed read (me_key) per market, bounded, behind a bounded cache keyed by (platform, market_key).
MOVE_EVENTS_MAX = 500
MOVES_MAX = 20000
MOVES_MISS_TTL = 300            # an answer for a market closed less than MOVES_FINAL_S ago is read again after this
MOVES_FINAL_S = 12 * 3600       # a market whose close is this far past never changes again: its answer (or no answer) is kept
_MOVES = {}
_MOVES_LOCK = threading.Lock()


def _close_of(rows):
    """The market's own close: the start_time of its latest listed (non-removed) event, or None when not known."""
    listed = [r for r in rows if r["event"] != "removed"]
    return _ts(listed[-1]["start_time"]) if listed else None


def _moves_of(rows):
    """(opening, closing) or None: nothing unless the first event is the market's "open", its close is known and every event
    up to the close was read."""
    if not rows or rows[0]["event"] != "open":
        return None
    close = _close_of(rows)
    if close is None or len(rows) >= MOVE_EVENTS_MAX:
        return None                             # no start listed, or more events than read: the closing line is not known
    pre = [r for r in rows if r["event"] != "removed" and r["line"] is not None and _ts(r["observed_at"]) is not None
           and _ts(r["observed_at"]) <= close]
    if not pre or pre[0] is not rows[0]:
        return None                             # opened after its own start: no pre-match opening line
    return float(pre[0]["line"]), float(pre[-1]["line"])


def line_moves(srv, keys, now=None):
    """{(platform, market_key): (opening, closing)} for the markets whose opening line is known and whose close has passed.
    Nothing for a market without an open event, or when lol.db cannot be read."""
    now = time.time() if now is None else now
    out, need = {}, []
    for k in dict.fromkeys(keys):
        with _MOVES_LOCK:
            e = _MOVES.get(k)
        if e is not None and (e[2] or now - e[1] <= MOVES_MISS_TTL):   # a late change event can still move a recent close
            if e[0] is not None:
                out[k] = e[0]
        else:
            need.append(k)
    if not need:
        return out
    try:
        con = _open(srv)
    except Down:
        return out
    try:
        for k in need:
            platform, market_key = k
            rows = con.execute("SELECT event, line, observed_at, start_time FROM market_events WHERE platform = ? AND market_key = ? "
                               "ORDER BY id LIMIT ?", (platform, market_key, MOVE_EVENTS_MAX)).fetchall()
            close = _close_of(rows) if rows else None
            passed = close is not None and close.timestamp() <= now
            oc = _moves_of(rows) if passed else None   # before its close the closing line is not known yet
            if oc is not None:
                out[k] = oc
            with _MOVES_LOCK:
                _MOVES[k] = (oc, now, passed and now - close.timestamp() > MOVES_FINAL_S)
                while len(_MOVES) > MOVES_MAX:
                    _MOVES.pop(next(iter(_MOVES)))
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return out


# ---------------------------------------------------------------------------------------------------------------- research

def context_of(member_row):
    rows = []

    def add(label, value):
        if value not in (None, "", []):
            grp = "Form" if label.startswith(("Recent", "Maps counted")) else "Model" if label.startswith(("Median", "Team win", "Driver")) else "Matchup"
            rows.append({"label": label, "value": value, "group": grp})
    add("Role", member_row.get("role"))
    add("Opponent", member_row.get("opponent"))
    add("Competition", member_row.get("event"))
    add("Series length", f"Best of {member_row['best_of']}" if member_row.get("best_of") else None)
    add("Maps counted", member_row.get("scope_games"))
    add("Recent games", member_row.get("recent_games"))
    add("Recent per game", member_row.get("recent_per_game"))
    add("Median projection", member_row.get("median"))
    tw = member_row.get("team_win") or {}
    add("Team win chance, Grader", None if tw.get("elo") is None else f"{tw['elo'] * 100:.1f}%")
    mk = tw.get("market") or {}
    if mk.get("found") and mk.get("p") is not None:
        add("Team win chance, market", f"{mk['p'] * 100:.1f}%")
    return {"rows": rows, "drivers": [str(d) for d in member_row.get("drivers") or []][:6]}


def line_doc(srv, book, rid, snap=None):
    snap = _SNAP if snap is None else snap
    x = snap["index"].get((book, rid))
    now = esports_stale.clock()
    if x is None or x.get("inventory_until", float("inf")) <= now:
        return 404, {"error": "not found"}
    rec = json.loads(x["rec"])
    values = (x["verified_maps"] if "verified_maps" in x else
              series_values(snap["series"].get(x["pid"]), x["stat"], x["scope"],
                            _bo((rec.get("event") or {}).get("best_of")), champs=True))
    books = []
    for bk, i in snap["props"].get((x["eid"], x["pkey"], x["stat"], x["period"]), []):
        o = snap["index"].get((bk, i))
        if o is not None and now < o.get("inventory_until", float("inf")):
            r = json.loads(o["rec"])
            books.append({"platform": bk, "platform_label": r["offer"]["platform_label"], "row_id": i, "key": r["key"], "line": o["line"], "line_type": o["lt"], "over": r["offer"]["over"], "under": r["offer"]["under"],
                          "seen_at": r["offer"]["seen_at"], "scout_side": o["side"], "p_side": r["scout"]["p_side"], "grade": r["scout"]["grade"]})
    forecast = {"id": x["fid"], "logged_at": x["at"], "model_version": x["model"], "p_saved": rec["scout"]["p_side"]} if x["fid"] else None
    hist = {"tally": rec["history"]["l10"], "avg": rec["history"]["avg"], "series": values[:20] or None}
    import card_sample
    mt = card_sample.matching(values)                   # ar-1130: completed series of this stat and maps in the player's read
    if mt:
        hist["matching"] = mt
    doc = {"record": rec, "forecast": forecast, "history": hist, "books": books, "market_books": None,
           "h2h": workspace_h2h.h2h(values, rec["player"]["opponent"], x["line"]),
           "context": context_of(x["member"]), "market": {"available": False, "reason": "LoL lines carry no market price."},
           "lol_card": lol_card(x["member"])}
    if (book == "underdog" and x.get("prices") and not rec.get("stale")
            and (snap.get("feeds") or {}).get(book, {}).get("state") == "ok"):
        if prices := ud_prices.fresh(x["prices"], rec["event"].get("lock_utc") or x.get("start")):
            doc["price_ladder"] = prices
    if x.get("lu"):
        doc["line_vs_usual"] = x["lu"]                 # lu-1 card block (block + headline), absent when there is none
    try:                                            # "Behind the grade": the record's numbers + the saved forecast's inputs (display only)
        gin = card_grade_inputs.lol(x, rec)
        if gin:
            doc["grade_inputs"] = gin
    except Exception:
        pass
    if "line_vs_usual" in doc:                      # lu-1 card contract, after grade_inputs so the item is copied there too (pure)
        card_grade_inputs.attach_line_vs_usual(doc)
    return 200, doc


def lol_card(m):
    """The classic LoL card's panels (web/lol.html card + factorsHtml), read from the same member board row: team win chance two ways,
    every factor with its effect (or weight 0), what the projection uses and leaves out, the line type and the times. Display only."""
    tw = m.get("team_win") or {}
    f = m.get("factors") if isinstance(m.get("factors"), dict) else None
    out = {"team_win": tw or None, "factors": f, "drivers": list(m.get("drivers") or [])[:12], "not_modelled": list(m.get("not_modelled") or [])[:12],
           "line_type_note": m.get("line_type_note"), "median": m.get("median"), "range80": m.get("range80"),
           "recent_games": m.get("recent_games"), "recent_per_game": m.get("recent_per_game"), "scope_games": m.get("scope_games"),
           "times": {"line_seen": m.get("line_seen"), "line_checked": m.get("line_checked"), "forecast_at": m.get("forecast_at")}}
    return out if any(v for k, v in out.items() if k != "times") else None


# ---------------------------------------------------------------------------------------------------------------- results

def _group(name, m):
    return {"name": name, "picks": m.get("n") or 0, "wins": m.get("side_wins"), "losses": None if m.get("side_wins") is None else (m.get("n") or 0) - m["side_wins"], "pushes": None,
            "printed": m.get("mean_displayed_p_side"), "observed": m.get("side_hit_rate"), "matches": m.get("series")}


RECORD_RULE_LINES = "One result per platform, market and line. Share won is results for Grader's side over graded results. Pushes stay apart, voids and lines with no settled rule stay out."
RECORD_RULE_PM = ("One result per player, stat and maps in each series: the last saved pre-match forecast, on whichever book or line it was. "
                  "Share won is results for Grader's side over graded results. Pushes stay apart, voids and lines with no settled rule stay out.")


def record_per_prop():
    """pm-1 (audit 2026-11-28): the member LoL record counts one result per player-market, not one per book line.
    ON by default since 2026-12-20 (owner: "No more shadow tests"; the owner's count-per-prop rule). Rollback
    LOL_RECORD_PER_PROP=0 (read on every request). A learning.json without the pm-1 block still reads the line cohort."""
    return os.environ.get("LOL_RECORD_PER_PROP", "1").strip().lower() not in ("0", "false", "off", "no")


def _ua_key():
    import units_all
    return units_all.key()


def _ua_on():
    import units_all                            # ua-1 on: LoL picks show the grade's stake; the record scores sides only
    return units_all.enabled()


def results(srv):
    """The LoL worker's learning.json: its saved pre-match forecasts at offered lines. Not written yet raises Down: the page says so."""
    path = Path(srv.LOL_CENTER) / "learning.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Down("learning.json") from None
    pm = doc.get("player_market_record") if record_per_prop() else None
    if pm and isinstance(pm.get("metrics"), dict):
        # pm-1: one result per series / player / stat / maps (lol/center/learning.PM_RULE), never one per book line
        cohort, metrics = pm, pm["metrics"]
        main = metrics.get("all") or {}
        st = pm.get("settled_by_status") or {}
        ci = (pm.get("side_hit_95ci") or {}).get("side_hit") or {}
        calendar, rule = pm.get("calendar"), RECORD_RULE_PM
    else:
        cohort = doc.get("offered_side") or {}
        metrics = cohort.get("metrics") or {}
        # Older snapshots have no offered-only breakdowns/status counts. Never substitute the all-lines population.
        main = metrics.get("all") or (doc.get("metrics") or {}).get("side offered") or {}
        st = cohort.get("settled_by_status") or {}
        ci = ((doc.get("series_grouped_95ci") or {}).get("offered_side_only") or {}).get("side_hit") or {}
        calendar, rule = doc.get("calendar"), RECORD_RULE_LINES
    stat = [_group(k[5:].replace("_", " ").title(), v) for k, v in sorted(metrics.items()) if k.startswith("stat ")]
    # tiers in letter order (A+, A, A-, B+, B, B-, then Lean Over / Lean Under), never as text ("A" before "A+"); unknown names last
    grade = [_group(k[6:], v) for k, v in sorted(((k, v) for k, v in metrics.items() if k.startswith("grade ")),
                                                 key=lambda kv: (GRADE_ORDER.index(kv[0][6:]) if kv[0][6:] in GRADE_ORDER else len(GRADE_ORDER), kv[0]))]
    role = [_group(k[5:], v) for k, v in sorted(metrics.items()) if k.startswith("role ") and k[5:] not in ("None", "")]
    return {"sport": "lol", "label": "LoL forecast record", "as_of": doc.get("at"), 'calendar':calendar,
            "population": "Saved pre-match LoL forecasts on lines that offered both sides, each scored on official game stats. Over only and Under only lines are not graded and are not counted." + ("" if _ua_on() else " Letters carry 0 units."),
            "rule": rule,
            "totals": {"picks": main.get("n") or 0, "wins": main.get("side_wins"), "losses": None if main.get("side_wins") is None else (main.get("n") or 0) - main["side_wins"], "pushes": st.get("push", 0) if cohort else None, "observed": main.get("side_hit_rate"),
                       "ci": [ci["lo95"], ci["hi95"]] if ci.get("lo95") is not None else None, "printed": main.get("mean_displayed_p_side"), "matches": main.get("series"), "void": (st.get("void") or 0) + (st.get("dnp") or 0) if cohort else None, "match_word": "series"},
            "groups": {"chance": grade, "stat": stat, "role": role}, "gate": None, "market": None}
