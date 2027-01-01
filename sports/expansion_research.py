"""Materialized player research for the shared Grader interface.

Only the background history worker reads canonical databases. Member requests
read a bounded file; no request fans out to providers or scans game history.
The source sport, competition, player, stat and period stay attached throughout.
"""
import hashlib
import base64
import zlib
import os
import json
import time
from pathlib import Path

from offer_contracts import expansion_context
from . import expansion_board as boards
from . import expansion_wire as wire
from .contracts import now_utc


def key(offer):
    return hashlib.sha256(json.dumps([offer[k] for k in
        ('sport', 'platform', 'event_id', 'player_id', 'stat', 'scope')],
        separators=(',', ':')).encode()).hexdigest()[:32]


class _KeepPrevious(Exception):
    """hc-1 B3: the stat-facts read was cut by the run deadline and the offer has a previous entry - keep that one."""


def _gated_links_on():
    from .expansion_soccer_detail import gated_links_on
    return gated_links_on()


def _gated_players():
    from .expansion_soccer_detail import GATED_PLAYERS
    return GATED_PLAYERS


def _coverage_on():
    from .expansion_elig import coverage_on
    return coverage_on()


def gated_check_applies(sport, player):
    """hc-1 B1 runs for a GATED_LINKS player while SOCCER_FM_LINK_1203=1, unless EXPANSION_COVERAGE_HOLD=0 (hc-1 rollback)."""
    from .expansion_elig import coverage_on
    return sport == 'soccer' and _gated_links_on() and player in _gated_players() and coverage_on()


def gated_link_games(history, path, player, before, games, cursor=None):
    """hc-1 B1 (SOCCER_FM_LINK_1203=1 only, GATED_LINKS players only): -> (games, gated_link record). The player's FotMob rows
    stay in his research games only once his re-read is complete against the detail collector's read cursor
    (expansion_soccer_detail.gated_link_complete: every considered ESPN appearance re-read under the link has a FotMob
    minutes row; appearances FotMob has not read yet since the link went on are lag, not a gap); until then they are
    dropped, exactly as with the link off, so a part-way re-read never reaches the forecast or the card. cursor: (since,
    detail read times), read from the soccer directory when None. A failed check is an incomplete one (fail-closed, gated
    players only)."""
    from .expansion_soccer_detail import gated_link_complete, load_gated_cursor, strip_fotmob
    try:
        since, read_at = cursor if cursor is not None else load_gated_cursor(boards.root('soccer'))
        sig = history._file_signature(path)
        espn = {}
        for stat in ('shots', 'fouls'):
            for g in history._history(str(path), sig, player, stat, 'regulation', before, 20):
                if g.get('source') == 'espn':
                    espn[g['event_id']] = g['date']
        minutes = history._history(str(path), sig, player, 'minutes', 'regulation', before, 2000)
        fotmob = {g['event_id'] for g in minutes if g.get('source') == 'fotmob'}
        from . import soccer_club_cursor as clubs
        if player in clubs.PLAYERS:
            since, verified = clubs.cursor(boards.root("soccer"), player, before)
            fotmob = {g['event_id'] for g in minutes if g.get('source') == 'fotmob'
                      and g["event_id"] in verified and verified[g["event_id"]] == g.get("value")}
        mark = gated_link_complete(espn, fotmob, since, read_at, before)
    except Exception:                                    # noqa: BLE001 - any failure keeps the link out of the forecast
        mark = {'version': 'hc-1', 'complete': False, 'espn': None, 'fotmob': None, 'error': 'check_failed'}
    return (games if mark['complete'] else strip_fotmob(games)), mark


@wire.latest
def _read(path, stamp, size):
    doc = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(doc, dict) and 'players_z1' in doc:
        packed = doc.pop('players_z1')
        if not isinstance(packed, str) or doc.get('players') != {}:
            raise ValueError('invalid packed research')
        try:
            decoder = zlib.decompressobj()
            raw = decoder.decompress(base64.b64decode(packed, validate=True), LOGICAL_BYTES + 1)
        except zlib.error as exc:
            raise ValueError('invalid compressed research') from exc
        if len(raw) > LOGICAL_BYTES or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError('truncated or oversized research')
        # Share repeated dates, events and markets in the expanded map.
        # The table lasts for one decode only.
        from . import board_strings
        players = board_strings.loads(raw) if doc.get('sport') == 'soccer' else json.loads(raw)
        if not isinstance(players, dict) or any(not isinstance(v, dict) for v in players.values()):
            raise ValueError('invalid player research')
        doc['players'] = players
    return doc


def saved(sport):
    path = boards.root(sport) / 'research.json'
    try:
        st = path.stat()
        if st.st_size > 4_000_000:
            return {}
        doc = _read(str(path), st.st_mtime_ns, st.st_size)
        return doc if doc.get('sport') == sport else {}
    except (OSError, ValueError):
        return {}


RESEARCH_BYTES = 3_600_000   # saved() ignores a research.json over 4,000,000 bytes (all research would vanish)


def fit(players, starts, limit=RESEARCH_BYTES, priority=()):
    """Bound the serving cache, retaining current member markets before alternate research.
    The underlying historical records are untouched; omitted entries can be rebuilt."""
    sizes = {k: len(json.dumps(v, separators=(',', ':'))) + 40 for k, v in players.items()}
    total = sum(sizes.values())
    if total <= limit:
        return players
    # Supplementary Challenger scores and logs linked by name cannot displace another player log.
    extra = {k for k, p in players.items() if isinstance(p.get("athlete_log"), dict)
             and (p["athlete_log"].get("competition") == "atp_challenger" or p["athlete_log"].get("name_link"))}
    if extra:
        return fit({k: ({a:b for a,b in p.items() if a != "athlete_log"} if k in extra else p)
                    for k, p in players.items()}, starts, limit=limit, priority=priority)
    # Drop optional serve boxes before set scores, then ordinary samples.
    for field in ('serve_breaks', 'final_sets'):
        if any(isinstance(p.get('athlete_log'), dict) and field in p['athlete_log'] for p in players.values()):
            trimmed = {k: (dict(p, athlete_log={a:b for a,b in p['athlete_log'].items() if a != field})
                           if isinstance(p.get('athlete_log'), dict) else p) for k,p in players.items()}
            return fit(trimmed, starts, limit=limit, priority=priority)
    # Enrichment cannot evict a saved research key, grade input or sibling market.
    if any('athlete_log' in p for p in players.values()):
        base = {k: {a:b for a,b in p.items() if a != 'athlete_log'} for k,p in players.items()}
        return fit(base, starts, limit=limit, priority=priority)
    if any('schedule_history' in p for p in players.values()):
        base = {k: {a:b for a,b in p.items() if a != 'schedule_history'} for k,p in players.items()}
        return fit(base, starts, limit=limit, priority=priority)
    keep, used = {}, 0
    # Within each priority group, keep the existing count/component and start-time order.
    for k in sorted(players, key=lambda k: (k not in priority, bool(players[k].get('component_model')), starts.get(k, ''), k)):
        if used + sizes[k] > limit:
            continue
        keep[k] = players[k]
        used += sizes[k]
    return keep


# The research-only match block (exchange prices, tennis context, soccer team form) has its OWN budget, outside the
# players' RESEARCH_BYTES, so events can never push a player out: 3,600,000 + 350,000 + the doc header stays under
# saved()'s 4,000,000-byte read limit (publish() drops events, never players, if a doc would still be over it).
EVENTS_BYTES = 350_000
READ_LIMIT = 4_000_000


def _cents(x):
    return f"{round(x * 100)}\u00a2"


def event_rows(sport, eid, match, prices, contexts, form):
    """Weight-0 match rows for one canonical event: never a grade input, labelled with their source."""
    rows = []
    for venue, entry in sorted((prices.get(eid) or {}).items()):
        parts = [f"{o['label']}{'' if o['label'] == 'Draw' or sport == 'tennis' else ' win'} {_cents(o['mid'])}"
                 for o in entry.get('outcomes') or [] if isinstance(o.get('mid'), (int, float))]
        if parts:
            rows.append({'label': f"Match market ({'Kalshi' if venue == 'kalshi' else 'Polymarket'}, mid)",
                         'value': ' \u00b7 '.join(parts), 'group': 'Match market (exchange)', 'source': venue,
                         'checked_at': entry.get('checked_at')})
    ctx = contexts.get(eid) or {}
    if ctx:
        tour = (ctx.get('tour') or '').upper()
        base = {'group': 'Match context', 'source': 'thescore', 'known_at': ctx.get('known_at')}
        for key, label in (('round', 'Round'), ('court', 'Court')):
            if ctx.get(key):
                rows.append({**base, 'label': label, 'value': ctx[key]})
        for p in (ctx.get('players') or {}).values():
            name = p.get('name') or ''
            if 'rank' in p:
                rows.append({**base, 'label': f'{name} \u00b7 {tour} rank'.strip(),
                             'value': f"{p['rank']}" + (f" ({p['points']} pts)" if 'points' in p else '')})
            for key, label in (('seed', 'Seed'), ('h2h', 'H2H'), ('last10', 'Last 10'), ('streak', 'Streak'),
                               ('season', 'Season W-L')):
                if key in p:
                    rows.append({**base, 'label': f'{name} \u00b7 {label}', 'value': str(p[key])})
            for key, label in (('h2h_surface', 'H2H'), ('season_surface', 'Season W-L')):
                if key in p:
                    rows.append({**base, 'label': f"{name} \u00b7 {label} ({p.get('surface')})", 'value': p[key]})
    for team in (match or {}).get('participants') or []:
        f = form.get(team.get('id'))
        if not f:
            continue
        base = {'group': 'Team form (football-data)', 'source': 'football-data', 'known_at': f.get('known_at')}
        for stat, label in (('shots', 'Shots'), ('shots_on_target', 'Shots on target'), ('corners', 'Corners'),
                            ('cards', 'Cards'), ('xg', 'xG')):
            for n in (5, 10):
                a, b = f.get(f'for_{stat}_l{n}'), f.get(f'against_{stat}_l{n}')
                if a is not None and b is not None and f.get(f'games_l{n}') == n:
                    rows.append({**base, 'label': f"{team['name']} \u00b7 {label} for / against \u00b7 last {n}",
                                 'value': f'{a:g} / {b:g}'})
        for c in (f.get('closing') or [])[:1]:
            if all(isinstance(c.get(k), (int, float)) for k in ('win', 'draw', 'loss')):
                rows.append({**base, 'label': f"{team['name']} \u00b7 Past closing price (market average)",
                             'value': f"{c['start']} ({c['result']}): win {c['win']:g} \u00b7 draw {c['draw']:g} \u00b7 loss {c['loss']:g}"})
    return rows


def fit_events(events, starts, limit=EVENTS_BYTES):
    # Real key length (event ids are longer than the 32-hex player keys): "key":value plus the comma.
    sizes = {k: len(json.dumps(k)) + 2 + len(json.dumps(v, separators=(',', ':'))) for k, v in events.items()}
    if sum(sizes.values()) <= limit:
        return events
    keep, used = {}, 0
    for k in sorted(events, key=lambda k: (starts.get(k, ''), k)):
        if used + sizes[k] > limit:
            break
        keep[k] = events[k]
        used += sizes[k]
    return keep


def _events(sport, players, matches):
    """research.json events: rows per offered canonical event, from the small files of the research-source phases."""
    from . import expansion_exchanges as exchanges
    directory = boards.root(sport)
    prices = exchanges.load(directory)
    contexts, form = {}, {}
    if sport == 'tennis':
        from .expansion_tennis import load_contexts
        contexts = load_contexts(directory)
    else:
        from .expansion_footballdata import load_form
        form = load_form(directory)
    by_id = {m['event_id']: m for m in matches if m.get('event_id')}
    out, starts = {}, {}
    for entry in players.values():
        eid = (entry.get('identity') or {}).get('event_id')
        if not eid or eid in out:
            continue
        rows = event_rows(sport, eid, by_id.get(eid), prices, contexts, form)
        if rows:
            out[eid] = rows
            starts[eid] = (by_id.get(eid) or {}).get('start') or ''
    return fit_events(out, starts)


# Large slates repeat the same events, stock labels and context across player
# markets. Limit both the encoded file AND the expanded cache. Do not drop
# short priced or component markets simply because they sort behind counts.
LOGICAL_BYTES = 12 * 1024 * 1024


def _publication(sport, players, starts, events, results_at, priority=()):
    """Return the bounded wire file plus the exact set available to the learner.

    Existing small slates retain their ordinary format. Packing is atomic with
    the other fields, versioned, and never part of a browser or wager payload.
    """
    if sport == 'soccer' and os.environ.get('SCOUT_COMPACT_RESEARCH', '1') != '0':
        # Stream the logical limit through fit first; never encode an unbounded
        # concatenation. Keys are 32-char digests and fit charges 40 per key.
        selected = fit(players, starts, limit=LOGICAL_BYTES-64, priority=priority)
        raw = json.dumps(selected, separators=(',', ':')).encode('ascii')
        if len(raw) > RESEARCH_BYTES - 1024 and len(raw) <= LOGICAL_BYTES:
            packed = base64.b64encode(zlib.compress(raw, 2)).decode('ascii')
            if len(packed) + 64 <= RESEARCH_BYTES:
                doc = document(sport, {}, starts, events, results_at)
                doc['players_z1'] = packed
                if len(json.dumps(doc, separators=(',', ':'))) <= READ_LIMIT - 1000:
                    return doc, selected
    doc = document(sport, players, starts, events, results_at, priority=priority)
    return doc, doc['players']


def document(sport, players, starts, events, results_at, priority=()):
    """research.json: players fitted to their own RESEARCH_BYTES (events never shrink it), events to EVENTS_BYTES
    (already fitted by _events), and a last guard that drops events - never players - if the file would still reach
    saved()'s read limit."""
    doc = {'sport': sport, 'at': now_utc(), 'results_at': results_at, 'players': fit(players, starts, priority=priority)}
    if events:
        doc['events'] = events
        if len(json.dumps(doc, separators=(',', ':'))) > READ_LIMIT - 1000:
            del doc['events']
    return doc


def _research_reader(history, path, signature):
    """Borrow only for this statement group. _publish closes the bounded reader pool."""
    from contextlib import closing, nullcontext
    con, owned = history._history_reader(str(path), signature)
    return closing(con) if owned else nullcontext(con)


class _MemoStore:
    """sg-fair: the store module with _any_event memoised per store file signature (expansion_history._event) - the
    component series read the same events for every part stat; identical answers."""
    def __init__(self, history, path, signature=None):
        self._history, self._path = history, str(path)
        self._sig = signature if signature is not None else history._file_signature(path)

    def __getattr__(self, name):
        return getattr(self._history.store, name)

    def _any_event(self, con, event_id, before):
        return self._history._event(con, self._path, self._sig, event_id, before)


class _SoccerStore(_MemoStore):
    """Use the existing complete per-player page for component queries too.

    An incomplete page, a different cutoff, path, revision or query must
    go through the normal query, including the archive. Never cache a grade.
    """
    def _latest_rows(self, con, kind, where, args, as_of, limit, *extra, **kw):
        if (self._history._EVENTS_ON[0] and kind == "stat" and limit == 2000
                and not extra and not kw and where == "player_id=? AND stat=?" and len(args) == 2):
            page = self._history._PLAYER_ROWS.get((self._path, self._sig, args[0], as_of))
            if page is not None:
                return page.get(args[1], ())
        return self._history.store._latest_rows(con, kind, where, args, as_of, limit, *extra, **kw)


def _resolver(history, sport, matches, links):
    """Memoize only the exact soccer identity for sibling markets in THIS snapshot.

    Resolve every changed team, alias, kickoff, roster, competition or player
    separately. A keeper pair never borrows an individual's match. No box,
    price, stat, scope or history window is shared by this cache.
    """
    if sport != "soccer":
        return lambda o: history.resolve(o, matches, links)
    near = history.kickoff_filter(matches)
    memo = {}
    fields = ("sport","platform","event_id","player_id","player","team","teams","role",
              "team_aliases","team_names","start","competition","competition_code")

    def one(offer):
        if offer.get("stat") == "goalie_saves_combo":
            return None
        token = json.dumps([offer.get(k) for k in fields], separators=(",", ":"))
        if token not in memo:
            value = history.resolve(offer, near(offer["start"]), links)
            if len(memo) >= 2048 or len(token) > 2048:
                return value
            memo[token] = value
        return dict(memo[token]) if memo[token] else None

    return one


def _recovered_members(unique, previous, active, resolve, until=None):
    """Find stored misses that the current in-memory roster can now resolve.
    No I/O and no assignment from a sibling. Recheck within a bounded fraction
    of the refresh budget so a partial pass doesn't skip new offers.
    """
    retry = set()
    candidates = [k for k in unique if k in active and k in previous and not previous[k].get('identity')]
    for k in sorted(candidates, key=lambda k: (previous[k].get('checked_at', ''), k)):
        if until is not None and time.monotonic() >= until:
            break
        try:
            if resolve(unique[k]):
                retry.add(k)
        except (AttributeError, ValueError, KeyError, TypeError, OverflowError):
            continue
    return retry


def _recovered_draws(unique, previous, active, members, links, until):
    """Retry previously withdrawn member offers only after fresh draw proof.

    Ordering only. The normal worker rechecks the exact identity and reads
    current history before publishing. A skipped row remains withdrawn.
    """
    if not links:
        return set()
    candidates = {k for k in active if (previous.get(k) or {}).get("draw_withdrawn")}
    return _recovered_members(unique, previous, candidates,
                              lambda o: links.lookup(o, members.get(key(o))), until)


def _checked_paths(root, history):
    """Per publish only. Keep the cross-tour checks, including on a changed DB or WAL."""
    from .expansion import isolated_database, COMPETITIONS
    verified = {}
    root = Path(root).resolve()

    def checked(name):
        sport, _ = COMPETITIONS[name]
        path = root / sport / name / 'canonical.db'
        signature = history._file_signature(path)
        if verified.get(name) != signature:
            actual = isolated_database(root, name)
            if actual != path:
                raise ValueError("competition store path changed")
            if signature == history._file_signature(path):
                verified[name] = signature
            else:
                verified.pop(name, None)
        return path
    return checked


TWIN_STATS = ('games_won', 'games_played', 'sets_won', 'sets_played', 'tie_breakers_played')   # ESPN set scores
TWIN_PROBE = 'games_played'


def _tour_twin_identity(history, offer, matches, identity, checked, memo=None, previous=None):
    """fix-expid-1220 (sweep 2026-12-20 ST-3, history.ud_tour_twin_on): an Underdog WTA 125K / ATP Challenger line resolves
    to the 365Scores store only, where e.g. Alexandrova had 4 stored matches ('Under 5 player matches', no chance) while
    PrizePicks read the same match from the ESPN tour store (L10 10, graded). The tour store's identity of the SAME match
    (history.tour_twin: exact pair, one answer, starts <= 30 min apart) is taken for:
      * a line with no 365Scores answer at all (the tour answer is the only identity);
      * a set-score line (TWIN_STATS: the tour store's own ESPN rows, which settle every match it lists) of a player whose
        365Scores identity holds under MIN_GAMES readable past matches (TWIN_PROBE games_played; readable = a forecast
        input row) while the tour store holds more. Decided once per (365Scores event, player), so all of one player's
        set-score lines of a match move together. Such a player's lines already show no chance on member pages; a player
        with MIN_GAMES+ readable 365Scores matches keeps his identity, so no shown chance moves.
    Aces / double faults / break points (theScore rows in the tour store) and component lines keep the resolve answer.
    A read failure never moves a line (transient-failure rule): it keeps the identity its last research entry held
    (`previous`) when that was this tour-store twin, otherwise the resolve answer; a failed decision is not memoised."""
    twin = None
    try:
        twin = history.tour_twin(offer, matches, identity)
        if not twin:
            return identity
        if identity is None:
            return twin
        if offer.get('stat') not in TWIN_STATS:
            return identity
        token = (identity['event_id'], identity['player_id'], twin['event_id'], twin['player_id'])
        if memo is not None and token in memo:
            return twin if memo[token] else identity
        from .contracts import parse_utc
        from .expansion_forecasts import MIN_GAMES, forecast_inputs
        inputs = forecast_inputs()
        before = parse_utc(min(now_utc(), offer['start'], key=parse_utc)).replace(second=0, microsecond=0)
        before = before.isoformat().replace('+00:00', 'Z')

        def count(ident):
            path = checked(ident['competition'])
            games = history.history_games(str(path), history._file_signature(path), ident['player_id'],
                                          TWIN_PROBE, 'full_game', before)
            return sum((ident['competition'], g.get('source'), TWIN_PROBE) in inputs for g in games)
        own = count(identity)
        move = own < MIN_GAMES and count(twin) > own
        if memo is not None:
            memo[token] = move
        return twin if move else identity
    except (OSError, ValueError, KeyError, TypeError, history.sqlite3.Error):
        held = isinstance(previous, dict) and isinstance(twin, dict) and all(
            previous.get(k) == twin.get(k) for k in ('competition', 'event_id', 'player_id'))
        return twin if held else identity


def _other_competition_games(checked, index, identity, offer, scope, component, before, catalogs, history):
    """xc-1 (expansion_forecasts.xcomp_on, worker only): this exact ESPN player's games in the OTHER stored soccer
    competitions the history job's player-competitions.json lists for him, each enriched like the fixture's own games
    and tagged with its competition. Only competitions with a forecast input row for this stat are read (the rest would
    be weight 0). -> games, newest first."""
    from .expansion_forecasts import FORECAST_INPUTS, forecast_inputs
    from .expansion_formats import context as match_context
    from .expansion_stats import games as component_games
    own, player = identity['competition'], identity['player_id']
    rows = forecast_inputs() if component else FORECAST_INPUTS
    usable = {c for c, _, st in rows} if component else {c for c, _, st in rows if st == offer['stat']}
    out = []
    for comp in index.get(player) or ():
        if comp == own or comp not in usable:
            continue
        path = checked(comp)
        if not path.exists():
            continue
        if comp not in catalogs:
            catalog = path.parent / 'matches.json'
            catalogs[comp] = (json.loads(catalog.read_text(encoding='utf-8'))
                              if catalog.exists() and catalog.stat().st_size <= 5_000_000 else {})
        if component:
            signature = history._file_signature(path)
            with _research_reader(history, path, signature) as con:
                games = component_games(con, _MemoStore(history, path, signature), offer, player, before, catalogs[comp])
        else:
            games = history.history_games(str(path), history._file_signature(path), player, offer['stat'], scope, before)
        for game in games:
            past = catalogs[comp].get(game['event_id'], {})
            team = next((p.get('team_id') for p in past.get('players', []) if p['id'] == player), None)
            others = [p['name'] for p in past.get('participants', []) if p['id'] != (team or player)]
            out.append({**game, 'opponent': others[0] if len(others) == 1 else '',
                        'best_of': match_context(comp, past).get('best_of'), 'surface': past.get('surface'),
                        'match': ' vs '.join(p['name'] for p in past.get('participants', [])), 'competition': comp})
    return sorted(out, key=lambda g: g['date'], reverse=True)


def with_borrowed(own, foreign, limit=20):
    """xc-1: the fixture competition's games plus the newest borrowed ones up to `limit`, newest first. Only the
    borrowed list is cut, so an own-competition game is never pushed out by a newer borrowed one. Pure."""
    return sorted(list(own) + list(foreign)[:max(0, limit - len(own))], key=lambda g: g['date'], reverse=True)


RECHECK_S = 600          # sg-fair: a resolved, error-free entry checked within 10 minutes is carried, not re-read
COMPONENT_SHARE = 0.35   # sg-fair: the component-model queue's share of research time while both queues have work


def _fresh(entry, now_ts, recheck_s=None):
    """sg-fair: True for an entry that resolved its identity, read without an error and was checked less than
    RECHECK_S ago (an unresolved or failed entry is cheap and retried every run)."""
    from .contracts import parse_utc
    if (not entry.get('identity') or entry.get('error') or entry.get('stats_complete') is False   # hc-1 B3: retried every run
            or not entry.get('checked_at')):
        return False
    try:
        age = now_ts - parse_utc(entry['checked_at']).timestamp()
    except (TypeError, ValueError):
        return False
    return 0 <= age < (RECHECK_S if recheck_s is None else recheck_s)


def publish(sport, budget_s=20, results_at=None):
    """Research for every board offer of the sport -> research.json (worker only). sg-fair: event lookups are memoised
    for this run only (expansion_history._event) and the memo is dropped when it ends."""
    from . import expansion_history as history
    history._EVENTS_ON[0] = True
    try:
        return _publish(sport, budget_s, results_at)
    finally:
        history._EVENTS_ON[0] = False
        history._EVENTS.clear()
        history.close_research_readers()


def history_point_for(offer, entry):
    """Verified period only. Never use a component, inferred zero or regulation log as an extra-time total."""
    import history_point
    from . import expansion_scope
    from .expansion_forecasts import REGULATION_LEAGUES
    identity = entry.get('identity') or {}
    games = entry.get('games') or []
    if not identity.get('event_id') or not games or entry.get('doubles') or entry.get('error'):
        return None
    scope = offer.get('scope')
    if offer.get('sport') == 'soccer' and scope == 'full_game':
        scope = 'regulation'
        if (identity.get('competition') not in REGULATION_LEAGUES and
                expansion_scope.settlement(offer['platform'], (entry.get('scope_rule') or {}).get('extra_time'), offer) != scope):
            return None
    if entry.get('scope') != scope or any(g.get('competition') for g in games):
        return None
    if offer.get('sport') == 'tennis':
        fmt = (entry.get('context') or {}).get('best_of') or (entry.get('format_rule') or {}).get('best_of')
        if fmt not in (3,5) or any(g.get('best_of') != fmt for g in games):
            return None
    samples = ((g.get('event_id'),g.get('date'),g.get('value')) for g in games)
    return history_point.estimate(samples, identity['event_id'], before=entry.get('checked_at'))


def _tennis_player_log(offer, checked, catalogs, ramps, now, registry=None, link=None):
    """An athlete's prior tour results only. Never make an unlisted draw a fixture.
    link: the receipt of tennis_name_links for a player without a reviewed or confirmed id."""
    from offer_contracts import tennis_player_log
    from . import expansion_history as history, expansion_ingest as ingest, expansion_stats
    from .contracts import parse_utc
    player = tennis_player_log.named(offer, link) if link else tennis_player_log.athlete(offer)
    if link and not player:
        return
    evidence = registry.proofs(offer) if registry and not player else ()
    if not player and (len(evidence) < 2 or offer.get("player_id") in tennis_player_log._PLAYERS):
        return
    tour = (player or evidence[0]["athlete"])[:3]
    when = parse_utc(now)
    if (not 0 <= (when - parse_utc(offer["observed_at"])).total_seconds() < 300
            or parse_utc(offer["start"]) <= when
            or (ramps is not None and ingest.incomplete(ramps, tour))):
        return
    path = checked(tour)
    if tour not in catalogs:
        catalog = path.parent / "matches.json"
        catalogs[tour] = json.loads(catalog.read_text(encoding="utf-8")) if (
            catalog.exists() and catalog.stat().st_size <= 5_000_000) else {}
    fixtures = catalogs[tour]
    signature = history._file_signature(path)
    proof = None
    if not player:
        from . import tennis_research_links
        if time.monotonic() >= registry.deadline:
            return
        candidate = evidence[0]["athlete"]
        finals = history.history_games(str(path), signature, candidate, "games_won", "full_game", now)
        proof = tennis_research_links.confirmed(offer, evidence, fixtures, when.timestamp(), finals)
        player = tennis_player_log.athlete(offer, proof, when.timestamp())
        if not player or time.monotonic() >= registry.deadline:
            return
    first_sets = {}
    if offer["scope"] == "set1":
        # Full-match rows prove the player. They cannot answer a set market.
        # Read the independently stored first-set observations for this ID.
        if not proof:
            return
        totals = {g["event_id"]: g for g in finals}
        rows = history.history_games(str(path), signature, player, "games_won", "set1", now)
    elif offer["stat"] == "fantasy_tennis":
        with _research_reader(history, path, signature) as con:
            rows = expansion_stats.games(con, _MemoStore(history, path, signature), offer, player, now, fixtures)
    elif proof and offer["stat"] == "games_won":
        rows = finals
    else:
        rows = history.history_games(str(path), signature, player, offer["stat"], "full_game", now)
    verified = []
    for g in rows:
        match = fixtures.get(g["event_id"]) or {}
        people = match.get("participants") or []
        if (match.get("status") != "final" or match.get("competition") != tour
                or match.get("source_status") not in (None, "STATUS_FINAL")
                or match.get("doubles") or match.get("is_double") or match.get("canceled")
                or match.get("known_at") and parse_utc(match["known_at"]) > when
                or match.get("start") != g["date"] or match.get("event_id") != g["event_id"]
                or len(people) != 2 or not match.get("set_scores")
                or {p["id"] for p in people} != set(match["set_scores"])):
            continue
        me = [p for p in people if p["id"] == player and p["name"] == offer["player"]]
        other = [p for p in people if p["id"] != player]
        if (len(me) != 1 or len(other) != 1 or not tennis_player_log._TOUR_PLAYER.fullmatch(other[0]["id"])
                or not other[0]["id"].startswith(tour + ":") or not tennis_player_log.full_name(other[0]["name"])):
            continue
        if offer["scope"] == "set1":
            total = totals.get(g["event_id"])
            if (not total or total["date"] != g["date"] or total["source"] != "espn"
                    or not tennis_player_log.first_set_final(match)
                    or not parse_utc(g["date"]) < parse_utc(total["known_at"]) <= when):
                continue
            rival = other[0]["id"]
            scores = match["set_scores"]
            card = [rival, scores[player], scores[rival], total["value"]]
            if not tennis_player_log.verified_first_set(g, card, player):
                continue
            first_sets[g["event_id"]] = card
        verified.append(dict(g, opponent=other[0]["name"]))
    block = dict(athlete=player, as_of=now, binding=expansion_context.binding(offer), games=verified)
    if first_sets:
        if len(json.dumps(first_sets)) > 4096:
            return
        block["first_sets"] = first_sets
    if proof:
        block["proof"] = proof
    if link:
        block["name_link"] = link
    if tennis_player_log.games(offer, block, when.timestamp()):
        if offer.get("stat") == "games_played":
            from offer_contracts import tennis_score_log
            tennis_score_log.retain(offer, block, fixtures)
        return block


def _finish_tennis_logs(waiting, players, members, protected, checked, catalogs, ramps, deadline):
    """Use only spare time after every market has had its turn.

    A slow local disk can use the whole draw allowance halfway through the
    regular slate. Only finish *unattempted* reads for reviewed singles IDs.
    Never carry a prior read, re-run a failed check, or turn a player into
    a fixture. Dynamic identities still require the ordinary registry pass.
    """
    if not waiting or os.getenv("SPORTS_TENNIS_FINISH_LOGS", "1") != "1":
        return 0
    from . import expansion_history as history
    from .contracts import parse_utc
    from offer_contracts import tennis_player_log
    until = min(deadline - .25, time.monotonic() + 2.5)
    filled = 0
    for k in waiting:
        if time.monotonic() >= until:
            break
        o, entry = members.get(k), players.get(k)
        if not o or not entry or k in protected or any(entry.get(v) for v in (
                'identity', 'error', 'doubles', 'games', 'schedule_history', 'draw_withdrawn', 'athlete_log')):
            continue
        try:
            if not tennis_player_log.athlete(o) or entry.get("fixture_binding") != expansion_context.binding(o):
                continue
            block = _tennis_player_log(o, checked, catalogs, ramps, now_utc())
            if (block and time.monotonic() < until
                    and tennis_player_log.games(o, block, parse_utc(now_utc()).timestamp())):
                players[k] = dict(entry, athlete_log=block)
                filled += 1
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
            continue
    return filled


def _finish_tennis_breaks(unique, players, members, protected, checked, deadline, ramps=None):
    """After regular research, add only matching local singles serve boxes."""
    from offer_contracts import tennis_score_log as score
    from . import expansion_history as history, expansion_ingest as ingest
    until = min(deadline - .25, time.monotonic() + .25)
    for k, o in unique.items():
        if time.monotonic() >= until:
            break
        if o.get("stat") != "breakpoints_won" or k in members or k in protected:
            continue
        try:
            sibling = key(dict(o, stat="games_played"))
            anchor = members.get(sibling)
            entry = players.get(sibling) or {}
            if not anchor or sibling in protected:
                continue
            now = score.stamp(now_utc())
            pid = score.break_player(o, players.get(k, {}), anchor, entry, now)
            if not pid or (ramps is not None and ingest.incomplete(ramps, pid[:3])):
                continue
            block = entry["athlete_log"]
            path = checked(pid[:3])
            rows = history.history_games(str(path), history._file_signature(path), pid,
                                         "breakpoints_won", "full_game", block["as_of"])
            boxes = score.serve_boxes(anchor, block, rows, now)
            if boxes and time.monotonic() < until:
                players[sibling] = dict(entry, athlete_log=dict(block, serve_breaks=boxes))
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
            continue


def _finish_challenger_logs(offers, members, active, players, protected, checked, catalogs, ramps, deadline):
    """Use spare worker time only. Never give the ITF listing a fixture identity."""
    from offer_contracts import tennis_challenger_log as log
    from . import expansion_history as history, expansion_ingest as ingest
    from . import tennis_challenger_recheck as recheck
    from .contracts import parse_utc
    until = min(deadline - .1, time.monotonic() + .75)
    proofs = {}
    if ramps is not None and ingest.incomplete(ramps, log.LEVEL):
        return proofs
    for k, o in members.items():
        if time.monotonic() >= until:
            break
        entry, player = players.get(k), log.athlete(o)
        if (not player or not entry or k not in active or k in protected or entry.get("scope") != "set1"
                or entry.get("fixture_binding") != expansion_context.binding(o)
                or any(entry.get(f) for f in ("identity", "error", "games", "doubles", "draw_withdrawn",
                                               "schedule_history", "athlete_log"))):
            continue
        # Do not use a reviewed ID if this edition of the slate contradicts
        # its full name or if two IDs claim the same provider player.
        if any((v.get("player_id") == o["player_id"]) != (v.get("player") == o["player"])
               for v in offers if v.get("platform") == "underdog"):
            continue
        try:
            now = now_utc()
            when = parse_utc(now)
            if not 0 <= (when - parse_utc(o["observed_at"])).total_seconds() < 300 or parse_utc(o["start"]) <= when:
                continue
            path = checked(log.LEVEL)
            if log.LEVEL not in catalogs:
                catalog = path.parent / "matches.json"
                catalogs[log.LEVEL] = json.loads(catalog.read_text(encoding="utf-8")) if (
                    catalog.is_file() and catalog.stat().st_size <= 5_000_000) else {}
            if not catalogs[log.LEVEL] or time.monotonic() >= until:
                continue
            signature = history._file_signature(path)
            sets = history.history_games(str(path), signature, player, "games_won", "set1", now)
            if not sets or time.monotonic() >= until:
                continue
            totals = history.history_games(str(path), signature, player, "games_won", "full_game", now)
            block = log.collect(o, catalogs[log.LEVEL], sets, totals, now)
            if block and time.monotonic() < until:
                players[k] = dict(entry, athlete_log=block)
                if len(proofs) < 2:
                    proofs[k] = recheck.evidence(o, block, catalogs[log.LEVEL], sets, totals)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
            continue
    return proofs


def _athlete_log_count(live, members, players, now):
    """Current card-only singles history, separate from verified fixture samples."""
    from offer_contracts import tennis_player_log
    count = 0
    for k in live:
        entry, offer = players[k], members.get(k)
        if (not offer or not entry.get('athlete_log') or any(entry.get(f) for f in
                ('identity', 'games', 'error', 'draw_withdrawn', 'schedule_history'))):
            continue
        if tennis_player_log.games(offer, entry['athlete_log'], now):
            count += 1
    return count


def _publish(sport, budget_s=20, results_at=None):
    from . import expansion_history as history
    from .contracts import parse_utc
    from .expansion_formats import context as match_context, tour_rule
    from . import expansion_scope, tennis_schedule
    batch_tennis = sport == "tennis" and os.getenv("SPORTS_TENNIS_PAGE_READ_1213","1") == "1"
    from types import SimpleNamespace
    deadline = time.monotonic() + budget_s
    code, board = boards.board(SimpleNamespace(query={'sport': sport}))
    if code != 200:
        return {'state': 'quotes_unavailable'}
    prior = saved(sport)
    previous = prior.get('players', {})
    half_logs = {}
    half_pages = {}
    half_checked = set()
    half_restored = half_errors = 0
    prior_halves = prior.get("soccer_first_half") if sport == "soccer" else None
    previous_events = prior.get('events') or {}
    lineups = {}
    from . import player_research_lineups
    show_lineups = sport == 'soccer' and player_research_lineups.enabled()
    players, unique, fact_cache, catalogs = {}, {}, {}, {}
    formats = {}
    stages = None
    bindings, conflicts = {}, set()
    for offer in board['offers']:
        k = key(offer)
        fingerprint = expansion_context.binding(offer)
        if bindings.setdefault(k, fingerprint) != fingerprint:
            conflicts.add(k)
        unique.setdefault(k, offer)
    # The retained provider slate is wider than board['offers']. Resolve only
    # the additional visible groups through this same budgeted reader. They
    # never join active_keys, quote publication, forecasts or settlement.
    front = {}
    if sport == "soccer" and time.monotonic() < deadline:
        from . import soccer_ladder_history
        front = soccer_ladder_history.candidates(boards.root(sport), board, previous, bindings,
                                                 parse_utc(now_utc()).timestamp())
        # A temporarily parked standard market retains the full sheet. Never
        # replace it with the smaller, display-only evidence of an alternate.
        front = {k: o for k, o in front.items() if not (previous.get(k) or {}).get("_member_start")}
        prior_front = prior.get("ladder_players")
        if front and isinstance(prior_front, dict):
            previous = dict(previous)
            for k in front:
                if k not in previous and isinstance(prior_front.get(k), dict):
                    previous[k] = prior_front[k]
        for k, offer in front.items():
            bindings[k] = expansion_context.binding(offer)
            unique[k] = offer
    # The source can change an opponent while retaining the event/player
    # IDs. Discard the previous binding even if the read budget runs out.
    previous = {k: v for k, v in previous.items()
                if k not in bindings or (k not in conflicts and v.get("fixture_binding") == bindings[k])}
    for k in conflicts:
        unique.pop(k)
    from .expansion_stats import model_of, history_scope, games as component_games
    # sg-fair (soccer-grades-1120): research is shared fairly. Before, count-model offers always went first and could
    # use the whole budget run after run, so component-model offers (fantasy scores, shots assisted, ...) never got a
    # research entry and never a letter. Now: (1) an entry that resolved its identity without an error and was checked
    # less than RECHECK_S ago is carried as is (it costs nothing); (2) the rest form two queues, count and component,
    # each least-recently-checked first (never-checked first); (3) the component queue gets COMPONENT_SHARE of the time
    # spent while both queues have work, and either queue takes all the time when the other one is empty.
    # A carried entry also needs the SAME inputs it was read from (research-carry.json: the signature of its
    # competition store + catalog, stages.json for soccer, doubles-matches.json for a pair) - new results, new stage
    # evidence or a new fixture state re-read it at once.
    now_ts = parse_utc(now_utc()).timestamp()
    root = boards.root(sport)
    checked = _checked_paths(root.parent, history)
    carry_path = root / 'research-carry.json'
    try:
        old_sigs = json.loads(carry_path.read_text(encoding='utf-8')) if carry_path.stat().st_size <= 1_000_000 else {}
        old_sigs = old_sigs if isinstance(old_sigs, dict) else {}
    except (OSError, ValueError):
        old_sigs = {}
    new_sigs, sig_cache = {}, {}
    from . import expansion_ingest as ingest
    ramps = ingest.load(root) if ingest.on() else None   # ir-1: collector-declared ramps (None: rollback, rows as before)

    def input_sig(identity, pair):
        if not identity:
            return None
        name = 'doubles' if pair else identity.get('competition')
        if name not in sig_cache:
            try:
                if pair:
                    files = [root / 'doubles-matches.json']
                else:
                    db = checked(name)
                    files = [db, Path(str(db) + '-wal'), db.parent / 'matches.json'] + (
                        [root / 'stages.json'] if sport == 'soccer' else [])
                sig_cache[name] = '|'.join(f'{f.stat().st_mtime_ns}:{f.stat().st_size}' if f.exists() else '-'
                                           for f in files)
                if sport == 'tennis' and name in ('atp_challenger', 'wta125') and history.tennis_names_1213():
                    sig_cache[name] += '|pairs1213'
                if sport == 'soccer' and history.fm_zero_fill_on():
                    sig_cache[name] += '|fmz1'          # fm-zero-1: flipping the flag re-reads carried entries at once
                if sport == 'tennis' and history.tennis_history_depth_on():
                    sig_cache[name] += '|thd1'          # th-depth-1: same
                    if not pair and name in history.FORMAT_COMPETITIONS:
                        formats_file = db.parent / history.FORMAT_FILE
                        if formats_file.is_file():
                            info = formats_file.stat()
                            sig_cache[name] += f'|formats:{info.st_mtime_ns}:{info.st_size}'
                if sport == 'soccer' and name in ('ksa.1', 'ita.1', 'esp.1', 'eng.league_cup') and os.environ.get('SOCCER_CLOCK_LINKS_1215', '1') == '1':
                    sig_cache[name] += '|kickoff1'
                if sport == 'soccer' and _gated_links_on() and _coverage_on():
                    sig_cache[name] += '|hc1'           # hc-1 B1: turning it on or off re-reads carried entries at once
                if ramps is not None and ingest.incomplete(ramps, name):
                    # ir-1: an open ramp's sources; its completion (or the rollback) re-reads carried entries at once
                    sig_cache[name] += '|ir1:' + ','.join(sorted(ingest.incomplete(ramps, name)))
            except (OSError, KeyError, ValueError):
                sig_cache[name] = None
        return sig_cache[name]

    from .expansion_forecasts import xcomp_applies, xcomp_on
    xc_index = history.load_player_competitions(root) if sport == 'soccer' and xcomp_on() else None

    def xc_target(identity):
        """xc-1 reads other stores only for a fixture whose competition passed the walk-forward."""
        return xc_index is not None and bool(identity) and xcomp_applies(identity.get('competition'))

    def entry_sig(identity, pair):
        """input_sig, plus (xc-1 on) the signature of every other store listed for this player: a new result there
        re-reads the entry. Flag off: exactly input_sig."""
        sig = input_sig(identity, pair)
        if sport == "soccer" and sig and identity and _gated_links_on():
            from . import soccer_club_cursor as clubs
            if identity.get("player_id") in clubs.PLAYERS:
                try:
                    sig += "|club:" + str((root / clubs.FILE).stat().st_mtime_ns)
                except OSError:
                    return None
        if sig is None or pair or not xc_target(identity):
            return sig
        others = [c for c in xc_index.get(identity.get('player_id')) or () if c != identity.get('competition')]
        return sig + '|xc1' + ''.join(f"|{c}:{input_sig({'competition': c}, False) or '-'}" for c in others)

    queues = {False: [], True: []}
    # Standard member lines get the first half of this bounded run. The other
    # half keeps the existing oldest-checked rotation, so thousands of alternate
    # markets cannot delay the member board indefinitely, or be starved by it.
    member_starts = {k: v['_member_start'] for k, v in previous.items()
                     if isinstance(v.get('_member_start'), str) and v['_member_start'] > now_utc()}
    current_starts = {key(o): o['start'] for o in board['offers']
                   if (o.get('variant') == 'standard' or
                       (o.get('platform') == 'underdog' and o.get('variant') == 'balanced'))
                   and o.get('start', '') > now_utc()}
    member_starts.update(current_starts)
    active_keys = set(current_starts) - conflicts
    matches_path = boards.root(sport) / 'current-matches.json'
    try:
        st = matches_path.stat()
        matches = history._matches(str(matches_path), st.st_mtime_ns, st.st_size) if st.st_size <= 3_000_000 else []
    except (OSError, ValueError):
        matches = []
    draw_links = None
    name_pairs = []
    if sport == 'tennis':
        from . import tennis_draw_links
        # A dynamic log needs a fresh conflict check even on a budget-limited pass.
        named_logs = {k: v["athlete_log"] for k, v in previous.items()
                      if isinstance(v.get("athlete_log"), dict) and v["athlete_log"].get("name_link")}
        previous = {k: ({n: x for n, x in v.items() if n != "athlete_log"}
                        if isinstance(v.get("athlete_log"), dict) and (v["athlete_log"].get("proof")
                            or v["athlete_log"].get("name_link")
                            or v["athlete_log"].get("competition") == "atp_challenger") else v)
                    for k, v in previous.items()}
        members = {key(o):o for o in board["offers"] if o.get("variant") in ("standard", "balanced")}
        draw_links = tennis_draw_links.checked(board["offers"], matches, now_utc())
        protected = {k for k, v in previous.items() if v.get("current_draw_link") or v.get("draw_withdrawn")}
        previous = tennis_draw_links.recheck(previous, unique, members, draw_links)
    member_keys = set(member_starts)
    # A rate-limited quote refresh must not erase built research for a future fixture.
    # attach() still requires a current offer; this carries no quote or forecast forward.
    for k in member_keys - unique.keys():
        if k in previous:
            players[k] = previous[k]
            if k in old_sigs:
                new_sigs[k] = old_sigs[k]
    member_deadline = time.monotonic() + max(0, budget_s) / 2
    # After a large fixture rebind, favour never-read member markets within
    # the same deadline. Leave the last 15% for never-read alternates.
    recovering = (sport == 'soccer' and len(active_keys - previous.keys()) >= 100
                  and os.getenv('SPORTS_SOCCER_RECOVERY_1226', '1') == '1')
    read_stats = history.research_stats
    if recovering:
        from collections import Counter
        from functools import partial
        read_stats = partial(read_stats, keep_previous=True)
        member_deadline = deadline - max(0, budget_s) * .15
        def sibling(o):
            return tuple(str(o.get(x) or '') for x in ('start', 'platform', 'event_id', 'player_id'))
        sizes = Counter(sibling(unique[k]) for k in active_keys - previous.keys())
        peers = {}
        if os.getenv('SPORTS_SOCCER_WARM_MARKETS_1226', '1') == '1':
            # A label only narrows the queue scan. The fresh resolver below
            # must independently confirm the exact player, fixture and league.
            def peer_label(o):
                return o.get('start'), history.normalized(o.get('player'))
            for k in sorted(active_keys - previous.keys()):
                if bindings.get(k):
                    peers.setdefault(peer_label(unique[k]), []).append(k)

    def next_market(k):
        # Keep oldest-checked fairness. For new soccer lines work through
        # related stats together while the same player's rows are in memory.
        o = unique[k]
        group = tuple(str(o.get(x) or '') for x in ('start', 'event_id', 'player_id')) if sport == 'soccer' else ()
        if recovering:
            # Ordering only. Verify each market independently below.
            start, book, event, player = actor = sibling(o)
            group = (k not in previous and k in active_keys, start,
                     -sizes[actor] if k not in previous else 0, book, event, player)
        return previous.get(k, {}).get('checked_at', ''), k in front, group, k

    for k in sorted(unique, key=next_market):
        old = previous.get(k)
        # Try to refresh short alternate evidence with one pass to spare.
        # A missed pass never advances its existing checked_at or expiration.
        if (old is not None and _fresh(old, now_ts, RECHECK_S // 2 if k in front else None)
                and not tennis_schedule.time_changed(unique[k], old)):
            sig = entry_sig(old.get('identity'), bool(old.get('doubles')))
            if sig is not None and old_sigs.get(k) == sig:
                players[k] = old
                if isinstance(prior_halves, dict) and k in prior_halves:
                    old_half = prior_halves[k]
                    # Later observations must be checked against the current
                    # final again even if the player database is unchanged.
                    if (isinstance(old_half, dict) and isinstance(old_half.get("rows"), list)
                            and old_half["rows"] and all(isinstance(row, list) and len(row) == 3
                                                         for row in old_half["rows"])):
                        half_logs[k] = old_half
                new_sigs[k] = sig
                continue
        queues[model_of(unique[k]) is not None].append(k)
    spent = {False: 0.0, True: 0.0}
    context_cache = {}
    from . import expansion_doubles as doubles
    doubles_fixtures = doubles.load(boards.root(sport)) if sport == 'tennis' else {}
    links = None
    if sport == 'soccer':
        from .expansion_squads import load as load_links
        links = load_links(boards.root(sport))          # sg-squads: {} when the file is absent -> resolve as before
    resolve = _resolver(history, sport, matches, links)
    twin_memo = {}                                       # ST-3: one tour-store decision per (365Scores event, player)
    draw = None
    if sport == "tennis" and tennis_schedule.enabled() and matches:
        draw = tennis_schedule.players(board["offers"], matches, now_utc())
    draw_left = min(2.5, max(0, budget_s) * .125)
    deferred_logs = []
    after_deadline = 0
    # First serve never-read markets across BOTH queues. Reserving a
    # fraction for components must not repeatedly refresh known count rows
    # ahead of a component nobody has seen (or vice versa). After the member
    # window the same rotation also includes alternates.
    unseen = {g: set(q).difference(previous) for g, q in queues.items()}
    new_members = {g: active_keys & v for g, v in unseen.items()}
    recovered = set()
    # No fixture means no possible resolution. An empty or delayed schedule
    # must not spend the first-read budget trying old identities again.
    if sport == 'soccer' and matches and history.verified_roster_links():
        recovered = _recovered_members(unique, previous, active_keys, resolve,
                                       min(member_deadline, time.monotonic() + min(0.75, max(0, budget_s) / 10)))
    elif sport == "tennis" and draw_links:
        recovered = _recovered_draws(unique, previous, active_keys, members, draw_links,
                                     min(member_deadline, time.monotonic() + min(.75, max(0, budget_s) / 10)))
    # Recovered identities join never-read members ahead of routine refreshes.
    # Keep first reads ahead of the previously attempted rows in either queue.
    for g in queues:
        new_members[g].update(k for k in queues[g] if k in recovered)
    warm, warm_until = [], 0
    # An already-read visible alternate otherwise sits behind the stale full
    # sheets of every other market even after its 10-minute deadline. Give
    # it a bounded share of the alternate window only after first reads.
    due_front = [k for k in sorted(front, key=next_market, reverse=True)
                 if k in previous and k not in players]
    front_spent = 0.
    front_group, front_hits, front_stats = None, 0, {}
    while queues[False] or queues[True]:
        member_window = time.monotonic() < member_deadline
        waiting = new_members if member_window else unseen
        if bool(waiting[False]) != bool(waiting[True]):
            group = bool(waiting[True])
        elif queues[False] and queues[True]:
            group = spent[True] < COMPONENT_SHARE * (spent[True] + spent[False])
        else:
            group = bool(queues[True])
        position = 0
        if member_window:
            wanted = new_members[group] or active_keys
            position = next((i for i, candidate in enumerate(queues[group]) if candidate in wanted), 0)
            while warm and time.monotonic() < warm_until:
                peer = warm.pop()
                g = model_of(unique[peer]) is not None
                if peer in new_members[g]:
                    group, position = g, queues[g].index(peer)
                    break
        if (due_front and not recovering and not member_window
                and front_spent < budget_s * .2 and not (unseen[False] or unseen[True])):
            if front_group is None:
                # Charge the grouped archive read to the same count queue
                # and alternate share. Reserve half for individual checks.
                started = time.monotonic()
                until = min(deadline, started + (budget_s * .2 - front_spent) / 2)
                front_group = soccer_ladder_history.refresh_group(
                    (p for p in reversed(due_front) if p not in players), front, previous,
                    resolve, checked, matches, now_utc(), until, time.monotonic, stats=front_stats)
                if front_group:
                    # Pop completed series before a cold fallback can use up
                    # the alternate share. Keep the original order within each.
                    due_front.sort(key=front_group.__contains__)
                elapsed = time.monotonic() - started
                front_spent += elapsed
                spent[False] += elapsed
            while due_front:
                peer = due_front.pop()
                g = model_of(unique[peer]) is not None
                if peer in queues[g]:
                    group, position = g, queues[g].index(peer)
                    break
        k = queues[group].pop(position)
        unseen[group].discard(k)
        new_members[group].discard(k)
        if time.monotonic() >= deadline:
            after_deadline += 1
            if k in previous:
                players[k] = previous[k]
                if k in old_sigs:
                    new_sigs[k] = old_sigs[k]
            continue
        started = time.monotonic()
        offer = unique[k]
        if sport == 'tennis' and doubles.is_pair(offer):
            # doubles-1: a pair line - fixture from doubles-matches.json, no singles store read (expansion_doubles)
            sig = input_sig(True, True)
            players[k] = doubles.facts(offer, doubles_fixtures, now_utc())
            if sig is not None:
                new_sigs[k] = sig
            spent[group] += time.monotonic() - started
            continue
        identity = resolve(offer)
        twin_on = sport == 'tennis' and offer.get('platform') == 'underdog' and history.ud_tour_twin_on()
        if twin_on and identity:
            identity = _tour_twin_identity(history, offer, matches, identity, checked, twin_memo,
                                           (previous.get(k) or {}).get('identity'))
        current_draw = False
        if not identity and draw_links and k in active_keys:
            identity = draw_links.lookup(offer, members.get(k))
            current_draw = bool(identity)
        if twin_on and not identity:
            # ST-3 review: the tour store answers a line with no identity only after the current-draw link found none,
            # so a draw-linked 365Scores line (which can already show a chance) is never re-keyed
            identity = _tour_twin_identity(history, offer, matches, None, checked, twin_memo)
        sig = entry_sig(identity, False)                 # read BEFORE the store is read: a later write re-reads it
        if sig is not None:
            new_sigs[k] = sig
        scope = 'regulation' if sport == 'soccer' and offer['scope'] == 'full_game' else offer['scope']
        component = model_of(offer)
        if component:
            scope = history_scope(offer)
        deep = (sport == 'tennis' and offer['scope'] == 'full_game' and not component
                and history.tennis_history_depth_on())
        entry = {'identity': identity, 'scope': scope, 'games': [], 'checked_at': now_utc()}
        if current_draw:
            entry["current_draw_link"] = tennis_draw_links.context(offer)
        if not identity and draw and k in active_keys and not component and draw_left > 0:
            # Never put a provisional event or previous match in the forecast fields.
            t_draw = time.monotonic()
            try:
                # A demon can precede a regular line under the same research key.
                member = members.get(k, offer)
                target = draw.candidate(member)
                if target and not (ramps is not None and ingest.incomplete(ramps,target["competition"])):
                    comp = target["competition"]
                    path = checked(comp)
                    if comp not in catalogs:
                        catalog = path.parent / 'matches.json'
                        catalogs[comp] = json.loads(catalog.read_text(encoding='utf-8')) if catalog.exists() and catalog.stat().st_size <= 5_000_000 else {}
                    supplemental = draw.research(member, target, path, catalogs[comp],
                                                 previous.get(k, {}).get("schedule_history"))
                    if supplemental:
                        entry["schedule_history"] = supplemental
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
                pass
            draw_left -= time.monotonic() - t_draw
        if (sport == "tennis" and not identity and k in active_keys and k not in protected
                and not entry.get("schedule_history") and draw_left > 0):
            t_log = time.monotonic()
            try:
                log = _tennis_player_log(members.get(k, offer), checked, catalogs, ramps, now_utc())
                if log:
                    entry["athlete_log"] = log  # isolated from games, identity, points and all forecasts
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
                pass
            draw_left -= time.monotonic() - t_log
        elif (sport == "tennis" and not identity and k in active_keys and k not in protected
              and not entry.get("schedule_history") and draw_left <= 0):
            deferred_logs.append(k)
        if identity:
            path = checked(identity['competition'])
            match = next((m for m in matches if m['event_id'] == identity['event_id']), {})
            before = min(now_utc(), offer['start'], key=parse_utc)
            if sport == 'soccer' and match.get('start'):
                before = min(before, match['start'], key=parse_utc)
            before = parse_utc(before).replace(second=0, microsecond=0).isoformat().replace('+00:00', 'Z')
            try:
                comp = identity['competition']
                if recovering and not component:
                    # Read the same complete player page needed by the facts
                    # below before the first count query. Oversized pages
                    # still use the ordinary per-stat path.
                    read_stats(str(path), history._file_signature(path), identity['player_id'], before)
                if component:
                    if comp not in catalogs:
                        catalog = path.parent / 'matches.json'
                        catalogs[comp] = json.loads(catalog.read_text(encoding='utf-8')) if catalog.exists() and catalog.stat().st_size <= 5_000_000 else {}
                    signature = history._file_signature(path)
                    reader = _MemoStore
                    if sport == 'soccer':
                        # The facts block below needs this page anyway. Reuse it
                        # across the component parts and the player's siblings.
                        read_stats(str(path), signature, identity['player_id'], before)
                        reader = _SoccerStore
                    with _research_reader(history, path, signature) as con:
                        entry['games'] = component_games(con, reader(history, path, signature), offer,
                                                         identity['player_id'], before, catalogs[comp])
                    entry['component_model'] = component
                else:
                    signature = history._file_signature(path)
                    grouped = front_group.pop(k, None) if front_group else None
                    if grouped and grouped[:3] == (identity, signature, before):
                        entry['checked_at'], entry['games'] = grouped[3:]
                        front_hits += 1
                    else:
                        entry['games'] = history.history_games(str(path), signature,
                            identity['player_id'], offer['stat'], scope, before,
                            *((history.HISTORY_DEPTH,) if deep else ()))
                if comp not in catalogs:
                    catalog = path.parent / 'matches.json'
                    catalogs[comp] = json.loads(catalog.read_text(encoding='utf-8')) if catalog.exists() and catalog.stat().st_size <= 5_000_000 else {}
                if deep and comp in history.FORMAT_COMPETITIONS and comp not in formats:
                    formats[comp] = history.load_formats(path.parent)
                enriched = []
                for game in entry['games']:
                    past = catalogs[comp].get(game['event_id'], {})
                    indexed = deep and not past and game['event_id'] in formats.get(comp, {})
                    if indexed:
                        past = formats[comp][game['event_id']]      # th-depth-1: the Grand Slam flag outlives the catalog
                    team = next((p.get('team_id') for p in past.get('players', []) if p['id'] == identity['player_id']), None)
                    others = [p['name'] for p in past.get('participants', []) if p['id'] != (team or identity['player_id'])]
                    best_of = match_context(comp, past).get('best_of')
                    if best_of is None and sport == 'tennis' and offer['scope'] == 'full_game':
                        best_of = (tour_rule(comp, past) or {}).get('best_of')   # sg-scope: full-match lines only
                    enriched.append({**game, 'opponent': others[0] if len(others) == 1 else '',
                                     'best_of': best_of, 'surface': past.get('surface'),
                                     'match': ' vs '.join(p['name'] for p in past.get('participants', []))})
                    if indexed and best_of is not None:
                        enriched[-1]['format_index'] = True
                entry['games'] = enriched
                if xc_target(identity):
                    # xc-1: under MIN_GAMES input games in the fixture's own competition -> also this player's games in
                    # his other stored competitions (exact id), up to 20 games; a line with enough is untouched
                    from .expansion_forecasts import FORECAST_INPUTS, MIN_GAMES, forecast_inputs, own_inputs_kept
                    kept = own_inputs_kept(enriched, identity, offer['stat'], component=bool(component),
                                           inputs=forecast_inputs() if component else FORECAST_INPUTS)
                    if kept < MIN_GAMES:
                        foreign = _other_competition_games(checked, xc_index, identity, offer, scope, component, before,
                                                           catalogs, history)
                        if foreign:
                            entry['games'] = enriched = with_borrowed(enriched, foreign)
                if gated_check_applies(sport, identity['player_id']):
                    entry['games'], entry['gated_link'] = gated_link_games(history, path, identity['player_id'], before,
                                                                           entry['games'])
                    enriched = entry['games']
                ramping = ingest.incomplete(ramps, comp) if ramps is not None else frozenset()
                if ramping:
                    # ir-1: a source still reading this competition's backlog is left out (games, extra rows, stat facts)
                    entry['games'] = enriched = ingest.strip(entry['games'], ramping)
                    entry['ingest_ramp'] = sorted(ramping)
                if deep:
                    entry['games'], extra = enriched[:20], enriched[20:]    # the member-visible list stays the newest 20
                entry['event'] = {k:match.get(k) for k in ('event_id','start','status')}
                entry['context'] = match_context(comp, match)
                if sport == 'soccer' and offer['scope'] == 'full_game':
                    from .expansion_forecasts import REGULATION_LEAGUES
                    if comp not in REGULATION_LEAGUES:
                        # sg-scope: can this fixture reach extra time? (stage facts + stored finals, expansion_scope)
                        if stages is None:
                            stages = expansion_scope.load_stages(boards.root(sport))
                        entry['scope_rule'] = expansion_scope.rule(comp, match, stages)
                elif sport == 'tennis' and offer['scope'] == 'full_game' and entry['context'].get('best_of') is None:
                    rule = tour_rule(comp, match)
                    if rule:
                        entry['format_rule'] = rule
                if deep:
                    want = entry['context'].get('best_of') or (entry.get('format_rule') or {}).get('best_of')
                    keep = ('event_id', 'date', 'value', 'source', 'known_at', 'best_of', 'surface')
                    if want in (3, 5):
                        # count what fit() will keep (same filters: source/stat inputs, value, best-of, surface)
                        from .expansion_forecasts import history_input_kept, tennis_full_support
                        ctx = {**entry['context'], 'best_of': want}
                        support = tennis_full_support(offer['stat'], want)
                        kept = lambda g: history_input_kept(g, identity, sport, offer['stat'], 'full_game', ctx, support)
                        room = history.HISTORY_EXTRA - sum(map(kept, entry['games']))
                        extra = [{**{k: g[k] for k in keep if k in g}, 'deep': True} for g in extra
                                 if kept(g)][:max(0, room)]
                    else:
                        extra = []
                    if extra:
                        entry['history_extra'] = extra             # forecast input; member pages read 'games' only
                ck = (str(path), history._file_signature(path), identity['event_id'], before)
                if ck not in context_cache:
                    # Roles and starters share a page, sorted by source key. Both
                    # squads together commonly have over 64 facts. Keep the
                    # same bounded event read even if the optional panel is off.
                    load_xi = show_lineups and identity['event_id'] not in lineups and len(lineups) < 128
                    with _research_reader(history, path, ck[1]) as con:
                        contexts = history.store._latest_rows(con, 'context', 'event_id=?', [identity['event_id']], before,
                                                              128 if sport == 'soccer' else 64)
                    if load_xi:
                        try:
                            lineups[identity['event_id']] = player_research_lineups.roster(
                                match, (history.store._rec(row) for row in contexts), before)
                        except Exception:
                            lineups[identity['event_id']] = None
                    if sport == 'soccer' or batch_tennis:
                        if len(context_cache) >= 8:
                            context_cache.clear()
                        context_cache[ck] = contexts
                else:
                    contexts = context_cache[ck]
                entry['context_rows'] = []
                for row in contexts:
                    fact = history.store._rec(row)
                    if fact.subject_id != identity['player_id']:
                        continue
                    if fact.kind == 'starter' and fact.present in ('yes', 'no'):
                        row = {'label':'Starting lineup', 'value':'Confirmed starter' if fact.present=='yes' else 'Listed substitute',
                               'group':'Match', 'source':fact.source, 'known_at':fact.known_at}
                        if (sport == 'soccer' and fact.source == 'espn'
                                and fact.event_id == identity['event_id'] and fact.status == 'source_listed'):
                            row.update(starter=fact.present, event_id=fact.event_id, player_id=fact.subject_id)
                        entry['context_rows'].append(row)
                    elif fact.kind == 'role' and fact.detail:
                        entry['role'] = fact.detail
                # hc-1 B1 (card) / ir-1: rows a gated player's incomplete link or an open ramp leaves out of the games are
                # left out of the stat facts too; the cache key carries what was left out
                drop = set(ramping)
                if (entry.get('gated_link') or {}).get('complete') is False:
                    drop.add('fotmob')
                # The page query and all its stat lookups refer to the same
                # file generation and as-of minute. A changed store, later cutoff
                # or another league/player can never reuse its fact block.
                page_sig = history._file_signature(path)
                fk = (comp, page_sig, identity['player_id'], scope, before, frozenset(drop))
                # An alternate is served with its own checked games and context.
                # Building up to 40 other stat summaries here cannot enrich
                # that wire format and can exhaust the whole history turn.
                if k not in front and fk not in fact_cache:
                    if sport == 'soccer' or batch_tennis:
                        stats = read_stats(str(path), page_sig,
                                                       identity['player_id'], before)
                    else:
                        with _research_reader(history, path, page_sig) as con:
                            stats = sorted({r['stat'] for r in history.store._latest_rows(con, 'stat',
                                'player_id=?', [identity['player_id']], before, 2000)})
                    facts, cut = [], False
                    for stat in stats[:40]:
                        if time.monotonic() >= deadline:
                            cut = True
                            break
                        past_games = history._history(str(path), page_sig, identity['player_id'], stat, scope, before)
                        past_games = ingest.strip(past_games, drop)
                        if past_games:
                            n = min(10, len(past_games))
                            facts.append({'stat': stat, 'average': sum(g['value'] for g in past_games[:n])/n,
                                          'games': n, 'scope': scope})
                    if cut and _coverage_on():
                        # hc-1 B3 (PREREG_ADDENDUM_2 section 2): a cut read is never cached and never saved as complete;
                        # the previous entry is kept when there is one (as the run-level deadline does)
                        if k in previous:
                            raise _KeepPrevious()
                        entry['stats'], entry['stats_complete'] = facts, False
                    else:
                        fact_cache[fk] = facts
                if k not in front and fk in fact_cache:
                    entry['stats'] = fact_cache[fk]
                    if _coverage_on():
                        entry['stats_complete'] = True
            except _KeepPrevious:
                players[k] = previous[k]
                if k in old_sigs:
                    new_sigs[k] = old_sigs[k]
                else:
                    new_sigs.pop(k, None)
                spent[group] += time.monotonic() - started
                continue
            except (OSError, ValueError, history.sqlite3.Error):
                entry['error'] = 'history_unavailable'
        if component == 'first_half_goals' and entry['games']:
            # Keep the regulation sample strictly separate from verified first-half results.
            entry['model_games'], entry['games'] = entry['games'], []
            if k in active_keys and not entry.get("error") and len(half_logs) < 128:
                from . import soccer_starter_log
                page = history._PLAYER_ROWS.get((str(path), signature, identity["player_id"], before))
                if page and soccer_starter_log.FIRST in page:
                    half_checked.add(k)
                if page and comp not in half_pages and len(half_pages) < 4:
                    half_pages[comp] = soccer_starter_log.read(path.parent)
                block = soccer_starter_log.collect(offer, entry, page, catalogs[comp], half_pages.get(comp))
                if block:
                    half_logs[k] = block
        if identity and entry['games'] and not entry.get('error'):
            point = history_point_for(offer, entry)
            if point:
                entry['point'] = point
        players[k] = entry
        if (recovering and peers and member_window and k not in previous and k in active_keys
                and bindings.get(k) and identity and not entry.get('error')
                and (str(path), page_sig, identity['player_id'], before) in history._PLAYER_ROWS):
            # For 20 ms allow at most six siblings to start while the exact
            # page is hot. Each market keeps its own checks and queue cost.
            # Never extend the member window or the publication deadline.
            pending = peers.pop(peer_label(offer), ())
            if pending:
                warm, warm_until = [], min(member_deadline, time.monotonic() + .02)
                for other in pending[:16]:
                    if time.monotonic() >= warm_until or len(warm) == 6:
                        break
                    if ((other in new_members[True] or other in new_members[False])
                            and resolve(unique[other]) == identity):
                        warm.append(other)
        elapsed = time.monotonic() - started
        spent[group] += elapsed
        if k in front:
            front_spent += elapsed
    if sport == 'tennis':
        # Invalidate the old publication even if this pass runs out of time
        # before it can read the new fixture. Never modify the forecast log.
        for k in (active_keys & protected):
            if not (players.get(k) or {}).get("identity"):
                if k not in players:
                    players[k] = dict(identity=None, games=[], scope=unique[k]["scope"], checked_at=now_utc())
                players[k]["draw_withdrawn"] = True
    if sport == 'soccer':
        fixtures = {m.get('event_id'): m for m in matches if isinstance(m, dict)}
        for k, entry in players.items():
            identity = entry.get('identity')
            rival = (history.opponent_team(unique[k], fixtures.get(identity.get('event_id')), identity.get('player_id'))
                     if identity and k in unique else None)
            # Read for every line of the pass, the carried ones too. An unproved team takes an earlier answer away.
            if rival != entry.get('opponent_id'):
                players[k] = {**{n: v for n, v in entry.items() if n != 'opponent_id'}, **({'opponent_id': rival} if rival else {})}
    # Keep these keys out of event, grading, calibration and lineup inputs.
    front_records = {k: players.pop(k) for k in front if k in players}
    for k, entry in front_records.items():
        entry["fixture_binding"] = bindings[k]
    try:
        events = _events(sport, players, matches)
    except (OSError, ValueError, KeyError, TypeError):
        events = {}                                   # research rows never block the player research
    researched = len(players)
    for k in players.keys() & unique.keys():
        if bindings.get(k):
            players[k] = dict(players[k], fixture_binding=bindings[k])
    for k in players.keys() & member_keys:
        players[k] = dict(players[k], _member_start=member_starts[k])
    if sport == "tennis" and active_keys and draw_left > 0 and time.monotonic() < deadline:
        # After the normal research pass: a confirmed pregame join is evidence
        # for a later card only. This cannot resolve today's draw or feed a model.
        from . import tennis_name_links, tennis_research_links
        until = min(deadline, time.monotonic() + draw_left)
        try:
            registry = tennis_research_links.Registry(root, parse_utc(now_utc()).timestamp(), until)
            current = {k: o for k, o in members.items() if k in active_keys}
            registry.observe(current, players, matches, board["offers"])
            registry.save()
            for k, offer in current.items():
                if not registry.good or time.monotonic() >= until:
                    break
                entry = players.get(k)
                if (not entry or k in protected or entry.get("identity") or entry.get("error") or entry.get("doubles")
                        or entry.get("draw_withdrawn") or entry.get("schedule_history") or entry.get("athlete_log")
                        or entry.get("games") or entry.get("fixture_binding") != expansion_context.binding(offer)):
                    continue
                try:
                    log = _tennis_player_log(offer, checked, catalogs, ramps, now_utc(), registry)
                    if log and time.monotonic() < until:
                        players[k] = dict(entry, athlete_log=log)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, history.sqlite3.Error):
                    continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            pass  # a damaged optional player index must not block research publication
        else:
            try:
                name_pairs = tennis_name_links.fill(
                    current, board["offers"], players, protected, registry, named_logs, checked, catalogs, ramps, now_utc, until,
                    lambda offer, link: _tennis_player_log(offer, checked, catalogs, ramps, now_utc(), link=link))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                pass  # optional too: these lines stay without past results
    if sport == 'tennis':
        finished_logs = _finish_tennis_logs(deferred_logs, players, members, protected, checked, catalogs, ramps, deadline)
        _finish_tennis_breaks(unique, players, members, protected, checked, deadline, ramps)
        challenger = _finish_challenger_logs(board["offers"], members, active_keys, players, protected,
                                             checked, catalogs, ramps, deadline)
    doc, players = _publication(sport, players, {k: unique.get(k, {}).get('start') or member_starts.get(k, '') for k in players}, events,
                   results_at or history.results_at(sport), priority=active_keys)
    lu_stats = _line_usual(sport, board['offers'], players, doc)
    if show_lineups and (lineups or previous_events):
        try:
            player_research_lineups.append(doc, players, lineups, previous_events, READ_LIMIT, EVENTS_BYTES)
        except Exception:
            pass  # A closed research file is still valid without optional match lineups.
    if show_lineups and time.monotonic() < deadline - .05:
        try:
            player_research_lineups.possession(doc, players, active_keys, root, READ_LIMIT, EVENTS_BYTES,
                                               min(deadline, time.monotonic() + .18))
        except Exception:
            pass  # Optional regulation team boxes never block player history.
    if sport == "soccer":
        from . import soccer_starter_log
        half_now = parse_utc(now_utc()).timestamp()
        try:
            before_restore = len(half_logs)
            soccer_starter_log.restore(root, unique, players, active_keys - half_checked, catalogs, half_logs, half_now)
            half_restored = len(half_logs) - before_restore
        except Exception:
            half_errors = 1  # Optional rechecks never block a board publication.
        soccer_starter_log.append(doc, players, unique, half_logs, half_now, READ_LIMIT)
    published_front = soccer_ladder_history.store(doc, front_records, READ_LIMIT) if front_records else {}
    if sport == "tennis" and challenger and time.monotonic() < deadline:
        from . import tennis_challenger_recheck
        tennis_challenger_recheck.retain(doc, board, challenger, key, READ_LIMIT)
    history.atomic_json(boards.root(sport) / 'research.json', doc)
    history.atomic_json(carry_path, {k: v for k, v in new_sigs.items() if k in players or k in published_front})
    out = {'offers': len(board['offers']), 'markets': len(players),
           'with_history': sum(bool(x['games']) for x in players.values()), 'at': doc['at']}
    # Do not let previously computed rows hide a deadline miss. Report
    # exact current *markets*, separate from parked entries and alternates.
    live = active_keys & players.keys()
    out.update(member_markets=len(active_keys), member_missing=len(active_keys - live),
               member_unlinked=sum(not players[k].get("identity") for k in live),
               member_errors=sum(bool(players[k].get("error")) for k in live),
               member_with_games=sum(bool(players[k].get("games")) for k in live),
               deferred_by_time=after_deadline)
    if draw:
        out["schedule_history"] = sum(bool(players[k].get("schedule_history")) for k in live)
    if sport == 'tennis':
        if name_pairs:
            # For the check by hand: app player id, the name both sides print, ESPN id.
            out.update(name_links=len(name_pairs), name_pairs=name_pairs[:40])
        out['member_athlete_logs'] = _athlete_log_count(live, members, players, parse_utc(now_utc()).timestamp())
        if deferred_logs:
            out.update(athlete_logs_deferred=len(deferred_logs), athlete_logs_completed=finished_logs)
    if sport == 'tennis' and draw_links:
        out.update(draw_retry_candidates=len(recovered),
                   draw_recovered=sum(bool(players.get(k, {}).get('identity')) for k in recovered))
    if sport == 'soccer':
        out["starter_half_markets"] = sum(players[k].get("component_model") == "first_half_goals" for k in live)
        out["starter_half_verified"] = len(live & doc.get("soccer_first_half", {}).keys())
        out["starter_half_rechecked"] = half_restored
        out["starter_half_errors"] = half_errors
        if front:
            instant = parse_utc(now_utc()).timestamp()
            out.update(ladder_candidates=len(front), ladder_published=len(published_front),
                       ladder_linked=sum(bool(q.get("identity")) for q in published_front.values()),
                       ladder_with_history=sum(bool(q.get("games")) for q in published_front.values()),
                       ladder_ready=sum(soccer_ladder_history.ready(q, bindings[k], instant)
                                        for k, q in published_front.items()),
                       ladder_grouped=front_hits,
                       ladder_group_timeout=front_stats.get("timeout", 0),
                       ladder_group_capped=front_stats.get("capped", 0),
                       ladder_missing=len(front) - len(published_front),
                       ladder_read_ms=round(front_spent * 1000))
        out.update(relinked_candidates=len(recovered),
                   relinked=sum(bool(players.get(k, {}).get('identity')) for k in recovered))
    if 'players_z1' in doc:
        out['packed_research'] = len(players)
    if lu_stats is not None:
        out['line_usual'] = lu_stats
    if researched > len(players):
        # sg-fair: entries left out to keep research.json under its read limit (component entries go first) - ops sees it
        out['dropped_by_size'] = researched - len(players)
    return out


def _line_usual(sport, offers, players, doc):
    """lu-1 (sports/expansion_line_usual.py): closing lines + the "line vs usual" block of every standard offer, in its own
    capped post-pass (carried entries included: the block is rebuilt every run, never carried). doc['line_usual'] only when
    there are blocks and the file stays under saved()'s read limit. SCOUT_LINE_USUAL=0: nothing read or written (None)."""
    from . import expansion_line_usual as xlu
    if not xlu.on():
        return None
    try:
        contexts = {}
        if sport == 'tennis':
            from .expansion_tennis import load_contexts
            contexts = load_contexts(boards.root(sport))
        blocks, stats = xlu.annotate(sport, offers, players, key, boards.root(sport), contexts, forecasts=_published(sport))
        if blocks:
            room = READ_LIMIT - 1000 - len(json.dumps(doc, separators=(',', ':'))) - len('"line_usual":{},')
            fitted = xlu.fit_blocks(blocks, min(xlu.BLOCK_BYTES, room))     # never pushes players or events out
            if fitted:
                doc['line_usual'] = fitted
            stats['published'] = len(fitted)
        return stats
    except Exception as e:            # noqa: BLE001 - lu-1 never blocks the research file
        return {'error': f'{type(e).__name__}: {str(e)[:120]}'}


def _published(sport):
    """lu-2: the published forecasts.json map (offer key -> the forecast revision on the board), read once per research pass
    with expansion_forecasts.attach's own size rule; {} when absent or unreadable (the side rows then name no forecast)."""
    path = boards.root(sport) / 'forecasts.json'
    try:
        if path.stat().st_size > 4_000_000:
            return {}
        doc = json.loads(path.read_text(encoding='utf-8'))
        return doc['forecasts'] if doc.get('sport') == sport and isinstance(doc.get('forecasts'), dict) else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def attach(sport, data):
    doc = saved(sport)
    players = doc.get('players', {})
    relevant, conflicts = set(), set()
    for offer in data["offers"]:
        k = key(offer)
        relevant.add(k)
        if not expansion_context.matches(offer, players.get(k) or {}):
            conflicts.add(k)
    relevant -= conflicts
    research = {k: v for k, v in players.items() if k in relevant}
    from .expansion_forecasts import attach as attach_forecasts, offer_key
    out = {**data, 'research': research, 'research_at': doc.get('at'), 'results_at': doc.get('results_at')}
    blocks = doc.get('line_usual') or {}
    if blocks and os.environ.get('SCOUT_LINE_USUAL', '1') != '0':                                        # lu-1: absent when empty (flag off): the research=1 bytes stay as before
        from .expansion_line_usual import is_standard
        lines = {}                                    # the CURRENT standard line of each key (key() has no variant: demons share it)
        for o in data['offers']:
            if is_standard(o) and isinstance(o.get('line'), (int, float)):
                lines.setdefault(key(o), set()).add(float(o['line']))
        served = {k: v for k, v in blocks.items() if k not in conflicts and v.get('dir') and v.get('line') in lines.get(k, ())}
        if served:                                    # moved lines only, each at the line on the board now
            out['research_line_usual'] = served
    events = doc.get('events') or {}
    if events:                                        # absent when empty: the research=1 bytes stay as before
        ids = {(v.get('identity') or {}).get('event_id') for v in research.values()}
        out['research_events'] = {k: v for k, v in events.items() if k in ids}
    from . import price_projection
    out = price_projection.attach(sport, attach_forecasts(sport, out))
    if sport == "soccer" and isinstance(doc.get("soccer_first_half"), dict):
        from offer_contracts import soccer_first_half
        if soccer_first_half.enabled():
            out["soccer_first_half"] = {k:v for k,v in doc["soccer_first_half"].items() if k in research}
    if conflicts:
        bad = {offer_key(o) for o in data["offers"] if key(o) in conflicts and o.get("offer_id") and o.get("revision")}
        for group in ("forecasts", "model_points"):
            if out.get(group):
                out[group] = {k: f for k, f in out[group].items() if k not in bad}
        if sport == "tennis" and doc.get("challenger_recheck"):
            from . import tennis_challenger_recheck
            rows = tennis_challenger_recheck.recheck(doc, data, conflicts, key, time.time())
            if rows:
                out["research"] = {**out["research"], **rows}
    return out
