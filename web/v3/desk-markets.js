(function(w){
  'use strict';
  const {e,icon,num,short,sign,pct,money,finite,sportLabel,subtitle,odds,ago,when,button,toggle,select,field,input,search,empty,mini,tabs,face,logo,bookmaker}=w.PGDeskUI;
  const calc=w.PGMarketCalc,entry=w.PGEntry;
  const amount=v=>w.ScoutPricing?.cents?.(v)??null;
  const positive=n=>n>0?'is-good':n<0?'is-poor':'';
  const sideName=k=>k==='over'?'Over':'Under';
  const arrow=k=>k==='over'?'↑':'↓';
  const alpha=(a,b)=>a.localeCompare(b,'en');
  const fmtMove=(n,d=1)=>finite(n)?sign(100*n,d)+' pts':'N/A';
  const arr=['over','under'];
  const planId=p=>[p.book,p.type,p.n].join('|');
  const flat=()=>({query:'',stat:'',period:'',game:'',book:'',sort:'',side:'',day:'',line:'all',min:'0',window:'0',gapTime:'0',minCash:'',saved:false});
  const modeName={odds:'Prices',arbs:'Arbitrage',outliers:'Outliers',pickem:'Pick’em',changes:'Changes'};
  const pill=(name,cls='')=>'<span class="pgd-pill '+cls+'">'+e(name)+'</span>';
  const callout=(title,body)=>'<details class="pgd-why"><summary>'+e(title)+icon('down')+'</summary><div>'+body+'</div></details>';
  const fine=(value,pos='')=>'<span class="pgd-numeric '+pos+'">'+e(value)+'</span>';
  const chip=(v,off)=>off?'':pill(v,'pgd-muted');
  function legible(s){return String(s).replace(/_/g,' ').replace(/^./,a=>a.toUpperCase());}
  w.PGDeskMarkets=function(C){
    const {S,now,draw,notify}=C;
    let scope='props',basis='',limit=32,detail='',filters={},upto=Infinity,active=[],rolls=[],selected=null;
    let type='model',plan='',gross='',ticket=[],excluded=new Set(),total='100',caps={},step='1',near=false;
    let shop=false,modeSet=false,spot=null,raised='',appIndex=null,manual=[],sheetOpen=false,kind='straight',returns=[];
    const shopping=()=>shop&&S.panel==='pickem';
    let cache=null,timer=0,pins=new Set(),groupMap=new Map(),lastP='',showTicket=false;
    const sightings=calc.observations();
    let pendingTarget='',targets=[],monitorTotal=0,manualOdds=['',''],manualFormat='decimal',manualCaps=['',''];
    let eventLink=null,ladderItems=[],gapSuggestions=[],watchRows=[],priceSide='';
    const differences=w.PGDeskDifferences(C),byLine=()=>S.panel==='outliers'&&basis==='lines';
    const hasChance=q=>finite(q?.pOver)||finite(q?.pUnder);
    const modelFor=g=>g.quotes.find(q=>!q.extra&&finite(q.mean)&&hasChance(q)&&!q.row?.exchange_only)||
      g.quotes.find(q=>!q.extra&&(finite(q.mean)||hasChance(q)));
    function ladder(g,list,priceSide){
      ladderItems=[];
      if(S.panel!=='odds')return '';
      const options=list.filter(x=>x.g.event===g.event&&x.g.start===g.start&&x.g.player===g.player&&
        x.g.pid===g.pid&&x.g.period===g.period&&x.g.stat===g.stat);
      if(options.length<2)return '';
      options.sort((a,b)=>a.g.line-b.g.line);
      ladderItems=options;
      return '<section class="pgd-ladder"><div class="pgd-line"><h3>Compare lines</h3><small>Grader · '+sideName(priceSide)+'</small></div>'+
        '<div class="pgd-rungs" data-scroll="ladder">'+options.map((v,i)=>{
          const q=modelFor(v.g),p=priceSide==='under'?q?.pUnder:q?.pOver;
          const tag=v.std?'Standard':v.g.quotes.some(x=>['goblin','easier'].includes(x.variant))?'Easier':
            v.g.quotes.some(x=>['demon','harder'].includes(x.variant))?'Harder':'Alternate';
          return toggle('step-line','<small>'+tag+'</small><strong>'+short(v.g.line)+'</strong>'+
            (finite(p)?'<span class="pgd-track"><i style="width:'+Number((p*100).toFixed(2))+'%"></i></span><b>'+pct(p)+'</b>':
             '<small>'+num(v.g.quotes.length,0)+' listed</small>'),v.g.id===g.id,
            tag+' line '+short(v.g.line)+(finite(p)?', '+sideName(priceSide)+' '+pct(p):''),i,'pgd-rung');
        }).join('')+'</div></section>';
    }
    function route(value){
      if(!value)return;
      if(eventLink||value.event!=null||value.games||scope==='games')filters.odds=flat();
      eventLink=value.event!=null?value:null;scope=value.games?'games':'props';
    }
    const playersURL=()=>'/#/tools?v3=markets&panel=odds&lg='+encodeURIComponent(S.sport);
    const cfg=()=>S.cfg,opts=()=>S.settings,f=()=>filters[S.panel]||(filters[S.panel]=flat());
    const read=()=>S.data,priced=n=>odds(n,opts().format);
    const best=(g,side)=>g.quotes.filter(q=>q.kind==='book'&&!q.unconfirmed&&finite(q[side])&&!S.cfg.books[q.book]?.compareOnly).sort((a,b)=>b[side]-a[side])[0];
    const remember=end=>{if(end>S.cfg.now)upto=Math.min(upto,end);};
    const fmtDate=t=>when(t,opts().zone);
    const moneyInput=(k,v,label,more='')=>field(label,input(k,v,label,'type="text" inputmode="decimal" maxlength="9" '+more));
    function legKey(g,q,a){return g.id+'|'+q.book+'|'+a;}
    const filtered=g=>excluded.size?{...g,quotes:g.quotes.filter(q=>!excluded.has(q.book))}:g;
    function reference(g){
      return calc.consensus(g,cfg(),{method:opts().method});
    }
    function choosePlan(){
      const plans=cfg().plans;
      return plans.find(p=>planId(p)===plan)||plans.find(p=>read().books.has(p.book)&&p.n===2&&p.type!=='flex')||plans[0];
    }
    const custom=()=>gross===''?null:/^\d{1,4}(?:\.\d{1,4})?$/.test(gross)?Number(gross):0;
    function reset(){
      cache=null;detail=raised='';limit=32;selected=null;near=false;S.panelOpen=false;
    }
    function release(all=false){
      reset();filters={};scope='props';excluded=new Set();ticket=[];plan=gross='';type='model';
      shop=modeSet=sheetOpen=false;manual=[];kind='straight';returns=[];spot=appIndex=null;
      eventLink=null;pendingTarget='';sightings.clear();targets=[];monitorTotal=0;manualOdds=['',''];manualCaps=['',''];
      rolls=active=ladderItems=[];upto=Infinity;groupMap.clear();lastP='';showTicket=false;clearTimeout(timer);
      basis='';gapSuggestions=watchRows=[];differences.reset();priceSide='';
      if(all){pins.clear();caps={};total='100';}
    }
    function activate(){
      S.panelOpen=false;S.pop='';lastP=S.panel;
      reset();upto=Infinity;sightings.clear();targets=[];if(wantsGames()&&S.gameStatus!=='loading'&&!S.games)C.loadGames();
    }
    function wantsGames(){return S.panel==='odds'&&scope==='games';}
    function reconcile(fresh){
      const had=ticket.length;
      appIndex=null;
      if(cfg().receipts?.pending)sightings.clear();
      groupMap=new Map(read().groups.map(g=>[g.id,g]));
      if(manual.length){
        const old=manual.length;
        manual=manual.filter(l=>{
          const g=groupMap.get(l.g.id),q=g?.quotes.find(q=>q.id===l.q.id&&q.book===l.q.book);
          if(!q||!entry.listing(g,q,l.side,cfg())?.canStudy||identity(g,q,l.side)!==l.identity)return false;
          l.g=g;l.q=q;return true;
        });
        if(old!==manual.length){returns=[];notify('A pick changed or closed. Check the payout again.');}
      }
      ticket=ticket.filter(l=>{
        const g=groupMap.get(l.g.id),q=g?.quotes.find(q=>q.id===l.q.id&&q.revision===l.q.revision&&q.book===l.q.book);
        if(!q||q.held!==l.q.held||q.side!==l.q.side||q.variant!==l.q.variant||q.promo!==l.q.promo||q[l.side]!==true||q.pOver!==l.q.pOver||q.pUnder!==l.q.pUnder||q.multiplierOver!==l.q.multiplierOver||q.multiplierUnder!==l.q.multiplierUnder)return false;
        l.q=q;l.g=g;return true;
      });
      if(had!==ticket.length){gross='';notify('A leg changed or expired. Check the entry again.');}
      if(!plan&&choosePlan())plan=planId(choosePlan());
      if(!basis){
        const families=new Set([...read().books.keys()].map(b=>cfg().books[b]).filter(r=>r?.known&&!r.compareOnly).map(r=>r.family));
        basis=families.size>1?'next':'lines';
      }
      cache=null;
      if(!lastP)lastP=S.panel;
      if(!fresh)expire(S.cfg.now);
    }
    function expire(t){cache=appIndex=null;upto=Infinity;}
    function days(){
      const a=new Map();
      for(const g of read().games.values()){const day=when(g.start,opts().zone,'day');a.set(day,Math.min(g.start,a.get(day)||Infinity));}
      return Array.from(a).sort((x,y)=>x[1]-y[1]).map(([l])=>[l,l]);
    }
    function head(){
      const p=S.panel,ff=f(),s=read(),games=wantsGames(),changes=p==='changes',pick=p==='pickem';
      const n=Object.keys(ff).filter(k=>!['query','sort'].includes(k)&&ff[k]!==flat()[k]).length+(excluded.size?1:0);
      const hasPin=cfg().books.pinnacle?.known&&s.books.has('pinnacle')&&!excluded.has('pinnacle');
      if(!hasPin&&basis==='pinnacle'){basis='next';cache=null;}
      if(pick&&!modeSet&&s.groups.length){
        const apps=catalog().apps;
        shop=apps.length>0&&!apps.some(([book])=>cfg().plans.some(x=>x.book===book&&x.verified!==false));
        modeSet=true;
      }
      if(shopping()&&ff.book&&!catalog().apps.some(([book])=>book===ff.book))ff.book='';
      const extra=p==='odds'?tabs('scope',[['props','Players'],['games','Games']],scope,'Price type'):
        p==='outliers'?select('basis',[['lines','App lines'],['next','Next price'],['fair','Fair consensus'],...(hasPin?[['pinnacle','Pinnacle']]:[])],basis,'Compare against'):
        p==='arbs'?button('limits',icon('sliders')+e(money(amount(total)/100))+' budget','Budget and limits','','pgd-soft'):
        shopping()?select('app-list',[['','All apps'],...catalog().apps],ff.book,'Pick’em app','pgd-plan'):
        pick?select('plan',S.cfg.plans.map(r=>[planId(r),(r.book==='prizepicks'?'PrizePicks':'Underdog')+' · '+r.n+' '+legible(r.type)]),plan,'Entry payout','pgd-plan'):'';
      const jump=p==='outliers'?button(byLine()?'next-basis':'line-gaps',byLine()?'Prices':'App lines',byLine()?'Compare sportsbook prices':'Compare standard lines across apps','','pgd-soft'):'';
      let controls=(pick?'<div class="pgd-shop-tabs">'+tabs('pick-mode',[['plans','Entry plans'],['shop','All apps']],shop?'shop':'plans','Pick’em comparison')+'</div>':'')+
        '<div class="pgd-controls">'+extra+jump+search('q',ff.query,games?'Search games or books':changes?'Search changes':'Player, team or stat')+
        (!games&&!changes?toggle('filter',icon('gear')+'Filters'+(n?' · '+n:''),S.pop==='filters','Show filters'):'')+
        (!changes&&!games?toggle('saved',icon('star',17,ff.saved),ff.saved,'Show pinned lines','','pgd-icon'):'')+
        (shopping()?toggle('worksheet',icon('pickem')+'Payout '+manual.length,sheetOpen,'Payout worksheet','','pgd-soft'):
         pick?button('ticket',icon('pickem')+'Entry '+ticket.length,'Compare an entry','','pgd-soft'):'')+'</div>';
      if(S.pop==='filters')controls+=drawerFilters(ff);
      if(S.pop==='limits'&&p==='arbs')controls+=limits();
      if(pick)controls+=shop?(sheetOpen?worksheet():''):pickSettings()+spotlight(ff);
      if(!games&&!changes)controls+=quick(ff);
      return controls;
    }
    function quick(ff){
      const p=S.panel,s=read();
      const stats=Array.from(s.stats).sort((a,b)=>alpha(a[1],b[1]));
      const sortBy=shopping()?['apps','Apps']:p==='odds'?['sources','Books']:p==='arbs'?['profit','Net difference']:p==='outliers'?['edge',byLine()?'Line gap':'Gap']:['edge','Edge'];
      return '<div class="pgd-mini-tools">'+select('stat',[['','All stats'],...stats],ff.stat,'Stat')+select('day',[['','Dates'],...days()],ff.day,'Event date')+
        select('sort',[sortBy,['new','Latest'],['start','Start'],['name','A to Z'],['game','Game']],ff.sort||sortBy[0],'Sort lines','pgd-sort')+
        (ff.query||ff.game||ff.day||ff.stat||ff.saved||ff.period||ff.book||ff.side||ff.line!=='all'||ff.min!=='0'||excluded.size||ff.window!=='0'||ff.gapTime!=='0'||ff.minCash?button('reset','Reset','Clear filters','','pgd-text'):'')+'</div>';
    }
    function limits(){
      const books=Array.from(read().books).filter(([b])=>cfg().books[b]?.arb);
      return '<section class="pgd-card pgd-settings"><div class="pgd-line"><h3>Split calculator</h3>'+button('limits',icon('close'),'Close limits','','pgd-icon')+'</div><div class="pgd-settings-grid">'+
        moneyInput('amount',total,'Combined budget ($)')+field('Minimum increment',select('step',[['1','$0.01'],['50','$0.50'],['100','$1.00'],['500','$5.00']],step,'Stake increment'))+
        books.map(([b,label])=>moneyInput('cap_'+b,caps[b]??'',label+' limit ($)','placeholder="No limit"')).join('')+
        '</div><p class="pgd-note">Limits apply to both books. The split rounds down to the selected increment, then checks the lower payout to the cent.</p>'+calculator()+'</section>';
    }
    function calculator(){
      const [left,right]=manualOdds.map(v=>calc.manual(v,manualFormat));
      const ceiling=manualCaps.map(v=>v===''?Infinity:amount(v));
      const res=left&&right&&w.ScoutPricing.split(amount(total),left,right,...ceiling,Number(step));
      const price=(key,v,label)=>field(label,input(key,v,label,'type="text" autocomplete="off" maxlength="10" '+(manualFormat==='decimal'?'inputmode="decimal" placeholder="Decimal"':'placeholder="American"')));
      return '<div class="pgd-manual"><div class="pgd-line"><h3>Test your own prices</h3>'+
        tabs('manual-type',[['decimal','Decimal'],['us','American']],manualFormat,'Entered price format')+'</div>'+
        '<div class="pgd-settings-grid">'+price('manual0',manualOdds[0],'Over price')+price('manual1',manualOdds[1],'Under price')+
        moneyInput('manualCap0',manualCaps[0],'Over limit ($)','placeholder="No limit"')+moneyInput('manualCap1',manualCaps[1],'Under limit ($)','placeholder="No limit"')+'</div>'+
        (res?'<div class="pgd-breakdown">'+mini('Over',money(res.a/100,2))+mini('Under',money(res.b/100,2))+
        mini('Lower net',money(res.floor/100,2),positive(res.floor))+'</div><p class="pgd-note">Over return '+money(res.ra/100,2)+
        '. Under return '+money(res.rb/100,2)+'. Unused '+money(res.spare/100,2)+'.</p>':
        manualOdds.some(Boolean)?'<p class="pgd-warn">Check both prices, limits and the combined budget.</p>':'')+
        '<p class="pgd-note">Manual scenario only. Requires the same line with matching rules. Pushes, voids and fees can change the return.</p></div>';
    }
    function watchList(){
      if(!watchRows.length)return '';
      return '<section class="pgd-card pgd-proximity pgd-watch"><div class="pgd-line"><h3>Watch prices</h3>'+button('refresh',icon('refresh',15)+' Refresh','Refresh current prices','','pgd-soft')+'</div>'+
        '<p class="pgd-note">One or both books were checked over '+num(cfg().arbMs/60000,0)+' minutes ago. These lines stay out of arbitrage until both prices refresh.</p>'+
        watchRows.map(({g,r},i)=>button('watch-row','<span class="pgd-line"><b>'+e(g.name)+'</b><strong>'+short(g.line)+' '+e(subtitle(g))+'</strong></span>'+
          [r.left,r.right].map(q=>'<span class="pgd-line"><span>'+bookmaker(q)+' <small>'+e(ago(cfg().now,q.seen))+'</small></span><span>'+e(priced(q.over))+' / '+e(priced(q.under))+'</span></span>').join(''),
          'View both prices for '+g.name+' at '+short(g.line),i,'pgd-target')).join('')+
        '<p class="pgd-note">Over / Under · last checked by each book</p></section>';
    }
    function targetList(){
      const ff=f();
      if(monitorTotal)return '<div class="pgd-card pgd-proximity"><h2>Checking '+monitorTotal+' '+(monitorTotal===1?'pair':'pairs')+'</h2>'+
        '<p class="pgd-note">Waiting for another successful check at least '+num(Number(ff.gapTime)/1000,0)+' seconds apart. Any price change or expiry restarts the count.</p>'+
        button('refresh','Check again','','','pgd-soft')+'</div>';
      if(!targets.length)return '';
      return '<section class="pgd-card pgd-proximity"><div class="pgd-line"><h3>Closest to break-even</h3>'+pill('Price targets')+'</div>'+
        '<p class="pgd-note">No gap at these prices. Each target is the Under return needed if the Over stays put, before limits and rounding.</p>'+
        targets.map(({g,r},i)=>button('target','<span class="pgd-line"><b>'+e(g.name)+'</b><strong>'+short(g.line)+' '+e(subtitle(g))+'</strong></span>'+
          '<span class="pgd-line"><span>'+bookmaker(r.over)+' Over</span><b>'+e(priced(r.over.over))+'</b></span>'+
          '<span class="pgd-line"><span>'+bookmaker(r.under)+' Under</span><b>'+e(priced(r.under.under))+'</b></span>'+
          '<span class="pgd-line"><span>Under target · decimal</span><b>'+num(r.target,3)+' '+icon('go',14)+'</b></span>',
          'See prices for '+g.name+' '+short(g.line)+' '+subtitle(g),i,'pgd-target')).join('')+'</section>';
    }
    function drawerFilters(ff){
      const s=read(),p=S.panel;
      const periods=new Map(s.groups.map(g=>[g.period,g.periodLabel]));
      const games=[...s.games.values()].sort((a,b)=>a.start-b.start).map(g=>[g.id,g.label+' · '+fmtDate(g.start)]);
      const books=shopping()?catalog().apps:Array.from(s.books).sort((a,b)=>alpha(a[1],b[1]));
      const sel=(k,l,opts)=>field(l,select(k,opts,ff[k],l));
      return '<section class="pgd-card pgd-settings"><div class="pgd-line"><h3>Refine results</h3><div>'+button('reset','Reset','','','pgd-text')+button('filter',icon('close'),'Close filters','','pgd-icon')+'</div></div><div class="pgd-settings-grid">'+
        (p==='arbs'?sel('gapTime','Confirmed across checks',[['0','Latest check'],['15000','15 seconds apart'],['60000','1 minute apart']])+
          moneyInput('minCash',ff.minCash,'Minimum net ($)','placeholder="Any positive"'):'')+
        sel('game','Event',[['','All matchups'],...games])+sel('period','Period',[['','All periods'],...periods])+
        (byLine()?'':sel('line','Line type',[['all','Standard first'],['normal','Standard only'],['alt','Alternates'],['easy','Easier'],['hard','Harder']]))+
        (p!=='pickem'?sel('book','Include this book',[['','Any book'],...books]):'')+
        sel('window','Starts within',[['0','Any time'],['3600','1 hour'],['10800','3 hours'],['21600','6 hours'],['86400','24 hours']])+
        (['outliers','pickem'].includes(p)?sel('side','Side',[['','Either side'],['over','Over'],['under','Under']]):'')+
        (p!=='odds'&&!shopping()?sel('min',p==='arbs'?'Minimum return':byLine()?'Minimum line difference':'Minimum gap',[['0',p==='pickem'?'All lines':'Any positive'],...['0.25','0.5','1','2','3','5','10'].map(v=>[v,v+(p==='arbs'?'%':byLine()?'':' points')])]):'')+
        '</div><div class="pgd-source-toggles"><strong>Books in the comparison</strong>'+books.map(([b,l])=>toggle('book-toggle',logo(b,l)+e(l),!excluded.has(b),l,b)).join('')+'</div>'+
        '<p class="pgd-note">'+(shopping()?'Only available picks from these apps appear.':'Removing a book also removes its vote from market comparisons. Exchange asks stay separate.')+'</p></section>';
    }
    function holdInfo(q,a){
      const s=q.row?.scout||{};
      if(!q.held&&q.side&&a!==q.side)return ['Side','The allocation applies to the opposite side only.'];
      const reasons={
        entry_price:['Payout','This app prices the complete entry. Check the return on your exact picks.'],
        price_pending:['Payout','The final entry return hasn’t been confirmed.'],
        unmatched_forecast:['Forecast','The estimate uses comparable lines. There’s no matching player forecast.'],
        pair_research:['Pair','This combination has no joint player forecast.'],
        model_hold:['Model','The player model held this pick.'],
        model_zero:['Model','The model assigned no stake to this pick.'],
        missing_history:['History','There isn’t enough verified history for this pick.'],
        grade_only:['Grade','The grade describes a probability only.'],
        no_edge:['Price','The price doesn’t clear the model’s break-even point.'],
        push_basis:['Push','The treatment of a push needs to be confirmed.']
      };
      const reason=reasons[s.no_stake];
      const raw=[q.reason,s.stake_reason].find(x=>typeof x==='string'&&x.trim()&&x.length<=190);
      const text=raw?.replace(/^Research only\.\s*/i,'').replace(/\s*Stake 0U\.?$/i,'').replace(/\s*[—–]\s*/g,', ').trim();
      return [reason?.[0]||'Held',reason?.[1]&&s.no_stake!=='model_hold'?reason[1]:text||reason?.[1]||'The current decision assigns no stake to this line.'];
    }
    function payoutFor(p){
      const rate=custom();
      if(rate!==null&&!(rate>1))return {tiers:'<span>Enter more than 1×</span>',be:'N/A'};
      if(rate!==null)return {tiers:'<span>Entered <b>'+short(rate)+'×</b></span>',be:pct(Math.pow(rate,-1/p.n))};
      const tiers=Object.entries(p.tiers).map(([m,g])=>'<span>'+e(m==='0'?'All legs':m+' miss'+(m==='1'?'':'es'))+' <b>'+short(g)+'×</b></span>').join('');
      return {tiers,be:pct(p.be)};
    }
    function pickSettings(){
      const p=choosePlan();if(!p)return '';
      const {tiers,be}=payoutFor(p);
      return '<div class="pgd-pricebar">'+tabs('source',[['model','Model'],['market','Market']],type,'Probability source')+
        '<div class="pgd-tiers">'+tiers+'</div>'+
        (p.type==='flex'?'':moneyInput('gross',gross,'Actual return ×','placeholder="Optional"'))+
        mini('Per leg to break even',be,'is-accent')+'</div>'+
        (showTicket?ticketView(p):'');
    }
    function ticketSummary(p){
      const t=ticket.map(l=>({q:l.q,side:l.side,source:type,f:reference(filtered(l.g)),event:l.g.event,player:l.g.sport+'|'+l.g.player}));
      const ready=ticket.length===p.n,proof=ready?entry.ticket(t,p,cfg(),custom()):null;
      const held=ticket.some(l=>l.q.held||l.q.side&&l.side!==l.q.side);
      const study=ready&&proof?.why?entry.study(t,p,cfg(),custom()):null;
      const facts=study?'<div class="pgd-study"><div class="pgd-line"><b>All picks hit</b><b>'+pct(study.allHit)+'</b></div>'+
        (study.target!=null?'<div class="pgd-line"><span>Break-even return</span><b>'+num(study.target,2)+'×</b></div>':'')+
        (study.payouts?study.payouts.map(r=>'<div class="pgd-line"><span>'+e(custom()===null?'Plan':'Entered')+' · '+(r.losses===0?'All hit':r.losses+' miss'+(r.losses===1?'':'es')+' · '+pct(r.chance))+'</span><b>'+short(r.gross)+'×</b></div>').join(''):
         '<p class="pgd-note">'+(p.type==='flex'?'This entry needs an adjusted payout for every tier.':'Enter the full return shown by the app.')+'</p>')+'</div>':'';
      if(proof)remember(proof.until);
      const message=study?(held?'Payout comparison only. '+(window.scoutSize?.on()?'':'Held picks stay at 0U.'):'Comparison only. Confirm the final payout.'):ready?(proof?.why||(!proof?'A leg expired. Check the current entry.':'')):'Select '+(p.n-ticket.length)+' more '+(p.n-ticket.length===1?'line':'lines')+' from different games.';
      return facts+(message?'<p class="pgd-note">'+e(message)+'</p>':'<div class="pgd-breakdown">'+mini('All hit',pct(proof.allWin))+mini('Return per $1',money(proof.expectedReturn,3))+mini('Modeled ROI',sign(100*proof.roi)+'%',positive(proof.roi))+'</div>');
    }
    function ticketView(p){
      return '<article class="pgd-ticket pgd-card"><div class="pgd-line"><h3>Entry check · '+ticket.length+' of '+p.n+'</h3>'+button('ticket',icon('close'),'Close entry','','pgd-icon')+'</div>'+
        ticket.map((l,i)=>'<div class="pgd-line"><span><b>'+e(l.g.name)+'</b> · '+sideName(l.side)+' '+short(l.g.line)+' '+e(subtitle(l.g))+'</span>'+button('remove',icon('close'),'Remove '+l.g.name,i,'pgd-icon')+'</div>').join('')+
        '<div class="pgd-entry-summary" aria-live="polite">'+ticketSummary(p)+'</div>'+
        '<p class="pgd-note">Calculations assume independent results and no pushes or voids. Use the actual total return from the app, including your entry. This check does not place an entry.</p></article>';
    }
    function identity(g,q,side){
      const {offer,event,market}=q.row;
      return JSON.stringify([g.id,g.pid,q.id,q.revision,side,q.over,q.under,q.variant,q.promo,q.held,
        q.side,q.pOver,q.pUnder,q.push,q.multiplierOver,q.multiplierUnder,offer.price_kind,offer[side],
        market,offer.settlement,offer.settlement_rule,offer.rules,event.teams]);
    }
    function catalog(){
      if(appIndex&&appIndex.data===read()&&appIndex.until>cfg().now)return appIndex;
      const books=new Map(),lines=new Map();
      let until=read().expires;
      for(const g of read().groups){
        for(const q of g.quotes){
          if(q.kind!=='pickem')continue;
          const over=entry.listing(g,q,'over',cfg()),under=entry.listing(g,q,'under',cfg());
          if(!over&&!under)continue;
          until=Math.min(until,over?.until??Infinity,under?.until??Infinity);
          books.set(q.book,q.label);
          if(!lines.has(g.id))lines.set(g.id,[]);
          lines.get(g.id).push({q,over,under});
        }
      }
      const apps=[...books].sort((a,b)=>alpha(a[1],b[1]));
      appIndex={data:read(),until,apps,lines};
      return appIndex;
    }
    const tierName=(n,i)=>!i?'All hit':i===n?'All miss':i===1?'1 miss':i+' misses';
    const tierLabel=n=>Number(n.toFixed(4))+'×';
    // Reuse the strict standard-line comparator. The literal threshold
    // is the only advantage inferred here, never price, edge or funding.
    function spotlight(ff){
      spot=null;
      if(showTicket||S.pop||Object.keys(ff).some(k=>k!=='sort'&&ff[k]!==flat()[k]))return '';
      const index=catalog(),omit=JSON.stringify([...excluded]);
      if(index.omit!==omit){
        index.omit=omit;
        const data=read(),groups=excluded.size?data.groups.map(filtered):data.groups;
        index.gaps=w.PGDeskGaps.rows({sport:data.sport,groups,now:data.now},cfg().now);
      }
      spot=index.gaps.find(d=>d.until>cfg().now&&[d.better,d.other].every(x=>
        index.lines.get(x.g.id)?.some(a=>a.q===x.q&&a[d.side])));
      if(!spot)return '';
      remember(Math.min(spot.until,index.until));
      const ordered=[spot.better,spot.other].sort((a,b)=>a.line-b.line);
      const pair=ordered.map(x=>'<span>'+bookmaker(x.q)+'<b>'+short(x.line)+'</b></span>').join('');
      const body='<span class="pgd-spot-label"><b>'+e(spot.name)+'</b><small>'+e(subtitle(spot.better.g))+'</small></span>'+
        '<span class="pgd-spot-pair">'+pair+'</span><span class="pgd-spot-gap">'+short(spot.gap)+' apart '+icon('go',14)+'</span>';
      return button('auto-shop',body,'Compare '+spot.name+' across apps','','pgd-spot');
    }
    function results(){
      const n=manual.length;
      if(n<2)return '<p class="pgd-note">Choose '+(n?'one more pick from a different game.':'two to eight picks from different games on one app.')+'</p>';
      const size=kind==='flex'?n+1:1;
      const values=Array.from({length:size},(_,i)=>returns[i]||'');
      const proof=entry.scenario(manual,cfg(),kind,values);
      if(!proof){
        const incomplete=values.some(x=>!x);
        const hint=kind==='straight'?'Enter the complete return above 1×.':'Enter all tiers from highest to lowest, including 0 for unpaid outcomes.';
        return '<p class="'+(incomplete?'pgd-note':'pgd-warn')+'">'+hint+
          (manual[0].q.book==='sleeper'?' Sleeper returns are capped at 100×.':'')+'</p>';
      }
      remember(proof.until);
      const chance=proof.outcomes?mini('All hit · Model',pct(proof.outcomes[0])):'';
      return '<div class="pgd-shop-summary">'+mini('Break-even per pick',pct(proof.threshold),'is-accent')+chance+'</div>'+
        '<p class="pgd-note">Break-even assumes equal chances per pick. All results assume independent games with no ties or voids.'+
        (proof.outcomes?'':' This worksheet has no complete set of model chances.')+'</p>';
    }
    function worksheet(){
      const n=manual.length,flex=kind==='flex',app=manual[0]?.q;
      const fieldCount=flex?n+1:1;
      const body=manual.map(({g,q,side},i)=>'<div class="pgd-line"><span><b>'+e(g.name)+'</b> · '+sideName(side)+' '+
        short(g.line)+' '+e(subtitle(g))+'<small>'+e(g.game)+(q.held||q.side&&q.side!==side?(window.scoutSize?.on()?'':' · 0U'):'')+'</small></span>'+
        button('sheet-drop',icon('close'),'Remove '+g.name,i,'pgd-icon')+'</div>').join('');
      return '<article class="pgd-card pgd-ticket pgd-worksheet"><div class="pgd-line"><h3>Payout worksheet</h3>'+
        button('worksheet',icon('close'),'Close worksheet','','pgd-icon')+'</div>'+
        (app?'<div class="pgd-line">'+bookmaker(app)+button('sheet-clear','Clear','Clear worksheet','','pgd-text')+'</div>':'')+
        body+(n<2?'':'<div class="pgd-shop-mode">'+tabs('schedule',[['straight','All must hit'],['flex','Flex tiers']],kind,'Payout format')+'</div>'+
          '<p class="pgd-note">Copy the final return from '+e(app.label)+' for these '+n+' picks. Include the original entry.</p>'+
          '<div class="pgd-tier-inputs">'+Array.from({length:fieldCount},(_,i)=>
            moneyInput('tier'+i,returns[i]||'',tierName(n,i)+' ×','autocomplete="off"')).join('')+'</div>')+
        '<div class="pgd-user-return" aria-live="polite">'+results()+'</div>'+
        '<p class="pgd-note">Manual comparison only. '+(window.scoutSize?.on()?'':'Held picks stay at 0U. ')+'This adds nothing to a slip.</p></article>';
    }
    function shopDetail(r,list){
      const g=r.g;
      const rows=r.apps.map(({q,over,under},i)=>{
        const pick=(side,proof)=>{
          if(!proof)return '<span class="pgd-unlisted">Closed</span>';
          const text=sideName(side)+(proof.implied!=null?' '+pct(proof.implied):proof.modifier!=null?' '+tierLabel(proof.modifier):'');
          if(!proof.canStudy)return '<span class="pgd-unlisted">'+e(text)+'</span>';
          const selected=manual.some(l=>l.q.id===q.id&&l.g.id===g.id&&l.side===side);
          return toggle('sheet-pick',(selected?icon('check',14):'')+e(text),selected,
            (selected?'Remove ':'Check ')+q.label+' '+text+' for '+g.name,i+'|'+side,'pgd-soft');
        };
        const status=[q.promo?'Promo':legible(q.variant),ago(now(),q.seen),q.held&&!window.scoutSize?.on()?'0U':''].filter(Boolean).join(' · ');
        return '<div class="pgd-app-offer"><div class="pgd-line">'+bookmaker(q)+'<small>'+e(status)+'</small></div>'+
          '<div class="pgd-app-sides">'+pick('over',over)+pick('under',under)+'</div>'+
          (q.book==='splash'?'<small>Splash implied chance · App quote only</small>':
            over?.canStudy||under?.canStudy?'':'<small>Available line only. Check the contest terms in the app.</small>')+'</div>';
      }).join('');
      ladderItems=list.filter(x=>x.g.event===g.event&&x.g.start===g.start&&x.g.player===g.player&&
        x.g.pid===g.pid&&x.g.period===g.period&&x.g.stat===g.stat).sort((a,b)=>a.g.line-b.g.line);
      const gaps=ladderItems.length<2?[]:w.PGDeskGaps.rows({sport:S.sport,now:read().now,
        groups:ladderItems.map(v=>({...v.g,quotes:v.apps.map(a=>a.q)}))},cfg().now)
        .filter(d=>(!f().side||d.side===f().side)&&[d.better,d.other].every(x=>
          ladderItems.some(v=>v.g.id===x.g.id&&v.apps.some(a=>a.q===x.q&&a[d.side]))));
      const match=!gaps.length?'':'<div class="pgd-shop-compare"><small>Standard lines · threshold only</small>'+gaps.map(d=>{
        remember(d.until);
        const x=d.better,num=ladderItems.findIndex(v=>v.g.id===x.g.id);
        const title=(d.side==='over'?'Lower Over':'Higher Under')+' '+short(x.line);
        const label=title+' on '+x.q.label;
        return button('shop-line','<b>'+e(title)+'</b>'+bookmaker(x.q)+icon('go',13),label,num,'pgd-soft');
      }).join('')+'</div>';
      const more=ladderItems.length<2?'':'<div class="pgd-shop-ladder" data-scroll="shop-lines">'+
        ladderItems.map((v,i)=>{
          const sources=v.apps.length===1?bookmaker(v.apps[0].q):'<small>'+v.apps.length+' apps</small>';
          const title='Show line '+short(v.g.line)+' on '+v.apps.map(a=>a.q.label).join(', ');
          return toggle('shop-line','<b>'+short(v.g.line)+'</b>'+sources,v.g.id===g.id,title,i,'pgd-soft');
        }).join('')+'</div>';
      const pin=toggle('pin',icon('star',19,pins.has(g.id)),pins.has(g.id),'Pin this line','','pgd-icon');
      return '<div class="pgd-line"><div class="pgd-focus-id">'+face(g.sport,g,48)+'<div><h2>'+e(g.name)+'</h2><p>'+e(g.team)+'</p></div></div>'+pin+'</div>'+
        '<p class="pgd-fixture">'+e(g.game)+' · '+e(fmtDate(g.start))+'</p><div class="pgd-hero"><div><strong>'+short(g.line)+
        '</strong><span>'+e(g.label)+'<small>'+e(g.periodLabel)+'</small></span></div></div>'+match+more+rows+
        (r.apps.some(x=>x.over?.canStudy||x.under?.canStudy)?
          '<p class="pgd-note">Select an offered side to check a payout. Multipliers belong to individual picks. Final payouts and settlement can differ by app.</p>':'');
    }
    function pickForSheet(key){
      const [where,side]=key.split('|'),g=selected?.g,q=selected?.apps?.[Number(where)]?.q;
      if(!g||!q||!entry.listing(g,q,side,{...cfg(),now:now()})?.canStudy)return;
      const index=manual.findIndex(l=>l.q.id===q.id&&l.side===side&&l.g.id===g.id);
      if(index>=0)manual.splice(index,1);
      else{
        if(manual.length>=8){notify('Remove a pick before adding another.');return;}
        if(manual.length&&manual[0].q.book!==q.book){notify('Choose picks from '+manual[0].q.label+' or clear the worksheet.');return;}
        if(manual.some(l=>l.g.event===g.event||l.g.player===g.player||l.g.pid===g.pid)){notify('Choose a different player and game.');return;}
        manual.push({q,g,side,identity:identity(g,q,side)});
      }
      returns=[];sheetOpen=true;S.panelOpen=false;draw();
      const box=document.querySelector('#v3-tool-section .pgd-worksheet');
      if(box)box.scrollIntoView({block:'center',inline:'nearest'});
    }
    const lineOk=(q,choice)=>choice==='all'||(choice==='normal'?q.variant==='standard':choice==='alt'?q.variant!=='standard':choice==='easy'?['goblin','easier'].includes(q.variant):['demon','harder'].includes(q.variant));
    function quoteSet(g,ff){
      let v=filtered(g);
      if(ff.line!=='all')v={...v,quotes:v.quotes.filter(q=>lineOk(q,ff.line))};
      if(!v.quotes.length||ff.book&&!v.quotes.some(q=>q.book===ff.book))return null;
      return v;
    }
    function rankRows(){
      const ff=f(),p=S.panel,t=cfg().now,m=Number(ff.min)/100;
      const cacheKey=JSON.stringify([p,ff,[...excluded],basis,total,step,caps,opts().method,opts().zone,plan,gross,type,near,shop]);
      if(cache?.key===cacheKey&&cache.until>t){remember(cache.until);return cache.rows;}
      let rows=[];
      targets=[];watchRows=[];monitorTotal=0;
      const params={total:amount(total),step:Number(step),caps:Object.fromEntries(Object.entries(caps).filter(([,v])=>v!=='').map(([k,v])=>[k,amount(v)]))};
      const keys=ff.query.toLowerCase().trim().split(/\s+/),choice=choosePlan();
      const users=ff.day?new Set([...read().games.values()].filter(g=>when(g.start,opts().zone,'day')===ff.day).map(g=>g.id)):null;
      const appList=shopping()?catalog():null;
      let end=Math.min(read().expires,appList?.until??Infinity);
      if(byLine()){
        rows=differences.rows(read(),t,excluded,{...ff,saved:ff.saved?pins:null},users,x=>{end=Math.min(end,x);});
      }else for(const raw of read().groups){
        if(ff.saved&&!pins.has(raw.id)||ff.stat&&ff.stat!==raw.stat||ff.period&&ff.period!==raw.period||ff.game&&ff.game!==raw.event||
           users&&!users.has(raw.event)||!keys.every(k=>raw.text.includes(k)))continue;
        if(ff.window!=='0'&&raw.start-t>Number(ff.window)*1000){end=Math.min(end,raw.start-Number(ff.window)*1000);continue;}
        const g=quoteSet(raw,ff);if(!g)continue;
        const std=g.quotes.some(q=>q.variant==='standard');
        const base={g,key:g.id,std,score:g.quotes.length};
        if(appList){
          const offers=appList.lines.get(g.id);
          if(!offers)continue;
          const apps=offers.filter(x=>g.quotes.includes(x.q)&&(!ff.book||x.q.book===ff.book)&&(!ff.side||x[ff.side]));
          if(apps.length)rows.push({...base,apps,std:apps.some(x=>x.q.variant==='standard'),score:apps.length,
            seen:Math.max(...apps.map(x=>x.q.seen))});
        }else if(p==='odds'){
          const over=best(g,'over'),under=best(g,'under');
          rows.push({...base,over,under,score:(over?3:0)+(under?3:0)+g.quotes.length});
        }else if(p==='arbs'){
          const list=calc.pairs(g,cfg(),params);
          const net=ff.minCash===''?0:amount(ff.minCash);
          if(!list.length&&!m&&!net&&!ff.book){
            const target=calc.targets(g,cfg());
            if(target)targets.push({g,r:target});
            else if(!cfg().receipts?.pending){
              const r=calc.watchPair(g,cfg());
              if(r)watchRows.push({g,r,std});
            }
          }
          for(const r of list){
            if(net==null||r.profitCents<net||r.roi+1e-10<m||ff.book&&r.over.book!==ff.book&&r.under.book!==ff.book)continue;
            end=Math.min(end,r.until);
            rows.push({...base,r,score:r.roi,key:g.id+'|'+r.over.book+'|'+r.under.book});
          }
        }else if(p==='outliers'){
          const list=calc.outliers(g,cfg(),{basis,method:opts().method});
          for(const r of list){
            if(r.edge+1e-10<m||ff.book&&r.quote.book!==ff.book||ff.side&&ff.side!==r.side||cfg().books[r.quote.book]?.compareOnly)continue;
            end=Math.min(end,r.until);
            rows.push({...base,r,score:r.edge,key:g.id+'|'+r.quote.book+'|'+r.side});
          }
        }else if(p==='pickem'&&choice){
          const q=g.quotes.find(q=>q.book===choice.book&&q.kind==='pickem');
          if(!q)continue;
          const fair=reference(g);if(fair)end=Math.min(end,fair.until);
          const res=[];
          for(const a of arr){
            if(ff.side&&ff.side!==a)continue;
            // One member-entered total is specific to their complete set of picks.
            const ev=entry.evaluate(q,a,choice,type,cfg(),fair);
            if(!ev||m>0&&(!finite(ev.edge)||ev.edge<m))continue;
            end=Math.min(end,ev.until);
            const prob=type==='market'?fair?.[a]:a==='over'?q.pOver:q.pUnder;
            res.push({...base,key:legKey(g,q,a),std:q.variant==='standard',q,a,fair,ev,prob,score:ev.edge??(-2+(prob??-1))});
          }
          res.sort((a,b)=>b.score-a.score);
          if(res.length)rows.push({...res[0],other:res[1]});
        }
      }
      if(p==='arbs'){
        sightings.update(rows,read().now);
        const confirmed=rows.filter(v=>v.observed>=Number(ff.gapTime));
        monitorTotal=rows.length-confirmed.length;
        rows=confirmed;
        watchRows.sort((a,b)=>Number(b.std)-Number(a.std)||b.r.seen-a.r.seen||a.g.start-b.g.start||alpha(a.g.name,b.g.name));
        const shown=new Set(),shortlist=[];
        for(const x of watchRows)if(!shown.has(x.g.player)){
          shown.add(x.g.player);shortlist.push(x);
          if(shortlist.length===3)break;
        }
        watchRows=shortlist;
        targets=targets.sort((a,b)=>a.r.excess-b.r.excess||a.g.start-b.g.start).slice(0,3);
      }
      // Recalculate when any voting price expires, even if it was a losing quote.
      if(!appList&&!byLine()&&['arbs','outliers','pickem'].includes(p)){
        const ttl=p==='arbs'?cfg().arbMs:cfg().fairMs;
        for(const g of read().groups)for(const q of g.quotes)if(q.kind==='book'&&q.seen+ttl>t)end=Math.min(end,q.seen+ttl);
      }
      rows.sort((a,b)=>{
        let primary=0;
        if(ff.sort==='game')primary=a.g.start-b.g.start||alpha(a.g.game,b.g.game);
        else if(ff.sort==='name')primary=alpha(a.g.name,b.g.name);
        else if(ff.sort==='start')primary=a.g.start-b.g.start;
        else if(ff.sort==='new')primary=(b.seen??b.g.seen)-(a.seen??a.g.seen);
        return primary||Number(b.std)-Number(a.std)||b.score-a.score||a.g.start-b.g.start||alpha(a.g.name,b.g.name)||alpha(a.key,b.key);
      });
      // Opening the highlighted pair must leave its actual row visible,
      // even if the natural rank lies beyond the first page of results.
      if(appList&&raised){
        const at=rows.findIndex(v=>v.key===raised);
        if(at>0)rows.unshift(rows.splice(at,1)[0]);
      }
      cache={key:cacheKey,rows,until:end};remember(end);return rows;
    }

    function person(g){
      return '<span class="pgd-person">'+face(S.sport,g)+'<span><b>'+e(g.name)+'</b><small>'+e(g.game)+'</small><span class="pgd-stat">'+e(subtitle(g))+'</span></span></span>';
    }
    function pairLabel(q,key){
      if(q.kind==='pickem'){
        if(q.book==='splash'){
          const value=key==='over'?q.sourceOver:q.sourceUnder;
          return q[key]&&finite(value)?pct(value):'Closed';
        }
        const mult=key==='over'?q.multiplierOver:q.multiplierUnder;
        return q[key]?(q.book!=='dabble'&&finite(mult)&&mult!==1?short(mult)+'×':sideName(key)):'Closed';
      }
      if(!finite(q[key]))return 'Closed';
      return q.kind==='exchange'?short(q[key]*100)+'¢':priced(q[key]);
    }
    function row(v,i){
      if(v.diff)return differences.row(v,i,selected,person);
      const {g,r,q,a,prob,ev}=v,p=S.panel;
      const cell=(value,caption='',cls='')=>'<span class="pgd-cell '+cls+'"><b>'+value+'</b>'+(caption?'<small>'+caption+'</small>':'')+'</span>';
      const bestCell=(side,q)=>q?cell(logo(q.book,q.label)+e(priced(q[side])),e(q.label)):'';
      let right='';
      if(v.apps){
        const icons=v.apps.slice(0,3).map(x=>logo(x.q.book,x.q.label)).join('');
        const available=v.apps.some(x=>x.over)&&v.apps.some(x=>x.under)?'Over & Under':v.apps.some(x=>x.over)?'Over only':'Under only';
        right='<span class="pgd-shop-brands">'+icons+'</span>'+cell(e(available),'','pgd-count')+
          cell(num(v.apps.length,0),v.apps.length===1?'App':'Apps');
      }else if(p==='odds'){
        const first=g.quotes[0],other=g.quotes.filter(x=>x!==first);
        if(v.over||v.under)right=(bestCell('over',v.over)||cell('None'))+(bestCell('under',v.under)||cell('None'));
        else if(first.kind==='exchange')right=cell(logo(first.book,first.label)+e(pairLabel(first,'over')),e(first.label))+cell(e(pairLabel(first,'under')),'Ask');
        else right='<span class="pgd-wide-cell">'+bookmaker(first)+'<small>'+e(first.variant==='standard'?'Standard':legible(first.variant))+' · '+(first.over&&first.under?'Both sides':first.over?'Over only':'Under only')+'</small></span>';
        right+=cell(e(num(g.quotes.length,0)),'','pgd-count');
      }else if(p==='arbs'){
        right=bestCell('over',r.over)+bestCell('under',r.under)+cell(e(money(r.profitCents/100,2)),e(pct(r.roi,2)),'is-good');
      }else if(p==='outliers'){
        right=cell(e(arrow(r.side)+' '+priced(r.quote[r.side])),e(r.quote.label))+cell(e(pct(r.reference)),basis==='next'?'Next price':'No vig','pgd-count')+
          cell(e(fmtMove(r.edge,2)),e(sideName(r.side)),'is-good');
      }else{
        right=(finite(prob)?cell(e(arrow(a)+' '+pct(prob)),e(sideName(a))):cell('No match',type==='model'?'Model':'Market'))+
          cell(finite(ev.be)?e(pct(ev.be)):'N/A',type==='model'?'Model':'Market','pgd-count')+
          (finite(ev.edge)?cell(e(fmtMove(ev.edge)),e(q.label),positive(ev.edge)):
            q.held||q.side&&a!==q.side?cell(window.scoutSize?.on()?'View':'0U'):!finite(prob)?cell('No price','Compare'):cell('View','Terms'));
      }
      const line=cell(e(short(g.line)),!v.std?'Alt':'','pgd-mark');
      const model=p==='odds'&&modelFor(g);
      const grade=p==='odds'?'<span class="pgd-forecast">'+(model?'<b>'+e(finite(model.mean)?short(Math.round(model.mean*100)/100):'Price only')+'</b>'+
        (hasChance(model)?'<span class="pgd-likelihood"><i style="left:'+Number(((model.pOver??model.pUnder)*100).toFixed(2))+'%"></i></span><span>'+pct(model.pOver??model.pUnder)+(finite(model.pOver)?' Over':' Under')+'</span>':''):'<small>Price only</small>')+'</span>':'';
      const block=person(g)+grade+line+right+icon('go',14);
      return '<div class="pgd-market-row'+(v===selected?' is-selected':'')+'">'+button('row',block,'Compare '+g.name+' '+short(g.line)+' '+subtitle(g),i,'pgd-market-grid')+'</div>';
    }
    function summary(r,list){
      const {g}=r;
      if(r.apps)return shopDetail(r,list);
      if(r.diff)return differences.detail(r,toggle('pin',icon('star',19,pins.has(g.id)),pins.has(g.id),'Pin this line','','pgd-icon'),fmtDate);
      const stamp=q=>'<small>'+e(q.unconfirmed?'Board only':ago(now(),q.seen))+'</small>';
      const eligible=g.quotes.filter(q=>q.kind==='book'&&finite(q.over)&&finite(q.under)&&cfg().books[q.book]?.known).length;
      const quotes=g.quotes.filter(q=>!q.extra&&finite(q.mean));
      const prefer=r.q||r.r?.quote||modelFor(g)||g.quotes[0];
      const player=prefer?.row?.player||g;
      const score=finite(prefer?.mean)||hasChance(prefer)?prefer:r.q||r.r?.quote?null:quotes[0],fair=reference(g);
      if(fair)remember(fair.until);
      const over=best(g,'over'),under=best(g,'under');
      const sides=q=>arr.map(k=>'<strong class="'+(q===(k==='over'?over:under)?'is-good':'')+'">'+e(pairLabel(q,k))+'</strong>').join('');
      const quoteTable=(set,title,h1,h2,note='')=>{
        const a=g.quotes.filter(q=>q.kind===set);
        if(!a.length)return '';
        return '<div class="pgd-prices"><div class="pgd-price"><b>'+e(title)+'</b><span>'+e(h1)+'</span><span>'+e(h2)+'</span></div>'+
          a.map(q=>'<div class="pgd-price"><div>'+bookmaker(q)+stamp(q)+(q.book==='splash'?'<small>App implied chance</small>':'')+(q.moved!=null?'<small>From '+short(q.moved)+'</small>':'')+
            (q.variant!=='standard'?'<small>'+e(legible(q.variant))+'</small>':'')+
            (cfg().books[q.book]?.compareOnly&&set==='book'?'<small>Reference only</small>':'')+'</div>'+sides(q)+'</div>').join('')+
          (note?'<p class="pgd-note">'+note+'</p>':'')+'</div>';
      };
      const quoteInfo=(q,label,prob,cls='')=>{
        const n=finite(prob)?Math.min(100,Math.max(0,100*prob)):null;
        return n==null?'':'<div class="pgd-bar-row '+cls+'"><span>'+e(label)+'</span><span class="pgd-track"><i style="width:'+n+'%"></i></span><b>'+pct(prob)+'</b></div>';
      };
      const models=score&&(finite(score.mean)||hasChance(score));
      const note=score?.push>0?'Ties excluded · '+pct(score.push)+' push chance.':'Probabilities exclude ties.';
      const side=r.a||r.r?.side||(S.panel==='odds'?priceSide||score?.modelSideOnly||'over':'over');
      const sideNav=S.panel==='odds'?tabs('price-side',[['over','Over'],['under','Under']],side,'Compare probability and history'):'<h3>'+sideName(side)+' '+short(g.line)+'</h3>';
      const chart=(hasChance(score)||fair)?'<section class="pgd-prob"><div class="pgd-line">'+sideNav+
        (score?'<small>'+e(score.label)+' line</small>':'')+'</div>'+quoteInfo(score,'Grader',side==='under'?score?.pUnder:score?.pOver)+quoteInfo(null,'Market',fair?.[side],'pgd-warm')+
        '<p class="pgd-note">'+(fair?e(fair.n)+' independent sources. ':'')+note+'</p></section>':'';
      const event=S.panel==='odds'&&!eventLink&&w.PGDeskGames.target(read(),g.event,g.start,cfg().now);
      const eventButton=event&&event.players>1?'<a class="pgd-matchup" href="'+e(event.href)+'">'+num(event.players,0)+' players '+icon('go',12)+'</a>':'';
      const linked=q=>q&&!q.extra&&q.revision&&q.row?.player&&q.row?.state?.kind==='ok'&&!q.row?.exchange_only;
      const target=r.q||r.r?.quote;
      const key=target?(linked(target)?target:null):linked(prefer)?prefer:g.quotes.find(linked);
      const watch=toggle('pin',icon('star',19,pins.has(g.id)),pins.has(g.id),'Pin this line','','pgd-icon');
      return '<div class="pgd-line"><div class="pgd-focus-id">'+face(g.sport,g,48)+'<div><h2>'+e(g.name)+'</h2><p>'+e([g.team,player.role].filter(Boolean).join(' · '))+'</p></div></div>'+watch+'</div>'+
        '<p class="pgd-fixture">'+e(g.game)+' · '+e(fmtDate(g.start))+eventButton+'</p>'+
        '<div class="pgd-hero"><div><strong>'+short(g.line)+'</strong><span>'+e(g.label)+'<small>'+e(g.periodLabel)+'</small></span></div>'+
        (models&&finite(score.mean)?mini('Projection',num(score.mean,2),'is-accent'):'')+'</div>'+
        (r.r?(S.panel==='arbs'?pairProof(r.r):priceProof(r.r)):r.q?pickProof(r):'')+chart+ladder(g,list,side)+
        w.PGDeskUI.history(g,prefer,side,cfg().now)+
        quoteTable('book','Sportsbooks','Over','Under')+quoteTable('pickem','Pick’em','Over','Under','Multipliers adjust an entry payout.')+
        quoteTable('exchange','Exchange ask','Over','Under','Quoted cost per $1 before fees. Depth and fills can change.')+
        (key?button('card','Open player research · '+e(key.label)+' '+icon('go',15),'Open '+g.name+' player research on '+key.label,g.quotes.indexOf(key),'pgd-full pgd-soft'):'')+
        callout('How to read this line','<p>Prices here share the same game, player, period, stat and line. The highlighted prices are the highest listed decimal returns on each side among eligible comparisons. A higher return alone does not establish value.</p>'+
          '<p>'+eligible+' two-sided books have known rules. Consensus uses fresh two-sided prices, gives shared feeds one vote and requires two independent sources. A missing comparison leaves the original price visible.</p>'+
          (score?'<p>Projection source · '+e(score.model||'Prop Grader')+' · '+e(score.label)+'. '+(score.held?'This offer remains on hold.':'')+'</p>':''));
    }
    function pairProof(r){
      const leg=(q,a,n)=>'<div class="pgd-line">'+bookmaker(q)+'<span>'+sideName(a)+' '+e(priced(q[a]))+'</span><b>'+money(n/100,2)+'</b></div>';
      return '<section class="pgd-proof"><div class="pgd-line"><b>Stake split</b>'+pill('Matched rules','is-good')+'</div>'+
        leg(r.over,'over',r.overCents)+leg(r.under,'under',r.underCents)+'<div class="pgd-line"><span>Total '+money((r.overCents+r.underCents)/100,2)+'</span><b class="is-good">+'+money(r.profitCents/100,2)+' · '+pct(r.roi,2)+'</b></div>'+
        '<p class="pgd-note">Lower of the two returns, after both stakes. '+(r.conditional?'A tie refunds both stakes for a $0 difference. ':'')+'Check availability, limits and settlement on both books.</p></section>';
    }
    function priceProof(r){
      const peer=basis==='next'&&r.sources.length===1?r.sources[0]:null;
      const delta=peer?(r.quote[r.side]-peer[r.side])*100:0;
      return '<section class="pgd-proof"><div class="pgd-line">'+bookmaker(r.quote)+'<b>'+e(sideName(r.side))+' '+e(priced(r.quote[r.side]))+'</b></div><div class="pgd-breakdown">'+
        mini('Implied',pct(1/r.quote[r.side]))+mini(basis==='next'?'Next price':'Reference',pct(r.reference))+mini('Gap',fmtMove(r.edge,2),'is-good')+'</div>'+
        (peer?'<div class="pgd-line">'+bookmaker(peer)+'<b>'+e(sideName(r.side))+' '+e(priced(peer[r.side]))+'</b></div>'+
         '<p class="pgd-note">Potential return per $100 is '+e(money(delta,2))+' higher at this price.</p><small>'+e(ago(now(),r.quote.seen))+' · '+e(ago(now(),peer.seen))+' respectively</small>':
         '<p class="pgd-note">Fair price removes the margin and excludes this source family. Compared with '+e(r.sources.map(q=>q.label).join(', '))+'.'+(r.conditional?' Excludes ties.':'')+'</p>')+'</section>';
    }
    function pickProof(r){
      const p=choosePlan();
      return '<section class="pgd-proof"><div class="pgd-line">'+bookmaker(r.q)+pill(r.q.held||r.q.side&&r.q.side!==r.a?(window.scoutSize?.on()?'':'0U · ')+holdInfo(r.q,r.a)[0]:legible(p.type))+'</div>'+
        [r,r.other].filter(Boolean).map((x,i)=>{
          const included=ticket.some(l=>l.key===x.key),v=x.ev;
          return '<div class="pgd-line"><b>'+sideName(x.a)+'</b><span>'+pct(x.prob)+'</span><b class="'+positive(v.edge)+'">'+(finite(v.edge)?e(fmtMove(v.edge)):'')+'</b>'+
            (finite(v.chance)?toggle(finite(v.edge)?'add':'study',included?icon('check')+'Added':icon('plus')+(finite(v.edge)?'Compare':'Check'),included,(finite(v.edge)?'Compare ':'Check payout for ')+x.a,i,'pgd-soft'):'')+'</div>';
        }).join('')+
        '<p class="pgd-note">'+e(r.q.held||r.q.side&&r.q.side!==r.a?holdInfo(r.q,r.a)[1]+(window.scoutSize?.on()?'':' The payout check leaves this at 0U.'):r.ev.why||'Gap measures the assigned side against the base plan. The entry check uses your complete payout.')+'</p>'+
        (p.source&&/^https:\/\/(?:www\.prizepicks\.com|help\.underdogsports\.com)\//.test(p.source)?'<a href="'+e(p.source)+'" rel="noopener noreferrer" target="_blank">Payout terms ↗</a>':'')+'</section>';
    }
    function showGames(){
      const list=S.games||[],ff=f(),words=ff.query.toLowerCase().trim().split(/\s+/);
      const {links,players}=w.PGDeskGames.schedule(read(),list,cfg().now);
      const pending=S.gameStatus==='loading',failed=S.gameStatus==='failed';
      const alert=failed?'<div class="pgd-line pgd-game-status" role="status"><span>Team prices couldn’t refresh.</span>'+button('retry-games','Retry')+'</div>':
        pending?'<p class="pgd-note" role="status">Checking game prices…</p>':'';
      const check=players.length?C.gameCheck?.():null;
      if(Number.isFinite(check)&&check>0)remember(check);
      const checkBar=check==null?'':'<div class="pgd-line pgd-game-status" role="status">'+
        (check===Infinity?'Checking another league…':check?(S.settings.refresh==='0'?'Allow two minutes between checks.':'Allow two minutes for the next automatic check.'):
        '<span>Player lines available</span>'+button('check-games','Check game prices','','','pgd-soft'))+'</div>';
      const fixtures=players.filter(x=>words.every(k=>x.label.toLowerCase().includes(k)));
      const shelf=fixtures.length?'<div class="pgd-list-meta"><b>Player markets</b><span>'+fixtures.length+' '+(fixtures.length===1?'matchup':'matchups')+'</span></div>'+
        '<div class="pgd-games">'+fixtures.map(x=>'<a class="pgd-card pgd-match-link" href="'+e(x.href)+'"><div><small>'+e(fmtDate(x.start))+'</small>'+
        '<h3>'+e(x.label)+'</h3><span>'+num(x.players,0)+' '+(x.players===1?'player':'players')+' · '+num(x.count,0)+' '+(x.count===1?'line':'lines')+'</span></div>'+icon('go',16)+'</a>').join('')+'</div>':'';
      const boxes=list.map(g=>{
        const markets=g.markets.map(m=>{
          const eligible=m.quotes.filter(q=>!excluded.has(q.book)&&q.until>cfg().now&&words.every(k=>(g.label+' '+m.label+' '+q.label).toLowerCase().includes(k)));
          if(!eligible.length)return '';
          return '<div class="pgd-prices'+(m.draw?' pgd-3way':'')+'"><div class="pgd-price"><b>'+e(m.label)+'</b><span>'+e(m.left)+'</span>'+(m.draw?'<span>Draw</span>':'')+'<span>'+e(m.right)+'</span></div>'+
            eligible.map(q=>'<div class="pgd-price"><div>'+bookmaker(q)+'<small>'+e(q.kind==='midpoint'?'Midpoint':ago(cfg().now,q.seen))+'</small></div>'+
              (q.kind==='midpoint'?'<b>'+pct(q.leftProbability)+'</b><b>'+pct(q.rightProbability)+'</b>':'<b>'+e(priced(q.over))+'</b>'+(m.draw?'<b>'+e(priced(q.draw))+'</b>':'')+'<b>'+e(priced(q.under))+'</b>')+'</div>').join('')+'</div>';
        }).join('');
        const link=links.get(g.id);
        const playerLink=link?'<a class="pgd-btn pgd-soft pgd-full" href="'+e(link.href)+'">'+num(link.count,0)+(link.count===1?' player line ':' player lines ')+icon('go',14)+'</a>':'';
        return markets?'<article class="pgd-card pgd-game"><header><h2>'+e(g.label)+'</h2><small>'+e(fmtDate(g.start))+'</small></header>'+markets+playerLink+'</article>':'';
      }).filter(Boolean);
      const team=boxes.length?'<div class="pgd-list-meta"><b>Game prices</b><span>'+boxes.length+' '+(boxes.length===1?'matchup':'matchups')+'</span></div><div class="pgd-games">'+boxes.join('')+'</div>':'';
      if(team||shelf||pending)return alert+checkBar+team+shelf;
      return alert+empty(ff.query?'No games match':'No current game prices',ff.query?'Clear search to see all games.':'Switch to player lines for the latest available markets.',button('scope','Player lines','','props','pgd-soft'));
    }
    function changes(){
      const ff=f(),c=S.changes,delta=(x,a)=>{
        if(!x)return 'None';
        const q={...x,kind:a.quoteKind};
        if(a.kind==='model')return finite(x.pOver)?pct(x.pOver)+' Over':pct(x.pUnder)+' Under';
        return arr.map(k=>pairLabel(q,k)).join(' / ');
      };
      if(!c?.seenBefore)return empty('Watching this board','The next check will compare each line with the price you opened. Switching sports starts a new comparison.',button('refresh','Check now','','','pgd-soft'));
      const raw=c.changes.filter(a=>(a.name+' '+a.stat+' '+a.label).toLowerCase().includes(ff.query.trim().toLowerCase()));
      const title={added:'Added',reprice:'Repriced',removed:'Removed',model:'Model'};
      return '<div class="pgd-breakdown pgd-deltas">'+Object.entries(title).map(([k,v])=>mini(v,num(c[k],0))).join('')+'</div>'+
        (raw.length?'<div class="pgd-card">'+raw.map(x=>'<div class="pgd-delta"><div><b>'+e(x.name)+'</b><small>'+short(x.line)+' '+e(x.stat)+'</small></div><div>'+bookmaker({book:x.book,label:x.label})+'<small>'+title[x.kind]+'</small></div><span>'+e(delta(x.old,x))+'</span>'+icon('go',14)+'<b>'+e(delta(x.current,x))+'</b></div>').join('')+'</div>':
          empty(ff.query?'No changes match':'No changes on this check','Confirmed updates will appear after the next refresh.'))+
        '<p class="pgd-note">Last two successful checks this session. Up to 120 changes shown. Price pairs read Over then Under. Expired prices drop out silently.</p>';
    }

    function noResults(){
      const p=S.panel,x=f();
      const constrained=x.saved||x.query||x.stat||x.day||x.period||x.side||x.game||x.book||x.line!=='all'||x.min!=='0'||x.window!=='0'||x.gapTime!=='0'||x.minCash||excluded.size;
      if(p==='arbs'&&(!amount(total)||amount(total)<Number(step)*2||Object.values(caps).some(v=>v!==''&&!(amount(v)>=Number(step)))||
        x.minCash!==''&&amount(x.minCash)==null))return empty('Check your budget','Use dollar amounts up to $100,000. The budget must cover at least one increment on each side.',button('limits','Edit budget','','','pgd-soft'));
      if(p==='arbs'&&monitorTotal)return targetList();
      if(constrained)return empty(x.saved?'No pins match':'No lines match','Change a filter to broaden this view.',button('reset','Clear filters','','','pgd-soft'));
      let title='No active prices',why='The current board has no open lines. Choose another sport or check again.';
      if(p==='arbs'){
        title='No qualifying pairs right now';
        if(targets.length)return targetList();
        if(watchRows.length)return watchList()+button('limits','Test my prices','','','pgd-full pgd-text');
        why='Each side needs a current price from an independent book with the same settlement rules and a positive return after rounding.';
        if(!amount(total)||Object.values(caps).some(v=>v!==''&&!amount(v))){title='Check the budget';why='Enter positive amounts with up to two decimal places.';}
      }
      if(byLine()){
        return empty('No differing standard lines','Two apps need to list the same player, stat, period and matchup on the same side.',button('browse','See all lines','','','pgd-soft'));
      }
      if(p==='outliers'){
        title=basis==='pinnacle'?'No exact Pinnacle comparison':'No qualifying price gaps';
        why=basis==='next'?'A price gap needs two independent books quoting this exact line.':'The selected reference needs current, matching prices for the exact market.';
      }
      if(shopping())return empty('No open pick’em lines','Check another sport or return to the price table.',button('browse','Browse prices','','','pgd-soft'));
      if(p==='pickem'){
        title='No lines for that entry';
        why='Try a different app or see the full price table for this sport.';
      }
      return empty(title,why,(p==='outliers'&&basis!=='next'?button('next-basis','Use next price','','','pgd-soft'):'')+
        (p==='arbs'?button('limits','Test my prices','','','pgd-text'):'')+
        (p!=='odds'?button('browse','Browse prices','','','pgd-soft'):button('refresh','Check again','','','pgd-soft')));
    }
    function view(){
      const p=S.panel;
      upto=Infinity;
      if(lastP!==p)activate();
      let eventHero='';
      if(p==='odds'&&eventLink){
        const target=eventLink.explicit&&w.PGDeskGames.target?.(read(),eventLink.event,eventLink.start,cfg().now);
        if(!target)return empty('Game no longer listed','This game has closed or no longer matches the original start time.',button('all-lines','View upcoming lines','','','pgd-soft'));
        f().game=target.event;
        eventHero='<div class="pgd-event pgd-card"><div><h2>'+e(target.label)+'</h2><small>'+e(fmtDate(target.start))+' · '+num(target.players,0)+' players</small></div>'+
           button('all-lines','All games '+icon('close',14),'Remove game filter','','pgd-soft')+'</div>';
      }
      const toolbar=eventHero+head()+(!wantsGames()&&cfg().receipts?.pending?'<p class="pgd-note">Checking recent sportsbook updates. Unconfirmed prices stay out of comparisons.</p>':'');
      if(wantsGames())return toolbar+showGames();
      if(p==='changes')return toolbar+changes();
      const list=rankRows(),t=cfg().now;
      if((p==='odds'||byLine())&&pendingTarget){
        const index=list.findIndex(v=>v.key===pendingTarget);
        if(index>=0){detail=pendingTarget;limit=Math.max(limit,index+1);}
        pendingTarget='';
      }
      const note=p==='arbs'?'Within '+num(cfg().arbMs/60000,0)+' min · Pregame':byLine()?'Standard lines · Same side':p==='outliers'?'Pregame · Same line':
        shopping()?'Pregame · Offered sides':p==='pickem'?'Excludes pushes':'Pregame · '+num(read().books.size,0)+' sources';
      const info='<div class="pgd-list-meta"><b>'+num(list.length,0)+' '+(p==='arbs'?'pairs':p==='outliers'?'gaps':'lines')+'</b><span>'+e(note)+'</span></div>';
      if(!list.length){
        selected=null;S.panelOpen=false;
        const help=noResults();
        const unfiltered=Object.keys(f()).every(k=>k==='sort'||f()[k]===flat()[k]);
        gapSuggestions=unfiltered&&!byLine()&&['arbs','outliers'].includes(p)&&!monitorTotal&&!targets.length&&
          (p!=='arbs'||(amount(total)>=Number(step)*2&&!Object.keys(caps).length))?
          differences.rows(read(),t,excluded,flat(),null,remember):[];
        return toolbar+info+help+differences.preview(gapSuggestions);
      }
      active=list.slice(0,limit);
      selected=list.find(v=>v.key===detail);
      if(!selected){
        if(S.panelOpen&&detail)S.panelOpen=false;
        detail='';selected=list[0];
      }
      const labels=shopping()?['Apps','Offered','Count']:p==='odds'?['Over','Under','Books']:p==='arbs'?['<span class="pgd-header-over">Over</span><span class="pgd-header-both">O / U</span>','Under','Net gap']:p==='outliers'?['Price','Reference','Gap']:['Chance','Target','Gap'];
      const columns=byLine()?differences.columns:'<div class="pgd-cols pgd-market-grid"><span>Player · Stat</span>'+(p==='odds'?'<span class="pgd-forecast">Projection</span>':'')+'<span>Line</span><span>'+labels[0]+'</span><span class="'+(['outliers','pickem'].includes(p)?'pgd-count':'')+'">'+labels[1]+'</span><span class="'+(p==='odds'?'pgd-count':'')+'">'+labels[2]+'</span><span></span></div>';
      const rows=active.map((v,i)=>(f().sort==='game'&&active[i-1]?.g.event!==v.g.event?'<h3 class="pgd-match">'+e(v.g.game)+' · '+e(fmtDate(v.g.start))+'</h3>':'')+row(v,i)).join('');
      const more=limit<list.length?button('more','Show '+Math.min(32,list.length-limit)+' more '+icon('down'),'Show more results','','pgd-full pgd-text'):'';
      const sheet='<aside class="pgd-focus pgd-card" data-scroll="focus">'+(S.panelOpen?'<div class="pgd-sheet-top"><strong>Line detail</strong>'+button('hide',icon('close'),'Close line details','','pgd-icon')+'</div>':'')+summary(selected,list)+'</aside>';
      return toolbar+info+'<div class="pgd-main pgd-'+p+(shopping()?' pgd-shopping':'')+'"><div class="pgd-results pgd-card">'+columns+rows+more+'</div>'+
        (S.panelOpen?'<div class="pgd-overlay" role="dialog" aria-modal="true" aria-label="Line detail"><button type="button" aria-label="Dismiss" data-desk="hide" class="pgd-backdrop" tabindex="-1"></button>'+sheet+'</div>':sheet)+'</div>';
    }
    function fieldAction(k,v){
      if(k==='q'){if(f().query===v)return;f().query=v;}
      else if(k==='app-list'&&shopping()){
        if(v&&manual.length&&v!==manual[0].q.book){manual=[];returns=[];sheetOpen=false;notify('Worksheet cleared for the new app.');}
        f().book=v;if(v)excluded.delete(v);
      }
      else if(/^tier[0-8]$/.test(k)&&shopping()){
        const index=Number(k.slice(4));
        if(manual.length<2||index>(kind==='flex'?manual.length:0)||returns[index]===v.trim())return;
        returns[index]=v.trim();S.cfg.now=now();
        C.fragment('.pgd-user-return',results());
        return;
      }
      else if(k==='basis'){basis=v;f().line='all';f().min='0';}
      else if(k==='game'&&S.panel==='odds'&&eventLink){const event=read().games.get(v);return C.openURL(playersURL()+(event?'&event='+encodeURIComponent(event.id)+'&start='+event.start:''));}
      else if(k==='plan'){plan=v;ticket=[];gross='';}
      else if(k==='gross'){
        // Keep the focused input and the next tap target in place. Replacing
        // the header on blur cancels the click that triggered the blur.
        const p=choosePlan();
        if(!p||p.type==='flex'||gross===v.trim())return;
        gross=v.trim();S.cfg.now=now();
        const {tiers,be}=payoutFor(p);
        C.fragment('.pgd-pricebar .pgd-tiers',tiers);
        C.fragment('.pgd-pricebar .pgd-mini strong',e(be));
        if(showTicket)C.fragment('.pgd-entry-summary',ticketSummary(p));
        return;
      }
      else if(k==='amount')total=v.trim();
      else if(/^manual[01]$/.test(k))manualOdds[Number(k.slice(-1))]=v.trim();
      else if(/^manualCap[01]$/.test(k))manualCaps[Number(k.slice(-1))]=v.trim();
      else if(k==='step')step=v;
      else if(k.startsWith('cap_'))caps[k.slice(4)]=v.trim();
      else if(Object.hasOwn(f(),k))f()[k]=v;
      else return;
      const inSheet=S.panelOpen;
      reset();if(inSheet)S.panelOpen=true;
      draw();
    }
    function act(k,key,el){
      if(k==='auto-shop'&&S.panel==='pickem'&&spot?.until>now()){
        const x=spot.better;
        modeSet=shop=true;S.pop='';filters.pickem=flat();
        reset();detail=raised=x.g.id;
        if(el.closest('.pgd')?.clientWidth<900)return C.showDrawer('pick-mode','shop');
        draw();document.querySelector('.pgd-focus')?.scrollIntoView({block:'nearest'});return;
      }
      if(k==='pick-mode'&&S.panel==='pickem'){
        if(shop===(key==='shop'))return;
        shop=key==='shop';S.pop='';f().book='';f().min='0';f().sort='';
        reset();draw();return;
      }
      if(shopping()){
        if(k==='sheet-pick')return pickForSheet(key);
        if(k==='shop-line'){
          const target=ladderItems[Number(key)];
          if(!target)return;
          if(raised){raised=target.key;cache=null;}
          detail=target.key;draw();return;
        }
        if(k==='worksheet'){sheetOpen=!sheetOpen;draw();return;}
        if(k==='sheet-drop'||k==='sheet-clear'){
          if(k==='sheet-clear')manual=[];else manual.splice(Number(key),1);
          returns=[];draw();return;
        }
        if(k==='schedule'){
          if(kind!==key){kind=key;returns=[];draw();}
          return;
        }
      }
      if(byLine()&&differences.action(k,key,selected))return;
      if(k==='line-gaps'||k==='gap-preview'){
        const gap=k==='gap-preview'?gapSuggestions[Number(key)]:null;
        if(gap&&gap.diff.until<=now())return;
        basis='lines';filters.outliers={...flat(),query:gap?gap.g.name:'',stat:gap?gap.g.stat:'',game:gap?gap.g.event:'',period:gap?gap.g.period:''};
        reset();pendingTarget=gap?gap.key:'';
        if(S.panel!=='outliers')C.changePanel('outliers');else draw();
        return;
      }
      if(k==='scope'){
        f().query='';S.pop='';reset();
        if((key==='games')!==wantsGames()||eventLink)return C.openURL(playersURL()+(key==='games'?'&scope=games':''));
      }else if(k==='all-lines'){return C.openURL(playersURL());
      }else if(k==='retry-games')return C.loadGames();
      else if(k==='check-games')return C.checkGames();
      else if(k==='filter')S.pop=S.pop==='filters'?'':'filters';
      else if(k==='manual-type'&&['us','decimal'].includes(key)){if(manualFormat!==key)manualOdds=['',''];manualFormat=key;}
      else if(k==='target'||k==='watch-row'){
        const x=(k==='target'?targets:watchRows)[Number(key)];if(!x||x.r.until<=now())return;
        scope='props';filters.odds={...flat(),stat:x.g.stat,period:x.g.period,game:x.g.event,query:x.g.name};
        pendingTarget=x.g.id;C.changePanel('odds');return;
      }
      else if(k==='limits')S.pop=S.pop==='limits'?'':'limits';
      else if(k==='next-basis'){basis='next';f().min='0';reset();}
      else if(k==='reset'){filters[S.panel]=flat();excluded.clear();reset();if(S.panel==='odds'&&eventLink)return C.openURL(playersURL());}
      else if(k==='saved'){f().saved=!f().saved;reset();}
      else if(k==='more')limit+=32;
      else if(k==='book-toggle'){
        if(excluded.has(key))excluded.delete(key);else excluded.add(key);
        if(f().book===key)f().book='';
        if(excluded.has(key)&&manual[0]?.q.book===key){
          manual=[];returns=[];sheetOpen=false;notify('Worksheet cleared because this app was excluded.');
        }
        if(excluded.has(key)&&choosePlan()?.book===key){
          if(ticket.length)notify('Entry cleared because this app was excluded.');
          ticket=[];gross='';showTicket=false;
        }
        reset();
      }else if(k==='pin'&&selected){
        if(pins.has(selected.g.id))pins.delete(selected.g.id);else {if(pins.size>=100)pins.delete(pins.values().next().value);pins.add(selected.g.id);}
        cache=null;notify(pins.has(selected.g.id)?'Pinned for this session.':'Pin removed.');
      }else if(k==='price-side'&&arr.includes(key))priceSide=key;
      else if(k==='step-line'&&S.panel==='odds'){
        const rung=ladderItems[Number(key)];if(!rung)return;
        detail=rung.key;
        draw();return;
      }else if(k==='row'){
        const r=active[Number(key)];if(!r)return;
        detail=r.key;
        if(el.closest('.pgd-main')?.clientWidth<900)return C.showDrawer(k,key);
        draw();const box=document.querySelector('.pgd-focus');if(box)box.scrollTop=0;return;
      }else if(k==='browse'){scope='props';C.changePanel('odds');return;}
      else if(k==='card'&&selected){const q=selected.g.quotes[Number(key)];if(q&&!q.extra)C.showCard(q.id,q.revision);return;}
      else if(k==='source'){type=key;cache=null;}
      else if(k==='ticket')showTicket=!showTicket;
      else if(k==='remove'){ticket.splice(Number(key),1);gross='';cache=null;}
      else if(k==='add'||k==='study'){
        const x=key==='1'?selected?.other:selected;if(!x||!finite(k==='add'?x.ev.edge:x.ev.chance)||x.ev.until<=now())return;
        const i=ticket.findIndex(a=>a.key===x.key);
        if(i>=0){ticket.splice(i,1);gross='';cache=null;}
        else if(ticket.length>=choosePlan().n){notify('Remove a leg before adding another.');return;}
        else if(ticket.some(l=>l.g.player===x.g.player||l.g.event===x.g.event)){
          notify('Choose a different player and game.');return;
        }else ticket.push({g:x.g,q:x.q,side:x.a,key:x.key});
        showTicket=true;S.panelOpen=false;
      }else return;
      draw();
      if((k==='add'||k==='study')&&ticket.length===choosePlan().n){
        const box=document.querySelector('#v3-tool-section .pgd-ticket');
        if(box)box.scrollIntoView({block:'center',inline:'nearest'});
      }
    }
    return {view,route,activate,reconcile,release,expire,expiry:()=>S.panel==='dfs'?Infinity:upto,field:fieldAction,act,wantsGames};
  };
})(window);
