"""Exact new-sport platform identity and market contracts, with shared wager rules."""
import hashlib
import json
import re
from datetime import datetime,timezone
from scout_flags import pp_all_lines
from .. import markets,pp_wager
from . import alternates,college_fixture,research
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

# every-line-1223: PrizePicks' other words for the stats of the college and hockey boards. A label that is in neither table keeps the
# app's own words (alternates.key), so a new market is on the board the minute the app lists it.
# research.EXTRA holds the formulas our box scores have the parts for.
PP_MORE = {
 'cfb':{'Receiving TDs':'rec_td','Rushing TDs':'rush_td','Passing TDs':'pass_td','Interceptions':'pass_int','Anytime TDs':'rush_rec_td',
        'Rush+Rec TDs':'rush_rec_td','Pass+Rush+Rec TDs':'pass_rush_rec_td','Tackles+Ast':'tackles','Sacks':'sacks',
        'Longest Pass Completion':'longest_completion'},
 'nhl':{'Goals Allowed':'goals_allowed','Power Play Points':'power_play_points','Penalty Minutes':'penalty_minutes','SOG':'shots_on_goal'},
}
PP_MORE['cbb']=PP_MORE['wnba']={'FG Made':'fg_made','FG Attempted':'fg_attempted','Free Throws Made':'free_throws_made',
        'Free Throws Attempted':'free_throws_attempted','3-PT Attempted':'threes_attempted','Two Pointers Made':'twos_made',
        'Two Pointers Attempted':'twos_attempted','Offensive Rebounds':'offensive_rebounds','Defensive Rebounds':'defensive_rebounds',
        'Personal Fouls':'personal_fouls','Fantasy Score':'fantasy'}
# the period of a line: PrizePicks' duration name, or the ending of its league's name (CFB1H)
PARTS = {'1H':'first_half','2H':'second_half','1Q':'q1','2Q':'q2','3Q':'q3','4Q':'q4','1P':'p1','2P':'p2','3P':'p3'}
SCOPES = {'Full':'full_game','Full Game':'full_game',**PARTS,'1st Half':'first_half','2nd Half':'second_half','1st Quarter':'q1',
          '2nd Quarter':'q2','3rd Quarter':'q3','4th Quarter':'q4','1st Period':'p1','2nd Period':'p2','3rd Period':'p3'}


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


def market(sport,label,duration,part=None,combo=False):
    """(stat, period, known) of any PrizePicks line: period() where it knows the market, else the app's own words under a key of
    their own. part: the period a child league stands for (CFB1H); its lines must say the same. (None, None, False) = no period."""
    if not isinstance(label,str) or not label.strip() or len(label)>120:return None,None,False
    if not part and not combo:
        stat,scope=period(sport,label,duration)
        if stat:return stat,scope,True
    if sport in ('valorant','cod'):
        m=re.fullmatch(r'MAPS? (\d)(?:-(\d))?',str(duration or ''),re.I)
        scope='series' if duration=='Full' else f'map{m[1]}' if m and not m[2] else f'maps{m[1]}_{m[2]}' if m and m[1]<m[2] else None
        named=re.match(r'MAPS? \d(?:-\d)? ',label,re.I)
        if named and named[0].strip().upper()!=str(duration or '').strip().upper():return None,None,False
        words=label[named.end():] if named else label
    else:
        scope,words=SCOPES.get(duration),label.strip()
        named=PARTS.get(words[:2]) if words[2:3]==' ' else None
        if named:                                         # "1H Points": the period is in the stat's name
            if scope not in (named,'full_game'):return None,None,False
            scope,words=named,words[3:]
        if part and scope!=part:return None,None,False
    if not scope:return None,None,False
    if combo:return alternates.key(words,True),scope,False
    if label.rstrip().endswith('(Combo)'):return None,None,False   # says two players, names one: whose line it is, is not known
    stat=PP_MARKETS[sport].get(words) or PP_MORE.get(sport,{}).get(words)
    return stat or alternates.key(words),scope,bool(stat)


def view_only(offer):
    """A PrizePicks market or period of every-line-1223: no model covers it, so it takes no forecast slot and no stored receipt."""
    return offer.get('platform')=='prizepicks' and (str(offer.get('stat')).startswith('pp_') or offer.get('scope') in PARTS.values()
        or offer.get('stat') in research.EXTRA.get(offer.get('sport'),{}))


def prizepicks(body,sport,observed_at,league=None,part=None):
    """league: the number the rows are listed under when PrizePicks moved this sport (pp_slate.moved); else the known one.
    part: the period of a child league (pp_slate.children). 'offers' = the standard lines, 'alternates' = the goblins and demons."""
    now=utc(observed_at);want=str(league or PP_LEAGUES.get(sport))
    if sport not in PP_LEAGUES or not now or not isinstance(body.get('data'),list):
        raise ValueError('invalid source index/sport/time')
    inc={(x.get('type'),str(x.get('id'))):x for x in body.get('included',[])}
    unique = college_fixture.unique_resources(sport, body.get("included", []))
    rows=[];excluded={};others=[];unnamed={};every=pp_all_lines.on()
    def skip(why):excluded[why]=excluded.get(why,0)+1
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
        if str(ref('league').get('id'))!=want or str(player.get('league_id')) not in ((want,str(PP_LEAGUES[sport])) if part else (want,)):
            skip('league_mismatch');continue
        both=player.get('combo') is True and len(str(player.get('display_name') or player.get('name') or '').split(' + '))==2
        if every:
            stat,scope,known=market(sport,a.get('stat_type',''),duration,part,both)
        else:
            stat,scope=(None,None) if part else period(sport,a.get('stat_type',''),duration)
            known=True;both=False
        combo=(sport=='cod' and player.get('combo') is True and a.get('stat_type')=='MAPS 1-2 Kills (Combo)'
               and duration=='MAPS 1-2' and len(str(player.get('display_name') or player.get('name') or '').split(' + '))==2)
        if combo:stat,scope,known='combo_kills','maps1_2',True
        if stat and not known or not stat:
            words=f"{str(a.get('stat_type'))[:60]}|{str(duration)[:16]}"
            if words in unnamed or len(unnamed)<60:unnamed[words]=unnamed.get(words,0)+1
        if not stat:skip('unsupported_market_period');continue
        start=utc(a.get('start_time') or game.get('start_time'));line=number(a.get('line_score'))
        if not start or start<=now or line is None:skip('invalid_or_started');continue
        if a.get('status')!='pre_game' or a.get('is_live') or a.get('in_game') or a.get('is_promo') or a.get('flash_sale_line_score') is not None or (player.get('combo') and not (combo or both)):
            skip('not_standard_pregame');continue
        variant=a.get('odds_type')
        if variant!='standard' and not (every and variant in alternates.VARIANTS):skip('alternate_line');continue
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
        (rows if variant=='standard' else others).append(row)
    return {'offers':rows,'excluded':excluded,'received':len(body['data']),
            **({'alternates':others,'unnamed':unnamed} if every else {})}
