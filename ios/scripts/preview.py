"""Simulator-only member UI checks. Replays rows that are already in the public tour.
Never shipped with the app. Binds loopback and has no access to any live accounts.
Uses the repository's real server templates, bundle builder, JS, CSS and fonts.
"""
import ast
import datetime as dt
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,os,re,sys,threading,time,urllib.parse
from pathlib import Path
# The distribution branch contains an older copy of the web client. CI pins
# the hosted UI separately and never copies it into the application bundle.
ROOT=Path(os.environ.get('PG_PHONE_WEB', Path(__file__).resolve().parents[2])).resolve()
WEB=ROOT/'web'
sys.path.insert(0,str(ROOT))

def _books_flag():
    """The member page needs only card_books.on. Read that exact switch from the pinned checkout."""
    import types
    source = ast.parse((ROOT/'card_books.py').read_text(encoding='utf-8'))
    parts = [n for n in source.body
             if (isinstance(n, ast.FunctionDef) and n.name == 'on')
             or (isinstance(n, ast.Assign) and len(n.targets) == 1 and getattr(n.targets[0], 'id', None) == 'FLAG')]
    assert len(parts) == 2
    module = types.ModuleType("card_books")
    module.os = os
    exec(compile(ast.Module(body=parts, type_ignores=[]), "card_books.py", "exec"), module.__dict__)
    assert module.FLAG == 'SCOUT_BOOKS_ON_CARDS'
    return module

sys.modules.setdefault("card_books", _books_flag())
import ui_v3

def member_page():
    # Isolate the server's pure page composition functions so CI needs no database or jobs.
    source=(ROOT/'server.py').read_text(encoding='utf-8')
    wanted={'upgrade_page','_upgrade_build','sports_nav','potd_page','potd_on','review_ask_page','review_ask_on','member_page',
            'fast_head','fast_pages_on','classic_board_on','record_page_on','head_first_on','classic_lazy_on','_switch',
            'ui_tokens_on','ui_next_default','page_flags','_split_head'}
    const={'_SPORTS_NAV_AFTER','_SPORTS_NAV','_POTD_TAG','_ASK_TAG','CLASSIC_MOUNT','UI_TOKENS_ROUTE','UPGRADE_ROUTES',
           '_FAST_OLD','_FAST_ASKS','_FAST_IMG','_FIRST_ASKS','_VIEWPORT','_LATE_FONT','_LATE_SHEETS',
           'MY_SPORTS_HEAD','_LOST_JS','LOST_HEAD','NO_CLASSIC_HEAD','NO_RECORD_HEAD','TOOLS_NEW_HEAD'}
    defs=[]
    ns=dict(os=os,re=re,_SPORTS_NAV_MEMO={},_POTD_MEMO={},_ASK_MEMO={},_UPGRADE_MEMO={},_UPGRADE_LOCK=threading.Lock())
    for item in ast.parse(source).body:
        if isinstance(item,ast.FunctionDef) and item.name in wanted:defs.append(item)
        if isinstance(item,ast.Assign) and len(item.targets)==1 and getattr(item.targets[0],"id",None) in const:
            defs.append(item)
    assert {d.name for d in defs if isinstance(d,ast.FunctionDef)}==wanted
    assert {d.targets[0].id for d in defs if isinstance(d,ast.Assign)}==const
    exec(compile(ast.Module(body=defs,type_ignores=[]),'server.py','exec'),ns)
    os.environ.update(SCOUT_POTD='1',SCOUT_REVIEW_ASK='1',SCOUT_CS2_COMPARE='1')
    base=ns['sports_nav']((WEB/'index.html').read_bytes())
    out=ns['upgrade_page'](base,'cs2')
    _,out=ns['member_page']((),out)
    return ui_v3.page(out,'cs2',app=True),{k:v[0] for k,v in ns['UPGRADE_ROUTES'].items()}

PAGE,ROUTES=member_page()
assert b'data-app-feel' in PAGE and b'initial-scale=0.75' in PAGE, 'Expected installed iPhone layout'
ROUTES.update({'/upgrade/ev.js':'upgrade-ev.js','/upgrade/potd.js':'upgrade-potd.js','/upgrade/review-ask.js':'upgrade-review-ask.js','/upgrade/tokens.css':'upgrade-tokens.css','/scout-ui.css':'scout-ui.css','/scout-build.js':'scout-build.js'})
tour=json.loads((WEB/'v3/landing-multi3.json').read_text(encoding='utf-8'))
snap='2026-12-17T12:05:30Z'
# Published player identities for correct images on the NBA rows.
ESPN={'Joel Embiid':'3059318','LeBron James':'1966','Jaylen Brown':'3917376','Naji Marshall':'4278594','Kyrie Irving':'6442','Tyrese Maxey':'4431678','VJ Edgecombe':'5124612',
      'Ladd McConkey':'4612826','Kyle Juszczyk':'16002','Christian McCaffrey':'3117251','Kaelon Black':'4696044','Quentin Johnston':'4429025','Keenan Allen':'15818'}
markets={'Assists':'assists','Points':'points','3-pointers made':'threes','Receptions':'rec','Receiving yards':'rec_yds','Rush yards':'rush_yds','Headshots':'headshots','Kills':'kills'}
features=dict(workspace_v2=True,build_modes=dict(modes=['corr','game','around','soon','watch','mixed'],windows=[1,3,6]),public_record=True,reviews=True,market_tools=True,background_alerts=True,genie=True,genie_persona=True,book_links=True,pickem_ev=True,ui_1209={'board':True,'autobuild':True},parity=dict(edge=True,hit_samples=True,hit_sort=True,plays=True,report=True,ev_band=True,prefs=True,break_even=True,unit_share=True,reasons=True))
catalog={}
def assemble(sport,detail):
    records=[]; platforms={}
    rows=list(detail['rows'])
    card=tour['cards'][sport]
    if not any(r['name']==card['name'] for r in rows):rows.append(card)
    for i,base in enumerate(rows):
        selected=base['name']==card['name'] and base['stat']==card['stat']
        src=card if selected else base
        order=src['lines'] or [src]
        for j,quote in enumerate(order):
            if quote['app'] not in ('underdog','prizepicks') or not quote.get('side'):continue
            app=quote['app'];label=quote.get('label',app)
            platforms[app]=dict(label=label,short={'underdog':'UD','prizepicks':'PP'}.get(app,label[:2].upper()),slip=app in ('underdog','prizepicks'),kind='pickem' if app in ('underdog','prizepicks') else 'decimal')
            player=sport+'-public-'+str(i)
            espn=ESPN.get(src['name'])
            event=src['match'];stat=markets[src['stat']]
            offer=sport+'-public-'+str(i)+'-'+str(j)
            period='maps12' if sport=='cs2' else 'full_game'
            line=quote['line']
            side=quote.get('side')
            chance=quote.get('p')
            p=None if chance is None else chance/100
            at=detail['board_at']
            evidence=src['hist'] if src['line']==line else {}
            view={'projection':src.get('proj'),'p_side':p,'side':side,'grade':quote.get('g'),'hold':None}
            if p is not None:view['p_'+side]=p
            record=dict(sport=sport,key=player+'.'+stat+'.'+str(line),
                player=dict(id=f"{sport}:player:espn:{espn}" if espn else player,key=player,name=src['name'],team=src['team'],opponent=src['opp'],team_abbr=src['team'],role=src.get('role','')),
                event=dict(id='public-'+sport,label=event,teams=[src['team'],src['opp']],competition=sport.upper(),best_of=None,start_utc=src['lock'],lock_utc=src['lock'],status='scheduled'),
                market=dict(stat=stat,stat_label=src['stat'],period=period,period_label=src['per'],line_type='standard'),
                offer=dict(platform=app,platform_label=label,offer_id=offer,revision=offer,revision_kind='exact',line=line,seen_at=at,
                    over=dict(offered=True),under=dict(offered=True)),
                scout=view,history=dict(evidence,season=evidence.get('szn')),state=dict(kind='ok'),research_only=False,slip_ok=app in ('prizepicks','underdog'),inventory_only=False,view_only=False)
            records.append(record)
            results=src.get('games',[]) if selected else []
            catalog[offer]=dict(record=record,history=dict(series=[dict(date=a,value=b) for a,b in reversed(results)]),books=[],market_books=[])
    return dict(sport=sport,version='ui-snap-1',platforms=platforms,records=records,board_at=detail['board_at'],feeds={k:dict(state='ok',at=detail['board_at']) for k in platforms})

features['parity']['break_even']={'prizepicks':{'be':1/(3**.5),'entry':'PrizePicks Power 2-pick'},'underdog':{'be':1/(3.5**.5),'entry':'Underdog standard 2-pick'}}
boards={k:assemble(k,d) for k,d in tour['sets'].items()}


pictures={}
indexes={}
for league, rows in boards.items():
    idx=indexes[league]=dict(p={},n={})
    for row in rows['records']:
        a=row['player']
        name={'nba:player:espn:1966':'sample-nba-james-2b344f870c.webp',
              'nba:player:espn:6442':'replay-kyrie-6442.webp',
              'nfl:player:espn:4612826':'replay-ladd-4612826.webp'}.get(a['id'])
        if not name:continue
        path='/img/p/'+league+'/'+a['id'].split(':')[-1]+'.webp'
        pictures[path]=(WEB/'iphone'/name).read_bytes()
        idx['p'][a['id']]=[path,'',a['team']]
        idx['n'][a['name']]=a['id']

def doc(path,args):
    if path=='/auth/me':
        return {'member':True,'signed_in':True}
    if not path.startswith('/api/upgrade/'):return None
    route=path[13:]
    if route=='me':return {'member':True,'scratch':False,'owner':False,'sports':{s:True for s in boards},'features':features}
    if route in ('board','board-first'):
        key=args.get('sport','cs2')
        return boards.get(key,dict(sport=key,records=[],board_at=snap,feeds={},platforms={}))
    if route=='state':return dict(rev=0,slip=dict(legs=[],types={}))
    if route=='hits':return {'hits':{}}
    if route=='sport-lines':
        s=args.get('sport')
        return dict(sport=s,books=list(boards.get(s,{}).get('platforms',{})))
    if route=='player-research':
        # Only the same recorded games as the line, no extra matchup data.
        item=catalog.get(args.get('id'))
        if not item:return None
        r=item['record']
        key=dict(sport=r['sport'],book=r['offer']['platform'],id=r['offer']['offer_id'],
                 revision=r['offer']['revision'],stat=r['market']['stat'],period=r['market']['period'],
                 player=r['player']['key'],event_id=r['event']['id'])
        # The replay only gives month and day. Never synthesize an ISO date.
        # The card can show its abbreviated history without a secondary series.
        return dict(identity=key,comparable=True,history_scope=key['period'],
                    source='HLTV' if key['sport']=='cs2' else 'public replay')
    if route=='line':
        return catalog.get(args.get('id'))
    if route=='sports':return {'sports':{k:True for k in boards}}
    if route in ['boot','whoami']:return {}
    if route in ['prefs','preferences']:return {'preferences':{}}
    if route=='compare':return {'records':[]}
    return None

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def date_time_string(self,timestamp=None):
        # The board uses the HTTP Date header to correct device clock skew.
        return super().date_time_string(dt.datetime(2026,12,17,12,14,3,tzinfo=dt.timezone.utc).timestamp())
    def answer(self,body,ctype,status=200):
        self.send_response(status)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Type',ctype)
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        try:self.wfile.write(body)
        except (ConnectionError,BrokenPipeError):pass
    def do_GET(self):
        u=urllib.parse.urlsplit(self.path)
        a=dict(urllib.parse.parse_qsl(u.query))
        p=u.path
        if p=='/':
            stamp='''<script>localStorage.setItem("scout-tour-v1","seen");const RealDate=window.Date;window.Date=class extends RealDate{constructor(...a){super(...(a.length?a:[window.Date.now()]))}static now(){return RealDate.parse('2026-12-17T12:14:03Z')+Math.floor(performance.now())}};</script>'''
            js=(Path(__file__).parent/'exercise.js').read_text(encoding='utf8')
            page=PAGE.replace(b'<head>',b'<head>'+stamp.encode(),1).replace(b'</body>',b'<script>'+js.encode()+b'</script></body>')
            return self.answer(page,'text/html; charset=utf-8')
        if p in ('/favicon-96.png','/apple-touch-icon.png','/favicon-48.png'):
            return self.answer((WEB/'icons'/p[1:]).read_bytes(),'image/png')
        if p in ('/book-logos/v1/prizepicks','/book-logos/v1/underdog','/iphone/PGWSans-Semibold.woff2'):
            file,mime={'/book-logos/v1/prizepicks':('book-logos/prizepicks.png','image/png'),
                       '/book-logos/v1/underdog':('book-logos/underdog.jpg','image/jpeg'),
                       '/iphone/PGWSans-Semibold.woff2':('iphone/PGWSans-Semibold.woff2','font/woff2')}[p]
            return self.answer((WEB/file).read_bytes(),mime)
        if p in pictures:return self.answer(pictures[p],'image/webp')
        if p.startswith('/img/index/'):
            return self.answer(json.dumps(indexes.get(Path(p).stem,dict(p={},n={}))).encode(),'application/json')
        if p.startswith('/v3/'):
            item=ui_v3.route(p)
            if item:return self.answer(item[0],item[1])
        if p in ROUTES:
            return self.answer((WEB/ROUTES[p]).read_bytes(),'text/css' if p.endswith('.css') else 'text/javascript')
        if p=='/teststate':
            # Fixed ASCII only. No credentials or non-demo text in test results.
            allowed=set('abcdefghijklmnopqrstuvwxyz0123456789-')
            mark=a.get('mark','')
            if 0<len(mark)<50 and set(mark)<=allowed:
                sys.stdout.write('PHONE '+mark+'\n');sys.stdout.flush()          # one write: the threads' lines never run into each other
            return self.answer(b'{}','application/json')
        value=doc(p,a)
        if value is not None:return self.answer(json.dumps(value).encode(),'application/json')
        if p.startswith('/api/'):sys.stdout.write('Not replayed '+p[:65]+'\n');sys.stdout.flush()
        self.answer(b'{}','application/json',404)

if __name__=='__main__':
    # Fail the fixture at boot if a client import is missing, not minutes later on a blank board.
    for name in ('member.js', 'member.css'):
        if not ui_v3.bundle(name):
            raise RuntimeError('Missing iPhone test bundle: '+name)
    s=ThreadingHTTPServer(('127.0.0.1',8764),Handler)
    print('Ready',len(PAGE),len(catalog),flush=True)
    s.serve_forever()
