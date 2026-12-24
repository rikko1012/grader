/* Signed-out preview. StoreKit handles plans, pricing, purchase and restore in
   the installed app. This page never reads receipts or grants access. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const data = JSON.parse($('pg-examples').textContent);
  const root = $('welcome'), stage = $('stage'), top = $('top'), dock = $('actions');
  const original = top.innerHTML, cards = data.examples;
  const login = '/auth/login?next=%2F%23%2Fboard';
  const checked = (k, set) => set.includes(k) ? 'true' : 'false';
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<':'&lt;','>':'&gt;', '&':'&amp;', "'":'&#39;', '"':'&quot;'})[c]);
  const mark = (id, body) => '<svg class="pgicon i-'+id+'" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+body+'</svg>';
  const svg = {
    right:'M4 12h16m-6-6 6 6-6 6', back:'m15 5-7 7 7 7', next:'m9 5 7 7-7 7', open:'M5 19 19 5M6 5h13v13',
    ok:'m4 12 5 5L20 6', minus:'M5 12h14', more:'M12 5v14M5 12h14', close:'M6 6l12 12M6 18 18 6',
    edit:'m14 6 4 4m-2-6 1-1q1-1 3 1t1 3L8 20l-5 1 1-5Z', swap:'M3 8h16l-4-4M21 16H5l4 4',
    settings:'M3 7h4m4 0h10M3 17h10m4 0h4M7 5v4h4V5zM13 15v4h4v-4z',
    target:'M3 12h5m8 0h5M12 3v5m0 8v5M12 4a8 8 0 1 0 .001 0',
    pad:'M6 10h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Zm2 0V7a4 4 0 1 1 8 0v3m-4 4v3',
    board:'M3 3h18v18H3ZM3 9h18M9 9v12m0-6h12', form:'M4 20v-6M9 20V4m6 16V9m5 11V6', gaps:'M3 6h17m-4-4 4 4-4 4M21 18H4l4 4m-4-4 4-4M6 9v2m6-1v4m6-1v2',
    clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2', lab:'M8 3h8m-6 0v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3M8 14h8',
    nba:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM5.4 5.4 18.6 18.6M5.4 18.6 18.6 5.4M3 11.4c4.7.2 9 4.5 9.6 9.6m-1-18c.6 5.2 4.5 8.8 9.4 9.6',
    nfl:'M3 21C1 9 9 1 21 3c2 12-6 20-18 18ZM9 15l6-6m-4 2 2 2m-4 0 2 2m2-6 2 2m.5-8 5.6 5.6M3 15.5 8.5 21',
    mlb:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM5 6q8 6 0 12M19 6q-8 6 0 12M7 9l1.7-1m-.6 4H10m-3 3 1.7 1M17 9l-1.7-1m.6 4H14m3 3-1.7 1',
    nhl:'M5 3l8 15h7a2 2 0 0 1 0 4h-8q-1.5 0-2-1L2 5Zm12 15v4M13 14l6-11 3 1-5 10zM3 18h4v3H3Z',
    wnba:'M5 3h14l-1 9q-1 6-6 9-5-3-6-9ZM6 8h12M7 8l5 12 5-12M9 12h6M7 4l10 13M17 4 7 17',
    cbb:'M2 5h20v10H2ZM8 14V9h8v5M5 15h14M6 15l3 7h6l3-7M9 15l5 7m1-7-5 7',
    cfb:'M4 3v10h16V3M12 13v8M8 21h8M12 2q-5 4.5 0 8 5-3.5 0-8Zm0 3v2',
    soccer:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM12 7l5 4-2 5H9l-2-5ZM12 7V3m5 8 4.3-2M7 11 3 9m6 7-2.5 3.6M15 16l2.5 3.6',
    tennis:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM7 4c5 1 4 8-4 10M17 20c-5-1-4-8 4-10',
    cs2:'M12 5a7 7 0 1 0 .001 0M12 1v6M12 17v6M1 12h6m10 0h6M11 12h2m-1-1v2',
    lol:'M7 4h10l4 7-9 11-9-11ZM3 11h18M9 11l3 11 3-11-3-7Z',
    dota:'m2 3 19 18m-19-9V3H11m10 9v9h-9M21 3l-7 2 5 5ZM3 21l7-2-5-5Z',
    valorant:'M3 5v9l6 6h6ZM21 5v9l-3.5 4-4-5Z',cod:'m3 5 9 5 9-5m-18 6 9 5 9-5M3 17l9 5 9-5',
  };
  const icon = key => mark(key, '<path d="'+svg[key]+'"/>');
  const labels = {nba:'NBA',nfl:'NFL',mlb:'MLB',nhl:'NHL',wnba:'WNBA',cbb:'CBB',cfb:'CFB',soccer:'Soccer',tennis:'Tennis',cs2:'CS2',lol:'LoL',dota:'Dota 2',valorant:'Valorant',cod:'CoD'};
  const full = {lol:'League of Legends',cs2:'Counter-Strike 2',cod:'Call of Duty',cbb:'College basketball',cfb:'College football'};
  const esports = ['cs2','lol','dota','valorant','cod'];
  const brand = {
    prizepicks:['PP','#9743ff'],underdog:['UD','#f6d04b'],fanduel:['FD','#1874dc'],draftkings:['DK','#228854'],
    sleeper:['SL','#338b99'],dabble:['DB','#7047e8'],splash:['SP','#2274db'],hotstreak:['HS','#de4c27'],
    epick:['EP','#25726c'],unibet_au:['UA','#16843e'],betrivers:['BR','#385a96'],
    hardrockbet:['HR','#884fc3'],thunderpick:['TP','#b94b18'],kalshi:['K','#007960'],polymarket:['PM','#225de7'],
    novig:['NV','#1b2732'],betmgm:['MG','#715c39'],caesars:['CZ','#17524a'],
    fanatics:['FA','#ad333c'],bet365:['365','#167352'],thescore:['SB','#213266']
  };
  const badge = (id, label) => {
    const [letters, color] = brand[id] || [label.slice(0,2).toUpperCase(),'#436183'];
    const pic=Object.hasOwn(brand,id)?'<img src="/book-logos/v1/'+id+'" alt="" width="34" height="34">':'';
    return '<span class="brand brand-'+id+'" style="--ink:'+color+'" aria-hidden="true">'+esc(letters)+pic+'</span>';
  };
  root.addEventListener('error',event=>{
    if(event.target.matches?.('.brand img'))event.target.remove();
  },true);
  const button = (key, label, cls='', attr='') => '<button type="button" class="'+cls+'" data-do="'+key+'" '+attr+'>'+label+'</button>';
  const policies = '<nav class="info" aria-label="Account information"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>';
  const screens = ['home','goals','sports','apps','ready'];
  let page = 'home', source = 'home', step = 0, focus = 'board', sports=[], apps=[], sport='nfl', rival=0;
  const appKey = {nfl:'underdog',nba:'underdog',cs2:'prizepicks'};
  const sample = {nfl:10,nba:10};
  let currentBar = null, replaying=false;
  const copy = {
    board:['Props by player','See the line, projection and grade side by side.'],
    gaps:['Line comparison','Find apps with different lines for the same prop.'],
    form:['Recent form','See how often a player cleared the line.']
  };
  const questions={board:'Understand a grade',gaps:'Compare my lines',form:'Check recent form'};
  const benefits={board:'See what changes the model estimate.',gaps:'Find the same prop across apps.',form:'Compare the last 5, 10 and 20 games.'};
  const stats = (c, line, n) => {
    const games = c.games.slice(-n), values = games.map(x=>x[1]);
    const lower=values.filter(x=>x<line).length, upper=values.filter(x=>x>line).length;
    return {games, n:games.length, lower, upper, ties:games.length-lower-upper,
      avg:(values.reduce((a,b)=>a+b,0)/games.length).toFixed(1)};
  };
  const lineOf = c => c.lines.find(q => q.app===appKey[c.sport]) || c.lines[0];
  const sideText = q => q.side === 'under' ? 'Under' : 'Over';
  const countFor = (z, q) => q.side === 'under' ? z.lower : z.upper;
  const lineName = q => sideText(q)+' '+q.line.toFixed(1);
  function tell(s){$('announce').textContent=s;}
  // Keep the initial underneath if a saved image cannot load. The server
  // seals the portrait choice to the exact player in the archived example.
  function photo({name,portrait}) {
    const initials=esc(name.trim().split(/\s+/).map(s=>s[0]).join('').slice(0,2).toUpperCase());
    const img=/^sample-(?:nba|nfl|cs2)-[a-z0-9]+-[a-f0-9]{10}\.webp$/.test(portrait||'') ?
      '<img alt="" draggable="false" width="160" height="160" src="/iphone/'+esc(portrait)+'">' : '';
    return '<span class="avatar" aria-hidden="true">'+initials+img+'</span>';
  }
  function intro(c,q) {
    return '<div class="player">'+photo(c)+'<div class="who"><strong>'+esc(c.name)+'</strong><span>'+
      esc(c.team)+' · '+esc(c.role)+' · '+esc(c.stat)+'</span></div><div class="rating"><b>'+esc(q.g)+'</b><span>Grade</span></div></div>';
  }
  function offers(c, compare=false) {
    const qs=c.lines.filter(q=>q.side && Number.isFinite(q.p));
    if(qs.length<2)return '';
    return '<div class="bookswitch" role="group" aria-label="Compare archived lines">'+qs.map(q=>button('line',
      badge(q.app,q.label)+'<span>'+esc(q.label)+'</span><b>'+q.line.toFixed(1)+'</b>'+
      (compare?'<span class="compare-grade">'+esc(q.g)+'<span>'+sideText(q)+' '+q.p.toFixed(1)+'%</span></span>':''),'book',
      'data-id="'+q.app+'" aria-pressed="'+(q===lineOf(c))+'" aria-label="'+esc(q.label)+' '+lineName(q)+'"')).join('')+'</div>';
  }

  // Plot the game values from the dated examples in their original order. A tie
  // has its own treatment and never becomes a win. Zero remains visible.
  function chart(c,q,n,fullView=false) {
    const changed=new Set(replayPairs(c,n)?.changes.map(r=>r.i)||[]);
    const z=stats(c,q.line,n), max=Math.max(q.line,...z.games.map(g=>g[1]))*1.24;
    const tally=countFor(z,q);
    const base= q.side==='under'?'below':'above';
    const columns=z.games.map(([date,val],i)=>{
      const outcome=val===q.line?'tie':(q.side==='under'?val<q.line:val>q.line)?'hit':'miss';
      const desc=date+', '+val+' '+c.stat.toLowerCase()+', '+(val===q.line?'on the line':val<q.line?'below the line':'above the line');
      const tight=val>0 && val<q.line && (q.line-val)/max<.225 && val/max>.23;
      return button('bar','<span class="bar'+(tight?' below-near':'')+'"><b>'+val+'</b></span>','bucket '+outcome+(changed.has(i)?' pivot':''),
        'data-id="'+i+'" style="--height:'+Math.round(val/max*1000)/10+'%" aria-label="'+esc(desc)+'" aria-pressed="'+(currentBar===i)+'"');
    }).join('');
    const range=fullView ? '<div class="windows" role="group" aria-label="Number of games">'+[5,10,20].filter(x=>x<=c.games.length).map(x=>
      button('sample','L'+x,'','data-id="'+x+'" aria-label="Last '+x+' games" aria-pressed="'+(n===x)+'"')).join('')+'</div>':
      '<span class="window">Last '+n+' games</span>';
    return '<div class="chart'+(fullView?' deep':'')+'"><div class="charttop"><strong><b>'+tally+'<i> / '+z.n+'</i></b> '+base+' '+q.line.toFixed(1)+'</strong>'+range+'</div>'+
      '<div class="graph n'+n+'" style="--line-at:'+(q.line/max*100).toFixed(3)+'%"><div class="axis" aria-hidden="true"><span>'+q.line.toFixed(1)+'</span></div>'+
      '<div class="columns">'+columns+'</div></div>'+
      (fullView?'<div class="stepper">'+button('prev-game',icon('back'),'jump','aria-label="Previous game"')+
        '<div id="point-note" aria-live="polite">'+esc(z.games[0][0])+' to '+esc(z.games[z.n-1][0])+' · Avg '+z.avg+'</div>'+
        button('next-game',icon('next'),'jump','aria-label="Next game"')+'</div>':
        '<div class="axisnote"><span>'+esc(z.games[0][0])+'</span><span id="point-note" aria-live="polite">'+
        (z.ties?z.ties+' on the line':'Avg '+z.avg)+'</span><span>'+esc(z.games[z.n-1][0])+'</span></div>')+'</div>';
  }
  function numbers(c,q) {
    const isPrimary=q.app===c.app && q.line===c.line;
    const avg=stats(c,q.line,sample[c.sport]).avg;
    return '<div class="numbers"><div><span>'+esc(c.stat)+'</span><b>'+lineName(q)+'</b></div>'+
      (isPrimary?'<div><span>Projection</span><b>'+c.proj.toFixed(1)+'</b></div>':
      '<div><span>L'+sample[c.sport]+' average</span><b>'+avg+'</b></div>')+
      '<div><span>Model estimate</span><b>'+q.p.toFixed(1)+'%</b></div></div>';
  }
  function lineInsight(c,q){
    const pair=replayPairs(c,10);
    if(!pair || !pair.changes.length || pair.lo.side!=='under')return '';
    const n=pair.changes.length;
    if(!pair.changes.every(r=>r.v===pair.lo.line))return '';
    const note=q===pair.lo?'right on this line':'below this line';
    const dates=pair.changes.map(r=>esc(r.date)).join(' &amp; ');
    return '<div class="swing"><strong>'+dates+'</strong><span>'+pair.lo.line.toFixed(1)+' · Tie</span>'+icon('right')+'<span>'+pair.hi.line.toFixed(1)+' · Under</span></div><div class="insight"><i aria-hidden="true"></i>'+n+(n===1?' game at ':' games at ')+pair.lo.line+' catches · '+note+'</div>';
  }
  function homeCard(c) {
    const q=lineOf(c);
    return '<article class="ticket featured" aria-label="NFL line replay">'+intro(c,q)+
      offers(c,true)+
      chart(c,q,10)+lineInsight(c,q)+
      '<div class="readout"><div><span>'+lineName(q)+' estimate</span> <b>'+q.p.toFixed(1)+'%</b></div>'+
      button('detail','Breakdown '+icon('next'),'inline','data-id="nfl"')+'</div></article>';
  }
  function home(){
    const c=cards.nfl;
    const pair=replayPairs(c,10);
    const delta=pair&&[pair.hi.p,pair.lo.p].every(Number.isFinite)?Math.abs(pair.hi.p-pair.lo.p).toFixed(1):null;
    const ribbon=data.apps.map(([id,name])=>badge(id,name)).join('');
    stage.innerHTML=
      '<div class="hero"><div class="eyeline"><i></i> Line Lab · NFL replay · Swipe <i></i></div>'+
      '<h1 tabindex="-1">What’s half a catch <em>worth?</em></h1>'+
      '<p>'+(delta?'The Under estimate shifts by <strong>'+delta+' points.</strong>':'Compare both lines and the last ten games.')+'</p></div>'+
      '<div class="feature-area" id="lead">'+homeCard(c)+'</div>'+
      '<div class="ticker" aria-hidden="true"><b>'+data.apps.length+' apps &amp; books</b><div><div><span>'+ribbon+'</span><span>'+ribbon+'</span></div></div></div>';
    const shortcuts='<nav class="home-note" aria-label="Explore player research">'+
        (cards.nba?button('detail',icon('nba')+'NBA form','quiet','data-id="nba"'):'')+
        (cards.cs2?button('detail',icon('cs2')+'CS2 duels','quiet','data-id="cs2"'):'')+
        button('library','All '+data.sports.length+' sports '+icon('next'),'quiet')+'</nav>';
    if(purchaseBridge()){
      stage.insertAdjacentHTML('beforeend',shortcuts);
      dock.innerHTML=appleActions(button('start','Set up my board','quiet'));
    }else dock.innerHTML=button('start','Set up my board '+icon('right'),'primary')+shortcuts;
  }
  const more=(id,label,note)=>'<article class="pick '+id+'">'+button('detail',
    photo(cards[id])+'<span><small>'+labels[id]+' · '+esc(cards[id].stat)+'</small><strong>'+esc(label)+'</strong><span>'+esc(note)+'</span></span>'+icon('next'),
    'mini','data-id="'+id+'"')+'</article>';
  function library(){
    stage.innerHTML='<div class="kicker">Research preview</div><h1 tabindex="-1">Inside the <em>board.</em></h1>'+
      '<p class="sub">Compare lines, check recent form or explore a matchup.</p>'+
      '<div class="library">'+(cards.nfl?more('nfl','Compare two lines','What changes at 5.0 and 5.5?'):'')+
      (cards.nba?more('nba','Check recent form','Try three game windows.'):'')+
      (cards.cs2?more('cs2','Match up by role','Compare all five opponents.'):'')+
      '</div>'+
      '<h2>All '+data.sports.length+' sports &amp; esports</h2>'+collection('catalog')+'<p class="footnote">The board shows sports with available lines. Markets and player history vary.</p>'+policies;
    dock.innerHTML=button('start','Set up my board '+icon('right'),'primary');
  }
  function moveInfo(c,q){
    const apps=c.lines.filter(x=>x.side);
    if(apps.length===2){
      const qs=apps.slice().sort((a,b)=>a.line-b.line),lo=qs[0],hi=qs[1];
      const counts=[lo,hi].map(x=>countFor(stats(c,x.line,sample[c.sport]),x));
      const tie=stats(c,lo.line,sample[c.sport]).ties;
      const phrase=tie===1?'1 game landed':tie+' games landed';
      return '<strong>Why the half catch matters</strong><p>'+
        (tie?phrase+' on '+lo.line.toFixed(1)+'. At '+hi.line.toFixed(1)+', '+(tie===1?'it falls':'they fall')+' below the line.':
          'Neither line changes the count for this stretch of games.')+
        ' The Under count goes from '+counts[0]+' to '+counts[1]+'.</p>';
    }
    const h=c.hist.h2h, season=c.hist.szn;
    if(!h || !season) return '<strong>At this line</strong><p>Change the game window to compare more of the player’s results.</p>';
    return '<strong>Against '+esc(c.opp)+'</strong><p>'+sideText(q)+' '+q.line.toFixed(1)+' in '+h[q.side]+' of '+h.n+
      ' against this opponent. Across the season it was '+season[q.side]+' of '+season.n+'. The matchup sample is small.</p>';
  }
  function historyCard(c,q) {
    const primary=q.app===c.app && q.line===c.line && q.side===c.side;
    const windows=[5,10,20].map(n=>{
      const t=stats(c,q.line,n);
      return ['L'+n,countFor(t,q),t.n];
    });
    if(primary) {
      for (const [k,label] of [['h2h','H2H'],['szn','Season']]){
        const t=c.hist[k];
        if(t && t.n && Number.isInteger(t[q.side])) windows.push([label,t[q.side],t.n]);
      }
    }
    const tiles=windows.map(([name,hits,n])=>'<div class="history-stat"><small>'+name+
      '</small><b>'+hits+'<i>/'+n+'</i></b><span aria-hidden="true" style="--pct:'+(100*hits/n)+'%"></span></div>').join('');
    return '<section class="panel history"><h2>'+lineName(q)+' by game window</h2><div class="windowsum">'+
      tiles+'</div><p class="footnote">'+(primary && c.hist.h2h?'H2H counts games against '+esc(c.opp)+
      '. ':'')+'The game count includes ties. Only results on the selected side count as hits.</p></section>';
  }
  // Replay only the outcomes that switch at two quoted thresholds. Each
  // comparison uses one historical sample, never an alternate grade by proxy.
  const compareAt=(value,line)=>value===line?'Tied':value>line?'Over':'Under';
  function replayPairs(c,n) {
    const options=c.lines.filter(v=>v.side&&Number.isFinite(v.line)).sort((a,b)=>a.line-b.line);
    if(options.length!==2||options[0].side!==options[1].side||options[0].line===options[1].line)return null;
    const [lo,hi]=options, games=c.games.slice(-n);
    const changes=games.map(([date,v],i)=>({i,date,v,a:compareAt(v,lo.line),b:compareAt(v,hi.line)})).filter(v=>v.a!==v.b);
    return {lo,hi,changes};
  }
  function replay(c,n) {
    const pair=replayPairs(c,n);
    if(!pair||!pair.changes.length)return '';
    const {lo,hi,changes}=pair;
    const name=changes.length===1?'1 game changes':changes.length+' games change';
    return '<section class="replay"><div class="replay-head"><strong>'+name+'</strong>'+
      button('replay',(replaying?'Show all':'Isolate')+icon('swap'),'isolate',
        'aria-controls="deltas" aria-label="'+(replaying?'Show all games':'Isolate games that changed')+'" aria-expanded="'+replaying+'"')+'</div>'+
      '<div id="deltas"'+(replaying?'':' hidden')+'>'+
      '<div class="dhead"><span>Game</span><span>'+badge(lo.app,lo.label)+lo.line.toFixed(1)+'</span>'+
        '<span>'+badge(hi.app,hi.label)+hi.line.toFixed(1)+'</span></div>'+
      changes.map(r=>button('delta','<span>'+esc(r.date)+' <b>· '+r.v+'</b></span><span>'+r.a+'</span><span>'+r.b+'</span>',
        'delta','data-id="'+r.i+'" aria-label="'+esc(r.date)+', '+r.v+' '+esc(c.stat.toLowerCase())+', '+r.a+' at '+lo.line.toFixed(1)+', '+r.b+' at '+hi.line.toFixed(1)+'"')).join('')+
      '</div></section>';
  }
  function replaySet(on) {
    const box=$('deltas');
    if(!box)return;
    const el=box.parentNode.querySelector('.isolate');
    replaying=on;
    box.hidden=!on;
    el.innerHTML=(on?'Show all':'Isolate')+icon('swap');
    el.setAttribute('aria-expanded',String(on));
    el.setAttribute('aria-label',on?'Show all games':'Isolate games that changed');
    $('inspect').classList.toggle('isolate-on',on);
    if(!on)stage.querySelectorAll('.delta').forEach(r=>r.classList.remove('selected'));
    const count=box.querySelectorAll('.delta').length;
    tell(on?'Highlighting '+count+(count===1?' game':' games')+' that changed at these two lines.':'Showing all games.');
  }
  function chartDetail(c,q){
    const z=stats(c,q.line,sample[c.sport]);
    const hit=countFor(z,q);
    const moved=c.lines.some(x=>Number.isFinite(x.from));
    return '<article class="ticket detail-card">'+intro(c,q)+numbers(c,q)+offers(c)+chart(c,q,sample[c.sport],true)+
      '<div class="key"><span class="hit">'+hit+' '+sideText(q).toLowerCase()+'</span><span class="miss">'+
      (z.n-z.ties-hit)+' '+(q.side==='under'?'over':'under')+'</span><span class="tie">'+z.ties+' tied</span></div>'+replay(c,z.n)+'</article>'+
      '<div class="explain">'+moveInfo(c,q)+'</div>'+historyCard(c,q)+
      '<div class="panel"><h2>Lines by app</h2><p class="footnote">Same '+esc(c.per.toLowerCase())+' market. Each count uses the last '+z.n+' games.'+(moved?' Arrows show how each line moved.':'')+'</p>'+
      '<table><thead><tr><th>App</th><th>Line</th><th>'+sideText(q)+'</th><th>Tied</th></tr></thead><tbody>'+
      c.lines.map(x=>{const t=stats(c,x.line,z.n);return '<tr'+(x.app===q.app?' class="chosen"':'')+'><th scope="row">'+badge(x.app,x.label)+esc(x.label)+'</th><td>'+
        (Number.isFinite(x.from)?'<span class="oldline">'+x.from.toFixed(1)+' → </span>':'')+x.line.toFixed(1)+'</td><td>'+countFor(t,q)+'/'+z.n+'</td><td>'+t.ties+'</td></tr>';}).join('')+'</tbody></table></div>'+
      '<p class="footnote">The chart compares past games to the selected line. The model estimate was the forecast for this matchup. Tie rules vary by app.</p>';
  }
  function duelCard(c){
    const x=c.duo.rivals[rival], duo=c.duo;
    const stats=x.stats.map(([label,left,right])=>{
      const fmt=v=>label==='Opening wins'?v.toFixed(1)+'%':v.toFixed(['Rating','Kills per round'].includes(label)?2:1);
      const widest=Math.max(1,left,right);
      return '<div class="metric"><b>'+fmt(left)+'</b><span>'+esc(label)+'</span><b>'+fmt(right)+'</b></div>'+
      '<div class="tracks" aria-hidden="true"><i style="width:'+left/widest*48+'%"></i><i style="width:'+right/widest*48+'%"></i></div>';
    }).join('');
    const who=player=>'<div class="versus">'+photo(player)+'<b>'+esc(player.name)+'</b><span>'+esc(player.role)+'</span><small>'+esc(player.team)+'</small></div>';
    return '<article class="ticket duel"><div class="duo">'+who(c)+'<div><small>Map wins</small><strong>'+
      (x.met?'<i>'+x.won+'</i> : <i>'+(x.met-x.won)+'</i>':'VS')+'</strong><small>Last 365 days</small></div>'+
      who(x)+'</div><div class="duel-body"><h2>Choose an opponent <small>'+esc(x.team)+'</small></h2><div class="rivals">'+
      duo.rivals.map((p,i)=>button('rival',photo(p)+esc(p.name)+'<small>'+esc(p.role)+'</small>','','data-id="'+i+'" aria-pressed="'+(i===rival)+'"')).join('')+
      '</div><div class="form-title"><strong>Individual form</strong><span>'+duo.days+' days</span></div>'+
      '<p class="map-sample">'+duo.maps+' maps<span>'+x.maps+' maps</span></p>'+stats+'</div></article>'+
      '<p class="footnote">The top score counts maps they played against each other. The bars compare each player’s own recent maps. Form covers the same '+duo.days+' days for both players.</p>';
  }
  function detail(){
    const c=cards[sport],q=lineOf(c);
    stage.innerHTML='<div class="kicker">'+labels[sport]+' · Replay · Dec 17, 2026</div><h1 tabindex="-1">'+
      (sport==='cs2'?'Role <em>matchup.</em>':sport==='nba'?'Form by <em>game.</em>':'Line <em>replay.</em>')+'</h1>'+
      '<div id="inspect">'+(sport==='cs2'?duelCard(c):chartDetail(c,q))+'</div>';
    dock.innerHTML=source==='ready'?button('back','Back to my setup '+icon('right'),'primary'):
      button('start','Set up my board '+icon('right'),'primary');
  }


  function purchaseBridge(){
    if(data.purchases!==true)return null;
    const bridge=window.webkit?.messageHandlers?.pgPurchase;
    return window.top===window && typeof bridge?.postMessage==='function'?bridge:null;
  }
  function appleActions(secondary){
    return '<div class="apple-access">'+button('subscribe','Subscribe with Apple '+icon('right'),'primary')+
      '<div class="access-links">'+secondary+button('restore','Restore purchases','quiet')+'</div>'+
      '<div hidden role="alert" class="access-alert">Apple purchases are unavailable. Reopen the app and try again.</div></div>';
  }
  function openStore(action){
    if(page!=='home' && page!=='ready')return;
    const warning=dock.querySelector('.access-alert');
    if(!warning)return;
    warning.hidden=true;
    try {
      const bridge=purchaseBridge();
      if(bridge){
        bridge.postMessage({action,next:page==='ready'?boardTarget():'/#/board'});
        return;
      }
    } catch(_) { /* An app navigation may have detached the native handler. */ }
    warning.hidden=false;
  }
  // Build 3 formerly inserted its control in the ordinary site's footer. This
  // page has its own navigation. Only show the tool inside the installed app.
  function nativeLab() {
    const channel=window.webkit?.messageHandlers?.propGraderResearch;
    return window.top===window && typeof channel?.postMessage==='function'?channel:null;
  }
  function openSavedLab(el) {
    const c=cards.nfl, q=lineOf(c);
    try {
      const channel=nativeLab();
      if(channel) {
        // Use precisely the ten bars on screen. A dated sample deliberately
        // lacks live share-link keys and cannot enter the board or a slip.
        const samples=c.games.slice(-10).map(([label,value])=>({label,value}));
        channel.postMessage({action:'lab',study:{
          title:c.name, subtitle:c.stat+' · '+q.label,
          historyNote:'Line replay · Dec 17, 2026', target:q.line, samples
        }});
        return;
      }
    } catch (_) { /* A returning web view can briefly lose its handler. */ }
    el.remove();
    tell('Line Lab is unavailable. You can still compare both lines.');
  }
  function header() {
    if(page==='home'){
      top.innerHTML=original;
      if(nativeLab())top.querySelector('.login').insertAdjacentHTML('beforebegin',
        button('lab',icon('form')+'Line Lab','native-lab','aria-label="Line Lab"'));
      return;
    }
    const progress=['goals','sports','apps'].includes(page)?'<div class="progress" aria-label="Step '+step+' of 3">'+
      '<span>'+step+' of 3</span><div aria-hidden="true">'+[1,2,3].map(i=>'<i class="'+(i<=step?'done':'')+'"></i>').join('')+'</div></div>':'';
    top.innerHTML=button('back',icon('back'),'back','aria-label="Back"')+progress+
      (page==='ready' ? button('home','Start over','textlink'):'<a class="login" href="'+login+'">Sign in '+icon('right')+'</a>');
  }
  function setupHeading(title, note) {
    return '<h1 tabindex="-1">'+title+'</h1><p class="sub">'+note+'</p>';
  }
  function sampleHeader(c,tag) {
    return '<div class="sample-tag">'+photo(c)+'<span><strong>'+esc(c.name)+'</strong>'+esc(c.stat)+'</span><b>'+esc(tag)+'</b></div>';
  }
  function goalSample(){
    const c=cards.nfl;
    if(!c||!cards.nba)return '';
    const q=lineOf(c), p=cards.nba, y=lineOf(p);
    const pair=replayPairs(c,10);
    if(focus==='gaps'&&pair){
      const count=pair.changes.length;
      return sampleHeader(c,count+(count===1?' game changes':' games change'))+
        '<div class="sample-sides">'+[pair.lo,pair.hi].map(x=>'<span>'+badge(x.app,x.label)+esc(x.label)+' <b>'+x.line.toFixed(1)+'</b></span>').join('')+'</div>';
    }
    if(focus==='form'){
      const f=stats(p,y.line,10);
      return sampleHeader(p,countFor(f,y)+' / '+f.n+' '+sideText(y).toLowerCase()+' '+y.line.toFixed(1))+
        '<div class="formbars" aria-hidden="true">'+f.games.map(([,v])=>'<i class="'+(v===y.line?'push':(y.side==='over'?v>y.line:v<y.line)?'made':'short')+'" style="--size:'+Math.max(4,100*v/Math.max(...f.games.map(e=>e[1]),1))+'%"></i>').join('')+'</div>';
    }
    return sampleHeader(c,q.g==='Lean'?'Lean':'Grade '+q.g)+
      '<div class="mini-line">'+badge(q.app,q.label)+'<b>'+lineName(q)+'</b><span>'+q.p.toFixed(1)+'% estimate</span></div>';
  }
  function proof(){
    const [score,count,date]=data.store||[];
    if(!score||!count||!date)return '';
    return '<aside class="store-proof"><span aria-hidden="true">★</span> <strong>'+esc(score)+'/5</strong> · '+esc(count)+' reviews on Whop<small>1Time Esports store · '+esc(date)+'</small></aside>';
  }
  function goals(){
    stage.innerHTML=setupHeading('What do you want<br>to <em>check first?</em>','Your choice sets the first view on your board.')+
      '<div class="goal-grid" role="group" aria-label="Starting view">'+Object.keys(copy).map(key=>
      button('focus','<span class="emblem">'+icon(key)+'</span><span class="goal"><b>'+questions[key]+'</b><span>'+
        benefits[key]+'</span></span><i class="option">'+icon('ok')+'</i>','goal-item '+key,'data-id="'+key+'" aria-pressed="'+(key===focus)+'"')).join('')+'</div>'+
      '<div id="goal-sample" role="status" aria-label="Board preview">'+goalSample()+'</div>'+proof()+
      policies;
    dock.innerHTML=button('continue','Choose sports '+icon('right'),'primary');
  }
  function markings(id){
    let d='M4 31h17m12 0h12M27 9v14m0 16v14M27 15a16 16 0 1 0 .01 0';
    if(['nba','cbb','wnba'].includes(id))d='M3 0v62M3 19h21v24H3M24 24a7 7 0 1 1 0 14M3 3h9a28 28 0 0 1 0 56H3';
    if(['nfl','cfb'].includes(id))d='M6 0v62M28 0v62M50 0v62M10 16h2m4 0h2m4 0h2m8 0h2m4 0h2m4 0h2M10 46h2m4 0h2m4 0h2m8 0h2m4 0h2m4 0h2';
    if(id==='soccer')d='M4 0v62M4 9h24v44H4M4 20h9v22H4M28 21q12 10 0 20';
    if(id==='tennis')d='M4 3v56h102V3H4M4 10h102M4 52h102M19 10v42M19 31h36M55 3v56';
    if(id==='mlb')d='M4 31L35 0M4 31l31 31M4 31l16-16 16 16-16 16zM32 3q25 28 0 56';
    if(id==='nhl')d='M4 0v62M39 0v62M20 5a10 10 0 1 0 .01 0M20 37a10 10 0 1 0 .01 0';
    return '<svg class="blueprint" aria-hidden="true" viewBox="0 0 110 62" preserveAspectRatio="xMidYMid slice" fill="none" stroke="currentColor"><path d="'+d+'"/></svg>';
  }
  function collection(mode) {
    return ['Sports','Esports'].map((title,k)=>{
      const rows=data.sports.filter(x=>!!k===esports.includes(x));
      if(!rows.length)return '';
      const inner=rows.map(id=>{
        const content='<span class="emblem">'+icon(id)+'</span><span>'+labels[id]+'</span>';
        return mode==='catalog'?'<span class="catalog-sport '+id+'">'+content+'</span>':
          button('sport',markings(id)+content+'<i class="option">'+icon('ok')+'</i>','choice '+id,
            'aria-label="'+(full[id]?labels[id]+', '+full[id]:labels[id])+'" data-id="'+id+'" aria-pressed="'+checked(id,sports)+'"');
      }).join('');
      return '<section class="block"><h2>'+title+'</h2><div class="'+mode+'" role="group" aria-label="'+title+'">'+inner+'</div></section>';
    }).join('');
  }
  function compactCount(kind,values) {
    return values.length?values.length+' selected':'All '+kind;
  }
  function heading(title,kind,values){
    return setupHeading(title,'Tap your favorites in order or keep them all.')+
      '<div class="pickmeta"><span id="picked" role="status">'+compactCount(kind,values)+'</span>'+
        button('clear','Clear','textlink','id="reset"'+(!values.length?' hidden':''))+'</div>';
  }
  function selectSports(){
    stage.innerHTML=heading('Pick your <em>sports.</em>','sports',sports)+collection('choices')+
      '<p class="footnote">Your board shows sports with active lines.</p>';
    dock.innerHTML=button('continue','Choose apps '+icon('right'),'primary');
  }
  function selectApps(){
    const list=[['pickem','Pick’em'],['sportsbook','Books & markets']].map(([kind,title])=>{
      const rows=data.apps.filter(x=>x[2]===kind||(kind==='sportsbook'&&x[2]==='exchange'));
      if(!rows.length)return '';
      return '<section class="block"><h2>'+title+'</h2><div class="applist" role="group" aria-label="'+title+'">'+rows.map(([id,name])=>
        button('app',badge(id,name)+'<b>'+esc(name)+'</b><i class="option">'+icon('ok')+'</i>','choice '+id,
          'data-id="'+id+'" aria-pressed="'+checked(id,apps)+'"')).join('')+'</div></section>';
    }).join('');
    stage.innerHTML=heading('Compare <em>apps.</em>','apps',apps)+list+
      (data.apps.some(x=>x[2]==='exchange')?'<p class="footnote cents">Exchange prices are shown in cents.</p>':'')+manualEntry();
    dock.innerHTML=button('continue','Preview my setup '+icon('right'),'primary');
  }
  // An optional research example, separate from the preferred apps. These
  // labels never enter the board, login URL, preferences or a published price.
  const manualLabels = new Map([
    ['novig','Novig'],['betmgm','BetMGM'],['caesars','Caesars'],
    ['fanatics','Fanatics'],['bet365','bet365'],['thescore','theScore Bet']
  ]);
  function demoMarket(){
    const usable=k=>['nba','nfl'].includes(k) && cards[k]?.games?.length>=10 &&
      cards[k].games.slice(-10).every(g=>Array.isArray(g)&&Number.isFinite(g[1])) &&
      cards[k].lines?.some(q=>q.side&&Number.isFinite(q.line));
    return cards[sports.find(usable)||[prioritize(),'nfl','nba'].find(usable)];
  }
  function manualEntry(){
    if(!demoMarket())return '';
    const icons=['novig','betmgm','caesars'].map(k=>badge(k,manualLabels.get(k))).join('');
    return button('experiment','<span class="stack">'+icons+'</span><span><b>Try your own line</b>'+
      '<small>Try your own line</small></span>'+icon('next'),'try-line');
  }
  let returnTop=0;
  function returnToApps(){
    show('apps');
    if(editing)dock.innerHTML=button('continue','Done '+icon('ok'),'primary');
    stage.scrollTop=returnTop;
    stage.querySelector('[data-do="experiment"]')?.focus({preventScroll:true});
  }
  function experiment(){
    const c=demoMarket();
    if(!c){returnToApps();return;}
    const q=c.lines.find(v=>v.side&&Number.isFinite(v.line));
    const labels=Array.from(manualLabels,([k,title])=>button('source',
      badge(k,title)+'<span>'+esc(title)+'</span><i aria-hidden="true">'+icon('ok')+'</i>','try-source',
      'data-id="'+k+'" aria-pressed="false"')).join('');
    stage.innerHTML='<div class="kicker">'+esc(c.sport.toUpperCase())+' · Replay · Dec 17, 2026</div>'+
      '<h1 tabindex="-1">Replay <em>your line.</em></h1>'+
      '<section class="panel lab-panel">'+sampleHeader(c,c.per)+
      '<div class="trial-row"><label for="trial-input">Your line<span id="trial-source"></span></label>'+
        '<div class="trial-stepper">'+button('decrease',icon('minus'),'','aria-label="Lower by half"')+
        '<input type="text" inputmode="decimal" enterkeyhint="done" maxlength="10" id="trial-input" autocomplete="off" autocapitalize="off" spellcheck="false" aria-describedby="trial-help trial-error" placeholder="'+q.line.toFixed(1)+'">'+
        button('increase',icon('more'),'','aria-label="Raise by half"')+'</div></div>'+
        '<p id="trial-help">Type a line or tap − / + to adjust by 0.5.</p>'+
        '<p id="trial-error" role="alert"></p><div id="trial-output" aria-live="polite" aria-atomic="true"></div>'+
      '</section><section class="manual-pick"><h2>Source <span>· Optional</span></h2>'+
        '<p>This label applies only to the line you enter here.</p>'+
        '<div class="try-grid" role="group" aria-label="Manual source labels">'+labels+'</div>'+
      '</section>';
    dock.innerHTML=button('back',icon('back')+' Back to apps','primary');
    const input=$('trial-input'),error=$('trial-error'),output=$('trial-output');
    const lower=stage.querySelector('[data-do="decrease"]'), higher=stage.querySelector('[data-do="increase"]');
    let label='';
    const read=()=>{
      const text=input.value.trim().replace(',','.');
      if(!text)return null;
      return /^(?:[0-9]{1,6}(?:\.[0-9]{1,3})?|\.[0-9]{1,3})$/.test(text) ? Number(text):NaN;
    };
    const display=n=>Number.isInteger(n)?n.toFixed(1):String(n);
    function paint(){
      const v=read(), manual=Number.isFinite(v);
      input.toggleAttribute('data-long',input.value.length>6);
      if(Number.isNaN(v)){
        error.textContent='Enter a number from 0 to 999999.999.';
        input.setAttribute('aria-invalid','true');
        output.replaceChildren();
        lower.disabled=higher.disabled=true;
        return;
      }
      input.removeAttribute('aria-invalid');
      error.textContent='';
      const at=manual?v:q.line, z=stats(c,at,10);
      const line=badge(q.app,q.label)+'Original · '+esc(q.label);
      // Each game counts once. A line equal to the result is a separate
      // outcome, without inferring any app's payout or settlement rules.
      let changes=0;
      const values=z.games.map(([date,x])=>{
        const result=compareAt(x,at),changed=manual&&result!==compareAt(x,q.line);
        if(changed)changes++;
        return '<span role="img" data-status="'+result+'"'+(changed?' class="diff"':'')+
          ' aria-label="'+esc(date)+', '+x+', '+result+(changed?', changed':'')+'">'+x+'</span>';
      });
      const info=!manual?'Last 10 games · Oldest to newest':v===q.line?'Same as the original line':
        (changes===1?'1 game changes':changes+' of 10 games change')+' at '+display(at);
      output.innerHTML='<div class="trial-caption"><span>'+line+'</span><b>'+display(q.line)+'</b></div>'+
        '<div class="trial-scores" role="group" aria-label="Last ten games, oldest to newest">'+values.join('')+'</div>'+
        '<div class="trial-scoreline"><span data-status="Under">'+z.lower+' Under</span>'+
        '<span data-status="Tied">'+z.ties+' tied</span><span data-status="Over">'+z.upper+' Over</span></div>'+
        '<p class="trial-note">'+info+'</p>';
      lower.disabled=at<.5;
      higher.disabled=at>999999.499;
    }
    input.addEventListener('input',paint);
    input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();if(!Number.isNaN(read()))input.blur();}});
    const adjustBy=delta=>{
      const next=(read()??q.line)+delta;
      if(!Number.isFinite(next)||next<0||next>999999.999)return;
      input.value=display(Number(next.toFixed(3)));
      paint();
    };
    lower.onclick=()=>adjustBy(-.5);
    higher.onclick=()=>adjustBy(.5);
    const sources=stage.querySelectorAll('[data-do="source"]');
    for(const b of sources)b.onclick=()=>{
      label=b.dataset.id===label?'':b.dataset.id;
      for(const other of sources)other.setAttribute('aria-pressed',String(other.dataset.id===label));
      $('trial-source').innerHTML=label?badge(label,manualLabels.get(label))+esc(manualLabels.get(label)):'';
    };
    paint();
  }
  function prioritize(){
    // Only the NFL replay has two complete line estimates and a game log.
    if(focus==='gaps'&&cards.nfl)return 'nfl';
    const first=sports.find(x=>cards[x]);
    if(first)return first;
    return focus==='form'&&cards.nba?'nba':'nfl';
  }
  function boardTarget() {
    return '/#/board?welcome=1&sports='+sports.join(',')+'&apps='+apps.join(',')+'&focus='+focus;
  }
  function passToBoard() {
    return '/auth/login?next='+encodeURIComponent(boardTarget());
  }
  function summaryRow(k,title,values){
    const picks=k==='apps'?apps:k==='sports'?sports:[];
    const icons=picks.slice(0,5).map(id=>k==='apps'?badge(id,data.apps.find(row=>row[0]===id)[1]):
      '<span class="emblem '+id+'">'+icon(id)+'</span>').join('');
    const strip=icons?'<span class="appstrip" aria-hidden="true">'+icons+
      (picks.length>5?'<small>+'+(picks.length-5)+'</small>':'')+'</span>':'';
    return button('edit','<span><small>'+title+'</small><b>'+esc(values)+'</b></span>'+strip+icon('edit'),'summary-row',
      'data-id="'+k+'" aria-label="Edit '+title.toLowerCase()+', '+esc(values)+'"');
  }
  let previewWindow=10, previewApp='', previewRival=0, previewKey='';
  function previewCard(c){
    const available=c.lines.filter(q=>q.side && Number.isFinite(q.p));
    const q=available.find(x=>x.app===previewApp)||lineOf(c);
    const duel=c.sport==='cs2', compare=!duel&&focus!=='form'&&available.length>1;
    const other=duel?c.duo.rivals[previewRival]:null;
    const n=compare?10:previewWindow;
    const z=duel?null:stats(c,q.line,n);
    const tag=duel?'vs '+other.name:focus==='form'?lineName(q):q.g==='Lean'?q.g:'Grade '+q.g;
    const options=duel?c.duo.rivals.map((x,i)=>[i,photo(x),i===previewRival,x.name]):
      compare?available.map(x=>[x.app,badge(x.app,x.label)+x.line.toFixed(1),x.app===q.app,x.label+' '+x.line.toFixed(1)]):
      [5,10,20].map(k=>[k,'L'+k,k===n,'Last '+k+' games']);
    const controls=options.map(([id,label,active,title])=>button('preview',label,'','data-id="'+id+'" aria-pressed="'+active+'" aria-label="'+esc(title)+'"')).join('');
    const caption=duel?other.stats[0][0]+' · '+c.duo.days+' days':lineName(q)+' · '+countFor(z,q)+' of '+n+' games';
    const stat=duel?other.stats[0][1]+' vs '+other.stats[0][2]:compare?q.p.toFixed(1)+'% estimate':'Avg '+z.avg;
    const bars=duel?'':'<div class="formbars" aria-hidden="true">'+z.games.map(([,v])=>'<i class="'+(v===q.line?'push':(q.side==='over'?v>q.line:v<q.line)?'made':'short')+'" style="--size:'+Math.max(5,100*v/Math.max(1,...z.games.map(g=>g[1])))+'%"></i>').join('')+'</div>';
    return sampleHeader(c,tag)+'<div class="try-picks" role="group" aria-label="'+(duel?'Opponent':compare?'Platform line':'Game window')+'">'+controls+'</div>'+bars+
      '<div class="try-result" role="status"><span>'+esc(caption)+'</span><b>'+esc(stat)+'</b></div>';
  }
  function ready() {
    const example=prioritize(), card=cards[example];
    const names=apps.map(x=>data.apps.find(row=>row[0]===x)[1]);
    const selection=JSON.stringify([example,focus,sports,apps]);
    if(previewKey!==selection){
      previewKey=selection;
      previewApp=apps.find(id=>card.lines.some(q=>q.app===id&&q.side))||lineOf(card).app;
      previewWindow=10;previewRival=0;
    }
    const demo=example==='cs2'?'Pick an opponent':focus==='form'?'Switch game windows':card.lines.filter(x=>x.side).length>1?'Switch lines':'Switch game windows';
    stage.innerHTML=setupHeading('Your <em>board.</em>','First view · '+esc(copy[focus][0]))+
      '<article class="try-card"><div class="try-heading"><span>'+esc(labels[example])+' replay</span>'+demo+'</div>'+
      '<div id="try-body">'+previewCard(card)+'</div>'+
      button('detail','Full breakdown '+icon('next'),'try-more','data-id="'+example+'"')+'</article>'+
      '<div class="panel summary">'+summaryRow('goals','Start with',copy[focus][0])+
      summaryRow('sports','Sports',sports.length?sports.map(x=>labels[x]).join(' · '):'All available sports')+
      summaryRow('apps','Apps',names.length?names.join(' · '):'All available apps')+'</div>'+
      '<p class="footnote">This order applies to your first visit only.</p>'+policies;
    if(purchaseBridge()){
      dock.innerHTML=appleActions('<a id="enter" class="quiet" href="'+passToBoard()+'">Whop sign-in</a>');
      return;
    }
    dock.innerHTML='<a id="enter" class="primary" href="'+passToBoard()+'">Sign in to open my board '+icon('right')+'</a>'+
      '<div class="home-note"><span>Use your Prop Grader account on Whop.</span></div>';
  }
  function errorPage() {
    const retry=restore(), expired=location.search==='?signin_error=expired';
    stage.innerHTML=setupHeading(expired?'Sign-in <em>expired.</em>':'Let’s try <em>again.</em>',
      'Sign in with the Whop account linked to your membership.')+
      '<a href="/contact" class="quiet">Contact support '+icon('open')+'</a>'+policies;
    dock.innerHTML='<a class="primary" href="'+(retry?passToBoard():login)+'">Try sign-in again '+icon('right')+'</a>';
  }
  function restore() {
    const frag=location.hash, match=frag.length<600 && /^#\/board\?welcome=1&sports=([a-z0-9,]*)&apps=([a-z0-9_,]*)&focus=(board|form|gaps)$/.exec(frag);
    if(!match)return false;
    const parse=x=>x?x.split(','):[];
    const ss=parse(match[1]),aa=parse(match[2]);
    if(!ss.every(x=>data.sports.includes(x))||!aa.every(x=>data.apps.some(a=>a[0]===x))||
       new Set(ss).size!==ss.length||new Set(aa).size!==aa.length)return false;
    sports=ss; apps=aa; focus=match[3]; return true;
  }
  function refreshLogin(){
    const link=top.querySelector('.login');
    if(!link)return;
    if(page==='error'){
      link.setAttribute('href',dock.querySelector('.primary').getAttribute('href'));
      return;
    }
    const keep=sports.length || apps.length || focus!=='board' || (page==='detail' && source==='ready');
    link.setAttribute('href', keep?passToBoard():login);
  }
  function show(next, initial=false){
    currentBar=null;
    page=next;step=screens.indexOf(next);
    root.dataset.page=next;
    root.dataset.art=next==='home'?'nfl':next==='detail'?sport:next;
    replaying=false;
    header();
    ({home,library,goals,sports:selectSports,apps:selectApps,experiment,ready,detail,error:errorPage})[next]();
    if(['sports','apps'].includes(next))rankChoices();
    refreshLogin();
    if(stage.animate&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
      const items=next==='home'?'.hero,.featured':'.goal-item,.block,.try-card,.summary';
      stage.querySelectorAll(items).forEach((el,i)=>el.animate(
        [{opacity:.5,translate:'0 9px'},{opacity:1,translate:'0 0'}],
        {duration:340,delay:i*55,easing:'cubic-bezier(.2,.8,.2,1)',fill:'backwards'}));
    }
    if(!initial){
      stage.querySelector('h1')?.focus({preventScroll:true});
      stage.scrollTop=0;
      if(typeof stage.animate==='function'&&!matchMedia('(prefers-reduced-motion: reduce)').matches)
        stage.animate([{opacity:0.32,transform:'translateY(8px)'},{opacity:1,transform:'translateY(0)'}],
          {duration:280,easing:'cubic-bezier(.2,.8,.2,1)'});
    }
  }
  let editing=false, originalSetup=null;
  function back(){
    if(page==='experiment'){returnToApps();return;}
    if(page==='error'){show('home');return;}
    if(page==='detail'){
      if(source==='ready'){
        previewApp=appKey[sport];previewWindow=sample[sport]||10;previewRival=rival;
      }
      show(source);return;
    }
    if(editing){
      ({sports,apps,focus}=originalSetup);
      editing=false; originalSetup=null; show('ready');return;
    }
    show(screens[step-1]||'home');
  }
  function rankChoices(){
    const list=page==='sports'?sports:apps;
    stage.querySelectorAll('.choice').forEach(el=>{
      const index=list.indexOf(el.dataset.id);
      const flag=el.querySelector('.option');
      flag.textContent=index<0?'':String(index+1);
      flag.setAttribute('aria-hidden','true');
      const detail=(el.dataset.do==='sport'?labels[el.dataset.id]+(full[el.dataset.id]?', '+full[el.dataset.id]:''):el.querySelector('b').textContent);
      el.setAttribute('aria-label',detail+(index<0?'':', priority '+(index+1)));
    });
  }
  function selectOption(key,id,el) {
    const isApp=key==='app';
    const a=isApp?apps:sports;
    if(isApp?!data.apps.some(row=>row[0]===id):!data.sports.includes(id))return;
    if(a.includes(id))a.splice(a.indexOf(id),1);else a.push(id);
    el.setAttribute('aria-pressed',checked(id,a));
    rankChoices();
    $('picked').textContent=compactCount(page,a);
    $('reset').hidden=a.length===0;
  }
  // Keep the selected controls anchored. Animate only the values that actually
  // moved. A sample of ten games and a sample of five have different baselines.
  function movement(node,key) {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches || !node.animate) return ()=>{};
    const before=node.querySelector('.axis')?.getBoundingClientRect().top;
    const prev=[...node.querySelectorAll('.bucket')].map(b=>b.className);
    return ()=>{
      const settings={duration:310,easing:'cubic-bezier(.22,.82,.25,1)'};
      const axis=node.querySelector('.axis');
      if(key==='line' && axis && before!=null){
        const dy=before-axis.getBoundingClientRect().top;
        axis.animate([{transform:'translateY('+dy+'px)'},{transform:'none'}],settings);
        node.querySelectorAll('.bucket').forEach((b,i)=>{
          if(b.className!==prev[i])b.animate([{opacity:.38},{opacity:1}],settings);
        });
      }
      const selector=key==='sample'?'.columns,.charttop strong,.key,.explain':
        key==='rival'?'.versus:last-child,.duo strong,.metric b:last-child,.tracks i:last-child':
        '.charttop strong,.rating b,.readout b,.numbers b';
      node.querySelectorAll(selector).forEach(x=>x.animate([{opacity:.4,transform:'translateY(4px)'},{opacity:1,transform:'none'}],settings));
    };
  }
  function redraw(el){
    const c=cards[page==='home'?'nfl':sport], q=lineOf(c);
    currentBar=null;
    const node=page==='home'?$('lead'):$('inspect');
    const y=el.getBoundingClientRect().top, k=el.dataset.do, id=el.dataset.id;
    if(k==='sample'){
      replaying=false;node.classList.remove('isolate-on');
    }
    const settle=movement(node,k);
    node.innerHTML=page==='home'?homeCard(c):c.sport==='cs2'?duelCard(c):chartDetail(c,q);
    const selected=[...node.querySelectorAll('[data-do]')].find(b=>b.dataset.do===k&&b.dataset.id===id);
    if(selected){
      selected.focus({preventScroll:true});
      const shift=selected.getBoundingClientRect().top-y;
      if(Math.abs(shift)>1)stage.scrollBy(0,shift);
    }
    settle();
    if(k==='rival'){tell('Comparing '+c.name+' and '+c.duo.rivals[rival].name); return;}
    const z=stats(c,q.line,page==='home'?10:sample[c.sport]);
    tell(q.label+' '+lineName(q)+'. '+countFor(z,q)+' out of '+z.n+' on this side. '+z.ties+' tied. Model estimate '+q.p+'%.');
  }
  // A horizontal sweep changes the offer. Keep native vertical scrolling and taps.
  let swipeStart=null;
  stage.addEventListener('touchstart',e=>{
    swipeStart=page==='home' && e.touches.length===1 && e.target.closest('#lead')?e.touches[0]:null;
  },{passive:true});
  stage.addEventListener('touchcancel',()=>{swipeStart=null;},{passive:true});
  stage.addEventListener('touchend',e=>{
    const start=swipeStart;swipeStart=null;
    if(!start||page!=='home'||e.touches.length||!e.changedTouches.length)return;
    const end=e.changedTouches[0],dx=end.clientX-start.clientX;
    if(Math.abs(dx)<46||Math.abs(dx)<2*Math.abs(end.clientY-start.clientY))return;
    const next=stage.querySelector('#lead .book[aria-pressed=false]');
    if(!next)return;
    if(e.cancelable)e.preventDefault();
    next.click();
    if(!matchMedia('(prefers-reduced-motion: reduce)').matches)
      $('lead').animate([{transform:'translateX('+Math.sign(dx)*14+'px) rotate('+Math.sign(dx)*2+'deg)'},{transform:'none'}],{duration:300,easing:'ease-out'});
  },{passive:false});
  root.addEventListener('click',e=>{
    const el=e.target.closest('button[data-do]');
    if(!el)return;
    const {do:key,id}=el.dataset;
    switch(key){
    case 'subscribe':
    case 'restore':if(e.isTrusted)openStore(key);break;
    case 'experiment':returnTop=stage.scrollTop;show('experiment');break;
    case 'lab':if(e.isTrusted && page==='home')openSavedLab(el);break;
    case 'preview':{
      const c=cards[prioritize()];
      if(c.sport==='cs2')previewRival=Number(id);
      else if(['5','10','20'].includes(id))previewWindow=Number(id);
      else previewApp=id;
      $('try-body').innerHTML=previewCard(c);
      $('try-body').querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
      tell($('try-body').querySelector('.try-result').innerText);
      break;
    }
    case 'start': editing=false;show('goals');break;
    case 'back': back();break;
    case 'library':show('library');break;
    case 'home':editing=false;previewKey='';focus='board';sports=[];apps=[];show('home');break;
    case 'detail':
      source=page;sport=id;rival=0;
      if(source==='ready'){
        appKey[id]=previewApp;
        if(id==='cs2')rival=previewRival;
        else sample[id]=focus==='form'||id==='nba'?previewWindow:10;
      }
      show('detail');break;
    case 'continue':show(editing?'ready':screens[step+1]);editing=false;break;
    case 'edit':originalSetup={focus,sports:[...sports],apps:[...apps]};editing=true;show(id);dock.innerHTML=button('continue','Done '+icon('ok'),'primary');break;
    case 'focus':
      focus=id;stage.querySelectorAll('.goal-item').forEach(x=>x.setAttribute('aria-pressed',String(x===el)));
      $('goal-sample').innerHTML=goalSample();break;
    case 'sport':case 'app':selectOption(key,id,el);break;
    case 'clear':
      if(page==='sports')sports=[];else apps=[];
      stage.querySelectorAll('.choice').forEach(x=>x.setAttribute('aria-pressed','false'));
      rankChoices();$('picked').textContent=compactCount(page,[]);el.hidden=true;
      stage.querySelector('.choice')?.focus({preventScroll:true});break;
    case 'replay':replaySet(!replaying);break;
    case 'delta':{
      if(currentBar!==Number(id))stage.querySelectorAll('.bucket')[Number(id)]?.click();
      const item=$('inspect').querySelector('.graph');
      if(item&&item.getBoundingClientRect().top<stage.getBoundingClientRect().top)
        item.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
      break;
    }
    case 'line':
      if(el.getAttribute('aria-pressed')==='true')return;
      appKey[page==='home'?'nfl':sport]=id;redraw(el);break;
    case 'sample':if(sample[sport]===Number(id))return;sample[sport]=Number(id);redraw(el);break;
    case 'rival':if(rival===Number(id))return;rival=Number(id);redraw(el);break;
    case 'prev-game':case 'next-game':{
      const all=stage.querySelectorAll('.bucket');
      const to=key==='next-game'?(currentBar===null?0:(currentBar+1)%all.length):
        (currentBar===null?all.length-1:(currentBar+all.length-1)%all.length);
      all[to]?.click();
      break;
    }
    case 'bar':{
      const c=cards[page==='home'?'nfl':sport];
      const z=stats(c,lineOf(c).line,page==='home'?10:sample[sport]);
      if(replaying&&!el.classList.contains('pivot'))replaySet(false);
      currentBar=currentBar===Number(id)?null:Number(id);
      stage.querySelectorAll('.delta').forEach(b=>b.classList.toggle('selected',currentBar===Number(b.dataset.id)));
      stage.querySelectorAll('.bucket').forEach(b=>b.setAttribute('aria-pressed',String(currentBar===Number(b.dataset.id))));
      const summary=page==='home'?(z.ties?z.ties+' on the line':'Avg '+z.avg):
        z.games[0][0]+' to '+z.games[z.n-1][0]+' · Avg '+z.avg;
      $('point-note').textContent=currentBar===null?summary:
        z.games[currentBar][0]+' · '+z.games[currentBar][1]+' '+c.stat.toLowerCase();
      break;
    }
    }
    refreshLogin();
  });
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && page!=='home'){e.preventDefault();back();}
    if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
      const b=e.target.closest('.bucket');
      if(!b)return;
      e.preventDefault();
      const n=e.key==='ArrowRight'?b.nextElementSibling:b.previousElementSibling;
      if(n){n.focus();if(n.getAttribute('aria-pressed')!=='true')n.click();}
    }
  });
  root.addEventListener('error',e=>{if(e.target.closest?.('.avatar'))e.target.remove();},true);
  show(location.search.startsWith('?signin_error=')?'error':'home',true);
})();
