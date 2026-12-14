"""One-sided NFL Anytime TD opportunity study. Read-only on all member stores.

No suggested side, no units, no entry price and no production settlement.
Only compact, dated counts. Each split is reconciled to the official game
totals. Reusing a scoreline from a different game or period is forbidden.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import time
import zlib

from forecast_feedback import opportunity as op
from .. import listed, listed_research as research, listed_stats as stats
from ..games import store as games
from .. import store
from . import td_roles as roles, slate_scope

REGISTERED = "2026-12-14T17:30:00Z"
PROTOCOL = "4ebd3577776492189c222036b17607da00a90c250d96fd853ec572313791a26b"
MODEL = op.version("ntd-split-1", __file__, stats.__file__, slate_scope.__file__)
FOLDER = "td-research-1214"
FILE = "td-study.db"
ROLES = ("RB", "FB", "WR", "TE", "QB")
PERIODS = ("full_game", "first_half", "q1")
HORIZON = 120 * 86400
FILE_CAP = 12 * 1024**2
MAX_AGE = 900
PATH = Path(__file__).resolve().parents[2] / "gradecore" / "NFL_TD_OPPORTUNITY_1214.json"


def on():
    return (
        os.getenv("SPORTS_NFL_TD_TRIAL", "1") != "0"
        and op.on("nfl")
        and PATH.is_file()
        and hashlib.sha256(PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == PROTOCOL
    )


def whole(x):
    return op.number(x) and 0 <= x <= 100 and x == int(x)


def shape(data):
    values = tuple(data.get(k) for k in ("rush_att", "rush_td", "rec", "rec_td"))
    if not all(map(whole, values)) or values[1] > values[0] or values[3] > values[2]:
        return None
    return tuple(map(int, values))


def eligible(r, now):
    if (
        not isinstance(r, list)
        or len(r) not in (15, 16)
        or r[14] != 0
        or r[7] not in ROLES
        or r[8:10] != ["rush_rec_td", "Anytime TD"]
        or r[10] not in PERIODS
        or r[11] != 0.5
        or not op.number(r[1])
        or not now + 5 < r[1] < now + 8 * 86400
        or (len(r) > 15 and (not op.number(r[15]) or r[15] <= now + 5))
        or r[5] == r[6]
        or not all(type(r[i]) is str and 1 <= len(r[i]) <= 160 and r[i] != "None" for i in (0, 2, 3, 4, 5, 6))
        or not (r[12] is True or (op.number(r[12]) and r[12] > 0))
    ):
        return False
    return r[13] is None or r[13] is True or (op.number(r[13]) and r[13] > 0)


def eligible_game(g, at):
    return (
        g["league"] == "nfl"
        and g["completed"] == 1
        and g["box_source"] == "full"
        and g["state"] == "post"
        and g["season_type"] in (2, 3)
        and g["home_id"]
        and g["away_id"]
        and g["home_id"] != g["away_id"]
        and g["home_abbr"]
        and g["away_abbr"]
        and g["home_abbr"] != g["away_abbr"]
        and op.ts(g["start"]) < op.ts(g["ended_at"]) <= op.ts(g["fetched_at"]) <= at
    )


def extract(con, g, at):
    """No synthetic zero except the existing team-reconciled no-carry/no-catch path."""
    if not eligible_game(g, at):
        return None
    eid = g["event_id"]
    roster = {}
    boxes = {}
    teams = {}
    clubs = {g["home_id"]: g["home_abbr"], g["away_id"]: g["away_abbr"]}
    for r in con.execute(
        """SELECT athlete_id,team_id,opp_id,position,stats
             FROM sports_game_players WHERE league='nfl' AND event_id=? AND played=1 LIMIT 201""",
        (eid,),
    ):
        pid = str(r["athlete_id"])
        if (
            not pid.isdigit()
            or pid in roster
            or len(roster) >= 200
            or {r["team_id"], r["opp_id"]} != set(clubs)
        ):
            return None
        roster[pid] = r
        facts = json.loads(r["stats"] or "{}")
        if not isinstance(facts, dict):
            return None
        boxes[pid] = stats.box("nfl", facts)
    for tid, opp, payload in con.execute(
        "SELECT team_id,opp_id,stats FROM sports_game_teams WHERE league='nfl' AND event_id=?", (eid,)
    ):
        if {tid, opp} != set(clubs) or tid in teams:
            return None
        teams[tid] = {"stats": json.loads(payload or "{}"), "opp": opp}
    if set(teams) != set(clubs) or any(not isinstance(t["stats"], dict) for t in teams.values()):
        return None
    stats.reconcile(boxes, roster, teams)
    extra = {}
    if g["pbp_source"] == "full" and g["participants"] == 1 and 0 < (g["n_plays"] or 0) <= 1800:
        try:
            p = games.plays(research._DB(con), "nfl", eid)
            if stats.valid_plays(p, g["n_plays"]):
                extra = stats.football(p, boxes)
        except (zlib.error, ValueError, KeyError, TypeError, sqlite3.OperationalError):
            pass
    rows = []
    unassigned = []
    for pid, r in roster.items():
        position = r["position"] or None
        if position is not None and position not in ROLES:
            continue
        data = boxes[pid]
        full = shape(data)
        if full is None:
            continue
        periods = {"full_game": full}
        for k in PERIODS[1:]:
            split = shape(extra.get(pid, {}).get(k, {}))
            if split is not None and all(a <= b for a, b in zip(split, full)):
                periods[k] = split
        target = rows if position else unassigned
        target.append((pid, position, clubs[r["team_id"]], clubs[r["opp_id"]], periods))
    return {
        "game": eid,
        "start": g["start"],
        "known": g["fetched_at"],
        "players": rows,
        "unassigned": unassigned,
        "teams": sorted(clubs.values()),
        "ended": g["ended_at"],
    }


def opportunity(samples, player, pos, period, opponent, at):
    """Shrink conversion separately, so a catch and a carry do not carry equal risk."""
    peers = [0] * 4
    defense = [0] * 4
    events = set()
    facing = set()
    ours = []
    prior_n = 0
    for game in samples:
        if (
            not at - HORIZON < op.ts(game["start"]) < op.ts(game["ended"]) <= op.ts(game["known"]) <= at
            or game["game"] in events
        ):
            raise ValueError("undated, future, or repeated history")
        events.add(game["game"])
        for pid, p, club, opp, parts in game["players"]:
            if p != pos or period not in parts:
                continue
            row = parts[period]
            if pid == player:
                if len(ours) < 20:
                    ours.append((game["game"], game["start"], row))
                continue
            prior_n += 1
            for i, x in enumerate(row):
                peers[i] += x
                if opp == opponent:
                    defense[i] += x
                    facing.add(game["game"])
    if len(ours) < 3 or prior_n < 12:
        return {"missing": "limited_role_data", "n": len(ours), "peers": prior_n}
    # Newest samples get more weight. Spread over games, including real zero-opportunity appearances.
    weights = [2 ** (-n / 4.0) for n in range(len(ours))]
    lam0 = lam = 0.0
    facts = {}
    for k, name in ((0, "rush"), (2, "rec")):
        den = sum(s[k] for _, _, s in ours)
        if not den:
            continue
        if peers[k] < 10:
            return {"missing": "unverified_position_rate", "component": name}
        earned = sum(s[k + 1] for _, _, s in ours)
        use = sum(w * s[k] for w, (_, _, s) in zip(weights, ours)) / sum(weights)
        rate = (peers[k + 1] + 0.5) / (peers[k] + 1.0)
        converted = (earned + 40 * rate) / (den + 40)
        # Compare an opponent's position-specific TDs per touch with its outside-game
        # reference. Opponent shrinkage and the no-matchup estimate are both retained.
        modifier = 1.0
        if len(facing) >= 4 and defense[k] >= 10 and peers[k] - defense[k] >= 25:
            ref = (peers[k + 1] - defense[k + 1] + 0.5) / (peers[k] - defense[k] + 1.0)
            modifier = ((defense[k + 1] + 75 * ref) / (defense[k] + 75)) / ref
        lam0 += use * converted
        lam += use * converted * modifier
        facts[name] = {"opportunities": use, "conversion": converted, "opponent": modifier, "sample": den}
    if not facts:
        return {"missing": "no_observed_usage"}
    return dict(
        mean=lam,
        unadjusted=lam0,
        over=-math.expm1(-lam),
        base_over=-math.expm1(-lam0),
        history_over=sum(s[1] + s[3] > 0 for _, _, s in ours) / len(ours),
        n=len(ours),
        n_peer=prior_n,
        opponent_games=len(facing),
        components=facts,
        evidence=op.digest([ours, peers, defense, sorted(events)]),
    )


def materialize(cache, source, now, end):
    """At most 12 new or corrected NFL finals per visit. Private working
    cache only. Never write in games.db or truncate an existing prediction."""
    source.row_factory = sqlite3.Row
    source.set_progress_handler(lambda: int(time.monotonic() > end), 2500)
    keys = {}
    for r in source.execute(
        """SELECT event_id,start,ended_at,fetched_at FROM sports_game_games
        WHERE league='nfl' AND season_type IN (2,3) AND state='post' AND completed=1
        AND box_source='full' AND start>=? AND start<? ORDER BY start DESC LIMIT 500""",
        (listed.iso(now - HORIZON), listed.iso(now)),
    ):
        try:
            if now - HORIZON + 3 < op.ts(r["start"]) < op.ts(r["ended_at"]) <= op.ts(r["fetched_at"]) <= now:
                keys[r["event_id"]] = r["fetched_at"]
        except (ValueError, TypeError, OverflowError):
            continue
    known = dict(cache.execute("SELECT game,known FROM samples JOIN position_cache USING(game,known)"))
    more = [eid for eid, t in keys.items() if known.get(eid) != t]
    made = 0
    for eid in more[:12]:
        if time.monotonic() >= end - 0.05:
            break
        try:
            with source:
                source.execute("BEGIN")
                g = source.execute(
                    "SELECT * FROM sports_game_games WHERE league='nfl' AND event_id=?", (eid,)
                ).fetchone()
                data = extract(source, g, now) if g and g["fetched_at"] == keys[eid] else None
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            data = None
        with cache:
            cache.execute(
                "INSERT OR REPLACE INTO samples VALUES(?,?,?)",
                (eid, keys[eid], zlib.compress(op.encode(data), 1)),
            )
            cache.execute("INSERT OR REPLACE INTO position_cache VALUES(?,?)", (eid, keys[eid]))
        made += 1
    return keys, len(more) - made


def load_games(cache, keys):
    out = []
    for eid, rev, raw in cache.execute("SELECT game,known,body FROM samples"):
        if keys.get(eid) != rev:
            continue
        g = json.loads(zlib.decompress(raw))
        if g and g["game"] == eid and g["known"] == rev:
            out.append(g)
    return sorted(out, key=lambda g: (op.ts(g["start"]), g["game"]), reverse=True)


def _read(p, limit):
    if not p.is_file() or p.stat().st_size > limit:
        return {}
    return json.loads(p.read_bytes())


def slate(root, at):
    doc = _read(listed._path(root, "nfl", "underdog"), listed.MAX_BYTES)
    research_doc = _read(root / "listed-nfl-stats.json", research.WIRE_LIMIT)
    if (
        doc.get("league") != "nfl"
        or doc.get("v") != 1
        or doc.get("book") != "underdog"
        or not op.number(doc.get("at"))
        or not 0 <= at - doc["at"] < MAX_AGE
        or research_doc.get("league") != "nfl"
        or research_doc.get("v") != 1
        or not op.number(research_doc.get("at"))
        or not 0 <= at - research_doc["at"] < research.CACHE_AGE
    ):
        return []
    requests = []
    for r in doc["rows"]:
        if not eligible(r, at):
            continue
        history = research_doc["series"].get(research.binding("nfl", r))
        if (
            not history
            or not str(history[0]).isdigit()
            or not history[-1]
            or not op.number(history[-1].get("projection"))
        ):
            continue
        requests.append((r, str(history[0]), history[-1], doc["at"], research_doc["at"]))
    return requests


def current(scon, at, pids=None, stage=None):
    return slate_scope.current(scon, "nfl", at, pids, stage)


def quote(request, membership, events):
    r, pid, control, seen, check = request
    team, opp = map(lambda a: research.team("nfl", a), r[5:7])
    if membership.get("nfl:player:espn:" + pid) != team or not team or not opp or team == opp:
        return
    candidates = events.get((r[1], frozenset((team, opp))), ())
    if len(candidates) != 1:
        return
    eid = next(iter(candidates))
    lock = min(r[1], r[15]) if len(r) == 16 else r[1]
    prices = dict(over=r[12] if op.number(r[12]) else None, under=r[13] if op.number(r[13]) else None)
    return dict(
        sport="nfl",
        platform="underdog",
        stat="rush_rec_td",
        period=r[10],
        offer=r[0],
        event=eid,
        source_event=r[2],
        source_player=r[3],
        player=pid,
        role=r[7],
        team=team,
        opponent=opp,
        line=r[11],
        start=op.iso(r[1]),
        native_lock=op.iso(lock),
        sides=["over", "under"] if r[13] else ["over"],
        prices=prices,
        revision=op.digest(r),
        control=control,
        seen=op.iso(seen),
        history_at=op.iso(check),
    )


def schema(cache):
    cache.execute(f"PRAGMA max_page_count={FILE_CAP // cache.execute('PRAGMA page_size').fetchone()[0]}")
    cache.executescript("""
    CREATE TABLE IF NOT EXISTS samples(game TEXT PRIMARY KEY,known TEXT,body BLOB) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS position_cache(game TEXT PRIMARY KEY,known TEXT) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS worker_info(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT);
    CREATE TABLE IF NOT EXISTS td(
        k TEXT PRIMARY KEY, event TEXT, started REAL, sealed REAL, body BLOB, checksum TEXT) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS before_lock ON td(event,started);
    CREATE TABLE IF NOT EXISTS outcomes(seq INTEGER PRIMARY KEY,k TEXT,logged REAL,revision TEXT,result BLOB);
    CREATE INDEX IF NOT EXISTS td_result ON outcomes(k,seq);
    CREATE TABLE IF NOT EXISTS checked(event TEXT PRIMARY KEY,at REAL) WITHOUT ROWID;
    """)
    for table in ("td", "outcomes"):
        for action in ("UPDATE", "DELETE"):
            cache.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action}
                BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END""")


def key(q):
    # A book changing its own ID cannot turn one offer into another independent observation.
    model = roles.MODEL if "role_source" in q else MODEL
    return op.digest([model, q["event"], q["player"], q["stat"], q["period"], q["platform"], q["line"]])


def freeze(cache, q, samples, clock):
    k = key(q)
    if cache.execute("SELECT 1 FROM td WHERE k=?", (k,)).fetchone():
        return "duplicate"
    made = clock()
    stop = min(op.ts(q["native_lock"]), op.ts(q["start"]), op.ts(q["seen"]) + MAX_AGE)
    roster = "role_source" in q
    registered = roles.REGISTERED if roster else REGISTERED
    if roster:
        if not roles.matches(q, made):
            return "stale"
        stop = min(stop, op.ts(q["role_source"]["earliest"]) + roles.TTL)
    if not max(op.ts(registered), op.ts(q["seen"]), op.ts(q["history_at"])) <= made < stop - 3:
        return "stale"
    result = opportunity(samples, q["player"], q["role"], q["period"], q["opponent"], made)
    if result.get("missing"):
        return result["missing"]
    sealed = clock()
    if not made <= sealed < stop - 2:
        return "late"
    data = {
        "version": roles.MODEL if roster else MODEL,
        "protocol": roles.PROTOCOL if roster else PROTOCOL,
        "quote": q,
        "forecast": result,
        "issued": op.iso(made),
        "sealed": op.iso(sealed),
        "production": bool(os.environ.get("RENDER_SERVICE_ID")),
    }
    with cache:
        cache.execute(
            "INSERT INTO td VALUES(?,?,?,?,?,?)",
            (k, q["event"], op.ts(q["start"]), sealed, zlib.compress(op.encode(data)), op.digest(data)),
        )
        if clock() >= stop:
            raise TimeoutError("td observation crossed lock")
    return "saved"


def decode(blob, receipt, k):
    d = json.loads(zlib.decompress(blob))
    q = d["quote"]
    roster = "role_source" in q
    if (
        receipt != op.digest(d)
        or d["protocol"] != (roles.PROTOCOL if roster else PROTOCOL)
        or roster != d["version"].startswith("ntd-roster-1@")
        or (roster and (not roles.matches(q, op.ts(d["issued"])) or not roles.matches(q, op.ts(d["sealed"]))))
        or op.ts(d["issued"]) < op.ts(roles.REGISTERED if roster else REGISTERED)
        or op.ts(q["seen"]) > op.ts(d["issued"])
        or op.ts(q["history_at"]) > op.ts(d["issued"])
        or not op.ts(d["issued"])
        <= op.ts(d["sealed"])
        < min(op.ts(q["native_lock"]), op.ts(q["start"]), op.ts(q["seen"]) + MAX_AGE)
        or op.digest([d["version"], q["event"], q["player"], q["stat"], q["period"], q["platform"], q["line"]])
        != k
    ):
        raise ValueError("invalid touchdown receipt")
    return d


def result(d, game, facts):
    from .fwdrec import _timing

    q = d["quote"]
    if not game or q["event"] != "nfl:espn:" + game["game"] or facts["status"] != "final":
        return
    if (
        not facts["start_utc"]
        or op.ts(facts["start_utc"]) != op.ts(q["start"])
        or op.ts(game["start"]) != op.ts(q["start"])
        or game["teams"] != sorted((q["team"], q["opponent"]))
    ):
        return {"state": "pending", "reason": "fixture_changed"}
    if d.get("protocol") == roles.PROTOCOL and roles.matches(q, op.ts(d["issued"])):
        rows = roles.confirmed(q, game)
    else:
        rows = [
            x for x in game["players"] if tuple(x[:4]) == (q["player"], q["role"], q["team"], q["opponent"])
        ]
    if len(rows) != 1 or q["period"] not in rows[0][4]:
        return {"state": "pending", "reason": "no_confirmed_appearance_or_split"}
    touch = rows[0][4][q["period"]]
    amount = touch[1] + touch[3]
    proof, unresolved, why = _timing(facts, d["issued"], d["sealed"])
    return dict(
        state="diagnostic" if unresolved else "observed",
        actual=amount,
        over=amount > q["line"],
        known=game["known"],
        start_proof=proof,
        unresolved=why,
        components=touch,
        event=q["event"],
        player=q["player"],
        period=q["period"],
    )


def review(cache, scon, by_game, at, deadline):
    from .fwdrec import _event_facts

    changed = 0
    due = list(
        cache.execute(
            """SELECT t.event FROM td t LEFT JOIN checked c ON t.event=c.event
         WHERE t.started<? AND coalesce(c.at,0)<? GROUP BY t.event
         ORDER BY coalesce(c.at,0),t.started LIMIT 3""",
            (at - 1800, at - 7200),
        )
    )
    for (eid,) in due:
        if time.monotonic() >= deadline:
            break
        game = by_game.get(eid.rsplit(":", 1)[-1])
        if not game:
            # A postponement or an absent final cannot block the rest of the queue.
            with cache:
                cache.execute("INSERT OR REPLACE INTO checked VALUES(?,?)", (eid, at))
            continue
        facts = _event_facts(scon, eid)
        with cache:
            for k, raw, dg in cache.execute("SELECT k,body,checksum FROM td WHERE event=?", (eid,)):
                d = decode(raw, dg, k)
                value = result(d, game, facts)
                if value is None:
                    continue
                last = cache.execute(
                    "SELECT revision FROM outcomes WHERE k=? ORDER BY seq DESC LIMIT 1", (k,)
                ).fetchone()
                revision = op.digest({a: v for a, v in value.items() if a != "known"})
                if last and last[0] == revision:
                    continue
                cache.execute(
                    "INSERT INTO outcomes(k,logged,revision,result) VALUES(?,?,?,?)",
                    (k, time.time(), revision, op.encode(value)),
                )
                changed += 1
            cache.execute("INSERT OR REPLACE INTO checked VALUES(?,?)", (eid, at))
    return changed


def _status(db, at, out):
    with db:
        db.execute("INSERT OR REPLACE INTO worker_info VALUES(1,?)", (json.dumps(dict(out, observed=at)),))
    return out


def run(root, *, seconds=1.6):
    if not on():
        return {"status": "off"}
    root = Path(root)
    now = time.time()
    deadline = time.monotonic() + min(3.4, seconds)
    path = root / FOLDER / FILE
    slate_rows = slate(root, now)
    if not slate_rows and not path.exists():
        return {}
    if shutil.disk_usage(root).free < 1024**3 or (path.exists() and path.stat().st_size >= FILE_CAP * 0.91):
        return {"status": "reserve"}
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {"offers": len(slate_rows)}
    counts = Counter()
    started = time.monotonic()
    stage_name = "open"
    stamp = started
    timings = {}

    def stage(name):
        nonlocal stage_name, stamp
        end = time.monotonic()
        timings[stage_name] = round(1000 * (end - stamp), 1)
        stage_name, stamp = name, end

    with closing(sqlite3.connect(path, timeout=0.04)) as db:
        schema(db)
        try:
            stage("finals")
            status = _capture(root, db, now, deadline, slate_rows, out, counts, stage)
        except Exception as exc:
            # Keep a bounded, non-sensitive diagnostic even if the parent
            # publisher exits successfully or the private read was interrupted.
            status = "budget" if time.monotonic() >= deadline else "error"
            out.update(failed_stage=stage_name, error=type(exc).__name__)
            if isinstance(exc, sqlite3.Error):
                out["database_error"] = getattr(exc, "sqlite_errorname", "sqlite")
        stage("report")
        return _status(db, now, dict(out, status=status, counts=dict(counts), stage_ms=timings))


def _capture(root, db, now, deadline, slate_rows, out, counts, stage):
    with closing(
        sqlite3.connect((root.parent / "games.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)
    ) as source:
        keys, left = materialize(db, source, now, deadline - 0.35)
    stage("history")
    games_now = load_games(db, keys)
    out.update(
        {
            "pending_games": left,
            "finals": len(games_now),
            "offers": len(slate_rows),
            "official_positions": sum(len(g["players"]) for g in games_now),
            "without_positions": sum(len(g.get("unassigned", ())) for g in games_now),
        }
    )
    if time.monotonic() >= deadline - 0.15:
        return "loading"
    stage("canonical")
    with closing(store.connect(root.parent / "canonical.db", read_only=True)) as scon:
        scon.execute("PRAGMA busy_timeout=50")
        scon.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
        stage("review")
        counts["outcomes"] = review(db, scon, {g["game"]: g for g in games_now}, now, deadline)
        if not left and slate_rows and time.monotonic() < deadline - 0.1:
            teams, events = current(scon, now, [rec[1] for rec in slate_rows], stage)
            stage("positions")
            roster_active = roles.on()
            found = roles.read(root.parent / "cache.db", now, deadline - 0.05, out) if roster_active else {}
            stage("cohorts")
            view, proof = roles.prepare(games_now, found)
            out.update(
                roster_players=len(found),
                matched_appearances=sum(len(g["players"]) for g in view),
                with_splits=sum("q1" in x[4] for g in view for x in g["players"]),
                canonical_events=len(events),
                members=len(teams),
            )
            stage("forecasts")
            for i, rec in enumerate(slate_rows):
                if time.monotonic() >= deadline - 0.02:
                    counts["deferred"] = len(slate_rows) - i
                    break
                q = quote(rec, teams, events)
                if not q:
                    counts["unresolved_identity"] += 1
                    continue
                if out["official_positions"]:
                    counts[freeze(db, q, games_now, time.time)] += 1
                else:
                    counts["no_box_positions"] += 1
                if roster_active:
                    candidate = roles.for_offer(q, found, proof)
                    if not candidate:
                        counts["unresolved_role"] += 1
                    elif not out["with_splits"] and q["period"] == "q1":
                        counts["no_q1_evidence"] += 1
                    else:
                        counts["roster_" + freeze(db, candidate, view, time.time)] += 1
    if left:
        return "syncing"
    if slate_rows and ("roster_players" not in out or counts["deferred"]):
        return "partial"
    if slate_rows:
        if not out["members"] or not out["canonical_events"]:
            return "no_eligible_schedule"
        if not out["official_positions"] and not out["matched_appearances"]:
            return "no_eligible_roles"
    return "ok"
