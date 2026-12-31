"""Supplemental member-card research. The resolved line, never a name supplied by a caller, is the authority.

Keep /line, the forecast, its sample and its grade untouched. Every result uses its actual market period.
Rows carry *observed* values and context only. No zero for missing data, extrapolated seasons, or use of a
player prop probability as team odds. Optional sources can fail without suppressing the approved card history.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import math
import re
import time

from game_day import game_day

MAX_SERIES = 82
SOURCES = {"cs2": "HLTV", "dota": "DLTV", "lol": "League match records", "nba": "NBA game logs",
           "nfl": "NFL game logs", "tennis": "Tennis match records", "soccer": "Soccer match records"}
# Only known box scores, never raw receipt IDs, member data, model internals or arbitrary numeric fields.
BOX = frozenset("""points rebounds assists threes pra pr pa ra steals blocks stocks turnovers pass_yds pass_att
pass_cmp pass_td pass_int rush_yds rush_att rec rec_yds rush_rec_yds pass_rush_yds targets minutes
shots shots_on_goal shots_on_target saves goals fouls passes tackles clearances crosses touches chances_created
goals_allowed shots_against power_play_points faceoffs_won hits total_bases strikeouts walks runs rbi home_runs
plate_appearances batters_faced games_won games_played sets_played sets_won aces double_faults break_points_won
tie_breakers_played first_serve_pct service_points_won return_points_won possession opponent_possession
kills deaths hs headshots rounds damage vision cs gold last_hits fantasy_points first_kills first_deaths
hill_time first_blood_count blocked_shots penalty_minutes plus_minus pitcher_strikeouts pitcher_outs
earned_runs hits_allowed walks_allowed hits_runs_rbi stolen_bases batter_strikeouts batter_walks
rush_td rec_td rush_rec_td pass_rush_rec_td receptions longest_rush longest_reception longest_completion
field_goals extra_points kicking_points solo_tackles sacks passer_rating sacks_taken yellow_cards red_cards
fouls_suffered attempted_dribbles""".split())
EXPOSURE = frozenset("""minutes min rounds shots_against batters_faced plate_appearances pass_att
rush_att targets rec snaps seconds possessions innings_pitched""".split())
FINAL_STATS = frozenset("""spread margin game_total final_total usage_pct shot_attempts free_throw_attempts
three_attempts fouls wind_mph temperature_f red_zone_targets red_zone_carries offense_snaps pass_air_yds""".split())


def num(value):
    return type(value) in (int, float) and -1e8 < value < 1e8 and math.isfinite(value)


def count(value):
    return num(value) and value >= 0 and int(value) == value


def text(value):
    return " ".join(value.split())[:96] if isinstance(value, str) else ""


def ts(value):
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def compact(**kv):
    return {k: v for k, v in kv.items() if v is not None and v != "" and v != [] and v != {}}


def ratio(a, b, scale=1):
    return round(scale * a / b, 3) if num(a) and num(b) and b > 0 else None


def best_of(value):
    m = re.fullmatch(r"(?:bo)?([12357])", str(value or "").strip(), re.I)
    return int(m[1]) if m else None


def total(rows, key):
    values = [x.get(key) for x in rows]
    return sum(values) if values and all(num(v) for v in values) else None


def identity(record):
    offer, market = record.get("offer") or {}, record.get("market") or {}
    return {"sport": record.get("sport"), "book": offer.get("platform"), "id": offer.get("offer_id"),
            "revision": offer.get("revision"), "stat": market.get("stat"), "period": market.get("period"),
            "player": (record.get("player") or {}).get("key"), "event_id": (record.get("event") or {}).get("id"),
            **({"history_until": record["history_until"]} if "history_until" in record else {})}


def bound(snap, ident):
    """An old line may outlive the board snapshot. Never join a reused book row to its replacement."""
    if not all(ident.values()):
        return None
    key = (ident["book"], ident["id"])
    x = ((snap or {}).get("index") or {}).get(key)
    if not x:
        return None
    r = x.get("rec", x)
    if isinstance(r, (bytes, str)):
        r = json.loads(r)
    mine = identity(r)
    if "history_until" in ident and "history_until" not in mine:
        # The served row gets this end from its own saved form (soccer_form / nfl_period_form); the snapshot keeps it inside the form.
        end = _form_end(r)
        mine = dict(mine, history_until=end) if end else mine
    return x if mine == ident else None


def _form_end(r):
    form = r.get("soccer_form") if r.get("sport") == "soccer" else r.get("nfl_period_form") if r.get("sport") == "nfl" else None
    return form[2] if isinstance(form, (list, tuple)) and len(form) == 4 and type(form[2]) in (int, float) else None


def peek(srv, key):
    from workspace_api import _peek_shared
    return _peek_shared(srv, key)


def _game_books(srv, rec, price, now):
    """Only matching warm ESPN game and team-price cuts. Never refresh a source for the card."""
    import research_games as games
    sport, event = rec["sport"], rec["event"]
    eid, teams = event.get("id"), event.get("teams")
    if (not isinstance(eid, str) or not re.fullmatch(sport + r":espn:[1-9]\d{0,17}", eid)
            or price.get("teams") != teams or price.get("kind") != "american"):
        return []
    primary = games._book(sport, price, now)
    raw = peek(srv, ("ws_game_books", sport))
    if not primary or not isinstance(raw, (str, bytes)) or len(raw) > 512 * 1024:
        return []
    doc = json.loads(raw)
    stamp, events = ts(doc.get("observed_at")), doc.get("events")
    if (doc.get("source") != "ESPN" or doc.get("league") != sport or games._inactive(doc)
            or doc.get("pending") or doc.get("error") or not isinstance(events, list) or len(events) > 96
            or not stamp or not 0 <= (now-stamp).total_seconds() <= 1800):
        return []
    hits = [e for e in events if isinstance(e, dict) and e.get("id") == eid[len(sport)+1:]]
    if len(hits) != 1:
        return []
    game = hits[0]
    start, seen = ts(game.get("start_utc")), ts(game.get("seen_at"))
    lock = ts(event.get("lock_utc") or event["start_utc"])
    books = game.get("books")
    # The card may use abbreviations. Both feeds use ESPN's ID and away/home order.
    if (not seen or seen > stamp or not start or start != ts(event["start_utc"]) or not lock or lock <= now
            or not isinstance(books, dict) or len(books) > 32
            or any(games._name(t) == games._name(game.get(opposite)) for t, opposite in zip(teams, ("home", "away")))):
        return []
    listed, _ = games._espn(game, sport, primary, now)
    labels = Counter(b.get("label") for b in books.values())
    known = {b.get("label"): b.get("markets") or {} for b in books.values()}
    out = []
    for b in listed:
        if labels[b["source"]] != 1:
            continue
        until = min(ts(b["expires_at"]), ts(price["expires_at"]), stamp+timedelta(minutes=30), start, lock)
        if until <= now:
            continue
        row = dict(event_id=eid, teams=teams, kind="american", source=b["source"], prices=b["prices"],
                   seen_at=seen.isoformat(), expires_at=until.isoformat())
        for k, group, attr in (("spread", "spread", "lines"), ("total", "totals", "line")):
            if k in b and not games._inactive(known[b["source"]][group]):
                row[k] = {"prices": b[k]["prices"], attr: b[k][attr]}
        out.append(row)
    out.sort(key=lambda b: b["source"] != price["source"])
    return out[:6] if out and out[0]["source"] == price["source"] else []


def _odds(srv, rec, now):
    """The approved team-odds feed is loaded by the page already. No extra calls or stale prices."""
    import team_odds
    if not team_odds.on():
        return {}
    sport, event, player = rec["sport"], rec["event"], rec["player"]
    data = peek(srv, ("ws_team_odds", sport))
    if isinstance(data, (bytes, str)):
        data = json.loads(data)
    if not data or data.get("sport") != sport:
        return {}
    row = (data.get("events") or {}).get(event.get("id")) or {}
    import research_games
    if research_games._inactive(data) or research_games._inactive(row) or data.get("pending") or data.get("error"):
        return {}
    expires, seen, start = ts(row.get("expires_at")), ts(row.get("seen_at")), ts(event.get("start_utc"))
    lock = ts(event.get("lock_utc") or event.get("start_utc"))
    if not (seen and expires and start and lock and seen <= now < min(expires, start, lock)):
        return {}
    team = player.get("team") or (player.get("name") if sport == "tennis" else None)
    sides = row.get("teams") or []
    if not team or len(sides) != 2 or sides.count(team) != 1 or set(sides) != set(event.get("teams") or ()):
        return {}
    if sport in ("nba", "nfl") and sides != event["teams"]:
        return {}
    prices = list(row.get("prices") or [])
    if len(prices) != 2:
        return {}
    if "draw" in row:
        prices.append(row["draw"])
    if not all(num(p) for p in prices):
        return {}
    kind, slot = row.get("kind"), sides.index(team)
    if kind == "american" and all(abs(p) >= 100 for p in prices):
        raw = [100 / (p + 100) if p > 0 else -p / (100 - p) for p in prices]
    elif kind == "decimal" and all(p > 1 for p in prices):
        raw = [1 / p for p in prices]
    elif kind == "chance" and all(0 < p < 1 for p in prices):
        raw = prices
    else:
        return {}
    # The quoted midpoint is already a probability. Only a bookmaker price strip needs the margin removed.
    scale = 1 if kind == "chance" else sum(raw)
    quotes = {"team": prices[slot], "opponent": prices[1-slot], "draw": prices[2]} if len(raw) == 3 else None
    game_books = []
    if sport in ("nba", "nfl"):
        try:
            game_books = _game_books(srv, rec, row, now)
        except (AttributeError, IndexError, TypeError, KeyError, ValueError, OverflowError, RecursionError):
            pass
    return compact(win_pct=ratio(raw[slot], scale, 100), draw_pct=ratio(raw[2], scale, 100) if quotes else None,
                   opponent_pct=ratio(raw[1-slot], scale, 100), market_quotes=quotes,
                   game_books=game_books, odds_source=text(row.get("source")), odds_kind=kind,
                   odds_seen_at=seen.isoformat(), odds_expires_at=min(start, lock, expires).isoformat())


def _exposure(row, attrs):
    key, v = row.get("unit"), row.get("volume")
    if key in EXPOSURE and num(v) and v > 0:
        attrs["minutes" if key == "min" else key] = v


def _card_row(g, sport):
    date_ = day(g.get("date"))
    if not date_ or not num(g.get("value")):
        return None
    if sport == "cs2" and str(g.get("source") or "HLTV").lower() != "hltv":
        return None
    out = {"date": date_.isoformat(), "opponent": text(g.get("opponent")), "value": g["value"]}
    for k in ("team", "role", "surface", "champion", "hero", "agent", "event", "handedness"):
        if s := text(g.get(k)):
            out[k] = s
    if isinstance(g.get("home"), bool):
        out["home"] = g["home"]
    if type(g.get("season")) in (int, str):
        out["season"] = text(str(g["season"]))
    if bo := best_of(g.get("best_of")):
        out["best_of"] = bo
    if g.get("result") in ("W", "L", "D"):
        out["result"] = g["result"]
    if count(g.get("opponent_rank")) and g["opponent_rank"] > 0:
        out["opponent_rank"] = g["opponent_rank"]
    if g.get("zero_filled") is True:
        out["zero_filled"] = True
    stats = {k: v for k, v in (g.get("stats") or {}).items() if k in BOX and num(v)}
    _exposure(g, stats)
    maps, values = g.get("maps"), g.get("values")
    if (isinstance(maps, list) and isinstance(values, list) and 1 <= len(values) == len(maps) <= 5
            and all(num(v) for v in values) and abs(sum(values) - g["value"]) < .0051):
        if sport == "cs2":
            from hltv_maps import display, map_key
            maps = [display(map_key(s), s) if text(s) else "" for s in maps]
        out.update(maps=[text(s) for s in maps], values=list(values), maps_played=len(maps))
    for key, single in (("champs", "champion"), ("heroes", "hero"), ("agents", "agent")):
        items = [text(s) for s in (g.get(key) or [])[:5] if text(s)]
        if items:
            out[key] = items
            if len(set(items)) == 1:
                out[single] = items[0]
    splits = g.get("splits")
    if isinstance(splits, list) and 1 <= len(splits) <= 5:
        numbers = [m.get("position") for m in splits]
        values = [m.get("value") for m in splits]
        if (all(type(n) is int and 0 < n <= 5 for n in numbers) and numbers == sorted(set(numbers))
                and all(num(v) for v in values) and abs(sum(values) - g["value"]) < .0051):
            details = []
            for m in splits:
                d = {"n": m["position"], "name": text(m.get("mode")) or f"Map {m['position']}"}
                if sport == "cod" and text(m.get("mode")):
                    d["mode"] = text(m["mode"])
                _exposure(m, d)
                details.append(d)
            out.update(maps=[m["name"] for m in details], values=values, maps_played=len(details), map_details=details)
            if sport == "cod" and all(d.get("mode") for d in details):
                out["modes"] = [d["mode"] for d in details]
                if len(set(out["modes"])) == 1:
                    out["mode"] = out["modes"][0]
            if rounds := total(details, "rounds"):
                out["rounds"] = rounds
                if sport == "valorant" and all(count(d["rounds"]) and d["rounds"] > 0 for d in details):
                    out["high_round"] = any(d["rounds"] >= 24 for d in details)
    if stats:
        out["stats"] = stats
    return out


def _passer_rating(stats):
    """NFL passer rating from verified completions, attempts, yards, touchdowns and interceptions."""
    att, cmp, yards, td, ints = (stats.get(k) for k in ("pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int"))
    if not (all(count(v) for v in (att, cmp, td, ints)) and num(yards) and att > 0 and td <= cmp <= att - ints):
        return None
    parts = ((cmp / att - .3) * 5, (yards / att - 3) / 4, 20 * td / att, 2.375 - 25 * ints / att)
    return round(sum(max(0, min(2.375, p)) for p in parts) * 100 / 6, 1)


def _series_id(sport, value):
    """Verified provider event key only. Never construct an ID from the date, players or opponent."""
    if type(value) not in (str, int):
        return None
    key = str(value)
    if sport in ("dota", "cs2"):
        return key if re.fullmatch(r"[1-9][0-9]{0,17}", key) else None
    if len(key) > 144:
        return None
    if sport == "soccer":
        pattern = r"soccer:(?:espn|fotmob):(?:[a-zA-Z0-9._-]+:){0,3}[0-9]+"
    elif sport == "tennis":
        pattern = r"(?:atp|wta):(?:espn|365scores):(?:[a-zA-Z0-9._-]+:){0,3}[0-9]+"
    else:
        source = {"nba": "espn", "nfl": "espn", "wnba": "espn", "cbb": "espn", "cfb": "espn",
                  "nhl": "nhl", "mlb": "mlb", "valorant": "vlr", "cod": "breakingpoint"}.get(sport)
        if not source:
            return None
        pattern = sport + ":" + source + r":[0-9]+"
    return key if re.fullmatch(pattern, key) else None


def _boxes(games, stat, period, league, event):
    """Use the game-time team. Team changes must not rewrite games already played. No DNP or substitute period."""
    rows, seen, start = [], set(), ts(event.get("start_utc"))
    duplicates = Counter(g.get("event_id") for g in games[:MAX_SERIES])
    for g in games[:MAX_SERIES]:
        if g.get("played") is not True:
            continue
        game_id, at = g.get("event_id"), ts(g.get("start_utc"))
        if not at or (start and at >= start) or (game_id and (game_id in seen or game_id == event.get("id"))):
            continue
        if game_id:
            seen.add(game_id)
        values = g.get("values") if period == "full_game" else (g.get("period_values") or {}).get(period)
        stats = {k: v for k, v in (values or {}).items() if k in BOX and num(v)}
        if period == "full_game":
            for k, v in (g.get("parts") or {}).items():
                if k in EXPOSURE and num(v) and v >= 0:
                    stats["minutes" if k == "min" else k] = v
        if league == "nfl" and (rating := _passer_rating(stats)) is not None:
            stats["qb_rating"] = rating
        rows.append((at, g, stats))
    rows.sort(key=lambda x: x[0], reverse=True)
    series = []
    for i, (at, g, stats) in enumerate(rows):
        if stat not in stats:
            continue
        if i + 1 < len(rows):
            days = (day(game_day(at.isoformat(), league)) - day(game_day(rows[i + 1][0].isoformat(), league))).days
            if 1 <= days <= 30:
                stats["rest_days"] = days - 1
        box = g.get("box") if isinstance(g.get("box"), dict) else {}
        if period == "full_game":
            stats.update({k: v for k, v in (box.get("stats") or {}).items() if k in FINAL_STATS and num(v)})
        eid = g.get("event_id")
        series.append(compact(date=game_day(at.isoformat(), league), opponent=text(g.get("opponent")), team=text(g.get("team")),
                              series_id=_series_id(league, eid) if duplicates[eid] == 1 else None,
                              season=str(g["season"]) if type(g.get("season")) in (int, str) else None,
                              season_type=text(g.get("season_type")), home=g.get("home") if type(g.get("home")) is bool else None,
                              result=box.get("result") if box.get("result") in ("W", "L", "D") else None,
                              starter=box.get("starter") if type(box.get("starter")) is bool else None, roof=text(box.get("roof")),
                              with_teammates=[text(s) for s in (box.get("with_teammates") or [])[:12] if text(s)],
                              without_teammates=[text(s) for s in (box.get("without_teammates") or [])[:12] if text(s)],
                              value=stats[stat], stats=stats))
    return series


def _sports(srv, rec, doc):
    import workspace_sports as sports
    player, market, event = rec["player"], rec["market"], rec["event"]
    stat, period, league = market["stat"], market["period"], rec["sport"]
    pid = player.get("id")
    if pid and str(pid).startswith(league + ":player:") and sports._PID_RE.fullmatch(str(pid)):
        hist = peek(srv, ("ws_sp_file", "/api/sports/history", league, pid)) or {}
        if hist.get("player_id") in (None, pid) and hist.get("league") in (None, league):
            rows = _boxes(hist.get("games") or [], stat, period, league, event)
            if rows:
                return rows
    if period != "full_game":
        return []
    # A warm card may have outlived its player-file cache entry.
    card = doc.get("sports_card") or {}
    return [_card_row(dict(date=g["d"], value=g["v"], opponent=g.get("o"), home=g.get("h"),
                           season=g.get("s"), volume=g.get("p"), unit=card.get("part")), league)
            for g in (card.get("games") or [])[:MAX_SERIES]
            if g.get("pl") is True and num(g.get("v")) and day(g.get("d"))]


def _map_share(detail, team):
    own = detail.get("kills")
    if count(own) and count(team) and own <= team:
        detail["team_kills"] = team
        if team:
            detail["share_pct"] = ratio(own, team, 100)


def roster_stats(row, maps, pid):
    """One eligible series, one vote. A kill tie shares rank. Never assume a missing teammate contributed zero."""
    totals, label = Counter(), {}
    details = row.get("map_details") or []
    complete = True
    for i, m in enumerate(maps):
        members = m.get("roster") or {}
        if (len(members) != 5 or pid not in members or not all(count(x.get("kills")) for x in members.values())
                or not count(m.get("kills")) or m["kills"] != members[pid]["kills"]):
            complete = False
            continue
        team = sum(p["kills"] for p in members.values())
        if m.get("team_kills") is not None and (not count(m["team_kills"]) or team != m["team_kills"]):
            complete = False
            continue
        # A substitution invalidates a series finish, not either complete map.
        if (len(details) == len(maps) and details[i].get("kills") == m["kills"]
                and details[i].get("n") == m.get("game_n", i+1)):
            _map_share(details[i], team)
            details[i]["finish"] = 1 + sum(v["kills"] > m["kills"] for v in members.values())
        for p, v in members.items():
            totals[p] += v["kills"]
            label[p] = text(v.get("name"))
    if not complete or not maps:
        return None
    own, team = totals[pid], sum(totals.values())
    row["stats"]["team_kills"] = team
    if team:
        row["share_pct"] = ratio(own, team, 100)
    if len(totals) != 5:
        return None
    row["finish"] = 1 + sum(k > own for k in totals.values())
    return tuple((p, label[p], k) for p, k in totals.items())


def teammates(played):
    """Share for the most recent complete historical five together, not a claim about tonight's lineup."""
    if not played:
        return []
    people = {p: name for p, name, _ in played[0][0]}
    if not all(people.values()) or len(set(people.values())) != 5:
        return []
    sums, maps = Counter(), 0
    for game, n in played:
        if {p for p, _, _ in game} == set(people):
            sums.update({p: k for p, _, k in game})
            maps += n
    total_kills = sum(sums.values())
    return [dict(name=people[p], kills=k, maps=maps, share_pct=ratio(k, total_kills, 100))
            for p, k in sums.most_common()] if total_kills else []


def _tonight(rec, doc):
    p, e = rec.get("player") or {}, rec.get("event") or {}
    out = compact(team=text(p.get("team")), opponent=text(p.get("opponent")), role=text(p.get("role")),
                  event=text(e.get("competition_label") or e.get("competition")), best_of=best_of(e.get("best_of")))
    if rec["sport"] == "cs2":
        card = doc.get("cs2_card") or {}
        hltv = card.get("context") or {}
        rank = (hltv.get("opp_ranking") or {}).get("rank")
        if count(rank) and rank:
            out["opponent_rank"] = rank
        env = (hltv.get("environment") or card.get("environment") or {}).get("tonight")
        if str(env).lower() in ("lan", "online"):
            out["lan"] = str(env).lower() == "lan"
        chances = doc.get("map_chances") or {}
        likely = [m for m in chances.get("maps") or [] if text(m.get("name")) and num(m.get("pct")) and 0 < m["pct"] <= 100]
        if likely:
            from hltv_maps import display, map_key
            n = {"map1": 1, "maps12": 2, "maps13": 3}.get(rec["market"].get("period"), 2)
            out["maps"] = [display(map_key(m["name"]), m["name"]) for m in sorted(likely, key=lambda m: -m["pct"])[:n]]
    if rec["sport"] in ("nba", "nfl"):
        c = doc.get("sports_card") or {}
        if c.get("next_opp") and c["next_opp"] == p.get("opponent") and type(c.get("next_home")) is bool:
            out["home"] = c["next_home"]
    return out


def for_line(srv, doc):
    """Read-only companion for an already member-authorized /line. No source reads use request parameters."""
    rec = doc["record"]
    ident, history = identity(rec), doc.get("history") or {}
    sport, period = ident["sport"], ident["period"]
    scope = history.get("scope") or period
    raw = history.get("series") or (history.get("hltv_series") if sport == "cs2" else None) or []
    # settles_line beside comparable, never instead of it: a page opened before Dec 31 refuses comparable=true on another period's games
    settles = sport == "soccer" and period == "full_game" and scope == "regulation" and history.get("settles_line") is True
    series = [row for g in raw[:MAX_SERIES] if isinstance(g, dict) and (row := _card_row(g, sport))]
    result = {"identity": ident, "source": SOURCES.get(sport, "Saved game logs"),
              "history_scope": scope, "comparable": bool(period and scope == period),
              **({"settles_line": True} if settles else {}), "series": series, "tonight": _tonight(rec, doc), "matchup": {}}
    now = datetime.now(timezone.utc)
    try:
        result["tonight"].update(_odds(srv, rec, now))
    except (AttributeError, IndexError, TypeError, KeyError, ValueError):
        pass
    try:
        if sport == "cs2":
            import player_research_cs2
            player_research_cs2.enrich(srv, rec, doc, result, now)
        elif sport == "lol":
            import player_research_lol
            player_research_lol.enrich(srv, rec, result)
        elif sport == "dota":
            _dota(rec, doc, result)
        elif sport in ("nba", "nfl"):
            result["series"] = _sports(srv, rec, doc) or series
        elif sport in ("soccer", "tennis", "cbb", "cfb", "nhl", "mlb", "wnba", "valorant", "cod"):
            _other(rec, result, raw)
    except Exception:  # An optional source being unavailable cannot turn a valid member card into a failed request.
        pass
    if sport in ("nba", "nfl", "soccer", "tennis", "cfb"):
        try:
            import player_research_details
            details = player_research_details.for_line(srv, rec, ident, now)
            if details:
                result["details"] = details
                if sport == "tennis":
                    result["tonight"].update({k: v for k, v in details["tennis"].items()
                                              if k in ("surface", "best_of")})
        except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError, OSError):
            pass
    # A series marker is safe only when it points to one and only one row.
    ids = Counter(row.get("series_id") for row in result["series"])
    for row in result["series"]:
        if ids[row.get("series_id")] != 1:
            row.pop("series_id", None)
    return result


def _dota(rec, doc, result):
    """Use DLTV's approved per-map values only. No implied win from kill spread."""
    import dota_history
    import dota_player_data as pdata
    import workspace_dota
    pd, ident = doc.get("player_data"), result["identity"]
    if not pd or not workspace_dota.card_data_enabled() or not workspace_dota.history_supported(rec):
        return
    numbers = dota_history.scope_numbers(ident["period"]) or []
    if not numbers or list(numbers) != (pd.get("scope") or {}).get("maps"):
        return
    details, duplicates = defaultdict(dict), set()
    for row in pd.get("games") or ():
        sid, n = str(row.get("series_id")), row.get("map")
        if row.get("counts_for_scope") and n in numbers:
            if n in details[sid]:
                duplicates.add(sid)
            details[sid][n] = row
    # The public map rows do not include team kills. They may be added only from their own approved snapshot,
    # when all ten players had a recorded scoreboard and the data was available before this offer's start.
    extras = {}
    snap = workspace_dota._SNAP or {}
    if bound(snap, ident):
        saved = (snap.get("player_src") or {}).get((ident["book"], ident["id"]))
        entry = dota_history.entry_for(rec, saved)
        source_id = (rec.get("player") or {}).get("source_id")
        if entry and source_id and str(entry["id"]) == str(source_id):
            ref = pdata.reference(rec)
            for r in entry["rows"][:500]:
                if (ref and pdata.available(r, ref) and pdata.col(r, pdata.FULL_BOARD)
                        and str(pdata.col(r, pdata.PLAYER_ID)) == str(source_id)):
                    extras[(str(r[pdata.SERIES]), r[pdata.NUMBER])] = r
    raw = doc["history"]["series"]
    if len(raw) != len(result["series"]):
        return
    fantasy = dota_history.is_ud_fantasy(rec)
    keys = ("fp",) if fantasy else tuple({3: "kills", 4: "deaths", 5: "assists"}[k]
                                        for k in pdata.stat_columns(ident["stat"]))
    if not keys:
        return
    for original, row in zip(raw, result["series"]):
        sid = str(original.get("id"))
        if sid in duplicates or set(numbers) != set(details[sid]):
            continue
        maps = [details[sid][n] for n in numbers]
        if any(text(m.get("opponent")) != row["opponent"] or not all(num(m.get(k)) for k in keys) for m in maps):
            continue
        values = [round(sum(m[k] for k in keys), 2) for m in maps]
        if abs(sum(values) - row["value"]) > .001:
            continue
        if verified := _series_id("dota", sid):
            row["series_id"] = verified
        d = [compact(n=m["map"], name="Map " + str(m["map"]), hero=text(m.get("hero")),
                     **{k: m[k] for k in ("kills", "deaths", "assists", "last_hits", "gpm", "xpm") if num(m.get(k))})
             for m in maps]
        roles = {text(m.get("role")) for m in maps}
        if len(roles) == 1 and all(roles):
            row["role"] = roles.pop()
        stats = compact(**{k: total(d, k) for k in ("kills", "deaths", "assists", "last_hits")})
        row.update(values=values, maps=[m["name"] for m in d], maps_played=len(d), map_details=d, stats=stats)
        extended = [extras.get((sid, n)) for n in numbers]
        if all(extended) and len({r[pdata.TEAM] for r in extended}) == 1:
            if any(r[pdata.KILLS] != m.get("kills") or text(pdata.opponent(r)) != row["opponent"]
                   for m, r in zip(d, extended)):
                continue
            first = extended[0]
            team = text(first[pdata.TEAM1_NAME if first[pdata.TEAM] == first[pdata.TEAM1] else pdata.TEAM2_NAME])
            if team:
                row["team"] = team
            for detail, board in zip(d, extended):
                _map_share(detail, board[pdata.TEAM_KILLS])
            for k, ix in (("team_kills", pdata.TEAM_KILLS), ("opponent_kills", pdata.OPP_KILLS)):
                if all(count(r[ix]) for r in extended):
                    stats[k] = sum(r[ix] for r in extended)
            if stats.get("team_kills") and num(stats.get("kills")) and stats["kills"] <= stats["team_kills"]:
                row["share_pct"] = ratio(stats["kills"], stats["team_kills"], 100)
            if "team_kills" in stats and "opponent_kills" in stats:
                stats["kill_spread"] = stats["team_kills"] - stats["opponent_kills"]


def _logs(x, sport, now):
    """Only snapshots already approved for the member view. Use their event IDs for sibling-market joins."""
    if sport in ("tennis", "soccer"):
        import workspace_expansion as adapter
        research = x.get("research") or {}
        if not adapter._eligible(x.get("offer"), sport, now):
            return []
        return adapter.member_games(research)
    import workspace_newsports as adapter
    raw = x["row"]
    for item, key in ((x, "until"), (raw, "period_until")):
        if key in item:
            stop = item[key]
            if type(stop) not in (int, float) or not now < stop < math.inf:
                return []
    if raw.get("price_ladder_only"):
        # line_doc admitted this exact alternative. Recheck the same quote
        # (including its source lock) without treating it as a standard line.
        if (adapter._bare_problem(raw, sport, now, alternative=True)
                or not adapter.prices.public(x.get("price_data"), raw["offer"], now, adapter._tab_deadline(raw))):
            return []
    elif adapter._row_problem(raw, sport, now):
        return []
    if "forecast" not in raw:
        games = adapter._past_games(raw, sport)
        return [dict(g, event_id=data[0], start=data[1]) for g, data in zip(games, (raw.get("research_log") or {}).get("games") or [])]
    return [dict(g, date=game_day(g.get("start"), sport), **adapter.met(x, g.get("event_id"), sport))
            for g in (raw.get("history") or {}).get("games", [])[:20]
            if num(g.get("value"))]


def _opportunity_source(raw, ident):
    """Only a linked, full-game athlete can supply an extra box-score observation."""
    sport = ident["sport"]
    if (sport not in ("wnba", "cbb", "nhl", "mlb", "cfb") or ident["period"] != "full_game"
            or raw.get("_nhl_reference") or (raw.get("research_log") or {}).get("prior_only")):
        return None
    offer = raw.get("offer") or {}
    if (offer.get("scope"), offer.get("stat"), offer.get("revision")) != (ident["period"], ident["stat"], ident["revision"]):
        return None
    proof = raw.get("identity") if "forecast" in raw else raw.get("link")
    if (not proof or proof.get("event_id") != ident["event_id"] or proof.get("player_id") != ident["player"]
            or not _series_id(sport, ident["event_id"]) or not _series_id(sport, ident["player"])):
        return None
    return raw["offer"].get("start")


def _observed_context(sport, boxes, item, games, starts, by, signals):
    """Reuse already authorized game observations. Never look up a player by name or day."""
    raw = item["row"]
    if len({g.get("event_id") for g in games}) != len(games):
        return
    boxed = {}
    if raw.get("row_id") in boxes:
        from offer_contracts import research_boxes
        boxed = {g["event_id"]: {"series_id": g["event_id"], "value": g["value"]} for g in games}
        research_boxes.merge(sport, boxes, raw, boxed)
    for game in games:
        eid = game.get("event_id")
        if eid not in by or by[eid].get("series_id") != eid or not starts.get(eid) or starts[eid] != game.get("start"):
            continue
        more = boxed.get(eid) or {}
        extras = dict(more.get("stats") or {})
        _exposure(game, extras)
        for key, value in extras.items():
            signals[eid]["stats", key].add(value)
        for key in ("home", "starter", "role"):
            if key in more:
                signals[eid]["row", key].add(more[key])
        if opponent := text(game.get("opponent")):
            signals[eid]["row", "opponent"].add(opponent)


def _fill_context(by, signals, stat, seen):
    for eid, items in signals.items():
        row = by[eid]
        observed = dict(row.get("stats") or {})
        observed[stat] = row["value"]
        # Keep the original game if any known field disagrees, including the selected result.
        for (dest, key), values in items.items():
            v = (row if dest == "row" else observed).get(key)
            if len(values) != 1 or (v not in (None, "") and v not in values):
                break
            if dest == "stats" and len(seen.get((eid, key), ())) > 1:
                break
        else:
            for (dest, key), values in items.items():
                target = row if dest == "row" else row.setdefault("stats", {})
                if target.get(key) in (None, ""):
                    target[key] = next(iter(values))


def _other(rec, result, original):
    """Merge already-published supporting markets by provider event ID, same athlete and exact history period."""
    sport, ident = rec["sport"], result["identity"]
    if sport in ("soccer", "tennis"):
        import workspace_expansion as adapter
    else:
        import workspace_newsports as adapter
    snap = adapter._SNAP.get(sport) or {}
    x = bound(snap, ident)
    if not x:
        return
    now, rows = time.time(), result["series"]
    raw = _logs(x, sport, now)
    if len(rows) != len(raw) or len(original) != len(rows) or not raw:
        return
    by = {}
    # An older card can have a different order from the newest snapshot of
    # the same offer. A doubleheader can even have identical player totals.
    signatures = Counter((row["date"], row["value"]) for row in rows)
    for g, row, card in zip(raw, rows, original):
        eid = g.get("event_id")
        if (not eid or eid in by or eid == ident["event_id"] or day(g.get("date")) != day(row["date"])
                or g.get("value") != row["value"] or (card.get("event_id") and card["event_id"] != eid)
                or (g.get("opponent") and row.get("opponent") and text(g["opponent"]) != row["opponent"])):
            return
        if not card.get("event_id") and signatures[row["date"], row["value"]] > 1:
            continue
        by[eid] = row
    for eid, row in by.items():
        if verified := _series_id(sport, eid):
            row["series_id"] = verified
    if sport == "soccer" and result["history_scope"] == "regulation":
        from player_research_details import possession
        possession(x, ident, raw, by)
    if sport in ("valorant", "cod") and result["comparable"] and snap.get("research_maps"):
        from offer_contracts import research_maps
        research_maps.merge(sport, snap["research_maps"], x["row"], by)
    here = _opportunity_source(x.get("row") or {}, ident) if result["comparable"] else None
    starts = {g["event_id"]: g["start"] for g in raw
              if (at := ts(g.get("start"))) and at.timestamp() < now} if here else {}
    signals = defaultdict(lambda: defaultdict(set))
    seen = defaultdict(set)
    for stat in BOX - {ident["stat"]}:
        key = (ident["event_id"], ident["player"], stat, ident["period"])
        for item in (snap.get("props") or {}).get(key, ())[:3]:
            other = snap["index"].get(item)
            # Price ladders are display targets only, never sibling evidence.
            if other is None or (other.get("row") or {}).get("price_ladder_only"):
                continue
            alt = identity(other["rec"])
            if tuple(alt[k] for k in ("event_id", "player", "stat", "period")) != key or alt["sport"] != sport:
                continue
            scope = (other.get("research") or {}).get("scope") or alt["period"]
            if result["history_scope"] != scope:
                continue
            games = _logs(other, sport, now)
            if here and games and _opportunity_source(other["row"], alt) == here:
                _observed_context(sport, snap.get("research_boxes") or {}, other, games, starts, by, signals)
            for g in games:
                eid = g.get("event_id")
                if (eid in by and num(g.get("value")) and day(g.get("date")) == day(by[eid]["date"])
                        and (not g.get("opponent") or not by[eid].get("opponent")
                             or text(g["opponent"]) == by[eid]["opponent"])):
                    seen[eid, stat].add(g["value"])
    for (eid, stat), values in seen.items():
        if len(values) == 1:
            by[eid].setdefault("stats", {})[stat] = next(iter(values))
    if sport in ("wnba","cbb","nhl","mlb","cfb") and result["comparable"] and snap.get("research_boxes"):
        from offer_contracts import research_boxes
        research_boxes.merge(sport, snap["research_boxes"], x["row"], by)
    if signals:
        _fill_context(by, signals, ident["stat"], seen)
    for row in rows:
        stats = row.setdefault("stats", {})
        if ident["stat"] in BOX:
            stats[ident["stat"]] = row["value"]
        if sport == "tennis" and result["history_scope"] == "full_game" and row.get("best_of") in (3, 5):
            won, played = stats.get("sets_won"), stats.get("sets_played")
            target = 1 + row["best_of"] // 2
            if count(won) and count(played) and won <= played and max(won, played - won) == target and played < 2 * target:
                row["result"] = "W" if won == target else "L"
        if not stats:
            row.pop("stats")
