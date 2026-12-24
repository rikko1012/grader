"""'Games without' teammate index (gw-1): for every team, which rostered players did NOT play each of its final games -
point-in-time, from the stored box scores and game logs. Built in the WORKER (python -m sports.sheets build), served
by sports/api_sheets.py; the player page module web/sports/without.js joins it to the player's own history.

File: <snapshots>/<league>/sheets/without.json
  {"players": {pid: name}, "teams": {team_id: {"abbr", "games": {event_id: {"s": start, "se": season,
                                                                           "out": {pid: "dnp" | "absent"}}}}}}

WHO WAS ON THE TEAM AT A GAME (team_at - no inference beyond these rules, a player not placed is simply not listed):
  1. a game-log membership dated exactly at that game (ESPN game log: the team he played for);
  2. a roster membership whose interval covers the game start;
  3. bracketed: his game-log memberships just before AND just after the game (same season: seasons start after
     August, by date) are both with the team;
     or just before (same season) with the team and his current roster membership is still the team;
  4. a player whose only known team is the team, listed in that game's box score.
WHO DID NOT PLAY: on the team at that game (above) and either
  "dnp"     the box score / game log lists him as did not play or inactive (explicit), or
  "absent"  no stat line of his for that game while the game's box score or his teammates' game logs exist
            (placed on the team by rule 1-3 only - an unplaced player is never counted absent).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import zlib
from collections import defaultdict
from pathlib import Path

from . import snapshots, store
from .contracts import now_utc

VERSION = "gw-1"
REFRESH_S = 3600
HISTORY_SOURCE = getattr(snapshots, "HISTORY_SOURCE", "espn_gamelog")


def path(league, base=None) -> Path:
    from .sheets import sheet_dir
    return sheet_dir(league, base) / "without.json"


def _participation(con, league):
    """(event_id, player_id) -> "played" | "dnp" from the stored stat lines (latest revision per identity)."""
    from .settled_scan import participation
    fast = participation(con, league)
    if fast is not None:
        return fast
    rep = "min" if league == "nba" else None
    q = ("SELECT source, source_key, revision, event_id, player_id, payload FROM records WHERE kind='stat' AND "
         f"league=? AND {store.CURRENT_SQL}" + (" AND stat=?" if rep else ""))
    best = {}
    for r in con.execute(q, (league, rep) if rep else (league,)):
        k = (r["source"], r["source_key"])
        cur = best.get(k)
        if cur is None or r["revision"] > cur[0]:          # decode now: keep a short string, never the payloads
            best[k] = (r["revision"], r["event_id"], r["player_id"], store._unpack(r["payload"]).get("participation"))
    out = {}
    for _, eid, pid, part in best.values():
        if not eid or not pid:
            continue
        val = "played" if part == "played" else ("dnp" if part in ("did_not_play", "inactive") else None)
        if val is None:
            continue
        cur = out.get((eid, pid))
        if cur != "played":                             # any "played" line wins (box score and game log agree)
            out[(eid, pid)] = val
    return out


SAME_GAME_S = 12 * 3600                         # a game-log date and the scoreboard start of the same game


def ts(iso):
    from datetime import datetime, timezone
    return datetime.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def season_of(t):
    """Season key by date (NBA and NFL seasons both start after August): Oct 2026 and Feb 2027 -> 2026."""
    import time as _t
    g = _t.gmtime(t)
    return g.tm_year if g.tm_mon >= 8 else g.tm_year - 1


def team_at(mems, start, event_teams, in_box):
    """Rules 1-4 of the module docstring. mems: [(valid_from, valid_to, team_id, is_gamelog)] of one player, times as
    epoch seconds (valid_to None = open)."""
    season = season_of(start)
    for vf, vt, tid, gl in mems:
        if gl and abs(vf - start) <= SAME_GAME_S:
            return tid, 1
    for vf, vt, tid, gl in mems:
        if not gl and vf <= start and (vt is None or vt >= start):
            return tid, 2
    gls = sorted((vf, tid) for vf, vt, tid, gl in mems if gl)
    before = [x for x in gls if x[0] < start - SAME_GAME_S and season_of(x[0]) == season]
    after = [x for x in gls if x[0] > start + SAME_GAME_S and season_of(x[0]) == season]
    if before:
        tb = before[-1][1]
        if after and after[0][1] == tb:
            return tb, 3
        if not after:
            cur = [tid for vf, vt, tid, gl in mems if not gl and vt is None]
            if cur and cur[-1] == tb:
                return tb, 3
    teams = {tid for _, _, tid, _ in mems}
    if in_box and len(teams) == 1:
        t = next(iter(teams))
        if t in event_teams:
            return t, 4
    return None, None


def _memberships(con, league, now, best, since=None, top=None):
    """Fold membership rows into `best` {(source, source_key): (revision, player, (from, to, team, is game log))}: every
    row, or the rows stored in (since, top]. -> False when a row lies after `now` (such a fold is not kept)."""
    if since is None:
        rows = con.execute(f"SELECT source, source_key, revision, known_at, payload FROM records WHERE kind='membership' "
                           f"AND player_id LIKE ? AND {store.CURRENT_SQL}", (league + ":%",))
    else:
        rows = con.execute("SELECT source, source_key, revision, known_at, payload FROM main.records NOT INDEXED WHERE "
                           f"rid > ? AND rid <= ? AND kind='membership' AND player_id LIKE ? AND {store.CURRENT_SQL}",
                           (since, top, league + ":%"))
    whole = True
    for r in rows:                                  # streamed: latest revision per identity as a small tuple
        if r["known_at"] > now:
            whole = False
            continue
        k = (r["source"], r["source_key"])
        if k in best and best[k][0] >= r["revision"]:
            continue
        m = store._unpack(r["payload"])
        best[k] = (r["revision"], m["player_id"], (ts(m["valid_from"]), ts(m["valid_to"]) if m.get("valid_to") else None,
                                                   m["team_id"], r["source"] == HISTORY_SOURCE))
    return whole


# jobs-1223: "who played" and "who was on which team" come from ~a season of stat lines and game-log memberships, read
# whole every hour (live 2026-12-23: 160 s for both leagues). Both are kept between builds (KEPT, compressed, a few MB)
# and only the rows stored since are folded in: the store never changes or removes a stat or membership row
# (store.archived_kinds is empty on the NBA / NFL store) and rid is AUTOINCREMENT. A stat identity names its game and a
# membership identity its player, so a new row can only change that game / that identity. Everything is read whole every
# KEPT_FULL_S, after a code change, for a point-in-time build, and whenever the kept file cannot be read or its newest
# row is not the one that stood there (another store; store.row_name). SPORTS_WITHOUT_KEPT=0: whole every time, as before.
KEPT_FULL_S = 12 * 3600


def kept_on():
    return os.environ.get("SPORTS_WITHOUT_KEPT", "1").strip().lower() not in ("0", "false", "no", "off")


def kept_path(league) -> Path:
    from . import config
    return config.DATA_DIR / "without_kept" / f"{league}.json.z"


def _code():
    from . import settled_scan
    h = hashlib.sha256()
    for f in (__file__, settled_scan.__file__):
        h.update(Path(f).read_bytes())
    return h.hexdigest()


def _load_kept(con, league, top):
    try:
        d = json.loads(zlib.decompress(kept_path(league).read_bytes()))
        if d["code"] != _code() or not 0 <= time.time() - d["full_at"] < KEPT_FULL_S or not 0 < d["top"] <= top \
                or d["name"] != store.row_name(con, d["top"]):
            return None
        return (d["top"], d["full_at"], {(e, p): ("played" if v else "dnp") for e, ps in d["part"].items()
                                         for p, v in ps.items()},
                {(s, k): (rev, pid, (vf, vt, tid, gl)) for s, k, rev, pid, vf, vt, tid, gl in d["mem"]})
    except (OSError, ValueError, KeyError, TypeError, AttributeError, zlib.error):
        return None


def _save_kept(con, league, top, full_at, part, best):
    by = defaultdict(dict)
    for (e, p), v in part.items():
        by[e][p] = 1 if v == "played" else 0
    path = kept_path(league)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(zlib.compress(json.dumps(
            {"code": _code(), "top": top, "name": store.row_name(con, top), "full_at": full_at, "part": by,
             "mem": [[s, k, rev, pid, *tup] for (s, k), (rev, pid, tup) in best.items()]},
            separators=(",", ":")).encode(), 3))
        os.replace(tmp, path)
    except OSError:                                     # a full disk: this build stands, the next one reads all
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _game_participation(con, league, event):
    """_participation of one game: {player: "played" | "dnp"}."""
    best = {}
    q = ("SELECT source, source_key, revision, player_id, payload FROM records INDEXED BY records_event WHERE kind='stat' "
         f"AND event_id=? AND league=? AND {store.CURRENT_SQL}" + (" AND stat='min'" if league == "nba" else ""))
    for r in con.execute(q, (event, league)):
        k = (r["source"], r["source_key"])
        if k not in best or r["revision"] > best[k][0]:
            best[k] = (r["revision"], r["player_id"], r["payload"])
    out = {}
    for _, pid, raw in best.values():
        if not pid or out.get(pid) == "played":
            continue
        part = store._unpack(raw).get("participation")
        if part == "played":
            out[pid] = "played"
        elif part in ("did_not_play", "inactive"):
            out[pid] = "dnp"
    return out


def _history(con, league, live_now, now):
    """-> ({(event, player): "played" | "dnp"}, the membership fold, how it was read). live_now None: a point-in-time
    build, which neither uses nor keeps anything."""
    use = live_now is not None and kept_on() and not ({"stat", "membership"} & store.archived_kinds(con))
    top = con.execute("SELECT COALESCE(MAX(rid), 0) FROM main.records").fetchone()[0] if use else 0
    kept = _load_kept(con, league, top) if use else None
    if kept is not None:
        since, full_at, part, best = kept
        try:
            games = [r[0] for r in con.execute(
                "SELECT DISTINCT event_id FROM main.records NOT INDEXED WHERE rid > ? AND rid <= ? AND kind='stat' AND "
                f"league=? AND {store.CURRENT_SQL}" + (" AND stat='min'" if league == "nba" else ""),
                (since, top, league)) if r[0]]
            fresh = {g: _game_participation(con, league, g) for g in games}
            if _memberships(con, league, now, best, since, top):
                if fresh:
                    part = {k: v for k, v in part.items() if k[0] not in fresh}
                    part.update(((g, p), v) for g, ps in fresh.items() for p, v in ps.items())
                if top != since:
                    _save_kept(con, league, top, full_at, part, best)
                return part, best, {"games": len(games)}
        except sqlite3.OperationalError:                # an index this store does not have: read it whole
            pass
    part, best = _participation(con, league), {}
    if _memberships(con, league, now, best) and use:
        _save_kept(con, league, top, time.time(), part, best)
    return part, best, {"full": True}


def build(con, league, now=None, base=None):
    t0 = time.time()
    asked, now = now, now or now_utc()
    events = {}
    for _, e, _ in snapshots._latest(con, "event", "league = ?", [league], now):
        if not e.start_utc or e.start_utc > now or e.status != "final" or not e.home_team_id or not e.away_team_id:
            continue
        cur = events.get(e.event_id)
        if cur is None or (e.start_source == "espn" and cur.start_source != "espn"):
            events[e.event_id] = e
    part, best, read = _history(con, league, now if asked is None else None, asked or now)
    by_event = defaultdict(dict)
    for (eid, pid), v in part.items():
        if eid in events:
            by_event[eid][pid] = v
    mems = defaultdict(list)
    for k in sorted(best):                              # the order of the identity index, as always read
        _, pid, tup = best[k]
        mems[pid].append(tup)
    del best
    teams = {t.team_id: t for _, t, _ in snapshots._latest(con, "team", "league = ?", [league], now)}
    team_players = defaultdict(set)
    for pid, ms in mems.items():
        for _, _, tid, _ in ms:
            team_players[tid].add(pid)
    out_teams = {}
    named = set()
    for tid in sorted(team_players):
        games = {}
        for eid, e in events.items():
            if tid not in (e.home_team_id, e.away_team_id) or eid not in by_event:
                continue
            seen = by_event[eid]
            out = {}
            for pid in team_players[tid]:
                st = seen.get(pid)
                if st == "played":
                    continue
                t, rule = team_at(mems[pid], ts(e.start_utc), (e.home_team_id, e.away_team_id), pid in seen)
                if t != tid:
                    continue
                if st == "dnp":
                    out[pid] = "dnp"
                elif rule in (1, 2, 3):
                    out[pid] = "absent"
            games[eid] = {"s": e.start_utc, "se": e.season, "out": out}
            named.update(out)
        if games:
            out_teams[tid] = {"abbr": teams[tid].abbr if tid in teams else None, "games": games}
    names = {}
    ids = sorted(named)
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        for _, p, _ in snapshots._latest(con, "player", f"player_id IN ({','.join('?' * len(chunk))})", chunk, now):
            names[p.player_id] = p.name
    doc = {"version": VERSION, "league": league, "built_at": now_utc(), "as_of": now, "players": names,
           "teams": out_teams,
           "method": {"on_team": "game-log membership at the game, roster interval covering it, game logs with the team "
                                 "just before and after (same season), or only known team + in the box score",
                      "dnp": "listed as did not play / inactive in the box score or game log",
                      "absent": "on the team by membership but no stat line for that game"}}
    size = snapshots._write(path(league, base), doc)
    return {"league": league, "ok": True, "teams": len(out_teams), "games": sum(len(t["games"]) for t in out_teams.values()),
            "bytes": size, "build_s": round(time.time() - t0, 2), "history": read}


def build_if_stale(con, league, force=False, base=None):
    p = path(league, base)
    try:
        if not force and time.time() - p.stat().st_mtime < REFRESH_S:
            return {"league": league, "ok": True, "skipped": "fresh"}
    except OSError:
        pass
    return build(con, league, base=base)


def team_slice(doc, team_id):
    t = (doc.get("teams") or {}).get(team_id)
    if t is None:
        return None
    pids = {p for g in t["games"].values() for p in g["out"]}
    return {"version": doc.get("version"), "league": doc.get("league"), "built_at": doc.get("built_at"),
            "team_id": team_id, "abbr": t.get("abbr"), "games": t["games"],
            "players": {p: (doc.get("players") or {}).get(p) for p in sorted(pids)}, "method": doc.get("method")}


def load(league, base=None):
    try:
        return json.loads(path(league, base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
