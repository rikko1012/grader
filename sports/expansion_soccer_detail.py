"""Soccer-only detailed stats from FotMob (R7 2026-12-04: its /api/data JSON answers 401 to unsigned requests, so the
same documents are read from its public pages - expansion_fotmob).

Ordinary requests only; no signed-header generation or browser collection.
Identity requires exact competition, both teams, time, final score and a unique
player in the ESPN match roster. Missing fields never become zero. Totals in
fraction fields mean attempts, while values mean successful actions.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json

from .contracts import StatObservation, now_utc, parse_utc, utc
from .expansion import Feed, _number
from . import net, soccer_pass_recovery as recovery, soccer_roster_link as roster_link
from . import soccer_club_links as club_links

# Source team name verified against the Nov 2 fixture in both feeds.
TEAM_ALIASES = {109705: ('RB Bragantino', 'Red Bull Bragantino', 'Bragantino'),
                # 2026-11-22 19:00Z, 4-2 vs Remo: ESPN 401841318 / FotMob 5103721.
                10273: ('Athletico Paranaense', 'Athletico-PR'),
                # fm-team-1204: ger.1 FotMob names that equal none of ESPN's name / short_name / abbreviation, so every
                # match of these clubs was skipped (no FotMob row for either side). Each: FotMob id + exact listing AND
                # matchDetails header name, ESPN exact name, one fixture checked in both feeds (same kick-off, score).
                # 2026-11-07 14:30Z Mainz 1-2 Bayern: ESPN 401884740 / FotMob 5881220 (also UCL 2026-10-21 Arsenal 2-2
                # Bayern: ESPN 401915312 / FotMob 6106238, kick-off and names checked; parse_detail still checks the
                # score). ESPN team 132 is 'Bayern Munich' in both competitions.
                9823: ('Bayern München', 'Bayern Munich'),
                # 2026-08-29 13:30Z Mainz 0-0 Paderborn: ESPN 401884812 / FotMob 5881149 (ESPN team 2950).
                9905: ('Mainz 05', 'Mainz'),
                # 2026-10-24 13:30Z Paderborn 1-0 HSV: ESPN 401884755 / FotMob 5881203 (ESPN team 127).
                9790: ('Hamburger SV', 'Hamburg SV'),
                # 2026-08-29 13:30Z Köln 3-2 Hoffenheim: ESPN 401884810 / FotMob 5881147 (ESPN team 122).
                8722: ('1. FC Köln', 'FC Cologne'),
                # fm-team-1204 esp.1 (trace wf_7968dfbe-5c2): same defect for 2 of the 20 LaLiga clubs. Names also checked
                # on main's R7 league page (/leagues/87/fixtures) and /match/<id> page header, 2026-12-04: identical.
                # 2026-10-31 20:00Z Barcelona 6-1 Alavés: ESPN 401882822 / FotMob 5868115 (ESPN team 96, 'Alavés' / ALA).
                9866: ('Deportivo Alavés', 'Alavés'),
                # 2026-11-02 20:00Z Deportivo 2-1 Osasuna: ESPN 401882824 / FotMob 5868113 (ESPN team 90, 'Deportivo' / DEP).
                9783: ('Deportivo A Coruña', 'Deportivo')}
# Verified 2026-11-24 from both current team rosters: same birth date and shirt.
# IDs are source-specific; a match still needs exact teams, time, final score,
# and the mapped ESPN player on that team's match roster. No fuzzy names.
PLAYER_LINKS = {
    '1130833': ('soccer:player:espn:287774', 'Bidu', 'Matheus Bidu'),       # 1999-05-04, #21
    '535944': ('soccer:player:espn:201793', 'Zé Welison', 'José Welison'),  # 1995-03-11, #28
    '936701': ('soccer:player:espn:206952', 'Marcelo', 'Marcelo Rangel'),   # 1988-05-17, #88
}
# soccer-history-1203 (fl-1203): links that change live grades, so each waits behind SOCCER_FM_LINK_1203 (code default
# OFF; LIVE since unpark-3-1220, see below; first an owner call after the board preview
# cs2_scout_ops/logs/soccer_history_1203/). Off: never joined, never re-read, and
# any FotMob row already stored for the linked ESPN player is ignored by the forecast (from the next forecast publish
# run: make_forecast runs every run) and the card (rollback = set it back to 0; no store rewrite needed). Set it on the
# sports worker AND the esports web service (workspace_expansion mirrors GATED_PLAYERS without importing sports/).
# FotMob 'Joshua King' (Fulham, FotMob team 9879) = ESPN 'Josh King' (Fulham, ESPN team 370, #24, born 2007-01-03 per
# ESPN's roster). Evidence: 42 shared appearances, minutes consistent with ESPN's starter/sub flags in every one (48
# Fulham matches in both stores, 0 disagreements: in the other 6 neither lists him); he is the only unmatched FotMob
# Fulham player. FotMob side checked 2026-12-20 on FotMob's public player page for id 1422593: born 2007-01-03, shirt
# 24, Fulham (FotMob team 9879) - the same as ESPN. unpark-3-1220: the link is LIVE - the sports service sets
# SOCCER_FM_LINK_1203=1 at start-up unless Render sets it (sports/flags.py SOCCER_LIVE_1220) and the esports web service
# reads unset as on (workspace_expansion.member_games); rollback = "0" on both services.
GATED_LINKS = {
    '1422593': ('soccer:player:espn:409541', 'Joshua King', 'Josh King'),
}
GATED_PLAYERS = frozenset(v[0] for v in GATED_LINKS.values()) | club_links.PLAYERS


def gated_links_on():
    import os
    return os.environ.get('SOCCER_FM_LINK_1203', '0') == '1'


def active_links():
    """PLAYER_LINKS, plus GATED_LINKS while SOCCER_FM_LINK_1203=1."""
    return {**PLAYER_LINKS, **GATED_LINKS} if gated_links_on() else PLAYER_LINKS


def drop_gated_fotmob(games, player_id):
    """Rollback guard: with SOCCER_FM_LINK_1203 off, a GATED_LINKS player's games that read FotMob (count 'source' or a
    component 'sources' part) are dropped - before the link no FotMob row ever joined him. Anything else: unchanged."""
    if player_id not in GATED_PLAYERS or gated_links_on() or not games:
        return games
    return strip_fotmob(games)


def strip_fotmob(games):
    """games without any row that reads FotMob (count 'source' or a component 'sources' part)."""
    def fotmob(g):
        return g.get('source') == 'fotmob' or 'fotmob:' in str(g.get('sources') or '')
    return [g for g in games if not fotmob(g)]


GATED_COMPLETE_VERSION = 'hc-1'
GATED_WINDOW = 20
GATED_HORIZON_DAYS = 95          # the detail state keeps 100 days: an older appearance can never show it was re-read
GATED_SINCE = 'gated-link-since.json'


def write_gated_since(directory, link_on, now):
    """hc-1 B1 read cursor (PREREG_ADDENDUM_2 section 4): the first detail run with SOCCER_FM_LINK_1203=1 records `since`
    BEFORE any detail of that run is persisted; a run with the link off records it off, so switching it on again restarts
    `since`. A detail read at or after `since` was read under the link."""
    from .expansion_history import atomic_json
    path = directory / GATED_SINCE
    try:
        cur = json.loads(path.read_text(encoding='utf-8'))
        cur = cur if isinstance(cur, dict) else {}
    except (OSError, ValueError):
        cur = {}
    if link_on and not (cur.get('on') and cur.get('since')):
        atomic_json(path, {'version': GATED_COMPLETE_VERSION, 'on': True, 'since': now})
    elif not link_on and cur.get('on'):
        atomic_json(path, {'version': GATED_COMPLETE_VERSION, 'on': False})


def load_gated_cursor(directory):
    """-> (since or None, {event_id: last detail read}) for hc-1 B1; (None, {}) when the link was never recorded on."""
    try:
        mark = json.loads((directory / GATED_SINCE).read_text(encoding='utf-8'))
        since = mark.get('since') if isinstance(mark, dict) and mark.get('on') else None
    except (OSError, ValueError):
        since = None
    if not since:
        return None, {}
    state = json.loads((directory / 'detail-history-state.json').read_text(encoding='utf-8'))
    return since, (state if isinstance(state, dict) else {})


def gated_link_complete(espn_events, fotmob_events, since=None, read_at=None, now=None):
    """hc-1 B1: a gated link (SOCCER_FM_LINK_1203=1) feeds the forecast only once its re-read is complete, judged against
    the detail collector's own read cursor. Considered: the player's newest GATED_WINDOW ESPN appearances ({event_id:
    date}) of the last GATED_HORIZON_DAYS. An appearance whose detail was read at or after `since` (read_at: the detail
    state) must have a FotMob row (fotmob_events); one not read since `since` is lag when it was played after `since`
    (excluded: FotMob has not had its read yet - no flap) and a not-yet-re-read gap otherwise. No `since` (link never
    recorded on): never complete. -> {'version', 'complete', 'espn', 'fotmob', 'lag'}"""
    from .contracts import parse_utc
    read_at = read_at or {}
    newest = sorted(espn_events, key=lambda e: espn_events[e], reverse=True)[:GATED_WINDOW]
    if now is not None:
        floor = parse_utc(now).timestamp() - GATED_HORIZON_DAYS * 86400
        newest = [e for e in newest if parse_utc(espn_events[e]).timestamp() >= floor]
    considered, covered, lag = [], 0, 0
    for e in newest:
        read = read_at.get(e)
        under = bool(since and read and parse_utc(read) >= parse_utc(since))
        if not under and since and parse_utc(espn_events[e]) > parse_utc(since):
            lag += 1
            continue
        considered.append(e)
        covered += bool(under and e in fotmob_events)
    return {'version': GATED_COMPLETE_VERSION, 'complete': bool(since) and bool(considered) and covered == len(considered),
            'espn': len(considered), 'fotmob': covered, 'lag': lag}


IDENTITY_REPAIR = 'identity-1124-v1'


def repair_match(match):
    """Only matches affected by the verified identity repairs need an early reread."""
    ids = {v[0] for v in active_links().values()}
    return (roster_link.applies(match) or any(p.get('id') in ids for p in match.get('players', [])) or
            any(p.get('id') == 'soccer:team:espn:3458' for p in match.get('participants', [])))


# fm-team-1204 re-read (fx1204-soccer, SOCCER_FM_TEAM_REREAD, default ON; 0 = the previous rotation exactly). The
# fm-team-1204 TEAM_ALIASES entries only joined a club's FotMob rows when the daily rotation re-read each skipped final, so
# a final stamped (skipped) shortly before the alias shipped waited up to 24 h: live 2026-12-04 15:25Z Angel Perez (Alavés)
# was still 'No player games' with an Espanyol v Alavés 20:00Z kick-off. Each final of an aliased club (ESPN ids below,
# the ones verified in the TEAM_ALIASES comments) is re-read ONCE, queued with the never-read finals of its tier (newest
# first) and after the identity repairs. Only the read ORDER changes: the same request budget, the same identity gates,
# no stamp is cleared, and a club without an alias is never re-read early. Marker file: detail-alias-rechecks.json.
ALIAS_REREAD = 'fm-team-1204-v1'
ALIAS_REREAD_TEAMS = frozenset('soccer:team:espn:' + t for t in (
    '96',     # Alavés            <- FotMob 9866 'Deportivo Alavés'
    '90',     # Deportivo         <- FotMob 9783 'Deportivo A Coruña'
    '132',    # Bayern Munich     <- FotMob 9823 'Bayern München'
    '2950',   # Mainz             <- FotMob 9905 'Mainz 05'
    '127',    # Hamburg SV        <- FotMob 9790 'Hamburger SV'
    '122',    # FC Cologne        <- FotMob 8722 '1. FC Köln'
))
ALIAS_RECHECKS = recovery.ALIAS_FILE


def alias_reread_on():
    import os
    return os.environ.get('SOCCER_FM_TEAM_REREAD', '1') != '0'


def outage_pending_on():
    """audit-1215 #14 (default off): a FotMob outage on a match page leaves the pass's remaining finals pending."""
    import os
    return os.environ.get('SPORTS_AUDIT1215_FOTMOB_PENDING', '0').strip().lower() in ('1', 'true', 'yes', 'on')


def alias_match(match):
    """A final affected by a verified club link (flag on)."""
    return alias_reread_on() and (recovery.affected(match) or
        any(p.get('id') in ALIAS_REREAD_TEAMS for p in match.get('participants') or []))
# FotMob league id (listing primaryId; matchDetails parentLeagueId, = leagueId for a plain league) -> ESPN slug.
# Keyed by id since 2026-11-18: (country, name) broke on group / stage names ("K-League 1 Final Group A") and on
# renames ("Major League Soccer" in the listing, "MLS" in allLeagues). Every id checked against FotMob allLeagues
# (sources_1118/probe/fotmob_allLeagues.json) and a live listing; club competitions only (no national-team ids).
LEAGUES = {
    268: 'bra.1', 47: 'eng.1', 87: 'esp.1', 54: 'ger.1', 55: 'ita.1', 53: 'fra.1',          # 53dad0b's six
    57: 'ned.1', 61: 'por.1', 130: 'usa.1', 230: 'mex.1', 112: 'arg.1', 64: 'sco.1', 40: 'bel.1', 71: 'tur.1',
    42: 'uefa.champions', 73: 'uefa.europa', 10216: 'uefa.europa.conf', 48: 'eng.2', 146: 'ger.2', 86: 'ita.2',
    140: 'esp.2', 110: 'fra.2', 223: 'jpn.1', 113: 'aus.1', 536: 'ksa.1',
}
ORIGINAL = frozenset({'bra.1', 'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1'})   # always collected (forecast inputs)


def league_of_listing(league):
    try:
        return LEAGUES.get(int(league.get('primaryId')))
    except (TypeError, ValueError):
        return None


def league_of_detail(general):
    try:
        return LEAGUES.get(int(general.get('parentLeagueId') or general.get('leagueId')))
    except (TypeError, ValueError):
        return None
# These do not overlap ESPN's existing exact-stat observations.
FIELDS = {
    'minutes_played':('minutes','value','minutes'),
    'accurate_passes':('passes_attempted','total','count'),
    'matchstats.headers.tackles':('tackles','value','count'),
    'accurate_crosses':('crosses','total','count'),
    'clearances':('clearances','value','count'),
    'dribbles_succeeded':('attempted_dribbles','total','count'),
    'chances_created':('chances_created','value','count'),
    'expected_goals':('xg','value','count'),
    'expected_assists':('xa','value','count'),
    'touches':('touches','value','count'),
    'touches_opp_box':('touches_opposition_box','value','count'),
    'interceptions':('interceptions','value','count'),
    'corners':('corners_taken','value','count'),
}


def resolve_match(row, competition, matches):
    from .expansion_history import normalized
    start = (row.get('status') or {}).get('utcTime')
    if not start:
        return None
    teams = [row.get('home') or {}, row.get('away') or {}]
    found=[]
    for match in matches:
        if match.get('competition') != competition or not match.get('start'):
            continue
        if recovery.affected(match):
            if recovery.exact_pair(match, teams, start):
                found.append((match, match['participants']))
            continue
        if abs((parse_utc(start)-parse_utc(match['start'])).total_seconds()) > 7200:
            continue
        people=[]
        for team in teams:
            source_names={normalized(team.get('name'))}
            if team.get('name') in TEAM_ALIASES.get(team.get('id'), ()):
                source_names.update(map(normalized, TEAM_ALIASES[team['id']]))
            candidates=[p for p in match['participants'] if source_names &
                        {normalized(p.get(k)) for k in ('name','short_name','abbreviation')} - {''}]
            if len(candidates)!=1:
                break
            people.append(candidates[0])
        if len(people)==2 and people[0]['id']!=people[1]['id']:
            found.append((match, people))
    return found[0] if len(found)==1 else None


def parse_detail(body, competition, matches, observed_at):
    from .expansion_history import normalized
    out=Feed()
    general,header=body.get('general') or {}, body.get('header') or {}
    status=header.get('status') or {}
    if (not general.get('matchId') or not general.get('finished') or not status.get('finished')
            or status.get('cancelled') or status.get('awarded') or status.get('whoLostOnPenalties')
            or (status.get('reason') or {}).get('longKey') != 'finished'
            or any(v for k,v in (status.get('halfs') or {}).items() if 'Extra' in k)):
        return out
    if league_of_detail(general) != competition:
        return out
    teams=header.get('teams') or []
    if len(teams)!=2:
        return out
    identity=resolve_match({'home':teams[0],'away':teams[1],'status':status},competition,matches)
    if not identity:
        return out
    match,canonical=identity
    recovering = recovery.affected(match)
    if recovering and not recovery.detail_matches(general, teams, match):
        return out
    if match.get('status')!='final' or not match.get('scores'):
        return out
    if any(_number(t.get('score')) != match['scores'].get(p['id']) for t,p in zip(teams,canonical)):
        return out
    team_ids={str(t['id']):p['id'] for t,p in zip(teams,canonical)}
    players=(body.get('content') or {}).get('playerStats') or {}
    observed_at=utc(observed_at)
    seen=set()
    roster_check = roster_link.applies(match)
    club_check = competition in ("eng.1", "eng.2") and gated_links_on()
    if recovering:
        names = Counter((str(p.get('teamId')), normalized(p.get('name'))) for p in players.values())
    for row_id, player in players.items():
        if recovering and names[(str(player.get('teamId')), normalized(player.get('name')))] != 1:
            continue
        team=team_ids.get(str(player.get('teamId')))
        candidates=[p for p in match.get('players',[]) if p['team_id']==team and normalized(p['name'])==normalized(player.get('name'))]
        link = active_links().get(str(player.get('id')))
        if not candidates and link and normalized(player.get('name')) == normalized(link[1]):
            candidates = [p for p in match.get('players', []) if p['team_id'] == team and
                          p['id'] == link[0] and normalized(p['name']) == normalized(link[2])]
        if roster_check:
            candidates = roster_link.identify(match, general, header, row_id, player, team, candidates, players)
        if recovering:
            candidates = recovery.candidates(row_id, player, team, match.get('players', []), candidates)
        linked_club = club_check and not candidates and str(row_id) in club_links.LINKS
        if linked_club:
            candidates = club_links.identify(match, general, header, row_id, player, team, players)
        values={v.get('key'):v.get('stat') or {} for group in player.get('stats') or []
                for v in (group.get('stats') or {}).values()}
        if linked_club and candidates:
            values = club_links.verified_fields(player, FIELDS)
        if len(candidates)!=1 or candidates[0]['id'] in seen:
            if not candidates and team:
                # soccer-history-1203: a FotMob player of a matched team with no exact-name ESPN player (Josh King was
                # 'Joshua King'): never joined by a looser rule - listed for a verified exact-id PLAYER_LINKS entry
                mins=_number((values.get('minutes_played') or {}).get('value'))
                if mins is not None and mins>0:
                    out.rejected.append({'reason':'fotmob_player_unlinked','fotmob_id':str(player.get('id') or ''),
                                         'name':player.get('name'),'team_id':team,'event_id':match['event_id']})
            continue
        pid=candidates[0]['id'];seen.add(pid)
        minutes=_number((values.get('minutes_played') or {}).get('value'))
        if minutes is None or minutes<=0 or minutes>90:
            continue
        for key,(stat,field,unit) in FIELDS.items():
            value=_number((values.get(key) or {}).get(field))
            if value is None or (stat not in ('xg','xa') and not value.is_integer()):
                continue
            linked_passes = (recovering or (roster_check and pid == roster_link.PLAYER)) and key == 'accurate_passes'
            if linked_passes and not recovery.valid_fraction(player, values[key], value):
                continue
            out.records.append(StatObservation(match['event_id'],'soccer',pid,'player','regulation','no',stat,unit,value,
                'played','fotmob',str(general['matchId']),True,observed_at,observed_at))
    return out


LEAGUE_PAGE_TRIES = 3   # league pages one detail pass may read when a competition's page fails (one more request each)


def collect_details(catalogs,get,persist,directory,recent=None):
    """recent: competitions with an offer in the last 30 days (beyond the original six); None = all mapped;
    {} = the original six only (53dad0b's collection: the run with every research phase switched off)."""
    from .expansion_history import atomic_json
    from . import soccer_club_cursor as clubs
    path=directory/'detail-history-state.json'
    try:state=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):state={}
    repair_path = directory / 'detail-identity-rechecks.json'
    try:
        repaired = json.loads(repair_path.read_text(encoding='utf-8'))
        if not isinstance(repaired, dict):
            repaired = {}
    except (OSError, ValueError):
        repaired = {}
    unlinked_path = directory / UNLINKED
    try:
        unlinked = json.loads(unlinked_path.read_text(encoding='utf-8')) if unlinked_path.stat().st_size <= UNLINKED_BYTES else {}
        if not isinstance(unlinked, dict):
            unlinked = {}
    except (OSError, ValueError):
        unlinked = {}
    now=datetime.now(timezone.utc);errors=[]
    def needs_repair(match):
        previous = repaired.get(match['event_id'])
        if not repair_match(match) or previous == IDENTITY_REPAIR:
            return False
        if isinstance(previous, dict) and previous.get('version') == IDENTITY_REPAIR:
            try:
                return (now-parse_utc(previous['attempted'])).total_seconds() >= 86400
            except (KeyError, ValueError, TypeError):
                pass
        return True

    def attempted(match):
        if needs_repair(match):
            repaired[match['event_id']] = {'version': IDENTITY_REPAIR, 'attempted': now_utc()}
        if needs_alias(match):
            realias[match['event_id']] = {'version': ALIAS_REREAD, 'attempted': now_utc()}

    alias_on = alias_reread_on()
    alias_path = directory / ALIAS_RECHECKS
    realias = {}
    if alias_on:
        try:
            realias = json.loads(alias_path.read_text(encoding='utf-8'))
            if not isinstance(realias, dict):
                realias = {}
        except (OSError, ValueError):
            realias = {}

    def needs_alias(match):
        """fm-team-1204 re-read still owed: never done, or its last unmatched / failed try is a day old (as needs_repair)."""
        if not alias_on or not alias_match(match):
            return False
        previous = realias.get(match['event_id'])
        if recovery.affected(match) and recovery.stamp(previous):
            return False
        if previous == ALIAS_REREAD:
            return False
        if isinstance(previous, dict) and previous.get('version') == ALIAS_REREAD:
            try:
                return (now-parse_utc(previous['attempted'])).total_seconds() >= 86400
            except (KeyError, ValueError, TypeError):
                pass
        return True

    # A detail requires an ESPN match roster and final score before any fetch.
    available=[m for rows in catalogs.values() for m in rows.values()
               if m.get('competition') in LEAGUES.values() and
               (recent is None or m['competition'] in ORIGINAL or m['competition'] in recent) and
               m.get('status')=='final' and m.get('scores') and m.get('players')]
    # hc-1 B1 read cursor and ir-1 ramp declarations (expansion-elig-1204, PREREG_ADDENDUM_2 sections 3-4): both written
    # BEFORE any detail of this run is persisted; a failed declaration write stops the run (nothing persisted, state kept)
    from . import expansion_ingest as ingest
    def fotmob_finals():
        out = {}
        for m in available:
            total, done = out.get(m['competition'], (0, 0))
            out[m['competition']] = (total + 1, done + bool(state.get(m['event_id'])))
        return out
    try:
        write_gated_since(directory, gated_links_on(), now_utc())
        club_doc = clubs.begin(directory, gated_links_on(), now_utc())
        updated_clubs = False
        ingest.collector_pass(directory, fotmob_finals(), 'fotmob', now_utc())
    except (OSError, ValueError, TypeError) as e:
        return errors + ['ingest_' + type(e).__name__]
    due=[m for m in available if not state.get(m['event_id']) or
         (now-parse_utc(state[m['event_id']])).total_seconds()>=86400 or
         needs_repair(m) or needs_alias(m)]
    # The original six (forecast inputs) first, so a newer league's backlog never takes their date slot; with only
    # the six (recent={}) this is the 53dad0b order exactly. An owed fm-team-1204 re-read queues as never read (flag off:
    # needs_alias is always False, so this is the previous order exactly).
    due.sort(key=lambda m:(m['competition'] not in ORIGINAL,
             not needs_repair(m),
             '' if needs_repair(m) or needs_alias(m) else state.get(m['event_id']) or '',
             -parse_utc(m['start']).timestamp()))
    clubs.priority(due, club_doc, now, GATED_HORIZON_DAYS, state)
    try:
        # One date per batch prevents broad league discovery from consuming the
        # entire request allowance; pending matches resume on the next run.
        if not due:return errors
        # R7 fm-pages-1204: one competition's season fixtures page replaces the per-date listing (the API's only
        # by-date view answers 401); the batch is still due[0]'s date, now within due[0]'s competition only.
        from . import expansion_fotmob
        from .expansion_squads import fotmob_outage
        # Integration 2026-12-04: one competition's page failing (404, a page of the wrong document) no longer holds every
        # final queued behind it - the next due competition's page is read in the same pass (at most LEAGUE_PAGE_TRIES
        # pages). A FotMob outage (401/403/429/5xx, a page with no document) still stops the pass. Nothing is stamped
        # for a failed page (transient rule): that competition is first again next pass.
        body,failed=None,set()
        for cand in due:
            comp=cand['competition']
            if comp in failed:continue
            if len(failed)>=LEAGUE_PAGE_TRIES:break
            day=cand['start'][:10]
            try:
                body=expansion_fotmob.league(get,expansion_fotmob.league_id(comp))
                break
            except (net.HttpError,ValueError,OSError) as e:
                if fotmob_outage(e) or isinstance(e,OSError):raise
                errors.append(net.error_label(e))
                failed.add(comp)
        if body is None:return errors
        pending=[]
        for league in body.get('leagues') or []:
            competition=league_of_listing(league)
            if not competition:continue
            for row in league.get('matches') or []:
                identity=resolve_match(row,competition,due)
                if not identity or not str(row.get('id','')).isdigit():continue
                match,_=identity
                pending.append((row,competition,match))
        # The page holds the competition's whole season, so every due match of it can resolve: requested in `due` order
        # (never read first, newest first), unrequested ones stay pending for the next run.
        # A linked appearance must identify only one source fixture in both directions.
        aliases = Counter(m['event_id'] for _, _, m in pending if recovery.affected(m) or roster_link.applies(m)
                          or (club_doc and clubs.players_for(m)))
        source_ids = Counter(str(row['id']) for row, _, _ in pending)
        pending = [p for p in pending if aliases[p[2]['event_id']] <= 1]
        if club_doc:
            pending = [p for p in pending if source_ids[str(p[0]["id"])] == 1 or not clubs.players_for(p[2])]
        rank={m['event_id']:i for i,m in enumerate(due)}
        pending.sort(key=lambda p:rank[p[2]['event_id']])
        matched={m['event_id'] for _,_,m in pending}
        # Unmatched identities wait one day; request-budget interruption leaves
        # unrequested mapped details pending rather than falsely checked. Only the fetched competition's matches of
        # that date: another league's match was not looked up, so it is never stamped as read.
        # R7 review: the page covers the current season only - a due final of this competition dated before its first
        # fixture cannot be on it, so it waits one day like an unmatched one (not a run per stale date, every day).
        season=expansion_fotmob.first_fixture_day(body)
        for match in due:
            if match['competition']==comp and match['event_id'] not in matched and (
                    match['start'][:10]==day or (season and match['start'][:10]<season)):
                state[match['event_id']]=now_utc()
                attempted(match)
        for row,competition,match in pending:
            try:
                detail=expansion_fotmob.match_details(get,row['id'])
                if str((detail.get('general') or {}).get('matchId'))!=str(row['id']):
                    raise ValueError('soccer detail identity mismatch')
                feed=parse_detail(detail,competition,[match],now_utc())
                note_unlinked(unlinked, feed, competition, now_utc())
                accepted = persist(feed,competition)
                if clubs.record(club_doc, match, feed, accepted, now_utc()):
                    updated_clubs = True
                attempted(match)
                complete = not roster_link.applies(match) or (accepted is True and any(
                    r.participant_id == roster_link.PLAYER and r.stat == 'passes_attempted' for r in feed.records))
                if repair_match(match) and feed.records and accepted is not False and complete:
                    repaired[match['event_id']] = IDENTITY_REPAIR
                if alias_on and alias_match(match) and feed.records and accepted is not False:
                    eid = match['event_id']
                    if not recovery.affected(match):
                        realias[eid] = ALIAS_REREAD
                    elif accepted is True:
                        realias[eid] = recovery.receipt(realias.get(eid), feed, eid)
                state[match['event_id']]=now_utc()
            except (net.HttpError,ValueError,OSError) as e:
                if outage_pending_on() and (fotmob_outage(e) or isinstance(e,OSError)
                                            or (isinstance(e,net.HttpError) and e.status == 408)):
                    # audit-1215 #14: an outage / Retry-After hold is not about this match - it and every later one
                    # stay pending (never stamped as read), the pass stops as the league-page step does
                    errors.append(net.error_label(e))
                    break
                attempted(match)
                state[match['event_id']]=now_utc()
                errors.append(net.error_label(e))
    except (net.HttpError,ValueError,OSError) as e:
        errors.append(net.error_label(e))
    finally:
        atomic_json(path,{k:v for k,v in state.items() if (now-parse_utc(v)).total_seconds()<100*86400})
        if updated_clubs:
            atomic_json(directory / clubs.FILE, club_doc)
        try:
            ingest.settle_pass(directory, fotmob_finals(), 'fotmob', now_utc())   # ir-1: latch finished ramps
        except (OSError, ValueError, TypeError):
            pass
        available_ids = {m['event_id'] for m in available}
        atomic_json(repair_path, {k:v for k,v in repaired.items() if k in available_ids})
        if alias_on:
            try:
                atomic_json(alias_path, {k:v for k,v in realias.items() if k in available_ids})
            except (OSError, ValueError, TypeError):
                pass                                         # an owed re-read is simply tried again next run
        try:
            atomic_json(unlinked_path, trim_unlinked(unlinked, now))
        except (OSError, ValueError, TypeError):
            pass                                             # an ops list only: never blocks the detail run
    return errors


UNLINKED = 'detail-unlinked.json'   # FotMob players a matched team fielded with no exact ESPN player (ops list)
UNLINKED_BYTES = 300_000
UNLINKED_DAYS = 30


def note_unlinked(unlinked, feed, competition, stamp):
    """Fold a parsed detail's 'fotmob_player_unlinked' rows into the ops list (one entry per FotMob id). Pure."""
    for r in feed.rejected:
        if not isinstance(r, dict) or r.get('reason') != 'fotmob_player_unlinked' or not r.get('fotmob_id'):
            continue
        e = unlinked.setdefault(r['fotmob_id'], {'name': r.get('name'), 'team_id': r.get('team_id'),
                                                 'competition': competition, 'events': []})
        e.update(name=r.get('name'), team_id=r.get('team_id'), competition=competition, last_seen=stamp)
        if r.get('event_id') and r['event_id'] not in e['events']:
            e['events'] = (e['events'] + [r['event_id']])[-20:]
    return unlinked


def trim_unlinked(unlinked, now):
    """Entries seen in the last UNLINKED_DAYS, newest first, under UNLINKED_BYTES; linked ids (PLAYER_LINKS) dropped."""
    keep = {}
    for k, v in sorted(unlinked.items(), key=lambda kv: str(kv[1].get('last_seen') or ''), reverse=True):
        try:
            if k in PLAYER_LINKS or k in GATED_LINKS or (now - parse_utc(v['last_seen'])).total_seconds() > UNLINKED_DAYS * 86400:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        keep[k] = v
        if len(json.dumps(keep)) > UNLINKED_BYTES:
            keep.pop(k)
            break
    return keep
