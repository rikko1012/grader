"""lu-1 for LoL: closing lines, the "line vs usual" block per open standard line, and the esports side store.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

Minimal esports side store of its own (the CS2 branch's store module is not on this branch): one SQLite file next to lol.db
(<center>/line_usual.db), never lol.db itself, so no saved forecast, link, settlement or state_sha changes. Worker only: one
pass per forecast cycle (worker.build_loop, its own stage after forecast.run, outside forecast_one, which the lpf-1 pre-pass
calls twice). Nothing here moves a side, chance, letter, stake, units, settlement, forecast id or model tag (weight 0).

- closings: one row per change of a STANDARD single-market line (PrizePicks standard, Underdog balanced; goblin / demon /
  promo / flash lines never) read from the append-only market_events archive by an id cursor (bounded chunk per cycle, the
  archive since 2026-10-17 included). Identity is resolved when read: the market's final matched link (market_links, the
  canonical pid), the event is that link's series (sid), and the closing is the market's last line seen before the
  series start (the EARLIER of scheduled_utc and first_game_utc). A relinked market therefore counts once, under the series it
  was finally linked to (lnk-1). Nullified / forfeited series (c_series.nullified / ff) never count toward the usual line.
- facts of a past series come only from that series' own pre-start saved forecast record (best_of, role, team, opponent
  factor, team_win); this match's from the line's latest saved forecast - never recomputed with today's data.
- side: append-only research / admin rows (line_usual.side_row columns + the series start). A row is inserted when no row exists
  yet for (sport, key, event, line) or when the LATEST row of that (sport, key, event, line) differs in any of dir, codes, usual,
  n, gap, explained (A -> B -> A writes three rows; a line that stops being moved gets a row with dir NULL), so the latest row
  always equals what the card shows now. Never updated or deleted; summaries read the latest row per (sport, key, event, line).
  Only lines whose series has not started get a block or a row.

SCOUT_LINE_USUAL=0 switches it off (read every cycle): nothing is read or written and board.json is byte-identical.
"""
import json
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from .. import line_usual as lu
from . import store

FLAG = "SCOUT_LINE_USUAL"
SPORT = "lol"
CHUNK = 20000               # market_events rows read per cycle (the cursor resumes; the archive back-fills over a few cycles)
PARAMS = 400
KEEP_DAYS = 240             # closings / links read back this far (LoL seasons: a usual line older than that is stale)
BUDGET_S = 5.0
LATEST_UNEXPLAINED = 60
SUMMARY_FILE = "line_usual.json"
SCOPE = {"maps_1": "1", "maps_1_2": "12", "maps_1_2_3": "123"}
SCOPE_LABEL = {"1": "Map 1", "12": "Maps 1-2", "123": "Maps 1-3"}
STATS = ("kills", "assists", "deaths")
FAV_MIN = 0.10              # favourite_more / underdog_more: team win chance at least 10 points from those series' median
OPP_REL = 0.10              # opponent factor at least 10% from those series' median
# kills by role (more kills higher): a move toward a carry role is a role_up for kills; assists: support / jungle highest
ROLE_RANK = {"kills": {"bot": 4, "mid": 4, "top": 3, "jungle": 3, "support": 1},
             "assists": {"support": 4, "jungle": 3, "mid": 2, "top": 1, "bot": 2}}
# team_changed is NOT emitted: a team change carries no direction of its own in the saved records, and copying the line's
# direction would mark every move of a moved player as explained (an invented reason).
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|"
                   r"not validated|no bet|not available|yet)\b", re.I)     # card_grade_inputs.HEDGE (a test pins the two equal)
LAST = {"blocks": {}, "at": None}   # this worker's last cycle: {"platform|market_key": block} for board.json rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, market_key TEXT NOT NULL, stat TEXT NOT NULL,
    scope TEXT NOT NULL, odds_type TEXT, line REAL NOT NULL, seen TEXT NOT NULL, ev_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS closings_market ON closings (platform, market_key, id);
CREATE INDEX IF NOT EXISTS closings_seen ON closings (seen);
CREATE TABLE IF NOT EXISTS side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL, start TEXT);
DROP INDEX IF EXISTS side_once;
CREATE INDEX IF NOT EXISTS side_at ON side (sport, at);
CREATE TRIGGER IF NOT EXISTS side_no_update BEFORE UPDATE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TRIGGER IF NOT EXISTS side_no_delete BEFORE DELETE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def on():
    return os.environ.get(FLAG, "1") != "0"


def db_path():
    return store.db_path().parent / "line_usual.db"


def connect(path=None):
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    side_migrate(con)
    return con


SIDE_CMP = ("dir", "codes", "usual", "n", "gap", "explained")


def side_migrate(con):
    """An older side table (first lu-1 build): add the start column (old rows keep NULL - no UPDATE) and the lookup index."""
    if "start" not in {r[1] for r in con.execute("PRAGMA table_info(side)")}:
        con.execute("ALTER TABLE side ADD COLUMN start TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS side_key ON side (sport, key, event, line, id)")
    con.execute("CREATE INDEX IF NOT EXISTS side_event ON side (sport, event)")      # side_write's latest-row lookup
    con.commit()


def _state(vals):
    """(dir, codes, usual, n, gap, explained) in one normal form ('' / NULL codes alike, explained 0 / 1 / None)."""
    d, codes, usual, n, gap, x = vals
    return (d or None, codes or "", None if usual is None else float(usual), None if n is None else int(n),
            None if gap is None else float(gap), None if x is None else int(bool(x)))


def side_write(con, rows):
    """The shared side-store rule (insert-on-change vs the LATEST row). rows: line_usual.side_row dicts + "start". -> rows
    inserted. One bulk read of the latest row per (sport, key, event, line) of this pass's events; the in-memory latest is
    updated after each insert (two markets on one canonical key + line in the same pass write once)."""
    latest, groups = {}, {}
    for r in rows:
        groups.setdefault(r["sport"], set()).add(r["event"])
    for sport, events in groups.items():
        evs = sorted(events)
        for i in range(0, len(evs), PARAMS):
            part = evs[i:i + PARAMS]
            for row in con.execute(
                    "SELECT key, event, line, dir, codes, usual, n, gap, explained FROM side WHERE id IN (SELECT MAX(id) FROM side "
                    f"WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, line)", [sport] + part):
                latest[(sport, row[0], row[1], row[2])] = _state(row[3:])
    n = 0
    with con:
        for r in rows:
            k, st = (r["sport"], r["key"], r["event"], r["line"]), _state([r[c] for c in SIDE_CMP])
            if latest.get(k) == st:
                continue
            con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r["version"], r["sport"], r["key"], r["event"], r.get("start"), r["line"], r["usual"], r["n"], r["gap"],
                         st[0], st[5], st[1], r["at"]))
            latest[k] = st
            n += 1
    return n


def headline(b):
    """Member sentence for a moved line, numbers only, gender-neutral (the shared core wording)."""
    if not b or not b.get("dir"):
        return None
    word = "above" if b["dir"] == "above" else "below"
    return f"Line {b['line']:g} is {abs(b['gap']):g} {word} usual {b['usual']:g} (avg closing line, last {b['n']})"


def z(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def standard(odds_type, promo=None, flash=None):
    return lu.is_standard(odds_type) and not promo and flash is None


def _meta(con, k, default=None):
    r = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return json.loads(r[0]) if r else default


def _set_meta(con, k, v):
    con.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, json.dumps(v)))


# ------------------------------------------------------------------------------------------------ closings (collection)

def collect(con, ul, chunk=CHUNK):
    """Read market_events after the cursor (one bounded chunk) into closings: standard single markets of a modelled stat,
    a numeric line, not removed; insert only when the market's line changed. -> (rows written, archive rows read)."""
    cursor = int(_meta(ul, "cursor", 0) or 0)
    rows = con.execute("SELECT id, platform, market_key, event, observed_at, stat, scope, market_type, odds_type, line, "
                       "json_extract(data, '$.extra.is_promo'), json_extract(data, '$.extra.flash_sale_line_score') "
                       "FROM market_events WHERE id > ? ORDER BY id LIMIT ?", (cursor, chunk)).fetchall()
    if not rows:
        return 0, 0
    keep = [r for r in rows if r[3] != "removed" and r[7] == "single" and r[5] in STATS and SCOPE.get(r[6] or "")
            and _num(r[9]) and standard(r[8], r[10], r[11])]
    last = {}
    keys = sorted({(r[1], r[2]) for r in keep})
    for i in range(0, len(keys), PARAMS // 2):
        part = keys[i:i + PARAMS // 2]
        cond = " OR ".join("(platform = ? AND market_key = ?)" for _ in part)
        for p, k, line in ul.execute(f"SELECT platform, market_key, line FROM closings WHERE id IN (SELECT MAX(id) FROM closings "
                                     f"WHERE {cond} GROUP BY platform, market_key)", [x for pk in part for x in pk]):
            last[(p, k)] = line
    n = 0
    with ul:
        for r in keep:
            if last.get((r[1], r[2])) == float(r[9]):
                continue
            ul.execute("INSERT INTO closings (platform, market_key, stat, scope, odds_type, line, seen, ev_id) VALUES (?,?,?,?,?,?,?,?)",
                       (r[1], r[2], r[5], SCOPE[r[6]], r[8], float(r[9]), z(r[4]), r[0]))
            last[(r[1], r[2])] = float(r[9])
            n += 1
        _set_meta(ul, "cursor", rows[-1][0])
    return n, len(rows)


# ------------------------------------------------------------------------------------------------ the cycle

def _canon(con, cache, eid):
    if not eid:
        return eid
    if eid not in cache:
        cache[eid] = store.canonical_id(con, eid)
    return cache[eid]


def _forecast_ctx(con, platform, market_key, sid, before=None):
    """The latest saved forecast of this market (before `before` when given, same series): its own saved values only."""
    q = ("SELECT forecast_at, sid, tid, opp_tid, role, best_of, series_start, inputs FROM lol_forecasts WHERE platform = ? AND "
         "market_key = ?" + (" AND forecast_at < ?" if before else "") + " ORDER BY id DESC LIMIT 1")
    r = con.execute(q, (platform, market_key, before) if before else (platform, market_key)).fetchone()
    if not r or r[1] != sid:
        return None
    try:
        inp = json.loads(r[7] or "{}")
    except ValueError:
        inp = {}
    tw = inp.get("team_win") or {}
    mk = tw.get("market") or {}
    return {"at": r[0], "tid": r[2], "opp": r[3], "role": r[4], "bo": r[5], "elo": tw.get("elo"),
            "mkt": mk.get("p") if mk.get("found") and _num(mk.get("p")) else None,
            "opp_factor": inp.get("opp_factor") if _num(inp.get("opp_factor")) else None}


def _median(xs):
    xs = [x for x in xs if _num(x)]
    return median(xs) if xs else None


def _all_one(prior_ctx, n, k):
    """The one value of k shared by EVERY usual-line series (each with a saved pre-start record), else None."""
    pc = list(prior_ctx or ())
    if not n or len(pc) != n or not all(c for c in pc):
        return None
    vals = {c.get(k) for c in pc}
    return next(iter(vals)) if len(vals) == 1 and next(iter(vals)) not in (None, "") else None


def facts(stat, scope, now_ctx, prior_ctx, n, direction):
    """Definite pre-game facts that changed vs the series behind the usual line. now_ctx / prior_ctx: _forecast_ctx dicts
    (prior_ctx: one per usual-line series, None when that series has no saved pre-start record); n = usual-line series."""
    out = []
    pc = [c for c in prior_ctx if c]
    if not now_ctx or not pc:
        return out
    # format: only Maps 1-3 changes with the series length (3 maps always on a BO5, 2 or 3 on a BO3). Only when EVERY usual-line
    # series has a known format and all share one value different from this match's (the text states the exact count)
    base = _all_one(prior_ctx, n, "bo")
    if scope == "123" and now_ctx.get("bo") and isinstance(base, int) and now_ctx["bo"] != base:
        more = now_ctx["bo"] > base
        out.append({"code": "format_longer" if more else "format_shorter", "source": "series format",
                    "text": f"Best of {now_ctx['bo']} for this match ({'all 3 maps played' if more else 'Map 3 only if needed'}); "
                            f"the last {n} usual-line matches were best of {base}"})
    # win chance: market vs market when both exist, else Grader (Elo) vs Grader
    for k, label in (("mkt", "market"), ("elo", "Grader")):
        prior = [c[k] for c in pc if _num(c.get(k))]
        if _num(now_ctx.get(k)) and len(prior) >= lu.MIN_EVENTS:
            m = _median(prior)
            d = now_ctx[k] - m
            if abs(d) >= FAV_MIN:
                code = "favourite_more" if d > 0 else "underdog_more"
                more = (d > 0) != (stat == "deaths")       # deaths: a bigger favourite dies less
                out.append({"code": code, "points": "up" if more else "down", "source": "Polymarket" if k == "mkt" else "Grader Elo",
                            "as_of": now_ctx.get("at"),
                            "text": f"Team win chance {now_ctx[k] * 100:.0f}% ({label}) vs a median of {m * 100:.0f}% in those {len(prior)} series"})
            break
    # role change: only vs ONE role shared by every usual-line series
    ranks = ROLE_RANK.get(stat)
    role0 = _all_one(prior_ctx, n, "role")
    if ranks and now_ctx.get("role") and role0 and now_ctx["role"] != role0 and ranks.get(now_ctx["role"], 0) > ranks.get(role0, 0):
        out.append({"code": "role_up", "source": "lineup",
                    "text": f"Plays {now_ctx['role']} for this match; {role0} in each of the last {n} usual-line matches"})
    # opponent factor (Grader history: kills the opponent concedes per game for kills / assists, kills it scores for deaths)
    opp = [c["opp_factor"] for c in pc if _num(c.get("opp_factor"))]
    if _num(now_ctx.get("opp_factor")) and len(opp) >= lu.MIN_EVENTS:
        m = _median(opp)
        if m > 0 and abs(now_ctx["opp_factor"] / m - 1) >= OPP_REL:
            higher = now_ctx["opp_factor"] > m
            code = ("opponent_stronger" if higher else "opponent_weaker") if stat == "deaths" else ("opponent_weaker" if higher else "opponent_stronger")
            # the saved opp_factor is the Grader's own (shrunk) opponent estimate, not a raw rate: labelled as such
            out.append({"code": code, "points": "up" if higher else "down", "source": "Grader opponent factor", "as_of": now_ctx.get("at"),
                        "text": f"Grader opponent factor {now_ctx['opp_factor']:.2f} for this match vs a median of {m:.2f} in those {len(opp)} usual-line matches"})
    # a fact whose own direction contradicts its code's registered direction (deaths: a bigger favourite / a stronger opponent)
    # is not emitted: the card (card_grade_inputs.line_vs_usual) drops such a code by its registered set, so keeping it here
    # would log "explained" for a card that shows the gap alone
    out = [f for f in out if not (f.get("points") == "down" and f["code"] in lu.UP) and not (f.get("points") == "up" and f["code"] in lu.DOWN)]
    for f in out:
        f.setdefault("used", False)
    return out


OPEN_Q = ("SELECT l.platform, l.market_key, l.sid, l.pid, e.stat, e.scope, e.market_type, e.odds_type, e.line, "
          "json_extract(e.data, '$.extra.is_promo'), json_extract(e.data, '$.extra.flash_sale_line_score') "
          "FROM market_links l JOIN market_state s ON s.platform = l.platform AND s.market_key = l.market_key "
          "JOIN market_events e ON e.id = s.last_event_id WHERE l.status = 'matched' AND s.open = 1")


def cycle(con, now=None, path=None, budget_s=BUDGET_S, chunk=CHUNK):
    """One pass: collect closings, then a block for every open standard line with a usual line. -> stats. LAST holds the
    blocks for worker.attach_board. Never writes lol.db."""
    if not on():
        LAST.update(blocks={}, at=None)
        return {"off": True}
    t0 = time.monotonic()
    now_s = z(now.isoformat()) if isinstance(now, datetime) else (z(now) or z(datetime.now(timezone.utc).isoformat()))
    stats = {"version": lu.VERSION, "open_standard": 0, "with_usual": 0, "moved": 0, "explained": 0, "side_written": 0}
    ul = connect(path)
    try:
        stats["closings_written"], read = collect(con, ul, chunk)
        if read >= chunk:
            # still reading the archive back (a full chunk): no usual line from a half-read archive - no block, no side row
            stats["backfilling"] = True
            LAST.update(blocks={}, at=now_s)
            return stats
        cache = {}
        cur = []
        for r in con.execute(OPEN_Q).fetchall():
            if r[6] != "single" or r[4] not in STATS or not SCOPE.get(r[5] or "") or not _num(r[8]) or not standard(r[7], r[9], r[10]):
                continue
            cur.append({"platform": r[0], "market_key": r[1], "sid": r[2], "pid": _canon(con, cache, r[3]), "stat": r[4],
                        "scope": SCOPE[r[5]], "line": float(r[8])})
        stats["open_standard"] = len(cur)
        if not cur:
            LAST.update(blocks={}, at=now_s)
            return stats
        pids = {c["pid"] for c in cur}
        links = {}
        for p, k, sid, pid, tid in con.execute("SELECT platform, market_key, sid, pid, tid FROM market_links WHERE status = 'matched'"):
            cp = _canon(con, cache, pid)
            if cp in pids:
                links[(p, k)] = (sid, cp)
        sids = sorted({v[0] for v in links.values()} | {c["sid"] for c in cur})
        starts, void = {}, set()
        for i in range(0, len(sids), PARAMS):
            part = sids[i:i + PARAMS]
            for sid, a, b, nul, ff in con.execute("SELECT sid, scheduled_utc, first_game_utc, nullified, ff FROM c_series WHERE sid IN "
                                                  f"({','.join('?' * len(part))})", part):
                known = [t for t in (z(a), z(b)) if t]
                starts[sid] = min(known) if known else None      # the earlier one: a series that began early never lends an in-play line
                if nul or ff:
                    void.add(sid)
        cur = [c for c in cur if starts.get(c["sid"]) and starts[c["sid"]] > now_s]   # started (or no start): no block, no row
        stats["open_prestart"] = len(cur)
        lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
        prior = {}
        keys = sorted(links)
        for i in range(0, len(keys), PARAMS // 2):
            part = keys[i:i + PARAMS // 2]
            cond = " OR ".join("(platform = ? AND market_key = ?)" for _ in part)
            for p, k, stat, scope, line, seen in ul.execute(
                    f"SELECT platform, market_key, stat, scope, line, seen FROM closings WHERE seen >= ? AND ({cond}) ORDER BY id",
                    [lo] + [x for pk in part for x in pk]):
                sid, cp = links[(p, k)]
                st = starts.get(sid)
                if not st or seen >= st or sid in void:
                    continue            # seen at or after the series start: not a closing line; nullified / forfeited: not counted
                prior.setdefault((cp, stat, scope, p), []).append(
                    {"event": sid, "start": st, "line": line, "seen": seen, "line_type": "standard", "market": k})
        found = {}
        for c in cur:
            u = lu.usual(prior.get((c["pid"], c["stat"], c["scope"], c["platform"])) or [], current_event=c["sid"], now=now_s)
            if u:
                found[f"{c['platform']}|{c['market_key']}"] = (c, u)
        rel = {}
        for k, (c, u) in found.items():
            rel.setdefault((c["sid"], c["platform"]), []).append((k, (c["line"] - u["usual"]) / max(abs(u["usual"]), 1.0)))
        blocks, side_rows = {}, []
        for k, (c, u) in found.items():
            if time.monotonic() - t0 >= budget_s:
                stats["budget_hit"] = True          # out of time: no block and no side row for the rest (never a false "unexplained")
                break
            direction = lu.moved(c["line"], u)
            fs = []
            if direction:
                rows = prior[(c["pid"], c["stat"], c["scope"], c["platform"])]
                used = {}
                for r in rows:
                    if r["event"] != c["sid"] and u["first"] <= r["start"] <= u["last"]:
                        if r["event"] not in used or r["seen"] > used[r["event"]]["seen"]:
                            used[r["event"]] = r
                pctx = [_forecast_ctx(con, c["platform"], r["market"], r["event"], before=r["start"]) for r in used.values()]
                fs = facts(c["stat"], c["scope"], _forecast_ctx(con, c["platform"], c["market_key"], c["sid"]), pctx, len(used),
                           direction)
            peers = [g for kk, g in rel.get((c["sid"], c["platform"]), []) if kk != k]
            b = lu.block(c["line"], u, fs, peers, basis=f"{c['platform']} standard closing lines, {SCOPE_LABEL[c['scope']]}", hedge=HEDGE)
            if not b:
                continue
            b["headline"] = headline(b)
            b["first"], b["last"] = u["first"][:10], u["last"][:10]
            blocks[k] = b
            stats["with_usual"] += 1
            if b["dir"]:
                stats["moved"] += 1
                stats["explained"] += bool(b["explained"])
            row = lu.side_row(SPORT, f"{c['pid']}|{c['stat']}|{c['scope']}|{c['platform']}", c["sid"], b, now_s)
            if row:
                row["start"] = starts.get(c["sid"])
                side_rows.append(row)
        stats["side_written"] = side_write(ul, side_rows)
        LAST.update(blocks=blocks, at=now_s)
        stats["seconds"] = round(time.monotonic() - t0, 3)
        return stats
    finally:
        ul.close()


def attach_board(b):
    """Copy this cycle's block onto each board.json row of the same market AND the same line (admin board + workspace_lol).
    Off / no blocks: the board dict is not touched."""
    if not on() or not isinstance(b, dict):
        return b
    blocks = LAST.get("blocks") or {}
    if not blocks:
        return b
    for r in b.get("rows") or []:
        x = blocks.get(f"{r.get('platform')}|{r.get('market_key')}")
        if x and _num(r.get("line")) and float(r["line"]) == x["line"]:
            r["line_vs_usual"] = x
    return b


def summary(path=None, limit=LATEST_UNEXPLAINED):
    """The bounded admin view (worker writes it as line_usual.json; /admin/lol/line_usual.json serves the file)."""
    p = Path(path or db_path())
    if not p.exists():
        return {"sport": SPORT, "rows": 0, "note": "not written yet"}
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    try:
        last = "id IN (SELECT MAX(id) FROM side GROUP BY sport, key, event, line)"   # the latest row per line = what the card shows
        n, moved, unexplained = con.execute(f"SELECT COUNT(*), SUM(dir IS NOT NULL), SUM(dir IS NOT NULL AND explained = 0) FROM side WHERE {last}").fetchone()
        closings = con.execute("SELECT COUNT(*), MIN(seen), MAX(seen) FROM closings").fetchone()
        codes = {}
        for (c,) in con.execute(f"SELECT codes FROM side WHERE {last} AND dir IS NOT NULL AND codes != '' ORDER BY id DESC LIMIT 5000"):
            for x in c.split(","):
                codes[x] = codes.get(x, 0) + 1
        latest = [dict(zip(("key", "event", "line", "usual", "n", "gap", "dir", "at"), r)) for r in con.execute(
            f"SELECT key, event, line, usual, n, gap, dir, at FROM side WHERE {last} AND dir IS NOT NULL AND explained = 0 ORDER BY id DESC LIMIT ?",
            (int(limit),))]
    finally:
        con.close()
    moved, unexplained = moved or 0, unexplained or 0
    return {"sport": SPORT, "version": lu.VERSION, "flag": on(), "at": LAST.get("at"), "rows": n, "moved": moved,
            "unexplained": unexplained, "unexplained_rate": round(unexplained / moved, 4) if moved else None, "codes": codes,
            "closings": {"rows": closings[0], "first_seen": closings[1], "last_seen": closings[2]}, "latest_unexplained": latest}
