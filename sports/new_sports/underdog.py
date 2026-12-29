"""Verified Underdog offers in the same exact sport, period and side contract."""
import hashlib
import json
from .. import markets,net
from ..lines import UD_URL,UD_HEADERS
from .history import number
from .offers import utc, nhl_goalies_on
from . import ud_periods

SPORT_IDS={'cbb':'CBB','cfb':'CFB','wnba':'WNBA','nhl':'NHL','valorant':'VAL','cod':'ESPORTS'}

# Exact provider stat types, independent of the 1st-period and fantasy markets.
_GOALIES = {
    'saves': ('saves', 'Saves', '89b66432-4568-42c6-a228-52d61157ab1f'),
    'goals_against': ('goals_allowed', 'Goals Against', '7df861d9-a848-4887-9a99-20378b3eb520'),
}


def _goalie(line, ou, stat, app, player, game, team_ids, pair):
    try:
        _, label, stat_id = _GOALIES[stat["stat"]]
        return (stat["display_stat"] == label and stat["pickem_stat_id"] == stat_id
                and stat["graded_by"] == "high_score" and game["type"] == "Game" and app["type"] == "Player"
                and stat["appearance_id"] == app["id"] and stat["match_id"] == app["match_id"] == game["id"]
                and player["id"] == app["player_id"] and player["team_id"] == app["team_id"]
                and player["position_name"] == "G" and player["position_display_name"] == "Goalie"
                and player["position_id"] == app["position_id"] == "8f9a16bc-b136-4198-86e9-d3bed6706df6"
                and all(team_ids) and len(set(team_ids)) == 2 and len(pair) == 2 and all(pair) and pair[0] != pair[1]
                and line["id"] and line["over_under_id"] == ou["id"] and line["live_event"] is False
                and line.get("live_event_stat") is None
                and not ou.get("prediction_market") and not ou.get("scoring_type_id") and not ou.get("multi_provider")
                and line.get("expires_at") is None and len(line["options"]) == 2
                and {o["choice"] for o in line["options"]} == {"higher", "lower"}
                and all(o["id"] and o["status"] == "active" and o["over_under_line_id"] == line["id"]
                        and o.get("appearance_id") in (None, app["id"]) for o in line["options"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


# Names and scopes observed in the public feed, retained in dated fixtures.
EXACT_MARKETS={
    'cod':{'kills_on_game_1':('kills','map1'),'kills_on_game_2':('kills','map2')},
    'nhl':{k:(v,'full_game') for k,v in {'goals':'goals','assists':'assists',
           'points':'points','shots':'shots_on_goal','plus_minus':'plus_minus'}.items()},
    # ns-estimates-1212: 'Kills on Maps 1+2+3' (live 2026-12-12: all 10 UD Valorant lines, stat|Game|Game) is the exact stat
    # PrizePicks 'MAPS 1-3 Kills' already maps to (offers.period): ns-base-3 models it per map over maps 1-3, conditional on
    # every scoped map played, and Underdog voids a pick whose stated map is not played (settle RULES 'scoped_map_not_played').
    'valorant':{'kills_on_maps_1_2':('kills','maps1_2'),'kills_on_maps_1_2_3':('kills','maps1_3')},
}


def fetch(sport):
    return net.get_json(UD_URL,params={'sport_id':SPORT_IDS[sport]},headers=UD_HEADERS,
                        timeout=25,tries=1,max_bytes=8_000_000)


def _index(rows,sport):
    """A conflicting entity ID in a physical slate cannot choose a player by order."""
    out={}
    for item in rows:
        key=str(item["id"])
        if sport not in ("cod","valorant") and key in out and out[key]!=item:
            out[key]=None
        else:
            out[key]=item
    return out


def parse(body,sport,observed_at):
    if sport not in SPORT_IDS or not utc(observed_at):raise ValueError('unsupported sport/time')
    if any(not isinstance(body.get(k),list) for k in ('appearances','games','players','over_under_lines')):
        raise ValueError('Underdog index schema missing')
    from .. import slate_envelope
    slate_envelope.check(body, len(body['over_under_lines']))
    now=utc(observed_at);apps=_index(body['appearances'],sport);players=_index(body['players'],sport)
    games=_index(body['games'],sport);rows=[];excluded={}
    # lc-1212: which provider markets were dropped as unsupported (stat|match type), so a fully excluded board names its cause
    # without storing raw provider bodies. Bounded; counts only, never a grade input.
    markets_out={}
    family='football' if sport=='cfb' else 'basketball'
    if sport=='cbb':
        from .cbb_roster import provider_number, unique_provider_numbers
        unique=unique_provider_numbers(body['players'])
    from .source_counts import Capture
    audit=Capture()
    def skip(why):
        excluded[why]=excluded.get(why,0)+1
        audit.reject(why)
    for line in body['over_under_lines']:
        ou=line.get('over_under') or {};stat=ou.get('appearance_stat') or {}
        app=apps.get(str(stat.get('appearance_id'))) or {};player=players.get(str(app.get('player_id'))) or {}
        game=games.get(str(app.get('match_id'))) or {}
        mk,scope=EXACT_MARKETS[sport].get(stat.get('stat'),(None,None)) if sport in EXACT_MARKETS else (markets.UD[family].get(stat.get('stat')),'full_game')
        if not mk:
            mk,scope=ud_periods.resolve(sport,stat.get('stat'))
        goalie = sport == "nhl" and stat.get("stat") in _GOALIES and nhl_goalies_on()
        if goalie:
            mk, scope = _GOALIES[stat["stat"]][0], "full_game"
        audit.observe(mk,scope,stat.get('stat'),stat.get('match_type'),identity=(line.get('id'),line.get('stat_value')))
        if player.get('sport_id')!=SPORT_IDS[sport] or game.get('sport_id')!=SPORT_IDS[sport]:skip('league_mismatch');continue
        if any(row.get('sport_id') not in (None, SPORT_IDS[sport]) for row in (app, stat, ou, line)):
            skip('league_mismatch');continue
        # ESPORTS is a multi-title provider hub. Exact CoD tag + same team
        # across player, appearance and event are required for this adapter.
        if sport=='cod' and (player.get('first_name')!='CoD:' or player.get('team_id')!=app.get('team_id')
                             or not (player.get('last_name') or '').strip()):
            skip('unverified_game_title');continue
        if not mk or app.get('match_type')!='Game' or stat.get('match_type')!='Game' or str(stat.get('match_id'))!=str(app.get('match_id')):
            k=f"{stat.get('stat')}|{stat.get('match_type')}|{app.get('match_type')}"[:80]
            if k in markets_out or len(markets_out)<40:markets_out[k]=markets_out.get(k,0)+1
            skip('unsupported_market_period');continue
        if not ud_periods.consistent(sport,stat['stat'],stat.get('display_stat'),mk,scope):
            skip('conflicting_market_label');continue
        start=utc(game.get('scheduled_at'));value=number(line.get('stat_value'))
        if not start or start<=now or game.get('status')!='scheduled' or line.get('status')!='active' or line.get('live_event'):
            skip('not_pregame');continue
        if value is None or line.get('line_type')!='balanced' or line.get('non_discounted_stat_value') is not None or ou.get('boost') or ou.get('supercharge_type') or ou.get('category')!='player_prop':
            skip('not_standard');continue
        # Underdog VAL also supplies neutral fixtures as "LEON vs 9Z".
        # Keep the provider's slot order. Require matching athlete and appearance
        # IDs for the team, and unambiguous labels in BOTH fields. A quote on
        # its own never proves the VLR roster or fixture.
        short_title = game.get('abbreviated_title') or ''
        full_title = game.get('full_team_names_title') or ''
        team_ids=[game.get('away_team_id'),game.get('home_team_id')]
        neutral = sport == 'valorant' and (' vs ' in short_title or ' vs ' in full_title)
        separator = ' vs ' if neutral else ' @ '
        pair = short_title.split(separator)
        full = full_title.split(separator)
        if goalie and not _goalie(line, ou, stat, app, player, game, team_ids, pair):
            skip('unverified_goalie');continue
        if sport=='nhl' and scope=='first_period' and (
                stat.get('display_stat')!='1st Period Shots on Goal'
                or player.get('position_name') not in ('C','D','LW','RW')
                or player.get('team_id')!=app.get('team_id') or not all(team_ids)
                or len(set(team_ids))!=2 or len(pair)!=2 or len(set(pair))!=2 or not all(pair)):
            skip('unverified_period_skater');continue
        if neutral:
            if (' @ ' in short_title or ' @ ' in full_title
                    or any(len(labels)!=2 or not all(t.strip() for t in labels)
                           or len({t.strip().casefold() for t in labels})!=2 for labels in (pair,full))
                    or not all(team_ids) or team_ids[0]==team_ids[1]
                    or player.get('team_id')!=app.get('team_id')):
                skip('unverified_team');continue
        if len(pair)!=2 or app.get('team_id') not in team_ids or not app.get('team_id'):
            skip('unverified_team');continue
        index=team_ids.index(app['team_id']);sides={};invalid=False
        for option in line.get('options') or []:
            if option.get('status')!='active':continue
            if (sport not in ('valorant','cod') and option.get('over_under_line_id') is not None
                    and str(option['over_under_line_id']) != str(line.get('id'))):
                invalid=True;break
            side={'higher':'over','lower':'under'}.get(option.get('choice'))
            mult=number(option.get('payout_multiplier'))
            if side is None or side in sides or mult is None or mult<=0:invalid=True;break
            sides[side]={'multiplier':mult,'option_id':option.get('id'),
                         'display_decimal_price':number(option.get('decimal_price'))}
        if invalid or not sides:skip('unknown_offered_sides');continue
        name=' '.join(x for x in (player.get('first_name'),player.get('last_name')) if x)
        if sport=='cod':name=player['last_name'].strip()
        if not name or not line.get('id'):skip('missing_identity');continue
        row={'sport':sport,'platform':'underdog','offer_id':str(line['id']),
             'event_id':f'{sport}:underdog:{game["id"]}','player_id':f'{sport}:underdog:{player["id"]}',
             'player':name,'role':player.get('position_name'),'team':pair[index],
             'team_name':full[index] if len(full)==2 else pair[index],'teams':pair,'opponent':pair[1-index],
             'match':game.get('abbreviated_title'),'stat':mk,'label':stat.get('display_stat'),
             'scope':scope,'line':value,'variant':'standard','start':start,'sides':sides,
             'observed_at':now,'source_updated_at':utc(line.get('updated_at')),'identity_status':'provider_only'}
        # ns-refusals-1212: the provider's own full name of the opponent (exact label, identity only). Kept out of the
        # revision so adding it re-queues no quote.
        if len(full)==2 and full[1-index].strip():row['opponent_name']=full[1-index].strip()
        if sport=='cod':
            # This provider's abbreviations do not agree with Breaking Point.
            # Preserve its short matchup for display, require BOTH full names.
            if len(full)!=2 or not all(t.strip() for t in full) or full[0]==full[1] or len(set(team_ids))!=2:
                skip('unverified_team');continue
            row.update(team=full[index],opponent=full[1-index],teams=full)
        row['revision']=hashlib.sha256(json.dumps({k:v for k,v in row.items() if k not in ('observed_at','source_updated_at','opponent_name')},sort_keys=True).encode()).hexdigest()
        # Supplemental identity evidence only. Like opponent_name, it is not
        # part of the price revision. A derived match rechecks both on use.
        if sport=='cbb':
            number_seen=provider_number(player,app,team_ids,unique)
            if number_seen is not None:
                row['cbb_number']=number_seen
        rows.append(row)
    parsed={'offers':rows,'excluded':excluded,'excluded_markets':markets_out,'received':len(body['over_under_lines'])}
    if any(r.get('line_type')=='alternate' for r in body['over_under_lines']):
        from . import price_options
        price_options.underdog(parsed,body,sport,SPORT_IDS[sport],now)
    parsed['market_audit']=audit.report(rows,len(body['over_under_lines']))
    return parsed
