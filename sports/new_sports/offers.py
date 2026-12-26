"""Exact new-sport platform identity and market contracts, with shared wager rules."""
import hashlib
import json
import re
from datetime import datetime,timezone
from .. import markets,pp_wager
from . import college_fixture
from .history import number

PP_LEAGUES={'mlb':2,'nhl':8,'wnba':3,'cbb':20,'cfb':15,'valorant':159,'cod':145}
PP_MARKETS={
 'wnba':dict(markets.PP['basketball']), 'cbb':dict(markets.PP['basketball']),
 'cfb':{**markets.PP['football'],'Rush TDs':'rush_td','Rec TDs':'rec_td','Longest Rush':'longest_rush',
        'Longest Reception':'longest_reception','Longest Completion':'longest_completion',
        'FG Made':'field_goals','PAT Made':'extra_points','Kicking Points':'kicking_points'},
 'nhl':{'Time On Ice':'minutes','Faceoffs Won':'faceoffs_won','Goals':'goals','Assists':'assists','Points':'points','Shots On Goal':'shots_on_goal',
        'Blocked Shots':'blocked_shots','Saves':'saves','Goalie Saves':'saves','Hits':'hits','Plus/Minus':'plus_minus'},
 'mlb':{'Hits':'hits','Total Bases':'total_bases','Home Runs':'home_runs','Runs':'runs','RBIs':'rbi',
        'Hits+Runs+RBIs':'hits_runs_rbi','Stolen Bases':'stolen_bases','Pitcher Strikeouts':'pitcher_strikeouts',
        'Pitching Outs':'pitcher_outs','Earned Runs Allowed':'earned_runs','Hits Allowed':'hits_allowed','Walks Allowed':'walks_allowed'},
 'valorant':{'Kills':'kills','Assists':'assists','Deaths':'deaths','Headshots':'headshots'},
 'cod':{'Kills':'kills','Assists':'assists','Deaths':'deaths','Damage':'damage'},
}


def utc(value):
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return d.astimezone(timezone.utc).isoformat() if d.tzinfo else None
    except ValueError:return None


def period(sport,label,duration):
    """Never use all-series results to score a Maps 1–2 or Map 1 line."""
    if sport not in ('valorant','cod'):
        return (PP_MARKETS[sport].get(label),'full_game') if duration=='Full' else (None,None)
    if sport=="cod" and (label,duration) in (("MAP 3 K/D","MAP 3"),("Series K/D","Full")):
        return "kd_ratio","map3" if duration=="MAP 3" else "series"
    # Source variants must state scope; generic full-series kills are not Maps 1–2.
    match=re.fullmatch(r'(?:MAPS?|Maps?) (\d)(?:-(\d))? (Kills|Assists|Deaths|Damage|Headshots)',label)
    if match:
        if duration != label[:match.start(3)].strip():return None,None
        first,last=int(match[1]),int(match[2] or match[1])
        if first<1 or last<first or last>7:return None,None
        stat=PP_MARKETS[sport].get(match[3])
        return stat,(f'map{first}' if first==last else f'maps{first}_{last}')
    return None,None


def prizepicks(body,sport,observed_at,league=None):
    """league: the number the rows are listed under when PrizePicks moved this sport (pp_slate.moved); else the known one."""
    now=utc(observed_at);want=str(league or PP_LEAGUES.get(sport))
    if sport not in PP_LEAGUES or not now or not isinstance(body.get('data'),list):
        raise ValueError('invalid source index/sport/time')
    from .. import slate_envelope
    slate_envelope.check(body, len(body['data']))
    inc={(x.get('type'),str(x.get('id'))):x for x in body.get('included',[])}
    unique = college_fixture.unique_resources(sport, body.get("included", []))
    rows=[];excluded={}
    from .source_counts import Capture
    audit=Capture()
    def skip(why):
        excluded[why]=excluded.get(why,0)+1
        audit.reject(why)
    # ns-refusals-1212: each game's teams as the provider itself labels them (abbreviation -> market + nickname, e.g.
    # IND -> 'Indiana Hoosiers'), read from the players it lists in that same game. Exact provider labels, identity only;
    # an abbreviation with two different labels in one game names nobody.
    labels={}
    for p in body['data']:
        r=((p.get('relationships') or {}).get('new_player') or {}).get('data') or {}
        g=((p.get('relationships') or {}).get('game') or {}).get('data') or {}
        pl=(inc.get((r.get('type'),str(r.get('id')))) or {}).get('attributes') or {}
        if g.get('id') and pl.get('team') and pl.get('market') and pl.get('team_name') and not pl.get('combo'):
            labels.setdefault((str(g['id']),pl['team']),set()).add(f"{pl['market']} {pl['team_name']}".strip())
    for p in body['data']:
        a=p.get('attributes') or {};rel=p.get('relationships') or {}
        def ref(k):return (rel.get(k) or {}).get('data') or {}
        def item(k):
            r=ref(k);return (inc.get((r.get('type'),str(r.get('id')))) or {}).get('attributes') or {}
        player=item('new_player');game=item('game');duration=item('duration').get('name')
        if str(ref('league').get('id'))!=want or str(player.get('league_id'))!=want:
            audit.observe(None,None,a.get('stat_type'),duration)
            skip('league_mismatch');continue
        stat,scope=period(sport,a.get('stat_type',''),duration)
        combo=(sport=='cod' and player.get('combo') is True and a.get('stat_type')=='MAPS 1-2 Kills (Combo)'
               and duration=='MAPS 1-2' and len(str(player.get('display_name') or player.get('name') or '').split(' + '))==2)
        if combo:stat,scope='combo_kills','maps1_2'
        audit.observe(stat,scope,a.get('stat_type'),duration)
        if not stat:skip('unsupported_market_period');continue
        start=utc(a.get('start_time') or game.get('start_time'));line=number(a.get('line_score'))
        if not start or start<=now or line is None:skip('invalid_or_started');continue
        if a.get('status')!='pre_game' or a.get('is_live') or a.get('in_game') or a.get('is_promo') or a.get('flash_sale_line_score') is not None or (player.get('combo') and not combo):
            skip('not_standard_pregame');continue
        variant=a.get('odds_type')
        if variant!='standard':skip('alternate_line');continue
        sides=pp_wager.sides(a.get('allowed_wager_types'),variant)
        if not sides:skip('unknown_offered_sides');continue
        if not p.get('id') or not ref('game').get('id') or not ref('new_player').get('id'):
            skip('missing_identity');continue
        teams=((game.get('metadata') or {}).get('game_info') or {}).get('teams') or {}
        pair=[(teams.get(k) or {}).get('abbreviation') for k in ('away','home')]
        opponent=a.get('description')
        # Esports descriptions append the explicit market duration, e.g.
        # "TOR MAPS 1-2". Remove only the exact verified duration suffix;
        # never strip arbitrary trailing words from a team's identity.
        if sport in ('cod','valorant') and isinstance(opponent,str) and duration:
            suffix=' '+duration
            if opponent.endswith(suffix):opponent=opponent[:-len(suffix)].strip()
        row={'sport':sport,'platform':'prizepicks','offer_id':str(p['id']),
             'event_id':f'{sport}:prizepicks:{ref("game")["id"]}',
             'player_id':f'{sport}:prizepicks:{ref("new_player")["id"]}',
             'player':player.get('display_name') or player.get('name'),'role':player.get('position'),
             'team':player.get('team'),'team_name':player.get('team_name'),'teams':[x for x in pair if x],
             'opponent':opponent,'source_description':a.get('description'),
             'match':' @ '.join(x for x in pair if x) or a.get('description'),
             'stat':stat,'label':a['stat_type'],'scope':scope,'line':line,'variant':variant,'start':start,
             'sides':{s:{'multiplier':None} for s in sides},'observed_at':now,
             'source_updated_at':utc(a.get('updated_at')),'identity_status':'provider_only'}
        other=[x for x in pair if x and x!=player.get('team')]
        named=labels.get((str(ref('game')['id']),other[0])) if len(other)==1 and len(pair)==2 else None
        if named and len(named)==1:row['opponent_name']=next(iter(named))   # kept out of the revision (no quote re-queued)
        elif not named and unique:
            # A team can be on the schedule without a single listed player.
            # Preserve refusals when the player labels already conflict.
            label = college_fixture.opponent_label(row, ref("game"), ref("new_player"), inc, unique, utc)
            if label:
                row["opponent_name"] = label
        row['revision']=hashlib.sha256(json.dumps({k:v for k,v in row.items() if k not in ('observed_at','source_updated_at','opponent_name')},sort_keys=True).encode()).hexdigest()
        rows.append(row)
    return {'offers':rows,'excluded':excluded,'received':len(body['data']),
            'market_audit':audit.report(rows,len(body['data']))}
