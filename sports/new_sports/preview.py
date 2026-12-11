"""Private data-readiness snapshot; never a member board or a grade fallback.

Every row keeps its exclusion reason so failures cannot masquerade as an empty
slate. Source work belongs to collectors; this builder only reads bounded files.
"""
import argparse
import json
import re
from collections import Counter, OrderedDict
from datetime import datetime,timezone
from pathlib import Path
from . import discover,identity,research,store
from .catalog import NEW_SPORTS
from .archive import save


def positions(scope):
    if scope=='full_game':return None
    m=re.fullmatch(r'map(\d)',scope)
    if m:return [int(m[1])]
    m=re.fullmatch(r'maps(\d)_(\d)',scope)
    if m and 1<=int(m[1])<=int(m[2])<=7:return list(range(int(m[1]),int(m[2])+1))
    raise ValueError('unsupported exact period')


def build(root,sport,*,now=None):
    if sport not in NEW_SPORTS:raise ValueError('unknown expansion sport')
    now=now or datetime.now(timezone.utc).isoformat();directory=Path(root)/sport
    paths=[p for p in (directory/'offers.json',directory/'underdog-offers.json') if p.exists()]
    report={'sport':sport,'built_at':now,'member_ready':False,'research_ready':0,'rows':[],
            'remaining':['validated_projection','platform_settlement','member_journey_checks']}
    if not paths:return {**report,'state':'awaiting_offers'}
    offers=[];source_states={};exclusions={};fresh=False
    for path in paths:
        board=json.loads(path.read_text())
        if board.get('sport')!=sport:raise ValueError('quote snapshot sport mismatch')
        age=(identity.instant(now)-identity.instant(board['built_at'])).total_seconds()
        source='underdog' if path.name.startswith('underdog') else 'prizepicks'
        source_states[source]={'age_seconds':age,'fresh':0<=age<=1800}
        if not 0<=age<=1800:continue
        fresh=True;offers.extend(board.get('offers',[]));exclusions[source]=board.get('excluded',{})
    report['sources']=source_states
    if not fresh:return {**report,'state':'stale_offers'}
    events,players=discover.load(directory,now);cache=OrderedDict();reasons=Counter()
    by_event={e['id']:e for e in events}
    if len(offers)>10000:raise ValueError('quote snapshot exceeds row bound')
    for offer in offers:
        row={'offer':offer,'research':None,'grade':None,'probability':None,'eligible':False}
        if offer.get('sport')!=sport:raise ValueError('cross-sport quote')
        proof=identity.resolve(offer,events,players,now=now);row['identity']=proof
        if not proof['resolved']:
            row['reason']=proof['reason']
        elif offer['stat'] not in research.MARKETS[sport]:row['reason']='unsupported_history_stat'
        else:
            pid=proof['player_id']
            filters={}
            if sport=='cod':
                title=by_event[proof['event_id']].get('context',{}).get('title_id')
                if title is None:
                    row['reason']='missing_game_title';reasons[row['reason']]+=1;report['rows'].append(row);continue
                filters={'title_id':title}
            if pid not in cache:
                if len(cache)>=8:cache.popitem(last=False)
                cache[pid]=store.history(directory/'history.db',sport,pid,500)
            cache.move_to_end(pid)
            card=research.card(cache[pid],sport,pid,offer['stat'],offer['line'],scope=offer['scope'],
                               positions=positions(offer['scope']),before=offer['start'],context_filter=filters,game_limit=20)
            row['research']=card
            row['reason']='research_connected' if card['games'] else 'missing_exact_stat_period_history'
            if card['games']:report['research_ready']+=1
        reasons[row['reason']]+=1;report['rows'].append(row)
    report.update(state='captured' if offers else 'no_current_offers',counts=dict(reasons),
                  source_exclusions=exclusions)
    return report


def main():
    from ..config import DATA_DIR
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=DATA_DIR/'new_sports')
    p.add_argument('--sport',choices=NEW_SPORTS,required=True);a=p.parse_args()
    report=build(a.root,a.sport);save(a.root/a.sport/'private-preview.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='rows'}))


if __name__=='__main__':main()
