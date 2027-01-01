"""HLTV-only historical player context for a resolved CS2 card.

One bounded, read-only batch per fixture, reused across all players, lines, platforms and map scopes.
Extra matches after a transfer are read only for the player's own history. All team comparisons use
historical team IDs. A current teammate never stands in for a player missing from a past scoreboard.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
from itertools import count as sequence
import os
import re
import sqlite3
import threading
import time

import hltv
import hltv_maps
import hltv_source as source
import membudget
from player_research import (compact, count, day, num, peek, ratio, roster_stats, teammates,
                             text, total, ts, _card_row, _series_id)
import sqlite_ro
from two_map_history import verified_hs

TEAM_GAMES = 30
PLAYER_GAMES = 60
DAYS = 120
TTL = 600
SLOTS = threading.BoundedSemaphore(2)
# cards-1222: a 79-row board needs one entry per team pair and about three per player (own games, prices, lines), more than the
# 64 entries it was held to. Same 12 MB. SCOUT_CARDS_READY=0 = 64, as before (read at start).
_MEM = membudget.BudgetLRU("supplemental_hltv", 12, max_items=64 if os.environ.get("SCOUT_CARDS_READY", "1").strip().lower() in ("0", "false", "off", "no") else 512)
# A pointer to the newest batch that requested this event, never another
# copy of a scoreboard. Eviction or a failed refresh leaves no proof.
_CALL_BATCH = membudget.BudgetLRU("call_proof_refs", 1, max_items=4096)
_GENERATIONS = sequence(1)
_MARKERS = threading.Lock()
_EARLY = threading.local()                    # .on: card_ready's thread, which reads an entry again EARLY_S before a member would have to
EARLY_S = 270
SCOPES = {"map1": 1, "maps12": 2, "maps13": 3}
METRICS = ("kills", "deaths", "assists", "hs")
# Rank BEFORE the game only. A missing snapshot stays missing. A partial round-by-round capture,
# forfeit or unfinished series cannot supply either a result or a teammate denominator.
_MAPS = """
SELECT mm.matchid, mo.date, mo.event, mo.lan, sq.format, mm.number, mm.mapstatsid, mp.name,
       a.teamid, b.teamid, ta.name, tb.name, a.score, b.score, sa.score, sb.score,
       (SELECT count(*) FROM map_rounds r WHERE r.mapstatsid=mm.mapstatsid),
       (SELECT rank FROM team_rankings t WHERE t.teamid=a.teamid AND t.date<mo.date
        AND t.date>=mo.date-14 ORDER BY t.date DESC LIMIT 1),
       (SELECT rank FROM team_rankings t WHERE t.teamid=b.teamid AND t.date<mo.date
        AND t.date>=mo.date-14 ORDER BY t.date DESC LIMIT 1), sq.status
FROM match_maps mm
JOIN match_overview mo ON mo.matchid=mm.matchid
JOIN maps mp ON mp.mapid=mm.mapid
JOIN matches a ON a.matchid=mm.matchid AND a.mapid=mm.mapid AND a.sideid=0
JOIN matches b ON b.matchid=mm.matchid AND b.mapid=mm.mapid AND b.sideid=0 AND b.teamid>a.teamid
JOIN teams ta ON ta.teamid=a.teamid
JOIN teams tb ON tb.teamid=b.teamid
LEFT JOIN matches sa ON sa.matchid=mm.matchid AND sa.mapid=0 AND sa.sideid=0 AND sa.teamid=a.teamid
LEFT JOIN matches sb ON sb.matchid=mm.matchid AND sb.mapid=0 AND sb.sideid=0 AND sb.teamid=b.teamid
LEFT JOIN scrape_queue sq ON sq.matchid=mm.matchid
WHERE mm.matchid=ANY(%s) AND mo.source='hltv' AND mo.forfeited_maps=0 AND mm.mapstatsid IS NOT NULL
ORDER BY mm.matchid, mm.number LIMIT 301
"""
_VETOES = """
SELECT v.matchid,v.step,v.teamid,v.action,m.name FROM map_vetoes v JOIN maps m ON m.mapid=v.mapid
WHERE v.matchid=ANY(%s) ORDER BY v.matchid, v.step LIMIT 421
"""


def _score(a, b):
    if not count(a) or not count(b):
        return False
    high, low = max(a, b), min(a, b)
    return high == 13 and low <= 11 or high >= 16 and (high - 16) % 3 == 0 and 2 <= high - low <= 4


def _format(fmt, scores, n):
    f = text(fmt).lower()
    bo = {"bo1": 1, "bo2": 2, "bo3": 3, "bo5": 5}.get(f)
    if n == 1 and f in ("", "mrg", "anc", "nuke", "d2", "inf", "cch", "anb", "ovp", "trn", "bo1"):
        return 1
    if not all(count(s) for s in scores) or sum(scores) != n:
        return None
    if bo == 2:
        return bo if n == 2 else None
    if not f:
        bo = {2: 3, 3: 5}.get(max(scores))
    if bo in (3, 5) and max(scores) == bo // 2 + 1 and min(scores) < max(scores):
        return bo
    return None


def _games(rows):
    """Normalize a batch once. Public map scores may exist without usable individual stats."""
    by = defaultdict(list)
    for r in rows:
        by[r[0]].append(r)
    games = {}
    for mid, rs in by.items():
        first = rs[0]
        n = len(rs)
        if not 1 <= n <= 5 or [r[5] for r in rs] != list(range(1, n + 1)):
            continue
        if (len({r[6] for r in rs}) != n or len({hltv_maps.map_key(r[7]) for r in rs}) != n
                or any(not r[6] or not text(r[7]) or r[8:12] != first[8:12]
                       or not _score(r[12], r[13]) or (r[16] and r[16] < r[12] + r[13]) for r in rs)):
            continue
        score = tuple(sum(r[12 + i] > r[13 - i] for r in rs) for i in (0, 1))
        bo = _format(first[4], first[14:16], n)
        if not bo or (bo != 1 and score != tuple(first[14:16])):
            continue
        if bo in (3, 5) and (rs[-1][12] > rs[-1][13]) != (score[0] > score[1]):
            continue
        maps = [{"n": r[5], "id": r[6], "name": hltv_maps.display(hltv_maps.map_key(r[7]), r[7]),
                 "score": tuple(r[12:14]), "players": {}} for r in rs]
        games[mid] = {"mid": mid, "date": str(first[1])[:10], "event": text(first[2]), "lan": first[3],
                      "teams": tuple(first[8:10]), "names": tuple(first[10:12]), "ranks": tuple(first[17:19]),
                      "score": score, "best_of": bo, "maps": maps, "veto": []}
        if all(len(r) > 19 and r[19] == "done" and r[1] == first[1] for r in rs):
            games[mid]["_completed"] = True
    return games


def _boards(games, rows):
    """Use the site's existing HLTV scoreboard query and column order. Suppress duplicate player records."""
    maps = {m["id"]: (g, m) for g in games.values() for m in g["maps"]}
    hits = Counter((r[0], r[2]) for r in rows)
    for r in rows:
        msid, mid, pid, nick, tid, kills, deaths, adr, kast, rating, hs, assists = r[:12]
        if msid not in maps or not pid or not text(nick) or hits[msid, pid] != 1:
            continue
        game, m = maps[msid]
        if mid != game["mid"] or tid not in game["teams"] or not count(kills) or not count(deaths):
            continue
        idx = game["teams"].index(tid)
        if r[18] != m["score"][idx] or r[19] != m["score"][1 - idx] or r[20] != game["teams"][1 - idx]:
            continue
        hs = verified_hs(kills, hs) if count(hs) and hs <= kills else None
        p = compact(name=text(nick), team=tid, kills=kills, deaths=deaths, hs=hs,
                    assists=assists if count(assists) else None)
        for k, v in (("adr", adr), ("rating", rating), ("kast", kast)):
            if v is not None and num(float(v)) and float(v) >= 0:
                p[k] = round(float(v), 3)
        m["players"][pid] = p


def _read(cur, ids):
    cur.execute(_MAPS, (list(ids),))
    maps = cur.fetchall()
    if len(maps) > 300:
        return {}
    games = _games(maps)
    if not games:
        return {}
    stats = [m["id"] for g in games.values() for m in g["maps"]]
    cur.execute(source._BOARD_SQL + " LIMIT 3601", (stats,))
    rows = cur.fetchall()
    if len(rows) <= 3600:
        _boards(games, rows)
    cur.execute(_VETOES, (list(games),))
    for mid, step, tid, action, name in cur.fetchall():
        if mid in games:
            games[mid]["veto"].append((step, tid, action, hltv_maps.display(hltv_maps.map_key(name), name)))
    return games


def _cached(key, ttl, read):
    """Do not evict normal HLTV player cards with multi-game research batches.
    A second reader gives the lead read one second and otherwise uses the ordinary card.
    """
    if getattr(_EARLY, "on", False):
        ttl = max(ttl / 4, ttl - EARLY_S)

    def get():
        cached = _MEM.get(key)
        if cached is not None and 0 <= time.monotonic() - cached[0] < ttl:
            return cached[1]
        return None

    def load():
        if key[0] == "games":
            # Keep the order of overlapping batches identical on every
            # shared match. Never hold this lock during a scoreboard read.
            with _MARKERS:
                marker = [next(_GENERATIONS), key, None]
                for mid in key[1:]:
                    _CALL_BATCH.put(mid, marker, cost=240)
        result = read()
        stamp = time.monotonic()
        _MEM.put(key, (stamp, result))
        if key[0] == "games":
            marker[2] = stamp
        return result

    hit = get()
    if hit is not None:
        return hit
    return hltv.single_flight(("player_research",) + key, load, get, wait=1)


def call_game(mid):
    """Cache only. Do not revive an older, overlapping team batch."""
    ref = _CALL_BATCH.get(mid)
    if ref and ref[2] is not None and 0 <= time.monotonic() - ref[2] < TTL:
        batch = _MEM.get(ref[1])
        if batch and batch[0] == ref[2] and isinstance(batch[1], dict):
            game = batch[1].get(mid)
            if isinstance(game, dict) and game.get("_completed") is True:
                return ref[0], game
    return None, None


def _available(end):
    # Leave the last three connections to card and board readers. Check before
    # each optional stage and stop scheduling new work after the time budget.
    pool = hltv._CONNS.stats()
    if time.monotonic() < end and pool["max"] - pool["open"] + pool["idle"] > 3:
        return True
    _EARLY.short = True                       # this thread's answer left a stage out: card_ready makes it again
    return False


def _archive(ids):
    ids = tuple(sorted(set(ids)))[:60]
    if not ids:
        return {}
    return _cached(("games",) + ids, TTL, lambda: source._run(lambda cur: _read(cur, ids))) or {}


def _recent(team, before, omit):
    if not team:
        return []
    return [mid for mid, d in source._team_series(team) if mid != omit and day(d)
            and 0 <= (before - day(d)).days <= DAYS][:TEAM_GAMES]


def _load(rec, today):
    """Share the team pair across the board. A stand-in can have other games on other teams."""
    p, event = rec["player"], rec["event"]
    eid = re.fullmatch(r"hltv:([1-9][0-9]{0,8})", str(event.get("id") or ""))
    pid = str(p.get("id") or "")
    if not eid or not re.fullmatch(r"[1-9][0-9]{0,8}", pid) or not p.get("name"):
        return {}, (), ()
    skip = int(eid[1])
    pid = int(pid)
    if not SLOTS.acquire(timeout=.12):
        _EARLY.short = True
        return {}, (), ()
    try:
        end = time.monotonic() + 4
        if not _available(end):
            return {}, (), ()
        tids = tuple(source.resolve_team(p.get(k)) if p.get(k) else None for k in ("team", "opponent"))
        if tids[0] == tids[1]:
            tids = (None, None)
        team = _recent(tids[0], today, skip) if _available(end) else []
        opponent = _recent(tids[1], today, skip) if _available(end) else []
        games = _archive(team + opponent) if _available(end) else {}
        if not _available(end):
            return games, tids, (team, opponent, [])
        ids = [mid for mid, _, d in source._player_series([pid], days=365).get(pid, ())
               if mid != skip and day(d) and 0 <= (today - day(d)).days <= 365][:PLAYER_GAMES]
        extra = [mid for mid in ids if mid not in games]
        if extra and _available(end):
            games = {**games, **_archive(extra)}
        return games, tids, (team, opponent, ids)
    finally:
        SLOTS.release()


def _wld(a, b):
    return "W" if a > b else "L" if a < b else "D"


def _athlete(game, pid, n, stat):
    """Require every selected map, never the first two as a substitute for three."""
    chosen = game["maps"][:n]
    if len(chosen) != n or not all(pid in m["players"] for m in chosen):
        return None
    parts = [m["players"][pid] for m in chosen]
    tid = parts[0]["team"]
    if any(p["team"] != tid or not num(p.get(stat)) for p in parts):
        return None
    i = game["teams"].index(tid)
    details, rosters = [], []
    for m, p in zip(chosen, parts):
        score, against = m["score"][i], m["score"][1-i]
        d = compact(n=m["n"], name=m["name"], score=score, against=against, rounds=score + against, won=score > against,
                    **{k: p.get(k) for k in METRICS})
        details.append(d)
        own = {key: v for key, v in m["players"].items() if v["team"] == tid}
        other = [v for v in m["players"].values() if v["team"] != tid]
        rosters.append({"kills": p["kills"], "roster": own})
        if len(other) == 5:
            d["opponent_kills"] = total(other, "kills")
    rounds = total(details, "rounds")
    stats = compact(**{k: total(details, k) for k in METRICS + ("opponent_kills",)})
    stats.update(compact(kpr=ratio(stats["kills"], rounds), kd=ratio(stats["kills"], stats["deaths"]),
                         hs_pct=ratio(stats.get("hs"), stats["kills"], 100)))
    for k in ("adr", "rating", "kast"):
        if all(num(p.get(k)) for p in parts):
            stats[k] = ratio(sum(p[k] * d["rounds"] for p, d in zip(parts, details)), rounds)
    score, against = game["score"][i], game["score"][1-i]
    rank = game["ranks"][1-i]
    row = compact(date=game["date"], opponent=text(game["names"][1-i]), team=text(game["names"][i]),
                  best_of=game["best_of"], event=game.get("event"), lan=game.get("lan") if type(game.get("lan")) is bool else None,
                  opponent_rank=rank if count(rank) and rank else None, maps_played=n, maps_won=sum(m["won"] for m in details),
                  result=_wld(score, against), rounds=rounds, high_round=any(m["rounds"] >= 24 for m in details),
                  blowout=any(abs(m["score"] - m["against"]) >= 8 for m in details),
                  map_details=details, maps=[d["name"] for d in details], values=[p[stat] for p in parts],
                  stats=stats, value=stats[stat])
    roster = roster_stats(row, rosters, pid)
    if "team_kills" in stats and "opponent_kills" in stats:
        stats["kill_spread"] = stats["team_kills"] - stats["opponent_kills"]
    return row, roster


def _market_rows(db, ids):
    """Only the auto-published board. The indexed match key is mandatory: never scan a member pick log.

    Extract just the market input. The grade's blended p_win is not a historical price. The bounded read
    refuses a missing index, uninitialized schema, lock wait, malformed data or oversized batch.
    """
    if not db or not ids:
        return []
    sql = """
        SELECT match_slug, team, opponent, match_start, logged_at,
               CASE WHEN json_valid(factors) AND market IN ('HARD','SOFT')
                    THEN json_extract(factors,'$.p_team_market') END,
               player_id, player, prop, scope, book, line_type, line, actual,
               CASE WHEN json_valid(factors) AND market='SOFT' AND status='settled' THEN
                    json_extract(factors,'$.detail.market_effect.selected')='thunderpick'
                    AND json_extract(factors,'$.odds_policy')='odds-source-3|tp-first-2'
                    AND json_extract(factors,'$.market_quality')=market
                    AND json_extract(factors,'$.detail.market_effect.market_quality')=market
                    AND json_type(factors,'$.p_team_market')='real'
                    AND json_extract(factors,'$.shadow.veto.match_id')='hltv:' || substr(match_slug,6)
               END
        FROM picks INDEXED BY picks_match
        WHERE match_slug IN ({}) AND test IN (0,2) AND on_board=1 AND status IN ('settled','push')
        LIMIT 3501
    """.format(",".join("?" for _ in ids))
    try:
        with closing(sqlite_ro.ro_connect(db, timeout=.1)) as con:
            deadline = time.monotonic() + .25
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            rows = con.execute(sql, [f"hltv-{mid}" for mid in ids]).fetchall()
            return rows if len(rows) <= 3500 else []
    except (OSError, sqlite3.Error):
        return []


def _moneyline_rows(db, ids):
    """One indexed pregame observation per match and documented market policy.

    ml_forecasts also includes fitted candidate probabilities. Never publish one
    of those as a price. Read only the two market-input versions and columns.
    """
    if not db or not ids or len(ids) > PLAYER_GAMES + 2 * TEAM_GAMES:
        return []
    # A baseline row without a quote can still move kickoff earlier. Look up
    # that match's cutoff once, never once per candidate quote or across the log.
    cutoff_sql = """SELECT min(julianday(start))
        FROM ml_forecasts INDEXED BY sqlite_autoindex_ml_forecasts_1
        WHERE match_id=? AND model_version='ml-baseline-1'"""
    sql = """SELECT team_a,team_b,start,logged_ts,prob_a
        FROM ml_forecasts INDEXED BY sqlite_autoindex_ml_forecasts_1
        WHERE match_id=? AND model_version=? AND available=1 AND prob_a>0 AND prob_a<1
          AND platform IN ('polymarket','kalshi','thunderpick')
          AND julianday(logged_ts)<julianday(start)
          AND (?3 IS NULL OR julianday(logged_ts) < ?3)
        ORDER BY logged_ts DESC LIMIT 1"""
    try:
        with closing(sqlite_ro.ro_connect(db, timeout=.05)) as con:
            deadline = time.monotonic() + .2
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            con.execute("BEGIN")
            out = []
            for mid in ids:
                if time.monotonic() > deadline:
                    return []
                key = f"hltv:{mid}"
                cutoff = con.execute(cutoff_sql, (key,)).fetchone()[0]
                for model in ("ml-baseline-1", "ml-sides-2"):
                    if time.monotonic() > deadline:
                        return []
                    row = con.execute(sql, (key, model, cutoff)).fetchone()
                    if row:
                        out.append((mid, model, *row))
            return out if time.monotonic() <= deadline else []
    except (sqlite3.Error, OSError):
        return []


def _moneyline(games, ids):
    import moneyline
    db = moneyline.db_path()
    rows = _cached(("odds", str(db)) + ids, 600, lambda: _moneyline_rows(db, ids)) or ()
    chosen = {}
    for mid, policy, team, opp, start, logged, prob in rows:
        g = games.get(mid)
        kickoff, when = ts(start), ts(logged)
        if (not g or g.get("best_of") == 2 or not when or not kickoff or not num(prob) or not 0 < prob < 1
                or not timedelta(0) < kickoff - when <= timedelta(days=7)
                or abs((kickoff.date() - day(g["date"])).days) > 1):
            continue
        sides = [i for i in (0, 1) if hltv.same_team(team, g["names"][i])
                 and hltv.same_team(opp, g["names"][1-i])]
        if len(sides) != 1:
            continue
        # The same refresh can publish both policies. Respect the documented
        # primary-book policy when timestamps match, never compare by price.
        stamp = (when, policy == "ml-sides-2")
        if mid not in chosen or stamp > chosen[mid][0]:
            chosen[mid] = stamp, sides[0], prob
    prices = {}
    for mid, (_, a, p) in chosen.items():
        for i, tid in enumerate(games[mid]["teams"]):
            prices[mid, tid] = round(100 * (p if i == a else 1 - p), 3)
    return prices


def _kept_prices(games, primary):
    """Reuse the same pregame market as the matchup tab without a second source read."""
    try:
        import research_cs2 as R
    except ImportError:
        return  # The optional research package is independent of the base card.
    kept = R.cache.peek(("r1220-prices",)) or {}
    for mid, g in games.items():
        quote = kept.get(mid)
        if not quote or g.get("best_of") == 2 or any((mid, tid) in primary for tid in g["teams"]):
            continue
        # Match both sides. A coincidentally equal team name is insufficient.
        if not any(R._same_team(g["names"][0], quote[j]) and R._same_team(g["names"][1], quote[1-j])
                   for j in (0, 1)):
            continue
        a, b = (R.team_price(quote, t) for t in g["names"])
        if num(a) and num(b) and 0 < a < 1 and 0 < b < 1 and abs(a + b - 1) < .00001:
            primary[mid, g["teams"][0]] = round(100 * a, 3)
            primary[mid, g["teams"][1]] = round(100 * b, 3)


def _markets(srv, games, peer_ids=()):
    ids = tuple(sorted(games))
    db = getattr(getattr(srv, "picklog", None), "DB", None)
    if not ids:
        return {}, {}
    primary = _moneyline(games, ids)
    _kept_prices(games, primary)
    if not db:
        return primary, {}
    # Distinct prices with the same timestamp are ambiguous. Never choose one by query order.
    prices, lines, two_way = {}, {}, defaultdict(set)
    rows = _cached(("board", str(db)) + ids, 300, lambda: _market_rows(db, ids)) or ()
    # A player's full year plus two teams can exceed the all-or-nothing archive
    # limit. Rescue the visible opponent games as a separate, complete batch.
    if not rows and peer_ids:
        recent = tuple(dict.fromkeys(i for i in peer_ids if i in games))[:8]
        if recent and len(recent) < len(ids):
            rows = _cached(("peers", str(db)) + recent, 300, lambda: _market_rows(db, recent)) or ()
    for slug, team, opp, start, logged, chance, pid, name, stat, scope, book, kind, line, actual, *proof in rows:
        when, kickoff = ts(logged), ts(start)
        if not when or not kickoff or not timedelta(0) < kickoff - when <= timedelta(days=7):
            continue
        game = games.get(int(slug[5:]))
        if not game or abs((kickoff.date() - day(game["date"])).days) > 1:
            continue
        pos = [j for j in (0, 1) if hltv.same_team(team, game["names"][j]) and hltv.same_team(opp, game["names"][1-j])]
        if len(pos) != 1:
            continue
        tid = game["teams"][pos[0]]
        if num(chance) and 0 < chance < 1:
            pair = (game["mid"], tid)
            if pair not in prices or when > prices[pair][0]:
                prices[pair] = (when, set())
            if when == prices[pair][0]:
                prices[pair][1].add(round(chance * 100, 3))
            # Only the verified Thunderpick policy stores complementary, margin-adjusted
            # series probabilities. The veto reference verifies the fixture, never a price.
            verified = (proof == [1] and slug == f"hltv-{game['mid']}" and game.get("best_of") in (1, 3, 5)
                        and kickoff.date() == day(game["date"]) and game["teams"][0] != game["teams"][1]
                        and text(team).casefold() == text(game["names"][pos[0]]).casefold()
                        and text(opp).casefold() == text(game["names"][1-pos[0]]).casefold())
            two_way[pair].add((kickoff, chance) if verified else None)
        n = {"1": 1, "12": 2, "123": 3}.get(str(scope))
        if (pid and name and n and len(game["maps"]) >= n and stat in ("hs", "kills")
                and num(line) and line > 0 and num(actual) and kind in (None, "", "standard")
                and all(m["players"].get(pid, {}).get("team") == tid
                        and hltv._norm(m["players"][pid]["name"]) in hltv.player_nicks(name) for m in game["maps"][:n])):
            key = (game["mid"], pid, stat, str(scope), book, actual)
            if key not in lines or when > lines[key][0]:
                lines[key] = (when, set())
            if when == lines[key][0]:
                lines[key][1].add(line)
    fallback = {k: next(iter(v)) for k, (_, v) in prices.items() if len(v) == 1}
    for (mid, tid), receipts in two_way.items():
        # No mixing providers, shifted starts or conflicting saved prices. A direct
        # observation (including an ambiguous one) always blocks this fallback.
        if len(receipts) != 1 or None in receipts or (mid, tid) in primary:
            continue
        teams = games[mid]["teams"]
        other = (mid, teams[1 - teams.index(tid)])
        if other not in prices and other not in primary:
            _, chance = next(iter(receipts))
            fallback[other] = round(100 * (1 - chance), 3)
    fallback.update(primary)
    return fallback, {k: next(iter(v)) for k, (_, v) in lines.items() if len(v) == 1}


def _team(games, mid_list, tid, name, now, ranking):
    """One played-map denominator and a separate complete map-pool veto denominator."""
    out, by_map = [], defaultdict(Counter)
    for mid in mid_list:
        g = games.get(mid)
        if not g or tid not in g["teams"]:
            continue
        idx = g["teams"].index(tid)
        a, b = g["score"][idx], g["score"][1 - idx]
        maps = []
        for m in g["maps"]:
            s, opp = m["score"][idx], m["score"][1-idx]
            maps.append({"name": m["name"], "score": s, "against": opp})
            by_map[m["name"]].update(played=1, wins=int(s > opp))
        lineups = [{pid: v["name"] for pid, v in m["players"].items() if v["team"] == tid} for m in g["maps"]]
        roster = list(lineups[0].values()) if all(side == lineups[0] for side in lineups) else []
        out.append(compact(date=g["date"], opponent=text(g["names"][1-idx]), score=a, against=b, result=_wld(a, b),
                           maps=maps, event=g["event"], best_of=g.get("best_of"),
                           lan=g["lan"] if type(g.get("lan")) is bool else None,
                           roster=sorted(roster) if all(roster) and len(set(roster)) == len(roster) == 5 else None))
        veto = g["veto"]
        if (len(veto) != 7 or [v[0] for v in veto] != list(range(1, 8)) or len({v[3] for v in veto}) != 7
                or any(v[2] not in ("picked", "removed", "leftover") or (v[2] != "leftover" and v[1] not in g["teams"]) for v in veto)
                or not {m["name"] for m in g["maps"]} <= {v[3] for v in veto if v[2] != "removed"}):
            continue
        for _, voted_by, action, map_name in veto:
            by_map[map_name].update(vetoes=1, picked=int(voted_by == tid and action == "picked"),
                                    banned=int(voted_by == tid and action == "removed"))
    rates = []
    for m, counts in sorted(by_map.items(), key=lambda pair: (-pair[1]["played"], pair[0])):
        played, won, vetoes = counts["played"], counts["wins"], counts["vetoes"]
        row = compact(team=name, name=m, played=played, wins=won, win_pct=ratio(won, played, 100))
        if vetoes:
            row.update(vetoes=vetoes, picked=counts["picked"], banned=counts["banned"],
                       pick_pct=ratio(counts["picked"], vetoes, 100), ban_pct=ratio(counts["banned"], vetoes, 100))
        rates.append(row)
    rank, prev = ranking.get("rank"), ranking.get("rank_4w_ago")
    form = compact(team=name, games=out[:10], days_since=(now.date() - day(out[0]["date"])).days if out else None,
                   rank=rank if count(rank) and rank else None, previous_rank=prev if count(prev) and prev else None)
    return (form if out else None), rates


def _versus(games, mids, rec, opponent, prices, lines):
    """Recent opposing players over this exact period. Avoid a league rank from just one team's schedule."""
    player, market = rec["player"], rec["market"]
    stat, n = market["stat"], SCOPES[market["period"]]
    pid, book = int(player["id"]), rec["offer"]["platform"]
    observations, matches, similar = defaultdict(list), defaultdict(set), []
    scope = "123"[:n]
    for mid in mids:
        g = games.get(mid)
        if not g or opponent not in g["teams"] or len(g["maps"]) < n:
            continue
        side = 1 - g["teams"].index(opponent)
        tid = g["teams"][side]
        players = [{p for p, v in m["players"].items() if v["team"] == tid} for m in g["maps"][:n]]
        if not all(len(group) == 5 and group == players[0] for group in players):
            continue
        for key in METRICS:
            totals = {p: total([m["players"][p] for m in g["maps"][:n]], key) for p in sorted(players[0])}
            if all(num(v) for v in totals.values()):
                observations[key].extend(totals.values())
                matches[key].add(mid)
            if key != stat:
                continue
            for p, value in totals.items():
                if not num(value) or p == pid or len(similar) >= 20:
                    continue
                similar.append(compact(name=g["maps"][0]["players"][p]["name"], team=text(g["names"][side]),
                                       date=g["date"], maps=[m["name"] for m in g["maps"][:n]], value=value,
                                       line=lines.get((mid, p, stat, scope, book, value)),
                                       win_pct=prices.get((mid, tid)), result=_wld(g["score"][side], g["score"][1-side])))
    defense = [{"team": text(player["opponent"]), "stat": k, "per_player": round(sum(v) / len(v), 2),
                "players": len(v), "games": len(matches[k])} for k, v in observations.items() if v]
    return defense, similar


def _year(srv, rec):
    """The same exact-key cached year as /line, without triggering a read on a miss."""
    import workspace_api as api
    p, market = rec["player"], rec["market"]
    scope = "123"[:SCOPES[market["period"]]]
    key = ("ws_hist", api._norm(p.get("name")), api._norm(p.get("team")), market.get("stat"), scope)
    year = peek(srv, key) or {}
    return [row for g in (year.get("ser") or [])[:PLAYER_GAMES] if (row := _card_row(g, "cs2"))]


def enrich(srv, rec, doc, result, now):
    stat = rec["market"].get("stat")
    n = SCOPES.get(rec["market"].get("period"))
    if stat not in ("kills", "hs") or not n:
        return
    history = _year(srv, rec)
    if history:
        result["series"] = history
    event, player = rec["event"], rec["player"]
    start = ts(event.get("start_utc"))
    today = min(start, now).date() if start else now.date()
    games, teams, lists = _load(rec, today)
    if not games:
        return
    pid = int(player["id"])
    prices, lines = _markets(srv, games, lists[1])
    series, roster = [], []
    # Historical names must also agree with the known HLTV player. Never resolve a nick from the request.
    nicks = hltv.player_nicks(player.get("name"))
    for mid in lists[2]:
        g = games.get(mid)
        if (not g or g["mid"] != mid or event.get("id") == f"hltv:{mid}"
                or any(hltv._norm(m["players"].get(pid, {}).get("name")) not in nicks for m in g["maps"][:n])):
            continue
        answer = _athlete(g, pid, n, stat)
        if not answer:
            continue
        row, peers = answer
        if verified := _series_id("cs2", mid):
            row["series_id"] = verified
        tid = g["maps"][0]["players"][pid]["team"]
        if (mid, tid) in prices:
            row["win_pct"] = prices[mid, tid]
        if peers and tid == teams[0]:
            roster.append((peers, n))
        series.append(row)
    if series:
        result["series"] = series
        if members := teammates(roster):
            result["teammates"] = members
    ranks = (doc.get("cs2_card") or {}).get("context") or {}
    form, maps = [], []
    for i, side in enumerate(("team", "opponent")):
        if not teams[i]:
            continue
        summary, rates = _team(games, lists[i], teams[i], text(player[side]), now, ranks.get(("ranking", "opp_ranking")[i]) or {})
        if summary:
            form.append(summary)
        maps.extend(rates)
    defense, similar = _versus(games, lists[1], rec, teams[1], prices, lines)
    result["matchup"] = compact(form=form, maps=maps, defense=defense, similar=similar)
