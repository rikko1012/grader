"""Join League's approved sample to actual tournament results, champions and complete team scoreboards."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import time

from player_research import (_card_row, best_of, bound, compact, count, day, num, ratio, roster_stats, teammates,
                             text, total, ts)
import sqlite_ro
import workspace_lol as league

# Bounded by the same indexed last 90 appearances as the card. A database with an old schema
# can still provide the card's canonical history through workspace_lol.series_values.
_QUERY = """
WITH recent AS (
    SELECT gid FROM c_player_games INDEXED BY cpg_pid
    WHERE pid=? AND start_utc>=? AND start_utc<? ORDER BY start_utc DESC LIMIT 90
)
SELECT p.sid,p.gid,p.pid,p.tid,p.opp_tid,p.game_n,p.start_utc,p.kills,p.deaths,p.assists,p.cs,
       p.champion,p.name_shown,p.damage,p.vision,p.gold,p.team_kills,p.role,p.win,p.side,g.team1_side,
       s.team1,s.team2,s.team1_name,s.team2_name,s.score1,s.score2,s.tournament,s.best_of,
       g.team1 AS blue,g.team2 AS red,g.team1_kills,g.team2_kills,g.winner_tid
FROM c_player_games p JOIN c_games g ON p.gid=g.gid AND p.game_n=g.game_n AND p.sid=g.sid
JOIN c_series s ON p.sid=s.sid
WHERE p.gid IN (SELECT gid FROM recent) AND s.status='complete'
  AND NOT coalesce(s.ff,0) AND NOT coalesce(s.nullified,0) AND NOT coalesce(g.ff,0) AND NOT coalesce(g.remake,0)
ORDER BY p.start_utc DESC,p.game_n DESC LIMIT 901
"""
# The market's midpoint saved by the worker, not the Elo input. This table has no per-series index.
# Restrict to a small recent tail by INTEGER PRIMARY KEY and share the result across every open line.
_PRICES = """
SELECT sid,tid,opp_tid,forecast_at,series_start,
       CASE WHEN json_valid(inputs) THEN json_extract(inputs,'$.team_win.market.p') END,
       CASE WHEN json_valid(inputs) THEN json_extract(inputs,'$.team_win.market.retrieved_at') END,
       CASE WHEN json_valid(inputs) THEN json_extract(inputs,'$.team_win.market.found') END
FROM lol_forecasts ORDER BY id DESC LIMIT 1500
"""
BASE = ("kills", "deaths", "assists", "cs", "champion")


def _read(path, fn, *, optional=False):
    if not league._DB.acquire(timeout=0 if optional else .12):
        return {}
    try:
        with closing(sqlite_ro.ro_connect(path, timeout=.01 if optional else .1)) as con:
            end = time.monotonic() + (.08 if optional else .25)
            con.set_progress_handler(lambda: int(time.monotonic() > end), 1000)
            return fn(con)
    except (OSError, sqlite3.Error):
        return {}
    finally:
        league._DB.release()


def _prices(con):
    out = {}
    for sid, tid, opp, at, start, prob, seen, found in con.execute(_PRICES):
        stamp, cutoff, fetched = ts(at), ts(start), ts(seen)
        if (not sid or not tid or not opp or not found or not num(prob) or not 0 < prob < 1
                or not stamp or not cutoff or not fetched or not fetched <= stamp < cutoff
                or cutoff - stamp > timedelta(days=7) or stamp - fetched > timedelta(minutes=15)):
            continue
        key = (sid, tid, opp)
        if key not in out or stamp > out[key][0]:
            out[key] = (stamp, set())
        if stamp == out[key][0]:
            out[key][1].add(round(100 * prob, 3))
    return {k: next(iter(v)) for k, (_, v) in out.items() if len(v) == 1}


def _signature(s):
    return (s["date"], s.get("best_of"), tuple((n, *(m.get(k) for k in BASE)) for n, m in sorted(s["games"].items())))


def _history(con, pid, cutoff):
    con.row_factory = sqlite3.Row
    since = (datetime.now(timezone.utc) - timedelta(days=league.HISTORY_DAYS)).date().isoformat()
    rows = con.execute(_QUERY, (pid, since, cutoff)).fetchall()
    if len(rows) > 900:
        return {}
    series, peers, invalid = {}, defaultdict(dict), set()
    for raw in rows:
        r = dict(raw)
        if r["pid"] != pid:
            peers[r["gid"]][r["pid"]] = r
            continue
        sid, n = r["sid"], r["game_n"]
        entry = series.setdefault(sid, {"date": r["start_utc"][:10], "best_of": r["best_of"], "games": {}})
        if n in entry["games"]:
            invalid.add(sid)
        entry["games"][n] = r
    lookup = {}
    for sid, entry in series.items():
        if sid in invalid:
            continue
        for m in entry["games"].values():
            tid = m["tid"]
            if not tid or tid == m["opp_tid"]:
                continue
            others = [v for v in peers[m["gid"]].values() if v["tid"] == tid and v["opp_tid"] == m["opp_tid"]]
            m["roster"] = {v["pid"]: {"name": v["name_shown"], "kills": v["kills"]} for v in [m, *others]}
            if {m["blue"], m["red"]} == {tid, m["opp_tid"]}:
                m["opponent_kills"] = m["team2_kills"] if m["blue"] == tid else m["team1_kills"]
        sig = _signature(entry)
        lookup[sig] = entry["games"] if sig not in lookup else None
    return lookup


def _merge(row, maps, pid, prices):
    sid, tid, opp = (maps[0][k] for k in ("sid", "tid", "opp_tid"))
    if not tid or not opp or tid == opp or any((m["sid"], m["tid"], m["opp_tid"]) != (sid, tid, opp) for m in maps):
        return
    if sid:
        # Member events intentionally do not expose worker-owned series IDs.
        row["series_id"] = "lol-" + league._hash(sid)
    if (sid, tid, opp) in prices:
        row["win_pct"] = prices[sid, tid, opp]
    first, stats = maps[0], row["stats"]
    if {first["team1"], first["team2"]} == {tid, opp}:
        idx = 1 if first["team1"] == tid else 2
        a, b = first[f"score{idx}"], first[f"score{3-idx}"]
        if team := text(first[f"team{idx}_name"]):
            row["team"] = team
        if count(a) and count(b) and a + b >= len(maps):
            row["result"] = "W" if a > b else "L" if a < b else "D"
    if event := text(first.get("tournament")):
        row["event"] = event
    if len({m["role"] for m in maps}) == 1 and text(first["role"]):
        row["role"] = text(first["role"])
    won = [m["winner_tid"] == tid if m["winner_tid"] in (tid, opp) else None for m in maps]
    if all(v is not None for v in won):
        row["maps_won"] = sum(won)
        for d, v in zip(row["map_details"], won):
            d["won"] = v
    # Preserve map-to-champion attribution. Riot imports can have no damage
    # column value. Those maps remain unreported and cannot supply a sum.
    for d, m in zip(row["map_details"], maps):
        d.update({k: m[k] for k in ("gold", "vision", "damage") if count(m.get(k))})
        # Only the recorded player side. Do not infer it from a series team's order.
        side, first_side = m.get("side"), m.get("team1_side")
        if (side in ("Blue", "Red") and {m.get("blue"), m.get("red")} == {tid, opp}
                and (first_side not in ("Blue", "Red") or (side == first_side) == (m["blue"] == tid))):
            d["side"] = side
    sides = [d.get("side") for d in row["map_details"]]
    if sides and all(sides):
        row["map_sides"] = sides
        if len(set(sides)) == 1:
            row["map_side"] = sides[0]
    for key in ("gold", "vision", "damage", "team_kills", "opponent_kills"):
        if all(count(m.get(key)) for m in maps):
            stats[key] = total(maps, key)
    if stats.get("team_kills") and num(stats.get("kills")) and 0 <= stats["kills"] <= stats["team_kills"]:
        row["share_pct"] = ratio(stats["kills"], stats["team_kills"], 100)
    lineup = roster_stats(row, maps, pid)
    if "team_kills" in stats and "opponent_kills" in stats:
        stats["kill_spread"] = stats["team_kills"] - stats["opponent_kills"]
    return lineup


def _form(con, sid, sides, start, cutoff):
    """A single indexed team-history window per event. No private IDs or inferred rosters."""
    anchor = con.execute("SELECT team1,team2,team1_name,team2_name,scheduled_utc FROM c_series WHERE sid=?",
                         (sid,)).fetchone()
    if not anchor or ts(anchor[4]) != start or not all(anchor[:4]) or anchor[0] == anchor[1]:
        return {}
    names = tuple(text(name).casefold() for name in anchor[2:4])
    if names[0] == names[1] or sorted(names) != sorted(t.casefold() for t in sides):
        return {}
    a, b = anchor[:2]
    rows = con.execute("""
        SELECT team1,team2,team1_name,team2_name,score1,score2,best_of,tournament,coalesce(first_game_utc,scheduled_utc)
          FROM c_series INDEXED BY cs_time
         WHERE scheduled_utc>=? AND scheduled_utc<? AND sid<>? AND status='complete'
           AND coalesce(ff,0)=0 AND coalesce(nullified,0)=0 AND (team1 IN (?,?) OR team2 IN (?,?))
         ORDER BY scheduled_utc DESC LIMIT 120
    """, ((cutoff-timedelta(days=365)).isoformat(), cutoff.isoformat(), sid, a, b, a, b))
    records = {a: [], b: []}
    for row in rows:
        ids, labels, scores, bo, when = row[:2], row[2:4], row[4:6], row[6], ts(row[8])
        if (not when or not cutoff - timedelta(days=365) <= when < cutoff or not all(ids) or ids[0] == ids[1]
                or bo not in (1, 2, 3, 5) or not all(count(s) for s in scores)
                or (sum(scores) != 2 if bo == 2 else max(scores) != (bo+1)//2 or scores[0] == scores[1])):
            continue
        for i, tid in enumerate(ids):
            other, own, against = text(labels[1-i]), scores[i], scores[1-i]
            if tid in records and other:
                records[tid].append((when, compact(date=when.date().isoformat(), opponent=other, score=own,
                    against=against, best_of=bo, event=text(row[7]), result="W" if own>against else "L" if own<against else "D")))
    out = {}
    for i, tid in enumerate((a, b)):
        played = sorted(records[tid], key=lambda pair: pair[0], reverse=True)[:10]
        if played:
            out[names[i]] = dict(games=[g for _, g in played], days_since=(cutoff.date()-played[0][0].date()).days)
    return out


def _shared(srv, key, read, *, wait=1):
    if not hasattr(srv, "shared"):
        return read()
    # Tuple keys in a dictionary bypass the server's JSON-based memory accounting.
    # Store pairs so it can charge the whole history object graph against its byte
    # budget. Rebuild just the shallow lookup for this one supplemental request.
    status, pairs = srv.shared(("ws_research_lol",) + key, lambda: (200, list(read().items())), ttl=300, wait=wait)
    return dict(pairs) if status == 200 else {}


def enrich(srv, rec, result):
    snap = league._SNAP
    x = bound(snap, result["identity"])
    if not x or not x.get("pid") or x.get("scope") not in league.PERIOD:
        return
    pid = x["pid"]
    history = (snap.get("series") or {}).get(pid) or []
    if not history:
        return
    end = ts(rec["event"].get("start_utc"))
    cutoff = min(end, datetime.now(timezone.utc)) if end else datetime.now(timezone.utc)
    games, prices = {}, {}
    if getattr(srv, "LOL_CENTER", None):
        path = Path(srv.LOL_CENTER) / "lol.db"
        games = _shared(srv, ("games", str(path), pid, x.get("sid")),
                        lambda: _read(path, lambda c: _history(c, pid, cutoff.isoformat())))
        if games:
            prices = _shared(srv, ("odds", str(path)), lambda: _read(path, _prices))
        sid = x.get("sid")
        sides = [text(rec["player"].get(k)) for k in ("team", "opponent")]
        if sid and end and all(sides) and rec["event"].get("id") == "lol-" + league._hash(sid):
            fkey = ("form", str(path), sid, end.isoformat(), tuple(sorted(sides)))
            form = _shared(srv, fkey, lambda: _read(path, lambda c: _form(c, sid, sides, end, cutoff), optional=True), wait=.12)
            if form:
                result["matchup"]["form"] = [dict(form[t.casefold()], team=t) for t in sides if t.casefold() in form]
    rows, members = [], []
    occurrences = Counter(_signature(s) for s in history[:league.SERIES_KEEP])
    for series in history[:league.SERIES_KEEP]:
        date_ = day(series.get("date"))
        if not date_ or date_ > cutoff.date():
            continue
        base = league.series_values([series], x["stat"], x["scope"], best_of(rec["event"].get("best_of")), champs=True)
        if not base or not (row := _card_row(base[0], "lol")):
            continue
        numbers = sorted(set(league.PERIOD[x["scope"]][2]) & set(series["games"]))
        maps = [series["games"][n] for n in numbers]
        row["stats"] = compact(**{key: total(maps, key) for key in BASE[:-1]})
        row["map_details"] = [compact(n=n, name=f"Game {n}", champion=text(m.get("champion")),
                                      **{k: m[k] for k in BASE[:-1] if num(m.get(k))}) for n, m in zip(numbers, maps)]
        if fmt := best_of(series.get("best_of")):
            row["best_of"] = fmt
        signature = _signature(series)
        if occurrences[signature] == 1 and (details := games.get(signature)):
            matched = [details[n] for n in numbers]
            if matched[0]["sid"] == x.get("sid"):
                continue
            roster = _merge(row, matched, pid, prices)
            if roster and row.get("team") and row["team"].casefold() == text(rec["player"].get("team")).casefold():
                members.append((roster, len(maps)))
        rows.append(row)
    if rows:
        result["series"] = rows
    if team := teammates(members):
        result["teammates"] = team
