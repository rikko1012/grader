"""Collecting game data into the game store - backfill of whole seasons, and the scheduled tick that keeps it current.

    python sports_scout.py games-backfill nba --season 2026        # 2025-26 (ESPN names an NBA season by its end year)
    python sports_scout.py games-backfill nfl --season 2025
    python sports_scout.py games-tick --leagues nba,nfl             # one scheduled pass (the worker runs it each minute)
    python sports_scout.py games-status

A tick does only what is due (times in sports_game_settings):
  finals     NOT polled here: the canonical settlement (sports/worker.py settle_league) reads each final box score once
             and hands the same body to ingest_body (box score + play-by-play + derived)
  context    pre-game, for games within 36 h every 30 min and within 7 days every 6 h: ESPN pickcenter / predictor /
             injuries from the game summary, and the ESPN-supplied DraftKings prop lines -> snapshots / prop history
  kalshi     every 15 min: Kalshi game ladders (winner, spread, total, team total, 1H, overtime, NFL TDs / sacks /
             turnovers) -> market history, matched to ESPN games
  injuries   every 30 min: ESPN's league injury report -> snapshot, through the canonical worker's cached read
  weather    with the NFL context: the NWS kickoff forecast for outdoor US venues -> snapshot
  power      daily: ESPN BPI / FPI team ratings -> snapshot
  rosters    daily: every team roster (the canonical worker's cached roster reads) -> athlete id, name, position, team (ESPN-supplied props name athletes by id only)
One tick at a time (an expiring lease in sports_game_settings). Polite pacing per host is net.py's.
"""
import json
import os
import re
import socket
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import config, espn, net
from .. import worker as canonical
from . import derive, espn_game, espn_props, kalshi_lines, store, weather
from .store import dt, iso

HOLDER = f"{socket.gethostname()}:{os.getpid()}"
LEASE_TTL_S = 20 * 60
EVERY_MIN = {"kalshi": 15, "injuries": 30, "rosters": 24 * 60, "power": 24 * 60}
CONTEXT_NEAR_H, CONTEXT_NEAR_MIN, CONTEXT_FAR_H, CONTEXT_FAR_MIN = 36, 30, 7 * 24, 6 * 60
STOP_AFTER_UNPLAYED = 20
LEAGUES = ("nba", "nfl")


def _now():
    return datetime.now(timezone.utc)


def take_lease(db, now, ttl_s=LEASE_TTL_S):
    cur = db.execute("INSERT INTO sports_game_settings (key, value, updated_at) VALUES ('lease', ?, ?) ON CONFLICT "
                     "(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at WHERE "
                     "sports_game_settings.updated_at < ? OR sports_game_settings.value = ?",
                     (HOLDER, iso(now + timedelta(seconds=ttl_s)), iso(now), HOLDER))
    db.commit()
    return cur.rowcount == 1


def release_lease(db):
    db.execute("DELETE FROM sports_game_settings WHERE key = 'lease' AND value = ?", (HOLDER,))
    db.commit()


def _due(db, key, every_min, now):
    last = store.setting(db, f"at:{key}")
    return not last or dt(last) <= now - timedelta(minutes=every_min)


def _mark(db, key, now):
    store.set_setting(db, f"at:{key}", iso(now), now=now)


def _venue(db, lg, venue_id):
    """indoor / grass for a venue, read once (ESPN core API) and kept in settings."""
    if not venue_id:
        return None
    key = f"venue:{lg['key']}:{venue_id}"
    hit = store.setting(db, key)
    if hit:
        return json.loads(hit)
    try:
        v = espn_game.venue_raw(lg, venue_id)
        info = {"indoor": v.get("indoor"), "grass": v.get("grass"), "name": v.get("fullName")}
    except (net.HttpError, ValueError):
        # a failed read (429 hold, 5xx, timeout, non-JSON answer) is transient: never cached, read again next time
        return {"indoor": None}
    store.set_setting(db, key, json.dumps(info))
    return info


def ingest_game(db, lg, event_id, now=None, final_only=True):
    """Fetch and store one game -> "stored" | "not final" | error text (backfill / manual). Football also reads the
    core plays (roles). The scheduled path does not call this: settlement hands its own body to ingest_body."""
    now = now or _now()
    try:
        body = espn_game.summary_raw(lg, event_id)
    except net.HttpError as e:
        fid = store.start_fetch(db, "game", lg["key"], event_id, now=now)
        store.finish_fetch(db, fid, False, http_status=e.status, error=str(e), now=now)
        return str(e)
    comp = ((body.get("header") or {}).get("competitions") or [{}])[0]
    if final_only and not bool(((comp.get("status") or {}).get("type") or {}).get("completed")):
        fid = store.start_fetch(db, "game", lg["key"], event_id, now=now)
        store.finish_fetch(db, fid, True, 0, now=now)
        return "not final"
    return ingest_body(db, lg, event_id, body, now)


def ingest_body(db, lg, event_id, body, now=None):
    """Store one game from an ESPN summary body already fetched (by settlement or ingest_game) -> "stored" | error."""
    now = now or _now()
    fid = store.start_fetch(db, "game", lg["key"], event_id, now=now)
    try:
        core = espn_game.core_plays_raw(lg, event_id) if lg["family"] == "football" else None
        venue_id = ((body.get("gameInfo") or {}).get("venue") or {}).get("id")
        g = espn_game.parse(body, lg["key"], lg["family"], core_plays=core, venue=_venue(db, lg, venue_id),
                            now_iso=iso(now))
        store.save_game(db, g)
        derive_game(db, lg, g["game"], g["plays"], g["players"])
        store.save_athletes(db, lg["key"], [{"athlete_id": p["athlete_id"], "player": p["player"],
                                             "position": p["position"], "team_id": None} for p in g["players"]],
                            now=now)
        if g["context"].get("injuries"):
            store.save_snapshot(db, lg["key"], event_id, "injuries", "espn", g["context"]["injuries"], now=now)
        if g["context"].get("pickcenter"):
            store.save_snapshot(db, lg["key"], event_id, "pickcenter", "espn", g["context"]["pickcenter"], now=now)
        store.finish_fetch(db, fid, True, len(g["plays"]) + len(g["players"]), now=now)
        return "stored"
    except net.HttpError as e:
        store.finish_fetch(db, fid, False, http_status=e.status, error=str(e), now=now)
        return str(e)
    except Exception as e:                                  # a malformed game never stops a backfill
        store.finish_fetch(db, fid, False, error=f"{type(e).__name__}: {e}", now=now)
        return f"{type(e).__name__}: {e}"


DERIVE_VERSION = "derive-1"


def derive_game(db, lg, game, plays, players, ep=None):
    """Play-by-play-only numbers for one stored game (derive.py) -> sports_game_derived."""
    team_of = {p["athlete_id"]: p["team_id"] for p in players}
    if lg["family"] == "basketball":
        per = derive.basketball_game(plays, players, game["home_id"], game["away_id"],
                                     period_s=600 if lg["key"] == "wnba" else 720)
        teams = {}
    else:
        per, teams = derive.football_game(plays, game["home_id"], game["away_id"], ep or derive.load_ep())
    store.save_derived(db, lg["key"], game["event_id"], {a: (team_of.get(a), st) for a, st in per.items()}, teams,
                       DERIVE_VERSION)


def rederive(db, league, refit_ep=False, train_seasons=None, progress=print):
    """Recompute every stored game's derived rows (after a derive.py change or a new expected-points fit)."""
    import json as _json
    lg = config.league(league)
    ep = None
    if lg["family"] == "football":
        if refit_ep:
            # frozen on EARLIER seasons only: a fit that saw a game cannot value features before that game ended
            train = train_seasons or sorted({r["season"] for r in db.all(
                "SELECT DISTINCT season FROM sports_game_games WHERE league = ?", (lg["key"],))})[:-1]
            if not train:
                raise ValueError("no completed earlier season to train the expected-points table on")
            marks = ",".join("?" * len(train))
            keep = ("league", "event_id", "seq", "period", "type", "text", "down", "distance", "yte", "scoring",
                    "turnover", "offense_id", "defense_id")
            train_games = db.all(f"SELECT event_id FROM sports_game_games WHERE league = ? AND completed = 1 AND "
                                 f"season IN ({marks})", (lg["key"], *train))
            rows = [{k: p[k] for k in keep}
                    for g in train_games
                    for p in store.plays(db, lg["key"], g["event_id"])]
            ep = derive.fit_ep(rows)
            last = db.one(f"SELECT MAX(COALESCE(ended_at, start)) AS t FROM sports_game_games WHERE league = ? AND "
                          f"completed = 1 AND season IN ({marks})", (lg["key"], *train))
            through = last["t"]
            from . import imported
            imp = imported.imports(db, lg["key"])
            late = [imp[str(g["event_id"])] for g in train_games if str(g["event_id"]) in imp]
            if late:                # a handed-off game was held only from its import time: the table is no older
                through = iso(max(late + ([imported.utc(through)] if through else [])))
            ep.update(trained_seasons=list(train), trained_through=through, version="ep-1")
            derive.EP_FILE.write_text(_json.dumps(ep, indent=1, sort_keys=True))
            progress(f"  expected points fitted on {ep['n_plays']} plays from {ep['n_games']} games of seasons "
                     f"{train} (through {through}) -> {derive.EP_FILE}")
        ep = ep or derive.load_ep()
    games = db.all("SELECT * FROM sports_game_games WHERE league = ? AND completed = 1", (lg["key"],))
    for i, g in enumerate(games):
        plays = store.plays(db, lg["key"], g["event_id"])
        players = db.all("SELECT athlete_id, team_id, starter FROM sports_game_players WHERE league = ? AND "
                         "event_id = ?", (lg["key"], g["event_id"]))
        derive_game(db, lg, g, plays, players, ep)
        if (i + 1) % 200 == 0:
            progress(f"    derived {i + 1}/{len(games)}")
    return len(games)


def backfill(db, league, season, types=(2, 3), limit=None, progress=print):
    lg = config.league(league)
    out = {"stored": 0, "skipped_have": 0, "not final": 0, "errors": 0}
    for t in types:
        try:
            ids = espn_game.season_event_ids(lg, season, t)
        except net.HttpError as e:
            progress(f"  {league} {season} type {t}: {e}")
            continue
        progress(f"  {league} {season} type {t}: {len(ids)} games listed")
        unplayed = 0
        for i, ev in enumerate(ids):
            if unplayed >= STOP_AFTER_UNPLAYED:              # ESPN lists a season in date order: the rest is future
                out["not final"] += len(ids) - i
                break
            if limit is not None and out["stored"] >= limit:
                return out
            if store.has_game(db, lg["key"], ev):
                out["skipped_have"] += 1
                continue
            r = ingest_game(db, lg, ev)
            unplayed = unplayed + 1 if r == "not final" else 0
            if r == "stored":
                out["stored"] += 1
            elif r == "not final":
                out["not final"] += 1
            else:
                out["errors"] += 1
                progress(f"    {ev}: {r}")
            if (i + 1) % 50 == 0:
                progress(f"    {i + 1}/{len(ids)} {out}")
    return out


# ----------------------------------------------------------------------------------------------------------- tick

def _games_window(lg, now, back_days, ahead_days):
    # ESPN files evening games under their US schedule date, even after UTC midnight.
    day = now.astimezone(ZoneInfo("America/New_York")).date()
    return espn.scoreboard(lg, day - timedelta(days=back_days), day + timedelta(days=ahead_days))


def _context(db, lg, games, now, clock):
    """Pre-game snapshots and ESPN-supplied prop lines for games due by their distance to the start. Rows are stamped
    with the clock at the moment each game was read (a tick can run for minutes)."""
    ath = store.athletes(db, lg["key"])
    out = {"games": 0, "snapshots": 0, "prop_rows": 0}
    for e in games:
        s = dt(e["start"]) if e.get("start") else None
        if not s or s <= now or e["completed"]:
            continue
        hours = (s - now).total_seconds() / 3600
        every = CONTEXT_NEAR_MIN if hours <= CONTEXT_NEAR_H else (CONTEXT_FAR_MIN if hours <= CONTEXT_FAR_H else None)
        key = f"context:{lg['key']}:{e['id']}"
        if every is None or not _due(db, key, every, now):
            continue
        fid = store.start_fetch(db, "context", lg["key"], e["id"], now=now)
        try:
            body = espn_game.summary_raw(lg, e["id"])
            ctx = espn_game.context(body)
            t = clock()
            for kind, data in ctx.items():
                if kind == "book_game_prices" and (data.get("id") != "espn:" + str(e["id"]) or data.get("league") != lg["key"]):
                    continue
                out["snapshots"] += store.save_snapshot(db, lg["key"], e["id"], kind, "espn", data, now=t)
            rows, info = espn_props.fetch(lg, e["id"], ath)
            out["prop_rows"] += store.save_prop_lines(db, rows, now=clock())
            if lg["family"] == "football":
                out["snapshots"] += _weather(db, lg, e, body, clock)
            store.finish_fetch(db, fid, True, len(rows), now=now)
        except net.HttpError as err:
            store.finish_fetch(db, fid, False, http_status=err.status, error=str(err), now=now)
        except Exception as err:            # one malformed game (non-JSON 200, unparseable prop target) never stalls
            store.finish_fetch(db, fid, False,  # the league's other games or its Kalshi step
                               error=f"{type(err).__name__}: {str(err)[:200]}", now=now)
            out["errors"] = out.get("errors", 0) + 1
        _mark(db, key, now)
        out["games"] += 1
    return out


def _weather(db, lg, e, body, clock):
    """NWS kickoff forecast for an outdoor US game -> snapshot (indoor and foreign venues get none)."""
    v = (body.get("gameInfo") or {}).get("venue") or {}
    info = _venue(db, lg, v.get("id")) or {}
    if info.get("indoor") or weather.covered(v.get("fullName") or info.get("name")):
        return store.save_snapshot(db, lg["key"], e["id"], "weather", "nws", {"indoor": True}, now=clock())
    c = weather.coords(v.get("fullName")) or weather.coords(info.get("name"))
    if not c:
        return False
    cache = json.loads(store.setting(db, "nws_points", "{}"))
    try:
        fc = weather.forecast(c[0], c[1], e["start"], cache)
    except net.HttpError:
        return False
    store.set_setting(db, "nws_points", json.dumps(cache))
    if not fc:
        return False
    return store.save_snapshot(db, lg["key"], e["id"], "weather", "nws", dict(fc, indoor=False, venue=v.get("fullName")),
                               now=clock())


def season_year(lg, now):
    """ESPN's season year for the season in progress (NBA: the year it ends; NFL: the year it starts)."""
    if lg["family"] == "basketball":
        return now.year + 1 if now.month >= 8 else now.year
    return now.year if now.month >= 3 else now.year - 1


def _power(db, lg, now):
    """ESPN BPI (NBA) / FPI (NFL) -> daily snapshot [{team_id, rating, off, def}]."""
    url = f"{espn_game.CORE}/{lg['espn'][0]}/leagues/{lg['espn'][1]}/seasons/{season_year(lg, now)}/powerindex"
    body = net.get_json(url, params={"limit": 100})
    rows = []
    for it in body.get("items") or []:
        st = {}
        for grp in ("stats", "predictives", "efficiencies"):
            for x in it.get(grp) or []:
                st[x.get("name")] = espn_game._num(x.get("value", x.get("displayValue")))
        rows.append({"team_id": espn_game.ref_id(it.get("team")), "rating": st.get("bpi", st.get("fpi")),
                     "off": st.get("bpioffense", st.get("offefficiency")),
                     "def": st.get("bpidefense", st.get("defefficiency")), "updated": it.get("lastUpdated")})
    return store.save_snapshot(db, lg["key"], "league", "powerindex", "espn", rows, now=now)


def _kalshi(db, lg, games, now, clock):
    fid = store.start_fetch(db, "kalshi", lg["key"], now=now)
    try:
        rows, n = kalshi_lines.fetch(lg["key"])
        kalshi_lines.match(rows, lg["key"], games)
        new = store.save_market_lines(db, rows, now=clock())
        store.finish_fetch(db, fid, True, new, now=now)
        return {"markets": len(rows), "matched": sum(1 for r in rows if r["event_id"]), "new_rows": new,
                "requests": n}
    except net.HttpError as err:
        store.finish_fetch(db, fid, False, http_status=err.status, error=str(err), now=now)
        if getattr(err, "winner_ids", ()):
            from .. import kalshi_pace
            if kalshi_pace.player_window():
                league = lg["key"]
                upcoming = [g for g in games if g.get("start") and dt(g["start"]) > now]
                matches = _match_tickers(err.winner_ids, league, upcoming)
                if matches:
                    # Keep a bounded hint for this attempt only. A new full attempt supersedes it,
                    # and any future shared read has to resolve the exact same game again.
                    hints = dict(list(matches.items())[:32])
                    store.set_setting(db, f"kalshi-winners:{league}", json.dumps([iso(now), hints]), now=now)
        return {"error": str(err)}


def _rosters(db, lg, now):
    n = 0
    for t in espn.teams(lg):
        try:                     # the canonical worker's cached roster read (same key / TTL): no second request
            body = canonical._espn_roster(lg, t["id"])
        except net.HttpError:
            continue
        rows = []
        for a in body.get("athletes") or []:
            for x in (a.get("items") or []) if "items" in a else [a]:
                rows.append({"athlete_id": str(x.get("id")), "player": x.get("displayName"),
                             "position": (x.get("position") or {}).get("abbreviation"), "team_id": str(t["id"])})
        store.save_athletes(db, lg["key"], rows, now=now)
        n += len(rows)
    return n


def _injuries(db, lg, now):
    from ..pregame_news import _ath_id          # the archive's id rule (athlete.id, else /id/<n>/ in the links)
    body = canonical._espn_injuries_raw(lg)     # the canonical worker's cached injury read: no second request
    rows = []
    for t in body.get("injuries") or []:
        for i in t.get("injuries") or []:
            a, d = i.get("athlete") or {}, i.get("details") or {}
            # ESPN's league report carries no athlete.id - only the profile link. An entry with no id cannot be joined
            # to a box score, so it is not stored (never the string "None") - same rule as adapters.espn_injuries.
            aid = _ath_id(a)
            if not aid:
                continue
            rows.append({"team_id": str(t.get("id")), "team": t.get("displayName"), "athlete_id": aid,
                         "player": a.get("displayName"), "status": i.get("status"), "date": i.get("date"),
                         "type": d.get("type"), "detail": d.get("detail"), "side": d.get("side"),
                         "return": d.get("returnDate")})
    return store.save_snapshot(db, lg["key"], "league", "injuries", "espn", rows, now=now)


def _match_tickers(tickers, league, games):
    references = [{"ticker": k, "_date": kalshi_lines.event_date(k), "_codes": kalshi_lines.teams_of(k),
                   "team_code": None, "event_id": None} for k in tickers]
    return {r["ticker"]: r["event_id"] for r in kalshi_lines.match(references, league, games) if r["event_id"]}


def _winner_hints(db, league, scheduled, full, now):
    """Identifiers from the last full attempt's completed winners page only."""
    if not full or not now - timedelta(hours=24) <= full <= now:
        return {}
    try:
        stamp, hints = json.loads(store.setting(db, f"kalshi-winners:{league}", "[null,{}]"))
    except (TypeError, ValueError):
        return {}
    if stamp != iso(full) or not isinstance(hints, dict) or len(hints) > 32:
        return {}
    series = kalshi_lines.SERIES.get(league, {})
    soon = {str(g["id"]) for g in scheduled[:8]}
    wanted = {}
    for ticker, eid in hints.items():
        code = ticker.partition("-")[0]
        if (series.get(code) == ("winner", "game") and re.fullmatch(code + r"-[A-Z0-9]{7,64}", ticker)
                and isinstance(eid, str) and eid in soon):
            wanted[ticker] = (code, eid)
    return wanted


def _share_games(db, league, games, now):
    """At most one shared slot between ordinary full game reads. No guessed event identifiers.

    A previous attempt at full game discovery is mandatory. When even the games are starved we only
    share if exact pregame winner anchors can participate in the same poll. Price state is never reused.
    """
    full = dt(store.setting(db, f"at:kalshi:{league}"))
    prior = dt(store.setting(db, f"at:kalshi-share:{league}"))
    if not full or (prior and (full <= prior or now - prior < timedelta(minutes=30))):
        return {}
    wanted = {}
    series = kalshi_lines.SERIES.get(league, {})
    scheduled = sorted((g for g in games if g.get("start") and dt(g["start"]) > now), key=lambda g: g["start"])
    for g in scheduled[:8]:
        eid = str(g["id"])
        rows = db.all(
            "SELECT DISTINCT m.provider_event_id, m.series FROM sports_game_market_lines m "
            "JOIN sports_game_line_state s ON s.key='mkt:kalshi:' || m.provider_market_id AND s.last_id=m.id "
            "WHERE m.league=? AND m.event_id=? AND m.source='kalshi' AND m.late=0 "
            "AND s.last_seen_at>=? AND s.last_seen_at<=? ORDER BY m.series LIMIT 32",
            (league, eid, iso(now - timedelta(hours=24)), iso(now)))
        for r in rows:
            key, code = r["provider_event_id"], r["series"]
            if (code in series and series[code][1] == "game" and isinstance(key, str)
                    and re.fullmatch(code + r"-[A-Z0-9]{7,64}", key)):
                wanted[key] = (code, eid)
    if not any(series[c][0] == "winner" for c, _ in wanted.values()):
        wanted.update(_winner_hints(db, league, scheduled, full, now))
    # Reject outdated or mismatched anchors before they can displace ordinary game discovery.
    matched = _match_tickers(wanted, league, scheduled)
    wanted = {k: v for k, v in wanted.items() if matched.get(k) == v[1]}
    if not any(series[code][0] == "winner" for code, _ in wanted.values()):
        return {}
    # Keep winner and spread anchors first, across upcoming events. Leave room for all ten player series.
    order = {"winner": 0, "margin_over": 1, "total_over": 2}
    return dict(sorted(wanted.items(), key=lambda pair: order.get(series[pair[1][0]][0], 3))[:10])


def _spare_winners(db, league, games, now, anchors, slots):
    """Recheck the latest hints against the schedule without displacing any planned anchor or player."""
    series = kalshi_lines.SERIES[league]
    covered = {eid for code, eid in anchors.values() if series.get(code) == ("winner", "game")}
    if slots <= 0 or not covered:
        return {}, None
    full = dt(store.setting(db, f"at:kalshi:{league}"))
    scheduled = sorted((g for g in games if g.get("start") and dt(g["start"]) > now), key=lambda g: g["start"])
    hints = _winner_hints(db, league, scheduled, full, now)
    if not hints:
        return {}, None
    matched = _match_tickers(hints, league, scheduled)
    extra = {}
    for game in scheduled[:8]:
        eid = str(game["id"])
        if eid in covered or sum(str(g["id"]) == eid for g in scheduled) != 1:
            continue
        keys = [k for k, (_, ref) in hints.items() if k not in anchors and ref == eid == matched.get(k)]
        if len(keys) == 1:
            extra[keys[0]] = hints[keys[0]]
            if len(extra) == slots:
                break
    return extra, full


def _winner_pair(event, league, upcoming, code, eid):
    """A newly discovered fixture needs two active, priced sides with the same exact identity."""
    if len(event["markets"]) != 2 or event["event_ticker"] not in kalshi_lines._winner_ids([event], code):
        return []
    pair = kalshi_lines.match(kalshi_lines.parse([event], league), league, upcoming)
    if (len(pair) != 2 or len({r["team_id"] for r in pair}) != 2
            or not all(r["event_id"] == eid and r["team_id"] and r["bid"] is not None and r["ask"] is not None
                       and 0 <= r["bid"] <= r["ask"] <= 1 and r["ask"] > 0 and r["bid"] < 1 for r in pair)):
        return []
    return pair


def _shared_prices(db, lg, games, now, clock, window, anchors):
    from .. import kalshi_window
    key = lg["key"]
    wanted = {ticker: code for ticker, (code, _) in anchors.items()}
    wanted.update(list(window["wanted"].items())[:20 - len(wanted)])
    # Only an already scheduled mixed read may use empty slots.
    # Keep both the ten-game and twenty-total limits and every original ID.
    slots = min(10 - len(anchors), 20 - len(wanted))
    extra = {}
    if slots > 0 and anchors:
        dispatch = clock()
        if dispatch >= now:
            extra, full = _spare_winners(db, key, games, dispatch, anchors, slots)
            wanted.update({ticker: code for ticker, (code, _) in extra.items()})
    fid = store.start_fetch(db, "kalshi-window", key, now=now)
    try:
        read = kalshi_window.player_batch(wanted, game_tickers={**anchors, **extra})
        at = dt(read["received"])
        upcoming = [g for g in games if g.get("start") and dt(g["start"]) > at]
        events = [ev for series, entries in read["events"].items() if series in kalshi_lines.SERIES[key]
                  for ev in entries]
        rows = kalshi_lines.match(kalshi_lines.parse([e for e in events if e["event_ticker"] in anchors], key),
                                  key, upcoming)
        rows = [r for r in rows if r["event_id"] and r["event_id"] == anchors[r["provider_event_id"]][1]]
        primary = len(rows)
        # Revalidate the new winners independently. A malformed or locked
        # fixture must not change the original game's team-code matching.
        if extra and dispatch.replace(microsecond=0) <= at <= full + timedelta(hours=24):
            for event in events:
                ticker = event["event_ticker"]
                if ticker in extra:
                    rows.extend(_winner_pair(event, key, upcoming, *extra[ticker]))
        # Partial game and player observations have separate stores, completed reads and provenance.
        new = store.save_market_lines(db, rows, now=at) if rows else 0
        window["read"] = read
        store.finish_fetch(db, fid, bool(rows), new, error=None if rows else "no matched game quotes", now=at)
        result = {"matched": len(rows), "new_rows": new, "requests": 1, "partial": True}
        if extra:
            result["recovered_winner_rows"] = len(rows) - primary
        return result
    except (net.HttpError, ValueError) as err:
        store.finish_fetch(db, fid, False, http_status=getattr(err, "status", None),
                           error=net.error_label(err), now=clock())
        return {"error": net.error_label(err), "partial": True, "requests": int(not getattr(err, "held", False))}


def tick(db, leagues=LEAGUES, now=None, clock=None, *, player_window=None):
    """One scheduled pass -> summary. {"busy": True} when another tick holds the lease. `now` decides what is due;
    `clock` stamps observations (default: the real clock; tests pass a fixed one)."""
    clock = clock or ((lambda: now) if now else _now)
    now = now or _now()
    if not take_lease(db, now):
        return {"busy": True}
    out = {"at": iso(now)}
    for r in db.all("SELECT key, value FROM sports_game_settings WHERE key LIKE ?", ("hold:%",)):   # PG-safe (#39)
        t = dt(r["value"])                                 # a source's Retry-After from an earlier tick / process
        if t and t > now:
            net.hold(r["key"][len("hold:"):], t.timestamp())
    try:
        for key in leagues:
            lg = config.league(key)
            info = out.setdefault(key, {})
            try:
                if _due(db, f"rosters:{key}", EVERY_MIN["rosters"], now):
                    info["roster_athletes"] = _rosters(db, lg, now)
                    _mark(db, f"rosters:{key}", now)
                if _due(db, f"power:{key}", EVERY_MIN["power"], now):
                    info["powerindex_snapshot"] = bool(_power(db, lg, now))
                    _mark(db, f"power:{key}", now)
                if _due(db, f"injuries:{key}", EVERY_MIN["injuries"], now):
                    info["injury_snapshot"] = bool(_injuries(db, lg, now))
                    _mark(db, f"injuries:{key}", now)
                games = _games_window(lg, now, 0, 8)
                info["context"] = _context(db, lg, games, now, clock)
                if (_due(db, f"kalshi:{key}", EVERY_MIN["kalshi"], now)
                        and _due(db, f"kalshi-share:{key}", EVERY_MIN["kalshi"], now)):
                    # Decide whether this scheduled read can include players only
                    # after context work. The transport still enforces every hold.
                    window = player_window() if callable(player_window) else player_window
                    anchors = _share_games(db, key, games, now) if window else {}
                    if anchors:
                        info["kalshi"] = _shared_prices(db, lg, games, now, clock, window, anchors)
                        # This is a budget timestamp, not a game success or full discovery marker.
                        _mark(db, f"kalshi-share:{key}", now)
                    else:
                        info["kalshi"] = _kalshi(db, lg, games, now, clock)
                        _mark(db, f"kalshi:{key}", now)
            except Exception as e:                       # one league's failure never stops the other
                info["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            take_lease(db, now)
    finally:
        for host, until in net.holds().items():
            store.set_setting(db, f"hold:{host}", datetime.fromtimestamp(until, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"), now=now)
        release_lease(db)
    return out


def status(db):
    """Counts per league and the last fetch per kind."""
    out = {}
    for r in db.all("SELECT league, COUNT(*) AS games, MIN(start) AS first, MAX(start) AS last, SUM(n_plays) AS plays "
                    "FROM sports_game_games GROUP BY league"):
        out[r["league"]] = dict(r)
    for tbl, col in (("sports_game_players", "players"), ("sports_game_snapshots", "snapshots"),
                     ("sports_game_market_lines", "kalshi_rows"), ("sports_game_prop_lines", "espn_dk_prop_rows"),
                     ("sports_game_athletes", "athletes")):
        for r in db.all(f"SELECT league, COUNT(*) AS n FROM {tbl} GROUP BY league"):
            out.setdefault(r["league"], {})[col] = r["n"]
    out["last_fetches"] = db.all("SELECT kind, MAX(finished_at) AS last, SUM(1 - ok) AS failed, COUNT(*) AS n FROM "
                                 "sports_game_fetches GROUP BY kind")
    return out
