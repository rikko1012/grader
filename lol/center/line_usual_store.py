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
  series start. A relinked market therefore counts once, under the series it was finally linked to (lnk-1).
- facts of a past series come only from that series' own pre-start saved forecast record (best_of, role, team, opponent
  factor, team_win); tonight's from the line's latest saved forecast - never recomputed with today's data.
- side: append-only research / admin rows (line_usual.side_row columns), one per sport+key+event+line+dir+codes.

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
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|"
                   r"not validated|no bet|not available|yet)\b", re.I)     # card_grade_inputs.HEDGE (a test pins the two equal)
LAST = {"blocks": {}, "at": None}   # this worker's last cycle: {"platform|market_key": block} for board.json rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, market_key TEXT NOT NULL, stat TEXT NOT NULL,
    scope TEXT NOT NULL, odds_type TEXT, line REAL NOT NULL, seen TEXT NOT NULL, ev_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS closings_market ON closings (platform, market_key, id);
CREATE INDEX IF NOT EXISTS closings_seen ON closings (seen);
CREATE TABLE IF NOT EXISTS side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS side_once ON side (sport, key, event, line, IFNULL(dir, ''), IFNULL(codes, ''));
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
    return con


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


def _mode(xs):
    xs = [x for x in xs if x not in (None, "")]
    return max(set(xs), key=xs.count) if xs else None


def facts(stat, scope, now_ctx, prior_ctx, n, direction, labels=None):
    """Definite pre-game facts that changed vs the series behind the usual line. now_ctx / prior_ctx: _forecast_ctx dicts."""
    out = []
    pc = [c for c in prior_ctx if c]
    if not now_ctx or not pc:
        return out
    up_word = "up" if direction == "above" else "down"
    # format: only Maps 1-3 changes with the series length (3 maps always on a BO5, 2 or 3 on a BO3)
    bos = [c["bo"] for c in pc if c.get("bo")]
    if scope == "123" and now_ctx.get("bo") and len(bos) * 2 >= n and bos:
        base = _mode(bos)
        if now_ctx["bo"] > base:
            out.append({"code": "format_longer", "source": "series format",
                        "text": f"Best of {now_ctx['bo']} tonight (all 3 maps played); the last {n} lines behind the usual were set on best-of-{base} series"})
        elif now_ctx["bo"] < base:
            out.append({"code": "format_shorter", "source": "series format",
                        "text": f"Best of {now_ctx['bo']} tonight (Map 3 only if needed); the last {n} lines behind the usual were set on best-of-{base} series"})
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
    # role change vs the role in those series
    ranks = ROLE_RANK.get(stat)
    role0 = _mode([c.get("role") for c in pc])
    if ranks and now_ctx.get("role") and role0 and now_ctx["role"] != role0 and ranks.get(now_ctx["role"], 0) > ranks.get(role0, 0):
        out.append({"code": "role_up", "source": "lineup", "text": f"Plays {now_ctx['role']} tonight; {role0} in the series behind the usual"})
    # opponent factor (Grader history: kills the opponent concedes per game for kills / assists, kills it scores for deaths)
    opp = [c["opp_factor"] for c in pc if _num(c.get("opp_factor"))]
    if _num(now_ctx.get("opp_factor")) and len(opp) >= lu.MIN_EVENTS:
        m = _median(opp)
        if m > 0 and abs(now_ctx["opp_factor"] / m - 1) >= OPP_REL:
            higher = now_ctx["opp_factor"] > m
            what = "scores" if stat == "deaths" else "concedes"
            code = ("opponent_stronger" if higher else "opponent_weaker") if stat == "deaths" else ("opponent_weaker" if higher else "opponent_stronger")
            out.append({"code": code, "points": "up" if higher else "down", "source": "Grader history",
                        "text": f"Opponent {what} {now_ctx['opp_factor']:.2f}x the league-average kills per game vs a median of {m:.2f}x for the opponents in those series"})
    # team change: definite (a different team id than in every series behind the usual); points the way the line moved
    tids = {c.get("tid") for c in pc if c.get("tid")}
    if now_ctx.get("tid") and tids and now_ctx["tid"] not in tids:
        name = (labels or {}).get(now_ctx["tid"])
        out.append({"code": "team_changed", "points": up_word, "source": "lineup",
                    "text": f"Plays for {name} tonight; a different team in the series behind the usual" if name
                    else "Plays for a different team than in the series behind the usual"})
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
        starts = {}
        for i in range(0, len(sids), PARAMS):
            part = sids[i:i + PARAMS]
            for sid, a, b in con.execute(f"SELECT sid, scheduled_utc, first_game_utc FROM c_series WHERE sid IN ({','.join('?' * len(part))})", part):
                starts[sid] = z(a or b)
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
                if not st or seen >= st:
                    continue            # seen at or after the series start: not a closing line
                prior.setdefault((cp, stat, scope, p), []).append(
                    {"event": sid, "start": st, "line": line, "seen": seen, "line_type": "standard", "market": k})
        labels = {r[0]: r[1] for r in con.execute("SELECT eid, label FROM entities WHERE kind = 'team'")} if cur else {}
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
            direction = lu.moved(c["line"], u)
            fs = []
            if direction and time.monotonic() - t0 < budget_s:
                rows = prior[(c["pid"], c["stat"], c["scope"], c["platform"])]
                used = {}
                for r in rows:
                    if r["event"] != c["sid"] and u["first"] <= r["start"] <= u["last"]:
                        if r["event"] not in used or r["seen"] > used[r["event"]]["seen"]:
                            used[r["event"]] = r
                pctx = [_forecast_ctx(con, c["platform"], r["market"], r["event"], before=r["start"]) for r in used.values()]
                fs = facts(c["stat"], c["scope"], _forecast_ctx(con, c["platform"], c["market_key"], c["sid"]), pctx, len(used),
                           direction, labels)
            elif direction:
                stats["budget_hit"] = True
            peers = [g for kk, g in rel.get((c["sid"], c["platform"]), []) if kk != k]
            b = lu.block(c["line"], u, fs, peers, basis=f"{c['platform']} standard closing lines, {SCOPE_LABEL[c['scope']]}", hedge=HEDGE)
            if not b:
                continue
            b["headline"] = lu.headline(b)
            b["first"], b["last"] = u["first"][:10], u["last"][:10]
            blocks[k] = b
            stats["with_usual"] += 1
            if b["dir"]:
                stats["moved"] += 1
                stats["explained"] += bool(b["explained"])
            row = lu.side_row(SPORT, f"{c['pid']}|{c['stat']}|{c['scope']}|{c['platform']}", c["sid"], b, now_s)
            if row:
                side_rows.append(row)
        with ul:
            for r in side_rows:
                x = ul.execute("INSERT OR IGNORE INTO side (version, sport, key, event, line, usual, n, gap, dir, explained, codes, at) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (r["version"], r["sport"], r["key"], r["event"], r["line"], r["usual"], r["n"], r["gap"], r["dir"],
                                None if r["explained"] is None else int(r["explained"]), r["codes"], r["at"]))
                stats["side_written"] += x.rowcount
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
        last = "id IN (SELECT MAX(id) FROM side GROUP BY key, event, line)"     # a line later explained counts once, explained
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
