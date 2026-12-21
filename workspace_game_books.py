"""File-backed game quotes, shared across members; no bookmaker requests in the web process."""
import json
import math
import threading
import time
from datetime import datetime, timezone

from price_contracts import draftkings_prices

import esports_stale
from gradecore import winner


def attach_series_pick(match, orient_names):
    # Linked platform blocks already carry the canonical team A probability.
    oriented = (lambda block, a, b: block.get("prob_a")) if match.get("match_id") else orient_names
    match["research_pick"] = winner.cs2_pick(match, oriented)
    if (match.get("thunderpick") or {}).get("eligible"):
        match["pick_without_book"] = winner.cs2_pick(match, oriented, include_book=False)


# Soccer / tennis winner markets (sports/expansion_odds rows). Every price is placed by the provider's own explicit fields, never by
# the order of the outcomes array: Kambi (BetRivers) outcome type OT_ONE = home (teams[0]), OT_CROSS = draw, OT_TWO = away
# (teams[1]) plus the outcome's participant; ESPN (DraftKings) selection_id home / draw / away. A name (participant, else label)
# that equals one of the listed teams places the outcome by identity; when identity and type disagree, or an outcome cannot be
# placed, the market is left out (no side is ever made up). Only full-match markets: soccer 'Match' over regulation time
# (Kambi FULL_TIME, ESPN regulation), tennis 'Match' at match scope.
KAMBI_TYPE = {'OT_ONE': 0, 'OT_CROSS': 'draw', 'OT_TWO': 1}
ESPN_SIDE = {'home': 0, 'draw': 'draw', 'away': 1}
FULL_MATCH = {'soccer': ('FULL_TIME', 'regulation'), 'tennis': (None, 'FULL_TIME')}
GENERIC_COMPETITION = {'soccer', 'tennis', 'football'}


def _placed(market, league):
    """{0: outcome, 1: outcome[, 'draw': outcome]} from explicit provider fields, or None."""
    teams = market.get('teams') or []
    if (len(teams) != 2 or not all(isinstance(t, str) and t.strip() for t in teams) or teams[0] == teams[1]):
        return None
    want = {0, 1, 'draw'} if league == 'soccer' else {0, 1}
    out = {}
    for o in market.get('outcomes') or []:
        name = o.get('participant') or o.get('label')
        by_name = teams.index(name) if name in teams else None
        by_field = KAMBI_TYPE.get(o.get('type')) if market.get('source') != 'espn' else ESPN_SIDE.get(o.get('selection_id'))
        if by_name is None and by_field is None and not o.get('participant') and str(o.get('label')).strip().lower() == 'draw':
            by_field = 'draw'
        side = by_name if by_name is not None else by_field
        if side is None or (by_name is not None and by_field is not None and by_name != by_field) or side in out:
            return None
        out[side] = o
    return out if set(out) == want else None


def expansion_games(doc, league, now, book_label):
    """One game per fixture (exact home name, away name and start - never a fuzzy match), one quote row per book. Soccer
    columns are [home, Draw, away]; tennis columns [teams[0], teams[1]]."""
    import workspace_expansion
    order = (0, 'draw', 1) if league == 'soccer' else (0, 1)
    games = {}
    for market in doc.get('game_odds', []):
        outcomes = market.get('outcomes') or []
        if (not workspace_expansion._eligible(market, league, now) or not market.get('main')
                or market.get('market_type') != 'Match' or market.get('scope') not in FULL_MATCH[league]
                or len(outcomes) != (3 if league == 'soccer' else 2)
                or any(o.get('line') is not None for o in outcomes)):
            continue
        placed = _placed(market, league)
        if not placed or not all(type(placed[k].get('american')) is int for k in order):
            continue
        home, away = market['teams']
        key = (home, away, market['start'])
        game = games.get(key)
        if game is None:
            game = games[key] = {'id': 'fixture:' + json.dumps([home, away, market['start']], ensure_ascii=False),
                                 'label': home + ' vs ' + away,
                                 'teams': [home, 'Draw', away] if league == 'soccer' else [home, away],
                                 'start': market['start'], 'seen_at': market['observed_at'], 'quotes': [], 'pick': None}
            if league == 'soccer':
                game.update(home=home, away=away)
        comp = str(market.get('competition') or '').strip()
        if comp and comp.lower() not in GENERIC_COMPETITION and not game.get('competition'):
            game['competition'] = comp
        source = book_label.get(market['platform'], market['platform'])
        if any(q['source'] == source for q in game['quotes']):
            continue                                  # one row per book (the first main market listed)
        game['seen_at'] = min(game['seen_at'], market['observed_at'])        # the card is as old as its oldest row
        game['quotes'].append({'source': source, 'kind': 'american', 'prices': [placed[k]['american'] for k in order],
                               'description': 'American odds · ' + place(market.get('jurisdiction')), 'seen_at': market['observed_at']})
    out = sorted(games.values(), key=lambda g: (g['start'], g['label']))
    for g in out:
        g['quotes'].sort(key=lambda q: q['source'])
    return {'league': league, 'observed_at': doc['built_at'], 'games': out}


def place(jurisdiction):
    """qa-1210 tools-15: the jurisdiction as a member reads it. The sports service tags ESPN's DraftKings rows "US (feed does not
    identify state)" - an internal note, shown verbatim on the Moneylines rows; the member sees "US". A state code ("US-OH") is kept."""
    j = str(jurisdiction or "").strip()
    j = j.split("(", 1)[0].strip() if "(" in j else j
    return j or "US"


def shared(srv, league):
    if league not in ("nba", "nfl"):
        return 400, {"error": "unsupported league"}

    def compute():
        import workspace_sports
        try:
            doc, _ = workspace_sports.call(srv, "/api/sports/game-books", {"league": league})
            if doc.get("league") != league or not isinstance(doc.get("events"), list):
                raise ValueError("snapshot identity")
            doc = dict(doc)
            at = datetime.fromisoformat(doc["observed_at"].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - at).total_seconds()
            doc["stale"] = age < -60 or age > 1800
            return 200, json.dumps(doc, separators=(",", ":")).encode()
        except Exception:
            return 503, b'{"error":"game_prices_unavailable"}'
    return srv.shared(("ws_game_books", league), compute, ttl=30)


def _priced(body, league, now):
    """Filter only the member copy. Preserve games, game odds, finals and diagnostics upstream."""
    doc = json.loads(body)
    current = draftkings_prices.current(doc, league, now)
    for event in doc.get("events") or ():
        if not isinstance(event, dict) or "reference_props" not in event:
            continue
        event["reference_props"] = [
            p for p, _, stale in draftkings_prices.references(event, league, now)
            if not stale and p["reported_prices"]
        ] if current else []
    return json.dumps(doc, separators=(",", ":")).encode()


# prices-fix-1221: one filtered copy per league, reused while the shared source body is the same object (srv.shared keeps it
# 30 s) and for at most PRICED_TTL_S seconds, built by one caller at a time (lru_cache keyed on the multi-MB body and the
# current second rebuilt every second and let every concurrent miss parse the document). A started game or an aged
# reference price can therefore be listed up to PRICED_TTL_S seconds longer than an exact per-second filter (was <= 1 s).
PRICED_TTL_S = 5.0
_PRICED = {}                                    # league -> (source body, built at, filtered body)
_PRICED_LOCKS = {"nba": threading.Lock(), "nfl": threading.Lock()}


def _priced_hit(league, body, now):
    hit = _PRICED.get(league)
    if hit and hit[0] is body and 0 <= now - hit[1] < PRICED_TTL_S:
        return hit[2]
    return None


def priced(srv, league):
    status, body = shared(srv, league)
    if status != 200 or b'"reference_props"' not in body:
        return status, body
    now = time.time()
    out = _priced_hit(league, body, now)
    if out is not None:
        return status, out
    lock = _PRICED_LOCKS[league]
    if not lock.acquire(blocking=False):
        prev = _PRICED.get(league)
        if prev and 0 <= now - prev[1] < PRICED_TTL_S:
            return status, prev[2]          # the previous snapshot's copy (<= PRICED_TTL_S old) while one caller builds
        lock.acquire()
    try:
        now = time.time()
        out = _priced_hit(league, body, now)
        if out is None:
            out = _priced(body, league, now)
            _PRICED[league] = (body, now, out)
    finally:
        lock.release()
    return status, out


def moneylines(srv, league):
    """Slim winner-only response for the classic tab. Never send player-prop reference rows."""
    def compute():
        if league in ('soccer', 'tennis'):
            import workspace_sports
            try:
                doc, _ = workspace_sports.call(srv, '/api/sports/expansion/board', {'sport': league})
                if doc.get('sport') != league:
                    raise ValueError('wrong sport')
                return 200, json.dumps(expansion_games(doc, league, datetime.now(timezone.utc).timestamp(),
                                                       workspace_sports.BOOK_LABEL), separators=(',', ':')).encode()
            except Exception:
                return 503, b'{"error":"game_prices_unavailable"}'
        if league == "lol":
            try:
                doc = json.loads((srv.LOL_CENTER / "moneylines.json").read_bytes())
            except FileNotFoundError:
                return 200, b'{"league":"lol","pending":true,"games":[]}'
            # es-stale-1211: the document's own observed_at (the Polymarket read time - never the file time, never refreshed) older
            # than esports_stale.LOL_MONEYLINE_MAX_AGE_S, or missing: no game is offered; observed_at stays as it is. A game
            # that has started is never offered either (its price is no longer pre-match).
            now_ts = esports_stale.clock()
            if not esports_stale.fresh(doc.get("observed_at"), esports_stale.LOL_MONEYLINE_MAX_AGE_S, now_ts):
                doc["games"] = []
            else:
                doc["games"] = [g for g in doc.get("games") or []           # the writer (lol/odds.py) always sets start;
                                if (esports_stale.ts(g.get("start")) or now_ts + 1) > now_ts]   # only a known, passed start drops
            for game in doc["games"]:
                game["pick"] = winner.game_pick(game, game.get("winner_matchup"))
            return 200, json.dumps(doc, separators=(",", ":")).encode()
        status, body = shared(srv, league)
        if status != 200:
            return status, body
        doc = json.loads(body)
        games = []
        for event in doc["events"]:
            quotes = []
            spreads = {}
            for book in event["books"].values():
                market = book["markets"].get("money-line") or {}
                prices = [market.get(side) for side in ("awayOdds", "homeOdds")]
                prices = [v if type(v) in (int, float) and math.isfinite(v) and abs(v) >= 100 else None for v in prices]
                if any(v is not None for v in prices):
                    quotes.append({"source": book["label"], "kind": "american", "prices": prices})
                    spread = book["markets"].get("spread") or {}
                    a, h = spread.get("awaySpread"), spread.get("homeSpread")
                    if winner.finite(a) and winner.finite(h) and a == -h:
                        spreads[book["label"]] = math.tanh(-a / 10)
            if quotes:
                game = {"id": event["id"], "teams": [event["away"], event["home"]], "away": event["away"], "home": event["home"],
                        "start": event["start_utc"], "seen_at": event["seen_at"], "quotes": quotes}
                game["pick"] = winner.game_pick(game, event.get("winner_matchup"), spreads)
                games.append(game)
        return 200, json.dumps({"league": league, "observed_at": doc["observed_at"], "pending": bool(doc.get("pending")),
                                "games": games}, separators=(",", ":")).encode()
    return srv.shared(("winner_games", league), compute, ttl=30)
