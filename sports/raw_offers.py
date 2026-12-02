"""Raw PrizePicks / Underdog offer capture (rc-1, 2026-12-02) - EVIDENCE ONLY, never graded, never canonical.

Why: sports/adapters.pp_offers quarantines every PrizePicks projection whose projection_type is not "Single Stat" (and
every combo player) keeping only the projection_type, and sports/markets.py matches no fantasy / longest / TD-scorer
label - so Fantasy Score and the other unsupported markets never accumulate line / player / time evidence. This module
keeps that evidence, append-only, from the feed bodies the service ALREADY fetched (no extra request, no change to any
request parameter, to what the adapters store as canonical, or to any grade).

Switch: SPORTS_RAW_OFFER_CAPTURE=1 turns it on (default OFF: it writes to the production disk, owner approves). Off =
the hooks return before touching anything (no import side effect, no file, poll output identical).

Hooks (every one wrapped: a capture failure is logged to stderr and never raises into the poll; transient failures
never change grades):
  sports/worker.ingest_league            NBA / NFL / ... PrizePicks + Underdog bodies, right after the fetch, before the
                                          adapter filters (quarantined offers are captured too)
  sports/expansion_board._soccer_prizepicks.read   one PrizePicks soccer tab, before pp_reduce
  sports/expansion_board.collect                   tennis PrizePicks + Underdog, soccer fallback / Underdog FIFA
Limits (reported, not changed): the PrizePicks requests send single_stat=true (the partner API decides what that
withholds - tennis "Fantasy Score" rows still arrive with projection_type "Fantasy Score"); NBA / NFL read one page
of per_page=1000; a soccer tab streamed through expansion_board.pp_reader is already reduced to the demon / goblin
rows SCOUT_SOCCER_PP_ALT_MAX keeps (the rest never reach memory); a failed read captures nothing (and carried rows of a
failed read are never captured).

Storage: <SPORTS_DATA_DIR>/raw_offers/raw_offers_<YYYY-MM-DD>.db (UTC day of captured_at) - daily rotation, one SQLite
file per day (the pre-game news archive pattern: append-only table guarded by triggers + a `current` table that makes writes
change-only). A row is written when an offer is new TODAY or a material field changed (rc-1b, see material(): player / event /
stat / projection type, line, variant, sides, wager, status / live, and on pre-game rows the PrizePicks price flags and
the Underdog per-side status / payout multiplier / price and boost) or its start moved. A start change
counts only on a row not flagged live / in-game and only when it moved START_TOL_S (30 min) or more from the last written
start (PrizePicks rolls a started game's listed start forward every read, even on rows still marked pre_game). Clock fields
(updated / board / expires times) and display text are not change keys; in-game price churn is not one either. Each day file starts empty, so the first
read after 00:00 UTC writes every listed offer once (each file is self-contained).
captured_at = when the feed body came back (rc-1c: the worker hooks take it after the fetch, not the cycle's observed_at,
which is read before the ESPN resolver work; the canonical observed_at is unchanged). A start string that changed where
either side does not parse is a raw change, stored as given (no parsed time is invented).
Bounds: SPORTS_RAW_OFFER_DAY_MB (default 200) per day file, SPORTS_RAW_OFFER_MAX_MB (default 4000) for the whole
folder, a free-disk floor never below worker.DISK_FREE_FLOOR_MB + SPORTS_RAW_OFFER_RESERVE_MB (1024; FREE_MB can only
raise it) and the store-cap headroom check (free_floor_mb / store_headroom, rc-1c); over any of them rows are skipped and counted
(meta budget_skipped = rows skipped per read, so one offer skipped on many reads counts many times), nothing is ever
deleted. MAX_ROWS rows per call. SQLite busy timeout BUSY_MS: a locked file is
skipped for that read (counted in the result), never waited on.
Retention: nothing is pruned automatically (owner rule: no data deletion without approval). The files are per day,
so an approved retention is "remove / archive day files older than N days"; the size caps stop writing before the
disk fills, and worker.data_mb() counts this folder like every other file under SPORTS_DATA_DIR.
No user data: feed fields only.
Reading the rows: PrizePicks `sides` is the feed's literal allowed_wager_types (raw kept in wager_raw); owner rule
(2026-12-01) - a standard line takes both sides whatever that field says - so it is NOT the offered sides there.
Turn-on headroom: this folder (up to SPORTS_RAW_OFFER_MAX_MB) counts toward worker.data_mb(); ingestion pauses when
data_mb() passes worker.store_cap_mb(), so turn it on only with that much headroom (or a lower MAX_MB).

Read: counts(date) (the admin route sports/api_raw_offers.py) - opened read-only, never created by a reader; answered from
the stored aggregates (tally / tally_offers, written in the same transaction as the rows), else a scan under
COUNTS_BUDGET_S that answers {"partial": true} instead of holding the request worker.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

VERSION = "rc-1"                 # row format unchanged by rc-1b (change key) / rc-1c (floor, captured_at, aggregates)
MAX_ROWS = 20000                 # rows considered per call (a body larger than this is cut, counted)
BUSY_MS = 200                    # never wait on another writer longer than this
_ON = {"1", "true", "yes", "on"}
BAD = {"bad": True}                # a row extraction failed (counted, never written)
START_TOL_S = 30 * 60            # a start-only move smaller than this is not a change (PP rolls started games forward)
RESERVE_MB = 1024                # the capture stops this far ABOVE the ingestion free-disk floor and store cap (rc-1c)
HEADROOM_CHECK_S = 300           # worker.data_mb() (a walk of SPORTS_DATA_DIR) at most once per this many seconds
COUNTS_BUDGET_S = 2.0            # the admin counts never hold a request worker longer than this
PROGRESS_OPS = 2000              # sqlite VM steps between deadline checks
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FILE = re.compile(r"^raw_offers_(\d{4}-\d{2}-\d{2})\.db$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (id INTEGER PRIMARY KEY AUTOINCREMENT, captured_at TEXT NOT NULL,
  platform TEXT NOT NULL, league TEXT NOT NULL, source_league TEXT, offer_id TEXT NOT NULL, player_id TEXT,
  player_name TEXT, team TEXT, opponent TEXT, event_id TEXT, event_title TEXT, start_at TEXT, stat_label TEXT,
  stat_display TEXT, projection_type TEXT, line REAL, variant TEXT, sides TEXT, wager_raw TEXT, status TEXT,
  live INTEGER NOT NULL DEFAULT 0, source_updated_at TEXT, board_time TEXT, flags TEXT, change TEXT NOT NULL,
  fp TEXT NOT NULL, version TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS offers_no_update BEFORE UPDATE ON offers
  BEGIN SELECT RAISE(ABORT, 'raw offers are append-only'); END;
CREATE TRIGGER IF NOT EXISTS offers_no_delete BEFORE DELETE ON offers
  BEGIN SELECT RAISE(ABORT, 'raw offers are append-only'); END;
CREATE TABLE IF NOT EXISTS current (platform TEXT NOT NULL, league TEXT NOT NULL, offer_id TEXT NOT NULL,
  fp TEXT NOT NULL, start_at TEXT, PRIMARY KEY (platform, league, offer_id));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS tally (platform TEXT NOT NULL, league TEXT NOT NULL, stat_label TEXT NOT NULL,
  projection_type TEXT NOT NULL, rows INTEGER NOT NULL, new INTEGER NOT NULL, changed INTEGER NOT NULL, first TEXT,
  last TEXT, PRIMARY KEY (platform, league, stat_label, projection_type));
CREATE TABLE IF NOT EXISTS tally_offers (platform TEXT NOT NULL, league TEXT NOT NULL, stat_label TEXT NOT NULL,
  projection_type TEXT NOT NULL, offer_id TEXT NOT NULL, player_id TEXT NOT NULL,
  PRIMARY KEY (platform, league, stat_label, projection_type, offer_id, player_id)) WITHOUT ROWID;
"""
COLS = ("captured_at", "platform", "league", "source_league", "offer_id", "player_id", "player_name", "team",
        "opponent", "event_id", "event_title", "start_at", "stat_label", "stat_display", "projection_type", "line",
        "variant", "sides", "wager_raw", "status", "live", "source_updated_at", "board_time", "flags")


def enabled(env=None) -> bool:
    return (env if env is not None else os.environ).get("SPORTS_RAW_OFFER_CAPTURE", "").strip().lower() in _ON


def _mb(name, default):
    """A size / floor setting in MB. A value that does not parse or is not finite (nan / inf) falls back to the default
    (rc-1c review: FREE_MB=nan made the floor nan, and `free < nan` never skips)."""
    try:
        v = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) else float(default)


def root() -> Path:
    if os.environ.get("SPORTS_RAW_OFFER_DIR"):
        return Path(os.environ["SPORTS_RAW_OFFER_DIR"])
    from . import config
    return config.DATA_DIR / "raw_offers"


def day_path(day, base=None) -> Path:
    if not _DAY.match(str(day or "")):
        raise ValueError("day must be YYYY-MM-DD")
    return Path(base or root()) / f"raw_offers_{day}.db"


def _log(msg):
    try:
        print(f"[raw_offers] {msg}", file=sys.stderr, flush=True)
    except Exception:                                   # noqa: BLE001 - logging never fails the poll
        pass


# ----------------------------------------------------------------------------------------------------- extraction
def _s(x):
    return None if x is None else str(x)


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def _compact(d):
    d = {k: v for k, v in d.items() if v not in (None, "", [], {})}
    return json.dumps(d, sort_keys=True, separators=(",", ":"), default=str) if d else None


_PP_SIDES = {"under_or_over": "over,under", "over": "over", "under": "under"}


def pp_rows(body, league, captured_at, source_league=None):
    """Every projection of one PrizePicks /projections body -> capture rows (nothing filtered: combos, non-single-stat,
    Fantasy Score, demon / goblin, live, flash). Reads the body in place; never mutates it."""
    if not isinstance(body, dict):
        return
    inc = {}
    for i in body.get("included") or ():
        if isinstance(i, dict):
            inc[(i.get("type"), _s(i.get("id")))] = i

    def one(p):
        a, rel = p.get("attributes") or {}, p.get("relationships") or {}

        def rid(k):
            return _s(((rel.get(k) or {}).get("data") or {}).get("id"))

        pl_res = inc.get(("new_player", rid("new_player"))) or {}
        pl = pl_res.get("attributes") or {}
        game = (inc.get(("game", rid("game"))) or {}).get("attributes") or {}
        teams = ((game.get("metadata") or {}).get("game_info") or {}).get("teams") or {}
        away, home = (teams.get("away") or {}).get("abbreviation"), (teams.get("home") or {}).get("abbreviation")
        ptype = a.get("projection_type") or ((inc.get(("projection_type", rid("projection_type"))) or {})
                                             .get("attributes") or {}).get("name")
        dur = ((inc.get(("duration", rid("duration"))) or {}).get("attributes") or {}).get("name")
        status = a.get("status")
        live = bool(a.get("in_game") or a.get("is_live") or (status not in (None, "pre_game")))
        wager = a.get("allowed_wager_types")
        wager_raw = wager if isinstance(wager, str) or wager is None else ",".join(sorted(map(str, wager)))
        sides = _PP_SIDES.get(wager) if isinstance(wager, str) else (
            ",".join(s for s in ("over", "under") if s in wager) if isinstance(wager, (list, tuple)) else None)
        return {
            "captured_at": captured_at, "platform": "prizepicks", "league": league,
            "source_league": _s(a.get("league_ppid") or source_league or rid("league")),
            "offer_id": f"pp:{p.get('id')}", "player_id": _s(pl_res.get("id") or rid("new_player")),
            "player_name": pl.get("display_name") or pl.get("name"), "team": pl.get("team"),
            "opponent": a.get("description"), "event_id": _s(rid("game") or a.get("game_id")),
            "event_title": f"{away} @ {home}" if away and home else None, "start_at": a.get("start_time"),
            "stat_label": a.get("stat_type"), "stat_display": a.get("stat_display_name"), "projection_type": ptype,
            "line": _num(a.get("line_score")), "variant": a.get("odds_type") or "standard", "sides": sides,
            "wager_raw": wager_raw, "status": status, "live": int(live), "source_updated_at": a.get("updated_at"),
            "board_time": a.get("board_time"),
            "flags": _compact({"combo": bool(pl.get("combo")) or None, "duration": dur,
                               "adjusted_odds": a.get("adjusted_odds"), "is_promo": a.get("is_promo") or None,
                               "flash_sale_line_score": a.get("flash_sale_line_score"),
                               "refundable": a.get("refundable"), "group_key": a.get("group_key"),
                               "external_game_id": a.get("game_id"), "event_type": a.get("event_type"),
                               "end_time": a.get("end_time"), "position": pl.get("position")}),
        }
    for p in body.get("data") or ():
        if not isinstance(p, dict) or p.get("id") is None:
            continue
        try:
            row = one(p)
        except Exception:                         # noqa: BLE001 - one odd row never blanks the read
            row = BAD
        yield row


def ud_rows(body, league, captured_at, source_league=None):
    """Every over_under_line of one Underdog body -> capture rows (every category, scope, line type, status)."""
    if not isinstance(body, dict):
        return
    apps = {x.get("id"): x for x in body.get("appearances") or () if isinstance(x, dict)}
    players = {x.get("id"): x for x in body.get("players") or () if isinstance(x, dict)}
    games = {x.get("id"): x for x in (body.get("games") or []) + (body.get("solo_games") or []) if isinstance(x, dict)}

    def one(ln):
        ou = ln.get("over_under") or {}
        st = ou.get("appearance_stat") or {}
        app = apps.get(st.get("appearance_id")) or {}
        pl = players.get(app.get("player_id")) or {}
        gm = games.get(app.get("match_id")) or {}
        title = gm.get("abbreviated_title") or gm.get("title")
        away = home = None
        if title and " @ " in title:
            away, home = (x.strip() for x in title.split(" @ ", 1))
        team = opp = None
        if app.get("team_id") and app.get("team_id") == gm.get("home_team_id"):
            team, opp = home, away
        elif app.get("team_id") and app.get("team_id") == gm.get("away_team_id"):
            team, opp = away, home
        elif app.get("player_id") and app.get("player_id") == gm.get("home_player_id"):      # solo game (tennis)
            opp = gm.get("away_player_name")
        elif app.get("player_id") and app.get("player_id") == gm.get("away_player_id"):
            opp = gm.get("home_player_name")
        opts = [o for o in ln.get("options") or () if isinstance(o, dict)]
        offered = [o.get("choice") for o in opts if o.get("status") in (None, "active")]
        sides = ",".join(s for c, s in (("higher", "over"), ("lower", "under")) if c in offered) or None
        listed = {o.get("choice") for o in opts} & {"higher", "lower"}
        lt = ln.get("line_type") or "balanced"
        variant = "one_sided" if lt == "balanced" and len(listed) == 1 else lt
        upd = sorted(x for x in [ln.get("updated_at")] + [o.get("updated_at") for o in opts] if x)
        name = " ".join(x for x in (pl.get("first_name"), pl.get("last_name")) if x) or None
        return {
            "captured_at": captured_at, "platform": "underdog", "league": league,
            "source_league": _s(source_league or pl.get("sport_id") or gm.get("sport_id")),
            "offer_id": f"ud:{ln.get('id')}", "player_id": _s(app.get("player_id")), "player_name": name,
            "team": team, "opponent": opp, "event_id": _s(app.get("match_id")), "event_title": title,
            "start_at": gm.get("scheduled_at"), "stat_label": st.get("stat"), "stat_display": st.get("display_stat"),
            "projection_type": ou.get("category"), "line": _num(ln.get("stat_value")), "variant": variant,
            "sides": sides, "wager_raw": None, "status": ln.get("status"), "live": int(bool(ln.get("live_event"))),
            "source_updated_at": upd[-1] if upd else None, "board_time": None,
            "flags": _compact({"line_type": lt, "title": ou.get("title"), "entry_stable_id": ln.get("entry_stable_id"),
                               "non_discounted_stat_value": ln.get("non_discounted_stat_value"),
                               "rescheduled_from": gm.get("rescheduled_from"), "boost": ou.get("boost"),
                               "options": {o.get("choice"): {"status": o.get("status"),
                                                             "payout_multiplier": o.get("payout_multiplier"),
                                                             "american_price": o.get("american_price")}
                                           for o in opts if o.get("choice")} or None,
                               "expires_at": ln.get("expires_at"), "match_type": app.get("match_type")}),
        }
    for ln in body.get("over_under_lines") or ():
        if not isinstance(ln, dict) or ln.get("id") is None:
            continue
        try:
            row = one(ln)
        except Exception:                         # noqa: BLE001 - one odd row never blanks the read
            row = BAD
        yield row


# Material change key (rc-1b, review 2026-12-02): identity, offer terms, availability and price / payout fields. Polling and
# clock fields (captured_at, source_updated_at, board_time, expires_at) and display text (names, titles) are NOT in it.
# Start is compared separately (start_moved) with a tolerance. Price fields are left out on live / in-game rows: in-game
# payouts move every read and are not pre-game evidence (a live row still records line / sides / status changes).
_PP_PRICE_FLAGS = ("adjusted_odds", "is_promo", "flash_sale_line_score", "refundable")
_UD_PRICE_FLAGS = ("boost", "non_discounted_stat_value")


def _flags(row):
    f = row.get("flags")
    if isinstance(f, dict):
        return f
    try:
        v = json.loads(f) if f else {}
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def material(row):
    """The fields whose change is a real change of the offer (see above)."""
    key = {k: row.get(k) for k in ("player_id", "event_id", "stat_label", "projection_type", "line", "variant", "sides",
                                   "wager_raw", "status", "live")}
    f = _flags(row)
    if not row.get("live"):
        if row.get("platform") == "underdog":
            key.update({k: f.get(k) for k in _UD_PRICE_FLAGS})
            key["options"] = f.get("options")            # per side: status, payout_multiplier, american_price
        else:
            key.update({k: f.get(k) for k in _PP_PRICE_FLAGS})
    return key


def fingerprint(row):
    """The change key = hash of material(row)."""
    return hashlib.sha1(json.dumps(material(row), sort_keys=True, separators=(",", ":"), default=str)
                        .encode("utf-8")).hexdigest()[:20]


def _epoch(t):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _raw_start(v):
    return None if v is None else str(v)


def start_moved(row, old_start):
    """A start change counts only on a row not live / in-game and only when it moved START_TOL_S or more (PrizePicks
    rolls the listed start of a started game forward every read while the row still says pre_game - RETENTION.md 1a:
    89% of new PrizePicks records). A start that appears / disappears / stops parsing counts."""
    if row.get("live") or _raw_start(row.get("start_at")) == _raw_start(old_start):
        return False                                    # compared as stored (TEXT column): 1764705600 == '1764705600'
    a, b = _epoch(row.get("start_at")), _epoch(old_start)
    if a is None or b is None:
        # rc-1c: the raw start string changed and at least one side does not parse (or is missing) - a raw change, written
        # with the feed's own string; no parsed time is invented for it
        return True
    return abs(a - b) >= START_TOL_S


# ---------------------------------------------------------------------------------------------------------- write
def _dir_bytes(base):
    tot = 0
    try:
        for p in Path(base).iterdir():
            try:
                if p.is_file():
                    tot += p.stat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return tot


def _file_bytes(path):
    tot = 0
    for suffix in ("", "-wal", "-journal"):
        try:
            tot += Path(str(path) + suffix).stat().st_size
        except OSError:
            pass
    return tot


def _bump(con, k, n):
    con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + ?",
                (k, str(n), n))


def connect(path, busy_ms=BUSY_MS):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=busy_ms / 1000.0)
    con.execute(f"PRAGMA busy_timeout = {int(busy_ms)}")
    try:
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.OperationalError:
        pass
    con.executescript(SCHEMA)
    # rc-1c: the stored aggregates (tally) cover every offers row with id > tally_from_id - 0 for a file created with them
    con.execute("INSERT OR IGNORE INTO meta (k, v) VALUES ('tally_from_id', (SELECT COALESCE(MAX(id), 0) FROM offers))")
    con.commit()
    return con


def _tally(con, platform, league, new_rows, captured_at):
    """Stored aggregates for the admin counts, written in the same transaction as the offers rows."""
    groups, seen = {}, set()
    for r, _fp, what in new_rows:
        k = (platform, league, r.get("stat_label") or "", r.get("projection_type") or "")
        g = groups.setdefault(k, [0, 0, 0])
        g[0] += 1
        g[1 if what == "new" else 2] += 1
        seen.add(k + (r["offer_id"], r.get("player_id") or ""))
    con.executemany(
        "INSERT INTO tally (platform, league, stat_label, projection_type, rows, new, changed, first, last) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(platform, league, stat_label, projection_type) DO UPDATE SET "
        "rows = rows + excluded.rows, new = new + excluded.new, changed = changed + excluded.changed, "
        "first = MIN(first, excluded.first), last = MAX(last, excluded.last)",
        [k + (g[0], g[1], g[2], captured_at, captured_at) for k, g in groups.items()])
    con.executemany("INSERT OR IGNORE INTO tally_offers VALUES (?, ?, ?, ?, ?, ?)", sorted(seen))


def ingestion_floor_mb():
    """The NBA / NFL ingestion free-disk floor (worker.DISK_FREE_FLOOR_MB, env SPORTS_DISK_FREE_FLOOR_MB)."""
    try:
        from .worker import DISK_FREE_FLOOR_MB
        v = float(DISK_FREE_FLOOR_MB)
    except Exception:                                 # noqa: BLE001 - same env and default as the worker
        try:
            v = float(os.environ.get("SPORTS_DISK_FREE_FLOOR_MB", 5000))
        except (TypeError, ValueError):
            v = 5000.0
    # +inf = ingestion always paused -> the capture never writes either (rc-1d review); nan / -inf (ingestion never
    # pauses) -> the default 5000, which is stricter than the worker
    return v if (math.isfinite(v) or v == math.inf) else 5000.0


def reserve_mb():
    return max(0.0, _mb("SPORTS_RAW_OFFER_RESERVE_MB", RESERVE_MB))


def free_floor_mb():
    """rc-1c: the capture's free-disk floor - never below the ingestion floor plus the reserve, whatever
    SPORTS_RAW_OFFER_FREE_MB says (that setting can only raise it). Every hook goes through capture(), so the soccer /
    tennis hooks that run outside worker._check_budget stop here too: the optional archive never eats the room
    ingestion needs to resume."""
    return max(_mb("SPORTS_RAW_OFFER_FREE_MB", 0), ingestion_floor_mb() + reserve_mb())


_HEAD = {}


def reset_headroom():
    _HEAD.clear()


def store_headroom():
    """rc-1c: (ok, why). The archive counts toward worker.data_mb(); ingestion pauses when that passes
    worker.store_cap_mb(). The capture stops while data_mb() + the reserve reaches the cap, so it can never be what pushes
    ingestion into BudgetExceeded. data_mb() walks the data folder, so the answer is cached HEADROOM_CHECK_S seconds;
    a failed measurement counts as no headroom (the archive is optional, ingestion is not)."""
    now = time.monotonic()
    if _HEAD and now - _HEAD["t"] < HEADROOM_CHECK_S:
        return _HEAD["ok"], _HEAD["why"]
    try:
        from . import worker
        used = worker.data_mb()
        cap, _free = worker.store_cap_mb()
        ok = used + reserve_mb() < cap
        why = None if ok else f"data {used:.0f} MB + reserve {reserve_mb():.0f} MB >= store cap {cap:.0f} MB"
    except Exception as e:                            # noqa: BLE001
        ok, why = False, f"headroom unknown ({type(e).__name__})"
    _HEAD.update(t=now, ok=ok, why=why)
    return ok, why


def capture(platform, league, body, captured_at, source_league=None, base=None) -> dict:
    """Append the new / changed offers of one feed body. -> counts. Raises on a storage error (hook() catches)."""
    t0 = time.monotonic()
    rows_fn = pp_rows if platform == "prizepicks" else ud_rows if platform == "underdog" else None
    if rows_fn is None:
        raise ValueError(f"unknown platform {platform!r}")
    day = str(captured_at)[:10]
    base = Path(base or root())
    out = {"platform": platform, "league": league, "day": day, "seen": 0, "new": 0, "changed": 0, "unchanged": 0,
           "cut": 0, "budget_skipped": 0}
    rows = []
    for r in rows_fn(body, league, captured_at, source_league):
        out["seen"] += 1
        if r is BAD:
            out["bad"] = out.get("bad", 0) + 1
            continue
        if len(rows) >= MAX_ROWS:
            out["cut"] += 1
            continue
        rows.append(r)
    floor_b = free_floor_mb() * 1e6
    try:
        base.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(str(base)).free
    except OSError:
        free = None
    if free is None or free < floor_b:
        out.update(budget_skipped=len(rows), reason="disk_free_floor")
        return out                                    # an almost full (or unmeasurable) disk: nothing is written
    ok, why = store_headroom()
    if not ok:
        out.update(budget_skipped=len(rows), reason="store_cap_headroom", detail=why)
        return out
    path = day_path(day, base)
    over = (_file_bytes(path) >= _mb("SPORTS_RAW_OFFER_DAY_MB", 200) * 1e6
            or _dir_bytes(base) >= _mb("SPORTS_RAW_OFFER_MAX_MB", 4000) * 1e6)
    con = connect(path)
    try:
        cur = {oid: (fp, st) for oid, fp, st in con.execute(
            "SELECT offer_id, fp, start_at FROM current WHERE platform = ? AND league = ?", (platform, league))}
        new_rows = []
        for r in rows:
            fp = fingerprint(r)
            old = cur.get(r["offer_id"])
            if old and old[0] == fp and not start_moved(r, old[1]):
                out["unchanged"] += 1
                continue
            cur[r["offer_id"]] = (fp, r["start_at"])
            new_rows.append((r, fp, "changed" if old else "new"))
        with con:
            if over and new_rows:
                out.update(budget_skipped=len(new_rows), reason="size_cap")
                _bump(con, "budget_skipped", len(new_rows))
                con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('budget_full_at', ?)", (captured_at,))
            elif new_rows:
                con.executemany(
                    f"INSERT INTO offers ({', '.join(COLS)}, change, fp, version) VALUES "
                    f"({', '.join('?' * (len(COLS) + 3))})",
                    [tuple(r[c] for c in COLS) + (what, fp, VERSION) for r, fp, what in new_rows])
                con.executemany("INSERT INTO current (platform, league, offer_id, fp, start_at) VALUES (?, ?, ?, ?, ?) "
                                "ON CONFLICT(platform, league, offer_id) DO UPDATE SET fp = excluded.fp, "
                                "start_at = excluded.start_at",
                                [(platform, league, r["offer_id"], fp, r["start_at"]) for r, fp, _ in new_rows])
                for _, _, what in new_rows:
                    out[what] += 1
                _tally(con, platform, league, new_rows, captured_at)
            if out["cut"]:
                _bump(con, "cut_rows", out["cut"])
    finally:
        con.close()
    out["ms"] = round((time.monotonic() - t0) * 1000, 1)
    return out


def hook(platform, league, body, captured_at, source_league=None):
    """The poll's one call: off = returns None at once; on = capture() with every failure swallowed and logged.
    Never raises, never changes `body`."""
    try:
        if not enabled():
            return None
        return capture(platform, league, body, captured_at, source_league)
    except sqlite3.OperationalError as e:            # locked by another writer past BUSY_MS: skip this read
        _log(f"{platform}:{league} skipped ({type(e).__name__}: {str(e)[:120]})")
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}
    except Exception as e:                            # noqa: BLE001 - capture never affects the feed poll
        _log(f"{platform}:{league} failed ({type(e).__name__}: {str(e)[:160]})")
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}


# ----------------------------------------------------------------------------------------------------------- read
def days(base=None):
    """-> [{"day", "bytes"}] of the day files present, newest first."""
    out = []
    try:
        for p in Path(base or root()).iterdir():
            m = _FILE.match(p.name)
            if m:
                out.append({"day": m.group(1), "bytes": _file_bytes(p)})
    except OSError:
        return []
    return sorted(out, key=lambda x: x["day"], reverse=True)


def counts(day, platform=None, league=None, base=None, budget_s=None):
    """Read-only counts of one day file by platform / league / stat label / projection_type. None = no file.
    rc-1c: answered from the stored aggregates (tally / tally_offers, small) when they cover the whole file; otherwise a
    scan of offers under a hard time budget (sqlite progress handler) - over budget -> {"partial": True, "error": ...}
    instead of holding the request worker for a large day file."""
    path = day_path(day, base)
    if not path.exists():
        return None
    budget = COUNTS_BUDGET_S if budget_s is None else budget_s
    deadline = time.monotonic() + budget
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1.0)
    stored, src = False, None
    try:
        where, args = [], []
        if platform:
            where.append("platform = ?")
            args.append(platform)
        if league:
            where.append("league = ?")
            args.append(league)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        meta = {k: v for k, v in con.execute("SELECT k, v FROM meta")}
        stored = meta.get("tally_from_id") == "0"
        if stored:
            # rc-1c review: a file rc-1c created and older code then appended to (rollback + redeploy the same UTC day)
            # has rows without tally - ids are append-only and contiguous, so MAX(id) must equal SUM(tally.rows)
            n_max, n_tal = con.execute("SELECT (SELECT COALESCE(MAX(id), 0) FROM offers), "       # one statement =
                                       "(SELECT COALESCE(SUM(rows), 0) FROM tally)").fetchone()   # one snapshot
            stored = n_max == n_tal
        src = "stored" if stored else "scan"
        # the budget covers the counting queries; the lookups above are index / small-table reads
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_OPS)
        if stored:
            dist = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute(
                "SELECT platform, league, stat_label, projection_type, COUNT(DISTINCT offer_id), "
                f"COUNT(DISTINCT NULLIF(player_id, '')) FROM tally_offers{w} "
                "GROUP BY platform, league, stat_label, projection_type", args)}
            groups = []
            for r in con.execute("SELECT platform, league, stat_label, projection_type, rows, new, changed, first, last "
                                 f"FROM tally{w}", args):
                o, pl = dist.get((r[0], r[1], r[2], r[3]), (0, 0))
                groups.append({"platform": r[0], "league": r[1], "stat_label": r[2] or None,
                               "projection_type": r[3] or None, "rows": r[4], "offers": o, "players": pl, "new": r[5],
                               "changed": r[6], "first": r[7], "last": r[8]})
            groups.sort(key=lambda g: (-g["rows"], g["platform"], g["league"], g["stat_label"] or "",
                                       g["projection_type"] or ""))
            tot = (sum(g["rows"] for g in groups), con.execute(
                f"SELECT COUNT(DISTINCT platform || '|' || offer_id) FROM tally_offers{w}", args).fetchone()[0])
        else:
            groups = [{"platform": r[0], "league": r[1], "stat_label": r[2], "projection_type": r[3], "rows": r[4],
                       "offers": r[5], "players": r[6], "new": r[7], "changed": r[8], "first": r[9], "last": r[10]}
                      for r in con.execute(
                          # same keys as the stored aggregates: '' and NULL are one group, '' is not a player
                          "SELECT platform, league, NULLIF(stat_label, ''), NULLIF(projection_type, ''), COUNT(*), "
                          "COUNT(DISTINCT offer_id), COUNT(DISTINCT NULLIF(player_id, '')), SUM(change = 'new'), "
                          "SUM(change = 'changed'), MIN(captured_at), MAX(captured_at) FROM offers"
                          f"{w} GROUP BY platform, league, COALESCE(stat_label, ''), COALESCE(projection_type, '') "
                          "ORDER BY COUNT(*) DESC, platform, league, COALESCE(stat_label, ''), "
                          "COALESCE(projection_type, '')", args)]
            tot = con.execute(f"SELECT COUNT(*), COUNT(DISTINCT platform || '|' || offer_id) FROM offers{w}",
                              args).fetchone()
    except sqlite3.OperationalError as e:
        if "interrupt" not in str(e).lower():
            raise
        why = "stored aggregates" if stored else "file has no stored aggregates"
        return {"day": day, "bytes": _file_bytes(path), "partial": True, "groups": [], "source": src,
                "error": f"counting stopped after {budget:g} s ({why}); try a platform / league filter"}
    finally:
        con.close()
    return {"day": day, "bytes": _file_bytes(path), "rows": tot[0], "offers": tot[1], "groups": groups, "source": src,
            "budget_skipped": int(meta.get("budget_skipped") or 0), "budget_full_at": meta.get("budget_full_at"),
            "cut_rows": int(meta.get("cut_rows") or 0)}
