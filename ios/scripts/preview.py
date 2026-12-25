"""Simulator-only member UI checks. Replays rows that are already in the public tour.
Never shipped with the app. Binds loopback and has no access to any live accounts.
Uses the repository's real server templates, bundle builder, JS, CSS and fonts.
"""
import ast
import datetime as dt
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,os,sys,threading,time,urllib.parse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
WEB=ROOT/'web'
sys.path.insert(0,str(ROOT))
import ui_v3

def member_page():
    # Isolate the server's pure page composition functions so CI needs no database or jobs.
    source=(ROOT/'server.py').read_text(encoding='utf-8')
    wanted={'_upgrade_build','sports_nav','potd_page','potd_on','review_ask_page','review_ask_on','member_page'}
    const={'_SPORTS_NAV_AFTER','_SPORTS_NAV','_POTD_TAG','_ASK_TAG','CLASSIC_MOUNT','FAST_HEAD','UI_TOKENS_ROUTE','UPGRADE_ROUTES'}
    defs=[]
    ns=dict(os=os,_SPORTS_NAV_MEMO={},_POTD_MEMO={},_ASK_MEMO={},_UPGRADE_MEMO={},_UPGRADE_LOCK=threading.Lock())
    for item in ast.parse(source).body:
        if isinstance(item,ast.FunctionDef) and item.name in wanted:defs.append(item)
        if isinstance(item,ast.Assign) and isinstance(item.targets[0],ast.Name) and item.targets[0].id in const:
            ns[item.targets[0].id]=ast.literal_eval(item.value)
    assert len(defs)==len(wanted)
    exec(compile(ast.Module(body=defs,type_ignores=[]),'server.py','exec'),ns)
    os.environ.update(SCOUT_POTD='1',SCOUT_REVIEW_ASK='1',SCOUT_CS2_COMPARE='1')
    base=ns['sports_nav']((WEB/'index.html').read_bytes())
    out=ns['_upgrade_build'](base,'cs2',(False,False,True),True)
    _,out=ns['member_page']((),out)
    return ui_v3.page(out,'cs2'),{k:v[0] for k,v in ns['UPGRADE_ROUTES'].items()}

PAGE,ROUTES=member_page()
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


def doc(path,args):
    if path=='/auth/me':
        return {'member':True,'signed_in':True}
    if not path.startswith('/api/upgrade/'):return None
    route=path[13:]
    if route=='me':return {'member':True,'scratch':False,'owner':False,'sports':{s:True for s in boards},'features':features}
    if route=='board':
        key=args.get('sport','cs2')
        return boards.get(key,dict(sport=key,records=[],board_at=snap,feeds={},platforms={}))
    if route=='state':return dict(rev=0,slip=dict(legs=[],types={}))
    if route=='hits':return {'hits':{}}
    if route=='sport-lines':
        s=args.get('sport')
        return dict(sport=s,books=list(boards.get(s,{}).get('platforms',{})))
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
            stamp='''<script>const RealDate=window.Date;window.Date=class extends RealDate{constructor(...a){super(...(a.length?a:[window.Date.now()]))}static now(){return RealDate.parse('2026-12-17T12:14:03Z')+Math.floor(performance.now())}};</script>'''
            js=(Path(__file__).parent/'exercise.js').read_text(encoding='utf8')
            page=PAGE.replace(b'<head>',b'<head>'+stamp.encode(),1).replace(b'</body>',b'<script>'+js.encode()+b'</script></body>')
            return self.answer(page,'text/html; charset=utf-8')
        if p in ('/favicon-96.png','/apple-touch-icon.png','/favicon-48.png'):
            return self.answer((WEB/'icons'/p[1:]).read_bytes(),'image/png')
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
    s=ThreadingHTTPServer(('127.0.0.1',8764),Handler)
    print('Ready',len(PAGE),len(catalog),flush=True)
    s.serve_forever()
