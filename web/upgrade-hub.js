/* One real research surface over the existing authenticated sport adapters.
 * No grades or prices are calculated here. The original pages and their tools stay intact.
 */
import {panels as cardPanels} from '/upgrade/cards.js';
import {groupProps,groupPlayers,lineId,playerId,athleteOf,starKeys,starsOf,propKey as linePropKey,playerAlternate} from '/upgrade/lines.js';
export function mount(C) {
  /* UI_NEXT (redesign 2026-11-11): the page's head script chose the design (UI_NEXT=1 or the member's /preview/next cookie) and
     loaded its sheets; hub.css is not loaded with it. Display only: no number on the board or a card differs between the designs. */
  const NEXT=document.documentElement.dataset.ui==='next';
  if(!NEXT)for(const href of ['/upgrade/hub.css','/upgrade/hub-plus.css'])if(!document.querySelector(`link[href="${href}"],link[href^="${href}?v="]`)){const style=document.createElement('link');style.rel='stylesheet';style.href=href;document.head.appendChild(style);}
  const {api, R, T, SPORTS, esc, pct, when} = C;
  const V2 = R.me.features?.workspace_v2 === true;
  // SCOUT_BOARD_H2H (default off): H2H + Season columns, 7-tone cells, start countdown, Edge vs the Underdog standard break-even
  const COLS = R.me.features?.board_h2h && typeof R.me.features.board_h2h === 'object' ? R.me.features.board_h2h : null;
  const RECORD = !document.documentElement.hasAttribute('data-no-record');       /* the Public Record is gone (owner, Dec 24); SCOUT_RECORD_PAGE=1 = back */
  const CLASSIC = !document.documentElement.hasAttribute('data-no-classic');     /* the old board and its links are gone (owner, Dec 24); SCOUT_CLASSIC_BOARD=1 = back */
  // SCOUT_UI_TOKENS (default off): classic 1Time tokens from their own sheet, a skip link and an account control. Off = nothing here runs.
  const TOKENS = R.me.features?.ui_tokens === true;
  if(TOKENS){document.documentElement.dataset.uiTokens='1';if(!document.querySelector('link[href="/upgrade/tokens.css"]')){const t=document.createElement('link');t.rel='stylesheet';t.href='/upgrade/tokens.css';document.head.appendChild(t);}}
  // SCOUT_BOOK_<PROVIDER> (each default off): extra books in the Platform toggle. Display-only lines, never on a slip (one book per slip).
  const EXTRA = Array.isArray(R.me.features?.extra_books) && R.me.features.extra_books.length ? R.me.features.extra_books : null;
  const isExtra = b => !!EXTRA && EXTRA.some(x => x.id === b);
  // Exchanges use the ordinary board's own records. They are never extra-book requests or slip platforms.
  const exchanges = new Map(R.me.features?.exchange_filters===true?[['kalshi','KA'],['polymarket','PM']]:[]);
  if(exchanges.size&&R.me.features.novig_quotes===true)exchanges.set('novig','NV');
  const isExchange = id => exchanges.has(id)&&!!H.research?.exchange;
  const boardBook = id => ['all','prizepicks','underdog'].includes(id)||isExtra(id)||exchanges.has(id);
  // SCOUT_BACKGROUND_ALERTS: "Alert me" is delivered by the server job; without it the page-only feature is "Live highlight"
  const BG = R.me.features?.background_alerts === true;
  // ml-1204 (sports/member_labels.py): no hedge / status placeholders on member pages; /me sends old_member_labels only when
  // SCOUT_MEMBER_LABELS_1204=0 / SPORTS_MEMBER_LABELS_1204=0 (rollback: the old wording)
  const OLD_LABELS = R.me.features?.old_member_labels === true;
  const ALERT_WORD = BG ? 'Alerts' : 'Live highlight';
  /* 4.16 board parity (SCOUT_PARITY_*, each default off; borrowed from Upside / Outlier). Every number is the server's
     (gradecore/parity.py: EV = p / break-even - 1, the verified break-even, the band, the hit-rate key and the display sizes).
     No flag on = PAR is null and none of the parity code below runs. */
  const PAR = R.me.features?.parity && typeof R.me.features.parity === 'object' ? R.me.features.parity : null;
  const P = n => !!PAR?.[n];
  // The provider supplies reason choices only where the report feature is on.
  // The demo has no submission API. Its draft stays in this dialog.
  const demoReport = R.me.features?.demo_member===true;
  const reportEnabled = demoReport ? Array.isArray(PAR?.reasons) && PAR.reasons.length>0 : P('report');
  // SCOUT_PICKEM_EV (default off): the pick'em +EV board at #/ev (web/upgrade-ev.js, served only with the flag on)
  const EVB = R.me.features?.pickem_ev === true;
  /* SCOUT_MARKET_EDGE (owner site audit 2026-11-06): the Market edge column, the best line and price per side across books and the
     line discrepancy chip on every sport. The server's numbers only (workspace_market_edge.py): the books' chance with their margin
     removed (2+ books with a current price) minus what one pick needs on that app's 2-pick entry. Never Grader's grade. */
  const MX = R.me.features?.market_edge && typeof R.me.features.market_edge === 'object' ? R.me.features.market_edge : null;
  /* QA 2026-12-10 books-12: the Market edge column (and the Edge cell's "Books —" line) is left off an extra book's tab when no row on
     it has a market edge (market edge is measured on PrizePicks / Underdog lines), never a column of dashes */
  const MXC = () => !!MX && !H.mxOff;
  const $ = id => document.getElementById(id);
  const H = {minGrade:'all',sport:'all', book:'all', q:'', side:'all', sort:'start', stat:'all', league:'all', game:'all', onlyDiff:false, watched:false, freshOnly:false, soonOnly:false, movedOnly:false,
    expanded:null, detail:null, detailDoc:null, detailRev:null, detailState:'idle', detailSeq:0, histN:10, histSide:'over', dotaAll:false, pickSport:'all', pickStatus:'all',
    page:0, section:'board', loading:false, seq:0, records:[], views:[], watch:[], alerts:[], seen:new Map(), notices:[], saveBusy:false, generating:false, batch:null, batchSaved:false,
    cardTab:'overview', view:'list', studioTab:'slip'};
  H.pendingOpen=null;H.graded=new Set();
  /* A6 (audit 2026-11-05): one sort for every sport, from the Sort menu or a column header. Default: Edge where the Edge column
     exists, else start time. The member's choice is remembered on their account (and on this device until it syncs). */
  const HAS_EDGE=!!COLS||P('edge');
  /* rel-1210b (QA books-17, owner rule: never "hit rate" on member pages): the window sorts name what they sort on - the share of
     past results on Grader's side at this line (sortValue below). Keys and order unchanged. */
  const SORTS=[...(HAS_EDGE?[['edge','Edge vs break-even']]:[]),...(MX?[['medge','Market edge']]:[]),['chance','Grader chance (model estimate)'],...(R.me.features?.every_track===true?[['grade','Grade'],['stake','Stake']]:[]),['start','Start time'],['l5',"L5 % on Grader's side"],['l10',"L10 % on Grader's side"],['l20',"L20 % on Grader's side"],
    ...(COLS?[['h2h',"H2H % on Grader's side"],['season',"Season % on Grader's side"]]:[]),['line','Line'],['player','Player name'],...(P('hit_sort')?[['hit','Past results vs break-even']]:[])];
  const SORT_KEYS=SORTS.map(x=>x[0]);
  const DEFAULT_SORT=HAS_EDGE?'edge':'start';
  const ASC_FIRST=new Set(['start','line','player']);
  const sortDirOf=k=>ASC_FIRST.has(k)?'asc':'desc';
  H.sort=DEFAULT_SORT;H.sortDir=sortDirOf(DEFAULT_SORT);H.sortChosen=false;
  const SORT_LS=()=>'scout-board-sort:'+(R.me?.member||'me');
  function adoptSort(v){if(!v||typeof v!=='object'||!SORT_KEYS.includes(v.key))return false;H.sort=v.key;H.sortDir=v.dir==='asc'||v.dir==='desc'?v.dir:sortDirOf(v.key);H.sortChosen=true;return true;}
  try{adoptSort(JSON.parse(localStorage.getItem(SORT_LS())||'null'));}catch(e){/* no saved sort on this device */}
  /* the member's own Auto-build setup on this device: app, slips, picks per slip, and each sport they ticked or unticked themselves. Only their
     own change is kept (keepSetup). One-tap builds, Genie, a saved batch and the fixes set the controls through setQuiet and never write it.
     A sport they never touched keeps its default, and a value the page no longer offers is not used. */
  const SETUP_LS=()=>'scout-build-setup:'+(R.me?.member||'me');
  const GEN_SLIPS=[1,2,4,8,12], GEN_PICKS=[2,3,4,5,6];
  H.setup={sports:{}};
  try{const v=JSON.parse(localStorage.getItem(SETUP_LS())||'null');
    if(v&&typeof v==='object'){
      if(['prizepicks','underdog'].includes(v.book))H.setup.book=v.book;
      if(GEN_SLIPS.includes(v.slips))H.setup.slips=v.slips;
      if(GEN_PICKS.includes(v.count))H.setup.count=v.count;
      if(v.sports&&typeof v.sports==='object')for(const [s,on] of Object.entries(v.sports))if(/^[a-z0-9]{2,12}$/.test(s)&&typeof on==='boolean')H.setup.sports[s]=on;
    }}catch(e){/* no saved setup on this device */}
  const setQuiet=el=>{H.quiet=true;try{el.dispatchEvent(new Event('change',{bubbles:true}));}finally{H.quiet=false;}};
  /* my-sports-1223 (SCOUT_MY_SPORTS, features.my_sports): the sports a member follows, in their order. H.my = {v: ids, at: when it was
     saved}; at 0 = never answered. This device's copy is read first, so the first row drawn is already theirs (and the page head opens
     their first sport, server.MY_SPORTS_HEAD); the account copy is prefs.researchHub.sports and the newer of the two wins. With nothing
     chosen every row, picker and request is as before. my-sports.js draws the sheet and the one question. */
  const MY_LS='scout-my-sports';
  const cleanMy=v=>v&&typeof v==='object'&&Array.isArray(v.v)&&Number.isFinite(v.at)&&v.at>0?{v:[...new Set(v.v.filter(s=>typeof s==='string'&&/^[a-z0-9]{2,12}$/.test(s)))].slice(0,24),at:v.at}:null;
  const MY_ON=()=>R.me.features?.my_sports===true&&V3UI();
  H.my={v:[],at:0};H.mySport=null;
  if(R.me.features?.my_sports===true)try{const v=JSON.parse(localStorage.getItem(MY_LS)||'null');if(v&&v.m===(R.me.member||'me'))H.my=cleanMy(v)||H.my;else if(v)notMine();}catch(e){/* no copy on this device */}
  /* two members on one phone: the page head cannot know who is signed in. A copy that is somebody else's goes, and so does the sport it put
     into the address: the board opens as it does for a member who has chosen nothing, until their own choice is read. */
  function notMine(){
    localStorage.removeItem(MY_LS);
    const s=window.scoutOpenSport,[path,query]=location.hash.split('?'),q=new URLSearchParams(query);
    window.scoutOpenSport=null;
    if(!s||q.get('sport')!==s)return;
    q.delete('sport');
    history.replaceState(history.state,'',path==='#/board'&&!q.size?location.pathname:path+(q.size?'?'+q:''));
  }
  const mySports=()=>MY_ON()?H.my.v:[];
  const mineFirst=(list,of=x=>x)=>{const m=mySports();return m.length?[...m.flatMap(s=>list.filter(x=>of(x)===s)),...list.filter(x=>!m.includes(of(x)))]:list;};
  /* last + t: the sport the member was reading. A phone drops the page of an app it put away: back within half an hour is the same visit. */
  function myKeep(last=null){
    if(!MY_ON()||!H.my.at)return;
    try{localStorage.setItem(MY_LS,JSON.stringify({m:R.me.member||'me',v:H.my.v,at:H.my.at,...(last?{last,t:Date.now()}:{})}));}catch(e){/* storage blocked: the account copy stands */}
  }
  const CARD_TABS=[['overview','Overview'],['lines','Lines'],['stats','Stats'],['ask','Ask']];
  const DESKTOP=matchMedia('(min-width:1101px)');
  const launched=part=>` ${document.documentElement.dataset.launch||''} `.includes(` ${part} `);   /* launch parts that are on (ui_v3.LAUNCH) */
  const V3UI=()=>!!document.documentElement.dataset.uiV3;   /* journey 2026-11-30: the card's Copy link is styled by the v3 shell only */
  /* ui-1209 (workspace_api.ui_1209_features, each part DEFAULT OFF): SCOUT_BOARD_1209 = board quick filters + bump chip;
     SCOUT_AUTOBUILD_1209 = Auto-build leg reads, side counts, dead-end actions and sport line counts. v3 pages only (the live
     design; its sheets style them). Display only: no chance, side, letter, stake or batch choice changes. */
  const U9=R.me.features?.ui_1209&&typeof R.me.features.ui_1209==='object'?R.me.features.ui_1209:{};
  const U9B=()=>U9.board===true&&V3UI(), U9A=()=>U9.autobuild===true&&V3UI();
  H.extraRecs=[];H.extraState=null;H.mx={};H.mxAt={};H.polledAt={};
  H.par={odds:'american',sizing:'quarter',bankroll:null};H.parKeep=null;
  window.GraderOddsFormat=()=>H.par.odds;   /* to-1: the card's match banner prints the member's Odds format */
  /* tour-1220: what this page's /me answer already said (features, sports), read only, for the walkthrough and guide. No request.
     Defined only while /me says the tour is on (SCOUT_TOUR): with the flag off the page has no getter at all. */
  if(R.me?.features?.tour===true)window.GraderMe=()=>({features:JSON.parse(JSON.stringify(R.me?.features||{})),sports:allowed(),labels:{...SPORTS},alerts:ALERT_WORD});
  /* tools-new-1224: a moved tool's link, and what the tools may ask of the board */
  const TOOLS_NEW=R.me?.features?.tools_new===true&&V3UI();
  const toolHref=(tool,old='',q='')=>TOOLS_NEW?`/#/tools?v3=${tool}${q}`:old;
  if(TOOLS_NEW)window.GraderBoard={sports:()=>allowed(),load:async s=>{if(!allowed().includes(s))return false;const b=await C.loadBoard(s);if(s==='cs2'&&!b.error)await C.loadHits();collectBoards();return !b.error;},
    deskSport:()=>H.sport,
    desk:async(s,force=false)=>{
      if(!allowed().includes(s))throw Error('sport');
      const b=await C.loadBoard(s,force);
      if(!allowed().includes(s)||b.error||b.refreshFailed||b.early)throw Error('refresh');
      return b;
    },deskRules:(s,body)=>api('desk?sport='+encodeURIComponent(s),body),
    deskFace:C.faceHtml,deskLogo:id=>H.research?.bookLogo?.(id)||'',
    deskGames:path=>api(path.slice('/api/upgrade/'.length)),
    deskOpen:(id,revision)=>{collectBoards();const row=rec(id);if(!row||row.offer.revision!==revision||C.started(row))return false;openCard(id);return true;},
    forecastRange:C.forecastRange, tallies:r=>C.tallies(r),
    look:r=>({kind:cardSeal(r).kind,stake:cardStake(r),funded:r.scout.units>0}),card:()=>cardOpen()?H.expanded:null,settle:()=>{boardSeen();payBoard(true);if(H.landRow&&window.scoutPolish0101!==false)centerBoardRow(H.landRow);},open:openCard,game(s,e){H.sport=s;H.stat=H.league='all';load(false,[s]);actions['game-board'](s+'|'+e);},on:r=>!!C.onSlip(r),
    refuse:r=>r.extra||C.oneSided(r)||offFact(r)||notOffered(r)||!r.scout.side?'not offered':C.started(r)?'started':unavailableReason(r)||'',
    add(r){if(this.refuse(r)||C.onSlip(r))return false;C.addLeg(r,r.scout.side);refreshSlip();return !!C.onSlip(r);}};
  /* Only rows the checked open path can resolve. Exchange-only quotes live in a separate, local detail sheet.
     Bell reads use the same session checks as My picks, including the /mine account handle. */
  window.GraderBell=()=>({records:isExchange(H.book)?H.records:(isExtra(H.book)?boardSource():H.records).filter(r=>!r.comparison_only&&!r.extra?.more),notices:H.notices.slice(),alerts:H.alerts.slice(),watch:H.watch.slice(),
    member:R.me?.member,read:path=>['mine','bell','potd'].includes(path)?api(path):Promise.resolve(null),
    matches:(r,f)=>alertEligible(r,{sport:'all',book:'all',side:'all',minGrade:'all',...f}),key,playerKey,graded:r=>graded(r),
    unavailable:r=>!!unavailableReason(r)||C.started(r),ga:r=>!!(C.gaBlocked&&C.gaBlocked(r)),   /* ga-guards-1221: never a bell alert */
    edge:r=>{const v=edgeValue(r);if(v==null)return null;const ev=P('edge')&&!!evOf(r),par=ev?evOf(r):edgeBe(r);   /* the board's own Edge cell */
      return {v,kind:ev?'ev':'pts',entry:par?(par.entry||''):(COLS?.entry||'Underdog standard')+' entry'};},
    open:k=>{H.pendingOpen=String(k||'').slice(0,300);openPending();}});
  /* My picks, the starred players (web picks.js): each player's own open standard line with the side, chance and word its board row prints.
     Read from the boards this visit already has, never a request. Not a line: a goblin, demon or alternate, a held or withheld one, a side
     the app does not offer, one that started or whose price ended, an app the member hid. Of what is left: PrizePicks and Underdog before
     a sportsbook, then the best letter, then the higher chance, then the member's own app order. A star is asked for before anything else. */
  const starLine=r=>{const s=r.scout;return (s.side==='over'||s.side==='under')&&r.market.line_type==='standard'&&!s.std&&!s.hold&&!s.chance_withheld&&!s.rotation_split&&!s.line_chance
    &&!r.extra&&!r.exchange_only&&!r.comparison_only&&!C.oneSided(r)&&!offFact(r)&&r.offer[s.side]?.offered===true&&!C.started(r)&&!unavailableReason(r);};
  function starLines(){
    const want=new Map(),got=new Map();
    for(const k of H.watch){const i=k.indexOf('|'),s=k.slice(0,i);if(i>0){if(!want.has(s))want.set(s,new Set());want.get(s).add(athleteOf(k.slice(i+1),starRecs(s)));}}
    for(const [s,players] of want){
      const b=allowed().includes(s)?R.boards[s]:null;if(!b?.at)continue;
      for(const r of b.recs.values()){const who=r.player.group||athleteOf(r.player.key,b.recs);if(players.has(who)&&starLine(r)){const k=s+'|'+who,l=got.get(k);if(l)l.push(r);else got.set(k,[r]);}}
    }
    const letter=r=>r.scout.letter_held?-1:gradeAll.indexOf(r.scout.grade), chance=r=>disp(r.scout).p_side;
    const people=new Set(H.watch.map(k=>{const i=k.indexOf('|'),s=k.slice(0,i);return s+'|'+athleteOf(k.slice(i+1),starRecs(s));}));   /* two saved ids of one athlete are one chip */
    return [...people].map(k=>got.has(k)?myBooks(got.get(k)).slice().sort((a,b)=>PICKEM.includes(b.offer.platform)-PICKEM.includes(a.offer.platform)||letter(b)-letter(a)||(chance(b)||0)-(chance(a)||0))[0]:null).filter(Boolean);
  }
  window.GraderStars={
    lines:()=>starLines().map(r=>{const s=r.scout,g=String(s.grade||'').trim();return {key:key(r),name:r.player.name,side:s.side,line:r.offer.line,stat:r.market.stat_label,period:r.market.period_label,app:r.offer.platform_label,
      letter:g&&!/^lean$/i.test(g)&&!s.letter_held?g:'',chance:num(disp(s).p_side)?disp(s).p_side:null};}),
    /* the card opens over the page the member is on: the board's sport, search and filters stay as they are */
    open(id){const r=starLines().find(x=>key(x)===id);if(!r){C.say('This line is no longer on the board.');return false;}
      if(!rec(id))(H.cardRecs||(H.cardRecs=new Map())).set(id,r);openCard(id);return true;}};

  /* The member bundle reads local copies of the legs and receipts. Only its four named actions
     can use this bridge to the account-checked API, including the quota-bearing Genie question. */
  function distinctRequest(path,body) {
    const routes=body===undefined?['pick-events','my-review']:['slip-explain','genie-slip'];
    if(!R.me?.member||!routes.includes(path))return Promise.reject(new Error('Unavailable action'));
    return api(path,body);
  }
  window.GraderDistinct=(()=>{let ref=null,n=0;return Object.freeze({request:distinctRequest,legs:()=>T.legs.map(l=>({id:l.id,sport:l.sport,book:l.book,row_id:l.row_id,side:l.side,line:l.line,player:l.player,team:l.team,event_id:l.event_id,player_key:l.player_key,stat:l.stat,period:l.period,stat_label:l.stat_label,line_type:l.line_type||l.gen?.line_type||R.boards[l.sport]?.recs?.get(C.offerKey(l.book,l.row_id))?.market?.line_type||null})),mine:()=>T.mine?JSON.parse(JSON.stringify(T.mine)):null,rev:()=>T.mine?T.mine.rev:null,stamp:()=>{if(T.mine!==ref){ref=T.mine;n++;}return T.mine?n+'|'+(T.mine.receipts||[]).length+'|'+(T.mine.slips||[]).length:null;}});})();   /* review-1220: line_type + rev/stamp (copy the doc only when it changed) */
  /* owner 2026-11-05: a book shows in the Platform toggle only on a sport tab where it has lines right now. Extra books: the shared
     /book-lines counts (null until the first read, so extra buttons start hidden; a failed read keeps the last good copy). PrizePicks /
     Underdog: a row on the board for that sport (shown while the sport is still loading). */
  H.bookLines=null;
  /* owner 2026-11-05: the member's goblin rule for every slip Grader builds or suggests (generator and adder). Saved in prefs. */
  const LINE_RULES=[['no_goblins','No goblins'],['one_goblin','At most 1 goblin per slip'],['standard','No goblins or demons'],['all','Any lines']];
  /* gen-1 (features.gen_all; rollback SCOUT_GEN_ALL_SPORTS=0): every sport of the board has a box, and slips use standard lines only, so
     there is no goblin choice. The member's saved one stays in prefs untouched. */
  const genAll=()=>R.me.features?.gen_all===true;
  const cleanLines=v=>LINE_RULES.some(r=>r[0]===v)?v:'no_goblins';
  H.slipLines='no_goblins';T.slipLines=H.slipLines;
  /* owner 2026-11-16: AWPer headshot lines stay out of generated CS2 slips and suggested swaps unless the member allows them. Saved in prefs. */
  const cleanAwpHs=v=>v==='allow'?'allow':'out';
  H.awpHs='out';T.awpHs=H.awpHs;
  /* owner 2026-11-16: the entry type stays each member's own last choice per platform (default unchanged: Power / Standard), with the
     Flex vs Power / Standard difference said right beside it - never a hit-rate claim */
  const ENTRY_DEFAULT={prizepicks:'power',underdog:'standard'};
  const cleanEntry=v=>{const o={...ENTRY_DEFAULT};if(v&&typeof v==='object')for(const p of Object.keys(o)){if(C.PLATFORMS[p]?.types.some(t=>t[0]===v[p]))o[p]=v[p];}return o;};
  H.genEntry={...ENTRY_DEFAULT};
  /* 2026-11-30 (brief 4): Flex pays more often, Power / Standard pays more when it pays; how often an entry pays is not its expected return */
  const entryHelp=p=>{const all=p==='prizepicks'?'Power':'Standard',app=p==='prizepicks'?'PrizePicks':'Underdog';
    return `<b>${all}</b> pays only when every pick hits, at the higher multiple. <b>Flex</b> also pays on some partial hits at lower multiples, so it pays more often; paying more often is not a higher expected return. Check the payout for your exact entry in ${app}.`;};
  H.mt={league:'all',book:'all',stat:'all',side:'all',q:'',minEv:'0',fresh:'all',sort:'ev',dense:false,stake:100,tab:null,moreOpen:false};
  try{H.mt.dense=localStorage.getItem('scout-market-density')==='compact';}catch(e){}
  /* QOL 2026-11-07: Price check's Book / Side / Minimum / Checked within / Sort are kept on this device across reloads (Sport still
     follows the board's sport tab; a saved book with no row today falls back to All books when the sheet draws) */
  const MT_KEEP={book:v=>/^[\w:.-]{1,40}$/.test(v),side:v=>['all','over','under'].includes(v),minEv:v=>['0','0.01','0.02','0.05'].includes(v),fresh:v=>v==='all'||/^\d{1,6}$/.test(v),sort:v=>['ev','chance','fresh'].includes(v)};
  try{const v=JSON.parse(localStorage.getItem('scout-price-filters')||'null');if(v&&typeof v==='object')for(const [k,ok] of Object.entries(MT_KEEP))if(typeof v[k]==='string'&&ok(v[k]))H.mt[k]=v[k];}catch(e){/* storage blocked */}
  Object.assign(H.mt,{alt:false,stakeError:''});   /* 2026-11-30: standard lines by default (C14); the stake box's own refusal text (C15) */
  /* owner point 6 (2026-11-30): Refresh from the new-version notice (web/scout-build.js) keeps the Price check's search, sport, line
     type, tab and total stake for the reload; only a stake the box accepts comes back */
  if(window.scoutBuild){const SB=window.scoutBuild;
    try{const d=SB.takeDraft('hub.mt');if(d&&typeof d==='object'){if(typeof d.q==='string')H.mt.q=d.q.slice(0,200);if(typeof d.league==='string'&&/^[\w-]{1,20}$/.test(d.league))H.mt.league=d.league;
      if(typeof d.alt==='boolean')H.mt.alt=d.alt;if(d.tab===null||(typeof d.tab==='string'&&d.tab.length<40))H.mt.tab=d.tab;const v=Number(d.stake);if(Number.isFinite(v)&&v>=1&&v<=100000)H.mt.stake=v;}}catch(e){/* the defaults stand */}
    SB.onBeforeRefresh(save=>save('hub.mt',{q:H.mt.q,league:H.mt.league,alt:!!H.mt.alt,tab:H.mt.tab,stake:H.mt.stake}));}
  const mtRemember=()=>{try{localStorage.setItem('scout-price-filters',JSON.stringify(Object.fromEntries(Object.keys(MT_KEEP).map(k=>[k,String(H.mt[k])]))));}catch(e){/* storage blocked */}};
  /* QOL 2026-11-07: search ignores case and accents (Jokić = jokic) and matches every word typed, in any order */
  /* one fold for the board search and the Price check search (merge 1107): case, accents and extra spaces folded */
  const fold=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/\s+/g,' ').trim();
  let foldIn=null,foldOut='';
  const foldQ=q=>{if(q!==foldIn){foldOut=fold(q);foldIn=q;}return foldOut;};   /* the typed search is folded once, not once per line */
  const textHas=(text,q)=>{const t=fold(text);return fold(q).split(/\s+/).filter(Boolean).every(w=>t.includes(w));};
  /* genieall (launch part; SCOUT_LAUNCH_OFF=genieall puts every line below out of use): a typed request sets the board's or Auto-build's own
     controls. The server reads the words (genie-ask) and answers with a command; names it does not know are looked for here, on the boards this
     page has loaded. No line, grade or chance is made or sent: only the typed words leave the page. */
  const TEAMS={nba:'atlanta hawks:ATL|boston celtics:BOS|brooklyn nets:BKN,BRK|charlotte hornets:CHA,CHO|chicago bulls:CHI|cleveland cavaliers:CLE:cavs|dallas mavericks:DAL:mavs|denver nuggets:DEN|detroit pistons:DET|golden state warriors:GSW,GS:dubs|houston rockets:HOU|indiana pacers:IND|los angeles clippers:LAC:la clippers|los angeles lakers:LAL:la lakers|memphis grizzlies:MEM:grizz|miami heat:MIA|milwaukee bucks:MIL|minnesota timberwolves:MIN:wolves|new orleans pelicans:NOP,NO:pels|new york knicks:NYK,NY:ny knicks|oklahoma city thunder:OKC|orlando magic:ORL|philadelphia 76ers:PHI:sixers|phoenix suns:PHX,PHO|portland trail blazers:POR:trail blazers|sacramento kings:SAC|san antonio spurs:SAS,SA|toronto raptors:TOR|utah jazz:UTA,UTAH|washington wizards:WAS,WSH',
    nfl:'arizona cardinals:ARI,ARZ|atlanta falcons:ATL|baltimore ravens:BAL|buffalo bills:BUF|carolina panthers:CAR|chicago bears:CHI|cincinnati bengals:CIN|cleveland browns:CLE|dallas cowboys:DAL|denver broncos:DEN|detroit lions:DET|green bay packers:GB,GNB|houston texans:HOU|indianapolis colts:IND|jacksonville jaguars:JAX,JAC:jags|kansas city chiefs:KC,KAN|las vegas raiders:LV,LVR|los angeles chargers:LAC:la chargers|los angeles rams:LAR,LA:la rams|miami dolphins:MIA|minnesota vikings:MIN|new england patriots:NE,NEP:pats|new orleans saints:NO,NOR|new york giants:NYG:ny giants|new york jets:NYJ:ny jets|philadelphia eagles:PHI|pittsburgh steelers:PIT|san francisco 49ers:SF,SFO:niners|seattle seahawks:SEA|tampa bay buccaneers:TB,TBB:bucs|tennessee titans:TEN|washington commanders:WAS,WSH'};
  const GENIE=()=>launched('genieall')&&R.me.features?.genie===true;
  const plainWords=s=>fold(s).replace(/['’]s\b/g,'').replace(/['’.]/g,'').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  const within=(all,part)=>` ${all} `.includes(` ${part} `);
  const listOf=a=>a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];
  const GENERIC=new Set(['team','esports','gaming','club','fc','cf','sc','united','city','the','new','los','san','of','de']);
  /* one team as its row prints it (a code, a full name, "LAL/NYK" of two players) -> every plain spelling of that team, and the name to show */
  function teamNames(sport,r) {
    const out=[], raw=[r.player.team,r.player.team_abbr].filter(Boolean).flatMap(t=>String(t).split(/\s*[\/+&]\s*/));
    for(const t of new Set(raw)){
      const p=plainWords(t);if(!p||p===plainWords(r.player.name))continue;
      const row=(TEAMS[sport]||'').split('|').map(x=>x.split(':')).find(([full,codes])=>full===p||String(codes||'').toLowerCase().split(',').includes(p));
      if(row){const full=row[0],w=full.split(' ');out.push({full,show:full.replace(/(^| )\p{L}/gu,c=>c.toUpperCase()),names:[full,w[w.length-1],...row[1].toLowerCase().split(','),...(row[2]||'').split(',').filter(Boolean)],city:w.slice(0,-1).join(' ')});}
      else out.push({full:p,show:t,names:[p,...(Array.isArray(r.player.aka)?r.player.aka:[]).map(plainWords).filter(a=>a&&(within(a,p)||within(p,a)))],city:''});
    }
    return out;
  }
  const NAME_INDEX=new WeakMap();
  function nameIndex(sport,recs) {
    let ix=NAME_INDEX.get(recs);if(ix)return ix;
    const teams=new Map(), players=new Map(), of=new Map(), facing=new Map(), to=new Map();
    for(const r of recs.values()){
      if(r.market?.stat==null)continue;
      const o=r.player.opponent;
      if(o&&!to.has(o)){to.set(o,teamNames(sport,{player:{team:o,name:''}}));for(const t of to.get(o))if(!facing.has(t.full))facing.set(t.full,t);}
      const id=`${r.player.team}|${r.player.team_abbr}`;
      if(!of.has(id))of.set(id,teamNames(sport,r));
      for(const t of of.get(id)){const had=teams.get(t.full);if(had)had.names=[...new Set([...had.names,...t.names])];else teams.set(t.full,t);}
      const p=plainWords(r.player.name);if(p&&!players.has(p))players.set(p,{full:p,show:r.player.name});
    }
    ix={teams:[...teams.values()],players:[...players.values()],of,facing:[...facing.values()],to};NAME_INDEX.set(recs,ix);return ix;
  }
  const teamsOf=r=>{const recs=R.boards[r.sport]?.recs,ix=recs&&nameIndex(r.sport,recs);return ix?.of.get(`${r.player.team}|${r.player.team_abbr}`)||teamNames(r.sport,r);};
  const facingOf=r=>{const recs=R.boards[r.sport]?.recs;return recs&&nameIndex(r.sport,recs).to.get(r.player.opponent)||[];};
  const bareName=full=>full.split(' ').filter(w=>!GENERIC.has(w)).join(' ');                 /* "team falcons" is Falcons */
  /* one name: the whole name of a team or player first, then a team's or player's last name ("luka d": his last initial), then part of a name.
     Every match of the best kind counts and is named in the answer; {many:true}: it fits more than four of them. A name left out takes every
     team or player it can be with it. vs: the ones whose opponent it is; the opponent of a player is the opponent of his team */
  function findName(text,sports,out=false,vs=false) {
    const q=plainWords(text);if(!q)return null;
    const teams=[], players=[], short=/^(.+) (\p{L})$/u.exec(q), initial=p=>short&&p.full.startsWith(short[1]+' ')&&p.full[short[1].length+1]===short[2];
    for(const s of sports){const recs=R.boards[s]?.recs;if(!recs?.size)continue;const ix=nameIndex(s,recs);
      for(const t of vs?ix.facing:ix.teams){const k=t.names.includes(q)?(t.full===q?0:1):out&&bareName(t.full)===q||vs&&t.full.endsWith(' '+q)?1:t.city===q?2:q.length>2&&!GENERIC.has(q)&&within(t.full,q)?2:9;if(k<9)teams.push({s,k,...t});}
      if(q.length>1&&!vs)for(const p of ix.players){const k=p.full===q?0:p.full.endsWith(' '+q)||initial(p)?1:q.length>2&&within(p.full,q)?2:9;if(k<9)players.push({s,k,...p});}
    }
    const best=Math.min(9,...teams.map(t=>t.k),...players.map(p=>p.k));
    if(best===9){
      const p=vs&&findName(text,sports);if(!p||p.many)return p||null;
      const own=new Set(p.sports.flatMap(s=>[...R.boards[s].recs.values()].filter(p.test).flatMap(r=>teamsOf(r).map(t=>s+'|'+t.full))));
      return own.size?{label:p.label,sports:p.sports,test:r=>facingOf(r).some(t=>own.has(r.sport+'|'+t.full))}:null;
    }
    const same=x=>out&&best<2?x.k<2:x.k===best, every=q.replace(/(^| )\p{L}/gu,c=>c.toUpperCase());
    const T0=teams.some(t=>t.k===best)?teams.filter(same):[];
    if(T0.length){if(T0.length>4&&!out)return {many:true};const by=new Set(T0.map(t=>t.s+'|'+t.full)), show=[...new Set(T0.map(t=>t.show))], of=vs?facingOf:teamsOf;
      return {team:true,label:show.length>4?`every ${every} team`:listOf(show),sports:[...new Set(T0.map(t=>t.s))],test:r=>of(r).some(t=>by.has(r.sport+'|'+t.full))};}
    const P0=players.filter(same), solo=P0.filter(p=>!/ \+ /.test(p.show)), named=solo.length?solo:P0, show=[...new Set(named.map(p=>p.show))];
    if(named.length>4&&!out)return {many:true};
    return {label:show.length>4?`every ${every}`:listOf(show),sports:[...new Set(P0.map(p=>p.s))],test:r=>{const n=plainWords(r.player.name);return named.some(p=>r.sport===p.s&&within(n,p.full));}};
  }
  /* a team without a line up right now, in the sports of the request only ("cs2, no falcons" is not Atlanta): known all the same */
  function idleTeam(text,sports) {
    const q=plainWords(text), hit=[];if(q.length<3)return null;
    for(const s of sports)for(const x of (TEAMS[s]||'').split('|')){const [full,,more]=x.split(':'),w=full.split(' ');
      if(q===full||q===w[w.length-1]||q===w.slice(0,-1).join(' ')||(more||'').split(',').includes(q))hit.push({s,show:full.replace(/(^| )\p{L}/gu,c=>c.toUpperCase())});}
    return hit.length?{idle:true,label:listOf([...new Set(hit.map(h=>h.show))]),sports:[...new Set(hit.map(h=>h.s))],test:()=>false}:null;
  }
  /* -> {found, missing, idle, many, lost}: many = names that fit more than four; lost = the missing ones that were to be left out; idle = the names of wanted teams we know that have no line up (they are in missing too); a left-out one is
     found, with nothing to leave out */
  function genieNames(list,sports) {
    const on=(Array.isArray(sports)&&sports.length?sports:allowed()).filter(s=>R.boards[s]), found=[], missing=[], idle=[], many=[], lost=[];
    let team=false;                                                /* "lakers vs celtics" is their match; "lebron vs celtics" is LeBron, against them */
    for(const x of Array.isArray(list)?list:[]){
      const text=String(x?.text||'').trim(), out=x?.out===true, vs=x?.vs===true&&!(x.beside===true&&team);if(!text)continue;
      let fits='';
      const look=t=>{const hit=findName(t,on,out,vs);if(hit?.many){fits=fits||t;return null;}return hit&&{text:t,out,...(vs?{vs}:{}),...hit,...(vs&&out?{label:'players against '+hit.label}:{})};};
      const whole=look(text);team=!!whole?.team;
      if(whole){found.push(whole);continue;}
      if(fits){many.push(text);continue;}
      const w=text.split(/\s+/), parts=[];                                   /* "brunson knicks": two names in one run of words */
      for(let i=0;i<w.length;){let n=w.length;for(;n>i;n--){const part=w.slice(i,n).join(' '),hit=look(part);if(hit){parts.push(hit);break;}}
        if(n===i){parts.length=0;break;}i=n;}
      if(parts.length){found.push(...parts);continue;}
      if(fits){many.push(fits);continue;}
      const known=idleTeam(text,on);
      if(known&&out){found.push({text,out,...known});continue;}
      if(known)idle.push(known.label);
      missing.push(text);if(out)lost.push(text);
    }
    return {found,missing,idle,many,lost};
  }
  const genieTest=found=>{const yes=found.filter(f=>!f.out&&!f.vs),against=found.filter(f=>!f.out&&f.vs),no=found.filter(f=>f.out);
    return r=>(!yes.length||yes.some(f=>f.test(r)))&&(!against.length||against.some(f=>f.test(r)))&&!no.some(f=>f.test(r));};
  const manySaid=many=>`${listOf(many.map(x=>`“${x}”`))} ${many.length===1?'fits':'fit'} too many players or teams. Type the full name.`;
  /* a stat word of the command against a market as the boards print it. "points" is never Pts+Rebs+Asts unless that is what was asked */
  const STAT_WORD={pts:'points',point:'points',rebs:'rebounds',reb:'rebounds',rebound:'rebounds',boards:'rebounds',asts:'assists',ast:'assists',assist:'assists',yds:'yards',yard:'yards',rec:'receptions',reception:'receptions',tds:'touchdowns',td:'touchdowns',touchdown:'touchdowns',
    '3s':'threes','3pt':'threes','3pm':'threes','3ptm':'threes',pointers:'threes',pointer:'threes',three:'threes',hs:'headshots',headshot:'headshots',kill:'kills',death:'deaths',ks:'strikeouts',strikeout:'strikeouts',steal:'steals',block:'blocks',blk:'blocks',blks:'blocks',stl:'steals',stls:'steals',tos:'turnovers',turnover:'turnovers',
    passing:'pass',rushing:'rush',receiving:'receiving',ace:'aces',shot:'shots',goal:'goals',tackle:'tackles',save:'saves',game:'games',attempt:'attempts',att:'attempts',completion:'completions',cmp:'completions',target:'targets',made:'',fg:'',total:'',player:''};
  const STAT_SET={pra:'points rebounds assists',pr:'points rebounds',pa:'points assists',ra:'rebounds assists',stocks:'blocks steals',pass_yds:'pass yards',rush_yds:'rush yards',rec_yds:'receiving yards',rush_rec_yds:'rush receiving yards',pass_rush_yds:'pass rush yards'};
  const statWords=s=>{const t=fold(s).replace(/3[- ]?(?:pt|pointers?|point)s?(?: field goals?)?/g,'threes').replace(/blocked shots?/g,'blocks').replace(/\brec (?=y(?:ar)?ds|tds?\b)/g,'receiving ').replace(/\bfgs? (?=made|att)/g,'field goals ').replace(/\bw\/ ?/g,'with ');
    return new Set((STAT_SET[t.replace(/[ +]/g,'_')]||t).split(/[^a-z0-9]+/).map(w=>STAT_WORD[w]??w).filter(Boolean));};
  /* words of a market's name that make it no other market, and the wider asks: "yards" is every yards market, "touchdowns" every kind but the first */
  const STAT_NOISE=/^(?:\d.*|maps?|on|in|the|combo|pitchers?|goalies?|goalkeepers?|half|quarter|period)$/;
  const STAT_WIDE={yards:['pass','rush','receiving','receptions'],touchdowns:['pass','rush','receiving','receptions','anytime','scorer'],shots:['goals'],completions:['pass'],fantasy:['points','score','outfield','keeper','batter','hitter','skater'],int:['pass','thrown'],runs:['scored'],'earned runs':['allowed']};
  const STAT_SEEN=new Map();
  function statFits(r,word) {
    const id=r.sport+'|'+r.market.stat+'|'+r.market.stat_label;
    let have=STAT_SEEN.get(id);
    if(!have){have=[r.market.stat_label||'',STAT_SET[r.market.stat]||String(r.market.stat).replace(/_/g,' ')].map(statWords);STAT_SEEN.set(id,have);}
    const w=statWords(word), wide=STAT_WIDE[word]||[];
    return !!w.size&&have.some(h=>[...w].every(x=>h.has(x))&&[...h].every(x=>w.has(x)||wide.includes(x)||STAT_NOISE.test(x)));
  }
  const statTest=stats=>r=>stats.some(w=>statFits(r,w));
  const gradeAsked=g=>gradeAll.includes(g)?g:/^[DF]/.test(g||'')?'C-':null;
  const gradeSaid=g=>`${g} or better`;
  const inHour=r=>{const t=Date.parse(r.event.start_utc)-C.serverNow();return t>0&&t<=3600000;};
  const appSaid=id=>C.PLATFORMS[id]?.label||EXTRA?.find(x=>x.id===id)?.label||H.research?.exchange?.bookName?.(id)||String(id);
  const nameSaid=found=>{const yes=found.filter(f=>!f.out&&!f.vs).map(f=>f.label),against=found.filter(f=>!f.out&&f.vs).map(f=>f.label),no=found.filter(f=>f.out).map(f=>f.label);return [yes.length?listOf(yes):'',against.length?'against '+listOf(against):'',no.length?'without '+listOf(no):''].filter(Boolean);};
  /* the one short line: what was understood, in the page's own words */
  function genieWords(c,found=[]) {
    c=c||{};
    return [c.slips?`${c.slips} ${c.slips===1?'slip':'slips'}`:'',c.picks?`${c.picks} picks`:'',c.entry?(c.entry==='flex'?'Flex':c.book==='underdog'?'Standard':'Power'):'',
      (c.sports||[]).map(s=>SPORTS[s]||s).join(' + '),...nameSaid(found),listOf((c.stats||[]).map(s=>s.length<4?s.toUpperCase():s)),c.side==='over'?'Over':c.side==='under'?'Under':'',c.book?appSaid(c.book):'',
      gradeAsked(c.min_grade)?gradeSaid(gradeAsked(c.min_grade)):'',c.soon?'starting within the hour':'',c.chance_first||c.sort==='chance'?'highest chance first':c.sort==='grade'?'best grades first':c.sort==='start'?'soonest first':'',c.any_day&&!c.soon?'every day on the board':'']
      .filter(Boolean).join(' · ').replace(/^\p{Ll}/u,x=>x.toUpperCase());
  }
  async function genieRequest(surface,text,extra) {
    const t=String(text||'').trim();
    if(!t)return {error:'Type what you want to see first.'};
    if(t.length>300)return {error:'Keep it under 300 characters.'};
    try{const d=await api('genie-ask',{surface,text:t,...(extra||{})});
      if(!d||typeof d!=='object')return {error:'Answers are not available right now. Try again.'};
      if(R.me.features&&d.ai_permission)R.me.features.genie_ai=d.ai_permission;
      return d;
    }catch(e){return {error:e.status===429?'Too many requests in a minute. Try again shortly.':e.status===413?'Keep it under 300 characters.':'Answers are not available right now. Try again.'};}
  }
  /* the whole reading: our own rules first; only when a name or word stays unknown, the server is told so and may ask Google (after Allow).
     -> {error} | {ask:true} (the permission panel is due) | {command, found, missing, unknown} */
  async function genieRead(surface,text,allow) {
    let d=null,f=null;
    const look=async()=>{if(d.names?.length){const s=d.command?.sports?.length?d.command.sports.filter(x=>allowed().includes(x)):allowed();await Promise.allSettled(s.map(x=>C.loadBoard(x)));}
      f=genieNames(d.names,d.command?.sports);};
    const day=()=>Array.isArray(d.skipped)&&d.skipped.some(w=>/day|night/.test(w));                 /* no control picks a day: the line says so */
    const out=()=>({command:{...(d.command||{}),...(d.command&&day()?{any_day:true}:{})},known:!!d.command,by:d.by,found:f.found,missing:f.missing,idle:f.idle,many:f.many,lost:f.lost,unknown:Array.isArray(d.unknown)?d.unknown:[]});
    if(allow===undefined){
      d=await genieRequest(surface,text);if(d.error)return d;
      await look();
      /* nobody else reads a name that fits too many, or a word we know and no control does, any better */
      if(f.many.length||f.missing.length===f.idle.length&&(d.command||d.unknown?.length||f.found.length||f.idle.length))return out();
    }
    d=await genieRequest(surface,text,{names_ok:false,...(allow===undefined?{ask_first:true}:{ai_permission:allow})});if(d.error)return d;
    if(d.ai_permission==='ask'&&!('command' in d))return {ask:true};
    await look();return out();
  }
  /* the same question of permission as the card's, word for word, in any box. onAnswer(true) = Allow, onAnswer(false) = Not now (or Escape) */
  function geniePermission(box,onAnswer) {
    const n='gp'+(geniePermission.n=(geniePermission.n||0)+1);
    box.innerHTML=permHtml().replaceAll('hub-ask-perm',n).replaceAll('data-hub="genie-ok" data-id=','data-genie-perm=');
    const el=box.firstElementChild,at=performance.now();let done=false;
    const say=yes=>{if(done)return;done=true;box.innerHTML='';onAnswer(yes);box.tabIndex=-1;box.style.outline='none';box.focus({preventScroll:true});};      /* the keyboard goes on from here */
    el.addEventListener('click',e=>{const b=e.target.closest('[data-genie-perm]');if(b&&performance.now()-at>=700)say(b.dataset.geniePerm==='1');});   /* the finger that sent it is no answer */
    el.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();say(false);}});
    el.focus({preventScroll:true});C.showClear?.(el);
  }
  /* Auto-build from a request: the form's own controls are set where the member sees them, then the form's own Generate runs.
     Side, markets and names are the request's; app, entry and number of slips stay as they stand unless it names them. */
  const VIEW_SPORTS=()=>Array.isArray(R.me.features?.view_build)?R.me.features.view_build:[];
  async function genieBuild(command,found=[],lost=[],hold=false) {
    const c=command||{}, no=said=>({ok:false,said});
    if(bmBusy()||H.generating)return no('A build is running. Wait for it to finish.');
    const boxes=[...document.querySelectorAll('#hub-generation-sports input')], have=boxes.map(x=>x.value), now=boxes.filter(x=>x.checked).map(x=>x.value);
    const want=found.filter(f=>!f.out), byName=[...new Set(want.flatMap(f=>f.sports))];
    let sports=c.sports?.length?[...c.sports]:byName.length?byName:now;
    const none=sports.filter(s=>!have.includes(s));
    if(none.length)return no(`Auto-build has no ${listOf(none.map(s=>SPORTS[s]||s))} picks right now.`);
    if(!sports.length)return no('Choose at least one sport.');
    if(c.book&&!C.PLATFORMS[c.book]?.types)return no(`Auto-build makes slips for PrizePicks and Underdog, not ${appSaid(c.book)}.`);
    const mixed=c.sports?.length>1;
    let book=c.book||$('hub-generation-book').value, note='';
    if(mixed&&book==='underdog'&&!c.book){book='prizepicks';note='Platform is now PrizePicks: Underdog does not publish mixed-sport entries.';}
    const size=c.picks||Number($('hub-generation-count').value), base=C.PLATFORMS[book].types[0][0];
    let type=c.entry==='flex'?'flex':c.entry==='power'?base:$('hub-generation-type').value;
    if(!C.PLATFORMS[book].types.some(t=>t[0]===type)||type==='flex'&&size<3&&!c.entry)type=base;
    const count=c.slips||Number($('hub-generation-slips').value);
    const issue=C.entryIssue({platform:book,count,size,entryType:type,mix:mixed?'mixed':'any',games:'spread'});
    if(issue)return no(issue);
    const real=found.filter(f=>!f.idle), idle=found.filter(f=>f.idle).map(f=>f.label);          /* idle: left out, and without a line anyway. The narrowed build keeps that true */
    const min=gradeAsked(c.min_grade), narrow=!!(real.length||idle.length&&sports.every(s=>VIEW_SPORTS().includes(s))||c.chance_first||c.sort==='chance'||min||c.soon), view=VIEW_SPORTS();
    if(narrow){const off=sports.filter(s=>!view.includes(s)), on=sports.filter(s=>view.includes(s)), said=listOf(off.map(s=>SPORTS[s]||s));
      if(off.length&&(c.sports?.length||!on.length))return no(`Grader cannot narrow a ${said} build that way yet. Set it with the choices below.`);
      if(off.length){sports=on;note=`${note} ${said} left out: Grader cannot narrow it that way yet.`.trim();}}
    await Promise.allSettled(sports.map(s=>C.loadBoard(s)));
    const off=new Set();
    if(c.stats?.length){
      const fit=new Set();for(const s of sports)for(const r of R.boards[s].recs.values())if(statTest(c.stats)(r))fit.add(`${s}:${r.market.stat}`);
      const all=marketList(sports);for(const m of all)if(!fit.has(m.k))off.add(m.k);
      if(off.size===all.length)return no(`No ${listOf(c.stats)} lines for ${listOf(sports.map(s=>SPORTS[s]))} on the board right now.`);
    }
    if(bmBusy()||H.generating)return no('A build is running. Wait for it to finish.');
    /* now the controls, all together */
    if(BM()){bmPick({id:'top'});const pn=$('hub-build-panel');pn.hidden=true;pn.innerHTML='';paintModes('');}
    for(const x of boxes){const on=sports.includes(x.value);if(x.checked!==on){x.checked=on;setQuiet(x);}}
    slipCount(count);
    const set=bmSet('hub-generation-book',book)&&(size<3?bmSet('hub-generation-type',type)&&bmSet('hub-generation-count',size):bmSet('hub-generation-count',size)&&bmSet('hub-generation-type',type))
      &&bmSet('hub-generation-slips',count)&&bmSet('hub-generation-mix',mixed?'mixed':'any')&&bmSet('hub-generation-side',c.side||'any');
    if(!set)return no('These choices do not go together. Change one below.');
    H.genMarketsOff=off;paintGenMarkets();generationSummary();
    const how=genieNarrow(c,found,note,lost);
    H.held=hold&&narrow?{command:c,names:how.ask.names,found}:null;
    return generate(narrow?how:{said:how.said});
  }
  /* what a request asks for that no control of the form shows. H.held keeps it for the form's own Generate, while the words stand in the field */
  function genieNarrow(c,found,note='',lost=[]) {
    const min=gradeAsked(c.min_grade), want=found.filter(f=>!f.out), real=found.filter(f=>!f.idle), idle=found.filter(f=>f.idle).map(f=>f.label);
    const tests=[found.length?genieTest(found):null,min?r=>gradeMatches(r,min):null,c.soon?inHour:null].filter(Boolean);
    const left=real.filter(f=>f.out).map(f=>f.label), only=want.filter(f=>!f.vs).map(f=>f.label), against=want.filter(f=>f.vs).map(f=>f.label), top=c.chance_first||c.sort==='chance';
    const told=[note,left.length?`Left out: ${listOf(left)}.`:'',idle.length?`No ${listOf(idle)} lines on the board right now, so nothing had to be left out.`:'',lost.length?`Nothing was left out for ${listOf(lost.map(x=>`“${x}”`))}: no player or team by that name was found.`:'',only.length?`Only ${listOf(only)}.`:'',against.length?`Only players against ${listOf(against)}.`:'',min?`Only ${gradeSaid(min)}.`:'',c.soon?'Only games starting within the hour.':'',top?'Highest chance first.':''].filter(Boolean).join(' ');
    return {test:r=>tests.every(t=>t(r)),top,said:told,ask:{command:c,names:found.map(f=>({text:f.text,out:f.out,...(f.vs?{vs:true}:{})}))}};
  }
  const heldSaid=h=>{const c=h.command;return genieWords({min_grade:c.min_grade,soon:c.soon,chance_first:c.chance_first||c.sort==='chance'},h.found).replace(/^(?:Without|Against|Starting|Highest)/,x=>x.toLowerCase());};
  /* the form's own Generate, with the settings as they stand now: the names are looked up in the sports ticked now */
  function heldNarrow(sports) {
    const h=H.held, off=sports.filter(s=>!VIEW_SPORTS().includes(s));
    if(off.length)throw new Error(`Grader cannot narrow a ${listOf(off.map(s=>SPORTS[s]||s))} build that way yet (${heldSaid(h)}). Untick it, or clear the words at the top.`);
    const f=genieNames(h.names,sports);
    return genieNarrow(h.command,f.missing.length||f.many.length?h.found:f.found);
  }
  function slipCount(n) {const el=$('hub-generation-slips');if(!Number.isInteger(n)||n<1||n>12||[...el.options].some(o=>o.value===String(n)))return;
    el.insertBefore(new Option(n+' slips',String(n)),[...el.options].find(x=>Number(x.value)>n)||null);}
  /* a line Auto-build could take on that app, as this page knows it */
  const slipLine=(r,platform,side='any')=>{const s=r.scout,o=r.offer,newer=()=>genAll()&&!!R.me.features.new_sports?.[r.sport]&&C.layerLeg?.(r);
    return o.platform===platform&&r.market.line_type==='standard'&&(s.side==='over'||s.side==='under')&&o[s.side]?.offered===true&&(side==='any'||s.side===side)
      &&!s.hold&&!s.chance_withheld&&!s.letter_held&&s.offer_fact?.actionable!==false&&!(r.slip_ok===false&&!newer()&&!C.boardGen?.(r)&&!C.priceZero?.(r))&&!(C.genBlocked||C.autoBlocked)(r)&&s.read_rev&&o.revision&&num(o.line)&&num(C.printedChanceOf(r,s.side));};
  /* how many matches of that sport have such a line now: the examples in Auto-build are ones that can be filled */
  const genieRoom=(sport,platform,side)=>new Set([...(R.boards[sport]?.recs.values()||[])].filter(r=>r.market?.stat!=null&&!C.started(r)&&!unavailableReason(r)&&slipLine(r,platform,side)).map(gameKey)).size;
  /* the lines of a narrowed build: only identifiers of what the board shows, checked again by the server (research_pool.py) */
  function genieRows(pool,options,narrow,wide) {
    const want=options.stats?new Set(options.stats):null, rank=r=>gradeAll.indexOf(r.scout.grade), chance=r=>C.printedChanceOf(r,r.scout.side);
    const list=pool.filter(r=>slipLine(r,options.platform,options.side)&&(!want||want.has(`${r.sport}:${r.market.stat}`))&&narrow.test(r));
    list.sort((a,b)=>narrow.top?chance(b)-chance(a)||rank(b)-rank(a):rank(b)-rank(a)||chance(b)-chance(a));
    let use=list;
    if(narrow.top&&wide<2){                                       /* highest chance first: the best line of each match, as many matches as the batch needs */
      const need=(options.noRepeatProps||options.noRepeatPlayers?options.size*options.count:options.size)+(wide?12:3), seen=new Set();
      use=[];for(const r of list){const g=gameKey(r);if(seen.has(g))continue;seen.add(g);use.push(r);if(use.length>=need)break;}
    }
    const out=[];let bytes=12;
    for(const r of use){const row=[r.sport,r.offer.offer_id,r.offer.revision,r.scout.read_rev,r.scout.side,r.offer.line],n=new TextEncoder().encode(JSON.stringify(row)).length+1;
      if(out.length>=1500||bytes+n>126000)break;bytes+=n;out.push(row);}
    return out;
  }
  /* ---- the board's search field takes a request too. Enter, or the one row under the field, sends it; a player, team or game keeps searching.
     H.ask = {sport, test, chip, line, sig, back, sorted}: what is applied; H.asking = the request being typed (the board stands still under it) */
  const ASK_WORDS=/^(?:overs?|unders?|best|top|safest|highest|strongest|show|find|give|build|make|what|whats|which|who|only|without|except|no|better|grades?|graded|starts?|starting|soon|hour|tonight|today|picks?|legs?|slips?|parlays?|flex)$/;
  const ASK_WEAK=new Set(['top','show','find','give','build','make','only','no','better','start','starts','hour','flex']);   /* also in names (Top Esports): alone they never stop a search */
  const ASK_ALSO=new Set(['points','rebounds','assists','threes','3s','kills','headshots','yards','receptions','strikeouts','touchdowns','steals','blocks','deaths','props','lines','prizepicks','underdog']);
  const A={seq:0,busy:false,perm:false,said:'',text:'',build:null};
  /* '' = a search; 'hold' = a request (the search waits); 'offer' = maybe one: the search goes on and the row is offered */
  function requestLike(text) {
    const w=plainWords(text).split(' ').filter(Boolean);if(!w.length)return '';
    if(genieChoiceReply(text))return 'hold';
    if(askOn()&&['and ','but ','now ','how about ','what about '].some(p=>p.startsWith(text.toLowerCase())||text.toLowerCase().startsWith(p)))return 'hold';
    if(asksPlayer(text)||discoverMarkets(text))return 'hold';
    const marketRequest=/^(?:and |how about |what about )?(?:fantasy|pra|combos?)(?: |$)/i.test(text);
    const sports=new Set(Object.entries(SPORTS).flatMap(([k,v])=>[k,...plainWords(v).split(' ')]));
    const weak=w.filter(x=>ASK_WEAK.has(x)).length, also=x=>ASK_ALSO.has(x)||sports.has(x);
    const hold=marketRequest||w.some(x=>ASK_WORDS.test(x)&&!ASK_WEAK.has(x))&&(w.length>1||/^(?:overs|unders|best|safest)$/.test(w[0]))||w.length>1&&(weak>1||w.some(also));
    if(!hold&&!(weak&&w.length>1)&&w.length<3)return '';
    // A direct name + market filters immediately. Instructions such as "NBA
    // overs" stay with Genie even when a market happens to contain "overs".
    const q=fold(text), command=w.some(x=>ASK_WORDS.test(x)&&!ASK_WEAK.has(x));
    return liveOf(boardSource()).some(r=>command?searchText(r).includes(q):searchLine(r,q))?'':hold?'hold':'offer';
  }
  const askSig=()=>JSON.stringify(filters());
  const askOn=()=>!!H.ask&&H.ask.sig===askSig();
  const ownSort=()=>{const o=H.ask?.sorted&&H.sort===H.ask.sort?H.ask.back:H;return o.sortChosen?{sort:{key:o.sort,dir:o.sortDir}}:{};};   /* the order a request asked for is never saved as the member's own */
  const askTest=sport=>H.ask?.test&&H.ask.sport===H.sport&&sport===H.sport?H.ask.test:null;
  function askSortBack(){if(!H.ask?.sorted)return;const b=H.ask.back;if(H.sort===H.ask.sort)Object.assign(H,{sort:b.sort,sortDir:b.sortDir,sortChosen:b.sortChosen});H.ask.sorted=false;}
  function askDrop(){if(!H.ask&&!H.asking&&!A.said&&!A.perm&&!A.options)return;askSortBack();H.ask=null;H.asking='';A.seq++;Object.assign(A,{busy:false,perm:false,said:'',build:null,options:null,selection:null});paintAsk();}
  const askExamples=()=>{const on=[...new Set([H.sport,...mineFirst(allowed())])].filter(s=>allowed().includes(s)),word=s=>/^[A-Z][a-z]+$/.test(SPORTS[s])?SPORTS[s].toLowerCase():SPORTS[s];return [`best ${word(on[0])} unders`,`${word(on[1]||on[0])} overs B or better`,'what starts in the next hour'];};
  function paintAsk() {
    const box=$('hub-genie');if(!box||A.perm)return;
    const live=askOn(), offer=!A.busy&&!A.said&&(H.asking||A.offer)||'';
    const html=A.busy?'<p class="h-gq-line" role="status">Reading your request…</p>'
      :A.said?`<p class="h-gq-line" role="status">${esc(A.said)}</p>${A.options?.length?boardChoices():A.build?'<div class="h-gq-row"><button type="button" class="h-gq-b" data-hub="genie-build">Build it in Auto-build</button></div>':`<div class="h-gq-row" role="group" aria-label="Examples">${askExamples().map(x=>`<button type="button" class="h-gq-b" data-hub="genie-try" data-id="${esc(x)}">${esc(x)}</button>`).join('')}</div>`}`
      :offer?`<button type="button" class="h-gq-ask" data-hub="genie-board"><b>Ask</b><span>${esc(offer)}</span></button>`
      :live?`<div class="h-gq-on"><p class="h-gq-line" role="status">${esc(H.ask.line)}</p><button type="button" class="h-gq-undo" data-hub="genie-undo">Undo</button></div>`:'';
    setHtml(box,html);if(box.hidden!==!html)box.hidden=!html;
  }
  function askTyped() {
    const v=$('hub-q').value.slice(0,300), kind=requestLike(v), was=H.q;
    if(A.busy||A.said||A.perm){A.seq++;if(A.perm)$('hub-genie').innerHTML='';Object.assign(A,{busy:false,perm:false,said:'',build:null});}
    H.asking=kind==='hold'?v:'';A.offer=kind==='offer'?v:'';
    H.q=kind==='hold'?'':v;
    if(H.q&&H.q!==was)readPrice.drain();
    if(v&&kind!=='hold'&&H.ask){askSortBack();H.ask=null;}                    /* a search is a search of the whole board again */
    if(H.q!==was||!kind){H.page=0;paintBoard();}
    paintAsk();
  }
  const slipLike=t=>/\b(?:slips?|parlays?|flex|[2-6][ -]?(?:picks?|legs?|man))\b/i.test(t);          /* a request for a slip is read, and built, as Auto-build's */
  // Keep player questions separate from board filters. Name and line matching runs
  // only over boards this member can read. The full question goes to the chosen card.
  const asksPlayer=t=>!/\b(?:best|top|highest|strongest|board|slips?|picks|parlays?|props|who leads|what starts|by chance|or better)\b/i.test(t)&&
    /\b(?:project(?:ion|ed|ing|s)?|forecast|expect(?:ed)?|risk|worth it|how (?:many|often|likely)|chance(?:s)? (?:for|of|to)|why (?:is|does|do|did|would|the)|head.to.head|h2h|hit(?:s|ting)?|clears?|average[sd]?|did .+ go|last (?:\d+|five|ten)|think (?:about|of)|should i (?:take|play)|over \d+|under \d+|do you like)\b/i.test(t);
  function askOptions(line,options){
    A.busy=false;A.said=line;A.options=options;A.selection=[H.sport,H.book];
    paintAsk();
  }
  const GENIE_PERIOD=/\b(?:maps?\s*\d(?:\s*(?:[-–—+&]|to|and)\s*\d){0,2}|(?:1st|2nd|3rd|4th|first|second|third|fourth)\s+(?:half|quarter|period)|full[ -]game)\b/i;
  const geniePeriodOf=(t,exact=false)=>{
    const m=t.match(GENIE_PERIOD);
    if(!m||(exact&&m[0]!==t))return '';
    const p=m[0].toLowerCase().replace(/1st/g,'first').replace(/2nd/g,'second').replace(/3rd/g,'third').replace(/4th/g,'fourth');
    const digits=p.match(/\d/g);
    if(digits&&(/[+&]|and/.test(p)||digits.length>2)&&!digits.every((n,i)=>+n===+digits[0]+i))return 'unsupported';
    return digits?digits.length===1?'map'+digits[0]:'maps'+digits[0]+digits.at(-1):p.replace(/\W/g,'');
  };
  const geniePeriodMatches=(r,p)=>!p||p!=='unsupported'&&(String(r.market.period).toLowerCase().replace(/[^a-z0-9]/g,'')===p||geniePeriodOf(r.market.period_label||'')===p);
  function genieChoiceReply(t){
    if(!A.options?.length||!A.options.every(x=>x.id)||A.selection?.[0]!==H.sport||A.selection?.[1]!==H.book)return null;
    const q=t.toLowerCase().trim().replace(/[?!.]+$/,'').replace(/^(?:and |but |how about |what about |i meant |i mean |on )?(?:the )?/,'').replace(/ (?:one|line|please)$/,'');
    if(!q)return null;
    const nth=['first','second','third','fourth','fifth','sixth','seventh','eighth'].indexOf(q);
    if(nth>=0)return A.options.slice(nth,nth+1);
    const period=geniePeriodOf(q,true), side=/^(?:over|under)$/.test(q)?q:'';
    const match=A.options.filter(x=>{
      const r=rec(x.id);if(!r)return false;
      if(side)return r.offer[side]?.offered;
      if(/^\d+(?:\.\d+)?$/.test(q))return Number(q)===r.offer.line;
      if(period)return geniePeriodMatches(r,period);
      const book={ud:'underdog',pp:'prizepicks'}[q]||q;
      return [r.market.stat_label,r.offer.platform_label,r.offer.platform].some(w=>plainWords(w||'')===plainWords(book));
    });
    if(side)return match.map(x=>({...x,question:'What is the chance of '+side+'?'}));
    return match.length||period||/^\d+(?:\.\d+)?$/.test(q)?match:null;
  }
  function boardChoices(){
    return `<div class="h-gq-row h-gq-choice" role="group" aria-label="Choose a prop">${A.options.map((x,i)=>`<button type="button" class="h-gq-b" data-hub="genie-option" data-id="${i}">${esc(x.text)}</button>`).join('')}</div>`;
  }
  async function askOnCard(x){
    const r=rec(x.id);
    if(!r||detailRev(r)!==x.rev||C.started(r)||unavailableReason(r))return askOptions('That offer changed. Ask again to see the current lines.',[]);
    const tok=++A.seq;
    A.busy=false;A.options=null;A.said=A.offer=H.asking=H.q='';$('hub-q').value='';paintBoard();paintAsk();
    await openCard(x.id,'ask');
    if(tok!==A.seq||H.detail!==x.id||H.cardTab!=='ask'||!cardOpen())return;
    if(detailRev(rec(x.id))!==x.rev)return C.say('That offer changed. Ask again on the current line.');
    if(!G.q&&!G.busy)genieAsk(x.question);
  }
  const liveSport=s=>[...(R.boards[s]?.recs?.values()||[])].filter(r=>r.market?.stat!=null&&!C.started(r)&&!unavailableReason(r));
  const genieSportWords=t=>t.replace(/\bdota ?2\b/gi,'dota').replace(/\bleague of legends\b/gi,'lol').replace(/\bcall of duty\b/gi,'cod').replace(/\bcounter[- ]strike(?: 2)?\b/gi,'cs2');
  async function playerQuestion(t,tok){
    const period=geniePeriodOf(t);
    const plain=t.toLowerCase().replace(/['’]s\b/g,'').replace(/\b(?:(?:over |in )?(?:the |his |her |their )?(?:past|last) (?:\d+|five|ten|twenty)(?: (?:games?|matches|results?))?|l\d+)\b/g,' ');
    const terms=genieSportWords(plain).replace(GENIE_PERIOD,' ');
    const amount=terms.match(/(?:^|\s)(\d+(?:\.\d+)?)(?![\d.]|-(?:pt|point|pointer)| *(?:pts?|pointers?)\b)/);
    const words=terms.replace(/\b(?:project(?:ion|ed|ing|s)?|forecast|expect(?:ed)?|what|whats|why|how|many|often|did|will|is|does|was|the|chance|chances|of|for|likely|to|he|his|she|her|they|their|this|that|him|it|go|went|hit|hits|hitting|rate|clear|clears|cleared|average[sd]?|h2h|head.to.head|think|about|do|you|would|should|i|like|take|play|line|prop|risk|worth|on|at|today|tonight|please|and|grader)\b/g,' ').replace(/(?:^|\s)\d+(?:\.\d+)?(?![\d.]|-(?:pt|point|pointer)| *(?:pts?|pointers?)\b)/g,' ').replace(/[?!]/g,' ').trim();
    if(!words)return askOptions('Which player and prop should I check? Include the player’s name and stat, or tap a line and open Ask.',[]);
    const read=await genieRequest('board',words);
    if(tok!==A.seq)return;
    if(read.error)return askOptions(read.error,[]);
    const c=read.command||{}, selected=c.sports?.length?c.sports.filter(s=>allowed().includes(s)):H.sport==='all'?allowed():[H.sport];
    if(!read.names?.length||read.unknown?.length)return askOptions('Which player and prop should I check? Include the player’s name and stat, or tap a line and open Ask.',[]);
    await Promise.allSettled(selected.map(s=>C.loadBoard(s)));
    if(tok!==A.seq)return;
    const f=genieNames(read.names,selected);
    if(!selected.length||f.many.length||f.missing.length||f.found.length!==1||f.found[0].team||f.found[0].out||f.found[0].vs)return askOptions('I couldn’t match a single player here. Try the full name and stat on that sport’s board.',[]);
    collectBoards();
    const person=f.found[0], mine=selected.flatMap(liveSport).filter(person.test);
    let matches=mine.filter(r=>geniePeriodMatches(r,period)&&(!c.stats?.length||statTest(c.stats)(r))&&(!c.book||r.offer.platform===c.book)&&(!amount||Number(amount[1])===r.offer.line));
    if(!c.book&&H.book!=='all'&&matches.some(r=>r.offer.platform===H.book))matches=matches.filter(r=>r.offer.platform===H.book);
    const choices=matches.map(r=>({id:key(r),question:t,rev:detailRev(r),text:[r.player.name,r.market.stat_label,r.market.period_label==='Full game'?'':r.market.period_label,r.offer.line,r.offer.platform_label,r.event?.label].filter(x=>x!=null&&x!=='').join(' · ')}));
    if(choices.length===1)return askOnCard(choices[0]);
    if(!choices.length)return askOptions(`I found ${person.label}, but that line isn’t listed here. Want to see this player’s available props?`,[{text:`Show ${person.label} props`,query:person.label+' props'}]);
    askOptions(`Which line do you mean?${choices.length>8?' These are the first matches. Add a stat or app to narrow them down.':''}`,choices.slice(0,8));
  }
  const discoverMarkets=t=>/\b(?:besides|other than|(?:more than|beyond) (?:just )?|not just|except for|instead of) ?(?:just )?(?:assists?|asts?)\b|\bonly (?:have |seeing |see |show(?:ing)? |get(?:ting)? )?(?:assists?|asts?)\b|\b(?:other|more|different|which|what) (?:stats|prop types|markets)\b|\b(?:combo|combined|combination)s?(?: props| stats| markets| lines)?[?!.]*$/i.test(t)||
    /^(?:hey genie )?(?:where (?:are|is|can i find|do i find)|how (?:can|do) i (?:find|see|get)|do you have|are there|can (?:i see|you show me)) (?:any |the )?(?:(?:nba|nfl|nhl|soccer|cfb|cbb|mlb|wnba|tennis|dota|cs2|lol|valorant|cod) )?(?:fantasy(?: points| scores?)?|combos?|combinations?)(?: props| lines| markets)?[?!.]*$/i.test(genieSportWords(t));
  async function marketHelp(t,tok){
    const sports=Object.keys(SPORTS).filter(s=>new RegExp('\\b'+s+'\\b','i').test(genieSportWords(t)));
    if(sports.some(s=>!allowed().includes(s)))return askOptions('That sport isn’t available on your board. Pick one of your current sports.',[]);
    const chosen=sports.length?sports:H.sport==='all'?allowed():[H.sport];
    await Promise.allSettled(chosen.map(s=>C.loadBoard(s)));
    if(tok!==A.seq)return;
    const rows=chosen.flatMap(liveSport).filter(r=>H.book==='all'||H.book===r.offer.platform);
    const combo=/\b(?:combo|combined|combination)s?\b/i.test(t);
    const fantasy=!combo&&/\bfantasy\b/i.test(t)&&!/\bassists?\b/i.test(t);
    const top=fantasy?['fantasy']:['fantasy','pts+rebs+asts','pts+rebs','pts+asts','rebs+asts','points','rebounds','threes','kills','headshots','receiving yards','shots','tackles'];
    const labels={'fantasy':'Fantasy','pts+rebs+asts':'PTS + REB + AST','pts+rebs':'PTS + REB','pts+asts':'PTS + AST','rebs+asts':'REB + AST'};
    const statNames=top.filter(st=>(!combo||st.includes('+'))&&rows.some(r=>statFits(r,st)));
    const more=fantasy?[]:[...new Set(rows.filter(r=>r.market.stat_label&&(!combo||/\+|combo/i.test(r.market.stat_label))&&!statFits(r,'assists')&&!statNames.some(st=>statFits(r,st))).map(r=>r.market.stat_label))];
    const options=[...statNames,...more].slice(0,10).map(st=>({text:labels[st]||st[0].toUpperCase()+st.slice(1),query:`${chosen.length===1?chosen[0]+' ':''}${st} props`}));
    const where=chosen.length===1?'the '+SPORTS[chosen[0]]+' board':'your boards';
    const what=combo?'combinations':fantasy?'fantasy props':'other markets';
    askOptions(options.length?`I found these ${what} on ${where}. Pick one to see the lines.${statNames.includes('fantasy')?' Fantasy includes Fantasy Score and Fantasy Points.':''}`:`I don’t see ${what} on ${where}. Try a different app or sport.`,options);
  }
  async function askBoard(text,allow) {
    const t=String(text||'').trim();if(!t||A.busy)return;
    const pending=genieChoiceReply(t), options=A.options;
    const tok=++A.seq;Object.assign(A,{busy:true,perm:false,said:'',build:null,options:null,text:t});paintAsk();
    if(matchMedia('(pointer: coarse)').matches)$('hub-q').blur();                 /* the keyboard would lie over the answer */
    let d;
    try{
      if(/\b(?:guarantee\w*|risk[- ]?free|free money|can['’]?t lose|sure[- ]?thing|easy money|guaranteed profit)\b|100\s*%/i.test(t)){
        return askOptions('I can show you which props have the strongest grades, but I can’t guarantee a win or a profit.',[{text:'Compare the top grades',query:'Top graded props'}]);
      }
      if(pending){
        if(pending.length===1)return await askOnCard(pending[0]);
        return askOptions(pending.length?'Which of these lines should I check?':'I don’t see that option among these lines. Which did you mean?',pending.length?pending:options);
      }
      if(!slipLike(t)&&(discoverMarkets(t)||asksPlayer(t))){
        if(discoverMarkets(t))return await marketHelp(t,tok);
        return await playerQuestion(t,tok);
      }
      const follow=!slipLike(t)&&/^(?:(?:and|but|now) |(?:what|how) about )/i.test(t);
      const request=follow?t.replace(/^(?:(?:and|but|now) |(?:what|how) about )/i,'').replace(/^(?:just |the )| instead[?.]*$/gi,''):t;
      d=await genieRead(slipLike(t)?'build':'board',request,allow);if(!d.error&&!d.ask){
        if(follow&&askOn()&&H.ask.command&&!d.missing.length&&!d.unknown.length&&d.known){
          const c=H.ask.command;
          d.command={...c,...d.command};
          if(!d.found.length&&!/\b(?:all|every|other) (?:players?|teams?)\b/i.test(t))d.found=H.ask.found||[];
        }
        const c=d.command,s=c.sports?.length?c.sports.filter(x=>allowed().includes(x)):d.found.some(f=>!f.out)?[...new Set(d.found.filter(f=>!f.out).flatMap(f=>f.sports))]:H.sport==='all'||c.stats?.length?allowed():[H.sport];
        await Promise.allSettled(s.map(x=>C.loadBoard(x)));}}
    catch(e){d={error:'Answers are not available right now. Try again.'};}
    if(tok!==A.seq)return;
    A.busy=false;
    if(d.ask){A.perm=true;const box=$('hub-genie');box.hidden=false;geniePermission(box,yes=>{A.perm=false;askBoard(t,yes);});return;}
    if(d.error){A.said=d.error;return paintAsk();}
    const none=said=>{A.said=said;if(askOn())askUndo(true);paintAsk();};           /* the last request's lines never stand under this one's "no lines" */
    if(d.many.length)return none(manySaid(d.many));
    if(d.missing.length&&d.missing.length===d.idle.length)return none(`No ${listOf(d.idle)} lines on the board right now.`);
    if(d.missing.length)return none(`Not on the board right now: ${listOf(d.missing.map(x=>`“${x}”`))}. Check the spelling, or try one of these.`);
    if(!d.known&&!d.found.length)return none(d.unknown.length?`The board cannot do ${listOf(d.unknown.map(x=>`“${x}”`))}. Try one of these.`:'Not sure what to show for that. Try one of these.');
    if(slipLike(t)||d.command.picks||d.command.slips||d.command.entry){
      if(d.unknown.length){A.said=`Auto-build cannot do ${listOf(d.unknown.map(x=>`“${x}”`))} from here. Try one of these.`;return paintAsk();}
     A.build={command:d.command,found:d.found};A.said=`${genieWords(d.command,d.found)}.`;return paintAsk();}
    const issue=askApply(d.command,d.found,d.unknown);
    if(issue)none(issue);
  }
  function askApply(c,found,unknown=[]) {
    const mine=allowed(), yes=found.filter(f=>!f.out), was=H.ask;           /* the next request starts from the tab and app the member chose, not the last request's */
    const tab=was&&H.sport===was.sport?was.back.sport:H.sport, app=was&&H.book===was.book?was.back.book:H.book;
    if(c.sports?.length&&!c.sports.some(s=>mine.includes(s)))return `${listOf(c.sports.map(s=>SPORTS[s]||s))} is not on your board right now.`;
    let sports=c.sports?.length?c.sports.filter(s=>mine.includes(s)):yes.length?[...new Set(yes.flatMap(f=>f.sports))]:tab==='all'?[]:[tab];
    const rowsOf=s=>[...R.boards[s].recs.values()].filter(r=>!C.started(r)&&!unavailableReason(r)), fit=c.stats?.length?statTest(c.stats):null;
    let stats=null;
    if(fit){
      const of=list=>list.filter(s=>rowsOf(s).some(fit));
      let on=of(sports.length?sports:mine);if(!on.length&&!c.sports?.length&&!yes.length)on=of(mine);
      if(!on.length)return `No ${listOf(c.stats)} lines${sports.length?` for ${listOf(sports.map(s=>SPORTS[s]))}`:''} on the board right now.`;
      sports=on;stats=new Set(on.flatMap(s=>rowsOf(s).filter(fit).map(statKey)));
    }
    const sport=sports.length===1?sports[0]:'all';
    if(c.book&&(!boardBook(c.book)||(sports.length?sports:mine).every(s=>PICKEM.includes(c.book)?!rowsOf(s).some(r=>r.offer.platform===c.book):bookLinesState(c.book,s)==='no')))return `No ${appSaid(c.book)} lines on the board right now.`;
    const min=gradeAsked(c.min_grade), letters=!min||(sports.length?sports:mine).some(s=>rowsOf(s).some(graded)||rowsOf(s).some(r=>gradeMatches(r,min)));
    if(!letters)return `No letter grades on ${sport==='all'?'the board':`the ${SPORTS[sport]} board`} right now.`;
    collectBoards();                                              /* a sport read just now is on the board before its app and market are set */
    const back=H.ask?H.ask.back:{...filters(),q:H.asking||A.offer?'':H.q,sortChosen:H.sortChosen,view:H.view,rx:H.research?.snapshot()};
    askSortBack();H.ask=null;
    H.research?.home();if(H.research?.active())H.research.clear();
    H.mySport=null;askedSport=sport;waitingSport=H.pendingOpen=H.pendingShare=null;
    const one=stats?.size===1?[...stats][0]:null, tests=[found.length?genieTest(found):null,stats&&!one?r=>stats.has(statKey(r)):null,sports.length>1?r=>sports.includes(r.sport):null].filter(Boolean);
    const book=c.book||app;
    Object.assign(H,{sport,book,later:null,q:'',asking:'',side:c.side||'all',stat:one&&sport!=='all'?one:'all',league:'all',game:'all',minGrade:min||'all',soonOnly:c.soon===true,onlyDiff:false,watched:false,freshOnly:false,movedOnly:false,page:0,view:'list'});
    if(one&&sport==='all')tests.push(r=>statKey(r)===one);
    const key=c.chance_first||c.sort==='chance'?'chance':c.sort==='grade'?(SORT_KEYS.includes('grade')?'grade':'chance'):c.sort==='start'?'start':null;
    if(key){H.research?.resetOrder();Object.assign(H,{sort:key,sortDir:sortDirOf(key),sortChosen:true});}
    const said=genieWords({...c,sports:sports.length?sports:undefined,book:book==='all'?undefined:book,...(key==='chance'?{chance_first:true}:{})},found);
    A.offer='';A.said='';
    H.ask={sport,book,command:{...c},found,test:tests.length?r=>tests.every(t=>t(r)):null,chip:[...nameSaid(found),!one&&c.stats?.length?listOf(c.stats):'',sports.length>1?listOf(sports.map(s=>SPORTS[s])):''].filter(Boolean).join(', '),
      line:`${said||'All lines'}${unknown.length?`. Not used: ${listOf(unknown.map(x=>`“${x}”`))}`:''}`,sig:'',back,sorted:!!key,sort:key};
    H.ask.sig=askSig();
    $('hub-q').value='';section('board');scrollTop();load(false,visibleSports(),true);paintAsk();
    return '';
  }
  function askUndo(quiet) {
    if(!H.ask?.back)return;
    const {rx,...b}=H.ask.back;                                   /* rx = the member's own Refine choices, kept by the board's tools */
    H.ask=null;H.asking=quiet===true?A.text:'';A.offer='';Object.assign(H,b,{page:0},H.asking?{q:''}:{});askedSport=H.sport;H.research?.restore(rx||{});
    section('board');scrollTop();load(false,visibleSports(),true);paintAsk();if(quiet===true)return;
    $('hub-count')?.closest('.h-table-title')?.scrollIntoView({block:'nearest'});
    const at=matchMedia('(pointer: coarse)').matches?$('hub-count'):$('hub-q');if(!at)return;       /* the button is gone: the keyboard goes on from the field, a phone's stays down */
    if(at.id==='hub-count'){at.tabIndex=-1;at.style.outline='none';}at.focus({preventScroll:true});
  }
  const allowed = () => Object.keys(SPORTS).filter(s => R.me.sports && R.me.sports[s]);
  /* dota-grades-on-1211: the Generator lists Dota only once its board has a slip leg (letters on); otherwise as before (no Dota box) */
  const dotaSlips = () => { const b = R.boards && R.boards.dota; return !!(b && b.recs && [...b.recs.values()].some(r => r && r.slip_ok)); };
  const key = r => [r.sport,r.offer.platform,r.offer.offer_id].join('|');
  const playerKey = r => r.sport+'|'+r.player.key;
  /* a star is saved under one app's id; a card can hold two apps' ids of one athlete (upgrade-lines.js starsOf) */
  const starRecs = s => {const b=R.boards[s];return b?.early?b.first?.recs:b?.recs;};
  const starsFor = r => starsOf(r,H.watch,starRecs(r.sport)), starred = r => starsFor(r).length>0;
  /* speed-1217 (SCOUT_FAST_PAGES, default on; "0" = every paint as before): the same board, drawn with less work. The page head sets
     window.scoutFast. Display mechanics only: no row, count, order, text or price age changes.
     - LIVE: the open lines of one paint (not started, source current), filtered once and read by every counter of that paint
     - putRows / setHtml: a row whose markup did not change keeps its node, so a refresh lays out only what changed. The markup holds
       the line's age, so a line whose age moved is always a changed row
     - afterFrame: reads that need a finished layout wait until the frame is drawn instead of forcing a layout in the middle of one */
  const FAST=window.scoutFast===true;
  const BF=FAST&&!!R.first?.on?.(), waitFields=new Map();        /* board-first-1222: on for this visit; toolbar fields a press left waiting */
  let LIVE=null;
  // Rows share game clocks. Index the distinct deadlines during the existing
  // pass, then wake the price timer once even on a board with thousands of rows.
  function noteGameClocks(clocks){
    let first=Infinity;
    for(const stamp of clocks)if(stamp){const at=Date.parse(stamp);if(at<first)first=at;}
    if(first<Infinity){
      // A large paint can finish just after the first accepted event locks.
      nextGameExpiry=Math.min(nextGameExpiry,first);
      if(first<nextPriceExpiry){nextPriceExpiry=first;armExpiry();}
    }
  }
  function openLines(src){
    const clocks=new Set();
    const lines=src.filter(r=>{
      if(C.started(r)||unavailableReason(r))return false;
      clocks.add(r.event.start_utc);clocks.add(r.event.lock_utc);
      return true;
    });
    noteGameClocks(clocks);
    return lines;
  }
  const liveOf=src=>{if(!LIVE)return openLines(src);let l=LIVE.get(src);if(!l){l=openLines(src);LIVE.set(src,l);}return l;};
  function setHtml(el,html){if(FAST&&el.__h===html)return;el.innerHTML=html;el.__h=html;}
  function setText(el,t){if(!FAST||el.textContent!==t)el.textContent=t;}
  const laterJobs=new Map();let laterQ=false;
  function afterFrame(name,fn){
    laterJobs.set(name,fn);if(laterQ)return;laterQ=true;
    let ran=false;
    const go=()=>{if(ran)return;ran=true;laterQ=false;const l=[...laterJobs.values()];laterJobs.clear();for(const f of l)try{f();}catch(e){/* a cosmetic fit: the next paint tries again */}};
    requestAnimationFrame(()=>{const c=new MessageChannel();c.port1.onmessage=()=>{c.port1.close();go();};c.port2.postMessage(0);});
    setTimeout(go,400);                                        /* a hidden tab draws no frame */
  }
  /* speed-1222 (SCOUT_FAST_PAGES): data that lands by itself (book counts, market edge, saved preferences, the slip's own saves)
     asks for ONE repaint after the next frame instead of painting the whole board each (one open painted it 11 times, a timed
     refresh 4). A member's own action and the board read itself still paint at once, and any such paint retires the queued one. */
  function paintBoardSoon(){if(!FAST){paintBoard();return;}afterFrame('board',()=>paintBoard());}
  const slipKeys=()=>T.legs.map(l=>l.sport+'|'+l.key+'|'+l.book).join('\n');
  let boardShown={rows:0,slip:null};
  // v3 prints the stake beside the hub's cells. A new stake or offer revision always means a new row.
  function boardPart(html,r){
    return {html,sig:FAST?html+(r?'\u0000'+r.scout.units+'|'+r.offer.revision:''):''};
  }
  /* speed-1222 (SCOUT_FAST_PAGES): the row's "UD · 3m" is the only text of a row that changes with the clock alone, so every minute
     no row matched its last signature and a refresh rebuilt all 40 cards, also when the server answered "unchanged". The age is now
     left out of the signature (AGE_CUT stands in for it there) and a kept row's age text is updated in place, the same characters a
     rebuild would print. A row whose line cell is not the expected shape is rebuilt, as before. */
  const AGE_CUT='\u0001';let ageCut=null;
  const ageWord=r=>age(r.offer.seen_at).replace(' ago','').replace('Just now','now').replace('Time unavailable','—');
  const rowAge=r=>{const a=ageWord(r);if(ageCut){ageCut.push(a);return AGE_CUT;}return esc(a);};
  function rowPart(r,html){
    if(!FAST)return boardPart(html(),r);
    ageCut=[];let cut,ages;
    try{cut=html();}finally{ages=ageCut;ageCut=null;}
    let i=0;const p=boardPart(cut.split(AGE_CUT).map((x,j)=>j?esc(ages[i++])+x:x).join(''),r);
    p.sig=cut+(r?'\u0000'+r.scout.units+'|'+r.offer.revision:'');p.ages=ages;
    return p;
  }
  /* the kept row's own "BOOK · age" text (the line cell's first small; v3 keeps it as the accessible copy), or the end of the phone card's
     "3 books · 5m". false = not that shape */
  function tickAge(nodes,was,now){
    if(was.length!==1||now.length!==1||nodes.length!==1)return false;
    if(nodes[0].classList?.contains('pg-card')){
      const t=nodes[0].querySelector('.pc-books>strong')?.firstChild;
      if(!t||t.nodeType!==3||!t.nodeValue.endsWith(was[0]))return false;
      t.nodeValue=t.nodeValue.slice(0,-was[0].length)+now[0];
      return true;
    }
    const t=nodes[0].querySelector?.('td.h-c-line>small')?.firstChild,a=' · '+was[0];
    if(!t||t.nodeType!==3||t.nodeValue.split(a).length!==2)return false;
    t.nodeValue=t.nodeValue.replace(a,' · '+now[0]);
    return true;
  }
  /* smooth-1231: what the board's css needs to know about the page is said on the element itself, where it changes. A :has() on the
     hub, the board or the table made the browser style the whole page again on every tap in an open card. */
  function rowFlags(box){
    const t=$('hub-table'),ask=box.querySelector('td.h-c-add .h-ask-btn')?'row':box.querySelector('.h-ask-btn')?'card':null,cards=!!box.querySelector(':scope>.pg-card');
    if(ask)t.dataset.ask=ask;else delete t.dataset.ask;
    t.toggleAttribute('data-cards',cards);box.toggleAttribute('data-cards',cards);
  }
  /* parts: [{html, sig}] in order, each one or more <tr>; the same sig keeps the same nodes (with the v3 look already on them) */
  function putRows(box,parts){
    if(!FAST){box.innerHTML=parts.map(p=>p.html).join('');return;}
    // A sport switch is one atomic board replacement. Only reconcile within
    // a sport, where keeping an unchanged prop connected protects a press.
    const switching=box.__sport!==H.sport,had=new Map();
    const changed=n=>n.parentNode!==box||n.__changed||
      (n.hasAttribute('data-prop')&&n.querySelector('.h-player')?.dataset.id!==n.dataset.record);
    if(!switching)for(const p of box.__parts||[]){
      if(p.nodes.some(changed))continue;
      const l=had.get(p.sig);if(l)l.push(p);else had.set(p.sig,[p]);
    }
    const next=[],fresh=[],aged=[];
    for(const p of parts){let old=had.get(p.sig)?.shift();
      if(old&&p.ages&&String(p.ages)!==String(old.ages||'')){if(old.ages&&tickAge(old.nodes,old.ages,p.ages))aged.push(old.nodes[0]);else old=null;}
      const q={sig:p.sig,nodes:old?old.nodes:[],ages:p.ages};if(!old)fresh.push([q,p.html]);next.push(q);}
    if(fresh.length){                                          /* one parse for every new row; a marker row ends each part */
      const t=document.createElement('template');t.innerHTML='<table><tbody>'+fresh.map(([,h])=>h+'<tr data-cut></tr>').join('')+'</tbody></table>';
      let i=0;for(const tr of [...t.content.firstChild.tBodies[0].rows]){if(tr.hasAttribute('data-cut'))i++;else fresh[i][0].nodes.push(tr);}
    }
    const view=box.__holdInventory?JSON.stringify(filters()):null,previousView=box.__inventoryView;
    box.__inventoryView=view;
    if(switching){
      box.replaceChildren(...next.flatMap(q=>q.nodes));
      box.__parts=next;
      box.__sport=H.sport;
      return;
    }
    // A full page keeps the same count when another player fills a vacated row.
    const moved=view&&view===previousView&&(next.length!==box.__parts?.length||
      next.some((q,i)=>q.nodes[0]?.dataset.record!==box.__parts[i].nodes[0]?.dataset.record));
    const restore=moved?box.__holdInventory():null;
    const keep=new Set(next.flatMap(q=>q.nodes));
    /* a card whose figures changed keeps its loaded photo: drawn anew it shows the initials again until the picture is put back */
    const faces=new Map();
    for(const n of box.querySelectorAll(':scope>tr.pg-card'))if(!keep.has(n)&&n.dataset.faceId){const f=n.querySelector('.u-face.v3f-on');if(f)faces.set(n.dataset.record,[n.dataset.faceId,f]);}
    if(faces.size)for(const [q] of fresh)for(const n of q.nodes){const had=faces.get(n.dataset.record),f=had&&had[0]===n.dataset.faceId&&n.querySelector('.u-face');if(f){f.replaceWith(had[1]);faces.delete(n.dataset.record);}}
    for(const n of [...box.childNodes])if(!keep.has(n))n.remove();
    let at=box.firstChild;
    for(const q of next)for(const n of q.nodes){if(n===at)at=at.nextSibling;else box.insertBefore(n,at);}
    box.__parts=next;
    if(restore)restore();
    if(aged.length)document.dispatchEvent(new CustomEvent('scout-row-age',{detail:{rows:aged}}));   /* v3 prints its own copy of that text */
  }
  const num = n => typeof n === 'number' && Number.isFinite(n);
  const filters = () => ({minGrade:H.minGrade,sport:H.sport,book:H.book,q:H.q,side:H.side,sort:H.sort,sortDir:H.sortDir,stat:H.stat,league:H.league,game:H.game,onlyDiff:H.onlyDiff,watched:H.watched,freshOnly:H.freshOnly,soonOnly:H.soonOnly,movedOnly:H.movedOnly});
  const filterKeys = ['minGrade','sport','book','q','side','sort','sortDir','stat','league','game','onlyDiff','watched','freshOnly','soonOnly','movedOnly'];
  const gradeOrder = ['B-','B','B+','A-','A','A+'];
  /* Codex decision 4 (2026-12-03): a letter counts only on a side the app offers - a row whose Grader side is not offered (or whose
     offered side the model does not favour, os-3 scout.offer_fact) has no pick, so Minimum grade never lists it as one */
  const pickOn=r=>!(r.scout.offer_fact&&r.scout.offer_fact.actionable===false)&&!((r.scout.side==='over'||r.scout.side==='under')&&r.offer[r.scout.side]&&r.offer[r.scout.side].offered===false);
  /* qol-1223: the C letters can be asked for too (workspace_alerts.match reads the same list); gradeOrder stays the board's own cut */
  const gradeAll = ['C-','C','C+',...gradeOrder];
  const gradeMatches = (r,minimum) => !minimum||minimum==='all'||(gradeAll.includes(minimum)&&!r.scout.hold&&pickOn(r)&&gradeAll.indexOf(r.scout.grade)>=gradeAll.indexOf(minimum));
  // Verified same-game PP combinations belong in the fixture filter. Keep
  // the original identity for slips, receipts and the first-page ordering.
  const gameKey = r => r.sport+'|'+(r.board_game && (r.inventory_only || r.sport==='soccer' && r.view_only) && r.slip_ok===false && !firstOf(r.sport) ? r.board_game : r.event.id);
  const statKey = r => r.sport+'|'+r.market.stat;
  /* soccer-epl (owner 2026-11-20 "add EPL league for soccer"): League filter for soccer / tennis boards, keyed by the competition code
     (sport|eng.1), labelled by the server's competition_label. Premier League first, then the other leagues by name. */
  const leagueKey = r => r.sport+'|'+(r.event.competition||'');
  const leagueName = r => r.event.competition_label||r.event.competition||'';
  const LEAGUE_FIRST = ['soccer|eng.1'];
  const isOpen = () => !$('u-hub').hidden;
  const focusAfter = container => {
    const el=document.activeElement;
    if(container?.contains(el)&&el.id&&!el.dataset.hub)return ()=>{const now=document.getElementById(el.id);if(now&&now!==document.activeElement)now.focus({preventScroll:true});};
    if(!container?.contains(el)||!el.dataset.hub)return ()=>{};
    const tag=el.tagName.toLowerCase(),action=el.dataset.hub,id=el.dataset.id,prop=el.closest('tr[data-prop]')?.dataset.prop;
    // Match the focused control, not its non-focusable row with the same action and ID.
    // A grouped prop can choose a different offer as data arrives. Keep keyboard focus on that prop,
    // even when the old offer ID no longer owns its main row.
    /* a message's own button ("Try again") is found again in that message, not the toolbar's button of the same action before it */
    const box=el.closest('#hub-empty,#hub-sources,#hub-games-body');
    return ()=>{const same=`${tag}[data-hub="${CSS.escape(action)}"]${id==null?'':`[data-id="${CSS.escape(id)}"]`}`,exact=box?.querySelector(same)||container.querySelector(same);
      const fallback=prop?container.querySelector(`tr[data-prop="${CSS.escape(prop)}"] .h-player`):null;
      (exact||fallback)?.focus({preventScroll:true});};
  };
  const plural = (n,w) => `${n.toLocaleString()} ${w}${n===1?'':'s'}`;
  const compOf = r => {const c=String(r.event.competition_label||r.event.competition||'').trim();return c&&c.toLowerCase()!==String(SPORTS[r.sport]||r.sport).toLowerCase()&&c.toLowerCase()!==String(r.sport).toLowerCase()?c:'';};   /* qa-boards-1210 (boards-10): never the raw key 'dota' */
  const eventTag = r => esc(SPORTS[r.sport]||r.sport)+(compOf(r)?' · '+esc(compOf(r)):'');
  const age = at => { const m = Math.max(0,Math.floor((C.serverNow()-Date.parse(at))/60000)); return Number.isFinite(m) ? m < 1 ? 'Just now' : m < 60 ? m+'m ago' : Math.floor(m/60)+'h ago' : 'Time unavailable'; };
  /* differ-1224: each app counts with its one ordinary line. A goblin, demon or alternate is another product, and an app that lists a ladder
     of lines for one prop (Polymarket does for most NBA props) disagrees with nobody. */
  const ownLines = rows => {
    const by = new Map();
    for (const x of rows) if (!/^(?:goblin|demon|alternate|alt)$/.test(x.market.line_type || '') && x.offer.line != null) {
      const a = by.get(x.offer.platform); by.set(x.offer.platform, a === undefined || a === x.offer.line ? x.offer.line : null);
    }
    return by;
  };
  const different = r => { const by = ownLines(visibleSiblings(r)), at = by.get(r.offer.platform);
    return at != null && at === r.offer.line && [...by.values()].some(l => l != null && l !== at); };
  // An earlier fixture can expire while a newer one in the same feed is current.
  // Wake only for visible publications, never issue a book request from a client.
  let nextPriceExpiry=Infinity,nextGameExpiry=Infinity,nextMarketExpiry=Infinity,expiryTimer=0,retiringGames=false,cardWarmObserver;
  function armExpiry(){
    clearTimeout(expiryTimer);expiryTimer=0;
    if(!$('u-hub')?.isConnected){nextPriceExpiry=nextGameExpiry=nextMarketExpiry=Infinity;return;}
    const delay=Math.min(Math.max(100,nextPriceExpiry-C.serverNow()+2),nextMarketExpiry-Date.now());
    if(!document.hidden&&Number.isFinite(delay))
      expiryTimer=setTimeout(expirePrices,Math.max(1,Math.min(2147483600,delay)));
  }
  function noteDeadline(until,clock){
    // The same repaint timer observes both the shared server clock and
    // elapsed time from a comparison's own receipt, whichever expires first.
    const local=clock?clock.at+(until-clock.served):Infinity;
    if(!Number.isFinite(until)||until<=C.serverNow()||until>=nextPriceExpiry&&local>=nextMarketExpiry)return;
    nextPriceExpiry=Math.min(nextPriceExpiry,until);
    nextMarketExpiry=Math.min(nextMarketExpiry,local);
    armExpiry();
  }
  // A contract belongs to its exchange even on All, on a player card,
  // and after a saved filter falls back to another tab.
  const contractLife=id=>id==='novig'?300000:id==='polymarket'||id==='kalshi'||id==='polymarket_us'?900000:0;
  function contractEnd(r,seen,life){
    const o=r.offer,age=o.age_s===undefined?0:o.age_s;
    if(!Number.isFinite(age)||age<0)return 0;
    let end=seen+life-age*1000;
    for(const part of [o,r.market,r.event,r.state,o.over?.offered&&o.over,o.under?.offered&&o.under]){
      if(part?.expires_at!=null)end=Math.min(end,Date.parse(part.expires_at));
    }
    return end;
  }
  function priorAsk(r){
    const o=r.offer;
    return contractLife(o.platform)>300000 && C.serverNow()>=Date.parse(o.seen_at)+300000-(o.age_s||0)*1000;
  }
  function expiredOffer(r){
    if(r?.scout?.alternate_until!=null||r?.scout?.exchange_until!=null||r?.scout?.donor_until!=null)C.formExpiry(r);
    const o=r?.offer;
    if(!o)return false;
    // A ladder may carry only the inventory deadline. Expire the row,
    // the open card and its alternate list on the same server clock.
    const timed=r.price_ladder_only||r.inventory_only, life=contractLife(o.platform);
    if(!life&&!timed&&!o.expires_at&&o.platform!=='dabble')return false;
    let inventory=Infinity;
    if(timed){
      if(!Number.isFinite(r.inventory_until)){
        if(r.inventory_only||r.inventory_until!=null||!o.expires_at)return true;
      }else inventory=r.inventory_until*1000;
    }
    const seen=Date.parse(o.seen_at),end=Math.min(inventory,life?contractEnd(r,seen,life):Infinity,
      o.expires_at==null?Infinity:Date.parse(o.expires_at),
      o.platform==='dabble'?seen+900000:Infinity,Date.parse(r.event?.start_utc),Date.parse(r.event?.lock_utc||r.event?.start_utc));
    const now=C.serverNow();
    if(!Number.isFinite(end)||!Number.isFinite(seen)||now>=end)return true;
    // HTTP Date is in whole seconds. A newly captured quote can arrive
    // milliseconds ahead of that clock. Keep it hidden until observed,
    // then repaint locally instead of waiting for the next board poll.
    if(seen>now){
      if(seen<end&&seen-now<1000)noteDeadline(seen);
      return true;
    }
    if(life>300000)noteDeadline(seen+300000-(o.age_s||0)*1000);
    noteDeadline(end);return false;
  }
  const retiredContract=r=>!!contractLife(r?.offer?.platform)&&expiredOffer(r);
  function visibleSiblings(r){
    // The underlying prop map lasts until a new board arrives. Drop expired
    // contracts from the switcher and Lines now, without changing the map.
    const rows=C.siblings(r);
    const first=rows.findIndex(retiredContract);
    return first<0?rows:rows.filter((q,i)=>i<first||i>first&&!retiredContract(q));
  }
  function expirePrices(){
    const t=C.serverNow();
    if(document.hidden||!$('u-hub')?.isConnected||t<nextPriceExpiry&&Date.now()<nextMarketExpiry){armExpiry();return;}
    nextPriceExpiry=nextMarketExpiry=Infinity;clearTimeout(expiryTimer);expiryTimer=0;
    retiringGames=t>=nextGameExpiry;
    if(retiringGames)nextGameExpiry=Infinity;
    try{redrawExpired(t);}
    finally{
      // A clock-only repaint is not a request to prefetch a new set of cards.
      if(retiringGames)cardWarmObserver?.takeRecords();
      retiringGames=false;
    }
  }
  function redrawExpired(t){
    if(MX)expireMarketPrices();
    const detail=H.detail&&rec(H.detail);
    if(detail&&(C.started(detail)||expiredOffer(detail))){closeCard();C.say('This line has expired. The board has been updated.');}
    H.extraRecs=H.extraRecs.filter(r=>!expiredOffer(r));
    let reread=false;
    for(const [s,f] of Object.entries(H.bookFeeds?.dabble||{})){
      if(!f.expires_at)continue;
      const until=Date.parse(f.expires_at);
      if(until>t){noteDeadline(until);continue;}
      if(H.bookFresh?.delete('dabble|'+s))reread=true;
    }
    if(H.section==='board'){paintBoard();expireRows();}
    if(H.section==='books')paintBookStrip();
    if(cardOpen())paintDetail();
    if(H.section==='studio'&&H.studioTab==='build'&&$('hub-build-q')?.value)aroundHits($('hub-build-q').value);
    if(document.querySelector('#u-hub .u-leg-pick .u-pays, #u-hub .u-leg[data-stake-until]'))refreshSlip();
    if(H.section==='studio'&&($('hub-generated')?.querySelector('.u-pays')||
       H.studioTab==='build'&&H.batch?.slips?.length&&batchReads()!==H.batchReads))paintBatch();
    if(reread&&['board','books'].includes(H.section))loadBookLines(true);
  }
  function resumeExpiries(){
    if(!document.hidden&&(nextPriceExpiry<=C.serverNow()||nextMarketExpiry<=Date.now()))expirePrices();
    else armExpiry();
  }
  document.addEventListener('visibilitychange',resumeExpiries);
  const unavailableReason = r => {
    if(expiredOffer(r))return 'Price expired';
    const b=R.boards?.[r.sport];
    if(!b)return 'Source unavailable';
    const feed=(b.first||b).feeds?.[r.offer.platform];
    if(b.error) return 'Refresh failed';
    if(b.refreshFailed){
      const age=C.serverNow()-Date.parse(r.offer.seen_at||feed?.at);
      if(Date.now()-(b.first?.landed||b.at)>=240000||!Number.isFinite(age)||age<0||age>=300000)return 'Refresh failed';
    }
    if(r.inventory_only)return Number.isFinite(r.inventory_until) && C.serverNow()<r.inventory_until*1000 ? null : 'Source needs a refresh';
    if(feed && feed.state!=='ok') return 'Source '+(feed.state||'unavailable');
    // A current offer can have verified results without a released grade.
    // Only this specific hold is visible. Expiry and all source holds win.
    if(r.sport==='cs2'&&r.cs2_research_only===true&&r.offer.platform==='underdog'&&feed?.state==='ok'&&
       r.state.kind==='held'&&r.scout?.hold?.code==='cs2_history'&&r.offer.expires_at&&
       r.view_only===true&&r.slip_ok===false&&!r.scout.side&&!r.scout.grade&&!r.scout.units)return null;
    /* CS2 marks a line whose Grader side the app dropped as held ("Unavailable - side not offered") and the board left it off. It is
       shown as a Not offered row instead (owner 2026-11-12), like NBA / NFL: Grader's side and chance, no letter, stake, edge or add */
    if(r.state.kind==='held'&&/side not offered/i.test(r.state.reason||'')&&typeof notOffered==='function'&&notOffered(r)) return null;
    if(!['fresh','ok','ready','live'].includes(r.state.kind)) return r.state.kind;
    return null;
  };
  function matches(r, f=H, legacySearch=false) {
    return (f.sport==='all'||r.sport===f.sport) && (f.book==='all'||r.offer.platform===f.book)
      && (!f.stat||f.stat==='all'||statKey(r)===f.stat) && (!f.league||f.league==='all'||leagueKey(r)===f.league) && (!f.game||f.game==='all'||gameKey(r)===f.game)
      && (isExchange(f.book)?H.research.exchange.matches(r,f.side):f.side==='all'||sideMatches(r,f.side)) && (!f.onlyDiff||different(r))
      && gradeMatches(r,f.minGrade)
      && (!f.watched||starred(r))
      && (!f.freshOnly||!unavailableReason(r))
      && (!f.movedOnly||r.offer.moved_from!=null)
      && (!f.soonOnly||(Date.parse(r.event.start_utc)>Date.now()&&Date.parse(r.event.start_utc)-Date.now()<=3600000))
      && (!f.q||!foldQ(f.q)||(legacySearch?searchText(r).includes(foldQ(f.q)):
        f.exactPlayer?searchPlayer(r)===f.exactPlayer:searchLine(r,foldQ(f.q))))
      && (typeof f.ask!=='function'||f.ask(r));                                     /* genieall: the names and stats of a typed request */
  }
  /* N6 (site audit 2026-11-06): Side reads Grader's lean; a line with no lean (most NBA / NFL rows) is listed under each side its book
     offers, so "Under" never empties a board that has Under lines. Minimum grade applies only where the tab has letters to rank: on a
     tab with no graded line the control is hidden and the board ignores it (a saved alert keeps its own minimum). */
  const sideMatches=(r,sd)=>r.scout.side?r.scout.side===sd:!!r.offer[sd]?.offered;
  const graded=r=>gradeOrder.includes(r.scout.grade)&&!r.scout.hold&&pickOn(r);
  const gradeFilterOn=(sport=H.sport)=>sport==='all'?H.graded.size>0:H.graded.has(sport);
  /* the board's filters for one sport tab: the tab a member opens starts on All markets and all games (as the sport action does) */
  const boardFilter=(sport=H.sport)=>({...filters(),sport,exactPlayer:exactPlayerSearch(H.q),...(sport===H.sport?{}:{stat:'all',league:'all',game:'all'}),minGrade:gradeFilterOn(sport)?H.minGrade:'all',ask:askTest(sport)});
  /* N11: search reads the name, team, game and market, plus the exact other spellings the server sends for the row's two teams
     (the book's own name and maintained team aliases: player.aka). Plain substring of those exact strings, nothing fuzzy. */
  /* QOL 2026-11-07: case, accents and extra spaces never hide a row ("jokic" finds Jokić, " vargo  " finds vargo). The same exact
     strings, only folded (fold is defined once near the top of mount); one folded copy per record (records are replaced on every board read) */
  const SEARCH_TEXT=new WeakMap();
  const searchText=r=>{let t=SEARCH_TEXT.get(r);if(t==null){t=fold([r.player.name,r.player.team,r.event.label,r.market.stat_label,globalThis.scoutNames?.statName?.(r),r.event.competition_label,...(Array.isArray(r.player.aka)?r.player.aka:[]),r.sport==='cs2'&&r.market.stat==='hs'?'HS head shots':''].join(' '));SEARCH_TEXT.set(r,t);}return t;};
  const supplemental=(id,sports)=>H.research?.exchange?.rows?.(id,sports)||[];
  /* Board and market finder. Combine fields on one actual offer. Never borrow a
     player's name from one line and its market, opponent or period from another. */
  const searchFold=s=>plainWords(s).replace(/[łøđðßæœ]/g,x=>({ł:'l',ø:'o',đ:'d',ð:'d',ß:'ss',æ:'ae',œ:'oe'})[x]);
  const CLUB_SEARCH=new Map();
  for(const [sport,teams] of Object.entries(TEAMS))for(const entry of teams.split('|')){
    const [name,codes='',...aliases]=entry.split(':'), hints=searchFold(entry);
    for(const k of [name,...aliases,...codes.toLowerCase().split(',')])CLUB_SEARCH.set(sport+'|'+k,hints);
  }
  const SEARCH_NAMES=new WeakMap();
  const PLAYER_NAMES=new WeakMap();
  function searchPlayer(r){
    if(!PLAYER_NAMES.has(r))PLAYER_NAMES.set(r,searchFold(r.player.name));
    return PLAYER_NAMES.get(r);
  }
  // A full player name wins over a surname plus the opponent's name.
  // Keep namesakes and all matching offers. Market and team queries still
  // use the normal parser. Cache a decision only for this board paint.
  function exactPlayerSearch(text){
    if(!text)return '';
    const q=lineQuery(foldQ(text));
    if(LIVE&&LIVE.has(q))return LIVE.get(q);
    const phrase=searchFold(text);
    const exact=phrase.includes(' ')&&liveOf(boardSource()).some(r=>searchPlayer(r)===phrase)?phrase:'';
    if(LIVE)LIVE.set(q,exact);
    return exact;
  }
  function searchNames(r){
    let names=SEARCH_NAMES.get(r);
    if(names===undefined){
      const p=r.player, raw=searchPlayer(r), parts=raw.split(' ');
      const team=t=>t&&CLUB_SEARCH.get(r.sport+'|'+String(t).toLowerCase())||t;
      names=searchFold([raw,parts.length>1?parts[0][0]+' '+parts.slice(1).join(' '):'',
        team(p.team),team(p.team_abbr),p.opponent,r.event.label,r.event.competition_label,
        ...(Array.isArray(p.aka)?p.aka:[])].join(' '));
      SEARCH_NAMES.set(r,names);
    }
    return names;
  }
  // Both spellings use the same market vocabulary. Identity stays sport|stat.
  // Exact phrases seen on the board. Recognize attempts before makes and keep
  // the two separate. "Plus" joins stats here, never NHL's Plus/Minus.
  const synonym=s=>s.replace(/\bhead shots?\b/g,'headshots').replace(/\bshots? on target\b/g,'shots sot')
    .replace(/\bshots? on goal\b/g,'shots sog')
    .replace(/\b(?:plus|and) (?=(?:pts?|points?|rebs?|rebounds?|asts?|assists?|blks?|blocks?|stls?|steals?|goals?|kills?|rush(?:ing)?|rec|receiving)\b)/g,'')
    .replace(/\b(double|triple) double\b/g,'$1double')
    .replace(/\b(?:3|three) ?(?:pts?|pointers?|points?) (?:att|attempts?|attempted)\b/g,'3pta')
    .replace(/\b(?:2|two) ?(?:pts?|pointers?|points?) (?:att|attempts?|attempted)\b/g,'2pta')
    .replace(/\b(?:3|three) ?(?:pts?|pointers?|points?)(?: made)?\b/g,'threes')
    .replace(/\b(?:2|two) ?(?:pts?|pointers?|points?)(?: made)?\b/g,'2ptm')
    .replace(/\bfield goals?\b/g,'fg').replace(/\bfree throws?\b/g,'ft')
    .replace(/\b(?:ints?|interceptions?) thrown\b/g,'pass interceptions')
    .replace(/\b(?:qb|quarterback) (?:ints?|interceptions?)\b/g,'pass interceptions')
    .replace(/\brec (?=(?:y(?:ar)?ds|tds?|targets?)\b)/g,'receiving ')
    .replace(/\bfantasy (?:scores?|points?|pts)\b/g,'fantasy')
    .replace(/\b(?:blocked shots|blocks)\b/g,'blocks');
  const STAT_QUERY={...STAT_WORD,...STAT_SET,'3pts':'threes',recs:'receptions',sog:'sog',sot:'sot',
    attempted:'attempts',fgm:'fg made',fga:'fg attempts',ftm:'ft made',fta:'ft attempts',
    '3pa':'3pta','2pa':'2pta','2pm':'2ptm',int:'interceptions',ints:'interceptions',interception:'interceptions'};
  const EXACT_SEARCH=new Set(['3pta','2pta','2ptm','threes','doubledouble','tripledouble','sog','sot']);
  const statToken=t=>Object.hasOwn(STAT_QUERY,t)&&STAT_QUERY[t]||t;
  const marketTerms=text=>synonym(searchFold(text)).split(' ').map(statToken).join(' ');
  const BOX_STATS=new Set(['points','assists','rebounds','steals','blocks','goals','pass','rush','receiving']);
  const SEARCH_MARKETS=new Map();
  function searchMarket(code,label){
    const k=code+'|'+label;
    let value=SEARCH_MARKETS.get(k);
    if(!value){
      // Provider-specific opaque IDs carry no identity outside their book.
      const id=/^(?:(?:pp|ud)_[a-z0-9_]*[0-9a-f]{12}|h\d+_)/.test(code)?'':String(code||'').replace(/^(?:pp|ud)_/,'');
      const names=marketTerms(label)+' '+marketTerms(id);
      value={names,box:[...BOX_STATS].filter(x=>within(names,x))};
      if(SEARCH_MARKETS.size>=512)SEARCH_MARKETS.clear();
      SEARCH_MARKETS.set(k,value);
    }
    return value;
  }
  // A provider qualifies this search only. It never changes the selected app,
  // loads another feed, or supplies a missing price. Short codes are the ones
  // printed in the app. HS, PA, QB and similar terms remain stats or roles.
  const SEARCH_BOOKS=new Map([['pp','prizepicks'],['ud','underdog'],['dk','draftkings'],['fd','fanduel'],
    ...'prizepicks underdog draftkings fanduel bovada betrivers betmgm fliff betr sleeper dabble thunderpick hardrockbet caesars splash epick hotstreak novig kalshi polymarket'.split(' ').map(id=>[id,id]),
    ['unibet','unibet_au'],['pointsbet','pointsbet_au']]);
  let lastQuery;
  const searchBox=terms=>new Set(terms.flatMap(o=>o.stats).filter(w=>BOX_STATS.has(w)));
  function lineQuery(text){
    if(lastQuery?.text===text)return lastQuery;
    const t=genieSportWords(fold(text)).replace(/\bfull[ -]match\b/g,'full game').replace(/\b([hqp])([1-4])\b/g,'$2$1').replace(/\b([1-4])([hqp])\b/g,(_,n,k)=>['','first','second','third','fourth'][n]+' '+({h:'half',q:'quarter',p:'period'})[k]);
    // Some book labels repeat the card's period, e.g. "1Q Receptions · 1st quarter".
    const period=geniePeriodOf(t), rest=t.replace(GENIE_PERIOD,' '), repeat=period&&geniePeriodOf(rest);
    const raw=synonym(searchFold(repeat===period&&period?rest.replace(GENIE_PERIOD,' '):rest)).split(' ').filter(Boolean);
    const sports=raw.filter(w=>Object.hasOwn(SPORTS,w)), words=raw.filter(w=>!sports.includes(w));
    const q={text,period:repeat&&repeat!==period?'unsupported':period,...searchParts(sports,words),results:new WeakMap()};
    // Keep single-token searches and initials (DK Metcalf), and the LoL
    // team tag DK. A full book name also works with a player alone.
    const key=SEARCH_BOOKS.has(words[0])?words[0]:words.at(-1);
    const book=words.length>1&&SEARCH_BOOKS.get(key);
    if(book){
      const other=key===words[0]?words.slice(1):words.slice(0,-1);
      const head=other[0],stat=statToken(head);
      const market=BOX_STATS.has(stat)||EXACT_SEARCH.has(stat)||Object.hasOwn(STAT_QUERY,head)||
        /^(fantasy|kills|deaths|headshots|yards|touchdowns|shots|targets|saves|turnovers|aces|receptions|interceptions|tackles)$/.test(head);
      if(key!=='dk'||market&&!sports.includes('lol')){
        const phrase=key.length===2&&!market?(key===words[0]?words.slice(0,2):words.slice(-2)).join(' '):'';
        q.provider={book,phrase,...searchParts(sports,other)};
      }
    }
    return lastQuery=q;
  }
  function searchParts(sports,words){
    const terms=words.map(w=>({word:w,stats:statToken(w).split(' ')}));
    const box=searchBox(terms);
    // In "Amon-Ra St. Brown" the second token is part of the name, not the
    // rebounds + assists market. Only the player's own name can resolve it.
    // NHL's Brayden Point also has lines for stats other than points.
    const i=words.findIndex((w,i)=>i>0&&(w==='ra'||w==='pa'||w==='pr'||w==='point'));
    let namePart;
    if(i>0){
      const other=terms.filter((_,k)=>k!==i),otherBox=searchBox(other);
      namePart={pair:words[i-1]+' '+words[i],terms:other,box:otherBox,
        prefix:i===words.length-1&&words[i].length<=2&&!otherBox.size?words.join(' '):''};
    }
    // Preserve a saved multi-word player search while the last word is still
    // being typed. Restrict the prefix to the player's own name, never a mix
    // of short tokens from the opponent, market and event.
    const playerPrefix=words.length>1&&words.at(-1).length<=2&&!box.size?words.join(' '):'';
    return {sports,terms,box,playerPrefix,namePart};
  }
  function searchFits(q,sport,market,who){
    if(q.sports.length&&!q.sports.every(s=>sport===s))return false;
    let filter=q;
    if(typeof who!=='string'&&(q.playerPrefix||q.namePart)){
      const name=searchFold(who.player?.name);
      if(q.playerPrefix&&name.startsWith(q.playerPrefix))return true;
      if(q.namePart){
        // Preserve PA, PR and RA as stat searches where those combinations exist.
        if(q.namePart.prefix&&!['nba','cbb','wnba'].includes(sport)&&name.startsWith(q.namePart.prefix))return true;
        if(within(name,q.namePart.pair))filter=q.namePart;
      }
    }
    const {names,box}=market;
    if(filter.box.size&&box.some(w=>!filter.box.has(w)))return false;
    return filter.terms.every(({word,stats})=>{
      if(stats.every(w=>within(names,w)||(sport==='soccer'&&w==='sog'&&within(names,'sot'))))return true;
      if(stats.length>1||BOX_STATS.has(stats[0])||EXACT_SEARCH.has(stats[0]))return false;
      if(word.length>2&&!Object.hasOwn(STAT_QUERY,word)&&names.includes(word))return true;
      if(typeof who!=='string')who=searchNames(who);
      return word.length<=2?within(who,word)||who.startsWith(word):who.includes(word);
    });
  }
  function searchLine(r,text){
    const q=lineQuery(text);
    let hit=q.results.get(r);
    if(hit===undefined){
      // An explicit multi-word identity such as UD Las Palmas is still a team.
      const named=q.provider?.phrase&&within(searchNames(r),q.provider.phrase);
      const filter=named?q:q.provider||q;
      hit=(!filter.book||filter.book===r.offer?.platform)&&
        !!(q.period||q.sports.length||q.terms.length)&&geniePeriodMatches(r,q.period)&&
        searchFits(filter,r.sport,searchMarket(r.market.stat,r.market.stat_label),r);
      q.results.set(r,hit);
    }
    return hit;
  }
  function searchDirectory(x,text,bookNames){
    const q=lineQuery(text);
    if(q.period?(!x.period||!geniePeriodMatches({market:x},q.period)):(!q.terms.length&&!q.sports.length))return false;
    if(q.provider){
      if(!(x.ids.has?.(q.provider.book)??x.ids.includes(q.provider.book)))return false;
      return [...x.labels].some(label=>searchFits(q.provider,x.sport,searchMarket(x.stat,label),searchFold(x.short)));
    }
    const who=searchFold([x.short,...x.apps,...x.ids,...bookNames].join(' '));
    if([...x.labels].some(label=>searchFits(q,x.sport,searchMarket(x.stat,label),who)))return true;
    return !q.period&&q.terms.length===1&&!q.box.size&&!q.sports.length&&!EXACT_SEARCH.has(q.terms[0].stats[0])?null:false;
  }
  const additionalCount=(id,sports)=>H.research?.exchange?.count?.(id,sports)||0;
  const isMore=r=>r.extra?.more===true&&r.sport===H.sport;   /* a prop only sportsbooks list (loadMore) */
  // NBA and NFL books can send the same offer through the comparison
  // panel and the book's detail page. One current offer, one row. Never
  // infer equivalence by a name, line value, or close start time.
  function bookRowsOnce(main,comparisons){
    if(!main.length||!comparisons.length)return main.concat(comparisons);
    const source=new Map();
    for(const r of comparisons)if(r.comparison_only)source.set(r.offer.offer_id,r);
    if(!source.size)return main.concat(comparisons);
    const taken=new Set(),out=[];
    for(const r of main){
      const ref=r.extra?.comparison_ref,c=source.get(ref);
      if(!c||c.sport!==r.sport||c.offer.platform!==r.offer.platform||r.event?.id!==c.event?.id||
         r.player?.id!==c.player?.id||r.market?.stat!==c.market?.stat||r.market?.period!==c.market?.period||
         r.offer.line!==c.offer.line){out.push(r);continue;}
      if(taken.has(c))continue;
      taken.add(c);
      const newer=Date.parse(c.offer.seen_at)>Date.parse(r.extra.comparison_seen||r.offer.seen_at);
      // Keep the original row, including its own history, price and action
      // rights. Never copy a grade or slip permission into a comparison.
      const preferQuote=newer||unavailableReason(r)||C.started(r)||
        (playerAlternate(r)&&!playerAlternate(c)&&!includeAlternates());
      out.push(preferQuote?c:r);
    }
    return out.concat(comparisons.filter(r=>!taken.has(r)));
  }
  const boardSource=()=>isExtra(H.book)?bookRowsOnce(H.extraRecs,supplemental(H.book,allowed())):
    isExchange(H.book)?supplemental(H.book,allowed()):H.shown?H.shown:   /* board-instant-1222: the first page stands in until the board is here */
    H.book==='all'&&H.extraRecs.some(isMore)?H.records.concat(H.extraRecs.filter(isMore)):H.records;
  // The board is a view. Retain all exact quotes in boardSource, the card
  // index and each group's full ladder, including alternate-only players.
  let classicAltScope='';
  const altScope=()=>H.sport+'|'+H.book;
  const includeAlternates=()=>H.research?.includeAlternates?.()??(classicAltScope===altScope());
  function rows() {
    // owner rules (no unsure labels; transient failures hide the line): a row whose source is stale, failed or held is left off, never labelled
    // games stay together: start time, then the game, then the player (a game header row opens each run)
    // never sort by an empty column: with no edge on any shown line, Edge sorting falls back to start time and the sort control says so
    const f=boardFilter(), pool=liveOf(boardSource());
    if(classicAltScope&&classicAltScope!==altScope())classicAltScope='';
    H.research?.prepare(pool);
    const include=includeAlternates();
    let alternates=0;
    const list=pool.filter(r=>{
      if(!matches(r,f)||H.research&&!H.research.matches(r))return false;
      if(!playerAlternate(r))return true;
      alternates++;
      return include;
    });
    H.alternateCount=alternates;
    const sort=SORT_KEYS.includes(H.sort)?H.sort:DEFAULT_SORT;
    /* Standard lines with a real estimate can be sorted. A prior or a payout alone has no research gap. */
    H.sortFallback=(sort==='edge'&&!list.some(r=>sortEdge(r)!=null))||(sort==='medge'&&!list.some(r=>mxValue(r)!=null))||(sort==='hit'&&!list.some(r=>pastEdge(r)))||((WINDOWS.has(sort)||sort==='grade'||sort==='stake')&&!list.some(r=>sortValue(r,sort)!=null));
    H.sortBy=H.sortFallback?'start':sort;
    const asc=H.sortFallback?true:H.sortDir==='asc';
    const starts=new Map();
    const start=r=>{
      const raw=r.event.start_utc;
      if(!starts.has(raw))starts.set(raw,Date.parse(raw));
      return starts.get(raw);
    };
    // At a shared kickoff, show events with player research first. Keep each
    // event contiguous even when only some players have a matching history.
    const researched=new Set();
    if(list.some(r=>r.view_only))for(const r of list)if(!r.view_only)researched.add(gameKey(r));
    const byStart=(a,b)=>start(a)-start(b)
      ||(researched.size?Number(researched.has(gameKey(b)))-Number(researched.has(gameKey(a))):0)
      ||gameKey(a).localeCompare(gameKey(b))
      ||Number(!!a.view_only)-Number(!!b.view_only)||a.player.name.localeCompare(b.player.name);
    // The classic app folds by player after sorting. A large Goblin chance
    // must not headline that player even when the member requests all prices.
    // Keep time-sorted game headers contiguous, including on the fast path.
    const mainFirst=sorted=>{
      if(!include||!alternates||alternates===sorted.length)return sorted;
      const out=[],pending=[];
      let game;
      for(const r of sorted){
        if(H.sortBy==='start'&&game!==gameKey(r)){
          for(const x of pending)out.push(x);
          pending.length=0;game=gameKey(r);
        }
        (playerAlternate(r)?pending:out).push(r);
      }
      return out.concat(pending);
    };
    if(H.research?.sorted(list))return mainFirst(list);
    if(FAST)return mainFirst(mapsFirst(sortFast(list,asc,start,researched)));
    /* an empty cell (no side, no games at this line, no edge) sorts after every filled one, in either direction */
    const byValue=(x,y)=>x==null&&y==null?0:x==null?1:y==null?-1:(asc?x-y:y-x);
    return mainFirst(mapsFirst(list.sort((a,b)=> {
      if(H.sortBy==='start') return asc?byStart(a,b):byStart(b,a);
      if(H.sortBy==='player') return (asc?1:-1)*a.player.name.localeCompare(b.player.name)||byStart(a,b);
      if(H.sortBy==='chance'){const x=sortValue(a,'chance'),y=sortValue(b,'chance');   /* n4s-1 / pb-1: a 0U side after every staked one, either direction */
        return x==null&&y==null?byStart(a,b):x==null?1:y==null?-1:(chanceTier(a)-chanceTier(b))||byValue(x,y)||byStart(a,b);}
      if(H.sortBy==='grade'||H.sortBy==='stake')return byValue(sortValue(a,H.sortBy),sortValue(b,H.sortBy))||byStart(a,b);
      if(H.sortBy==='line'||WINDOWS.has(H.sortBy)){const x=sortValue(a,H.sortBy),y=sortValue(b,H.sortBy);return (x!=null&&y!=null&&H.sortBy!=='line'?apTier(a)-apTier(b):0)||byValue(x,y)||byStart(a,b);}
      if(H.sortBy==='medge') return byValue(mxValue(a),mxValue(b))||byStart(a,b);   /* rows with no market edge last, in either direction */
      if(H.sortBy==='edge'){const x=sortEdge(a),y=sortEdge(b),ea=P('edge')&&!!evOf(a),eb=P('edge')&&!!evOf(b);   /* rated EV % first, then points, then sharp-book Market edge tie-break */
        return x==null&&y==null?byStart(a,b):x==null?1:y==null?-1:(edgeTier(a,x,asc)-edgeTier(b,y,asc))||(eb-ea)||(asc?x-y:y-x)||byValue(mxSide(a),mxSide(b))||byStart(a,b);}
      /* SCOUT_PARITY_HIT_SORT: hit rate minus break-even (the server's key); a line whose hit rate is under its break-even sorts after
         every line above it, and a line with no key after both, so 100% hit rates at a price that cannot pay never flood the top */
      if(H.sortBy==='hit'){const x=pastEdge(a),y=pastEdge(b),rk=h=>!h?2:h.below?1:0;return rk(x)-rk(y)||(x&&y?y.key-x.key:0)||byStart(a,b);}
      return byStart(a,b);
    })));
  }
  /* speed-1217: the comparator of rows() below, with each line's values read once instead of on every comparison (an 8,000-line board
     compares ~100,000 times). Same order, same ties (both sorts are stable): tests/test_speed_pages_1217_browser.py holds them equal */
  function sortFast(list,asc,start,researched) {
    if(H.shown)researched=firstResearched(list);
    const by=H.sortBy, win=by==='line'||WINDOWS.has(by), useEv=P('edge');
    const rows=list.map(r=>{const gk=gameKey(r),edge=by==='edge'?sortEdge(r):null;return {r,t:start(r),gk,re:researched.size&&researched.has(gk)?1:0,vo:r.view_only?1:0,n:r.player.name,
      v:by==='chance'||by==='grade'||by==='stake'?sortValue(r,by):win?sortValue(r,by):by==='medge'?mxValue(r):edge,
      mx:by==='edge'?mxSide(r):null,
      tier:by==='chance'?chanceTier(r):by==='edge'?edgeTier(r,edge,asc):win&&by!=='line'?apTier(r):0, ev:by==='edge'&&useEv&&evOf(r)?1:0, h:by==='hit'?pastEdge(r):null};});
    const byStart=(a,b)=>a.t-b.t||b.re-a.re||(a.gk===b.gk?0:a.gk.localeCompare(b.gk))||a.vo-b.vo||(a.n===b.n?0:a.n.localeCompare(b.n));
    const byValue=(x,y)=>x==null&&y==null?0:x==null?1:y==null?-1:(asc?x-y:y-x);
    const rk=h=>!h?2:h.below?1:0;
    const cmp=by==='start'?(a,b)=>asc?byStart(a,b):byStart(b,a)
      :by==='player'?(a,b)=>(asc?1:-1)*a.n.localeCompare(b.n)||byStart(a,b)
      :by==='chance'?(a,b)=>a.v==null&&b.v==null?byStart(a,b):a.v==null?1:b.v==null?-1:(a.tier-b.tier)||(b.ev-a.ev)||(asc?a.v-b.v:b.v-a.v)||byStart(a,b)
      :by==='edge'?(a,b)=>a.v==null&&b.v==null?byStart(a,b):a.v==null?1:b.v==null?-1:(a.tier-b.tier)||(b.ev-a.ev)||(asc?a.v-b.v:b.v-a.v)||byValue(a.mx,b.mx)||byStart(a,b)
      :win||by==='medge'||by==='grade'||by==='stake'?(a,b)=>(a.v!=null&&b.v!=null?a.tier-b.tier:0)||byValue(a.v,b.v)||byStart(a,b)
      :by==='hit'?(a,b)=>rk(a.h)-rk(b.h)||(a.h&&b.h?b.h.key-a.h.key:0)||byStart(a,b):byStart;
    return rows.sort(cmp).map(x=>x.r);
  }
  /* owner 2026-11-12 ("make sure map 1-2 lines show before map 1 lines"): in the default view (no sort chosen by the member), one
     player's stat on several maps scopes stays together where its first row landed, Maps 1-3, then Maps 1-2, then Map 1. A sort the
     member chose is left exactly as sorted; rows with no maps scope (NBA / NFL periods) never move. */
  function mapsFirst(list) {
    if(H.sortChosen)return list;
    const MAPS_RANK={maps13:0,maps12:1,map1:2};
    const rk=r=>Object.prototype.hasOwnProperty.call(MAPS_RANK,r.market.period)?MAPS_RANK[r.market.period]:null;
    if(!list.some(r=>rk(r)!=null))return list;
    const gk=(r,i)=>rk(r)==null?'#'+i:[r.sport,r.event.id,r.player.key,r.market.stat].join('|'), first=new Map();
    list.forEach((r,i)=>{const k=gk(r,i);if(!first.has(k))first.set(k,i);});
    return list.map((r,i)=>({r,i,g:first.get(gk(r,i)),s:rk(r)??3})).sort((a,b)=>a.g-b.g||a.s-b.s||a.i-b.i).map(x=>x.r);
  }
  /* n4s-1 / pb-1 (workspace_sports record.scout.no_stake, NBA): a side kept at 0U - the market prices it at least as high, or its
     letter reads the chance if no push - sorts after every staked row in the Edge and Grader chance sorts, in either direction */
  /* qa-boards-1210 (boards-6): a cf-1 row (scout.uncalibrated: the stat's chance is the raw model estimate, 0U) sorts there too */
  const apTier=r=>r.scout?.ap?1:0, sortEdge=r=>edgeValue(r);
  /* Keep the first paint (board_first._edge_tier) and both full sorts in sync. */
  const edgeTier=(r,v,asc)=>{
    const s=r.scout||{};
    const soft=(s.no_stake==='comparison'||s.no_stake==='entry_price')&&s.sizing?.reason===s.no_stake;
    if((s.no_stake&&!soft)||s.uncalibrated||(s.ga&&!s.ap))return 4;
    return asc?0:(v!=null&&v<=0?2:0)+apTier(r);
  };
  const chanceTier=r=>r.scout?.pays_less||noStakeTier(r)?1:0;   /* std-1: a side that pays less than a standard pick is likelier for that very reason */
  const noStakeTier=r=>r.scout&&(r.scout.no_stake||r.scout.uncalibrated||r.scout.ga)?1:0;   /* ga-1: an opened letter (0U) sorts with them */
  /* pb-2 (Codex decision 2026-12-03 A; workspace_sports scout.shown): an "excl_push" record (NBA whole line) PRINTS its chances
     excluding pushes, with the push chance beside them (title / aria); scout.p_side / p_over / p_under stay the raw chances the
     break-even / EV code reads with the platform's push rule. disp(s) = the chances to print; chanceSpan = one printed chance. */
  const disp=s=>s&&s.shown&&s.shown.basis==='excl_push'&&num(s.shown.p_push)?s.shown:s;
  const pushTip=s=>{const d=disp(s);return d!==s?`${d.label||'Chance excluding pushes'} · push ${pct(d.p_push)}`:'';};
  /* pb-2 print helpers from upgrade.js (C.printedChanceOf / C.chanceNote). A page that still runs a pre-pb-2 upgrade.js (loaded
     just before a deploy, then importing this hub.js after it) passes neither: define them here on the same basis (= upgrade.js
     shownBasis / printedChanceOf / chanceNote), so the card prints "Chance excluding pushes" instead of failing to render. Never
     the raw chance (C.chanceOf) on an excl_push record. */
  if(typeof C.printedChanceOf!=='function')C.printedChanceOf=(r,side)=>{const d=disp(r&&r.scout);return d&&(side==='under'?d.p_under:side==='over'?d.p_over:null);};
  if(typeof C.chanceNote!=='function')C.chanceNote=r=>r&&r.scout?pushTip(r.scout):'';
  /* lab (caption audit 2026-12-04, Codex mandate 1: labels that name the model's predicted probability say 'Grader chance (model
     estimate)'; L5 / L10 history labels keep their own words): the row's big chance carries no visible caption on phones, so its accessible name says what it is */
  const chanceSpan=(s,p,tag='span',cls='',lab='')=>{const t=pushTip(s);return `<${tag}${cls?` class="${cls}"`:''}${t?` title="${esc(t)}" aria-label="${esc((lab?lab+' ':'')+pct(p)+', '+t)}" data-basis="excl_push"`:lab?` aria-label="${esc(lab+' '+pct(p))}"`:''}>${pct(p)}</${tag}>`;};
  /* the break-even texts name the number they compare: the raw win chance (a push is not a win), never printed beside a letter */
  const beChance=r=>{const s=r.scout,d=disp(s);return d!==s?`Grader's win chance, counting a push (${pct(d.p_push)}) as no win,`:`Grader chance (model estimate) ${pct(s.p_side)}`;};
  /* the value a row sorts on: Grader's chance on its side; a window's hit rate for Grader's side (no side: empty, sorted last); the line */
  const GRADE_LADDER=['D-','D','D+','Lean','C-','C','C+','B-','B','B+','A-','A','A+'];
  const WINDOWS=new Set(['l5','l10','l20','h2h','season']);
  function sortValue(r,k) {
    if(k==='chance'){const d=disp(r.scout);return num(d.p_side)?d.p_side:null;}   /* pb-2: the printed chance */
    /* et-1: best grade / biggest stake first; on a tie the models' own rows, then the higher chance */
    if(k==='grade'||k==='stake'){const s=r.scout,v=k==='stake'?(SZ.on()?SZ.of(r):displayStake(s).units):Math.max(0,GRADE_LADDER.indexOf(s.grade||'Lean'));
      return !s.side||s.hold||notOffered(r)||!num(v)?null:v*(k==='stake'?1000:10)+(s.ap?0:5)+(disp(s).p_side||0);}
    if(k==='line')return Number.isFinite(Number(r.offer.line))?Number(r.offer.line):null;
    if(WINDOWS.has(k)){const t=C.tallies(r)[k];if(!t||!t.n||!r.scout.side)return null;return countOf(t,r.scout.side)/t.n;}
    return null;
  }
  const sortName=k=>(SORTS.find(x=>x[0]===k)||[k,k])[1];
  /* the filters that live in the Filters pop-over; the count on its button. Search, sport and platform are on the toolbar itself */
  const activeFilters = () => [H.stat!=='all',H.league!=='all',H.side!=='all',H.minGrade!=='all'&&gradeFilterOn(),H.onlyDiff,H.watched,H.freshOnly,H.soonOnly,H.movedOnly,H.game!=='all'].filter(Boolean).length;
  const BOOK_SHORT={prizepicks:'PP',underdog:'UD',...Object.fromEntries((EXTRA||[]).map(x=>[x.id,x.short||x.label]))};
  /* 'yes' = lines on this tab now; 'no' = the server counted 0 open lines on every sport here (or the book lists none of them);
     'unknown' = no count yet for a sport here (first read pending, or a feed blip with no earlier count). Unknown never moves a member
     off a book they chose (transient-failure rule); it only keeps a book they did not choose hidden. */
  /* qa-boards-1210 (boards-3): an extra book's count is today's only when the last /book-lines answer sent it fresh. A count the
     server kept from an earlier good read (its feed is stale or failing now, so the tab lists no line: "BV 609" over an empty board)
     or no longer sends is unknown here: no chip count, and the book stays hidden unless the member chose it (rule above). */
  const primaryBookCount=(id,s)=>{
    const expiry=H.bookFeeds?.[id]?.[s]?.expires_at;
    if(expiry)noteDeadline(Date.parse(expiry));
    return expiry&&!(C.serverNow()<Date.parse(expiry))||H.bookFresh&&!H.bookFresh.has(id+'|'+s)?undefined:H.bookLines?.[id]?.[s];
  };
  const comparisonSets=new WeakMap();
  const additionalOnly=(id,s,n)=>{
    const plus=additionalCount(id,[s]),refs=H.bookFeeds?.[id]?.[s]?.also_on_board;
    // A stale/unknown count can never swallow an independently live quote.
    if(!plus||!n||!Array.isArray(refs)||!refs.length)return plus;
    let seen=comparisonSets.get(refs);
    if(!seen){seen=new Set(refs);comparisonSets.set(refs,seen);}
    const duplicate=supplemental(id,[s]).filter(r=>r.comparison_only&&seen.has(r.offer.offer_id)).length;
    return plus-Math.min(n,plus,duplicate);
  };
  const bookCount=(id,s)=>{
    const n=primaryBookCount(id,s);
    const plus=additionalOnly(id,s,n);
    return plus?(n||0)+plus:n;
  };
  function bookLinesState(id,sport=H.sport) {
    if(id==='all')return 'yes';
    const sports=sport==='all'?visibleSports():allowed().filter(s=>s===sport);
    if(isExchange(id)){
      if(H.research.exchange.count(id,sports))return 'yes';
      // Preserve a restored filter during the first board read, without offering it to new users.
      return sports.some(s=>!R.boards[s]?.at&&!R.boards[s]?.error)?'unknown':'no';
    }
    if(isExtra(id)){
      if(additionalCount(id,sports))return 'yes';
      const p=EXTRA.find(x=>x.id===id),here=sports.filter(s=>p.sports.includes(s));
      const n=here.map(s=>bookCount(id,s));
      return n.some(v=>v>0)?'yes':n.some(v=>!Number.isInteger(v))?'unknown':'no';
    }
    if(!['prizepicks','underdog'].includes(id))return 'no';
    return sports.some(s=>{const p=firstOf(s);if(p)return !p.f.counts.books||p.f.counts.books[id]>0;
      return !R.boards[s]?.at||H.records.some(r=>r.sport===s&&r.offer.platform===id&&!C.started(r));})?'yes':'no';
  }
  const bookHasLines=(id,sport)=>bookLinesState(id,sport)==='yes';
  /* Kalshi's exchange asks and its props feed are one book to a member: the fuller one is offered, a chosen one stays */
  const spareKalshi=sports=>{
    if(!exchanges.has('kalshi')||!isExtra('kalshi_props'))return null;
    const n=id=>H.book===id?Infinity:sports.reduce((t,s)=>t+(bookCount(id,s)||0),0),a=n('kalshi'),b=n('kalshi_props');
    return a>0&&b>0?(a>=b?'kalshi_props':'kalshi'):null;
  };
  /* hide each book with no lines on this tab; a chosen book the server reports empty falls back to All (never an empty board or a banner) */
  function syncBooks() {
    const spare=spareKalshi(H.sport==='all'?visibleSports():[H.sport]);
    $('hub-platform').querySelectorAll('[data-hub="book"]').forEach(b=>{if(b.dataset.id!=='all'){const st=bookLinesState(b.dataset.id);b.hidden=b.dataset.id===spare||!(st==='yes'||(st==='unknown'&&b.dataset.id===H.book));}});
    if(H.book!=='all'&&bookLinesState(H.book)==='no'){H.book='all';H.page=0;H.extraState=null;H.extraRecs=[];}
    if(P('plays'))syncPlays();
    pillsMore();
  }
  /* QA 2026-12-10 books-11: the book row scrolls sideways on a phone; while books sit past its right edge it fades there, so the
     hidden pills read as "more this way" */
  function pillsMore(e) {
    if(FAST&&!e?.type){afterFrame('pills',()=>pillsMore({type:'fit'}));return;}
    const el=$('hub-platform');if(!el)return;
    if(!el.dataset.moreWatch){el.dataset.moreWatch='1';el.addEventListener('scroll',pillsMore,{passive:true});addEventListener('resize',pillsMore,{passive:true});}
    el.classList.toggle('h-more-right',el.scrollWidth>el.clientWidth+4&&el.scrollLeft+el.clientWidth<el.scrollWidth-4);
  }
  /* the counts change slowly; one read per BOOK_LINES_EVERY ms however often the board refreshes (the board polls every 60 s) */
  const BOOK_LINES_EVERY=120000;
  const bookOwner=R.me?.member,bookWait=new Map();
  let bookSession=true,linesRead=0,extraRead=0;
  const endBooks=()=>{bookSession=false;bookWait.clear();};
  document.addEventListener('scout:account-changed',endBooks);
  document.addEventListener('scout:session-ended',endBooks);
  const ownBooks=()=>bookSession&&bookOwner===R.me?.member&&R.me?.features?.extra_books?.length;
  let resumeCounts=false;
  function resumeBookCounts(){
    if(!resumeCounts||!ownBooks()||document.hidden||navigator.onLine===false)return;
    resumeCounts=false;
    if(['board','books'].includes(H.section))loadBookLines();
  }
  document.addEventListener('visibilitychange',resumeBookCounts);
  window.addEventListener('online',resumeBookCounts);
  // api() leaves these GETs to one retry budget, including a busy 503.
  // Retain the server's deadline across a refresh or a second visit to this tab.
  async function readBook(path,current,onWait){
    const counts=path==='book-lines'||path.startsWith('book-lines?');
    const fullBook=path.startsWith('book-board?')&&!/[?&]cursor=/.test(path);
    const budget=counts?'book-lines':path;
    let pending=0;
    const pollAfter=[5,7,9,11,12,14,16];
    for(let n=0;current();){
      const delay=(bookWait.get(budget)||0)-Date.now();
      if(delay>0){
        if(delay>2147483600)return null;
        onWait?.();
        await new Promise(done=>setTimeout(done,delay));
        if(!current())return null;
      }
      if(counts&&(pending||n||delay>0)&&(document.hidden||navigator.onLine===false)){
        resumeCounts=true;
        return null;
      }
      bookWait.delete(budget);
      let after=0;
      try{
        const d=await api(path);
        if(!current())return null;
        if(d?.warming!==true)return d;
        if(Number.isFinite(d.retry_s))after=Date.now()+d.retry_s*1000;
        // A cold build is shared across members. Check its progress without
        // spending the separate two-error budget or holding a long request.
        if(counts){
          if(after>Date.now())bookWait.set(budget,after);
          if(pending>=pollAfter.length)return null;
          const next=Date.now()+pollAfter[pending++]*1000;
          bookWait.set(budget,Math.max(after,next)+Math.random()*650);
          continue;
        }
      }catch(e){
        if(!current())return null;
        if(Number.isFinite(e?.retryAt))after=e.retryAt;
        // A cold count or first tab request can outlive the client deadline.
        // Rejoin the shared build once, only while this visit still owns it.
        const cold=(counts||fullBook)&&n===0&&e?.name==='AbortError';
        if(!cold&&![502,503,504].includes(e?.status)){
          if(after>Date.now())bookWait.set(budget,after);
          return null;
        }
      }
      if(after>Date.now())bookWait.set(budget,after);
      if(n>=2)return null;
      bookWait.set(budget,Math.max(after,Date.now()+[4000,10000][n++]+Math.random()*500));
    }
    return null;
  }
  async function loadBookLines(force) {
    if(!EXTRA||!ownBooks())return;
    // Count only the first visible league. All, Sportsbooks, a selected
    // extra book or a switch to a different sport needs the complete set.
    const here=H.section==='board'&&H.sport!=='all'&&!isExtra(H.book)&&
      allowed().includes(H.sport)&&EXTRA.some(x=>x.sports?.includes(H.sport))?H.sport:null;
    const covers=!H.bookScope||H.bookScope===here;
    if(!force&&covers&&H.bookLinesAt&&Date.now()-H.bookLinesAt<BOOK_LINES_EVERY)return;
    const scope=!force&&here&&(!H.bookLinesAt||H.bookScope===here)?here:null;
    const run=++linesRead,current=()=>run===linesRead&&ownBooks();
    const redraw=()=>{
      if(H.section==='board')paintBoardSoon();else syncBooks();
      if(H.section==='books')paintBookStrip();
    };
    H.bookLinesAt=Date.now();H.bookScope=scope;resumeCounts=false;
    const path=scope?'book-lines?sport='+encodeURIComponent(scope)+'&ready=1':'book-lines?ready=1';
    const d=await readBook(path,current,()=>{
      if(H.bookFresh?.size){H.bookFresh.clear();redraw();}
    });
    if(!current())return;
    // A kept, omitted or invalid count is an unknown, including a previous zero.
    // Only fresh, validated cells may suppress a sport or show a chip count.
    H.bookFresh=new Set();
    if(d?.books&&typeof d.books==='object'&&!Array.isArray(d.books)){
      const next={...(H.bookLines||{})};
      H.bookFeeds=d.feeds||{};
      for(const [pid,v] of Object.entries(d.books)){
        if(!v||typeof v!=='object'||Array.isArray(v))continue;
        next[pid]={...(next[pid]||{})};
        for(const [s,n] of Object.entries(v)){
          if(!Number.isInteger(n)||n<0)continue;
          next[pid][s]=n;
          const state=H.bookFeeds[pid]?.[s]?.state;
          if(Array.isArray(d.kept?.[pid])&&d.kept[pid].includes(s))continue;
          if(!state||['ok','empty','not_offered'].includes(state))H.bookFresh.add(pid+'|'+s);
        }
      }
      H.bookLines=next;
      if(d.about&&typeof d.about==='object')H.bookAbout=d.about;
    }else H.bookLinesAt=0;
    redraw();
  }
  // Bound the expensive reads even on All. Only the board the member taps can
  // use a third slot. First-page packs and card reads stay independent.
  function readQueue(foreground=false,hints=false){
    const pending=[];
    let active=0, wake=0, pressure=0, reserved=null, until=0;
    let refused='', pauseUntil=0, pauses=0;
    function drain(manual=false){
      if(wake){clearTimeout(wake);wake=0;}
      while(pending.length){
        const i=pending.findIndex(t=>t.sport===H.sport);
        const tapped=foreground&&i>=0;
        if(active>=(tapped?3:2))return;
        // Let a slot clear when two different sports refuse optional
        // reads in succession. Reuse the queue's timer. A gesture,
        // retry or manual refresh still gets the ordinary queue.
        const left=!active&&pauseUntil&&!manual?pauseUntil-Date.now():0;
        if(left>0&&pending.every(t=>t.automatic)&&
           H.section==='board'&&!H.q&&!H.detail&&!document.hidden&&isOpen()&&
           (hints?H.sport!=='all'&&i<0:H.sport==='all'&&H.book==='all'&&!cardOpen())){
          wake=setTimeout(drain,left);return;
        }
        // A busy price or board read should not immediately launch a pair
        // of unrelated price builds. Keep one moving on All. Never queue
        // a member's selected sport, search or open card behind this pause.
        if(!foreground&&!hints&&active&&H.section==='board'&&H.sport==='all'&&
           H.book==='all'&&!H.q&&!cardOpen()){
          // Two board reads plus one comparison already fill the three
          // shared build slots. A focused request keeps its usual priority.
          if(R.readBoard.active()>=2)return;
          const left=pressure-Date.now();
          if(left>0){wake=setTimeout(drain,left);return;}
        }
        // Reserve a turn for a cold board during a direct open or discovery.
        if(active&&!tapped&&(foreground||hints)&&H.section==='board'){
          const next=R.boards[pending[Math.max(0,i)].sport], b=R.boards[H.sport];
          const missing=foreground&&H.sport==='all'&&waitingSport&&waitingSport!=='all'&&R.me?.features?.discovery_pending;
          const target=missing?waitingSport:b&&!b.at&&!b.early?H.sport:null;
          const now=Date.now();
          if(reserved!==target){reserved=target;until=target?now+(missing?5000:2000):0;}
          // A queued hint may need a build even after a full board was
          // read. Its timestamp can also be from a failed first attempt.
          const cold=!next?.at&&!next?.early;
          const wait=Math.max(cold?until:0,cold||hints?pressure:0)-now;
          if(wait>0){wake=setTimeout(drain,wait);return;}
        }
        const t=pending.splice(Math.max(0,i),1)[0];
        active++;
        Promise.resolve().then(t.read).then(value=>{
          if(hints)refused='';
          t.resolve(value);
        },e=>{
          // Keep inventory pressure local to the hint queue. A missing
          // board says nothing about capacity for a different sport.
          if(hints){
            const busy=e?.status===503&&e.doc?.error==='temporarily_busy';
            if(!busy||!t.automatic)refused='';
            if(busy)run.busy(e,t.automatic?t.sport:null);
          }
          // A first board's busy response also slows background price
          // starts. The caller keeps the original error and full Retry-After.
          const b=R.boards[t.sport];
          if(foreground&&!b?.at&&!b?.early&&e?.status===503&&['board_starting','temporarily_busy'].includes(e.doc?.error)){
            const limit=Date.now()+2000;
            pressure=Math.max(pressure,Math.min(e.retryAt||limit,limit));
            readPrice.busy(e);
          }
          t.reject(e);
        }).finally(()=>{
          active--;drain();
          if(foreground&&t.sport===H.sport)readHint.drain();
          if(foreground&&active<2)readPrice.drain();
        });
      }
    }
    const run=(sport,read,automatic=false)=>new Promise((resolve,reject)=>{
      pending.push({sport,read,resolve,reject,automatic});drain();
    });
    run.drain=drain;
    if(foreground)run.active=()=>active;
    run.busy=(e,sport)=>{
      if(e?.status!==503)return;
      const now=Date.now(),limit=now+4000;
      if(now>=pressure){refused='';pauseUntil=0;pauses=0;}
      pressure=Math.max(pressure,Math.min(e.retryAt||limit,limit));
      // A cold start can refuse several pairs before a slot opens. Allow
      // two more short gaps for automatic hints only, never the final tab.
      if(sport&&now>=pauseUntil&&pauses<(hints?3:1)){
        if(refused&&refused!==sport&&pending.length>(hints?1:0)){
          pauseUntil=Math.min(pressure,now+450+Math.floor(Math.random()*300));
          pauses++;
          refused='';
        }else refused=sport;
      }
    };
    return run;
  }
  R.readBoard=readQueue(true);
  const readHint=readQueue(false,true), readPrice=readQueue();
  // A direct link loads only one board. Request book names for the others.
  const slateHints=new Map(), hintBusy=new Set();
  // Empty expansion sports are intentionally absent from the boot response.
  // Rediscover them without forcing a reload or switching the current selection.
  let discoveryAt=Date.now(), discovering=false, discoveryTimer=0, discoveryAttempts=0, discoveryDeferred=false;
  function discoverAgain(){
    if(discoveryTimer||discoveryAttempts>=3)return;
    discoveryTimer=setTimeout(discoveryDue,[4100,9500,19000][discoveryAttempts++]);
  }
  // A retry can fall due while the phone is locked or the board is covered.
  // Resume that one already-budgeted check, respecting the manual refresh gap.
  function discoveryDue(){
    discoveryTimer=0;
    if(discovering)return; // The active request owns the next retry.
    discoveryDeferred=true;
    resumeDiscovery();
  }
  function resumeDiscovery(){
    if(!discoveryDeferred||discoveryTimer||discovering||document.hidden||!isOpen()||H.section!=='board')return;
    discoveryDeferred=false;
    const wait=3000-(Date.now()-discoveryAt);
    if(wait>0)discoveryTimer=setTimeout(discoveryDue,Math.min(3000,wait));
    else discoverSports(true);
  }
  let waitingSport=null;
  /* sport_recheck: leagues that listed nothing minutes ago and are read again behind that answer. A link that names one waits for one more /me */
  const waitForSport=s=>(R.me.features?.discovery_pending||R.me.features?.sport_recheck?.includes(s))&&/^[a-z]{2,12}$/.test(s)&&
    !allowed().includes(s)&&R.me.features?.sport_discovery;
  if(R.me.features?.discovery_pending)discoverAgain();
  async function discoverSports(manual=false){
    if(!R.me.features?.sport_discovery||discovering||!isOpen()||H.section!=='board'||document.hidden)return;
    if(Date.now()-discoveryAt<(manual?3000:60000))return;
    discoveryAt=Date.now();discovering=true;
    try{
      const next=await api('me');
      if(!next||next.member!==R.me.member)return;
      if(!isOpen()||H.section!=='board'||document.hidden){
        if(R.me.features.discovery_pending)discoverAgain();
        return;
      }
      const added=C.registerSports(next);
      addGenSports(added);
      R.me.features.discovery_pending=Boolean(next.features?.discovery_pending);
      R.me.features.sport_recheck=null;
      if(waitingSport&&allowed().includes(waitingSport)&&H.sport==='all'&&!H.detail){
        H.sport=waitingSport;
        waitingSport=null;
        H.stat=H.league=H.game='all';
        H.page=0;
        syncFields();
      }
      if(!next.features?.discovery_pending&&waitingSport){
        if(H.sport==='all'&&!H.detail&&!H.pendingOpen&&!H.pendingShare)sportLinkStatus(waitingSport,false);
        waitingSport=null;
        openPending();
      }
      // A tab can drain then refill during a visit. A new positive inventory
      // must beat the old cached zero, including when it was already registered.
      const revived=Object.keys(next.features?.new_sports||{}).filter(s=>{
        const b=R.boards[s];
        // A board that was never opened has no zero of its own. Its last check
        // counts: ask again only when there was none or it showed no books.
        return next.sports?.[s]&&b&&!b.busy&&(b.error||(b.at?!b.recs.size:!slateHints.get(s)?.books.length));
      });
      const changed=[...new Set([...added,...revived])];
      if(next.features?.discovery_pending)discoverAgain();
      else{
        clearTimeout(discoveryTimer);discoveryTimer=0;discoveryAttempts=0;discoveryDeferred=false;
      }
      if(changed.length){
        // Keep the prior dated book hint until a good replacement arrives.
        // Discovery and per-book inventory can finish out of order.
        if(H.sport==='all')load(true,changed);
        else{
          if(changed.includes(H.sport))load(true,[H.sport]);
          refreshHints(changed);
        }
      }
    }catch{discoverAgain();}
    finally{
      discovering=false;
      if(!discoveryTimer&&!discoveryDeferred&&H.research?.awaitingDiscovery?.())paintBoard();
    }
  }
  // Successful reads can still be warming. Share one bounded recheck budget
  // between the lightweight inventory on a sport tab and the full All board.
  // A warm-up never authorizes a tab or row. Only the next real read can.
  const warmingSports=new Map();
  function observeWarmup(s,warming){
    const old=warmingSports.get(s);
    if(!warming){
      if(old)clearTimeout(old.timer);
      warmingSports.delete(s);
      return;
    }
    if(old&&!old.due)return;
    const n=old?.n||0, state={n:n+1,due:false};
    warmingSports.set(s,state);
    if(n>=3)return; // normal polling only until the feed finishes
    state.timer=setTimeout(function checkWarmup(){
      state.due=true;
      if(!isOpen()||H.section!=='board'||document.hidden)return;
      if(visibleSports().includes(s))load(true,[s]);
      else recheckHint(s);
    },[5300,11000,23000][n]+Math.random()*500);
  }
  const hintFailures=new Map(), hintAttempts=new Map(), watchingReads=new WeakSet();
  function retryHint(sport,error){
    if([401,403,404].includes(error?.status))return;
    const prior=hintAttempts.get(sport)||0;
    const now=Date.now(),sent=error?.retryAt||(error?.status===429?now+60000:0);
    if(prior>=3){
      // No extra timers after the early recovery window. Even a normal
      // visible poll must respect the latest Retry-After.
      if(sent>now)hintFailures.set(sport,{at:sent,passive:true});
      return;
    }
    const base=[3500,10000,23000][prior];
    const wait=Math.max(base,sent-now)+Math.random()*700;
    const wake={at:now+wait,boardAt:R.boards[sport]?.at||0,
      deferred:error?.status===503&&error.doc?.error==='temporarily_busy'};
    hintAttempts.set(sport,prior+1);
    hintFailures.set(sport,wake);
    setTimeout(()=>{
      if(hintFailures.get(sport)!==wake)return;
      // Keep a due retry until the queued read actually starts. The page
      // can be hidden or covered when this timer fires.
      recheckHint(sport);
    },Math.min(2147480000,wait+20));
  }
  // A single recovery must not give other sports fresh attempts after
  // their retry budgets run out. Discovery and normal polls still scan all.
  function recheckHint(sport){refreshHints([sport],true);}
  function refreshHints(force=[],targeted=false){
    if(!isOpen()||H.section!=='board'||H.sport==='all'||document.hidden)return;
    for(const sport of allowed()){
      if(targeted&&!force.includes(sport))continue;
      const began=Date.now(), b=R.boards[sport], last=slateHints.get(sport);
      if(sport===H.sport||hintBusy.has(sport))continue;
      if(b?.busy){
        // Another reader (slip, classic decorator or the previous route) owns
        // this request. Join it once. A late result must repaint the tab strip,
        // and a late failure must still get a lightweight inventory check.
        const flight=b.busy;
        if(!watchingReads.has(flight)){
          watchingReads.add(flight);
          const done=()=>{
            if(!isOpen()||H.section!=='board')return;
            syncSportTabs();
            if(b.error&&b.retry&&H.sport!==sport){
              if(b.retryAt>Date.now())retryHint(sport,b);
              else recheckHint(sport);
            }
          };
          flight.then(done,done);
        }
        // A board on its first read says nothing about its tab yet (a starred
        // player's sport is read behind the page). One small check does.
        if(b.at||last||hintFailures.has(sport))continue;
      }
      if(b?.retryAt>began)continue;
      const warm=warmingSports.get(sport);
      let wake=hintFailures.get(sport);
      if(wake?.at>began)continue;
      if(wake?.passive){hintFailures.delete(sport);wake=undefined;}
      if(wake&&(b?.at||0)>wake.boardAt){hintFailures.delete(sport);hintAttempts.delete(sport);continue;}
      if(!wake&&!force.includes(sport)&&!warm?.due&&(warm?.hintUntil||0)>began)continue;
      if(!wake&&!force.includes(sport)&&!warm?.due&&began-Math.max(b?.at||0,last?.at||0)<(b?.error?10000:60000))continue;
      hintBusy.add(sport);
      readHint(sport,()=>{
        // The member might have selected this sport or opened All while it waited.
        if(!isOpen()||H.section!=='board'||document.hidden||H.sport==='all'||sport===H.sport||
           b?.busy&&(b.at||slateHints.has(sport))||b?.retryAt>Date.now()||(b?.at||0)>began)return null;
        if(hintFailures.get(sport)!==wake)return null;
        if(wake)hintFailures.delete(sport);
        return api('sport-lines?sport='+encodeURIComponent(sport));
      },!targeted&&!wake&&!force.includes(sport)).then(d=>{
        if(d===null)return;
        if((b?.at||0)>began)return; // a newer full board owns the next check
        if(d?.sport===sport&&d.warming===true&&d.books===undefined){
          // A first read is still in progress. Keep the last hint and its
          // original age. Without one show only the unlinked loading state.
          observeWarmup(sport,true);
          warmingSports.get(sport).hintUntil=Date.now()+60000;
          hintFailures.delete(sport);
          return;
        }
        if(d?.sport!==sport||!Array.isArray(d.books))throw new Error('Invalid sport inventory');
        slateHints.set(sport,{books:d.books,at:began,...(d.warming===true?{warming:true}:{})});
        observeWarmup(sport,d.warming===true);
        hintFailures.delete(sport);
        if(!d.warming)hintAttempts.delete(sport);
      }).catch(error=>{
        if((b?.at||0)>began)return;
        // A failed check gives no information about whether the book emptied.
        // Keep only a recent good hint and never move its check time forward.
        observeWarmup(sport,false);
        retryHint(sport,error);
      }).finally(()=>{
        hintBusy.delete(sport);
        if(isOpen()&&H.section==='board')syncSportTabs();
      });
    }
    // A direct sport link can finish drawing its first row while other
    // inventories are still in flight. Announce those checks immediately.
    if(hintBusy.size)syncSportTabs();
  }
  function listedSports(){
    return allowed().filter(s=>{
      const b=R.boards[s];
      if(isExchange(H.book))return H.research.exchange.count(H.book,[s])>0;
      if(isExtra(H.book)){
        if(additionalCount(H.book,[s]))return true;
        if(H.extraState?.book===H.book&&H.extraState.state!=='loading'&&H.extraState.want?.split('|')[1]?.split(',').includes(s))
          return H.extraRecs.some(r=>r.sport===s&&!C.started(r)&&!unavailableReason(r));
        return bookLinesState(H.book,s)==='yes';
      }
      const hint=slateHints.get(s);
      if(s!==H.sport&&H.sport!=='all'&&hint&&Date.now()-hint.at<120000&&hint.at>(b?.at||0))
        return H.book==='all'?hint.books.length>0:hint.books.includes(H.book);
      if(s===H.sport&&b?.retry&&b.refreshFailed)return true;
      if(firstOf(s))return b.first.f.counts.lines>0;            /* the tab of lines on screen; its count still waits for the full board */
      /* the sport the member has just opened keeps its place and its light while its lines are on the way (it left the row until they came) */
      if(s===H.sport&&(!b?.at&&!b?.error||keepsEmpty()))return true;
      /* my-sports-1223: their own sport, open, and its board did not come: it is still the one that is open */
      if(s===H.sport&&b?.error&&mySports().includes(s))return true;
      return hasSportLines(b);
    });
  }
  function hasSportLines(b){
    if(!b?.at||b.error)return false;
    for(const r of b.recs.values()){
      if((H.book==='all'||H.book===r.offer.platform)&&!C.started(r)&&!unavailableReason(r))return true;
    }
    return false;
  }
  // Only the requested tab can be retained without inventory. The picker
  // counts sports with lines, independent of search and other row filters.
  function sportNote(s){
    if(s==='all'||s!==H.sport||isExchange(H.book)||isExtra(H.book)||firstOf(s))return '';
    const b=R.boards[s];
    if(hasSportLines(b))return '';
    const note=b?.error||b?.refreshFailed?'Unavailable':!b?.at||warmingSports.has(s)?'Checking':'No lines';
    return ` data-inventory="${note}" aria-label="${esc(SPORTS[s])}, ${note}"`;
  }
  function syncSportTabs(){
    /* #29: counts for every tab or for none. A tab showed its count only once its sport had been opened ("NFL 4957", LoL and NBA blank),
       which read as "no lines there". Every sport's board is read on the All tab; until each one is, no tab shows a count. */
    // Inventory knows which books have lines, but cannot supply a filtered count.
    // Hide all counts together while a newer hint supersedes a full board.
    const everyRead=allowed().every(x=>R.boards[x]?.at && !R.boards[x].error &&
      (H.sport==='all'||x===H.sport||isExtra(H.book)||(slateHints.get(x)?.at||0)<=R.boards[x].at)),read=()=>everyRead;
    /* N13 (site audit 2026-11-06): a tab's count is the lines that tab lists, by the board's own rule (current lines only, the
       toolbar's search, platform and filters), so the open tab always equals the count over the list */
    const esports=['cs2','lol','dota','valorant','cod'], sports=listedSports();
    // A line can contribute only to All and its own sport. Each uses its own filter reset rules.
    // The selected tab already has the full result, including any team or game refinement.
    const counts=new Map(),tabCount=s=>s===H.sport&&boardShown.sport===s?boardShown.lines:counts.get(s)||0;
    if(everyRead){
      const all=boardFilter('all'), bySport=new Map(sports.map(s=>[s,boardFilter(s)]));
      const include=includeAlternates();
      for(const r of liveOf(boardSource())){
        if(!include&&playerAlternate(r))continue;
        if(matches(r,all))counts.set('all',tabCount('all')+1);
        const f=bySport.get(r.sport);
        if(f&&matches(r,f))counts.set(r.sport,tabCount(r.sport)+1);
      }
    }
    // A cold All read paints its first completed sport immediately. Reserve
    // the place of a pending result without linking to an unconfirmed tab.
    // A genuine empty response or a failure leaves no placeholder.
    const pending=new Set(isExtra(H.book)?[]:allowed().filter(s=>{
      if(sports.includes(s)||R.boards[s]?.at||R.boards[s]?.error)return false;
      if(H.sport==='all')return H.book==='all'&&boardRequests.has(s);
      // The inventory endpoint is separate from the main board. A recent
      // empty answer is conclusive until superseded. Don't reserve it again.
      const hint=slateHints.get(s);
      if(hint&&Date.now()-hint.at<120000)return false;
      // Capacity is not an empty board. Keep the existing disabled spacer
      // through a scheduled retry, without extending a quote or adding a poll.
      const retry=hintFailures.get(s);
      return s!==H.sport&&(hintBusy.has(s)||!!R.boards[s]?.busy||(warmingSports.get(s)?.hintUntil||0)>Date.now()
        ||(retry?.deferred&&retry.at>Date.now()));
    }));
    const original=pending.size?allowed().filter(s=>sports.includes(s)||pending.has(s)):sports;
    /* my-sports-1223: the member's own sports, in their order, then the open one. The rest stay in the row's markup (the sheet behind the
       "9 sports" button is made from it) but are not drawn. None of theirs has lines right now: the row as everybody has it. */
    const my=H.research?mySports().filter(s=>original.includes(s)):[];
    if(my.length&&H.sport!=='all'&&original.includes(H.sport)&&!my.includes(H.sport))my.push(H.sport);
    const favorites=my.length?my:H.research?.sportPriority?.(sports)||[];
    const layout=favorites.length?[...favorites,...original.filter(s=>!favorites.includes(s))]:original;
    const field=layout.filter(s=>!esports.includes(s)), arena=layout.filter(s=>esports.includes(s));
    const grouped=my.length?layout:favorites.length&&!esports.includes(favorites[0])?[...field,...arena]:[...arena,...field];
    const rest=s=>my.length&&s!=='all'&&!my.includes(s)?' class="h-sport-rest"':'';
    const group=s=>my.length||layout.length<5||!field.length||!arena.length?'':s===field[0]?'<strong class="ns-group">Sports</strong>':s===arena[0]?'<strong class="ns-group ns-arena">Esports</strong>':'';
    const strip=$('hub-sports'),focused=strip.contains(document.activeElement)?document.activeElement.dataset.id:null;
    const markup=['all',...grouped].map(s=>group(s)+(pending.has(s)
      ?`<button type="button"${rest(s)} data-reserving="${s}" disabled aria-label="${SPORTS[s]}, checking for lines" aria-busy="true">${SPORTS[s]}</button>`
      :`<button type="button"${rest(s)} data-hub="sport" data-id="${s}" aria-pressed="${H.sport===s}"${sportNote(s)}>${s==='all'?'All':SPORTS[s]}${read(s)?`<span>${tabCount(s)}</span>`:'<span class="h-n-wait" aria-hidden="true"></span>'}</button>`)).join('');
    const busy=pending.size?'true':'false';
    if(strip.getAttribute('aria-busy')!==busy)strip.setAttribute('aria-busy',busy);
    const ours=my.length>0, turned=!!strip.__mine!==ours;
    strip.__mine=ours;strip.classList.toggle('h-sports-mine',ours);
    if(strip.__tabs!==markup||turned){
      strip.innerHTML=markup;
      strip.__tabs=markup;
      if(ours)fitMine();
      if(focused)Array.from(strip.querySelectorAll('button[data-id]')).find(b=>b.dataset.id===focused)?.focus({preventScroll:true});
    }
    /* ns-member-1: a strip wider than the screen scrolls sideways; keep the open tab fully in view (8 px clear of either edge).
       Existing sports can also exceed the available width. */
    if(FAST)afterFrame('strip',fitStrip);else fitStrip();
  }
  /* my-sports-1223: only what stands in the row without a swipe. "All" gives way first (it heads the sheet), then the last ones; never the open one */
  function fitMine(){
    const st=$('hub-sports');
    if(!st?.__mine||!st.clientWidth)return;
    const on=[...st.querySelectorAll('button:not(.h-sport-rest)')];
    for(const b of on)b.classList.remove('h-sport-over');
    st.scrollLeft=0;
    const edge=Math.min(st.getBoundingClientRect().right,document.documentElement.clientWidth)-1;
    while(on.length>1&&on[on.length-1].getBoundingClientRect().right>edge){
      const free=b=>b.getAttribute('aria-pressed')!=='true';
      let i=on.length-1;
      if(on[0].dataset.id==='all'&&free(on[0]))i=0;else while(i>0&&!free(on[i]))i--;
      on.splice(i,1)[0].classList.add('h-sport-over');
    }
  }
  function fitStrip(){
    const st=$('hub-sports'),on=st?.querySelector('[aria-pressed="true"]');
    if(!on||!st.clientWidth)return;
    const active=on.dataset.id,view=window.innerWidth,last=st.__sportFit;
    // A late board, price or count can repaint while a member is swiping to
    // another league. Only follow the selection until they move the strip.
    // A different selection, width or favorites layout starts a new fit.
    if(last&&last.active===active&&last.view===view&&last.mine===st.__mine&&
       Math.abs(st.scrollLeft-last.left)>1&&st.scrollWidth>st.clientWidth+1)return;
    if(st.scrollWidth>st.clientWidth+1){
      const sr=st.getBoundingClientRect(),br=on.getBoundingClientRect();
      if(br.left<sr.left+8)st.scrollLeft-=sr.left+8-br.left;
      else if(br.right>sr.right-8)st.scrollLeft+=br.right-(sr.right-8);
    }
    st.__sportFit={active,view,mine:st.__mine,left:st.scrollLeft};
  }
  window.addEventListener('resize',()=>afterFrame('strip',fitStrip));
  function syncFields(opening=false) {
    H.graded=new Set((isExchange(H.book)||isExtra(H.book)&&additionalCount(H.book,visibleSports())?boardSource():currentLines()).filter(graded).map(r=>r.sport));
    for(const s of visibleSports()){const p=firstOf(s);if(p&&(p.f.counts.grade_a>0||[...p.recs.values()].some(graded)))H.graded.add(s);}
    // Use the normal, resolved All read with the same account and grade filters
    // as the tabs. No extra board requests, route change or saved settings.
    if(opening&&H.lastLoad&&!H.loading&&(!isExtra(H.book)||H.extraState?.state==='ok')){
      const initial=H.research?.startBoard?.();
      if(initial)Object.assign(H,{sport:initial,stat:'all',league:'all',game:'all',page:0});
    }
    $('hub-minGrade').closest('label').hidden=!gradeFilterOn();
    if(QOL()&&!waitFields.has('hub-minGrade')){      /* only the letters on this board, C included; a chosen one that has just left stays listed */
      const on=new Set(tabLines().filter(r=>H.sport==='all'||r.sport===H.sport).map(r=>r.scout.grade));
      setHtml($('hub-minGrade'),'<option value="all">Any grade</option>'+gradeAll.filter(g=>on.has(g)||g===H.minGrade).reverse().map(g=>`<option value="${g}">${g} or higher</option>`).join(''));
    }
    for(const n of ['side','q','minGrade']) if(!waitFields.has('hub-'+n))$('hub-'+n).value=n==='q'&&H.asking||H[n];
    if(!waitFields.has('hub-sort'))$('hub-sort').value=SORT_KEYS.includes(H.sort)?H.sort:DEFAULT_SORT;
    const dirBtn=$('hub-sort-dir');if(dirBtn){const asc=H.sortDir==='asc';dirBtn.setAttribute('aria-label',`${sortName(H.sort)}: ${asc?'low to high':'high to low'}. Reverse order`);if(dirBtn.dataset.dir!==(asc?'asc':'desc'))dirBtn.dataset.dir=asc?'asc':'desc';setText(dirBtn,asc?'↑':'↓');}
    syncBooks();
    $('hub-platform').querySelectorAll('[data-hub="book"]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.id===H.book)));
    $('hub-diff').setAttribute('aria-pressed',String(H.onlyDiff));
    $('hub-watch').setAttribute('aria-pressed',String(H.watched));
    if(V2)for(const f of ['freshOnly','soonOnly','movedOnly'])$('hub-'+f).setAttribute('aria-pressed',String(H[f]));
    if(!opening)syncSportTabs(); // paintBoard has the exact filtered count just after rows().
    // A book-only prop must have an option in the same filter the member used.
    const sportRows=(isExchange(H.book)||isExtra(H.book)||H.book==='all'&&!H.shown?boardSource():H.records)
      .filter(r=>!C.started(r)&&(H.sport==='all'||r.sport===H.sport));
    const families=new Map();
    for(const r of sportRows){
      const id=statKey(r), family=families.get(id);
      if(!family)families.set(id,{name:statOf(r)||r.market.stat,period:r.market.period,
        period_label:r.market.period_label,sport:r.sport,pair:String(r.player?.name||'').includes(' + ')});
      else if(!family.mixed&&family.period!==r.market.period&&
        (!window.ScoutMetrics?.periodKey||window.ScoutMetrics.periodKey(family.period)!==window.ScoutMetrics.periodKey(r.market.period)))family.mixed=true;
    }
    window.ScoutMetrics?.labelScopes?.(families);
    const markets=Array.from(families,([id,x])=>[id,(x.mixed&&window.ScoutMetrics?.familyName?window.ScoutMetrics.familyName(x.name):x.name)+
      (H.sport==='all'?' · '+SPORTS[x.sport]:'')]);
    if(QOL()&&new Set(markets.map(m=>m[1])).size<markets.length){      /* "Points" and the Points of two players together read as two names */
      const pairs=new Map(sportRows.filter(r=>/ \+ /.test(r.player.name)).map(r=>[statKey(r),r.player.name.split(' + ').length]));
      for(const m of markets)if(pairs.has(m[0])&&markets.some(x=>x!==m&&x[1]===m[1]))m[1]=m[1].replace(/( · [^·]*)?$/,` (${pairs.get(m[0])} players)$1`);
    }
    setHtml($('hub-stat'),'<option value="all">All markets</option>'+markets.sort((a,b)=>a[1].localeCompare(b[1])).map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join(''));
    if(!FAST||$('hub-stat').value!==H.stat)$('hub-stat').value=H.stat;
    const lgs=[...new Map(sportRows.filter(r=>r.event.competition&&['soccer','tennis'].includes(r.sport)).map(r=>[leagueKey(r),leagueName(r)+(H.sport==='all'?' · '+SPORTS[r.sport]:'')])).entries()]
      .sort((a,b)=>((LEAGUE_FIRST.indexOf(a[0])+1||99)-(LEAGUE_FIRST.indexOf(b[0])+1||99))||a[1].localeCompare(b[1]));
    const lgSel=$('hub-league');
    if(lgSel){if(H.league!=='all'&&!lgs.some(([id])=>id===H.league))lgs.push([H.league,H.league.split('|')[1]||H.league]);
      setHtml(lgSel,'<option value="all">All leagues</option>'+lgs.map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join(''));
      if(!FAST||lgSel.value!==H.league)lgSel.value=H.league;lgSel.closest('label').hidden=lgs.length+visibleSports().reduce((n,s)=>n+(['soccer','tennis'].includes(s)&&firstOf(s)?.f.counts.leagues||0),0)<2&&H.league==='all';}
    const n=activeFilters();
    setText($('hub-filter-n'),n?String(n):'');
    $('hub-filters-toggle').setAttribute('aria-label',n?`Filters, ${n} on`:'Filters');
    if(H.section==='board')setText($('hub-title'),H.sport==='all'?'Player props':SPORTS[H.sport]+' player props');
  }
  /* ---- board rows (2026-11-05 structure review): one compact line per prop. Player, market (+N more props), line with its book and
     seen time, projection, ONE Grader cell, ONE hit strip, compare, add. The matchup and the countdown sit on the game header row. ---- */
  const sideWord = sd => sd==='over'?'Over':'Under';
  /* qa-boards-1210 (boards-17): a percent the source gives in points (HLTV map chances "86", its veto share "39") prints to 0.1%, as
     every chance on the site does */
  /* a day as every card writes it: "Dec 24", with the year only when it is not this one */
  const dayTxt=t=>{const d=new Date(String(t||'').slice(0,10)+'T12:00:00Z');return Number.isFinite(d.getTime())?d.toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC',...(d.getUTCFullYear()===new Date().getFullYear()?{}:{year:'numeric'})}):String(t||'');};
  const pct1 = v => Number.isFinite(Number(v))&&v!==''&&v!=null?Number(v).toFixed(1):String(v??'');
  const countOf = (t,sd) => sd==='over'?t.over:t.under;
  /* ar-1130 (finding D): on the card a hit count reads out of DECIDED results (pushes apart, never misses), the classic board's
     rule (web/upgrade.js hitCell); a window of pushes only has no rate ('—') */
  const decidedOf = t => Math.max(0,(t?.n||0)-(t?.push||0));
  const hitFrac = (t,sd) => decidedOf(t)?`${countOf(t,sd)}<em>/${decidedOf(t)}</em>`:'—';
  const pushNote = t => t?.push?`${t.push} ${t.push===1?'push':'pushes'}`:'';
  /* ar-1130: a tennis result's own surface and format (the research rows carry them), under the opponent in the results table */
  const matchNote = g => {const x=[g?.surface?String(g.surface):'',num(g?.best_of)?`Best of ${g.best_of}`:''].filter(Boolean);return x.length?`<small>${esc(x.join(' · '))}</small>`:'';};
  /* the unit the card's history list counts: CS2 and LoL one total per series, tennis per match */
  const unitWord = (r,n) => r?.sport==='cs2'||r?.sport==='lol'?'series':r?.sport==='tennis'||r?.sport==='soccer'?(n===1?'match':'matches'):(n===1?'game':'games');
  /* owner 2026-11-09: the classic cards' factor panels and every book's odds, on the hub card (web/upgrade-cards.js, display only) */
  let PXc=null;
  const PX = () => PXc||(PXc=cardPanels({esc,pct,when,sideWord,forecastRange:C.forecastRange}));
  const pxCtx = r => ({notOffered:notOffered(r),notOfferedWhy:notOffered(r)?notOfferedWhy(r):'',platforms:C.PLATFORMS,lineKind:C.lineKind,oddsPref:H.par.odds,age,bookLabel:p=>C.PLATFORMS[p]?.label||String(p||'').replace(/^./,c=>c.toUpperCase()),extra:MX?(bestOf(r)?.bk||[]):[]});
  const STRIP = [['l5','L5'],['l10','L10'],['l20','L20'],...(COLS?[['h2h','H2H'],['season','SZN']]:[])];
  const STRIP_TITLE = {l5:'Last 5 results at this line',l10:'Last 10 results at this line',l20:'Last 20 results at this line',h2h:"Past meetings with tonight's opponent, at this line",season:"This season's results, at this line"};
  const currentLines = () => liveOf(H.records);
  /* qa-boards-1210 (boards-3): the open tab's own open lines - an extra book's rows (boardSource), else the board's */
  const tabLines = () => isExtra(H.book)||isExchange(H.book)?liveOf(boardSource()):currentLines();
  /* one hit-strip cell: the rate on the cell, the exact counts in its tooltip; a window with fewer games than its size says so there */
  // These are the card's verified past results. Keep them out of the
  // shared model, edge sorting, opponent logs and season filters.
  function researchWindows(r) {
    const p=r.research_sample;
    if(!p||p.line!==r.offer?.line||!Number.isFinite(p.until)||!(C.serverNow()<p.until))return null;
    if(!((r.sport==='tennis'&&p.kind==='player'&&r.view_only)||
        (r.sport==='soccer'&&p.kind==='first_half_starts'&&r.market?.period==='first_half')))return null;
    noteDeadline(p.until);
    return p;
  }
  const shownWindow=(r,w)=>{
    const own=C.tallies(r)[w];
    return own?.n ? own : researchWindows(r)?.[w]||own;
  };
  const challengerHistory=(r,p)=>r.sport==='tennis'&&r.market?.period==='set1'&&p?.kind==='player'&&p.competition==='atp_challenger';
  const historyScope=(r,p)=>challengerHistory(r,p)?'ATP Challenger first sets only. ITF results excluded.':
    p.kind==='player'?'Player history only. Matchup unverified.':'First half in verified starts only.';
  function stripCell(r,w,label) {
    const own=C.tallies(r)[w], alt=!own?.n&&researchWindows(r);
    const t=alt?.[w]||own, side=r.scout.side, opp=r.player.opponent||'this opponent';
    const scope=alt?historyScope(r,alt)+' ':'';
    const what=n=>w==='h2h'?`of the last ${n} ${n===1?'meeting':'meetings'} with ${opp}`:w==='season'?`of ${n} ${t?.season?t.season+' ':''}season ${n===1?'result':'results'}`:`of ${r.history_part?'':'the last '}${n} at this line`;
    if(!t||!t.n) {
      // the shared CS2 pass has not reached this row yet: a quiet placeholder that fills in when it arrives
      if((r.sport==='dota'||w!=='l10'||C.hltvL10?.(r))&&C.hitsPending(r)) return `<span class="h-hit h-hit-wait" role="img" aria-label="${label} loading"></span>`;
      const none=alt?(w==='h2h'?'No verified matchup for this history':'Season sample unavailable'):w==='h2h'?`No past meetings with ${opp} at this line`:w==='season'?'No completed results this season at this line':'No completed results at this line';
      return `<span class="h-hit empty" title="${esc(none)}" aria-label="${label}: ${esc(none)}">—</span>`;
    }
    const few=w[0]==='l'&&t.n<Number(w.slice(1))?` (${t.n} ${t.n===1?'game':'games'} on file)`:'';
    if(!side) {
      const text=`${scope}${t.over} Over, ${t.under} Under, ${t.push||0} pushes ${what(t.n)}${few}`;
      return `<span class="h-hit h-hit-both" title="${esc(text)}" aria-label="${label}: ${esc(text)}">${t.over}-${t.under}</span>`;
    }
    /* ar-1130 (finding D): the rate reads out of DECIDED results (pushes apart), the card's hitFrac rule; pushes only -> '—' */
    const hit=countOf(t,side), dec=decidedOf(t), rate=dec?hit/dec:null;
    const text=`${scope}${hit} ${sideWord(side)} ${what(t.n)}${t.push?` (${hit} of ${dec} decided)`:''}, ${t.push||0} pushes${few}`;
    if(rate==null) return `<span class="h-hit empty" title="${esc(text)}" aria-label="${label}: ${esc(text)}">—</span>`;
    if(P('hit_samples')&&!H.marketRates) {   /* SCOUT_PARITY_HIT_SAMPLES: the sample on the cell ("6/10"), the % in its tooltip */
      const full=`${text} (${Math.round(rate*100)}%)`;
      return `<span class="h-hit h-hit-n h-tone-${Math.min(6,Math.floor(rate*7))}${few?' h-few':''}" style="--hit:${rate.toFixed(3)}" title="${esc(full)}" aria-label="${label}: ${esc(full)}">${hit}/${dec}</span>`;
    }
    return `<span class="h-hit h-tone-${Math.min(6,Math.floor(rate*7))}${few?' h-few':''}" style="--hit:${rate.toFixed(3)}" title="${esc(text)}" aria-label="${label}: ${esc(text)}">${Math.round(rate*100)}%</span>`;
  }
  /* card-and-chips 2026-11-06: a row with no side shows "Over-Under" counts ("3-2"): its phone labels say so ("L5 O-U"); a row with no
     past result in any window (and none still loading) gets no strip line on the phone card at all (h-nohits), not five dashes */
  const stripHtml = r => `<div class="h-strip">${STRIP.map(([w,l])=>`<span class="h-strip-cell h-s-${w}" data-label="${l}${r.scout.side?'':' O-U'}">${stripCell(r,w,l)}</span>`).join('')}</div>`;
  const noHits = r => STRIP.every(([w])=>!shownWindow(r,w)?.n)&&!C.hitsPending(r);
  /* Edge vs break-even (owner 2026-11-05): the row's current Grader chance minus the platform's published per-pick break-even.
     Underdog standard at a 1.0x pick: the gradecore payout table (gradecore/payouts.py, Underdog's published payouts, the server sends
     the value and its source). With the parity payload (r.parity.be: Underdog's table and PrizePicks' help-center table, verified by
     owner sign-off 2026-11-05) the gap is measured against that row's own book break-even, so an unrated PrizePicks row shows its
     points gap too. Goblin / demon / promo lines pay an unpublished multiplier: their cell stays empty.
     A fact about the chance against the payout, not a grade: a held or contained letter does not change it. */
  function edgeValue(r) {
    if(r.scout?.alternate_until!=null||r.scout?.ap&&!['form','books','model+books','model'].includes(r.scout.ap))return null;
    if(typeof notOffered==='function'&&notOffered(r))return null;      /* bug 3: no edge on a side this app does not offer */
    if(P('edge')&&evOf(r))return evOf(r).ev*100;     /* SCOUT_PARITY_EDGE: EV in % only where the slip check rates the line */
    const par=edgeBe(r);
    if(par)return (r.scout.p_side-par.be)*100;      /* not rated: the points gap against this row's own book break-even */
    const s=r.scout, be=COLS?.ud_standard_break_even, mult=s.side?r.offer[s.side]?.payout:null;
    if(r.offer.platform!=='underdog'||r.market.line_type!=='standard'||!s.side||!num(s.p_side)||!num(be)||!num(mult)||Math.abs(mult-1)>1e-9)
      return null;
    return (s.p_side-be)*100;
  }
  const EDGE_WHY=()=>P('edge')?parEdgeWhy():`Grader chance minus the per-pick break-even of an ${COLS?.entry||'Underdog standard 2-pick'} entry`+(num(COLS?.ud_standard_break_even)?` (${(COLS.ud_standard_break_even*100).toFixed(1)}%`+(COLS?.source?`, from Underdog's published payouts${COLS.read_at?' read '+COLS.read_at:''}`:'')+')':'')+', in points. Rows that carry their own book break-even (PrizePicks from its help-center payout table) are measured against it. Goblin, demon and boosted lines publish no fixed per-pick payout, so their cells stay empty.';
  function edgeCell(r) {
    if(P('edge')&&evOf(r))return parEdgeCell(r);     /* otherwise the points gap below, as before */
    const d=edgeValue(r);
    if(d==null){
      const why=notOffered(r)?notOfferedWhy(r):r.market.line_type!=='standard'?'No fixed per-pick payout is published for this line type':!r.scout.side?'No Grader side on this line':'No published per-pick break-even for this line';
      const cause=notOffered(r)?'Side unavailable':!r.scout.side?'No side':r.market.line_type!=='standard'?'Payout varies':'Price needed';
      return `<span class="h-edge empty" data-gap="${cause}" title="${esc(why)}" aria-label="${esc(why)}">—</span>`;
    }
    const par=edgeBe(r), be=par?par.be:COLS.ud_standard_break_even, entry=par?par.entry:(COLS.entry||'Underdog standard')+' entry';
    const why=par&&P('edge')?' · not rated: Grader’s settled results don’t back this chance yet, so no EV is shown':'';
    return `<span class="h-edge${d>0?' positive':''}" title="${esc(`${beChance(r)} against the ${(be*100).toFixed(1)}% break-even of a ${entry}${why}`)}"><b>${d>0?'+':d<0?'−':'±'}${Math.abs(d).toFixed(1)}</b><small>pts</small></span>`;
  }
  /* ---- 4.16 parity helpers: display of the server's numbers only ---- */
  const parOf = r => !unpricedPP(r) && r.parity && typeof r.parity === 'object' && num(r.parity.be) ? r.parity : null;
  // The forecast can use LAN-only form. Sort by the exact last ten the
  // member sees on the row, including the same treatment of pushes.
  function pastEdge(r){
    const p=parOf(r);
    if(!p||!C.hltvL10?.(r))return p?.hit;
    const t=C.tallies(r).l10, side=r.scout?.side;
    if(!t?.n||!['under','over'].includes(side)||!num(t[side]))return null;
    const key=t[side]/t.n-p.be;
    return {hits:t[side],n:t.n,key,below:key<0};
  }
  function unpricedPP(r) { return r.offer?.platform==='prizepicks' && (r.offer.over?.offered!==true || r.offer.under?.offered!==true); }
  /* the server sends ev / band / sizes only for a line the live slip check would rate (CS2, letter not held, half-point line,
     a chance band that passed the settled-results check); every other row keeps the points gap and gets no band */
  const evOf = r => {if(r.scout?.ap||typeof notOffered==='function'&&notOffered(r))return null;const p=parOf(r);return p&&num(p.ev)?p:null;};
  /* the row's own book break-even for the points gap: standard line, Grader side, a chance; never a goblin / demon / promo line */
  const edgeBe = r => {const p=parOf(r), s=r.scout||{};
    if(!p||r.market?.line_type!=='standard'||!s.side||!num(s.p_side))return null;
    if(r.offer?.platform==='underdog'){const m=r.offer[s.side]?.payout;if(!num(m)||Math.abs(m-1)>1e-9)return null;}   /* Underdog: 1.0x picks only */
    return p;};
  const evText = ev => `${ev>0?'+':ev<0?'−':'±'}${Math.abs(ev*100).toFixed(1)}%`;
  const beOdds = p => H.par.odds==='decimal'&&num(p.be_decimal)?p.be_decimal.toFixed(2):num(p.be_american)?(p.be_american>0?'+':'−')+Math.abs(p.be_american):pct(p.be);
  const SIZING=[['quarter','¼ Kelly'],['half','½ Kelly'],['flat','Flat 1%']];
  const sizingLabel = () => (SIZING.find(x=>x[0]===H.par.sizing)||SIZING[0])[1];
  /* SCOUT_PARITY_PREFS: the member's display size for one line, as a share of bankroll or in dollars, never in units (Grader's
     stake on the line stays the only unit figure) */
  function sizeText(p) {
    const v=p.sizes_pct?.[H.par.sizing];
    if(!num(v))return null;
    return num(H.par.bankroll)&&H.par.bankroll>0?'$'+(v/100*H.par.bankroll).toFixed(2):v.toFixed(1)+'% of bankroll';
  }
  function parEdgeWhy() {
    const t=PAR?.break_even||{}, parts=Object.values(t).filter(v=>v&&num(v.be)).map(v=>`${v.entry} needs ${pct(v.be)} a pick`);
    return 'On lines where Grader’s settled results back the chance: average return of one pick against its app’s published payout (Grader chance ÷ break-even − 1).'+(parts.length?' '+parts.join('; ')+'.':'')+' Other lines (not rated yet) show Grader chance minus their app’s break-even, in points. Goblin, demon and boosted lines have no published per-pick payout, so they show —.';
  }
  function parEdgeCell(r) {
    const p=evOf(r);
    if(!p)return `<span class="h-edge empty" title="No published payout for this line, so there is no break-even to measure it against">—</span>`;
    const size=P('prefs')?sizeText(p):null;
    const title=`${beChance(r)} against the ${pct(p.be)} break-even (${beOdds(p)}) of a ${p.entry}: ${evText(p.ev)} average return a pick`+(size?` · ${sizingLabel()}: ${size}`:'');
    const cell=`<span class="h-edge${p.ev>0?' positive':p.ev<0?' negative':''}" title="${esc(title)}" aria-label="${esc('Edge '+title)}"><b>${evText(p.ev)}</b></span>`;
    return P('ev_band')?`<span class="h-edge-wrap">${cell}${bandChip(r)}</span>`:cell;     /* the band sits under the edge when both are on */
  }
  /* SCOUT_PARITY_EV_BAND: Skip below 0 · Marginal 0–3% · Strong 3–6% · Premium 6%+ (the server's band). The letter is unchanged. */
  function bandChip(r) {
    const p=evOf(r);
    if(!p||!p.band)return '';
    return `<span class="h-band h-band-${esc(p.band)}" title="${esc(`${evText(p.ev)} average return against the ${pct(p.be)} break-even of a ${p.entry}. Skip below 0, Marginal 0–3%, Strong 3–6%, Premium 6% or more`)}">${esc(p.band_label)}</span>`;
  }
  /* SCOUT_PARITY_PLAYS: how many current lines each app has on this sport tab (extra books: the shared /book-lines count) */
  function playsCount(id) {
    if(isExchange(id))return H.research.exchange.count(id,visibleSports());
    /* qa-boards-1210 (boards-3) + books-3: the open extra book, once read, counts the lines its tab lists (its count and its board
       agree); when its read is not current (stale, failing ...) it prints no number - "BV 609" beside an empty tab read as broken */
    if(isExtra(id)&&id===H.book&&H.extraState?.book===id&&H.extraState.state!=='loading')return H.extraState.state==='ok'?boardSource().filter(r=>(H.sport==='all'||r.sport===H.sport)&&!C.started(r)&&!unavailableReason(r)).length:additionalCount(id,visibleSports())||null;
    /* a count the server kept from the last good read (named under "kept": bookCount reads it as unknown) prints no number either */
    if(isExtra(id)){const sp=H.sport==='all'?visibleSports():[H.sport],v=sp.map(s=>bookCount(id,s)).filter(Number.isInteger);return v.length?v.reduce((a,b)=>a+b,0):null;}
    if(onFirst())return firstSum(c=>c.books?.[id],s=>currentLines().filter(r=>r.offer.platform===id&&r.sport===s).length);
    return currentLines().filter(r=>r.offer.platform===id&&(H.sport==='all'||r.sport===H.sport)).length;
  }
  function syncPlays() {
    $('hub-platform').querySelectorAll('[data-hub="book"]').forEach(b=>{
      if(b.dataset.id==='all')return;
      if(!b.dataset.base)b.dataset.base=b.getAttribute('aria-label')||b.textContent;
      const n=playsCount(b.dataset.id);let chip=b.querySelector('.h-plays');
      if(n==null){chip?.remove();b.setAttribute('aria-label',b.dataset.base);return;}
      if(!chip){chip=document.createElement('span');chip.className='h-plays';chip.setAttribute('aria-hidden','true');b.appendChild(chip);}
      setText(chip,String(n));b.setAttribute('aria-label',`${b.dataset.base}, ${n} ${n===1?'play':'plays'}`);
    });
  }
  /* start countdown on the game header row and the card; the ticker below keeps it current between board refreshes */
  function countdown(at) {
    const ms=Date.parse(at)-Date.now();
    if(!Number.isFinite(ms)) return '';
    if(ms<=0) return 'Starting';
    const m=Math.floor(ms/60000), d=Math.floor(m/1440), h=Math.floor(m%1440/60), mm=m%60;
    return 'in '+(d?`${d}d ${h}h`:h?`${h}h ${String(mm).padStart(2,'0')}m`:`${Math.max(1,mm)}m`);
  }
  const countdownHtml = r => `<span class="h-countdown${Date.parse(r.event.start_utc)-Date.now()<=3600000?' soon':''}" data-start="${esc(r.event.start_utc)}">${esc(countdown(r.event.start_utc))}</span>`;
  const openPlayers = new Set();
  /* UI_NEXT: one board row per player + stat; its ladder (every line of that prop, by app) opens in place. Open ladders and the
     By prop / By player choice survive repaints and refreshes (display state only). */
  const openLadders = new Set();
  H.groupBy='prop';
  try{if(localStorage.getItem('scout-board-group')==='player')H.groupBy='player';}catch(e){/* storage blocked */}
  const RANKED=new Set(['chance','grade','stake','line','edge','medge','l5','l10','l20','h2h','season','hit']);
  const PAGE_PROPS=50,PAGE_PLAYERS=25;
  /* by player: the member's choice, or a search that lands on a few players (their props together, grouped by stat) */
  const byPlayer=groups=>H.groupBy==='player'||(!!fold(H.q)&&new Set(groups.map(g=>g.player)).size<=3);
  function boardGroups(list){
    const src=liveOf(boardSource()).filter(r=>H.sport==='all'||r.sport===H.sport);
    return groupProps(list,src,RANKED.has(H.sortBy)&&(/edge$/.test(H.sortBy)?'price':'apps'),true);
  }
  /* NBA / NFL faces (audit 2026-11-05): ESPN headshot in a circle with the team logo; esports rows get none */
  const researchSport=r=>r.sport==='soccer'||r.sport==='tennis'||!!R.me.features?.new_sports?.[r.sport];
  const bookOnly=r=>!!contractLife(r.offer.platform)||R.me?.features?.card_lines===true&&['nba','nfl'].includes(r.sport)&&!PICKEM.includes(r.offer.platform)&&!!C.PLATFORMS[r.offer.platform]&&!C.PLATFORMS[r.offer.platform].slip;   /* bl-1222: tracked from the card's Lines block, never a slip leg */
  /* ap-1 (scout.ap): a line graded by the every-prop layer has no saved forecast. et-1: on PrizePicks and Underdog its Add button puts
     it on the slip like any other pick (C.layerLeg; rollback SCOUT_EVERY_TRACK=0 = the button opens the card, as before) */
  const layerLeg=r=>!!C.layerLeg&&C.layerLeg(r);
  const infoOnly=r=>!!r.cs2_research_only||!!r.exchange_only||!layerLeg(r)&&(!!r.inventory_only||!!r.scout?.ap&&!r.extra)||!!contractLife(r.offer.platform)||
    !layerLeg(r)&&researchSport(r)&&r.research_only&&!r.slip_ok&&!notOffered(r)&&!C.oneSided(r);
  const faceOf = (r,size) => C.faceHtml?C.faceHtml(r.sport,{id:r.player.id,key:r.player.key,name:r.player.name,team:r.player.team_abbr||r.player.team,size,cls:'h-face'}):'';
  const kindOf = r => C.lineKind?C.lineKind(r.offer.platform,r.market.line_type):'';
  const boardPlayerKey = r => [r.sport,r.event.id,playerId(r)].join('|');
  /* owner 2026-11-12 ("make sure they all have grades"): a row with no letter says why in a few plain words (the server's hold.short,
     its full sentence in the tooltip); a page or row without the short text keeps the older label */
  const HOLD_SHORT_OF={'Grader grades lines priced near even.':'Priced far from even'};   /* an extra book's cap-3 row carries the sentence only */
  const holdText = s => s.hold?.short || HOLD_SHORT_OF[s.hold?.reason] || 'Research estimate';
  const holdChip = s => `<span class="h-grade-text h-est h-hold-why" style="display:inline-block;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;vertical-align:bottom" title="${esc(s.hold?.reason||'')}">${esc(holdText(s))}</span>`;   /* one line: the row keeps its height */
  /* the letter as on classic: gold for A, gold outline for B; a sub-threshold pick keeps its Lean wording; NBA/NFL letters carry no tag (ct-1b, owner 2026-11-08: released) */
  /* Bug 3 (owner 2026-11-12, "Not offered"): on NBA / NFL, when the app does not offer Grader's side on this line, the row keeps Grader's
     projection, side and chance and shows "Not offered" in place of the letter; no edge, no stake, no add for that side, and the card
     never promotes the other side. When another app lists the EXACT same player, event, stat, period and line with Grader's side
     offered, the row, ladder and card point to it ("Under 8.5 on Underdog") and add it from there; that line keeps its own grade.
     Display and slip eligibility only: the logged grade and the projection are unchanged (the server's slip pool and Auto-build already
     take offered sides only, slip_quality.py). */
  const NOT_OFFERED_SPORTS=['nba','nfl','cs2','lol','soccer','tennis','dota'];
  /* os-3 (owner 2026-12-01 item 4): the server's own fact (scout.offer_fact, offer_sides.py) marks a row with no pick members can take:
     Grader's side not offered, or a one-sided line whose graded side is the offered one while the model favours the side the app
     leaves out (soccer / tennis: "Only Over offered", Model: Under 88.2%). Such a row reads like "Not offered": the model's own
     side and chance, a definite fact, no stake, no add, never "Lean Over" at 11.8%. nfSide = the side that fact is about. */
  const personalSide=r=>!!r?.scout?.personal_side&&!!C.personalSide?.(r);
  const offFact=r=>r&&r.scout&&r.scout.offer_fact&&r.scout.offer_fact.actionable===false&&!personalSide(r)?r.scout.offer_fact:null;
  const nfSide=r=>offFact(r)?.model_side||r.scout.side;
  const nfP=r=>{const f=offFact(r);return f?.chance_withheld?null:f&&num(f.model_p)?f.model_p:disp(r.scout).p_side;};
  const notOffered=r=>!!r&&NOT_OFFERED_SPORTS.includes(r.sport)&&(!r.extra||!!r.extra.graded&&!r.extra.reference_only)&&!C.oneSided(r)&&(r.scout.side==='over'||r.scout.side==='under')&&(!r.offer[r.scout.side]?.offered||!!offFact(r));
  const PICKEM=['prizepicks','underdog'];
  /* qa-boards-1210 (boards-16): a book id that is a sportsbook (not PrizePicks / Underdog, not an extra pick'em book such as Sleeper) */
  const sportsbookId=id=>!!id&&![...PICKEM,'sleeper','dabble','splash','epick','betr','parlayplay'].includes(String(id).split(':').pop().toLowerCase())&&!(EXTRA||[]).some(x=>x.id===id&&x.kind!=='sportsbook');
  function offeredAlt(r) {
    if(!notOffered(r))return null;
    const sd=nfSide(r),p=firstOf(r.sport);
    return (p?[...p.recs.values()]:H.records).find(x=>x!==r&&!x.extra&&PICKEM.includes(x.offer.platform)&&x.offer.platform!==r.offer.platform&&x.sport===r.sport&&playerId(x)===playerId(r)
      &&x.event.id===r.event.id&&x.market.stat===r.market.stat&&x.market.period===r.market.period&&Number(x.offer.line)===Number(r.offer.line)
      &&x.offer[sd]?.offered&&!C.started(x)&&!unavailableReason(x)&&!C.oneSided(x))||null;
  }
  const notOfferedWhy=r=>`${sideWord(nfSide(r))} not offered on ${r.offer.platform_label}`;
  const nfText=r=>offFact(r)?.text||`${sideWord(r.scout.side)} not offered`;     /* the row's definite fact: "Under not offered" / "Only Over offered" */
  const altText=a=>`${sideWord(a.side)} ${a.r.offer.line} on ${a.r.offer.platform_label}`;
  const altBtn=(r,cls='h-alt-add',short=false)=>{const a=offeredAlt(r);if(!a)return '';const t=altText({side:nfSide(r),r:a}),on=C.onSlip(a);
    return `<button class="${cls}${on?' is-on':''}" data-hub="add-alt" data-id="${esc(key(r))}" aria-label="${esc((on?'On slip: ':'Add ')+t)}" title="${esc(`Same player, stat, period and line on ${a.offer.platform_label}, where ${sideWord(nfSide(r))} is offered`)}">${on?(short?'On slip':'On slip ✓'):'+ '+esc(short?(BOOK_SHORT[a.offer.platform]||a.offer.platform_label):'Add '+t)}</button>`;};
  // These probability bands are descriptive. Only the validated grade can rank a pick or authorise a slip.
  function estimateBand(r) {
    const ownBand=C.formBand?.(r);
    if(ownBand)return ownBand;
    const s=r.scout;
    // A policy letter with no recommendation uses the same band as the
    // equivalent saved forecast. Never derive a letter from a UI percentage.
    if(s.ga==='ga-1' && r.slip_ok===false && !r.extra && !s.units && !s.hold &&
       !s.chance_withheld && !s.rotation_split && !s.letter_held &&
       ['over','under'].includes(s.side) && r.offer[s.side]?.offered===true &&
       num(s.p_side) && s.p_side>0.5 && s.p_side<1 && s.offer_fact?.actionable!==false &&
       ['A+','A','A-','B+','B','B-','C+','C','C-'].includes(s.grade))return s.grade;
    if(!r.research_only||r.slip_ok!==false||r.extra||s.grade||s.chance_withheld||s.rotation_split||s.letter_held||s.reliability||
       !['cbb','cfb','nhl','mlb','wnba','valorant','cod'].includes(r.sport)||
       s.hold?.short!=='Model estimate'||!['over','under'].includes(s.side)||r.offer[s.side]?.offered!==true||
       !num(s.p_side)||s.p_side<=0.5||s.p_side>=1||s.offer_fact?.actionable===false||
       !['A+','A','A-','B+','B','Lean'].includes(s.model_grade))return '';
    return s.model_grade;
  }
  function offeredNote(v,r) {
    if(v.kind!=='binary')return "Only Over is offered. The model favors Under, which is unavailable on this line.";
    const triple=r.market.stat_label==='Triple-Double', hits=r.history.l20.over;
    const what=triple?'Triple-double':'Double-double';
    return what+" in "+hits+" of "+v.n+" games. "+(triple
      ? "The form estimate adds half a hit and half a miss."
      : "The form estimate adjusts toward even.")+" Only Over is offered.";
  }
  /* everystake-0101: a line with a side and no letter of its own reads Lean Over / Lean Under, or D when that side is under 50% */
  const SZ={on:()=>!!window.scoutSize?.on(),read:r=>window.scoutSize?.read(r)||null,of:r=>window.scoutSize?.of(r)??null,words:t=>window.scoutSize?window.scoutSize.words(t):t};   /* this file loads before upgrade.js */
  /* everystake-0101: the reading of a line without a model pick (upgrade.js spareRead), and what it rests on */
  const spareOf=r=>{const x=SZ.read(r);return x?.basis?x:null;};
  function spareNote(r,x){
    const w=sideWord(x.side), other=sideWord(x.side==='over'?'under':'over'), line=r.offer.line;
    const only=x.letter==='D'&&r.offer[x.side==='over'?'under':'over']?.offered!==true?`Only the ${w} is offered here. `:'';
    if(x.basis==='projection')return `${only}Projected ${x.proj.toFixed(Math.abs(x.proj)<10?2:1)} against the line of ${line}.`;
    if(x.basis==='games')return `${only}${x.games.over>x.games.under?'Over':'Under'} in ${Math.max(x.games.over,x.games.under)} of the last ${x.games.n} games.`;
    return only?`${only}Grader's model favors the ${other}.`:`The model's chance is higher on the ${w}.`;
  }
  function plainGrade(r,why='') {
    const x=SZ.read(r);if(!x)return '';
    const t=SZ.words(why||r.scout.hold?.reason||'').trim();
    return x.letter==='Lean'?`<span class="h-grade-text sc-lean" title="${esc(t)}">Lean ${sideWord(x.side)}</span>`:`<span class="h-grade h-grade-c" title="${esc(t)}">${esc(x.letter)}</span>`;
  }
  function gradeChip(r, detail=false) {
    const v=C.offeredRead?.(r), s=r.scout;
    if(v){
      const note=SZ.words(offeredNote(v,r)+" Over "+pct(v.p)+". No slip allocation.");
      if(SZ.on()&&v.kind==='binary')return plainGrade(r,note);
      /* audit-cards-1231: a demon line has a chance and a note, never a letter (owner: letters on standard lines only) */
      if(v.kind==='binary')return '<span class="h-model-band h-offered-band" title="'+esc(note)+'" aria-label="'+esc(note)+'">'+'<span class="h-grade-text">No grade</span></span>';
      return '<span class="h-model-band h-offered-band" title="'+esc(note)+'" aria-label="'+esc(note)+'">'+
        (detail?'':'<small>Over only</small>')+'<b'+(/^[ABCD]/.test(v.model_grade)?' class="h-band-'+v.model_grade[0].toLowerCase()+'"':'')+'>'+esc(v.model_grade)+'</b></span>';
    }
    const spare=spareOf(r);if(spare)return plainGrade(r,spareNote(r,spare));
    if(personalSide(r)&&SZ.on()) return plainGrade(r,'Only this side is offered.');
    if(personalSide(r)) return '<span class="h-grade-text" title="Only this side is offered. Personal tracking only.">Track only · 0U</span>';
    if(C.oneSided(r)) return `<span class="h-grade-text h-one-sided">${esc(C.oneSided(r))}</span>`;
    if(notOffered(r)) return `<span class="h-grade-text h-not-offered" title="${esc(notOfferedWhy(r))}">${esc(nfText(r))}</span>`;
    const band=estimateBand(r);
    if(band){
      /* audit-cards-1231: the chance and the note stay on a goblin, demon or alternate line; the letter belongs to the standard line.
         A comparison list writes "alternate" for want of a word (standard_line.py named) */
      if(!r.comparison_only&&/^(?:goblin|demon|alternate|alt)$/.test(r.market?.line_type||'')){
        if(SZ.on())return plainGrade(r,s.validation?.detail);
        const note='No grade on this line. '+(s.validation?.detail||'')+' Stake 0U.';
        return '<span class="h-model-band'+(s.alternate_until!=null?' h-form-band':'')+'" title="'+esc(note)+'" aria-label="'+esc(note)+'"><span class="h-grade-text">No grade</span></span>';
      }
      if(s.alternate_until!=null){
        const title=s.ap==='history'?'Form':'Model';
        const note=title+' '+band+' for '+sideWord(s.side)+'. '+SZ.words(s.validation.detail+' Stake 0U.');
        return '<span class="h-model-band h-form-band" title="'+esc(note)+'" aria-label="'+esc(note)+'">'+
          (detail?'':'<small>'+title+'</small>')+'<b'+(/^[ABCD]/.test(band)?' class="h-band-'+band[0].toLowerCase()+'"':'')+'>'+esc(band)+'</b></span>';
      }
      const desc=SZ.words('Model estimate '+band+' for '+sideWord(s.side)+'. Research only. No stake. '+(s.hold?.reason||''));
      return '<span class="h-model-band" title="'+esc(desc)+'" aria-label="'+esc(desc)+'">'+
        (detail?'':'<small>Model estimate</small>')+'<b'+(/^[ABC]/.test(band)?' class="h-band-'+band[0].toLowerCase()+'"':'')+'>'+esc(band)+'</b></span>';   /* repair-1222: the letter class, so the board draws this chip exactly like a grade chip */
    }
    if(s.hold&&SZ.of(r)!=null) return plainGrade(r);
    if(s.hold) return holdChip(s);
    if(s.letter_held&&s.side) return `<span class="h-grade-text">Lean ${sideWord(s.side)}</span><small class="h-grade-tag rx-unit-tag">${esc(SZ.of(r)??(num(s.units)?s.units:0))}U</small>`;   /* lc-1: held letter (ua-1: its Lean stake) */
    if(s.line_chance&&s.side) return '<span class="h-grade-text h-line-chance" title="Grader\u2019s chance at this line">Chance at this line</span>';   /* short on the row (follow-up 2026-11-06: was cut off); the card keeps the full sentence */   /* audit 2026-11-05: another book's line, same saved distribution */
    /* qa-boards-1210 (boards-21): a published "Lean" never prints bare - "Lean Over" / "Lean Under", as the v3 board (board.js paintStake) writes
       it on the PrizePicks / Underdog rows (extra-book rows, e.g. Bovada, are not in its record map: "Over 51.8% Lean") */
    if(s.grade&&/^lean$/i.test(String(s.grade).trim())&&(s.side==='over'||s.side==='under')) return `<span class="h-grade h-grade-c sc-lean-word">Lean ${sideWord(s.side)}</span>${s.featured?'<small class="h-grade-tag h-best-prop" title="Grader’s best prop for this player in this game (highest chance among the lettered lines)">Best prop</small>':''}`;
    if(s.grade){
      const jump=H.research?.gradeLink?.(r,disp(s).p_side), kind=/^A/.test(s.grade)?'a':/^B/.test(s.grade)?'b':'c';
      const tag=jump?'<a class="h-grade h-grade-'+kind+' rx-grade-link" href="'+esc(jump.url)+'" aria-label="'+esc(jump.label)+'" title="'+esc(jump.label)+'" target="_blank" rel="noopener noreferrer">'+esc(s.grade)+'</a>':
        '<span class="h-grade h-grade-'+kind+'">'+esc(s.grade)+'</span>';
      return `${tag}${s.featured?'<small class="h-grade-tag h-best-prop" title="Grader’s best prop for this player in this game (highest chance among the lettered lines)">Best prop</small>':''}`;   /* bp-1 (NBA_BEST_PROP): display only */
    }
    if(s.side) return `<span class="h-grade-text">Lean ${sideWord(s.side)}</span>`;
    return '';
  }
  /* B2 (audit 2026-11-05): Grader's chance on its side is under what the line needs to pay. The side, its Lean wording and its letter
     stay as published; a muted chip says it is below break-even so the row is not read as a play. Break-even comes from the server
     (Underdog standard per-pick, or the parity break-even of the line); no break-even = no chip. It sits under the Edge figure (in
     the Grader cell when the board has no Edge column), so the row keeps its height. */
  function belowBreakEven(r) {
    const s=r.scout;if(!s.side||!num(s.p_side)||typeof notOffered==='function'&&notOffered(r))return null;
    const d=edgeValue(r);
    /* bug #55: the same break-even edgeValue measured against (rated EV, else the row's own book), as edgeCell names it */
    const par=evOf(r)||edgeBe(r);
    if(d!=null)return d<0?{be:par?par.be:COLS?.ud_standard_break_even,entry:par?par.entry:(COLS?.entry||'Underdog standard')}:null;
    const p=parOf(r);
    return p&&s.p_side<p.be?{be:p.be,entry:p.entry||'entry'}:null;
  }
  function belowChip(r) {
    const b=belowBreakEven(r);if(!b)return '';
    const sh=r.scout.shown,ex=!!(sh&&sh.basis==='excl_push'&&num(sh.p_push));   /* pb-2: = disp(r.scout)!==r.scout, inline (self-contained block) */
    const t=ex?`Counting a push (${pct(sh.p_push)}) as no win, Grader's win chance is under the ${num(b.be)?pct(b.be)+' ':''}break-even of a ${b.entry}`:`Grader chance (model estimate) ${pct(r.scout.p_side)} is under the ${num(b.be)?pct(b.be)+' ':''}break-even of a ${b.entry}`;
    return `<small class="h-below" title="${esc(t)}" aria-label="${esc(t)}">Below break‑even</small>`;
  }
  /* ---- SCOUT_MARKET_EDGE: display of the server's numbers only ---- */
  // The fair prices in rows are computed separately from the extra book quotes.
  // Expiring one extra line must never hide that independent comparison.
  // The server keeps a shared price document for 30s plus at most 60s stale.
  // Never reset this deadline on a retry. Weak keys avoid retaining retired boards.
  const mxEditions=new WeakMap(),mxValidity=new WeakMap();
  // A late HTTP Date cannot rewind a comparison past its own delivery.
  // Honour the board's clock too if it has already reached an expiry.
  const mxNow=clock=>clock?Math.max(C.serverNow(),clock.served+Math.max(0,Date.now()-clock.at)):C.serverNow();
  function mxEdition(s){
    const b=R.boards[s], rows=(b?.first||b)?.recs;
    if(!rows||b.error)return null;
    if(!mxEditions.has(rows))mxEditions.set(rows,{});
    return mxEditions.get(rows);
  }
  function keepPrices(s,d,edition){
    const clock=C.marketReceipt?.(d),made=Date.parse(d?.as_of),now=mxNow(clock);
    const until=Math.min(made+90000,d?.expires_at==null?Infinity:Date.parse(d.expires_at),
      R.boards[s]?.first?.until??Infinity);
    if(!edition||edition!==mxEdition(s)||d?.sport!==s||!(made<=(clock?.served??now)&&now<until)||
      ![d.rows,d.props].every(x=>x&&typeof x==='object'&&!Array.isArray(x)))return false;
    const prev=mxValidity.get(H.mx[s]);
    if(prev&&(made<prev.made||made===prev.made&&edition!==prev.edition&&!H.mx[s].early))return false;
    mxValidity.set(d,{made,until,edition,clock});
    H.mx[s]=d;
    return true;
  }
  function mxDoc(r){
    if(!MX||r.exchange_only)return null;
    const d=H.mx[r.sport],v=mxValidity.get(d);
    const now=mxNow(v?.clock);
    if(!v||!(v.made<=now&&now<v.until)||v.edition!==mxEdition(r.sport)||expiredOffer(r)||C.started(r))return null;
    // started() just checked and indexed the earlier of the lock and start.
    // Neither it nor the offer's own cutoff may pass while the body decodes.
    const until=v.clock?Math.min(v.until,C.lockTime?.(r.event)??Infinity,
      r.offer?.expires_at==null?Infinity:Date.parse(r.offer.expires_at)):v.until;
    if(!(now<until))return null;
    noteDeadline(until,v.clock);
    return d;
  }
  function currentBest(prop,clock){
    if(!prop?.expires_at)return prop||null;
    const now=mxNow(clock), first=Date.parse(prop.expires_at);
    if(!Number.isFinite(first))return null;
    if(now<first){noteDeadline(first,clock);return prop;}
    // Old snapshots without a deadline per quote cannot safely be split.
    if(!Array.isArray(prop.bk)||!prop.bk.some(row=>row[5]?.expires_at))return null;
    const bk=prop.bk.filter(row=>{
      const until=row[5]?.expires_at;
      if(!until)return row[2]!=='dabble';
      const t=Date.parse(until);
      if(!(now<t))return false;
      noteDeadline(t,clock);return true;
    });
    if(!bk.length)return null;
    const has=(book,line,slot)=>bk.some(row=>row[2]===book&&row[1]===line&&(slot==null||row[slot]!=null));
    const choose=(sd,slot)=>[prop[sd],...(prop.after_expiry?.[sd]||[])].find(x=>x&&has(x.book,x.line,slot));
    /* bl-1222: n counts every book on the card; bk lists some of them, so only the books whose quotes ran out come off */
    const left=new Set(bk.map(row=>row[2])), gone=new Set(prop.bk.map(row=>row[2]).filter(b=>!left.has(b))).size;
    return {bk,n:R.me?.features?.card_lines?Math.max(0,prop.n-gone):left.size,ls:(prop.ls||[]).filter(([,line,book])=>has(book,line)),
      over:choose('over',3),under:choose('under',4)};
  }
  function mxRow(r){
    if(unpricedPP(r))return {why:'No published break-even for this pick’s payout.'};
    const o=r.offer,d=mxDoc(r),x=d?.rows?.[o.platform+'|'+o.offer_id],e=x?.evidence;
    const clock=mxValidity.get(d)?.clock;
    if(!e){
      if(x?.until!=null){
        if(!Number.isSafeInteger(x.until)||!(mxNow(clock)<x.until))return null;
        noteDeadline(x.until,clock);
      }
      return x||null;
    }
    const id=[r.sport,o.platform,o.offer_id,o.revision,r.event.id,r.player.key,r.market.stat,r.market.period,o.line];
    const now=mxNow(clock);
    if(!Array.isArray(e.id)||e.id.length!==id.length||!id.every((v,i)=>v!=null&&v===e.id[i])||
       !Number.isSafeInteger(e.at)||!Number.isSafeInteger(e.until)||!(0<e.at&&e.at<=(clock?.served??now)&&now<e.until))return null;
    noteDeadline(e.until,clock);
    return x;
  }
  const mxValue = r => {const v=mxRow(r)?.fav;return v&&num(v.edge)?v.edge*100:null;};
  /* the Edge sort's tie-break: the books' edge on GRADER'S side only. The column's own number is the side the books favour, which can be
     the other side: ranking by it moved a pick up because the books like the opposite of it */
  const mxSide = r => {const s=r.scout?.side,x=mxRow(r),v=x?.fav?.side===s?x.fav:x?.scout?.side===s?x.scout:null;return v&&num(v.edge)?v.edge*100:null;};
  const ptsText = e => `${e>0?'+':e<0?'−':'±'}${Math.abs(e*100).toFixed(1)}`;
  const MX_WHY = () => `The books’ chance for a side with their margin removed (at least ${MX?.min_books||2} books with a current price), minus what one pick needs to break even (${Object.values(MX?.entries||{}).map(e=>`${e.label} ${pct(e.be)}`).join(', ')}), in points. Shown for the side the books favour, and for Grader’s side too when Grader picks the other one. This is the books’ number, not Grader’s grade.`;
  function mxWhy(r) {
    const x=mxRow(r), d=mxDoc(r);
    if(x?.why)return x.why;
    if(d?.why)return d.why;
    if(r.extra||!['prizepicks','underdog'].includes(r.offer.platform))return 'Market edge is measured on PrizePicks and Underdog lines.';
    return 'No sportsbook prices this line right now.';
  }
  const mxSay = v => `the books give the ${sideWord(v.side)} ${pct(v.p)} (${v.books.join(', ')})${num(v.be)?`; ${/^[AEIOU]/i.test(v.entry)?'an':'a'} ${v.entry} needs ${pct(v.be)} a pick, so ${ptsText(v.edge)} points`:'; no published break-even for this payout'}`;
  function mxTitle(r) {
    const x=mxRow(r);if(!x?.fav)return mxWhy(r);
    const scout=x.scout?` For Grader’s side, ${mxSay(x.scout)}.`:x.scout_why&&r.scout.side?` Grader’s side (${sideWord(r.scout.side)}): ${x.scout_why}`:'';
    return `Market edge: ${mxSay(x.fav)}.${scout} The books’ number, not Grader’s grade.`;
  }
  /* one cell: the favoured side's edge (green only when positive; a negative one is shown in plain text, never hidden) and, when Grader
     picks the other side, that side's edge on its own line */
  /* board-first-1222: the short first copy carries the books' numbers for its own lines; any other line waits for the full read */
  const mxWait=r=>{const d=mxDoc(r);return !d||!!d.early&&!d.early.has(C.offerKey(r.offer.platform,r.offer.offer_id));};
  function mxCell(r) {
    if(mxWait(r))return '<span class="h-medge h-medge-wait" aria-hidden="true"></span>';
    const x=mxRow(r), v=x?.fav;
    if(!v||!num(v.edge)){const w=mxWhy(r);return `<span class="h-medge empty" title="${esc(w)}" aria-label="${esc('Market edge: '+w)}">—</span>`;}
    const t=mxTitle(r), sc=x.scout&&num(x.scout.edge)?x.scout:null;
    return `<span class="h-medge-wrap" title="${esc(t)}" aria-label="${esc(t)}"><span class="h-medge${v.edge>0?' positive':''}"><b>${ptsText(v.edge)}</b><small>pts</small></span><small class="h-medge-side">${sideWord(v.side)}</small>${sc?`<small class="h-medge-side h-medge-scout${sc.edge>0?' positive':''}">Grader ${sc.side==='over'?'↗':'↘'}${ptsText(sc.edge)}</small>`:''}</span>`;
  }
  /* wide desktop: the Edge column holds both numbers, each labelled (Grader's edge as before, then the books' edge with an arrow for its
     side), so the board keeps the player's name; the separate Market edge column is used where the Edge column steps aside
     (1101-1280px) and on the phone card's own line */
  function booksLine(r) {
    if(mxWait(r))return '<span class="h-edge-books" aria-hidden="true"></span>';
    const v=mxRow(r)?.fav;
    if(!v||!num(v.edge)){const w=mxWhy(r);return `<span class="h-edge-books empty" title="${esc(w)}" aria-label="${esc('Market edge: '+w)}"><i>Books</i>—</span>`;}
    const t=mxTitle(r);
    return `<span class="h-edge-books" title="${esc(t)}" aria-label="${esc(t)}"><i>Books</i><b class="h-medge${v.edge>0?' positive':''}">${v.side==='over'?'↗':'↘'}${ptsText(v.edge)}</b></span>`;
  }
  /* best line and price per side across every book (Over: the lowest line, then the payout needing the lowest chance; Under: the highest) */
  const propKeyOf = r => [r.event.id,playerId(r),r.market.stat,r.market.period].join('|');
  const bestOf = r => {
    const d=mxDoc(r);
    return currentBest(d?.props?.[propKeyOf(r)],mxValidity.get(d)?.clock);
  };
  /* an exchange's ask is cents on the dollar everywhere on the page, never a bare 0.82 that reads as a payout */
  const askCents = (book,p) => /^0?\.\d+$/.test(String(p??''))&&!PICKEM.includes(book)&&Number(p)>0?+(Number(p)*100).toFixed(1)+'¢':p;
  /* "0.42 / 0.45" is an exchange's bid and ask: cents too, and with one of them missing the other says which it is */
  const pairCents = v => String(v).replace(/^\s*(\S*)\s*\/\s*(\S*)\s*$/,(m,b,a)=>{const c=x=>Number(x)>=0&&Number(x)<=1?+(Number(x)*100).toFixed(1)+'¢':x;return b&&a?c(b)+' / '+c(a):a?'ask '+c(a):b?'bid '+c(b):m;});
  const bestText = (x,sd) => `${sd==='over'?'O':'U'}\u2009${x.line} ${x.short}${x.price?'\u2009'+askCents(x.book,x.price):''}`;   /* thin spaces: the price fits the 90px button */
  const bestSay = (x,sd) => `Best ${sideWord(sd)}: ${x.label} ${x.line}${x.price?` at ${askCents(x.book,x.price)}`:''}${num(x.needs)?` (needs ${pct(x.needs)} a pick)`:''}`;
  /* line discrepancy (owner 2026-10-19, CS2 chip ca84528, now every sport): another book's standard line for the same player, stat and
     game at least gap_min away from this line. Facts only: which line is easier depends on the side; payouts can differ. */
  function gapOf(r) {
    /* on the pick'em lines a member enters (PrizePicks, Underdog, Sleeper, Dabble), as the CS2 chip; never on an exchange's ladder rung */
    const pickem=['prizepicks','underdog'].includes(r.offer.platform)||r.extra?.kind==='pickem';
    const b=bestOf(r), L=Number(r.offer.line);if(!pickem||!b||r.market.line_type!=='standard'||!Number.isFinite(L))return null;
    // An empty price string means listed. A null cell means the app does not offer this side.
    const sides=r.scout.side?[r.scout.side]:['over','under'];
    if(sides.some(s=>!r.offer[s]?.offered))return null;
    const lines=(b.ls||[]).filter(([,line,book])=>{
      const pair=b.bk?.find(([,ln,bk])=>bk===book&&ln===line);
      return pair&&sides.every(s=>pair[s==='over'?3:4]!=null);
    });
    let far=null;
    for(const [label,line,book] of lines){if(book===r.offer.platform)continue;const d=Number(line)-L;
      const app=['prizepicks','underdog'].includes(book);   /* at an equal distance, the other pick'em app first (as the CS2 chip) */
      if(Math.abs(d)>=(MX.gap_min||1)-1e-9&&(!far||Math.abs(d)>Math.abs(far.d)+1e-9||(Math.abs(d)>Math.abs(far.d)-1e-9&&app&&!far.app)))far={label,line,book,d,app};}
    return far?{...far,all:lines}:null;
  }
  /* ui-1209: bump (owner term, memory bumps-and-line-gaps: the line moved from where the app opened it) - direction, size and the
     opening line, from the record's own offer.moved_from (the app's opening line, workspace_api board record). A fact about the line,
     no colour for good or bad: which way is easier depends on the side. Nothing when the line never moved. */
  function bumpHtml(r) {
    const f=r&&r.offer?r.offer.moved_from:null, L=Number(r?.offer?.line), F=Number(f);
    if(f==null||!Number.isFinite(L)||!Number.isFinite(F)||L===F)return '';
    const up=L>F, amt=+Math.abs(L-F).toFixed(2), t=`Bump: ${r.offer.platform_label||'the app'} opened this line at ${f} and moved it ${up?'up':'down'} ${amt} to ${r.offer.line}`;
    return `<span class="h-bump ${up?'up':'down'}" title="${esc(t)}" aria-label="${esc(t)}"><i aria-hidden="true">${up?'▲':'▼'}</i>${esc(amt)}<small>from ${esc(f)}</small></span>`;
  }
  function gapChip(r) {
    const g=gapOf(r);if(!g)return '';
    const sd=r.scout.side, easier=sd?` For the ${sideWord(sd)}, the ${sd==='over'?'lower':'higher'} line is the easier one; payouts can differ.`:' For an Over the lower line is the easier one, for an Under the higher one; payouts can differ.';
    const tip=`Line discrepancy: ${g.label} lists ${g.line} for the same player, stat and ${['cs2','lol'].includes(r.sport)?'maps':'game'}, ${+Math.abs(g.d).toFixed(1)} ${g.d>0?'higher':'lower'} than this line. Lines now: ${g.all.map(x=>x[0]+' '+x[1]).join(' · ')}.${easier}`;
    return `<span class="h-gap" title="${esc(tip)}" aria-label="${esc(tip)}" tabindex="0">≠ ${esc(g.label)} ${esc(g.line)}</span>`;
  }
  /* the board's market-edge doc per sport, read with the board (one shared server build per sport every 30 s); a failed read keeps
     the last good copy (transient-failure rule) */
  /* bandwidth 2026-11-13: the market-edge docs (NBA / NFL ~63 KB each) are read only while something on screen shows them: the board
     section or an open card. Coming back to the board reads them again when they are older than a minute. */
  const edgeVisible = () => H.section==='board'||cardOpen();
  const mxBoardAt=new Map();
  function edgeIfStale(sports=visibleSports(),force=false) {
    if(!MX||!edgeVisible())return;
    // Prices can expire while an empty sport is off screen. Its last read
    // time alone cannot suppress the first check when it becomes active.
    const old=sports.filter(s=>!boardRequests.has(s)&&priceVisible(s)&&
      (force||mxRetry.get(s)?.due||mxBoardAt.get(s)!==R.boards[s]?.at||Date.now()-(H.mxAt[s]||0)>60000||
        !H.mx[s]&&!mxRetry.has(s)&&!mxBusy.has(s)));
    if(old.length)loadMarketEdge(old,force);
  }
  /* speed-1217: one read per sport at a time. A read asked for while an older one is still on its way (the board just changed) is not
     dropped: it goes out the moment that one lands, so the books' lines are never left at the older copy */
  const mxBusy=new Set(),mxNext=new Set(),mxQueued=new Set(),mxRetry=new Map();
  // A search can narrow All while a cold read is waiting for its slot.
  // Use only a full paint of this exact edition. A team/price filter, a
  // first page or an open card can need data outside the matching rows.
  const mxUnmatched=new Map(),mxDeferred=new Set();
  function priceSearch(rows){
    if(!MX)return;
    mxUnmatched.clear();
    if(H.q&&H.sport==='all'&&H.book==='all'&&!H.shown&&!H.research?.active()&&H.view!=='games'){
      for(const s of visibleSports()){
        const b=R.boards[s];
        if(!b?.first&&!b?.comparisonRows?.length&&!b?.exchangeRows?.length&&!b?.novigRows?.length)
          mxUnmatched.set(s,mxEdition(s));
      }
      for(const r of rows)mxUnmatched.delete(r.sport);
    }
    for(const s of mxDeferred)if(!mxUnmatched.has(s)&&priceVisible(s)&&!boardRequests.has(s)){
      mxDeferred.delete(s);
      edgeIfStale([s]);
    }
  }
  function priceVisible(s){
    // All includes unread and empty sports. Check again when a price slot
    // opens, keeping the first board, individual books and open cards eligible.
    const b=R.boards[s],empty=H.sport==='all'&&H.book==='all'&&(b?.first||b)?.recs?.size===0&&
      !b.exchangeRows?.length&&!b.novigRows?.length&&!b.comparisonRows?.length;
    return isOpen()&&!document.hidden&&(H.section==='board'&&!empty&&visibleSports().includes(s)||
      cardOpen()&&H.detail?.startsWith(s+'|')&&allowed().includes(s));
  }
  function retryPrice(s,error){
    if(error?.status>=400&&error.status<500&&![408,429].includes(error.status)){
      mxRetry.set(s,{}); // no automatic retry on a refused read
      delete H.mx[s];
      if(H.section==='board')paintBoardSoon();
      if(cardOpen()&&H.cardTab==='lines')paintDetail();
      return;
    }
    const n=mxRetry.get(s)?.n||0;
    const delay=n<3?5000*2**n+Math.random()*500:0;
    const state={n:Math.min(3,n+1),at:Math.max(error?.retryAt||0,Date.now()+delay)};
    mxRetry.set(s,state);
    if(n>=3)return; // only a normal board read can start a new check now
    state.timer=setTimeout(function retry(){
      if(mxRetry.get(s)!==state)return;
      if(state.at>Date.now()){
        state.timer=setTimeout(retry,Math.min(2147483600,state.at-Date.now()));
        return;
      }
      state.due=true;
      if(priceVisible(s)&&!boardRequests.has(s))loadMarketEdge([s]);
    },Math.min(2147483600,state.at-Date.now()));
  }
  function resumePrices(){
    if(!MX||document.hidden||!isOpen())return;
    // A starred player's card can be open over a different sport or page.
    const due=[],targets=new Set(visibleSports());
    if(cardOpen()&&H.detail)targets.add(H.detail.split('|',1)[0]);
    for(const s of targets){
      if(!priceVisible(s)||boardRequests.has(s)||mxBusy.has(s)||mxQueued.has(s))continue;
      const wait=mxRetry.get(s),v=mxValidity.get(H.mx[s]);
      if(wait?wait.due:!v||mxNow(v.clock)>=v.until)due.push(s);
    }
    if(due.length)loadMarketEdge(due);
  }
  function expireMarketPrices(){
    const due=[];
    for(const [s,d] of Object.entries(H.mx)){
      const v=mxValidity.get(d);
      if(!v||mxNow(v.clock)<v.until)continue;
      delete H.mx[s];
      if(priceVisible(s)&&!mxBusy.has(s)&&!mxQueued.has(s)&&!mxRetry.has(s)&&!boardRequests.has(s))due.push(s);
    }
    if(due.length)loadMarketEdge(due);
  }
  async function loadMarketEdge(sports,force=false){
    if(!MX)return;
    if(force||H.sport!=='all'||H.q||cardOpen())readPrice.drain(force);
    const tasks=[];
    for(const s of sports){
      if(['soccer','tennis'].includes(s)&&!R.me?.features?.card_lines)continue;
      const wait=mxRetry.get(s);
      if(wait?.at>Date.now()||mxQueued.has(s))continue;
      if(mxBusy.has(s)){mxNext.add(s);continue;}
      mxQueued.add(s);
      tasks.push(readPrice(s,async()=>{
        mxQueued.delete(s);
        if(!priceVisible(s)||boardRequests.has(s))return false;
        if(!force&&!wait&&!H.mx[s]&&!mxBoardAt.has(s)&&H.q&&H.sport==='all'&&H.book==='all'&&
           !cardOpen()&&mxUnmatched.has(s)&&mxUnmatched.get(s)===mxEdition(s)){
          mxDeferred.add(s);
          return false;
        }
        mxDeferred.delete(s);
        if(wait){clearTimeout(wait.timer);wait.due=false;}
        const edition=mxEdition(s);
        if(!edition)return false;
        H.mxAt[s]=Date.now();mxBoardAt.set(s,R.boards[s]?.at);mxBusy.add(s);
        try{
          const d=await api('market-edge?sport='+encodeURIComponent(s));
          if(!keepPrices(s,d,edition)){
            if(!mxNext.has(s)){
              // A changed board can get the previous, still cached answer.
              // Wait for its ordinary server cache window before checking again.
              const prev=mxValidity.get(H.mx[s]);
              const left=prev&&prev.edition!==edition&&Date.parse(d?.as_of)===prev.made?
                Math.max(0,prev.made+30000-C.serverNow()):0;
              retryPrice(s,{retryAt:Date.now()+left});
            }
            return false;
          }
          mxRetry.delete(s);
          if(H.section==='board'&&H.sport===s)paintBoardSoon();
          if(cardOpen()&&H.cardTab==='lines'&&H.detail?.startsWith(s+'|'))paintDetail();
          return true;
        }catch(e){
          mxNext.delete(s);
          readPrice.busy(e,e?.doc?.error==='market_edge_unavailable'?s:null);
          retryPrice(s,e);
          return false;
        }finally{
          mxBusy.delete(s);
          if(mxNext.delete(s)&&priceVisible(s))queueMicrotask(()=>loadMarketEdge([s]));
        }
      },!force&&!wait));
    }
    const res=await Promise.allSettled(tasks);
    if(H.section==='board'&&H.sport==='all'&&res.some(x=>x.value))paintBoardSoon();
  }
  /* ---- Dota model estimates (SCOUT_DOTA_FORECAST_SHOW; the server sends r.dota_estimate and doc.dota only with it on). The label is
     the gradecore Dota policy's ("Model estimate"): chances for the OFFERED side(s) at the exact line, never a side, a letter, a Lean,
     a stake or an add. Validation progress never shows here (owner tools only). ---- */
  const dotaChances = e => ['over','under'].filter(sd=>num(e?.chances?.[sd]));
  function dotaCell(r) {
    const e=r.dota_estimate, sides=dotaChances(e), one=sides.length===1;
    return `<div class="h-scout h-dota-cell"><div class="h-direction-options" aria-label="${one?'Model estimate for the offered side':'Model estimates for both sides'}">${sides.map(sd=>`<span>${sideWord(sd)} <b>${pct(e.chances[sd])}</b></span>`).join('')}${one?`<span class="h-one-side">${sideWord(sides[0])} only</span>`:''}</div><div class="h-scout-grade"><span class="h-grade-text h-est" title="${esc(e.explanation)}">${esc(e.label)}</span></div></div>`;
  }
  const signed = v => (v>0?'+':v<0?'−':'')+Math.abs(Math.round(v)).toLocaleString('en-US');
  const ROLE_OF = {1:'Carry',2:'Mid',3:'Offlane',4:'Soft support',5:'Hard support'}, LANE_OF = {safe:'Safe lane',mid:'Mid lane',off:'Off lane'};
  function dotaEstimateHtml(r,e,side) {
    const stat=esc((r.market.stat_label||'').replace(/^MAPS? [\d-]+ /i,'').toLowerCase()), line=esc(r.offer.line), sides=dotaChances(e);
    const tile=(b,label,small='')=>`<div class="h-tile"><b>${b}</b><span>${label}</span>${small?`<small>${small}</small>`:''}</div>`;
    const range=Array.isArray(e.range80)?`${esc(e.range80[0])}–${esc(e.range80[1])}`:'—';
    const tiles=sides.map(sd=>tile(pct(e.chances[sd]),`${sideWord(sd)} ${line}`,'Chance, decided result'))
      .concat([tile(num(e.projection)?f1(e.projection):'—','Average',stat),tile(num(e.median)?esc(e.median):'—','Median',stat),tile(range,'80% range',stat)])
      .concat(num(e.p_push)&&e.p_push>0?[tile(pct(e.p_push),`Push at ${line}`,'Kept separate')]:[])
      .concat(num(e.p_void)&&e.p_void>=0.001?[tile(pct(e.p_void),'Void chance','A scoped map not played')]:[]);   /* any scope (Map 3 most of all) */
    const reasons=(e.reasons||[]).map(x=>`<li>${esc(x.label)} <b>${esc(x.value)}</b> <span class="h-dota-eff ${x.effect>0?'up':'down'}">${x.effect>0?'+':'−'}${esc(Math.abs(x.effect).toFixed(1))} ${stat}</span></li>`).join('');
    const ln=e.lane, who=ps=>(ps||[]).map(p=>`${esc(p.nickname||'Unknown')}${ROLE_OF[p.role]?` <small>${ROLE_OF[p.role]}</small>`:''}`).join(', ');
    const lane=ln&&ln.lane?`<section class="h-stat-group"><h5>Lane matchup</h5><dl>
        <div><dt>Expected lane</dt><dd>${esc(LANE_OF[ln.lane]||ln.lane)}${ln.opposing_lane?` vs ${esc(LANE_OF[ln.opposing_lane]||ln.opposing_lane)}`:''}</dd></div>
        <div><dt>Lane partner</dt><dd>${ln.partners?.length?who(ln.partners):'None (solo lane)'}</dd></div>
        <div><dt>Opposite lane</dt><dd>${ln.opponents?.length?who(ln.opponents):'—'}</dd></div>
        ${num(ln.pred_gold_diff10)?`<div><dt>Predicted lane gold at 10:00 <small>${ln.gold_diff_consumed?'used in this estimate':'context, not used in this estimate'}</small></dt><dd>${signed(ln.pred_gold_diff10)}${num(ln.sd_gold_diff10)?` ± ${Math.round(ln.sd_gold_diff10).toLocaleString('en-US')}`:''}</dd></div>`:''}
      </dl><p class="h-history-note">${ln.basis==='confirmed'?'Lanes confirmed.':'Lanes from listed positions.'} Predictions use past games only.</p></section>`:'';
    const note=sides.length===1?`<p class="h-history-note">${esc(r.offer.platform_label||'This app')} lists ${sideWord(sides[0])} only on this line: its chance is information, not a pick.</p>`:'';
    /* dota-grades-on-1211: a lettered estimate (e.letter) keeps these numbers under the "Model estimate" heading; its letter, side and
       stake are in the card's decision strip like every other graded line, so no withheld sentence and no "information, not a pick" note */
    const head=e.letter?'Model estimate':e.label;
    return `<section class="h-dota-est" aria-label="${esc(head)}"><div class="h-sec-head"><h4>${esc(head)}</h4><small>${esc(r.market.period_label||'')}</small></div>
      <div class="h-history-summary">${tiles.join('')}</div>
      ${e.letter?'':`<p class="h-dota-explain">${esc(e.explanation)}</p>${note}`}
      <p class="h-history-note">${num(e.p_void)?'Chances are for a decided result with every scoped map played; a push and a void are shown apart.':'Chances are for a decided result with every scoped map played.'}</p>
      <div class="h-stat-groups">${reasons?`<section class="h-stat-group"><h5>What moved this estimate most</h5><ul class="h-dota-reasons">${reasons}</ul><p>Each figure: how much this input moves the estimate compared with a typical value for it.</p></section>`:''}${lane}${(e.not_used||[]).length?`<section class="h-stat-group"><h5>Not used in this estimate</h5><p>${(e.not_used||[]).map(esc).join(' · ')}</p></section>`:''}</div></section>`;
  }
  function dotaHtml(r,doc,side) {
    const d=doc?.dota;
    if(r.sport!=='dota'||!d)return '';
    return d.estimate?dotaEstimateHtml(r,d.estimate,side):'';   /* no estimate: main's card, no status label (owner rule: hide, don't label); player data: main's dotaDataHtml */
  }
  /* ONE Grader cell: side, chance and the letter (or Lean Over/Under) together. No published side = both chances, no side shown */
  function pairedForm(r) {
    const f=r?.pair_form,s=r?.scout;
    const historyOnly=r?.sport==='nfl'&&s?.ga==='ga-1'&&s.ap==='usual'&&s.grade==='Lean'&&
      s.units===0&&s.units_model===0&&s.no_stake==='pair_research'&&!s.hold&&r.view_only===true;
    if(!f||f.model!=='paired-p1'||!r.inventory_only||r.slip_ok!==false||!r.research_only||
       r.offer?.platform!=='prizepicks'||s?.chance_withheld||(!historyOnly&&(s?.grade||s?.side))||num(s?.projection)||
       !num(f.projection)||!num(f.valid_until)||C.serverNow()>=f.valid_until*1000||
       !Array.isArray(f.components)||f.components.length!==2||
       f.components.some(c=>!c||!num(c.mean)||!Number.isInteger(c.n)||c.n<3||c.n>20||!c.name||!c.team)||
       Math.abs(f.components[0].mean+f.components[1].mean-f.projection)>.00001)return null;
    if(historyOnly){
      const team=t=>t==='JAC'?'JAX':t, o=r.offer, m=r.market;
      if(!o.offer_id||!o.revision||!r.event?.id||!num(o.line)||f.line!==o.line||
         f.offer_id!==o.offer_id||f.revision!==o.revision||f.event!==r.event.id||f.market!==m?.stat||
         m?.period!=='full_game'||r.stale||r.price_pending||r.event.status!=='scheduled'||
         !(Date.parse(r.event.lock_utc||r.event.start_utc)>C.serverNow())||
         o.over?.offered!==true||o.under?.offered!==true||
         f.components.map(c=>c.name).join(' + ')!==r.player?.name||
         f.components.map(c=>team(c.team)).join('/')!==String(r.player.team||'').split('/').map(team).join('/'))return null;
    }
    return f;
  }
  function pairedBreakdown(r) {
    const pair=pairedForm(r);
    if(!pair)return '';
    const verified=r.sport==='nfl'&&r.scout?.ap==='usual';
    const rows=pair.components.map(p=>'<li><div><b>'+esc(p.name)+'</b><small>'+esc(p.team)+' · '+esc(p.n)+' games</small></div><strong>'+esc(p.mean.toFixed(2))+'</strong></li>').join('');
    return '<section class="h-pair-form" aria-label="Two-player form"><h4>Two-player form</h4><p>'+esc(r.market.stat_label)+' · Full game</p><ul>'+rows+'</ul>'+
      '<div class="h-pair-total"><span>'+(verified?'Verified history':'Form total')+'</span><strong>'+esc(pair.projection.toFixed(2))+'</strong></div>'+
      (verified?'<p>Weighted averages from verified games only. This sum carries no stake.</p></section>':
        '<p>Recent games count more for each player. The sum shows past form only. No grade or stake.</p></section>');
  }
  window.GraderPairForm=Object.freeze({read:pairedForm,detail:pairedBreakdown});
  function historyProjection(r, boardValue=false) {
    const duo=pairedForm(r);
    if(duo&&r.sport==='nfl'&&r.scout?.ap==='usual')return '<span class="h-history-projection" title="Sum of two weighted averages from verified games. No stake.">'+esc(duo.projection.toFixed(2))+'<small>History only</small></span>';
    if(duo)return '<span class="h-history-projection" title="Sum of two player form estimates. No grade.">'+esc(duo.projection.toFixed(2))+'<small>Form total</small></span>';
    const p=r.point_estimate;
    if(!p||r.scout?.chance_withheld||num(r.scout?.projection)||r.dota_estimate||!num(p.projection))return '';
    if(r.scout?.side){
      // A separate exact-line probability can arrive after the verified
      // history estimate. Show form in the board's number column only.
      // Keep scoutCell and the decision panel on the original standard-line hold.
      const s=r.scout, o=r.offer, e=r.event;
      if(!boardValue||!r.price_ladder_only||!r.research_only||!r.view_only||r.slip_ok!==false||
         s.hold?.code!=='std_line'||s.grade||s.units!==0||s.units_model!==0||!['books','model'].includes(s.ap)||
         o?.platform!=='prizepicks'||!o[s.side]?.offered||!['goblin','demon'].includes(r.market?.line_type)||
         p.model!=='history-p1'||!Number.isInteger(p.n)||p.n<3||p.n>20||r.state?.kind!=='ok'||r.stale||r.price_pending||
         e?.status!=='scheduled'||!num(r.inventory_until))return '';
      const now=C.serverNow();
      if(!(now<r.inventory_until*1000&&now<Date.parse(e.start_utc)&&now<Date.parse(e.lock_utc||e.start_utc))||
         (r.history_until!=null&&!(num(r.history_until)&&now<r.history_until*1000)))return '';
    }
    const prior=p.previous_clubs_only===true;
    const qbWork=r.sport==='cfb'&&p.model==='cfb-usage-form-1';
    return '<span class="h-history-projection" title="'+(qbWork?'QB workload projection':prior?'Previous teams only':'Recent form projection')+', '+esc(p.n)+' results. No grade.">'+
      esc(p.projection.toFixed(Math.abs(p.projection)<10 ? 2 : 1))+'<small>'+(qbWork?'Workload':prior?'Prior team':'Form')+'</small></span>';
  }
  // A sport-wide prior can share a row with a separate, verified player log.
  // The displayed percent belongs to the prior even when that log expires.
  function tennisBase(r) {
    const s=r?.scout;
    return r?.sport==='tennis' && r.view_only===true && r.research_only===true && r.slip_ok===false &&
      s?.ap==='usual' && s.no_stake==='missing_history' && s.read_rev==='history-only' &&
      s.validation?.kind==='every_prop' && s.validation.label==='Tennis baseline' &&
      s.grade==='Lean' && s.side && !s.forecast_at && !s.chance_withheld && !s.hold &&
      s.projection==null && s.units===0 && num(s.p_side);
  }
  function scoutCell(r) {
    if(r.scout?.alternate_until!=null||r.scout?.exchange_until!=null||r.scout?.donor_until!=null)C.formExpiry(r);
    const v=C.offeredRead?.(r), s=r.scout;
    if(v)return '<div class="h-scout h-offered-cell"><div class="h-direction over"><b>Over only</b><span>'+pct(v.p)+'</span></div><div class="h-scout-grade">'+gradeChip(r)+'</div></div>';
    if(r.cs2_research_only)return '<div class="h-scout"><div class="h-direction-options"><span>View only</span></div><div class="h-scout-grade">'+holdChip(s)+'</div></div>';
    if(r.exchange_only&&!s.ap)return '<div class="h-scout"><div class="h-direction-options"><span>'+esc(r.comparison_only?H.research.exchange.quoteUnit(r):'Contract ask')+'</span></div><div class="h-scout-grade"><span class="h-grade-text">View only</span></div></div>';
    if(r.dota_estimate&&!s.side)return dotaCell(r);   /* SCOUT_DOTA_FORECAST_SHOW: the offered side(s) chance as information, never a pick; a lettered / Lean Dota row (dota-grades-on-1211: scout.side set) reads like every other graded row below */
    /* an extra book's line with no saved chance: the cell stays empty (no status sentence, owner rule 2026-10-16); with both chances
       it reads like any other row without a side */
    /* DraftKings (PR #66, reported odds without a side): the Grader cell's own parts - the prices where a chance sits, and the small-caps
       note where "Research estimate" sits on any other view-only row (owner 2026-11-12: "looks like the other ones") */
    /* owner 2026-11-13: a DraftKings line with Grader's saved grade at the exact same line reads like every other book (below); the
       reported-odds cell is left only for a line with no saved chance */
    if(r.extra?.reference_only&&!s.side&&!(num(s.p_over)&&num(s.p_under)))return `<div class="h-scout"><div class="h-direction-options" aria-label="Reported odds"><span>Odds <b>${esc(reportedOdds(r)||'not supplied')}</b></span></div><div class="h-scout-grade"><span class="h-grade-text h-reported">${r.offer?.price_side_known?'Reference':'Reference · side not supplied'}</span></div></div>`;
    if((r.format_note||r.forecast_pending)&&s.hold) {
      const avail=r.offer.over?.offered===false?'Under only':r.offer.under?.offered===false?'Over only':'Research';
      return '<div class="h-scout"><div class="h-direction-options"><span>'+avail+'</span></div><div class="h-scout-grade">'+holdChip(s)+'</div></div>';
    }
    if(s.reliability && s.chance_withheld) {
      return '<div class="h-scout"><div class="h-direction-options"><span>'+esc(s.offer_fact?.text||'No pick')+'</span></div><div class="h-scout-grade">'+holdChip(s)+'</div></div>';
    }
    if(r.price_pending && num(s.projection)) {
      const offered = r.offer.over?.offered===false ? 'Under only' : r.offer.under?.offered===false ? 'Over only' : 'Model estimate';
      return '<div class="h-scout"><div class="h-direction-options"><span>'+offered+'</span></div><div class="h-scout-grade">'+holdChip(s)+'</div></div>';
    }
    if(historyProjection(r)&&!(r.sport==='nfl'&&s.ap==='usual'&&pairedForm(r))) {
      const only=C.oneSided(r)||(r.offer.over?.offered!==false&&r.offer.under?.offered===false?'Over only':r.offer.over?.offered===false&&r.offer.under?.offered!==false?'Under only':'');
      return '<div class="h-scout h-form-research"><div class="h-direction-options"><span>'+esc(only||(pairedForm(r)?'Two players':r.point_estimate?.previous_clubs_only?'Prior team':'Form only'))+'</span></div><div class="h-scout-grade"><span class="h-grade-text">No grade</span></div></div>';
    }
    if(r.extra&&!s.side&&!(num(s.p_over)&&num(s.p_under)))return '';
    if(C.oneSided(r)) return `<div class="h-scout"><div class="h-direction-options" title="${esc(C.oneSidedNote(r))}"><span class="h-one-sided">${esc(C.oneSided(r))}</span></div></div>`;
    if(s.side&&notOffered(r)){const a=offeredAlt(r),ms=nfSide(r),mdl=offFact(r)?.kind==='model_side_not_offered';return `<div class="h-scout h-scout-nf"${mdl?` aria-label="${esc(offFact(r).label||'')}"`:''}><div class="h-direction ${ms}"><b>${mdl?'Model: ':''}${ms==='over'?'↗ Over':'↘ Under'}</b>${s.chance_withheld||!num(nfP(r))?'':`<span>${pct(nfP(r))}</span>`}</div><div class="h-scout-grade">${gradeChip(r)}</div>${a?`<small class="h-alt-note">${esc(altText({side:ms,r:a}))}</small>`:''}</div>`;}
    if(tennisBase(r))return `<div class="h-scout"><div class="h-direction ${s.side}"><span aria-label="Tennis baseline ${pct(disp(s).p_side)}"><small>Baseline</small><br>${pct(disp(s).p_side)}</span></div><div class="h-scout-grade">${gradeChip(r)}</div></div>`;
    if(s.side) return `<div class="h-scout"><div class="h-direction ${s.side}"><b>${s.side==='over'?'↗ Over':'↘ Under'}</b>${s.chance_withheld?'':chanceSpan(s,disp(s).p_side,'span','','Grader chance (model estimate)')}</div><div class="h-scout-grade">${gradeChip(r)}${P('ev_band')&&!(P('edge')&&H.showEdge)?bandChip(r):''}</div>${H.showEdge?(NEXT?belowChip(r).replace('class="h-below"','class="h-below h-below-alt"'):''):belowChip(r)}</div>`;   /* UI_NEXT: where the redesign hides the Edge column (phone, card open, narrow desktop) the Grader cell carries the same chip; CSS shows one of the two */
    const both=num(s.p_over)&&num(s.p_under);
    /* H16: a line its app offers on one side only shows that side's chance, as the card does ("Over only") */
    /* os-3: no Grader side, one side priced, the model's own chances favour the other: the model's real estimate, never the offered side's chance */
    if(offFact(r))return `<div class="h-scout h-scout-nf" aria-label="${esc(offFact(r).label||'')}"><div class="h-direction-options"><span>Model: ${sideWord(nfSide(r))}${s.chance_withheld||!num(nfP(r))?'':` <b>${pct(nfP(r))}</b>`}</span><span class="h-one-side">${esc(offFact(r).text)}</span></div>${s.hold?`<div class="h-scout-grade">${holdChip(s)}</div>`:''}</div>`;
    const oo=r.offer.over?.offered!==false,uo=r.offer.under?.offered!==false,one=oo!==uo,d=disp(s);
    return `<div class="h-scout"><div class="h-direction-options" aria-label="${one?'Model probability for the offered side':'Model probabilities for both sides'}">${both?(one?`<span>${oo?'Over':'Under'} ${chanceSpan(s,oo?d.p_over:d.p_under,'b')}</span><span class="h-one-side">${oo?'Over':'Under'} only</span>`:`<span>Over ${chanceSpan(s,d.p_over,'b')}</span><span>Under ${chanceSpan(s,d.p_under,'b')}</span>`):s.hold?.short||!OLD_LABELS?'':/* ml-1204 legacy */'<span>Forecast pending</span>'/* /ml-1204 legacy */}</div>${s.hold?`<div class="h-scout-grade">${holdChip(s)}</div>`:''}</div>`;
  }
  const dkOdds=p=>{
    const fmt=n=>n>0?'+'+n:String(n);
    const listed=(p.reported_prices||[]).filter(n=>Number.isInteger(n)&&Math.abs(n)>=100);
    if(p.price_side_known===true){
      const parts=['over','under'].filter(sd=>listed.includes(p['price_'+sd])).map(sd=>sideWord(sd)+' '+fmt(p['price_'+sd]));
      if(parts.length)return parts.join(' / ');
    }
    return listed.map(fmt).join(' / ');
  };
  const reportedOdds = r => dkOdds(r.offer);
  // The mobile fallback, sibling offers and desktop summaries all need the
  // same live-side check. A numeric last quote can outlive its listing.
  function quoteSide(q,sd) {
    const o=q.offer, v=o[sd];
    const paused=x=>x.suspended||x.locked||x.closed||x.status&&/^(paused|suspended|locked|closed|inactive|expired|withdrawn)$/i.test(x.status);
    return v?.offered===true&&!paused(v)&&!paused(o)&&!unavailableReason(q)?v:null;
  }
  // The number on an additional pick'em app can be a percent, a provider's
  // own price, or a multiplier. None of these is an American sportsbook price.
  function appPriceTerm(x,o,short=false) {
    if(x.price_chance)return num(o.price)&&o.price>0&&o.price<1?(short?'':'implied ')+(o.price*100).toFixed(1)+'%':'';
    if(x.price_comparable===false)return num(o.price)?(short?'':(x.price_label||'App price')+' ')+o.price.toFixed(2):'';
    return num(o.payout)&&o.payout>1?o.payout.toFixed(2)+'x':'';
  }
  function priceSummary(q) {
    if(q.extra?.reference_only)return reportedOdds(q)||'Odds not supplied';
    if(q.sport==='cs2'&&q.offer.platform==='underdog'){
      const sd=q.scout?.side;
      return (quoteSide(q,sd)&&C.cs2Pays?.(q,sd))||C.lineLabel(q)+' line';
    }
    const term=sd=>{const v=quoteSide(q,sd);return v&&(q.extra?.kind==='pickem'?appPriceTerm(q.extra,v):C.priceText(q,sd));};
    const o=term('over'), u=term('under');
    if(o||u) return [o&&'O '+o,u&&'U '+u].filter(Boolean).join(' · ');
    return C.lineLabel(q)+' line';
  }
  /* owner 2026-11-12 ("make sure they all have grades and odds"): every NBA / NFL row's odds, from the board's own numbers only.
     A pick'em line (PrizePicks / Underdog): what the app pays - an Underdog multiplier as the app states it, else the entry's per-pick
     break-even (the server's parity figure: PrizePicks Power 2-pick, Underdog standard 2-pick) - and the price a sportsbook gives for
     this exact player, stat, period and line (Grader's side, else both sides); no such book = "No book odds at this line". A sportsbook
     or exchange row: its own price per side (an exchange in cents). Never another line's price. Format: the member's Odds format. */
  const ODDS_SPORTS=['nba','nfl'];   /* PICKEM is the hub's own list above */
  const fmtDec = d => {if(!num(d)||d<=1)return null;if(H.par.odds==='decimal')return d.toFixed(2);const a=d>=2?Math.round((d-1)*100):-Math.round(100/(d-1));return (a>0?'+':'−')+Math.abs(a);};
  const ownOdds = (q,sd) => {const v=quoteSide(q,sd);if(!v)return null;if(num(v.price))return fmtDec(v.price);if(num(v.ask)&&v.ask>0&&v.ask<1)return (Math.round(v.ask*10000)/100)+'¢';return null;};
  function bookOddsAt(r) {
    const sides=r.scout.side?[r.scout.side]:['over','under'], out=[];
    for(const q of visibleSiblings(r)){
      if(q===r||q.extra||PICKEM.includes(q.offer.platform)||Number(q.offer.line)!==Number(r.offer.line))continue;
      const parts=sides.map(sd=>{const v=quoteSide(q,sd);return v&&num(v.price)&&v.price>1?[sd,v.price]:null;});
      if(parts.some(Boolean))out.push({q,parts});
    }
    return out.sort((a,b)=>(b.parts[0]?.[1]||0)-(a.parts[0]?.[1]||0));   /* the best price for the side first */
  }
  function appOdds(r) {
    const s=r.scout, sd=s.side, kind=r.market.line_type;
    if(r.offer.platform==='underdog'){
      if(R.me?.features?.draft_terms===true&&C.pickMultiplier){
        const terms=(sd?[sd]:['over','under'].filter(x=>r.offer[x]?.offered)).map(x=>[x,C.pickMultiplier(r.offer,x)]);
        if(!terms.length||terms.some(([,v])=>v==null))return {text:'Check in Underdog',title:'No verified pick multiplier for this side'};
        if(terms.some(([,v])=>v!==1))return {text:terms.map(([x,v])=>(sd?'':(x==='over'?'O ':'U '))+v+'× pick').join(' · '),
          title:terms.map(([x,v])=>sideWord(x)+' '+v+'×').join(' · ')+'. Confirm the final entry payout in Underdog.'};
      }
      const m=sd?[[sd,r.offer[sd]?.payout]]:['over','under'].filter(x=>r.offer[x]?.offered).map(x=>[x,r.offer[x]?.payout]);
      if(m.some(([,v])=>num(v)&&Math.abs(v-1)>1e-9))return {text:m.filter(([,v])=>num(v)).map(([x,v])=>(sd?'':(x==='over'?'O ':'U '))+'Pays '+v.toFixed(2)+'x').join(' · '),title:`Underdog pays ${m.filter(([,v])=>num(v)).map(([x,v])=>`${v.toFixed(2)}x on the ${sideWord(x)}`).join(' and ')}, as the app lists it`};
    }
    if(kind!=='standard')return {text:`${C.lineLabel(r)}: no set payout`,title:`${r.offer.platform_label} publishes no fixed per-pick payout for ${C.lineLabel(r).toLowerCase()} lines`};
    if(unpricedPP(r))return {text:'Check entry price',title:'No verified payout for this one-sided PrizePicks line'};
    const p=parOf(r)||(PAR?.break_even?.[r.offer.platform]?{...PAR.break_even[r.offer.platform],be_american:PAR.break_even[r.offer.platform].american,be_decimal:PAR.break_even[r.offer.platform].decimal}:null);
    if(!p||!num(p.be))return null;
    const o=H.par.odds==='decimal'&&num(p.be_decimal)?p.be_decimal.toFixed(2):num(p.be_american)?(p.be_american>0?'+':'−')+Math.abs(Math.round(p.be_american)):pct(p.be);
    return {text:`Needs ${o}`,title:`${p.entry||r.offer.platform_label}: each pick needs ${pct(p.be)} (${o}) to break even, from ${r.offer.platform_label}'s published payouts`};
  }
  function oddsLine(r) {
    if(priceRow(r))return ''; // printed once in the phone and desktop price summary
    if(!NEXT||!ODDS_SPORTS.includes(r.sport)||r.extra)return '';     /* the redesign's rows; the previous design keeps its row height and shows the prices in its Compare cell and the card */
    /* one line that never wraps (the row keeps its height); the whole sentence is the tooltip and the screen-reader label */
    const st='display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1;margin-top:0;font-size:10px';
    const cell=(text,title)=>`<small class="h-odds" style="${st}" title="${esc(title)}" aria-label="${esc('Odds: '+text+'. '+title)}">${esc(text)}</small>`;
    if(!PICKEM.includes(r.offer.platform)){
      if(['over','under'].some(sd=>r.offer[sd]?.offered&&num(r.offer[sd].price)&&r.offer[sd].price>1))return '';   /* bookPriceSummary shows these (#69) */
      const sides=r.scout.side?[r.scout.side]:['over','under'], v=sides.map(sd=>[sd,ownOdds(r,sd)]).filter(([,x])=>x);
      return v.length?cell(v.map(([sd,x])=>(r.scout.side?sideWord(sd):(sd==='over'?'O':'U'))+' '+x).join(' · '),`${r.offer.platform_label}'s own price at ${r.offer.line}`):cell('No price listed',`${r.offer.platform_label} lists no price for this line right now`);
    }
    const app=appOdds(r), books=bookOddsAt(r);
    const bt=books.length?books.slice(0,2).map(({q,parts})=>`${BOOK_SHORT[q.offer.platform]||q.offer.platform_label} ${parts.filter(Boolean).map(([sd,d])=>(r.scout.side?'':(sd==='over'?'O ':'U '))+fmtDec(d)).join(' / ')}`).join(' · ')+(books.length>2?` +${books.length-2}`:''):'No book odds at this line';
    const btitle=books.length?`Sportsbook prices at exactly ${r.offer.line}${r.scout.side?` for the ${sideWord(r.scout.side)}`:''}: `+books.map(({q,parts})=>`${q.offer.platform_label} ${parts.filter(Boolean).map(([sd,d])=>sideWord(sd)+' '+fmtDec(d)).join(', ')}`).join('; '):`No sportsbook prices ${r.player.name} ${statOf(r)} at exactly ${r.offer.line} right now`;
    return cell((app?app.text+' · ':'')+bt,(app?app.title+'. ':'')+btitle);
  }
  /* the real alternatives for this prop (other books, other lines) as one small button; the detail is in its tooltip and the card's Lines tab */
  /* Dota (dota-ud-1203): a PrizePicks and an Underdog row are grouped only with exact proof, which the apps' ids do not give, so a
     player on both apps sits in two rows. A row then never says '<book> only' when the other app lists the same nickname, stat and
     period (Python's norm_name: NFKC + casefold + trim; upper-then-lower is JS's nearest casefold). Indexed once per board read. */
  const XAPP=new WeakMap(), xName=s=>String(s||'').normalize('NFKC').toUpperCase().toLowerCase().trim();
  function otherAppLists(r) {
    if(r.sport!=='dota')return false;
    const recs=(firstOf(r.sport)||R.boards[r.sport])?.recs;if(!recs)return false;
    let m=XAPP.get(recs);
    if(!m){m=new Map();for(const x of recs.values()){const k=[xName(x.player.name),x.market.stat,x.market.period].join('|');if(!m.has(k))m.set(k,new Set());m.get(k).add(x.offer.platform);}XAPP.set(recs,m);}
    const s=m.get([xName(r.player.name),r.market.stat,r.market.period].join('|'));
    return !!s&&[...s].some(p=>p!==r.offer.platform);
  }
  // Member app order is local to research and never filters model/pricing inputs.
  function myBooks(rows,r){return H.research?.ordered(rows,r)||rows;}
  /* launch 2.7: "2 apps" where only pick'em apps are counted, "books" as soon as a sportsbook or an exchange is among them */
  const APP_IDS=new Set([...PICKEM,'sleeper','dabble','splash','epick','hotstreak','betr','parlayplay']);
  const placeCount=(n,ids)=>{const s=new Set(ids);return `${n} ${n===s.size&&[...s].every(id=>APP_IDS.has(String(id).split(':').pop().toLowerCase()))?'apps':'books'}`;};
  function compareCell(r) {
    if(r.exchange_only)return '<button class="h-compare" data-hub="books" data-id="'+esc(key(r))+'"><b>Quote</b><small>View details</small></button>';
    const all=myBooks(visibleSiblings(r),r), others=all.filter(x=>key(x)!==key(r));
    const lines=[...new Set(all.map(x=>x.offer.line))].sort((a,b)=>a-b), books=new Set(all.map(x=>x.offer.platform));
    let main, sub, full;
    if(!others.length) { const only=otherAppLists(r)?'':' only'; main=`${BOOK_SHORT[r.offer.platform]||r.offer.platform_label}${only}`; sub=priceSummary(r); full=`${r.offer.platform_label}${only} · ${sub}`; }
    else {
      main=lines.length>1?`${lines.length} lines`:placeCount(books.size,books);
      sub=lines.length>1?`${lines[0]}–${lines[lines.length-1]}`:`at ${lines[0]}`;
      full=`${main} · ${sub} · `+others.map(x=>`${x.offer.platform_label} ${x.offer.line}${x.market.line_type!=='standard'?' '+C.lineLabel(x):''}`).join(' · ');
    }
    /* SCOUT_MARKET_EDGE: the best Over and the best Under across every book (sportsbooks and extra books too) replace the line range,
       which they contain (lowest line for the Over, highest for the Under); the count names every book that lists the prop */
    const source=bestOf(r), current=sd=>{
      const x=source[sd];if(!x)return x;
      // The comparison can be older than its exact listing. Do not claim an
      // unavailable side as best, including in the button's accessible name.
      if(x.book===r.offer.platform&&Number(x.line)===Number(r.offer.line)&&!priceRow(r)){
        const v=quoteSide(r,sd);if(!v)return null;
        if(x.price&&!PICKEM.includes(x.book)&&r.extra?.kind!=='pickem'&&(r.offer.price_kind||'decimal')==='decimal'&&
           /^\d+(?:\.\d+)?$/.test(x.price)&&
           (!num(v.price)||v.price<=1||Math.abs(v.price-Number(x.price))>.00500001))return null;
      }
      // Only cs2Pays supplies a verified multiplier, separately from this line.
      return r.sport==='cs2'&&x.book==='underdog'?{...x,price:null,needs:null}:x;
    };
    const b=source&&{...source,over:current('over'),under:current('under')};
    if(b&&(b.over||b.under)){
      if(b.n>books.size)main=placeCount(b.n,(b.bk||[]).map(x=>x[2]));
      const best=['over','under'].filter(sd=>b[sd]), y=R.me?.features?.card_lines===true&&b[r.scout.side], up=y&&(r.scout.side==='over'?y.line<r.offer.line:y.line>r.offer.line);   /* bl-1222: another book's easier line for Grader's side, printed on a phone too */
      full=best.map(sd=>bestSay(b[sd],sd)).join(' · ')+' · '+full;
      return `<button class="h-compare h-compare-best${different(r)?' differ':''}" data-hub="books" data-id="${esc(key(r))}" title="${esc(full)}" aria-label="Compare books and lines for ${esc(r.player.name)}: ${esc(full)}"><b${up?` data-better="${esc(y.label+' '+y.line)}"`:''}>${esc(main)}</b>${best.map(sd=>`<small class="h-best h-best-${sd}">${esc(bestText(b[sd],sd))}</small>`).join('')}</button>`;
    }
    const every=R.me?.features?.card_lines===true?Math.max(b?.n||0,r.extra?.books||0):0;   /* one count on the row, the card and its Lines block */
    if(every>books.size){main=placeCount(every,(b?.bk||[]).map(x=>x[2]));full=`${main} · ${full}`;}
    return `<button class="h-compare${different(r)?' differ':''}" data-hub="books" data-id="${esc(key(r))}" title="${esc(full)}" aria-label="Compare books and lines for ${esc(r.player.name)}: ${esc(full)}"><b>${esc(main)}</b><small>${esc(sub)}</small></button>`;
  }
  /* owner 2026-11-08 ("i dont see players roles"): the row's second line opens with the player's role, the same text as the card's
     tag (r.player.role, every sport); no role, no tag. It sits before the matchup, which is cut first, so the name keeps its width. */
  const rowRole = r => cardRole(r)?`<em class="h-role h-row-role">${esc(cardRole(r))}</em>`:'';
  /* qa-boards-1210 (boards-15): tennis feeds send role "Player" and the player's own name as his team; a soccer record's event label
     already starts with his team ("Hoffenheim · Anderlecht"). The card header said "Hoffenheim · Hoffenheim · Anderlecht",
     "Martin Landaluce | Player | Martin Landaluce" and, with no team, began with a bare " · ". Each fact once, nothing empty. */
  const cardRole = r => {const t=String(globalThis.scoutCardPosition?.(r) ?? r.player.role ?? '').trim();return /^player$/i.test(t)?'':t;};
  const cardMatch = r => {const nm=String(r.player.name||'').trim(), tm0=String(r.player.team||'').trim(), tm=tm0===nm?'':tm0, op=String(r.player.opponent||'').trim(), lb=String(r.event.label||'').trim();
    if(r.inventory_only&&r.market.stat.startsWith("pp_combo_")&&lb)return lb;
    if(tm&&op&&op!==nm)return `${tm} vs ${op}`;
    if(!tm)return tm0&&lb&&!lb.includes(nm)&&!/\s(?:·|vs\.?|v|@|at)\s/.test(lb)?`vs ${lb}`:lb;   /* tennis PrizePicks: the label is the opponent alone */
    return !lb||lb===tm||lb.split(/\s+(?:·|vs\.?|v|@|at)\s+/).map(x=>x.trim()).includes(tm)?(lb||tm):`${tm} · ${lb}`;};
  function quoteSides(r) {
    const ex=H.research.exchange;
    return '<div class="h-quote-sides">'+['over','under'].filter(sd=>ex.quotePrice(r,sd)).map(sd=>
      `<span>${sideWord(sd)} <b>${esc(ex.quotePrice(r,sd))}</b></span>`).join('')+'</div>';
  }
  const priceRow=r=>r.comparison_only||r.exchange_only||isExchange(r.offer.platform);
  function listedPrices(r) {
    const ex=H.research?.exchange;
    if(!ex)return [];
    return ['over','under'].filter(sd=>ex.matches(r,sd)).map(sd=>[sideWord(sd),ex.quotePrice(r,sd)]);
  }
  function bookPriceSummary(r,reference=false) {
    if(r.sport==='cs2'&&r.offer.platform==='underdog'){
      const pay=quoteSide(r,r.scout.side)&&C.cs2Pays?.(r,r.scout.side);
      return pay?`<small class="h-book-price-summary" title="Underdog · ${sideWord(r.scout.side)}">${esc(pay)}</small>`:'';
    }
    if(priceRow(r)){
      const unit=r.comparison_only?H.research?.exchange?.quoteUnit(r):'Contract ask in cents';
      const old=priorAsk(r)?'<small class="h-book-price-summary" title="Earlier quote, excluded from price calculations">Prior ask</small>':'';
      return old+listedPrices(r).map(([side,px])=>
        `<small class="h-book-price-summary" title="${esc(unit)}">${side} ${esc(px)}</small>`).join('');
    }
    if(['prizepicks','underdog'].includes(r.offer.platform))return '';
    /* QA 2026-12-10 books-7: a DFS book's row prints each side's own number (the one its 65% hold reads), in that app's own form:
       Sleeper / HotStreak multiplier 1.82x, Dabble / EPICK price in its own unit (never decimal odds), Splash implied chance 0.1% */
    if(r.extra?.kind==='pickem'){const x=r.extra;
      return ['over','under'].filter(sd=>quoteSide(r,sd)).map(sd=>{const o=r.offer[sd];
        const t=appPriceTerm(x,o);
        return t?`<small class="h-book-price-summary" title="${esc(r.offer.platform_label)}'s own number for this side">${sideWord(sd)} ${esc(t)}</small>`:'';
      }).join('');}
    if(r.extra?.reference_only){if(!reference)return '';const text=reportedOdds(r);return text?`<small class="h-reported-odds" title="Reference: reported American odds${r.offer.price_side_known?'':', side not supplied'}">Reference ${esc(text)}</small>`:'';}
    return ['over','under'].filter(sd=>quoteSide(r,sd)&&num(r.offer[sd].price)&&r.offer[sd].price>1).map(sd=>{
      const d=r.offer[sd].price,a=d>=2?Math.round((d-1)*100):-Math.round(100/(d-1));
      return `<small class="h-book-price-summary" title="American odds">${sideWord(sd)} ${a>0?'+':''}${a}</small>`;
    }).join('');
  }
  const propLines=group=>group.slice(1).map(x=>statOf(x)+' '+x.offer.line+' · '+x.market.period_label).join('\n');
  /* audit-cards-1231: the printed name of a prop (upgrade-cards.js statName): one name per sport, stat and period */
  const statOf=r=>window.scoutNames?.statName?.(r)??(r.market.stat_label||''), named=r=>({...r.market,stat_label:statOf(r)});
  // Avoid a repeated split like "1st Period Shots on Goal 1st period".
  function scopedStat(m){
    const stat=m.stat_label||'', period=m.period_label||'';
    return period && stat.toLowerCase().startsWith(period.toLowerCase()+' ') ?
      stat.slice(period.length+1).trim()||stat : stat;
  }
  const moreProps=(r,group)=>{const p=group&&firstOf(r.sport);return p?p.more[boardPlayerKey(r)]||0:group?.length>1?group.length-1:0;};      /* on a first page the count comes with it */
  /* the row's own control (add, side, on slip, another app, info): one rule for the desktop row and the phone card */
  /* cs2-personal-1231: one name for every Add of a 0U pick, the visible words first. Slips and the CS2 tools ask here ('' = a plain Add) */
  const ownWord=()=>SZ.on()?'+ Add':'Add 0U';
  const ownAdd=(r,app='')=>`Add ${SZ.on()?'':'0U: '}${r.player.name} ${sideWord(r.scout.side)} ${r.offer.line}${app?' on '+app:''}, own slip only`;
  window.scoutOwnAdd=r=>C.personal0u?.(r)?ownAdd(r):'';
  function addControl(r) {
    const k=esc(key(r)), side=r.scout.side, on=C.onSlip(r), name=esc(r.player.name), choose=!side||!r.offer[side]?.offered, unavailable=!!unavailableReason(r);
    const personal=!on&&!choose&&C.personal0u?.(r);
    const add=personal?[ownWord(),esc(ownAdd(r))]:on?['On slip ✓',`On slip: show ${name} in the slip`]:choose?['Side',`Choose a side for ${name}`]:['+ Add',`Add ${name} ${sideWord(side)} ${esc(r.offer.line)} to slip`];
    /* fix-labels-1220 review: a failed refresh keeps each row's own control, disabled - a view-only row stays "Info", never "+ Add" */
    const failedView=!!R.boards[r.sport]?.refreshFailed&&(infoOnly(r)||notOffered(r)||C.oneSided(r)||!!r.extra);
    return R.boards[r.sport]?.refreshFailed?/* fix-labels-1220: the add stays, disabled, never a status word */`<button class="h-add${failedView?' h-add-info':''}" data-hub="add" data-id="${k}" ${personal&&!failedView?'data-own-0u ':''}aria-label="${failedView?`Open ${name}'s research`:add[1]}" disabled>${failedView?'Info':add[0]}</button>`:infoOnly(r)?`<button class="h-add h-add-info" data-hub="add" data-id="${k}" aria-label="Open ${name}'s research" title="${r.scout.ap?'Open the card':'View only'}">Info</button>`:notOffered(r)?(offeredAlt(r)?altBtn(r,'h-add h-add-alt',true):`<button class="h-add h-add-info" data-hub="add" data-id="${k}" aria-label="Open ${name}'s research. ${esc(notOfferedWhy(r))}" title="${esc(notOfferedWhy(r))}">Info</button>`):C.oneSided(r)&&!r.extra?`<button class="h-add h-add-info" data-hub="add" data-id="${k}" aria-label="Open ${name}'s research. ${esc(C.oneSidedNote(r))}" title="${esc(C.oneSidedNote(r))}">Info</button>`:r.extra?`<button class="h-add h-add-info" data-hub="add" data-id="${k}" aria-label="Open ${name}'s research for the ${esc(r.offer.platform_label)} line" title="Research for this line. View only: slips are PrizePicks or Underdog entries">Info</button>`:`<button class="h-add${on?' is-on':choose?' selected':''}" data-hub="add" data-id="${k}" ${personal?'data-own-0u ':''}aria-label="${add[1]}" ${unavailable?'disabled':''}>${add[0]}</button>`;
  }
  function row(r, group=null, g=null) {
    if(r.scout.stake_basis==='board')displayStake(r.scout);
    if(!g&&CARDS())return phoneCard(r,group);
    const k=esc(key(r)), s=r.scout, watched=starred(r), open=H.expanded===key(r)||H.detail===key(r)||(!!g&&g.lines.some(x=>key(x)===H.detail));
    const bk=boardPlayerKey(r), propsOpen=openPlayers.has(bk), more=moreProps(r,group);
    const toggle=g?'':more?`<button class="h-prop-toggle" data-hub="player-props" data-id="${esc(bk)}" aria-expanded="${propsOpen}" aria-label="${propsOpen?'Hide':'Show'} ${more} more ${more===1?'prop':'props'} for ${esc(r.player.name)}"${BF?'':` title="${esc(propLines(group))}"`}>${propsOpen?'−':'+'}${more}</button>`:'';
    // the matchup sits on the game header row; without headers (another sort) the row names the opponent itself
    const vs=H.sortBy!=='start'&&r.player.opponent?` vs ${r.player.opponent}`:'', name=esc(r.player.name);
    return `<tr data-record="${k}" data-hub="expand" data-id="${k}" data-offer-rev="${esc(r.offer.revision||'')}" data-face-id="${esc(r.player.id||'')}" class="h-row${r.comparison_only?' h-comparison-offer':''}${open?' is-expanded':''}${group||(g&&!g.inPlayer)?'':' is-sub'}${noHits(r)?' h-nohits':''}${g&&openLadders.has(g.key)?' has-ladder':''}"${g?` data-prop="${esc(g.key)}"`:''}>
      <td class="h-c-watch"><button class="h-star" data-hub="watch" data-id="${k}" aria-label="Watch ${name}" aria-pressed="${watched}">${watched?'★':'☆'}</button></td>
      <td class="h-c-player${['cs2','lol'].includes(r.sport)?'':' h-c-names'+(['nba','nfl'].includes(r.sport)?' h-nba-nfl'+(String(r.player.name||'').length>24?' h-long-name':''):'')}">${faceOf(r,32)}<button class="h-player" data-hub="expand" data-id="${k}" aria-haspopup="dialog" aria-expanded="${open}"><b>${name}</b><small>${rowRole(r)}<span class="h-vs">${esc(r.player.team)}${esc(vs)}</span><i>${SPORTS[r.sport]}</i></small></button>${H.research?.desktopTile?.(r)||''}</td>
      <td class="h-c-market"><div class="h-mcell"><div><b title="${esc(statOf(r))}">${esc(scopedStat(named(r)))}</b><small>${esc(r.market.period_label)}</small><small class="h-m-vs" aria-hidden="true"> · ${esc(r.player.team)}${r.player.opponent?' vs '+esc(r.player.opponent):''}</small>${MX?gapChip(r):''}</div>${toggle}</div></td>
      <td class="h-c-line h-number"><b>${esc(r.offer.line)}${U9B()?bumpHtml(r):''}${kindOf(r)?`<em class="u-lt u-lt-${kindOf(r).toLowerCase()}" title="PrizePicks ${kindOf(r).toLowerCase()} line">${kindOf(r)}</em>`:''}${!r.comparison_only&&!kindOf(r)&&r.market.line_type!=='standard'?`<em class="u-lt">${esc(C.lineLabel(r))}</em>`:''}</b><small title="${esc(`${r.offer.platform_label}${kindOf(r)?' '+kindOf(r):''} · Grader last read this line ${r.offer.seen_at||'at an unavailable time'}`)}">${esc(BOOK_SHORT[r.offer.platform]||r.offer.platform_label)} · ${rowAge(r)}${r.offer.moved_from!=null&&!U9B()?(NEXT?`<span class="h-was" title="The line moved from ${esc(r.offer.moved_from)} to ${esc(r.offer.line)}">was ${esc(r.offer.moved_from)}</span>`:` · was ${esc(r.offer.moved_from)}`):''}</small>${bookPriceSummary(r,!!r.extra?.reference_only&&(!!r.scout.side||num(r.scout.p_over)&&num(r.scout.p_under)))}${oddsLine(r)}</td>
      <td class="h-c-proj h-number">${s.ap==='payout'?'<small title="Estimate based on payout only">Payout</small>':num(s.projection)?esc(s.projection.toFixed(1)):num(r.dota_estimate?.projection)?esc(r.dota_estimate.projection.toFixed(1)):historyProjection(r,true)||'—'}</td>
      <td class="h-c-scout">${scoutCell(r)}</td>
      <td class="h-c-hits">${r.comparison_only?quoteSides(r):stripHtml(r)}</td>${H.showEdge?`<td class="h-c-edge h-number">${edgeCell(r)}${belowChip(r)}${MXC()?booksLine(r):''}</td>`:''}${MXC()?`<td class="h-c-medge h-number${mxValue(r)==null?' is-empty':''}">${mxCell(r)}</td>`:''}
      <td class="h-c-compare">${g?linesCell(g):compareCell(r)}</td>
      <td class="h-c-add">${R.me.features?.genie===true?`<button class="h-ask-btn" data-hub="ask-card" data-id="${k}" aria-label="Ask Genie about ${name}" title="Ask Genie">✦</button>`:''}${addControl(r)}</td></tr>`;
  }
  /* ---- cards-1223 (SCOUT_CARDS_1223, ui_v3.cards_on; owner 2026-12-23 "our cards should look better with better data than this"): the
     phone board's own card. Grader's decision first (letter or Lean, chance, stake), then the side and line, then what backs it: our
     chance beside the books' chance and what one pick has to win, recent games, the matchup, every app's line. Every number, word and
     gate is the row's own helper above; this part only lays them out. A fact the answers do not carry has no element at all: no dash,
     no empty box, no 0. Drawn by cards-1223.css. The desktop row above is untouched. ---- */
  const CARDS=()=>document.documentElement.dataset.pgCards==='1'&&V3UI()&&!DESKTOP.matches;
  DESKTOP.addEventListener?.('change',()=>{if((owed||document.documentElement.dataset.pgCards==='1')&&isOpen()&&H.section==='board')paintBoard();});
  const gapText=v=>{const n=Number(v.toFixed(1));return (n>0?'+':n<0?'−':'')+Math.abs(n).toFixed(1);};
  const nth=n=>n+(n%100>10&&n%100<14?'th':['th','st','nd','rd'][n%10]||'th');
  /* the width of a text in em, by its letters (the board's typefaces agree within 3%). An estimate on purpose: measuring would lay the page out */
  const EM={}, emOf=t=>{let n=0;for(const c of String(t))n+=EM[c]??=/[MWmw@%]/.test(c)?.9:/[ijlI1 .,'\u2019:\u00b7|()-]/.test(c)?.3:/[frt]/.test(c)?.39:/[A-Z0-9+&#]/.test(c)?.68:.585;return n;};
  const sideTone=(up,sd)=>!sd?'':up===(sd==='over')?' pc-good':' pc-poor';
  const cardFace=r=>faceOf(r,36)||(w=>`<span class="u-face h-face" style="--face:36px"><i aria-hidden="true">${esc((w.length>1?w[0][0]+w[w.length-1][0]:(w[0]||'').slice(0,2)).toUpperCase())}</i></span>`)(String(r.player.name||'').trim().split(/\s+/).filter(Boolean));
  /* a sports line with a side and no published letter reads Lean Over / Lean Under (board.js leanOnly) */
  const leanRow=r=>{const s=r.scout;return !!s.side&&!s.grade&&s.hold?.short==='No grade yet'&&!r.extra&&!offFact(r)&&r.offer[s.side]?.offered!==false;};
  /* the stake (board.js stakeOf, the same rule): Grader's side on a line a member can take, or nothing */
  function displayStake(s) {
    const board=s.stake_basis==='board';
    if(!board&&s.stake_until==null)return s;
    if(s.no_stake||!num(s.stake_until)||s.stake_until*1000<=C.serverNow())
      return {...s,units:0,featured:false,no_stake:board?'grade_only':'price_old',
        stake_reason:board?'Board stake expired. Refresh this line. Stake 0U.':'Price expired. Refresh this line. Stake 0U.'};
    noteDeadline(s.stake_until*1000);
    return s;
  }
  function cardStake(r) {
    if(SZ.on()){const u=SZ.of(r);return u==null?null:String(u);}
    if(C.offeredRead?.(r))return '0';
    const s=displayStake(r.scout);
    if(!s.side||r.extra&&!r.extra.graded||notOffered(r)||C.oneSided(r))return null;
    return num(s.units)?String(s.units):leanRow(r)||s.letter_held?'0':null;
  }
  /* the decision block: the desktop row's own Grader cell (every state it knows), with the stake; the letter is not a link here (the
     whole card opens the player card, where the letter links to the Public Record) */
  function cardSeal(r) {
    const s=r.scout, st=cardStake(r);
    let h=scoutCell(r);
    if(leanRow(r))h=h.replace(holdChip(s),`<span class="h-grade-text sc-lean">Lean ${sideWord(s.side)}</span>`);
    h=h.replace(/<a (class="h-grade [^"]*?) rx-grade-link"[^>]*>([^<]*)<\/a>/,'<span $1">$2</span>');
    const m=/class="h-(?:grade h-grade|band)-[abcd][^"]*"[^>]*>([^<]+)</.exec(h), word=m?m[1].trim():'';
    const kind=/^[ABCD][+-]?$/.test(word)?word[0].toLowerCase():/>Lean (?:Over|Under)</.test(h)?'lean':/h-scout-nf|h-one-sided/.test(h)?'fact':/h-hold-why/.test(h)?'hold':h?'plain':'none';
    const basis=window.scoutCardUI?.stakeLabel?.(s,st)||'Stake';
    return {kind,html:h&&`${h}${st==null?'':`<small class="pc-stake"${basis==='Stake'?'':` title="${basis==='Board'?'Board stake':'Grade guide'}. The sport model assigned 0U."`}>${basis} <b>${esc(st)}U</b></small>`}`};
  }
  /* a figure: a small label over its value, the same shape for every number on the card */
  const figure=(label,value,tone='',say='')=>`<span class="pc-n${tone}"${say?` title="${esc(say)}"`:''}><small>${label}</small>${value}</span>`;
  /* the edge in points against what one pick has to win, and the books' chance for the same side: the numbers edgeCell, belowBreakEven and
     mxRow hold. "Edge" and not "pts": beside a Points prop that reads as basketball points */
  function cardEdge(r) {
    const s=r.scout;
    if(!s.side||!num(s.p_side)||s.chance_withheld||notOffered(r))return {edge:'',books:''};
    const d=edgeValue(r), low=belowBreakEven(r), par=evOf(r)||edgeBe(r), be=d!=null?(par?par.be:COLS?.ud_standard_break_even):low?.be;
    if(!num(be))return {edge:'',books:''};
    const x=mxRow(r), q=x?.fav?.side===s.side?x.fav:x?.scout?.side===s.side?x.scout:null, bk=q&&num(q.p)?q.p:null, us=s.p_side;
    const say=`${beChance(r)}. One pick has to win ${pct(be)}${bk!=null?`. The books’ chance: ${pct(bk)}`:''}`;
    return {edge:d==null?'':figure('Edge',edgeCell(r).replace('<small>pts</small>','').replace(/<b>[+−±]0\.0</,'<b>0.0<')+belowChip(r),Math.abs(us-be)<.0005?'':us>=be?' pc-good':' pc-poor',say),
      books:bk==null?'':figure('Books',`<b>${pct(bk)}</b>`,'',say)};
  }
  /* recent games, each window's count over a thin level line: the desktop strip's own cells (counts, sample, tooltip), only the windows with
     a result */
  const runText=n=>n==='O'?'Over':'Under';
  const hasRun=f=>num(f?.streak)&&f.streak>1&&(f.run==='O'||f.run==='U');
  function cardPast(r) {
    if(r.comparison_only)return [];
    const sd=r.scout.side;
    let last=null;
    return STRIP.map(([w,l])=>{
      const x=shownWindow(r,w), cell=stripCell(r,w,l);
      // L5, L10 and L20 can all describe a single result. Keep season
      // and head-to-head independent, and never dedupe by hit rate.
      if(w[0]==='l' && x?.n && !cell.includes('h-hit empty')){
        const counts=[x.n,x.over,x.under,x.push||0].join('/');
        if(counts===last)return '';
        last=counts;
        if(x.n<Number(w.slice(1)))l='Last '+x.n;
      }
      if(/class="h-hit empty"/.test(cell))return '';
      const dec=x?decidedOf(x):0, share=dec?(sd?countOf(x,sd):x.over)/dec:null;
      return `<span class="pc-n pc-w pc-w-${w}${share==null||!sd?'':share>=.6?' pc-good':share>=.4?'':' pc-poor'}"${share==null?'':` style="--p:${(share*100).toFixed(0)}%"`}><small>${l}${sd?'':' O-U'}</small>${cell}<i class="pc-lvl" aria-hidden="true"></i></span>`;
    }).filter(Boolean);
  }
  /* the matchup: where the app opened this line, what tonight's opponent allows (rank 1 = the most), the player's place among the players
     listed in this match, the team's price to win, the last results in a row. The Form view's own answers (research.js card). */
  function cardFacts(r,f,sub) {
    const sd=r.scout.side, out=[], a=f?.allowed, m=f?.match, opp=r.player.opponent||'', short=opp.length<=4;
    const moved=/^<span class="h-bump[^"]*" title="([^"]*)"/.exec(bumpHtml(r));
    if(moved)out.push(figure('Opened',`<b>${esc(r.offer.moved_from)}</b>`).replace('<span ',`<span title="${moved[1]}" `));
    if(a){
      const most=a.rank<=a.total/2, n=most?a.rank:a.total-a.rank+1, to=a.role?' to '+a.role:'', dp=r.sport==='nhl'&&a.mean<2?2:1, few=a.total<=40, off=a.mean>0?100*(a.rate/a.mean-1):0;
      out.push(figure(short?`${esc(opp)} ${a.role&&a.role.length<4?'vs '+esc(a.role):'allow'}`:'Opp allow',few?`<b>${n===1?'':nth(n)+' '}${most?'most':'least'}</b>`:`<b>${Math.abs(off)<.5?'average':(off>0?'+':'−')+Math.abs(off).toFixed(0)+'%'}</b>`,
        ' pc-n-opp'+((few?n<=a.total/3:Math.abs(off)>=5)?sideTone(few?most:off>0,sd):''),
        `${opp} allow ${a.rate.toFixed(dp)} ${statOf(r)} per player a ${a.unit}${to}: ${nth(n)} ${most?'most':'fewest'} of ${a.total} teams, average ${a.mean.toFixed(dp)}`));
    }
    if(m&&m.total>3)out.push(figure('In match',`<b>#${m.rank}<i> of ${m.total}</i></b>`,'',`Number ${m.rank} of ${m.total} players listed in this match for this stat, by ${m.basis}${m.share!=null?`; ${m.share}% of the team’s listed total`:''}`));
    if(num(f?.win)&&!sub){const t=String(r.player.team||''), tm=/^[A-Z]{2,4}$/.test(t)?t:r.player.team_abbr&&r.player.team_abbr.length<6?r.player.team_abbr:'';   /* the name the card's own line has (NYK, not ESPN's NY) */out.push(figure(tm?esc(tm)+' win':'Team win',`<b>${pct(f.win)}</b>`,'',`${r.player.team} to win: ${pct(f.win)}, from the match odds`));}
    if(hasRun(f))out.push(figure('Run',`<b>${f.streak} ${runText(f.run)}</b>`,'','The last results in a row on one side of this line'));
    return out;
  }
  /* a book's price in its own form (book-lines.js price, the open card's rule): American or decimal odds, an app's multiplier or
     two-decimal price, an exchange's cents. '' = listed without a price of its own */
  const cardPrice=(book,p)=>{if(p==null||p==='')return '';const n=Number(p);if(!Number.isFinite(n))return String(p).replace(/^App price /,'');return n>0&&n<1?+(n*100).toFixed(1)+'¢':['underdog','epick'].includes(book)?n.toFixed(2):fmtDec(n)||'';};
  /* every app and sportsbook with this prop, for Grader's side: this card's own app first, then the best one, marked; another app's easier
     line is named. Which one is best is the server's answer (props[key][side]) and nothing here re-ranks it; a line on the row's own number
     shows no second number. */
  /* the footer's room for books: the card's inner width less the props link, the star and the add button */
  const cardRoom=(more,sub,open)=>{const w=Math.min(LIVE?.wide||innerWidth,1100);return (w>=700?(w-30)/2:w-20)-(w<390?16:20)-(more?Math.max(44,emOf(open?'Hide props':`+${more} props`)*12.5)+8:0)-(sub?24:44)-(sub||R.me.features?.genie!==true?0:44)-44;};
  function cardBooks(r,room=212) {
    const cmp=compareCell(r), tag=/^<button [^>]*>/.exec(cmp)[0].replace('class="h-compare','class="pc-books h-compare'), count=/<b[^>]*>([^<]*)<\/b>/.exec(cmp)?.[1]||'';
    const own=r.offer.platform, L=Number(r.offer.line), b=bestOf(r), sd=r.scout.side?nfSide(r):null, list=[], seen=new Set();
    const app=r.extra?.kind==='pickem'&&!r.extra.reference_only;
    const pair=app||(!PICKEM.includes(own)&&!r.extra?.reference_only&&!r.extra?.price_chance&&
       r.extra?.price_comparable!==false&&
       (r.offer.price_kind==null||r.offer.price_kind==='decimal')&&!['novig','kalshi','polymarket','epick','dabble'].includes(own));
    const here=priceRow(r)?{}:{over:quoteSide(r,'over'),under:quoteSide(r,'under')};
    const mine=(q,x)=>{const v=q===r?here[x]:quoteSide(q,x);return !v?null:num(v.price)?String(v.price):num(v.ask)?String(v.ask):num(v.payout)&&Math.abs(v.payout-1)>1e-9?v.payout.toFixed(2)+'x':'';};
    const put=(book,label,line,over,under)=>{
      if(['kalshi','polymarket','novig'].includes(book)&&!isExchange(book))return;
      // A comparison snapshot cannot restore a side the row has withdrawn.
      if(book===own&&Number(line)===L&&!r.comparison_only){
        if(!here.over)over=null;
        if(!here.under)under=null;
      }
      const id=book+'|'+Number(line);if(seen.has(id)||(sd?(sd==='over'?over:under)==null:over==null&&under==null))return;seen.add(id);list.push({book,label,line:Number(line),over,under});};
    for(const [label,line,book,over,under] of b?.bk||[])put(book,BOOK_SHORT[book]||label,line,over,under);
    if(!r.comparison_only)for(const q of b?[r]:[r,...visibleSiblings(r)])if(q.market.line_type==='standard'||q===r)put(q.offer.platform,BOOK_SHORT[q.offer.platform]||q.offer.platform_label,q.offer.line,mine(q,'over'),mine(q,'under'));
    const best=sd&&b?b[sd]:null, better=!!best&&(sd==='over'?best.line<L:best.line>L), top=x=>!!best&&x[sd]!=null&&!(pair&&x.book===own&&x.line===L)&&x.book===best.book&&x.line===best.line&&(better||best.line===L)&&(list.length>1);
    const mineAt=x=>x.book===own&&x.line===L, rank=x=>mineAt(x)?0:top(x)?1:PICKEM.includes(x.book)?2:x.line===L?3:4;
    if(!r.comparison_only&&!list.some(mineAt))list.push({book:own,label:BOOK_SHORT[own]||r.offer.platform_label,line:L,over:null,under:null});
    list.sort((x,y)=>rank(x)-rank(y));
    const pay=here[sd]&&C.cs2Pays?.(r,sd);
    const priceOf=x=>{
      // Match the desktop check. A missing or rejected CS2 multiplier cannot
      // fall back to the feed's raw decimal price, even from a sibling line.
      if(r.sport==='cs2'&&x.book==='underdog')return mineAt(x)?pay||'':'';
      if(mineAt(x)&&pair)return ''; // never replace missing same-line terms with a cached comparison
      return sd?cardPrice(x.book,sd==='over'?x.over:x.under):[['O',x.over],['U',x.under]].map(([n,v])=>v==null?'':(t=>t&&n+' '+t)(cardPrice(x.book,v))).filter(Boolean).join(' · ');
    };
    const logoOf=x=>H.research?.bookLogo?.(x.book)||'', markOf=(x,short)=>top(x)?better?short?'Better':'Better line':'Best':'';
    const one=(x,short)=>{const px=short?'':priceOf(x), logo=logoOf(x);
      return `<span class="pc-b${mineAt(x)?' is-own':''}${top(x)?' is-best':''}">${logo}${mineAt(x)||!logo?`<i class="pc-nologo">${esc(x.label)}</i>`:''}${x.line!==L?`<i class="pc-ln">${esc(x.line)}</i>`:''}${px?`<em>${esc(px)}</em>`:''}${top(x)?`<i class="pc-mark">${markOf(x,short)}</i>`:''}</span>`;};
    const wideOf=(x,short)=>[x.line!==L?String(x.line):'',short?'':priceOf(x),markOf(x,short)].filter(Boolean).reduce((s,t)=>s+5+emOf(t)*12.5,logoOf(x)?18:emOf(x.label)*12.5);
    const quote=priceRow(r)?`<span class="pc-b">${H.research?.bookLogo?.(own)||''}</span>`:'';
    const n=Math.max(/^(\d+) (?:books?|apps)$/.exec(count)?.[1]||0,new Set(list.map(x=>x.book)).size), read=age(r.offer.seen_at).replace(' ago','').replace('Just now','now').replace('Time unavailable','');
    const say=[quote?(priorAsk(r)?'Prior ask':r.offer.platform_label):n>1?placeCount(n,list.map(x=>x.book)):H.research?.bookLogo?.(own)?r.offer.platform_label:'',read].filter(Boolean).join(' · ');
    const said=()=>{if(!ageCut||!read)return esc(say);ageCut.push(read);return esc(say.slice(0,-read.length))+AGE_CUT;};      /* the age alone never makes the card again (rowPart); its width still decides below what fits */
    if(quote)return `${tag}<span class="pc-list">${quote}</span><strong>${said()}</strong></button>`;
    // Preserve BOTH live sides for a sportsbook listing, not just the model's
    // side. Use the offer itself, never a sibling line or a pick'em multiplier.
    if(pair){
      const odds=['over','under'].flatMap(sd=>{
        const side=here[sd];if(!side)return [];
        const term=app?appPriceTerm(r.extra,side,true):fmtDec(side.price)?.replace('−','-');
        return term?[`<span>${sideWord(sd)[0]} <b>${esc(term)}</b></span>`]:[];
      });
      if(odds.length){
        const label=(app&&r.extra.price_label)||r.offer.platform_label||own;
        const spare=room>222&&say?`<strong>${said()}</strong>`:'';
        const brand=H.research?.bookLogo?.(own)||`<b>${esc(BOOK_SHORT[own]||r.offer.platform_label||own)}</b>`;
        return `${tag}<span class="pc-quote-pair" title="${esc(label)}">${brand}<span>${odds.join('')}</span></span>${spare}</button>`;
      }
    }
    /* what fits, in this order: this row's app, the best one, the count with the time of the last read, further books */
    const lead=list.filter((x,i)=>!i||top(x)), short=lead.reduce((s,x)=>s+10+wideOf(x),-10)>room, shown=new Set(lead);
    let left=room-lead.reduce((s,x)=>s+10+wideOf(x,short&&!mineAt(x)),-10);
    const counted=emOf(say)*12.5+10<=left;if(counted)left-=emOf(say)*12.5+10;
    if(counted)for(const x of list)if(!shown.has(x)&&wideOf(x)+10<=left){shown.add(x);left-=wideOf(x)+10;}
    // Keep the quote age alongside the count even when the best line needs the full first row.
    const stacked=!counted&&n>1&&emOf(say)*12.5<=room;
    return `${stacked?tag.replace('class="pc-books','class="pc-books pc-stacked'):tag}<span class="pc-list">${list.filter(x=>shown.has(x)).map(x=>one(x,short&&!mineAt(x))).join('')}</span>${counted||stacked?`<strong>${said()}</strong>`:''}</button>`;
  }
  /* today: the hour; the next six days: the weekday; later: the date */
  function cardWhen(iso) {
    const t=new Date(iso||''), now=new Date(C.serverNow());if(!Number.isFinite(t.getTime()))return '';
    const h=t.toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'}), days=Math.round((new Date(t).setHours(0,0,0,0)-new Date(now).setHours(0,0,0,0))/864e5);
    return days===0?h:days>0&&days<7?t.toLocaleDateString('en-US',{weekday:'short'})+' '+h:when(iso);
  }
  /* soccer's long words, short beside the name; a long club pair without its FC / CF (the full names stay in the tooltip and the open card) */
  const ROLE_SHORT={Goalkeeper:'GK',Defender:'DF',Midfielder:'MF',Forward:'FW',Attacker:'FW'};
  const club=x=>{const s=x.replace(/^A?FC |(?: A?FC| CF| SC)$/g,'');return s.length>4&&s!=='Los Angeles'?s:x;};
  const clubTail=x=>club(x).replace(/^Manchester /,'Man ').replace(/^Nottingham /,'Nott’m ').replace(/^(Leeds|Newcastle|West Ham|Leicester|Norwich|Swansea|Tottenham|Wolverhampton|Brighton) .+$/,(m,n)=>n==='Wolverhampton'?'Wolves':n);
  const clubShort=t=>{const a=t.split(' vs ').map(club).join(' vs ');return a.length>24?t.split(' vs ').map(clubTail).join(' vs '):a;};
  /* the card: who and which bet; Grader's answer with its figures; recent games with the matchup; where to take it. The figures of both rows
     stand on the same six columns, so a number is always in the same place down the board. */
  function phoneCard(r, group=null) {
    const k=esc(key(r)), s=r.scout, name=esc(r.player.name), open=H.expanded===key(r)||H.detail===key(r), f=H.research?.card?.(r)||null, sub=!group;
    const pick=C.offeredRead?.(r)?'over':s.side&&!notOffered(r)&&!C.oneSided(r)?s.side:'', seal=cardSeal(r), watched=starred(r);
    const full=cardMatch(r), at=cardWhen(r.event.start_utc), teams=r.sport==='soccer'&&emOf(full)*12.5>150?clubShort(full):full;
    const role=ROLE_SHORT[cardRole(r)]||cardRole(r), fits=[role,teams,at].filter(Boolean).join('....'), wide=x=>(emOf(fits+x)+3)*12.5+Math.min(emOf(statOf(r))*13,175)<=280;   /* the league stands only where the line has room for it */
    const lg=[compOf(r)&&['soccer','tennis'].includes(r.sport)?compOf(r):'',H.sport==='all'?SPORTS[r.sport]||'':''].find(x=>x&&wide(x))||'';
    const roleOf=[role,` class="pc-role"${role===cardRole(r)?'':` title="${esc(cardRole(r))}"`}`], matchOf=[teams,teams===full?'':` title="${esc(full)}"`], long=emOf(role+'....'+teams)*12.5+Math.min(emOf(statOf(r))*13,175)>280;
    const meta=[[lg,''],...(long?[matchOf,roleOf]:[roleOf,matchOf]),[at,'']].filter(x=>x[0]).map(([x,c])=>`<span${c}>${esc(x)}</span>`).join('');
    const kd=kindOf(r)&&kindOf(r)!=='Standard'?kindOf(r):(!r.comparison_only&&!kindOf(r)&&r.market.line_type!=='standard'?C.lineLabel(r):''), per=/^full (?:game|match)$/i.test(r.market.period_label||'')||/\bmaps? \d|^[12]H |^[1-4]Q /i.test(statOf(r))?'':r.market.period_label||'';
    const nm=emOf(r.player.name||''), size=nm*16>172?nm*14.5>172?' pc-name-xs':' pc-name-s':'';
    // Long handles get one optional break near the middle, preferably at a
    // capital. Keep the original escaped name everywhere outside visible text.
    const displayName=size?name.replace(/[A-Za-z0-9_]{24,}/g,word=>{
      const mid=Math.floor(word.length/2), split=word.slice(mid-4,mid+5).search(/[a-z0-9][A-Z]/);
      const at=split<0?mid:mid-3+split;
      return word.slice(0,at)+'<wbr>'+word.slice(at);
    }):name;
    /* the projection, or the row's own form estimate for a line with no graded projection */
    const v=num(s.projection)?s.projection:num(r.dota_estimate?.projection)?r.dota_estimate.projection:null, est=v==null?/title="([^"]*)">([\d.]+)<small>([^<]*)/.exec(historyProjection(r,true))?.slice(1):null;
    const {edge,books}=cardEdge(r), past=cardPast(r), facts=cardFacts(r,f,sub);
    const reference=r.extra?.reference_only&&!unavailableReason(r)?reportedOdds(r):'';
    const sample=!num(f?.avg)&&researchWindows(r);
    const avgLabel=sample?.l10?.n===1?'Last game':'L'+sample?.l10?.n+' avg';
    const n=shownWindow(r,'l10')?.n;
    const recent=n===1?'Last':n>1&&n<10?'L'+n+' avg':'L10 avg';
    const own=[edge,s.ap==='payout'?figure('Basis','<b>Payout</b>','','Estimate based on payout only'):v!=null?figure(s.ap==='history'&&s.alternate_until?'Form proj.':'Proj',`<b>${v.toFixed(1)}</b>`):est?figure(esc(est[2]),`<b>${Number(est[1]).toFixed(1)}</b>`).replace('<span ',`<span title="${est[0]}" `):'',num(f?.avg)?figure(recent,`<b>${f.avg.toFixed(1)}</b>`):sample&&num(sample.avg10)?figure(avgLabel,`<b>${sample.avg10.toFixed(1)}</b>`):'',
      sample?figure('History',challengerHistory(r,sample)?'<b>Challenger</b>':sample.kind==='player'?'<b>Player only</b>':'<b>1H starts</b>','',historyScope(r,sample)):'',books].filter(Boolean);
    const take=n=>facts.splice(0,Math.max(0,n)).sort((x,y)=>/pc-n-opp/.test(x)-/pc-n-opp/.test(y));   /* the opponent's place stands last, where its words have room */
    if(past.length)past.push(...take(6-past.length));
    // The compact card footer is only one line. Give each available quote its
    // own labelled figure next to View only, including single-sided markets.
    if(priceRow(r)){
      const tone=r.comparison_only?'':' sc-seen-px';
      own.unshift(...listedPrices(r).map(([side,px])=>figure(side,`<b>${esc(px)}</b>`,tone)));
    }else own.push(...take(4-own.length));
    const bk=boardPlayerKey(r), propsOpen=openPlayers.has(bk), more=moreProps(r,group);
    return `<tr data-record="${k}" data-hub="expand" data-id="${k}" data-face-id="${esc(r.player.id||'')}" data-sc="1" data-offer-rev="${esc(r.offer.revision||'')}" class="h-row pg-card pc-is-${seal.kind}${pick?' pc-'+pick:''}${r.comparison_only?' h-comparison-offer':''}${open?' is-expanded':''}${sub?' is-sub':''}">`+
      `<td class="pc h-c-player">${sub?'':cardFace(r)}<button class="h-player" data-hub="expand" data-id="${k}" aria-haspopup="dialog" aria-expanded="${open}">`+
        `<span class="pc-l1"><b class="pc-name${size}">${displayName}</b><span class="h-c-line"><b class="pc-bet">${pick?`<span class="pc-side">${sideWord(pick)}</span> `:''}<span class="pc-num">${esc(r.offer.line)}</span></b></span></span>`+
        `<span class="pc-l2"><small>${meta}</small><span class="pc-stat">${kd?`<i class="pc-kind">${esc(kd)}</i>`:''}${esc(per?scopedStat(named(r)):statOf(r))}${per?` <i>${esc(per)}</i>`:''}</span></span></button></td>`+
      `<td class="pc h-c-scout"><div class="pc-seal">${seal.html}</div>${own.join('')}</td>`+
      (past.length?`<td class="pc h-c-hits">${past.join('')}</td>`:'')+
      (reference?`<td class="pc pc-reference"><span>Reference odds${r.offer.price_side_known===true && /[a-z]/i.test(reference)?'':' · side not supplied'}</span><b class="h-reported-odds">${esc(reference)}</b></td>`:'')+
      `<td class="pc h-c-compare">${cardBooks(r,cardRoom(more,sub,propsOpen))}${more?`<button class="h-prop-toggle" data-hub="player-props" data-id="${esc(bk)}" aria-expanded="${propsOpen}" aria-label="${propsOpen?'Hide':'Show'} ${more} more ${more===1?'prop':'props'} for ${name}">${propsOpen?`Hide ${more===1?'prop':'props'}`:`+${more} ${more===1?'prop':'props'}`}</button>`:''}`+
        `${sub||R.me.features?.genie!==true?'':`<button class="h-ask-btn" data-hub="ask-card" data-id="${k}" aria-label="Ask Genie about ${name}" title="Ask Genie">✦</button>`}`+
        `${sub?'':`<button class="h-star" data-hub="watch" data-id="${k}" aria-label="Watch ${name}" aria-pressed="${watched}">${watched?'★':'☆'}</button>`}${addControl(r)}</td></tr>`;
  }
  /* UI_NEXT: the row's Lines cell. One line = the app's name; more = a button that opens the ladder under the row, with the number
     of lines and apps and, when a filter or search is on, how many of them it matched (a grouped row never hides a matched line). */
  const filtering=()=>activeFilters()>0||H.book!=='all'||!!fold(H.q);
  function linesCell(g) {
    const r=g.main,open=openLadders.has(g.key),n=g.total;
    if(n<2)return `<span class="h-lines-one">${esc(r.offer.platform_label)}</span>`;
    const part=filtering()&&g.matched.length<n?`${g.matched.length} of ${n} match`:'';
    const range=g.values>1?`${g.lines[0].offer.line}–${g.lines[n-1].offer.line}`:`at ${r.offer.line}`;
    const say=`${open?'Hide':'Show'} all ${n} lines for ${r.player.name} ${r.market.stat_label}, ${g.books} ${g.books===1?'app':'apps'}, ${range}${part?', '+part:''}`;
    return `<button class="h-lines-btn" data-hub="ladder" data-id="${esc(g.key)}" aria-expanded="${open}" aria-label="${esc(say)}"><b>${open?'−':'+'}${n-1} ${n-1===1?'line':'lines'}</b><small>${g.books} ${g.books===1?'app':'apps'} · ${esc(range)}</small>${part?`<em>${esc(part)}</em>`:''}</button>`;
  }
  /* the ladder: every line of the prop by line then app, each with its prices and Grader's side, chance and letter for that line (the
     server's own numbers for that record); the best line for the row's Grader side is marked; a line adds to the slip from here */
  function ladderScout(q) {
    const s=q.scout;
    if(s.reliability && s.chance_withheld)return holdChip(s);
    if(C.oneSided(q))return `<span class="h-ld-none">${esc(C.oneSided(q))}</span>`;
    if(offFact(q))return `<span class="h-ld-side ${nfSide(q)}">Model ${nfSide(q)==='over'?'▲':'▼'} ${sideWord(nfSide(q))}</span>${s.chance_withheld||!num(nfP(q))?'':`<b class="h-ld-p">${pct(nfP(q))}</b>`}`;   /* os-3 (combined-1204: a withheld line prints no chance, not a dash) */
    const d=disp(s),bt=pushTip(s)?` title="${esc(pushTip(s))}" data-basis="excl_push"`:'';   /* pb-2: printed chances */
    if(s.side)return `<span class="h-ld-side ${s.side}">${s.side==='over'?'▲':'▼'} ${sideWord(s.side)}</span>${s.chance_withheld?'':chanceSpan(s,d.p_side,'b','h-ld-p')}`;   /* combined-1204: a withheld sided line prints no chance, not a dash */
    if(num(s.p_over)&&num(s.p_under)){const oo=q.offer.over?.offered!==false,uo=q.offer.under?.offered!==false;   /* H16: one offered side, one chance */
      return oo!==uo?`<span class="h-ld-both"${bt}>${oo?'O':'U'} ${pct(oo?d.p_over:d.p_under)} · ${oo?'Over':'Under'} only</span>`:`<span class="h-ld-both"${bt}>O ${pct(d.p_over)} · U ${pct(d.p_under)}</span>`;}
    return '';
  }
  function ladderHtml(g,cols) {
    const side=g.main.scout.side,dim=filtering()&&g.matched.length<g.total;
    const price=(q,sd)=>!q.offer[sd]?.offered?'<span class="h-ld-off">—</span>':esc(C.priceText(q,sd)||(q.market.line_type==='standard'?'Std':C.lineLabel(q)));
    const act=q=>{const k=esc(key(q)),on=C.onSlip(q),nm=esc(q.player.name);
      if(R.boards[q.sport]?.refreshFailed||q.extra||C.oneSided(q)||notOffered(q)||infoOnly(q)||!['prizepicks','underdog'].includes(q.offer.platform))return `<button class="h-ld-act" data-hub="expand" data-id="${k}" aria-label="Open ${nm} ${esc(q.offer.platform_label)} ${esc(q.offer.line)}">Card</button>`;
      const choose=!q.scout.side||!q.offer[q.scout.side]?.offered;
      if(!on&&!choose&&C.personal0u?.(q))return `<button class="h-ld-act" data-hub="add" data-id="${k}" data-own-0u aria-label="${esc(ownAdd(q,q.offer.platform_label))}">${ownWord()}</button>`;
      return `<button class="h-ld-act${on?' is-on':''}" data-hub="add" data-id="${k}" aria-label="${on?`On slip: ${nm} ${esc(q.offer.platform_label)} ${esc(q.offer.line)}`:choose?`Choose a side for ${nm} ${esc(q.offer.platform_label)} ${esc(q.offer.line)}`:`Add ${nm} ${sideWord(q.scout.side)} ${esc(q.offer.line)} on ${esc(q.offer.platform_label)} to slip`}">${on?'On slip':choose?'Side':'+ Add'}</button>`;};
    const body=g.lines.map(q=>{const k=key(q),kind=kindOf(q)||(q.market.line_type!=='standard'?C.lineLabel(q):''),hit=g.match.has(lineId(q));
      return `<tr class="${[k===key(g.main)?'is-main':'',dim&&!hit?'is-dim':'',dim&&hit?'is-match':'',H.detail===k?'is-open':''].filter(Boolean).join(' ')}" data-line="${esc(k)}">
        <th scope="row"><button class="h-ld-book" data-hub="expand" data-id="${esc(k)}" aria-label="Open the card for ${esc(q.offer.platform_label)} ${esc(q.offer.line)}">${H.research?.bookLogo?.(q.offer.platform)||''}${esc(q.offer.platform_label)}${kind?` <em class="u-lt u-lt-${esc(String(kind).toLowerCase())}">${esc(kind)}</em>`:''}</button>${bookPriceSummary(q,true)}</th>
        <td class="h-ld-line"><b>${esc(q.offer.line)}</b>${g.best&&key(g.best)===k?`<em class="h-ld-best">Best ${sideWord(side)}</em>`:''}${q.offer.moved_from!=null?`<small>was ${esc(q.offer.moved_from)}</small>`:''}${oddsLine(q)}</td>
        <td class="h-ld-px">${price(q,'over')}</td><td class="h-ld-px">${price(q,'under')}</td>
        <td class="h-ld-scout">${ladderScout(q)}<span class="h-ld-grade">${notOffered(q)||q.scout.side&&!q.scout.hold&&!q.scout.line_chance&&!C.oneSided(q)?gradeChip(q):q.scout.hold?.short&&!C.oneSided(q)?holdChip(q.scout):''}</span></td>
        <td class="h-ld-do">${act(q)}</td></tr>`;}).join('');
    return `<tr class="h-ladder-row h-span-row" data-ladder="${esc(g.key)}"><td colspan="${cols}"><div class="h-ladder"><table class="h-ladder-table" aria-label="${esc(`All ${g.total} lines for ${g.main.player.name} ${g.main.market.stat_label}`)}"><thead><tr><th scope="col">App</th><th scope="col">Line</th><th scope="col">Over</th><th scope="col">Under</th><th scope="col">Grader</th><th scope="col"><span class="u-sr">Slip</span></th></tr></thead><tbody>${body}</tbody></table>${dim?`<p class="h-ladder-note">${g.matched.length} of ${g.total} lines match the filters; the rest are listed dimmed.</p>`:''}</div></td></tr>`;
  }
  /* by player: one header per player (sticky while their props scroll), then their props by stat */
  function playerRow(p,cols) {
    const r=p.first,watched=starred(r);
    return `<tr class="h-player-row h-span-row" data-player="${esc(p.key)}"><td colspan="${cols}"><div class="h-player-head" data-face-id="${esc(r.player.id||'')}">${faceOf(r,24)}<b>${esc(r.player.name)}</b>${rowRole(r)}<span>${esc(r.player.team)}${r.player.opponent?` vs ${esc(r.player.opponent)}`:''} · ${SPORTS[r.sport]}</span><small>${plural(p.props.length,'prop')} · ${plural(p.lines,'line')}</small><button class="h-star" data-hub="watch" data-id="${esc(key(r))}" aria-label="Watch ${esc(r.player.name)}" aria-pressed="${watched}">${watched?'★':'☆'}</button></div></td></tr>`;
  }
  /* ct-1204d (card speed): a prop group's line keys as the board last drew them, so markOpen can tell a group row its line is open */
  const LINES_OF=new Map();
  /* ct-1204d (card speed): opening, switching or closing a card changes only which board row reads open. The rows are marked in
     place (the full board rebuild took ~100 ms of the click on live, Dec 5). smooth-1231: an open prop whose row is not on this page of
     the board changes nothing on the board either (the open prop decides no row, order or count), so no caller paints the board for it:
     every tap on another prop rebuilt all of it for the same rows. Data that did change paints the board by itself. Display only. */
  function markOpen() {
    const box=$('hub-rows');
    if(!isOpen()||H.section!=='board'||!box)return;
    const want=H.expanded;
    box.querySelectorAll('tr[data-record]').forEach(tr=>{
      const k=tr.dataset.id,p=tr.dataset.prop;
      const open=!!k&&(want===k||H.detail===k||(!!p&&!!H.detail&&(LINES_OF.get(p)||[]).includes(H.detail)));
      // Only the expanded marker and its paired aria attribute change in place on a prop row.
      // Closing after opening restores the exact rendered state, so the next route paint can reuse it.
      const expanded=tr.classList.contains('is-expanded');
      if(expanded!==open){
        tr.__renderedOpen??=expanded;
        tr.classList.toggle('is-expanded',open);
        tr.__changed=tr.__renderedOpen!==open;
      }
      const b=tr.querySelector('.h-player');if(b&&b.getAttribute('aria-expanded')!==String(open))b.setAttribute('aria-expanded',String(open));
    });
    box.querySelectorAll('tr[data-line]').forEach(tr=>{const o=!!H.detail&&tr.dataset.line===H.detail;if(tr.classList.contains('is-open')!==o){tr.classList.toggle('is-open',o);const own=tr.closest('#hub-rows>tr');if(own)own.__changed=true;}});
  }
  function paintRowsNext(list,cols,headers) {
    const groups=boardGroups(list),players=byPlayer(groups),units=players?groupPlayers(groups):groups,size=players?PAGE_PLAYERS:PAGE_PROPS,pages=Math.max(1,Math.ceil(units.length/size));
    H.page=Math.min(H.page,pages-1);
    const page=units.slice(H.page*size,(H.page+1)*size);
    let last=null;
    LINES_OF.clear();
    // A late preferences or slip response must not detach an unchanged row during a press.
    // Reuse the same reconciler as the classic board. Keep the open ladder with its prop.
    const parts=[],part=(html,r)=>parts.push(boardPart(html,r));
    const prop=g=>{
      g.prepare?.();g.inPlayer=players;LINES_OF.set(g.key,g.lines.map(key));
      part(row(g.main,null,g)+(openLadders.has(g.key)&&g.total>1?ladderHtml(g,cols):''),g.main);
    };
    for(const u of page){
      const r=players?u.first:u.main,gk=gameKey(r);
      if(headers&&gk!==last)part(gameRow(r,list,cols));
      last=gk;
      if(players){part(playerRow(u,cols));u.props.forEach(prop);}else prop(u);
    }
    putRows($('hub-rows'),parts);rowFlags($('hub-rows'));
    $('hub-table').classList.toggle('h-by-player',players);
    const nPlayers=new Set(groups.map(g=>g.player)).size;
    $('hub-count').textContent=`${plural(nPlayers,'player')} · ${plural(groups.length,'prop')} · ${plural(list.length,'line')}`;
    $('hub-board-section').querySelectorAll('[data-hub="group-by"]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.id===(players?'player':'prop'))));
    return {n:units.length,size,pages,word:players?'players':'props'};
  }
  /* the game header row: matchup, sport, start and countdown once per game; a click shows only that game (and back) */
  function gameRow(r,list,cols) {
    const g=gameKey(r), on=H.game===g, books=[...new Set(list.filter(x=>gameKey(x)===g).map(x=>BOOK_SHORT[x.offer.platform]||x.offer.platform_label))].join(', ');
    return `<tr class="h-game-row" data-game="${esc(g)}"><td colspan="${cols}"><button class="h-game-head" data-hub="game" data-id="${esc(g)}" aria-pressed="${on}" aria-label="${esc((on?'Show all games, now showing ':'Show only ')+r.event.label)}"><b class="h-match">${esc(r.event.label)}</b><span>${eventTag(r)} · ${esc(when(r.event.start_utc))}</span>${countdownHtml(r)}<small>${esc(books)}</small><em>${on?'All games ✕':'This game →'}</em></button></td></tr>`;
  }
  /* each sortable header is a button: a click sorts by it, a second click turns the order around; the arrow is drawn by CSS from
     data-sort, so the header text stays the column's name */
  const sortState = k => H.sortBy===k?(H.sortDir==='asc'?'ascending':'descending'):'none';
  const sortBtn = (k,label,extra='') => `<button class="h-th-sort" data-hub="sort-col" data-id="${k}" data-sort="${sortState(k)}" aria-label="Sort by ${esc(sortName(k))}${H.sortBy===k?`, now ${H.sortDir==='asc'?'low to high':'high to low'}`:''}"><span class="h-th-l">${label}</span>${extra}</button>`;
  function headHtml(showEdge) {
    return `<tr><th class="h-c-watch"><span class="u-sr">Watch</span></th><th class="h-c-player" aria-sort="${sortState('player')}">${sortBtn('player','Player')}${H.research?.tileLabel?.()||''}</th><th class="h-c-market">Market</th><th class="h-c-line" aria-sort="${sortState('line')}">${sortBtn('line','Line')}</th><th class="h-c-proj">Proj.</th><th class="h-c-scout" title="Grader chance (model estimate) and grade" aria-sort="${sortState('chance')}">${sortBtn('chance','Grader')}</th>`
      +`<th class="h-c-hits"><span class="h-strip h-strip-head">${STRIP.map(([w,l])=>`<i class="h-strip-th" title="${esc(STRIP_TITLE[w])}">${sortBtn(w,l)}</i>`).join('')}</span></th>`
      +(showEdge?`<th class="h-c-edge" title="${esc(EDGE_WHY())}" aria-sort="${sortState('edge')}">${sortBtn('edge','Edge',' <small>vs break-even</small>')}</th>`:'')
      +(MXC()?`<th class="h-c-medge" title="${esc(MX_WHY())}" aria-sort="${sortState('medge')}">${sortBtn('medge','Market edge',' <small>books vs break-even</small>')}</th>`:'')
      +`<th class="h-c-compare">${NEXT?'Lines':'Compare'}</th>`+'<th class="h-c-add"><span class="u-sr">Add to slip</span></th></tr>';
  }
  /* QoL 4 (section 7, 2026-11-30): source health from the server's own feed state in the cached board body (feeds[p].state / at),
     never a client threshold (the 2 h offer-age rule is gone: it named a book as behind while printing its fresh feed time, and it
     fired on 'empty'). A book counts as delayed only when the server says its lines are not current ('stale' or 'failed'); the page
     then leaves those lines off the board and out of Auto-build (unavailableReason), and the server's recheck holds a slip leg from it.
     'ok', 'empty' (nothing listed) and 'loading' (the first read after a restart) are not delays: no line at all. A board read that
     failed on this page names the sport. One function, one text: the board (#hub-sources), the Slips page and an empty board all show it.
     Since when: a 'stale' feed's at is its last good read (CS2 / LoL / PrizePicks per book; NBA / NFL one board time for every book). A 'failed' feed's at can be the failed attempt (soccer / tennis), so
     its time is the newest line read from that book on the board, and none is printed when the board holds none. Books behind at
     one shared time (NBA / NFL) are listed together with that one time. Never a raw feed key or
     the feed's error text. */
  const SEEN=new WeakMap();   /* newest offer read time per platform, once per board read (records are replaced on every read) */
  const newestSeen=(b,p)=>{let m=SEEN.get(b.recs);if(!m){m=new Map();for(const r of b.recs.values()){const t=Date.parse(r.offer.seen_at);if(Number.isFinite(t)&&t>(m.get(r.offer.platform)||0))m.set(r.offer.platform,t);}SEEN.set(b.recs,m);}return m.get(p)||NaN;};
  const checkedAgo=t=>{if(!Number.isFinite(t)||t<=0)return '';const m=Math.max(0,Math.floor((Date.now()-t)/60000));
    return m<1?'checked just now':m<60?`checked ${m} min ago`:m<2880?`checked ${Math.floor(m/60)} h ago`:`checked ${Math.floor(m/1440)} days ago`;};
  const FEED_LATE=new Set(['stale','failed']);
  /* audit-ev-1210: ONE freshness language for the EV, Arbitrage and Moneylines empty states. kind 'stale': the prices passed their age
     limit (when the source was last read, and that its lines come back at the next good read); 'none': prices are current and
     nothing qualifies; 'no_games': nothing to price. o: {at: the source's last check (ms), source: what was read, detail (text) or
     html (already escaped)}. Words only: every price-age rule and threshold stays where it is. */
  function freshState(kind,o={}){
    const ago=checkedAgo(o.at),body=o.html!=null?String(o.html):esc(o.detail||''),src=o.source?esc(o.source)+' ':'';
    if(kind==='stale')return `<b class="h-empty-title">Prices too old</b>${body?body+' ':''}${ago?`Last good read: ${src}${ago}. `:''}Lines come back at the next good read.`;
    if(kind==='none')return `<b class="h-empty-title">No qualifying edge right now</b>${body?body+' ':''}${ago?`Prices are current: ${src}${ago}.`:'Prices are current.'}`;
    return `<b class="h-empty-title">No games right now</b>${body||'No upcoming games have prices to check.'}`;
  }
  window.GraderFresh={state:freshState,ago:checkedAgo};
  function sourceDelays(sports) {
    const out=[];
    for(const s of sports) {
      const b=R.boards[s];if(!b?.at&&!(b?.early&&b.refreshFailed))continue;
      if(b.error||b.refreshFailed){out.push({n:1,read:true,retained:!b.error&&Array.from((b.first||b).recs.values()).some(r=>!unavailableReason(r)),sport:SPORTS[s]||s,text:`${SPORTS[s]||s} · the last refresh did not complete`});continue;}
      const feeds=Object.entries(b.feeds||{}).filter(([p,f])=>f&&C.PLATFORMS[p]?.label), late=feeds.filter(([,f])=>FEED_LATE.has(f.state));
      if(!late.length)continue;
      const since=([p,f])=>f.state==='stale'?(Date.parse(f.at)||newestSeen(b,p)):newestSeen(b,p);
      if(late.length>1&&new Set(late.map(([,f])=>f.state+'|'+f.at)).size===1){out.push({n:late.length,sport:SPORTS[s]||s,books:late.map(([p])=>C.PLATFORMS[p].label),text:[SPORTS[s]||s,late.map(([p])=>C.PLATFORMS[p].label).join(', '),checkedAgo(since(late[0]))].filter(Boolean).join(' · ')});continue;}
      late.forEach(e=>out.push({n:1,sport:SPORTS[s]||s,books:[C.PLATFORMS[e[0]].label],text:[SPORTS[s]||s,C.PLATFORMS[e[0]].label,checkedAgo(since(e))].filter(Boolean).join(' · ')}));
    }
    return out;
  }
  /* the one text: what is delayed, since when, and what it means for the lines on screen (definite facts, no status word). A feed the
     server holds back is out of Auto-build too (slip_quality.exclusion reads the same feed state); a board read that failed on this
     page hides that sport's lines here only (Auto-build pools from the server's own board), so its sentence names the board only. */
  function sourcesText(sports,lateOnly=false) {
    const out=sourceDelays(sports).filter(x=>!lateOnly||!x.read);
    if(!out.length)return '';
    const one=out.length===1&&out[0].n===1, reads=out.filter(x=>x.read).length;
    const why=!reads?`${one?'Its':'Their'} lines stay off the board and out of Auto-build until ${one?'it updates':'they update'}.`
      :one&&out[0].retained?'Recent lines are read-only while we reconnect.'
      :reads===out.length?`${one?'Its':'Their'} lines stay off this board until a refresh completes.`
      :'Their lines stay off this board until each source updates and a refresh completes.';
    if(sports.length>1 && out.length>1){
      const list=read=>esc(out.filter(x=>!!x.read===read).map(x=>read?x.sport:x.sport+' '+x.books.join(', ')).join('; '));
      return [reads<out.length?'Some lines are hidden from the board and Auto-build until prices update ('+list(false)+').':'',
        reads?'Refresh to reload '+list(true)+'.':'','Slip legs are rechecked before tracking.'].filter(Boolean).join(' ');
    }
    return `<b>Source updates:</b> <span class="h-src-items">${out.map(x=>esc(x.text)).join('; ')}.</span> <span class="h-src-why">${why} Slip legs are rechecked before tracking.</span>`;
  }
  /* launch 2.2: a board that did not load is one calm message with one button. With no line on screen the empty card says it; with lines on
     screen this line does. Slips says nothing about it: a slip has its own check. Books whose prices are late keep their own words. */
  const joined=a=>a.length<2?a.join(''):a.slice(0,-1).join(', ')+' and '+a[a.length-1];
  const boardStarting=s=>{const b=R.boards[s];return !!(b?.starting&&b.retry&&(b.error||!b.early&&!b.recs.size));};
  const unread=()=>visibleSports().filter(s=>{const b=R.boards[s];return !!b&&(b.at||b.early)&&(b.error||b.refreshFailed)&&!boardStarting(s);});
  const unreadName=on=>H.sport==='all'&&on.length>2&&on.length===visibleSports().length?'The board':esc(joined(on.map(s=>SPORTS[s]||s)));
  const againButton=()=>`<button data-hub="refresh"${H.askedAgain?' aria-disabled="true"':''}>${H.askedAgain?'Trying…':'Try again'}</button>`;
  const failCard=on=>`<b class="h-empty-title" role="status" data-failed>${unreadName(on)} did not load</b>${againButton()}`;
  function sourcesHtml(told=false) {
    if(launched('failed')){
      const late=sourcesText(visibleSports(),true), on=told?[]:unread();
      const seen=on.filter(s=>{const b=R.boards[s];return !b.error&&[...(b.first||b).recs.values()].some(r=>!unavailableReason(r));});
      const gone=on.filter(s=>!seen.includes(s)), say=[gone.length?`<b>${unreadName(gone)} did not load.</b>`:'',seen.length?`<b>${unreadName(seen)} did not refresh.</b> You see the last lines we have.`:''].filter(Boolean).join(' ');
      return late||say?`<p${say&&!late?' class="h-unread"':''}>${say&&!late?`<span>${say}</span>`:[say,late].filter(Boolean).join(' ')} ${on.length?againButton():'<button data-hub="refresh">Refresh</button>'}</p>`:'';
    }
    const t=sourcesText(visibleSports());
    return t?`<p>${t} <button data-hub="refresh">Refresh</button></p>`:'';
  }
  /* the Slips page: the same text for every board this page has already read (no extra read), at the top of Slips */
  function paintStudioSources() {
    const sec=$('hub-studio-section');if(!sec||sec.hidden)return;
    let box=$('hub-studio-sources');
    if(!box){box=document.createElement('div');box.id='hub-studio-sources';box.className='h-sources';box.setAttribute('role','status');}
    const tabs=sec.querySelector('.h-studio-tabs');
    if(tabs&&box.nextElementSibling!==tabs)tabs.before(box);else if(!tabs&&!box.parentNode)sec.prepend(box);
    const t=sourcesText(allowed().filter(s=>R.boards[s]?.at),launched('failed')), html=t?`<p>${t}</p>`:'';
    if(box.innerHTML!==html)box.innerHTML=html;
  }
  setTimeout(()=>{   /* after the hub's markup is in: repaint when Slips opens and after each Auto-build run (it re-reads the boards) */
    const sec=$('hub-studio-section'),st=$('hub-generation-status');if(!sec)return;
    const run=()=>{try{paintStudioSources();}catch(e){/* the Slips page keeps its own content */}};
    new MutationObserver(run).observe(sec,{attributes:true,attributeFilter:['hidden']});
    if(st)new MutationObserver(run).observe(st,{childList:true,characterData:true,subtree:true});
    run();
  },0);
  /* an empty board says only what the member can act on: how many current lines the filters hide (with Clear filters), or that no
     current line exists (with Refresh). Owner rule: a failed, stale or held line is left off, never labelled. When the visible boards
     did not load, it says so (not "No current lines"); when a source is delayed, the source line above names it. */
  /* qol-1223 (features.qol, SCOUT_QOL_1223): the chosen app stays through Clear filters, and an empty board names what emptied it
     with one tap per way out. Only ways that really bring lines back are offered; the counts are the chosen app's own lines. */
  const QOL=()=>R.me.features?.qol===true&&V3UI();
  const appName=id=>C.PLATFORMS[id]?.label||EXTRA?.find(x=>x.id===id)?.label||H.research?.exchange?.bookName?.(id)||id;
  function emptyHelp(f,base) {
    const on=base.filter(r=>H.sport==='all'||r.sport===H.sport), mine=on.filter(r=>f.book==='all'||r.offer.platform===f.book), where=f.book==='all'?'':' on '+appName(f.book), sport=H.sport==='all'?'':SPORTS[H.sport]+' ';
    if(H.research?.active()||f.q&&H.research?.exchange&&isExchange(H.book))return '';
    const back=(text,action,id)=>`<button data-hub="${action}"${id==null?'':` data-id="${esc(id)}"`}>${text}</button>`;
    if(!mine.length)return on.length&&f.book!=='all'&&!isExtra(f.book)&&!isExchange(f.book)?`<b class="h-empty-title" role="status">${esc(appName(f.book))} has no ${esc(sport)}lines right now</b>${back('Show all apps','book','all')}`:'';
    const left=mine.filter(r=>!matches(r,f)).length;if(!left)return '';
    const without=k=>mine.filter(r=>matches(r,{...f,[k]:k==='q'?'':typeof f[k]==='boolean'?false:'all'})).length;
    const WAYS=[['minGrade','Show all grades',`${f.minGrade} or better`],['stat','Show all markets',$('hub-stat').selectedOptions[0]?.textContent||'line in this market'],['league','Show all leagues',$('hub-league')?.selectedOptions[0]?.textContent||'line in this league'],
      ['game','Show all games','line for this game'],['side','Show both sides',f.side==='over'?'Over':'Under'],['watched','Show every player','player from your watchlist'],['soonOnly','Show later games','game starting within the hour'],
      ['movedOnly','Show lines that did not move','moved line'],['onlyDiff','Show matching lines','line that differs between apps'],['freshOnly','Show every line','fresh line']]
      .filter(([k])=>typeof f[k]==='boolean'?f[k]:f[k]&&f[k]!=='all');
    const word=String(f.q||'').trim(), n=`${left.toLocaleString()} ${left===1?'line':'lines'} hidden by `;
    let title,note,ways=[];
    if(word){
      /* the player may be on another sport's board that is already here: named with one tap, no request */
      const all={...f,sport:'all',stat:'all',league:'all',game:'all',side:'all',minGrade:'all',onlyDiff:false,watched:false,freshOnly:false,soonOnly:false,movedOnly:false}, seen=new Map();
      if(H.sport!=='all')for(const r of liveOf(H.records)){if(r.sport!==H.sport&&!seen.has(r.sport)&&matches(r,all))seen.set(r.sport,r);if(seen.size>2)break;}
      title=`No ${esc(sport)}player matches “${esc(word)}”${esc(where)}`;note=n+(WAYS.length?'your search and filters':`your search “${esc(word)}”`);
      if(WAYS.length&&mine.some(r=>matches(r,{...all,sport:f.sport})))ways.push(back('Clear the filters, keep the search','qol-keep-search'));
      for(const [s,r] of seen)ways.push(back(`${esc(SPORTS[s])} · ${esc(r.player.name)} · ${esc(r.market.stat_label||r.market.stat)}`,'sport',s));
      if(H.sport!=='all'&&!seen.size)ways.push(back('Search all sports','sport','all'));
      if(f.book!=='all'&&!isExtra(f.book)&&!isExchange(f.book)&&on.some(r=>matches(r,{...f,book:'all'})))ways.push(back('Show all apps','book','all'));
      ways.push(back(WAYS.length?'Clear filters':'Clear search','clear-filters'));
    }else{
      if(!WAYS.length)return '';
      title=WAYS.length===1?`No ${esc(WAYS[0][2])}${esc(where)} right now`:`Nothing${esc(where)} fits all ${WAYS.length} filters`;note=n+'filters';
      for(const [k,text] of WAYS){const c=without(k);if(c)ways.push(back(`${text} <small>${c.toLocaleString()}</small>`,k==='game'?'game-clear':'filter-remove',k==='game'?null:k));}
      if(f.book!=='all'&&!isExtra(f.book)&&!isExchange(f.book)&&on.some(r=>matches(r,{...f,book:'all'})))ways.push(back('Show all apps','book','all'));
      if(WAYS.length>1||!ways.length)ways.push(back('Clear filters','clear-filters'));
      else if(!ways.some(w=>w.includes('clear-filters')))ways.push(back('Clear filters','clear-filters'));
    }
    return `<b class="h-empty-title" role="status">${title}</b><span class="q-empty-note">${note}</span><span class="q-ways">${ways.join('')}</span>`;
  }
  function emptyReasons() {
    /* qa-boards-1210 (boards-3) + books-3: an extra book's tab is read from its own book board and counts only ITS rows. While that read
       runs, or when its feed is stale / failing / empty, the reason is said once, here (the banner above steps aside while the board is
       empty), never "4,101 lines hidden by filters" (those were the other apps' lines, counted against this book's toggle) */
    if(isExtra(H.book)){
      const u=extraUnready();
      if(u)return `<b class="h-empty-title" role="status">${u.text}</b>${u.loading?'':u.none?'<button data-hub="book" data-id="all">Show all books</button>':'<button data-hub="refresh">Refresh</button>'}`;
    }
    if(H.alternateCount&&!includeAlternates())
      return '<b class="h-empty-title">Only alternate lines match</b><button data-hub="include-alts">Show alternate lines</button>';
    const f=boardFilter(), base=tabLines(), help=QOL()?emptyHelp(f,base):'';if(help)return help;
    const hidden=base.filter(r=>(H.sport==='all'||r.sport===H.sport)&&!matches(r,f)).length;
    /* H17: an empty search says it is the search ("15 lines hidden by filters" with only a search typed) */
    const q=NEXT||V3UI()?String(H.q||'').trim():'',only=q&&!activeFilters()&&H.book==='all';
    if(hidden)return `<b class="h-empty-title">${hidden.toLocaleString()} ${hidden===1?'line':'lines'} hidden by ${only?`your search “${esc(q)}”`:q?'your search and filters':'filters'}</b><button data-hub="clear-filters">${only?'Clear search':'Clear filters'}</button>`;
    /* books-3: a book read ok with nothing on this tab says so, with the way back to every book */
    if(isExtra(H.book))return `<b class="h-empty-title">${noLinesText()}</b><button data-hub="book" data-id="all">Show all books</button>`;
    if(launched('failed')){const on=unread();if(on.length)return failCard(on);}
    if(emptySport())return emptySportHtml();
    if(H.sport!=='all'&&R.boards[H.sport]?.retry&&R.boards[H.sport]?.refreshFailed)
      return '<b class="h-empty-title" role="status">Reconnecting to '+esc(SPORTS[H.sport])+'</b><button data-hub="refresh">Retry now</button>';
    const read=visibleSports().filter(s=>R.boards[s]?.at);
    if(read.length&&read.every(s=>R.boards[s].error))return '<b class="h-empty-title">The last refresh did not complete</b><button data-hub="refresh">Try again</button>';
    return '<b class="h-empty-title">No current lines</b><button data-hub="refresh">Refresh</button>';
  }
  function installCols() {
    if(COLS)$('u-hub').classList.add('h-cols');
    setInterval(()=>{if(!isOpen()||document.hidden)return;document.querySelectorAll('#u-hub .h-countdown[data-start]').forEach(el=>{const t=countdown(el.dataset.start);if(el.textContent!==t)el.textContent=t;el.classList.toggle('soon',Date.parse(el.dataset.start)-Date.now()<=3600000);});},30000);
  }
  /* #30 / H13: the tab title names the sport on the board (it stayed "Prop Grader · CS2" on every sport; /sports said "Slate · NBA") */
  function hubTitle() {
    const t=H.section==='board'?`Prop Grader · ${H.sport==='all'?'All sports':SPORTS[H.sport]||H.sport}`:`${TITLES[H.section]||'Player props'} · Prop Grader`;
    const c=QOL()&&cardOpen()&&rec(H.expanded), now=c?`${c.player.name} · ${c.market.stat_label} ${c.offer.line} · Prop Grader`:t;
    if(document.title!==now)document.title=now;
  }
  /* audit-1215 #12: the book tab's rows go to the v3 board like the main board's (upgrade.js publishBoard), once per new list */
  let extraPub=null;
  function publishExtra(){
    if(H.extraRecs===extraPub||typeof document==='undefined'||typeof CustomEvent!=='function')return;
    const had=!!extraPub?.length;extraPub=H.extraRecs;
    if(!had&&!H.extraRecs.length)return;   /* nothing published and nothing to publish (first paint, a fresh empty list): no event, no v3 re-run */
    document.dispatchEvent(new CustomEvent('scout-board-committed',{detail:{sport:'extra:books',records:H.extraRecs.length?new Map(H.extraRecs.map(r=>[key(r),r])):null}}));
  }
  // Match the unfiltered tab inventory. A stale or expired record cannot
  // keep a missing tab selected. Search, book and member filters still can.
  const someOpen=recs=>{for(const r of recs.values())if(!C.started(r)&&!unavailableReason(r))return true;return false;};
  /* smooth-1231: on a phone the open card lies over the whole board, and each board read, price that ran out, saved pick or history that
     landed rebuilt the board under it: a third of a second in which the card answered no finger. Nobody can see that board, so it is
     owed, and painted once: when the member has let go of the card for a moment, or at the latest as the card closes, before the board
     is seen. The clock of the open line and of the slip's picks goes on meanwhile. The desktop board, in sight beside the card, is
     painted at once as before. */
  const REST_MS=1500;
  let owed=false,owedRetiring=false,owedTimer=0,lastTouch=0,drawn=[];
  const boardCovered=()=>cardOpen()&&!DESKTOP.matches&&isOpen()&&H.section==='board';
  function payBoard(now){
    clearTimeout(owedTimer);owedTimer=0;
    if(!owed)return;
    if(boardCovered()&&now!==true){
      const rest=document.hidden||H.going||H.detailState==='loading'?REST_MS:lastTouch+REST_MS-performance.now();
      if(rest>0){owedTimer=setTimeout(payBoard,rest);return;}
    }
    /* the row at the top of the list stays where it is, whatever this paint adds or takes above it: Back returns to the same place */
    const c=$('hub-center'),from=()=>c.getBoundingClientRect().top,at=c?.scrollTop>40&&H.section==='board'?[...$('hub-rows').querySelectorAll(':scope>tr[data-record]')].find(n=>n.getBoundingClientRect().bottom>from()+1):null,
      y=at?at.getBoundingClientRect().top-from():0,was=retiringGames;
    retiringGames=was||owedRetiring;                           /* only games that began: such a paint never leaves the sport */
    try{paintBoard(true);}finally{retiringGames=was;}
    const row=at&&(at.isConnected?at:$('hub-rows').querySelector(`:scope>tr[data-record="${CSS.escape(at.dataset.record)}"]`));
    if(row?.getClientRects().length){const d=row.getBoundingClientRect().top-from()-y;if(Math.abs(d)>.5)c.scrollTop+=d;}
  }
  /* rec() for many rows in one go: each rec() reads the whole board from its start, and forty rows with all their props did that
     thousands of times (four seconds on a phone, with nobody touching anything). One index, for this turn only; the same first match. */
  function recsById(){
    const at=new Map();
    for(const list of [H.records,H.extraRecs,FAST&&H.shown||[]])for(const r of list){const k=key(r);if(!at.has(k))at.set(k,r);}
    return id=>at.get(id)||H.cardRecs?.get(id);
  }
  /* what ran out while the board is owed (a price, a stake, an estimate) leaves the rows drawn on this page at its own moment, as it
     leaves the card: only those rows are read and written again, the order and the rest of the board follow with the owed paint */
  function expireRows(){
    if(!owed||NEXT)return;
    const all=!LIVE, rec=recsById();if(all){LIVE=new Map();LIVE.wide=innerWidth;}
    try{
      const gone=r=>!r||C.started(r)||!!unavailableReason(r), parts=[];
      for(const d of drawn){
        const r=d.id&&rec(d.id);
        if(!d.id)parts.push(d.part);
        else if(!gone(r)){const g=d.group?.map(x=>rec(key(x))).filter(x=>!gone(x));parts.push(d.part=rowPart(r,()=>row(r,g)));}
      }
      putRows($('hub-rows'),parts);rowFlags($('hub-rows'));
    }finally{if(all)LIVE=null;}
  }
  for(const type of ['pointerdown','touchmove','scroll','wheel','keydown'])document.addEventListener(type,()=>{lastTouch=performance.now();},{capture:true,passive:true});
  function paintBoard(due) {
    if(due!==true&&boardCovered()){
      laterJobs.delete('board');publishExtra();hubTitle();
      const rec=recsById(), open=rec(H.detail);
      openLines([...new Set([open,rec(H.expanded),...(open?C.siblings(open):[]),...T.legs.map(l=>R.boards[l.sport]?.recs?.get(C.offerKey(l.book,l.row_id))),...drawn.map(d=>d.id&&rec(d.id))])].filter(Boolean));   /* asks the expiry clock for their deadlines, as the board's own pass does */
      owedRetiring=retiringGames&&(!owed||owedRetiring);owed=true;if(!owedTimer)owedTimer=setTimeout(payBoard,REST_MS);
      boardShown.slip=slipKeys();                              /* the picks the card now shows: an Undo is a change again, and said at once */
      paintStrip();                                            /* the open card's own line, Add and stake: in sight, so now, as with every board paint */
      return;
    }
    if(FAST&&!LIVE){LIVE=new Map();LIVE.wide=innerWidth;try{return paintBoard(true);}finally{LIVE=null;}}      /* the width before the first change: asked for in the middle, it laid the whole page out */
    laterJobs.delete('board');                                 /* speed-1222: this paint is the queued one */
    publishExtra();
    if(!isOpen()||H.section!=='board') return;
    owed=false;
    if(!retiringGames&&!H.loading&&H.sport!=='all'&&R.boards[H.sport]?.at&&!R.boards[H.sport].error&&!R.boards[H.sport].refreshFailed&&
       !(slateHints.get(H.sport)?.at>R.boards[H.sport].at&&slateHints.get(H.sport).books.length)&&
       !isExtra(H.book)&&!isExchange(H.book)&&!keepsEmpty()&&!someOpen(R.boards[H.sport].recs)){
      /* my-sports-1223: the page opened on the member's first sport and it has no lines today: their next one */
      const next=H.mySport===H.sport&&!H.detail&&!H.pendingOpen?mySports().slice(mySports().indexOf(H.sport)+1).find(s=>allowed().includes(s)&&!noLines(s)):null;
      if(next){openMine(next);return;}
      Object.assign(H,{sport:'all',stat:'all',league:'all',game:'all',page:0});
      if(!H.detail&&!H.pending&&location.hash.includes('sport=')){
        const [prefix,query]=location.hash.split('?'),params=new URLSearchParams(query);
        params.delete('sport');
        history.replaceState(history.state,'',prefix+(params.size?'?'+params:''));
      }
      if(allowed().some(s=>!R.boards[s]?.at))queueMicrotask(()=>{if(H.sport==='all'&&!H.loading)load(false);});
    }
    // A faster sport may finish between two batched paints of All. Never mix
    // first-page placeholders with the full board's grouping or a +props
    // button vanishes for one frame, cancelling an active touch.
    if(H.shown&&[...paintedBoards].some(([s,b])=>b.first!==(R.boards[s]?.first||null)))collectBoards();
    const restoreFocus=focusAfter($('hub-board-section'));
    restoreLater();
    syncFields(true);
    hubTitle();
    let list=rows();
    /* board-first-1222: rows from the short first copy stay only while they are provably this tab's own first page; else as if it never came */
    if(H.shown&&onFirst()&&!firstProof(list)){R.first.drop(visibleSports());collectBoards();syncFields(true);list=rows();}
    priceSearch(list);
    const grouped=new Map(), firsts=onFirst();
    boardShown={rows:list.length,slip:slipKeys(),hits:R.hits,complete:R.hitsComplete};             /* speed-1222: what this paint showed (load's first paint, refreshSlip) */
    /* the default sort fell back to start time: the menu names the order on screen (the saved choice is unchanged) */
    if(H.sortFallback&&!H.sortChosen)$('hub-sort').value='start';
    if(!NEXT)for(const r of list){const k=boardPlayerKey(r);if(!grouped.has(k))grouped.set(k,[]);grouped.get(k).push(r);}
    H.groups=grouped;
    const players=[...grouped.values()],size=40,total=firsts?firstSum(c=>c.players,s=>players.filter(g=>g[0].sport===s).length):players.length,
      lines=firsts?firstSum(c=>c.lines,s=>list.filter(r=>r.sport===s).length):list.length,pages=Math.max(1,Math.ceil(total/size));
    boardShown.sport=H.sport;
    boardShown.lines=lines;
    syncSportTabs();
    if(!NEXT)H.page=Math.min(H.page,pages-1);
    const page=players.slice(H.page*size,(H.page+1)*size);
    H.showEdge=HAS_EDGE;   /* B5: the same columns on every sport tab; a line with no published per-pick payout shows — */
    H.mxOff=!!MX&&isExtra(H.book)&&!list.some(r=>mxValue(r)!=null);   /* books-12 */
    setHtml($('hub-table').tHead,headHtml(H.showEdge));$('hub-table').classList.toggle('h-has-edge',H.showEdge);$('hub-table').classList.toggle('h-has-medge',MXC());
    const cols=9+(H.showEdge?1:0)+(MXC()?1:0), headers=H.sortBy==='start';
    /* the default Edge sort falls back to start time quietly; a sort the member chose says why it fell back */
    const sortNote=!list.length?'':H.sortFallback&&H.sortChosen?(H.sort==='hit'?'No line on screen has past results and a published payout, so the board is sorted by start time.':H.sort==='edge'?'No line on screen has an edge, so the board is sorted by start time.':H.sort==='medge'?'No line on screen has a market edge, so the board is sorted by start time.':`No line on screen has ${({l5:'L5',l10:'L10',l20:'L20',h2h:'H2H',season:'Season'})[H.sort]||sortName(H.sort)} results, so the board is sorted by start time.`)
      :H.sortBy==='hit'?'Lines whose past results on Grader’s side are below their break-even are listed last.':'';
    setText($('hub-sort-note'),sortNote);
    let last=null,nx=null;
    if(NEXT)nx=paintRowsNext(list,cols,headers);
    else{const parts=[],part=(html,r)=>parts.push(boardPart(html,r)),put=(r,g)=>{const p=rowPart(r,()=>row(r,g));parts.push(p);drawn.push({id:key(r),group:g,part:p});};drawn=[];
      for(const group of page){const r=group[0],g=gameKey(r);if(headers&&g!==last){part(gameRow(r,list,cols));drawn.push({part:parts.at(-1)});}last=g;
        put(r,group);if(openPlayers.has(boardPlayerKey(r)))for(const x of group.slice(1))put(x);}
      putRows($('hub-rows'),parts);rowFlags($('hub-rows'));if(firsts){R.first.painted(visibleSports());firstIdle();}}
    if(!NEXT||H.loading&&!list.length)setText($('hub-count'),H.loading&&!list.length?'Loading lines…':`${total.toLocaleString()} ${total===1?'player':'players'} · ${lines.toLocaleString()} ${lines===1?'line':'lines'}`);
    $('hub-clear').hidden=askOn()||!activeFilters()&&(H.book==='all'||QOL())&&!H.q&&!H.research?.active();
    const opt=$('hub-alts');
    if(opt){
      opt.hidden=!!H.research||!H.alternateCount&&!includeAlternates();
      opt.setAttribute('aria-pressed',String(includeAlternates()));
    }
    const classicAlt=!H.research&&includeAlternates()?
      '<button class="h-chip" type="button" data-hub="include-alts" aria-label="Remove alternate lines"><span>Alt lines</span><b aria-hidden="true">×</b></button>':'';
    setHtml($('hub-chips'),filterChips()+classicAlt);paintAsk();
    try{quick1209();}catch(e){/* the toolbar keeps its own controls */}
    /* an automatic try does not take the message away and put it back: it stays until lines or an answer come */
    const failing=launched('failed')&&!list.length&&!isExtra(H.book)&&unread().length===visibleSports().length, blank=list.length||H.loading&&!failing?'':emptyReasons(), told=blank.includes('data-failed')&&(!H.research?.pane||H.research.pane()==='board');
    $('hub-sources').toggleAttribute('data-alone',!list.length&&H.view!=='games');   /* no cards under it: as wide as the card that says why */
    if(!H.loading||told){const src=sourcesHtml(told);if($('hub-sources').innerHTML!==src)$('hub-sources').innerHTML=src;try{paintStudioSources();}catch(e){/* Slips keeps its own content */}}
    /* lc-1 (SCOUT_LETTER_CONTAINMENT, off unless the owner turns it on): one plain-fact banner per visible sport whose letters
       the server holds; those rows read Lean Over/Under with the chance, no letter, 0U */
    const heldSports=[...new Set(list.filter(r=>firstOf(r.sport)?firstOf(r.sport).f.counts.held:r.scout.letter_held).map(r=>r.sport))];
    // the Sports grades note belongs to the NBA and NFL boards only
    setHtml($('hub-health'),(isExtra(H.book)&&!(!list.length&&!H.loading&&extraUnready())?extraBanner():'')+cutNote()+heldSports.map(sp=>{const hs=list.filter(r=>r.sport===sp&&r.scout.letter_held),st=[...new Set(hs.map(r=>r.market.stat_label||r.market.stat))],part=firstOf(sp)?!!firstOf(sp).f.counts.held?.part:list.some(r=>r.sport===sp&&r.scout.side&&!r.scout.letter_held&&!st.includes(r.market.stat_label||r.market.stat));/* sel-1: only some stats are held - owner 2026-12-21: no banner for that case */return part?'':`<p class="h-letter-hold" role="status">${esc(SPORTS[sp]||sp.toUpperCase())} letters are held until stated chances match results.</p>`;}).join('')+(['nba','nfl'].includes(H.sport)&&list.some(r=>r.scout.validation?.kind==='research')?`<details><summary>About ${esc(SPORTS[H.sport])} grades</summary><p>Published letters rank the model’s current picks. ${R.me.features?.price_guard||list.some(r=>r.scout?.sizing?.version==='value-1')?(SZ.on()?'Each letter describes a chance. The stake follows the letter and what the line pays. A whole-number line can push.':'Each letter describes a chance. Stakes also depend on the model’s limit and the price at the selected app. A 0U grade is for research. A whole-number line can push.'):list.some(r=>r.scout&&'units_model' in r.scout)?'Stakes follow the grade: A 1U · B 0.5U · C 0.5U · Lean 0.5U.'+(R.me.features?.grade_every?' D 0.1U: the app offers one side only, and that side is less likely than not. A long payout gets a smaller stake.'+(H.sport==='nba'?' Whole-number lines show the chance excluding pushes.':''):H.sport==='nba'?' A side stakes 0U when the market prices it at least as high, or when its grade holds only when pushes are excluded. Whole-number lines show the chance excluding pushes.':''):'Stakes are 0.'}${RECORD?' See Public Record for stated chances and actual results.':''}</p></details>`:''));
    /* ST-4 (sweep 2026-11-23): no soccer/tennis coverage status note on the member board (no status labels on member pages);
       the counts stay in the board data (coverage) and the admin ops diagnostics */
    const games=H.view==='games';
    $('hub-board-section').classList.toggle('h-by-game',games);
    $('hub-board-section').querySelectorAll('[data-hub="view"]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.id===(games?'games':'list'))));
    $('hub-games-body').hidden=!games;
    if(games&&(!list.length||!H.research))paintGames(list);
    if(H.research)try{H.research.paint(list);}catch(e){H.research.resetUI();if(games)paintGames(list);console.warn('Could not show additional board tools.');}
    // Retire the old search action while hidden. Publish only the current status when the board empties again.
    const empty=$('hub-empty');
    if(games||list.length){
      empty.hidden=true;
      setHtml(empty,'');
    }else{
      setHtml(empty,blank||'Loading the available boards…');
      empty.hidden=false;
    }
    $('hub-board-section').toggleAttribute('data-empty-clear',!empty.hidden&&!!empty.querySelector('[data-hub="clear-filters"]'));
    if(nx)$('hub-pagination').innerHTML=games||!nx.n?'':`<span>${H.page*nx.size+1}–${Math.min((H.page+1)*nx.size,nx.n)} of ${nx.n.toLocaleString()} ${nx.word}</span><button data-hub="page" data-id="-1" ${H.page===0?'disabled':''}>Previous</button><button data-hub="page" data-id="1" ${H.page===nx.pages-1?'disabled':''}>Next</button>`;
    else setHtml($('hub-pagination'),games||!players.length?'':`<span>${H.page*size+1}–${Math.min((H.page+1)*size,total)} of ${total} players</span><button data-hub="page" data-id="-1" ${H.page===0?'disabled':''}>Previous</button><button data-hub="page" data-id="1" ${H.page===pages-1?'disabled':''}>Next</button>`);
    /* QOL 2026-11-07: with nothing saved the menu says so and looks disabled (it offered "Choose a saved view" with nothing to choose) */
    setHtml($('hub-views'),`<option value="">${H.views.length?'Choose a saved view':'No saved views yet'}</option>`+H.views.map((v,i)=>`<option value="${i}">${esc(v.name)}</option>`).join(''));
    if(FAST&&$('hub-views').value!=='')$('hub-views').value='';     /* as a rebuilt list: nothing chosen */
    $('hub-views').disabled=!H.views.length;
    paintStrip();
    fitGameRows();
    keepBoard();
    restoreFocus();
  }
  /* 2026-11-08: a game header row spans only the columns on screen. The desktop hides Edge (1101-1280px), Compare (1101-1180px) or
     Market edge (1281px+ with Edge); counted in the header row's colspan, a hidden column became an empty extra column that took the
     player column's width (on a start-time board names and role tags were cut, at 1101-1280px hidden). Display only; refit on resize. */
  function fitGameRows() {
    const head=$('hub-table')?.tHead?.rows[0], rows=document.querySelectorAll('#hub-rows tr.h-game-row>td,#hub-rows tr.h-span-row>td');if(!head||!rows.length)return;
    const n=[...head.cells].filter(c=>getComputedStyle(c).display!=='none').length||1;
    rows.forEach(td=>{if(td.colSpan!==n)td.colSpan=n;});
  }
  window.addEventListener('resize',fitGameRows);
  /* QOL 2026-11-07: the toolbar's search, platform and filters survive a reload or a trip back to this tab (this browser tab only,
     sessionStorage; a new visit starts clean). The sport is already in the address; sort has its own saved choice. Display state only. */
  const BOARD_SS=()=>'scout-board-state:'+(R.me?.member||'me');
  const BOARD_KEEP=['q','book','side','minGrade','onlyDiff','watched','freshOnly','soonOnly','movedOnly'];
  let deferredBook;
  function keepBoard(){try{sessionStorage.setItem(BOARD_SS(),JSON.stringify({...Object.fromEntries(BOARD_KEEP.map(k=>[k,H[k]])),...(QOL()?{at:H.later||{sport:H.sport,stat:H.stat,league:H.league,game:H.game}}:{})}));}catch(e){/* private mode: nothing kept */}}
  /* qol-1223: the market, league and game of a reload come back too, on the same sport and only while the board still lists them */
  function restoreLater(){
    const l=H.later;if(!l)return;
    if(l.sport!==H.sport){H.later=null;return;}
    const recs=H.records.filter(r=>(H.sport==='all'||r.sport===H.sport)&&!C.started(r));
    for(const [k,of] of [['stat',statKey],['league',leagueKey],['game',gameKey]])if(l[k]&&l[k]!=='all'&&H[k]==='all'&&recs.some(r=>of(r)===l[k])){H[k]=l[k];l[k]='all';}
    if(!H.loading&&recs.length||['stat','league','game'].every(k=>!l[k]||l[k]==='all'))H.later=null;
  }
  function restoreBoard(){
    let v=null;try{v=JSON.parse(sessionStorage.getItem(BOARD_SS())||'null');}catch(e){return;}
    if(!v||typeof v!=='object')return;
    if(typeof v.q==='string')H.q=v.q.slice(0,100);
    if(exchanges.has(v.book)&&!H.research)deferredBook={id:v.book,member:R.me.member,route:location.hash};
    else if(boardBook(v.book))H.book=v.book;
    if(['all','over','under'].includes(v.side))H.side=v.side;
    if(v.minGrade==='all'||gradeAll.includes(v.minGrade))H.minGrade=v.minGrade;
    for(const k of ['onlyDiff','watched',...(V2?['freshOnly','soonOnly','movedOnly']:[])])if(typeof v[k]==='boolean')H[k]=v[k];
    if(QOL()&&v.at&&typeof v.at==='object'&&typeof v.at.sport==='string')H.later={sport:v.at.sport,...Object.fromEntries(['stat','league','game'].filter(k=>typeof v.at[k]==='string').map(k=>[k,v.at[k].slice(0,200)]))};
  }
  /* N12 (site audit 2026-11-06): "Show this game's props" (By game) or a game header limits the board to one game; a chip by the
     count names that game and removes the limit (the Filters badge alone did not say which filter was on) */
  function gameChip() {
    if(!H.game||H.game==='all')return '';
    const r=H.records.find(x=>gameKey(x)===H.game)||H.extraRecs.find(x=>gameKey(x)===H.game), label=r?r.event.label:'One game';
    return `<button class="h-chip" data-hub="game-clear" aria-label="${esc('Game: '+label+'. Remove this filter')}" title="Show all games"><span>Game: ${esc(label)}</span><b aria-hidden="true">✕</b></button>`;
  }
  /* ui-1209 (SCOUT_BOARD_1209): one tap for the quick filters members reach for most, on the toolbar itself. They were two clicks
     deep (Filters, then More filters). Each chip is the hub's own filter (Minimum grade A- or higher, Starts within 1h, Line moved,
     Watchlist) and shows how many current lines it would leave on this tab; a pressed chip shows on the board's filter chips too. */
  function quick1209(){
    let box=$('hub-quick9');
    if(!U9B()){if(box)box.remove();return;}
    if(!box){const c=$('hub-chips');if(!c)return;box=document.createElement('div');box.id='hub-quick9';box.className='h-quick9';box.setAttribute('role','group');box.setAttribute('aria-label','Quick filters');c.before(box);}
    // Each chip counts what rows() will show after the tap, in the member's current view.
    const f=boardFilter(),include=includeAlternates();
    const base=liveOf(boardSource()).filter(r=>(include||!playerAlternate(r))&&(!H.research||H.research.matches(r)));
    const first=onFirst(), n=extra=>{const filter={...f,...extra};
      if(first)return firstSum((c,s)=>extra.minGrade?c.grade_a??(H.sport==='all'&&!H.graded.has(s)?0:null):extra.movedOnly?c.moved:extra.soonOnly&&Array.isArray(c.starts)?c.starts.reduce((a,[at,k])=>{const ms=Date.parse(at)-Date.now();return a+(ms>0&&ms<=3600000?k:0);},0):null,
        s=>base.filter(r=>r.sport===s&&matches(r,filter)).length);
      return base.filter(r=>matches(r,filter)).length;};
    const items=[];
    if(gradeFilterOn())items.push(['grade','A grades',H.minGrade==='A-',{minGrade:'A-'}]);
    if(V2)items.push(['soonOnly','Starts within 1h',H.soonOnly,{soonOnly:true}],['movedOnly','Line moved',H.movedOnly,{movedOnly:true}]);
    if(H.watch.length)items.push(['watched','Watchlist',H.watched,{watched:true}]);
    const html=items.map(([id,label,on,extra])=>{const c=on?null:n(extra);
      /* board-first-1222: a count the first copy does not carry keeps its room, never a 0 */
      if(!on&&c==null)return `<button type="button" class="h-q9" data-hub="quick9" data-id="${id}" aria-pressed="false" aria-label="${esc(label)}"><span>${esc(label)}</span><small aria-hidden="true">&nbsp;</small></button>`;
      return `<button type="button" class="h-q9" data-hub="quick9" data-id="${id}" aria-pressed="${on}"${c===0?' data-zero="true"':''} aria-label="${esc(label+(c==null?', on':`, ${c} ${c===1?'line':'lines'}`))}"><span>${esc(label)}</span>${c==null?'<b aria-hidden="true">✕</b>':`<small aria-hidden="true">${c.toLocaleString()}</small>`}</button>`;}).join('');
    if(box.innerHTML!==html)box.innerHTML=html;
    box.hidden=!items.length;
  }
  /* my-sports-1223 */
  /* launch 2.4: a sport the member asked for, by its tab or by an address, stays the open one when it has no lines, and says so. A page that
     opened plainly on some sport goes on to the next of theirs, or to All, as before. The next start is one the board itself holds. */
  let askedSport=null;
  const keepsEmpty=()=>launched('empty')&&H.sport!=='all'&&H.sport===askedSport;
  const emptySport=()=>{const b=R.boards[H.sport];return keepsEmpty()&&!!b?.at&&!b.error&&!someOpen(b.recs);};
  function emptySportHtml(){
    const name=esc(SPORTS[H.sport]||H.sport), now=C.serverNow(), day=t=>new Date(t).toDateString();
    let next=Infinity;for(const r of R.boards[H.sport].recs.values()){const t=Date.parse(r.event.start_utc);if(t>now&&t<next)next=t;}
    const d=new Date(next), clock=()=>d.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
    const at=next===Infinity?'':(day(next)===day(now)?'today':day(next)===day(now+86400000)?'tomorrow':d.toLocaleDateString([],next-now<6*86400000?{weekday:'long'}:{month:'short',day:'numeric'}))+' '+clock();
    return `<b class="h-empty-title" role="status">No ${name} lines right now</b>${at?`<span class="q-empty-note">Next ${name} games: ${esc(at)}</span>`:''}<button data-hub="sport" data-id="all">Show all sports</button>`;
  }
  const noLines=s=>{const b=R.boards[s],h=slateHints.get(s);
    if(h&&Date.now()-h.at<120000&&h.at>(b?.at||0))return !h.books.length;
    return !!b?.at&&!b.error&&!b.refreshFailed&&!b.busy&&!someOpen(b.recs);};
  function openMine(s){
    H.mySport=s;askedSport=null;
    Object.assign(H,{sport:s,stat:'all',league:'all',game:'all',page:0});
    if(/^#\/board(?:\?sport=[a-z0-9]*)?$/.test(location.hash)||!location.hash){history.replaceState(history.state,'','#/board?sport='+s);H.routeHash=location.pathname+location.hash;}
    firstOpen();void load(false);
  }
  let myTouched=false;
  for(const k of ['pointerdown','keydown'])window.addEventListener(k,()=>{myTouched=true;},{capture:true,once:true,passive:true});
  /* the pickers that were drawn once: their own sports first, "All sports" stays on top */
  function myPickers(){
    if(!MY_ON())return;
    const place=(box,kids,of)=>{const now=[...kids],want=[...now.filter(n=>of(n)==='all'),...mineFirst(now.filter(n=>of(n)!=='all'),of)];if(box&&want.some((n,i)=>n!==now[i]))box.append(...want);};
    const gen=$('hub-generation-sports');
    if(gen)place(gen,gen.querySelectorAll(':scope>label'),n=>n.querySelector('input')?.value);
    for(const id of ['hub-pick-sport','hub-record-sport']){const el=$(id);if(el){const v=el.value;place(el,el.options,n=>n.value);el.value=v;}}
    document.dispatchEvent(new Event('scout:my-sports'));
  }
  function adoptMy(v){                                            /* the account's answer, once it is read */
    const theirs=cleanMy(v), was=H.my;
    if(!theirs||theirs.at<=was.at){if(MY_ON()&&was.at>(theirs?.at||0))queueMicrotask(savePreferences);return;}
    H.my=theirs;
    if(!MY_ON())return;
    myKeep();myPickers();
    const first=theirs.v.find(s=>allowed().includes(s)&&!noLines(s));
    if(!was.v.length&&first&&first!==H.sport&&window.scoutPlainOpen&&!myTouched&&isOpen()&&H.section==='board'&&H.view!=='games'&&!cardOpen()&&!H.pendingOpen&&!H.pendingShare)openMine(first);
    else if(isOpen()&&H.section==='board')syncSportTabs();
  }
  if(R.me.features?.my_sports===true)window.GraderMySports=Object.freeze({
    on:MY_ON, member:R.me.member||'me', ask:R.me.features.my_sports_ask===true, get:()=>({v:H.my.v.slice(),at:H.my.at}), order:(list,of)=>mineFirst(list,of), all:()=>[...new Set([...allowed(),...H.my.v])], label:s=>SPORTS[s]||'',
    quiet:s=>H.book==='all'&&noLines(s), say:t=>C.say(t),
    ready:()=>preferencesReady&&R.me.scratch===false&&!!R.me.member, openedPlain:()=>window.scoutPlainOpen===true, busy:()=>cardOpen()||H.section!=='board'||!isOpen()||!!H.pendingOpen||!!H.pendingShare,
    save(v){
      const now=cleanMy({v,at:Math.max(Date.now(),H.my.at+1)});if(!now)return;
      H.my=now;myKeep();myPickers();
      const first=now.v.find(s=>allowed().includes(s)&&!noLines(s));
      if(first&&H.section==='board'&&!now.v.includes(H.sport))actions.sport(first);
      else syncSportTabs();
      savePreferences();
    }
  });
  /* the buttons beside the row (sports, Apps) come and grow after it: what fits is measured again before the next picture */
  if(MY_ON()&&typeof ResizeObserver!=='undefined')queueMicrotask(()=>{const st=$('hub-sports');let w=-1;if(st)new ResizeObserver(()=>{if(st.clientWidth!==w){w=st.clientWidth;fitMine();}}).observe(st);document.fonts?.ready?.then(fitMine);});
  const myLeave=()=>{if(H.section==='board')myKeep(H.sport);};
  window.addEventListener('pagehide',()=>{clearTimeout(expiryTimer);expiryTimer=0;myLeave();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)myLeave();});
  function filterChips() {
    if(askOn())return '';                                       /* genieall: the understood line under the search says them all, with Undo */
    const chips=[];
    const add=(id,label)=>chips.push(`<button class="h-chip" data-hub="filter-remove" data-id="${id}" aria-label="${esc('Remove '+label+' filter')}"><span>${esc(label)}</span><b aria-hidden="true">×</b></button>`);
    if(H.q)add('q','Search: '+H.q);
    if(H.ask?.chip&&H.ask.sport===H.sport)add('ask',H.ask.chip.replace(/^\p{Ll}/u,x=>x.toUpperCase()));
    if(H.book!=='all')add('book',C.PLATFORMS[H.book]?.label||EXTRA?.find(x=>x.id===H.book)?.label||H.research?.exchange?.bookName?.(H.book)||H.book);
    if(H.stat!=='all')add('stat',$('hub-stat').selectedOptions[0]?.textContent||H.stat);
    if(H.league!=='all')add('league',$('hub-league')?.selectedOptions[0]?.textContent||H.league);
    if(H.side!=='all')add('side',H.side==='over'?'Over':'Under');
    if(H.minGrade!=='all')add('minGrade',H.minGrade+' or better');
    for(const [id,label] of [['onlyDiff','Different lines'],['watched','Watchlist'],['freshOnly','Fresh only'],['soonOnly','Starting soon'],['movedOnly','Moved lines']])if(H[id])add(id,label);
    return gameChip()+chips.join('');
  }
  /* the open extra book's read when it has no lines to list (reading, stale, failing, empty ...): {loading, text}; null once it reads ok */
  function extraUnready() {
    const x=H.extraState,p=EXTRA.find(e=>e.id===H.book),label=esc(p?.label||H.book);
    if(!x||x.book!==H.book||x.state==='loading')return {loading:true,text:`Reading ${label} lines…`};
    /* health-1 (qa-1210): a stale book says since when (its newest quote, the server's feed.at), in the board's own 'Book · checked N min
       ago' words, and what happens next - never an empty tab with no reason */
    const since=x?.at?checkedAgo(Date.parse(x.at)):'';
    const msg={stale:`${label}${since?` · ${since}`:''}. Lines older than ${label}'s freshness limit stay off this tab until the next good read.`,
      starting:`${label} lines are being read for the first time. Check again in a minute.`,
      failing:`${label} lines are unavailable. Grader retries automatically.`,error:`${label} lines are unavailable. Refresh to retry.`,
      backoff:`${label} asked Grader to slow down. Lines return after its retry time.`,empty:noLinesText(),not_offered:noLinesText()}[x.state];
    return msg?{loading:false,text:msg,none:x.state==='empty'||x.state==='not_offered'}:null;
  }
  /* rel-1210b: the one "no lines" sentence for an extra book's tab - its feed reported none (empty / not offered) or it read ok and
     nothing is on this tab - with the one way out (every book) */
  function noLinesText() {
    const p=EXTRA.find(e=>e.id===H.book);
    return `${esc(p?.label||H.book)} lists no lines for ${H.sport==='all'?'these games':esc(SPORTS[H.sport]||H.sport)} right now.`;
  }
  const comparisonLabel=n=>`${n.toLocaleString()} view-only comparison${n===1?'':'s'}`;
  function extraBanner() {
    const comparisons=additionalCount(H.book,visibleSports())?
      boardSource().filter(r=>r.comparison_only&&(H.sport==='all'||H.sport===r.sport)&&!C.started(r)&&!unavailableReason(r)).length:0;
    if(H.extraState?.secondary||comparisons&&!H.extraRecs.some(r=>r.offer.platform===H.book&&
      (H.sport==='all'||H.sport===r.sport)&&!C.started(r)&&!unavailableReason(r)))return '';
    const x=H.extraState,p=EXTRA.find(e=>e.id===H.book),label=esc(p?.label||H.book),u=extraUnready();
    if(u)return `<p class="h-extra-state${u.loading?'':' h-warning'}" role="status">${u.text}</p>`;
    if(!comparisons&&isReference(H.book))return `<details class="h-extra-state"><summary>${label} lines${x?.at?` · read ${esc(age(x.at))}`:''} · reference, side not supplied</summary><p>${label} player lines via ESPN, with the American odds ESPN reports. The feed does not say which side each price belongs to, so no price is assigned to Over or Under. Reference only: never in EV, Arbitrage or a slip; slips stay PrizePicks or Underdog entries.</p></details>`;
    /* QA 2026-12-10 books-9: the member-facing rule text (book_providers.json rules.member: no field names, repo paths or hedges), one
       period per sentence, and only a public https source is linked (an internal path is never shown) */
    const r=p?.rules||{},m=r.member||null,src=(r.sources||[]).filter(s=>/^https:\/\//.test(s.url||'')).map(s=>`<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url.replace(/^https:\/\//,'').replace(/[?#].*$/,''))}</a>`).join(' · ');
    const dot=s=>esc(String(s).trim().replace(/\.+$/,''))+'.',pick=m?m.pick_price:r.pick_price,pay=m?m.entry_payout:r.entry_payout,flex=m?m.flex:r.flex;
    const facts=`${pick?`<p>Price: ${dot(pick)}</p>`:''}${pay?`<p>Entry payout: ${dot(pay)}</p>`:''}${flex?`<p>Flex: ${dot(flex)}</p>`:''}${m?.line?`<p>Lines: ${dot(m.line)}</p>`:''}${m?.push?`<p>Push: ${dot(m.push)}</p>`:''}${src?`<p>Rules source: ${src}</p>`:''}`;
    /* A single league can have both ordinary lines and independent comparisons.
       The main feed's timestamp and grading policy only describe its own rows. */
    if(comparisons){
      const scope=isReference(H.book)?'ESPN reports the other prices without identifying a side.':
        x.graded?'Grades apply only to eligible lines. Check each line for its grade or hold.':
        'Check each line for its available tools.';
      const stamp=x.at?checkedAgo(Date.parse(x.at)):'';
      return `<details class="h-extra-state h-mixed-prices"><summary>${label} · ${comparisonLabel(comparisons)}</summary><p>Comparison prices have no grade or stake and cannot be added to a slip. ${scope}</p>${stamp?`<p>Other ${label} lines · ${esc(stamp)}</p>`:''}${facts}</details>`;
    }
    /* the CS2 sentence only where the tab can show a CS2 or LoL line */
    const esp=(H.sport==='all'?(p?.sports||[]):[H.sport]).some(s=>s==='cs2'||s==='lol');
    /* dfs-1 (SCOUT_DFS_<PLATFORM>): the platform's rows are graded by the PrizePicks / Underdog rules; slips stay PrizePicks or Underdog */
    if(x.graded)return `<details class="h-extra-state"><summary>${label} lines · read ${esc(x.at?age(x.at):'time unavailable')}</summary><p>Graded with the same model, letters and stakes as PrizePicks and Underdog. Where ${label} offers the same line, the row shows that line's side, chance, letter and stake.${esp?` A CS2 line at another number is graded at Grader's chance for that number.`:''} A side whose ${label} price implies more than a 65% chance gets no letter or stake, as on sportsbook lines. Slips and Auto-build stay PrizePicks or Underdog entries.</p>${facts}</details>`;
    if(p?.kind==='pickem')return `<details class="h-extra-state"><summary>${label} lines · read ${esc(x.at?age(x.at):'time unavailable')} · view only</summary><p>Where ${label} offers the same line as PrizePicks or Underdog, the row shows Grader's side, chance and letter for that line. Other lines show the line and price only. Slips stay PrizePicks or Underdog entries.</p>${facts}</details>`;
    /* books-2 (bt-1210): a sportsbook row is the All board's own read of that book and line, holds included */
    return `<details class="h-extra-state"><summary>${label} lines · read ${esc(x.at?age(x.at):'time unavailable')} · view only</summary><p>Each row shows Grader's read of that exact ${label} line, the same one the All board shows: its side, chance and letter, or why it has none (for example a price last checked more than 30 minutes ago). Slips stay PrizePicks or Underdog entries.</p>${facts}</details>`;
  }
  /* the props only sportsbooks list, on the All board of one sport: read after the board is on screen (book_tabs.more_props) */
  const moreAt={},moreLoading=new Set();
  let moreDue=null;
  function resumeMore(){
    if(!moreDue||document.hidden||!isOpen()||H.section!=='board')return;
    const {sp,owner}=moreDue;
    if(H.sport!==sp||H.book!=='all'||owner!==R.me?.member||!R.me?.features?.more_props?.includes(sp)){
      moreDue=null;return;
    }
    loadMore(); // Also handles a new board that replaced the one we waited for.
  }
  async function loadMore() {
    const sp=H.sport;if(H.book!=='all'||!R.me.features?.more_props?.includes(sp))return;
    const owner=R.me?.member, due=moreDue?.sp===sp&&moreDue.owner===owner?moreDue:null;
    const pendingBoard=()=>typeof boardRequests==='undefined'?null:boardRequests.get(sp);
    if(moreLoading.has(sp)||(due?.board&&due.board===pendingBoard()))return;
    // More props require a main-board player. Only skip a confirmed empty
    // board, and still recheck any sportsbook rows already on display.
    const b=R.boards?.[sp];
    const shown=H.extraRecs.some(isMore);
    const empty=b?.at&&!b.error&&!b.refreshFailed&&!b.early&&!b.first&&!b.retry&&!b.busy&&b.recs?.size===0&&
      !b.exchangeRows?.length&&!b.novigRows?.length&&!b.comparisonRows?.length;
    if(shown?Date.now()-(moreAt[sp]||0)<120000:empty){
      if(due)moreDue=null;
      return;
    }
    const same=()=>H.book==='all'&&H.sport===sp&&owner===R.me?.member&&R.me?.features?.more_props?.includes(sp);
    const visible=()=>isOpen()&&H.section==='board'&&!document.hidden;
    if(!visible())return;
    const start=due?.next??0;
    moreDue=null;
    moreLoading.add(sp);
    try{
      for(let n=start;same();n++){
        // Do not compete with the same sport's board or wait inside its
        // reader. Keep this attempt and release moreLoading immediately.
        const board=pendingBoard();
        if(!visible()||board){
          const next=moreDue={sp,owner,next:n};
          if(board?.then){
            next.board=board;
            const wake=()=>{
              if(moreDue!==next||pendingBoard()===board)return;
              delete next.board;
              resumeMore();
            };
            board.then(wake,wake);
          }
          return;
        }
        let d,retryAt=0;
        try{d=await api('more-props?sport='+encodeURIComponent(sp));}
        catch(e){
          if(![502,503,504].includes(e?.status))return;
          if(Number.isFinite(e.retryAt))retryAt=e.retryAt;
        }
        if(!same()||(d&&d.sport!==sp))return;
        // A response received behind another page can be stale by the time
        // the member returns. Use only a remaining wait in the same budget.
        if(!visible()&&Array.isArray(d?.records))d=null;
        if(!d||d.warming===true){
          if(n>=3)return;
          // One bounded retry loop. A gateway or a warming response can
          // lengthen a wait, never cause a parallel or earlier request.
          const minWait=Number.isFinite(d?.retry_s)?d.retry_s*1000:retryAt-Date.now();
          const delay=Math.max([4000,10000,20000][n],minWait)+Math.random()*500;
          if(delay>2147483600)return;
          await new Promise(done=>setTimeout(done,delay));
          continue;
        }
        if(!visible()||!Array.isArray(d.records))return;
        moreAt[sp]=Date.now();
        if(d.records.length||H.extraRecs.length){H.extraRecs=d.records;paintBoard();}
        return;
      }
    }finally{moreLoading.delete(sp);}
  }
  async function loadExtra() {
    const b=H.book,tab=H.sport,run=++extraRead;
    H.extraCutBusy=false;
    if(!isExtra(b)||!ownBooks())return;
    /* a sport the server counted 0 for is skipped; a sport with no count yet is still read (a feed blip never drops the member to All) */
    /* health-6 (qa-1210): only the sport tab on screen (All = every sport this member has). A DraftKings click on the NFL tab read the
       NBA DraftKings board too (16.5 MB); a sport switch reloads through load() -> loadExtra() */
    const p=EXTRA.find(x=>x.id===b),sports=visibleSports().filter(s=>p.sports.includes(s)&&primaryBookCount(b,s)!==0),want=b+'|'+sports.join(',');
    if(!sports.length){
      H.extraCut=null;H.extraRecs=[];
      if(additionalCount(b,visibleSports()))H.extraState={book:b,want,state:'ok',secondary:true};
      else{H.book='all';H.extraState=null;}
      paintBoard();return;
    }   // counted empty here: back to All, never an error
    // The member can leave this book and return before the old response arrives.
    // The same book and sport names alone don't identify this visit.
    const current=()=>run===extraRead&&H.book===b&&H.sport===tab&&H.extraState?.want===want&&ownBooks()&&
      R.me.features.extra_books.some(x=>x.id===b)&&sports.every(s=>R.me.sports?.[s]);
    const prevCut=H.extraCut?.book===b?H.extraCut:null,cut={book:b,sports:{}},paged=[],results=[];
    if(H.extraState?.book!==b||H.extraState?.want!==want){
      H.extraState={book:b,want,state:'loading'};H.extraCut=null;H.extraRecs=[];paintBoard();
    }
    const publish=done=>{
      if(!current())return;
      const docs=results.filter(Boolean),states=docs.map(d=>d.feed?.state);
      const state=states.includes('ok')?'ok':!done?'loading':!docs.length?'error':states.find(x=>x&&x!=='not_offered')||'empty';
      H.extraCut=done?cut:null;
      // Only this read's successful sports participate. A good quote can expire
      // while a sibling sport or a previously loaded page is still retrying.
      H.extraRecs=dedupeOffers(docs.flatMap(d=>d.records).concat(paged).filter(openBookRow));
      H.extraState={book:b,want,state,at:docs.map(d=>d.feed?.at).filter(Boolean).sort().pop()||null,...(docs.some(d=>d.platforms?.[b]?.graded)?{graded:true}:{})};
      // A sportsbook filter can bring the first rows to an otherwise empty
      // sport without a new main-board read.
      if(tab==='all'){
        const added=sports.filter(s=>R.boards?.[s]?.recs?.size===0&&H.extraRecs.some(r=>r.sport===s));
        if(added.length)edgeIfStale(added);
      }
      if(done)paintBoard();else paintBoardSoon();
    };
    let waiting=false;
    const onWait=()=>{if(!waiting){waiting=true;publish(false);}};
    await Promise.all(sports.map(async(sp,i)=>{
      const d=await readBook('book-board?sport='+encodeURIComponent(sp)+'&book='+encodeURIComponent(b),current,onWait);
      if(!current()||!bookReply(d,b,sp))return;
      const healthy=['ok','empty'].includes(d.feed?.state);
      results[i]={...d,records:healthy?bookRows(d,b,sp):[],cut:healthy?d.cut:null};
      if(waiting)publish(false);
    }));
    if(!current())return;
    /* audit-nbacap-1210: the NBA / NFL board's row cap leaves some of this book's lines off the main board; the tab says how many
       of them are loaded and reads more in pages (book-board ?cursor=). A refresh reads again the pages the member already loaded. */
    for(const [i,d] of results.entries()){
      const sp=sports[i];
      if(!d?.cut)continue;
      const c=cut.sports[sp]={base:d.cut.loaded,available:d.cut.available,next:d.cut.next,pages:0};
      for(let n=0;n<(prevCut?.sports?.[sp]?.pages||0)&&c.next!=null;n++){
        const pg=await readBook(cutPath(b,sp,c.next),current,onWait);
        if(!current())return;
        if(!bookReply(pg,b,sp)||pg.cut?.cursor!==c.next)break;
        paged.push(...bookRows(pg,b,sp));c.available=c.base+(pg.cut.available_cut||0);c.next=pg.cut.next??null;c.pages++;
      }
    }
    publish(true);
  }
  const bookReply=(d,b,sp)=>Array.isArray(d?.records)&&(d.book==null||d.book===b)&&(d.sport==null||d.sport===sp);
  const bookRows=(d,b,sp)=>d.records.filter(r=>r?.sport===sp&&r.event&&r.offer?.platform===b&&r.offer.offer_id!=null);
  const openBookRow=r=>!expiredOffer(r)&&!C.started(r);
  const cutPath=(b,sp,cur)=>'book-board?sport='+encodeURIComponent(sp)+'&book='+encodeURIComponent(b)+'&cursor='+encodeURIComponent(cur);
  const dedupeOffers=list=>{const seen=new Set();return list.filter(r=>{const k=r.offer?.platform+'|'+r.offer?.offer_id;if(seen.has(k))return false;seen.add(k);return true;});};
  /* audit-nbacap-1210: the next page of this book's lines the main board left out, for each sport tab on screen */
  async function loadExtraMore() {
    const b=H.book,c=H.extraCut,tab=H.sport,run=extraRead;
    if(!isExtra(b)||c?.book!==b||H.extraCutBusy||!ownBooks())return;
    const sports=Object.keys(c.sports).filter(sp=>(tab==='all'||sp===tab)&&c.sports[sp].next!=null);
    if(!sports.length)return;
    const current=()=>run===extraRead&&H.book===b&&H.sport===tab&&H.extraCut===c&&ownBooks()&&
      R.me.features.extra_books.some(x=>x.id===b)&&sports.every(s=>R.me.sports?.[s]);
    H.extraCutBusy=true;paintBoard();
    try{
      for(const sp of sports){
        const x=c.sports[sp],pg=await readBook(cutPath(b,sp,x.next),current);
        if(!current())return;
        if(!bookReply(pg,b,sp)||pg.cut?.cursor!==x.next)continue;
        H.extraRecs=dedupeOffers(H.extraRecs.concat(bookRows(pg,b,sp)).filter(openBookRow));
        x.available=x.base+(pg.cut.available_cut||0);x.next=pg.cut.next??null;x.pages++;
      }
    }finally{if(run===extraRead){H.extraCutBusy=false;if(current())paintBoard();}}
  }
  /* audit-nbacap-1210: a plain count wherever the board's row cap leaves lines out - the main board (All) and a book's own tab */
  function cutNote() {
    const n=v=>Number(v).toLocaleString();
    if(isExtra(H.book)){
      const c=H.extraCut;if(c?.book!==H.book)return '';
      const p=EXTRA.find(e=>e.id===H.book),label=esc(p?.label||H.book),parts=[];let more=false;
      for(const [sp,x] of Object.entries(c.sports)){
        if(H.sport!=='all'&&sp!==H.sport)continue;
        const loaded=H.extraRecs.filter(r=>r.sport===sp).length;
        if(x.available>loaded)parts.push(`${n(loaded)} of ${n(x.available)} ${esc(SPORTS[sp]||sp.toUpperCase())} lines loaded`);
        more=more||x.next!=null;
      }
      if(!parts.length)return '';
      return `<p class="h-extra-state h-cut-note" role="status">${label}: ${parts.join(' · ')}.${more?` <button type="button" data-hub="extra-more"${H.extraCutBusy?' disabled':''}>${H.extraCutBusy?'Loading…':'Load more lines'}</button>`:''}</p>`;
    }
    if(H.book!=='all')return '';
    const notes=allowed().filter(sp=>(H.sport==='all'||sp===H.sport)&&R.boards[sp]?.omitted?.records>0).map(sp=>{
      const b=R.boards[sp],loaded=b.recs.size,avail=loaded+b.omitted.records;
      return `${esc(SPORTS[sp]||sp.toUpperCase())}: ${n(loaded)} of ${n(avail)} lines loaded`;});
    if(notes.length&&H.research)return `<details class="h-cut-note rx-coverage"><summary>${notes.join(' · ')}</summary><p>Every PrizePicks and Underdog line is here. A sportsbook's own tab loads the rest of its lines.</p></details>`;
    return notes.length?`<p class="h-extra-state h-cut-note" role="status">${notes.join(' · ')}. Every PrizePicks and Underdog line is here. A sportsbook's own tab loads the rest of its lines.</p>`:'';
  }
  /* an extra book's line in the full card (audit 2026-11-05 A2/B4): its own prices and Grader's read at this line, above the research */
  function extraOffer(r) {
    /* DraftKings: the same block as every other book's line (heading "App · line", read age, key-value list), PR #66's facts unchanged */
    if(r.extra?.reference_only)return `<section class="h-extra-detail"><div class="h-sec-head"><h4>${esc(r.offer.platform_label||'DraftKings')} · ${esc(r.offer.reference_kind==='milestone'?(r.offer.line+0.5)+'+':r.offer.line)}</h4><small>Read ${esc(r.offer.seen_at?age(r.offer.seen_at):'—')}</small></div><dl class="h-extra-kv"><div><dt>Reference odds</dt><dd>${esc(reportedOdds(r)||'Odds not supplied')} <small>American, via ESPN</small></dd></div><div><dt>Side of these prices</dt><dd>${r.offer.price_side_known?'Shown with each labeled price':'Not supplied by the feed'}</dd></div>${r.scout.side?`<div><dt>Grader</dt><dd>${esc(sideWord(r.scout.side))} ${pct(disp(r.scout).p_side)}${pushTip(r.scout)?` <small>${esc(pushTip(r.scout))}</small>`:''}${r.scout.grade?' · '+esc(r.scout.grade):''}${num(r.scout.units)&&r.scout.units>0?` · ${esc(r.scout.units)}U`:''}${r.extra.same_line_as?` <small>same line and saved chance as ${esc(r.extra.same_line_as)}</small>`:''}</dd></div>`:num(r.scout.p_over)&&num(r.scout.p_under)?`<div><dt>Grader</dt><dd>Over ${pct(disp(r.scout).p_over)} · Under ${pct(disp(r.scout).p_under)}${pushTip(r.scout)?` <small>${esc(pushTip(r.scout))}</small>`:''}</dd></div>`:''}${num(r.scout.projection)?`<div><dt>Projection</dt><dd>${esc(r.scout.projection.toFixed(1))}</dd></div>`:''}</dl><p class="h-history-note">${r.offer.price_side_known?'Only explicitly priced sides are shown. These reference prices cannot be added to a slip.':'Selection sides are not supplied. These prices are not assigned to Over or Under and cannot be added to a slip.'}</p></section>`;
    const o=r.offer,x=r.extra||{},price=sd=>!o[sd]?.offered?'Not offered':x.price_comparable===false?(num(o[sd].price)?esc(x.price_label||'App price')+' '+(x.price_chance?(o[sd].price*100).toFixed(1)+'%':o[sd].price.toFixed(2))+' <small>(not what an entry pays)</small>':'Listed'):num(o[sd].price)?o[sd].price.toFixed(2)+' decimal':num(o[sd].payout)?o[sd].payout.toFixed(2)+'x pick multiplier':'Price unavailable';
    /* Grader's read: the side and its chance, or both chances; nothing saved at this line = no row (no status sentence) */
    const s=r.scout,d=disp(s),both=num(s.p_over)&&num(s.p_under)?`Over ${pct(d.p_over)} · Under ${pct(d.p_under)}`:null;
    const base=s.side?`${esc(sideWord(s.side))} ${pct(d.p_side)}`:both,said=base?base+(both&&pushTip(s)?` <small>${esc(pushTip(s))}</small>`:''):null;   /* no side, no chances: no row (never the text "null") */
    const read=!said?null:x.same_line_as?`Same line as ${esc(x.same_line_as)}: ${said}`:s.line_chance&&s.side?`${said}, Grader’s chance at this line`:said;
    return `<section class="h-extra-detail"><div class="h-sec-head"><h4>${esc(o.platform_label)} · ${esc(o.line)}</h4><small>Read ${esc(o.seen_at?age(o.seen_at):'—')}</small></div><dl class="h-extra-kv"><div><dt>Over</dt><dd>${price('over')}</dd></div><div><dt>Under</dt><dd>${price('under')}</dd></div>${read?`<div><dt>Grader's read</dt><dd>${read}</dd></div>`:''}</dl>${s.line_chance?'<p class="h-history-note">Read from the same saved projection as this player\u2019s graded line. No letter or stake: those are set for the PrizePicks or Underdog entry only.</p>':''}</section>`;
  }
  /* small-1231: the add buttons of Edge and of Slips' "Check a slip" say "On slip" while their side is on the slip (a tap shows it there),
     and their own words again once it is taken off */
  const addWas=new WeakMap();
  function paintAdded(){
    for(const b of document.querySelectorAll('#hub-ev-body .ev-add,#u-hub .sb-check__add')){
      const [sport,book,...rest]=(b.dataset.id||'').split('|'), row=rest.join('|');
      const side=b.dataset.side||R.boards[sport]?.recs?.get(C.offerKey(book,row))?.scout.side;
      const on=T.legs.some(l=>l.sport===sport&&l.book===book&&l.row_id===row&&(!side||l.side===side)), was=addWas.get(b);
      if(on===!!was)continue;
      if(on){const own=b.getAttribute('aria-label')||'';addWas.set(b,[b.textContent,own]);b.textContent='On slip';
        b.setAttribute('aria-label',`On slip: ${own.replace(/^Add (?:0U: )?/,'').replace(/ to slip$|, own slip only$/,'')}`);}
      else{b.textContent=was[0];b.setAttribute('aria-label',was[1]);addWas.delete(b);}
      b.classList.toggle('is-on',on);
    }
  }
  window.scoutAdded=paintAdded;
  function paintTickets(){
    try{window.ScoutTickets?.paint();}catch{/* Separate tickets cannot block the prop slip. */}
  }
  function refreshSlip() {
    if(!isOpen()) return;
    paintTickets();
    paintAdded();
    const box=$('hub-slip-content');
    const empty=!T.legs.length&&!T.tracked;
    const slipHtml=empty?'<div class="h-empty-slip"><p><b>No picks yet.</b> Add a side from any board. It stays here while you research.</p><small>Each platform becomes its own entry.</small></div>'
      :C.slipTab().replace('data-u="tab" data-id="picks">View receipts','data-hub="receipts">View in My picks');
    /* speed-1222: the same slip is not written again (each write re-read the scroll position: a forced layout of the whole page,
       five times per open). A changed slip is written exactly as before. */
    if(!FAST||box.__slip!==slipHtml||!box.firstChild){
      const top=box.scrollTop;
      // Repainting retains focus by action identity, including while an asynchronous recheck finishes.
      const a=document.activeElement, u=box.contains(a)?a.dataset.u:null, id=u?a.dataset.id:null;
      box.innerHTML=slipHtml;box.__slip=slipHtml;
      box.scrollTop=top;
      if(u) (box.querySelector(`[data-u="${CSS.escape(u)}"]${id!=null?`[data-id="${CSS.escape(id)}"]`:''}`)||box).focus({preventScroll:true});
    }
    const n=String(T.legs.length);
    setText($('hub-slip-count'),n);setText($('hub-tab-slip-n'),n);setText($('hub-studio-tab-n'),n);
    $('hub-tab-slip').setAttribute('aria-label',`Slip, ${n} ${n==='1'?'pick':'picks'}`);
    // owner 2026-11-05 (structure review): the slip column keeps its width when empty, so a first add never squeezes the board
    $('u-hub').classList.toggle('h-slip-empty',empty);
    setText($('hub-save-status'),empty?'':T.saveFail||launched('slip')&&navigator.onLine===false?'Waiting to sync':T.pending||T.saving?'Saving…':'Saved to your account');
    /* speed-1222: a board row shows the slip only as "On slip" (C.onSlip): the picks on it changed -> the board is painted now, as
       before; the same picks (a save finishing, a recheck) -> the one queued repaint */
    if(slipKeys()!==boardShown.slip)paintBoard();else paintBoardSoon();
    if(H.section==='picks')paintPicks();
    if(H.section==='studio')paintStudio();
  }
  /* audit 2026-11-04 (polling): read only the sport(s) on screen. Another sport's board is read when its tab opens; the minute
     refresh runs only while the board is on screen and the page is visible; the browser revalidates each read with its ETag (304). */
  const visibleSports = () => H.sport==='all'?allowed():allowed().filter(s=>s===H.sport);
  /* QOL 2026-11-07: the refresh button shows it is working while the boards are read (it gave no sign a click did anything) */
  const busyRefresh = on => document.querySelectorAll('#u-hub .h-refresh').forEach(b=>{b.setAttribute('aria-busy',String(on));b.title=on?'Refreshing…':'Refresh';});
  let paintedBoards=new Map(),progressTimer=0;
  const boardRequests=new Map(), retryBoards=new Map();
  function setBoardBusy(){
    H.loading=visibleSports().some(s=>boardRequests.has(s)||boardStarting(s));
    busyRefresh(H.loading);
  }
  function collectBoards(){
    const visible=allowed();
    if(visible.length===paintedBoards.size&&visible.every(s=>{
      const prev=paintedBoards.get(s), b=R.boards[s];
      return prev&&prev.at===b.at&&prev.recs===b.recs&&prev.first===(b.first||null)&&prev.error===b.error&&prev.refreshFailed===b.refreshFailed;
    }))return false;
    if(!FAST||visible.length!==paintedBoards.size||!visible.every(s=>paintedBoards.get(s)?.recs===R.boards[s].recs))H.records=visible.flatMap(s=>[...R.boards[s].recs.values()]);
    if(H.shown&&H.detail&&!firstOf(String(H.detail).split('|')[0]))H.cardLive=true;      /* a card opened from an early row: drawn once more with the whole board */
    H.shown=visible.some(firstOf)?visible.flatMap(s=>[...(firstOf(s)||R.boards[s]).recs.values()]):null;
    paintedBoards=new Map(visible.map(s=>{
      const {at,recs,error,refreshFailed,first=null}=R.boards[s];
      return [s,{at,recs,first,error,refreshFailed}];
    }));
    return true;
  }
  /* ---- board-first-1222 (SCOUT_BOARD_FIRST): the tab's first page drawn from the short real copy that lands with /me (upgrade.js R.first), then
     replaced in place by the full board. Its rows live in H.shown only; H.records (slips, alerts, bell, Auto-build, counts) never holds one. ---- */
  function firstOf(s){const b=R.boards[s];return b?.early?b.first:null;}
  function onFirst(){return !!H.shown&&visibleSports().some(firstOf);}
  /* a total over the sports on the tab: from the copy while a sport is early, counted once it is read; null when one is not known */
  function firstSum(pick,count){let n=0;for(const s of visibleSports()){const p=firstOf(s),v=p?pick(p.f.counts,s):count(s);if(!Number.isInteger(v))return null;n+=v;}return n;}
  /* switch-1231: a member who chose the sort everybody starts with (Edge, highest first) sees the same players in the same order, so the
     copy is drawn for that choice too. It was refused, and every sport tapped waited behind empty cards for its whole board. */
  function plainView(){
    if(!prefsDone)return false;                              /* the member's own apps, order and sort are not known yet */
    if(window.AppPlace?.later)return false;                  /* the app was left on a later page of the board (app-like.js) */
    if(V3UI()&&!H.research)return false;                     /* the board's own look is still on its way: rows are never drawn without it */
    const a=H.research?.apps?.()||H.pendingResearchApps||{};
    return !NEXT&&H.sort===DEFAULT_SORT&&H.sortDir===sortDirOf(DEFAULT_SORT)&&H.book==='all'&&!H.q&&H.page===0&&H.view==='list'&&
      ['side','stat','league','game','minGrade'].every(k=>H[k]==='all')&&!['onlyDiff','watched','freshOnly','soonOnly','movedOnly'].some(k=>H[k])&&
      !a.order?.length&&!a.hide?.length&&!H.research?.active()&&(!H.research?.pane||H.research.pane()==='board')&&!H.pendingOpen&&!H.pendingShare&&!deferredBook;
  }
  /* rows() learns which games have a researched player from the whole board; the copy names them for its own games (first.re) */
  function firstResearched(list){
    const out=new Set();let any=false;
    for(const r of list){const p=firstOf(r.sport);
      if(p){if(p.f.re){any=true;if(p.f.re.includes(r.event.id))out.add(gameKey(r));}else out.add(gameKey(r));}
      else if(r.view_only)any=true;else out.add(gameKey(r));}
    return any?out:new Set();
  }
  /* true = these rows, sorted here with this phone's own rules, start with exactly the 40 players the full board starts with */
  function firstProof(list){
    if(!plainView())return false;
    const early=visibleSports().filter(firstOf), order=[], seen=new Set(), games=new Set(), rated=new Set(H.sortBy==='edge'?list.filter(r=>sortEdge(r)!=null).map(boardPlayerKey):[]);
    for(const r of list)if(!rated.has(boardPlayerKey(r)))games.add(gameKey(r));      /* a game is in by its start time when a player with no edge is */
    for(const r of list){const k=boardPlayerKey(r);if(!seen.has(k)){seen.add(k);order.push(r.sport);}}
    for(const s of early){
      const f=firstOf(s).f;
      if(f.counts.players&&f.sort!==H.sortBy&&(H.sport!=='all'||H.sortBy!=='edge'))return false;
      if(s==='dota'&&f.all!==true)return false;
      if(Array.isArray(f.tie_games)){let gap=false;
        for(const g of [...f.tie_games].sort((a,b)=>a.localeCompare(b))){if(!games.has(g))gap=true;else if(gap)return false;}}
      if(H.sport!=='all'&&order.length<Math.min(40,f.counts.players))return false;
      if(H.sport==='all'&&f.all!==true&&order.lastIndexOf(s)<40)return false;
    }
    return H.sport!=='all'||visibleSports().every(s=>firstOf(s)||firstEmpty(s)||R.boards[s].at&&!R.boards[s].error);
  }
  const firstEmpty=s=>{const h=slateHints.get(s);return !!h&&Date.now()-h.at<120000&&!h.books.length;};
  /* before a tab's first paint: put the copy on the board when it is here, else ask once beside the full read and paint when it lands. Never waits */
  function firstPut(want){
    if(H.sport==='all'&&!visibleSports().every(s=>firstOf(s)||firstEmpty(s)||R.boards[s].at&&!R.boards[s].error||R.first.doc(s)))return false;
    const put=want.filter(s=>R.first.doc(s)&&R.first.seed(s));
    if(!put.length)return false;
    for(const s of put){const p=firstOf(s);if(MX&&!H.mx[s]&&p.f.mx&&typeof p.f.mx==='object')keepPrices(s,{...p.f.mx,early:p.recs},mxEdition(s));}
    return collectBoards();
  }
  /* the page's first open: the rows go in once the page's own set-up has measured itself (each measure with 40 cards in the page lays all
     of them out), in the same frame as the rest of the page when the look is already here */
  let prefsDone=false;
  function firstMount(){
    if(!R.first.on())return;
    const done=visibleSports().some(R.first.doc)?R.first.soon(visibleSports()):()=>{};
    const draw=()=>queueMicrotask(()=>queueMicrotask(()=>{try{if(H.section==='board'&&isOpen()){firstOpen();if(onFirst())paintBoard();}}finally{done();}}));
    /* by the member's own settings or not at all: their read left with /me's answer (upgrade.js askPrefs). The full board never waits for them */
    const go=()=>{
      if(prefsDone)return draw();
      const late=setTimeout(done,300), known=()=>{clearTimeout(late);prefsDone=true;draw();};
      ensurePreferences().then(known,known);
    };
    if(H.research||!V3UI())return go();
    window.addEventListener('scout:research-ready',go,{once:true});
    if(document.readyState==='complete')done();else window.addEventListener('load',()=>{if(!H.research)done();},{once:true});
  }
  const firstWant=()=>visibleSports().filter(s=>{const b=R.boards[s];return !b.at&&!b.early&&!b.error;});
  /* a copy came: it is drawn when the open tab still has nothing of its own */
  function firstLanded(){if(H.section==='board'&&isOpen()&&plainView()&&firstPut(firstWant()))paintBoard();}
  function firstOpen(){
    if(!BF||!R.first.on()||!plainView())return;
    const want=firstWant(), at=H.sport;
    if(!want.length||firstPut(want))return;
    const miss=want.filter(s=>!R.first.doc(s)&&!firstEmpty(s)), ask=at==='all'&&miss.length>1?'all':miss[0];
    if(!ask)return;
    R.first.ask(ask).then(ok=>{if(ok&&H.sport===at)firstLanded();});
  }
  /* the copy ran out, or access did: the board repaints in this same turn */
  if(BF)R.first.changed=any=>{
    for(const s of Object.keys(H.mx))if(H.mx[s]?.early&&!R.boards[s]?.early&&!R.boards[s]?.at)delete H.mx[s];
    if(H.shareEarly&&!R.first.doc(H.shareEarly.s.sport))shareQuiet();
    if(any&&collectBoards()&&isOpen()&&H.section==='board')paintBoard();
  };
  /* SCOUT_SPORTS_IDLE: as soon as the open board shows its cards (its short copy is enough), one low-priority request brings the other
     sports' copies, so a tab tap draws at once. It waited for the whole board and two seconds more, and a member taps sooner than that.
     Still one request per visit, answered from kept bytes, spread over half a second so pages opened together do not ask together.
     Asked again only after a touch, five minutes apart at least; never hidden, on data saver or on a 2g link */
  let idleTimer=0,idleAt=0;
  function idleDue(){
    const c=navigator.connection;
    return BF&&!!window.scoutFlags?.idle&&R.first.on()&&!document.hidden&&!(c&&(c.saveData===true||/^(slow-)?2g$/.test(c.effectiveType||'')))&&
      isOpen()&&H.section==='board'&&H.sport!=='all'&&visibleSports().every(s=>(R.boards[s].at||firstOf(s))&&!R.boards[s].refreshFailed)&&allowed().some(s=>!R.boards[s].at&&!R.first.doc(s));
  }
  function firstIdle(touch=false){
    if(idleTimer||(idleAt&&(!touch||Date.now()-idleAt<300000))||!idleDue())return;
    idleTimer=setTimeout(()=>{idleTimer=0;if(!idleDue())return;idleAt=Date.now();R.first.ask('all',false).then(ok=>{if(ok)firstLanded();});},300+Math.random()*500);
  }
  /* the copies end within a minute or two. A finger on a sport asks for that one now; the tap that follows joins the same request */
  function firstPress(s){
    const b=R.boards[s];
    if(BF&&b&&s!==H.sport&&!b.at&&!b.early&&!b.error&&!NEXT&&H.sort===DEFAULT_SORT&&R.first.on()&&allowed().includes(s)&&!R.first.doc(s))void R.first.ask(s);
  }
  function retryBoard(s){
    const b=R.boards[s], prior=retryBoards.get(s);
    // A tap or foreground event inside the server’s wait must not move the timer.
    if(b.retry&&prior?.at===b.retryAt&&b.retryAt>Date.now())return;
    if(prior)clearTimeout(prior.timer);
    if(!b.retry){retryBoards.delete(s);return;}
    // start-1223: a restart is over in half a minute, so the first tries come soon; the spread keeps open tabs from asking together.
    const wait=b.refreshFailed?[0,2500,4000,7000,12000,20000,30000]:[0,4000,12000,25000,55000], n=Math.min((prior?.n||0)+1,wait.length-1);
    const state={n,at:b.retryAt};
    const delay=Math.max(wait[n],(b.retryAt||0)-Date.now(),!b.refreshFailed&&b.coverage?.quote_only?20500:0)+Math.random()*(b.refreshFailed?wait[n]*.4:950);
    state.timer=setTimeout(function retry(){
      if(retryBoards.get(s)!==state||!b.retry)return;
      if(state.at>Date.now()){
        state.timer=setTimeout(retry,Math.min(2147483600,state.at-Date.now()));
        return;
      }
      if(!isOpen()||H.section!=='board'||document.hidden||!visibleSports().includes(s))return;
      load(true,[s]);
    },Math.min(2147483600,delay));
    retryBoards.set(s,state);
  }
  /* narrow-1231: a board with lines taken out (partial) is whole again on the server within a minute, this page would keep the blank picks
     until its next timed read. So one more read, spread over 15 s so that open pages never ask together, and then none before a whole board
     came: a board that stays partial is left to the ordinary timer. NBA / NFL take 20 to 60 s to make: asked after 45 to 60 s (their timer
     is 120 s). The other leagues take about 13 s, and a build that was overtaken once twice that: after 20 to 35 s (their timer is 60 s). */
  const PARTIAL_MS={nba:45000,nfl:45000}, PARTIAL_DEFAULT=20000;
  const partialReads=new Map();
  function askPartial(s){
    const b=R.boards[s], asked=partialReads.get(s);
    if(b.refreshFailed||b.error||b.retry)return;
    if(!b.partial){if(asked)clearTimeout(asked);partialReads.delete(s);return;}
    if(asked!==undefined)return;
    partialReads.set(s,setTimeout(()=>{
      if(b.partial&&!b.busy&&isOpen()&&H.section==='board'&&!document.hidden&&visibleSports().includes(s))load(true,[s],false,true);
    },(PARTIAL_MS[s]||PARTIAL_DEFAULT)+Math.random()*15000));
  }
  function requestBoard(s,force){
    if(boardRequests.has(s))return boardRequests.get(s);
    const b=R.boards[s],hint=slateHints.get(s);
    const freshInventory=hint&&hint.at>b.at&&Date.now()-hint.at<120000;
    const task=Promise.resolve().then(()=>C.loadBoard(s,force||freshInventory)).finally(()=>{
      boardRequests.delete(s);
      H.polledAt[s]=Date.now();
      observeWarmup(s,!b.retry&&!b.error&&Object.values(b.feeds||{}).some(f=>f?.state==='loading'||(s==='dota'&&f?.history_pending)));
      retryBoard(s);
      askPartial(s);
      setBoardBusy();
      if(H.section==='studio')slipsBoardCame();
      // Cold all-sports loads can finish seconds apart. Commit completed
      // indexes in short batches without blocking on a slower provider.
      if(H.loading&&H.sport==='all'&&!progressTimer&&H.section==='board'&&isOpen()){
        progressTimer=setTimeout(()=>{
          progressTimer=0;
          if(!isOpen()||H.section!=='board'||H.sport!=='all'||!H.loading)return;
          if(collectBoards()){
            paintBoard();
            openPending();
          }
        },95);
      }
    });
    boardRequests.set(s,task);
    return task;
  }
  /* gen-1: Slips opened before the boards were read. The sport boxes get their counts and the made picks their grade and stake as each
     board arrives; both waited for the next tap. The batch is painted again only when what its picks read has changed. */
  let slipsTimer=0;
  function slipsBoardCame(){
    if(!slipsTimer)slipsTimer=setTimeout(()=>{
      slipsTimer=0;if(!isOpen()||H.section!=='studio')return;
      generationSummary();
      if(H.studioTab==='build'&&H.batch?.slips?.length&&batchReads()!==H.batchReads)paintBatch();
    },95);
  }
  const legPay=l=>l.sport==='cs2'&&l.book==='underdog'?C.cs2Pays?.(genRec(l),l.side,l)||'':'';
  const batchReads=()=>(H.batch?.slips||[]).map(s=>s.legs.map(l=>{
    const r=readRow(l,!!C.legWithheld?.(l)), d=C.draftInfo?.(l);
    return [r?.scout.grade,r?.scout.units,r?.scout.stake_basis,r?.scout.stake_until,d?.state,d?.term,d?.stake,d?.withheld,legPay(l)].join('/');
  }).join()).join('|');
  /* qol-1223: the line of the open card moved and its research could not be read again. The card emptied (past games, matchup, everything);
     what does not depend on the line stays: the past games, counted at the new line as every row does, team and role facts. The
     new row brings its own chance, grade and prices; what was worked out for the old line goes. The next board read asks again. */
  function keepPast(r,want){
    const d=H.detailDoc;
    if(!d?.record||d.record.history_until!=null||r.history_until!=null||d.record.player?.key!==r.player.key||d.record.market.stat!==r.market.stat||d.record.market.period!==r.market.period||!d.history?.series?.length)return false;
    const kept={...d,record:r,kept:true};
    for(const k of ['forecast','books','market_books','market','grade_inputs','matchup_estimate','h2h'])delete kept[k];
    if(kept.sports_card){kept.sports_card={...kept.sports_card};for(const k of ['forecast','detail','quotes','kalshi','engine'])delete kept.sports_card[k];}
    H.detailDoc=kept;H.detailRev=want;H.detailIssue=null;H.detailState='ready';H.detailReload=null;paintDetail();return true;
  }
  async function load(force=false, sports=visibleSports(),tabPainted=false,painted=false) {
    // One flight per sport. Switching to another tab is never queued behind
    // unrelated requests, including a timed-out all-sports refresh.
    sports=[...new Set(sports.filter(s=>allowed().includes(s)))];
    const tab=H.sport,bookRead=extraRead;
    const reuse=tabPainted&&!force&&!isExtra(H.book)&&sports.every(s=>R.boards[s]?.at&&!R.boards[s].error);
    const tasks=sports.map(s=>requestBoard(s,force));
    R.readBoard.drain(); // promote a tapped sport already queued by All
    if(tab!=='all')readPrice.drain();
    // Fetch the CS2 windows alongside the board. On All, waiting for the
    // slowest sport first left complete rows with empty hit windows.
    const hitRead=sports.includes('cs2')?Promise.resolve().then(()=>C.loadHits()):null;
    // Give the selected request first place, without queueing every other
    // tab behind a multi-megabyte board or its timeout.
    if(H.sport!=='all')setTimeout(refreshHints,100);
    setBoardBusy();
    try{
      /* speed-1222: `painted` = the caller's board is already on screen as it is (the route's own paint, a timed refresh): with
         rows showing, the paint before the read printed the same board again. An empty board still says it is loading. */
      if(!reuse&&!(FAST&&(painted||onFirst())&&boardShown.rows>0))paintBoard();
      await Promise.allSettled(tasks);
    }finally{
      setBoardBusy();
      if(!H.loading)H.askedAgain=false;
    }
    H.lastLoad=Date.now();
    const changed=collectBoards(), unchanged=reuse&&!changed;
    if(H.shareEarly&&isOpen())shareLanded();
    if(BF)firstIdle();
    if(!isOpen())return;
    // An old completion cannot close or reload an unrelated open card.
    const detailSport=H.detailDoc?.record?.sport||rec(H.detail)?.sport||(H.detail?String(H.detail).split('|')[0]:null);
    if(H.detail&&(!detailSport||(!R.boards[detailSport]?.error&&!boardRequests.has(detailSport)))){
      const current=rec(H.detail),shown=H.detailDoc?.record;
      const activeRev=shown?detailRev(shown):H.detailRev, want=detailRev(current);
      /* H4: the open card's line moved (or its research was re-read) during a refresh: research for the new revision loads in place,
         the old one stays on screen until it lands (same tab and scroll). Only a line that left the board says it changed. */
      const historyArrived=(current?.sport==='dota'&&current.history?.l5?.n&&H.awaitingHistory&&!shown?.history?.l5?.n)||
        (shown&&current?.sport==='nhl'&&shown.history_until!==current.history_until)||
        (shown&&current&&(shown.scout?.alternate_until!==current.scout?.alternate_until||
          shown.scout?.exchange_until!==current.scout?.exchange_until||
          shown.scout?.donor_until!==current.scout?.donor_until||shown.scout?.donor_expired!==current.scout?.donor_expired));
      if((shown||activeRev)&&(!current||want!==activeRev||historyArrived||H.detailDoc?.kept)){
        if(!current){clearPendingLine();H.detailDoc=null;H.detailRev=null;H.detailIssue='removed';H.detailState='error';H.detailReload=null;H.detailSeq++;paintDetail();}
        else if(H.detailIssue==='missing'){
          // A reused ID is not permission to follow a replacement quote.
          closeCard();C.say('This line changed. Open it again from the latest board.');
        }else if(H.detailReload!==want){
          clearPendingLine();H.awaitingHistory=waitingHistory(current);H.detailReload=want;const seq=++H.detailSeq,id=H.detail;
          // A new inventory estimate must not paint beside the old detail,
          // even while a background board update waits for its line.
          if(shown&&C.lineOnlyRead?.(shown)!==C.lineOnlyRead?.(current)){
            H.detailDoc=null;H.detailState='loading';H.detailIssue=null;
          }
          if(!shown||!H.detailDoc)H.detailRev=want;
          paintDetail();
          cardRead(C.researchDoc(current),current,seq,()=>H.detail===id).then(doc=>{
            const fresh=rec(id);
            if(seq!==H.detailSeq||H.detail!==id||!cardOpen()||!fresh||detailRev(fresh)!==want)return;
            if(!doc?.record||key(doc.record)!==id||detailRev(doc.record)!==want){
              if(keepPast(fresh,want))return;
              H.detailDoc=null;H.detailRev=want;H.detailIssue='changed';H.detailState='error';H.detailReload=null;paintDetail();return;
            }
            H.detailDoc=doc;H.detailRev=want;H.detailIssue=null;H.detailState='ready';H.detailReload=null;paintDetail();
          },e=>{
            const fresh=rec(id);
            if(seq!==H.detailSeq||H.detail!==id||!cardOpen()||!fresh||detailRev(fresh)!==want||
               (researchIssue(e)!=='missing'&&keepPast(fresh,want)))return;
            H.detailDoc=null;H.detailRev=want;H.detailIssue=researchIssue(e);H.detailState='error';H.detailReload=null;paintDetail();
          });
        }
      } else if(want&&want===activeRev&&H.detailReload){
        H.detailReload=null;
      }
    }
    if(detailSport==='cs2'&&H.detailState==='ready'&&!H.detailReload&&cardOpen()&&
        ($('hub-decision')?.querySelector('.u-pays')?.textContent||'')!==(C.cs2Pays?.(rec(H.detail),H.histSide)||''))H.cardLive=true;
    if(H.cardLive){H.cardLive=false;if(cardOpen()&&!H.detailReload)paintDetail();}
    if(!unchanged)paintBoard();
    refreshHints();checkAlerts();
    // A late board must not restart a newer book visit or refresh another
    // sport. The Sportsbooks shortcut starts its book beside this board.
    if(H.sport===tab&&(tab==='all'||sports.includes(tab))){
      if(isExtra(H.book)){
        if(extraRead===bookRead)loadExtra();
      }else loadMore();
    }
    loadBookLines();
    edgeIfStale(sports,force);
    openPending();
    if(hitRead){
      const before=R.hits,complete=R.hitsComplete;
      await hitRead;
      // The read can finish before or after the board. Redraw only when the
      // rows on screen still need the matching history or its completion flag.
      if(FAST){
        if(boardShown.hits!==R.hits||boardShown.complete!==R.hitsComplete)paintBoard();
      }else if(before!==R.hits||complete!==R.hitsComplete)paintBoard();else if(!unchanged)paintBoardSoon();
      pollHits();
    }
  }
  // SCOUT_BACKGROUND_ALERTS deep link (workspace_alerts.prop_path): #scout/board?sport=..&open=<sport|platform|offer_id>
  // opens that prop's card once the boards are read. A prop that is gone or not current says so; nothing is guessed.
  /* journey 2026-11-30: a shared prop link opens that player's card on the exact market and period: the linked book and line when
     they are still offered, else the same market and period on a current line (the note says the line changed). Never another
     market or period: when that prop is not on the board, the note says so and the board shows the sport. */
  function openShared() {
    const s=H.pendingShare;
    if(waitingSport===s.sport||H.shareEarly)return;
    if((boardRequests.has(s.sport)||!R.boards[s.sport]?.at||(R.boards[s.sport].retry&&R.boards[s.sport].refreshFailed))&&allowed().includes(s.sport))return;          /* that sport's board is not read yet: wait for it */
    H.pendingShare=null;
    shareAddress(allowed().includes(s.sport)?s.sport:'all');
    const same=H.records.filter(r=>r.sport===s.sport&&r.player.key===s.player&&r.market.stat===s.stat&&r.market.period===s.period&&!C.started(r)&&!unavailableReason(r));
    if(!same.length){C.say(`This prop is no longer on the board. The ${SPORTS[s.sport]?SPORTS[s.sport]+' ':''}board shows the current lines.`);return;}
    const exact=same.find(r=>r.offer.platform===s.book&&Number(r.offer.line)===Number(s.line));
    const pick=exact||same.find(r=>r.offer.platform===s.book)||same[0];
    H.pendingOpen=key(pick);openPending();
    if(!exact&&s.line)C.say(`The shared line ${s.line} is not offered now. This is ${pick.player.name} ${pick.market.stat_label} at ${pick.offer.line} on ${pick.offer.platform_label}.`);
  }
  /* speed-05: the card of a shared link while the full board is still on its way, from the short first copy (one small read): the very
     player, stat, period, app and line of the link, or nothing. No Add until the full board is in; that board then takes its place. */
  function shareSoon(s) {
    const b=R.boards[s.sport];
    if(s.soon||!s.book||!s.line||!BF||!R.first.on()||!b||b.at||!allowed().includes(s.sport)||waitingSport===s.sport)return;
    s.soon=true;
    const look=H.research||!V3UI()?null:new Promise(done=>window.addEventListener('scout:research-ready',done,{once:true}));
    Promise.all([R.first.doc(s.sport)||R.first.ask(s.sport),look]).then(()=>{
      const pack=R.first.doc(s.sport);
      if(!pack||H.pendingShare!==s||H.shareEarly||!isOpen()||H.section!=='board'||cardOpen()||b.at&&!b.refreshFailed||b.early||
        pack.feeds?.[s.book]&&pack.feeds[s.book].state!=='ok')return;
      const same=[...pack.recs.values()].filter(r=>sharedRow(r,s));
      if(same.length!==1)return;
      const r=same[0], id=key(r), ends=[pack.until-C.serverNow(),...[r.event.lock_utc,r.event.start_utc].filter(Boolean).map(t=>Date.parse(t)-Date.now())];
      H.shareEarly={id,s,row:C.offerKey(r.offer.platform,r.offer.offer_id),timer:setTimeout(shareQuiet,Math.max(0,Math.min(...ends)))};
      R.sharedEarly=s.sport;
      shareAddress(s.sport);
      (H.cardRecs||(H.cardRecs=new Map())).set(id,r);
      openCard(id).then(()=>{if(H.shareEarly?.id===id&&(!cardOpen()||H.detail===id&&H.detailState==='error'))shareQuiet();});
    });
  }
  const sharedRow=(r,s)=>r.sport===s.sport&&r.player.key===s.player&&r.market.stat===s.stat&&r.market.period===s.period&&
    r.offer.platform===s.book&&Number(r.offer.line)===Number(s.line)&&!C.started(r)&&!unavailableReason(r);
  function shareAddress(sport) {
    try{history.replaceState(null,'',location.pathname+'#/board?sport='+encodeURIComponent(sport));}catch(e){/* history blocked */}
    H.routeHash=location.pathname+location.hash;
  }
  /* closed by the member: the link is done with. Closed by us (its time was over, or its own read failed): the full board still opens it */
  function shareOff(done) {clearTimeout(H.shareEarly?.timer);H.shareEarly=R.sharedEarly=null;if(done)H.pendingShare=null;}
  function shareQuiet() {
    const e=H.shareEarly;if(!e)return;
    let id=cardOpen()&&(H.going?.id||H.detail)||e.id;           /* the line on the card now. One the board does not list itself: the line its card began with */
    if(!C.PLATFORMS[id.split('|')[1]]||ppCardOption(rec(id)))id=H.expanded||e.id;
    const mine=id.split('|')[0]===e.s.sport;
    shareOff(id!==e.id);
    if(!mine)return;                                            /* another sport's card has its own board: it stays, and the link is done with */
    if(cardOpen())closeCard(false);
    if(id!==e.id)H.pendingOpen=id;                              /* the member chose another line since: the full board opens that one */
  }
  function shareLanded() {
    const e=H.shareEarly, b=R.boards[e.s.sport], r=b.recs.get(e.row), left=H.pendingShare!==e.s;     /* left: another sport was chosen since */
    if(!b.at||b.error||b.refreshFailed||b.early)return;
    shareOff();H.cardRecs?.delete(e.id);
    if(H.detail!==e.id){H.pendingShare=null;H.cardLive=true;return;}   /* on another line by now: drawn once more, its Add is open again */
    if(left||!r||key(r)!==e.id||!sharedRow(r,e.s))return closeCard(false);
    H.pendingShare=null;H.cardLive=true;placeRow(r);if(window.scoutPolish0101!==false)H.landRow=e.id;paintBoard();   /* the card is open: on a phone the board under it is owed */
  }
  function placeRow(r) {
    Object.assign(H,{sport:allowed().includes(r.sport)?r.sport:'all',book:'all',stat:'all',game:'all',q:'',side:'all',minGrade:'all',onlyDiff:false,watched:false,freshOnly:false,soonOnly:false,movedOnly:false,view:'list'});
    if(H.section!=='board')section('board',false);
    syncFields();
    const players=[...new Set(rows().map(boardPlayerKey))];
    H.page=Math.max(0,Math.floor(players.indexOf(boardPlayerKey(r))/40));
    if(NEXT){const gs=boardGroups(rows()),pl=byPlayer(gs),us=pl?groupPlayers(gs):gs,k=pl?boardPlayerKey(r):linePropKey(r);
      H.page=Math.max(0,Math.floor(us.findIndex(u=>u.key===k)/(pl?PAGE_PLAYERS:PAGE_PROPS)));openLadders.add(linePropKey(r));}
    openPlayers.add(boardPlayerKey(r));
  }
  function centerBoardRow(id) {
    const row=id&&document.querySelector(`#hub-rows tr[data-record="${CSS.escape(id)}"]`);
    if(!row)return false;
    if(window.scoutPolish0101===false){row.scrollIntoView({block:'center'});return true;}
    const center=$('hub-center');
    if(center){
      const rr=row.getBoundingClientRect(), cr=center.getBoundingClientRect();
      if(cr.height>0){
        const top=center.scrollTop+(rr.top-cr.top)-(cr.height-rr.height)/2;
        center.scrollTop=Math.max(0,Math.min(Math.max(0,center.scrollHeight-center.clientHeight),top));
      } else row.scrollIntoView({block:'center'});
    } else row.scrollIntoView({block:'center'});
    document.dispatchEvent(new CustomEvent('scout:board-land'));
    return true;
  }
  function openPending() {
    if(H.pendingShare&&isOpen())return openShared();
    const id=H.pendingOpen;if(!id||!isOpen())return;
    const target=id.split('|')[0];
    if(waitingSport===target)return;
    if(allowed().includes(target)&&(boardRequests.has(target)||!R.boards[target]?.at||(R.boards[target].retry&&R.boards[target].refreshFailed)))return;
    H.pendingOpen=null;
    const clean=location.hash.replace(/([?&])open=[^&]*(&|$)/,(m,a,b)=>b?a:'').replace(/[?&]$/,'');
    if(clean!==location.hash){history.replaceState(null,'',location.pathname+location.search+clean);H.routeHash=location.pathname+location.hash;}
    const r=rec(id);
    if(!r||unavailableReason(r)||C.started(r)){C.say('This offer is no longer on the board. Refresh to see current lines.');return;}
    H.expanded=H.detail=null;placeRow(r);
    H.landRow=window.scoutPolish0101!==false?id:null;
    /* smooth-1231: a link moves the board to this line's sport, page and open ladder. Opening the card only marks rows that are
       drawn, so the moved board is painted here, once, also under a card that is still open: Back returns to this row. */
    paintBoard(true);
    if(H.landRow)centerBoardRow(id);
    openCard(id).then(()=>{centerBoardRow(id);});
  }
  function pollHits() {
    clearTimeout(H.hitsTimer);
    if(C.R.hitsComplete||!visibleSports().includes('cs2'))return;
    H.hitsTimer=setTimeout(async()=>{if(isOpen()&&!document.hidden&&visibleSports().includes('cs2')){await C.loadHits();if(H.section==='board')paintBoard();}pollHits();},10500);
  }
  // A fast board can be edited before the slower account request returns.
  // Load once, merge early edits, and serialize writes behind this read.
  let preferencesReady=false, preferencesRead=null;
  const earlyFields=new Set();
  function ensurePreferences(){
    if(preferencesReady)return Promise.resolve(true);
    if(!preferencesRead){
      preferencesRead=loadPreferences().finally(()=>{preferencesRead=null;});
    }
    return preferencesRead;
  }
  let saveFails=0,saveTimer=0;
  const saveRetry=()=>{if(H.saveError&&!document.hidden)savePreferences();};
  window.addEventListener('online',saveRetry);
  document.addEventListener('visibilitychange',saveRetry);
  /* my-sports-1223: the newer of this page's choice and the account's; a page with the switch off keeps what the account holds */
  const myOut=v=>{const theirs=cleanMy(v),s=MY_ON()&&H.my.at>(theirs?.at||0)?H.my:theirs;return s?{sports:s}:{};};
  async function savePreferences() {
    if(H.saveBusy) {H.saveAgain=true;return;}
    H.saveBusy=true;
    try {
      if(!preferencesReady)await ensurePreferences();
      if(!preferencesReady)throw new Error('Account preferences unavailable');
      for(let i=0;i<3;i++) {
        const state=await api('state');
        try {
          await api('state',{rev:state.rev,prefs:{...state.prefs,researchHub:{...(H.research?{apps:H.research.apps()}:state.prefs?.researchHub?.apps?{apps:state.prefs.researchHub.apps}:{}),views:H.views,watch:H.watch,alerts:H.alerts,slipLines:H.slipLines,awpHs:H.awpHs,genEntry:H.genEntry,...myOut(state.prefs?.researchHub?.sports),...ownSort(),...(H.parKeep?{parity:H.parKeep}:{})}}});
          H.saveError=false;saveFails=0; break;
        } catch(e) { if(e.status!==409||i===2) throw e; }
      }
    } catch(e) {
      /* qol-1223: a star or a view saved offline was dropped at the next visit. It is kept here and sent by itself. */
      H.saveError=true;if(!saveFails++)C.say(navigator.onLine===false?'Not saved yet. It saves when you are back online.':'Not saved yet. Grader tries again by itself.');
      clearTimeout(saveTimer);if(![401,403,404].includes(e?.status))saveTimer=setTimeout(saveRetry,[15000,30000][saveFails-1]||60000+Math.random()*9000);
    }
    H.saveBusy=false;
    if(H.saveAgain){H.saveAgain=false;savePreferences();}
    paintAlerts();
  }
  async function loadPreferences() {
    try {
      const state=await(C.startState?C.startState('settings'):api('state')), p=state.prefs?.researchHub||{};
      if(!H.batchMine && state.studio?.version===1 && Array.isArray(state.studio.slips)) {
        const slips=state.studio.slips.slice(0,12).filter(s=>s&&C.PLATFORMS[s.platform]&&C.PLATFORMS[s.platform].types.some(t=>t[0]===s.entry_type)&&Array.isArray(s.legs)&&s.legs.length>=2&&s.legs.length<=8&&s.legs.every(C.cleanLeg));
        /* R1 2026-11-30: a saved slip this page cannot read is never dropped silently - the batch says how many it could not show */
        H.batch={...state.studio,slips,unreadable:Math.min(12,state.studio.slips.length)-slips.length};H.batchSaved=true;H.batchCheck={};H.batchMsg={};paintBatch();
        if($('hub-generation-repeats'))$('hub-generation-repeats').value=state.studio.options?.noRepeatPlayers?'players':state.studio.options?.noRepeatProps?'none':'allow';
      }
      const clean = values => !Array.isArray(values)?[]:values.filter(v=>v&&typeof v.name==='string'&&v.filters&&typeof v.filters==='object').slice(0,12).map((v,i)=>{
        const f=v.filters;
        return {id:typeof v.id==='string'?v.id.slice(0,100):'saved-'+i,name:v.name.slice(0,80),filters:{...(f.research&&H.research?{research:H.research.clean(f.research)}:{}),
          ...('lineTarget' in f?{lineTarget:f.lineTarget||null}:{}),
          minGrade:gradeAll.includes(f.minGrade)?f.minGrade:'all',freshOnly:f.freshOnly===true,soonOnly:f.soonOnly===true,movedOnly:f.movedOnly===true,
          sport:['all',...allowed()].includes(f.sport)?f.sport:'all',book:boardBook(f.book)?f.book:'all',
          q:typeof f.q==='string'?f.q.slice(0,100):'',side:['all','over','under'].includes(f.side)?f.side:'all',
          sort:SORT_KEYS.includes(f.sort)?f.sort:'start',sortDir:f.sortDir==='asc'||f.sortDir==='desc'?f.sortDir:sortDirOf(SORT_KEYS.includes(f.sort)?f.sort:'start'),stat:typeof f.stat==='string'?f.stat.slice(0,150):'all',league:typeof f.league==='string'?f.league.slice(0,150):'all',game:typeof f.game==='string'?f.game.slice(0,150):'all',onlyDiff:f.onlyDiff===true,watched:f.watched===true}};
      });
      const mergeSaved=(saved,edited)=>[...clean(saved).filter(v=>!edited.some(e=>e.id===v.id)),...edited].slice(-12);
      H.views=mergeSaved(p.views,H.views);
      H.pendingResearchApps=p.apps;
      H.research?.setApps(p.apps);
      if(!earlyFields.has('sort')&&p.sort&&adoptSort(p.sort)){try{localStorage.setItem(SORT_LS(),JSON.stringify({key:H.sort,dir:H.sortDir}));}catch(e){}}
      /* only a choice made in the Goblins control counts (prefs.researchHub.slipLines). A batch saved before it existed carries the old
         Lines select's 'all' (its first option and default), which is not a choice to allow goblins, so it reads as No goblins; the
         old 'Standard lines only' was a deliberate opt-out and carries over as No goblins or demons (review 2026-11-05). */
      if(!earlyFields.has('slipLines'))H.slipLines=cleanLines(p.slipLines||(state.studio?.options?.lines==='standard'?'standard':null));T.slipLines=H.slipLines;
      if($('hub-generation-lines')&&!genAll())$('hub-generation-lines').value=H.slipLines;
      if(!earlyFields.has('awpHs'))H.awpHs=cleanAwpHs(p.awpHs);T.awpHs=H.awpHs;
      const entries=cleanEntry(p.genEntry);
      for(const bk of Object.keys(entries))if(earlyFields.has('entry:'+bk))entries[bk]=H.genEntry[bk];
      H.genEntry=entries;
      if($('hub-generation-type')){const bk=$('hub-generation-book').value,el=$('hub-generation-type');
        if([...el.options].some(o=>o.value===H.genEntry[bk])&&el.value!==H.genEntry[bk]){el.value=H.genEntry[bk];el.dispatchEvent(new Event('change',{bubbles:true}));}}
      if($('hub-generation-awphs'))$('hub-generation-awphs').value=H.awpHs;
      C.refreshAdvice?.();
      H.watch=[...new Set([...(Array.isArray(p.watch)?p.watch.filter(v=>typeof v==='string'):[]),...H.watch])].slice(-100);
      if(!H.parKeep&&p.parity&&typeof p.parity==='object'){   /* SCOUT_PARITY_PREFS: kept as saved even while the flag is off */
        const q=p.parity;H.parKeep=q;
        H.par={odds:q.odds==='decimal'?'decimal':'american',sizing:SIZING.some(x=>x[0]===q.sizing)?q.sizing:'quarter',bankroll:num(q.bankroll)&&q.bankroll>0&&q.bankroll<=1e7?q.bankroll:null};
      }
      H.alerts=mergeSaved(p.alerts,H.alerts);
      preferencesReady=true;
      earlyFields.clear();
      adoptMy(p.sports);
      $('hub-studio-section')?.dispatchEvent(new Event('change'));      /* the summary card reads the settings just restored */
      if(R.me.features?.background_alerts&&!R.me.features.notify)api('alert-delivery').then(d=>{H.delivery=d;paintAlerts();}).catch(()=>{H.saveError=true;});
    } catch(e) {H.saveError=true;}
  }
  /* A saved alert uses the literal board search it was saved with. Price targets are
     bound to a player and event, never to a text query or to a moving offer ID. */
  function standardTarget(r) {
    const o=r?.offer, m=r?.market, s=r?.scout;
    return !!(o && m && s && !r.extra && !r.view_only && !r.inventory_only && !r.comparison_only
      && m.line_type==='standard' && !m.promo && num(o.line)
      && !s.hold && !s.chance_withheld && !s.ga && s.no_stake!=='grade_only'
      && !(r.research_only && r.slip_ok!==true) && s.offer_fact?.actionable!==false
      && ['over','under'].includes(s.side) && o[s.side]?.offered===true
      && gameKey(r).length<=150 && statKey(r).length<=150 && boardBook(o.platform)
      && [r.sport,o.platform,r.player?.key,r.event?.id,m.stat,m.period].every(x=>typeof x==='string'&&x.trim()));
  }
  function targetIdentity(r,f) {
    const t=f.lineTarget;
    return t?.v===1 && num(t.limit)
      && f.sport===r.sport && f.book===r.offer.platform && f.game===gameKey(r) && f.stat===statKey(r)
      && t.player===r.player.key && t.period===r.market.period;
  }
  function alertCurrent(r) {
    return !unavailableReason(r) && !C.started(r)
      && ['fresh','ok','ready','live'].includes(r.state.kind)
      && Date.parse(r.event.lock_utc||r.event.start_utc)>C.serverNow();
  }
  function alertMatches(r,f) {
    if('lineTarget' in f) {
      if(!targetIdentity(r,f)||!standardTarget(r)||r.scout.side!==f.side)return false;
      if(f.side==='over'?r.offer.line>f.lineTarget.limit:r.offer.line<f.lineTarget.limit)return false;
    }
    return matches(r,f,true);
  }
  function alertEligible(r,f) {
    return alertMatches(r,f) && !(C.gaBlocked&&C.gaBlocked(r)) && alertCurrent(r);
  }
  function targetCondition(f) {
    const t=f.lineTarget;
    return t?.v===1&&num(t.limit)&&['over','under'].includes(f.side)
      ? sideWord(f.side)+' at '+t.limit+(f.side==='over'?' or lower':' or higher') : 'Target unavailable';
  }
  function checkAlerts() {
    const blocked=r=>C.gaBlocked&&C.gaBlocked(r);
    if(!H.alerts.length){H.notices=[];paintAlerts();return;}
    const fresh=[], loaded=new Set(visibleSports().filter(s=>R.boards[s]?.at&&!R.boards[s].error&&!firstOf(s)));
    /* nowait-1231: a board with lines taken out while the next one is made. What was seen before it and comes back after it is not new. */
    const partial=[...loaded].some(s=>R.boards[s].partial), away=H.away||(H.away=new Map());
    for(let i=H.alerts.length-1;i>=0;i--) {
      const alert=H.alerts[i];
      const now=new Set(), prev=H.seen.get(alert.id), kept=away.get(alert.id);
      // Only remember revisions. A busy feed must never build thousands of discarded notice objects.
      for(let j=H.records.length-1;j>=0;j--) {
        const r=H.records[j];
        if(!alertMatches(r,alert.filters)||blocked(r)||!alertCurrent(r))continue;
        const id=key(r), rev=id+'|'+r.offer.revision;
        if(fresh.length<30 && prev && H.alertSports?.has(r.sport) && loaded.has(r.sport) && !prev.has(rev) && !kept?.has(rev) && !now.has(rev)){
          const o=r.offer, move=num(o.moved_from)&&o.moved_from!==o.line
            ? ' · '+(o.line>o.moved_from?'Up':'Down')+' from '+o.moved_from:'';
          fresh.push({id,rev,rule:alert.id,name:r.player.name,text:`${o.platform_label} · ${alert.filters.lineTarget?sideWord(r.scout.side)+' ':''}${o.line} ${r.market.stat_label}${move}`,at:Date.now(),view:alert.name});
        }
        now.add(rev);
      }
      H.seen.set(alert.id,now);
      if(partial){const all=kept||new Set();for(const rev of prev||[])if(!now.has(rev))all.add(rev);away.set(alert.id,all);}
      else if(kept)away.delete(alert.id);
    }
    // Retire a notice as soon as that quote is replaced, withdrawn, locked or no longer eligible.
    H.alertSports=loaded;
    H.notices=fresh.concat(H.notices.filter(n=>n.rule && H.seen.get(n.rule)?.has(n.rev))).slice(0,30);
    paintAlerts();
  }
  /* line alerts: one body, shown on the Tools page (managed right there) and on its own #/alerts route */
  function alertsHtml(full) {
    return `${full?`<h2>${BG?'Follow the lines that matter.':'Live highlight'}</h2><p>${BG?'Saved filters flag new matching offers and revisions.':'Saved filters highlight new matching offers and revisions while this research screen is open. Nothing is sent when it is closed.'} Always recheck the line before building a slip.</p>`:`<div class="h-sec-head"><h3>${ALERT_WORD}</h3><button data-hub="section" data-id="alerts">${BG?'Alert settings':'Live highlight'} →</button></div>`}
      ${full&&!R.me.features?.notify?(R.me.features?.background_alerts?`<div class="h-alert"><div><b>Whop notifications</b><p>${H.delivery?.enabled?`Enabled for this account, including when Grader is closed. At most ${H.delivery.daily_cap??12} a day, one every ${Math.round((H.delivery.cooldown_s??900)/60)} minutes; each opens the prop. Every message has a one-tap stop link.`:'Opt in to personal Whop notifications while Grader is closed. Uses your Whop account for delivery; consent expires after 30 days.'}</p>${H.delivery?.status?.startsWith('delivery_')?'<p class="h-warning">The last delivery could not be confirmed. Live highlight still works on this screen.</p>':''}</div><button data-hub="toggle-delivery" ${H.deliveryBusy?'disabled':''}>${H.delivery?.enabled?'Turn off':'Enable Whop alerts'}</button></div>`:''):''}
      ${full&&H.deliveryError?`<p class="h-warning" role="status">${esc(H.deliveryError)}</p>`:''}
      ${H.saveError?'<p class="h-warning">Preferences have not synced. <button data-hub="save-retry">Retry save</button></p>':''}
      <h3>${BG?'Your alerts':'Your saved filters'}</h3>${H.alerts.length?H.alerts.map((a,i)=>`<div class="h-alert"><b>${esc(a.name)}</b><span>${esc(a.filters.sport==='all'?'All sports':SPORTS[a.filters.sport]||a.filters.sport)} · ${esc(!a.filters.book||a.filters.book==='all'?'All apps':C.PLATFORMS[a.filters.book]?.label||EXTRA?.find(x=>x.id===a.filters.book)?.label||a.filters.book)}${'lineTarget' in a.filters?`<br>${esc(String(a.filters.lineTarget?.label||'').slice(0,200))}<br><strong>${esc(targetCondition(a.filters))}</strong>`:''}</span><button data-hub="delete-alert" data-id="${i}" aria-label="Remove ${esc(a.name)}">Remove</button></div>`).join(''):`<p>Nothing saved yet. Set your board filters, then choose Views › ${BG?'Alert me on these filters':'Live highlight these filters'}.</p><button class="h-alert-new" data-hub="alerts-new">Set filters on the board</button>`}
      <h3>Live highlight · this visit</h3>${H.notices.length?H.notices.map(n=>`<button class="h-notice" data-hub="research" data-id="${esc(n.id)}"><b>${esc(n.name)}</b><span>${esc(n.text)}</span><small>${esc(n.view)} · ${new Date(n.at).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}</small></button>`).join(''):'<p>New matches will appear here after the next refresh. The first load establishes your baseline.</p>'}`;
  }
  function paintAlerts() {
    if(!isOpen()) return;
    for(const id of ['hub-alert-count','hub-alert-count-m'])$(id).textContent=H.notices.length?String(H.notices.length):'';
    if(H.section==='alerts')$('hub-alerts-body').innerHTML=alertsHtml(true);
    if(H.section==='tools'&&$('hub-tools-alerts'))$('hub-tools-alerts').innerHTML=alertsHtml(false);
  }
  /* ---- the player card: ONE component for every entry point (row, Side, Compare, alerts, Genie). A right panel on desktop that
     leaves the board and the slip column where they are; a full-screen sheet with Back on phone. The decision strip (line and book,
     Over/Under, chance, letter or Lean, projection, Add) is pinned above four tabs: Overview, Lines, Stats, Ask. ---- */
  const cardOpen = () => !$('hub-card').hidden;
  /* When a finger went down, by the finger's own clock: after a freeze the two halves of a double tap are handled far apart, and the
     second one was taken for a new tap. The second tap on Back, on the same spot, pressed what the board has there: another player's
     card opened. It counts as the same tap within half a second, or while the board had not been drawn yet. Phones only. */
  let press=null,left=null;
  window.addEventListener('pointerdown',e=>{
    if(!e.isTrusted)return;
    press={at:e.timeStamp,x:e.clientX,y:e.clientY};T.press=e.timeStamp;
    if(e.target.closest?.('#hub-card [data-hub="card-close"]'))left={...press,seen:Infinity};
  },{capture:true,passive:true});
  /* the card is on its way out (closed, or sliding away in the app): the board is seen from the next frame on */
  function boardSeen(){const l=left;if(l&&!l.due){l.due=true;requestAnimationFrame(()=>requestAnimationFrame(()=>{l.seen=performance.now();}));}}
  window.addEventListener('keydown',()=>{press=left=null;T.press=NaN;},{capture:true,passive:true});
  for(const type of ['mousedown','click'])window.addEventListener(type,e=>{
    if(!e.isTrusted||!press||!left||DESKTOP.matches||e.target.closest?.('#hub-card'))return;
    const since=press.at-left.at;
    if(since>0&&since<3000&&(since<500||press.at<left.seen)&&Math.hypot(press.x-left.x,press.y-left.y)<48){e.preventDefault();e.stopImmediatePropagation();}
  },true);
  function openCard(id,tab='overview') {
    if(H.research?.exchange?.quoteSheet?.(id))return Promise.resolve();
    const r=rec(id);if(!r)return Promise.resolve();
    if(C.started(r)||retiredContract(r)||(r.cs2_research_only&&unavailableReason(r))){C.say('This line is no longer available.');return Promise.resolve();}
    setTimeout(()=>edgeIfStale([r.sport]),0);          /* after the card is marked open (edgeVisible) */
    const same=cardOpen()&&H.expanded===id;
    H.cardTab=CARD_TABS.some(t=>t[0]===tab)?tab:'overview';
    if(same){paintDetail();return Promise.resolve();}
    if(!cardOpen()){
      H.cardFrom=document.activeElement;
      /* QOL 2026-11-07: on a phone the card fills the screen, so the phone's Back button closes it (it left the board for the page
         before). One history entry at the same address; closing the card any other way takes that entry back off. */
      /* a marker left on this entry with no card open (a reload with the card up) is cleared first, so the new card still gets
         its own entry and Back still closes it */
      if(!DESKTOP.matches&&history.state?.hubCard&&!H.popSkip&&!H.reopen){try{history.replaceState(null,'',location.href);}catch(e){}}
      if(!DESKTOP.matches&&!history.state?.hubCard){try{history.pushState({hubCard:1},'',location.href);H.cardPushed=true;}catch(e){}}
    }
    H.lastCard=id;
    const sd=spareOf(r)?.side||C.offeredRead?.(r)?.side||offFact(r)?.model_side||r.scout.side;      /* os-3: a row with no pick opens on the model's own side and chance */
    /* #24: the card opens on Grader's side even when the app offers only the other one (it opened on the offered side: "Add Over 2.5"
       under a 28.7% chance while the board said Lean Under); decisionHtml then says that side is not offered here */
    /* qa-boards-1210 (boards-14): no Grader side ("No clear side", Over 45.8% · Under 54.2%) opened on Over - the less likely side,
       read as a pick. With both sides offered and both chances printed, the card opens on the higher printed chance (the member
       can still switch); otherwise the offered side as before */
    const dd=disp(r.scout), hi=num(dd?.p_over)&&num(dd?.p_under)&&r.offer.over?.offered&&r.offer.under?.offered&&dd.p_over!==dd.p_under?(dd.p_under>dd.p_over?'under':'over'):null;
    H.expanded=id;H.histN=10;H.dotaAll=false;H.histSide=sd==='over'||sd==='under'?sd:hi||(r.offer.over.offered?'over':r.offer.under.offered?'under':'over');
    $('hub-card').hidden=false;$('u-hub').classList.add('h-card-open');hubTitle();
    $('hub-card').setAttribute('aria-modal',String(!DESKTOP.matches));   /* journey 2026-11-30: on a phone the card covers the board */
    const done=selectDetail(id);
    /* smooth-1231: after the card is drawn. Focus asked for in the middle of the tap laid the page out once for a card the next line replaced. */
    const from=document.activeElement, focus=()=>{const card=$('hub-card'),on=document.activeElement;if(cardOpen()&&H.expanded===id&&!card.contains(on)&&(!on||on===from||on===document.body||!from?.isConnected&&on.closest('#hub-rows tr')?.dataset.record===id))$('hub-card-title')?.focus({preventScroll:true});};   /* a field the member chose since keeps the cursor; the same row, drawn again meanwhile, is not one */
    if(FAST)afterFrame('cardfocus',focus);else focus();
    return done;
  }
  function closeCard(restore=true) {
    const id=H.expanded, land=H.landRow;H.landRow=null;boardSeen();
    if(owed)payBoard(true);                                     /* what changed on the board while the card covered it: once, before it is seen, and as a board under a card (a sport left without lines goes to All, as before) */
    clearPendingLine();stopSwitch();H.propSeen=null;
    if(G.key)clearChat(null);
    if(H.shareEarly)shareOff(true);
    H.expanded=null;H.detail=null;H.detailDoc=null;H.detailRev=null;H.detailReload=null;H.detailIssue=null;H.detailState='idle';H.detailSeq++;H.cardRecs=null;
    $('hub-detail').scrollTop=0;                                /* while it is still laid out: a hidden box keeps its place, and the next player's card opened half-way down */
    $('hub-card').hidden=true;$('u-hub').classList.remove('h-card-open');$('hub-detail').innerHTML='';hubTitle();
    document.documentElement.classList.remove('v3p-dock-up');                  /* no card, no bar for a message to stand on */
    /* closed in place (Back button, Escape, the row again): take the phone's extra history entry off, so Back then leaves as before.
       Closed by moving to another page: the entry stays behind as a plain board entry (Back shows the board) - its card marker is
       cleared, or the next card would find it, add no entry of its own, and Back would leave the card open. */
    if(H.cardPushed){H.cardPushed=false;if(history.state?.hubCard){if(restore&&!H.slipBack){H.popSkip=true;history.back();}else{try{history.replaceState(null,'',location.href);}catch(e){}}}}
    const slip=H.slipBack;H.slipBack=null;
    markOpen();
    if(H.research?.backToMore?.(id,restore&&!slip))return;
    if(!restore)return;
    if(slip){H.studioTab=slip.tab;section('studio');$('hub-center').scrollTop=slip.top;return;}
    if(land&&H.section==='board'&&window.scoutPolish0101!==false){
      centerBoardRow(land);
      requestAnimationFrame(()=>{if(H.section==='board'&&!cardOpen())centerBoardRow(land);});
    }
    const back=id&&H.section==='board'&&document.querySelector(`#hub-rows .h-player[data-id="${CSS.escape(id)}"]`);
    (back||(H.cardFrom?.isConnected?H.cardFrom:null)||$('hub-q')).focus({preventScroll:true});
  }
  /* cardswitch-1223: another prop, map, period or app of the player that is open. What is kept is shown at once. A read that takes
     longer than a quarter second shows the new prop's own line, chance, grade and stake from the board, with the results out of sight
     until they are in. A read that fails before that leaves the card as it was. The last tap wins. Null = not this card, open it. */
  const WAIT_MS=250;
  function markSwitch(){
    const box=$('hub-detail'),id=H.going?.id;if(!box)return;
    for(const b of box.querySelectorAll('[data-hub="player-market"],[data-hub="card-line"]')){if(id&&b.dataset.id===id)b.setAttribute('aria-busy','true');else if(b.hasAttribute('aria-busy'))b.removeAttribute('aria-busy');}
    if(!pendingLine)for(const b of box.querySelectorAll('#hub-decision .h-dec-act button,[data-v3p="add"]'))b.inert=!!id;
    const pick=$('hub-card-line');if(!id&&pick&&H.detail&&pick.value!==H.detail)pick.value=H.detail;
  }
  function stopSwitch(){clearTimeout(H.going?.slow);H.going=null;H.cardWait=false;clearTimeout(ahead.t);ahead={who:null};}
  const ppCardOption=r=>V3UI()&&(r?.price_ladder_only||r?.offer?.platform==='prizepicks'&&['goblin','demon'].includes(r.market?.line_type));
  function currentCardOption(r,parent){
    if(!ppCardOption(r))return !retiredContract(r);
    const proof=window.scoutCardUI?.lines, end=proof?.end(r,C.serverNow());
    if(!end||!parent||r.offer.platform!=='prizepicks'||!['goblin','demon'].includes(r.market.line_type)||
       !proof.samePlayer(r,parent)||unavailableReason(r))return false;
    noteDeadline(end);
    return true;
  }
  function switchProp(id){
    const r=rec(id), was=rec(H.detail), box=$('hub-detail');
    if(!currentCardOption(r,was)){C.say(researchMessage('changed'));return Promise.resolve();}
    if(!SWITCH()||!r||!was||!cardOpen()||cardWho(r)!==cardWho(was)||box.__card!==cardWho(r)||!(H.detailDoc||H.cardWait))return null;
    clearTimeout(H.going?.slow);H.going=null;clearPendingLine();
    if(id===H.detail&&!H.cardWait){markSwitch();return Promise.resolve();}
    return goProp(id,r,0);
  }
  async function goProp(id,r,again){
    const want=detailRev(r), go=H.going={id,want}, seq=++H.detailSeq, option=ppCardOption(r), kept=!option&&C.keptResearch?.(r);
    H.detailReload=null;
    const mine=()=>H.going===go&&cardOpen();
    /* the card is this prop's from here on */
    const take=(doc,state,issue)=>{
      const parent=rec(H.expanded);
      if(H.detail!==id){
        if(!parent||propKeyOf(parent)!==propKeyOf(r)){
          H.expanded=H.lastCard=id;H.histSide=sideFor(r);hubTitle();setTimeout(()=>edgeIfStale([r.sport]),0);
        }
        H.dotaAll=false;
      }
      H.awaitingHistory=waitingHistory(r);H.detail=id;H.detailDoc=doc;H.detailRev=want;H.detailIssue=issue||null;H.detailState=state;H.detailReload=null;
      H.cardWait=state==='loading';
      if(!H.cardWait){clearTimeout(go.slow);H.going=null;H.detailSeq++;ahead.keen=true;}
      markOpen();
      paintDetail();
    };
    if(kept&&key(kept.doc.record)===id){
      take(kept.doc,'ready');
      if(Date.now()-kept.at>60000){   /* shown from what was read before: look again quietly, the figures change in place */
        const at=H.detailSeq;
        const active=()=>at===H.detailSeq&&H.detail===id&&cardOpen()&&detailRev(rec(id))===want;
        C.researchDoc(r).then(doc=>{
          if(!active()||!doc?.record||key(doc.record)!==id||detailRev(doc.record)!==want)return;
          H.detailDoc=doc;paintDetail();
        },e=>{
          // This is a quiet recheck, never start another board read here.
          const issue=researchIssue(e);
          if(!active()||pendingLine||H.going||!['missing','changed'].includes(issue))return;
          H.detailDoc=null;H.detailIssue=issue;H.detailState='error';paintDetail();
        });
      }
      return;
    }
    markSwitch();
    // A late alternate cannot replace an open card before checking its own receipt.
    if(!option)go.slow=setTimeout(()=>{if(mine()&&box3())take(null,'loading');},WAIT_MS);
    let doc=null,issue=null;
    try{doc=await cardRead(C.researchDoc(r),r,seq,mine);}catch(e){issue=researchIssue(e);}
    if(!mine())return;
    const fresh=rec(id);
    if(option){
      const valid=q=>ppCardOption(q)&&currentCardOption(q,r)&&window.scoutCardUI?.lines?.sameQuote?.(r,q);
      if(!currentCardOption(r,rec(H.detail))||!valid(fresh)||!valid(doc?.record)){
        H.going=null;markSwitch();C.say(researchMessage(issue||'changed'));return;
      }
    }
    if(fresh&&detailRev(fresh)!==want&&again<2){clearTimeout(go.slow);return goProp(id,fresh,again+1);}
    if(doc&&(!fresh||!doc.record||key(doc.record)!==id||detailRev(doc.record)!==want)){doc=null;issue=fresh?'changed':'removed';}
    if(doc)return take(doc,'ready');
    if(H.cardWait)return take(null,'error',issue);
    clearTimeout(go.slow);H.going=null;markSwitch();C.say(researchMessage(issue));
  }
  const box3=()=>$('hub-detail').classList.contains('v3p-l3');
  /* the side a card opens on (openCard, above): Grader's side, else the likelier printed one, else the one the app offers */
  function sideFor(r){
    const sd=spareOf(r)?.side||C.offeredRead?.(r)?.side||offFact(r)?.model_side||r.scout.side, dd=disp(r.scout);
    const hi=num(dd?.p_over)&&num(dd?.p_under)&&r.offer.over?.offered&&r.offer.under?.offered&&dd.p_over!==dd.p_under?(dd.p_under>dd.p_over?'under':'over'):null;
    return sd==='over'||sd==='under'?sd:hi||(r.offer.over.offered?'over':r.offer.under.offered?'under':'over');
  }
  /* The open player's nearest props are read ahead, one at a time: two a second after the card is up, four more once the member reaches
     for the row of props. Each is one small line read, at most once, never while the page is hidden; closing the card ends it. */
  let ahead={who:null};
  function aheadSoon(ms){clearTimeout(ahead.t);if(cardOpen()&&H.detailState==='ready')ahead.t=setTimeout(aheadStep,ms);}
  function aheadStep(){
    const r=rec(H.detail);
    if(!SWITCH()||!r||!cardOpen()||document.hidden||navigator.connection?.saveData||H.going||ahead.busy||H.detailState!=='ready')return;
    if(ahead.who!==cardWho(r))ahead={who:cardWho(r),n:0,tried:new Set(),keen:!ahead.who&&ahead.keen};
    if(ahead.off||ahead.n>=(ahead.keen?6:2))return;
    const pills=[...$('hub-detail').querySelectorAll('[data-hub="player-market"]')].filter(b=>b.getClientRects().length), at=pills.findIndex(b=>b.getAttribute('aria-pressed')==='true');
    const props=new Set([propKeyOf(r)]);let next=null;
    for(const b of pills.map((b,i)=>[Math.abs(i-at)+(i<at?.5:0),b]).sort((x,y)=>x[0]-y[0]).map(x=>x[1])){
      const x=rec(b.dataset.id),k=x&&propKeyOf(x);if(!x||props.has(k))continue;props.add(k);
      if(!ahead.tried.has(b.dataset.id)&&!C.keptResearch?.(x)){next=x;break;}
    }
    if(!next)return;
    const a=ahead;a.busy=true;a.n++;a.tried.add(key(next));
    C.researchDoc(next,true).then(()=>{a.busy=false;if(ahead===a)aheadSoon(60);},()=>{a.busy=false;a.off=true;});
  }
  // Keep the current comparison in place until the requested line resolves.
  // A skeleton here discards the table, clamps the scroll position and jumps
  // to the header. A second tap supersedes the first, even on the same row.
  function researchIssue(e) {
    if(e?.inventoryChanged||e?.status===404&&e.doc?.error==='not found')return 'missing';
    if(e?.message==='offer_changed')return 'changed';
    return e?.status===429?'limit':'offline';
  }
  function researchMessage(issue) {
    if(issue==='missing')return 'This line could not be verified. Check the latest board.';
    if(issue==='removed')return 'This line left the board.';
    if(issue==='changed')return 'This line changed. Refresh the board for the latest data.';
    if(issue==='limit')return 'Research request limit reached. Retry in a minute.';
    return 'Research unavailable for this line.';
  }
  const detailRev = r => r?.offer&&r?.scout?r.offer.revision+'|'+r.scout.read_rev+(C.lineOnlyRead?.(r)||''):null;
  const waitingHistory=r=>r.sport==='dota'&&!r.history?.l5?.n;
  // A transient failure on an actively viewed card only: four tries more, over about 25 s (start-1223: the length of a restart).
  async function cardRead(promise,r,seq,selected){
    for(let i=0;;i++){
      try{return await promise;}catch(e){
        if(i>=4||!([502,504,408].includes(e?.status)||e?.name==='AbortError'||e instanceof TypeError)||e?.retryAt)throw e;
        await new Promise(resolve=>setTimeout(resolve,[450,3000,7000,12000][i]*(1+Math.random()*.4)));
        if(seq!==H.detailSeq||!cardOpen()||!selected()||document.hidden||navigator.onLine===false||
           detailRev(rec(key(r)))!==detailRev(r))throw e;
        promise=C.researchDoc(r);
      }
    }
  }
  let pendingLine=null;
  function syncPendingLine(root) {
    const box=root||$('hub-detail');if(!box)return;
    const active=!!(pendingLine&&cardOpen()&&H.cardTab==='lines'&&H.detailSeq===pendingLine.seq&&H.detail===pendingLine.prev);
    for(const b of box.querySelectorAll('[data-hub="detail-line"]')){
      if(active&&(b.dataset?.id||b.getAttribute?.('data-id'))===pendingLine.id)b.setAttribute('aria-busy','true');
      else b.removeAttribute('aria-busy');
    }
    for(const el of box.querySelectorAll('#hub-decision .h-dec-act button,[data-hub="detail-add"],[data-v3p="add"]'))el.inert=active;
  }
  function clearPendingLine() {
    pendingLine=null;
    syncPendingLine();
  }
  async function chooseCardLine(id, button) {
    const r=rec(id), parent=rec(H.expanded), box=$('hub-detail');
    if(!r||!parent||!box.contains(button)||!visibleSiblings(parent).some(x=>key(x)===id))return;
    const seq=H.detailSeq, want=detailRev(r), prev=H.detail, prevRec=rec(prev), request={id,want,seq,prev};
    pendingLine=request;H.going=null;
    button.setAttribute('aria-busy','true');
    syncPendingLine(box);
    let doc,issue;
    try {doc=await cardRead(C.researchDoc(r),r,seq,()=>pendingLine===request&&H.cardTab==='lines');}
    catch(e){doc=null;issue=researchIssue(e);}
    if(pendingLine!==request)return;
    clearPendingLine();
    button.removeAttribute('aria-busy');
    if(seq!==H.detailSeq||H.detail!==prev||!cardOpen()||H.cardTab!=='lines')return;
    const liveBtn=button.isConnected&&box.contains(button)?button:[...box.querySelectorAll('.h-line-shop [data-hub="detail-line"]')].find(b=>(b.dataset?.id||b.getAttribute?.('data-id'))===id);
    if(!liveBtn)return;
    const fresh=rec(id);
    if(!fresh||retiredContract(fresh)||detailRev(fresh)!==want)return;
    if(doc&&(!doc.record||key(doc.record)!==id||detailRev(doc.record)!==want)){doc=null;issue='changed';}
    if(!doc&&H.detailDoc&&prev===H.detail&&prevRec&&detailRev(rec(prev))===detailRev(H.detailDoc.record)){
      C.say(researchMessage(issue));
      return;
    }
    // Capture immediately before painting so a user can scroll while waiting.
    const y=liveBtn.getBoundingClientRect().top, left=liveBtn.closest('.h-scroll-x')?.scrollLeft||0;
    const focus=document.activeElement===liveBtn;
    const accepted=++H.detailSeq;
    H.awaitingHistory=waitingHistory(r);H.detail=id;H.detailDoc=doc;H.detailRev=want;H.detailIssue=doc?null:issue;H.detailState=doc?'ready':'error';H.detailReload=null;
    markOpen();
    paintDetail();
    // The enhanced card builds its header in a mutation observer. Restore
    // before paint there, or at the next frame for the plain card.
    const model=box.querySelector('.h-card-head')?.__v3Card;
    function restore(){
      if(model)delete model.restoreLine;
      if(accepted!==H.detailSeq||H.detail!==id||H.cardTab!=='lines'||!cardOpen())return;
      const row=box.querySelector('.h-line-shop [data-hub="detail-line"][aria-pressed="true"]');
      if(!row||row.dataset.id!==id)return;
      const rail=row.closest('.h-scroll-x'), body=$('hub-card-body');
      if(rail)rail.scrollLeft=left;
      if(body&&body.scrollHeight>body.clientHeight&&(typeof getComputedStyle!=='function'||getComputedStyle(body).overflowY!=='visible'))body.scrollTop+=row.getBoundingClientRect().top-y;
      box.scrollTop+=row.getBoundingClientRect().top-y;
      if(focus)row.focus({preventScroll:true});
    }
    if(model)model.restoreLine=restore;
    requestAnimationFrame(()=>{if(!model||model.restoreLine===restore)restore();});
  }
  /* speed-1222: a CS2 card's research leaves with the tap (the slow one, 0.4-0.9 s). With early cards on (C.cardsReady) every sport's
     research already leaves beside the card's own read (upgrade.js researchShared), so this is the way only when they are off. */
  const askWithTap=r=>{if(r.sport==='cs2'&&!r.cs2_research_only&&FAST&&!C.cardsReady?.())document.dispatchEvent(new CustomEvent('scout-card-ask',{detail:{record:r}}));};
  // A ladder can lose its grade pin while the board renews. A foreground
  // 404 already refreshes the board. Reopen only the exact same live row
  // after a successful renewal, never a retained board or a sibling.
  function altCheck(r,id,seq){
    if(r.sport!=='nba'||r.offer.platform!=='prizepicks'||!C.confirmAlternate||
       r.offer.revision_kind!=='exact'||r.market?.period!=='full_game'||r.inventory_only!==true||
       r.research_only!==true||r.slip_ok!==false||r.scout.read_rev!=='line-only'||
       r.scout.units!==0||r.state?.kind!=='ok'||r.extra||r.pair_form)return;
    const ladder=/^i-v-[a-f0-9]{24}$/.test(r.offer.offer_id)&&ppCardOption(r)&&r.price_ladder_only===true&&
      ['goblin','demon'].includes(r.market.line_type)&&r.view_only===true&&r.scout.grade===null;
    // A standard research row can be replaced by a primary at exactly the
    // same number. Never carry the former ID, proof or grade across that move.
    const inventory=/^i-[a-f0-9]{24}$/.test(r.offer.offer_id)&&r.market.line_type==='standard'&&
      !r.price_ladder_only&&r.view_only===false&&r.scout.no_stake==='unmatched_forecast'&&
      !r.scout.hold?.code&&!r.scout.source_hold&&r.offer.over?.offered===true&&r.offer.under?.offered===true;
    if(!ladder&&!inventory)return;
    const b=R.boards.nba, member=R.me?.member, side=H.histSide, tab=H.cardTab, book=H.book;
    if(!member||!b?.at||!['over','under'].includes(side)||r.offer[side]?.offered!==true)return;
    const proof=window.scoutCardUI?.lines, row=C.offerKey(r.offer.platform,r.offer.offer_id), stamp=JSON.stringify(r);
    const live=q=>q&&proof?.end(q,C.serverNow())>0&&!C.started(q)&&!unavailableReason(q)&&
      [q.history_until,q.scout.alternate_until,q.scout.exchange_until,q.scout.donor_until].every(
        t=>t==null||Number.isFinite(t)&&C.serverNow()<t*1000)&&JSON.stringify(q)===stamp;
    function selected(){
      return seq===H.detailSeq&&H.expanded===id&&H.detail===id&&H.detailIssue==='missing'&&!H.detailDoc&&
        H.histSide===side&&H.cardTab===tab&&H.book===book&&!H.going&&!pendingLine&&!H.cardRecs?.has(id)&&
        cardOpen()&&isOpen()&&!document.hidden&&navigator.onLine!==false&&R.me?.member===member&&
        R.boards.nba===b&&!b.early&&!b.first&&!b.error&&!b.busy&&!b.refreshFailed&&!b.retry&&!b.retryAt&&
        !b.invalid&&!boardRequests.has('nba')&&b.feeds?.prizepicks?.state==='ok'&&
        b.recs.get(row)===rec(id)&&live(rec(id));
    }
    return ()=>{
      if(!selected()||rec(id)!==r)return;
      const before=b.at, rows=b.recs, started=Date.now();
      return async()=>{
        // A successful 200 replaces the index. A 304 advances the receipt
        // only. A failed read may leave the same index visible for minutes.
        if(!(b.at>=started&&(b.recs!==rows||b.at>before))||!selected())return;
        const fresh=rec(id), edition=b.recs;
        const doc=await C.confirmAlternate(fresh);
        if(b.recs!==edition||rec(id)!==fresh||!selected()||!live(doc?.record))return;
        H.detailDoc=doc;H.detailIssue=null;H.detailState='ready';
      };
    };
  }
  // A 404 can pass. The board was read again just now and still lists this
  // very line: same id, number, revision and forecast. Read it once more, then
  // leave it to Retry. Never a kept board, a sibling or another number.
  async function lineAgain(r,id,seq,asked){
    const want=detailRev(r), row=C.offerKey(r.offer.platform,r.offer.offer_id);
    const current=()=>{
      const b=R.boards[r.sport], q=rec(id);
      return seq===H.detailSeq&&H.expanded===id&&H.detail===id&&H.detailIssue==='missing'&&!H.detailDoc&&cardOpen()&&
        !H.going&&!pendingLine&&!document.hidden&&b.at>=asked&&!b.error&&!b.refreshFailed&&!b.retry&&!b.early&&
        q&&b.recs.get(row)===q&&detailRev(q)===want&&q.offer.line===r.offer.line&&!C.started(q)&&!unavailableReason(q)?q:null;
    };
    const fresh=current();
    if(!fresh)return;
    const doc=await C.researchDoc(fresh);
    if(!current()||!doc?.record||key(doc.record)!==id||detailRev(doc.record)!==want||doc.record.offer.line!==r.offer.line)return;
    H.detailDoc=doc;H.detailRev=want;H.detailIssue=null;H.detailState='ready';
  }
  async function selectDetail(id) {
    const r=rec(id), parent=rec(H.expanded);
    if(!r||!parent||retiredContract(r)||!(visibleSiblings(parent).some(x=>key(x)===id)||H.cardRecs?.has(id)))return;
    const box=$('hub-detail'), want=detailRev(r);
    const prevId=box?.dataset?.id, keepScroll=cardOpen()&&prevId&&prevId!==id&&visibleSiblings(parent).some(x=>key(x)===prevId)?{tab:H.cardTab,v3tab:box?.dataset?.v3tab||null,top:$('hub-card-body')?.scrollTop||0,outer:box?.scrollTop||0}:null;
    clearPendingLine();H.going=null;H.cardWait=false;
    const previous=H.detail===id&&H.detailRev===want&&['missing','changed'].includes(H.detailIssue)?H.detailIssue:null;
    H.detail=id;H.detailDoc=null;H.detailRev=want;H.detailIssue=previous;H.detailState='loading';H.detailReload=null;
    const seq=++H.detailSeq, cached=C.cachedResearch?.(r), check=altCheck(r,id,seq);
    try {
      H.awaitingHistory=waitingHistory(r);let doc=cached;
      if(!cached){
        const pending=C.researchDoc(r);pending.catch(()=>{});
        askWithTap(r);
        markOpen();paintDetail();
        doc=await cardRead(pending,r,seq,()=>H.detail===id);
      } else markOpen();
      const fresh=rec(id);
      if(seq!==H.detailSeq||H.detail!==id||!cardOpen()||!fresh||detailRev(fresh)!==want)return;
      if(!doc?.record||key(doc.record)!==id||detailRev(doc.record)!==want){
        H.detailDoc=null;H.detailIssue='changed';H.detailState='error';
      } else {
        H.detailDoc=doc;H.detailRev=want;H.detailIssue=null;H.detailState='ready';
      }
    } catch(e){
      const fresh=rec(id);
      if(seq!==H.detailSeq||H.detail!==id||!cardOpen()||!fresh||detailRev(fresh)!==want)return;
      // Hide the unverified decision before waiting for a board. Only a
      // foreground tap can request this single recheck, never the reload.
      const issue=researchIssue(e);
      H.detailDoc=null;H.detailIssue=previous&&['offline','limit'].includes(issue)?previous:issue;H.detailState='error';
      const missing=issue==='missing'&&H.expanded===id&&!H.cardRecs?.has(id);
      if((missing||e?.researchUpdated&&!ppCardOption(r)&&R.sharedEarly!==r.sport)&&!document.hidden&&navigator.onLine!==false&&
          !isExtra(H.book)&&!H.going&&!pendingLine){
        const passing=missing&&e?.status===404&&e.doc?.error==='not found'&&!e.retryAt&&!e.inventoryChanged;
        const asked=Date.now(), retry=passing&&(/^s-/.test(r.offer.offer_id)?()=>lineAgain(r,id,seq,asked):check?.());
        paintDetail();
        try{
          await load(true,[r.sport],false,true);
          if(retry)await retry();
        }catch{/* keep the normal retry control */}
        if(seq!==H.detailSeq||H.detail!==id||!cardOpen())return;
      }
    }
    paintDetail();
    if(keepScroll&&seq===H.detailSeq&&H.detail===id&&cardOpen()&&H.cardTab===keepScroll.tab&&box){
      const applyScroll=()=>{
        if(seq!==H.detailSeq||H.detail!==id||!cardOpen()||H.cardTab!==keepScroll.tab)return;
        if(keepScroll.v3tab&&box.dataset?.v3tab&&box.dataset.v3tab!==keepScroll.v3tab)return;
        const body=$('hub-card-body');
        if(body&&keepScroll.top)body.scrollTop=keepScroll.top;
        if(keepScroll.outer)box.scrollTop=keepScroll.outer;
      };
      applyScroll();
      const model=box.querySelector('.h-card-head')?.__v3Card;
      if(model&&!model.restoreLine)model.restoreLine=()=>{delete model.restoreLine;applyScroll();};
    }
  }
  /* card helpers: windows, head-to-head, grouped stats, the chart, HLTV map chances */
  const atLine = (v,line) => v===line?'Push':v>line?'Over':'Under';
  /* SCOUT_LINE_MOVE_NOTES: a bumped past game's opening -> closing line in a full-width row under it (upgrade.js renders it) */
  const movedRow = (m,cols) => C.moveRow?C.moveRow(m,cols,'h-moved'):'';
  const tallyOf = (list,line) => ({n:list.length,over:list.filter(g=>g.value>line).length,under:list.filter(g=>g.value<line).length,push:list.filter(g=>g.value===line).length});
  /* a window from the loaded games when they cover it, else the board's own count (the newest results, n may be below the window) */
  /* HLTV only (owner 2026-11-20): a CS2 card on the v3 page counts HLTV series only - also while its doc loads or after it failed (the page
     marks <html data-hltv-only="cs2">; the doc it rewrites carries hltv_only) - never the board's saved L10 or recent average (BO3.gg + HLTV) */
  const hltvOnly = r => r?.sport==='cs2'&&(!!H.detailDoc?.hltv_only||document.documentElement.dataset.hltvOnly==='cs2');
  function windowTally(r,all,n) {
    const list=all.slice(0,n), saved=C.tallies(r)['l'+n];
    /* v3 HLTV only (the v3 player page rewrites the doc: hltvOnly): a CS2 doc's counts are its HLTV series only, never the board's saved L10 (BO3.gg + HLTV) */
    if(hltvOnly(r))return list.length?tallyOf(list,r.offer.line):null;
    if(list.length&&(list.length>=n||!saved||!saved.n))return tallyOf(list,r.offer.line);
    return saved&&saved.n?saved:null;
  }
  /* head-to-head vs tonight's opponent at tonight's line (owner 2026-11-04: as on the classic CS2 card); past results, not a chance */
  function h2hHtml(hh,line,side,moves) {
    if(!hh||!hh.opponent)return '';
    const head=`<div class="h-sec-head"><h4>Head-to-head vs ${esc(hh.opponent)}</h4></div>`;
    if(!hh.n)return `<section class="h-h2h">${head}<p class="h-history-note">No past meetings with ${esc(hh.opponent)} in this player's saved results.</p></section>`;
    return `<section class="h-h2h">${head}<div class="h-mini-tiles"><div><b>${hitFrac(hh,side)}</b><span>${sideWord(side)} ${esc(line)}${hh.push?` · ${pushNote(hh)}`:''}</span></div><div><b>${num(hh.avg)?hh.avg.toFixed(1):'—'}</b><span>Average in ${hh.n} ${hh.n===1?'meeting':'meetings'}</span></div></div>
      <table class="h-h2h-table"><thead><tr><th>Date</th><th>Result</th><th>At ${esc(line)}</th></tr></thead><tbody>${hh.series.map(g=>`<tr><td>${esc(dayTxt(g.date))}</td><td>${esc(g.value)}</td><td class="h-at-${atLine(g.value,line).toLowerCase()}">${atLine(g.value,line)}</td></tr>${movedRow(moves?.get(g.date+'|'+(g.opponent||hh.opponent)),3)}`).join('')}</tbody></table>
      <p class="h-history-note">Past meetings at today's line. Not a predicted chance.</p></section>`;
  }
  const factText = v => typeof v==='object'?JSON.stringify(v):String(v);
  const HEDGE_RX = /\b(questionable|doubtful|probable|day[-_ ]to[-_ ]day|unconfirmed|uncertain)\b/i;
  /* every saved measure under its own heading (context rows carry a group); nothing is computed here except the map split of loaded games */
  function statsHtml(r,doc,all) {
    /* hedge statuses (questionable, day-to-day...) never show on a member page: definite facts only */
    /* audit-cards-1231: no row without a value, no "Role: Player", and no "0 completed" sample of a forecast whose chance is withheld */
    const empty=f=>typeof f.value==='string'&&!f.value.trim()||Array.isArray(f.value)&&!f.value.length||f.label==='Role'&&/^player$/i.test(f.value);
    const unread=(!!r.scout.chance_withheld||r.scout.p_side==null&&!r.scout.side)&&(doc?.context?.rows||[]).some(f=>f?.group==='Used in forecast'&&f.label==='Forecast sample'&&/^0 completed/.test(f.value));
    const rows=(doc?.context?.rows||[]).filter(f=>f.label&&f.value!=null&&!empty(f)&&!(unread&&f.group==='Used in forecast')&&!(typeof f.value==='string'&&HEDGE_RX.test(f.value))), groups=new Map();
    const said=PX().measureName||(x=>x);
    /* a stored code reads as words: injured_reserve -> Injured reserve */
    const codeText=t=>t==='out'||t==='suspended'||/^[a-z]+(_[a-z]+)+$/.test(t)?t.charAt(0).toUpperCase()+t.slice(1).replace(/_/g,' '):t;
    /* a football workload that is 0 in every window is not this player's job (the Role tab's own rule) */
    if(/^(nfl|cfb)$/.test(r.sport)){
      const job=f=>/^(Targets|Carries|Pass attempts|Receptions), /.exec(f.group==='Averages'?f.label:'')?.[1], done=new Set(rows.filter(f=>job(f)&&Number(f.value)!==0).map(job));
      for(let i=rows.length-1;i>=0;i--)if(job(rows[i])&&!done.has(job(rows[i])))rows.splice(i,1);
    }
    for(const f of rows){const g=typeof f.group==='string'&&f.group?f.group:'More measures';if(!groups.has(g))groups.set(g,[]);groups.get(g).push(f);}
    const block=(title,body,cls='')=>`<section class="h-stat-group${cls}"><h5>${esc(title)}</h5>${body}</section>`;
    const blocks=[...groups].map(([g,list])=>block(g,`<dl>${list.map(f=>`<div><dt>${esc(said(f.label))}</dt><dd>${esc(/^sources?$/i.test(f.label)?said(factText(f.value)):codeText(factText(f.value)))}</dd></div>`).join('')}</dl>`));
    const maps=new Map();
    all.forEach(g=>(g.maps||[]).forEach((name,i)=>{if(!name||!g.values||!num(g.values[i]))return;const e=maps.get(name)||{n:0,t:0};e.n++;e.t+=g.values[i];maps.set(name,e);}));
    if(maps.size)blocks.push(block(`By map · last ${all.length} series`,`<dl>${[...maps].sort((a,b)=>b[1].n-a[1].n).map(([name,e])=>`<div><dt>${esc(r.sport==='cs2'?PX().mapName(name):name)} <small>${e.n} played</small></dt><dd>${(e.t/e.n).toFixed(1)}</dd></div>`).join('')}</dl>`));
    const drivers=(doc?.context?.drivers||[]).filter(Boolean);
    if(drivers.length)blocks.push(block('What moved this forecast',`<ul>${drivers.map(d=>`<li>${esc(factText(d))}</li>`).join('')}</ul>`));
    const s=displayStake(r.scout), method=s.stake_basis==='board'?'':s.validation?.detail||s.stake_reason   /* a board stake says so once, above the tabs */, notes=[];
    const range=C.forecastRange?.(s,s.range80,doc?.sports_card?.forecast?.mean);
    if(range)notes.push(`<div><dt>80% range</dt><dd>${esc(range[0])} to ${esc(range[1])}</dd></div>`);
    if(doc?.forecast?.model_version||s.model_version)notes.push(`<div><dt>Model</dt><dd>${esc(PX().modelWord(doc?.forecast?.model_version||s.model_version))}</dd></div>`);
    if(notes.length||method)blocks.push(block('Forecast',`${notes.length?`<dl>${notes.join('')}</dl>`:''}${method?`<p>${esc(zeroWords(r,method))}</p>`:''}`));
    if(!blocks.length)return '';
    return `<section class="h-stat-library"><div class="h-sec-head"><h4>Player stats</h4><small>${rows.length} ${rows.length===1?'measure':'measures'}${groups.size?' · '+groups.size+' '+(groups.size===1?'group':'groups'):''}</small></div><div class="h-stat-groups">${blocks.join('')}</div></section>`;
  }
  function drawChart() {
    const box=$('hub-detail'), el=box?.querySelector('[data-hub-chart]'), r=rec(H.detail);
    if(!el||!r)return;
    const lh=H.detailDoc?.history?.line_history, cm=new Map((lh?.closing_marks||[]).map(m=>[m.date+'|'+m.opponent,m]));
    const mv=C.movesOf?C.movesOf(H.detailDoc):new Map();   /* the move only through movesOf: a same-day rematch gets none */
    const list=(H.detailDoc?.history?.series||[]).filter(g=>num(g.value)).slice(0,H.histN).map(g=>{const m=cm.get(g.date+'|'+g.opponent),k=mv.get(g.date+'|'+g.opponent);return m?{...g,closing:m.closing,...(k?{move:k}:{})}:g;});
    const sorted=list.map(g=>g.value).sort((a,b)=>a-b),mid=Math.floor(sorted.length/2),median=sorted.length?(sorted.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2):null;
    if(list.length)el.innerHTML=C.chartSvg(list,r.offer.line,H.histSide,Math.max(260,Math.round(el.clientWidth)||560),dotaFP(H.detailDoc?.player_data)?{median,dp:2}:{median});
    const lel=box.querySelector('[data-hub-lh]');
    if(lel&&lh){
      /* the card is painted while this tab is shut: drawn again at the width it gets, else a phone shows it shrunk from 560 px with 6.6 px words */
      const wide=()=>Math.max(260,Math.round(lel.clientWidth)||560);
      lel.__lh=lh;lel.__w=wide();lel.innerHTML=lhSvg(lh,lel.__w);
      if(!lel.__seen&&window.ResizeObserver){
        // A new SVG width also changes this box's height. Leave the observer's
        // layout pass before drawing, then use the latest visible width and data.
        let queued=false;
        lel.__seen=new ResizeObserver(()=>{
          if(queued||!lel.clientWidth||wide()===lel.__w)return;
          queued=true;
          requestAnimationFrame(()=>{
            queued=false;
            if(!lel.isConnected||!lel.clientWidth)return;
            const w=wide();
            if(w!==lel.__w){lel.__w=w;lel.innerHTML=lhSvg(lel.__lh,w);}
          });
        });
        lel.__seen.observe(lel);
      }
    }
  }
  /* SCOUT_LINE_HISTORY (lh-1, default off): every app's line for this prop over time, from Grader's own stored moves. Times are the
     member's own clock; each point's detail is on hover. Nothing here is a grade input. */
  const lhTime=iso=>new Date(iso).toLocaleString([],{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  const LH_ZONE=(()=>{try{return Intl.DateTimeFormat().resolvedOptions().timeZone||'';}catch{return '';}})();
  function lhSvg(lh,w) {
    const apps=lh.apps||[], pts=apps.flatMap(a=>a.points), lines=pts.map(p=>p.line).filter(num);
    if(!lines.length)return '';
    const ts=pts.map(p=>Date.parse(p.at)).filter(Number.isFinite), t1=Math.max(...ts,Date.parse(lh.as_of)||0), t0=Math.min(...ts)<t1?Math.min(...ts):t1-3600e3;
    const lo=Math.min(...lines), hi=Math.max(...lines), pad=Math.max(.5,(hi-lo)*.15), y0=lo-pad, y1=hi+pad;
    const h=150, m={l:34,r:10,t:12,b:24}, pw=w-m.l-m.r, ph=h-m.t-m.b, X=t=>m.l+(t-t0)/(t1-t0)*pw, Y=v=>m.t+ph-(v-y0)/(y1-y0)*ph;
    const ticks=[...new Set(lines)].sort((a,b)=>a-b), shown=ticks.length<=5?ticks:[lo,(lo+hi)/2,hi].map(v=>Math.round(v*2)/2);
    let out=`<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true">`;
    shown.forEach(v=>{out+=`<line class="grid" x1="${m.l}" x2="${w-m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l-6}" y="${Y(v)+3.5}" text-anchor="end">${esc(v)}</text>`;});
    out+=`<text x="${m.l}" y="${h-6}">${esc(lhTime(new Date(t0).toISOString()))}</text><text x="${w-m.r}" y="${h-6}" text-anchor="end">${esc(lhTime(new Date(t1).toISOString()))}</text>`;
    apps.forEach((a,i)=>{
      let d='', open=false;
      a.points.forEach(p=>{
        const x=X(Date.parse(p.at));
        if(!num(p.line)){if(open)d+=`H${x}`;open=false;return;}
        d+=open?`H${x}V${Y(p.line)}`:`M${x},${Y(p.line)}`;open=true;
      });
      if(open)d+=`H${X(t1)}`;
      out+=`<path class="lh-path lh-c${i%4}" d="${d}"/>`;
      a.points.forEach(p=>{
        const x=X(Date.parse(p.at)), y=num(p.line)?Y(p.line):m.t+ph, pay=num(p.higher)||num(p.lower)?` · payouts ${num(p.higher)?p.higher+'x more':''}${num(p.higher)&&num(p.lower)?', ':''}${num(p.lower)?p.lower+'x less':''}`:'';
        out+=`<g class="lh-pt lh-c${i%4}"><circle class="lh-dot" cx="${x}" cy="${y}" r="3.2"/><circle class="lh-hit" cx="${x}" cy="${y}" r="9"><title>${esc(`${a.label} ${lhWord(p)} · ${lhTime(p.at)}${pay}`)}</title></circle></g>`;
      });
    });
    return out+'</svg>';
  }
  function lhWord(p) {
    return p.kind==='pulled'?'pulled':p.kind==='seen'?`on the board at ${p.line}`:p.kind==='open'?`opened at ${p.line}`:p.kind==='payout'?`payout changed at ${p.line}`:`moved to ${p.line}`;
  }
  function lineHistHtml(lh) {
    if(!lh)return '';
    const apps=lh.apps||[], moves=apps.reduce((n,a)=>n+a.moves,0);
    const rows=apps.flatMap(a=>a.points.map(p=>({a,p}))).sort((x,y)=>Date.parse(y.p.at)-Date.parse(x.p.at));
    const chart=apps.length?`<div class="h-lh-chart" data-hub-lh role="img" aria-label="Line history for ${apps.length} ${apps.length===1?'app':'apps'}, ${moves} ${moves===1?'move':'moves'}"></div>
      <div class="h-legend h-lh-legend">${apps.map((a,i)=>`<span><i class="lh-c${i%4}"></i>${esc(a.label)} ${esc(a.current)}</span>`).join('')}${(lh.closing_marks||[]).length?'<span><i class="lh-close"></i>Closing line (bars above)</span>':''}</div>`:'';
    const table=rows.length?`<details class="h-history-table h-lh-table"><summary>Every reading (${rows.length})</summary><div class="h-scroll-x"><table><thead><tr><th>Time</th><th>App</th><th>Line</th><th>Change</th></tr></thead><tbody>${rows.map(({a,p})=>`<tr><td><time datetime="${esc(p.at)}">${esc(lhTime(p.at))}</time></td><td>${esc(a.label)}</td><td>${num(p.line)?esc(p.line):'—'}</td><td>${esc(lhWord(p))}</td></tr>`).join('')}</tbody></table></div></details>`:'';
    const closes=(lh.closing_marks||[]).length?`<p class="h-history-note">Closing lines on ${esc(lh.closing_platform)}: the white tick on each bar is the line that game closed at.${num(lh.avg_closing_l10)?` Average closing line, last ${lh.closing_n_l10} ${lh.closing_eligible?'eligible ':''}${lh.closing_n_l10===1?'game':'games'}: <b>${esc(lh.avg_closing_l10)}</b>.`:''}</p>`:'';
    return `<section class="h-lh"><div class="h-sec-head"><h4>Line history</h4><small>${apps.length} ${apps.length===1?'app':'apps'} · ${moves} ${moves===1?'move':'moves'}${LH_ZONE?` · times in ${esc(LH_ZONE)}`:''}</small></div>${chart}${closes}${table}</section>`;
  }
  /* HLTV map chances (owner 2026-11-04, as on the classic CS2 card): each map's chance to be played and the likeliest simulated
     veto; display only, weight 0 in the grade. No projection for the match = no block. */
  function mapChancesHtml(m) {
    if(!m||!(m.maps||[]).length)return '';
    const lv=m.veto;
    return `<section class="h-mapchances"><div class="h-sec-head"><h4>HLTV map chances</h4><small>${m.at?`Updated ${esc(when(m.at))}`:''}</small></div><ul class="h-mc-maps">${m.maps.map(x=>`<li>${esc(x.name)} <b>${esc(pct1(x.pct))}%</b></li>`).join('')}</ul>
      ${lv&&(lv.maps||[]).length?`<p class="h-history-note">Likeliest veto${lv.pct!=null?` (${esc(pct1(lv.pct))}% of HLTV's simulations)`:''}: ${lv.maps.map(x=>`${esc(x.slot)} ${esc(x.name)}`).join(' · ')}</p>`:''}
      ${mapChancesUse(m)}</section>`;
  }
  /* CS2_MAP_WEIGHTED (map_weighted.saved_status, from the saved forecast): "HLTV map chances used" + capture time when they fed
     this grade, otherwise "Shadow only – not in this grade" with the map-weighted (vm-2) projection beside the live one. */
  function mapChancesUse(m) {
    const u=m.grade_use;
    if(u&&u.used)return `<p class="h-history-note"><b>${esc(u.label)}</b>${u.at?` · captured ${esc(when(u.at))}`:''}${u.projection!=null?` · projection ${esc(u.projection)}${u.unweighted!=null?` (without map chances ${esc(u.unweighted)})`:''}`:''}</p>`;
    return `<p class="h-history-note">Weight in the grade: 0. ${esc(u?u.label:(m.note||'The grade does not use HLTV map chances yet.'))}</p>`
      +(u&&u.shadow!=null&&u.projection!=null?`<p class="h-history-note">Map-weighted projection (shadow) ${esc(u.shadow)} · live projection ${esc(u.projection)}</p>`:'');
  }
  function rotationHtml(r) {
    const p=r.scout?.rotation, college=r.sport==='cbb';
    const s=r.scout;
    const workloadNote=s?.hold?.reason||(s?.ga==='ga-1'&&s.validation?.detail);
    if((college||r.sport==='nhl')&&num(s?.workload_games)&&num(s.projection)&&!s.chance_withheld&&workloadNote){
      const title=s.rotation_split?'Models differ':(college?'Playing time':'Ice time')+' · '+s.workload_games+' games';
      return '<div class="h-rotation h-rotation-split" role="note"><b>'+esc(title)+'</b> '+esc(workloadNote)+'</div>';
    }
    if ((!college&&r.sport!=='nba')||!p||!num(p.minutes)||!num(p.games)||!num(r.scout.projection))return '';
    // A cached card may predate a lineup change. This clock belongs to the estimate.
    const at=r.scout.projection_at;
    const starter=!college&&p.role==='starter';
    const role=starter
      ?(typeof at==='string'&&Number.isFinite(Date.parse(at))?'Starter in '+when(at)+' estimate':'Starter when projected')
      :!college&&p.role==='bench'?'Confirmed bench':'Recent rotation';
    const basis=college
      ?'Minutes reflect how often this player started recently and how long they played in each role. Games with five fouls are counted separately when there is enough history.'
      :p.role==='recent'?'Minutes use recent playing time, starts and rest. No confirmed lineup was available for this projection.'
      :'Minutes use the pregame lineup, recent playing time and rest.'+(starter?' The lineup can change before tipoff.':'');
    const news=college?'':!num(p.out)?' No verified absence adjustment.':p.out===0?' No rotation teammates were confirmed out.':
      ' The model redistributes minutes and opportunities for '+p.out+(p.out===1?' absent teammate.':' absent teammates.');
    const notes=college?'A separate model estimates the chance of clearing the line. This total alone cannot earn a grade.':
      'The grader checks the projection against a separate probability estimate at this line.';
    const detail=college&&num(p.starts)&&num(p.five_fouls)
      ?' Weighted start share '+Math.round(p.starts*100)+'%. Five-foul games '+p.five_fouls+'.':'';
    const split=r.scout.rotation_split&&r.scout.hold?.reason
      ?'<div class="h-rotation h-rotation-split" role="note"><b>Models differ</b> '+esc(r.scout.hold.reason)+'</div>':'';
    return split+'<details class="h-rotation"><summary><b>'+esc(p.minutes.toFixed(1))+' min projected</b><span>'+esc(role)+'</span></summary>'+
      '<p>'+esc(basis+news)+'</p><p>'+esc('Based on '+p.games+' games.'+detail+' '+notes)+'</p></details>';
  }
  function decisionHtml(r) {
    if(H.detailIssue==='missing'||H.detailIssue==='changed')return '';
    const side=H.histSide, line=r.offer.line, s=displayStake(r.scout), quotes=myBooks(visibleSiblings(r),r), on=C.onSlip(r);
    const baseline=tennisBase(r), offered=C.offeredRead?.(r), formRead=s.alternate_until!=null&&!s.offered_estimate&&!!s.validation?.detail;
    if(r.cs2_research_only)return `<div class="h-dec-line"><span>${esc(r.offer.platform_label)}</span><b>${esc(line)}</b></div>
      <div class="h-segment h-side-toggle" role="group" aria-label="Compare past results">${['over','under'].map(sd=>`<button data-hub="history-side" data-id="${sd}" aria-pressed="${side===sd}" ${r.offer[sd]?.offered?'':'disabled'}>${sideWord(sd)}</button>`).join('')}</div>
      <div class="h-dec-act h-dec-view"><small><b>No grade.</b> ${esc(s.hold.reason)}</small></div>`;
    const pay=H.detailState==='ready'&&!H.detailReload&&C.cs2Pays?.(r,side);
    // A native hold or separate board allocation can have a reason without an entry sizing calculation.
    const allocation=s.sizing||(!s.chance_withheld&&!C.oneSided(r)&&r.offer[side]?.offered===true&&
      (s.units===0&&['no_edge','push_basis','grade_only'].includes(s.no_stake)||
       s.stake_basis==='board'&&!s.no_stake&&num(s.units)&&s.units>0));
    const marketOnly=!offered&&!layerLeg(r)&&r.sport==='soccer'&&r.offer.platform==='underdog'&&(!r.offer.over.offered||!r.offer.under.offered);
    const eligible=!contractLife(r.offer.platform)&&!offered&&!formRead&&!r.extra&&!offFact(r)&&H.detailState==='ready'&&!unavailableReason(r)&&!C.started(r)&&r.offer[side].offered&&R.sharedEarly!==r.sport;   /* os-3: a line with no pick is never added */
    const de=r.dota_estimate&&!s.side?r.dota_estimate:null, chance=offered&&offered.side===side?offered.p:de?(num(de.chances?.[side])?de.chances[side]:null):C.printedChanceOf(r,side), cnote=de?null:C.chanceNote(r);   /* pb-2: the printed chance (excluding pushes on an excl_push record); Dota: the model estimate's offered-side chance */
    const duo=pairedForm(r), form=duo||(historyProjection(r)?r.point_estimate:null);
    const spare=spareOf(r);
    const pick=spare?(spare.side===side?plainGrade(r,spareNote(r,spare)):''):offered&&offered.side===side?gradeChip(r,true):s.reliability && s.chance_withheld?holdChip(s):s.rotation_split?'<span class="h-grade-text">No pick</span>':form?'<span class="h-grade-text">No grade</span>':C.oneSided(r)||offFact(r)?gradeChip(r):s.side&&side===s.side?gradeChip(r,true):s.side?`<span class="h-grade-text">${baseline?'Lean':'Grader side is'} ${sideWord(s.side)}</span>`:s.hold?holdChip(s):'';
    /* #24: Grader's side is not offered on this app (Over-only demon, PrizePicks one-way lines): no main Add button. The board row
       says "Side" there; the card says plainly which side the app offers, and adding that side is a secondary, labelled action. */
    const other=s.side==='over'?'under':'over', against=!offered&&!!s.side&&!C.oneSided(r)&&!r.extra&&(!r.offer[s.side]?.offered&&!!r.offer[other]?.offered||!!offFact(r));
    const otherOk=!contractLife(r.offer.platform)&&against&&!on&&H.detailState==='ready'&&!unavailableReason(r)&&!C.started(r)&&R.sharedEarly!==r.sport;
    // A research-only line may still identify its missing side and an exact offer on the other app.
    const contract=contractLife(r.offer.platform);
    const bareQuote=r.price_ladder_only && r.offer.platform==='prizepicks' && !offered && !formRead && !s.side &&
      !['l5','l10','l20','h2h','season'].some(k=>r.history?.[k]?.n>0);
    const contractNote=contract ? (priorAsk(r)?'Earlier ask. The price is at least five minutes old and is excluded from grading.':'For comparison only. This contract cannot be added to a slip.')
      : bareQuote && (r.offer.over?.offered===true && r.offer.under?.offered===false
        ? 'PrizePicks offers only the Over. The payout depends on the full entry.'
        : 'PrizePicks sets the payout for the full entry.');
    const viewOnly=!!contract||r.research_only&&!r.slip_ok&&r.manual_track!==true&&!layerLeg(r)&&!C.personal0u?.(r)&&!(against&&notOffered(r));
    const againstHtml=()=>notOffered(r)
      ?`<div class="h-dec-act h-dec-unoffered"><small class="h-dec-note">${offFact(r)?.kind==='model_side_not_offered'?`${esc(offFact(r).label)}. ${esc(r.offer.platform_label)} does not offer ${sideWord(nfSide(r))} ${esc(line)}, the side Grader's model favours: no pick on this line.`:`Not offered: ${esc(r.offer.platform_label)} does not offer ${sideWord(s.side)} ${esc(line)}, Grader's side.`}${offeredAlt(r)?` ${esc(altText({side:nfSide(r),r:offeredAlt(r)}))} is the same line with ${sideWord(nfSide(r))} offered.`:''}</small>${altBtn(r,'h-dec-add h-dec-alt-add')}</div>`
      :`<div class="h-dec-act h-dec-unoffered"><small class="h-dec-note">${esc(r.offer.platform_label)} offers only ${sideWord(other)} ${esc(line)} on this line. Grader's side, ${sideWord(s.side)}, is not offered here.</small>${on?`<button class="h-dec-add is-on" data-hub="detail-add">On slip ✓</button>`:`<button class="h-dec-alt" data-hub="detail-add-other" ${otherOk?'':'disabled'}>Add ${sideWord(other)} ${esc(line)} (against Grader's side)</button>`}</div>`;
    const opt=q=>`<option value="${esc(key(q))}"${key(q)===key(r)?' selected':''}>${esc(q.offer.platform_label)} ${esc(q.offer.line)}${kindOf(q)?' · '+esc(kindOf(q)):q.market.line_type!=='standard'?' · '+esc(C.lineLabel(q)):''}</option>`;
    const size=SZ.on()&&SZ.read(r)?.side===side?SZ.of(r):null, sizeKind=window.scoutCardUI?.stakeLabel?.(s,s.units);
    const sizeLabel=sizeKind==='Guide'?'Grade guide':sizeKind==='Board'?'Board stake':'Stake';
    const sizeTitle=sizeLabel==='Stake'?"Grader's stake on this line":sizeLabel+'. The sport model assigned 0U.';
    /* a whole-number line whose two chances add up to 100%: the push is left out of both, and the head says so */
    const counted=num(chance)&&!cnote&&!offered&&Number.isInteger(Number(line))&&num(s.p_over)&&num(s.p_under)&&Math.abs(s.p_over+s.p_under-1)<1e-6?`<small class="h-dec-size">Counts decided results only. Exactly ${esc(line)} is a push.</small>`:'';
    return SZ.words(`<label class="h-dec-line"><span>Line</span><select id="hub-card-line" aria-label="Line and book">${quotes.map(opt).join('')}</select></label>
      <div class="h-segment h-side-toggle" role="group" aria-label="Side">${['over','under'].map(sd=>`<button data-hub="history-side" data-id="${sd}" aria-pressed="${side===sd}" ${(offered||r.price_ladder_only)&&!r.offer[sd]?.offered?'disabled aria-label="'+sideWord(sd)+' unavailable"':''}>${sideWord(sd)}${pay&&sd===side?`<small class="u-pays" style="display:block;grid-column:1/-1;order:1">${esc(pay)}</small>`:''}</button>`).join('')}</div>
      <div class="h-dec-chance"${baseline?' data-tennis-base="1"':''}><b title="${s.ap==='payout'?'Payout estimate':baseline?'Tennis baseline':cnote?esc(cnote):'Grader chance (model estimate)'} · ${sideWord(side)} ${esc(line)}"${cnote?' data-basis="excl_push"':''}>${chance==null?'—':pct(chance)}</b>${pick?`<span class="h-dec-pick">${pick}</span>`:''}${SZ.on()?(size==null?'':`<span class="h-dec-stake" title="${s.units>0?"Grader's stake on this line":'Standard size for this grade'}">Stake ${esc(String(size))}U</span>`):offered&&side===offered.side||estimateBand(r)&&s.side===side&&!C.oneSided(r)&&!offFact(r)?'<span class="h-dec-stake">Stake 0U</span>':num(s.units)&&s.side===side&&!notOffered(r)&&!C.oneSided(r)&&(!r.extra||!!r.extra.graded)?`<span class="h-dec-stake" title="${sizeTitle}">${sizeLabel} ${esc(String(s.units))}U</span>`:''}${s.side===side?belowChip(r):''}</div>
      <div class="h-dec-proj"><b>${offered?.kind==='binary'?pct(offered.p):num(s.projection)?esc(s.projection.toFixed(1)):num(de?.projection)?esc(de.projection.toFixed(1)):form?esc(form.projection.toFixed(duo || Math.abs(form.projection)<10 ? 2 : 1)):'—'}</b><span>${offered?.kind==='binary'?(r.market.stat_label==='Triple-Double'?'Triple-double':'Double-double'):s.ap==='payout'?'Payout ref.':duo?(r.sport==='nfl'&&s.ap==='usual'?'History only':'Form total'):form?.previous_clubs_only?'Prior team':form||formRead&&s.ap==='history'?'Form proj.':'Proj.'}</span></div>${P('prefs')&&s.side===side&&parOf(r)&&!notOffered(r)?`<small class="h-dec-size">Break-even ${esc(beOdds(parOf(r)))}${sizeText(parOf(r))?` · ${esc(sizingLabel())}: ${esc(sizeText(parOf(r)))}`:''}</small>`:''}${counted}
      ${offered||formRead||viewOnly?`<div class="h-dec-act h-dec-view"><small>${contractNote|| (offered?esc(offeredNote(offered,r))+' No slip allocation.':formRead?esc(fullStop(s.validation.detail))+(r.price_ladder_only?' Entry payout varies.':'')+' No slip allocation.':baseline?'This rate applies across tennis. It does not use this player’s results. Research only.':r.price_ladder_only?'Compare the results here. PrizePicks prices the full entry.':!s.side&&s.hold?.code==='no_side'&&s.hold.reason?esc(fullStop(s.hold.reason)):s.ap?r.extra?`Slips are PrizePicks or Underdog entries; open ${esc(r.offer.platform_label)} to play this line.`:'This line cannot be tracked on a slip yet.':estimateBand(r)&&s.side===side?'View only. This model estimate grades the chance of hitting. No stake or Auto-build.':duo?'Two separate histories. No pick or stake.':(r.format_note||r.forecast_pending||s.reliability||(s.chance_withheld&&(r.sport==='soccer'||r.sport==='tennis')))?esc(s.hold?.reason||'Research only'):r.price_pending?esc(s.hold?.reason||'No grade for this line.'):de||r.sport==='dota'||r.view_only||R.me.features?.new_sports?.[r.sport]?'View only.':form?.previous_clubs_only?'Previous teams only. No pick or stake.':form?'Recent form only. No pick or stake.':s.projection!=null?'Model estimate · pick tracking is not connected for this sport yet.':'View only. Player history is available without a forecast.')}</small></div>`:against?againstHtml():offFact(r)?`<div class="h-dec-act h-dec-view"><small>${esc(offFact(r).label||offFact(r).text)}. No pick on this line.</small></div>`:C.oneSided(r)&&!r.extra?`<div class="h-dec-act h-dec-view"><small>${esc(C.oneSidedNote(r))}</small></div>`:r.extra?`<div class="h-dec-act h-dec-view"><small>View only. Slips are PrizePicks or Underdog entries; open ${esc(r.offer.platform_label)} to play this line.</small></div>`:bookOnly(r)?`<div class="h-dec-act h-dec-view"><small>Slips cover PrizePicks and Underdog.</small></div>`:`<div class="h-dec-act">${marketOnly?'<small>One side offered. Unavailable for slips.</small>':`<button class="h-dec-add${on?' is-on':''}" data-hub="detail-add" ${!on&&C.personal0u?.(r)?'data-own-0u ':''}${on||eligible?'':'disabled'}>${on?'On slip ✓':`Add ${sideWord(side)} ${esc(line)}${C.personal0u?.(r)&&!SZ.on()?' at 0U':''}`}</button>`}${BM()&&bmHas('around')&&eligible&&s.side&&r.offer[s.side].offered&&C.PLATFORMS[r.offer.platform]&&C.buildable(r)?`<button class="bm-around" data-hub="build-around" data-id="${esc(key(r))}" title="Every slip holds ${esc(bmLeg(r))}, Grader’s side">Build around this</button>`:''}${R.me.features?.book_links&&(['cs2','lol','nba','nfl'].includes(r.sport)||r.offer.has_entry_link===true)&&r.offer.platform==='underdog'&&!(layerLeg(r)&&r.inventory_only)&&!C.personal0u?.(r)?`<button data-hub="open-line" ${eligible?'':'disabled'}>Open in Underdog</button>`:''}</div>`}
      ${spare&&spare.side===side?`<small class="h-dec-note">${esc(spareNote(r,spare))}</small>`:''}
      ${!viewOnly&&!r.extra&&C.personal0u?.(r)?(SZ.on()?'<small class="h-dec-note">For your own slip only.</small>':'<small class="h-dec-note">For your own slip only. Stake 0U.</small>'):''}
      ${allocation&&s.side===side&&s.stake_reason&&!s.hold&&!notOffered(r)?`<small class="h-dec-note h-allocation">${esc(zeroWords(r,s.stake_reason))}</small>`:''}
      ${rotationHtml(r)}
      ${!r.offer[side].offered&&!against&&!r.extra?.reference_only?'<small class="h-dec-note">This side is not offered on the selected platform.</small>':''}`);
  }
  /* ---- "Why Grader leans Over / Under" (owner 2026-11-06: "people have no idea why they should take the props"). Plain facts at the
     top of the card, each with its number and its sample, sorted honestly:
       - Grader's own number (projection and chance; LoL's model factors; CS2 map chances only when the saved forecast used them),
         its edge coloured by the chance on this side (under 50% is never green);
       - "Other numbers that point to <side>": past results and prices that agree with the side (not part of the grade);
       - "What could go wrong": facts against the side, the player's own definite injury status first;
       - "Also good to know": even records, the format, other lines (no colour, never under "Why").
     Dots only where a grade exists (filled = used in the grade, hollow = not used). NBA / NFL letters are held: no dots there.
     Hedge statuses (day-to-day, questionable) are never shown. Every figure is read from what the card already loaded (the board
     record and its research doc): nothing is fetched, modelled or graded here. ---- */
  const f1 = v => String(Math.round(v*10)/10);
  /* audit-cards-1231: no "why" is claimed for a side that is the less likely one, or that has only an app's payout behind it */
  const leanTitle = (lean,p,ap) => !!lean&&ap!=='payout'&&!(num(p)&&p<.5);
  const fullStop = t => {t=String(t??'').trim();return !t||/[.!?…]$/.test(t)?t:t+'.';};
  /* dota-cards-1203: a past result / average on an Underdog fantasy-point card always has 2 decimals (totals move in 0.02 steps, so
     "70.5" could read as a push at line 70.5); every other card keeps f1 */
  const resF = doc => dotaFP(doc?.player_data)?dotaFP2:lowCount(doc?.record)?v=>String(Math.round(v*100)/100):f1;
  /* a count at 0.5 is mostly 0 and 1, in any sport: one decimal would print 0.05 as 0.1 */
  const lowCount = r => Number(r?.offer?.line)===.5;
  const ctxRows = doc => (doc?.context?.rows||[]).filter(f=>f&&f.label&&f.value!=null&&f.value!=='');
  const ctxRow = (doc,label) => ctxRows(doc).find(f=>f.label===label);
  const ctxVal = (doc,label) => ctxRow(doc,label)?.value;
  const DEFINITE = {out:'is listed out',injured_reserve:'is on injured reserve',suspended:'is suspended'};
  /* a factor as plain words: 0.88 -> "12% fewer", 1.05 -> "5% more" */
  const moreFewer = v => {const d=Math.round((v-1)*100);return d===0?'as many':`${Math.abs(d)}% ${d>0?'more':'fewer'}`;};
  /* market sources in plain words ("margin removed" is jargon) */
  const plainSource = t => String(t||'').replace(/,?\s*margin removed/i,', with the bookmaker’s cut taken out').replace(/^(\d+) market sources? at this line$/i,(m,n)=>`${n} market ${n==='1'?'price':'prices'}`);
  /* NBA / NFL averages rows ("Minutes, L3", "Targets, Season 2026") -> {L3, L5, L10, Season} of the first measure that has them */
  function usageOf(doc,sport,stat) {
    const rows=ctxRows(doc).filter(f=>f.group==='Averages'&&num(Number(f.value)));
    const want=sport==='nba'?(/three|3pt|fg3/i.test(stat)?['3-point attempts','Minutes']:['Minutes','Field-goal attempts']):/rec|tgt|target/i.test(stat)?['Snaps','Snap share','Targets']:/rush|carr/i.test(stat)?['Snaps','Snap share','Carries']:/pass|cmp|comp|att/i.test(stat)?['Snaps','Pass attempts']:['Snaps','Snap share','Targets','Carries'];
    for(const name of want){
      const got={};rows.forEach(f=>{const m=/^(.*), (L3|L5|L10|Season.*)$/.exec(f.label);if(m&&m[1]===name)got[m[2].startsWith('Season')?'Season':m[2]]=Number(f.value);});
      if(num(got.L3)&&num(got.L10))return {name,...got};
    }
    return null;
  }
  /* one LoL model factor (lol/center/forecast.py _drivers) in plain words, with the way it pushes this side; null = leave it out */
  function lolDriver(d,r,side) {
    const t=String(d), stat=esc(r.market.stat_label.toLowerCase()), opp=esc(r.player.opponent||'The opponent'), team=esc(r.player.team||'The team');
    const push=v=>Math.abs(v-1)<0.005?0:(v>1)===(side==='over')?1:-1;
    let m;
    if((m=/^player (share of team output|per-game rate) ([\d.]+) \((\d+) earlier games\)/.exec(t)))
      return {html:`Base rate: <b>${f1(+m[2])}</b> ${stat} a game${m[1].startsWith('share')?' at an average team’s pace':''} <small>(${esc(m[3])} earlier games)</small>`,dir:0};
    if((m=/^team pace factor ([\d.]+)/.exec(t)))return {html:`${team} ${r.market.stat==='deaths'?'give up':'get'} <b>${moreFewer(+m[1])}</b> kills a game than an average team`,dir:push(+m[1])};
    if((m=/^opponent factor ([\d.]+)/.exec(t)))return {html:`${opp} ${r.market.stat==='deaths'?'get':'give up'} <b>${moreFewer(+m[1])}</b> kills a game than an average team`,dir:push(+m[1])};
    if((m=/^match-strength factor ([\d.]+) \(win chance (\d+)%\)/.exec(t)))
      return Math.abs(+m[1]-1)<0.005?null:{html:`${team}’s <b>${esc(m[2])}%</b> win chance moves the player’s number <b>${moreFewer(+m[1]).replace('more','up').replace('fewer','down')}</b>`,dir:push(+m[1])};
    if(/^player's per-game average shrunk/.test(t))return {html:`Per-game average, pulled toward the role’s average <small>(${esc((/\((\d+) earlier games\)/.exec(t)||[])[1]||'')} earlier games)</small>`,dir:0};
    if(/^whole-match simulation/.test(t))return {html:'Grader simulates the whole match: both teams’ kill pace, game length and the win chance',dir:0};
    return null;
  }
  function whyFacts(r) {
    /* os-3: a line with no pick (offer_fact not actionable) has no lean: its numbers are told for the model's own side */
    const nf=offFact(r), doc=H.detailDoc, s=r.scout, line=Number(r.offer.line), lean=nf?null:s.side||null, side=lean||nf?.model_side||H.histSide, Side=sideWord(side);
    const graded=!!s.grade&&!s.hold&&!nf&&!s.ap;     /* a model letter: only then does a fact say whether it is used in it. ap-1 (s.ap): made from prices, own results or a held chance, so fixed marks would be untrue; the card's sentence above says what it was made from */
    const out={scout:[],for:[],risk:[],also:[],lvu:[]};
    const fact=(html,used,dir)=>({html,used:!!used&&graded,dir});
    const add=(html,dir=0,first=false)=>{const l=dir>0?out.for:dir<0?out.risk:out.also;l[first?'unshift':'push'](fact(html,false,dir));};
    const toward=v=>side==='over'?v>line:v<line, away=v=>side==='over'?v<line:v>line;
    const recDir=(k,n)=>k*2>n?1:k*2<n?-1:0;
    const stat=esc(statOf(r));
    /* 1. Grader's own number: the projection against the line and the chance on this side. The colour follows the chance */
    const chance=C.printedChanceOf(r,side), cdir=num(chance)&&Math.abs(chance-.5)>1e-9?(chance>.5?1:-1):null, xp=C.chanceNote(r)?', excluding pushes':'';   /* pb-2: the printed basis */
    if(s.ap==='payout'){if(num(chance))out.scout.push(fact(`Payout estimate <b>${pct(chance)}</b> ${Side} ${esc(r.offer.line)}`,true,cdir??0));}   /* a number read off the payout is no projection */
    else if(num(s.projection)&&Number.isFinite(line)){
      const gap=s.projection-line;
      const gapDir=toward(s.projection)?1:away(s.projection)?-1:0;
      /* hockey and college basketball: the total and the chance are two models, and a total on the other side only takes the letter away.
         NBA: the side itself needs the projection (workspace_sports lean_of), so it stays one fact, used in the grade. */
      const apart=!!(s.workload_games||s.rotation&&r.sport!=='nba');
      out.scout.push(fact(`Grader projects <b>${f1(s.projection)}</b> ${stat}, ${Math.abs(gap)<0.05?'right on':`<b>${f1(Math.abs(gap))}</b> ${gap>0?'above':'below'}`} the ${esc(r.offer.line)} line${num(chance)&&!apart?` · <b>${pct(chance)}</b> chance ${Side}${xp}`:''}${apart&&graded?' <small>(no letter when this points the other way)</small>':''}`,!apart,apart?gapDir:cdir??gapDir));
      if(apart)out.scout[out.scout.length-1].gate=true;
      if(apart&&num(chance))out.scout.push(fact(`<b>${pct(chance)}</b> chance ${Side} ${esc(r.offer.line)}${xp}`,true,cdir??0));
    } else if(num(chance)) out.scout.push(fact(`Grader gives <b>${pct(chance)}</b> chance ${Side} ${esc(r.offer.line)}${xp}`,true,cdir??0));
    /* 2. results at THIS line: L10 first, L5 / L20 / season beside it (the card's own tiles) */
    const all=(doc?.history?.series||[]).filter(g=>num(g.value));
    const w={5:windowTally(r,all,5),10:windowTally(r,all,10),20:windowTally(r,all,20)}, se=C.tallies(r).season;
    const main=w[10]?.n?w[10]:w[5]?.n?w[5]:w[20]?.n?w[20]:null;
    if(main){
      const last=r.history_part?'':'the last ';   /* truth-1231: a list that can miss games is never called his last ones */
      const k=countOf(main,side), frac=t=>decidedOf(t)?`${countOf(t,side)}/${decidedOf(t)}`:'—', rest=[[5,w[5]],[20,w[20]]].filter(([n,t])=>t?.n&&t!==main&&t.n!==main.n).map(([n,t])=>`L${n} ${frac(t)}`);
      if(se?.n)rest.push(`season ${frac(se)}`);
      if(main.push)rest.unshift(`last ${main.n}, ${pushNote(main)}`);
      add(`Went ${Side} in <b>${k}</b> of ${last}<b>${decidedOf(main)}</b>${main.push?' decided results':''} at ${esc(r.offer.line)}${rest.length?` <small>(${rest.join(' · ')})</small>`:''}`,recDir(k,decidedOf(main)));
      const l5=w[5];
      if(l5?.n>=5&&main!==l5&&k*2>decidedOf(main)&&countOf(l5,side)*2<decidedOf(l5))add(`Recent form turned: ${Side} in only <b>${countOf(l5,side)}</b> of ${last}<b>${decidedOf(l5)}</b>${l5.push?` decided <small>(last 5, ${pushNote(l5)})</small>`:''}`,-1);
      if(main.n<5)add(`Small sample: only <b>${main.n}</b> past ${main.n===1?'result':'results'} on file for this market`,-1);
    }
    /* 3. average and median of the last 10 (or fewer) results, on the line's own maps / period */
    const ten=all.slice(0,10);
    if(ten.length>=3&&Number.isFinite(line)){
      const avg=ten.reduce((a,g)=>a+g.value,0)/ten.length, srt=ten.map(g=>g.value).sort((a,b)=>a-b), m=Math.floor(srt.length/2), med=srt.length%2?srt[m]:(srt[m-1]+srt[m])/2;
      const F=resF(doc), text=`Averaged <b>${F(avg)}</b>, median <b>${F(med)}</b> over the last ${ten.length} · line ${esc(r.offer.line)}`;
      if(toward(avg)&&toward(med))add(text,1);
      else if(away(avg)&&away(med))add(text,-1);
      else add(`${text} <small>(the two do not agree on a side)</small>`,0);
    } else if(r.sport==='cs2'&&!all.length&&!hltvOnly(r)&&num(r.history?.avg)&&Number.isFinite(line)){
      /* CS2's saved recent average is on the line's own maps; LoL's board fallback is a per-game rate, never set against a series line */
      const a=r.history.avg;
      add(`Recent average <b>${esc(a)}</b> on ${esc(r.market.period_label)} · line ${esc(r.offer.line)}`,toward(a)?1:away(a)?-1:0);
    }
    /* a Q1 / first-half line with no results at its own period: his full-game log as context, never counted against the line */
    const fg=(doc?.history?.full_game||[]).filter(g=>num(g.value));
    if(!all.length&&fg.length>=3)add(`Full game: averaged <b>${resF(doc)(fg.reduce((a,g)=>a+g.value,0)/fg.length)}</b> ${stat} over the last ${fg.length} games <small>(this line counts ${esc(r.market.period_label)} only)</small>`,0);
    /* 4. this opponent */
    const hh=doc?.h2h;
    if(hh?.opponent&&hh.n){
      const k=countOf(hh,side), d=decidedOf(hh);
      if(!d)add(`Vs ${esc(hh.opponent)}: ${hh.n===1?'1 past meeting, landed':`${hh.n} past meetings, all landed`} on the line`,0);
      else add(`Vs ${esc(hh.opponent)}: ${Side} in <b>${k}</b> of <b>${d}</b> ${hh.push?'decided ':'past '}${d===1?'meeting':'meetings'}${hh.push?` <small>(${hh.n} ${hh.n===1?'meeting':'meetings'}, ${pushNote(hh)})</small>`:''}${num(hh.avg)?`, average <b>${resF(doc)(hh.avg)}</b>`:''}`,d>=2?recDir(k,d):0);
    }
    /* 5. the matchup, per sport, from the doc's own blocks */
    if(r.sport==='cs2'){
      const mc=doc?.map_chances, used=!!mc?.grade_use?.used;
      if(mc&&(mc.maps||[]).length){
        const top=mc.maps.filter(x=>num(Number(x.pct))).slice(0,3), per=new Map();
        all.forEach(g=>(g.maps||[]).forEach((name,i)=>{if(!name||!g.values||!num(g.values[i]))return;const e=per.get(name)||{n:0,t:0};e.n++;e.t+=g.values[i];per.set(name,e);}));
        const norm=n=>String(n).toLowerCase().replace(/^de_/,'').replace(/\s+/g,'');
        const mine=x=>[...per].find(([n])=>norm(n)===norm(x.name))?.[1];
        const his=top.filter(x=>mine(x)?.n).map(x=>{const e=mine(x);return `${esc(x.name)} <b>${f1(e.t/e.n)}</b> <small>(${e.n} ${e.n===1?'map':'maps'})</small>`;});
        const html=`Likely maps: ${top.map(x=>`${esc(x.name)} <b>${esc(x.pct)}%</b>`).join(' · ')}${his.length?`. Average ${stat.toLowerCase()} a map there: ${his.join(' · ')}`:''}`;
        if(used)out.scout.push(fact(html,true,0));else add(html,0);
      }
      PX().cs2Facts(r,doc).forEach(x=>add(x.html,0));     /* vs similar-ranked opponents: context, weight 0 */
      const bo=r.event.best_of, days=ctxRows(doc).find(f=>f.key==='days_since_last_map')?.value;
      if(num(Number(bo))&&Number(bo)>0)add(`Best of <b>${esc(bo)}</b> · ${esc(r.market.period_label)} count for this line`,0);
      if(num(Number(days))&&Number(days)>=15)add(`Last official map <b>${esc(days)} days</b> ago`,-1);
    } else if(r.sport==='lol'){
      (doc?.context?.drivers||[]).filter(Boolean).map(d=>lolDriver(d,r,side)).filter(Boolean).slice(0,3).forEach(d=>out.scout.push(fact(d.html,true,d.dir)));
      const series=ctxVal(doc,'Series length'), counted=ctxVal(doc,'Maps counted');
      if(series)add(`${esc(series)}${counted?` · ${esc(String(counted).replace(/ added$/,''))} count for this line`:''}`,0);
      const per=ctxVal(doc,'Recent per game'), rg=ctxVal(doc,'Recent games');
      if(num(Number(per)))add(`Recent form: <b>${f1(Number(per))}</b> ${stat.toLowerCase()} a game${num(Number(rg))?` over the last ${esc(rg)} games`:''}`,0);
      const ts=ctxVal(doc,'Team win chance, Grader'), tm=ctxVal(doc,'Team win chance, market');
      if(tm&&parseFloat(tm)<50&&ts&&parseFloat(ts)>=50)add(`Betting markets make ${esc(r.player.team||'the team')} the underdog: <b>${esc(tm)}</b> to win (Grader <b>${esc(ts)}</b>)`,-1);
      else if(ts||tm)add(`${esc(r.player.team||'The team')}’s win chance: ${ts?`Grader <b>${esc(ts)}</b>`:''}${ts&&tm?' · ':''}${tm?`betting markets <b>${esc(tm)}</b>`:''}`,0);
    } else {
      /* the player's own status first, when it is definite (out / injured reserve / suspended); hedge statuses never show */
      const inj=String(ctxVal(doc,'Injury report')||''), [st,...det]=inj.split(' · '), say=DEFINITE[String(st).trim().toLowerCase()];
      if(say)add(`${esc(r.player.name)} ${say} on the injury report${det.length?` <small>(${esc(det.join(' · '))})</small>`:''}`,-1,true);
      const u=usageOf(doc,r.sport,r.market.stat);
      if(u){
        const nums=`<b>${f1(u.L3)}</b> last 3 · <b>${f1(u.L10)}</b> last 10${num(u.Season)?` · <b>${f1(u.Season)}</b> season`:''}`, drop=u.L3<u.L10*0.9, rise=u.L3>u.L10*1.1;
        if(drop||rise)add(`${esc(u.name)} ${drop?'down':'up'}: ${nums}`,(rise===(side==='over'))?1:-1);
        else add(`${esc(u.name)}: ${nums}`,0);
      }
      /* teammates out: the definite outs over the whole saved report (the server counts them); never day-to-day or questionable */
      const to=ctxRow(doc,'Teammates out');
      if(to&&Array.isArray(to.names)&&to.names.length){
        const n=Number(to.value)||to.names.length, shown=to.names.slice(0,4);
        add(`Teammates out: ${shown.map(esc).join(', ')}${n>shown.length?` and ${n-shown.length} more`:''}`,0);
      } else if(!to){
        /* a doc saved before the server counted them: only the rows it lists, worded as a partial list (no count) */
        const rows=ctxRows(doc), i=rows.findIndex(f=>f.label==='Teammates on the injury report');
        const outs=i<0?[]:rows.slice(i+1,i+7).filter(f=>f.group==='Matchup'&&/^(out|injured_reserve|suspended)$/i.test(String(f.value))).map(f=>f.label);
        if(outs.length)add(`Teammates listed out include ${outs.slice(0,4).map(esc).join(', ')}`,0);
      }
      if(ctxVal(doc,'Back-to-back')==='Yes')add('Second game of a back-to-back',-1);
      const venue=ctxVal(doc,'Venue');
      if(venue&&r.player.opponent)add(`${venue==='home'?'Home':'Away'} game vs ${esc(r.player.opponent)}`,0);
      /* the factor engine's rows are context (weight 0): said so in the words, never listed as Grader's reasons */
      const eng=ctxRows(doc).filter(f=>f.group&&(f.group.startsWith('Matchup numbers')||f.group==='Model inputs')).slice(0,2);
      if(eng.length)add(`Matchup numbers Grader’s forecast does not use: ${eng.map(f=>`${esc(f.label)} <b>${esc(factText(f.value))}</b>`).join(' · ')}`,0);
    }
    /* 6. the line itself: moves since it opened, then where other books and the market sit */
    const from=r.offer.moved_from;
    const opened=(doc?.history?.line_history?.apps||[]).find(a=>a.platform===r.offer.platform)?.points?.find(p=>p.kind==='open'&&num(p.line))?.line;
    const was=from!=null?Number(from):num(opened)&&opened!==line?opened:null;
    if(was!=null&&Number.isFinite(line)&&was!==line){
      const against=side==='over'?line>was:line<was;
      add(`Line moved ${line>was?'up':'down'} from <b>${esc(was)}</b> to <b>${esc(r.offer.line)}</b> on ${esc(r.offer.platform_label)} <small>(${against?'harder':'easier'} for the ${Side})</small>`,against?-1:1);
    }
    const others=visibleSiblings(r).filter(x=>x.offer.platform!==r.offer.platform||x.offer.line!==r.offer.line).slice(0,4);
    if(others.length)add(`Other lines: ${others.map(x=>`${esc(x.offer.platform_label)}${kindOf(x)?' '+esc(kindOf(x)):''} <b>${esc(x.offer.line)}</b>`).join(' · ')}`,0);
    const priceFact=(p,src)=>{const even=Math.abs(p-.5)<.02;   /* within 2 points of even: the prices take no side */
      add(`${even?'Betting prices are close to even':p<.5?'Betting prices lean the other way':'Betting prices agree'}: <b>${pct(p)}</b> ${Side} <small>(${src})</small>`,even?0:p<.5?-1:1);};
    const mk=doc?.market;
    if(mk?.available&&num(mk.p_over)&&num(mk.p_under))priceFact(side==='over'?mk.p_over:mk.p_under,esc(plainSource(mk.source||'betting market')));
    else {
      /* one sportsbook at this exact line: a no-cut price first; a prediction market's midpoint says it is a midpoint */
      const same=(doc?.market_books?.same||[]).filter(x=>num(x.chance)), b=same.find(x=>x.kind==='devig')||same.find(x=>x.kind==='mid');
      if(b&&Number(b.line)===line)priceFact(side==='over'?b.chance:1-b.chance,`${esc(b.platform_label)}${b.kind==='devig'?', with the bookmaker’s cut taken out':', midpoint price'}`);
    }
    /* 7. lu-1 line vs usual: weight 0, neutral, on its OWN line above "Also good to know" (outside that list's cap, so it never
       pushes the fourth fact out); each reason names its source and date, as "Behind the grade" does */
    /* item 6 (owner 2026-11-29): the line says it is context ("Context only—not used in your grade") in place of the generic
       "Not used in the grade" marker; item 5: it is the usual-line comparison only, dated as of the latest prior game */
    const lv=PX().lvu?.(r,doc);
    if(lv)out.lvu.push(Object.assign(fact(`${esc(lv.headline)}${lv.asOf?` <small class="h-why-lvu-asof">as of ${esc(lv.asOf)}</small>`:''}${lv.reasons.length?` <small>${lv.reasons.map(x=>`${esc(x.text)}${x.source||x.as_of?` (${[x.source,x.as_of].filter(Boolean).map(esc).join(', ')})`:''}`).join(' · ')}</small>`:''} <small class="h-why-lvu-ctx">${esc(lv.label)}</small>`,false,0),{ctx:lv.label}));
    return {lean,side,graded,...out};
  }
  function keyStatsHtml(r) {
    const line=Number(r.offer.line), games=(H.detailDoc?.history?.series||[]).filter(g=>num(g.value)).slice(0,20);
    /* #31: the empty message only when there really is no log; the board's saved counts ("Went Under in 3 of the last 10") are one */
    if(Number.isFinite(line)&&!games.length&&H.detailState!=='loading'&&!hltvOnly(r)&&Object.values(C.tallies(r)||{}).some(t=>t&&t.n>0))return '';
    if(!games.length&&r.related_games&&H.detailDoc?.related_boxes)return '<p class="h-history-note">See Stats for the player’s final box scores.</p>';
    if(!Number.isFinite(line)||!games.length)return '<p class="h-history-note h-insight-empty">'+(H.detailState==='loading'?'Loading current-line insights…':dotaNoSeries(H.detailDoc)||(r.view_only||dotaNoData(r,H.detailDoc)?'This card lists no past '+unitWord(r,2)+' for this player.':'No comparable game log for this exact stat and period. Check the Stats tab for available context.'))+'</p>';
    const ten=games.slice(0,10), values=ten.map(g=>g.value), over=values.filter(x=>x>line).length, under=values.filter(x=>x<line).length, pushes=values.length-over-under;
    const avg=values.reduce((a,b)=>a+b,0)/values.length, sorted=[...values].sort((a,b)=>a-b), middle=Math.floor(values.length/2), median=values.length%2?sorted[middle]:(sorted[middle-1]+sorted[middle])/2;
    const last5=values.slice(0,5), previous5=values.slice(5,10), mean=xs=>xs.reduce((a,b)=>a+b,0)/xs.length;
    const tile=(label,value,sub)=>`<div><span>${label}</span><b>${value}</b><small>${sub}</small></div>`;
    const streakSide=values[0]>line?'Over':values[0]<line?'Under':'Push';let streak=0;
    for(const value of values){if((value>line?'Over':value<line?'Under':'Push')!==streakSide)break;streak++;}
    const F=resF(H.detailDoc), trend=previous5.length===5?`Last 5 average <b>${F(mean(last5))}</b> vs <b>${F(mean(previous5))}</b> in the previous 5.`:'';
    return `<div class="h-insight-stats" aria-label="Key stats at the current line">${tile('Over '+esc(line),values.length-pushes?over+'/'+(values.length-pushes):'—','Last '+values.length+' results'+(pushes?', '+(values.length-pushes)+' decided':''))}${tile('Under '+esc(line),values.length-pushes?under+'/'+(values.length-pushes):'—',pushes+' '+(pushes===1?'push':'pushes')+' kept separate')}${tile('Average / median',F(avg)+' / '+F(median),esc(r.history?.scope_label||r.market.period_label))}${tile('Recent range',F(sorted[0])+'–'+F(sorted[sorted.length-1]),'Observed results, not a forecast')}</div><details class="h-insight-more"><summary>More supporting stats</summary><p>${trend}</p><p>Average result was <b>${F(Math.abs(avg-line))}</b> ${avg>=line?'above':'below'} today’s line. Latest sequence: <b>${streak} ${streakSide}${streak>1?' results':' result'}</b> at this line.</p><small>${r.research_only&&r.history?.scope!==r.market.period?'Regulation-time history for this stat; check the app’s settlement period.':'Uses the same stat and period as this prop.'} Historical counts are not a predicted chance; a streak does not make the next result due.</small></details>`;
  }
  function whyHtml(r) {
    const f=whyFacts(r), {lean,side,graded}=f, Side=sideWord(side);
    if(!f.scout.length&&!f.for.length&&!f.risk.length&&!f.also.length&&!f.lvu.length)return `<section class="h-why"><span class="h-eyebrow">Key insights</span>${keyStatsHtml(r)}</section>`;
    const dot=x=>!graded||x.gate?'':x.used?'<i class="h-why-dot is-used" title="Used in the grade"></i><span class="u-sr">Used in the grade: </span>':x.ctx?`<i class="h-why-dot" title="${esc(x.ctx)}" aria-hidden="true"></i>`:'<i class="h-why-dot" title="Not used in the grade"></i><span class="u-sr">Not used in the grade: </span>';
    const li=x=>`<li class="${x.dir>0?'is-for':x.dir<0?'is-against':''}${graded&&!x.gate?'':' no-dot'}">${dot(x)}<span>${x.html}</span></li>`;
    const list=(cls,xs)=>`<ul class="h-why-list ${cls}">${xs.map(li).join('')}</ul>`;
    const title=leanTitle(lean,C.printedChanceOf(r,lean),r.scout.ap)&&(!researchSport(r)||r.scout.grade)?`Why Grader leans ${sideWord(lean)} ${esc(r.offer.line)}`:`The numbers for ${Side} ${esc(r.offer.line)}`;
    /* no pick: the side on screen is only the button, so its results are neither support nor risk */
    const open=!lean&&!offFact(r), plain=open?[...f.for,...f.risk].map(x=>({...x,dir:0})):[];
    if(open){f.for=[];f.risk=[];}
    return `<section class="h-why" aria-labelledby="hub-why-title"><span class="h-eyebrow">Key insights</span><div class="h-sec-head"><h4 id="hub-why-title">${title}</h4></div>
      ${f.scout.length?list('h-why-scout',f.scout.slice(0,4)):''}${keyStatsHtml(r)}
      ${plain.length?`<h5 class="h-why-sub">At this line</h5>${list('h-why-also',plain.slice(0,9))}`:''}
      ${f.for.length?`<h5 class="h-why-sub h-why-for-head">${f.scout.length?'Other numbers that point':'What points'} to ${Side}</h5>${list('h-why-for',f.for.slice(0,5))}`:''}
      ${f.risk.length?`<h5 class="h-why-risk-head">What could go wrong</h5>${list('h-why-risk',f.risk.slice(0,4))}`:''}
      ${f.also.length||f.lvu.length?`<h5 class="h-why-sub">Also good to know</h5>${f.lvu.length?list('h-why-lvu',f.lvu):''}${f.also.length?list('h-why-also',f.also.slice(0,4)):''}`:''}
      ${H.detailState==='loading'?'<p class="h-history-note">Loading the rest of this player’s research…</p>':''}
      ${graded?'<p class="h-why-key"><span><i class="h-why-dot is-used"></i>Used in the grade</span><span><i class="h-why-dot"></i>Not used in the grade</span></p>':''}</section>`;
  }
  /* dota-cards-1203 (SCOUT_DOTA_CARD_DATA, server default on): the player's DLTV data on a Dota card, drawn only from doc.player_data
     (no key = the card as before). Recent games (newest 10, then Show all), the L5/L10/L20 averages on the hit tiles, kill share and
     assist participation, past lane results and the team's early game. An Underdog fantasy-point line (scope.stat 'fantasy_points',
     the owner-confirmed Underdog scoring computed by the server) also lists each game's last hits and fantasy points; a PrizePicks
     fantasy-point line has no games, tallies or shares (its history is the server's own sentence). The team block comes only when
     its newest game is recent. A block that is not 'ok' is not drawn and no status word is ever shown. Past results only: nothing
     here is a forecast, a grade or a stake. */
  const DOTA_LANE={safe:'Safe lane',mid:'Mid lane',off:'Off lane'}, DOTA_EARLY_DAYS=45;
  const dotaD1=v=>(Math.round(v*10)/10).toFixed(1);
  const dotaSigned=v=>num(v)?(Math.round(v)>0?'+':Math.round(v)<0?'−':'')+Math.abs(Math.round(v)).toLocaleString('en-US'):'—';
  const dotaDay=d=>{const t=Date.parse(String(d||'')+'T00:00:00Z');return Number.isFinite(t)?t:null;};
  const dotaDate=d=>{const t=dotaDay(d);if(t==null)return '—';const x=new Date(t);return x.toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC',...(x.getUTCFullYear()!==new Date().getUTCFullYear()?{year:'numeric'}:{})});};
  const dotaText=v=>v==null||v===''?'—':esc(v);
  const dotaFP=pd=>pd?.scope?.stat==='fantasy_points';
  const dotaFP2=v=>num(v)?v.toFixed(2):'—';
  /* a Dota card with per-game rows but no complete series for this line (e.g. no Map 1 + Map 2 pair, or a stat not recorded):
     one definite sentence, never "the counts above" (there are none) */
  function dotaNoSeries(doc) {
    const pd=doc?.player_data, sc=pd?.scope;
    if(!pd||!Array.isArray(pd.games)||!pd.games.length||(doc?.history?.series||[]).length||!sc?.stat_supported||!Array.isArray(sc.maps)||!sc.maps.length)return '';
    const r=doc.record;
    if(r?.sport==='dota'&&r.offer?.platform==='underdog'&&r.market?.stat==='MAPS 1-3 Fantasy Points'&&r.market.period==='Maps 1-3'
      &&dotaFP(pd)&&sc.maps.join(',')==='1,2,3')
      return `No series with complete fantasy stats for Maps 1-3${pd.window?.span?` in the last ${esc(pd.window.span)}`:''}.`;
    const span=pd.window?.span, what=sc.maps.length>1?`Maps ${sc.maps.join('-')} series with ${sc.maps.length===2?'both':'all'} maps and every stat recorded`:`Map ${sc.maps[0]} game with the stat recorded`;
    return `No ${esc(what)}${span?` in the last ${esc(span)}`:''}.`;
  }
  /* r6-1204: a Dota card whose doc carries player_data:null (card data on, no DLTV player data for this offer) and no series:
     definite text about this card only (no pointer to an empty Stats tab, no "counts above"). Key absent = flag off = old text. */
  const dotaNoData=(r,doc)=>r.sport==='dota'&&!!doc&&typeof doc==='object'&&'player_data' in doc&&doc.player_data==null&&!(doc.history?.series||[]).length;
  function dotaAvg(r,doc,n) {
    const pd=r.sport==='dota'?doc?.player_data:null, a=pd?.averages?.['l'+n];
    return num(a)?`<small class="h-dota-avg">Average ${dotaFP(pd)?dotaFP2(a):dotaD1(a)}</small>`:'';
  }
  function dotaDataHtml(r,doc) {
    const pd=doc?.player_data;
    if(r.sport!=='dota'||!pd||typeof pd!=='object')return '';
    const out=[], games=Array.isArray(pd.games)?pd.games:[], total=num(pd.games_total)?pd.games_total:games.length;
    if(games.length){
      const shown=H.dotaAll?games:games.slice(0,10), unit=pd.scope?.unit, span=pd.window?.span, fp=dotaFP(pd);
      const kda=g=>[g.kills,g.deaths,g.assists].map(v=>num(v)?v:'—').join('/');
      /* the map number sits under the date (one column fewer, so an Underdog fantasy card's LH and FP fit at 390 px) */
      const rows=shown.map(g=>`<tr${g.counts_for_scope?' class="is-counted"':''}><td><span class="h-dota-date">${dotaDate(g.date)}</span>${num(g.map)?`<small class="h-dota-map">Map ${g.map}</small>`:''}</td><td>${dotaText(g.opponent)}</td><td>${dotaText(g.hero)}</td><td class="h-number">${kda(g)}</td>${fp?`<td class="h-number">${num(g.last_hits)?g.last_hits:'—'}</td><td class="h-number h-dota-fp">${dotaFP2(g.fp)}</td>`:''}<td class="h-dota-in">${g.counts_for_scope?'<span aria-hidden="true">✓</span><span class="u-sr">Counted</span>':'<span aria-hidden="true">—</span><span class="u-sr">Not counted</span>'}</td></tr>`).join('');
      out.push(`<section class="h-h2h h-dota-games" aria-labelledby="hub-dota-games"><div class="h-sec-head"><h4 id="hub-dota-games">Recent games</h4><small>${total.toLocaleString('en-US')} ${total===1?'game':'games'}${span?` · last ${esc(span)}`:''}</small></div>
        <div class="h-scroll-x"><table class="h-dota-table${fp?' is-fp':''}"><thead><tr><th>Date</th><th>Opponent</th><th>Hero</th><th>K/D/A</th>${fp?'<th><abbr title="Last hits">LH</abbr></th><th><abbr title="Fantasy points">FP</abbr></th>':''}<th><span aria-hidden="true">Line</span><span class="u-sr">Counts for this line</span></th></tr></thead><tbody>${rows}</tbody></table></div>
        ${games.length>10?`<button class="h-link h-dota-all" data-hub="dota-games" aria-expanded="${H.dotaAll?'true':'false'}">${H.dotaAll?'Show newest 10':total>games.length?`Show newest ${games.length.toLocaleString('en-US')} games`:`Show all ${games.length.toLocaleString('en-US')} games`}</button>`:''}
        <p class="h-history-note">Newest first${unit?`. ✓ = counted in this line’s ${esc(unit)}`:''}.${fp?' LH = last hits. FP = fantasy points: 3 per kill, 2 per assist, −1 per death, 0.02 per last hit.':''}${total>games.length?` The newest ${games.length} of ${total.toLocaleString('en-US')} games are listed.`:''}</p></section>`);
    }
    const sh=pd.shares;
    if(sh&&num(sh.maps)&&sh.maps>0&&(num(sh.kill_share)||num(sh.assist_share))){
      out.push(`<section class="h-h2h h-dota-shares"><div class="h-sec-head"><h4>Kill share and assist participation</h4></div><div class="h-mini-tiles">
        <div><b>${num(sh.kill_share)?pct(sh.kill_share):'—'}</b><span>Kill share · of the team’s kills</span></div>
        <div><b>${num(sh.assist_share)?pct(sh.assist_share):'—'}</b><span>Assist participation · assists per teammate kill</span></div></div>
        <p class="h-history-note">Totals over the newest ${sh.maps} ${sh.maps===1?'game':'games'} with a full scoreboard.</p></section>`);
    }
    const ln=pd.lanes, lanes=ln&&ln.status==='ok'&&Array.isArray(ln.games)?ln.games:[];
    if(lanes.length){
      const rows=lanes.map(g=>`<tr><td>${dotaDate(g.date)}</td><td>${esc(DOTA_LANE[g.lane]||'—')}</td><td>${(g.opponents||[]).filter(Boolean).map(esc).join(', ')||'—'}</td><td class="h-number">${dotaSigned(g.gold_diff10)}</td><td class="h-number">${num(g.lh_10)?g.lh_10:'—'}</td></tr>`).join('');
      out.push(`<section class="h-h2h h-dota-lanes"><div class="h-sec-head"><h4>Lane results</h4></div>
        <div class="h-scroll-x"><table class="h-dota-table"><thead><tr><th>Date</th><th>Lane</th><th>Against</th><th>Gold at 10:00</th><th>Last hits</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="h-history-note">Gold difference against the opposing lane at 10:00.${num(ln.avg_gold_diff10)&&num(ln.gold_diff10_n)?` Average <b>${dotaSigned(ln.avg_gold_diff10)}</b> over the newest ${ln.gold_diff10_n} ${ln.gold_diff10_n===1?'lane':'lanes'}.`:''}</p></section>`);
    }
    const e=pd.early, newest=dotaDay(e?.newest);
    if(e&&e.status==='ok'&&newest!=null&&Math.floor(Date.now()/864e5)-newest/864e5<=DOTA_EARLY_DAYS&&(num(e.gold_lead_10)||num(e.kills_10))){
      out.push(`<section class="h-h2h h-dota-early"><div class="h-sec-head"><h4>Team early game</h4></div><div class="h-mini-tiles">
        <div><b>${dotaSigned(e.gold_lead_10)}</b><span>Average gold lead at 10:00 · ${e.gold_lead_10_n} ${e.gold_lead_10_n===1?'game':'games'}</span></div>
        <div><b>${num(e.kills_10)?dotaD1(e.kills_10):'—'}${num(e.opponent_kills_10)?` <em>vs ${dotaD1(e.opponent_kills_10)}</em>`:''}</b><span>Average kills at 10:00 · ${e.kills_10_n} ${e.kills_10_n===1?'game':'games'}</span></div></div>
        <p class="h-history-note">The team’s newest ${e.maps} ${e.maps===1?'game':'games'} with 10:00 values, ${dotaDate(e.oldest)} to ${dotaDate(e.newest)}.</p></section>`);
    }
    return out.join('');
  }
  function workloadHtml(r,doc){
    const titles={wnba:'WNBA rotation',cbb:'College rotation',nhl:'Ice time',mlb:'Plate opportunities',cfb:'Offensive volume',valorant:'Round production',cod:'Production by mode'};
    if(!titles[r.sport]||!Array.isArray(doc?.history?.series))return '';
    const rows=doc.history.series.filter(g=>num(g.value)).slice(0,H.histN);
    if(!rows.length)return '';
    const units={min:['min',30],minutes:['min',r.sport==='nhl'?60:10],rounds:['rounds',12],shots_against:['shots faced',30],plate_appearances:['PA',4],batters_faced:['batters faced',18],pass_att:['passes',10],rush_att:['carries',10],game:['game',1]};
    const buckets=new Map();
    for(const g of rows)for(const z of g.splits||[g]){
      const name=z.position?'Map '+z.position+(z.mode?' / '+z.mode:''):statOf(r);
      const id=JSON.stringify([name,z.unit]);
      if(!buckets.has(id))buckets.set(id,{name,unit:z.unit,list:[]});
      if(num(z.value))buckets.get(id).list.push(z);
    }
    const fmt=(x,dp=1)=>x.toFixed(dp), avg=a=>a.reduce((s,v)=>s+v,0)/a.length;
    let held=null;                       /* the volume this block really shows; its title names nothing else */
    const parts=[...buckets.values()].filter(b=>b.list.length).map(({name,unit,list})=>{
      const values=list.map(z=>z.value), high=Math.max(1,...values);
      const bars=values.slice().reverse().map(v=>'<i style="height:'+Math.max(3,100*v/high)+'%" title="'+esc(v)+'"></i>').join('');
      let note='';
      if(units[unit]&&unit!=='game'&&list.every(z=>num(z.volume)&&z.volume>0)){
        const [label,n]=units[unit], volume=avg(list.map(z=>z.volume));
        held=unit;note=fmt(volume)+' '+label+' avg &middot; '+fmt(avg(values)*n/volume)+' per '+n+' '+label;
      }else note='Range '+Math.min(...values)+' &ndash; '+Math.max(...values);
      return '<div class="ns-rate"><div><strong>'+esc(name)+'</strong><small>'+note+'</small></div><div class="ns-bars" aria-hidden="true">'+bars+'</div><b>'+fmt(avg(values),lowCount(r)?2:1)+'<small>avg</small></b></div>';
    });
    const load=statOf(r).replace(/\b[A-Z][a-z]+/g,w=>w.toLowerCase()), part=r.market.period!=='full_game'&&r.market.period_label;
    const title=r.sport==='cod'&&rows.some(g=>(g.splits||[g]).some(z=>z.mode))?titles.cod
      :!held?part&&!rows[0].splits?esc(part+' '+load):'Recent results'
      :held==='shots_against'?'Shots faced':held==='batters_faced'?'Batters faced'
      :r.sport==='nhl'?esc(/^(ice time|minutes|time on ice)$/i.test(load)?'Ice time':'Ice time & '+load):titles[r.sport];
    return '<section class="ns-study"><h3>'+title+'</h3><small>'+esc(statOf(r))+' &middot; '+rows.length+' '+(rows[0].splits?'series':'games')+' &middot; latest at right</small>'+parts.join('')+'</section>';
  }
  function overviewHtml(r) {
    if (pairedForm(r)) return pairedBreakdown(r);
    const side=H.histSide, line=r.offer.line, doc=H.detailDoc, moves=C.movesOf?C.movesOf(doc):new Map();   /* SCOUT_LINE_MOVE_NOTES: a bumped past game says so under its row */
    const all=(doc?.history?.series||[]).filter(g=>num(g.value)), series=all.slice(0,H.histN);
    const sorted=series.map(g=>g.value).sort((a,b)=>a-b), mid=Math.floor(sorted.length/2);
    const median=sorted.length?(sorted.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2):null, fp2=dotaFP(doc?.player_data);
    const tile=(value,label,extra='',cls='')=>`<div class="h-tile${cls}"><b>${value}</b><span>${label}</span>${extra}</div>`;
    /* card-and-chips 2026-11-06: no result on file at any window (e.g. a Q1 line whose period has no saved results) = no row of
       three dashes; the Why section names the full-game log instead */
    const noTiles=[5,10,20].every(n=>!windowTally(r,all,n)&&!(n!==10&&C.hitsPending(r)));
    const hitTiles=noTiles?'':[5,10,20].map(n=>{
      const t=windowTally(r,all,n), pending=!t&&n!==10&&C.hitsPending(r);
      return tile(t?hitFrac(t,side):pending?'<i class="h-hit-wait" aria-hidden="true"></i>':'—',`L${n} · ${sideWord(side)} ${esc(line)}`,(t&&t.n<n?`<small>${t.n} ${unitWord(r,t.n)}${t.push?` · ${pushNote(t)}`:''}</small>`:t?.push?`<small>${pushNote(t)}</small>`:'')+dotaAvg(r,doc,n),H.histN===n?' is-window':'');
    }).join('');
    const hh=doc?.h2h, h2hTile=hh?.opponent&&hh.n?tile(hitFrac(hh,side),`H2H vs ${esc(hh.opponent)} · ${sideWord(side)}`,hh.push?`<small>${pushNote(hh)}</small>`:''):'';
    const se=COLS?C.tallies(r).season:null, seasonTile=se?.n?tile(hitFrac(se,side),`Season · ${sideWord(side)} ${esc(line)}`,se.push?`<small>${pushNote(se)}</small>`:''):'';
    /* L10 vs closing (SCOUT_CLOSING_LINES): only when the server sent past games with a closing line saved at lock */
    const cl=doc?.history?.closing, clCount=cl?.n?(side==='under'?cl.under:cl.over):null;
    /* r5 / lc-6: the games L10 vs closing left out, by reason (excluded_by): void / rescheduled, and closings whose offered sides
       are not the same as this line's (closing_lines.l10_vs_closing via workspace_linehist.sided) */
    const l10Sd=c=>((c.excluded_by||{}).unverified_sides||0)+((c.excluded_by||{}).other_side_category||0);
    const l10Left=c=>(c.excluded-l10Sd(c)>0?` · ${c.excluded-l10Sd(c)} void or rescheduled left out`:'')+(l10Sd(c)?` · ${l10Sd(c)} without the same offered sides left out`:'');
    const closingTile=cl?.n?tile(decidedOf(cl)?`${clCount}<em>/${decidedOf(cl)}</em>`:'—',`${cl.eligible?`L10 vs closing (${cl.n} eligible ${cl.n===1?'game':'games'})`:'L10 vs closing'} · ${sideWord(side)}`,`<small>${cl.n} ${cl.eligible?'eligible ':''}${cl.n===1?'game':'games'} with a closing line${cl.push?` · ${cl.push} ${cl.push===1?'push':'pushes'}`:''}${cl.eligible&&cl.excluded?l10Left(cl):''}</small>`,' is-closing'):'';
    const closingTable=cl?.n?`<details class="h-history-table h-closing-table"><summary>L10 vs closing lines${cl.eligible?` (${cl.n} eligible ${cl.n===1?'game':'games'})`:''}${cl.platform_label?` · ${esc(cl.platform_label)}`:''}</summary><div class="h-scroll-x"><table><thead><tr><th>Date</th><th>Opponent</th><th>Result</th><th>Closing line</th><th>At closing</th></tr></thead><tbody>${(cl.games||[]).map(g=>`<tr><td>${esc(dayTxt(g.date))}</td><td>${esc(g.opponent)}</td><td>${esc(g.value)}</td><td>${esc(g.closing)}</td><td class="h-at-${esc(String(g.at).toLowerCase())}">${esc(g.at)}</td></tr>${movedRow(g.move,5)}`).join('')}</tbody></table></div></details>`:'';
    const chart=H.detailState==='loading'?'<p class="h-detail-loading">Loading this player’s saved results…</p>'
      :H.detailState==='error'?''
      :series.length?`<div class="h-history-chart" data-hub-chart role="img" aria-label="${series.length} past results compared with ${side} ${esc(line)}"></div><div class="h-legend"><span><i class="hit"></i>${sideWord(side)} hit</span><span><i class="miss"></i>Miss</span><span><i class="push"></i>Push</span><span><i class="line"></i>Line ${esc(line)}</span>${median!=null?`<span><i class="median"></i>Median ${esc(fp2?median.toFixed(2):Math.round(median*10)/10)}</span>`:''}</div><details class="h-history-table"><summary>View dates and results</summary><div class="h-scroll-x"><table><thead><tr><th>Date</th><th>Opponent</th><th>Result</th><th>At ${esc(line)}</th></tr></thead><tbody>${series.map(g=>`<tr><td>${esc(dayTxt(g.date))}</td><td>${esc(g.opponent)}${matchNote(g)}</td><td>${g.zero_filled?`${esc(g.value)} <small>not listed by the source</small>`:fp2?g.value.toFixed(2):esc(g.value)}</td><td class="h-at-${atLine(g.value,line).toLowerCase()}">${atLine(g.value,line)}</td></tr>${movedRow(moves.get(g.date+'|'+g.opponent),4)}`).join('')}</tbody></table></div></details>`
      :doc?.history?.unavailable?`<p class="h-detail-loading">${esc(doc.history.unavailable)}</p>`   /* Dota fantasy points (Codex 2026-12-03): the server's own words, no counts */
      :dotaNoSeries(doc)?`<p class="h-detail-loading">${dotaNoSeries(doc)}</p>`   /* Dota per-game rows below, no complete series: a definite fact */
      :r.view_only||dotaNoData(r,doc)?'<p class="h-detail-loading">No past results to chart for this line.</p>'   /* r6-1204: no tiles are drawn above, so never "the counts above" */
      :'<p class="h-detail-loading">Game-by-game results are not available for this market. The counts above come from its saved board summary.</p>';
    const lh=doc?.history?.line_history, avgClose=num(lh?.avg_closing_l10)?tile(esc(lh.avg_closing_l10),'Avg closing line',`<small>last ${lh.closing_n_l10} ${lh.closing_eligible?'eligible ':''}${lh.closing_n_l10===1?'game':'games'} · ${esc(lh.closing_platform)}</small>`,' is-closing'):'';
    return `${r.research_only&&!doc?.dota?.estimate?`<p class="h-history-note">${esc(fullStop(r.scout.validation.detail))}</p>`:''}${dotaHtml(r,doc,side)}${whyHtml(r)}${PX().grade?PX().grade(r,doc,pxCtx(r)):''}${r.extra?extraOffer(r):''}<div class="h-history-summary">${hitTiles}${h2hTile}${seasonTile}${closingTile}${avgClose}</div>
      <section class="h-history-panel"><div class="h-sec-head"><h4>${r.history_part&&series.length?'':'Last '}${series.length||H.histN} results · ${sideWord(side)} ${esc(line)}</h4><div class="h-history-controls"><div class="h-segment" role="group" aria-label="History window">${[5,10,20].map(n=>`<button data-hub="history-window" data-id="${n}" aria-pressed="${H.histN===n}">L${n}</button>`).join('')}</div></div></div>
        ${series.length?`<p class="h-history-stats"><span>Average <b>${(series.reduce((a,g)=>a+g.value,0)/series.length).toFixed(fp2?2:1)}</b></span>${V2?`<span>Median <b>${median.toFixed(fp2?2:1)}</b></span>`:''}<span>${series.length} ${unitWord(r,series.length)}${series.length<H.histN?' shown':''}</span></p>`:''}
        ${chart}<p class="h-history-note">Results use today’s line. The forecast is shown separately.</p>${closingTable}</section>
      ${dotaDataHtml(r,doc)}${lineHistHtml(doc?.history?.line_history)}
      ${h2hHtml(hh,line,side,moves)}${reportEnabled&&!r.extra?'<p class="h-report-row"><button class="h-link" data-hub="report-open">Report a problem with this line</button></p>':''}`;
  }
  /* Lines: the card's Compare lines and the old drawer's Books table in one place: every book and line for this prop, its prices,
     the Grader read, when the offer was seen; then the market books and the market chance when the server has them */
  function comparisonLines(r){
    const ex=H.research?.exchange;
    if(!ex)return '';
    const rows=ex.forPlayer(r);
    if(!rows.length)return '';
    const render=q=>{
      const o=q.offer, t=Date.parse(o.expires_at);
      if(!Number.isFinite(t)||t<=C.serverNow())return '';
      noteDeadline(t);
      const name=esc(o.platform_label),unit=esc(ex.quoteUnit(q));
      const side=sd=>ex.quotePrice(q,sd)?
        `<div class="h-side-price"><span>${sideWord(sd)}</span><strong>${esc(ex.quotePrice(q,sd))}</strong></div>`:'';
      return `<li class="h-comparison-row"><div class="h-price-source">${H.research.bookLogo(o.platform)}<div><strong>${name}</strong><small>${unit}</small></div></div>
        <div class="h-compare-prices"><div class="h-price-mark"><span>Line</span><strong>${esc(o.line)}</strong></div>${side('over')}${side('under')}</div>
        <small class="h-price-clock">${o.source_period==='regulation'?'Regulation time · ':''}${esc(checkedAgo(Date.parse(o.seen_at))||when(o.seen_at))}</small></li>`;
    };
    const first=rows.slice(0,4).map(render).join(''),rest=rows.slice(4).map(render).join('');
    const cents=rows.some(x=>x.offer.price_kind==='ask'||x.offer.ask!=null||x.offer.over?.ask!=null||x.offer.under?.ask!=null);
    const nv=rows.some(x=>x.offer.platform==='novig');
    const fee=cents?' Exchange asks are cents per $1 payout.'+(nv?' Novig prices are before fees.':''):'';
    const detail='<p class="h-history-note">View-only prices are separate from the best entry lines.'+fee+'</p>';
    return first?`<section class="h-line-shop h-compare-sources"><div class="h-sec-head"><h4>Compare prices</h4><small>View only</small></div>
      <ul>${first}</ul>${rest?`<details><summary>Show ${rows.length-4} more</summary><ul>${rest}</ul></details>`:''}${detail}</section>`:'';
  }
  function linesHtml(r) {
    /* QA 2026-12-10 books-4: one row per book, line and line kind. A card opened from a sportsbook tab listed the tab's copy of a
       FanDuel line and the board's own FanDuel record of it ("FanDuel 23.5" twice); the line the card is open on wins, then the board's own */
    const qk=q=>[q.offer.platform,q.offer.line,q.market.line_type==='alternate'?'alt':'std'].join('|'),firstQ=new Map();
    const siblings=visibleSiblings(r);
    for(const q of siblings){const k=qk(q),o=firstQ.get(k),on=x=>key(x)===H.detail||x===r;if(!o||(on(q)&&!on(o))||(!on(o)&&o.extra&&!q.extra))firstQ.set(k,q);}
    const doc=H.detailDoc, quotes=myBooks(siblings.filter(q=>firstQ.get(qk(q))===q),r);
    const quoteText=(q,sd)=>{
      const o=q.offer[sd];
      if(!o.offered)return 'Not offered';
      // Primary contracts use side asks, not decimal payouts. The picker also
      // checks identity, freshness and trading status and arms the expiry timer.
      if(exchanges.has(q.offer.platform)){
        const ex=H.research?.exchange;
        return ex?.matches(q,sd)?ex.quotePrice(q,sd):'Price unavailable';
      }
      const P=C.PLATFORMS[q.offer.platform]||{},kind=P.kind;
      if(P.price_comparable===false)return num(o.price)?(P.price_label||'App price')+' '+(P.price_chance?(o.price*100).toFixed(1)+'%':o.price.toFixed(2)):'Listed';   /* Splash: a chance, 0.1% format */   /* Dabble: its own unit, never odds */
      if(kind==='decimal')return num(o.payout)?o.payout.toFixed(2):'Odds unavailable';
      if(num(o.price))return o.price.toFixed(2);
      if(num(o.payout)&&o.payout!==1)return o.payout.toFixed(2)+'× modifier';
      return q.market.line_type==='standard'?'Standard':C.lineLabel(q);
    };
    const mb=doc?.market_books, extra=mb?(mb.same||[]).filter(b=>!quotes.some(q=>q.offer.platform===b.platform&&q.offer.line===r.offer.line)):[], other=mb?.other||[];
    const price=v=>v==null?'—':esc(pairCents(v));
    const mrow=(b,showLine)=>`<tr><td>${H.research?.bookLogo?.(b.platform)||''}${esc(b.platform_label)}${showLine?` <small>${esc(b.line)}</small>`:''}</td><td>${price(b.over)}</td><td>${price(b.under)}</td><td>${num(b.chance)?pct(b.chance):'—'}</td></tr>`;
    /* audit-cards-1231: "No verified price" is about a market nobody prices: never beside a price this card shows */
    const best=MX?bestOf(r):null, compared=comparisonLines(r), priced=!!compared||quotes.some(q=>['over','under'].some(sd=>/\d/.test(quoteText(q,sd))))
      ||[...extra,...other].some(b=>b.over!=null||b.under!=null)||(best?.bk||[]).some(x=>!!x[3]||!!x[4])||['over','under'].some(sd=>!!best?.[sd]?.price);
    const reason=priced&&/^No verified price/.test(doc?.market?.reason||'')?null:doc?.market?.reason;
    const market=doc?.market?.available?`<p class="h-history-note">Market chance from ${esc(doc.market.source||'the market')}: Over ${pct(doc.market.p_over)}, Under ${pct(doc.market.p_under)}.</p>`:reason?`<p class="h-history-note">${reason==='No market price at this exact line.'?'No market estimate for this exact line.':esc(reason)}</p>`:'';
    /* site audit 2026-11-06 N8: every book the Best line count names is listed here too - the books that are not a board line of
       this prop (Sleeper, Dabble) come from the market-edge build's book list, with the same price text */
    const base=p=>String(p||'').split(':').pop().toLowerCase(), have=new Set([...quotes.map(q=>base(q.offer.platform)),...extra.map(b=>base(b.platform)),...other.map(b=>base(b.platform))]);
    const more=MX?(bestOf(r)?.bk||[]).filter(([,,bk])=>!have.has(base(bk))):[];
    const side=(v,bk)=>v==null?'Not offered':askCents(bk,v)||'Listed';
    /* books-4: a Sleeper / Dabble line's read and seen time as its own tab prints them (workspace_market_edge._fact, the row's 6th element) */
    const factRead=f=>!f||!(f.h||f.sd||f.g||f.t||num(f.p))?'—':f.h?(f.st?f.h:f.sd&&f.g?`${f.g} ${sideWord(f.sd)} · ${f.h}`:`No grade: ${f.h}`):!f.sd?'No lean':`${f.g||'Lean'} ${sideWord(f.sd)}${num(f.p)?' '+pct(f.p):''}`;
    /* a line has one chance at every app: a row without a side beside a standard line of the same number shows that line's own read */
    const lineRead=(line,f)=>{
      if(f?.sd||!/^no clear side$/i.test(f?.h||''))return factRead(f);
      const q=quotes.find(x=>x.market.line_type==='standard'&&Number(x.offer.line)===Number(line)&&x.scout.side&&!x.scout.hold&&!x.scout.chance_withheld&&!notOffered(x)&&!C.oneSided(x)&&num(x.scout.p_side)&&!C.chanceNote(x));
      return q?`${q.scout.grade==='Lean'?'Lean ':''}${sideWord(q.scout.side)} ${pct(q.scout.p_side)}`:factRead(f);   /* the letter also counts what an app pays: it stays with its own row */
    };
    const moreRows=more.map(([label,line,book,o,u,f])=>`<tr><td><span>${H.research?.bookLogo?.(base(book))||''}${esc(label)}</span> <b>${esc(line)}</b></td><td>${esc(side(o,book))}</td><td>${esc(side(u,book))}</td><td>${esc(lineRead(line,f))}</td><td${f?.t?` title="${esc(f.t)}"`:''}>${f?.t?esc(age(f.t)):'—'}</td></tr>`).join('');
    /* a side line's own chance first; the standard line's number, letter and side stand apart in small type */
    const ownRead=q=>{
      if(!num(nfP(q))||C.oneSided(q)||notOffered(q)||!nfSide(q))return '';
      const st=q.scout.std, main=st?.grade&&quotes.find(x=>x!==q&&x.market.line_type==='standard'&&Number(x.offer.line)===Number(st.line)&&x.scout.side&&!x.scout.std);
      return `<b>${sideWord(nfSide(q))} ${pct(nfP(q))}</b> <small>${esc(holdText(q.scout))}${main?' '+sideWord(main.scout.side):''}</small>`;
    };
    const shop=`<section class="h-line-shop"><div class="h-sec-head"><h4>Books and lines</h4><small>Same event · stat · period</small></div><div class="h-scroll-x"><table data-books="${quotes.length+more.length>2?'many':quotes.length+more.length}"><thead><tr><th>Book / line</th><th>Over</th><th>Under</th><th>Grader</th><th>Seen</th></tr></thead><tbody>${quotes.map(q=>`<tr class="${key(q)===H.detail?'is-selected':''}"><td><button data-hub="detail-line" data-id="${esc(key(q))}" aria-pressed="${key(q)===H.detail}"><span>${H.research?.bookLogo?.(q.offer.platform)||''}${esc(q.offer.platform_label)}${kindOf(q)?` <small>${esc(kindOf(q))}</small>`:q.market.line_type!=='standard'?` <small>${esc(C.lineLabel(q))}</small>`:''}</span><b>${esc(q.offer.line)}</b></button></td><td>${esc(quoteText(q,'over'))}</td><td>${esc(quoteText(q,'under'))}</td><td>${C.oneSided(q)?esc(C.oneSided(q)):notOffered(q)?`${offFact(q)?.kind==='model_side_not_offered'?'Model '+sideWord(nfSide(q))+' · ':''}${esc(nfText(q))}`:q.scout.hold?ownRead(q)||esc(holdText(q.scout)):C.offeredRead?.(q)?.kind==='binary'?'Over only':esc(C.verdictText(q))}${num(nfP(q))&&!(q.scout.hold&&!C.oneSided(q)&&!notOffered(q)&&nfSide(q))?` <b>${pct(nfP(q))}</b>`:''}</td><td title="${esc(q.offer.seen_at||'')}">${q.offer.seen_at?esc(age(q.offer.seen_at)):'—'}</td></tr>`).join('')}${moreRows}</tbody></table></div>
      ${quotes.length>1?'<p class="h-history-note">Choose a line to see its results. Prices and availability vary by app.</p>':''}
      ${extra.length||other.length?`<div class="h-sec-head"><h4>Market books</h4></div><div class="h-scroll-x"><table><thead><tr><th>Book</th><th>Over</th><th>Under</th><th>Its chance</th></tr></thead><tbody>${extra.map(b=>mrow(b,true)).join('')}${other.map(b=>mrow(b,true)).join('')}</tbody></table></div>`:''}${market}</section>`;
    const ctx=pxCtx(r);
    if(V3UI())ctx.selectable=quotes;
    const odds=PX().odds(r,doc,ctx), comparison=compared+(MX?bestLinesHtml(r):'');
    return targetTrigger(r)+(V3UI()?shop+comparison+odds:odds+comparison+shop);
  }
  /* SCOUT_MARKET_EDGE on the card's Lines tab: the best line and price for each side across every book, the discrepancy chip, and
     this line's market edge (the books' chance minus the entry's break-even) for both sides the server measured */
  function bestLinesHtml(r) {
    const b=bestOf(r), x=mxRow(r);
    if(!mxDoc(r))return '';
    const cell=(sd)=>{const v=b?.[sd];if(!v)return `<tr><th scope="row">${sideWord(sd)}</th><td colspan="3">No comparison available</td></tr>`;
      return `<tr><th scope="row">${sideWord(sd)}</th><td><b>${esc(v.line)}</b> <small>${globalThis.ScoutResearch?.bookLogo?.(v.book)||''}${esc(v.label)}</small></td><td>${esc(askCents(v.book,v.price)||(!num(v.needs)?'—':v.book==='underdog'?'Standard':v.book==='prizepicks'?'Power 2-pick':'—'))}</td><td>${num(v.needs)?pct(v.needs):'—'}</td></tr>`;};
    const edges=[x?.fav,x?.scout].filter(v=>v&&num(v.p));
    const edgeLine=v=>`<li><b class="h-medge${num(v.edge)&&v.edge>0?' positive':''}">${sideWord(v.side)} ${num(v.edge)?ptsText(v.edge)+' pts':'—'}</b> <span>${esc(mxSay(v))}${v===x?.scout?' (Grader’s side)':''}.</span></li>`;
    /* audit-cards-1231: no table of two empty sides (goblin, demon and unlisted props have no best line), no comparison sentence for one book,
       and no "Market edge" part where it is not measured or where it would deny a sportsbook price this card shows */
    const listed=!!(b?.over||b?.under), at=Number(r.offer.line), books=[...['over','under'].map(sd=>b?.[sd]).filter(Boolean).map(v=>[v.line,v.book]),...(b?.bk||[]).map(v=>[v[1],v[2]])];
    const says=x?.fav?'':mxWhy(r), silent=!edges.length&&(!!mxDoc(r).why||/^No sportsbook prices/.test(says)&&books.some(([line,book])=>Number(line)===at&&sportsbookId(book)));
    if(!listed&&silent)return '';
    const why=says?`<p class="h-history-note">${esc(says)}</p>`:'';
    return `<section class="h-best-lines"${['over','under'].some(sd=>sportsbookId(b?.[sd]?.book))?' data-sportsbook="1"':''}>${listed?`<div class="h-sec-head"><h4>Best line per side</h4>${MX?gapChip(r):''}</div>
      <div class="h-scroll-x"><table><thead><tr><th>Side</th><th>Best line</th><th>Price</th><th>Needs</th></tr></thead><tbody>${cell('over')}${cell('under')}</tbody></table></div>
      ${b.n>1?`<p class="h-history-note">Across ${b.n} books: the Over's best line is the lowest, the Under's the highest; at the same line, the payout that needs the lowest chance to break even. Payouts and rules differ by app.</p>`:''}`:''}
      ${silent?'':`<div class="h-sec-head"><h4>Market edge</h4><small>books vs break-even</small></div>${edges.length?`<ul class="h-medge-list">${edges.map(edgeLine).join('')}</ul><p class="h-history-note">The books’ number, not Grader’s grade.</p>`:why}`}</section>`;
  }
  function statsTabHtml(r) {
    const doc=H.detailDoc, all=(doc?.history?.series||[]).filter(g=>num(g.value));
    const full=['nba','nfl'].includes(r.sport)&&r.player.id!=null?`<p class="h-full-research"><a href="${esc(toolHref('player',`/sports?view=classic#/player/${encodeURIComponent(r.player.id)}?lg=${r.sport}&stat=${encodeURIComponent(r.market.stat)}`,`&id=${encodeURIComponent(r.player.id)}&lg=${r.sport}&stat=${encodeURIComponent(r.market.stat)}`))}"${TOOLS_NEW?'>Full player research →':' target="_blank" rel="noopener">Full player research ↗'}</a></p>`:'';
    if(H.detailState==='loading')return full+'<p class="h-detail-loading">Loading this player’s saved stats…</p>';
    /* r6-1204: a Dota card's Stats tab draws the same DLTV player data as Overview (dotaDataHtml: the year's games, shares, lanes,
       team early game; '' without player_data or on another sport, so those Stats tabs are unchanged) */
    const body=workloadHtml(r,doc)+PX().factors(r,doc)+dotaDataHtml(r,doc)+statsHtml(r,doc,all)+(r.sport==='cs2'?mapChancesHtml(doc?.map_chances):'');
    return full+(body||'<p class="h-detail-loading">No saved stats are on file for this player and market.</p>');
  }
  /* Ask: the Genie (SCOUT_GENIE) keeps the most recent turns in this sheet only. The server checks numbers against the current line.
     the evidence guide sits folded underneath (open when the Genie is off) */
  /* seq: one number per question; a reply whose seq is no longer current is dropped (bug sweep 2026-11-06 #13: switching side or line
     mid-question left busy=true for good and the Genie said 'Checking…' on every line until a reload) */
  const G={key:null,q:'',busy:false,ans:null,err:null,quota:null,seq:0,perm:null,unsaved:null,sent:0,turns:[],context:null};
  function clearChat(k){
    G.seq++;
    Object.assign(G,{key:k,q:'',asked:'',busy:false,ans:null,cards:null,err:null,perm:null,turns:[],context:null});
  }
  function keepReply(d,q){
    const reply=Array.isArray(d.reply)?d.reply:G.ans;
    G.context=d.context||null;
    G.asked=q;
    G.turns=[...G.turns,{q,reply,sources:d.sources||[],followups:d.followups||[]}].slice(-6);
  }
  // Only the seven local prompts and the fantasy alternate select an icon.
  // Suggested follow-ups are free text, never SVG or selector input.
  const askMarks={
    pick:'M4 12l5 5L20 6M4 5h5M15 19h5',
    history:'M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4-1v5l3 2',
    team:'M3 20v-3c0-3 2-4 5-4s5 1 5 4v3M5 7a3 3 0 1 0 6 0 3 3 0 1 0-6 0m11-3a3 3 0 0 1 0 6m1 3c3 0 4 2 4 4v3',
    matchup:'M4 7h16l-4-4m4 14H4l4 4M4 12h16',
    books:'M4 18V6m0 12h16m-13-5 4-4 3 3 6-7M16 5h4v4',
    board:'M4 20V10h4v10M10 20V4h4v16M16 20v-7h4v7',
    projection:'M12 3a9 9 0 1 0 .1 0M12 8a4 4 0 1 0 .1 0M12 1v4m0 14v4M1 12h4m14 0h4',
    fantasy:'M12 2l3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1z',
    next:'M4 7h12a5 5 0 0 1 0 10H6m4-4-4 4 4 4'
  };
  function askChoice([x,word,icon],plain){
    const active=G.asked===x&&(!!G.ans||G.busy);
    const mark=plain?`<svg class="h-ask-mark" aria-hidden="true" focusable="false" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${askMarks[icon]}"/></svg>`:'';
    return `<button type="button" data-hub="genie-ask" data-id="${esc(x)}"${plain?` aria-pressed="${active}"`:''}${icon==='next'?' class="h-ask-next"':''}${G.busy?' aria-disabled="true"':''}>${mark}${esc(word)}</button>`;
  }
  const smallAsk=window.matchMedia?.('(max-width:401px)');
  const askHint=label=>smallAsk?.matches&&label==='Ask about this line, team, or board'?'Ask about this line':label;
  smallAsk?.addEventListener?.('change',()=>{
    const q=document.getElementById('hub-ask-q');
    if(q?.hasAttribute('placeholder')&&q.hasAttribute('aria-label'))q.placeholder=askHint(q.getAttribute('aria-label'));
  });
  /* The server keeps its own sentence: Auto-build reads it word for word. Here a soccer or tennis line only says that it has no stake. */
  function zeroWords(r,text){if(SZ.on())return SZ.words(String(text)).trim()||'Standard size for this grade.';const name={soccer:'soccer',tennis:'tennis'}[r&&r.sport];return name?String(text).replace('The model allocated 0U to this line.','This '+name+' line is shown without a stake.'):text;}
  function conversation(r){
    const last=G.turns.at(-1), earlier=G.turns.slice(0,G.busy||G.err?G.turns.length:-1);
    const history=earlier.length?`<details class="h-talk-log"><summary>Earlier in this chat (${earlier.length})</summary>${earlier.map(x=>`<div class="h-talk-q">${esc(x.q)}</div><p>${esc(plainSay(x.reply.join(' ')))}</p>`).join('')}</details>`:'';
    const market=r?.market?named(r):{}, stat=scopedStat(market), period=market.period_label||'';
    const context=[r?.player?.name,[r?.offer?.line,stat].filter(x=>x!=null&&x!=='').join(' '),
      period && !stat.toLowerCase().includes(period.toLowerCase()) ? period : '', r?.offer?.platform_label].filter(Boolean).join(' · ');
    const title=`<div class="h-ask-title"><strong>Ask Genie</strong><span>${esc(context)}</span></div>`;
    return `<div class="h-talk-top">${history||title}${last?'<button type="button" data-hub="genie-clear">New chat</button>':''}</div>${G.asked?`<div class="h-talk-q">${esc(G.asked)}</div>`:''}`;
  }
  function spokenAnswer(){
    const last=G.turns.at(-1);
    if(!last)return G.ans.map(x=>`<p>${esc(plainSay(x))}</p>`).join('');
    const cards=(G.cards||[]).filter(c=>!c.say), one=cards.length===1?cards[0]:null;
    // When someone asks for a count, keep that number prominent and put its meaning beside it.
    const count=one?.topic==='history'&&last.reply[0]?.includes('of the last')&&!last.reply[0].includes('missed')&&!last.reply.some(x=>x.startsWith('I counted'));
    const words=last.reply.map((x,i)=>{
      const text=esc(plainSay(x));
      const line=!i&&count?text.replace(/(\d+) of the last (\d+) results/,(phrase,n,total)=>
        one.big===n+' of '+total?'<strong>'+esc(one.big)+'</strong> recent results':phrase):text;
      return '<p>'+line+'</p>';
    }).join('');
    const facts=cards.filter(c=>c.ranked||c.rows?.length||c.bars?.length);
    const stake=one?.topic==='pick'&&one.rows?.some(([k])=>k==='Stake');
    const source=esc([...last.sources,...(stake?['Stake']:[])].join(' · '));
    const evidence=facts.length?`<details class="h-talk-data"><summary>${source||'See the numbers'}</summary>${facts.map(ansCard).join('')}</details>`:source?`<small>${source}</small>`:'';
    return `<div class="h-ans h-talk-a">${words}${evidence}</div>`;
  }
  /* genie-ai: a typed question goes to Google's Gemini only when this member allowed it (Apple 5.1.2(i); the server decides and keeps the answer).
     The server answers a first typed question with ai_permission "ask" and nothing else: the panel below takes the answer. G.perm = {q}: the question
     that waits for it, or {q:null} when only the switch is changed. features.genie_ai: "ask" / "yes" / "no", absent while no question can go to Google */
  const permHtml=()=>`<div class="h-gem" id="hub-ask-perm" role="dialog" aria-labelledby="hub-ask-perm-t" aria-describedby="hub-ask-perm-d" tabindex="-1">
      <h4 id="hub-ask-perm-t">Let Google’s Gemini read your questions?</h4>
      <div id="hub-ask-perm-d"><p>Google’s AI works out what you mean. It gets only the question, not your name, email, account or slips.</p></div>
      <div class="h-gem-row"><button type="button" data-hub="genie-ok" data-id="0">Not now</button><button type="button" data-hub="genie-ok" data-id="1">Allow</button></div>
      <p class="h-gem-note"><a href="/privacy" target="_blank" rel="noopener">Privacy Policy</a></p></div>`;
  const permLine=()=>{const s=R.me.features?.genie_ai;return s!=='yes'&&s!=='no'?'':`<p class="h-gem-line"><span id="hub-ask-ai-s">Google’s Gemini ${s==='yes'?'reads':'does not read'} what you type here.</span> <button type="button" id="hub-ask-ai" data-hub="genie-ai" aria-describedby="hub-ask-ai-s">${s==='yes'?'Turn off':'Change'}</button></p>`;};
  /* G.unsaved = {yes}: a choice whose saving failed after another side or line was opened. It belongs to the member, not to the line, so it stands
     there until it is saved. G.sent = the newest choice sent: an older one that fails late says nothing. choiceLost: did this failure keep it from being saved? The server saves it before it looks at the line (404, 409, line_unavailable) and at the day's questions */
  const lostLine=()=>G.unsaved?'<p class="h-gem-line" role="alert"><span>Your choice about Google’s Gemini was not saved.</span> <button type="button" data-hub="genie-again">Try again</button></p>':'';
  const choiceLost=e=>![404,409].includes(e.status)&&!['daily_limit_reached','line_unavailable'].includes(e.doc?.error);
  const lost=(yes,tok)=>{if(G.sent!==tok)return;G.unsaved={yes};if(!G.busy&&!G.perm&&H.cardTab==='ask')paintBody();};
  const plainSay=x=>(C.localSay||String)(x).replace(/That wish is outside my lamp\.\s*/,'').replace(/\s*Model\s+[0-9a-f]{6,}\.?/gi,'').replace(/[\p{Extended_Pictographic}\u200d\ufe0f]/gu,'').trim();
  const phoneSheet=()=>launched('share')&&typeof navigator.share==='function'&&matchMedia('(pointer: coarse)').matches;
  const SUGGEST=['What is the projection?','How often did this line hit?','What is the head-to-head?','Is there a better line elsewhere?'];
  const ASKS=[
    ['Should I take it?','Grader’s pick','pick'],
    ['How often did this line hit?','Past results','history'],
    ['Who’s the best player on the team?','Best on team','team'],
    ['What is the head-to-head?','Head-to-head','matchup'],
    ['Is there a better line elsewhere?','Better line','books'],
    ['What are the best props on the board?','Top on board','board'],
    ['What is the projection?','Projection','projection']
  ];
  /* the answer drawn: one large number, what it counts, the results it counts. The server composes and checks it (workspace_genie._cards) */
  function ansCard(c) {
    if(c.say)return c.say.map(x=>`<p>${esc(plainSay(x))}</p>`).join('');
    const t=c.when?new Date(c.when):null, big=t&&!isNaN(t)?t.toLocaleString([],{weekday:'short',hour:'numeric',minute:'2-digit'}):c.big;
    const vals=(c.bars||[]).map(b=>Number(b[0])), top=Math.max(...vals,1);
    const bars=vals.length>2?`<div class="h-ans-bars" role="img" aria-label="Oldest to newest: ${esc(vals.join(', '))}">${c.bars.map(b=>`<span class="${b[1]==='hit'?'is-hit':b[1]==='miss'?'is-miss':''}"><b>${esc(b[0])}</b><i style="height:${Math.max(4,Math.round(44*Math.max(0,Number(b[0]))/top))}px"></i></span>`).join('')}</div>`:'';
    const isList=(c.rows||[]).length>=3||(c.rows||[]).some(x=>String(x[1]||'').length>18);
    const rows=(c.rows||[]).length?`<dl class="h-ans-rows${isList?' is-list':''}">${c.rows.map((x,i)=>`<div${isList&&c.ranked&&i===0?' class="is-lead"':''}><dt>${esc(x[0])}</dt><dd>${esc(x[1])}</dd></div>`).join('')}</dl>`:'';
    return `<div class="h-talk-facts">${big?`<p class="h-ans-big">${esc(big)}</p>`:''}${c.small?`<p class="h-ans-small">${esc(c.small)}</p>`:''}${bars}${rows}</div>`;
  }
  function askHtml(r) {
    const side=H.histSide, k=key(r)+'|'+detailRev(r)+'|'+side;
    if(G.key!==k){G.guide=G.guide&&G.guideOffer===key(r);G.guideOffer=key(r);clearChat(k);}
    const genie=R.me.features?.genie===true, s=r.scout, t=hltvOnly(r)?windowTally(r,(H.detailDoc?.history?.series||[]).filter(g=>num(g.value)),10):C.tallies(r).l10, other=visibleSiblings(r).filter(x=>x.offer.platform!==r.offer.platform), chance=C.printedChanceOf(r,side), xs=r.scout.shown&&C.chanceNote(r)?r.scout.shown:null;
    // SCOUT_\u{1F9DE}_PERSONA (features.genie_persona): a light genie voice in the intro and the answer opener; the checked sentences are unchanged
    /* launch 2.9: the plain voice of the rest of the app. The checked sentences are the same; only the picture and the talk of wishes stay out */
    const plain=launched('ask'), persona=genie&&!plain&&R.me.features?.genie_persona===true;
    const wait='<div class="h-detail-loading h-ans-wait" aria-busy="true"><span class="h-ans-sk h-ans-sk-lg"></span><span class="h-ans-sk h-ans-sk-md"></span><span class="h-ans-wait-lbl">Checking this line…</span></div>';
    const out=G.busy?wait:G.err?`<p>${esc(G.err)}</p>`:G.ans?(plain?spokenAnswer():(persona&&G.intro?`<p class="h-genie-intro">${esc(G.intro)}</p>`:'')+G.ans.map(x=>`<p>${esc(x)}</p>`).join('')):'';
    const fantasy=/fantasy/i.test(r.market.stat_label||''), scoring='How is this fantasy score calculated?';
    const choices=(fantasy?ASKS.map(pair=>pair[2]==='team'?[scoring,'Fantasy scoring','fantasy']:pair):ASKS).filter(pair=>pair[2]!=='team'||r.sport!=='tennis');   /* a tennis player has no team */
    const next=G.turns.at(-1)?.followups||[], suggestions=plain?[...next.map(x=>[x,x,'next']),...choices.filter(([q])=>!next.includes(q))]:[...(fantasy?[scoring]:[]),...SUGGEST].map(x=>[x,x]);
    const prompt=G.turns.length?'Ask a follow-up':'Ask about this line, team, or board';
    const form=genie?`${persona?`<p class="h-genie-intro">Ask the Genie about this line.</p>`:''}<form class="h-ask" id="hub-ask" novalidate>
      ${plain&&!G.perm?conversation(r):''}${G.perm?'':`<div class="h-ask-out" id="hub-ask-out"${G.quota?` data-left="${Number(G.quota.remaining_questions)}"`:''} role="status" aria-live="polite" tabindex="-1">${out}</div>`}
      ${plain?'':`<label for="hub-ask-q">${persona?'Make a wish about this line':'Ask about this line'}</label>`}<div class="h-ask-row"><input id="hub-ask-q" type="text" maxlength="300" autocomplete="off" enterkeyhint="send"${plain?` placeholder="${askHint(prompt)}" aria-label="${prompt}"`:''} value="${esc(G.q)}"><button type="submit"${G.busy?' aria-disabled="true"':''}>${G.busy?'Checking…':'Ask'}</button></div>
      ${G.perm?permHtml():`<div class="h-ask-sugg" role="group" aria-label="Suggested questions">${suggestions.map(pair=>askChoice(pair,plain)).join('')}</div>
      ${G.quota&&(!plain||G.quota.remaining_questions<=5)?`<p class="h-history-note">${Number(G.quota.remaining_questions)} of ${Number(G.quota.questions_limit)} questions left today.</p>`:''}${lostLine()}`}</form>`:'';
    return `${form}<details class="h-guide"${!genie||G.guide?' open':''}><summary>Grader evidence guide${genie&&permLine()?' &amp; AI settings':''}</summary><p class="h-history-note">Answers use this offer's saved forecast and research data only.</p>${permLine()}
      <h5>${s.reliability?'What does this projection use?':'What supports this pick?'}</h5><p>${esc(r.player.name)} has a saved projection of ${num(s.projection)?esc(s.projection.toFixed(1)):'unavailable'} for ${esc(r.market.period_label)} ${esc(statOf(r))}. ${s.chance_withheld?'Grader shows no chance on this line.':chance==null?'No probability was saved for the selected side.':`The saved chance for ${sideWord(side)} ${esc(r.offer.line)}${xs?', excluding pushes,':''} is ${pct(chance)}${xs?` (push ${pct(xs.p_push)})`:''}.`}${s.hold&&s.hold.reason?' '+esc(String(s.hold.reason).replace(/[.\s]+$/,''))+'.':''}</p>
      <h5>How often did this line hit?</h5><p>${t?.n?`${countOf(t,side)} of ${decidedOf(t)} decided results in the last ${t.n} hit ${sideWord(side)} at today's line of ${esc(r.offer.line)}; ${t.push||0} pushed.`:'Comparable past-game results are not available for this line.'} <button class="h-link" data-hub="card-tab" data-id="overview">See each result</button></p>
      <h5>Is there a better line elsewhere?</h5><p>${other.length?other.slice(0,8).map(x=>`${esc(x.offer.platform_label)} lists ${esc(x.offer.line)} (${esc(x.market.line_type)}), seen ${esc(when(x.offer.seen_at))}.`).join(' '):'No other platform offer is available for this exact event, player, stat and period.'} <button class="h-link" data-hub="card-tab" data-id="lines">Compare lines</button></p>
      <h5>What should I verify before tracking?</h5><p>Confirm ${esc(r.market.period_label)}, the ${esc(r.offer.platform_label)} line and offered side, the start time, and any player context. Grader rechecks the exact revision when you track.${s.stake_reason?' '+esc(zeroWords(r,s.stake_reason)):''} <button class="h-link" data-hub="card-tab" data-id="stats">See saved stats</button></p></details>`;
  }
  async function genieAsk(text,allow) {
    const r=rec(H.detail);if(!r||G.busy)return;
    const box=$('hub-ask-q'), q=(text||(box?box.value:'')||'').trim();
    G.q=q;
    if(!q){G.err='Type a question about this line first.';G.perm=null;paintBody();return;}
    if(allow===undefined&&G.perm?.q===q)return permShow(G.at);
    if(allow===undefined)G.at=$('hub-ask')?.querySelector('[type=submit]').getBoundingClientRect();
    G.asked=q;
    const tok=++G.seq;
    if(allow!==undefined)Object.assign(G,{unsaved:null,sent:tok});
    const touch=matchMedia('(pointer: coarse)').matches;
    if(touch)box?.blur();                                                              /* the keyboard would lie over the answer */
    Object.assign(G,{busy:true,err:null,ans:null,cards:null,perm:null});paintBody();
    try {
      const d=await api('genie',{sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,read_rev:r.scout?.read_rev,side:H.histSide,question:q,dialog:true,...(G.context?{context:G.context}:{}),...(allow===undefined?{ask_first:true}:{ai_permission:allow})});
      // Only an explicit, still-latest permission choice follows a card switch.
      if(R.me.features&&(G.seq===tok||(allow!==undefined&&G.sent===tok)))R.me.features.genie_ai=d.ai_permission;
      if(G.seq!==tok&&allow!==undefined&&d.ai_permission==='ask')return lost(allow,tok);   /* answered, not kept */
      if(G.seq!==tok)return void(!G.busy&&!G.perm&&H.cardTab==='ask'&&paintBody());
      if(d.ai_permission==='ask'&&!d.sentences){G.perm={q};return;}
      G.ans=Array.isArray(d.sentences)?d.sentences.map(x=>(C.localSay||String)(x)):[];G.cards=Array.isArray(d.cards)?d.cards:null;G.quota=d.quota||null;G.intro=typeof d.intro==='string'?d.intro:null;
      keepReply(d,q);
      if(G.q===q&&allow===undefined)G.q='';
    } catch(e) {
      if(G.seq!==tok)return void(allow!==undefined&&choiceLost(e)&&lost(allow,tok));
      const c=e.status||0;
      if(c===401){
        Object.assign(G,{turns:[],context:null,q:'',asked:'',quota:null,intro:null,unsaved:null,
          err:'Check your account to continue with Genie.'});
        return;
      }
      if(c===429&&e.doc?.quota)G.quota=e.doc.quota;
      if(c===409){
        G.context=null;G.turns=[];
        // Reload the selected sport once. Never repeat a member's question
        // against a different line or charge it to the new forecast.
        load(true,[r.sport],false,true).catch(()=>{});
      }
      G.err=c===429?(e.doc?.error==='daily_limit_reached'?(R.me.features?.genie_persona&&!launched('ask')?"\u{1F9DE} Your wishes are spent for today. They reset at midnight UTC.":"You have used today's questions. They reset at midnight UTC."):'Too many questions in a minute. Try again shortly.')
        :c===409?'The line or forecast changed. Check the updated card before asking again.':c===413?'Keep the question under 300 characters.':launched('ask')?'Answers are not available right now. Try again.':'The Genie is unavailable right now.';
    } finally {if(G.seq===tok){G.busy=false;paintBody();if(G.perm)permShow(G.at);else {const o=$('hub-ask-out');if(touch)o?.focus({preventScroll:true});o?.scrollIntoView({block:'nearest'});}}}
  }
  /* at: the button just pressed. A second tap on that point must not land on an answer, and a press in the first moments is none (genie-ok) */
  function permShow(at){const el=$('hub-ask-perm');if(!el||!G.perm)return;G.perm.at=performance.now();el.focus({preventScroll:true});if(C.showClear)C.showClear(el,at);else el.scrollIntoView({block:'nearest'});G.perm.at=performance.now();}
  /* Allow / Not now (Escape = Not now): the choice goes with the question that waited for it, or alone from the switch under the answer */
  async function genieAllow(yes) {
    const p=G.perm;if(!p||G.busy)return;
    if(p.q!==null){const done=genieAsk(G.q.trim()||p.q,yes);$('hub-ask-out')?.focus({preventScroll:true});return done;}
    G.perm=null;
    if(yes)return genieSwitch(true);
    paintBody();$('hub-ask-ai')?.focus({preventScroll:true});
  }
  async function genieSwitch(yes) {
    if(G.busy)return;
    const tok=++G.seq, again=!!G.unsaved;
    Object.assign(G,{busy:true,err:null,ans:null,unsaved:null,sent:tok});paintBody();
    try {const d=await api('genie',{ai_permission:yes});if(R.me.features&&G.sent===tok)R.me.features.genie_ai=d.ai_permission;}
    catch(e){if(G.seq===tok&&!again)G.err='Your choice was not saved. Try again.';else if(G.sent===tok)G.unsaved={yes};}
    finally {if(G.seq===tok){G.busy=false;paintBody();$('hub-ask-ai')?.focus({preventScroll:true});}else if(!G.busy&&!G.perm&&H.cardTab==='ask')paintBody();}   /* another side or line by now: only the switch is new */
  }
  function tabHtml(r) {
    const warn=H.detailState==='error'?`<p class="h-warning h-research-warning"><span role="status">${researchMessage(H.detailIssue)}</span> <span class="h-research-actions"><button type="button" data-hub="detail-retry">Retry research</button> <button type="button" data-hub="refresh">Refresh board</button></span></p>`:'';
    if(H.detailIssue==='missing'||H.detailIssue==='changed')return warn||'<p class="h-detail-loading">Checking this line…</p>';
    return warn+(H.cardTab==='lines'?linesHtml(r):H.cardTab==='stats'?statsTabHtml(r):H.cardTab==='ask'?askHtml(r):overviewHtml(r));
  }
  /* H2: the card's player-markets strip, one button per stat + period. It kept the LAST record of the card's own app per stat (Bovada's
     top alt rung, "Points 30.5" pressed on a Bovada 26.5 card). Now: the card's own line for its stat; for every other stat the main
     line = the line most apps list (ties: a PrizePicks / Underdog standard line, then the middle line), opened on the card's app when
     it lists that line. Pressed = same stat, period and line. */
  function marketStrip(r) {
    const pk=x=>['prizepicks','underdog'].includes(x.offer.platform)&&x.market.line_type==='standard', groups=new Map();
    H.records.forEach(x=>{if(x.sport!==r.sport||playerId(x)!==playerId(r)||x.event.id!==r.event.id||C.started(x)||!currentCardOption(x,r))return;
      const g=x.market.stat+'|'+x.market.period;if(!groups.has(g))groups.set(g,[]);groups.get(g).push(x);});
    return [...groups.entries()].map(([g,list])=>{
      if(g===r.market.stat+'|'+r.market.period)return r;
      const had=H.propSeen?.who===cardWho(r)&&list.find(x=>key(x)===H.propSeen.ids[g]);if(had)return had;   /* back to a prop = the line that was open there */
      // Index each line once. Preserve platform count, standard, median and lower-line tie breaks.
      const byLine=new Map();
      for(const x of list){
        const line=Number(x.offer.line);
        if(!byLine.has(line))byLine.set(line,[]);
        byLine.get(line).push(x);
      }
      const lines=[...byLine.keys()].sort((a,b)=>a-b),mid=lines[Math.floor((lines.length-1)/2)];
      let at, best;
      for(const line of lines){
        const rows=byLine.get(line);
        const score=[new Set(rows.map(x=>x.offer.platform)).size,rows.some(pk)?1:0,-Math.abs(line-mid)];
        if(!best||score[0]>best[0]||score[0]===best[0]&&(score[1]>best[1]||score[1]===best[1]&&score[2]>best[2])){
          at=rows;best=score;
        }
      }
      return at.find(x=>x.offer.platform===r.offer.platform)||at.find(pk)||at[0];
    });
  }
  /* cardswitch-1223: the card's parts, written once: a new card is built from them, the open card is patched with them */
  const cardHeadHtml=(r,watched)=>`<header class="h-card-head"><button class="h-back" data-hub="card-close" aria-label="Back to the board"><span aria-hidden="true">←</span> Back</button>
        ${faceOf(r,48)}<div class="h-card-id"><h3 id="hub-card-title" tabindex="-1">${esc(r.player.name)} <span>${esc(scopedStat(named(r)))} · ${esc(r.market.period_label)}</span></h3><p>${cardRole(r)?`<i class="h-role">${esc(cardRole(r))}</i>`:''}${esc(cardMatch(r))}${compOf(r)?`${cardMatch(r)?' · ':''}${esc(compOf(r))}`:''}${cardMatch(r)||compOf(r)?' · ':''}${esc(when(r.event.start_utc))} ${countdownHtml(r)}${r.offer.moved_from!=null?` · moved from ${esc(r.offer.moved_from)}`:''}</p></div>
        ${V3UI()?`<button class="h-share" data-hub="copy-link" data-id="${esc(key(r))}" aria-label="${phoneSheet()?'Share':'Copy a link to'} ${esc(r.player.name)} ${esc(r.market.stat_label)} ${esc(r.market.period_label)}" title="${phoneSheet()?'Share':'Copy link'}"><svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M8.5 11.5a3 3 0 004.2 0l2.6-2.6a3 3 0 00-4.2-4.2l-1 1M11.5 8.5a3 3 0 00-4.2 0l-2.6 2.6a3 3 0 004.2 4.2l1-1"/></svg></button>`:''}
        <button class="h-star" data-hub="watch" data-id="${esc(key(r))}" aria-label="Watch ${esc(r.player.name)}" aria-pressed="${watched}">${watched?'★':'☆'}</button></header>`;
  const marketsHtml=(list,r)=>list.length>1?`<nav class="h-player-markets" aria-label="Player markets">${list.map(x=>`<button data-hub="player-market" data-id="${esc(key(x))}" aria-pressed="${x.market.stat===r.market.stat&&x.market.period===r.market.period&&Number(x.offer.line)===Number(r.offer.line)}">${esc(statOf(x))} <b>${esc(x.offer.line)}</b><small>${esc(x.market.period_label)}</small></button>`).join('')}</nav>`:'';
  /* cardswitch-1223 (SCOUT_CARD_SWITCH): the open card of one player at one match stays one card. A prop, line, map, side or price
     change writes only what differs into the nodes that are there: the head and its picture, the row of props with its place, the tabs,
     the scroll and the opened folds stay. False = the card has another shape, build it new. */
  const SWITCH=()=>document.documentElement.dataset.pgSwitch==='1';
  const cardWho=r=>[r.sport,r.event.id,playerId(r),r.player.name].join('|');
  const attrsOf=(el,to)=>{for(const a of [...el.attributes])if(!to.hasAttribute(a.name)&&a.name!=='aria-busy')el.removeAttribute(a.name);
    for(const a of to.attributes)if(el.getAttribute(a.name)!==a.value)el.setAttribute(a.name,a.value);};
  function write(el,html){
    if(el.__h===html)return;
    const open=new Map([...el.querySelectorAll('details')].map((d,i)=>[d.dataset.fx||d.className+i,d]));
    el.innerHTML=html;el.__h=html;
    if(open.size)el.querySelectorAll('details').forEach((d,i)=>{const was=open.get(d.dataset.fx||d.className+i);if(!was)return;if(was.open!==d.open)d.open=was.open;d.__v3pFx=was.__v3pFx;});
  }
  // The same player's card keeps its native controls. Only the server's
  // current options, labels, payouts and allowed sides survive a change.
  function writeDecision(el,html){
    if(el.__h===html)return;
    const picker=el.querySelector(':scope>.h-dec-line>#hub-card-line');
    if(el.__h&&html&&picker){
      const previous=document.createElement('template'),next=document.createElement('template');
      previous.innerHTML=el.__h;next.innerHTML=html;
      const old=[...previous.content.children],fresh=[...next.content.children];
      const options=fresh[0]?.querySelector('#hub-card-line'),picks=el.querySelector(':scope>.h-side-toggle');
      if(options&&old[0]?.querySelector('#hub-card-line')&&picks&&
          old[1]?.matches('.h-side-toggle')&&fresh[1]?.matches('.h-side-toggle')&&
          old[1].childElementCount===picks.childElementCount&&fresh[1].childElementCount===picks.childElementCount&&
          [...picks.children].every((b,i)=>b.dataset.id===fresh[1].children[i].dataset.id)){
        if(!old[0].isEqualNode(fresh[0])){
          const selected=options.value;
          picker.replaceChildren(...options.children);
          picker.value=selected;
        }
        [...picks.children].forEach((b,i)=>{
          const button=fresh[1].children[i];
          attrsOf(b,button);
          if(old[1].children[i].innerHTML!==button.innerHTML){
            b.replaceChildren(...button.childNodes);
            delete b.__v3p; // the line and grade labels are added by the card
          }
        });
        for(const n of [...el.children])if(n!==picks&&!n.matches('.h-dec-line,[data-v3p-block]'))n.remove();
        picks.after(...fresh.slice(2));
        el.__h=html;
        return;
      }
    }
    write(el,html);
  }
  function patchCard(box,r,list,watched){
    const own=q=>box.querySelector(':scope>'+q), head=own('.h-card-head'), dec=own('#hub-decision'), body=own('#hub-card-body'), t=document.createElement('template');
    let nav=own('.h-player-markets');
    if(!head||!dec||!body)return false;
    t.innerHTML=cardHeadHtml(r,watched)+marketsHtml(list,r);
    const [nHead,nNav]=t.content.children, h3=head.querySelector('#hub-card-title'), n3=nHead.querySelector('#hub-card-title');
    const p=head.querySelector('.h-card-id>p:not(.v3p-who)'), np=nHead.querySelector('.h-card-id>p');
    if(!h3||!p||h3.firstChild?.data!==n3.firstChild.data||!h3.querySelector('span')||['.h-share','.h-star'].some(q=>!head.querySelector(q)!==!nHead.querySelector(q)))return false;
    const h=h3.querySelector('span'), nh=n3.querySelector('span');if(h.textContent!==nh.textContent)h.textContent=nh.textContent;
    if(p.innerHTML!==np.innerHTML)p.innerHTML=np.innerHTML;
    for(const q of ['.h-share','.h-star']){const b=head.querySelector(q),nb=nHead.querySelector(q);if(!b)continue;attrsOf(b,nb);if(q==='.h-star'&&b.textContent!==nb.textContent)b.textContent=nb.textContent;}
    if(!nNav)nav?.remove();
    else if(!nav)(own('.v3p-lead')||head).after(nNav);
    else{
      const a=[...nav.children],b=[...nNav.children];
      b.forEach((x,i)=>{const y=a[i];if(!y)nav.append(x);else{attrsOf(y,x);if(y.innerHTML!==x.innerHTML)y.innerHTML=x.innerHTML;}});
      a.slice(b.length).forEach(x=>x.remove());
    }
    writeDecision(dec,decisionHtml(r));
    const pick=$('hub-card-line');if(pick&&pick.value!==key(r))pick.value=key(r);
    for(const b of box.querySelectorAll(':scope>.h-card-tabs [role=tab]')){const on=b.dataset.id===H.cardTab;b.setAttribute('aria-selected',String(on));b.tabIndex=on?0:-1;}
    body.setAttribute('aria-labelledby','hub-tab-'+H.cardTab);
    if(!H.cardWait)write(body,tabHtml(r));   /* waiting for this prop's results: the old ones are out of sight (data-v3wait), never under its name */
    return true;
  }
  function paintDetail() {
    const box=$('hub-detail'),r=rec(H.detail);if(!box||!cardOpen())return;
    if(!r){
      // A removed offer has no row to render. Never leave the previous Add button active.
      if(H.detailIssue==='removed'){closeCard();C.say(researchMessage('removed'));}
      return;
    }
    if(C.started(r)||expiredOffer(r)){closeCard();return;}
    noteGameClocks([r.event.start_utc,r.event.lock_utc]);
    if(box.__appClosing)return;  /* iPhone Back is already taking this card offscreen */
    if(H.detailDoc?.record?.scout?.alternate_until!=null||H.detailDoc?.record?.scout?.exchange_until!=null||H.detailDoc?.record?.scout?.donor_until!=null)C.formExpiry(H.detailDoc.record,H.detailDoc);
    if(H.detailDoc?.record?.history_until!=null)C.periodHistory(H.detailDoc.record,H.detailDoc);
    if(H.detailState!=='loading')H.cardWait=false;
    const restoreFocus=focusAfter(box), body=$('hub-card-body'), wasTab=box.dataset.tab, wasId=box.dataset.id, stays=wasTab===H.cardTab&&(wasId===H.detail||box.__card===cardWho(r)), top=body&&stays?body.scrollTop:0, outer=stays?box.scrollTop:0;
    const lineRef=wasTab==='lines'&&H.cardTab==='lines'&&wasId===H.detail?(box.querySelector('.h-line-shop [data-hub="detail-line"][aria-busy="true"]')||box.querySelector('.h-line-shop [data-hub="detail-line"][aria-pressed="true"]')):null;
    const lineAnchor=lineRef?{id:lineRef.dataset.id,y:lineRef.getBoundingClientRect().top,left:lineRef.closest('.h-scroll-x')?.scrollLeft||0}:null;
    if(SWITCH()){if(H.propSeen?.who!==cardWho(r))H.propSeen={who:cardWho(r),ids:{}};H.propSeen.ids[r.market.stat+'|'+r.market.period]=key(r);}
    const playerMarkets=marketStrip(r);
    const watched=starred(r);
    if(SWITCH())box.__hold?.();   /* where the member is in the card, before anything moves */
    const who=cardWho(r), inPlace=SWITCH()&&box.__card===who&&patchCard(box,r,playerMarkets,watched);
    if(!inPlace){
    const decision=decisionHtml(r);
    box.innerHTML=`${cardHeadHtml(r,watched)}
      ${marketsHtml(playerMarkets,r)}
      <div class="h-decision" id="hub-decision" role="group" aria-label="Your pick">${decision}</div>
      <div class="h-card-tabs" role="tablist" aria-label="Player research">${CARD_TABS.map(([t,l])=>`<button role="tab" id="hub-tab-${t}" data-hub="card-tab" data-id="${t}" aria-selected="${H.cardTab===t}" aria-controls="hub-card-body" tabindex="${H.cardTab===t?0:-1}">${l}</button>`).join('')}</div>
      <div class="h-card-body" id="hub-card-body" role="tabpanel" aria-labelledby="hub-tab-${H.cardTab}" tabindex="0">${tabHtml(r)}</div>`;
    box.__card=who;H.cardWait=false;
    $('hub-decision').__h=decision;$('hub-card-body').__h=null;
    }
    box.dataset.tab=H.cardTab;box.dataset.id=H.detail;
    // Use only the document accepted by researchRead for this open card. A hover
    // or rejected revision of the same offer can also reach the fetch observers.
    if(V3UI()){
      const model={pid:r.player.id,doc:H.detailState==='ready'?H.detailDoc:null,row:r,offerAge:age};
      if(SWITCH()){model.card=who;model.rec=r;model.wait=!!H.cardWait;}
      if(window.ScoutResearch){
        const same=x=>x.sport===r.sport&&x.event.id===r.event.id&&playerId(x)===playerId(r)&&
          (x.player.group||r.player.group||x.player.id==null||r.player.id==null||String(x.player.id)===String(r.player.id));
        const current=new Map(), peers=[], proof=window.scoutCardUI?.lines;
        for(const list of [H.records,H.extraRecs||[]])for(const x of list){
          if(same(x)&&!C.started(x)&&!unavailableReason(x)&&currentCardOption(x,r))current.set(key(x),x);
          if(r.pp_card_pair&&x.pp_card_pair&&proof?.pairedCard?.(x,r,C.serverNow())&&
              !C.started(x)&&!unavailableReason(x)) {
            noteDeadline(Math.min(proof.end(x,C.serverNow()),x.pp_card_pair[2],r.pp_card_pair[2]));
            peers.push(x);
          }
        }
        model.member=R.me?.member;
        model.features=R.me?.features||{};
        model.api=(path,mode)=>api(path,undefined,undefined,mode);
        model.trackBook=body=>api('card-track',body).then(d=>{C.loadMine(true);return d;});   /* bl-1222: one sportsbook pick */
        model.mineMember=()=>R.me?.member;
        model.mine=()=>model.member===R.me?.member?(currentMine()?.receipts||[]):[];
        model.ensureMine=()=>model.member===R.me?.member&&!currentMine()&&T.mineState!=='loading'?C.loadMine():Promise.resolve();
        model.usual=()=>PX().lvu?.(model.doc?.record||r,model.doc);
        model.now=C.serverNow;
        model.ppCardPeers=myBooks(peers);
        model.markets=myBooks([...current.values()],r);
        model.offers=model.markets.filter(x=>x.market.stat===r.market.stat&&x.market.period===r.market.period);
        if(window.scoutPolish0101!==false){
          const best=bestOf(r), stdBooks=new Set(best?.bk||[]);
          for(const x of model.offers){if(!x.market?.line_type||x.market.line_type==='standard')stdBooks.add(x.offer?.platform);}
          model.books=Math.max(best?.n||0,stdBooks.size,1);
          model.hasOther=model.offers.some(x=>!!x.market?.line_type&&x.market.line_type!=='standard');
        }else{
          model.books=bestOf(r)?.n||0;                               /* how many books the board says list it: the Lines block keeps their room while it is read */
        }
      }
      box.querySelector('.h-card-head').__v3Card=model;
    }
    if(wasTab===H.cardTab&&(wasId===H.detail||inPlace)){
      $('hub-card-body').scrollTop=top;box.scrollTop=outer;
      if(lineAnchor){
        const keepLine=()=>{
          const row=[...box.querySelectorAll('.h-line-shop [data-hub="detail-line"]')].find(b=>b.dataset.id===lineAnchor.id);
          if(!row)return;
          const rail=row.closest('.h-scroll-x');if(rail)rail.scrollLeft=lineAnchor.left;
          const dy=row.getBoundingClientRect().top-lineAnchor.y;
          if(Math.abs(dy)>0.5)box.scrollTop+=dy;
        };
        keepLine();
        const model=box.querySelector('.h-card-head')?.__v3Card;
        if(model&&!model.restoreLine)model.restoreLine=()=>{delete model.restoreLine;keepLine();};
      }
    }   /* H3: a short phone scrolls the whole card */
    if(H.cardTab==='overview'&&!H.cardWait)drawChart();
    syncPendingLine(box);
    if(SWITCH()){markSwitch();box.__paint?.();aheadSoon(900);}
    restoreFocus();
  }
  /* Board and Genie responses can redraw just part of a card without going through
     paintDetail. Leave the outgoing card intact until iPhone Back finishes. */
  function paintStrip() {
    const el=$('hub-decision'), r=rec(H.detail);
    if(!el||!r||!cardOpen())return;
    if($('hub-detail')?.__appClosing)return;
    const html=decisionHtml(r);
    if(SWITCH()&&el.__h===html)return;
    const restore=focusAfter(el);if(SWITCH())$('hub-detail').__hold?.();
    if(SWITCH())writeDecision(el,html);
    else el.innerHTML=el.__h=html;
    syncPendingLine();restore();
  }
  // Keep the chosen disclosure open when a permission change repaints this question.
  document.addEventListener('toggle',e=>{
    if(e.target?.matches?.('#hub-card-body details.h-guide')&&H.cardTab==='ask')G.guide=e.target.open;
  },true);
  function paintBody() {
    const el=$('hub-card-body'), r=rec(H.detail);
    if(!el||!r||!cardOpen())return;
    if($('hub-detail')?.__appClosing)return;
    const restore=focusAfter(el), had=document.activeElement?.id==='hub-ask-q';
    el.innerHTML=el.__h=tabHtml(r);
    if(H.cardTab==='overview')drawChart();
    syncPendingLine();
    restore();if(had)$('hub-ask-q')?.focus({preventScroll:true});
  }
  /* "On slip ✓" shows where the pick is: the slip column on desktop, the Slip tab on phone. Remove lives in the slip itself. */
  function revealSlip(r) {
    const just=T.justAdded;if(just&&just.key===r.key&&just.book===r.offer.platform&&(Date.now()-just.at<700||T.press>just.press&&T.press-just.press<700))return;   /* the second half of a double tap: by the clock, or by the finger when the page was busy between the two */
    const leg=T.legs.find(l=>l.key===r.key&&l.book===r.offer.platform);
    if(!DESKTOP.matches||H.section==='studio'){if(cardOpen())closeCard(false);H.studioTab='slip';section('studio');}
    const box=H.section==='studio'?$('hub-studio-body'):$('hub-slip-content');
    const el=leg&&box?.querySelector(`[data-u="leg-x"][data-id="${CSS.escape(leg.id)}"]`)?.closest('.u-leg');
    if(el){el.scrollIntoView({block:'nearest'});el.classList.add('h-flash');setTimeout(()=>el.classList.remove('h-flash'),1600);}
    C.say(`${r.player.name} is on your slip.`);
  }
  /* My picks: the member's own tracked receipts, pending first, then settled, grouped by the slip they were tracked on.
     Won and lost are counted together; pushes and voids are counted apart. No units, no returns. */
  function currentMine() {
    return R.me?.member && R.me.member===T.mine?.member ? T.mine : null;
  }
  function paintPicks() {
    const box=$('hub-picks-body');if(!box||H.section!=='picks')return;
    // The record tiles and the receipt list always use the same checked page.
    box.__v3Mine=currentMine;
    paintTickets();
    const filters=$('hub-picks-section').querySelector('.h-pick-filters');
    if(!currentMine()){filters.hidden=true;box.innerHTML=C.picksTab();return;}
    const all=T.mine.receipts||[];
    filters.hidden=!all.length;
    if(!all.length){box.innerHTML='<div class="h-empty"><h3>No tracked picks yet</h3><p>Track a slip to save the exact line and chance you saw. Each pick settles here.</p><button data-hub="section" data-id="board">Find a player prop</button></div>';return;}
    const stOf=r=>C.noScore&&C.noScore(r)?'none':r.status;     /* et-1: a started pick no box score carries has no result, it is not pending */
    const list=all.filter(r=>(H.pickSport==='all'||r.sport===H.pickSport)&&(H.pickStatus==='all'||stOf(r)===H.pickStatus));
    const older=T.mine.next_before?`<button class="h-link" data-hub="pick-older"${T.olderBusy?' disabled':''}>Older picks</button> `:'';   /* audit-1215 #40 */
    if(!list.length){box.innerHTML=`<div class="h-empty"><h3>No picks in this view</h3><p>Change the sport or outcome above to see your other tracked picks.</p><button data-hub="pick-clear">Show all picks</button>${older}</div>`;return;}
    const n=st=>list.filter(r=>stOf(r)===st).length, none=n('none'), won=n('hit'),lost=n('miss'),push=n('push'),voids=n('void'),pending=n('pending');
    const parts=[won+lost?`<b>${won}–${lost}</b> won–lost`:'',push?`${push} ${push===1?'push':'pushes'} counted apart`:'',voids?`${voids} void`:'',pending?`${pending} pending`:'',none?`${none} with no result`:''].filter(Boolean);
    const slips=T.mine.slips||[], ids=new Set(slips.map(t=>t.slip_id));
    const groups=slips.map(t=>({t,legs:list.filter(r=>r.slip_id===t.slip_id)})).filter(g=>g.legs.length);
    const loose=list.filter(r=>!ids.has(r.slip_id));
    if(loose.length)groups.push({t:null,legs:loose});
    const card=({t,legs})=>{
      const c=st=>legs.filter(r=>stOf(r)===st).length, bits=[c('hit')&&`${c('hit')} won`,c('miss')&&`${c('miss')} lost`,c('push')&&`${c('push')} ${c('push')===1?'push':'pushes'}`,c('void')&&`${c('void')} void`,c('pending')&&`${c('pending')} pending`,c('none')&&`${c('none')} with no result`].filter(Boolean).join(' · ');
      const head=t?`${esc((C.PLATFORMS[t.platform]||{}).label||legs[0].platform_label||t.platform)}${t.entry_type?` · ${esc(String(t.entry_type).replace(/^./,x=>x.toUpperCase()))}`:''}`:'Other tracked picks';
      return `<section class="h-picks-group"><header><h4>${head}</h4><span>${t?`Tracked ${esc(when(t.tracked_at))} · `:''}${esc(bits)}</span></header>${legs.map(C.receiptHtml).join('')}</section>`;
    };
    const open=groups.filter(g=>g.legs.some(r=>stOf(r)==='pending')), done=groups.filter(g=>!g.legs.some(r=>stOf(r)==='pending'));
    box.innerHTML=`<p class="h-pick-summary">Your tracked picks: ${parts.join(' · ')}</p>
      ${open.length?`<section class="h-picks-part"><h3>Pending <span>${open.length} ${open.length===1?'slip':'slips'}</span></h3>${open.map(card).join('')}</section>`:''}
      ${done.length?`<section class="h-picks-part"><h3>Settled <span>${done.length} ${done.length===1?'slip':'slips'}</span></h3>${done.map(card).join('')}</section>`:''}
      <p class="h-picks-foot">${older}${RECORD?'<button class="h-link" data-hub="section" data-id="record">Public Record →</button>':''}</p>`;
  }
  /* Slips page: three tabs. My slip (the working draft) is the default; Auto-build holds the generator; Tracked holds past slips */
  function paintStudio() {
    const box=$('hub-studio-body');if(!box||H.section!=='studio')return;
    const sec=$('hub-studio-section');
    sec.querySelectorAll('[data-hub="studio-tab"]').forEach(b=>{const on=b.dataset.id===H.studioTab;b.setAttribute('aria-selected',String(on));b.tabIndex=on?0:-1;});
    sec.querySelectorAll('[data-studio-panel]').forEach(p=>{p.hidden=p.dataset.studioPanel!==H.studioTab;});
    sec.dataset.panel=H.studioTab;
    const a=document.activeElement,u=box.contains(a)?a.dataset.u:null,id=u?a.dataset.id:null;
    box.innerHTML=C.slipTab().replace('data-u="tab" data-id="picks">View receipts','data-hub="receipts">View in My picks');
    if(!T.legs.length&&!T.tracked)box.innerHTML='<div class="h-empty"><h3>Your slip is empty</h3><p>Choose a prop from any sport, review the line, then add your side. Or let Auto-build make slips for you.</p><div class="h-empty-acts"><button data-hub="section" data-id="board">Browse player props</button><button data-hub="studio-tab" data-id="build">Auto-build slips</button></div></div>';
    if(u)box.querySelector(`[data-u="${CSS.escape(u)}"]${id==null?'':`[data-id="${CSS.escape(id)}"]`}`)?.focus({preventScroll:true});
    if($('hub-slip-history'))$('hub-slip-history').innerHTML=C.picksTab();
    $('hub-studio-tab-n').textContent=String(T.legs.length);
    paintSync();
  }
  /* launch 2.11: without a signal nothing reaches the account, so the line does not say it did; its dot is amber while something waits */
  function paintSync() {
    const el=$('hub-studio-sync');if(!el)return;
    const offline=launched('slip')&&navigator.onLine===false;
    setText(el,offline?`Saved on this ${matchMedia('(max-width: 700px)').matches?'phone':'device'} · syncs when you are back online`:T.saveFail?'Sync failed. Your changes are saved on this device.':T.pending||T.saving?'Saving your changes…':'Saved to your account · available on your other devices');
    if(launched('slip'))el.toggleAttribute('data-wait',offline||!!T.saveFail);
  }
  for(const k of ['online','offline'])window.addEventListener(k,paintSync);
  function generationOptions(sports){
    return Object.assign({platform:$('hub-generation-book').value,count:Number($('hub-generation-slips').value),size:Number($('hub-generation-count').value),entryType:$('hub-generation-type').value,
        mix:$('hub-generation-mix').value,games:$('hub-generation-games').value,noRepeatProps:$('hub-generation-repeats').value!=='allow',noRepeatPlayers:$('hub-generation-repeats').value==='players',lines:$('hub-generation-lines').value,
        research:sports.some(s=>s==='nba'||s==='nfl'),side:$('hub-generation-side').value,awpHs:cleanAwpHs($('hub-generation-awphs')?.value),sports},bmOptions());
  }
  /* narrow (genieBuild): {said, test, top, ask}: with a test, only the board's lines that pass it are offered to the builder (generate-view). -> {ok, said} */
  async function generate(narrow) {
    if(!narrow||typeof narrow!=='object')narrow=null;
    if(H.generating)return {ok:false,said:'A build is running. Wait for it to finish.'};
    H.generating=true;H.bmOther='';
    const button=$('hub-generate'), status=$('hub-generation-status');
    button.disabled=true;button.textContent='Checking live lines…';status.textContent='';$('hub-generation-why').innerHTML='';bmBusyMark(true);
    if(H.bmStars){H.bmStars=false;$('hub-build-note').textContent='';}
    let options=null, dropped='';
    try {
      const sports=[...document.querySelectorAll('#hub-generation-sports input:checked')].map(el=>el.value);
      if(!sports.length)throw new Error('Choose at least one sport.');
      /* the request is what the controls say at the tap: a setting changed while the boards load belongs to the next build */
      options=generationOptions(sports);const off=new Set(H.genMarketsOff), held=!narrow&&GENIE()?H.held:null;
      if(held&&options.mode){dropped=`Your typed words are not part of this build: ${heldSaid(held)}.`;H.held=null;window.dispatchEvent(new CustomEvent('grader:words-dropped',{detail:dropped}));}
      /* a board read in the last ten seconds is not asked for again: the server checks every slip before it is shown, and a line that moved in
         between still brings the boards back once (C.generateBatch) */
      const justRead=b=>{const age=Date.now()-(b?.at||0);return !!b?.at&&!b.error&&!b.refreshFailed&&!b.early&&age>=0&&age<10000;};
      const readBoards=async again=>{
        await Promise.allSettled(sports.map(s=>C.loadBoard(s,again||!justRead(R.boards[s]))));
        H.records=allowed().flatMap(s=>[...R.boards[s].recs.values()]);
        const named=options.mode==='around'&&rec(options.around);       /* its line may have moved since the tap */
        if(options.mode==='around'&&!canAnchor(named))throw new Error(anchorUnavailable);
        if(named){options.modeLabel=bmLeg(named);if(H.bm.around===options.around){H.bm.label=options.modeLabel;generationSummary();}}
      };
      await readBoards(false);
      if(held&&!dropped)narrow=heldNarrow(sports);
      const stats=chosenStats(sports,off);
      if(stats&&!stats.length)throw new Error('Choose at least one market under More filters.');
      if(stats)options.stats=stats;
      await bmReady(options.mode);
      const build=async()=>{
        const pool=H.records.filter(r=>sports.includes(r.sport)&&!unavailableReason(r)&&!C.started(r)), told=text=>{status.textContent=text;};
        return narrow?.test?narrowBatch(pool,options,narrow,told):C.generateBatch(pool,options,told,await C.trackedProps());
      };
      let batch;
      try{batch=await build();}catch(e){
        if(e.status!==503||e.doc?.code!=='lines_changed')throw e;
        /* the lines moved while it was built: the same build once more on the boards as they are now. Once only, each one is a build of its own */
        status.textContent='Lines moved. Building again…';
        await readBoards(true);
        batch=await build();
      }
      const say=dropped||narrow?.said;
      if(say&&batch.slips.length){batch.said=[say,batch.said].filter(Boolean).join(' ');batch.note=[say,batch.note].filter(Boolean).join(' ');}
      H.bmOther=batch.otherApp||'';
      if(!batch.slips.length){$('hub-generation-why').innerHTML=eligibilityHtml(batch,options,true);throw new Error(batch.note||'No combinations passed recheck. Widen your settings.');}
      H.batch=batch;H.batchMine=true;H.batchSaved=false;H.batchCheck={};H.batchMsg={};H.genFailed=false;paintBatch();
      await saveBatch();
      status.textContent=`${batch.slips.length} of ${options.count} ${options.count===1?'slip':'slips'} generated and rechecked. ${batch.note||'Review them below; your slip is unchanged.'}`;
      return {ok:true,said:status.textContent};
    } catch(e){
      /* R1 2026-11-30 (owner default, replaces T2's clear): a failed run keeps the earlier batch on screen with its own status and a line
         saying this run did not finish, so a reload never brings it back looking current; nothing saved is deleted */
      const kept=!!H.batch?.slips?.length;
      const said=e.status===503&&e.doc?.code==='lines_changed'?'Lines changed during the final check. Tap Generate slips for current lines.'
        :e.status===429?'You have built a lot of batches in the last minute. Wait a minute, then try again.'
        /* the server's own sentence when it gave one; a build that ran past the wait says that, not that offers could not be verified */
        :e.status&&typeof e.doc?.error==='string'&&e.doc.error.length<=160&&/^[A-Z]/.test(e.doc.error)?e.doc.error+' Your draft was kept.'
        :['AbortError','TimeoutError'].includes(e.name)?'The build took longer than 45 seconds, so Grader stopped waiting. Nothing was built and your draft was kept. Try again in a moment.'
        :e.status||e.name==='TypeError'?'Could not verify current offers. Your draft was kept. Try again.':e.message;
      status.textContent=said+(kept?' Your earlier batch stays below with its status.':'');
      /* a phone's bar shows one line of it: the whole reason is in the form too */
      const why=$('hub-generation-why');if(why&&!why.querySelector('.h-elig-short'))why.insertAdjacentHTML('afterbegin',`<p class="h-elig-short h-gen-said">${esc(said)}</p>`);
      /* a pick named on the other app is refused before any counting, so its one-tap way back is offered here */
      if(why&&options?.mode==='around'&&!why.querySelector('.h-gen-fix')&&String(options.around).split('|')[1]!==options.platform)why.insertAdjacentHTML('beforeend',bmFixHtml({blocked:'platform'},options));
      H.genFailed=kept;paintBatch();return {ok:false,said:status.textContent};}
    finally{H.generating=false;bmBusyMark(false);button.disabled=false;button.textContent='Generate slips';}
  }
  /* highest chance first starts with the best line of each match and looks wider only when the final checks leave the batch short */
  async function narrowBatch(pool,options,narrow,progress) {
    const tracked=await C.trackedProps();let best=null,tried=0;
    for(let wide=narrow.top?0:2;wide<3;wide++){
      const rows=genieRows(pool,options,narrow,wide);
      if(rows.length<options.size||rows.length===tried)continue;
      tried=rows.length;
      const sports=[...new Set(rows.map(r=>r[0]))];
      if(options.mix==='mixed'&&sports.length<2)throw new Error(`Only ${SPORTS[sports[0]]} has lines for that right now. A mixed-sport slip needs two sports.`);
      let batch;
      try{batch=await C.generateBatch([],{...options,sports,...(narrow.ask?{genie:narrow.ask}:{})},progress,tracked,rows);}
      catch(e){if(best?.slips.length)break;throw e;}
      if(!best||batch.slips.length>best.slips.length)best=batch;
      if(best.slips.length>=options.count)break;
    }
    if(!best)throw new Error(`Fewer than ${options.size} graded standard lines fit that request on ${C.PLATFORMS[options.platform].label} right now. Ask for less, or fewer picks.`);
    return best;
  }
  async function saveBatch() {
    const batch=H.batch;                                     /* the batch on screen at the tap, whatever arrives meanwhile */
    try {
      for(let attempt=0;attempt<3;attempt++) {
        const state=await api('state');
        if(H.batch!==batch)return;
        try {await api('state',{rev:state.rev,studio:batch});if(H.batch===batch)H.batchSaved=true;break;}
        catch(e){if(e.status!==409||attempt===2)throw e;}
      }
    } catch(e){if(H.batch===batch)H.batchSaved=false;}
    if(H.batch===batch)paintBatch();
  }
  /* R1 2026-11-30: a saved batch reads Current / Needs recheck / Partly started / Historical (C.batchStatus: the server's clock, the saved
     start times, this page's boards and this visit's recheck answers - never a new request). Chances and payouts are labelled as the values
     at generation once the batch is not current; a slip with a started pick cannot be opened, and Generate a fresh batch is one click. */
  const BATCH_STATE={current:'Current',needs_recheck:'Needs recheck',partly_started:'Partly started',historical:'Historical'};
  H.batchCheck={};H.batchMsg={};H.batchTimer=0;
  const typeLabel=s=>(C.PLATFORMS[s.platform]?.types.find(t=>t[0]===s.entry_type)||[])[1]||s.entry_type;
  function batchWhy(st,b){
    const at=b.built_at||b.created_at;
    if(st.state==='historical')return 'Every game in this batch has started. It stays here for your reference; none of its slips can be opened.';
    if(st.state==='partly_started')return `${st.started} of ${st.total} picks have started. A slip with a started pick cannot be opened; the others are rechecked before they open.`;
    if(st.state==='current'){
      const fromView=String(b.note||'').match(/^(Props|Form|Line gaps|Community|Model vs\. market) · \d+ lines reviewed\./);
      return (fromView?fromView[0]+' ':'')+'Built from the board at '+when(at)+'. We recheck each slip when you open it.'+(b.said?' '+b.said:'');      /* gen-1: a ticked sport that came up short, said where the batch is read */
    }
    const moved=Object.values(st.legs).filter(l=>!['started','unchanged','unknown'].includes(l.state)).length;
    if(moved)return `${moved} ${moved===1?'pick has':'picks have'} changed since generation. Each slip is rechecked before it opens.`;
    if(!b.built_at)return 'Saved before batches recorded the server build time. Each slip is rechecked before it opens.';
    return 'Generated more than 10 minutes ago. Each slip is rechecked before it opens.';
  }

  /* 2026-11-30 (QoL 2): why the batch has the legs it has. pool.stages counts the member's platform's legs stage by stage on the
     server (counts the pool build already made); a stage that removed nothing is not listed. When fewer slips came back than asked,
     the first line says exactly what is short and how many more legs, props or matches the asked batch needs. */
  const STAGE_WORDS={
    readable:{invalid:'that could not be read from the feed'},
    eligible:{weak_signal:'below the Auto-build evidence threshold',held:'with the grade held',contained:'with the letter held',feed:'on a delayed book feed',started:'starting within 2 minutes',side:'where the book does not offer Grader’s side',
      settle:'that cannot be settled',chance:'with no published chance',degenerate:'with a projection far from the line',team:'with no team on the feed',grade:'graded below the slip cut',zero_signal:'from a market Auto-build leaves out',sharp_disagree:'where sportsbook prices disagree with Grader’s side',role_change:'headshot lines of a player who just changed role',
      stake:'with no CS2 stake',no_stake:'without a model stake',research:'from a sport not ticked',invalid:'that could not be read',platform:'not on a pick’em book',sport:'from an unsupported sport'},
    trackable:{no_forecast:'with no saved forecast to track',settle:'that cannot be settled'},
    fresh:{feed:'from a source not refreshed in the last 2 minutes',stale:'from a source past its refresh limit'},
    filters:{mode_soon:'starting after your time window',mode_watch:'not on your watchlist',mode_game:'from other games',started:'starting within 2 minutes',research:'from a sport not ticked',side:'outside your Over / Under choice',market:'outside your markets',
      excluded:'left out after a failed recheck',awp_hs:'AWPer headshot lines'},
    ev:{not_positive:'with no positive expected value'},
    line_rule:{line_rule:genAll()?'goblin or demon lines':'goblin or demon lines (your line rule)'}};
  function shortLine(b,o){
    const e=b.pool?.eligible, got=(b.slips||[]).length, want=o.count||0, size=o.size||0;
    if(!got&&b.said)return esc(b.said);
    if(!e||!e.need||got>=want)return '';
    const lab=esc(C.PLATFORMS[o.platform]?.label||'this platform');
    if(!o.games||o.games!=='stacks'){if(e.matches<e.need.matches){const m=e.need.matches-e.matches;
      return `A ${size}-pick slip needs ${size} different matches; the eligible legs on ${lab} come from ${e.matches}. ${m} more ${m===1?'match':'matches'} with an eligible leg ${m===1?'is':'are'} needed.`;}}
    if(o.noRepeatPlayers)return num(e.players)&&e.players<e.need.legs
      ?`These ${want} slips need ${e.need.legs} different players. ${e.players} ${e.players===1?'player qualifies':'players qualify'} on ${lab}.`:'';
    if(o.noRepeatProps&&e.props<e.need.legs){const m=e.need.legs-e.props;
      return `${want} slips of ${size} picks without repeated props need ${e.need.legs} different props; ${e.props} ${e.props===1?'is':'are'} eligible on ${lab}. ${m} more ${m===1?'prop is':'props are'} needed for the full batch.`;}
    if(e.legs<size){const m=size-e.legs;return `A ${size}-pick slip needs ${size} eligible legs; ${e.legs} ${e.legs===1?'is':'are'} eligible on ${lab}. ${m} more ${m===1?'leg is':'legs are'} needed.`;}
    return '';
  }
  /* ua-1: with every Grader side staked on the board (records carry units_model), a leg Auto-build leaves out for its stake still
     shows 0.5U - the reason names the model's own stake. SCOUT_UNITS_ALL=0: the old words. */
  const UA_STAGE_WORDS={eligible:{stake:'the CS2 model holds at 0 units'}};
  const stageWord=(key,k)=>((H.records.some(r=>r.scout&&'units_model' in r.scout)&&UA_STAGE_WORDS[key]?.[k])||(STAGE_WORDS[key]||{})[k]||k.replace(/_/g,' '));
  function eligibilityHtml(b,o,short){
    const st=b.pool?.stages;if(!Array.isArray(st)||!st.length)return '';
    const rows=st.filter(x=>x.key==='source'||Object.keys(x.dropped||{}).length).map(x=>{
      const why=Object.entries(x.dropped||{}).filter(([,n])=>n>0).map(([k,n])=>`${esc(n)} ${esc(stageWord(x.key,k))}`).join(' · ');
      return `<li><span>${esc(x.label)}</span><b class="sc-num">${esc(x.kept)}</b>${why?`<small>Left out: ${why}</small>`:''}</li>`;}).join('');
    const e=b.pool?.eligible, line=!short?'':o.mode?esc(b.note||''):shortLine(b,o), fix=short&&o.mode&&BM()?bmFixHtml(b,o):short&&U9A()?deadEnd1209(b,o):'';
    const head=e?`${esc(e.legs)} eligible ${e.legs===1?'leg':'legs'} · ${esc(e.props)} ${e.props===1?'prop':'props'} · ${esc(e.matches)} ${e.matches===1?'match':'matches'}`:'Eligible legs';
    return `<details class="h-elig"${short?' open':''}><summary>${head}</summary>${line?`<p class="h-elig-short">${line}</p>`:''}${fix}<ol class="h-elig-stages">${rows}</ol><p class="h-elig-note">Counts are for ${esc(C.PLATFORMS[o.platform]?.label||'')} across the ticked sports. Widening a filter adds legs${genAll()?'':'; no leg is added just to fill a slip'}.</p></details>`;
  }
  /* ui-1209 (audit 2026-12-09: 24 of 73 live setting combinations came back with 0 slips, every one a real board limit - CS2 had 3
     PrizePicks matches for a 4-6 pick slip while Underdog had 5; no tennis on PrizePicks, no soccer on Underdog): a short batch offers
     the member's own settings that the server's counts say can fill it - fewer picks per slip, the other platform, repeats allowed.
     One click sets that control and generates again; nothing else changes and no leg is added to fill a slip. */
  function deadEnd1209(b,o){
    const e=b.pool?.eligible;if(!e||!e.need||!C.PLATFORMS[o.platform])return '';
    const size=Number(o.size)||0, stacks=o.games==='stacks', min=o.entryType==='flex'?3:2, acts=[];
    const room=x=>Math.min(stacks?x.legs:Math.min(x.legs,x.matches),o.noRepeatPlayers&&num(x.players)?x.players:Infinity);
    const distinct=x=>o.noRepeatPlayers?x.players:x.props;
    const fit=Math.min(room(e),6);
    if(fit<size&&fit>=min)acts.push([`size:${fit}`,`Build ${fit}-pick slips`,`${fit} ${stacks?'eligible legs':'matches with an eligible leg'} on ${C.PLATFORMS[o.platform].label}`]);
    const x=e.other, xl=x&&C.PLATFORMS[x.platform];
    if(xl&&!(stacks&&x.platform!=='underdog')&&!(o.mix==='mixed'&&x.platform==='underdog')){
      const ok=room(x)>=size&&(!o.noRepeatProps||distinct(x)>distinct(e)), more=room(x)>room(e)||(o.noRepeatProps&&distinct(x)>distinct(e));
      if(ok&&more)acts.push([`platform:${x.platform}`,`Build on ${xl.label}`,`${x.matches} ${x.matches===1?'match':'matches'} · ${x.legs} eligible ${x.legs===1?'leg':'legs'} there`]);
    }
    if(o.noRepeatProps&&distinct(e)<e.need.legs&&room(e)>=size)acts.push(['repeats:allow','Allow repeats across slips','Picks may appear in more than one slip']);
    if(!acts.length)return '';
    return `<div class="h-gen-fix"><span class="h-gen-fix-h">Ways to fill this batch</span>${acts.map(([id,t,s])=>`<button class="h-gen-act" data-hub="gen-fix" data-id="${esc(id)}"><b>${esc(t)}</b><small>${esc(s)}</small></button>`).join('')}</div>`;
  }
  async function genFix(id,el){
    if(bmBusy())return;
    const [k,v]=String(id||'').split(':'), o=H.batch?.options;
    /* a button on the batch changes that batch: its own settings first (after a reload the controls show the defaults) */
    if(o&&o.source!=='ev'&&el?.closest?.('#hub-generated')&&!await applyBatch(o))return;
    if(BM()&&bmFix(k,v))return;
    const set=(sel,val)=>{const el=$(sel);if(!el)return false;const w=String(val);if(![...el.options].some(x=>x.value===w&&!x.disabled))return false;
      if(el.value!==w){el.value=w;setQuiet(el);}return true;};
    const ok=k==='size'?set('hub-generation-count',v):k==='platform'?C.PLATFORMS[v]&&set('hub-generation-book',v):k==='repeats'?set('hub-generation-repeats','allow'):k==='norepeat'?set('hub-generation-repeats','none'):k==='unique-players'?set('hub-generation-repeats','players'):false;
    if(!ok)return;
    $('hub-generate')?.scrollIntoView?.({block:'nearest'});
    return generate();
  }
  /* ui-1209: each sport box shows how many lines that sport has open on PrizePicks and Underdog now (the page's own loaded boards;
     nothing until a board is read). LoL with 0 lines was ticked by default on the live audit day: the count says so before Generate. */
  /* audit-ev-1210: the live audit saw the Source updates line leave NBA / NFL lines out of slips while these boxes still printed
     thousands of lines. Each box now counts what THIS request can use - the selected platform's open lines from a feed the server
     calls current (sourceDelays' own rule) - and the board's research inventory (every open pick'em line) apart, only when it differs. */
  /* a sport's box is put away only when this app is known to have no open line there: by its own board, or, while that is not read, by the
     light line check. Not read yet, still starting or failed is not empty (data-empty, read by the page's own script), and neither is a read
     board whose feed for this app is starting, late or failed: its lines are not current, which is not the same as none. The line check counts
     when it was at most two minutes old as Auto-build came on screen (genSince), and an older one until the answer to the new check is here: a box
     does not come back by itself while the page is open. */
  const feedUnknown=(b,plat)=>!!b.refreshFailed||!['ok','empty'].includes(b.feeds?.[plat]?.state||'ok');
  let genSince=0;
  function genEmpty(s,plat){
    const b=R.boards[s],h=slateHints.get(s);
    if(b?.at&&!b.error&&!b.early){for(const r of b.recs.values())if(r.offer?.platform===plat&&!C.started(r)&&!unavailableReason(r))return false;return !feedUnknown(b,plat);}
    return !!h&&!h.warming&&(genSince-h.at<120000||hintBusy.has(s))&&!h.books.includes(plat);
  }
  /* Auto-build opened, or back in view: which apps have lines in the sports this page has not read, by the board's own light check. Two at a time (readHint),
     each sport at most once a minute, never repeated by a timer; an answer that does not come leaves the box as it is. */
  const genHintAt=new Map();
  function genHints(){
    if(!isOpen()||document.hidden||H.section!=='studio'||H.studioTab!=='build')return;
    genSince=Date.now();
    for(const s of allowed()){
      const b=R.boards[s],began=Date.now();
      if(!b||b.busy||(b.at&&!b.error)||b.retryAt>began||hintBusy.has(s)||hintFailures.get(s)?.at>began||began-Math.max(slateHints.get(s)?.at||0,genHintAt.get(s)||0)<60000)continue;
      hintBusy.add(s);genHintAt.set(s,began);
      readHint(s,()=>!isOpen()||H.section!=='studio'||b.busy||(b.at&&!b.error)?null:api('sport-lines?sport='+encodeURIComponent(s)))
        .then(d=>{if(d?.sport===s&&Array.isArray(d.books)&&!d.warming)slateHints.set(s,{books:d.books,at:began});}).catch(()=>{})
        .finally(()=>{hintBusy.delete(s);slipsBoardCame();if(H.section==='board')refreshHints();});      /* back on the board before its turn came: the board's own check, with its own spacing */
    }
    generationSummary();
  }
  document.addEventListener('visibilitychange',genHints);
  function paintGenCounts(){
    H.genOpen={};
    const app=$('hub-generation-book')?.value;
    document.querySelectorAll('#hub-generation-sports label').forEach(lab=>{const x=lab.querySelector('input'),none=!!x&&genEmpty(x.value,app);
      if(none!==lab.hasAttribute('data-empty')){if(none)lab.setAttribute('data-empty','true');else lab.removeAttribute('data-empty');}});
    if(!U9A())return;
    const plat=$('hub-generation-book')?.value,pl=C.PLATFORMS[plat]?.label||'',long=[],box=$('hub-generation-sports');
    document.querySelectorAll('#hub-generation-sports label').forEach(lab=>{
      const x=lab.querySelector('input');if(!x)return;const b=R.boards[x.value];let n=lab.querySelector('.h-gen-n');
      if(!b||!b.at||b.error||!b.recs){if(n)n.remove();return;}
      const late=new Set(Object.entries(b.feeds||{}).filter(([,f])=>f&&FEED_LATE.has(f.state)).map(([k])=>k));
      const open=[...b.recs.values()].filter(r=>C.PLATFORMS[r.offer?.platform]&&!C.started(r)&&!unavailableReason(r));
      const c=open.filter(r=>r.offer.platform===plat&&!late.has(plat)).length,inv=open.length;
      if(!c&&feedUnknown(b,plat)){if(n)n.remove();return;}      /* not read is not 0 */
      H.genOpen[x.value]=c;
      if(!n){n=document.createElement('small');n.className='h-gen-n';(lab.querySelector('span')||lab).appendChild(n);}
      /* gen-1: the newer sports' boxes say it short, so two or three fit a phone's row and the page stays as calm as with seven sports */
      const brief=genAll()&&!!R.me.features?.new_sports?.[x.value];
      const t=brief?`${c.toLocaleString()} open`:`${c.toLocaleString()} open on ${pl}`+(inv!==c?` · ${inv.toLocaleString()} on the board`:'');
      if(n.textContent!==t)n.textContent=t;n.dataset.zero=String(c===0);
      if(genAll()&&!brief)long.push([lab,n,`${c.toLocaleString()} open`,`${c.toLocaleString()} open on ${pl}`]);
      n.title=inv!==c?`${c.toLocaleString()} ${c===1?'line':'lines'} this request can use now; ${inv.toLocaleString()} open pick'em ${inv===1?'line':'lines'} on the ${SPORTS[x.value]||x.value} board for research.`:brief?`${c.toLocaleString()} open on ${pl}`:'';
    });
    /* a box wider than the phone's row (320 px) says it short as well; the whole count stays in its title */
    if(box?.clientWidth)long.filter(([lab])=>lab.offsetWidth>box.clientWidth).forEach(([,n,t,whole])=>{n.textContent=t;n.title=n.title||whole;});
  }
  /* the batch's own market filter, by the labels its legs and the loaded boards carry */
  function statsText(b){
    const st=Array.isArray(b.options?.stats)?b.options.stats:[];if(!st.length)return '';
    const lab=new Map(marketList(b.options.sports||[]).map(m=>[m.k,m.label]));
    (b.slips||[]).forEach(s=>s.legs.forEach(l=>lab.set(`${l.sport}:${l.stat}`,l.stat_label)));
    return ' · Markets: '+esc(st.map(k=>lab.get(k)||k.split(':')[1]).join(', '));
  }
  /* repeated-player exposure and the spread of the all-hit chances at generation: similar quality is a goal, not a promise */
  function exposureHtml(b,withheld){
    const slips=b.slips||[];if(slips.length<2)return '';
    const use=new Map();slips.forEach(s=>s.legs.forEach(l=>{const k=l.sport+'|'+l.player_key;const u=use.get(k)||{n:0,name:l.player};u.n++;use.set(k,u);}));
    const rep=[...use.values()].filter(u=>u.n>1).sort((a,b)=>b.n-a.n||String(a.name).localeCompare(String(b.name)));
    const hits=slips.filter(s=>!s.legs.some(withheld||C.legWithheld||(()=>false))).map(s=>s.all_hit).filter(num);   /* combined-1204: no withheld chance in the range */
    const range=hits.length>1?`All-hit chance at generation runs ${pct(Math.min(...hits))} to ${pct(Math.max(...hits))} across ${hits.length} slips.`:'';
    const who=rep.length?`${rep.length} ${rep.length===1?'player appears':'players appear'} in more than one slip: ${rep.slice(0,6).map(u=>`${esc(u.name)} (${u.n} slips)`).join(', ')}${rep.length>6?` and ${rep.length-6} more`:''}. Different stats on the same player can still depend on the same performance.`
      :'No player appears in more than one slip.';
    return `<p class="h-batch-exposure">${who}${range?' '+esc(range):''}</p>`+(U9A()?exposure1209(b,rep):'');
  }
  /* ui-1209 (audit 2026-12-09, live board, 73 setting combinations): 64% of generated legs were Unders (NFL Underdog 3-pick 19 of 24)
     and with repeats allowed one player sat in all 8 slips (CS2 PrizePicks 3-pick, CS2 Underdog 5-pick, soccer PrizePicks 6-pick).
     The batch says both as counts, and offers the member's own No repeat props in one click. Facts and the member's choice only. */
  /* Member-visible exposure comes only from the final rechecked batch.
     Count slips, not legs: two teammates in the same entry are one game. */
  // Group the frozen legs only. An identical matchup is not enough. Two
  // players must also share the team, stat, scope and direction across slips.
  function teamExposure(b) {
    const slips=b.slips||[], clusters=new Map();
    if(slips.length<2) return [];
    slips.forEach((s,i)=>(s.legs||[]).forEach(l=>{
      const game=l.gen?.group_event||l.event_id, team=typeof l.team==='string'?l.team.trim().replace(/\s+/g,' '):'';
      if(!team||!l.sport||!game||!l.stat||!l.period||!['under','over'].includes(l.side)) return;
      const key=JSON.stringify([l.sport,game,team.toLowerCase(),l.stat,l.period,l.side]);
      const stat=l.stat_label||l.stat, period=l.period_label||l.period;
      const label=[team,(l.side==='under'?'Under':'Over')+' '+stat,String(stat).includes(period)?'':period].filter(Boolean).join(' · ');
      const group=clusters.get(key)||{at:new Set(),label};
      group.at.add(i);clusters.set(key,group);
    }));
    return [...clusters.values()].filter(x=>x.at.size>1).sort((a,b)=>b.at.size-a.at.size||a.label.localeCompare(b.label));
  }
  function teamNotice(b) {
    const rows=teamExposure(b);
    if(!rows.length) return '';
    const first=rows[0], total=b.slips.length, extra=rows.length-1;
    return `<aside class="h-team-exposure" role="note">
      <strong aria-label="${first.at.size} of ${total} slips">${first.at.size}/${total}</strong>
      <div><b>Shared team risk</b><span>${esc(first.label)}</span>
      <small>Slips ${[...first.at].map(i=>i+1).join(', ')} depend on this matchup.${extra?' See '+extra+' more in Batch overlap.':''}</small></div></aside>`;
  }

  function batchCoverage(b) {
    const slips=b.slips||[];
    if(slips.length<2)return '';
    const events=new Map(), players=new Map(), picks=new Map();
    function add(map,key,label,i){
      const group=map.get(key)||{label,at:new Set()};
      group.at.add(i);map.set(key,group);
    }
    let complete=true;
    slips.forEach((s,i)=>(s.legs||[]).forEach(l=>{
      if(!l.sport||!l.player_key||!l.event_id){complete=false;return;}
      const who=[l.sport,l.player_key], game=[l.sport,l.gen?.group_event||l.event_id];
      add(players,JSON.stringify(who),l.player,i);
      add(events,JSON.stringify(game),l.event_label||l.sport.toUpperCase()+' matchup',i);
      if(l.stat&&l.period&&num(l.line)&&l.side){
        const pick=[...who,game[1],l.stat,l.period,l.line,l.side,l.book];
        const label=[l.player,l.side==='under'?'Under':'Over',l.line,l.stat_label||l.stat,l.period_label||l.period].join(' ');
        add(picks,JSON.stringify(pick),label,i);
      }
    }));
    if(!complete)return '';
    const repeated=map=>[...map.values()].filter(x=>x.at.size>1).sort((a,b)=>b.at.size-a.at.size||a.label.localeCompare(b.label));
    const group=(label,rows)=>!rows.length?'':`<section><h4>${label}</h4>${rows.map(r=>{
      const ids=[...r.at].map(i=>i+1);
      return `<div class="h-batch-share"><span>${esc(r.label)}<small>Slips ${ids.join(', ')}</small></span><span class="h-batch-slots" aria-hidden="true">${slips.map((_,i)=>r.at.has(i)?'<i class="on"></i>':'<i></i>').join('')}</span><b>${r.at.size}/${slips.length}</b></div>`;
    }).join('')}</section>`;
    const repeats=repeated(picks), games=repeated(events), people=repeated(players), teams=teamExposure(b);
    const words=(n,s,p=s+'s')=>n+' '+(n===1?s:p);
    const title=[words(players.size,'player'),words(events.size,'match','matches'),words(repeats.length,'repeated pick')].join(' · ');
    const key=b.created_at||b.built_at||'';
    const expanded=!!key&&H.coverageOpen===key;
    const el=$('hub-generated');
    if(el&&!el.dataset.coverageToggle){
      el.dataset.coverageToggle='1';
      el.addEventListener('toggle',ev=>{
        const node=ev.target;
        if(!node.classList?.contains('h-batch-coverage')||!node.isConnected)return;
        H.coverageOpen=node.open?node.dataset.batch:null;
      },true);
    }
    return `<details class="h-batch-coverage" data-batch="${esc(key)}" ${expanded?'open':''}><summary><span>Batch overlap</span><strong>${title}</strong></summary>
      ${repeats.length||people.length||games.length?
        '<p>Read left to right, one bar per slip. Taller bars show where a pick, player or match repeats.</p><div class="h-batch-breakdown">'+
        group('Same team and market',teams)+group('Same pick',repeats)+group('Same player',people)+group('Same match',games)+'</div>':
        '<p>Every slip uses different players and matches.</p>'}
      </details>`;
  }

  function exposure1209(b,rep){
    const slips=b.slips||[],legs=slips.flatMap(s=>s.legs||[]);if(!legs.length)return '';
    const u=legs.filter(l=>l.side==='under').length,o=legs.filter(l=>l.side==='over').length;
    const top=rep[0], all=top&&top.n===slips.length&&slips.length>2;
    const spread=!b.options?.noRepeatPlayers&&b.options?.source!=='ev'&&top;
    return `<div class="h-gen-mix" role="note"><span class="h-gen-sides"><b class="h-gen-u">${u} Under</b><b class="h-gen-o">${o} Over</b><small>across ${legs.length} ${legs.length===1?'pick':'picks'}</small></span>`
      +(top?`<span class="h-gen-top">${all?`<b>${esc(top.name)}</b> is in every slip`:`Most used: <b>${esc(top.name)}</b> in ${top.n} of ${slips.length} slips`}</span>`:'')
      +(spread?`<button class="h-gen-act" data-hub="gen-fix" data-id="unique-players">Rebuild with no repeat players</button>`:'')+'</div>'+batchCoverage(b);
  }
  /* ui-1209: the board record behind a generated leg (the page's own board copy), only while it still shows the line the leg was built on */
  const genRec=l=>{
    const d=C.draftInfo?.(l);
    if(d)return d.withheld?null:d.row;
    const r=R.boards[l.sport]?.recs?.get(C.offerKey(l.book,l.row_id));
    return r&&Number(r.offer.line)===Number(l.line)?r:null;
  };
  /* ui-1209: what the board row says about a generated leg - its letter (or Lean wording), its stake and its bump from the opening line.
     The board's own values; nothing when the leg is withheld now, when Grader's side on the board is not the leg's side, or no row is loaded */
  /* the board row whose grade and stake a made pick prints, or null */
  function readRow(l,withheld){
    if(!U9A()||withheld)return null;
    const r=genRec(l);
    if(!r||!r.scout||r.scout.side!==l.side||r.extra||r.scout.hold||offFact(r))return null;
    // A board allocation expires separately from the quote. Keep the letter for research.
    const s=r.scout;
    if(s.stake_basis==='board'||s.stake_until!=null){
      if(s.no_stake||!num(s.stake_until)||s.stake_until*1000<=C.serverNow())return {...r,scout:{...s,units:null}};
      noteDeadline(s.stake_until*1000);
    }
    return r;
  }
  function legRead1209(l,withheld,research=false){
    const d=C.draftInfo?.(l), term=l.sport!=='cs2'&&!withheld&&d?.term?`<small class="h-gen-stake">${esc(d.term)}</small>`:'';
    const r=readRow(l,withheld);if(!r)return term;
    const s=r.scout, lean=s.letter_held||!s.grade||/^lean$/i.test(String(s.grade).trim()), word=lean?`Lean ${sideWord(l.side)}`:s.grade;
    const chip=`<span class="sc-grade sc-grade--sm${lean?' sc-grade--lean':''}"${!lean&&/^C/.test(s.grade)?' data-tier="c"':''}>${esc(word)}</span>`;
    const own=s.stake_basis==='board'&&s.units==null?null:d?d.stake:s.units, units=SZ.on()&&!(own>0)?(SZ.read(r)?.side===l.side?SZ.of(r):null):own;
    const stake=num(units)?`<small class="h-gen-stake">${units>0&&s.stake_basis==='board'?'Board stake':research?'Pick stake':'Stake'} ${esc(units)}U</small>`:'';
    return `<span class="h-gen-read">${chip}${stake}${term}${bumpHtml(r)}</span>`;
  }
  /* member market filter (2026-11-30): the markets of the ticked sports on the boards this page has loaded; all ticked by default */
  H.genMarketsOff=new Set();
  function marketList(sports){
    const seen=new Map();
    for(const sp of sports){const b=R.boards[sp];if(!b||!b.recs)continue;
      for(const r of b.recs.values()){if(!C.PLATFORMS[r.offer?.platform])continue;const k=`${sp}:${r.market.stat}`;if(!seen.has(k))seen.set(k,{k,sp,label:r.market.stat_label||r.market.stat});}}
    return [...seen.values()].sort((a,b)=>a.sp.localeCompare(b.sp)||String(a.label).localeCompare(String(b.label)));
  }
  function chosenStats(sports,off=H.genMarketsOff){
    if(!off.size)return null;
    const all=marketList(sports);if(!all.length)return null;
    return all.filter(m=>!off.has(m.k)).map(m=>m.k);
  }
  function paintGenMarkets(){
    const box=$('hub-generation-markets-list');if(!box)return;
    const sports=[...document.querySelectorAll('#hub-generation-sports input:checked')].map(el=>el.value), list=marketList(sports);
    box.innerHTML=list.length?list.map(m=>`<label><input type="checkbox" value="${esc(m.k)}"${H.genMarketsOff.has(m.k)?'':' checked'}><span>${sports.length>1?esc(SPORTS[m.sp])+' · ':''}${esc(m.label)}</span></label>`).join('')
      :'<p class="h-muted">Markets appear once the ticked sports’ boards are loaded.</p>';
    paintGenCounts();
  }
  function paintBatch() {
    const box=$('hub-generated');if(!box)return;
    try{paintGenCounts();}catch(e){/* the sport boxes keep their names */}
    clearTimeout(H.batchTimer);
    /* a repaint (the status timer, a recheck answer) keeps keyboard focus on the same control when it is still there */
    const fa=document.activeElement, keep=fa&&box.contains(fa)&&fa.dataset?.hub?`[data-hub="${fa.dataset.hub}"]${fa.dataset.id!=null?`[data-id="${fa.dataset.id}"]`:''}`:fa&&box.contains(fa)&&fa.matches('.h-batch-about>summary')?'.h-batch-about>summary':'';
    const refocus=()=>{if(!keep)return;const el=box.querySelector(keep);if(el&&!el.disabled)el.focus({preventScroll:true});};
    const b=H.batch, slips=b?.slips||[];
    if(!slips.length){box.innerHTML=b?.unreadable?'<div class="h-empty"><h3>An earlier batch could not be read</h3><p>Its slips were saved in an older format. Generate a fresh batch for current lines; your slip stays separate.</p><div class="h-empty-acts"><button data-hub="fresh-batch">Generate a fresh batch</button></div></div>'
      :'<div class="h-empty"><h3>Your generated slips appear here</h3><p>Choose how many slips and how many picks per slip. Your slip stays separate.</p></div>';return;}
    H.batchReads=batchReads();
    const st=C.batchStatus?C.batchStatus(b,undefined,H.batchCheck):{state:'needs_recheck',legs:{},slips:slips.map(()=>({state:'needs_recheck',legs:{}})),started:0,total:0};
    const old=st.state!=='current', genAt=esc(when(b.built_at||b.created_at)), atGen=old?' at generation':'';
    // A server refusal or move can arrive before the next copy of the board.
    const refused=new Set();
    if(R.me?.features?.draft_terms===true)slips.forEach((s,i)=>s.legs.forEach(l=>{
      const check=H.batchCheck[i]?.legs?.[l.id];
      if(H.batchCheck[i]?.transport||check&&check.state!=='unchanged')refused.add(l.id);
    }));
    const legWh=l=>refused.has(l.id)||!!(C.legWithheld&&C.legWithheld(l));
    const use=new Map();slips.forEach(s=>s.legs.forEach(l=>{const k=l.sport+'|'+l.player_key;use.set(k,(use.get(k)||0)+1);}));
    const lineTag=(l,i)=>{
      const pay=!old&&l.sport==='cs2'&&st.slips[i]?.legs?.[l.id]?.state==='unchanged'&&!legWh(l)&&legPay(l);
      if(pay)return ` <em class="h-line-tag u-pays">${esc(pay)}</em>`;
      return l.book==='prizepicks'&&C.lineKind?` <em class="h-line-tag">${esc(C.lineKind('prizepicks',l.gen?.line_type))}</em>`:l.gen?.line_type&&l.gen.line_type!=='standard'?` <em class="h-line-tag">${esc(l.gen.line_type[0].toUpperCase()+l.gen.line_type.slice(1))}</em>`:'';
    };
    const legFace=l=>C.faceHtml?C.faceHtml(l.sport,{key:l.player_key,name:l.player,team:(R.boards[l.sport]?.recs.get(C.offerKey(l.book,l.row_id))?.player.team_abbr)||l.team,size:32,cls:'h-face'}):'';
    const legState=(l,i)=>{const x=st.slips[i]?.legs[l.id]||st.legs[l.id];if(!x||x.state==='unknown')return '';if(x.state==='unchanged'&&!(H.batchCheck[i]&&!H.batchCheck[i].transport))return '';
      return `<small class="h-leg-state" data-state="${esc(x.state)}">${esc(x.text)}</small>`;};
    const fresh='<button class="h-fresh" data-hub="fresh-batch">Generate a fresh batch</button>';
    const fold=st.state==='historical';
    if(fold&&!box.dataset.oldToggle){box.dataset.oldToggle='1';box.addEventListener('toggle',e=>{if(e.target.classList?.contains('h-batch-old'))H.batchOldOpen=e.target.open;},true);}
    /* launch 2.11: the slips come first. What the member must act on (lines that changed, a run that did not finish, fewer slips than asked)
       stays in the open; everything that explains the batch stands behind one quiet line */
    const calm=launched('slip'), missing=slips.length<(b.options?.count||0), quietStatus=calm&&!old&&!H.genFailed&&!b.unreadable&&!b.said;
    if(calm&&!box.dataset.aboutToggle){box.dataset.aboutToggle='1';box.addEventListener('toggle',e=>{if(e.target.isConnected&&e.target.classList?.contains('h-batch-about'))H.batchAbout=e.target.open;},true);}
    const statusHtml=`<div class="h-batch-status" data-state="${st.state}" role="status"><p>${H.genFailed?'<b>The latest Generate did not finish.</b> These are your earlier slips. ':''}${esc(batchWhy(st,b))}${old?` Chances, payouts and expected returns below are the values at generation (${genAt}), not current values.`:''}${b.unreadable?` ${b.unreadable} earlier ${b.unreadable===1?'slip':'slips'} could not be read.`:''}</p>${old?fresh:''}</div>`;
    box.innerHTML=(fold?statusHtml+`<details class="h-batch-old"${H.batchOldOpen?' open':''}><summary><b>Earlier batch</b> · ${slips.length} ${slips.length===1?'slip':'slips'} · generated ${genAt} · every game has started</summary>`:'')+`<header class="h-batch-head"><div><span class="h-eyebrow">GENERATED LINEUPS</span><h2>${slips.length} separate ${slips.length===1?'slip':'slips'}</h2><p><span class="h-batch-state" data-state="${st.state}">${BATCH_STATE[st.state]}</span> · generated ${genAt} · ${H.batchSaved?'Saved to your account':'Not yet saved across devices'}${b.options?.mode?' · '+esc(bmTitle(b.options)):''}${b.options?.noRepeatPlayers?' · No repeat players':b.options?.noRepeatProps?' · No repeat props':''}${{no_goblins:' · No goblins',one_goblin:' · At most 1 goblin',standard:' · No goblins or demons'}[b.options?.lines]||''}${b.options?.awpHs==='out'&&(b.options?.sports||[]).includes('cs2')?' · No AWPer headshots':''}${statsText(b)}</p></div>${!H.batchSaved?'<button data-hub="save-batch">Retry save</button>':''}</header>`
      +(fold||quietStatus?'':statusHtml)
      +teamNotice(b)
      +(calm?`<details class="h-batch-about"${H.batchAbout?' open':''}><summary>About this batch</summary>${quietStatus?statusHtml:''}`:'')
      /* one sentence that agrees with the picks under it: they print the board's stakes, or none of them has one. After a reload the boards
         may not be read yet: then the picks print no stake and the sentence claims none */
      +(slips.some(s=>s.decision?.kind==='research')?`<p class="h-history-note">${slips.some(s=>s.legs.some(l=>readRow(l,legWh(l))?.scout.units>0))?'Each stake is for that pick, not for the whole slip. Check the final payout in your app.':slips.some(s=>s.legs.some(l=>!R.boards[l.sport]?.at))?'Check the final payout in your app.':SZ.on()?'Each stake is for that pick, not for the whole slip. Check the final payout in your app.':'Research drafts \u00b7 0U. Check the final payout in your app. No stake is recommended.'}</p>`:'')
      +exposureHtml(b,legWh)+(calm&&missing?'':eligibilityHtml(b,b.options||{},missing))
      +`<p class="h-batch-note">${b.options?.source==='ev'?'Built from positive-EV book-priced legs using the selected entry rules. The chance beside each leg remains Grader’s published chance, not the book estimate. Every slip is rechecked when opened.':['corr','game'].includes(b.options?.mode)?'Each pick shows the model estimate. Same-game picks that move together do not make any single pick likelier, so these slips show no all-hit chance. Slips that share a game or a player can lose together.':'Each pick shows the model estimate. Ranking also uses settled results where available. The all-hit estimate assumes different matches are independent and counts a push as no win.'+(slips.some(s=>num(s.all_hit)&&s.legs.some(l=>l.gen?.research&&(l.gen.no_record||/^No settled record/.test(l.gen.record||''))))?' A pick with no settled record yet counts closer to 50% in it.':'')+' Slips that share a player can lose together.'}</p>${b.pool?.markets?.length?`<details class="h-batch-note"><summary>Available markets used for ranking</summary><p>${b.pool.markets.map(m=>`${esc(SPORTS[m.sport]||m.sport)} · ${esc(m.label)}: ${esc(m.legs)} eligible props`).join(" · ")}</p><p>We compare combinations that fit your rules. Several picks can come from the same market.</p></details>`:""}${calm?'</details>':''}<div class="h-batch-grid">${slips.map((s,i)=>{
      const ss=st.slips[i]||{state:st.state}, closed=ss.state==='historical'||ss.state==='partly_started', recheck=!closed&&ss.state!=='current';
      /* combined-1204 review: a leg held since generation prints no chance, and the slip's all-hit chance / expected return
         (which multiply that chance in) are not shown */
      const anyWh=s.legs.some(legWh);
      const research=s.decision?.kind==='research'&&s.decision.units_final===0&&
        (R.me?.features?.draft_terms===true||s.legs.some(l=>genRec(l)?.scout?.stake_basis==='board'));
      const modified=s.legs.some(l=>!legWh(l)&&C.draftInfo?.(l)?.term);
      const hidePayout=modified||(R.me?.features?.draft_terms===true&&anyWh);
      const metrics=[anyWh?'':num(s.all_hit)?`<span>All-hit chance${atGen} <b>${pct(s.all_hit)}</b></span>`:(s.same_match?'<span>Legs share a match <b>No all-hit chance</b></span>':''),
        research&&!SZ.on()?'<span>Research only <b>0U for this entry</b></span>':'',
        modified?'<span>Pick multipliers apply. Check the final payout in Underdog.</span>':!hidePayout&&s.payout&&num(s.payout.multiple)?`<span>${s.decision?.kind==='research'?'Base payout':'All-hit payout'}${atGen} <b>${esc(s.payout.multiple)}×</b></span>`:'',
        !research&&!modified&&!anyWh&&s.ev&&num(s.ev.ev)?`<span>Expected return${atGen} <b>${pct(s.ev.ev)}</b></span>`:''].filter(Boolean).join('');
      /* the printed chances multiplied can sit well above the all-hit chance: the first slip says why beside the number, not only under About this batch */
      const times=s.legs.reduce((x,l)=>num(l.shown_p)?x*l.shown_p:NaN,1);
      const careful=i===0&&!anyWh&&num(s.all_hit)&&times-s.all_hit>=.03?'<p class="h-batch-why h-allhit-why">All-hit chance also weighs settled results, so it sits below the picks multiplied.</p>':'';
      const why=closed?`<small class="h-batch-closed" id="hub-batch-reason-${i}">${ss.state==='historical'?'Every game in this slip has started.':'A game in this slip has started.'} It cannot be opened. Generate a fresh batch for current lines.</small>`:'';
      const dis=closed?` disabled aria-describedby="hub-batch-reason-${i}"`:'';
      const repl=T.legs.some(l=>l.book===s.platform), lab=esc(C.PLATFORMS[s.platform].label);
      const useLabel=recheck?(repl?`Recheck and replace the ${lab} entry`:'Recheck and open in My slip'):(repl?`Replace the ${lab} entry in My slip`:'Open in My slip');
      return `<article class="h-generated-card" data-state="${esc(ss.state)}"><header><span>SLIP ${String(i+1).padStart(2,'0')}</span><strong>${lab} · ${esc(typeLabel(s))}</strong><small>${s.legs.length} picks · ${esc([...new Set(s.legs.map(l=>SPORTS[l.sport]))].join(' + '))}${ss.state!==st.state||st.state==='partly_started'?` · <span class="h-slip-state" data-state="${esc(ss.state)}">${BATCH_STATE[ss.state]}</span>`:''}</small></header>${s.why?`<p class="h-batch-why">${esc(s.why)}</p>`:''}${bmPairsHtml(s)}${metrics?`<div class="h-batch-range">${metrics}</div>`:''}${careful}<ol>${s.legs.map(l=>`<li${['nba','nfl'].includes(l.sport)?' class="h-leg-face"':''}>${legFace(l)}<div><strong>${esc(l.player)}</strong><small>${esc(SPORTS[l.sport])} · ${esc(l.event_label)}${l.start_utc?` · ${esc(when(l.start_utc))}`:''}</small><span>${esc(l.side)} <b>${esc(l.line)}</b> ${esc(l.stat_label)} · ${esc(l.period_label)}${lineTag(l,i)}</span>${legRead1209(l,legWh(l),research)}${legState(l,i)}<small>${use.get(l.sport+'|'+l.player_key)} of ${slips.length} ${slips.length===1?'slip uses':'slips use'} this player</small></div>${legWh(l)?'':`<b>${pct(l.shown_p)}</b>${old?'<small class="h-gen-at">at generation</small>':''}`}</li>`).join('')}</ol><footer><button data-hub="use-generated" data-id="${i}"${dis}>${useLabel}</button>${R.me.features?.book_links?`<button data-hub="open-generated" data-id="${i}"${dis}>${recheck?'Recheck and open':'Open'} in ${lab}</button>`:""}${why}${closed?fresh:''}<small id="hub-batch-message-${i}" role="status">${esc(H.batchMsg[i]||'')}</small></footer></article>`;
    }).join('')}</div>`+(calm&&missing?eligibilityHtml(b,b.options||{},true):'')+(fold?'</details>':'');
    refocus();
    if(st.recheck_in)H.batchTimer=setTimeout(()=>{if(box.isConnected)paintBatch();},Math.min(st.recheck_in,2147483647));
  }
  /* what the server's recheck found, in one line: "Started: A. Line moved 24.5 → 25.5: B." (the card marks each leg) */
  const changedLine=res=>{const by=new Map();for(const c of res?.changed||[]){if(c.state==='retry')continue;const k=c.state==='moved'&&c.from!=null&&c.to!=null?`Line moved ${c.from} → ${c.to}`:{started:'Started',withdrawn:'No longer on the board',side:'Side no longer offered'}[c.state]||String(c.text||'').replace(/\.$/,'')||(c.state==='moved'?'Offer changed':'Did not pass recheck');
    by.set(k,[...(by.get(k)||[]),c.player]);}return [...by].map(([k,ps])=>`${k}: ${ps.join(', ')}.`).join(' ');};
  function slipAnswer(i,e){
    const res=e&&e.check;
    if(res?.transport&&R.me?.features?.draft_terms===true)H.batchCheck[i]=res;
    /* ar-r2 glue: a sign-in that ended (journey's session notice) says so here too, not "try again" */
    if(!res||res.transport){H.batchMsg[i]=e&&e.doc&&e.doc.code==='session_ended'&&e.message?e.message:'Could not recheck this slip. Your draft was kept. Try again.';return;}
    H.batchCheck[i]=res;
    const what=changedLine(res);
    H.batchMsg[i]=(what?`Not opened. ${what}`:`Not opened. ${e.message||res.text||'This entry no longer passes recheck.'}`)+' Your draft was kept.';
  }
  async function useGenerated(id) {
    const batch=H.batch, i=Number(id), s=batch?.slips?.[i];if(!s||H.usingBatch?.batch===batch)return;
    const sameBatch=()=>H.batch===batch&&H.batch?.slips?.[i]===s;
    if(['historical','partly_started'].includes(C.batchStatus?.(batch,undefined,H.batchCheck)?.slips?.[i]?.state))return paintBatch();   /* never sent: a started slip cannot be opened */
    const run={batch};
    H.usingBatch=run;
    try {
      const res=await C.useGenerated(s,sameBatch);
      if(!res||!sameBatch())return;
      H.batchCheck[i]=res;H.batchMsg[i]='Rechecked and opened in My slip.';paintBatch();H.studioTab='slip';refreshSlip();if(launched('slip'))landOnSlip();C.say('Rechecked and opened in My slip.');
    }
    catch(e){
      if(!sameBatch())return;
      if(e.check)slipAnswer(i,e);else H.batchMsg[i]=e.status?'Could not recheck this slip. Your draft was kept.':e.message;paintBatch();
    }
    finally{if(H.usingBatch===run)H.usingBatch=null;}
  }
  /* launch 2.11: My slip opens at its top with the first pick whole on screen, clear of the note at the bottom. On a screen too short for
     both, the page starts at its tabs, then at the entry. The slip's rows take their real height a moment later, so it looks again; the
     member's first touch ends it. */
  function landOnSlip(){
    const c=$('hub-center'), sec=$('hub-studio-section');if(!c||!sec)return;
    const STOP=['pointerdown','touchstart','wheel','keydown'];let over=false;
    const end=()=>{over=true;STOP.forEach(k=>window.removeEventListener(k,end,true));};
    STOP.forEach(k=>window.addEventListener(k,end,{capture:true,passive:true}));
    const put=()=>{
      if(over||H.section!=='studio'||H.studioTab!=='slip')return;
      const leg=sec.querySelector('#hub-studio-body .u-leg');
      if(!leg){c.scrollTop=0;return;}
      const top=c.getBoundingClientRect().top, y=el=>el.getBoundingClientRect().top-top+c.scrollTop, bar=document.querySelector('.sc-v3-tabs'), b=bar?.getClientRects().length?bar.getBoundingClientRect().top:innerHeight;
      const room=Math.min(c.getBoundingClientRect().bottom,b)-top-142, foot=y(leg)+leg.offsetHeight;
      const from=[0,...['.h-studio-tabs','#hub-studio-body .u-entry'].map(s=>sec.querySelector(s)).filter(Boolean).map(el=>Math.max(0,y(el)-12))];
      const at=from.find(v=>foot-v<=room)??Math.max(0,y(leg)-12);
      if(Math.abs(c.scrollTop-at)>1)c.scrollTop=at;
    };
    put();requestAnimationFrame(()=>requestAnimationFrame(put));setTimeout(put,300);setTimeout(()=>{put();end();},900);
  }
  async function openGeneratedSlip(id){
    const batch=H.batch, i=Number(id), s=batch?.slips?.[i];if(!s)return;
    const sameBatch=()=>H.batch===batch&&H.batch?.slips?.[i]===s;
    if(['historical','partly_started'].includes(C.batchStatus?.(batch,undefined,H.batchCheck)?.slips?.[i]?.state))return paintBatch();
    try{
      const res=await C.openGenerated(s,sameBatch);
      if(res&&sameBatch()){H.batchCheck[i]=res;H.batchMsg[i]='';paintBatch();}
    }
    catch(e){
      if(!sameBatch())return;
      if(e.check)slipAnswer(i,e);else H.batchMsg[i]=e.message||'The line check failed. No book was opened. Try again.';paintBatch();
    }
  }
  /* Generate a fresh batch: the saved batch's own settings, then Generate, on this explicit click only (owner default 2026-11-30) */
  async function freshBatch(){
    if(bmBusy())return;
    const o=H.batch?.options;
    if(o?.source==='ev'){$('hub-generate')?.focus({preventScroll:true});return;}   /* an EV batch is built on the EV page, never re-run here */
    H.held=null;                                                 /* that batch's own request, or none: never the words now in the field */
    if(!await applyBatch(o))return;
    $('hub-generate')?.focus({preventScroll:true});
    if(o?.genie&&GENIE()){                                       /* the request that narrowed it is read again on today's board, never dropped quietly */
      await Promise.allSettled((o.sports||[]).map(s=>C.loadBoard(s)));
      const g=o.genie,f=genieNames(g.names,g.command?.sports),gone=f.missing.filter(t=>g.names.some(n=>n.text===t&&!n.out));
      if(f.many.length){$('hub-generation-status').textContent=`${manySaid(f.many)} Nothing was built.`;return;}
      if(gone.length){$('hub-generation-status').textContent=`Not on the board right now: ${listOf(gone)}. Nothing was built.`;return;}
      const x=await genieBuild({...g.command,book:o.platform,picks:o.size,slips:o.count,entry:o.entryType==='flex'?'flex':'power'},f.found);
      if(!x.ok)$('hub-generation-status').textContent=x.said;
      return;
    }
    return generate();
  }
  /* the saved batch's own settings, build and markets on the controls. false: its build is not available, nothing was changed */
  async function applyBatch(o){
    if(o?.mode&&!(BM()&&bmHas(o.mode))){const t=$('hub-generation-status');if(t)t.textContent=`${bmTitle(o)} is not available right now, so nothing was built. Choose another build.`;return false;}   /* never another build in its place */
    if(o){
      const mix=$('hub-generation-mix').value, back=H.bmMix||(mix==='mixed'?'any':mix);
      const pick=(id,v)=>{const el=$(id);if(!el||v==null)return;const want=String(v);if(![...el.options].some(x=>x.value===want&&!x.disabled)||el.value===want)return;el.value=want;setQuiet(el);};
      if(Array.isArray(o.sports)&&o.sports.length)document.querySelectorAll('#hub-generation-sports input').forEach(x=>{const on=o.sports.includes(x.value);if(x.checked!==on){x.checked=on;setQuiet(x);}});
      pick('hub-generation-book',o.platform);pick('hub-generation-type',o.entryType);if(GENIE())slipCount(o.count);pick('hub-generation-slips',o.count);pick('hub-generation-count',o.size);
      pick('hub-generation-mix',o.mix);pick('hub-generation-games',o.games);pick('hub-generation-repeats',o.noRepeatPlayers?'players':o.noRepeatProps?'none':'allow');
      pick('hub-generation-lines',o.lines);pick('hub-generation-side',o.side||'any');pick('hub-generation-awphs',o.awpHs);
      if(BM()){H.bmMix=o.mode==='mixed'?back:null;H.bm=o.mode?{id:o.mode,window:o.window,game:o.game,around:o.around,label:o.modeLabel}:{id:'top'};const pn=$('hub-build-panel');pn.hidden=o.mode!=='soon';pn.dataset.for=o.mode||'';pn.innerHTML='';if(o.mode==='soon')soonPanel();paintModes('');}
    }
    H.bmPrep=true;
    try{await restoreMarkets(o);}finally{H.bmPrep=false;}
    return true;
  }
  /* the saved batch's market filter comes back with it: every market of its sports on the loaded boards that it did not choose is left out */
  async function restoreMarkets(o){
    H.genMarketsOff=new Set();
    const want=Array.isArray(o?.stats)?o.stats:[];
    if(want.length){const sports=Array.isArray(o.sports)?o.sports:[];
      await Promise.allSettled(sports.map(s=>C.loadBoard(s)));
      for(const m of marketList(sports))if(!want.includes(m.k))H.genMarketsOff.add(m.k);}
    paintGenMarkets();generationSummary();
  }
  /* bm-1 (2026-12-17, SCOUT_BUILD_MODES): the one-tap builds above the settings. /me lists the ones this member can use (none = the page as
     it was). A tap picks the build, sets what it needs on the hub's own controls (said in the note under the buttons) and generates; every
     setting below still applies. The server builds and checks the slips (slip_modes.py); the answer names its build and a page never shows
     one build's answer as another's (C.generateBatch). */
  const BM=()=>R.me.features?.build_modes||null;
  const bmHas=id=>id==='top'||!!BM()?.modes?.includes(id);
  const bmApp=p=>(C.PLATFORMS[p]?.label||p);
  const bmPairApps=()=>Object.keys(BM()?.pair_sports||{});
  const BM_NAME={top:'Top picks',corr:'Correlated',game:'One game',around:'Build around a pick',soon:'Starting soon',watch:'My watchlist',mixed:'Mixed sports'};
  const BM_ICON={corr:'<circle cx="8" cy="12" r="4.5"/><circle cx="16" cy="12" r="4.5"/>',top:'<path d="M4 19V11M10 19V5M16 19v-6M4 19h16"/>',game:'<rect x="4" y="5" width="16" height="14" rx="3"/><path d="M12 5v14"/>',
    around:'<circle cx="12" cy="12" r="2.5"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>',soon:'<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    watch:'<path d="M12 4l2.5 5 5.5.8-4 3.9.9 5.5-4.9-2.6-4.9 2.6.9-5.5-4-3.9 5.5-.8z"/>',mixed:'<path d="M4 7h4l8 10h4M4 17h4l8-10h4"/>'};
  const bmText=id=>{const apps=bmPairApps(),on=apps.length===1?` Built on ${bmApp(apps[0])}.`:'';
    return {corr:'Same-game picks that tend to go together.'+on,top:'Grader’s top-ranked picks for your settings.',game:'Every pick from one game you choose.'+on,around:'Choose one pick. Every slip includes it.',
      soon:'Only games starting in the next few hours.',watch:'Only players you have starred.',mixed:'Two or more sports on every slip. PrizePicks.'}[id];};
  H.bm={id:'top'};
  /* one build at a time: a tap during a run says so instead of doing nothing */
  function bmBusy(){if(!H.generating&&!H.bmPrep)return false;C.say('Still building your last batch. Try again when it is done.');return true;}
  function bmBusyMark(on){document.querySelectorAll('#hub-build-modes .bm-b').forEach(b=>{if(on)b.setAttribute('aria-disabled','true');else b.removeAttribute('aria-disabled');});}
  function modesHtml(){
    if(!BM())return '';
    const ids=['corr','top','game','around','soon','watch','mixed'].filter(bmHas);
    return `<div class="bm" id="hub-build-modes" role="group" aria-labelledby="hub-build-modes-h"><h3 id="hub-build-modes-h">One tap to build</h3><div class="bm-row${bmHas('corr')?' bm-lead':''}">${ids.map(id=>
      `<button type="button" class="bm-b" data-hub="build-mode" data-id="${id}" aria-pressed="${id===H.bm.id}"${['game','around','soon'].includes(id)?' aria-controls="hub-build-panel"':''}><i aria-hidden="true"><svg viewBox="0 0 24 24">${BM_ICON[id]}</svg></i><span><b>${BM_NAME[id]}</b><small>${esc(bmText(id))}</small></span></button>`).join('')}</div>
      ${bmHas('corr')?'<p class="bm-tip">Linked picks tend to hit together and miss together.</p>':''}<div id="hub-build-panel" class="bm-panel" hidden></div><p id="hub-build-note" class="bm-note" role="status"></p></div>`;
  }
  function paintModes(note){
    const box=$('hub-build-modes');if(!box)return;
    const panel=$('hub-build-panel'),open=panel.hidden?'':panel.dataset.for;       /* an open choice list is marked on its own card too */
    box.querySelectorAll('.bm-b').forEach(b=>{b.setAttribute('aria-pressed',String(b.dataset.id===H.bm.id));
      if(b.hasAttribute('aria-controls'))b.setAttribute('aria-expanded',String(b.dataset.id===open));});
    if(note!==undefined)$('hub-build-note').textContent=note;
    generationSummary();
  }
  const bmSet=(sel,val)=>{const el=$(sel);if(!el)return false;const w=String(val);if(![...el.options].some(x=>x.value===w&&!x.disabled))return false;
    if(el.value!==w){el.value=w;setQuiet(el);}return true;};
  function bmTick(sports){for(const s of sports){const x=document.querySelector(`#hub-generation-sports input[value="${CSS.escape(s)}"]`);if(!x)return false;if(!x.checked){x.checked=true;setQuiet(x);}}return true;}
  /* the app a same-game build needs, set on the Platform control and said in the note */
  function bmPairTo(){
    const by=BM()?.pair_sports||{},p=$('hub-generation-book').value,on=[...document.querySelectorAll('#hub-generation-sports input:checked')].map(x=>x.value);
    const has=a=>on.some(s=>by[a]?.includes(s));
    return has(p)?p:bmPairApps().find(has)||p;               /* no app takes them for these sports: the batch says so */
  }
  function bmPairApp(to=bmPairTo()){
    if(to===$('hub-generation-book').value)return '';
    bmSet('hub-generation-book',to);
    return `Platform is now ${bmApp(to)}: Grader builds same-game picks there for your sports.`;
  }
  function bmPick(next){                                     /* the one place the build changes; a mix this page set for Mixed sports goes back */
    if(next.id!=='mixed'){const back=H.bmMix;H.bmMix=null;if(back)bmSet('hub-generation-mix',back);}
    H.bm=next;
  }
  async function buildMode(id){
    if(!bmHas(id)||bmBusy())return;
    const panel=$('hub-build-panel');
    if(id==='game'||id==='around'){                          /* these two need a choice first: the panel opens, the tap on a choice builds */
      const open=!panel.hidden&&panel.dataset.for===id;
      panel.hidden=open;panel.dataset.for=id;
      if(open)return paintModes('');
      if(id==='game')return gamesPanel();
      return aroundPanel();
    }
    let note='';
    bmPick(id==='soon'?{id,window:H.bm.id==='soon'?H.bm.window:(H.bmWindow||3)}:{id});
    if(id==='corr')note=bmPairApp();
    if(id==='mixed'){
      const p=$('hub-generation-book');if(p.value!=='prizepicks'){bmSet('hub-generation-book','prizepicks');note='Platform is now PrizePicks: Underdog does not publish mixed-sport entries.';}
      if($('hub-generation-mix').value!=='mixed'){const was=$('hub-generation-mix').value;bmSet('hub-generation-mix','mixed');H.bmMix=was;}
    }
    if(id==='soon'){panel.hidden=false;panel.dataset.for='soon';soonPanel();}else{panel.hidden=true;panel.innerHTML='';}
    paintModes(note);
    if(id==='watch'&&!preferencesReady){paintModes('Reading your watchlist…');await ensurePreferences();if(H.bm.id!=='watch'||H.generating)return;
      if(!preferencesReady){paintModes('Watchlist unavailable. Retry to load your players.');return;}paintModes('');}
    if(id==='watch'&&!H.watch.length){H.bmStars=true;paintModes('You have not starred any players yet. Open the board, tap the star on a player, then build from your watchlist.');return;}
    return id==='corr'?corrBuild():generate();
  }
  function soonPanel(){
    $('hub-build-panel').innerHTML=`<div class="bm-seg" role="group" aria-label="Games starting within">${(BM()?.windows||[]).map(w=>`<button type="button" data-hub="build-window" data-id="${w}" aria-pressed="${H.bm.window===w}">${w} ${w===1?'hour':'hours'}</button>`).join('')}</div>`;
  }
  const bmShow=()=>{if(!DESKTOP.matches)$('hub-build-panel').scrollIntoView({block:'center'});};   /* on a phone the choices open under the last button */
  async function gamesPanel(again){                          /* again: a setting changed while the list is open; focus and scroll stay put */
    const panel=$('hub-build-panel'),on=H.bmGamesApp=bmPairTo(),seq=H.bmGamesSeq=(H.bmGamesSeq||0)+1;
    if(!again){panel.innerHTML='<p class="bm-wait">Finding games…</p>';paintModes('');}
    const q=new URLSearchParams({platform:on,lines:$('hub-generation-lines').value,side:$('hub-generation-side').value,awp_hs:cleanAwpHs($('hub-generation-awphs')?.value)});
    const st=chosenStats(BM()?.pair_sports?.[on]||[]);if(st?.length)q.set('stats',st.slice(0,200).join(','));     /* "up to N picks" under the member's own market filter */
    let d;try{d=await api('build-games?'+q);}catch(e){if(panel.dataset.for==='game'&&seq===H.bmGamesSeq)panel.innerHTML=`<p class="bm-wait">${e.status===429?'You have opened this list a lot in the last minute. Wait a minute, then tap One game again.':'The games could not be read just now. Tap One game to try again.'}</p>`;return;}
    if(panel.dataset.for!=='game'||panel.hidden||seq!==H.bmGamesSeq)return;
    H.bmGames=d.games||[];
    const size=Number($('hub-generation-count').value);
    panel.innerHTML=H.bmGames.length?`<p class="bm-h">Choose a game on ${esc(bmApp(on))}</p><div class="bm-list">${H.bmGames.map(g=>`<button type="button" data-hub="build-game" data-id="${esc(g.id)}" aria-pressed="${H.bm.game===g.id}"><b>${esc(g.label)}</b><small>${esc(SPORTS[g.sport]||g.sport)} · ${esc(when(g.start))} · up to ${esc(g.max)} picks a slip${g.max<size?` (you have ${size} set)`:''}</small></button>`).join('')}</div>`
      :`<p class="bm-wait">No game on ${esc(bmApp(on))} has enough eligible picks that Grader lists as moving together right now. Try again closer to game time, or use Top picks.</p>`;
    const at=document.activeElement;if(again)return;
    if(!at||at===document.body||$('hub-build-modes').contains(at))panel.querySelector('button')?.focus({preventScroll:true});   /* a member already on another control keeps it */
    bmShow();
  }
  function buildGame(id){
    const g=(H.bmGames||[]).find(x=>x.id===id);if(!g||bmBusy())return;
    bmPick({id:'game',game:id,label:g.label,max:g.max});bmFocus('game');
    const note=bmPairApp(H.bmGamesApp);
    bmTick([g.sport]);
    $('hub-build-panel').hidden=true;
    paintModes([`Building from ${g.label}.`,note].filter(Boolean).join(' '));
    return generate();
  }
  const openPick=r=>!!r?.scout?.side&&!!C.PLATFORMS[r.offer?.platform]&&r.offer[r.scout.side]?.offered
    &&!C.started(r)&&!unavailableReason(r)&&!offFact(r)&&!personalSide(r);
  const bmPool=()=>allowed().flatMap(s=>R.boards[s]?.recs?[...R.boards[s].recs.values()]:[]).filter(openPick);
  /* the choice panel closes under the focus: the build's own button takes it */
  function bmFocus(id){if($('hub-build-panel').contains(document.activeElement))document.querySelector(`#hub-build-modes .bm-b[data-id="${id}"]`)?.focus({preventScroll:true});}
  const bmLeg=r=>`${r.player.name} ${sideWord(r.scout.side)} ${r.offer.line} ${r.market.stat_label||r.market.stat}`;
  const anchorUnavailable='This pick is no longer available for Auto-build. Refresh the board or choose another pick.';
  const canAnchor=r=>openPick(r)&&C.buildable(r);
  function aroundPanel(){
    const panel=$('hub-build-panel');
    panel.innerHTML=`<label class="bm-find">Find a player<input id="hub-build-q" type="search" autocomplete="off" enterkeyhint="search" placeholder="Player name"></label><div id="hub-build-hits" class="bm-list" aria-live="polite"></div>`;
    paintModes('');
    aroundHits('');
    $('hub-build-q').addEventListener('input',e=>aroundHits(e.target.value));
    $('hub-build-q').focus({preventScroll:true});bmShow();
    const sports=[...document.querySelectorAll('#hub-generation-sports input:checked')].map(x=>x.value);
    Promise.allSettled(sports.map(s=>C.loadBoard(s))).then(()=>{if($('hub-build-q'))aroundHits($('hub-build-q').value);});
  }
  function aroundHits(text){
    const box=$('hub-build-hits');if(!box)return;
    const q=String(text||'').trim().toLowerCase();
    if(q.length<2){box.innerHTML='<p class="bm-wait">Type two letters of a name, or use “Build around this” on any card or slip pick.</p>';return;}
    const found=bmPool().filter(r=>String(r.player.name).toLowerCase().includes(q)),hits=found.filter(C.buildable).sort((a,b)=>((b.scout.p_side||0)-(a.scout.p_side||0))||key(a).localeCompare(key(b)));
    for(const r of hits.slice(0,12))if(num(r.scout.stake_until))noteDeadline(r.scout.stake_until*1000);
    box.innerHTML=hits.length?hits.slice(0,12).map(r=>`<button type="button" data-hub="build-around" data-id="${esc(key(r))}"><b>${esc(r.player.name)}</b><small>${esc(sideWord(r.scout.side))} ${esc(r.offer.line)} ${esc(r.market.stat_label||r.market.stat)} · ${esc(r.market.period_label||'')} · ${esc(r.offer.platform_label)} · ${esc(r.scout.grade)}</small></button>`).join('')+(hits.length>12?`<p class="bm-wait">${hits.length-12} more. Type more of the name.</p>`:'')
      :found.length?'<p class="bm-wait">No picks for that player currently qualify for Auto-build. Try another player.</p>':'<p class="bm-wait">No open PrizePicks or Underdog pick for that name in the sports you ticked.</p>';
  }
  async function buildAround(id){
    if(!bmHas('around')||bmBusy())return;
    // A tap may arrive after the allocation deadline but before the next paint.
    const r=rec(id);if(!canAnchor(r)){C.say(anchorUnavailable);return;}
    H.studioTab='build';if(cardOpen())closeCard(false);section('studio');paintStudio();
    bmPick({id:'around',around:id,label:bmLeg(r)});bmFocus('around');
    bmSet('hub-generation-book',r.offer.platform);
    if(r.offer.platform==='underdog'&&$('hub-generation-mix').value==='mixed')bmSet('hub-generation-mix','any');
    if(!bmTick([r.sport])){bmPick({id:'top'});paintModes('Auto-build does not use that sport.');return;}
    const panel=$('hub-build-panel');panel.hidden=true;panel.innerHTML='';
    paintModes(`Building around ${bmLeg(r)} on ${bmApp(r.offer.platform)}, the side Grader recommends.`);
    if(!DESKTOP.matches)$('hub-build-modes').scrollIntoView({block:'start'});
    return generate();
  }
  /* the build and its choice, as the batch saves them and C.generateBatch sends them */
  function bmOptions(){const m=H.bm;return !BM()||m.id==='top'?{}:{mode:m.id,...(m.window?{window:m.window}:{}),...(m.game?{game:m.game}:{}),...(m.around?{around:m.around}:{}),...(m.label?{modeLabel:String(m.label).slice(0,120)}:{})};}
  const bmTitle=o=>!o?.mode?'':`${BM_NAME[o.mode]||'Build'}${o.mode==='soon'?` (${o.window} ${o.window===1?'hour':'hours'})`:o.modeLabel?`: ${o.modeLabel}`:''}`;
  async function bmReady(mode){                              /* the server reads the saved watchlist: a star tapped a moment ago is saved first */
    if(mode!=='watch')return;
    for(let i=0;i<60&&H.saveBusy;i++)await new Promise(r=>setTimeout(r,100));
    if(H.saveError)await savePreferences();
    if(H.saveBusy||H.saveError)throw new Error('Watchlist save failed. Retry before building.');
  }
  /* a short batch from a build: the member's own settings that can fill it, one tap each. Nothing changes without that tap. */
  function bmFixHtml(b,o){
    const acts=[],size=Number(o.size)||0,min=o.entryType==='flex'?3:2,pairs=o.mode==='corr'||o.mode==='game',have=BM()?.pair_sports?.[o.platform]||[];
    const html=()=>`<div class="h-gen-fix"><span class="h-gen-fix-h">Ways to fill this batch</span>${acts.slice(0,4).map(([id,t,s])=>`<button class="h-gen-act" data-hub="gen-fix" data-id="${esc(id)}"><b>${esc(t)}</b><small>${esc(s)}</small></button>`).join('')}</div>`;
    if(b.blocked){                                           /* the named pick itself cannot be used: only its own setting, another pick or another build helps */
      const app=String(o.around||'').split('|')[1],one={line_rule:genAll()?null:['lines:all','Allow any lines','Goblins and demons included'],awp_hs:['awphs:allow','Allow AWPer headshots','Your pick is one'],
        market:['markets:all','Use every market','Your pick’s market is unticked'],platform:[`platform:${app}`,`Build on ${bmApp(app)}`,'Your pick is on that app'],side:o.side&&o.side!=='any'?['side:any','Either side','Overs and Unders']:null}[b.blocked];
      if(one)acts.push(one);
      acts.push(['mode:around','Choose another pick','Find a player to build around'],['mode:top','Use Top picks','Grader’s top-ranked picks for your settings']);
      return html();
    }
    /* how many picks one slip of this build can hold now: the game's own limit, or the server's counts of eligible legs and matches */
    const e=b.pool?.eligible,g=o.mode==='game'?(H.bm.game===o.game&&num(H.bm.max)?H.bm.max:(H.bmGames||[]).find(x=>x.id===o.game&&H.bmGamesApp===o.platform)?.max):null;
    const room=o.mode==='game'?(num(g)?g:Infinity):pairs||!e?Infinity:Math.min(e.legs,o.games==='stacks'?Infinity:e.matches,o.noRepeatPlayers&&num(e.players)?e.players:Infinity);
    const fit=Math.min(size-1,room);
    if(pairs&&!(o.sports||[]).some(s=>have.includes(s))&&have.length)acts.push(['sports:'+have.join(','),`Add ${have.map(s=>SPORTS[s]).join(' + ')}`,'Grader lists picks that move together there']);
    if(b.otherApp)acts.push([`platform:${b.otherApp}`,`Build on ${bmApp(b.otherApp)}`,'It has linked picks for your sports now']);
    if(fit>=min)acts.push([`size:${fit}`,`Build ${fit}-pick slips`,'Fewer picks fit more combinations']);
    if(size===2&&/choose 3 or more picks/.test(b.note||''))acts.push(['size:3','Build 3-pick slips','Linked teammates need a pick from another team']);
    if(o.noRepeatProps&&b.slips?.length)acts.push(['repeats:allow','Allow repeats across slips','Picks may appear in more than one slip']);
    const longer=o.mode==='soon'&&(BM()?.windows||[]).find(w=>w>o.window);
    if(longer)acts.unshift([`window:${longer}`,`Look ${longer} hours ahead`,'More games to build from']);
    if(o.side&&o.side!=='any')acts.push(['side:any','Either side','Overs and Unders']);
    acts.push(['mode:top','Use Top picks','Grader’s top-ranked picks for your settings']);
    return html();
  }
  /* the Correlated tap only: the app on the Platform control had no linked picks for these sports and the other one does, so the tap moves
     there once and says so. Generate slips never moves: its answer names the other app and offers it. */
  async function corrBuild(){
    await generate();
    const from=$('hub-generation-book').value,to=H.bmOther;if(!to||to===from||H.bm.id!=='corr')return;
    if(!bmSet('hub-generation-book',to))return;
    paintModes(`Platform is now ${bmApp(to)}: ${bmApp(from)} has no linked picks for your sports right now.`);
    return generate();
  }
  function bmFix(k,v){
    if(k==='mode')return buildMode(v),true;
    if(k==='window'){buildWindow(v);return true;}
    if(k==='sports'&&bmTick(v.split(','))){generate();return true;}
    if(k==='side'&&bmSet('hub-generation-side',v)){generate();return true;}
    if(k==='lines'&&bmSet('hub-generation-lines',v)){generate();return true;}
    if(k==='awphs'&&bmSet('hub-generation-awphs',v)){generate();return true;}
    if(k==='markets'){H.genMarketsOff=new Set();paintGenMarkets();generationSummary();generate();return true;}
    return false;
  }
  function buildWindow(v){const w=Number(v);if(bmBusy()||!BM()?.windows?.includes(w))return;H.bmWindow=w;bmPick({id:'soon',window:w});const p=$('hub-build-panel');p.hidden=false;p.dataset.for='soon';soonPanel();paintModes('');
    $('hub-build-panel').querySelector(`[data-id="${w}"]`)?.focus({preventScroll:true});return generate();}
  /* the listed pairs of one slip in words, and who sets its payout */
  const bmPairsHtml=s=>!s.pairs?.length?'':`<div class="bm-pairs"><b>Why these go together</b>${s.pairs.map(t=>`<p>${esc(t)}</p>`).join('')}${s.pair_n>s.pairs.length?`<small>${s.pair_n-s.pairs.length} more ${s.pair_n-s.pairs.length===1?'pair':'pairs'} on this slip move together too.</small>`:''}${s.payout_note?`<small>${esc(s.payout_note)}</small>`:''}</div>`;
  /* a sport's box: soccer, tennis and the sports that joined later start unticked, so a default batch stays what it was */
  const genTicked=s=>!(['soccer','tennis'].includes(s)||R.me.features?.new_sports?.[s]);
  const genOwn=s=>H.setup.sports[s]??genTicked(s);           /* the member's own tick for that sport, else the default */
  const genSport=(s,on=genOwn(s))=>`<label><input type="checkbox" value="${s}"${on===true?' checked':''}><span>${SPORTS[s]}</span></label>`;
  function addGenSports(added){                              /* a sport that came onto the board after the page was built */
    const box=$('hub-generation-sports');if(!box||!genAll())return;
    for(const s of added)if(!box.querySelector(`input[value="${CSS.escape(s)}"]`))box.insertAdjacentHTML('beforeend',genSport(s));
    if(H.setupWaits&&added.some(s=>genOwn(s))){                    /* the sport the member had chosen is here now: their own ticks instead of the defaults */
      H.setupWaits=false;
      for(const x of box.querySelectorAll('input'))if(x.checked!==genOwn(x.value)){x.checked=genOwn(x.value);setQuiet(x);}
    }
  }
  function generatorHtml() {
    const sports=mineFirst(allowed()).filter(s=>s!=='dota'||dotaSlips()).filter(s=>genAll()||!(R.me.features&&R.me.features.new_sports&&R.me.features.new_sports[s]));
    const kept=sports.some(s=>genOwn(s));H.setupWaits=!kept;      /* none of the sports the member chose is offered now: the defaults, never an empty form */
    return `<section class="h-generator" aria-label="Generate slips"><span class="h-eyebrow">LINEUP GENERATOR</span><h2>Build your batch</h2><p>Choose your sports and entry size. Review each generated slip before adding it to your picks. Slips are built from PrizePicks and Underdog lines.</p>${modesHtml()}<fieldset id="hub-generation-sports"><legend>Eligible sports</legend>${sports.map(s=>genSport(s,kept?genOwn(s):genTicked(s))).join('')}</fieldset><div class="h-generator-controls">
      <div class="h-generator-step"><span>01</span><h3>Entry setup</h3></div><label>Platform<select id="hub-generation-book"><option value="prizepicks">PrizePicks</option><option value="underdog"${H.setup.book==='underdog'?' selected':''}>Underdog</option></select></label>
      <label>Entry type<select id="hub-generation-type" aria-describedby="hub-generation-type-help"><option value="power">Power</option><option value="flex">Flex</option></select><small id="hub-generation-type-help">${entryHelp('prizepicks')}</small></label>
      <label>Number of slips<select id="hub-generation-slips">${GEN_SLIPS.map(n=>`<option value="${n}" ${n===(H.setup.slips||8)?'selected':''}>${n===1?'1 slip':n+' slips'}</option>`).join('')}</select></label>
      <label>Picks per slip<select id="hub-generation-count">${GEN_PICKS.map(n=>`<option value="${n}"${n===H.setup.count?' selected':''}>${n} picks</option>`).join('')}</select></label>
      <div class="h-generator-step"><span>02</span><h3>Selection rules</h3></div><label>Sport mix<select id="hub-generation-mix"><option value="any">Any mix</option><option value="mixed">Mixed sports</option><option value="single">One sport</option></select></label>
      ${genAll()?'<select id="hub-generation-lines" hidden style="display:none"><option value="standard">Standard lines only</option></select>':`<label class="h-goblin-rule">Goblins<select id="hub-generation-lines" aria-describedby="hub-generation-lines-help">${LINE_RULES.map(([v,t])=>`<option value="${v}"${v===H.slipLines?' selected':''}>${t}</option>`).join('')}</select><small id="hub-generation-lines-help">Goblins are easier lines that pay less. Grader leaves them out unless you allow them.</small></label>`}
      ${allowed().includes('cs2')?`<label class="h-goblin-rule h-awp-rule" id="hub-generation-awphs-wrap">AWPer headshots<select id="hub-generation-awphs" aria-describedby="hub-generation-awphs-help"><option value="out"${H.awpHs==='out'?' selected':''}>Leave out</option><option value="allow"${H.awpHs==='allow'?' selected':''}>Allow</option></select><small id="hub-generation-awphs-help">CS2 headshot lines for AWPers. Grader leaves them out of your slips and suggested swaps unless you allow them.</small></label>`:''}
      <label>Game selection<select id="hub-generation-games"><option value="spread">One per match</option><option value="stacks">Same match (Underdog)</option></select></label>
      <label>Prop reuse<select id="hub-generation-repeats"><option value="allow">Allow across slips</option><option value="none">No repeat props</option><option value="players">No repeat players</option></select></label>
      <details class="h-generation-more"><summary>More filters <span id="hub-generation-filter-count"></span></summary><div><label>Pick side<select id="hub-generation-side"><option value="any">Either side</option><option value="over">Overs only</option><option value="under">Unders only</option></select><small>Uses Grader’s recommended side. Picks are never flipped to fill a slip.</small></label><fieldset id="hub-generation-markets" class="h-gen-markets"><legend>Markets</legend><p id="hub-generation-markets-note">Every market of the ticked sports. Untick a market to leave it out.</p><div id="hub-generation-markets-list"></div></fieldset></div></details>
      <div class="h-generation-submit"><p id="hub-generation-summary" role="status" aria-live="polite"></p><button id="hub-generate" data-hub="generate">Generate slips</button><small>Current lines are rechecked before results appear.</small></div></div><p id="hub-generation-status" role="status" aria-live="polite"></p><div id="hub-generation-why"></div><details><summary>How lineups are built</summary><p>Only open lines enter: the platform feed is current, the match has not started, Grader’s side is offered and the line is not held. Each sport applies its own eligibility checks. Rankings use the model estimate and settled results where available. A player’s grade describes the forecast. A draft can include research picks with no stake. Auto-build compares eligible combinations under the app’s entry rules. It takes one leg per player and uses different matches, unless you allow same-match legs on Underdog. The all-hit estimate assumes different matches are independent. A push counts as no win on that leg. Actual payouts can change after a push. ${genAll()?'Slips and suggested swaps use standard lines only: no goblins, demons or alternate lines. A line you add yourself is never removed. When a sport has too few picks with a B or better, C grades and then Leans can fill the batch, and the result says so.':'Goblins (PrizePicks lines set below the standard line, which pay less) stay out of every slip and every suggested swap unless you allow them under Goblins: at most one per slip, or any number; No goblins or demons keeps standard lines only. A goblin you add yourself is never removed.'} AWPer headshots (CS2 headshot lines for players Grader lists as AWPers) stay out of every CS2 slip and suggested swap unless you allow them; one you add yourself stays on your slip. No repeat players uses each player once across the batch, even across different stats. No repeat props limits each player’s stat and period to one slip, including all lines and sides. When repeats are allowed, a leg already used ranks lower. The same slip is never built twice. Every slip is rechecked against the current offer before it appears.</p></details></section>`;
  }
  /* 30 days of the record; a run of days with no decided pick folds into one quiet tile instead of a wall of dashes */
  function calendarHTML(doc){
    if(!doc?.days?.length)return '<p class="h-muted">Daily history will appear after the next Record update.</p>';
    const out=[];let run=[];
    /* follow-up 2026-11-06: every date on the calendar reads "Oct 7", the same as its header; counts take their singular */
    const md=t=>{const d=new Date(t+'T12:00:00Z');return Number.isFinite(d.getTime())?d.toLocaleDateString('en-US', {month:'short',day:'numeric',timeZone:'UTC'}):t;};
    const n_=(n,one,many)=>`${n} ${Number(n)===1?one:many}`;
    const wlp=d=>`${n_(d.wins,'win','wins')} · ${n_(d.losses,'loss','losses')} · ${n_(d.pushes,'push','pushes')}`;
    const flush=()=>{if(!run.length)return;const a=md(run[0].date),b=md(run[run.length-1].date);
      out.push(`<div class="h-cal-gap" role="note" aria-label="${esc(`${run[0].date}${run.length>1?' to '+run[run.length-1].date:''}: no decided picks`)}"><time>${esc(a)}${run.length>1?' – '+esc(b):''}</time><small>${run.length>1?`${run.length} days · `:''}none decided</small></div>`);run=[];};
    for(const d of doc.days){
      if(!d.decided&&!d.wins&&!d.losses&&!d.pushes){run.push(d);continue;}
      flush();
      out.push(`<details class="${d.decided?'has-results':''}"><summary aria-label="${esc(md(d.date))}: ${esc(wlp(d).replace(/ · /g,', '))}"><time datetime="${esc(d.date)}">${esc(md(d.date))}</time><b>${num(d.hit_rate)?Math.round(d.hit_rate*100)+'%':'—'}</b><small>${d.decided} decided</small></summary><p>${esc(wlp(d))}</p></details>`);
    }
    flush();
    const span=doc.days.length?md(doc.days[0].date)+' – '+md(doc.days[doc.days.length-1].date):'';
    const miss=Number(doc.missing_dates)||0;
    return `<section class="h-record-calendar" aria-label="30-day accuracy calendar"><header><h3>Last 30 days${span?` <small>${esc(span)}</small>`:''}</h3><span>${esc(doc.basis)}</span></header><div class="h-calendar-grid">${out.join('')}</div><p>Accuracy only, not profit. ${miss?`${miss===1?'1 record has':miss+' records have'} no saved date and ${miss===1?'is':'are'} excluded from this calendar.`:'Pushes are listed separately.'}</p></section>`;
  }
  /* qa-1210 tools-1 + health-4: the sports the server keeps a saved record for (workspace_api.get_results / stated: CS2, LoL, NBA, NFL).
     Soccer and tennis have no pick tracking, and Dota 2 has no letters or results reader yet, so asking for their record was a 404
     that every member saw as "Dota 2 - Record unavailable. Retry". One list, used by both the Record body and its sport menu; a new
     sport stays off until it has a record. */
  const RECORD_SPORTS=['cs2','lol','nba','nfl'];
  const hasRecord=s=>RECORD_SPORTS.includes(s);
  async function showRecord() {
    const seq=++H.seq, sport=$('hub-record-sport').value;
    $('hub-record-body').innerHTML='<p class="h-empty">Loading the saved record…</p>';
    const sports=(sport==='all'?allowed():[sport]).filter(hasRecord);
    const docs=await Promise.allSettled(sports.map(s=>api(s==='cs2'?'stated':'results?sport='+s)));
    if(seq!==H.seq||H.section!=='record') return;
    $('hub-record-body').innerHTML=(R.me.features?.public_record?'<p><a href="/record" target="_blank" rel="noopener">Open the shareable page ↗</a></p>':'')+(R.me.features?.reviews?'<p><a href="/reviews" target="_blank" rel="noopener">Member reviews ↗</a></p>':'')+docs.map((res,i)=>{
      const s=sports[i];
      if(res.status!=='fulfilled') return `<article class="h-record-card"><h2>${SPORTS[s]}</h2><p>Record unavailable. <button data-hub="record-retry">Retry</button></p></article>`;
      const d=res.value,t=d.totals||{},bands=s==='cs2'?d.by_letter:d.groups?.chance;
      return `<article class="h-record-card"><header><h2>${SPORTS[s]}</h2><span>${s==='nba'||s==='nfl'?'Research forecasts':'Saved forecasts'}</span></header><div class="h-score"><div><b>${t.wins??'—'}<em> / </em>${t.losses??'—'}</b><span>Wins / losses · ${t.pushes??'—'} ${t.pushes===1?'push':'pushes'} counted apart</span></div><div><b>${pct(t.observed)}</b><span>Won of decided picks</span></div><div><b>${pct(t.printed)}</b><span>Average stated chance</span></div></div>
        <p>${esc(d.population||d.rule||'')}</p>${d.population?`<details><summary>Counting rule</summary><p>${esc(d.rule)}</p></details>`:''}
        ${bands?.length?`<div class="h-reliability"><div class="h-rel-head"><span>Tier / sample</span><span>Stated ○ · Actual ●</span></div>${bands.map(b=>`<div class="h-rel-row"><span><b>${esc(b.name)}</b><small>${b.picks??0} ${(b.picks??0)===1?'pick':'picks'}</small></span><div class="h-rel-scale">${num(b.printed)?`<i class="stated" style="left:${Math.max(0,Math.min(100,b.printed*100))}%"></i>`:''}${num(b.observed)?`<i class="actual" style="left:${Math.max(0,Math.min(100,b.observed*100))}%"></i>`:''}</div><span>${pct(b.printed)} / ${pct(b.observed)}</span></div>`).join('')}<p class="h-axis">0%<span>50%</span>100%</p></div>`:''}
        ${calendarHTML(d.calendar)}<footer>${num(t.wins)&&num(t.losses)?t.wins+t.losses:'—'} decided picks · ${t.matches??'—'} ${esc(t.match_word||'matches')} · Updated ${esc(d.as_of?when(d.as_of):'time unavailable')}${t.ci?` · 95% interval ${pct(t.ci[0])}–${pct(t.ci[1])}`:''}</footer></article>`;
    }).join('');
  }

  /* By game: the board's own view of the slate (#/games). It reads the board's current filters; a game opens the list filtered to it */
  function paintGames(list=rows()) {
    const box=$('hub-games-body');if(!box)return;
    const games=new Map();
    list.forEach(r=>{const k=gameKey(r);if(!games.has(k))games.set(k,[]);games.get(k).push(r);});
    const ordered=[...games.entries()].sort((a,b)=>Date.parse(a[1][0].event.start_utc)-Date.parse(b[1][0].event.start_utc));
    /* rel-1210b review: on an extra book's tab By game says the same reason the list view says (the banner above steps aside while the
       board is empty, and #hub-empty is not on screen in By game): reading / stale / failing / empty, and it counts only THIS book's
       games against the filters (tabLines), never the All board's */
    const extra=isExtra(H.book)&&!ordered.length&&!H.loading,u=extra?extraUnready():null;
    /* launch 2.2: a board that was not read has no "upcoming games" to deny: the list view's message, decided as paintBoard decides it */
    if(launched('failed')&&!ordered.length&&!isExtra(H.book)&&(!H.loading||unread().length===visibleSports().length)){
      const why=emptyReasons();if(why.includes('data-failed')){const html=`<div class="h-empty">${why}</div>`;if(box.innerHTML!==html)box.innerHTML=html;return;}
    }
    if(u){box.innerHTML=`<div class="h-empty"><b class="h-empty-title" role="status">${u.text}</b>${u.loading?'':u.none?'<button data-hub="book" data-id="all">Show all books</button>':'<button data-hub="refresh">Refresh</button>'}</div>`;return;}
    if(!ordered.length&&!H.loading&&H.alternateCount&&!includeAlternates()){
      setHtml(box,'<div class="h-empty">'+emptyReasons()+'</div>');return;
    }
    const hidden=!ordered.length&&!H.loading?new Set(tabLines().filter(r=>H.sport==='all'||r.sport===H.sport).map(gameKey)).size:0;
    if(extra&&!hidden){box.innerHTML=`<div class="h-empty"><b class="h-empty-title">${noLinesText()}</b><button data-hub="book" data-id="all">Show all books</button></div>`;return;}
    box.innerHTML=ordered.length?ordered.map(([k,rs])=>{const r=rs[0],players=new Set(rs.map(x=>x.player.key)),markets=new Set(rs.map(x=>x.market.stat)),books=new Set(rs.map(x=>x.offer.platform_label));return `<article class="h-game-card"><header><span class="h-eyebrow">${eventTag(r)}</span><time>${esc(when(r.event.start_utc))} ${countdownHtml(r)}</time></header><h2>${esc(r.event.label)}</h2><p>${plural(players.size,'player')} · ${plural(markets.size,'market')} · ${plural(rs.length,'line')}</p><div class="h-game-books">${[...books].map(b=>`<span>${esc(b)}</span>`).join('')}</div><button data-hub="game-board" data-id="${esc(k)}">Show this game's props <span aria-hidden="true">→</span></button></article>`;}).join('')
      :H.loading?'<div class="h-empty"><b class="h-empty-title">Loading games…</b></div>'
      :hidden?`<div class="h-empty"><b class="h-empty-title">${hidden} ${hidden===1?'game':'games'} hidden by filters</b><button data-hub="clear-filters">Clear filters</button></div>`
      :emptySport()?`<div class="h-empty">${emptySportHtml()}</div>`
      :'<div class="h-empty"><b class="h-empty-title">No upcoming games</b><button data-hub="refresh">Refresh</button></div>';
  }
  /* Tools: the one index of everything that is not the board. Alerts / Live highlight are managed right here; SCOUT_MARKET_TOOLS adds the EV & arbitrage sheet. */
  function paintTools() {
    const sports=allowed(), card=(eye,title,text,links)=>`<article><span class="h-eyebrow">${eye}</span><h2>${title}</h2><p>${text}</p><div class="h-tool-links">${links}</div></article>`;
    const a=(href,label)=>`<a href="${esc(href)}">${esc(label)} <span aria-hidden="true">${href.startsWith('/#')?'→':'↗'}</span></a>`;
    const leagues=['nba','nfl'].filter(s=>sports.includes(s));
    const classic=!CLASSIC?'':[sports.includes('cs2')&&a('/?view=classic#board','CS2 classic board'),sports.includes('lol')&&a('/lol?view=classic','LoL classic board'),leagues.length&&a('/sports?view=classic#/board','NBA / NFL classic board')].filter(Boolean).join('');
    $('hub-tools-body').innerHTML=`<div class="h-tool-grid">${TOOLS_NEW?card('MARKET DESK','Compare prices','See both sides, spot price gaps and check an entry against its payout.',a(toolHref('markets'),'Odds')+a(toolHref('markets','','&panel=arbs'),'Arbitrage')+a(toolHref('markets','','&panel=outliers'),'Outliers')+a(toolHref('markets','','&panel=pickem'),'Pick’em'))+card('FANTASY','DFS lineups','Trace player projections and build against contest salaries.',a(toolHref('dfs'),'Build a lineup')):''}${card('MARKETS','Moneylines','Compare game and series winners across sports and esports.',a(toolHref('moneylines','/?view=classic#moneylines'),'Open moneylines'))}
      ${card('RESEARCH','Single prop grader','Inspect a player and line with the grading tools.',a(toolHref('grader','/?view=classic#one'),'Open grader')+(TOOLS_NEW?a(toolHref('slate'),'Grade a slate'):''))}
      ${card('RESEARCH','Match research','Team and map research for an upcoming CS2 match.',a(toolHref('matches','/?view=classic#matches'),'Open match research'))}
      ${leagues.length?card('NBA · NFL','Sheets and Compare','Stat sheets, player comparison and with/without splits.',leagues.map(l=>['sheets','compare'].map(t=>a(toolHref(t,`/sports?view=classic#/${t}?lg=${l}`,`&lg=${l}`),`${SPORTS[l]} ${t}`)).join('')).join('')):''}
      ${classic?card('CLASSIC','Classic boards','The original boards, with every original filter.',classic):''}${EVB?card("PICK'EM PRICES",'Best prices',"Pick'em legs whose chance from the books beats what the entry needs.",'<button data-hub="section" data-id="ev">Open best prices</button>'):''}${R.me.features?.market_tools?card('PRICES','Price check','Prices that pay more than they should, and lines where two books let you bet both sides and win either way.','<button data-hub="mt-jump">Open price check ↓</button>'):''}</div>
      <section class="h-tools-alerts" id="hub-tools-alerts" aria-label="${ALERT_WORD}"></section>`;
    if(P('prefs'))$('hub-tools-body').insertAdjacentHTML('afterbegin',`<section class="h-prefs" aria-labelledby="hub-prefs-title"><h2 id="hub-prefs-title">Preferences</h2><p>How prices and sizes read on your board and player cards. Grader’s grades and stakes stay the same.</p>
      <div class="h-prefs-grid"><label>Odds format<select id="hub-pref-odds"><option value="american">American (−137)</option><option value="decimal">Decimal (1.73)</option></select></label>
      <label>Bet sizing<select id="hub-pref-sizing">${SIZING.map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select></label>
      <label>Bankroll in $ (optional)<input id="hub-pref-bankroll" type="number" min="1" max="10000000" step="1" inputmode="decimal" placeholder="Sizes show as % of bankroll"></label></div></section>`);
    if(leagues.length){const box=document.createElement('section');box.className='h-market-tools';box.id='hub-game-prices';$('hub-tools-body').prepend(box);gameBooks(box,leagues[0]);}
    if(P('prefs')){$('hub-pref-odds').value=H.par.odds;$('hub-pref-sizing').value=H.par.sizing;$('hub-pref-bankroll').value=H.par.bankroll??'';}
    if(R.me.owner)$('hub-tools-body').insertAdjacentHTML('beforeend',`<section class="h-market-tools"><div class="h-section-head"><div><span class="h-eyebrow">OWNER REVIEW</span><h2>Grading comparison</h2><p>Published chances beside the candidate grader, from saved forecast revisions.</p></div></div><div class="h-game-books">${['cs2','lol','nba','nfl'].map(s=>`<button data-hub="grade-review" data-id="${s}">${SPORTS[s]}</button>`).join('')}</div><div id="hub-grade-review" aria-live="polite"><p>Select a sport to inspect its comparison log.</p></div></section>`);
  }
  document.head.insertAdjacentHTML('beforeend',`<style id="hub-book-style">
#u-hub .h-book-panel{min-width:0}#u-hub .h-book-controls{display:flex;align-items:end;flex-wrap:wrap;gap:12px;padding:12px 0;border-bottom:1px solid var(--u-line)}
#u-hub .h-book-controls label{color:var(--u-text);display:grid;gap:6px;font-size:12px;min-width:130px}#u-hub .h-book-controls :is(select,button){min-height:44px;max-width:100%;font:inherit}#u-hub .h-book-count{margin-left:auto;align-self:center;font-size:13px;color:var(--u-muted)}
#u-hub .h-book-status{font-size:12px;color:var(--u-muted);line-height:1.6}#u-hub .h-book-game{border:1px solid var(--u-line);margin:10px 0;background:var(--u-panel,var(--u-bg));border-radius:2px;min-width:0}
#u-hub .h-book-game>summary{display:flex;align-items:center;gap:16px;padding:14px;cursor:pointer;list-style:none;min-height:64px}#u-hub .h-book-game>summary::-webkit-details-marker{display:none}#u-hub .h-book-game>summary::after{content:'+';margin-left:auto;font-size:20px;flex:none;transform:none;border:0;width:auto;height:auto}#u-hub .h-book-game[open]>summary::after{content:'−'}
#u-hub .h-book-match{display:grid;gap:6px;min-width:0;flex:1}#u-hub .h-book-match strong{overflow-wrap:anywhere;font-size:15px}#u-hub .h-book-match strong span{color:var(--u-muted);font-weight:400}#u-hub .h-book-match time,#u-hub .h-book-seen{font-size:12px;color:var(--u-muted)}#u-hub .h-book-seen small{display:block;margin-top:4px}
#u-hub .h-book-game .h-table-wrap{overflow:auto;margin:0;border-top:1px solid var(--u-line)}#u-hub .h-book-table{width:100%;min-width:510px;border-collapse:collapse;font-variant-numeric:tabular-nums}#u-hub .h-book-table :is(th,td){padding:12px;text-align:left;white-space:nowrap}#u-hub .h-book-table small{display:block;color:var(--u-muted);font-size:11px;margin-top:4px}#u-hub .h-book-table caption{padding:10px 12px;text-align:left;font-size:11px;color:var(--u-muted);white-space:normal}#u-hub .h-book-empty{padding:24px 0}#u-hub .h-book-empty h3{margin:0 0 8px}
@media(max-width:600px){#u-hub .h-book-controls label{flex:1;min-width:110px}#u-hub .h-book-controls button{flex:1}#u-hub .h-book-game>summary{flex-wrap:wrap;gap:8px}#u-hub .h-book-seen{flex-basis:100%;order:2}#u-hub .h-book-seen small{display:inline;margin-left:8px}#u-hub .h-book-game>summary::after{order:1}#u-hub .h-book-controls select{width:100%}#u-hub .h-book-table{min-width:0;table-layout:fixed}#u-hub .h-book-table :is(th,td){padding:10px 6px;white-space:normal;overflow-wrap:anywhere;font-size:11px}#u-hub .h-book-table th:first-child{width:32%}#u-hub .h-book-table thead th{font-size:9px}#u-hub .h-book-table small{font-size:10px}}
#u-hub .h-books-strip{margin:0 0 28px}#u-hub .h-books-strip[hidden]{display:none}#u-hub .h-cov-search{display:grid;gap:6px;max-width:420px;margin:14px 0 6px;font-size:12px;color:var(--u-text)}#u-hub .h-cov-search input{width:100%;box-sizing:border-box;min-height:44px;padding:10px 12px;background:var(--u-bg);color:var(--u-text);border:1px solid var(--u-line);border-radius:4px;font:inherit}#u-hub .h-cov-count{margin:0 0 8px;font-size:12px;color:var(--u-muted)}#u-hub .h-cov-wrap{overflow-x:auto;border:1px solid var(--u-line);border-radius:8px}#u-hub .h-cov-table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13px}#u-hub .h-cov-table :is(th,td){padding:10px 12px;text-align:left;vertical-align:top;border-top:1px solid var(--u-line);color:var(--u-text)}#u-hub .h-cov-table thead th{border-top:0;font-size:11px;letter-spacing:.04em;text-transform:uppercase;color:var(--u-muted);font-weight:600}#u-hub .h-cov-table td :is(b,small){font-family:inherit;text-transform:none;letter-spacing:normal}#u-hub .h-cov-table td b{color:var(--u-text)}#u-hub .h-cov-table small{display:block;margin-top:3px;font-size:11.5px;color:var(--u-muted);line-height:1.45;white-space:normal}#u-hub .h-cov-table tr[hidden],#u-hub .h-cov-table tbody[hidden]{display:none}#u-hub .h-cov-table .h-cov-group td{background:color-mix(in srgb,var(--u-gold,#77adff) 9%,transparent);padding:12px}#u-hub .h-cov-group b{font-size:13px;font-weight:700}#u-hub .h-cov-group small{display:inline;margin:0 0 0 8px}#u-hub .h-cov-table button.h-cov-open{appearance:none;background:none;border:0;border-radius:0;box-shadow:none;padding:0;margin:0;font:inherit;text-transform:none;letter-spacing:normal;cursor:pointer;color:var(--u-text);display:inline-flex;gap:4px;align-items:center;min-height:32px;width:auto}#u-hub .h-cov-open span{color:var(--u-gold,#77adff)}#u-hub .h-cov-open:hover b{text-decoration:underline}#u-hub .h-cov-open:focus-visible{outline:2px solid var(--u-gold,#77adff);outline-offset:2px}#u-hub .h-cov-table small.h-cov-tag{font-weight:600}#u-hub .h-cov-table small.h-cov-ref{color:var(--u-text)}#u-hub .h-cov-book b{font-size:14px}#u-hub .h-cov-n>b{font-size:14px}#u-hub .h-cov-why{max-width:320px}
@media(max-width:600px){#u-hub .h-cov-wrap{border:0;overflow:visible}#u-hub .h-cov-table thead{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}#u-hub .h-cov-table,#u-hub .h-cov-table tbody,#u-hub .h-cov-table tr,#u-hub .h-cov-table :is(th,td){display:block;width:auto}#u-hub .h-cov-table tr[data-cov]{border:1px solid var(--u-line);border-radius:8px;margin:8px 0;padding:6px 0}#u-hub .h-cov-table tr[data-cov] :is(th,td){border:0;padding:4px 12px;display:grid;grid-template-columns:92px minmax(0,1fr);gap:8px}#u-hub .h-cov-table tr[data-cov] :is(th,td)::before{content:attr(data-label);font-size:11px;color:var(--u-muted);text-transform:uppercase;letter-spacing:.04em;padding-top:2px}#u-hub .h-cov-table tr[data-cov] :is(th,td)>*{grid-column:2}#u-hub .h-cov-table .h-cov-group td{border:0;border-radius:6px;margin-top:14px}#u-hub .h-cov-group small{display:block;margin:4px 0 0}#u-hub .h-cov-why{max-width:none}}
#u-hub .h-reference-props{margin-top:32px;padding-top:24px;border-top:1px solid var(--u-line)}#u-hub .h-reference-props>p{max-width:760px;font-size:13px;line-height:1.6;color:var(--u-muted)}#u-hub .h-reference-props h3 small{font-size:12px;font-weight:400;color:var(--u-muted)}#u-hub .h-reference-props>label{display:grid;gap:8px;color:var(--u-text);font-size:12px;max-width:420px}#u-hub .h-reference-props input{width:100%;box-sizing:border-box;min-height:44px;padding:10px 12px;background:var(--u-bg);color:var(--u-text);border:1px solid var(--u-line);border-radius:4px}#u-hub .h-reference-props tbody th{text-transform:none;letter-spacing:normal;font-size:13px}
</style>`);
  /* qa-1210 tools-2 (owner 2026-12-10: "all books are clearly showing") + audit-books-1210: the Sportsbooks page leads with ONE
     searchable coverage table of every book Grader reads for this member's sports (the tiles listed only sportsbooks with lines, so a
     book with nothing said nothing). Three kinds, kept apart: sportsbook prices (odds a member can bet), DFS pick'em multipliers
     (PrizePicks, Underdog and the extra pick'em apps) and reference feeds (DraftKings player props via ESPN: no side, so never in EV,
     Arbitrage or a slip). Per book: its sports, fresh open props (book-lines, the board pill's own rule: a count the server only KEPT is
     unknown, so it prints no number), the tools that use it (the server's own gates, book-lines "about"), when it was last checked
     ("checked N min ago") and, when it shows nothing, why (its feed state, in the board tab's own sentences). Rows come from EXTRA (/me:
     enabled books only), so a book whose flag is off (Hard Rock, SCOUT_BOOK_HARDROCK) never appears. A book with open props opens the
     board on it, exactly as its toggle does. */
  const COV_GROUPS=[['sportsbook','Sportsbook prices','Odds you can bet at the book itself.'],
    ['pickem',"DFS pick'em multipliers","What a pick'em app pays per pick. Slips and Auto-build use PrizePicks and Underdog entries."],
    ['exchange','Exchanges','Available contract prices in cents per dollar of payout.'],
    ['reference','Reference feeds','Reported prices for research. Only explicitly labeled sides are shown as Over or Under.']];
  const covGroup=x=>H.bookAbout?.[x.id]?.group||(x.id==='draftkings'?'reference':x.kind==='pickem'?'pickem':'sportsbook');
  const isReference=id=>!!EXTRA&&EXTRA.some(x=>x.id===id&&covGroup(x)==='reference');
  const sportList=ss=>ss.map(s=>SPORTS[s]||s.toUpperCase()).join(', ').replace(/, ([^,]*)$/,' or $1');
  function covReason(label,states,sportsHere,n){
    if(states.includes('stale'))return `Lines older than ${label}'s freshness limit stay off the board until the next good read.`;
    if(states.includes('failing')||states.includes('error'))return `${label} lines are unavailable. Grader retries automatically.`;
    if(states.includes('backoff'))return `${label} asked Grader to slow down. Lines return after its retry time.`;
    if(states.includes('starting'))return `${label} lines are being read for the first time. Check again in a minute.`;
    if(n===0)return `${label} lists no open lines for ${sportList(sportsHere)} right now.`;
    return H.bookLinesAt&&H.bookLines?`${label} lines could not be counted just now. Grader retries on its own schedule.`:`Counting ${label} lines…`;
  }
  function covTools({group,id,primary=[],sports=[],comparisons=0}){
    if(group==='reference')return {text:'Research only',title:'Reference prices are excluded from EV, Arbitrage and slips'};
    if(id==='prizepicks'||id==='underdog')return {text:['Slip',EVB?'EV':''].filter(Boolean).join(' · ')};
    const priced=(H.bookAbout?.[id]?.priced||[]).filter(s=>primary.includes(s));
    const tools=group==='sportsbook'&&priced.length?[EV_ON?'EV':'',ARB_ON?'Arbitrage':''].filter(Boolean):[];
    if(!tools.length)return {text:'Research only'};
    return {text:tools.join(' · ')+(priced.length<sports.length?` (${priced.map(s=>SPORTS[s]||s).join(', ')})`:'')+
      (comparisons?' · eligible lines only':'')};
  }
  function coverageRows(){
    const sp=allowed(),rows=[];
    for(const [id,label] of [['prizepicks','PrizePicks'],['underdog','Underdog']]){
      const by=[],seen=[],states=[];let at=0,read=false;
      for(const s of sp){const b=R.boards[s];if(!b?.at||b.error||!b.recs)continue;read=true;
        let n=0,any=false;for(const r of b.recs.values()){if(r.offer.platform!==id)continue;any=true;if(!C.started(r)&&!unavailableReason(r))n++;}
        if(any)seen.push(s);if(n>0)by.push([s,n]);
        const t=newestSeen(b,id);if(Number.isFinite(t)&&t>at)at=t;
        const f=b.feeds?.[id];if(f&&f.state==='stale')states.push('stale');else if(f&&f.state==='failed')states.push('failing');}
      const n=by.reduce((a,[,k])=>a+k,0);
      rows.push({id,label,group:'pickem',sports:by.length?by.map(([s])=>s):seen,by,n:read?n:null,at,states,app:true});
    }
    for(const x of EXTRA||[]){
      const here=sp.filter(s=>x.sports.includes(s)||additionalCount(x.id,[s])>0);if(!here.length||x.id===spareKalshi(sp))continue;
      const by=here.map(s=>[s,bookCount(x.id,s)]),f=H.bookFeeds?.[x.id]||{};
      const known=by.filter(([,v])=>Number.isInteger(v)),pos=known.filter(([,v])=>v>0);
      const kept=here.some(s=>Number.isInteger(H.bookLines?.[x.id]?.[s])&&!Number.isInteger(bookCount(x.id,s)));
      const states=[...here.map(s=>f[s]?.state).filter(Boolean),...(kept?['stale']:[])];
      const at=Math.max(0,...here.map(s=>Date.parse(f[s]?.at)).filter(Number.isFinite),
        ...supplemental(x.id,here).map(r=>Date.parse(r.offer.seen_at)).filter(Number.isFinite));
      const primary=[];let comparisons=0;
      for(const [s,n] of pos){
        const extra=additionalOnly(x.id,s,primaryBookCount(x.id,s));
        comparisons+=extra;
        if(n>extra)primary.push(s);
      }
      rows.push({id:x.id,label:x.label,group:covGroup(x),primary,comparisons,sports:pos.length?pos.map(([s])=>s):here,by:pos,n:known.length?pos.reduce((a,[,v])=>a+v,0):null,at,states,graded:!!x.graded&&primary.length>0});
    }
    for(const [id] of exchanges){
      const by=sp.map(s=>[s,additionalCount(id,[s])]).filter(([,n])=>n>0);
      if(!by.length||id===spareKalshi(sp))continue;
      const label={kalshi:'Kalshi',polymarket:'Polymarket',novig:'Novig'}[id];
      const at=supplemental(id,sp).reduce((n,r)=>Math.max(n,Date.parse(r.offer.seen_at)||0),0);
      rows.push({id,label,group:'exchange',sports:by.map(([s])=>s),by,n:by.reduce((sum,[,n])=>sum+n,0),at,states:[]});
    }
    return rows;
  }
  /* the book-open action's rows: a book with open props right now (the tiles' rule, kept for the button) */
  const sportsbookCounts=()=>coverageRows().filter(b=>b.n>0);
  function paintBookStrip(){
    const box=$('hub-books-strip');if(!box)return;
    const all=coverageRows(),rows=H.showInactive?all:all.filter(x=>x.n>0),q=$('hub-cov-q'),had=!!q&&document.activeElement===q,sel=had?[q.selectionStart,q.selectionEnd]:null;
    if(q)H.covQ=q.value;
    box.hidden=!all.length;
    if(!all.length){box.innerHTML='';return;}
    const row=b=>{
      const t=covTools(b),checked=checkedAgo(b.at),why=b.n>0?'':b.app&&b.n==null?`Counting ${b.label} lines…`:covReason(b.label,b.states,b.sports,b.n);
      const name=b.n>0?`<button type="button" class="h-cov-open" data-hub="book-open" data-id="${esc(b.id)}" aria-label="${esc(`${b.label}: ${plural(b.n,'open prop')}. Open on the board`)}"><b>${esc(b.label)}</b> <span aria-hidden="true">→</span></button>`:`<b>${esc(b.label)}</b>`;
      const grade=b.comparisons?'Grades on eligible lines':'Graded';
      const tag=b.group==='reference'?'<small class="h-cov-tag h-cov-ref">'+(b.n>0?'Reference':'Reference · side not supplied')+'</small>':b.graded?'<small class="h-cov-tag">'+grade+(b.primary.length<b.sports.length?' · '+esc(b.primary.map(s=>SPORTS[s]||s).join(', ')):'')+'</small>':'';
      const mixed=b.comparisons&&b.primary.length?`<small>${comparisonLabel(b.comparisons)}</small>`:'';
      const search=[b.label,COV_GROUPS.find(g=>g[0]===b.group)[1],t.text,...b.sports.map(s=>SPORTS[s]||s),b.group==='reference'?'reference':''].join(' ').toLowerCase();
      return `<tr data-cov="${esc(search)}" data-cov-id="${esc(b.id)}"><td class="h-cov-book" data-label="Book">${H.research?.bookLogo?.(b.id)||''}${name}${tag}</td><td data-label="Sports">${esc(b.sports.map(s=>SPORTS[s]||s).join(' · ')||'—')}</td>`
        +`<td data-label="Open props" class="h-cov-n">${b.n>0?`<b>${b.n.toLocaleString()}</b>${b.by.length>1?`<small>${b.by.map(([s,n])=>`${n.toLocaleString()} ${esc(SPORTS[s]||s)}`).join(' · ')}</small>`:''}`:b.n===0?'<b>0</b>':'<b>—</b>'}${mixed}${why?`<small class="h-cov-why">${esc(why)}</small>`:''}</td>`
        +`<td data-label="Tools"${t.title?` title="${esc(t.title)}"`:''}>${esc(t.text)}</td><td data-label="Last check">${checked?esc(checked.replace(/^c/,'C')):'—'}</td></tr>`;
    };
    box.innerHTML=`<div class="h-section-head"><div><span class="h-eyebrow">BOOKS / COVERAGE</span><h2 id="hub-books-strip-title">Books and exchanges</h2><p>Choose a source to see its current player lines.</p></div></div>
      <button type="button" id="hub-cov-toggle" class="h-cov-toggle" aria-controls="hub-cov-table" aria-pressed="${!!H.showInactive}">${H.showInactive?'Show active only':'Include inactive sources'}</button>
      <label class="h-cov-search">Find a book, sport or tool <input id="hub-cov-q" type="search" placeholder="Search FanDuel, NBA, EV…" value="${esc(H.covQ||'')}" aria-controls="hub-cov-table"></label><p id="hub-cov-count" class="h-cov-count" role="status"></p>
      <div class="h-cov-wrap"><table id="hub-cov-table" class="h-cov-table"><thead><tr><th scope="col">Book</th><th scope="col">Sports</th><th scope="col">Open props</th><th scope="col">Tools</th><th scope="col">Last check</th></tr></thead>
      ${COV_GROUPS.map(([g,title,note])=>{const rs=rows.filter(b=>b.group===g);return rs.length?`<tbody data-cov-group="${g}"><tr class="h-cov-group"><td colspan="5"><b>${esc(title)}</b><small>${esc(note)}</small></td></tr>${rs.map(row).join('')}</tbody>`:'';}).join('')}</table></div>`;
    covFilter();
    $('hub-cov-toggle').addEventListener('click',()=>{H.showInactive=!H.showInactive;paintBookStrip();$('hub-cov-toggle')?.focus({preventScroll:true});});
    const nq=$('hub-cov-q');
    nq.addEventListener('input',()=>{H.covQ=nq.value;covFilter();});
    if(had){nq.focus({preventScroll:true});try{nq.setSelectionRange(sel[0],sel[1]);}catch(e){}}
  }
  function covFilter(){
    const box=$('hub-books-strip'),term=String(H.covQ||'').trim().toLowerCase();if(!box)return;
    let n=0;
    box.querySelectorAll('tr[data-cov]').forEach(tr=>{tr.hidden=!!term&&!tr.dataset.cov.includes(term);if(!tr.hidden)n++;});
    box.querySelectorAll('tbody[data-cov-group]').forEach(tb=>{tb.hidden=![...tb.querySelectorAll('tr[data-cov]')].some(tr=>!tr.hidden);});
    const c=$('hub-cov-count');if(c)c.textContent=term?(n?`${plural(n,'book')} match “${H.covQ.trim()}”`:`No book matches “${H.covQ.trim()}”`):plural(n,'book');
  }
  function referenceProps(events){
    const rows=events.flatMap(e=>(e.reference_props||[]).map(p=>({...p,event:e})));
    const sided=rows.some(p=>p.price_side_known===true);
    if(!rows.length)return '';
    const periods={game:'Full game','1h':'First half','2h':'Second half','1q':'First quarter'};
    return `<section class="h-reference-props"><span class="h-eyebrow">REFERENCE FEED</span><h3>DraftKings player lines <small>via ESPN · reference${sided?'':', side not supplied'}</small></h3><p>DraftKings prices reported by ESPN. ${sided?'Sides are labeled only when ESPN identifies them.':'ESPN does not identify which price belongs to Over or Under, so prices are listed without assigning a side.'} These remain separate from executable book comparisons.</p><label>Find a player or stat <input type="search" data-gb-search placeholder="Search player, points, yards…" aria-label="Search DraftKings reference props"></label><p data-gb-reference-count role="status">${rows.length} reference lines</p>${events.filter(e=>e.reference_props?.length).map(e=>`<details class="h-book-game"><summary>${esc(e.away)} at ${esc(e.home)} · ${e.reference_props.length} lines</summary><div class="h-table-wrap" tabindex="0" role="region" aria-label="DraftKings reference lines"><table class="h-table h-book-table"><thead><tr><th>Player</th><th>Stat / period</th><th>Threshold</th><th>Reported odds${sided?'':'<small>Side not supplied</small>'}</th><th>Last observed</th></tr></thead><tbody>${e.reference_props.map(p=>`<tr data-gb-reference="${esc((p.player+' '+p.label+' '+p.market).toLowerCase())}"><th scope="row">${esc(p.player)}</th><td>${esc(p.label)}<small>${esc(periods[p.period]||p.period)}</small></td><td>${esc(p.kind==='milestone'?(p.line+0.5)+'+':p.line)}</td><td>${esc(dkOdds(p))}${sided&&p.price_side_known!==true&&(p.reported_prices||[]).length?'<small>side not supplied</small>':''}</td><td>${esc(when(p.seen_at))}</td></tr>`).join('')}</tbody></table></div></details>`).join('')}</section>`;
  }
  async function gameBooks(box,league,book='draftkings'){
    const request=box._request=(box._request||0)+1;
    const focus=box.contains(document.activeElement)?document.activeElement.dataset.gb:null;
    const expanded=new Set([...box.querySelectorAll('details[open][data-event]')].map(e=>e.dataset.event));
    box.classList.add('h-book-panel');
    box.setAttribute('aria-busy','true');
    box.innerHTML='<p role="status">Loading sportsbook prices…</p>';
    try{
      const d=await api('game-books?league='+encodeURIComponent(league));
      if(!box.isConnected||request!==box._request)return;
      const age=(Date.now()-Date.parse(d.observed_at))/1000,stale=d.stale||!Number.isFinite(age)||age>1800||age< -60;
      const events=(d.events||[]).filter(e=>Date.parse(e.start_utc)>Date.now()&&e.books&&typeof e.books==='object').sort((a,b)=>Date.parse(a.start_utc)-Date.parse(b.start_utc));
      const books=new Map();events.forEach(e=>Object.values(e.books).filter(Boolean).forEach(b=>books.set(b.id,b.label)));
      // An unavailable selection must not silently display "All books" while filtering to no rows.
      if(book!=='all'&&!books.has(book)&&books.size)book='all';
      if(!books.size)books.set('draftkings','DraftKings');
      H.gameBookLeague=league;H.gameBook=book;
      const price=n=>Number.isFinite(n)?esc(n>0?'+'+n:n):'—';
      const spread=(m,s)=>Number.isFinite(m?.[s+'Spread'])&&Number.isFinite(m?.[s+'Odds'])?`${price(m[s+'Spread'])} <small>${price(m[s+'Odds'])}</small>`:'—';
      const total=(m,s)=>Number.isFinite(m?.total)&&Number.isFinite(m?.[s+'Odds'])?`${s==='over'?'Over':'Under'} ${esc(m.total)} <small>${price(m[s+'Odds'])}</small>`:'—';
      const selected=events.filter(e=>book==='all'||e.books[book]);
      const quoteState=e=>{const age=Date.now()-Date.parse(e.seen_at);return !Number.isFinite(age)||age< -60000?'Quote age unavailable':age>1800000?'Older prices':'Collected recently';};
      box.innerHTML=`<div class="h-section-head"><div><span class="h-eyebrow">FULL GAME / ESPN</span><h2>Game lines</h2><p>Moneylines, spreads and totals from ${esc(d.source||'ESPN')}. Choose a league and book.</p></div></div>
      <div class="h-book-controls"><label>League <select data-gb="league">${allowed().filter(s=>['nba','nfl'].includes(s)).map(s=>`<option value="${s}"${s===league?' selected':''}>${SPORTS[s]}</option>`).join('')}</select></label>
      <label>Book <select data-gb="book"><option value="all"${book==='all'?' selected':''}>All books</option>${[...books].map(([id,label])=>`<option value="${esc(id)}"${id===book?' selected':''}>${esc(label)}</option>`).join('')}</select></label><button data-gb="refresh">Refresh prices</button><span class="h-book-count">${plural(selected.length,'game')}</span></div>
      <p class="h-book-status" role="status">${d.pending?'Waiting for the first collected prices.':stale?'Older snapshot — recheck prices at your book.':'Snapshot built '+esc(when(d.observed_at))+'.'} Books’ own update times are not supplied. Availability varies by location.</p>
      <div class="h-book-games">${selected.map(e=>`<details class="h-book-game" data-event="${esc(e.id)}"${expanded.has(e.id)?' open':''}><summary><span class="h-book-match"><strong>${esc(e.away)} <span>at</span> ${esc(e.home)}</strong><time>${esc(when(e.start_utc))}</time></span><span class="h-book-seen">${esc(quoteState(e))}<small>${Number.isFinite(Date.parse(e.seen_at))?'Seen '+esc(when(e.seen_at)):'No collection timestamp'}</small></span></summary><div class="h-table-wrap" tabindex="0" role="region" aria-label="${esc(e.away+' at '+e.home+' prices')}"><table class="h-table h-book-table"><caption>American odds · full game · totals apply to both teams combined</caption><thead><tr><th scope="col">Book / team</th><th scope="col">Moneyline</th><th scope="col">Spread</th><th scope="col">Game total</th></tr></thead><tbody>${Object.values(e.books).filter(b=>b&&(book==='all'||b.id===book)).map(b=>['away','home'].map((s,i)=>`<tr><th scope="row"><small>${esc(b.label)}</small>${esc(e[s])}</th><td>${price(b.markets?.['money-line']?.[s+'Odds'])}</td><td>${spread(b.markets?.spread,s)}</td><td>${total(b.markets?.totals,i?'under':'over')}</td></tr>`).join('')).join('')}</tbody></table></div></details>`).join('')||`<div class="h-book-empty"><h3>${d.pending?'Prices are being collected':'No upcoming game prices'}</h3><p>${d.pending?'Check back after collection finishes.':'Try another league or refresh the saved prices.'}</p></div>`}</div>`;
      box.insertAdjacentHTML('beforeend',referenceProps(events));
      box.oninput=e=>{if(!e.target.matches('[data-gb-search]'))return;const term=e.target.value.trim().toLowerCase();let count=0;box.querySelectorAll('[data-gb-reference]').forEach(row=>{row.hidden=!row.dataset.gbReference.includes(term);if(!row.hidden)count++;});box.querySelectorAll('.h-reference-props details').forEach(group=>{group.hidden=![...group.querySelectorAll('[data-gb-reference]')].some(row=>!row.hidden);if(term&&!group.hidden)group.open=true;});box.querySelector('[data-gb-reference-count]').textContent=count+' matching reference lines';};
      box.onchange=e=>{if(e.target.dataset.gb)gameBooks(box,box.querySelector('[data-gb="league"]').value,box.querySelector('[data-gb="book"]').value);};
      // Safari leaves a tapped button unfocused. Keep its identity across
      // refresh so keyboard users can keep stepping through the same controls.
      box.onclick=e=>{
        const button=e.target.closest('[data-gb="refresh"]');
        if(button){button.focus({preventScroll:true});gameBooks(box,league,book);}
      };
      if(focus)box.querySelector('[data-gb="'+focus+'"]')?.focus({preventScroll:true});
    }catch(e){if(box.isConnected&&request===box._request){/* T8: a failed league keeps the League switch, so the other league can still be picked */
        const lgs=allowed().filter(s=>['nba','nfl'].includes(s));
        box.innerHTML=`<h2>Game lines</h2>${lgs.length>1?`<div class="h-book-controls"><label>League <select data-gb="league">${lgs.map(s=>`<option value="${s}"${s===league?' selected':''}>${SPORTS[s]}</option>`).join('')}</select></label></div>`:''}<p role="status">${esc(SPORTS[league]||'')} sportsbook prices are temporarily unavailable.</p><button data-gb="retry">Retry</button>`;
        box.onchange=e=>{if(e.target.dataset.gb==='league')gameBooks(box,e.target.value,book);};
        box.onclick=e=>{if(e.target.closest('[data-gb="retry"]'))gameBooks(box,league,book);};if(focus)box.querySelector('button').focus({preventScroll:true});}}
    finally{if(request===box._request)box.setAttribute('aria-busy','false');}
  }
  function gradeSteps(side){
    if(!side)return '<p>No saved comparison for this side.</p>';
    return `<details><summary>Why this band</summary><p>Raw model ${pct(side.raw)} → market blend ${pct(side.blended)} → calibrated ${pct(side.p)}.</p><p>${side.market==null?'No matching market probability was used.':'Market '+pct(side.market)+'; model weight '+pct(side.blend_weight)+'.'} Calibration: ${esc(side.calibration||'not recorded')}.</p><p>${side.grade?.break_even==null?'No verified entry break-even.':'Entry break-even '+pct(side.grade.break_even)+'.'}</p>${(side.grade?.reasons||[]).map(reason=>`<p>${esc(reason)}</p>`).join('')}</details>`;
  }
  async function showGradeReview(sport,before){
    const box=$('hub-grade-review');if(!box)return;
    box.textContent='Reading saved comparisons…';
    const request=H.gradeReviewRequest=(H.gradeReviewRequest||0)+1;
    try{
      const d=await api('grade-review?sport='+encodeURIComponent(sport)+(before?'&before='+encodeURIComponent(before):''));
      if(request!==H.gradeReviewRequest||!box.isConnected)return;
      box.innerHTML=`<p><b>${esc(SPORTS[sport])}</b> · ${d.started_at?'Capturing since '+esc(when(d.started_at)):'No comparisons captured yet'}. Candidate grades do not change published picks.</p>${d.rows?.length?`<div class="h-table-wrap"><table class="h-table"><thead><tr><th>Player / event</th><th>Market / line</th><th>Published</th><th>Candidate Over</th><th>Candidate Under</th><th>Saved</th></tr></thead><tbody>${d.rows.map(r=>`<tr><td>${esc(r.player)}<small>${esc(r.event)}</small></td><td>${esc(r.stat)} ${esc(r.line)}<small>${esc(r.period)} · ${esc(r.book)}</small></td><td>${esc(r.old_letter||'No letter')}<small>${pct(r.old_p)}</small></td>${['over','under'].map(s=>`<td>${pct(r.sides?.[s]?.p)}<small>${esc(r.sides?.[s]?.grade?.band||'No band')}</small>${gradeSteps(r.sides?.[s])}</td>`).join('')}<td>${esc(when(r.at))}<small>${esc(r.policy)}</small></td></tr>`).join('')}</tbody></table></div>`:'<p>New forecasts appear here after shadow capture is enabled and the next forecast job completes.</p>'}${d.next_before?`<button data-hub="grade-review" data-id="${esc(sport)}" data-before="${Number(d.next_before)}">Older comparisons →</button>`:''}`;
    }catch(e){if(request===H.gradeReviewRequest&&box.isConnected)box.textContent='Comparison unavailable. Select the sport again to retry.';}
  }
  // SCOUT_MARKET_TOOLS "Price check" (owner 2026-11-05: the EV & arbitrage sheet "makes no sense"): the same shared build
  // (workspace_markets.py, math in gradecore/market_tools.py) in plain words. Section A answers "which single bets pay more than
  // their fair chance?", section B "where can I bet both sides at two books and win either way?". A section with no rows is not
  // drawn; nothing at all = one line. Every number is the server's (needs, per_100, stake_per_100, return_per_100); the stake box
  // only scales them. Members get sportsbook rows only; the owner's view keeps flagged pairs, exclusions, pick'em rows and formulas.
  // Filters only hide rows. The sheet follows the hub sport tab; its Sport filter can still widen it.
  const mtNow=()=>typeof C.serverNow==='function'?C.serverNow():Date.now();
  const mtAge=x=>{const t=Date.parse(x?.seen_at),now=mtNow();return Number.isFinite(t)&&t<=now?(now-t)/1000:null;};
  const mtExpiry=x=>x.expires_at==null?Infinity:Date.parse(x.expires_at);
  const mtEnd=x=>Math.min(Date.parse(x.start_utc),Date.parse(x.lock_utc||x.start_utc),mtExpiry(x),
    x.consensus_until==null?Infinity:Date.parse(x.consensus_until));
  let mtTimer=0;
  function armMarkets(deadline){
    clearTimeout(mtTimer);
    if(!Number.isFinite(deadline))return;
    mtTimer=setTimeout(()=>{
      if(!isOpen()||!mtSection()||!H.marketDoc)return;
      if(document.hidden){H.marketPending=true;return;}
      const stake=document.activeElement?.id==='hub-mt-stake'?document.activeElement:null;
      paintMarketResults();
      if(stake&&$('hub-mt-stake')){$('hub-mt-stake').replaceWith(stake);stake.focus({preventScroll:true});}
    },Math.max(50,Math.min(2147483647,deadline-mtNow()+50)));
  }
  const mtLegsAge=a=>Math.max(...(a.legs||[]).map(l=>mtAge(l)??Infinity));
  const mtText=x=>[x.player,x.team,x.event,x.stat_label,x.book_label,...(x.legs||[]).map(l=>l.book_label)].join(' ');
  const mtSports=d=>Object.keys(d?.sports||{}).filter(s=>H.mt.league==='all'||H.mt.league===s);
  const mtBook=x=>x.kind!=='pickem';   /* a single bet: sportsbook or prediction market (pick'em multipliers are owner-only) */
  function mtKeep(sport,x,legs){return mtKeepWith(H.mt,sport,x,legs);}
  function mtKeepWith(f,sport,x,legs){
    const books=legs?x.legs.map(l=>l.book):[x.book],sides=legs?x.legs.map(l=>l.side):[x.side];
    const age=legs?mtLegsAge(x):(mtAge(x)??Infinity);
    /* C14 (2026-11-30): the book's standard (main) lines by default; an alternate line only with Include alternate lines on */
    const alt=x.line_type==='alternate'||(legs&&(x.legs||[]).some(l=>l.line_type==='alternate'));
    return (f.league==='all'||f.league===sport)&&(f.book==='all'||books.includes(f.book))&&(f.side==='all'||sides.includes(f.side))
      &&(!f.stat||f.stat==='all'||f.stat===x.stat_label)
      &&(f.fresh==='all'||age<=Number(f.fresh))&&(!f.q||textHas(mtText(x),f.q))&&(f.alt||!alt);
  }
  /* the Book list follows the Sport filter: only books with a row in the sports in view (a book with no CS2 or LoL row never shows there) */
  function mtBooks(d){
    if(mtMode()==='arb')return mtArbBooks(d);
    const out=new Map();
    for(const s of mtSports(d)){const x=d.sports[s]||{};
      for(const r of [...(x.ev||[]),...(x.closest||[]),...(x.comparisons||[])].filter(r=>d.owner||mtBook(r)))out.set(r.book,r.book_label);
      for(const r of [...(x.arbitrage||[]),...(d.owner?x.flagged||[]:[])])for(const l of r.legs||[])out.set(l.book,l.book_label);}
    return [...out.entries()].sort((a,b)=>a[1].localeCompare(b[1])).map(([id,label])=>({id,label}));
  }
  /* owner 2026-11-30 ("Books excluded from arbitrage eligibility should not appear as selectable arbitrage sources or inflate the
     eligible-book count"): on Arbitrage the Book list and its count are the books that can be a both-sides leg only - the server's
     arb_books (workspace_markets.arb_legs: usable by US members, another family settles the prop the same way) and the legs of the
     pairs and near misses in view. A single-bet, comparison or flagged row never adds a book here (Kalshi, Unibet AU, Bovada NFL). */
  function mtArbBooks(d){
    const out=new Map();
    for(const s of mtSports(d)){const x=d.sports[s]||{};
      for(const b of x.arb_books||[])if(b&&b.id)out.set(b.id,b.label||b.id);
      for(const r of [...(x.arbitrage||[]),...(x.closest_pairs||[])])for(const l of r.legs||[])out.set(l.book,l.book_label);}
    return [...out.entries()].sort((a,b)=>a[1].localeCompare(b[1])).map(([id,label])=>({id,label}));
  }
  const MT_CMP_ONLY='Comparison only - not an arbitrage leg';
  function mtFollowTab(){
    const d=H.marketDoc;if(!d||H.mt.tab===H.sport)return;
    // audit 2026-11-05: CS2 and LoL have no sportsbook prices, so from their tabs the sheet opens on NBA (the Sport filter still widens it)
    const want=['cs2','lol'].includes(H.sport)&&d.sports?.nba?'nba':H.sport;
    H.mt.tab=H.sport;H.mt.league=want!=='all'&&d.sports?.[want]?want:'all';
  }
  function marketFilters(){
    const d=H.marketDoc,sports=Object.keys(d?.sports||{}),books=mtBooks(d);
    const f=H.mt;if(f.book!=='all'&&!books.some(b=>b.id===f.book))f.book='all';
    const stats=new Set();
    for(const s of mtSports(d)){
      const x=d.sports[s],rows=[...(x.comparisons||[]),...(x.pricing?.markets||[])];
      if(mtMode()!=='ev')rows.push(...(x.arbitrage||[]),...(x.closest_pairs||[]));
      if(mtMode()!=='arb')rows.push(...(x.ev||[]),...(x.ev_model||[]),...(x.closest||[]));
      for(const r of rows)if(r.stat_label)stats.add(r.stat_label);
    }
    if(!stats.has(f.stat))f.stat='all';
    if(!['ev','chance','fresh'].includes(f.sort))f.sort='ev';
    const opt=(v,label,cur)=>`<option value="${esc(v)}"${String(v)===String(cur)?' selected':''}>${esc(label)}</option>`;
    const fresh=d?.method?.fresh_filters||[[120,'2 min'],[600,'10 min'],[1800,'30 min']];
    const more=[f.side!=='all',f.minEv!=='0',f.fresh!=='all',f.sort!=='ev',f.alt].filter(Boolean).length;
    return `<div class="h-market-filters" role="group" aria-label="Price filters"><label class="h-search"><span>Search</span><input id="hub-mt-q" type="search" value="${esc(f.q)}" placeholder="Player, market or book" aria-label="Search prices"></label>`
      +`<label>Sport<select id="hub-mt-league">${opt('all','All sports',f.league)}${mineFirst(sports).map(l=>opt(l,SPORTS[l]||l,f.league)).join('')}</select></label>`
      +`<label>Book<select id="hub-mt-book">${opt('all','All books',f.book)}${books.map(b=>opt(b.id,b.label,f.book)).join('')}</select></label>`
      +(stats.size>1?`<label>Market<select id="hub-mt-stat">${opt('all','All markets',f.stat)}${[...stats].sort().map(k=>opt(k,k,f.stat)).join('')}</select></label>`:'')
      +`<details class="h-mt-more"${H.mt.moreOpen?' open':''}><summary>More filters${more?` (${more})`:''}</summary><div class="h-mt-more-body">`
      +`<label>Side<select id="hub-mt-side">${opt('all','Both sides',f.side)}${opt('over','Over',f.side)}${opt('under','Under',f.side)}</select></label>`
      +`<label>Minimum expected<select id="hub-mt-minEv">${[['0','Any amount'],['0.01','$1 or more per $100'],['0.02','$2 or more per $100'],['0.05','$5 or more per $100']].map(([v,l])=>opt(v,l,f.minEv)).join('')}</select></label>`
      +`<label>Checked within<select id="hub-mt-fresh">${opt('all','Any time',f.fresh)}${fresh.map(([s,l])=>opt(s,'The last '+l,f.fresh)).join('')}</select></label>`
      +`<label>Sort<select id="hub-mt-sort">${[['ev','Best value'],['chance','Highest fair chance'],['fresh','Newest check']].map(([v,l])=>opt(v,l,f.sort)).join('')}</select></label>`
      +`<button type="button" id="hub-mt-alt" data-hub="market-alt" aria-pressed="${!!f.alt}">Include alternate lines</button>`
      +`<button type="button" id="hub-mt-dense" data-hub="market-density" aria-pressed="${f.dense}">Compact rows</button></div></details></div>`;
  }
  const mtMoney=x=>'$'+Number(x).toFixed(2);
  /* C3 (2026-11-30): workspace_price_slips.split_stakes, exactly: integer cents x thousandths of the decimal odds (rounded down),
     the split that makes the smaller return largest, that return floored to a cent. Every both-sides amount on this page is what
     the draft gives for the same budget; null = no margin left after rounding at this budget (no slip is offered). */
  const mtMilli=x=>{const v=Number(x)*1000,r=Math.round(v);return Math.abs(v-r)<1e-6?r:Math.floor(v);};
  function mtSplit(total,a,b){
    const t=Math.floor(Math.round(Number(total)*1e6)/1e4),am=mtMilli(a),bm=mtMilli(b);
    if(!(t>0)||!(am>1000)||!(bm>1000))return null;
    const lo=Math.floor(t*bm/(am+bm)),val=s=>Math.min(s*am,(t-s)*bm),s=val(lo+1)>val(lo)?lo+1:lo,g=Math.floor(val(s)/1000);
    return s<=0||t-s<=0||g<=t?null:{stakes:[s,t-s],back:g,total:t};
  }
  const mtCents=c=>'$'+(c/100).toFixed(2);
  const mtAlt=x=>x.line_type==='alternate'?'<small class="h-pc-alt">Alternate line</small>':'';
  const mtAgo=t=>t==null||!Number.isFinite(t)?'Time unavailable':t<60?'Just now':t<3600?Math.floor(t/60)+' min ago':Math.floor(t/3600)+' h ago';
  const mtSide=s=>s==='over'?'Over':'Under';
  const mtPick=x=>`<b>${esc(x.player)}</b><small>${x.side?esc(mtSide(x.side))+' ':''}${esc(x.line)} ${esc(x.stat_label||'')}${x.period_label?' · '+esc(x.period_label):''}</small><small>${esc(x.event||'')}${x.start_utc?' · '+esc(when(x.start_utc)):''}${mtSports(H.marketDoc).length>1?' · '+esc(SPORTS[x.sport]||x.sport):''}</small>`;
  const mtPrice=(label,american)=>`<span class="h-pc-nb">${esc(label)} ${esc(american||'')}</span>`;
  const mtFrom=x=>(x.chance_from==='Grader'||x.chance_from==='Scout')?'from Grader':/^Other books/.test(x.chance_from||'')?'from other books'+(x.chance_from.match(/\((.*)\)/)?' ('+x.chance_from.match(/\((.*)\)/)[1]+')':''):'';
  /* owner audit 2026-11-06 (T6): a price below its fair chance, shown in the closest list: the same row, the gap in plain money */
  const mtSigned=v=>(Number(v)<0?'−':'+')+'$'+Math.abs(Number(v)).toFixed(2);
  const draftKey=(x,mode)=>JSON.stringify({mode,leg:x.leg_id,books:mode==='arb'?x.legs.map(l=>l.book).join(','):x.book+':'+x.side,
    quote:JSON.stringify((mode==='arb'?x.legs:[x]).map(l=>[l.book,l.side,l.odds]))});
  const draftButton=(x,mode)=>`<button data-hub="price-draft" data-id="${esc(draftKey(x,mode))}">${mode==='arb'?'Generate paired slips':'Generate bet slip'}</button>`;
  let priceDraftRequest=null, priceDraftBusy=false;
  async function priceDraft(id,copy=false){
    if(priceDraftBusy)return;
    let q;
    try{q=JSON.parse(id);}catch(e){return;}
    priceDraftBusy=true;
    let dlg=$('hub-price-draft');
    if(!dlg){dlg=document.createElement('dialog');dlg.id='hub-price-draft';dlg.className='h-price-draft';$('u-hub').append(dlg);}
    dlg.innerHTML='<form method="dialog"><button aria-label="Close generated slips">Close</button></form><h2>Checking current prices</h2><p role="status">Checking the exact lines and settlement-compatible books...</p>';
    if(!dlg.open)dlg.showModal();
    try{
      const params=new URLSearchParams({...q,stake:String(H.mt.stake||100)});
      const d=await api('market-slips?'+params);
      priceDraftRequest=id;
      const text=d.slips.map((l,i)=>`Bet ${i+1}: ${l.book_label} | ${l.player} | ${l.side} ${l.line} ${l.stat_label} (${l.period_label}) | ${l.event} | Odds ${l.american} | Stake $${l.stake.toFixed(2)}`).join('\n');
      const basis=d.basis&&num(d.basis.p_cal)?`<p class="h-pd-basis">Fair chance ${pct(d.basis.p_cal)} ${esc(mtFrom(d.basis))} · this price needs ${pct(d.basis.needs)}. Sportsbook EV: the average result of this one straight bet, per $100 staked.</p>`:'';
      dlg.innerHTML=`<form method="dialog"><button aria-label="Close generated slips">Close</button></form><h2>${d.mode==='arb'?'Two separate matched slips':'Your sportsbook slip'}</h2><p>${esc(d.note)}</p>${basis}<ol>${d.slips.map(l=>`<li><h3>${esc(l.book_label)}</h3><b>${esc(l.player)} - ${esc(mtSide(l.side))} ${esc(l.line)} ${esc(l.stat_label)}</b><p>${esc(l.period_label)} · ${esc(l.event)}${l.line_type==='alternate'?' · Alternate line':''}</p><p>Odds ${esc(l.american)} · Stake <strong>${mtMoney(l.stake)}</strong></p><p class="h-pd-age">Price checked ${esc(mtAgo(num(l.age_s)?l.age_s:mtAge(l)).toLowerCase())}</p></li>`).join('')}</ol>${num(d.profit_if_either_wins)?`<p>If either side wins at these prices: ${mtMoney(d.minimum_return)} returned on ${mtMoney(d.total_stake)} total (${mtMoney(d.profit_if_either_wins)} difference). A push or void is not a winning outcome.</p>`:''}<button data-hub="copy-price-draft">Recheck & copy slips</button><p role="status">${copy?'Rechecked. ':''}No bets have been placed.</p>`;
      if(copy){
        try{
          await navigator.clipboard.writeText(text+'\n'+d.note);
          dlg.querySelector('[role="status"]').textContent='Rechecked and copied. No bets have been placed.';
        }catch(copyError){
          dlg.querySelector('[role="status"]').textContent='Prices rechecked. '+(document.documentElement.hasAttribute('data-app-feel')?'Copying did not work.':'Your browser blocked copying.')+' Select the text below to copy manually. No bets have been placed.';
          const label=document.createElement('label');
          label.textContent='Slip text';
          const field=document.createElement('textarea');
          field.readOnly=true;field.rows=6;field.setAttribute('aria-label','Slip text');
          field.style.cssText='display:block;box-sizing:border-box;width:100%;max-width:100%;margin-top:8px;padding:12px;background:#111820;color:#f3f6fc;border:1px solid #42536b;border-radius:8px;font:inherit;resize:vertical';
          field.value=text+'\n'+d.note;label.append(field);dlg.append(label);
          field.focus();field.select();
        }
      }
    }catch(e){dlg.innerHTML='<form method="dialog"><button>Close</button></form><h2>Slip not generated</h2><p role="alert">'+esc(mtFailed(e))+'</p>'+mtRefusal(e.doc)+'<p>Your total stake stays '+esc(mtMoney(H.mt.stake))+'.</p>'
      +(e.doc?.reason||e.doc?.code?'':`<button type="button" data-hub="${copy?'price-draft-copy':'price-draft'}" data-id="${esc(id)}">Try again</button>`);}
    finally{priceDraftBusy=false;}
  }
  /* C16 (2026-11-30): a refused draft names each price that moved or went, with its old and new price (workspace_price_slips
     DraftRefused); the entered stake is kept for the next try */
  const mtOdds=d=>num(d)&&d>1?(d>=2?'+'+Math.round((d-1)*100):'-'+Math.round(100/(d-1))):null;   /* the server's american() form */
  /* the server's own sentence, or the page's; never a status, a code or the browser's words */
  function mtFailed(e){
    const said=String(e.doc?.error||e.message||'');
    return e.doc&&/^[A-Z].* .*[.]$/.test(said)?said:'Grader could not check these prices just now. Try again in a moment.';
  }
  function mtRefusal(doc){
    const legs=(doc&&Array.isArray(doc.legs)?doc.legs:[]).filter(l=>l&&l.book);
    if(!legs.length)return '';
    const who=l=>esc(l.book_label||l.book)+' '+esc(mtSide(l.side));
    const line=l=>doc.reason==='stale'?`${who(l)}: price checked ${esc(mtAgo(l.age_s).toLowerCase())}`
      :l.now==null?`${who(l)}: ${mtOdds(l.was)?esc(mtOdds(l.was))+' is ':''}no longer listed`
      :mtOdds(l.was)&&l.was!==l.now?`${who(l)} moved ${esc(mtOdds(l.was))} → ${esc(mtOdds(l.now))}`:`${who(l)} now ${esc(mtOdds(l.now)||'')}`;
    return `<ul class="h-pd-moved">${legs.map(l=>`<li>${line(l)}</li>`).join('')}</ul>`;
  }
  function mtDraftControl(row, mode){
    const start=mtEnd(row);
    if(!Number.isFinite(start))return '<small>Start time unavailable</small>';
    if(start<=mtNow())return '<small>Price expired</small>';
    if(row.flags?.length)return '<small>Price excluded from slips</small>';
    return draftButton(row,mode);
  }
  function mtEvRow(x,near,model){
    return `<li class="h-pc-row"><div class="h-pc-cell h-pc-pick" data-label="Pick">${mtPick(x)}</div>`
      +`<div class="h-pc-cell" data-label="Book & price">${mtPrice(x.book_label,x.american)}${x.kind==='prediction'?'<small>Prediction market</small>':''}${mtAlt(x)}${H.marketDoc?.owner&&(x.flags||[]).includes('Wide market')?'<small>Wide market (owner)</small>':''}</div>`
      +`<div class="h-pc-cell h-pc-fair" data-label="Fair chance vs needed"><span class="h-pc-wide">${pct(x.p_cal)} vs ${pct(x.needs)}</span><span class="h-pc-narrow">Fair ${pct(x.p_cal)} · needs ${pct(x.needs)}</span><small>${esc(mtFrom(x))}</small>${num(x.p_push)&&x.p_push>0?`<small>Exactly ${esc(x.line)} refunds the stake (${pct(x.p_push)})</small>`:''}</div>`
      +(near?`<div class="h-pc-cell h-pc-value" data-label="Per $100 against fair"><span class="h-pc-chip h-pc-short">${mtSigned(x.per_100)}<i> / $100</i></span></div>`
        :`<div class="h-pc-cell h-pc-value" data-label="Expected per $100"><span class="h-pc-chip">+${mtMoney(x.per_100)}<i> / $100</i></span></div>`)
      +`<div class="h-pc-cell h-pc-age" data-label="Checked">${esc(mtAgo(mtAge(x)))}${!near&&!model&&x.kind==='sportsbook'?mtDraftControl(x,'ev'):''}</div></li>`;
  }
  const mtArbSplit=x=>{const [a,b]=x.legs||[];return a&&b?mtSplit(H.mt.stake,a.odds,b.odds):null;};
  function mtArbRow(x){
    const sp=mtArbSplit(x);
    const leg=(l,i)=>`<div class="h-pc-cell h-pc-leg" data-label="Bet ${i+1}"><span>${esc(l.book_label)} ${esc(mtSide(l.side))} ${esc(x.line)} ${esc(l.american||'')}</span><small>stake <b>${sp?mtCents(sp.stakes[i]):'—'}</b></small><small class="h-pc-leg-age">checked ${esc(mtAgo(mtAge(l)).replace('Time unavailable','—').toLowerCase())}</small></div>`;   /* T21: each leg's own age */
    return `<li class="h-pc-row h-pc-arb"><div class="h-pc-cell h-pc-pick" data-label="Pick">${mtPick({...x,side:null})}${mtAlt(x)}</div>${(x.legs||[]).map(leg).join('')}`
      +`<div class="h-pc-cell h-pc-value" data-label="Either way you get">${sp?`<span class="h-pc-chip"><b>${mtCents(sp.back)}</b> back <i>(+${mtCents(sp.back-sp.total)})</i></span>`:'<span class="h-pc-chip h-pc-short">No margin at this stake</span>'}${NEXT&&sp?`<small class="h-pc-margin">Margin ${Number(x.return_per_100).toFixed(2)}% before rounding</small>`:''}</div>`
      +`<div class="h-pc-cell h-pc-age" data-label="Oldest leg checked">${esc(mtAgo(mtLegsAge(x)))}${sp?mtDraftControl(x,'arb'):'<small>Rounding to whole cents leaves no margin at this total.</small>'}</div></li>`;
  }
  const mtHead=cols=>`<li class="h-pc-row h-pc-head" aria-hidden="true">${cols.map(c=>`<div class="h-pc-cell">${c}</div>`).join('')}</li>`;
  function mtCompareMarkets(rows,filters){
    const markets=new Map();
    for(const row of rows){
      // Older sheets without a canonical ID remain individual rows.
      const key=row.leg_id||row;
      if(!markets.has(key))markets.set(key,[]);
      markets.get(key).push(row);
    }
    function quote(row,side){
      const price=row.prices[side];
      if(price)return esc(mtSide(side))+' '+esc(price.american);
      return filters.side!=='all'&&filters.side!==side?'Hidden by side filter':'Not listed';
    }
    function priceRow(row){
      return `<li class="h-pc-row"><div class="h-pc-cell"><b>${esc(row.book_label)}</b>${row.arb_leg===false?`<small class="h-pc-cmp-only">${MT_CMP_ONLY}</small>`:''}${row.rules_confirmed||!H.marketDoc?.owner?'':'<small>Settlement rules not read (owner view)</small>'}${mtAlt(row)}</div><div class="h-pc-cell">${quote(row,'over')}</div><div class="h-pc-cell">${quote(row,'under')}</div><div class="h-pc-cell">${esc(mtAgo(mtAge(row)))}</div></li>`;
    }
    const groups=[...markets.values()].sort((a,b)=>b.length-a.length);
    const content=groups.map((group,index)=>{
      const prices=`<ol class="h-pc-list">${group.map(priceRow).join('')}</ol>`;
      if(group.length===1)return `<div class="h-compare-single">${mtPick(group[0])}${prices}</div>`;
      return `<details class="h-compare-group" data-market="${esc(group[0].leg_id)}"${mtMode()==='arb'&&!index?' open':''}><summary><span>${mtPick(group[0])}</span><span>Compare ${group.length} books</span></summary>${prices}</details>`;
    }).join('');
    return `<section class="h-pc-section" aria-label="Current book comparisons"><h3>Current book comparisons</h3><p>Up to 10 recently checked markets per book. Expand a prop to compare the listed odds.</p>${content}</section>`;
  }
  function marketHTML(){
    H.evImpossible=false;
    if(H.marketLoading&&!H.marketDoc)return '<p class="h-mt-state" role="status">Checking current prices…</p>';
    if(H.marketError&&!H.marketDoc)return `<p class="h-mt-state h-warning" role="status">${esc(H.marketError)} Use Refresh prices to try again.</p>`;
    if(!H.marketDoc)return '<p class="h-mt-state">Choose Refresh prices to read the latest prices.</p>';
    const d=H.marketDoc,f=H.mt,sports=mtSports(d),owner=!!d.owner,mode=mtMode();
    const ageText=t=>t==null||!Number.isFinite(t)?'—':t<60?Math.round(t)+'s':t<5400?Math.floor(t/60)+'m':(t/3600).toFixed(1)+'h';
    const builtAge=(mtNow()-Date.parse(d.as_of))/1000;
    /* QOL 2026-11-07: a refresh that fails keeps the last good sheet on screen under a warning (it used to blank the whole section);
       the server's age limits below still drop any price or pair that is too old */
    const head=H.marketError?`<p class="h-mt-state h-warning" role="status">Prices could not be refreshed. Showing the sheet built ${Number.isFinite(builtAge)?ageText(Math.max(0,builtAge))+' ago':'earlier'}. Use Refresh prices to try again.</p>`
      :Number.isFinite(builtAge)&&builtAge>120?`<p class="h-mt-state" role="status">These prices were built ${ageText(builtAge)} ago. Refresh prices for the current sheet.</p>`:'';
    const ready=sports.filter(s=>d.sports[s]?.state!=='unavailable');
    if(sports.length&&!ready.length)return head+'<p class="h-mt-state" role="status">Prices unavailable. Select Refresh prices to retry.</p>';
    /* C7 (2026-11-30): one sport that could not be read is named, never dropped silently */
    const down=sports.filter(s=>!ready.includes(s)),names=a=>a.map(s=>SPORTS[s]||s).join(', ');
    const partial=down.length?`<p class="h-mt-state h-warning" role="status">Prices unavailable for ${esc(names(down))}. Showing ${esc(names(ready))}. Select Refresh prices to retry.</p>`:'';
    let agedN=0,agedMin=Infinity,started=false;   /* audit-ev-1210: rows the age rules below removed, and the newest of them (for "Prices too old") */
    let ev=[],arb=[],near=[],comparisons=[],pairs=[],model=[],all=0,quotes=0,lines=0,legQ=0,legL=0,legKnown=mode==='arb',altHidden=0;
    /* the server's own age limits, applied again on every draw: a sheet left open never shows a pair or price it would no longer
       build (review 2026-11-05). The tab also reloads the sheet when it comes back into view (see visibilitychange below). */
    const m0=d.method||{},evMax=Number(m0.ev_stale_s)||1800,arbMax=Number(m0.arb_max_age_s)||300;
    const now=mtNow();
    let next=Infinity;
    const current=(r,prices,limit)=>{
      const end=Math.min(mtEnd(r),...prices.map(l=>Math.min(mtExpiry(l),Date.parse(l.seen_at)+limit*1000)));
      if(Date.parse(r.start_utc)<=now)started=true;
      if(!(end>now)||prices.some(l=>mtAge(l)==null))return false;
      next=Math.min(next,end);
      return true;
    };
    const live=r=>current(r,[r],evMax),liveArb=r=>current(r,r.legs,arbMax);
    for(const s of ready){const x=d.sports[s]||{};
      quotes+=x.quotes_checked||0;lines+=x.markets_checked||0;
      /* #/arb (2026-11-30): the prices and lines of the books that can be an arbitrage leg only (server arb_quotes_checked) */
      if(typeof x.arb_quotes_checked==='number'){legQ+=x.arb_quotes_checked;legL+=x.arb_markets_checked||0;}else legKnown=false;
      for(const r of x.comparisons||[]){
        if(!live(r))continue;
        const prices=Object.entries(r.prices||{}).filter(([side])=>mtKeep(s,{...r,side},false));
        if(prices.length)comparisons.push({...r,prices:Object.fromEntries(prices)});
      }
      /* near misses carry their own ages and reason (server); shown while their prices are within the display limit */
      if(mode!=='ev')for(const r of x.closest_pairs||[]){
        if(!current(r,r.legs,evMax)||!mtKeep(s,r,true))continue;
        const until=Math.min(mtEnd(r),...r.legs.map(l=>Math.min(mtExpiry(l),Date.parse(l.seen_at)+arbMax*1000)));
        if(until>now)next=Math.min(next,until);
        pairs.push({...r,aged:r.reason==='too_old'||until<=now});
      }
      if(mode!=='arb')model.push(...(x.ev_model||[]).filter(r=>mtBook(r)&&live(r)&&mtKeep(s,r,false)));
      const e=mode==='arb'?[]:(x.ev||[]).filter(r=>mtBook(r)&&live(r)),a=mode==='ev'?[]:(x.arbitrage||[]).filter(liveArb);all+=e.length+a.length;
      for(const r of mode==='arb'?[]:(x.ev||[]).filter(r=>mtBook(r)&&!live(r))){agedN++;const g=mtAge(r);if(num(g))agedMin=Math.min(agedMin,g);}
      for(const r of mode==='ev'?[]:(x.arbitrage||[]).filter(r=>!liveArb(r))){agedN++;const g=mtLegsAge(r);if(num(g))agedMin=Math.min(agedMin,g);}
      ev.push(...e.filter(r=>mtKeep(s,r,false)&&num(r.ev)&&r.ev>=Number(f.minEv)));
      arb.push(...a.filter(r=>mtKeep(s,r,true)));
      /* rows the standard-lines default alone hides (they pass every other filter): named in the empty state with the toggle */
      if(!f.alt){const on={...f,alt:true},k=(r,legs)=>!mtKeep(s,r,legs)&&mtKeepWith(on,s,r,legs);
        altHidden+=e.filter(r=>k(r,false)&&num(r.ev)&&r.ev>=Number(f.minEv)).length+a.filter(r=>k(r,true)).length;}
      if(mode!=='arb')near.push(...(x.closest||[]).filter(r=>mtBook(r)&&live(r)&&mtKeep(s,r,false)&&num(r.per_100)));}
    armMarkets(next);
    ev.sort((a,b)=>f.sort==='fresh'?(mtAge(a)??1e12)-(mtAge(b)??1e12):f.sort==='chance'?b.p_cal-a.p_cal:b.per_100-a.per_100);
    arb.sort((a,b)=>f.sort==='fresh'?mtLegsAge(a)-mtLegsAge(b):b.return_per_100-a.return_per_100||mtLegsAge(a)-mtLegsAge(b));
    const at=new Date(d.as_of),clock=Number.isFinite(at.getTime())?at.toLocaleTimeString([], {hour:'numeric',minute:'2-digit'}):'';
    const one=sports.length===1&&['cs2','lol'].includes(sports[0])?sports[0]:null;
    let body=partial+(started?'<p class="h-pc-closed"><b>Game started</b> · Closed lines have been removed.</p>':'');
    /* C5 / C6 (2026-11-30): three different empty answers, never one generic line. (1) a fair chance cannot be computed with the
       books that have confirmed rules here (a price needs 2 OTHER independent books); (2) no both-sides pair can meet the 5-minute
       rule with prices as they arrive (with the real ages); (3) prices were checked and nothing qualifies. */
    const bookSports=ready.filter(s=>!['cs2','lol'].includes(s)&&(d.sports[s]?.quotes_checked||0)>0);
    const famText=s=>{const fs=(d.sports[s]?.priced_by||[]).filter(x=>(x.books||[]).length);return fs.length?fs.map(x=>x.books.map(b=>b.label+(owner&&b.arb_leg===false?' ('+MT_CMP_ONLY+')':'')).join(' / ')).join(' and '):'none';};
    const evImpossible=mode!=='arb'&&bookSports.length&&bookSports.every(s=>d.sports[s]?.sections_possible&&!d.sports[s].sections_possible.ev);
    /* qa-1210 tools-3: with no sportsbook price that can be rated, the sheet says why once and the sportsbook slip generator is left
       off (a permanently disabled "Generate best bet slip" read as a broken tool); the book comparisons below stay */
    H.evImpossible=!!evImpossible&&!ev.length;
    const evWhy=evImpossible?`<p class="h-mt-state h-pc-none h-ev-impossible" role="status"><b class="h-empty-title">Sportsbook EV cannot be computed with these books</b>A fair chance for a price needs ${Number(d.sports[bookSports[0]].min_books)||2} other independent books with confirmed settlement rules besides the book being priced. ${bookSports.map(s=>`${esc(SPORTS[s]||s)}: ${esc(famText(s))}`).join('. ')}. Price comparisons below are listed for reference.</p>`:'';
    const minsUp=s=>Math.max(1,Math.round((s||0)/60));
    const arbWhy=()=>{
      const w=bookSports.map(s=>d.sports[s]?.arb_window).filter(Boolean),lim=arbMax;
      const pairable=w.reduce((n,x)=>n+(x.lines||0),0),met=w.reduce((n,x)=>n+(x.met||0),0);
      const fresh=w.map(x=>x.freshest_s).filter(num),med=w.map(x=>x.median_s).filter(num);
      if(!bookSports.length)return '';
      if(!pairable)return `No line has two books with the same settlement rules pricing Over and Under right now, so no pair can form.`;
      if(!met&&fresh.length)return `A pair needs both prices checked within ${minsUp(lim)} min. On the ${pairable.toLocaleString()} lines where two compatible books price both sides, the freshest pairing was checked ${minsUp(Math.min(...fresh))} min ago${med.length?` (typical ${minsUp(Math.max(...med))} min)`:''}, so none qualifies.`;
      /* some lines meet the age rule (the rest are older): say how many, and that none of those returns more than the stake */
      if(met<pairable)return `${met.toLocaleString()} of the ${pairable.toLocaleString()} lines where two compatible books price both sides have both prices checked within ${minsUp(lim)} min; none of those returns more than the total staked at current prices.`;
      return `On the ${pairable.toLocaleString()} lines where two compatible books price both sides, none returns more than the total staked at current prices.`;
    };
    /* audit-ev-1210: the arbitrage empty state in the shared freshness language - prices too old (the 5-minute pair rule removed
       every pairing: when the freshest one was read), no qualifying edge (pairs are current, none pays both ways) or no games */
    const arbState=()=>{
      const w=bookSports.map(s=>d.sports[s]?.arb_window).filter(Boolean),pairable=w.reduce((n,x)=>n+(x.lines||0),0),met=w.reduce((n,x)=>n+(x.met||0),0);
      const fresh=w.map(x=>x.freshest_s).filter(num),at=Date.parse(d.as_of);
      if(!bookSports.length||(!pairable&&!quotes))return freshState('no_games',{detail:'No game has sportsbook prices to pair right now.'});
      if(pairable&&!met&&fresh.length)return freshState('stale',{at:at-Math.min(...fresh)*1000,source:'the freshest pairing',detail:'No arbitrage right now. '+arbWhy()});
      return freshState('none',{at,source:'sportsbook prices',detail:'No arbitrage right now. '+arbWhy()});
    };
    if(one&&!all&&!(d.sports[one]?.sections_possible?.ev||d.sports[one]?.sections_possible?.arb))
      body+=`<p class="h-mt-state h-pc-none">No sportsbook offers ${esc(SPORTS[one])} prices right now, so there is nothing to check here. ${esc(SPORTS[one])} lines are on the Board.</p>`;
    else if(!ev.length&&!arb.length&&!all&&evImpossible&&mode==='ev')body+=evWhy;
    else if(!ev.length&&!arb.length&&!all&&near.length){
      /* T6: nothing pays more than its fair chance, so the sheet lists what is closest, best first, instead of one empty line */
      near.sort((a,b)=>f.sort==='fresh'?(mtAge(a)??1e12)-(mtAge(b)??1e12):f.sort==='chance'?b.p_cal-a.p_cal:b.per_100-a.per_100);
      body+=`<section class="h-pc-section h-pc-near" aria-label="Closest to their fair chance"><h3>Closest to their fair chance</h3><p class="h-pc-ask">No price pays more than its fair chance right now. Checked ${quotes.toLocaleString()} prices on ${lines.toLocaleString()} lines${clock?' at '+esc(clock):''}. These come closest, best first.</p>`
        +`<ol class="h-pc-list h-pc-ev${f.dense?' is-compact':''}">${mtHead(['Pick','Book &amp; price','Fair chance vs needed','Per $100 against fair','Checked'])}${near.map(x=>mtEvRow(x,true)).join('')}</ol></section>`;}
    else if(!ev.length&&!arb.length)
      body+=all&&altHidden?`<p class="h-mt-state h-pc-none">${altHidden===1?'One price is':altHidden.toLocaleString()+' prices are'} on a book's alternate line, and standard lines are shown by default. <button type="button" data-hub="market-alt">Include alternate lines</button></p>`
        :all?`<p class="h-mt-state h-pc-none">No prices match these filters. Clear a filter to see all ${all} rows. <button type="button" data-hub="mt-clear">Clear filters</button></p>`
        :agedN?`<p class="h-mt-state h-pc-none" role="status">${freshState('stale',{at:Number.isFinite(agedMin)?mtNow()-agedMin*1000:null,source:'sportsbook prices',
          detail:`${agedN.toLocaleString()} ${mode==='arb'?(agedN===1?'pair':'pairs'):(agedN===1?'price':'prices')} expired after this sheet was built. Prices must be within ${minsUp(mode==='arb'?arbMax:evMax)} minutes and the game must still be open.`})}</p>`
        :mode==='arb'?`<p class="h-mt-state h-pc-none" role="status">${arbState()}</p>`
        :evImpossible?evWhy:`<p class="h-mt-state h-pc-none" role="status">${quotes?freshState('none',{at:Date.parse(d.as_of),source:'sportsbook prices',detail:`No price pays more than its fair chance. Checked ${quotes.toLocaleString()} prices on ${lines.toLocaleString()} lines.`})
          :freshState('no_games',{detail:'No game has sportsbook prices to check right now.'})}</p>`;
    if(ev.length){const x=ev[0];
      body+=`<section class="h-pc-section" aria-label="Prices better than the fair chance"><h3>Prices better than the fair chance</h3><p class="h-pc-ask">Which single bets pay more than their real chance is worth? Sportsbook EV: the average result of one straight bet per $100 at the book's price, with the fair chance from other books.</p>${mtStakeBox('Stake for a bet slip')}`
        +`<p class="h-pc-example">${esc(x.book_label)} pays ${esc(x.american)} on ${esc(mtSide(x.side))} ${esc(x.line)}, which needs a ${pct(x.needs)} chance to break even${num(x.p_push)&&x.p_push>0?` (exactly ${esc(x.line)} refunds the stake)`:''}. The fair chance is ${pct(x.p_cal)}, so over many bets like this you would average about +${mtMoney(x.per_100)} per $100.</p>`
        +`<ol class="h-pc-list h-pc-ev${f.dense?' is-compact':''}">${mtHead(['Pick','Book &amp; price','Fair chance vs needed','Expected per $100','Checked'])}${ev.map(x=>mtEvRow(x,false)).join('')}</ol></section>`;}
    if(arb.length){const x=arb[0],[l1,l2]=x.legs;
      body+=`<section class="h-pc-section" aria-label="Bet both sides at two books"><h3>Bet both sides at two books</h3><p class="h-pc-ask">At these prices either winning side covers both stakes. A tie or void can refund the stakes.</p>`
        +(ev.length?'':mtStakeBox('Total stake'))
        +(()=>{const sp=mtArbSplit(x);return sp?`<p class="h-pc-example">Put <b>${mtCents(sp.stakes[0])}</b> on ${esc(mtSide(l1.side))} at ${esc(l1.book_label)} ${esc(l1.american)} and <b>${mtCents(sp.stakes[1])}</b> on ${esc(mtSide(l2.side))} at ${esc(l2.book_label)} ${esc(l2.american)}: either result pays at least <b>${mtCents(sp.back)}</b> for <b>${mtCents(sp.total)}</b> staked at these prices.</p>`
          :`<p class="h-pc-example">At ${esc(mtMoney(H.mt.stake))} the best pair leaves no margin once each stake is rounded to whole cents.</p>`;})()
        +`<ol class="h-pc-list h-pc-arbs${f.dense?' is-compact':''}">${mtHead(['Pick','Bet 1','Bet 2','Either way you get','Checked'])}${arb.map(mtArbRow).join('')}</ol></section>`;}
    if(pairs.length){
      pairs.sort((a,b)=>Number(a.aged)-Number(b.aged)||(f.sort==='fresh'?mtLegsAge(a)-mtLegsAge(b):b.margin_pct-a.margin_pct));
      /* near misses (2026-11-30): never arbitrage, never a slip; each says why, with each price's own age */
      const why=r=>r.aged?`Both prices must be checked within ${minsUp(r.limit_s||arbMax)} min; ${r.legs.map(l=>esc(l.book_label)+' '+esc(mtAgo(mtAge(l)).toLowerCase())).join(', ')}.`:
        Number(r.margin_pct)<0?'Returns less than the total staked at these prices.':'No margin after covering both outcomes.';
      const matched=r=>`<li class="h-pc-row h-pc-match"><div class="h-pc-cell">${mtPick(r)}${mtAlt(r)}</div>`
        +r.legs.map(l=>`<div class="h-pc-cell h-pc-quote"><small>${esc(l.book_label)}</small><b>${esc(mtSide(l.side))} ${esc(r.line)} · ${esc(l.american)}</b><small>Checked ${esc(mtAgo(mtAge(l)).toLowerCase())}</small></div>`).join('')
        +`<div class="h-pc-cell h-pc-margin"><b>${r.aged?'Expired':Number(r.margin_pct).toFixed(2)+'%'}</b><small>${r.aged?'Pair window':'Margin'}</small></div><div class="h-pc-cell h-pc-why">${why(r)}</div></li>`;
      body+=`<section class="h-pc-section h-pc-matches" aria-label="Closest matched prices"><h3>Closest matched prices</h3><p>Comparison only · same line and settlement rules at two books. These pairs cannot generate slips.</p><ol class="h-pc-list">${pairs.slice(0,25).map(matched).join('')}</ol></section>`;
    }
    if(model.length){
      model.sort((a,b)=>b.per_100-a.per_100);
      body+=`<section class="h-pc-section" aria-label="Priced with Grader chance (model estimate)"><h3>Priced with Grader chance (model estimate)</h3><p>Grader's model chance against the book's price, kept apart from prices rated by other books. No bet slip is made from these.</p>`
        +`<ol class="h-pc-list h-pc-ev h-pc-model${f.dense?' is-compact':''}">${mtHead(['Pick','Book &amp; price','Grader chance (model estimate) vs needed','Expected per $100','Checked'])}${model.map(x=>mtEvRow(x,false,true)).join('')}</ol></section>`;
    }
    if(evImpossible&&mode==='all'&&!ev.length&&body.indexOf('h-empty-title')<0)body+=evWhy;
    if(comparisons.length)body+=mtCompareMarkets(comparisons,f);
    const m=d.method||{},mins=s=>Math.round((s||0)/60);
    const method=`<details class="h-mt-method"><summary>How these numbers are worked out</summary><ul>`
      +`<li>The fair chance is Grader’s chance only where Grader’s chances have been checked against results. Otherwise it is the average of at least two other sportsbooks at the same line, with their cut removed.</li>`
      +`<li>A price is only used if it was seen in the last ${mins(m.ev_stale_s||1800)} minutes. A both-sides pair needs both prices seen in the last ${mins(m.arb_max_age_s||300)} minutes.</li>`
      +`<li>Prediction markets and pick’em apps are never used for both-sides bets.</li></ul>`
      +(owner&&m.ev?`<details class="h-mt-formulas"><summary>Formulas (owner)</summary><p>${esc(m.ev)}.</p><p>Fair chance: ${esc(m.p_cal)}</p><p>Both sides: ${esc(m.arbitrage)}. Wide market above ${Math.round((1+(m.wide_overround||.08))*100)}%.</p></details>`:'')+`</details>`;
    /* on Arbitrage the counts are the leg books' own (owner 2026-11-30: excluded books never inflate the eligible count); an older
       sheet without those counts keeps the all-books price count apart from the leg-book count */
    const nb=mtBooks(d).length,legBooks=`${nb} ${nb===1?'book':'books'} that can be an arbitrage leg`;
    const cov=mode!=='arb'?`Checked ${quotes.toLocaleString()} prices across ${lines.toLocaleString()} lines / ${nb} books with listed prices`
      :legKnown?`Checked ${legQ.toLocaleString()} ${legQ===1?'price':'prices'} across ${legL.toLocaleString()} ${legL===1?'line':'lines'} / ${legBooks}`
      :`Checked ${quotes.toLocaleString()} prices across ${lines.toLocaleString()} lines from all books. ${nb} ${nb===1?'book':'books'} can be an arbitrage leg`;
    return head+`<p class="h-pc-coverage">${cov}${clock?' / '+esc(clock):''}</p>`+body+method+(owner?mtOwnerHTML(d,ageText):'');
  }
  /* owner only: what members never see (flagged pairs, pick'em rows, exclusion counts), so no original detail is lost */
  function mtOwnerHTML(d,ageText){
    const tbl=(cols,rows)=>`<div class="h-table-wrap"><table class="h-table h-owner-table"><thead><tr>${cols.map(c=>`<th>${c}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
    const parts=mtSports(d).map(s=>{const x=d.sports[s]||{},name=esc(SPORTS[s]||s);
      const fl=(x.flagged||[]).filter(r=>mtKeep(s,r,true)),pk=(x.ev||[]).filter(r=>r.kind==='pickem'&&mtKeep(s,r,false));
      const ex=Object.entries(x.excluded||{}),exl=Object.entries(x.excluded_lines||{});
      return `<h4>${name} <small>${(x.ev||[]).length} priced · ${(x.arbitrage||[]).length} both-sides · ${x.quotes_checked||0} prices on ${x.markets_checked||0} lines · newest ${ageText(mtAge({seen_at:x.newest_quote_at}))}${x.sections_possible?` · possible: price ${x.sections_possible.ev?'yes':'no'}, both sides ${x.sections_possible.arb?'yes':'no'}`:''}</small></h4>`
        +(fl.length?`<details class="h-mt-flagged"><summary>Flagged and left out (${fl.length})</summary>${tbl(['Player / market','Legs','Margin %','Why'],fl.map(r=>`<tr><td>${esc(r.player)}<small>${esc(r.stat_label||'')} · ${esc(r.event||'')}</small></td><td>${r.legs.map(l=>`${esc(l.book_label)} ${esc(mtSide(l.side))} ${esc(r.line)} ${Number(l.odds).toFixed(2)} · ${ageText(mtAge(l))}`).join('<br>')}</td><td class="h-num">${Number(r.margin_pct).toFixed(2)}%</td><td>${esc((r.flags||[]).join(', '))}</td></tr>`).join(''))}</details>`:'')
        +(pk.length?`<details><summary>Pick'em, not a single bet (${pk.length})</summary>${tbl(['Player / market','Book','Side / line','Multiplier','Fair chance','Per $100'],pk.map(r=>`<tr><td>${esc(r.player)}</td><td>${esc(r.book_label)}</td><td>${esc(mtSide(r.side))} ${esc(r.line)}</td><td class="h-num">${Number(r.odds).toFixed(2)}x</td><td class="h-num">${pct(r.p_cal)}</td><td class="h-num">${num(r.per_100)?'+'+mtMoney(r.per_100):'—'}</td></tr>`).join(''))}</details>`:'')
        +(ex.length?`<details><summary>Prices not rated, and why</summary>${ex.map(([k,n])=>`<p>${esc(k)}: ${Number(n)} prices</p>`).join('')}${exl.map(([k,n])=>`<p>${esc(k)}: ${Number(n)} lines</p>`).join('')}</details>`:'');}).join('');
    return `<details class="h-mt-owner"><summary>Owner check</summary>${parts}</details>`;
  }
  /* C15 (2026-11-30): the same limits as the draft ($1 to $100,000, whole cents, rounded down); an amount outside them is
     refused here with a reason and the last valid stake is kept, so the list never shows a split the server would refuse */
  function mtStakeBox(label){
    return `<label class="h-pc-stake">${esc(label)} <span>$</span><input id="hub-mt-stake" type="number" inputmode="decimal" min="1" max="100000" step="0.01" value="${esc(H.mt.stakeRaw??H.mt.stake)}"${H.mt.stakeError?' aria-invalid="true" aria-describedby="hub-mt-stake-err"':''}></label>`
      +(H.mt.stakeError?`<p class="h-pc-stake-err" id="hub-mt-stake-err" role="alert">${esc(H.mt.stakeError)}</p>`:'');
  }
  function mtStakeInput(e){
    if(e.target.id!=='hub-mt-stake')return;
    const raw=e.target.value,v=Math.floor(Math.round(Number(raw)*1e6)/1e4)/100;
    H.mt.stakeRaw=raw;
    if(!(Number.isFinite(v)&&v>=1&&v<=100000))H.mt.stakeError='Enter a total stake from $1 to $100,000.';
    else{H.mt.stakeError='';H.mt.stake=v;}
    /* the rows repaint on every key, but the box being typed in is kept (its text, caret and focus): the repainted copy is
       swapped for it, carrying only its error state */
    const live=e.target;
    paintMarketResults();
    const fresh=$('hub-mt-stake');
    if(fresh&&fresh!==live){
      for(const a of ['aria-invalid','aria-describedby']){if(fresh.hasAttribute(a))live.setAttribute(a,fresh.getAttribute(a));else live.removeAttribute(a);}
      fresh.replaceWith(live);
    }
    live.focus({preventScroll:true});
  }
  const MT_CSS='#u-hub .h-price-draft{width:min(640px,90vw);max-height:85vh;overflow:auto;background:var(--u-bg);color:var(--u-text);border:1px solid var(--u-line);padding:24px;border-radius:12px}#u-hub .h-price-draft>form{padding:0;border:0;background:none;display:flex;justify-content:flex-end;margin:0 0 12px}#u-hub .h-price-draft ol{padding:0;list-style:none}#u-hub .h-price-draft li{border-top:1px solid var(--u-line);padding:12px 0}#u-hub .h-price-draft button,#u-hub .h-pc-age button{min-height:44px}#u-hub .h-pc-age button{display:block;margin-top:8px}'
    +'#u-hub .h-market-filters{display:flex;flex-wrap:wrap;gap:8px;align-items:end;padding:12px;margin:0 0 14px;border:1px solid var(--u-line);border-radius:9px;background:var(--u-panel)}'
    +'#u-hub .h-market-filters label{display:grid;gap:4px;flex:1 1 130px;min-width:0;font-size:11px;color:var(--u-muted)}#u-hub .h-market-filters .h-search{flex:2 1 220px}'
    +'#u-hub .h-market-filters :is(input,select){width:100%;min-height:40px}#u-hub .h-market-filters button{flex:0 0 auto;min-height:40px}'
    +'#u-hub .h-mt-more{flex:1 1 100%;margin:0}#u-hub .h-market-tools details.h-mt-more>summary{min-height:40px;display:inline-flex;align-items:center;gap:6px;padding:0 12px;border:1px solid var(--u-line);border-radius:8px;cursor:pointer;color:var(--u-text);background:var(--u-bg,transparent)}'
    +'#u-hub .h-market-tools summary{list-style:none}#u-hub .h-market-tools summary::-webkit-details-marker{display:none}'
    +'#u-hub .h-market-tools summary::after{content:"";width:7px;height:7px;margin-left:8px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:rotate(45deg) translateY(-2px);transition:transform .15s;flex:none}'
    +'#u-hub .h-market-tools details[open]>summary::after{transform:rotate(225deg) translateY(-1px)}#u-hub .h-pc-nb{white-space:nowrap}'
    +'#u-hub .h-mt-more-body{display:flex;flex-wrap:wrap;gap:8px;align-items:end;padding-top:8px}'
    +'#u-hub .h-pc-lede{margin:0 0 12px;color:var(--u-muted)}#u-hub .h-pc-section{margin:0 0 18px}#u-hub .h-pc-section h3{margin:0 0 2px;font-size:16px}'
    +'#u-hub .h-pc-ask{margin:0 0 6px;color:var(--u-muted)}#u-hub .h-pc-example{margin:0 0 10px;padding:10px 12px;border-left:3px solid var(--u-line2);background:var(--u-panel);border-radius:0 8px 8px 0;font-size:13px}'
    +'#u-hub .h-pc-list{list-style:none;margin:0;padding:0;border:1px solid var(--u-line);border-radius:9px;overflow:hidden}'
    +'#u-hub .h-pc-row{display:grid;grid-template-columns:minmax(0,2.2fr) minmax(0,1.4fr) minmax(0,1.3fr) minmax(0,1.1fr) minmax(0,.8fr);gap:10px;align-items:center;padding:10px 12px;border-top:1px solid var(--u-line)}'
    +'#u-hub .h-pc-row:first-child{border-top:0}#u-hub .h-pc-head{font-size:11px;color:var(--u-muted);background:var(--u-panel);padding-top:8px;padding-bottom:8px}'
    +'#u-hub .h-pc-cell{min-width:0;overflow-wrap:anywhere}#u-hub .h-pc-cell small{display:block;color:var(--u-muted);font-size:12px}#u-hub .h-pc-dec{color:var(--u-muted)}'
    +'#u-hub .h-pc-narrow{display:none}#u-hub .h-pc-chip{display:inline-block;padding:3px 8px;border-radius:6px;background:rgba(63,208,122,.12);color:#3FD07A;font-weight:600;white-space:nowrap}'
    +'#u-hub .h-pc-chip.h-pc-short{background:rgba(148,163,184,.14);color:var(--u-text)}'
    +'#u-hub .h-pc-chip i{font-style:normal;font-weight:400;color:var(--u-muted)}#u-hub .h-pc-age{color:var(--u-muted);font-size:12px}'
    +'#u-hub .h-pc-list.is-compact .h-pc-row{padding-top:5px;padding-bottom:5px;font-size:12px}#u-hub .h-pc-list.is-compact .h-pc-cell small{display:inline;margin-left:6px}'
    +'#u-hub .h-pc-stake{display:inline-flex;align-items:center;gap:6px;margin:0 0 8px;color:var(--u-muted)}#u-hub .h-pc-stake input{width:120px;min-height:40px;font-variant-numeric:tabular-nums}'
    +'#u-hub .h-pc-stake-err{margin:-4px 0 8px;color:var(--u-text);font-size:12px}#u-hub .h-pc-stake input[aria-invalid=true]{border-color:var(--u-warn,#d97706)}'
    +'#u-hub .h-pc-alt{color:var(--u-muted)}#u-hub .h-pc-why{font-size:12px;color:var(--u-muted)}#u-hub .h-pd-moved{margin:8px 0;padding-left:18px}#u-hub .h-pd-age{color:var(--u-muted);font-size:12px;margin:2px 0 0}'
    +'#u-hub .h-pd-basis{font-size:13px;color:var(--u-muted)}#u-hub #hub-mt-alt[aria-pressed=true]{border-color:var(--u-accent,#3b82f6)}'
    +'#u-hub .h-pc-list,#u-hub .h-pc-chip,#u-hub .h-pc-age{font-variant-numeric:tabular-nums}'
    +'#u-hub .h-mt-state .h-empty-title{display:block;margin-bottom:4px}'
    +'#u-hub .h-mt-state{padding:12px;border:1px dashed var(--u-line);border-radius:8px;color:var(--u-muted)}#u-hub .h-mt-state.h-warning{color:var(--u-text);border-color:var(--u-line2)}'
    +'#u-hub .h-mt-method ul{margin:6px 0;padding-left:18px}#u-hub .h-mt-method li{margin:4px 0}'
    +'#u-hub .h-market-tools .h-table-wrap{overflow-x:auto;margin:6px 0 14px}#u-hub .h-owner-table{width:100%;border-collapse:collapse}#u-hub .h-owner-table small{display:block}#u-hub .h-owner-table .h-num{white-space:nowrap}'
    +'#u-hub .h-market-tools details{margin:6px 0 12px}#u-hub .h-market-tools summary{min-height:40px;display:flex;align-items:center;cursor:pointer;font-weight:600}'
    /* QOL 2026-11-07: Refresh prices kept its own height (it stretched to the heading block, ~110px tall on desktop); the both-sides
       "Either way you get" figure wraps inside its column instead of running into Checked; the no-match Clear filters is a real target */
    +'#u-hub #hub-market-results>section.h-mt-state{padding:12px 0;margin:12px 0}#u-hub .h-pc-coverage{font-size:12px;color:var(--u-muted)}'
    +'#u-hub .h-compare-group>summary{justify-content:space-between;gap:12px}#u-hub .h-compare-group summary span:last-child{white-space:nowrap;color:var(--u-muted)}#u-hub .h-compare-group summary small,#u-hub .h-compare-single>small{display:block;font-weight:400}#u-hub .h-compare-single{padding:8px 0}'
    +'#u-hub .h-market-tools>.h-section-head>button{align-self:flex-start;min-height:40px;white-space:nowrap}'
    +'#u-hub #hub-market-tools[data-mode=arb] .h-section-head>button{min-height:44px}#u-hub #hub-mt-results[hidden]{display:none}#u-hub #hub-market-tools[data-mode=arb] #hub-mt-clock{display:inline-block;white-space:nowrap}#u-hub #hub-market-results .h-pc-section{scroll-margin-top:76px}'
    +'#u-hub #hub-market-results .h-pc-match{grid-template-columns:minmax(0,2fr) repeat(2,minmax(0,1.4fr)) minmax(0,.8fr) minmax(0,1.5fr);gap:10px;padding:14px;background:var(--u-panel)}'
    +'#u-hub .h-pc-match .h-pc-quote{font-variant-numeric:tabular-nums}#u-hub .h-pc-match .h-pc-margin b{display:inline-block;padding:4px 7px;border-radius:6px;background:rgba(128,148,173,.13);font-variant-numeric:tabular-nums}'
    +'#u-hub .h-pc-matches>p,#u-hub .h-pc-match .h-pc-why{font-size:13px;color:var(--u-muted)}#u-hub .h-pc-matches>p{margin:4px 0 10px}'
    +'#u-hub #hub-market-results .h-mt-wait button{min-height:44px;margin:4px 6px 0 0}#u-hub .h-mt-wait p{display:inline-block;margin:4px 4px 4px 0}'
    +'@media(max-width:760px){#u-hub #hub-market-results .h-pc-match{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-areas:"prop margin" "over under" "why why";gap:8px 12px;padding:12px}'
    +'#u-hub #hub-market-results .h-pc-match>.h-pc-cell:first-child{grid-area:prop}#u-hub #hub-market-results .h-pc-match>.h-pc-quote{grid-area:over}#u-hub #hub-market-results .h-pc-match>.h-pc-quote+.h-pc-quote{grid-area:under}'
    +'#u-hub #hub-market-results .h-pc-match>.h-pc-margin{grid-area:margin;text-align:right;align-self:start}#u-hub #hub-market-results .h-pc-match>.h-pc-why{grid-area:why;border-top:1px solid var(--u-line);padding-top:8px}'
    +'#u-hub .h-market-filters:has(#hub-mt-stat) .h-mt-more:not([open]){flex:1 1 125px}#u-hub .h-market-filters:has(#hub-mt-stat) .h-mt-more>summary{justify-content:space-between;width:100%;box-sizing:border-box}#u-hub #hub-market-filters :is(select,input,summary){min-height:44px}}'
    +'#u-hub .h-pc-arb .h-pc-value .h-pc-chip{white-space:normal}#u-hub .h-pc-none button{min-height:40px;margin-left:6px}'
    +'@media(max-width:639px){#u-hub .h-pc-head{display:none}#u-hub .h-pc-row{grid-template-columns:minmax(0,1fr) auto;gap:4px 10px;padding:12px}'
    +'#u-hub .h-pc-row>.h-pc-cell{grid-column:1}#u-hub .h-pc-row>.h-pc-value{grid-column:2;grid-row:1;align-self:start;text-align:right}'
    +'#u-hub .h-pc-wide{display:none}#u-hub .h-pc-narrow{display:inline}#u-hub .h-pc-fair small{display:inline;margin-left:6px}'
    +'#u-hub .h-pc-arb .h-pc-leg::before{content:attr(data-label) " · ";color:var(--u-muted);font-size:12px}#u-hub .h-pc-age{font-size:11px}}';
  function paintMarketResults(){
    const box=$('hub-market-results');if(!box)return;
    const expanded=new Map([...box.querySelectorAll('.h-compare-group[data-market]')].map(el=>[el.dataset.market,el.open]));
    box.innerHTML=marketHTML();
    for(const el of box.querySelectorAll('.h-compare-group[data-market]'))if(expanded.has(el.dataset.market))el.open=expanded.get(el.dataset.market);
    if(V3UI()&&R.me.features?.market_tools&&window.ScoutPricing){
        try{window.ScoutPricing.mount(box,{mode:mtMode(),doc:H.marketDoc,filters:H.mt,serverNow:C.serverNow,sports:SPORTS,loading:H.marketLoading,error:H.marketError,member:R.me.member,scratch:R.me.scratch});}
      catch(e){console.warn('Price tools unavailable');}
    }
    if(!['ev','arb'].includes(mtMode()))return;
    const arb=mtMode()==='arb', row=box.querySelector('[data-hub="price-draft"]');
    const ready=!!row&&!H.marketLoading&&!H.marketError;
    const jump=$('hub-mt-results');
    if(arb&&jump){
      const offers=box.querySelector('.h-pc-arbs .h-pc-arb'),
        refs=box.querySelector('.h-pc-match,.h-compare-single,.h-compare-group');
      jump.hidden=!(offers||refs);
      jump.textContent=offers?(ready?'View paired slips':'View pairs'):'Compare lines';
    }
    if(!arb&&!ready&&H.evImpossible)return;   /* qa-1210 tools-3: nothing here can ever be generated; the sheet says why */
    const control=document.createElement('section');control.className='h-mt-state';
    control.setAttribute('aria-label',arb?'Arbitrage slip generator':'Sportsbook slip generator');
    control.innerHTML=`<h3>${arb?'Arbitrage slip generator':'Sportsbook slip generator'}</h3><button data-hub="price-draft" data-id="${esc(row?.dataset.id||'')}"${ready?'':' disabled'}>${arb?'Generate best paired slips':'Generate best bet slip'}</button>${ready?`<button data-hub="price-draft-copy" data-id="${esc(row.dataset.id)}">${arb?'Copy both bets':'Copy this bet'}</button>`:''}<p>${H.marketLoading?'Checking current prices…':H.marketError?'Refresh prices to restore generation.':ready?(arb?'Creates two separate bets at matched odds. Set total stake below, or use Generate paired slips on any row.':'Creates one straight bet from the best qualifying row below. Each price is checked again before copying.'):(arb?'No qualifying pair matches these filters. Refresh prices to check again. Two fresh, compatible opposing prices are required.':'No positive-EV sportsbook price matches these filters. Current reference prices are listed below when available.')}</p>`;
    if(arb&&!ready&&!H.marketLoading&&!H.marketError&&H.marketDoc){
      control.classList.add('h-mt-wait');
      control.querySelector('p').textContent='No qualifying pair matches these filters. Both prices must be fresh and cover the total stake.';
      if(EVB)control.insertAdjacentHTML('beforeend','<button data-hub="section" data-id="ev">Explore EV slips</button>');
      const research=box.querySelector('.h-pc-matches,.h-compare-group,.h-compare-single');
      const method=box.querySelector('.h-mt-method');
      if(research)research.closest('section').after(control);
      else if(method)method.before(control);
      else box.append(control);
    }else box.prepend(control);
  }
  /* N14: bring Tools' Alerts section to the top of the screen. The Price check above it fills in after its prices load and would
     push Alerts back down, so until the member scrolls, clicks or types (or 15 s pass) each Price check paint brings it back */
  function jumpAlerts(focus){
    const box=$('hub-tools-alerts');if(!box||H.section!=='tools')return;
    box.scrollIntoView({block:'start'});
    const h=box.querySelector('h3');if(focus&&h){h.tabIndex=-1;h.focus({preventScroll:true});}
  }
  const stopJump=()=>{H.alertsJump=0;};
  for(const t of ['wheel','touchmove','keydown','pointerdown'])document.addEventListener(t,stopJump,{passive:true,capture:true});
  function paintMarkets(enter=false){
    if(!R.me.features?.market_tools||!mtSection()||!isOpen())return;
    H.marketPending=document.hidden;
    if(H.marketPending)return;
    // Retry an empty sheet on entry, never from the redraw after a failed request.
    if(enter&&!H.marketDoc&&!H.marketLoading)return actions['refresh-markets']();
    const mode=mtMode(),host=mode==='arb'?$('hub-arb-body'):mode==='ev'?$('hub-ev-priced'):null;
    /* one Price check component: it lives in the section on screen (Tools, EV or Arbitrage) and is rebuilt when that changes */
    if($('hub-market-tools')&&$('hub-market-tools').dataset.mode!==mode)$('hub-market-tools').remove();
    if(!$('hub-market-results')){
      // flag-on styles travel with the flag-on markup, so hub.css keeps its bytes
      if(!$('hub-mt-style'))document.head.insertAdjacentHTML('beforeend',`<style id="hub-mt-style">${MT_CSS}</style>`);
      if(host)host.innerHTML=`<section class="h-market-tools h-mt-own" id="hub-market-tools" data-mode="${mode}"><div class="h-section-head"><div><h2 tabindex="-1">${mode==='arb'?'Both sides at two books':'Sportsbook prices above their fair chance'}</h2><p>${mode==='arb'?'Compare Over and Under on the same line. Both books need fresh prices and matching settlement rules.':'Sportsbook EV: single bets whose price pays more than the fair chance is worth, per $100 staked, best first. Pick\'em entry EV above is per pick on the selected entry.'}</p></div><button data-hub="refresh-markets">Refresh prices</button></div><div id="hub-market-filters"></div><div id="hub-market-results" aria-live="polite"></div></section>`;
      else ($('hub-tools-alerts')||$('hub-tools-body')).insertAdjacentHTML($('hub-tools-alerts')?'beforebegin':'beforeend',`<section class="h-market-tools" id="hub-market-tools" data-mode="all"><div class="h-section-head"><div><span class="h-eyebrow">PRICE RESEARCH</span><h2 tabindex="-1">Price check</h2><p>Prices that pay more than they should, and lines where two books let you bet both sides and win either way.</p></div><button data-hub="refresh-markets">Refresh prices</button></div><p class="h-pc-lede">Each row is a single bet at one book. Green is what the price pays over its fair chance, per $100.</p><div id="hub-market-filters"></div><div id="hub-market-results" aria-live="polite"></div></section>`);
      const box=$('hub-market-filters');
      const read=e=>{const id=(e.target.id||'').replace('hub-mt-','');if(!(id in H.mt)||id==='dense'||id==='alt')return;H.mt[id]=e.target.value;if(id in MT_KEEP)mtRemember();paintMarketResults();};
      box.addEventListener('input',e=>{if(e.target.id==='hub-mt-q')read(e);});
      box.addEventListener('change',e=>{if(e.target.id!=='hub-mt-q')read(e);if(e.target.id==='hub-mt-league')paintMarkets();});
      box.addEventListener('toggle',e=>{if(e.target.classList?.contains('h-mt-more'))H.mt.moreOpen=e.target.open;},true);
      $('hub-market-results').addEventListener('input',mtStakeInput);
    }
    mtFollowTab();
    /* QOL 2026-11-07: while a refresh is out the button says so and does nothing (a second press sent a second request) */
    const rb=document.querySelector('#hub-market-tools [data-hub="refresh-markets"]');
    if(rb&&mode==='arb'&&!$('hub-mt-results'))
      rb.insertAdjacentHTML('beforebegin','<button id="hub-mt-results" data-hub="mt-results" hidden></button>');
    if(rb){rb.disabled=!!H.marketLoading;rb.textContent=H.marketLoading?'Checking prices…':'Refresh prices';}
    if(rb&&mode!=='all'){let ck=$('hub-mt-clock');if(!ck){ck=document.createElement('small');ck.id='hub-mt-clock';ck.className='h-mt-clock';rb.after(ck);}
      const t=Date.parse(H.marketDoc?.as_of);ck.textContent=Number.isFinite(t)?'Checked '+new Date(t).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})+' · updates every minute':'';}
    const box=$('hub-market-filters'),had=box.contains(document.activeElement)?document.activeElement.id:null;
    box.innerHTML=H.marketDoc?marketFilters():'';
    if(had)$(had)?.focus({preventScroll:true});
    paintMarketResults();
    if(H.alertsJump&&Date.now()-H.alertsJump<15000)jumpAlerts(false);
  }
  function installV2() {
    if(!V2)return;
    $('u-hub').classList.add('h-v2');
    document.querySelector('#hub-filter-pop .h-quick').insertAdjacentHTML('afterbegin',[['freshOnly','Current only'],['soonOnly','Starts within 1h'],['movedOnly','Line moved']].map(([f,label])=>`<button id="hub-${f}" data-hub="quick" data-id="${f}" aria-pressed="false">${label}</button>`).join(''));
    document.querySelector('#hub-studio-section .h-studio-intro').insertAdjacentHTML('beforeend',`<button data-hub="share-card">${launched('slippic')?'Share slip picture':'Download lineup image'}</button>`);
  }

  /* UI_NEXT (owner 2026-11-11: "where is EV and Arbitrage section"): both get their own screen and nav item. EV = the pick'em +EV
     board plus Price check's priced-book rows; Arbitrage = Price check's both-sides pairs. The same server rows, limits and maths:
     only where they are shown changes. A member without the feature gets no nav item (never a locked one). */
  const MT_ON=R.me.features?.market_tools===true, EV_ON=EVB||MT_ON, ARB_ON=MT_ON;   /* both designs since 2026-11-13 */
  const mtMode=()=>H.section==='arb'?'arb':H.section==='ev'?'ev':'all';
  const mtSection=()=>H.section==='tools'||(MT_ON&&(H.section==='ev'||H.section==='arb'));
  const BOOKS_ON=allowed().length>0;
  const SECTIONS=['board','studio','record','alerts','picks','tools',...(BOOKS_ON?['books']:[]),...(EV_ON?['ev']:[]),...(ARB_ON?['arb']:[])];
  const TITLES={books:'Sportsbooks',tools:'Tools',record:'Public Record',picks:'My picks',alerts:ALERT_WORD,studio:'Slips',ev:'EV',arb:'Arbitrage'};
  async function generateEV(options){
    if(H.generating)throw new Error('A batch is already being checked.');
    H.generating=true;
    try{
      await load(true,options.sports);
      const opts={...options,source:'ev',mix:'any',games:'spread',lines:'standard',side:'any',research:true};
      const batch=await C.generateBatch([],opts,null,await C.trackedProps());
      if(!batch.slips.length)throw new Error(batch.note||'Not enough eligible positive-EV legs to form this entry.');
      return batch;
    }finally{H.generating=false;}
  }
  /* owner 2026-11-20 (EV automatic): a ready slip from /auto-slips names its board rows; they become tray legs here (the board copy
     is read first), so Add / Copy / Open go through the same recheck as every other slip */
  async function autoSlip(s){
    const sports=[...new Set(s.legs.map(l=>l.sport))];
    await Promise.all(sports.map(sp=>C.loadBoard(sp)));
    const legs=s.legs.map(l=>{
      const r=R.boards[l.sport]?.recs?.get(C.offerKey(l.book,l.row_id));
      if(!r||r.inventory_only||unavailableReason(r)||C.started(r)||!r.offer[l.side]?.offered||
         r.offer.line!==l.line||(l.revision!=null&&l.revision!==r.offer.revision))return null;
      return C.makeLeg(r,l.side);
    });
    if(legs.some(x=>!x))throw new Error('A line in this slip just changed. A new slip is built within a minute.');
    return {platform:s.platform,entry_type:s.entry_type,legs};
  }
  async function addEvLeg(id,side,row){
    const [sport,book,...rid]=id.split('|');
    if(!row||row.sport!==sport||!allowed().includes(sport))return;
    const board=R.boards[sport],offer=C.offerKey(book,rid.join('|')),existing=board?.recs?.get(offer);
    const matchesPrice=r=>r&&!r.inventory_only&&r.offer.line===row.line&&
      (row.revision==null||r.offer.revision===row.revision)&&r.offer[side]?.offered;
    try{
      // The first visit may be on EV, or the member may only have loaded the first board page.
      await C.loadBoard(sport,!matchesPrice(existing)||!!unavailableReason(existing));
    }catch(err){return C.say('The board could not refresh. Try again in a moment.');}
    if(!isOpen()||H.section!=='ev')return;
    const r=R.boards[sport]?.recs?.get(offer);
    if(!matchesPrice(r)||unavailableReason(r)||C.started(r)||(row.offer_until&&!(Date.parse(row.offer_until)>mtNow())))
      return C.say('This offer changed or closed. Refresh prices for a current line.');
    if(C.onSlip(r))return revealSlip(r);
    /* cs2-personal-1231: the list was read before this pick went to 0U; its button did not say so */
    if(C.personal0u?.(r)&&!row.personal_0u)return C.say(SZ.on()?'This pick changed. Refresh prices to add it.':'This pick is now at 0U, for your own slip only. Refresh prices to add it.');
    if(C.addLeg(r,side)){refreshSlip();C.say('Added to your slip.');}
  }
  async function paintEv(){
    const box=$('hub-ev-body'),active=()=>isOpen()&&H.section==='ev'&&$('hub-ev-body')===box;
    if(!box||!EVB||!active())return;
    try{
      const ev=await import('/upgrade/ev.js');
      if(!active())return;
      ev.paint(box,{sportOrder:mineFirst,api,esc,when,SPORTS,fresh:freshState,serverNow:C.serverNow,draftInfo:C.draftInfo,generateEV,mtOn:MT_ON,checkEV:C.checkGenerated,openEV:C.openGenerated,bookLinks:!!R.me.features?.book_links,autoOn:EVB,autoSlip,useGenerated:C.useGenerated,legWithheld:C.legWithheld,addLeg:addEvLeg,added:paintAdded});}
    catch(e){if(!active())return;box.innerHTML=`<p class="h-mt-state">EV could not be loaded. Use Refresh to try again.</p>`;window.scoutBuild?.assetFailed?.();}
  }
  /* applike-1223: in the installed app (window.AppPlace, set by app-like.js) Slips stays on the tab it was left on; only a pick added since
     then opens My slip. Every other page opens My slip, as before. */
  const slipLeg=l=>[l.sport,l.book,l.row_id,l.side].join('|');
  const slipsStay=()=>!!window.AppPlace&&(H.section==='studio'||!!H.slipSeen&&T.legs.every(l=>H.slipSeen.has(slipLeg(l))));
  function section(name,navigate=true) {
    if(name==='games'){H.view='games';name='board';}
    if(!SECTIONS.includes(name))name='board';
    if(name!=='board'&&cardOpen())closeCard(false);
    if(BF&&name!=='board')R.first.hurry(allowed());
    togglePop(null);
    /* QOL 2026-11-07: leaving the board for Slips, My picks, Record or Tools and coming back (tab bar, sidebar or Back) returns to the
       same place in the list; it opened at the top. A sport tab or a game link still starts at the top (they reset it after this). */
    const from=H.section,center=$('hub-center');
    if(from==='board'&&name!=='board'&&center){H.boardScroll=center.scrollTop;H.boardScrollGames=H.lastGames;}
    if(from==='studio'&&name!=='studio')H.slipSeen=new Set(T.legs.map(slipLeg));
    H.section=name;
    if(name==='board'){
      resumeDiscovery();
      if(from!=='board'&&visibleSports().some(boardStarting))queueMicrotask(resumeBoards);
      else if(from!=='board'&&([...warmingSports.values()].some(w=>w.due)||
          [...hintFailures.values()].some(w=>!w.passive&&w.at<=Date.now())))queueMicrotask(pollBoards);
      if(from!=='board'&&H.book==='all'&&moreDue)queueMicrotask(resumeMore);
    }
    const games=name==='board'&&H.view==='games';if(name==='board')H.lastGames=games;
    if(navigate){const hash=(V2?'#/'+(games?'games':({studio:'slips'}[name]||name)):'#scout/'+(games?'games':name))+(name==='board'&&!games?'?sport='+H.sport:'');if(location.hash!==hash)history.pushState(null,'',hash);H.routeHash=location.pathname+location.hash;}
    for(const n of SECTIONS)$('hub-'+n+'-section').hidden=n!==name;
    if(center)center.dataset.section=name;
    /* bugfix-1216: every other page opens at its top. It kept the last page's scroll, so Slips opened half-way down after a scrolled board. */
    if(from!==name&&center)center.scrollTop=0;
    const here=name==='alerts'?'tools':name;
    document.querySelectorAll('#u-hub .h-sidebar nav [data-hub="section"], #u-hub .h-tabbar [data-hub="section"]').forEach(b=>b.setAttribute('aria-current',b.dataset.id===here?'page':'false'));
    /* T13: a section reached from the More sheet (EV, Arbitrage, Sportsbooks, Tools, Alerts) lights up More on the phone's tab bar */
    {const inBar=[...document.querySelectorAll('#u-hub .h-tabbar [data-hub="section"]')].some(b=>b.dataset.id===here&&getComputedStyle(b).display!=='none');$('hub-more-toggle')?.setAttribute('aria-current',inBar?'false':'page');}
    $('u-hub').classList.toggle('h-studio-mode',name==='studio');document.documentElement.classList.toggle('sc-studio',name==='studio');
    $('u-hub').classList.toggle('h-board-mode',name==='board');
    $('hub-title').textContent=TITLES[name]||'Player props';hubTitle();
    if(name==='board'){paintBoard();queueMicrotask(()=>edgeIfStale());if(from!=='board'&&H.boardScroll!=null&&center){if(!!H.boardScrollGames===games)center.scrollTop=H.boardScroll;H.boardScroll=null;}}else if(name==='studio'){paintStudio();paintBatch();genHints();C.loadMine();}else if(name==='record')showRecord();else if(name==='picks'){paintPicks();C.loadMine();}else if(name==='tools'){paintTools();paintMarkets(true);paintAlerts();}else if(name==='ev'){paintEv();paintMarkets(true);}else if(name==='arb')paintMarkets(true);else if(name==='books'){paintBookStrip();loadBookLines();
      /* audit-books-1210: PrizePicks / Underdog rows count every sport's board (the All tab's own reads, kept BOARD_KEEP) */
      Promise.allSettled(allowed().map(s=>C.loadBoard(s))).then(()=>{if(H.section==='books')paintBookStrip();});
      const rich=allowed().filter(s=>['nba','nfl'].includes(s)),panel=$('hub-book-board');
      panel.hidden=!rich.length;
      if(rich.length)gameBooks(panel,rich.includes(H.gameBookLeague)?H.gameBookLeague:rich[0],H.gameBook||'draftkings');}else paintAlerts();
  }
  /* old Sports links (site audit 2026-11-06): /sports#/board?lg=nba opened the board on All. A route's sport= wins, then the old
     lg= (nba / nfl), then, for a bare board link on /sports, NBA as the classic sports page opened; else the tab kept */
  function routeSport(m) {
    const q=new URLSearchParams(m[2]||''),lg=q.get('lg');
    return q.get('sport')||(['nba','nfl'].includes(lg)?lg:null)||(location.pathname==='/sports'&&m[1]==='board'?'nba':null)||H.sport;
  }
  function sportLinkStatus(s,checking){
    if(!launched('empty')||s==='all'||!location.hash.startsWith('#/board?'))return;
    const query=new URLSearchParams(location.hash.slice('#/board?'.length));
    if((query.get('sport')||query.get('lg'))!==s||query.has('open'))return;
    // A label is not a permission. Only a confirmed /me response can
    // register this sport. Do not report an unresolved board as empty.
    const name=Object.hasOwn(SPORTS,s)?SPORTS[s]:H.research?.sportLabel?.(s);
    if(!name)return;
    if(checking){C.say(`Checking ${name} availability. Showing all sports for now.`);return;}
    C.say(`${name} is unavailable on this board. Showing all sports.`);
    query.delete('lg');query.set('sport','all');
    history.replaceState(history.state,'','#/board?'+query);H.routeHash=location.pathname+location.hash;
  }
  function hubLayer(open) {
    $('u-hub').hidden=!open; document.documentElement.classList.toggle('hub-open',open);
    // Original content remains mounted, but keyboard/screen readers cannot enter the hidden layer.
    for(const node of document.body.children) {
      if(node.id==='u-hub'||node.classList.contains('u-dialog')||node.classList.contains('u-toast')||node.id==='u-tray-btn'||node.tagName==='SCRIPT') continue;
      if(open&&!node.inert){node.dataset.hubInert='1';node.inert=true;}
      if(!open&&node.dataset.hubInert){node.inert=false;delete node.dataset.hubInert;}
    }
  }
  window.addEventListener('pageshow',e=>{if(e.persisted){resumeExpiries();route();resumeMore();}});
  function route() {
    const query=new URLSearchParams(location.search),classic=query.get('view')==='classic'||query.has('slip')||query.has('p')||query.get('bv')==='1';
    const csBoard=/^#board(?:\/(?:all|prizepicks|underdog))?$/.test(location.hash);
    /* T22: V2-style links (/#/ev, /#/picks) open the hub whether or not V2 is on, and on "/" a hash the classic CS2 page does not
       route (its ROUTES: board, matches, moneylines, slips, results, one, slate) opens the hub board, not the classic page */
    const modern=location.hash.match(/^#\/(board|games|slips|results|record|tools|picks|alerts|books|ev|arb)(?:\?(.*))?$/);
    const strayHash=location.pathname==='/'&&!!location.hash&&!/^#(?:(?:board|matches|moneylines|slips|results|one|slate|all-sports)(?:[\/?]|$)|scout\/|\/|hub-|u-)/.test(location.hash)&&!document.getElementById(location.hash.slice(1));
    const scout=location.hash.match(/^#scout\/(board|games|studio|picks|record|alerts|tools|books|ev|arb)(?:\?(.*))?$/),slips=/^#\/?slips(?:\?|$)/.test(location.hash);
    const mainBoard=location.pathname==='/lol'&&!location.hash || location.pathname==='/sports'&&(!location.hash||location.hash.startsWith('#/board')) || location.pathname==='/'&&(!location.hash||csBoard||strayHash);
    const open=!classic&&(location.hash==='#all-sports'||!!scout||!!modern||mainBoard||slips);
    if(open&&H.routeHash!==location.pathname+location.hash){
      H.routeHash=location.pathname+location.hash;
      const wasSport=H.sport;
      H.sport=modern?routeSport(modern):scout?routeSport(scout):location.hash==='#all-sports'?'all':location.pathname==='/lol'?'lol':location.pathname==='/sports'?(/[?&](?:lg|sport)=nfl(?:&|$)/.test(location.hash)?'nfl':'nba'):'cs2';
      waitingSport=waitForSport(H.sport)?H.sport:null;
      if(!allowed().includes(H.sport)){
        /* my-sports-1223: their first sport is out of season: the next one that is on */
        const want=H.sport!=='all'&&H.sport===window.scoutOpenSport&&!waitingSport&&mySports().find(s=>allowed().includes(s));
        /* launch 2.4: a sport that is not on: the board says so once and the address names what is on screen */
        if(!want&&modern?.[1]==='board')sportLinkStatus(H.sport,!!waitingSport);
        H.sport=want||'all';
        if(want){window.scoutOpenSport=want;history.replaceState(history.state,'','#/board?sport='+want);H.routeHash=location.pathname+location.hash;}
      }
      if(!H.routed)H.mySport=window.scoutOpenSport===H.sport?H.sport:null;
      askedSport=/[?&](?:sport|lg)=/.test(location.hash)&&(H.routed||!window.scoutPlainOpen)&&!H.mySport?(waitingSport||H.sport):null;
      /* journey 2026-11-30: a shared prop link (the card's Copy link) carries the prop in the query, so it survives Whop sign-in through
         the server's ?next / Referer return: /?sport=..&player=..&stat=..&period=..&book=..&line=.. (open= stays the alerts link) */
      const deep=R.me.features?.background_alerts?new URLSearchParams((modern?modern[2]:scout?scout[2]:'')||'').get('open'):null;
      if(deep&&deep.length<=300){
        H.pendingOpen=deep;
        if(waitForSport(deep.split('|')[0]))waitingSport=deep.split('|')[0];
      }
      const sq=new URLSearchParams(location.search),share=['sport','player','stat','period','book','line'].map(k=>String(sq.get(k)||'').slice(0,120));
      if(!modern&&!scout&&location.pathname==='/'&&(SPORTS[share[0]]||waitForSport(share[0]))&&share[1]&&share[2]&&share[3]){
        if(waitForSport(share[0]))waitingSport=share[0];
        H.pendingShare={sport:share[0],player:share[1],stat:share[2],period:share[3],book:share[4],line:share[5]};
        H.sport=allowed().includes(share[0])?share[0]:'all';
      }
      if(waitingSport&&!R.me.features?.discovery_pending)discoverAgain();
      const routeBook=location.hash.split('/')[1];
      if(csBoard&&['all','prizepicks','underdog'].includes(routeBook))H.book=routeBook;
      const tab=new URLSearchParams((modern?modern[2]:scout?scout[2]:location.hash.split('?')[1])||'').get('tab');
      if(['slip','build','tracked'].includes(tab))H.studioTab=tab;
      /* QOL 2026-11-07: Back from Slips / My picks to the same sport keeps the market, game and page the member left (they were reset,
         so Back lost the place). A different sport starts clean as before; By game always lists every game. */
      if(H.routed&&H.sport!==wasSport){askDrop();H.research?.sport();}
      if(H.sport!==wasSport||!H.routed){H.stat='all';H.league='all';H.game='all';H.page=0;}
      else if((modern||scout)?.[1]==='games')H.game='all';
      H.routed=true;
    }
    hubLayer(open);
    if(!open){window.scoutClassicMount?.();return;}   /* the classic CS2 page is built only when it is shown (audit 2026-11-05) */
    const asked=modern?({slips:'studio',results:'record'}[modern[1]]||modern[1]):scout?scout[1]:slips?'studio':'board', target=!RECORD&&asked==='record'?'picks':asked;
    if(target==='board')H.view='list';
    H.research?.route(target);
    if(target==='board'){
      if(BF&&!H.lastLoad)firstMount();else firstOpen();
    }
    section(target,false);syncFields();if(!FAST)paintBoard();refreshSlip();load(false,visibleSports(),false,true);   /* speed-1222: section() has just painted the board */
    if(H.pendingShare)shareSoon(H.pendingShare);
  }
  /* the Filters and Views pop-overs and the phone's More sheet: one open at a time; a click outside or Escape closes it */
  const POPS={filter:['hub-filters-toggle','hub-filter-pop'],views:['hub-views-toggle','hub-views-pop'],more:['hub-more-toggle','hub-more']};
  function togglePop(which) {
    for(const [w,[btn,pop]] of Object.entries(POPS)){const open=w===which&&$(pop).hidden;$(pop).hidden=!open;$(btn).setAttribute('aria-expanded',String(open));if(open)fitPop($(pop));}
  }
  /* N10 (site audit 2026-11-06): a pop-over anchored to a button that wrapped to the toolbar's left edge opened partly off screen
     ("ed views"). After opening, it is moved sideways just enough to sit 8px inside the window on both sides. */
  /* UI 2026-11-09 (owner: "why is filters getting blocked by picks tab on pc"): on desktop the pop-over lives inside the scrolling
     board column, so the part past that column's right edge was cut off under the Slip column (Side and Done unreachable at every
     desktop width). The room is now the board column's visible box, less an open player card, inside the window; the pop-over
     moves left (and narrows / scrolls only if the room is smaller than it) so every control stays on screen and clickable. */
  function fitPop(pop) {
    pop.style.transform='';pop.style.maxWidth='';pop.style.maxHeight='';pop.style.overflowY='';
    const pad=8,vw=document.documentElement.clientWidth,vh=document.documentElement.clientHeight,c=$('hub-center'),cr=c.getBoundingClientRect();
    let lo=Math.max(0,cr.left+c.clientLeft)+pad,hi=Math.min(vw,cr.left+c.clientLeft+c.clientWidth)-pad;
    const card=$('hub-card');
    if(!card.hidden&&getComputedStyle(pop).position!=='fixed'){const k=card.getBoundingClientRect();if(k.width&&k.left>lo+200)hi=Math.min(hi,k.left-pad);}
    if(hi-lo<120){lo=pad;hi=vw-pad;}
    if(pop.offsetWidth>hi-lo)pop.style.maxWidth=Math.floor(hi-lo)+'px';
    const r=pop.getBoundingClientRect();
    const dx=r.left<lo?lo-r.left:r.right>hi?Math.max(lo-r.left,hi-r.right):0;
    if(dx)pop.style.transform=`translateX(${Math.round(dx)}px)`;
    const room=Math.floor(vh-pad-r.top);
    if(r.bottom>vh-pad&&room>=160){pop.style.maxHeight=room+'px';pop.style.overflowY='auto';}
  }
  const openPop = () => Object.entries(POPS).find(([,[,pop]])=>!$(pop).hidden)?.[0]||null;
  window.addEventListener('resize',()=>{const w=openPop();if(w)fitPop($(POPS[w][1]));});
  const rec = id => {
    if(!FAST)return H.records.find(r=>key(r)===id)||H.extraRecs.find(r=>key(r)===id)||H.cardRecs?.get(id);
    if(typeof id!=='string')return undefined;
    /* speed-1217: the row by its own id (sport|platform|offer id), not a key built for every line on the board; the same first match */
    const is=r=>id.endsWith('|'+r.offer.offer_id)&&key(r)===id;
    return H.records.find(is)||H.extraRecs.find(is)||H.shown?.find(is)||H.cardRecs?.get(id);};
  /* bl-1222: a line tapped in the card's Lines block. A line only an extra book lists is read once and kept while this card is open. */
  // Only hydrate a comparison from the exact, still-open offer. One request
  // supplies both the selected number and the game log for that number.
  async function comparedLine(id,button) {
    const current=H.detail, parent=H.detailDoc?.record, box=$('hub-detail'), side=button.dataset.ladderOpen;
    const proof=window.scoutCardUI?.lines, data=button.dataset, prop=data.propStat!=null;
    const group=button.closest(prop?'[data-prop-owner]':'[data-ladder-id]')?.dataset, tick=()=>window.scoutNow?.()??Date.now();
    const owner=prop?group?.propOwner:group?.ladderId, expiry=Number(prop?group?.propUntil:group?.ladderUntil);
    const available=r=>proof?.end(r,tick())>0&&!C.started(r)&&!unavailableReason(r);
    if(!available(parent)||key(parent)!==current||current!==owner||!box.contains(button)||!(tick()<expiry)||
       !['over','under'].includes(side)||!id||id===current)return;
    const [sport,book,...rid]=id.split('|');
    if(sport!==parent.sport||book!==(prop?'prizepicks':parent.offer.platform)||!rid.length)return;
    const target=rec(id), matches=r=>available(r)&&key(r)===id&&
      (proof.samePlayer(parent,r)||(prop&&proof.pairedCard?.(parent,r,tick())))&&
      r.offer.line===Number(data.cut)&&r.offer[side]?.offered===true&&r.market.line_type===data.lineType&&
      (prop?r.market.stat===data.propStat&&r.market.period===data.propPeriod&&String(r.offer.revision)===data.quoteRev:
        propKeyOf(parent)===propKeyOf(r));
    if((prop||target)&&!matches(target))return;
    const seq=H.detailSeq, request={id,seq}, changed='This line changed. Refresh the board for the latest data.';
    pendingLine=request;button.setAttribute('aria-busy','true');
    let doc;
    try{doc=await api('line?sport='+encodeURIComponent(sport)+'&book='+encodeURIComponent(book)+'&id='+encodeURIComponent(rid.join('|')));}
    catch(e){if(pendingLine===request&&seq===H.detailSeq)C.say(researchMessage(researchIssue(e)));}
    finally{button.removeAttribute('aria-busy');}
    if(pendingLine!==request)return;
    clearPendingLine();
    if(!doc||seq!==H.detailSeq||H.detail!==current||!cardOpen()||!box.contains(button))return;
    const r=doc.record, before=rec(id);
    if(!(tick()<expiry)||!available(parent)||!available(rec(current))||!proof.sameQuote(parent,rec(current))||
       (prop&&target&&!proof.samePlayer(parent,target)&&!proof.pairedCard?.(rec(current),before,tick()))||
       !matches(r)||(target&&(!before||!proof.sameQuote(target,r)))||
       (before&&(!matches(before)||detailRev(before)!==detailRev(r))))return C.say(changed);
    const railSelector=prop?'.v3p-more-lines__rows':'.v3p-ladder__rows';
    const y=button.getBoundingClientRect().top, scroll=button.closest(railSelector).scrollTop, focus=document.activeElement===button;
    if(!before)(H.cardRecs||(H.cardRecs=new Map())).set(id,r);
    const accepted=++H.detailSeq;
    clearTimeout(H.going?.slow);H.going=null;H.cardWait=false;
    if(prop&&propKeyOf(parent)!==propKeyOf(r)){H.expanded=H.lastCard=id;H.dotaAll=false;hubTitle();}
    H.histSide=side;H.detail=id;H.detailDoc=doc;H.detailRev=detailRev(r);H.detailIssue=null;H.detailState='ready';H.detailReload=null;
    H.awaitingHistory=waitingHistory(r);
    markOpen();
    paintDetail();
    requestAnimationFrame(()=>{
      if(H.detailSeq!==accepted||H.detail!==id||!cardOpen())return;
      const row=box.querySelector((prop?'.v3p-more-lines':'.v3p-ladder')+' [aria-current="true"]');
      if(!row)return;
      row.closest('details').open=true;
      const rail=row.closest(railSelector);rail.scrollTop=scroll;
      box.scrollTop+=row.getBoundingClientRect().top-y;
      if(focus){row.tabIndex=-1;row.focus({preventScroll:true});}
    });
  }
  async function cardLine(id,button) {
    if(button?.dataset?.ladderOpen)return comparedLine(id,button);
    const parent=rec(H.expanded);if(!parent||!id||id===H.detail)return;
    if(!rec(id)){
      const [sport,book,...rid]=id.split('|'), was=H.expanded;button?.setAttribute('aria-busy','true');
      let r=null;try{r=(await api('line?sport='+encodeURIComponent(sport)+'&book='+encodeURIComponent(book)+'&id='+encodeURIComponent(rid.join('|'))))?.record;}catch(e){}
      button?.removeAttribute('aria-busy');
      if(H.expanded!==was||!cardOpen())return;
      if(!r||key(r)!==id||propKeyOf(r)!==propKeyOf(parent))return C.say('This line changed. Refresh the board for the latest data.');
      (H.cardRecs||(H.cardRecs=new Map())).set(id,r);
    }
    return switchProp(id)||selectDetail(id);
  }
  const actions={
    'card-line':cardLine,
    'include-alts'(){
      if(H.research?.toggleAlternates)H.research.toggleAlternates();
      else classicAltScope=classicAltScope===altScope()?'':altScope();
      H.page=0;paintBoard();
    },
    'share-card'(){C.shareSlip();},
    quick(id){if(!V2||!['freshOnly','soonOnly','movedOnly'].includes(id))return;H[id]=!H[id];H.page=0;paintBoard();},
    // By game keeps the board's filters: the games listed are the ones those filters show
    'game-board'(id){H.research?.home();H.game=id;H.view='list';H.page=0;section('board');$('hub-center').scrollTop=0;},
    /* qol-1223: "Add 1 more pick" on an entry: the board on that app, and on that sport when the entry has one */
    'slip-more'(id){const [app,sport]=id.split('|');H.research?.home();
      /* a search, a typed request or one game would list the pick that is already on the slip */
      askDrop();A.offer=H.asking=H.q='';$('hub-q').value='';H.game='all';paintAsk();if(sport&&allowed().includes(sport)&&H.sport!==sport)Object.assign(H,{sport,stat:'all',league:'all',game:'all'});
      if(boardBook(app))H.book=app;H.view='list';H.page=0;section('board');scrollTop();load(false);},
    /* qol-1223: a pick on the slip opens its card; closing the card goes back to the slip where the member was */
    async 'slip-card'(id){
      const top=$('hub-center')?.scrollTop||0, sp=id.split('|')[0], here=H.section, tab=H.studioTab;
      if(!rec(id)){try{await C.loadBoard(sp);}catch(e){/* said below */}collectBoards();if(H.section!==here)return;}
      const r=rec(id), name=T.legs.find(l=>[l.sport,l.book,l.row_id].join('|')===id)?.player;
      if(!r||unavailableReason(r)||C.started(r))return C.say('This line has left the board.',name?()=>{H.research?.home();Object.assign(H,{sport:allowed().includes(sp)?sp:'all',book:'all',stat:'all',league:'all',game:'all',side:'all',minGrade:'all',onlyDiff:false,watched:false,freshOnly:false,soonOnly:false,movedOnly:false,q:name.slice(0,100),view:'list',page:0});section('board');scrollTop();load(false);}:undefined,'Current lines');
      if(here==='studio'){H.view='list';section('board');}
      openCard(id);
      if(here==='studio')H.slipBack={top,tab};
    },
    'price-draft':id=>priceDraft(id), 'copy-price-draft':()=>priceDraft(priceDraftRequest,true), 'price-draft-copy':id=>priceDraft(id,true),
    'gen-fix'(id,el){if(U9A()||BM())return genFix(id,el);},
    'build-mode':buildMode, 'build-window':buildWindow, 'build-game':buildGame, 'build-around':buildAround,
    quick9(id){if(!U9B())return;if(id==='grade')H.minGrade=H.minGrade==='A-'?'all':'A-';else if(['soonOnly','movedOnly','watched'].includes(id))H[id]=!H[id];else return;H.page=0;paintBoard();document.querySelector(`#hub-quick9 [data-id="${CSS.escape(id)}"]`)?.focus({preventScroll:true});},
    generate, 'use-generated':useGenerated, 'open-generated':openGeneratedSlip, 'fresh-batch':freshBatch, 'open-line':()=>C.openLine(rec(H.detail),H.histSide), 'save-batch':saveBatch,
    'player-market'(id){if(rec(id))switchProp(id)||openCard(id,H.cardTab);},
    /* QOL 2026-11-07: Done inside the pop-over hands focus back to the Filters button (it stayed on the hidden Done button) */
    filters(id,el){togglePop('filter');if(el?.closest('.h-pop'))$('hub-filters-toggle').focus({preventScroll:true});}, 'views-menu'(){togglePop('views');}, more(){togglePop('more');},
    book(id){
      if(!boardBook(id)||!bookHasLines(id))return;
      // A platform-specific market can disappear when changing apps. Keep a shared market
      // even if a separate search, team or grade filter currently hides every matching row.
      if(id!==H.book&&H.stat!=='all'&&['prizepicks','underdog'].includes(id)){
        const sport=H.stat.split('|')[0], b=R.boards[sport];
        if(b?.at&&!b.busy&&!b.first&&!b.error&&!b.refreshFailed&&b.feeds?.[id]?.state==='ok'){
          const offers=Array.from(b.recs.values()).filter(r=>r.offer.platform===id&&!C.started(r)&&!unavailableReason(r));
          if(offers.length&&!offers.some(r=>statKey(r)===H.stat)){H.stat='all';C.say('Showing all markets. '+appName(id)+' doesn’t list that market.');}
        }
      }
      if(id!==H.book&&H.research?.snapshot?.()?.alts==='include')H.research.toggleAlternates();
      deferredBook=null;H.book=id;H.page=0;paintBoard();if(isExtra(id)){loadExtra();if(H.bookScope)loadBookLines();}else loadMore();
    },
    'extra-more'(){loadExtraMore();},
    /* qa-1210 tools-2: a sportsbook on the Sportsbooks page opens the board on that book (All sports unless it lists one sport only) */
    'book-open'(id){const b=sportsbookCounts().find(x=>x.id===id);if(!b)return;
      const sp=b.by.map(([s])=>s),sport=sp.length===1?sp[0]:(H.sport!=='all'&&sp.includes(H.sport)?H.sport:'all');
      if(sport!==H.sport){askDrop();H.research?.sport();H.sport=sport;H.stat='all';H.league='all';H.game='all';}
      H.book=id;H.page=0;H.view='list';H.extraState=null;H.extraRecs=[];section('board');scrollTop();load(false);loadExtra();},
    'mt-jump'(){$('hub-market-tools')?.scrollIntoView({block:'start'});$('hub-market-tools')?.querySelector('h2')?.focus?.({preventScroll:true});},
    'mt-results'(){
      const target=$('hub-market-results')?.querySelector('.h-pc-section');
      if(!target)return;
      target.scrollIntoView({block:'start'});
      const head=target.querySelector('h3');if(head){head.tabIndex=-1;head.focus({preventScroll:true});}
    },
    'clear-filters'(){classicAltScope='';askDrop();H.research?.clear();Object.assign(H,{...(QOL()?{}:{book:'all'}),q:'',stat:'all',league:'all',side:'all',minGrade:'all',onlyDiff:false,watched:false,freshOnly:false,soonOnly:false,movedOnly:false,game:'all',page:0});paintBoard();},
    'filter-remove'(id){if(id==='ask'){askSortBack();H.ask=null;H.page=0;paintBoard();$('hub-filters-toggle').focus({preventScroll:true});return;}const defaults={q:'',book:'all',stat:'all',league:'all',side:'all',minGrade:'all',onlyDiff:false,watched:false,freshOnly:false,soonOnly:false,movedOnly:false};if(!Object.hasOwn(defaults,id))return;H[id]=defaults[id];H.page=0;paintBoard();$('hub-filters-toggle').focus({preventScroll:true});},
    'focus-board'(){const on=$('u-hub').classList.toggle('h-focus-board');$('hub-focus').setAttribute('aria-pressed',String(on));$('hub-focus').textContent=on?'Show slip':'Hide slip';fitBar();},
    view(id){H.research?.home();H.view=id==='games'?'games':'list';H.page=0;section('board');},
    /* N14 (site audit 2026-11-06): opens Tools scrolled to its Alerts section (it opened at the top of Tools) */
    'manage-alerts'(){togglePop(null);section('tools');H.alertsJump=Date.now();jumpAlerts(true);},
    section(id){if(id==='board')H.view='list';if(id==='studio'&&!slipsStay())H.studioTab='slip';section(id);},
    'studio-open'(id){H.studioTab=['slip','build','tracked'].includes(id)?id:'slip';section('studio');},
    'studio-tab'(id){if(!['slip','build','tracked'].includes(id))return;H.studioTab=id;paintStudio();if(id==='build'){paintBatch();genHints();}if(id==='tracked')C.loadMine();sectionFocus('studio-tab',id);},
    'genie-board'(){askBoard(H.asking||A.offer);},
    'genie-option'(i){
      const x=A.options?.[Number(i)];if(!x)return;
      if(x.id)return askOnCard(x);
      $('hub-q').value=H.asking=x.query;A.offer=A.said='';askBoard(x.query);
    },
    'genie-try'(text){$('hub-q').value=text;H.asking=text;A.offer='';A.said='';askBoard(text);},
    'genie-undo':askUndo,
    'genie-build'(){const b=A.build;if(!b)return;H.q=H.asking=A.offer=A.said='';A.build=null;$('hub-q').value='';H.studioTab='build';section('studio');genieBuild(b.command,b.found).then(x=>{if(!x.ok)$('hub-generation-status').textContent=x.said;});},
    sport(id){askDrop();H.mySport=null;askedSport=id;H.research?.sport();waitingSport=H.pendingOpen=H.pendingShare=null;H.sport=id;H.stat='all';H.league='all';H.game='all';H.page=0;if(visibleSports().some(s=>!R.boards[s].at&&!R.boards[s].error))H.loading=true;   /* before the first paint, or the bar counts this sport as empty */
    firstOpen();H.view==='games'?section('games'):section('board');scrollTop();load(false,visibleSports(),true);},
    'sort-col'(id){if(!SORT_KEYS.includes(id))return;setSort(id,H.sortBy===id&&H.sort===id?(H.sortDir==='asc'?'desc':'asc'):sortDirOf(id));document.querySelector(`#hub-table [data-hub="sort-col"][data-id="${CSS.escape(id)}"]`)?.focus({preventScroll:true});},
    'sort-dir'(){setSort(H.sort,H.sortDir==='asc'?'desc':'asc');},
    'qol-keep-search'(){const q=H.q;actions['clear-filters']();H.q=q;paintBoard();},
    'game-clear'(){H.game='all';H.page=0;paintBoard();$('hub-filters-toggle')?.focus({preventScroll:true});},
    game(id){H.game=H.game===id?'all':id;H.page=0;paintBoard();document.querySelector(`#hub-rows [data-hub="game"][data-id="${CSS.escape(id)}"]`)?.focus({preventScroll:true});},
    page(id){const keys=launched('more')&&document.activeElement?.matches('#hub-pagination button:focus-visible');H.page+=Number(id);paintBoard();if(launched('more')){scrollTop();if(keys)$('hub-rows').querySelector('.h-player')?.focus({preventScroll:true});}else $('hub-table').scrollIntoView({block:'start'});},   /* launch 2.1a: the next page opens like the first, its head in view */
    'player-props'(id){const open=rec(H.expanded);if(openPlayers.has(id)){openPlayers.delete(id);if(cardOpen()&&open&&boardPlayerKey(open)===id)closeCard(false);}else openPlayers.add(id);paintBoard();},
    expand(id){if(cardOpen()&&H.expanded===id)closeCard();else openCard(id,'overview');},
    'ask-card'(id){openCard(id,'ask');setTimeout(()=>{if(!matchMedia('(pointer: coarse)').matches)$('hub-ask-q')?.focus({preventScroll:true});},80);},
    ladder(id){if(openLadders.has(id))openLadders.delete(id);else openLadders.add(id);paintBoard();},
    'group-by'(id){H.groupBy=id==='player'?'player':'prop';H.page=0;try{localStorage.setItem('scout-board-group',H.groupBy);}catch(e){/* storage blocked */}paintBoard();},
    theme(){const root=document.documentElement,t=root.dataset.theme==='light'?'dark':'light';root.dataset.theme=t;try{localStorage.setItem('scout-theme',t);}catch(e){/* storage blocked */}
      document.querySelectorAll('#u-hub [data-hub="theme"]').forEach(b=>{b.textContent=t==='light'?'Dark theme':'Light theme';b.setAttribute('aria-pressed',String(t==='light'));});if(cardOpen()&&H.cardTab==='overview')drawChart();},
    'card-close'(){closeCard();},
    'card-tab'(id){if(!CARD_TABS.some(t=>t[0]===id))return;if(id!=='lines')clearPendingLine();H.cardTab=id;paintDetail();$('hub-card-body').scrollTop=0;$('hub-tab-'+id)?.focus({preventScroll:true});},
    'genie-ask'(q){genieAsk(q);},
    'genie-clear'(){clearChat(G.key);paintBody();$('hub-ask-q')?.focus({preventScroll:true});},
    'genie-ok'(yes){if(performance.now()-G.perm?.at<700){G.perm.at=performance.now();return;}genieAllow(yes==='1');},   /* the finger that pressed Ask, not an answer; Escape does not come this way */
    'genie-again'(){if(G.unsaved&&!G.busy)genieSwitch(G.unsaved.yes);},
    'genie-ai'(){G.guide=true;if(R.me.features?.genie_ai==='yes')return void genieSwitch(false);if(G.busy)return;const at=$('hub-ask-ai')?.getBoundingClientRect();G.perm={q:null};paintBody();permShow(at);},
    'detail-line':chooseCardLine,'detail-retry'(){selectDetail(H.detail);},
    'history-side'(id){
      const side=id==='under'?'under':'over';
      if(SWITCH()&&H.histSide===side)return;
      H.histSide=side;paintDetail();
    },
    'history-window'(id){H.histN=Number(id);paintDetail();},'dota-games'(){H.dotaAll=!H.dotaAll;paintBody();},
    'detail-add-other'(){const r=rec(H.detail);if(!r||r.extra||C.oneSided(r)||!r.scout.side||notOffered(r))return;const o=r.scout.side==='over'?'under':'over';
      if(C.onSlip(r))return revealSlip(r);if(H.detailState!=='ready'||unavailableReason(r)||C.started(r)||!r.offer[o]?.offered||r.offer[r.scout.side]?.offered)return;C.addLeg(r,o,true);refreshSlip();},
    'add-alt'(id){const r=rec(id),a=offeredAlt(r);if(!a)return;if(C.onSlip(a))return revealSlip(a);C.addLeg(a,nfSide(r),true);refreshSlip();paintBoard();if(cardOpen())paintDetail();},
    'detail-add'(){const r=rec(H.detail);if(!r||r.extra||r.cs2_research_only)return;if(C.oneSided(r)||offFact(r))return;if(C.onSlip(r))return revealSlip(r);if(H.detailState!=='ready'||unavailableReason(r)||C.started(r)||!r.offer[H.histSide].offered)return;C.addLeg(r,H.histSide,true);refreshSlip();},
    // alert notices open the same card as the board
    research(id){const r=rec(id);if(!r)return C.say('This offer is no longer on the board. Refresh to see current lines.');if(H.section!=='board')section('board');openCard(id);},
    books(id){openCard(id,'lines');},
    add(id){const r=rec(id);if(!r)return H.research?.exchange?.quoteSheet?.(id);if(r.extra)return openCard(id,'overview');if(infoOnly(r)||notOffered(r))return openCard(id,'overview');if(C.oneSided(r))return openCard(id,'overview');if(unavailableReason(r)||C.started(r))return C.say('This offer needs a fresh source check. Refresh the board.');if(C.onSlip(r))return revealSlip(r);if(!r.scout.side||!r.offer[r.scout.side]?.offered)return openCard(id,'overview');C.addLeg(r,r.scout.side,true);refreshSlip();if(C.onSlip(r))window.scoutCardUI?.confirmAction?.('add',id);},
    /* journey 2026-11-30: a link to this prop (player, market, period, book, line) that any member can open, through sign-in too */
    'copy-link'(id,btn){const r=rec(id);if(!r)return;
      const url=location.origin+'/?'+new URLSearchParams({sport:r.sport,player:r.player.key,stat:r.market.stat,period:r.market.period,book:r.offer.platform,line:String(r.offer.line)}).toString();
      const manual=()=>{let f=$('hub-share-field');const head=btn?.closest('.h-card-head');if(!head)return;
        if(!f){f=document.createElement('input');f.id='hub-share-field';f.className='h-share-field';f.readOnly=true;f.setAttribute('aria-label','Link to this prop');head.after(f);}
        f.value=url;f.focus();f.select();C.say('Select the link to copy it.');};
      const copy=()=>{try{const w=navigator.clipboard?.writeText(url);if(!w)return manual();w.then(()=>C.say('Link copied. It opens this prop for any member, after sign-in too.'),manual);}catch(e){manual();}};
      if(!phoneSheet())return copy();
      /* launch 2.8: the phone's own sheet. Closed by the member: nothing went wrong. Any other refusal: the link is copied as before */
      const side=pickOn(r)&&['over','under'].includes(r.scout.side)?sideWord(r.scout.side)+' ':'', per=/^full (?:game|match)$/i.test(r.market.period_label||'')?'':' '+(r.market.period_label||'');
      const title=`${r.player.name}, ${side}${r.offer.line} ${r.market.stat_label}${per}`.trim();
      /* a second tap while the sheet is coming up is refused by the phone (InvalidStateError): the sheet is there, nothing to copy */
      const again=Date.now()-(H.sharedAt||0)<3000;H.sharedAt=Date.now();
      try{navigator.share({title,url}).catch(e=>{if(e?.name!=='AbortError'&&!(again&&e?.name==='InvalidStateError'))copy();});}catch(e){copy();}},
    watch(id){const r=rec(id)||H.research?.exchange?.localQuote?.(id);if(!r)return;const had=starsFor(r);H.watch=had.length?H.watch.filter(x=>!had.includes(x)):[...H.watch,...starKeys(r,starRecs(r.sport))].slice(-100);savePreferences();paintBoard();if(cardOpen())paintDetail();if(!had.length&&starred(r))window.scoutCardUI?.confirmAction?.('watch',id,cardOpen());},
    diff(){H.onlyDiff=!H.onlyDiff;H.page=0;paintBoard();}, watched(){H.watched=!H.watched;H.page=0;paintBoard();},
    refresh(){H.bookLinesAt=0;discoverSports(true);if(launched('failed')&&unread().length)H.askedAgain=true;load(true);},   /* H4: refreshing keeps the open card (it closed it); load() reloads its research if its line moved */ tray(){H.studioTab='slip';section('studio');},receipts(){section('picks');},close(){const u=new URL(location.href);u.searchParams.set('view','classic');u.hash=PAGE_BACK;hubLayer(false);try{location.assign(u.href);}catch(e){hubLayer(true);throw e;}},
    'save-view'(){togglePop(null);openSave('view');}, 'save-alert'(){togglePop(null);openSave('alert');}, 'save-retry':savePreferences,
    'pick-older'(){C.loadOlderMine?.().then(paintPicks);},
    'pick-clear'(){H.pickSport='all';H.pickStatus='all';$('hub-pick-sport').value='all';$('hub-pick-status').value='all';paintPicks();},
    'grade-review'(id,el){showGradeReview(id,el?.dataset.before);},
    skip(){$('hub-title').focus();},
    'market-density'(){H.mt.dense=!H.mt.dense;try{localStorage.setItem('scout-market-density',H.mt.dense?'compact':'comfortable');}catch(e){}$('hub-mt-dense')?.setAttribute('aria-pressed',String(H.mt.dense));paintMarketResults();},
    async 'refresh-markets'(){
      if(H.marketLoading)return;
      const refocus=document.activeElement?.dataset?.hub==='refresh-markets'?document.activeElement:null;
      H.marketLoading=true;H.marketError=null;paintMarkets();
      try{H.marketDoc=await api('market-tools');}catch(e){H.marketError='Prices could not be loaded.';}
      finally{H.marketLoading=false;paintMarkets();if(refocus?.isConnected&&!document.hidden&&!refocus.closest('[hidden]'))refocus.focus({preventScroll:true});}
    },
    /* QOL 2026-11-07: "No prices match these filters" clears them in one press (Sport keeps following the board's sport tab) */
    'market-alt'(){H.mt.alt=!H.mt.alt;$('hub-mt-alt')?.setAttribute('aria-pressed',String(H.mt.alt));paintMarkets();},
    'mt-clear'(){Object.assign(H.mt,{q:'',book:'all',stat:'all',side:'all',minEv:'0',fresh:'all',alt:false});mtRemember();paintMarkets();$('hub-mt-q')?.focus({preventScroll:true});},
    /* QOL 2026-11-07: the empty alerts list's button opens the board with the Views menu open on "Alert me on these filters" */
    'line-target':openTarget,
    'alerts-new'(){if(cardOpen())closeCard(false);H.view='list';section('board');togglePop('views');$('hub-views-pop').querySelector('[data-hub="save-alert"]')?.focus({preventScroll:true});},
    async 'toggle-delivery'(){
      H.deliveryBusy=true;H.deliveryError=null;paintAlerts();
      try{H.delivery=await api('alert-delivery',{enabled:!H.delivery?.enabled});}
      catch(e){H.deliveryError=e.message||'Could not update delivery. Try again.';}
      finally{H.deliveryBusy=false;paintAlerts();}
    },
    'delete-alert'(i){const a=H.alerts.splice(Number(i),1)[0];if(a)H.seen.delete(a.id);H.notices=H.notices.filter(n=>n.rule!==a?.id);savePreferences();paintAlerts();if(a)C.say(`Removed ${a.name}.`);},
    'record-retry':showRecord,
    'report-open'(){const r=rec(H.detail);if(!reportEnabled||!r)return;H.reportFor=r;$('hub-report-what').textContent=`${r.player.name} · ${r.market.stat_label} ${r.offer.line} · ${r.offer.platform_label}`;$('hub-report-reason').value='line';$('hub-report-note').value='';$('hub-report-dialog').returnValue='';$('hub-report-dialog').showModal();$('hub-report-reason').focus();},
  };
  function setSort(k,dir) {
    if(H.ask)H.ask.sorted=false;                                 /* genieall: from here it is the member's own order */
    H.research?.resetOrder();
    if(!preferencesReady)earlyFields.add('sort');
    H.sort=k;H.sortDir=dir==='asc'?'asc':'desc';H.sortChosen=true;H.page=0;
    try{localStorage.setItem(SORT_LS(),JSON.stringify({key:H.sort,dir:H.sortDir}));}catch(e){/* the account copy still saves */}
    paintBoard();saveSortSoon();
  }
  let sortTimer=null;
  const saveSortSoon=()=>{clearTimeout(sortTimer);sortTimer=setTimeout(savePreferences,1200);};
  /* a new sport tab starts at the top of the board, toolbar and first game in view */
  function scrollTop(){const c=$('hub-center');if(c)c.scrollTop=0;if(document.scrollingElement)document.scrollingElement.scrollTop=0;}
  const sectionFocus=(action,id)=>document.querySelector(`#u-hub [data-hub="${action}"][data-id="${CSS.escape(id)}"]`)?.focus({preventScroll:true});
  const PAGE_BACK=location.pathname==='/sports'?'#/board':location.pathname==='/lol'?'':'#board';
  function targetTrigger(r) {
    if(!standardTarget(r)||!alertCurrent(r)||C.gaBlocked?.(r)||!H.records.some(x=>key(x)===key(r)))return '';
    return `<button type="button" class="h-target-open" data-hub="line-target" data-id="${esc(key(r))}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9a6 6 0 0 1 12 0c0 6 2 6 2 8H4c0-2 2-2 2-8M10 20a2.5 2.5 0 0 0 4 0"/></svg>Set a line alert</button>`;
  }
  const targetId=f=>JSON.stringify([f.sport,f.game,f.book,f.stat,f.lineTarget?.player,f.lineTarget?.period,f.side,f.lineTarget?.limit]);
  function targetFilters(r) {
    // Keep the complete filter shape on the first save. Background baselines hash the rule across reloads.
    return {q:'',sort:'start',sortDir:sortDirOf('start'),league:'all',watched:false,onlyDiff:false,movedOnly:false,freshOnly:false,soonOnly:false,
      sport:r.sport,book:r.offer.platform,game:gameKey(r),stat:statKey(r),side:$('hub-target-side').value,
      minGrade:'all',lineTarget:{v:1,player:r.player.key,period:r.market.period,limit:$('hub-target-limit').valueAsNumber,
      label:[r.player.name,r.market.stat_label,r.market.period_label,r.event.label].filter(Boolean).join(' · ').slice(0,200)}};
  }
  function targetPreview() {
    const note=$('hub-alert-preview'), draft=H.targetDraft;
    if(!draft)return;
    const r=H.records.find(x=>key(x)===draft.id && x.offer.revision===draft.rev);
    $('hub-target-label').textContent=$('hub-target-side').value==='over'?'Line at or below':'Line at or above';
    let why='', f;
    if(!r||!standardTarget(r)||!alertCurrent(r)||C.gaBlocked?.(r))why='This quote changed. Reopen the latest line.';
    else {
      f=targetFilters(r);
      if(!num(f.lineTarget.limit))why='Enter a target line.';
      else if(r.offer[f.side]?.offered!==true)why='That side is unavailable.';
      else if(H.alerts.some(a=>a.filters.lineTarget&&targetId(a.filters)===targetId(f)))why='You already have this alert.';
      else if(H.alerts.length>=12)why='You have 12 alerts. Remove one under Alerts to add another.';
    }
    const name=$('hub-save-name');
    if(f&&num(f.lineTarget.limit)&&name.value===draft.name){
      const suffix=' · '+sideWord(f.side)+(f.side==='over'?' ≤ ':' ≥ ')+f.lineTarget.limit;
      draft.name=(r.player.name+' '+r.market.stat_label).slice(0,Math.max(0,48-suffix.length)).trim()+suffix;
      name.value=draft.name;
    }
    $('hub-save-confirm').disabled=!!why;
    note.textContent=why||`Grader must favor ${targetCondition(f)}. ${alertEligible(r,f)?'Already matches. Only new quotes count.':'Waiting for a matching quote.'}`;
    note.dataset.state=why?'warning':'ready';
    return why?null:f;
  }
  function openTarget(id,button) {
    const r=H.records.find(x=>key(x)===id);
    if(!r||!standardTarget(r)||!alertCurrent(r)||C.gaBlocked?.(r))return C.say('This line changed. Reopen the latest quote.');
    const o=r.offer, m=r.market, side=$('hub-target-side');
    const move=num(o.moved_from)&&o.moved_from!==o.line?' · '+(o.line>o.moved_from?'Up':'Down')+' from '+o.moved_from:'';
    $('hub-target-player').textContent=r.player.name;
    $('hub-target-market').textContent=[m.stat_label,m.period_label,r.event.label].filter(Boolean).join(' · ');
    $('hub-target-now').textContent=`${o.platform_label} · Current line ${o.line}${move}`;
    for(const opt of side.options)opt.disabled=o[opt.value]?.offered!==true;
    side.value=r.scout.side;
    $('hub-target-limit').value=String(o.line);
    openSave('alert',{id,rev:o.revision,button,name:(r.player.name+' · '+m.stat_label).slice(0,48)});
  }
  function openSave(kind,draft=null) {
    const alert=kind==='alert', dlg=$('hub-save-dialog'), name=$('hub-save-name'), note=$('hub-alert-preview');
    H.saveKind=kind; H.targetDraft=draft; H.savedFilters=null; dlg.returnValue='';
    $('hub-target-settings').hidden=!draft;
    $('hub-target-settings').disabled=!draft;
    $('hub-save-title').textContent=draft?'Set a line alert':alert?(BG?'Alert on these filters':'Live highlight these filters'):'Save this research view';
    $('hub-save-note').textContent=!alert?'Saved to your account.':BG?'Whop delivery is optional. Manage it under Alerts.':'New matches appear while this research screen is open.';
    $('hub-save-confirm').disabled=false;
    $('hub-save-confirm').textContent=draft?'Save alert':'Save';
    if($('q-save-list'))$('q-save-list').hidden=!!draft;
    name.value=draft?.name||'';
    note.hidden=!alert;
    if(draft)targetPreview();
    else {
      if(QOL())saveHelp(kind);
      if(alert){
        const f=H.savedFilters={...filters(),minGrade:gradeFilterOn()?H.minGrade:'all'};
        const total=H.records.reduce((n,r)=>n+Number(alertEligible(r,f)),0);
        const full=H.alerts.length>=12;
        $('hub-save-confirm').disabled=full;
        note.dataset.state=full?'warning':'ready';
        note.textContent=full?'You have 12 alerts. Remove one under Alerts to add another.':
          `${total.toLocaleString()} eligible ${total===1?'line':'lines'} on the loaded board. Alerts start with new matching quotes.`;
      }
    }
    dlg.showModal();
    if(draft)$('hub-target-side').focus();
    else {name.focus();name.select();}
  }
  /* qol-1223: the name is filled in (typing replaces it), and the filters that will be saved are read out */
  function saveHelp(kind){
    const f=boardFilter(), parts=[H.sport==='all'?'':SPORTS[H.sport]||H.sport, H.book==='all'?'':appName(H.book), H.stat==='all'?'':$('hub-stat').selectedOptions[0]?.textContent, H.league==='all'?'':$('hub-league')?.selectedOptions[0]?.textContent, H.game==='all'?'':H.records.find(r=>gameKey(r)===H.game)?.event.label, f.minGrade==='all'?'':f.minGrade+' or better', H.side==='all'?'':sideWord(H.side), ...[['onlyDiff','Different lines'],['watched','Watchlist'],['freshOnly','Fresh only'],['soonOnly','Starting soon'],['movedOnly','Moved lines']].filter(([k])=>H[k]).map(x=>x[1]), String(H.q||'').trim()?`“${String(H.q).trim()}”`:''].filter(Boolean);
    let list=$('q-save-list');if(!list){list=document.createElement('p');list.id='q-save-list';$('hub-save-note').before(list);}
    list.textContent=parts.length?'Filters: '+parts.join(' · '):kind==='alert'?'No filter is on, so this matches every line on the board. Set a filter first to hear about fewer.':'No filter is on, so this view shows every line.';
    $('hub-save-name').value=(parts.map(p=>p.replace(/[“”]/g,'')).slice(0,3).join(' ')||(kind==='alert'?'Every line':'All lines')).slice(0,48);
  }
  const NAV=[['board','Board'],['studio','Slips'],...(EV_ON?[['ev','EV']]:[]),...(ARB_ON?[['arb','Arbitrage']]:[]),...(BOOKS_ON?[['books','Sportsbooks']]:[]),['picks','My picks'],...(RECORD?[['record','Public Record']]:[]),['tools','Tools']];
  const pickStatus=[['all','All outcomes'],['pending','Pending'],['hit','Won'],['miss','Lost'],['push','Pushed'],['void','Void']];
  document.body.insertAdjacentHTML('beforeend',`<section id="u-hub" class="scout-hub"${R.me.features?.demo_member===true?' data-billing="demo"':R.me.features?.apple_member===true?' data-billing="apple"':''} aria-label="All sports research" hidden>
    <aside class="h-sidebar"><a class="h-brand" href="/"><span>1T</span><b>PROP <em>GRADER</em></b></a><nav aria-label="Research hub">${NAV.map(([id,label])=>`<button data-hub="section" data-id="${id}">${label}${id==='tools'?' <span id="hub-alert-count" aria-label="New filter matches"></span>':''}</button>`).join('')}</nav>${CLASSIC?'<div class="h-sidebar-foot"><button data-hub="close">Classic board ↗</button></div>':''}</aside>
    <div class="h-center" id="hub-center"><header class="h-top"><div><span class="h-eyebrow">PROP GRADER / RESEARCH</span><h1 id="hub-title">Player props</h1></div><div class="h-top-actions"></div></header>
      <section id="hub-board-section">
        <div class="h-toolbar" aria-label="Board controls" role="group">
          <div id="hub-sports" class="h-sports" role="group" aria-label="Sport"></div>
          <label class="h-search"><span class="u-sr">Search</span><input id="hub-q" type="search" placeholder="Player, team or stat" aria-label="Search players, teams and stats" aria-controls="hub-rows" aria-describedby="hub-count" autocomplete="off" autocorrect="off" autocapitalize="off"></label>
          <div id="hub-platform" class="h-segment h-platform" role="group" aria-label="Platform"><button data-hub="book" data-id="all" aria-pressed="true">All</button><button data-hub="book" data-id="prizepicks" aria-pressed="false" aria-label="PrizePicks (PP)" title="PrizePicks">PP</button><button data-hub="book" data-id="underdog" aria-pressed="false" aria-label="Underdog (UD)" title="Underdog">UD</button></div>
          <div class="h-pop-wrap"><button id="hub-filters-toggle" class="h-filter-toggle" data-hub="filters" aria-expanded="false" aria-controls="hub-filter-pop">Filters<span id="hub-filter-n" class="h-count-badge"></span></button>
            <div id="hub-filter-pop" class="h-pop" role="group" aria-label="Filters and sort" hidden>
              <div class="h-pop-grid"><label hidden>League<select id="hub-league"><option value="all">All leagues</option></select></label><label>Market<select id="hub-stat"><option value="all">All markets</option></select></label><label>Side<select id="hub-side"><option value="all">Both sides</option><option value="over">Over</option><option value="under">Under</option></select></label>
                <label>Minimum grade<select id="hub-minGrade"><option value="all">Any grade</option>${gradeOrder.slice().reverse().map(g=>`<option value="${g}">${g} or higher</option>`).join('')}</select></label></div>
              <div class="h-quick"><button id="hub-diff" data-hub="diff" aria-pressed="false">Lines differ</button><button id="hub-watch" data-hub="watched" aria-pressed="false">★ Watchlist</button><button id="hub-alts" type="button" data-hub="include-alts" aria-pressed="false" hidden>Alt lines</button></div>
              <div class="h-pop-foot"><button data-hub="clear-filters">Clear filters</button><button data-hub="filters">Done</button></div></div></div>
          <div class="h-pop-wrap"><button id="hub-views-toggle" data-hub="views-menu" aria-expanded="false" aria-controls="hub-views-pop">Views <span aria-hidden="true">▾</span></button>
            <div id="hub-views-pop" class="h-pop h-pop-end" role="group" aria-label="Saved views and alerts" hidden><label>Saved views<select id="hub-views"><option value="">Choose a saved view</option></select></label><button data-hub="save-view">Save this view</button><button data-hub="save-alert">${BG?'Alert me on these filters':'Live highlight these filters'}</button><button data-hub="manage-alerts">Manage alerts →</button></div></div>
          <button class="h-refresh" data-hub="refresh" aria-label="Refresh all boards" title="Refresh">↻</button>
        </div>
        <div id="hub-sources" class="h-sources" role="status"></div><div id="hub-health" class="h-health" role="status"></div>
        <div class="h-table-title"><h2 class="u-sr">Available lines</h2><span id="hub-count"></span><div id="hub-chips" class="h-chips"></div><button id="hub-clear" class="h-link" data-hub="clear-filters" hidden>Clear filters</button><div class="h-sortbar"><label for="hub-sort">Sort</label><select id="hub-sort">${SORTS.map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select><button id="hub-sort-dir" class="h-sort-dir" data-hub="sort-dir" type="button">↓</button></div><small id="hub-sort-note" class="h-sort-note" role="status"></small><div class="h-segment h-viewmode" role="group" aria-label="Board view"><button data-hub="view" data-id="list" aria-pressed="true">List</button><button data-hub="view" data-id="games" aria-pressed="false">By game</button></div></div>
        <div class="h-table-wrap"><table id="hub-table" class="h-table"><thead></thead><tbody id="hub-rows"></tbody></table><div id="hub-empty" class="h-empty" role="status">Loading the available boards…</div></div>
        <div id="hub-games-body" class="h-game-grid" hidden></div>
        <div id="hub-pagination" class="h-pagination"></div></section>
      <section id="hub-studio-section" hidden>
        <div class="h-studio-tabs" role="tablist" aria-label="Slips"><button role="tab" data-hub="studio-tab" data-id="slip" aria-selected="true">My slip <span id="hub-studio-tab-n" class="h-count-badge">0</span></button><button role="tab" data-hub="studio-tab" data-id="build" aria-selected="false" tabindex="-1">Auto-build</button><button role="tab" data-hub="studio-tab" data-id="tracked" aria-selected="false" tabindex="-1">Tracked</button></div>
        <div data-studio-panel="slip" role="tabpanel" aria-label="My slip"><div class="h-studio-intro"><span id="hub-studio-sync" class="h-sync"></span><button data-hub="section" data-id="board">+ Add player props</button></div><section class="h-working-draft" aria-label="My slip"><div id="hub-studio-body"></div></section><div class="h-studio-explain"><h3>Before you track</h3><p>Grader rechecks the event, line revision, offered side and platform rules. Tracking saves a receipt of the line and forecast you chose. Unsupported combinations stay blocked, with the reason beside that entry.</p><button data-hub="receipts">My picks →</button></div></div>
        <div data-studio-panel="build" role="tabpanel" aria-label="Auto-build" hidden>${generatorHtml()}<section id="hub-generated" aria-label="Generated slips"></section></div>
        <div data-studio-panel="tracked" role="tabpanel" aria-label="Tracked" hidden><section class="h-tracked-slips"><header><div><h2>Tracked slips</h2><p>Exact saved lines, grouped by entry. Each leg keeps its settlement receipt.</p></div><button data-hub="receipts">My picks →</button></header><div id="hub-slip-history"></div></section></div></section>
      <section id="hub-picks-section" hidden><div class="h-section-head"><div><p>Your tracked picks, with the line and chance saved when you tracked. Each settles at that line; pushes are counted apart.</p></div><div class="h-pick-filters" hidden><label>Sport<select id="hub-pick-sport"><option value="all">All sports</option>${mineFirst(allowed()).map(s=>`<option value="${s}">${SPORTS[s]}</option>`).join('')}</select></label><label>Status<select id="hub-pick-status">${pickStatus.map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select></label></div></div><div id="hub-picks-body"></div></section>
      <section id="hub-record-section" hidden><div class="h-section-head"><div><h2>Public Record</h2><p>Stated chances beside actual outcomes. Different sport cohorts stay separate.</p></div><select id="hub-record-sport" aria-label="Public Record sport"><option value="all">All sports</option>${mineFirst(allowed()).filter(hasRecord).map(s=>`<option value="${s}">${SPORTS[s]}</option>`).join('')}</select></div><div id="hub-record-body"></div></section>
      ${BOOKS_ON?'<section id="hub-books-section" hidden><a class="h-ml-entry" href="'+toolHref('moneylines','/?view=classic#moneylines')+'"><span><strong>Moneylines</strong><small>Compare game and series winners across sports and esports</small></span><span aria-hidden="true">→</span></a><section id="hub-books-strip" class="h-books-strip" aria-labelledby="hub-books-strip-title" hidden></section><section id="hub-book-board" class="h-market-tools"></section></section>':''}<section id="hub-tools-section" hidden><div class="h-section-head"><div><p>Every research tool outside the board, in one place.</p></div></div><div id="hub-tools-body"></div></section>
      <section id="hub-alerts-section" hidden><div id="hub-alerts-body"></div></section>${EV_ON?'<section id="hub-ev-section" hidden><div id="hub-ev-body"></div><div id="hub-ev-priced"></div></section>':''}${ARB_ON?'<section id="hub-arb-section" hidden><div id="hub-arb-body"></div></section>':''}
    </div><aside class="h-slip" aria-label="Slip"><header><h2>Slip <span id="hub-slip-count">0</span></h2><button data-hub="receipts">My picks →</button></header><p id="hub-save-status" class="h-sync" aria-live="polite"></p><div id="hub-slip-content" tabindex="-1"></div><footer>One entry per platform. Rechecked against current offers before tracking.</footer></aside>
    <nav class="h-tabbar" aria-label="Sections"><button data-hub="section" data-id="board">Board</button><button id="hub-tab-slip" data-hub="section" data-id="studio">Slip <span id="hub-tab-slip-n" class="h-count-badge">0</span></button><button data-hub="section" data-id="picks">My picks</button>${RECORD?'<button data-hub="section" data-id="record">Public Record</button>':''}<button id="hub-more-toggle" data-hub="more" aria-expanded="false" aria-controls="hub-more">More <span id="hub-alert-count-m" class="h-count-badge" aria-label="New filter matches"></span></button></nav>
    <div id="hub-more" class="h-more-sheet" role="group" aria-label="More" hidden>${BOOKS_ON?'<button data-hub="section" data-id="books">Sportsbooks</button>':''}<button data-hub="view" data-id="games">By game</button><button data-hub="section" data-id="tools">Tools</button><button data-hub="section" data-id="alerts">${ALERT_WORD}</button><button data-hub="studio-open" data-id="build">Auto-build slips</button><button data-hub="studio-open" data-id="tracked">Tracked slips</button>${TOOLS_NEW?[['markets','Market Desk'],['dfs','DFS lineups'],['moneylines','Moneylines'],...(allowed().some(s=>s==='nba'||s==='nfl')?[['sheets','Sheets'],['compare','Compare props']]:[]),['grader','Single prop grader'],['slate','Slate'],['matches','Match research']].map(x=>`<a href="${toolHref(x[0])}">${x[1]}</a>`).join(''):'<a href="/?view=classic#moneylines">Moneylines ↗</a><a href="/?view=classic#one">Single prop grader ↗</a><a href="/?view=classic#matches">Match research ↗</a>'}${CLASSIC?'<button data-hub="close">Classic board ↗</button>':''}</div>
    <aside id="hub-card" class="h-card-panel" role="dialog" aria-modal="false" aria-labelledby="hub-card-title" hidden><div id="hub-detail" class="h-card"></div></aside></section>
    <dialog id="hub-save-dialog" class="h-save u-dialog" aria-labelledby="hub-save-title"><form method="dialog"><h2 id="hub-save-title">Save view</h2><fieldset id="hub-target-settings" hidden disabled>
        <legend class="h-target-name" id="hub-target-player"></legend>
        <span id="hub-target-market"></span><strong id="hub-target-now"></strong>
        <section class="h-target-controls">
          <label>Grader side<select id="hub-target-side" aria-describedby="hub-alert-preview"><option value="over">Over</option><option value="under">Under</option></select></label>
          <label><span id="hub-target-label">Target line</span><input id="hub-target-limit" type="number" inputmode="decimal" step="any" required aria-describedby="hub-alert-preview"></label>
        </section>
      </fieldset><p id="hub-alert-preview" role="status" hidden></p><label>Name<input id="hub-save-name" maxlength="48" required autocomplete="off"></label><p id="hub-save-note">Saved to your account.</p><div><button value="cancel" formnovalidate>Cancel</button><button id="hub-save-confirm" value="save">Save</button></div></form></dialog>`);
  // audit 2026-11-05 A1: a full path, so the link opens the research board on All sports from every classic page (CS2, LoL, Sports)
  const entry=document.createElement('a');entry.href='/#all-sports';entry.className='h-entry';entry.textContent='All sports research';
  installV2();
  if(EXTRA){
    if(!$('hub-extra-style'))document.head.insertAdjacentHTML('beforeend','<style id="hub-extra-style">#u-hub .h-add.h-add-info{font-size:12px;font-weight:500}'
      +'#u-hub .h-extra-detail{padding:12px 16px}#u-hub .h-extra-detail h3{margin:0 0 10px;font-size:15px}#u-hub .h-extra-kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:0 0 10px}'
      +'#u-hub .h-extra-kv dt{font-size:11px;color:var(--u-muted)}#u-hub .h-extra-kv dd{margin:2px 0 0}#u-hub .h-extra-state{margin:0 0 10px}#u-hub .h-extra-state summary{min-height:40px;display:flex;align-items:center;cursor:pointer}</style>');
    $('hub-platform').insertAdjacentHTML('beforeend',EXTRA.map(x=>`<button data-hub="book" data-id="${esc(x.id)}" aria-pressed="false" hidden aria-label="${esc(x.label)}${x.id==='draftkings'?' (reference)':x.graded?'':' (view only)'}" title="${esc(x.label)}${x.id==='draftkings'?' · reference':''}">${esc(x.short||x.label)}</button>`).join(''));
  }
  installCols();
  /* B7: the sticky toolbar's height, so the table header pins right under it (the toolbar wraps on narrow screens) */
  /* UI 2026-11-09: the desktop toolbar is one row only while everything fits. With Best prices, the account bar's wider sidebar and
     slip, Views and Refresh ran past the board column and sat cut off under the Slip column (Filters' pop-over with them). When the
     row overflows, the sport tabs take a row of their own and the controls sit on the row under it (the narrow-desktop layout). */
  const fitBar=()=>{const bar=document.querySelector('#u-hub .h-toolbar');if(!bar||!bar.offsetWidth)return;
    bar.classList.remove('h-bar-wrap');if(DESKTOP.matches&&bar.scrollWidth>bar.clientWidth+1)bar.classList.add('h-bar-wrap');};
  {const bar=document.querySelector('#u-hub .h-toolbar'),setBar=()=>{fitBar();if(bar.offsetHeight)$('u-hub').style.setProperty('--h-bar',bar.offsetHeight+'px');};
    if(window.ResizeObserver){
      // ResizeObserver runs in layout. Changing wrap or grid height there
      // re-enters the observer in WebKit. One fit after paint coalesces both.
      let task=0;
      const ro=new ResizeObserver(()=>{if(!task)task=requestAnimationFrame(()=>{task=0;setBar();});});
      ro.observe(bar);ro.observe($('hub-platform'));}setBar();   /* #23: the pill row grows as app counts arrive, the bar's own box does not */document.fonts?.ready?.then(setBar);}
  if(EVB){$('hub-platform').insertAdjacentHTML('afterend','<button class="h-ev-link" data-hub="section" data-id="ev" title="Pick&#39;em legs the books price above what the entry needs">'+'EV</button>');fitBar();}
  if(TOKENS){
    // Skip link first in the hub (the classic page's own is inert under it) and one named account control in the top bar.
    $('u-hub').insertAdjacentHTML('afterbegin','<a class="h-skip" href="#hub-title" data-hub="skip" style="position:fixed;top:-80px;left:16px">Skip to content</a>');
    $('hub-title').tabIndex=-1;
    const who=String(R.me.name||'').trim(),initial=(who[0]||'A').toUpperCase();
    document.querySelector('#u-hub .h-top-actions').insertAdjacentHTML('afterbegin',`<details class="h-account"><summary aria-label="${esc('Account'+(who?': '+who:''))}"><i aria-hidden="true">${esc(initial)}</i><span>${esc(who||'Account')}</span></summary><nav aria-label="Account"><button data-hub="section" data-id="picks">My picks</button><button data-hub="section" data-id="tools">${ALERT_WORD}</button>${CLASSIC?'<button data-hub="close">Classic board</button>':''}<a href="/auth/logout">Sign out</a></nav></details>`);
    const acct=document.querySelector('#u-hub .h-account');
    acct.addEventListener('click',e=>{if(e.target.closest('nav'))acct.open=false;});
    acct.addEventListener('keydown',e=>{if(e.key==='Escape'&&acct.open){acct.open=false;acct.querySelector('summary').focus();}});
    document.addEventListener('pointerdown',e=>{if(acct.open&&!acct.contains(e.target))acct.open=false;});    /* a click outside closes it */
    document.addEventListener('focusin',e=>{if(acct.open&&!acct.contains(e.target))acct.open=false;});
  }
  const hostEntry=()=>{const entryHost=document.querySelector('.workspace-tools')||document.querySelector('.sw-tabs')||document.querySelector('.ot-lol .bar')||document.querySelector('body header');
    if(entryHost) entryHost.appendChild(entry); else if(!entry.isConnected) document.body.prepend(entry);};
  hostEntry();
  document.addEventListener('scout-classic-mount',hostEntry);   /* the classic page built later: the entry joins its toolbar */
  /* LoL draws its filter bar after its data loads: the entry then moves from the sticky header (no room on a phone, where it
     hung below the header over the rows) into that bar, and back into it whenever the page redraws the bar (audit 2026-11-05) */
  if(document.body.classList.contains('ot-lol')){let q=0;new MutationObserver(()=>{if(q)return;q=requestAnimationFrame(()=>{q=0;const bar=document.querySelector('.ot-lol .bar');if(bar&&entry.parentNode!==bar)bar.appendChild(entry);});}).observe(document.querySelector('main')||document.body,{childList:true,subtree:true});}
  /* QOL 2026-11-07: Enter in the name box saves (the form's first button is Cancel, so Enter cancelled and nothing was saved) */
  $('hub-board-section').querySelector('.h-viewmode').insertAdjacentHTML('afterend','<button id="hub-focus" class="h-focus-toggle" data-hub="focus-board" aria-pressed="false" aria-controls="hub-slip-content">Hide slip</button>');
  /* the design before the redesign, kept for comparison (/preview/current): its sidebar has the way back to the new one */
  if(!NEXT&&/(?:^|;\s*)scout_design=current(?:;|$)/.test(document.cookie))document.querySelector('#u-hub .h-sidebar-foot').insertAdjacentHTML('afterbegin','<a class="h-preview-on" href="/preview/next" style="display:block;margin:0 0 8px;font-size:11px">New design</a>');
  /* the previous design (default again 2026-11-13): EV and Arbitrage are sections there too. Phone bottom bar (owner 2026-11-13: "add the
     EV and Abritage sections back to the bottom of mobile"): Board / Slip / EV / Arbitrage / My picks / More; Record moves into More */
  if(!NEXT&&(EV_ON||ARB_ON)){const bar=document.querySelector('#u-hub .h-tabbar'),rec=bar.querySelector('[data-hub="section"][data-id="record"]');
    $('hub-tab-slip').insertAdjacentHTML('afterend',(EV_ON?'<button data-hub="section" data-id="ev">EV</button>':'')+(ARB_ON?'<button data-hub="section" data-id="arb">Arbitrage</button>':''));
    if(rec){rec.remove();$('hub-more').insertAdjacentHTML('afterbegin','<button data-hub="section" data-id="record">Public Record</button>');}
    bar.style.gridTemplateColumns=`repeat(${bar.querySelectorAll(':scope>button').length},minmax(0,1fr))`;bar.classList.add('h-tabbar-wide');}
  if(NEXT){
    /* UI_NEXT shell: By prop / By player, the theme switch, and (preview cookie only) the way back to the current design */
    $('hub-board-section').querySelector('.h-viewmode').insertAdjacentHTML('beforebegin','<div class="h-segment h-groupmode" role="group" aria-label="Group rows"><button data-hub="group-by" data-id="prop" aria-pressed="true">By prop</button><button data-hub="group-by" data-id="player" aria-pressed="false">By player</button></div>');
    const light=document.documentElement.dataset.theme==='light',preview=/(?:^|;\s*)scout_design=next(?:;|$)/.test(document.cookie);
    const extra=`<button data-hub="theme" aria-pressed="${light}">${light?'Dark theme':'Light theme'}</button><a class="h-preview-off" href="/preview/current">Previous design</a>`;
    document.querySelector('#u-hub .h-sidebar-foot').insertAdjacentHTML('afterbegin',extra);
    $('hub-more').insertAdjacentHTML('afterbegin',(RECORD?'<button class="h-more-phone" data-hub="section" data-id="record">Public Record</button>':'')+(EV_ON?'<button data-hub="section" data-id="ev">EV</button>':'')+(ARB_ON?'<button data-hub="section" data-id="arb">Arbitrage</button>':''));
    $('hub-more').insertAdjacentHTML('beforeend',extra);
    /* Phone simplification (owner 2026-11-12, "this new ui is super confusing on mobile"): under 600px the toolbar is the sport tabs
       and search + Filters only. The app pills, EV, Views and sort move INTO the Filters sheet (the same elements, so every handler and state is unchanged) and move back above 600px. */
    {const PHONE=matchMedia('(max-width:599px)'),host=document.createElement('div');host.id='hub-phone-more';host.className='h-phone-more';
      $('hub-filter-pop').querySelector('.h-pop-foot').before(host);
      const parts=()=>[$('hub-platform'),document.querySelector('#u-hub .h-ev-link'),$('hub-views-toggle')?.closest('.h-pop-wrap'),document.querySelector('#hub-board-section .h-sortbar')].filter(Boolean);
      const marks=new Map();
      const place=()=>{for(const el of parts()){if(!marks.has(el)){const m=document.createComment('phone-move');el.before(m);marks.set(el,m);}
          if(PHONE.matches){if(el.parentNode!==host)host.appendChild(el);}else{const m=marks.get(el);if(el.previousSibling!==m)m.after(el);}}
        $('u-hub').classList.toggle('h-phone',PHONE.matches);};
      place();PHONE.addEventListener?.('change',()=>{togglePop(null);place();});
      /* the two-row header slides away while the board scrolls down and comes back on the way up */
      let lastY=0;const sc=()=>{const c=$('hub-center');return c&&c.scrollHeight>c.clientHeight+2?c:null;};
      const onScroll=()=>{if(!PHONE.matches)return;const c=sc(),y=c?c.scrollTop:window.scrollY;const bar=document.querySelector('#u-hub .h-toolbar');
        if(Math.abs(y-lastY)<6)return;bar.classList.toggle('h-bar-away',y>lastY&&y>120&&!openPop());lastY=y;};
      $('hub-center')?.addEventListener('scroll',onScroll,{passive:true});window.addEventListener('scroll',onScroll,{passive:true});}
    /* T9: the redesign had no sign-out anywhere unless ui_tokens was on (the account menu); the sidebar and the More sheet carry it */
    if(!TOKENS){const who=String(R.me.name||'').trim(),out=`<a class="h-signout" href="/auth/logout"${who?` title="${esc('Signed in as '+who)}"`:''}>Sign out</a>`;
      document.querySelector('#u-hub .h-sidebar-foot').insertAdjacentHTML('beforeend',out);$('hub-more').insertAdjacentHTML('beforeend',out);}
    /* rows by keyboard: Up / Down move between rows, Right opens a row's ladder, Left closes it (Enter opens the card as before) */
    $('hub-rows').addEventListener('keydown',e=>{
      if(!['ArrowDown','ArrowUp','ArrowRight','ArrowLeft'].includes(e.key)||e.altKey||e.ctrlKey||e.metaKey)return;
      const tr=e.target.closest('tr.h-row');if(!tr||e.target.closest('.h-ladder'))return;
      if(e.key==='ArrowRight'||e.key==='ArrowLeft'){const k=tr.dataset.prop,b=tr.querySelector('[data-hub="ladder"]');if(!k||!b)return;
        if((e.key==='ArrowRight')!==openLadders.has(k)){e.preventDefault();openLadders[e.key==='ArrowRight'?'add':'delete'](k);paintBoard();document.querySelector(`#hub-rows tr[data-prop="${CSS.escape(k)}"] .h-player`)?.focus({preventScroll:true});}return;}
      const list=[...document.querySelectorAll('#hub-rows tr.h-row')],to=list[list.indexOf(tr)+(e.key==='ArrowDown'?1:-1)];
      if(to){e.preventDefault();to.querySelector('.h-player')?.focus();to.scrollIntoView({block:'nearest'});}
    });
  }
  function generationSummary(counted){
    const n=$('hub-generation-slips').value,size=$('hub-generation-count').value;
    const own=BM()&&{game:H.bm.game,around:H.bm.around}[H.bm.id],one=own?String(own).split('|')[0]:'';      /* these two build from one sport, ticked or not */
    /* a ticked sport whose box is put away (no open lines on this app now, .sb-sport-empty) is not named: the chip at the top counts these */
    const boxes=[...$('hub-generation-sports').querySelectorAll('input')], away=x=>!!x.closest('label.sb-sport-empty');
    const sports=H.bm.id==='game'&&SPORTS[one]?[SPORTS[one]]:boxes.filter(x=>x.value===one||(x.checked&&!away(x))).map(x=>SPORTS[x.value]);
    $('hub-generation-summary').dataset.sports=sports.length;
    const book=$('hub-generation-book').selectedOptions[0].textContent;
    const side=$('hub-generation-side').value,sideText=side==='any'?'':side==='over'?'Overs only':'Unders only';
    const ticked=[...$('hub-generation-sports').querySelectorAll('input:checked')].map(x=>x.value), off=marketList(ticked).filter(m=>H.genMarketsOff.has(m.k)).length;
    const active=(sideText?1:0)+(off?1:0);
    $('hub-generation-filter-count').textContent=active?`${active} active`:'';
    if(!counted)try{paintGenCounts();}catch(e){/* the sport boxes keep their names */}
    const known=ticked.filter(s=>typeof H.genOpen?.[s]==='number'),open=known.reduce((a,s)=>a+H.genOpen[s],0);
    const avail=!own&&known.length&&known.length===ticked.length?` · ${open.toLocaleString()} open ${open===1?'line':'lines'} for this request`:'';
    $('hub-generation-summary').textContent=sports.length?`${n} ${n==1?'slip':'slips'} × ${size} ${size==1?'pick':'picks'} · ${book} · ${sports.join(' + ')}${avail}${sideText?' · '+sideText:''}${off?` · ${off} ${off===1?'market':'markets'} left out`:''}${BM()&&H.bm.id!=='top'?' · '+bmTitle(bmOptions()).replace(/ · /g,' '):''}`:boxes.every(away)?'No open lines on this platform right now.':'Select at least one sport to build your batch.';
  }
  $('hub-generation-sports').addEventListener('scout-sports',()=>generationSummary(true));      /* slips.js put a box away or brought one back */
  $('hub-generation-markets-list')?.addEventListener('change',e=>{const x=e.target.closest('input[type=checkbox]');if(!x)return;
    if(x.checked)H.genMarketsOff.delete(x.value);else H.genMarketsOff.add(x.value);generationSummary();});
  /* the list follows the ticked sports and is read when More filters opens (the boards load through the page's shared cache) */
  $('hub-generation-markets')?.closest('details')?.addEventListener('toggle',async e=>{if(!e.target.open)return;
    const sports=[...document.querySelectorAll('#hub-generation-sports input:checked')].map(el=>el.value);paintGenMarkets();
    await Promise.allSettled(sports.map(s=>C.loadBoard(s)));paintGenMarkets();});
  $('hub-generation-sports').addEventListener('change',()=>paintGenMarkets());
  /* the four settings a member sets again on every visit: what they changed themselves is there next time (H.setup) */
  let ticksWere=new Map();
  function keepSetup(e){
    const f={'hub-generation-book':'book','hub-generation-slips':'slips','hub-generation-count':'count'}[e.target.id];
    if(!f&&!e.target.closest?.('#hub-generation-sports'))return;
    const boxes=[...$('hub-generation-sports').querySelectorAll('input')], was=ticksWere;
    ticksWere=new Map(boxes.map(x=>[x.value,x.checked]));
    if(H.quiet)return;
    if(f)H.setup[f]=f==='book'?e.target.value:Number(e.target.value);
    else if(H.setupWaits){H.setupWaits=false;H.setup.sports=Object.fromEntries(ticksWere);}      /* chosen anew, from the defaults on screen */
    else for(const x of boxes)if(x.checked!==(was.get(x.value)??x.defaultChecked))H.setup.sports[x.value]=x.checked;      /* All and Clear change many boxes with one event */
    try{localStorage.setItem(SETUP_LS(),JSON.stringify(H.setup));}catch(err){/* this visit only */}
  }
  $('hub-studio-section').addEventListener('change',keepSetup);
  $('hub-studio-section').addEventListener('change',e=>{
    const set=e.target!==$('hub-studio-section')&&!e.target.closest?.('#hub-build-panel');
    if(set&&!H.generating)$('hub-generation-status').textContent='';       /* the last result is not what Generate sends now */
    generationSummary();
    const p=$('hub-build-panel');
    if(set&&p&&!p.hidden&&p.dataset.for==='game'){clearTimeout(H.bmGamesT);H.bmGamesT=setTimeout(()=>{if(!p.hidden&&p.dataset.for==='game'&&!H.generating)gamesPanel(true);},400);}
  });
  generationSummary();
  for(const id of ['hub-save-name','hub-target-limit'])$(id).addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();$('hub-save-confirm').click();}
  });
  $('hub-target-limit').addEventListener('input',targetPreview);
  $('hub-target-side').addEventListener('change',targetPreview);
  $('hub-save-dialog').querySelector('form').addEventListener('submit',e=>{
    if(e.submitter?.value!=='save')return;
    if(!$('hub-save-name').value.trim()){e.preventDefault();$('hub-save-name').focus();return;}
    if(H.targetDraft){
      H.savedFilters=targetPreview();
      if(!H.savedFilters)e.preventDefault();
    }
  });
  $('hub-save-dialog').addEventListener('close',()=>{
    const draft=H.targetDraft;
    H.targetDraft=null;
    if(draft)draft.button?.focus({preventScroll:true});
    else if(isOpen()&&H.section==='board')$('hub-views-toggle').focus({preventScroll:true});
    if($('hub-save-dialog').returnValue!=='save')return;
    const name=$('hub-save-name').value.trim();if(!name||draft&&!H.savedFilters)return;
    /* Save the exact conditions previewed. A card target is independent of board research filters. */
    const v={id:Date.now().toString(36),name,filters:H.savedFilters||{...filters(),minGrade:gradeFilterOn()?H.minGrade:'all'}};
    if(!draft&&H.research?.active()){
      if(H.saveKind==='alert')return C.say('Advanced research filters apply to saved views. Clear them to create an alert with the board filters.');
      v.filters.research=H.research.snapshot();
    }
    if(H.saveKind==='alert'){
      if(H.alerts.length>=12)return C.say('Remove an alert to add another.');
      H.alerts=[...H.alerts,v];checkAlerts();
    }else H.views=[...H.views,v].slice(-12);
    savePreferences();
    if(draft)return C.say('Alert saved. '+targetCondition(v.filters)+'.');
    paintBoard();C.say(H.saveKind==='alert'?(BG?'Alert saved. Turn on Whop delivery under Alerts to get it when Grader is closed.':'Live highlight saved for this research screen.'):'Research view saved.',...(QOL()&&H.saveKind==='alert'?[()=>section('alerts'),'Open Alerts']:[]));
  });
  if(reportEnabled){
    const reasons=Array.isArray(PAR.reasons)?PAR.reasons:[];
    document.body.insertAdjacentHTML('beforeend',`<dialog id="hub-report-dialog" class="h-save u-dialog" aria-labelledby="hub-report-title"><form method="dialog"><h2 id="hub-report-title">Report a problem</h2><p id="hub-report-what"></p><label>What is wrong<select id="hub-report-reason">${reasons.map(([v,l])=>`<option value="${esc(v)}">${esc(l)}</option>`).join('')}</select></label><label>Details (optional)<textarea id="hub-report-note" maxlength="300" rows="3"></textarea></label><div><button value="cancel" formnovalidate>Cancel</button><button value="send">Send report</button></div></form></dialog>`);
    if(demoReport){
      const dlg=$('hub-report-dialog'), form=dlg.querySelector('form'), submit=dlg.querySelector('[value=send]');
      const note=$('hub-report-note'), reason=$('hub-report-reason'), summary=document.createElement('p');
      const hint=document.createElement('p');
      hint.textContent='Private demo. You can check a report here without sending it to support.';
      $('hub-report-what').after(hint);
      summary.setAttribute('role','status');
      summary.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere';
      submit.parentNode.before(summary);
      const edit=()=>{
        summary.textContent='';
        submit.textContent='Preview report';
        submit.value='preview';
      };
      edit();
      form.addEventListener('input',edit);
      form.addEventListener('submit',e=>{
        if(e.submitter?.value==='cancel'||e.submitter?.value==='done')return;
        e.preventDefault();
        summary.textContent=reason.selectedOptions[0].textContent+(note.value.trim()?'\n'+note.value.trim():'');
        submit.value='done';
        submit.textContent='Done';
      });
      dlg.addEventListener('close',()=>{note.value='';edit();});
      window.addEventListener('pagehide',()=>{note.value='';edit();});
    }
    $('hub-report-dialog').addEventListener('close',async()=>{
      const r=H.reportFor;H.reportFor=null;
      if(demoReport||$('hub-report-dialog').returnValue!=='send'||!r)return;
      try{const d=await api('report-problem',{sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,reason:$('hub-report-reason').value,note:$('hub-report-note').value});
        C.say(d?.duplicate?'You already reported this line. Thanks.':'Thanks. Your report was sent to the Grader team.');}
      catch(e){C.say(e.status===404?'This line is no longer on the board.':e.status===429?'Too many reports just now. Try again in a minute.':'The report could not be sent. Try again.');}
    });
  }
  if(P('prefs'))$('u-hub').addEventListener('change',e=>{
    if(!['hub-pref-odds','hub-pref-sizing','hub-pref-bankroll'].includes(e.target.id))return;
    const b=Number($('hub-pref-bankroll').value);
    H.par={odds:$('hub-pref-odds').value==='decimal'?'decimal':'american',sizing:SIZING.some(x=>x[0]===$('hub-pref-sizing').value)?$('hub-pref-sizing').value:'quarter',bankroll:Number.isFinite(b)&&b>0&&b<=1e7?b:null};
    H.parKeep=H.par;savePreferences();
  });
  if(PAR&&!$('hub-parity-style'))document.head.insertAdjacentHTML('beforeend','<style id="hub-parity-style">'
    +'#u-hub .h-plays{display:inline-block;margin-left:5px;padding:0 5px;border-radius:8px;background:rgba(122,162,255,.16);font:500 10.5px monospace;line-height:16px;vertical-align:1px}'
    +'#u-hub .h-band{display:inline-block;margin-left:6px;padding:1px 6px;border-radius:6px;font:600 10.5px monospace;letter-spacing:.02em;border:1px solid transparent}'
    +'#u-hub .h-band-skip{color:#9aa9bd;border-color:rgba(154,169,189,.35)}#u-hub .h-band-marginal{color:#c9d4e3;background:rgba(201,212,227,.08)}'
    +'#u-hub .h-band-strong{color:#9fe0bf;background:rgba(80,190,140,.12)}#u-hub .h-band-premium{color:#0d2a1d;background:#8fdcb5}'
    +'#u-hub .h-th-sort{all:unset;cursor:pointer;display:inline-flex;flex-direction:column;align-items:center;min-height:40px;justify-content:center}#u-hub .h-th-sort:focus-visible{outline:2px solid #7aa2ff;outline-offset:2px}'
    +'#u-hub .h-edge{display:inline-flex;align-items:baseline;gap:3px;font-variant-numeric:tabular-nums;white-space:nowrap}#u-hub .h-edge.positive{color:#b1e7cb}#u-hub .h-edge.negative{color:#f1c3c9}'
    +'#u-hub .h-edge-wrap{display:inline-flex;flex-direction:column;align-items:center;gap:3px}#u-hub .h-edge-wrap .h-band{margin-left:0}'
    +'#u-hub #hub-table .h-strip .h-hit.h-hit-n{font-size:11px;letter-spacing:-.03em;padding-left:0;padding-right:0}@media(max-width:700px){#u-hub #hub-table .h-strip .h-hit.h-hit-n{font-size:9px;letter-spacing:-.06em}}#u-hub .h-dec-size{display:block;grid-column:1/-1;color:var(--u-muted,#9aa9bd);font-size:12px}'
    +'#u-hub .h-report-row{margin:14px 0 4px}#u-hub .h-report-row .h-link{min-height:40px}'
    +'#u-hub .h-prefs{margin:0 0 18px;padding:16px;border:1px solid var(--u-line,#26364d);border-radius:12px}#u-hub .h-prefs h2{margin:0 0 4px;font-size:17px}#u-hub .h-prefs p{margin:0 0 12px;color:var(--u-muted,#9aa9bd)}'
    +'#u-hub .h-prefs-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}#u-hub .h-prefs-grid label{display:grid;gap:6px}#u-hub .h-prefs-grid select,#u-hub .h-prefs-grid input{min-height:40px;box-sizing:border-box;width:100%}'
    +'#hub-report-dialog form{display:block;max-width:440px}#hub-report-dialog form>div{display:flex;gap:8px;justify-content:flex-end}#hub-report-dialog p{margin:0 0 12px}#hub-report-dialog textarea{width:100%;box-sizing:border-box}#hub-report-dialog label{display:grid;gap:6px;margin:0 0 12px}#hub-report-dialog select{min-height:40px}</style>');
  $('u-hub').addEventListener('click',e=>{
    if(e.target.closest('a.rx-grade-link'))return;
    const b=e.target.closest('[data-hub]');if(!b||b.disabled)return;
    if(b.tagName==='TR'&&String(getSelection()||'').trim())return;
    e.preventDefault();
    const inMore=!!b.closest('#hub-more');
    actions[b.dataset.hub]?.(b.dataset.id,b);
    if(inMore)togglePop(null);
  });
  $('hub-more').addEventListener('click',e=>{if(e.target.closest('a'))togglePop(null);});
  /* board-first-1222: while a row on screen comes from the short first copy, a press that adds, watches, filters, sorts or pages first
     brings the full board in, then runs once, on the live row. Opening a card and changing sport do not wait. */
  if(BF){
    const WAIT=new Set(['add','add-alt','detail-add','detail-add-other','player-props','watch','quick','quick9','filters','book','clear-filters','filter-remove','view','sort-col','sort-dir',
      'game','game-clear','game-board','page','diff','watched','extra-more','save-view','save-alert','group-by','ladder']);
    const RX_FREE=new Set(['chooseSport','close','open','share']), EXACT=new Set(['add','add-alt','detail-add','detail-add-other']), busy=new Set();
    const early=()=>isOpen()&&H.section==='board'&&visibleSports().some(firstOf);
    const same=r=>r&&JSON.stringify([r.offer.line,r.offer.revision,r.offer.over,r.offer.under,r.scout.side]);
    let passing=false;
    const settle=async sport=>{                                 /* true = the live board is on; false = it could not be read */
      const ok=await R.first.full(sport);
      if(!ok)return false;
      collectBoards();return true;
    };
    const pass=fn=>{passing=true;try{fn();}finally{passing=false;}};
    document.addEventListener('click',e=>{
      if(passing||!early())return;
      const b=e.target.closest?.('[data-hub],[data-rx],.rx-book-list');
      if(!b||b.disabled||e.target.closest('a.rx-grade-link'))return;
      const {hub,rx}=b.dataset,id=b.dataset.id;
      if(hub?!WAIT.has(hub):rx?RX_FREE.has(rx):false)return;
      const row=EXACT.has(hub)||hub==='watch'?rec(hub.startsWith('detail-')?H.detail:id):null;
      if(row&&!firstOf(row.sport))return;
      e.preventDefault();e.stopImmediatePropagation();
      const k=[hub||rx||'apps',id||b.dataset.rid||''].join('|');
      if(busy.has(k))return;
      busy.add(k);
      const was=row&&key(row),shape=same(row),alt=hub==='add-alt'?same(offeredAlt(row)):null;
      settle(row?row.sport:H.sport).then(ok=>{
        const now=was&&rec(was);
        if(row&&!ok)return C.say('Rechecking this line. Try again when the board reconnects.');
        if(row&&(!now||EXACT.has(hub)&&(same(now)!==shape||alt!=null&&same(offeredAlt(now))!==alt))){
          paintBoard();return C.say('This offer needs a fresh source check. Refresh the board.');
        }
        if(!ok&&R.first.drop(visibleSports()))R.first.changed(true);
        const el=b.isConnected?b:document.querySelector(rx?`[data-rx="${CSS.escape(rx)}"][data-rid="${CSS.escape(b.dataset.rid||'')}"]`:`#u-hub [data-hub="${CSS.escape(hub||'')}"]${id==null?'':`[data-id="${CSS.escape(id)}"]`}`);
        pass(()=>{if(el)el.click();else if(hub)actions[hub]?.(id);});
      }).finally(()=>busy.delete(k));
    },true);
    const FIELDS=new Set(['hub-q','hub-side','hub-stat','hub-league','hub-sort','hub-minGrade','hub-views']);
    const field=e=>{
      const el=e.target,id=el?.id;
      if(passing||!FIELDS.has(id)||(e.type==='input')!==(id==='hub-q')||!early())return;
      e.stopImmediatePropagation();
      const first=!waitFields.has(id);waitFields.set(id,el.value);
      if(!first)return;
      settle(H.sport).then(ok=>{
        const v=id==='hub-views'?waitFields.get(id):el.value;waitFields.delete(id);
        if(!ok&&R.first.drop(visibleSports()))R.first.changed(true);
        el.value=v;pass(()=>el.dispatchEvent(new Event(e.type,{bubbles:true})));
      }).catch(()=>waitFields.delete(id));
    };
    document.addEventListener('input',field,true);document.addEventListener('change',field,true);
    /* a finger on the toolbar: the full board starts now, so its menus are full when they open */
    const reach=e=>{if(early()&&e.target.closest?.('.h-toolbar,.rx-bar,.rx-book-list,.rx-markets-nav')&&!e.target.closest('#hub-sports,.rx-sport-list'))void R.first.full(H.sport);};
    document.addEventListener('pointerdown',reach,{passive:true,capture:true});document.addEventListener('focusin',reach);
    document.addEventListener('pointerdown',e=>{const tab=e.target.closest?.('#hub-sports [data-hub=sport]');if(tab)firstPress(tab.dataset.id);else if(idleAt)firstIdle(true);},{passive:true,capture:true});
    /* "+N": the names of the other props are written when a pointer or the keyboard reaches the button, so they are no part of a row's sameness */
    const names=e=>{const t=e.target.closest?.('.h-prop-toggle'),g=t&&!firstOf(t.dataset.id.split('|')[0])&&H.groups?.get(t.dataset.id);if(g?.length>1)t.title=propLines(g);};
    $('hub-rows').addEventListener('pointerover',names,{passive:true});$('hub-rows').addEventListener('focusin',names);
    /* cards read ahead of a tap (cards-ready-1222) wait for the live row */
    if(typeof C.cardsAhead==='function'){const ahead=C.cardsAhead;C.cardsAhead=(rows,...rest)=>rows.some(r=>firstOf(r.sport))?Promise.resolve('later'):ahead(rows,...rest);}
  }
  $('u-hub').addEventListener('change',e=>{if(e.target.id==='hub-card-line'&&rec(e.target.value))switchProp(e.target.value)||selectDetail(e.target.value);});
  $('u-hub').addEventListener('submit',e=>{if(e.target.id==='hub-ask'){e.preventDefault();genieAsk();}});
  $('u-hub').addEventListener('input',e=>{if(e.target.id==='hub-ask-q')G.q=e.target.value;});
  /* ct-1204 (card speed): read a row's card before the click lands - after a short mouse hover over the row, and on a press of
     the control that opens it (a touch press 60 ms long with no scroll, a mouse button down). C.researchDoc shares one read per card,
     so the click reuses it. Presses on the row's other controls (star, ladder, add) and scrolls read nothing. */
  {
    let hoverT=null,pressT=null,press=null;
    const preId=e=>{const t=e.target?.closest?.('#hub-rows [data-hub]');return t&&t.dataset.hub==='expand'?t.closest('tr[data-record]')?.dataset.record:null;};
    const pre=id=>{const r=id&&rec(id);if(!r||!r.offer?.offer_id||r.sport!=='cs2'&&!(C.cardsReady?.()&&!r.comparison_only&&!r.exchange_only))return;   /* cards-1222: every sport */
      try{C.researchDoc(r).catch(()=>{});}catch(x){/* never in the way */}};
    const unpress=()=>{clearTimeout(pressT);press=null;};
    document.addEventListener('pointerover',e=>{if(e.pointerType!=='mouse')return;const id=preId(e);clearTimeout(hoverT);if(id)hoverT=setTimeout(()=>pre(id),120);},{passive:true});
    document.addEventListener('pointerdown',e=>{const id=preId(e);clearTimeout(hoverT);unpress();if(!id)return;
      if(e.pointerType==='mouse'){pre(id);return;}
      press={x:e.clientX,y:e.clientY};pressT=setTimeout(()=>{press=null;pre(id);},60);},{passive:true});
    document.addEventListener('pointermove',e=>{if(press&&Math.hypot(e.clientX-press.x,e.clientY-press.y)>8)unpress();},{passive:true});
    // A short tap owns its own read. A late press timer could otherwise
    // fetch the row a second time after an immediate 404 or withdrawal.
    document.addEventListener('pointerup',unpress,{passive:true,capture:true});
    document.addEventListener('pointercancel',unpress,{passive:true});
    document.addEventListener('scroll',unpress,{passive:true,capture:true});
  }
  /* cards-1222 (owner 2026-12-22, from a phone: "everything should be ready soon as it loads"): once the board has stood still, the
     cards on screen are read, then the next few below, then whatever a scroll stops on (C.cardsAhead: one shared answer for several
     cards). It waits while the member scrolls, touches, or has a card, a sheet or another page open, and stops when the page is
     hidden, the phone saves data, or the server is busy. Phones and tablets; a desktop keeps its hover. Never an open or a view. */
  {
    C.cardsRow?.(rec);
    const NEXT_N=4, RENEW=38000, AWAY=180000;
    let timer=0,running=false,down=false,moved=0,touched=Date.now(),tries=0;
    const line=navigator.connection,saver=()=>!!line&&(line.saveData===true||/^(slow-)?2g$/.test(line.effectiveType||''));
    const free=()=>!document.hidden&&!down&&!DESKTOP.matches&&isOpen()&&H.section==='board'&&H.view!=='games'&&!cardOpen()&&!openPop()&&
      performance.now()-moved>300&&!document.querySelector('dialog[open]')&&!saver()&&C.cardsReady?.()===true;
    const arm=ms=>{clearTimeout(timer);timer=setTimeout(pass,ms);};
    const idle=()=>new Promise(done=>window.requestIdleCallback?requestIdleCallback(done,{timeout:1500}):setTimeout(done,150));
    const near=()=>{
      const on=[],next=[],end=innerHeight;
      for(const tr of $('hub-rows').querySelectorAll('tr[data-record]')){
        const b=tr.getBoundingClientRect();if(!b.height||b.bottom<=0)continue;
        const r=rec(tr.querySelector('.h-player')?.dataset.id);if(!r?.offer?.offer_id||r.comparison_only||r.exchange_only)continue;
        if(b.top<end)on.push(r);else if(next.push(r)>=NEXT_N)break;
      }
      return {on,next};
    };
    async function pass(){
      if(running){arm(700);return;}running=true;
      let how='stop',on=[];
      try{
        await idle();
        if(free()){
          let next;({on,next}=near());
          how=on.length?await C.cardsAhead(on,free,Date.now()-touched<AWAY?RENEW:0):'stop';
          if((how==='ok'||how==='later')&&free()){await idle();if(free()){const also=await C.cardsAhead(next,free);how=also==='ok'?how:also;}}
        }else if(++tries<8&&!document.hidden&&isOpen()&&H.section==='board'&&!cardOpen()&&C.cardsReady?.())arm(700);   /* only a moment too early */
      }catch(e){how='stop';/* never in the way: a tap reads its own card */}
      running=false;
      /* the copies on screen are made again shortly before their time is up, while somebody is there to tap them */
      if(how==='later')arm(2500);
      else if(how==='ok'&&Date.now()-touched<AWAY){const ages=on.map(C.cardAge).filter(a=>a!=null);if(ages.length)arm(Math.max(3000,RENEW+100-Math.max(...ages)));}
    }
    const soon=()=>{tries=0;arm(running?700:450);};
    cardWarmObserver=new MutationObserver(soon);
    cardWarmObserver.observe($('hub-rows'),{childList:true});
    for(const id of ['hub-card','hub-board-section'])cardWarmObserver.observe($(id),{attributes:true,attributeFilter:['hidden']});
    document.addEventListener('scroll',()=>{moved=performance.now();touched=Date.now();soon();},{passive:true,capture:true});
    document.addEventListener('pointerdown',()=>{down=true;touched=Date.now();},{passive:true,capture:true});
    for(const ev of ['pointerup','pointercancel','touchend','touchcancel'])document.addEventListener(ev,()=>{down=false;soon();},{passive:true,capture:true});
    document.addEventListener('visibilitychange',()=>{down=false;if(document.hidden)clearTimeout(timer);else soon();});
    soon();
  }
  for(const k of ['pointerover','pointerdown'])$('hub-detail').addEventListener(k,e=>{if(!SWITCH()||ahead.keen||!e.target.closest?.('.h-player-markets,.rx-markets'))return;ahead.keen=true;aheadStep();},{passive:true});
  document.addEventListener('pointerdown',e=>{if(isOpen()&&openPop()&&!e.target.closest('.h-pop-wrap,#hub-more,#hub-more-toggle'))togglePop(null);});
  let chartWidth=0;window.addEventListener('resize',()=>{const el=document.querySelector('#hub-detail [data-hub-chart]');if(el&&Math.abs(el.clientWidth-chartWidth)>24){chartWidth=el.clientWidth;drawChart();}});
  for(const f of ['q','side','stat','league']) $('hub-'+f).addEventListener(f==='q'?'input':'change',()=>{if(f==='q'&&GENIE())return askTyped();H[f]=$('hub-'+f).value;H.page=0;paintBoard();});
  /* QOL 2026-11-07: the phone keyboard's Search key puts the keyboard away so the results show (the board filters as you type) */
  $('hub-q').enterKeyHint='search';
  // The app and classic board need the same way back, including layouts where
  // the optional desktop row-navigation handler is disabled.
  const firstSearchResult=()=>$('hub-rows').querySelector('tr.h-row[data-record] .h-player');
  $('hub-rows').addEventListener('keydown',e=>{
    if(e.key!=='ArrowUp'||!H.q||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    if(e.target===firstSearchResult()&&$('hub-q').getClientRects().length){e.preventDefault();$('hub-q').focus();}
  });
  $('hub-q').addEventListener('keydown',e=>{
    if(e.key==='ArrowDown'&&H.q&&!e.isComposing&&!e.altKey&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey){
      const first=firstSearchResult();
      if(first&&first.getClientRects().length){e.preventDefault();first.focus();first.scrollIntoView({block:'nearest'});}
      return;
    }
    const ask=e.key==='Enter'&&!e.isComposing&&GENIE()&&(H.asking||A.offer);if(ask){e.preventDefault();askBoard(ask);return;}
    if(e.key==='Enter'&&!e.isComposing&&!DESKTOP.matches){e.preventDefault();$('hub-q').blur();}});
  $('hub-sort').addEventListener('change',()=>{const k=$('hub-sort').value;if(SORT_KEYS.includes(k))setSort(k,sortDirOf(k));});
  $('hub-minGrade').addEventListener('change',()=>{H.minGrade=$('hub-minGrade').value;H.page=0;paintBoard();});
  /* QOL 2026-11-07: a saved view on another sport opens that sport properly (its board is read and the address follows, so reload and
     Back keep it; before, the tab changed but the address and the read did not), the menu closes and a short note names the view */
  $('hub-views').addEventListener('change',()=>{const i=$('hub-views').value;if(i==='')return;const v=H.views[Number(i)];if(v){const was=H.sport;classicAltScope='';H.minGrade='all';for(const k of filterKeys) if(k in v.filters)H[k]=v.filters[k];H.research?.restore(v.filters.research);H.page=0;H.view='list';togglePop(null);section('board');if(H.sport!==was){scrollTop();load(false);}$('hub-views-toggle').focus({preventScroll:true});C.say(`Showing your saved view: ${v.name}`);}});
  $('hub-record-sport').addEventListener('change',showRecord);
  if(BM())for(const id of ['book','mix'])$('hub-generation-'+id).addEventListener('change',()=>{const m=H.bm.id,p=$('hub-generation-book').value,app=String(H.bm.around||'').split('|')[1];if(id==='mix')H.bmMix=null;
    /* a setting changed by hand that this build cannot use is said at once; the build never changes by itself */
    const bad=(m==='corr'||m==='game')&&bmPairTo()!==p?`For your sports, ${BM_NAME[m]} slips are built on ${bmApp(bmPairTo())}. Tap ${BM_NAME[m]} to switch back, or choose another build.`
      :m==='mixed'&&(p!=='prizepicks'||$('hub-generation-mix').value!=='mixed')?'Mixed sports needs PrizePicks. Tap Mixed sports to set it again, or choose another build.'
      :m==='around'&&app&&app!==p?`That pick is on ${bmApp(app)}. Set Platform back to ${bmApp(app)}, or choose another pick.`:'';
    if($('hub-build-note'))$('hub-build-note').textContent=bad;});
  function generationControls() {
    const p=$('hub-generation-book').value,old=$('hub-generation-type').value;
    const sameBook=$('hub-generation-type').dataset.book===p;
    $('hub-generation-type').innerHTML=C.PLATFORMS[p].types.map(([v,label])=>`<option value="${v}">${label}</option>`).join('');
    $('hub-generation-type').dataset.book=p;
    const want=sameBook?old:(H.genEntry?.[p]||old);           /* another platform: that platform's own last choice */
    if(C.PLATFORMS[p].types.some(t=>t[0]===want))$('hub-generation-type').value=want;
    if($('hub-generation-type-help'))$('hub-generation-type-help').innerHTML=entryHelp(p);
    /* W9 2026-11-30: Flex starts at 3 picks on both platforms (the server refuses a 2-pick Flex); a count that is no longer allowed
       moves to the nearest allowed one (a 2-pick Flex becomes 3, never 6) */
    const flex=$('hub-generation-type').value==='flex';
    for(const o of $('hub-generation-count').options)o.disabled=(p==='prizepicks'&&Number(o.value)>6)||(flex&&Number(o.value)<3);
    const cnt=$('hub-generation-count');
    if(cnt.selectedOptions[0]?.disabled){const cur=Number(cnt.value),ok=[...cnt.options].filter(o=>!o.disabled).map(o=>Number(o.value));
      if(ok.length)cnt.value=String(ok.reduce((a,b)=>Math.abs(b-cur)<Math.abs(a-cur)?b:a));}
    const stacks=$('hub-generation-games').querySelector('option[value="stacks"]');
    stacks.disabled=p!=='underdog';if(stacks.disabled&&$('hub-generation-games').value==='stacks')$('hub-generation-games').value='spread';
    const mixed=$('hub-generation-mix').querySelector('option[value="mixed"]');
    mixed.disabled=p==='underdog';if(mixed.disabled&&$('hub-generation-mix').value==='mixed')$('hub-generation-mix').value='any';
  }
  for(const id of ['book','type'])$('hub-generation-'+id).addEventListener('change',generationControls);
  $('hub-generation-type').addEventListener('change',()=>{const p=$('hub-generation-book').value,v=$('hub-generation-type').value;
    if(H.genEntry[p]!==v){if(!preferencesReady)earlyFields.add('entry:'+p);H.genEntry={...H.genEntry,[p]:v};savePreferences();}});
  $('hub-generation-lines').addEventListener('change',()=>{if(!preferencesReady)earlyFields.add('slipLines');H.slipLines=cleanLines($('hub-generation-lines').value);T.slipLines=H.slipLines;savePreferences();C.refreshAdvice?.();});
  if($('hub-generation-awphs')){
    $('hub-generation-awphs').addEventListener('change',()=>{if(!preferencesReady)earlyFields.add('awpHs');H.awpHs=cleanAwpHs($('hub-generation-awphs').value);T.awpHs=H.awpHs;savePreferences();C.refreshAdvice?.();});
    /* shown only while CS2 is ticked: the rule is about CS2 lines */
    const awpShown=()=>{$('hub-generation-awphs-wrap').hidden=!$('hub-generation-sports').querySelector('input[value="cs2"]:checked');};
    $('hub-generation-sports').addEventListener('change',awpShown);awpShown();
  }
  generationControls();
  $('hub-pick-sport').addEventListener('change',()=>{H.pickSport=$('hub-pick-sport').value;paintPicks();});
  $('hub-pick-status').addEventListener('change',()=>{H.pickStatus=$('hub-pick-status').value;paintPicks();});
  /* H14: on the phone sheet a tap on the dimmed board behind the card closes it, and so does a downward swipe on its header */
  $('u-hub').addEventListener('click',e=>{if(e.target===$('u-hub')&&cardOpen()&&!DESKTOP.matches)closeCard();});
  {let y0=null;const card=$('hub-card');
    card.addEventListener('touchstart',e=>{y0=!DESKTOP.matches&&e.touches.length===1&&e.target.closest('.h-card-head')&&!e.target.closest('button,a,select')?e.touches[0].clientY:null;},{passive:true});
    card.addEventListener('touchend',e=>{if(y0!=null&&e.changedTouches[0]&&e.changedTouches[0].clientY-y0>70&&cardOpen())closeCard();y0=null;},{passive:true});}
  window.addEventListener('hashchange',route);
  window.addEventListener('popstate',e=>{
    if(H.popSkip){H.popSkip=false;return;}                                         /* the card's own entry, taken off by closeCard */
    if(H.cardPushed&&cardOpen()&&!e.state?.hubCard){H.cardPushed=false;closeCard();return;}   /* phone Back closes the card */
    /* H15: Forward onto the card's own entry (after Back closed it) opens that card again; it was a dead step that showed the board */
    if(e.state?.hubCard&&!cardOpen()&&!DESKTOP.matches&&H.lastCard&&rec(H.lastCard)){H.reopen=true;try{openCard(H.lastCard,H.cardTab);}finally{H.reopen=false;}H.cardPushed=true;return;}
    route();
  });
  window.addEventListener('keydown',e=>{
    if(!isOpen())return;
    // The hub can mount before the More dialog registers its own capture listener.
    if(e.key==='Escape'&&!document.querySelector('dialog[open], .sc-v3-more:not([hidden])')){
      const pop=openPop();
      if(pop){togglePop(null);$(POPS[pop][0]).focus({preventScroll:true});e.preventDefault();return;}
      if(cardOpen()&&G.perm&&$('hub-ask-perm')){e.preventDefault();genieAllow(false);return;}   /* Escape = Not now, and the card stays open */
      if(cardOpen()){closeCard();e.preventDefault();return;}
      /* QOL 2026-11-07: Escape in the search box clears it in every browser (only some did); a second Escape leaves the box */
      if(e.target.id==='hub-q'){e.preventDefault();if($('hub-q').value){$('hub-q').value='';H.q=H.asking=A.offer=A.said='';if(A.busy){A.seq++;A.busy=false;}H.page=0;paintBoard();}else $('hub-q').blur();return;}
    }
    /* journey 2026-11-30: on a phone the card is a full-screen sheet over the board: Tab and Shift+Tab stay inside it (Back / Escape
       close it) instead of walking the hidden board rows behind it */
    if(e.key==='Tab'&&cardOpen()&&!DESKTOP.matches&&!document.querySelector('dialog[open], .sc-v3-more:not([hidden])')){
      const card=$('hub-card'),f=[...card.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea,[tabindex]:not([tabindex="-1"])')].filter(x=>x.getClientRects().length);
      if(f.length){const a=document.activeElement,first=f[0],last=f[f.length-1];
        if(!card.contains(a)||(e.shiftKey?a===first:a===last)){e.preventDefault();(e.shiftKey?last:first).focus();}}
    }
    // arrow keys move between the card's tabs and the Slips page tabs, as tabs do
    if((e.key==='ArrowRight'||e.key==='ArrowLeft')&&e.target.matches?.('[role="tab"][data-hub]')){
      const list=[...e.target.parentElement.querySelectorAll('[role="tab"][data-hub]')],i=list.indexOf(e.target),next=list[(i+(e.key==='ArrowRight'?1:list.length-1))%list.length];
      if(next){e.preventDefault();actions[next.dataset.hub]?.(next.dataset.id,next);}
      return;
    }
    if(e.key!=='/'||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('dialog[open]')||e.target.closest('input,textarea,select,[contenteditable="true"]'))return;
    e.preventDefault();e.stopImmediatePropagation();if(cardOpen())closeCard(false);H.view='list';section('board');$('hub-q').focus();
  },true);
  /* bandwidth 2026-11-13: the timed refresh reads each on-screen sport when its own interval has passed - CS2 / LoL every 60 s, NBA / NFL
     (0.5-0.6 MB a changed board) every 120 s - and nothing while the page is hidden. Coming back to the page reads the sports that are
     due. The Refresh button still reads every on-screen sport at once (actions.refresh). */
  const POLL_MS={nba:120000,nfl:120000}, POLL_DEFAULT=60000, POLL_TICK=30000;
  function pollDue(){
    const active=visibleSports(), now=Date.now();discoverSports();refreshHints();
    return active.filter(s=>{
      const b=R.boards[s];
      if(boardRequests.has(s)||b?.busy||b?.retryAt>now)return false;
      // A repair can outlast the fast retries. Use the existing visible poll
      // until a successful read clears starting, then resume the league cadence.
      const repairing=b?.starting&&b.refreshFailed&&!b.retry;
      const interval=repairing?POLL_TICK:POLL_MS[s]||POLL_DEFAULT;
      return warmingSports.get(s)?.due||now-(H.polledAt[s]||0)>=interval-1500;
    });
  }
  function pollBoards(){if(!isOpen()||document.hidden||H.section!=='board')return;const due=pollDue();if(due.length)load(true,due,false,true);}
  setInterval(pollBoards,POLL_TICK);
  function resumeBoards(){
    if(!isOpen()||document.hidden||H.section!=='board')return;
    resumeDiscovery();
    const due=new Set(pollDue());
    visibleSports().filter(s=>R.boards[s]?.retry&&!boardRequests.has(s)).forEach(s=>due.add(s));
    if(due.size)load(true,[...due],false,true);
    if(H.book==='all'&&!due.has(H.sport))resumeMore();
  }
  document.addEventListener('visibilitychange',resumeBoards);
  document.addEventListener('visibilitychange',resumePrices);
  window.addEventListener('online',resumeBoards);
  /* Price check left open: coming back to the tab reloads a sheet older than 2 min, and once a minute the rows are redrawn (no
     request) so a price or both-sides pair past the server's age limit drops off even if nobody touches the page */
  const mtOld=()=>{const t=Date.parse(H.marketDoc?.as_of);return !Number.isFinite(t)||mtNow()-t>120000;};
  function resumePriceSheet(){
    if(!MT_ON||!isOpen()||document.hidden||!mtSection()||H.marketLoading)return;
    if(navigator.onLine!==false&&(!H.marketDoc||H.marketError||mtOld()))actions['refresh-markets']();
    else paintMarkets();
  }
  document.addEventListener('visibilitychange',resumePriceSheet);
  window.addEventListener('online',resumePriceSheet);
  window.addEventListener('pageshow',e=>{if(e.persisted)resumePriceSheet();});
  setInterval(()=>{const box=$('hub-market-results'),tools=$('hub-market-tools');if(document.hidden||!mtSection()||!box)return;
    if(tools&&tools.contains(document.activeElement)&&/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName))return;
    if(!H.marketDoc){resumePriceSheet();return;}
    const t=Date.parse(H.marketDoc.as_of);if(isOpen()&&!H.marketLoading&&(!Number.isFinite(t)||mtNow()-t>55000))actions['refresh-markets']();else if(!box.contains(document.activeElement))paintMarketResults();},60000);
  // Consume the signed-in app's one-time display choices *before* normal
  // routing, even when the optional research bundle finishes loading later.
  // A fragment supplies no authority and cannot smuggle in another route.
  function takeWelcome(){
    if(!V3UI()||R.me.features?.iphone_welcome!==true||R.me.scratch!==false||!R.me.member||
       location.pathname!=='/'||location.search||!location.hash.startsWith('#/board?')||
       !/(?:^|\s)PropGraderApp\/1\.0(?:\s|$)/.test(navigator.userAgent))return;
    const hash=location.hash;
    if(!new URLSearchParams(hash.slice(8)).has('welcome'))return;
    try{history.replaceState(history.state,'','#/board');}catch{return;}
    const parsed=hash.length<600&&/^#\/board\?welcome=1&sports=([a-z0-9,]*)&apps=([a-z0-9_,]*)&focus=(board|form|gaps)$/.exec(hash);
    if(!parsed)return;
    const read=(value,max)=>{
      const ids=value?value.split(','):[];
      if(ids.length<=max&&new Set(ids).size===ids.length&&ids.every(id=>/^[a-z][a-z0-9_]{0,31}$/.test(id)))return ids;
    };
    const sports=read(parsed[1],24), apps=read(parsed[2],40);
    if(!sports||!apps)return;
    // This visit already started with the hands-on iPhone setup. Keep the
    // optional tour in Help and leave the member's seen preference alone.
    document.documentElement.setAttribute('data-pg-setup-complete','');
    const books=new Set(['prizepicks','underdog',...exchanges.keys(),...(EXTRA||[]).map(x=>x.id)]);
    // Sports are intersected with the member's live inventory as it resolves.
    // No extra requests originate from these IDs, including unavailable leagues.
    const entry={member:R.me.member,sports,apps:apps.filter(id=>books.has(id)),focus:parsed[3],pending:true};
    const events=['click','input','change','hashchange','popstate','pagehide'];
    entry.finish=event=>{
      if(event&&!event.isTrusted)return; // ignore the hub's settings-restore event
      entry.pending=false;
      for(const name of events)window.removeEventListener(name,entry.finish,true);
    };
    for(const name of events)window.addEventListener(name,entry.finish,true);
    return entry;
  }
  if(GENIE()){
    $('hub-board-section').querySelector('.h-toolbar').insertAdjacentHTML('afterend','<div id="hub-genie" class="h-gq" hidden></div>');
    $('hub-q').maxLength=300;
    window.GraderGenie=Object.freeze({ask:genieRequest,names:genieNames,permission:geniePermission,build:genieBuild,words:genieWords,read:genieRead,many:manySaid,room:genieRoom,held:()=>H.held?heldSaid(H.held):'',drop(){H.held=null;}});
  }
  const welcome=takeWelcome();
  /* applike-1223: the board's page, for app-like.js. go() answers whether the board has that page yet; a board that is still filling stays where it is */
  function connectPlace(){
    if(window.AppPlace)Object.assign(window.AppPlace,{page:()=>H.page,early:onFirst,go(n){const was=H.page;if(n===was)return true;H.page=n;paintBoard();if(H.page===n)return true;H.page=was;paintBoard();return false;}});
  }
  // The iPhone controls and the board load independently. Whichever finishes last connects the two.
  if(window.AppPlace)connectPlace();
  else if(document.documentElement.hasAttribute('data-app-feel'))window.addEventListener('scout:place-ready',connectPlace,{once:true});
  function mountResearch(late=false){
    if(H.research||!V3UI()||!window.ScoutResearch)return;
    try{
    H.research=window.ScoutResearch.create({H,R,C,SPORTS,api,esc,when,allowed:()=>mineFirst(allowed()),gradeOrder,SORT_KEYS,EXTRA,key,boardFilter,matches,playerAlternate,searchDirectory,ready:()=>preferencesReady,
      welcome:welcome||(MY_ON()?{member:R.me.member,get sports(){return H.my.v;},apps:[],focus:'board',pending:false,finish(){}}:undefined),exchanges,noteDeadline,openBoardLines:()=>liveOf(boardSource()),
      checkingSport:s=>!!(discovering||discoveryTimer||discoveryDeferred)&&waitForSport(s),
      gameKey,playerKey,mxRow,section,unavailableReason,contractLife,contractEnd,refresh:paintBoard,filters,savePreferences,openCard,actions,cardOpen,
      async buildView(rows,options,progress,present,label){
        if(bmBusy())return;
        H.generating=true;bmBusyMark(true);
        const submit=$('hub-generate');
        submit.disabled=true;
        try{
          const tracked=await C.trackedProps();
          if(!present())return;
          const batch=await C.generateBatch([],options,progress,tracked,rows);
          if(!present())return;
          if(!batch.slips.length)throw new Error(batch.note||'No combinations passed the recheck. Try fewer picks or widen your view.');
          batch.note=label+' · '+rows.length+' lines reviewed. '+(batch.note||'');
          H.batch=batch;H.batchMine=true;H.batchSaved=false;H.batchCheck={};H.batchMsg={};H.genFailed=false;
          H.studioTab='build';section('studio');paintBatch();
          $('hub-generation-status').textContent='Built from '+label+'. Your open slip is unchanged.';
          $('hub-generation-why').innerHTML='';
          void saveBatch();
          requestAnimationFrame(()=>{const b=$('hub-generated');if(H.section==='studio'&&b){b.tabIndex=-1;b.focus({preventScroll:true});b.scrollIntoView({block:'start'});}});
          return true;
        }finally{H.generating=false;submit.disabled=false;bmBusyMark(false);}
      },
      canBuild:(platform,sport)=>bmHas('game')&&!!BM()?.pair_sports?.[platform]?.includes(sport),async build(id,platform,sport){
        if(!bmHas('game')||bmBusy())return;
        H.studioTab='build';section('studio');
        if(!bmSet('hub-generation-book',platform)||!bmTick([sport])){
          C.say('This game is unavailable in Auto-build. Choose another matchup.');return;
        }
        const panel=$('hub-build-panel');panel.hidden=true;H.bmGames=[];
        await buildMode('game');
        if(H.section!=='studio'||H.studioTab!=='build'||panel.hidden||panel.dataset.for!=='game')return;
        if(H.bmGames?.some(g=>g.id===id))buildGame(id);
        else C.say('This game has no eligible combinations with the current Auto-build settings.');
      }
    });
    if(late){
      if(deferredBook&&H.book==='all'&&R.me.member===deferredBook.member&&location.hash===deferredBook.route)
        H.book=deferredBook.id;
      deferredBook=null;
      H.research.setApps(H.pendingResearchApps);
      H.research.route(H.section);
      if(isOpen()){syncFields();paintBoard();}
    }
    }catch(e){console.warn('Research views could not open.');}
  }
  mountResearch();
  if(!H.research)window.addEventListener('scout:research-ready',()=>mountResearch(true),{once:true});
  restoreBoard();
  route();
  ensurePreferences().then(()=>{prefsDone=true;if(H.section==='board')paintBoardSoon();else if(H.section==='alerts'||H.section==='tools')paintAlerts();});
  document.addEventListener('scout-board-committed',e=>{
    if(!isOpen())return;
    const sport=e.detail?.sport;
    // A classic page can start its own read after the hub queued an inventory
    // check. The hint then yields to it. Retire the placeholder on commit.
    if(H.section==='board'&&H.sport!=='all'&&sport!==H.sport&&allowed().includes(sport))syncSportTabs();
    if(sport!=='cs2')return;
    if(T.legs.length&&(document.querySelector('#u-hub .u-leg-pick .u-pays')||T.legs.some(legPay)))refreshSlip();
  });
  return {refreshSlip,noteDeadline,historyTick(sports=[]){
    if(H.section==='board'){paintBoard();expireRows();}
    if(cardOpen()&&(rec(H.detail)?.sport==='nhl'||sports.includes(rec(H.detail)?.sport)))paintDetail();
    const retired=l=>sports.includes(l.sport)&&R.boards[l.sport]?.recs?.get(C.offerKey(l.book,l.row_id))?.scout?.donor_expired;
    if(T.legs.some(retired))refreshSlip();
    if(H.section==='studio'&&H.studioTab==='build'&&H.batch?.slips?.some(s=>s.legs.some(retired))&&batchReads()!==H.batchReads)paintBatch();
  }};
}
