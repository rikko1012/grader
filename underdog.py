#!/usr/bin/env python3
"""
underdog.py - Underdog Fantasy's CS2 pick'em board (Maps 1-2 kills and headshots).

One public request (no login): api.underdogfantasy.com/v1/over_under_lines?sport_id=CS - the same
feed the hltv-scraper `props` command reads. The board is kept in memory and refreshed in the
background at the active or normal cadence, so a member's grade never waits on Underdog; if Underdog can't be
reached, the last board is kept (and nothing else changes).

- board()            -> {"at", "rows": [{id, player, team, opponent, matchup, start, prop, line,
                         higher, lower, alt, updated_at (Underdog's change time), seen_at (Scout's read time)}], "error"}
- line_for(nick, prop) -> the board row for that player + prop, or None
"""
import math
import os
import re
from collections import Counter
import threading
import time
import unicodedata
from history_point import ud_prices

URL = "https://api.underdogfantasy.com/v1/over_under_lines?sport_id=CS"
HEADERS = {"Origin": "https://underdogfantasy.com", "Referer": "https://underdogfantasy.com/",
           "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/140.0.0.0 Safari/537.36", "Accept": "application/json"}
REFRESH = 5 * 60
ACTIVE_REFRESH = 60
# esgaps-1211 bounded failure backoff (the dota_pp_direct esm-1211 rule, fitted to this feed's freshness limit): while the last
# good board is still fresh (younger than STALE_S = comparison.STALE_MIN, the member-facing "Underdog feed not fresh" limit) a
# failed read is retried every REFRESH exactly as before, so a feed that comes back is re-read before its board turns stale.
# Only once the board is already stale does each further consecutive failure double the wait, up to BACKOFF_MAX (< STALE_S: a
# recovered feed is re-read within 10 minutes). A provider Retry-After is honoured up to RETRY_AFTER_MAX at any time. A success
# resets it. The last good read keeps its own time (at / seen_at); nothing here refreshes a timestamp.
STALE_S = 15 * 60
BACKOFF_MAX = 10 * 60
RETRY_AFTER_MAX = 10 * 60
_BOARD = {"at": 0.0, "rows": [], "error": None, "fails": 0, "retry_after": 0.0}
_LOCK = threading.Lock()
_BUSY = [False]
_START = threading.Lock()      # makes "not busy -> busy" one step: concurrent member reads start ONE refresh, never several


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def _sides(title):
    parts = re.split(r"\s+(?:@|vs\.?)\s+", title or "", maxsplit=1)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", "")


def _scope(code, label):
    """Which maps a line covers: "12" Maps 1+2, "123" Maps 1+2+3 / 1-3, "1" Map 1 (BO1); None = other."""
    def read(text):
        sets = re.findall(r"maps?_?(\d+(?:[_+&-]\d+)*)", text.lower().replace(" ", ""))
        if len(sets) != 1:
            return None
        if sets[0] in ("1-3", "1_3"):
            return "123"
        numbers = re.split(r"[_+&-]", sets[0])
        return "".join(numbers) if numbers in (["1"], ["1", "2"], ["1", "2", "3"]) else None

    # Never truncate a longer period or combine a label naming one set of
    # maps with a stat code naming a different set.
    scope = read(code or label or "")
    if code and label and "map" in label.lower() and read(label) != scope:
        return None
    return scope


_CODE = re.compile(r"^([a-z]+)(?:_on)?_maps?_?\d(?:[_+&-]\d)*$")         # "kills_on_maps_1_2"
_LABEL_MAPS = re.compile(r"(?:\bon\s+)?\bmaps?\s*\d(?:\s*[-+&]\s*\d)*")     # "Maps 1+2" / "on Maps 1-3"
_PROP = {"kills": "kills", "kill": "kills", "headshots": "hs", "headshot": "hs"}


def _prop(code, label):
    """kills / hs from Underdog's stat - the WHOLE stat name, exactly (2026-10-13 audit C14: "AWP Kills", "Opening Kills",
    "Kills + Assists" are other stats, never total kills): the exact stat code ("kills_on_maps_1_2") when it is one, else
    the exact label ("Maps 1+2 Kills"); a label naming the other stat skips the line. None = not graded."""
    m = _CODE.match(code or "")
    by_code = _PROP.get(m.group(1) if m else (code or ""))
    by_label = _PROP.get(" ".join(_LABEL_MAPS.sub(" ", (label or "").replace("(", " ").replace(")", " ")).split()))
    if by_code:
        return by_code if by_label in (None, by_code) else None
    return by_label


def balanced_on():
    return os.environ.get("SCOUT_CS2_UD_BALANCED", "1").strip().lower() in ("1", "yes", "true", "on")


def _listed_lines(body, read_base):
    lines = body.get("over_under_lines", [])
    if not read_base:
        return lines
    # Check IDs before filtering status. A second copy marked suspended or
    # deleted must not leave an older active quote or its link in circulation.
    ids = Counter(str(ln.get("id")) for ln in lines if isinstance(ln, dict))
    return [ln for ln in lines if isinstance(ln, dict) and isinstance(ln.get("id"), (str, int)) and ln["id"]
            and ids[str(ln["id"])] == 1 and ln.get("status") in (None, "active")]


def _open_options(ln):
    """Return the offered sides, [] for a pause, or None for malformed active terms."""
    options = ln.get("options")
    if options is None:
        return []
    if not isinstance(options, list):
        return None
    active = {}
    for opt in options:
        if not isinstance(opt, dict):
            return None
        if opt.get("status") not in (None, "active"):
            continue
        choice, pay = opt.get("choice"), opt.get("payout_multiplier")
        if (choice not in ("higher", "lower") or choice in active
                or opt.get("over_under_line_id") not in (None, ln.get("id")) or isinstance(pay, bool)):
            return None
        try:
            if not 0 < float(pay) < math.inf:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        active[choice] = opt
    return list(active.values())


def _balanced(ln, app, pl, game, row):
    """A balanced pick can have different payouts or temporarily closed sides.

    The feed identifies the base line. A price alone cannot identify it.
    Only restore a verifiable pregame pick with an unambiguous set of prices.
    """
    ou = ln.get("over_under") or {}
    stat = ou.get("appearance_stat") or {}
    market = ln.get("over_under_id") or ou.get("id")
    if (ln.get("line_type") != "balanced" or not ln.get("id") or not market
            or ln.get("live_event") or ln.get("expires_at") or ln.get("non_discounted_stat_value") is not None
            or ou.get("boost") or ou.get("supercharge_type") or ou.get("prediction_market")
            or ou.get("category") not in (None, "player_prop")
            or ou.get("id") not in (None, market) or ln.get("stable_id") not in (None, f"{market}|balanced")
            or game.get("status") not in (None, "scheduled") or not row["start"] or not row["player"]
            or game.get("sport_id") != "CS" or not pl.get("id")
            or any(d.get("sport_id") not in (None, "CS") for d in (pl, app, stat, ou, ln))
            or app.get("match_type") not in (None, "Game") or stat.get("match_type") not in (None, "Game")
            or stat.get("graded_by") not in (None, "high_score")
            or stat.get("match_id") is not None and str(stat["match_id"]) != str(game.get("id"))
            or isinstance(ln.get("stat_value"), bool) or not math.isfinite(row["line"]) or row["line"] < 0):
        return False
    return True


def _restore_balanced(rows, candidates):
    # One line per player, fixture, map scope and stat. A pre-existing
    # standard wins. Prefer open sides to paused ones, then distance
    # from even, lowest number and source ID, independent of feed order.
    def key(r):
        return (r["ud_match_id"], r["ud_player_id"], r["scope"], r["prop"])
    def rank(r):
        hi, lo = r["higher"], r["lower"]
        missing = (hi is None) + (lo is None)
        distance = abs(1 / (1 + hi / lo) - .5) if not missing else abs((hi or lo or 1) - 1)
        modified = any(p is not None and p != 1 for p in (hi, lo))
        return (missing, modified, round(distance, 4), r["line"], str(r["id"]))
    taken = {key(r) for r in rows if not r["alt"]}
    preferred = {}
    for r in rows:
        if r["id"] in candidates and key(r) not in taken:
            old = preferred.get(key(r))
            if old is None or rank(r) < rank(old):
                preferred[key(r)] = r
    for r in preferred.values():
        r["alt"] = False


def parse(body):
    apps = {a["id"]: a for a in body.get("appearances", [])}
    players = {p["id"]: p for p in body.get("players", [])}
    games = {g["id"]: g for g in body.get("games", [])}
    rows, balanced = [], set()
    read_base = balanced_on()
    for ln in _listed_lines(body, read_base):
        if ln.get("status") not in (None, "active"):
            continue
        market = ln.get("over_under") or {}
        stat = market.get("appearance_stat") or {}
        label = (stat.get("display_stat") or "").lower()
        code = (stat.get("stat") or "").lower()
        # Maps 1+2 only (what the grader grades). Underdog's stat code is exact ("kills_on_maps_1_2");
        # a "Maps 1+2+3" / "Maps 1-3" line must never be graded as Maps 1-2.
        scope = _scope(code, label)
        if scope is None:
            continue                                   # a map set the grader doesn't grade
        prop = _prop(code, label)
        app = apps.get(stat.get("appearance_id"))
        try:
            value = float(ln.get("stat_value"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not prop or not app or isinstance(ln.get("stat_value"), bool) or not math.isfinite(value):
            continue
        pl = players.get(app.get("player_id"), {})
        name = " ".join(x for x in (pl.get("first_name"), pl.get("last_name")) if x).strip()
        game = games.get(app.get("match_id")) or {}
        # VAL, Dota and LoL use the same kill codes. A stale profile team can
        # differ for a stand-in, but the match and sport cannot.
        if (any(x.get("sport_id") not in (None, "CS") for x in (game, pl, app, stat, market, ln))
                or ln.get("live_event") or game.get("status") not in (None, "scheduled")
                or app.get("match_type") not in (None, "Game") or stat.get("match_type") not in (None, "Game")
                or stat.get("graded_by") not in (None, "high_score")
                or (stat.get("match_id") is not None and str(stat["match_id"]) != str(app.get("match_id")))):
            continue
        title = game.get("full_team_names_title") or game.get("title") or ""
        away, home = _sides(title)
        team = home if app.get("team_id") == game.get("home_team_id") else away if app.get("team_id") == game.get("away_team_id") else ""
        opp = away if team == home else home if team == away else ""
        # the sides Underdog offers on this line (2026-10-21 audit #9, the LoL parser's rule for the same API): an option
        # that is present with status None / "active"; a missing or suspended side is not offered (no payout, *_available
        # False), so the grader never stakes it and the board, card and slips agree
        options = _open_options(ln) if read_base else (ln.get("options") or [])
        if read_base and (options is None or not math.isfinite(value) or isinstance(ln["stat_value"], bool)):
            continue
        offered = {o.get("choice") for o in options if o.get("status") in (None, "active")}
        pay = {o.get("choice"): o.get("payout_multiplier") for o in options if o.get("choice") in offered}
        dec = {}
        for o in options:                              # Underdog's displayed per-pick price (decimal), when shown
            try:
                dec[o.get("choice")] = float(o.get("decimal_price")) if o.get("decimal_price") not in (None, "") else None
                if read_base and not 1 < (dec[o["choice"]] or 0) < math.inf:
                    dec[o["choice"]] = None
            except (TypeError, ValueError, OverflowError):
                dec[o.get("choice")] = None
        hi, lo = pay.get("higher"), pay.get("lower")
        alt = not (str(hi) in ("1.0", "1", "None") and str(lo) in ("1.0", "1", "None"))
        if ln.get("line_type") not in (None, "balanced"):     # an adjusted line (as lol/center/markets.py): never standard
            alt = True
        if read_base and (not offered or ln.get("line_type") == "balanced"):
            # A missing price does not establish a 1x standard. Apply the
            # same market checks at every payout and during option pauses.
            if not offered and ln.get("status") != "active":
                continue
            alt = True
        rows.append({"id": ln.get("id"), "scope": scope, "player": name, "team": team, "opponent": opp, "matchup": title,
                     "start": game.get("scheduled_at"), "prop": prop, "line": value,
                     "higher": float(hi) if hi not in (None, "") else None,
                     "lower": float(lo) if lo not in (None, "") else None, "alt": alt,
                     "over_available": "higher" in offered, "under_available": "lower" in offered,
                     # comparison layer (2026-10-09): Underdog's own ids, per-side price and the line's update time
                     "ud_player_id": app.get("player_id"), "ud_match_id": app.get("match_id"),
                     "price_higher": dec.get("higher"), "price_lower": dec.get("lower"), "updated_at": ln.get("updated_at")})
        if read_base and alt and _balanced(ln, app, pl, game, rows[-1]):
            balanced.add(ln["id"])
    if balanced:
        _restore_balanced(rows, balanced)
    return rows


def ids_of(body):
    """Underdog's own ids that open one line in Underdog (pplink.ud_link), by LINE id: {line id: (over_under_id, match_id,
    match_type)}. over_under_id = over_under_lines[].over_under_id (else over_under.id) - never the line or option id;
    match_id / match_type = the line's appearance. Kept beside the board, never in its rows (the board, cards, saved
    snapshots and slip records stay exactly as they were)."""
    apps = {a.get("id"): a for a in body.get("appearances", []) if isinstance(a, dict)}
    out = {}
    for ln in _listed_lines(body, balanced_on()):
        if not isinstance(ln, dict) or not ln.get("id"):
            continue
        ou = ln.get("over_under") or {}
        app = apps.get((ou.get("appearance_stat") or {}).get("appearance_id")) or {}
        out[str(ln["id"])] = (ln.get("over_under_id") or ou.get("id"), app.get("match_id"), app.get("match_type"))
    return out


_IDS = {}           # line id -> (over_under_id, match_id, match_type) of the CURRENT board (replaced on each refresh)


def ud_ids(line_id):
    """(over_under_id, match_id, match_type) of a line on the current board, or None."""
    return _IDS.get(str(line_id)) if line_id else None


_LAST_SEEN = {}     # (player, prop, scope, start) -> (line, higher, lower) - only changes are logged


def _moves_db(con):
    """The moves table, with its scope column (2026-10-21 audit #40: rows logged before it have scope NULL)."""
    con.execute("""CREATE TABLE IF NOT EXISTS moves (at TEXT, player TEXT, team TEXT, opponent TEXT,
                   start TEXT, prop TEXT, line REAL, higher REAL, lower REAL, line_id TEXT, scope TEXT)""")
    if "scope" not in {c[1] for c in con.execute("PRAGMA table_info(moves)")}:
        con.execute("ALTER TABLE moves ADD COLUMN scope TEXT")


def _seed_starts(starts, old=None):
    """Only cross SQLite/Python for games the existing memo can keep.

    The first board shares this read with cards, history and tab discovery.
    Iterating every retired key can stall them all under CPU contention.
    Start is part of both GROUP BY keys: filtering here cannot change the
    first or last row of any included market. Keep the Python checks too.
    """
    if os.getenv("SCOUT_UD_SEED_0102", "1") != "1":
        return "1", ()
    clocks = set(starts)
    if any(t is not None and not isinstance(t, str) for t in clocks):
        return "1", ()  # nonstandard input: preserve the unfiltered behavior
    terms, values = [], []
    if None in clocks:
        terms.append("start IS NULL")
        clocks.discard(None)
    if old is not None:
        terms.append("start >= ?")
        values.append(old)
        clocks = {t for t in clocks if t < old}
    if len(clocks) > 900:
        return "1", ()  # older SQLite builds permit only 999 bound values
    if clocks:
        terms.append("start IN (" + ",".join("?" for _ in clocks) + ")")
        values.extend(sorted(clocks))
    return " OR ".join(terms) or "0", tuple(values)


def _log_moves(rows):
    """Every new Underdog line and every change of line or payout, with the time (line-movement
    history: tested later against results - tracking only, never used in grades untested). Keyed per maps (2026-10-21
    audit #40: a Maps 1-2 and a Map 1 line of the same player overwrote each other and logged false moves every refresh)."""
    import os
    import sqlite3
    from pathlib import Path
    try:
        db = Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent) / ".cache" / "ud_moves.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        # bounded memo (bug sweep 2026-11-06 #46): only lines on the current board or of matches that started within
        # the last 3 days (the same cutoff as _opening) are remembered - older keys are dropped after every pass
        old = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 3 * 86400))
        board = {(norm(r["player"]), r["prop"], r.get("scope") or "12", r["start"]) for r in rows if not r["alt"]}

        def _keep(k):
            return k in board or (bool(k[3]) and str(k[3])[:19] >= old)
        if not _LAST_SEEN.get("_seeded") and db.exists():   # after a restart: the last logged state of each line
            con = sqlite3.connect(db, timeout=10)
            try:
                _moves_db(con)
                con.commit()
                # rows logged before the scope column (scope NULL) are not guessed into a scope: never seeded
                where, params = _seed_starts((k[3] for k in board), old)
                for pl, prop, scope, start, line, hi, lo in con.execute(
                        "SELECT player, prop, scope, start, line, higher, lower FROM moves WHERE rowid IN "
                        f"(SELECT max(rowid) FROM moves WHERE scope IS NOT NULL AND ({where}) "
                        "GROUP BY player, prop, scope, start) ORDER BY rowid", params):
                    k = (norm(pl), prop, scope, start)
                    if _keep(k):
                        _LAST_SEEN.setdefault(k, (line, hi, lo))
            except sqlite3.Error:
                pass
            finally:
                con.close()
        _LAST_SEEN["_seeded"] = True
        new = []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for r in rows:
            if r["alt"]:
                continue
            sc = r.get("scope") or "12"                     # parse() always sets it; "12" as everywhere else
            k = (norm(r["player"]), r["prop"], sc, r["start"])
            v = (r["line"], r["higher"], r["lower"])
            if _LAST_SEEN.get(k) != v:
                new.append((now, r["player"], r["team"], r["opponent"], r["start"], r["prop"], r["line"],
                            r["higher"], r["lower"], r["id"], sc))
                _LAST_SEEN[k] = v
        for k in [k for k in _LAST_SEEN if k != "_seeded" and not _keep(k)]:
            del _LAST_SEEN[k]
        if not new:
            return
        con = sqlite3.connect(db, timeout=10)
        try:
            _moves_db(con)
            con.executemany("INSERT INTO moves (at, player, team, opponent, start, prop, line, higher, lower, line_id, scope) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", new)
            con.commit()
        finally:
            con.close()
    except Exception:
        pass


_OPEN = {"by": None}    # "player|prop|scope|start" -> {"open", "first", "line", "moved_at"} (standard lines only)


def _open_path():
    import os
    from pathlib import Path
    return Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent) / ".cache" / "ud_open.json"


def _opening(rows, now=None):
    """Bumps (2026-10-19, display only - never a grade input): each standard line's OPENING value - the first line Scout
    observed for this player / stat / maps / start - and when it last moved, kept in .cache/ud_open.json. The first read
    after this existed seeds openings from the move log (ud_moves.db, keyed without the maps) only where that key has a
    single standard line on the board, so a Maps 1-2 and a Map 1 line are never mixed up. Never raises."""
    import json
    import os
    import sqlite3
    try:
        now = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        path = _open_path()
        if _OPEN["by"] is None:
            try:
                _OPEN["by"] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _OPEN["by"] = {}
                db = path.with_name("ud_moves.db")
                std = [r for r in rows if not r["alt"]]
                one = {}
                for r in std:
                    one.setdefault((norm(r["player"]), r["prop"], r["start"]), []).append(r)
                if db.exists():
                    con = sqlite3.connect(db, timeout=10)
                    try:
                        where, params = _seed_starts(k[2] for k in one)
                        for pl, prop, start, line, at in con.execute(
                                "SELECT player, prop, start, line, at FROM moves WHERE rowid IN "
                                f"(SELECT min(rowid) FROM moves WHERE ({where}) "
                                "GROUP BY player, prop, start) ORDER BY rowid", params):
                            hit = one.get((norm(pl), prop, start)) or []
                            if len(hit) == 1:
                                r = hit[0]
                                _OPEN["by"]["|".join((norm(r["player"]), r["prop"], r["scope"], str(r["start"])))] = \
                                    {"open": line, "first": at, "line": line, "moved_at": None}
                    except sqlite3.Error:
                        pass
                    finally:
                        con.close()
        by, changed = _OPEN["by"], False
        for r in rows:
            if r["alt"]:
                continue
            k = "|".join((norm(r["player"]), r["prop"], r["scope"], str(r["start"])))
            e = by.get(k)
            if e is None:
                e = by[k] = {"open": r["line"], "first": now, "line": r["line"], "moved_at": None}
                changed = True
            elif e["line"] != r["line"]:
                e.update(line=r["line"], moved_at=now)
                changed = True
            r["open_line"], r["first_seen"], r["moved_at"] = e["open"], e["first"], e["moved_at"]
        old = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 3 * 86400))
        for k in [k for k in by if k.rsplit("|", 1)[-1][:19] < old]:      # matches long over
            del by[k]
            changed = True
        if changed:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(by), encoding="utf-8")
            os.replace(tmp, path)
    except Exception:
        pass


def stamp(t=None):
    """ISO-8601 UTC time of one board read (the row's seen_at)."""
    from datetime import datetime, timezone
    return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).isoformat(timespec="seconds")


_DEFAULT_REQUESTS_GET = None
_SESSION = None


def _http_get(url, **kw):
    global _DEFAULT_REQUESTS_GET, _SESSION
    import requests
    if _DEFAULT_REQUESTS_GET is None:
        from requests import api as _rapi
        _DEFAULT_REQUESTS_GET = _rapi.get
    if requests.get is _DEFAULT_REQUESTS_GET:
        if _SESSION is None:
            _SESSION = requests.Session()
        return _SESSION.get(url, **kw)
    return requests.get(url, **kw)


def _active_refresh(rows, now):
    """Spend spare web capacity on a listed pregame CS2 slate only.

    Called by the single refresh worker after a success. No member read
    consults SQLite. The gate also arbitrates every actual send, so a new
    hold, reduced budget or another sport always retains its protection.
    """
    if os.environ.get("SCOUT_CS2_UD_ACTIVE", "1").strip().lower() not in ("1", "yes", "true", "on"):
        return False
    try:
        import feedgate
        from datetime import datetime
        from urllib.parse import urlsplit
        host = urlsplit(URL).hostname
        if not rows or not feedgate.gated(host):
            return False
        for row in rows:
            if row.get("alt") or not (row.get("over_available") or row.get("under_available")):
                continue
            try:
                start = datetime.fromisoformat(str(row.get("start")).replace("Z", "+00:00"))
                if start.tzinfo and start.timestamp() > now:
                    break
            except (ValueError, OSError, OverflowError):
                continue
        else:
            return False
        state = feedgate.gate("web").status()
        h = state["hosts"][host]
        # Reserve a further full hour of active reads and 20% of the host
        # budget. If the other web feeds get busy, resume normal polling.
        return bool(state.get("enabled") and not state.get("error") and not h["held_until"]
                    and h["last_status"] == 200 and 0 <= h["gap_s"] <= ACTIVE_REFRESH
                    and 0 < h["sent_last_hour"] and h["sent_last_hour"] + 3600 / ACTIVE_REFRESH <= .8 * h["budget"])
    except Exception:                       # never invalidate a valid feed if gate telemetry is unavailable
        return False


def _refresh():
    global _IDS
    import feedgate
    try:
        # feeds-noblock-1221: through the web service's shared Underdog gate (FEEDGATE=0 = the plain read as before)
        r = feedgate.wrap_get(_http_get, "web")(URL, headers=HEADERS, timeout=25)
        r.raise_for_status()
        body = r.json()
        rows = parse(body)
        # audit 2026-11-05 B1: the time Scout read each line (members' "UD · 32h" was the line's own updated_at, i.e. when Underdog
        # last CHANGED it, while the feed itself was minutes old). updated_at stays the platform's change time; seen_at is this read.
        # A failed read keeps the last good rows with their own seen_at, so their age keeps growing and shows.
        seen = stamp()
        for x in rows:
            x["seen_at"] = seen
        prices = ud_prices.ladders(body, "CS", (x["id"] for x in rows if not x["alt"]), seen, STALE_S,
                                   balanced_anchors=balanced_on())
        try:
            ids = ids_of(body)
            if balanced_on():
                # The cached grade may stay through an option pause. The
                # member link must follow the offers in this read only.
                offered = {str(x["id"]) for x in rows if not x["alt"]
                           and (x["over_available"] or x["under_available"])}
                ids = {k: v for k, v in ids.items() if k in offered}
        except Exception:
            ids = {}
        _log_moves(rows)
        _opening(rows)
        active = _active_refresh(rows, time.time())
        with _LOCK:
            _BOARD.update(at=time.time(), rows=rows, error=None, fails=0, retry_after=0.0, held=False, active=active, ladders=prices)
            _IDS = ids                                  # one swap: a reader sees the old or the new map, never half
        try:
            import cs2_line_watch
            cs2_line_watch.observe("underdog", body, rows, ids)
        except Exception:                             # a watch failure cannot invalidate this feed
            pass
    except Exception as e:                              # keep the last board; the next read waits next_wait()
        with _LOCK:
            if getattr(e, "held", False) and hasattr(e, "until"):
                # feeds-noblock-1221: the shared gate sent nothing (hold / budget / pace) - not a failed read
                _BOARD["tried"] = time.time()
                _BOARD["retry_after"] = max(0.0, float(e.wait))
                _BOARD["held"] = True
                return
            _BOARD.update(error=f"{type(e).__name__}: {str(e)[:160]}", at=_BOARD["at"] or 0.0, held=False)
            _BOARD["tried"] = time.time()
            _BOARD["fails"] = _BOARD.get("fails", 0) + 1
            _BOARD["retry_after"] = _retry_after(e)
    finally:
        _BUSY[0] = False


def _retry_after(e):
    """A provider's Retry-After in seconds (requests' HTTPError carries the response), bounded; 0 when absent or unreadable."""
    raw = str(((getattr(getattr(e, "response", None), "headers", None) or {}).get("Retry-After")) or 0).strip()
    try:
        v = float(raw)
    except (TypeError, ValueError):
        try:                                # audit-1215 #37: the HTTP-date form of Retry-After
            from email.utils import parsedate_to_datetime
            v = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return 0.0
    return max(0.0, min(v, RETRY_AFTER_MAX))


def next_wait(now=None):
    """Successful active slates can refresh sooner. A failure always uses
    the normal cadence or the bounded stale backoff and respects Retry-After."""
    now = time.time() if now is None else now
    n = _BOARD.get("fails", 0)
    if _BOARD.get("held") and not n:
        return max(1.0, _BOARD.get("retry_after") or 0.0)
    fresh = bool(_BOARD.get("at")) and now - _BOARD["at"] < STALE_S
    wait = REFRESH if n <= 1 or fresh else min(BACKOFF_MAX, REFRESH * 2 ** min(n - 1, 8))
    if not n and fresh and _BOARD.get("active") and not _BOARD.get("error"):
        wait = ACTIVE_REFRESH
    return max(wait, _BOARD.get("retry_after") or 0.0)


def board(wait=False):
    """The current board. Stale -> refreshed in the background (or inline with wait=True). After consecutive failed reads the
    next read waits the bounded backoff (next_wait), whoever asks."""
    with _START:
        # Check freshness *after* entering. A fast worker may have already
        # completed while another reader queued for this lock.
        now = time.time()
        last = max(_BOARD["at"], _BOARD.get("tried", 0))
        wait = wait or not last
        interval = next_wait(now)
        # A healthy one-minute poll is due on the minute. Preserve the
        # existing strictly-after timing for ordinary and failed reads.
        fast = interval == ACTIVE_REFRESH and _BOARD.get("active") and not _BOARD.get("held")
        due = now - last >= interval if fast else now - last > interval
        start = not _BUSY[0] and (not last or due)
        if start:
            _BUSY[0] = True
    if start:
        if wait:
            _refresh()
        else:
            try:
                threading.Thread(target=_refresh, daemon=True, name="underdog").start()
            except RuntimeError:
                # No request was made. Keep the cached board and allow a
                # later caller to retry if the process exhausted threads.
                with _START:
                    _BUSY[0] = False
    with _LOCK:
        return {"at": _BOARD["at"], "rows": list(_BOARD["rows"]), "error": _BOARD["error"]}


def price_ladder(row, now=None):
    """Read only the cached alternatives for this exact current CS2 anchor."""
    if row.get("alt") or row.get("book") not in (None, "underdog") or not row.get("id"):
        return []
    with _LOCK:
        prices = (_BOARD.get("ladders") or {}).get(str(row["id"]))
        if not prices or _BOARD.get("error"):
            return []
        hits = [r for r in _BOARD["rows"] if r.get("id") == row["id"]]
    keys = ("seen_at", "player", "ud_player_id", "ud_match_id", "team", "opponent", "prop", "scope", "line", "start")
    if len(hits) != 1 or any(row.get(k) is None or row[k] != hits[0].get(k) for k in keys):
        return []
    return ud_prices.fresh(prices, row.get("lock_at") or row.get("start"), now)


def line_for(nick, prop):
    """Underdog's standard line for this player and prop (from the cached board), or None."""
    n = norm(nick)
    rows = [r for r in board()["rows"] if r["prop"] == prop and norm(r["player"]) == n and r.get("scope", "12") == "12"]
    rows.sort(key=lambda r: (r["alt"], r["start"] or ""))
    return rows[0] if rows else None
