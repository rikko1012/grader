"""Pure source parsers for new-sport research. Missing fields are never zero-filled.

Map observations retain map position, source ID and patch. Series aggregation only
uses the requested positions, never the all-map total alongside individual maps.
"""
import json
import math
import re
from datetime import datetime, timezone


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(str(value).strip().replace('%', ''))
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def minutes(value):
    if not isinstance(value, str) or ':' not in value:
        return number(value)
    a, b = value.split(':', 1)
    a, b = number(a), number(b)
    return a + b/60 if a is not None and b is not None and a >= 0 and 0 <= b < 60 else None


def _row(sport, source, event, player, name, team, opponent, start, observed_at, stats, **context):
    if not all((event, player, start, observed_at)):
        raise ValueError('missing source identity or time')
    return dict(sport=sport, source=source, event_id=f'{sport}:{source}:{event}',
                player_id=f'{sport}:{source}:{player}', name=name, team=team, opponent=opponent,
                start=start, observed_at=observed_at, known_at=observed_at,
                scope=context.pop('scope', 'full_game'), stats={k:v for k,v in stats.items() if v is not None},
                context=context)


def mlb_box(body, event, start, observed_at, *, completed):
    if not completed:
        return []
    out = []
    fields = {'batting': {'hits':'hits','totalBases':'total_bases','runs':'runs','rbi':'rbi',
                         'homeRuns':'home_runs','stolenBases':'stolen_bases','strikeOuts':'batter_strikeouts',
                         'baseOnBalls':'batter_walks','plateAppearances':'plate_appearances','atBats':'at_bats',
                         'doubles':'doubles','triples':'triples','hitByPitch':'hit_by_pitch'},
              'pitching': {'strikeOuts':'pitcher_strikeouts','outs':'pitcher_outs','hits':'hits_allowed',
                          'earnedRuns':'earned_runs','baseOnBalls':'walks_allowed','numberOfPitches':'pitch_count',
                          'battersFaced':'batters_faced','wins':'wins'}}
    for side, other in (('home','away'),('away','home')):
        t = body.get('teams', {}).get(side, {})
        opponent = body.get('teams', {}).get(other, {}).get('team', {}).get('id')
        for p in t.get('players', {}).values():
            stats = {}
            for group, mapping in fields.items():
                for src, dest in mapping.items():
                    stats[dest] = number((p.get('stats', {}).get(group) or {}).get(src))
            # MLB innings are base-three outs notation: 5.2 means 17 outs, never 5.2 * 3.
            innings = (p.get('stats', {}).get('pitching') or {}).get('inningsPitched')
            if stats.get('pitcher_outs') is None and isinstance(innings, str) and re.fullmatch(r'\d+\.[012]', innings):
                a,b = innings.split('.'); stats['pitcher_outs'] = int(a)*3+int(b)
            elif isinstance(innings, str) and re.fullmatch(r'\d+\.[012]', innings):
                a,b = innings.split('.')
                if stats.get('pitcher_outs') != int(a)*3+int(b):
                    stats.pop('wins', None)  # Conflicting outs cannot establish a fantasy result.
            if not any(v is not None for v in stats.values()):
                continue  # roster-only entries do not establish participation
            participation = {}
            started = number((p.get('stats', {}).get('pitching') or {}).get('gamesStarted'))
            if started in (0, 1):
                participation = {'pitcher_started': started == 1,
                                 'pitcher_started_source': 'stats.pitching.gamesStarted'}
            out.append(_row('mlb','mlb',event,p['person']['id'],p['person'].get('fullName'),t['team']['id'],
                opponent,start,observed_at,stats,position=p.get('position',{}).get('abbreviation'),
                batting_order=p.get('battingOrder'),home=side=='home',completed=True,**participation))
    return out


def nhl_box(body, observed_at):
    if body.get('gameState') not in ('FINAL','OFF'):
        return []
    out = []
    mapping = {'goals':'goals','assists':'assists','points':'points','sog':'shots_on_goal','hits':'hits',
               'blockedShots':'blocked_shots','pim':'penalty_minutes','saves':'saves',
               'goalsAgainst':'goals_allowed','shotsAgainst':'shots_against','powerPlayGoals':'pp_goals',
               'plusMinus':'plus_minus','shifts':'shifts','giveaways':'giveaways','takeaways':'takeaways'}
    for side, other in (('homeTeam','awayTeam'),('awayTeam','homeTeam')):
        for group, players in body.get('playerByGameStats', {}).get(side, {}).items():
            if group not in ('forwards','defense','goalies'):
                continue
            for p in players:
                stats = {dest:number(p.get(src)) for src,dest in mapping.items()}
                stats['minutes'] = minutes(p.get('toi'))
                if stats['minutes'] is None or stats['minutes'] <= 0:
                    continue  # dressed backup goalies are not zero-save appearances
                out.append(_row('nhl','nhl',body['id'],p['playerId'],p.get('name',{}).get('default'),
                    body[side]['id'],body[other]['id'],body['startTimeUTC'],observed_at,stats,
                    position=p.get('position'),role='goalie' if group=='goalies' else 'skater',
                    home=side=='homeTeam',season=body.get('season'),completed=True))
    return out


def nhl_goalie_starts(rows, summary, observed_at):
    """Join explicit NHL per-game starts by game AND player, never goalie order.

    This report supplements final box scores. Absence establishes neither a
    non-start nor DNP; it leaves that fact unknown. Original stat values survive.
    """
    records = summary.get('data')
    if not isinstance(records, list) or summary.get('total') != len(records):
        raise ValueError('incomplete NHL goalie summary')
    by_id = {}
    for item in records:
        key = (str(item.get('gameId')), str(item.get('playerId')))
        value = number(item.get('gamesStarted'))
        if value not in (0, 1):
            continue
        if key in by_id and by_id[key] != value:
            raise ValueError('conflicting NHL goalie starts')
        by_id[key] = value
    enriched = []
    for row in rows:
        value = by_id.get((row['event_id'].rsplit(':', 1)[-1], row['player_id'].rsplit(':', 1)[-1]))
        if row['sport'] == 'nhl' and row['context'].get('role') == 'goalie' and value is not None:
            row = {**row, 'context': {**row['context'], 'goalie_started': value == 1,
                   'goalie_started_source': 'NHL goalie/summary.gamesStarted'}}
            known = max((row['known_at'], observed_at),
                        key=lambda v: datetime.fromisoformat(v.replace('Z', '+00:00')))
            row['known_at'] = row['observed_at'] = known
        enriched.append(row)
    return enriched


def cfb_team_rush(group, row):
    """ESPN can publish team yardage alongside real college rushers (401935634)."""
    if group.get("name") != "rushing":
        return False
    player = row.get("athlete") or {}
    pid = player.get("id")
    return (isinstance(pid, str) and bool(re.fullmatch(r"-[1-9][0-9]{0,19}", pid))
            and player.get("uid") == "s:20~l:23~a:" + pid
            and player.get("firstName") == "" and player.get("lastName") == "Team"
            and player.get("displayName") in (" Team", "Team")
            and not any(player.get(k) for k in ("jersey", "position", "headshot", "guid", "links"))
            and not any(row.get(k) for k in ("starter", "didNotPlay", "ejected")))


def espn_box(body, sport, observed_at):
    from .. import espn, markets
    if sport not in ('wnba','cbb','cfb'):
        raise ValueError('not an expansion ESPN sport')
    family = 'football' if sport=='cfb' else 'basketball'
    parsed = espn.parse_summary(body, family)
    if not parsed['completed']:
        return []
    comp = body['header']['competitions'][0]
    teams = [x.get('team',{}).get('abbreviation') for x in comp.get('competitors',[])]
    by_tag = {x['team']['abbreviation']: str(x['team']['id']) for x in comp.get('competitors', [])
              if (x.get('team') or {}).get('abbreviation') and x['team'].get('id')}
    opponent_ids = {tag: other for tag in by_tag for name, other in by_tag.items() if tag != name} if len(by_tag)==2 else {}
    out = []
    explicit = {};details={}
    for team in body.get('boxscore',{}).get('players',[]):
        for group in team.get('statistics',[]):
            cols = group.get('keys') or group.get('names') or group.get('labels') or []
            for athlete in group.get('athletes',[]):
                if sport == 'cfb' and cfb_team_rush(group, athlete):
                    continue
                person=athlete.get('athlete',{});pid=person.get('id')
                details[pid]={'position':(person.get('position') or {}).get('abbreviation'),
                              'starter':athlete.get('starter'),'ejected':athlete.get('ejected'),
                              'did_not_play':athlete.get('didNotPlay') is True,
                              'headshot':(person.get('headshot') or {}).get('href')}
                explicit.setdefault(athlete.get('athlete',{}).get('id'),{}).update(
                    markets.espn_parts(cols,athlete.get('stats'),group.get('name')))
                if sport in ('cbb','wnba'):
                    values=dict(zip(cols,athlete.get('stats') or []));extra={}
                    for src,made,attempt in [('fieldGoalsMade-fieldGoalsAttempted','fgm','fga'),
                                             ('freeThrowsMade-freeThrowsAttempted','ftm','fta')]:
                        value=str(values.get(src,''))
                        if re.fullmatch(r'\d+-\d+',value):extra[made],extra[attempt]=map(float,value.split('-'))
                    for src,dest in [('offensiveRebounds','oreb'),('defensiveRebounds','dreb'),('fouls','fouls'),('plusMinus','plus_minus')]:
                        if number(values.get(src)) is not None:extra[dest]=number(values[src])
                    explicit[pid].update(extra)
                if sport=='cfb':
                    values=dict(zip(cols,athlete.get('stats') or []))
                    extra={}
                    mapping={'rushingTouchdowns':'rush_td','receivingTouchdowns':'rec_td',
                             'longRushing':'longest_rush','longReception':'longest_reception',
                             'longPassing':'longest_completion','totalKickingPoints':'kicking_points',
                             'fumblesLost':'fumbles_lost','totalTackles':'tackles','soloTackles':'solo_tackles',
                             'sacks':'sacks','tacklesForLoss':'tackles_for_loss'}
                    # An official return can be the scorer's only box category.
                    # Keep the explicit result without inventing an offensive snap.
                    if group.get('name') == 'puntReturns':
                        mapping.update(puntReturns='punt_returns',puntReturnTouchdowns='punt_return_td')
                    if group.get('name') == 'kickReturns':
                        mapping.update(kickReturns='kick_returns',kickReturnTouchdowns='kick_return_td')
                    for src,dest in mapping.items():
                        if number(values.get(src)) is not None:extra[dest]=number(values[src])
                    for src,dest in [('fieldGoalsMade/fieldGoalAttempts','field_goals'),('extraPointsMade/extraPointAttempts','extra_points')]:
                        val=str(values.get(src,''))
                        if re.fullmatch(r'\d+/\d+',val):extra[dest]=float(val.split('/')[0])
                    explicit[athlete['athlete']['id']].update(extra)
    for players in parsed['players'].values():
        for p in players:
            if sport in ('wnba', 'cbb') and details.get(p['id'], {}).get('did_not_play'):
                # Preserve an explicit final DNP as a participation observation,
                # not as a zero-stat game. Missing players and zero minutes alone
                # never enter this path. Conflicting participation cannot settle.
                if any(number(v) not in (None, 0) for v in explicit.get(p['id'], {}).values()):
                    raise ValueError('ESPN DNP contradicts recorded stats')
                out.append(_row(sport,'espn',comp['id'],p['id'],p['name'],p['team'],
                    next((x for x in teams if x != p['team']),None),parsed['start'],observed_at,{},
                    completed=True,participation='did_not_play',
                    participation_source='boxscore.players.statistics.athletes.didNotPlay',
                    **details.get(p['id'],{})))
                continue
            if not p['played'] or not explicit.get(p['id']):
                continue
            out.append(_row(sport,'espn',comp['id'],p['id'],p['name'],p['team'],
                next((x for x in teams if x != p['team']),None),parsed['start'],observed_at,explicit.get(p['id'],{}),
                **({'opponent_id':opponent_ids[p['team']]} if p['team'] in opponent_ids else {}),
                completed=True,**details.get(p['id'],{})))
    return cbb_confirmed_box(out) if sport == 'cbb' else out


def cbb_confirmed_box(rows):
    """ESPN can mark an entire roster DNP before the player table arrives.

    Treat that response as an unverified final, even if the opponent has
    stats. A personal DNP needs an actual appearance on the same team.
    """
    played = {r.get('team') for r in rows if r.get('stats')}
    if any(r.get('team') not in played and (r.get('context') or {}).get('did_not_play') is True
           for r in rows):
        return []
    return rows


VLR_ZONE = 'America/New_York'


def vlr_start(value, *, refuse_dst=True):
    """vlr.gg's data-utc-ts attribute is US Eastern wall time, not UTC, despite its name. Its own server-rendered text proves
    it: data-utc-ts "2026-12-10 06:35:00" is printed as "5:35 AM CST" (fixture valorant.html), and PrizePicks lists the
    match carried by vlr_upcoming.html (data-utc-ts 23:00) at 04:00Z. Summer follows New York daylight time: vlr match 675205
    shows data-utc-ts "2026-05-23 04:00:00" as "3:00 AM CDT" (08:00Z). A wall time skipped or repeated at a DST change cannot
    be placed exactly: pregame identity refuses it (no proof, retried later); a completed match (refuse_dst=False) takes the
    earlier reading, because raising there would hold the history cursor on that match (collect.py advances only on success).
    Settlement never needs that start: no proof can exist for a refused pregame time."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(VLR_ZONE)
    naive = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
    first, second = naive.replace(tzinfo=zone, fold=0), naive.replace(tzinfo=zone, fold=1)
    if refuse_dst and first.utcoffset() != second.utcoffset():
        raise ValueError('VLR start is ambiguous at a DST change')
    if refuse_dst and first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != naive:
        raise ValueError('VLR start does not exist at a DST change')
    return first.astimezone(timezone.utc).isoformat()


def _unique_player_maps(rows):
    """A same-page conflict is not a later correction. Keep other maps and players."""
    by_key = {}
    for row in rows:
        key = row['event_id'], row['scope'], row['player_id']
        if key not in by_key:
            by_key[key] = row
        elif by_key[key] != row:
            by_key[key] = None
    return [row for row in by_key.values() if row is not None]


def vlr_match(html, match_id, observed_at):
    from bs4 import BeautifulSoup
    from urllib.parse import parse_qs, urlsplit
    soup = BeautifulSoup(html,'html.parser')
    date = soup.select_one('.match-header-date [data-utc-ts]')
    status = soup.select_one('.match-header-vs-note')
    if not date or not status or 'final' not in status.get_text(' ',strip=True).lower():
        return []
    start = vlr_start(date['data-utc-ts'], refuse_dst=False)
    header = soup.select_one('.match-header-date').get_text(' ',strip=True)
    patch = re.search(r'Patch\s+([\d.]+)',header)
    out, map_positions = [], {}
    team_ids = []
    for a in soup.select('.match-header-link[href]'):
        link = re.match(r'^/team/(\d+)/', a['href'])
        node = a.select_one('.wf-title-med')
        if link and node:
            team_ids.append((node.get_text(' ', strip=True), link[1]))
    disabled = set()
    for item in soup.select('.vm-stats-gamesnav-item[data-game-id]'):
        gid = item['data-game-id']
        if item.get('data-disabled') == '1' and gid != 'all':
            disabled.add(gid)
            continue
        # The URL path identifies the series. Its game parameter identifies a
        # played map, independently of the ordinal and the map's display name.
        link = urlsplit(item.get('href') or '')
        series = re.match(r'^/(\d+)(?:/|$)', link.path)
        if series and series[1] != str(match_id):
            raise ValueError('VLR map link belongs to another series')
        if gid == 'all':
            continue
        games = parse_qs(link.query).get('game', [])
        if any(g != gid for g in games):
            raise ValueError('VLR map link disagrees with game ID')
        label = re.match(r'^([1-7])\s+', item.get_text(' ', strip=True))
        if not label:
            raise ValueError('VLR map position missing')
        pos = int(label[1])
        if gid in map_positions or pos in map_positions.values():
            raise ValueError('VLR map position ambiguous')
        map_positions[gid] = pos
    if disabled.intersection(map_positions):
        raise ValueError('VLR map status ambiguous')
    if not map_positions:
        # VLR omits navigation for an explicitly labelled Bo1. Its single
        # non-aggregate game is map 1; a missing map in a Bo3 is NOT equivalent.
        bo1 = any(re.fullmatch(r'Bo\s*1', n.get_text(' ', strip=True), re.I)
                  for n in soup.select('.match-header-vs-note'))
        games = [g for g in soup.select('.vm-stats-game')
                 if g.get('data-game-id') and g['data-game-id'] != 'all' and g['data-game-id'] not in disabled]
        if not games and disabled:
            return []
        if not bo1 or len(games) != 1:
            raise ValueError('VLR map navigation missing; cannot prove map positions')
        map_positions[games[0]['data-game-id']] = 1
    fields = {'kills':'kills','deaths':'deaths','assists':'assists','acs':'acs','adr':'adr',
              'kast':'kast_pct','hsp':'headshot_pct','fb':'first_kills','fd':'first_deaths','rating2':'rating'}
    for game in soup.select('.vm-stats-game'):
        gid = game.get('data-game-id')
        if not gid or gid == 'all' or gid in disabled:
            continue
        if gid not in map_positions:
            raise ValueError('VLR game is absent from map navigation')
        position = map_positions[gid]
        map_node = game.select_one('.map')
        # The parent also contains elapsed game time; it is not map identity.
        name_node = map_node.select_one('.map-name') if map_node else None
        if name_node is None and map_node is not None:
            for duration in map_node.select('.map-duration'):
                duration.decompose()
            name_node = map_node
        map_name = ' '.join(re.sub(r'\bPICK\b', '', name_node.get_text(' ',strip=True)).split()) if name_node else None
        scores = [number(x.get_text(strip=True)) for x in game.select('.vm-stats-game-header .score')]
        rounds = sum(scores) if len(scores) == 2 and all(n is not None and n >= 0 and n.is_integer() for n in scores) else None
        rows = game.select('.ovw-row')
        teams = {x.get_text(strip=True) for x in game.select('.ovw-player-tag')}
        names = [n.get_text(' ',strip=True) for n in game.select('.vm-stats-game-header .team-name')]
        tags = [n.get_text(' ',strip=True) for n in game.select('.vlr-rounds-row-col.mod-teams .vlr-rounds-tag')]
        opp_ids = {}
        if (len(team_ids)==len(tags)==len(teams)==2 and set(tags)==teams and all(tags)
                and names == [t[0] for t in team_ids] and len(set(names))==2 and team_ids[0][1]!=team_ids[1][1]):
            opp_ids = {tags[i]:team_ids[1-i][1] for i in (0,1)}
        for r in rows:
            player = r.select_one('a[href^="/player/"]')
            if not player:
                continue
            pid = re.match(r'^/player/([1-9]\d*)(?:/|$)',player['href'])
            if not pid:
                continue
            name = r.select_one('.ovw-player-name'); team = r.select_one('.ovw-player-tag')
            team = team.get_text(strip=True) if team else None
            stats = {}
            for src,dest in fields.items():
                n = r.select_one(f'[data-col="{src}"] .mod-both')
                stats[dest] = number(n.get_text(strip=True)) if n else None
            if stats.get('kills') is None or stats['kills'] < 0 or not stats['kills'].is_integer() or rounds is None or rounds <= 0:
                continue
            stats['rounds'] = rounds
            stats['kills_per_round'] = stats['kills']/rounds
            agents = [x.get('alt') for x in r.select('.mod-agents img')]
            out.append(_row('valorant','vlr',match_id,pid[1],name.get_text(strip=True) if name else None,
                team,next((x for x in teams if x!=team),None) if len(teams)==2 else None,start,observed_at,stats,
                **({'opponent_id':opp_ids[team]} if team in opp_ids else {}),
                scope=f'map{position}',map_id=gid,map_name=map_name,map_position=position,
                agents=agents,patch=patch[1] if patch else None,completed=True))
    return _unique_player_maps(out)


def cod_page(html):
    """Public server-rendered state only; no private API, auth or inferred endpoints."""
    from bs4 import BeautifulSoup
    node = BeautifulSoup(html,'html.parser').select_one('script#__NEXT_DATA__')
    if not node:
        raise ValueError('Breaking Point did not return its public page data')
    return json.loads(node.string or node.get_text())['props']['pageProps']


def cod_match(html, observed_at):
    from collections import Counter
    page = cod_page(html)
    match = page.get('initialMatchState') or {}
    if match.get('status') != 'complete' or match.get('deleted_at'):
        return []

    def conflicts(a, b):
        return a not in (None, '') and b not in (None, '') and str(a) != str(b)

    event = match.get('events') or {}
    season = event.get('seasons') or {}
    if conflicts(match.get('event_id'), event.get('id')) or conflicts(event.get('season_id'), season.get('id')):
        return []
    # A veto, deleted restart or unplayed slot is not a result. A repeated
    # map name is fine, but two scored games in one slot cannot both count.
    games = [g for g in match.get('games', []) if g.get('winner_id') and not g.get('deleted_at')
             and type(g.get('game_num')) is int and any(not p.get('deleted_at') for p in g.get('player_stats') or [])]
    if not games:
        return []
    positions = Counter(g['game_num'] for g in games)
    game_ids = Counter(g.get('id') for g in games)
    teams = (match['team_1_id'], match['team_2_id'])
    if not all(teams) or teams[0] == teams[1]:
        return []
    best_of = number(match.get('best_of'))
    out = []
    for game in games:
        pos = game['game_num']
        if (pos < 1 or (best_of is not None and pos > best_of) or positions[pos] != 1
                or not game.get('id') or game_ids[game['id']] != 1 or game['winner_id'] not in teams
                or conflicts(game.get('match_id'), match['id'])
                or any(game.get(t) is not None and game[t] not in teams for t in ('team_1_id','team_2_id'))):
            continue
        mode = (game.get('modes') or {}).get('name')
        for p in game.get('player_stats',[]):
            if (p.get('deleted_at') or not p.get('player_id') or p.get('match_id') != match['id']
                    or p.get('game_id') != game['id']):
                continue
            # map_id is the arena, game_id the particular play of that arena.
            if (p.get('team_id') not in teams or conflicts(p.get('map_id'), game.get('map_id'))
                    or conflicts(p.get('mode_id'), game.get('mode_id'))
                    or conflicts(p.get('event_id'), match.get('event_id') or event.get('id'))
                    or conflicts(p.get('season_id'), season.get('id') or event.get('season_id'))):
                continue
            fields = ('kills','deaths','assists','damage','hill_time','first_blood_count','first_death_count','snd_rounds')
            stats = {k:number(p.get(k)) for k in fields}
            if stats['kills'] is None or stats['kills'] < 0 or not stats['kills'].is_integer():
                continue
            m,s = number(game.get('gametime_min')),number(game.get('gametime_sec'))
            # An explicitly different player clock cannot inherit a full
            # map's exposure. Retain the official counts for exact totals.
            player_clock = (p.get('gametime_min'), p.get('gametime_sec'))
            same_clock = (player_clock == (None,None) or tuple(map(number, player_clock)) == (m,s))
            stats['minutes'] = (m+s/60 if same_clock and m is not None and s is not None
                                and m.is_integer() and s.is_integer() and m>=0 and 0<=s<60 else None)
            if mode == 'Search & Destroy':
                scores = [number(game.get('team_1_score')),number(game.get('team_2_score'))]
                stats['rounds'] = sum(scores) if all(n is not None and n >= 0 and n.is_integer() for n in scores) else None
                if p.get('snd_rounds') is not None and stats['snd_rounds'] != stats['rounds']:
                    stats['rounds'] = None
                if stats.get('rounds') and stats['rounds']>0:
                    stats['kills_per_round'] = stats['kills']/stats['rounds']
            elif stats['minutes'] and stats['minutes']>0:
                stats['kills_per_10_minutes'] = stats['kills']/stats['minutes']*10
            opponent = match['team_2_id'] if p['team_id']==match['team_1_id'] else match['team_1_id']
            out.append(_row('cod','breakingpoint',match['id'],p['player_id'],p.get('player_tag'),p['team_id'],
                opponent,match['datetime'],observed_at,stats,scope=f'map{pos}',map_position=pos,
                map_id=game.get('map_id'),map_name=(game.get('maps') or {}).get('name'),mode=mode,
                mode_id=game.get('mode_id'),season=p.get('season_id'),event_type=p.get('event_type'),
                title_id=season.get('title_id'),
                best_of=match.get('best_of'),completed=True))
    return _unique_player_maps(out)


def selected_series(rows, player_id, positions, stat):
    """Exact map-position totals; incomplete or duplicated maps cannot become a series total."""
    positions = tuple(positions)
    if not positions or len(set(positions)) != len(positions) or any(type(p) is not int or p<1 for p in positions):
        raise ValueError('invalid map positions')
    groups = {}
    for row in rows:
        if row['player_id'] != player_id or row.get('context',{}).get('map_position') not in positions:
            continue
        groups.setdefault(row['event_id'],[]).append(row)
    out = []
    def instant(value):
        result = datetime.fromisoformat(value.replace('Z','+00:00'))
        if result.tzinfo is None:
            raise ValueError('series timestamp requires timezone')
        return result
    for event, maps in groups.items():
        if len(maps)!=len(positions) or {m['context']['map_position'] for m in maps}!=set(positions):
            continue
        if len({instant(m['start']) for m in maps}) != 1 or any(
            len({m.get(field) for m in maps}) != 1 for field in ('sport','team','opponent')
        ):
            continue
        maps = sorted(maps, key=lambda m: positions.index(m['context']['map_position']))
        values=[m['stats'].get(stat) for m in maps]
        if any(number(x) is None for x in values):
            continue
        out.append(dict(event_id=event,start=maps[0]['start'],value=sum(values),positions=list(positions),
                        known_at=max((m['known_at'] for m in maps),key=instant),maps=[m['context'].get('map_name') for m in maps],
                        opponent=maps[0].get('opponent'),
                        context={'map_contexts':[m['context'] for m in maps]}))
    return sorted(out,key=lambda x:instant(x['start']),reverse=True)
