"""lu-1 for soccer and tennis: closing lines, the "line vs usual" block per standard offer, and the side store.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

Worker only (expansion_research._publish, after the research queue): nothing here runs on a member request, reads a provider
or moves a side, chance, letter, stake, forecast id or model tag (every reason is weight 0, owner grading-factor rule).

- closings: one row per change of a STANDARD line (PrizePicks standard, Underdog balanced; demons / goblins never) per
  platform x canonical player x stat x scope x canonical event, observed while the offer is on the board (always before its
  listed start). Each row keeps the grade-time facts of that event (ctx: best_of, opponent rank, last match date),
  so a later "vs those matches" comparison reads what was known then, never a later file. The usual line of an event is
  its latest row (line_usual.usual: latest seen per event).
- side: the append-only research / admin record (line_usual.side_row columns + the event start). A row is inserted when no row
  exists yet for (sport, key, event, line) or when the LATEST row of that (sport, key, event, line) differs in any of dir, codes,
  usual, n, gap, explained (A -> B -> A writes three rows; a line that stops being moved gets a row with dir NULL), so the latest
  row always equals what the card shows now. Never updated or deleted; summaries read the latest row per (sport, key, event, line).
- One SQLite file per sport (<expansion>/<sport>/line-usual.db), apart from quotes.db (its 250 MB cap pauses or skips
  revisions; standard closings must never pause with it). Bounded: indexed, small rows, closings older than KEEP_DAYS pruned; side rows are never deleted.

lu-2 additions (owner 2026-11-29, research/eval_1129/PREREG_LX2_AMEND1.md), by ADD COLUMN / new tables only (no existing row
is touched):
- each side row carries the exact forecast revision on the published board at grade time (forecast id, model version, the
  ORIGINAL selected side, the offer id + revision and its observed time), read from forecasts.json and never recomputed. A new
  forecast id, side or offer revision is a change, so the latest row always names the revision the card shows;
- closings carry the market variant, offer id and revision; sightings keep the last pre-start observation of each
  (platform, player, stat, scope, event, variant): the proof that a closing line was still on the board near the start;
- closing_compare: the original side vs the verified closing of the SAME book, event, player, stat, period and variant,
  observed at or before the start - "available" with the movement, else "unavailable" with a reason code (never zero
  movement). It describes line movement after the grade, relative to the original side; it is not evidence of profit or
  accuracy;
- coverage: every pre-start board line of a pass lands in exactly one bucket (with a usual line, or why it has none).
The report (summary + closing comparison + the last coverage passes) is built in this worker pass at most every
REPORT_EVERY_S and saved to <dir>/line-usual-report.json; the admin route serves that file and never queries the store.

SCOUT_LINE_USUAL=0 switches it off: nothing is read or written and research.json / the board bytes are as before.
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

from . import line_usual as lu

FLAG = "SCOUT_LINE_USUAL"
DB_NAME = "line-usual.db"
BUDGET_S = 3.0              # the post-pass's own cap inside research publish (one bulk read + the writes)
KEEP_DAYS = 120             # closings older than this are pruned (the usual line needs the last 10 events only)
PARAMS = 400                # SQLite parameters per IN (...) chunk
BLOCK_BYTES = 250_000       # research.json budget of the line_usual map (inside saved()'s 4,000,000-byte read limit)
LATEST_UNEXPLAINED = 60
REPORT_FILE = "line-usual-report.json"
REPORT_EVERY_S = 300        # the admin report is rebuilt at most every 5 minutes, in this worker pass (never per request)
REPORT_DAYS = 45            # closing comparison: lines of events that start in the last 45 days (or later)
REPORT_LIMIT = 20000        # ... at most this many lines per sport
REPORT_SAMPLE = 60          # rows listed per status in the report (the counts cover every line)
VERIFY_MIN = 120            # a closing is verified only when that line was still seen within 120 min before the start
COVERAGE_PASSES = 48        # per-pass coverage kept in the report
UNAVAILABLE = ("no_closing", "post_lock_only", "alternate_only", "variant_unknown", "event_not_started")
# coverage buckets: every pre-start board line of a pass lands in exactly one (with_usual, or the reason it has none)
COVERAGE = ("with_usual", "fewer_than_3_events", "alternate_line", "unsupported_period", "no_history_source",
            "identity_unresolved", "stale_or_missing_price", "folded_duplicate", "budget_not_reached")
LABEL = "line movement after the grade, relative to the original side"
MOVEMENT_DEF = ("movement = closing line - line at grade; toward_side = movement for an original Over, -movement for an "
                "original Under (positive = the line moved the way the original side pointed). Not evidence of profit or accuracy.")

# The member-text hedge list (card_grade_inputs.HEDGE; this package imports no hub module, a test pins the two equal).
HEDGE = re.compile(r"\b(unconfirmed|may|likely|pending|unknown|questionable|doubtful|probable|day[-_ ]to[-_ ]day|uncertain|"
                   r"not validated|no bet|not available|yet)\b", re.I)

# Stats where a weaker opponent means MORE of the stat for the player (tennis). Totals of both players (games_played,
# sets_played, tie_breakers_played) and errors (double_faults) are left out: the direction is not one-way.
OPPONENT_UP = {"aces", "games_won", "breakpoints_won", "sets_won", "fantasy_tennis"}
FORM_ABS, FORM_REL = 0.5, 0.10      # form_up / form_down: last-5 average vs the usual line, at least this far
REST_MIN_DAYS = 3                   # rest_change: this match's days since the last stored match vs the usual-line games' median
RANK_RATIO, RANK_MIN = 2.0, 20      # opponent_weaker / stronger: rank at least 2x (and 20 places) away from those opponents' median

SCHEMA = """
CREATE TABLE IF NOT EXISTS closings (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, player TEXT NOT NULL, stat TEXT NOT NULL,
    scope TEXT NOT NULL, event TEXT NOT NULL, start TEXT NOT NULL, line REAL NOT NULL, seen TEXT NOT NULL, ctx TEXT);
CREATE INDEX IF NOT EXISTS closings_key ON closings (player, stat, scope, platform, start);
CREATE INDEX IF NOT EXISTS closings_event ON closings (event);
CREATE TABLE IF NOT EXISTS side (id INTEGER PRIMARY KEY, version TEXT, sport TEXT NOT NULL, key TEXT NOT NULL, event TEXT NOT NULL,
    line REAL, usual REAL, n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT, at TEXT NOT NULL, start TEXT);
DROP INDEX IF EXISTS side_once;
CREATE INDEX IF NOT EXISTS side_at ON side (sport, at);
CREATE TRIGGER IF NOT EXISTS side_no_update BEFORE UPDATE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TRIGGER IF NOT EXISTS side_no_delete BEFORE DELETE ON side BEGIN SELECT RAISE(ABORT, 'side is append-only'); END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sightings (platform TEXT NOT NULL, player TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL,
    event TEXT NOT NULL, variant TEXT NOT NULL, line REAL, offer_id TEXT, revision TEXT, start TEXT, last_seen TEXT NOT NULL,
    PRIMARY KEY (platform, player, stat, scope, event, variant));
CREATE INDEX IF NOT EXISTS sightings_event ON sightings (event);
"""
SIDE_ADD = {"variant": "TEXT", "offer_id": "TEXT", "offer_revision": "TEXT", "observed_at": "TEXT", "forecast_id": "TEXT",
            "model_version": "TEXT", "side": "TEXT"}
CLOSINGS_ADD = {"variant": "TEXT", "offer_id": "TEXT", "revision": "TEXT"}


def on():
    return os.environ.get(FLAG, "1") != "0"


def z(s):
    """Any ISO UTC time -> 'YYYY-MM-DDTHH:MM:SSZ' (string comparisons in line_usual.usual need one format)."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _days(a, b):
    try:
        return (datetime.fromisoformat(a.replace("Z", "+00:00")) - datetime.fromisoformat(b.replace("Z", "+00:00"))).total_seconds() / 86400
    except (AttributeError, ValueError, TypeError):
        return None


def connect(directory):
    p = Path(directory)
    p.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p / DB_NAME), timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    side_migrate(con)
    return con


SIDE_CMP = ("dir", "codes", "usual", "n", "gap", "explained", "forecast_id", "side", "offer_revision")
SIDE_EXTRA = ("variant", "offer_id", "offer_revision", "observed_at", "forecast_id", "model_version", "side")


def side_migrate(con):
    """Older side / closings tables (earlier lu-1 builds): ADD COLUMN only (old rows keep NULL - no UPDATE) + the indexes."""
    have = {r[1] for r in con.execute("PRAGMA table_info(side)")}
    for col, typ in (("start", "TEXT"),) + tuple(SIDE_ADD.items()):
        if col not in have:
            con.execute(f"ALTER TABLE side ADD COLUMN {col} {typ}")
    have = {r[1] for r in con.execute("PRAGMA table_info(closings)")}
    for col, typ in CLOSINGS_ADD.items():
        if col not in have:
            con.execute(f"ALTER TABLE closings ADD COLUMN {col} {typ}")
    con.execute("CREATE INDEX IF NOT EXISTS side_key ON side (sport, key, event, line, id)")
    con.execute("CREATE INDEX IF NOT EXISTS side_event ON side (sport, event)")      # side_write's latest-row lookup
    con.execute("CREATE INDEX IF NOT EXISTS side_start ON side (sport, start)")      # closing_compare's bounded window
    con.commit()


def _state(vals):
    """(dir, codes, usual, n, gap, explained, forecast id, side, offer revision) in one normal form ('' / NULL codes alike,
    explained 0 / 1 / None). A new forecast revision, side or offer revision is a change of state."""
    d, codes, usual, n, gap, x, fid, side, rev = (list(vals) + [None] * 9)[:9]
    return (d or None, codes or "", None if usual is None else float(usual), None if n is None else int(n),
            None if gap is None else float(gap), None if x is None else int(bool(x)), fid or None, side or None, rev or None)


def side_write(con, rows):
    """The shared side-store rule (insert-on-change vs the LATEST row). rows: line_usual.side_row dicts + "start". -> rows
    inserted. One bulk read of the latest row per (sport, key, event, line) of this pass's events; the in-memory latest is
    updated after each insert (two offers on one canonical key + line in the same pass write once)."""
    latest, groups = {}, {}
    for r in rows:
        groups.setdefault(r["sport"], set()).add(r["event"])
    for sport, events in groups.items():
        evs = sorted(events)
        for i in range(0, len(evs), PARAMS):
            part = evs[i:i + PARAMS]
            for row in con.execute(
                    "SELECT key, event, line, dir, codes, usual, n, gap, explained, forecast_id, side, offer_revision FROM side "
                    "WHERE id IN (SELECT MAX(id) FROM side "
                    f"WHERE sport = ? AND event IN ({','.join('?' * len(part))}) GROUP BY key, event, line)", [sport] + part):
                latest[(sport, row[0], row[1], row[2])] = _state(row[3:])
    n = 0
    with con:
        for r in rows:
            k, st = (r["sport"], r["key"], r["event"], r["line"]), _state([r.get(c) for c in SIDE_CMP])
            if latest.get(k) == st:
                continue
            con.execute("INSERT INTO side (version, sport, key, event, start, line, usual, n, gap, dir, explained, codes, at, "
                        f"{', '.join(SIDE_EXTRA)}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?{',?' * len(SIDE_EXTRA)})",
                        (r["version"], r["sport"], r["key"], r["event"], r.get("start"), r["line"], r["usual"], r["n"], r["gap"],
                         st[0], st[5], st[1], r["at"]) + tuple(r.get(c) for c in SIDE_EXTRA))
            latest[k] = st
            n += 1
    return n


def headline(b):
    """Member sentence for a moved line, numbers only, gender-neutral (the shared core wording)."""
    if not b or not b.get("dir"):
        return None
    word = "above" if b["dir"] == "above" else "below"
    return f"Line {b['line']:g} is {abs(b['gap']):g} {word} usual {b['usual']:g} (avg closing line, last {b['n']})"


def is_standard(offer):
    v = offer.get("variant")
    return v == "standard" or (offer.get("platform") == "underdog" and v == "balanced")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


# ------------------------------------------------------------------------------------------------ grade-time facts

def grade_ctx(sport, offer, entry, contexts):
    """The facts of this event known at grade time, saved with its closing row (small: a few keys)."""
    out = {}
    if offer.get("scope") == "full_game":
        if sport == "tennis":
            bo = (entry.get("context") or {}).get("best_of") or (entry.get("format_rule") or {}).get("best_of")
            if bo in (3, 5):
                out["bo"] = bo
    if sport == "tennis":
        ident = entry.get("identity") or {}
        players = ((contexts or {}).get(ident.get("event_id")) or {}).get("players") or {}
        other = [p for pid, p in players.items() if pid != ident.get("player_id")]
        if len(players) == 2 and len(other) == 1 and isinstance(other[0].get("rank"), int):
            out["opp_rank"] = other[0]["rank"]
            out["rank_at"] = (z(((contexts or {}).get(ident.get("event_id")) or {}).get("known_at")) or "")[:10] or None
    games = entry.get("games") or entry.get("model_games") or []
    if games and games[0].get("date"):
        out["last"] = z(games[0]["date"])
    return out


def _median(xs):
    xs = [x for x in xs if _num(x)]
    return median(xs) if xs else None


def facts(sport, offer, entry, ctx_now, used_rows, u, direction):
    """Definite, dated pre-game facts that CHANGED vs the games behind the usual line (line_usual Fact dicts). Every value
    comes from the saved grade-time ctx of those events or this event's research entry (as of this grade)."""
    out = []
    n = len(used_rows)
    full = offer.get("scope") == "full_game"
    priors = [r["ctx"] for r in used_rows]
    # format: only when EVERY usual-line match has a known format and all share one value different from this match's (no
    # median / mode: the text states the exact count)
    known = {c.get("bo") for c in priors}
    if full and sport == "tennis" and ctx_now.get("bo") in (3, 5) and n and n == u.get("n") and len(known) == 1 \
            and known <= {3, 5} and ctx_now["bo"] not in known:
        base = next(iter(known))
        out.append({"code": "format_longer" if ctx_now["bo"] > base else "format_shorter", "source": "match format",
                    "text": f"Best of {ctx_now['bo']} sets for this match; the last {n} usual-line matches were best of {base}"})
    # soccer extra time: not a reason (expansion_scope.rule's "possible" also covers stages it has not seen, so "extra time can
    # be played in this match" would not be a definite fact) - left out until a definite knockout-stage source exists
    if sport == "tennis" and offer.get("stat") in OPPONENT_UP and isinstance(ctx_now.get("opp_rank"), int):
        ranks = [c["opp_rank"] for c in priors if isinstance(c.get("opp_rank"), int)]
        if len(ranks) >= lu.MIN_EVENTS:
            m, r = _median(ranks), ctx_now["opp_rank"]
            day = ctx_now.get("rank_at") or ""
            when = f" ({day})" if day else ""
            if r >= RANK_RATIO * m and r - m >= RANK_MIN:
                out.append({"code": "opponent_weaker", "source": "theScore ranking", "as_of": ctx_now.get("rank_at"),
                            "text": f"Opponent ranked {r}{when} vs a median rank of {m:g} for the opponents behind the usual"})
            elif m >= RANK_RATIO * r and m - r >= RANK_MIN:
                out.append({"code": "opponent_stronger", "source": "theScore ranking", "as_of": ctx_now.get("rank_at"),
                            "text": f"Opponent ranked {r}{when} vs a median rank of {m:g} for the opponents behind the usual"})
    if ctx_now.get("last") and offer.get("start"):
        rest = _days(z(offer["start"]), ctx_now["last"])
        before = [_days(r["start"], r["ctx"]["last"]) for r in used_rows if r["ctx"].get("last")]
        before = [b for b in before if b is not None and b >= 0]
        if rest is not None and rest >= 0 and len(before) >= lu.MIN_EVENTS:
            m = _median(before)
            unit = "match" if sport == "tennis" else "game"
            text = (f"{rest:.0f} days since the last stored {unit} in this competition vs a median of {m:.0f} days "
                    f"before the {len(before)} {unit}s behind the usual")
            # rule (registered here): a longer rest than before those games points up, a shorter one down
            if rest - m >= REST_MIN_DAYS and rest >= 2 * max(m, 1):
                out.append({"code": "rest_change", "points": "up", "source": "game dates", "text": text})
            elif m - rest >= REST_MIN_DAYS and m >= 2 * max(rest, 1):
                out.append({"code": "rest_change", "points": "down", "source": "game dates", "text": text})
    games = [g for g in (entry.get("games") or []) if _num(g.get("value"))][:5]
    if len(games) == 5:
        avg = sum(g["value"] for g in games) / 5
        need = max(FORM_ABS, FORM_REL * abs(u["usual"]))
        span = f"{str(games[-1].get('date'))[:10]} to {str(games[0].get('date'))[:10]}"
        text = f"Last 5 games average {avg:.1f} ({span}) vs the usual line {u['usual']:g}"
        if sport == "tennis":
            text = text.replace("games average", "matches average")
        if avg - u["usual"] >= need:
            out.append({"code": "form_up", "source": "game log", "text": text})
        elif u["usual"] - avg >= need:
            out.append({"code": "form_down", "source": "game log", "text": text})
    for f in out:
        f.setdefault("used", False)
    return out


# ------------------------------------------------------------------------------------------------ the pass

def _latest(con, keys):
    """{(platform, player, stat, scope, event): (line, ctx json)} - the latest closing of each current event."""
    out = {}
    events = sorted({k[4] for k in keys})
    for i in range(0, len(events), PARAMS):
        part = events[i:i + PARAMS]
        for platform, player, stat, scope, event, line, ctx in con.execute(
                f"SELECT platform, player, stat, scope, event, line, ctx FROM closings WHERE event IN ({','.join('?' * len(part))}) "
                "ORDER BY id", part):
            out[(platform, player, stat, scope, event)] = (line, ctx)
    return out


def _priors(con, players, now):
    """{(platform, player, stat, scope): [closing rows]} for the board's players, last KEEP_DAYS, started before now."""
    lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
    out = {}
    ps = sorted(players)
    for i in range(0, len(ps), PARAMS):
        part = ps[i:i + PARAMS]
        for platform, player, stat, scope, event, start, line, seen, ctx in con.execute(
                f"SELECT platform, player, stat, scope, event, start, line, seen, ctx FROM closings WHERE player IN "
                f"({','.join('?' * len(part))}) AND start >= ? AND start < ?", part + [lo, now]):
            try:
                c = json.loads(ctx) if ctx else {}
            except ValueError:
                c = {}
            out.setdefault((platform, player, stat, scope), []).append(
                {"event": event, "start": start, "line": line, "seen": seen, "line_type": "standard", "ctx": c})
    return out


def _used(rows, u):
    """The closing rows usual() used (latest seen per event, the events it kept)."""
    per = {}
    for r in rows:
        cur = per.get(r["event"])
        if cur is None or r["seen"] > cur["seen"]:
            per[r["event"]] = r
    rows = sorted((r for r in per.values() if u["first"] <= r["start"] <= u["last"]), key=lambda r: r["start"])
    return rows[-lu.MAX_EVENTS:]


def _forecast_of(o, entry, forecasts, okey):
    """The forecast revision published for this exact offer revision at grade time (forecasts.json, the board's own entry):
    {forecast_id, model_version, side} or {}. Never recomputed; a revision / line / identity mismatch = none (the row then has
    no original side and stays out of the closing comparison)."""
    if not forecasts or okey is None:
        return {}
    try:
        f = forecasts.get(okey(o))
    except (KeyError, TypeError, ValueError):
        return {}
    if (not isinstance(f, dict) or f.get("offer_revision") != o.get("revision") or f.get("line") != o.get("line")
            or f.get("side") not in ("over", "under") or f.get("identity") != entry.get("identity") or not f.get("id")):
        return {}
    return {"forecast_id": f["id"], "model_version": f.get("model_version"), "side": f["side"]}


def _offer_key():
    from .expansion_forecasts import offer_key
    return offer_key


def annotate(sport, offers, players, research_key, directory, contexts=None, now=None, budget_s=BUDGET_S, forecasts=None,
             offer_key=None):
    """-> ({research key: block}, stats). offers: the board's offers; players: research entries by research key; forecasts:
    the published forecasts.json map (offer key -> entry) read once by the caller, for the forecast revision on the board.
    Writes closings (insert-on-change), sightings and side rows, and (at most every REPORT_EVERY_S) the admin report; never
    raises (a failure = no blocks this run). stats["coverage"]: every pre-start board line of this pass in one bucket."""
    t0 = time.monotonic()
    now = z(now) if now else z(datetime.now(timezone.utc).isoformat())
    okey = offer_key or (_offer_key() if forecasts else None)
    stats = {"version": lu.VERSION, "standard": 0, "resolved": 0, "closings_written": 0, "with_usual": 0, "moved": 0,
             "explained": 0, "side_written": 0}
    cov = dict.fromkeys(COVERAGE, 0)
    cov.update(seen=0, started=0, above=0, below=0, unmoved=0, explained=0, unexplained=0, with_forecast_side=0)
    stats["coverage"] = cov
    cur, alts, candidates = {}, [], 0
    for o in offers:
        if o.get("sport") != sport:
            continue
        st = z(o.get("start"))
        if st is not None and st <= now:
            cov["started"] += 1                     # on the board but started: not a pre-game line (not counted as seen)
            continue
        cov["seen"] += 1
        k = research_key(o)
        entry = players.get(k) or {}
        ident = entry.get("identity") or {}
        resolved = bool(ident.get("player_id") and ident.get("event_id"))
        if not is_standard(o):
            cov["alternate_line"] += 1
            if resolved and st and _num(o.get("line")) and o.get("scope") and o.get("variant"):
                alts.append((o, ident, st))
            continue
        if not o.get("scope"):
            cov["unsupported_period"] += 1
            continue
        if not _num(o.get("line")):
            cov["stale_or_missing_price"] += 1
            continue
        if st is None or not resolved:
            cov["identity_unresolved"] += 1
            continue
        stats["standard"] += 1
        candidates += 1
        prev = cur.get(k)
        if prev is None or (o.get("observed_at") or "") > (prev[0].get("observed_at") or ""):
            cur[k] = (o, entry)
    cov["folded_duplicate"] = candidates - len(cur)
    stats["resolved"] = len(cur)
    if not cur and not alts:
        return {}, stats
    try:
        con = connect(directory)
    except (OSError, sqlite3.Error) as e:
        stats["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return {}, stats
    blocks, side_rows = {}, []
    try:
        rows = {}
        for k, (o, entry) in cur.items():
            ident = entry["identity"]
            ckey = (o["platform"], ident["player_id"], o["stat"], o["scope"], ident["event_id"])
            rows[k] = (ckey, grade_ctx(sport, o, entry, contexts))
        latest = _latest(con, [r[0] for r in rows.values()])
        with con:
            for k, (ckey, ctx) in rows.items():
                o = cur[k][0]
                seen = z(o.get("observed_at")) or now
                # sightings: the last pre-start observation of this exact key + variant (a closing is verified against it)
                con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, offer_id, revision, start, "
                            "last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (platform, player, stat, scope, event, variant) "
                            "DO UPDATE SET line = excluded.line, offer_id = excluded.offer_id, revision = excluded.revision, "
                            "start = excluded.start, last_seen = excluded.last_seen WHERE excluded.last_seen >= sightings.last_seen",
                            ckey[:5] + (o.get("variant"), float(o["line"]), _s(o.get("offer_id")), _s(o.get("revision")),
                                        z(o["start"]), seen))
                c = json.dumps(ctx, sort_keys=True, separators=(",", ":"))
                if latest.get(ckey) == (float(o["line"]), c):
                    continue
                con.execute("INSERT INTO closings (platform, player, stat, scope, event, start, line, seen, ctx, variant, offer_id, "
                            "revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            ckey[:5] + (z(o["start"]), float(o["line"]), seen, c, o.get("variant"), _s(o.get("offer_id")),
                                        _s(o.get("revision"))))
                stats["closings_written"] += 1
            for o, ident, st in alts:               # an alternate (demon / goblin) sighting: never a closing, only evidence
                con.execute("INSERT INTO sightings (platform, player, stat, scope, event, variant, line, offer_id, revision, start, "
                            "last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (platform, player, stat, scope, event, variant) "
                            "DO UPDATE SET line = excluded.line, last_seen = excluded.last_seen WHERE excluded.last_seen >= sightings.last_seen",
                            (o["platform"], ident["player_id"], o["stat"], o["scope"], ident["event_id"], str(o["variant"]),
                             float(o["line"]), _s(o.get("offer_id")), _s(o.get("revision")), st, z(o.get("observed_at")) or now))
        priors = _priors(con, {r[0][1] for r in rows.values()}, now)
        found, done = {}, 0
        for k, (ckey, ctx) in rows.items():
            if time.monotonic() - t0 > budget_s:
                stats["budget_hit"] = True
                break
            done += 1
            o = cur[k][0]
            prior = priors.get(ckey[:4]) or []
            u = lu.usual(prior, current_event=ckey[4], now=now)
            if not u:
                evs = {p["event"] for p in prior if p["event"] != ckey[4] and p["start"] < now}
                cov["no_history_source" if not evs else "fewer_than_3_events"] += 1
                continue
            found[k] = (o, ckey, ctx, u, prior)
        cov["budget_not_reached"] = len(rows) - done
        # slate re-pricing: the other players' relative gaps on the same event + platform (standard, each vs their own usual)
        rel = {}
        for k, (o, ckey, ctx, u, prior) in found.items():
            rel.setdefault((ckey[4], ckey[0]), []).append((k, (float(o["line"]) - u["usual"]) / max(abs(u["usual"]), 1.0)))
        for k, (o, ckey, ctx, u, prior) in found.items():
            direction = lu.moved(o["line"], u)
            fs = facts(sport, o, cur[k][1], ctx, _used(prior, u), u, direction) if direction else []
            peers = [g for kk, g in rel.get((ckey[4], ckey[0]), []) if kk != k]
            b = lu.block(o["line"], u, fs, peers, basis=f"{o['platform']} standard closing lines", hedge=HEDGE)
            if b is None:
                continue
            fc = _forecast_of(o, cur[k][1], forecasts, okey)
            b["headline"] = headline(b)
            b["first"], b["last"] = u["first"][:10], u["last"][:10]
            b["forecast_id"] = fc.get("forecast_id")           # the card shows the block only beside this exact revision
            blocks[k] = b
            stats["with_usual"] += 1
            cov["with_usual"] += 1
            cov[b["dir"] or "unmoved"] += 1
            if b["dir"]:
                stats["moved"] += 1
                stats["explained"] += bool(b["explained"])
                cov["explained" if b["explained"] else "unexplained"] += 1
            cov["with_forecast_side"] += bool(fc)
            row = lu.side_row(sport, "|".join(ckey[:4]), ckey[4], b, now)
            if row:
                row.update(start=z(o["start"]), variant=o.get("variant"), offer_id=_s(o.get("offer_id")),
                           offer_revision=_s(o.get("revision")), observed_at=z(o.get("observed_at")), **fc)
                side_rows.append(row)
        stats["side_written"] = side_write(con, side_rows)
        _prune(con, now)
        _coverage_pass(con, now, cov)
        if time.monotonic() - t0 < budget_s:
            stats["report"] = maybe_report(con, directory, sport, now)
    except (sqlite3.Error, ValueError, KeyError, TypeError, OSError) as e:
        stats["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return {}, stats
    finally:
        con.close()
    stats["seconds"] = round(time.monotonic() - t0, 3)
    return blocks, stats


def _s(x):
    return None if x is None else str(x)


def _prune(con, now):
    """At most daily: drop closings older than KEEP_DAYS (bounded store). Side rows are the forward evidence: never deleted."""
    last = con.execute("SELECT v FROM meta WHERE k = 'pruned_at'").fetchone()
    if last and (_days(now, last[0]) or 0) < 1:
        return
    lo = z((datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat())
    with con:
        con.execute("DELETE FROM closings WHERE start < ?", (lo,))
        con.execute("INSERT INTO meta (k, v) VALUES ('pruned_at', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (now,))


def fit_blocks(blocks, limit=BLOCK_BYTES):
    """Bound the research.json line_usual map: MOVED lines only (an unmoved line shows nothing on the card), until the byte
    budget is used."""
    out, used = {}, 0
    for k in sorted(k for k in blocks if blocks[k].get("dir")):
        size = len(json.dumps(k)) + 2 + len(json.dumps(blocks[k], separators=(",", ":")))
        if used + size > limit:
            continue
        out[k] = blocks[k]
        used += size
    return out


# ------------------------------------------------------------------------------------------------ admin

def _summary(con, sport, limit=LATEST_UNEXPLAINED):
    last = "id IN (SELECT MAX(id) FROM side WHERE sport = ? GROUP BY key, event, line)"   # the latest row per line = what the card shows
    n, moved, unexplained = con.execute(
        f"SELECT COUNT(*), SUM(dir IS NOT NULL), SUM(dir IS NOT NULL AND explained = 0) FROM side WHERE {last}", (sport,)).fetchone()
    closings = con.execute("SELECT COUNT(*), MIN(start), MAX(start) FROM closings").fetchone()
    codes = {}
    for (c,) in con.execute(f"SELECT codes FROM side WHERE {last} AND dir IS NOT NULL AND codes != '' ORDER BY id DESC LIMIT 5000", (sport,)):
        for x in c.split(","):
            codes[x] = codes.get(x, 0) + 1
    latest = [dict(zip(("key", "event", "line", "usual", "n", "gap", "dir", "at", "forecast_id", "side"), r)) for r in con.execute(
        f"SELECT key, event, line, usual, n, gap, dir, at, forecast_id, side FROM side WHERE {last} AND dir IS NOT NULL AND explained = 0 "
        "ORDER BY id DESC LIMIT ?", (sport, int(limit)))]
    moved, unexplained = moved or 0, unexplained or 0
    return {"sport": sport, "version": lu.VERSION, "rows": n, "moved": moved, "unexplained": unexplained,
            "unexplained_rate": round(unexplained / moved, 4) if moved else None, "codes": codes,
            # every reason is context (weight 0): no model contribution is recorded for any forecast revision
            "reasons_role": "context", "model_contribution_recorded": False,
            "closings": {"rows": closings[0], "first_start": closings[1], "last_start": closings[2]},
            "latest_unexplained": latest}


def summary(directory, sport, limit=LATEST_UNEXPLAINED):
    """Bounded admin view of one sport's side store (read-only connection; tools and tests - the route serves the report file)."""
    path = Path(directory) / DB_NAME
    if not path.exists():
        return {"sport": sport, "rows": 0, "note": "not written yet"}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        return _summary(con, sport, limit)
    finally:
        con.close()


def _split_key(key):
    """side key 'platform|player|stat|scope' -> (platform, player, stat, scope) (a '|' inside the player id stays in it)."""
    parts = str(key).split("|")
    if len(parts) < 4:
        return None
    return parts[0], "|".join(parts[1:-2]), parts[-2], parts[-1]


def _minutes(a, b):
    d = _days(a, b)
    return None if d is None else round(d * 1440, 1)


def classify(row, closings, sightings, now, verify_min=VERIFY_MIN):
    """One logged line (the latest pre-start side row that names an original side) vs its closing. row: dict with key, event,
    line, start, variant, side, ...; closings: this key + event's closing rows [{variant, line, seen, revision}] (every variant
    stored, standard only by the writer); sightings: {variant: {line, last_seen, revision}} for this key + event.
    -> {"status": "available", "closing", "movement", "toward_side", ...} or {"status": "unavailable", "reason": code}."""
    out = {"key": row["key"], "event": row["event"], "line_at_grade": row["line"], "start": row["start"], "side": row["side"],
           "forecast_id": row.get("forecast_id"), "model_version": row.get("model_version"), "graded_at": row.get("at"),
           "observed_at": row.get("observed_at"), "offer_revision": row.get("offer_revision"), "variant": row.get("variant"),
           "dir": row.get("dir"), "explained": row.get("explained")}
    start = row["start"]
    if not start or start > now:
        return {**out, "status": "unavailable", "reason": "event_not_started"}
    if not row.get("variant"):
        return {**out, "status": "unavailable", "reason": "variant_unknown"}
    exact = [c for c in closings if c.get("variant") == row["variant"]]
    pre = [c for c in exact if c["seen"] and c["seen"] <= start]
    if pre:
        c = max(pre, key=lambda c: (c["seen"], c.get("id") or 0))
        s = sightings.get(row["variant"]) or {}
        last = s.get("last_seen")
        lead = _minutes(start, last) if last else None
        # verified: the same line was still on the board within verify_min before the start (never a later observation)
        if not last or last > start or lead is None or lead > verify_min or s.get("line") != c["line"]:
            return {**out, "status": "unavailable", "reason": "no_closing", "detail": "not_seen_near_lock",
                    "closing_seen": c["seen"], "last_seen": last}
        movement = round(float(c["line"]) - float(row["line"]), 4)
        toward = movement if row["side"] == "over" else -movement
        return {**out, "status": "available", "closing": c["line"], "closing_seen": c["seen"], "closing_revision": c.get("revision"),
                "last_seen": last, "lead_min": lead, "movement": movement, "toward_side": round(toward, 4) + 0.0}
    if exact:
        return {**out, "status": "unavailable", "reason": "post_lock_only"}
    if any(not c.get("variant") for c in closings):
        return {**out, "status": "unavailable", "reason": "variant_unknown"}
    if any(v and not _std_variant(v) for v in sightings):
        return {**out, "status": "unavailable", "reason": "alternate_only"}
    return {**out, "status": "unavailable", "reason": "no_closing", "detail": "none_stored"}


def _std_variant(v):
    return v in ("standard", "balanced")


def _stats(xs):
    xs = [x for x in xs if _num(x)]
    if not xs:
        return {"n": 0, "mean": None, "median": None}
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 4), "median": round(median(xs), 4),
            "toward": sum(x > 0 for x in xs), "away": sum(x < 0 for x in xs), "unchanged": sum(x == 0 for x in xs)}


def aggregate(results, without_side, sample=REPORT_SAMPLE):
    """Counts by status / reason, toward_side stats with n (overall, by dir x explained, by original side), samples."""
    avail = [r for r in results if r["status"] == "available"]
    reasons = dict.fromkeys(UNAVAILABLE, 0)
    details = {}
    for r in results:
        if r["status"] == "unavailable":
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
            if r.get("detail"):
                details[f"{r['reason']}:{r['detail']}"] = details.get(f"{r['reason']}:{r['detail']}", 0) + 1
    by = {}
    for r in avail:
        k = f"{r['dir'] or 'unmoved'}|{'explained' if r['explained'] else ('unexplained' if r['dir'] else 'n/a')}"
        by.setdefault(k, []).append(r["toward_side"])
    sides = {}
    for r in avail:
        sides.setdefault(r["side"], []).append(r["toward_side"])
    return {"label": LABEL, "definition": MOVEMENT_DEF, "lines": len(results) + without_side,
            "without_original_side": without_side, "compared": len(results), "available": len(avail),
            "unavailable": sum(reasons.values()), "unavailable_by_reason": reasons, "unavailable_detail": details,
            "toward_side": _stats([r["toward_side"] for r in avail]),
            "toward_side_by_dir_explained": {k: _stats(v) for k, v in sorted(by.items())},
            "toward_side_by_original_side": {k: _stats(v) for k, v in sorted(sides.items())},
            "latest_available": sorted(avail, key=lambda r: r["start"], reverse=True)[:sample],
            "latest_unavailable": sorted((r for r in results if r["status"] == "unavailable"), key=lambda r: r["start"] or "",
                                         reverse=True)[:sample]}


SIDE_COLS = ("id", "key", "event", "line", "dir", "explained", "codes", "at", "start", "variant", "offer_id", "offer_revision",
             "observed_at", "forecast_id", "model_version", "side")


def closing_compare(con, sport, now, days=REPORT_DAYS, limit=REPORT_LIMIT, verify_min=VERIFY_MIN):
    """The closing comparison of one sport (bounded: events starting in the last `days` or later, at most `limit` lines).
    Unit: the latest pre-start side row per (sport, key, event, line) that names an original side - its stored side, line and
    revision, never a later forecast. Lines whose rows name no side are counted (without_original_side), not compared."""
    lo = z((datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=days)).isoformat())
    rows = [dict(zip(SIDE_COLS, r)) for r in con.execute(
        f"SELECT {', '.join(SIDE_COLS)} FROM side WHERE id IN (SELECT MAX(id) FROM side WHERE sport = ? AND start >= ? AND "
        "at < start GROUP BY key, event, line) ORDER BY id DESC LIMIT ?", (sport, lo, int(limit)))]
    truncated = len(rows) >= int(limit)
    # the unit is the LATEST pre-start row of each line: when it names no side (no forecast for that revision, a display
    # hold) the line is counted apart, never compared on an earlier row's side the board had withdrawn
    without = sum(1 for r in rows if r["side"] not in ("over", "under"))
    rows = [r for r in rows if r["side"] in ("over", "under")]
    closings, sights = {}, {}
    events = sorted({r["event"] for r in rows})
    for i in range(0, len(events), PARAMS):
        part = events[i:i + PARAMS]
        q = ",".join("?" * len(part))
        for cid, platform, player, stat, scope, event, variant, line, seen, rev in con.execute(
                f"SELECT id, platform, player, stat, scope, event, variant, line, seen, revision FROM closings WHERE event IN ({q})", part):
            closings.setdefault((platform, player, stat, scope, event), []).append(
                {"id": cid, "variant": variant, "line": line, "seen": seen, "revision": rev})
        for platform, player, stat, scope, event, variant, line, last, rev in con.execute(
                f"SELECT platform, player, stat, scope, event, variant, line, last_seen, revision FROM sightings WHERE event IN ({q})", part):
            sights.setdefault((platform, player, stat, scope, event), {})[variant] = {"line": line, "last_seen": last, "revision": rev}
    results = []
    for r in rows:
        k = _split_key(r["key"])
        if k is None:
            continue
        r["explained"] = None if r["explained"] is None else bool(r["explained"])
        results.append(classify(r, closings.get(k + (r["event"],), []), sights.get(k + (r["event"],), {}), now, verify_min))
    out = aggregate(results, without)
    out.update(sport=sport, at=now, window_days=days, verify_min=verify_min, limit=limit, truncated=truncated)
    return out


def _coverage_pass(con, now, cov):
    passes = []
    r = con.execute("SELECT v FROM meta WHERE k = 'coverage_passes'").fetchone()
    try:
        passes = json.loads(r[0]) if r else []
    except ValueError:
        passes = []
    passes = (passes + [{"at": now, **cov}])[-COVERAGE_PASSES:]
    with con:
        con.execute("INSERT INTO meta (k, v) VALUES ('coverage_passes', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (json.dumps(passes, separators=(",", ":")),))


def maybe_report(con, directory, sport, now, every_s=REPORT_EVERY_S, force=False):
    """Build and save the admin report (summary + closing comparison + coverage passes) when the last one is at least
    every_s old. -> 'written' / 'fresh'. The admin route serves the saved file only."""
    r = con.execute("SELECT v FROM meta WHERE k = 'report_at'").fetchone()
    if not force and r and (_days(now, r[0]) or 0) * 86400 < every_s and (Path(directory) / REPORT_FILE).exists():
        return "fresh"
    row = con.execute("SELECT v FROM meta WHERE k = 'coverage_passes'").fetchone()
    try:
        passes = json.loads(row[0]) if row else []
    except ValueError:
        passes = []
    doc = {"sport": sport, "version": lu.VERSION, "at": now, "summary": _summary(con, sport),
           "closing_comparison": closing_compare(con, sport, now), "coverage": {"buckets": list(COVERAGE), "passes": passes}}
    from .expansion_history import atomic_json
    atomic_json(Path(directory) / REPORT_FILE, doc)
    with con:
        con.execute("INSERT INTO meta (k, v) VALUES ('report_at', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (now,))
    return "written"


def read_report(directory, sport):
    """The saved report (bounded file read), or a note when none is saved yet. Never opens the store."""
    path = Path(directory) / REPORT_FILE
    try:
        if path.stat().st_size > 8_000_000:
            return {"sport": sport, "error": "report too large"}
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"sport": sport, "rows": 0, "note": "not written yet"}
    except (OSError, ValueError) as e:
        return {"sport": sport, "error": f"{type(e).__name__}: {str(e)[:120]}"}


def http_admin(req):
    """GET /api/sports/admin/expansion/line_usual[?sport=soccer|tennis] - admin only (sports/web.py ROUTES). Serves the report
    the worker pass saved (at most REPORT_EVERY_S old while the pass runs); never queries the store on a request."""
    from . import expansion_board as boards
    want = req.query.get("sport")
    sports = [want] if want else list(boards.SPORTS)
    if any(s not in boards.SPORTS for s in sports):
        return 404, {"error": "not found"}
    out = {"flag": on(), "sports": {}}
    for s in sports:
        out["sports"][s] = read_report(boards.root(s), s)
    return 200, out
