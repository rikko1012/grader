/* Community slips (community-1223): members share the slips they made. research.js owns the tab row and hands this part the
   Community pane; this part draws the feed, the confirm sheet and the "Share to Community" buttons on Slips, Auto-build and My picks.
   The page sends four facts per pick (sport, app, offer id, side). What a card shows comes back from community_slips.py, which reads
   it off the board, so nothing a phone claims is ever printed. SCOUT_COMMUNITY_SLIPS=0 drops this file and its stylesheet. */
(function(W){
 'use strict';
 const D=W.document, $=id=>D.getElementById(id), finite=Number.isFinite;
 const MIN=2, MAX=6, EVERY=20000, PAGE=30, PAGE_MAX=120, ROUTE='community-slips';
 const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const svg=(d,size=18,w=1.8)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="'+w+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+d+'"/></svg>';
 const HEART='M12 20.3 4.6 13a4.7 4.7 0 0 1 6.6-6.7l.8.8.8-.8a4.7 4.7 0 0 1 6.6 6.7z', DOTS='M5 12h.01M12 12h.01M19 12h.01',
   EYE='M3 3l18 18M10.6 5.2A9.8 9.8 0 0 1 12 5.1c5 0 8.3 4 9.4 6.9a13 13 0 0 1-2.6 3.9M6.4 6.9A13 13 0 0 0 2.6 12c1.1 2.9 4.4 6.9 9.4 6.9 1.7 0 3.2-.5 4.5-1.2M9.9 9.9a3 3 0 0 0 4.2 4.2',
   BIN='M4 7h16M9 7V4.5h6V7M6.5 7l1 12.5h9l1-12.5M10 11v5M14 11v5', BACK='M4 9h10a5 5 0 0 1 0 10H9M4 9l4-4M4 9l4 4',
   CLOCK='M12 7.4V12l3 1.9M12 3.2a8.8 8.8 0 1 0 0 17.6 8.8 8.8 0 0 0 0-17.6z', STOP='M5.8 5.8l12.4 12.4M12 3.2a8.8 8.8 0 1 0 0 17.6 8.8 8.8 0 0 0 0-17.6z';
 const side=s=>s==='under'?'Under':'Over';
 const pct=p=>finite(p)?(100*p).toFixed(1)+'%':'';
 const plural=(n,one,many)=>n+' '+(n===1?one:many||one+'s');
 // The same picks in any order are the same slip.
 const signature=(app,legs)=>app+'|'+legs.map(l=>[l.sport,l.id,l.side].join(':')).sort().join('|');
 const tone=l=>/^[ABC]/.test(l.grade||'')?l.grade[0].toLowerCase():l.grade==='Lean'?'lean':'none';
 const TONES={a:'var(--sc-good)',b:'var(--sc-link,var(--sc-accent))',c:'#f59e0b',lean:'var(--sc-faint)',none:'var(--sc-edge)'};

 function create(env){
   const {R,C,H,SPORTS,api,root,icon,avatar,bookLogo,setMarkup,actions}=env, T=C.T;
   if(R.me?.features?.community_slips!==true||!T)return null;
   const demo=R.me.features.demo_member===true&&R.me.features.community_demo===true;
   const readOnly=!demo&&R.me.features.community_read_only===true;
   const write=body=>api(ROUTE,demo?{...body,demo_private:true}:body);
   const shareLabel=demo?'Share in demo':'Share to Community';
   const seeSlip=()=> (demo?'':btn('copy-shared','Copy link'))+btn('see',demo?'See my demo slips':'See it in Community','rx-primary');
   const S={view:'new',n:PAGE,doc:null,key:'',at:0,wait:0,seq:0,busy:false,error:'',timer:0,late:new Set(),gone:new Set(),adding:'',link:'',tracked:0};
   const shared=new Map(), cards=new Map();
   const sportName=s=>SPORTS[s]||String(s||'').toUpperCase();
   const slipApp=id=>C.PLATFORMS[id]?.slip===true;
   const appName=id=>C.PLATFORMS[id]?.label||id;
   const now=()=>C.serverNow();
   const why=(x,other)=>x?.doc?.message||(x?.doc?.code==='session_ended'?x.message:'')||other;
   const TRY='Community did not answer just now. Try again.';

   // An opened link (/?cslip=<id>) is read once. The address goes back to normal, so a reload or a new share never carries it along.
   const asked=new URLSearchParams(location.search).get('cslip')||'';
   if(asked){
     if(/^[a-z0-9]{4,24}$/.test(asked))S.link=asked;
     try{
       const rest=new URLSearchParams(location.search);rest.delete('cslip');
       history.replaceState(history.state,'',location.pathname+(String(rest)?'?'+rest:'')+location.hash);
     }catch{/* The address keeps its extra part. */}
   }

   /* ---------------------------------------------------------------- one slip */
   function ago(iso){
     const t=Date.parse(iso), m=Math.floor((now()-t)/60000);
     if(!finite(t))return '';
     return m<1?'just now':m<60?m+' min ago':m<1440?Math.floor(m/60)+' h ago':env.when(iso);
   }
   function badge(s){
     if(s.ours)return '<span class="cs-mark cs-brand" aria-hidden="true"><img src="/favicon-96.png" alt="" width="34" height="34"></span>';
     const number=/^Member (\d+)$/.exec(s.by), text=number?number[1].slice(-2):String(s.by||'').slice(0,1).toUpperCase();
     let hue=0;for(const c of String(s.by))hue=(hue*31+c.codePointAt(0))%997;
     return '<span class="cs-mark" data-hue="'+hue%6+'" aria-hidden="true">'+esc(text)+'</span>';
   }
   // One strip of colour per pick, in the order of the picks: the slip's grades at a glance.
   function strip(legs){
     const w=100/legs.length;
     return 'linear-gradient(90deg,'+legs.map((l,i)=>{const c=TONES[tone(l)],a=(i*w).toFixed(2)+'%',b=((i+1)*w-(i<legs.length-1?1:0)).toFixed(2)+'%';
       return c+' '+a+' '+b+(i<legs.length-1?',transparent '+b+' '+((i+1)*w).toFixed(2)+'%':'');}).join(',')+')';
   }
   function legHtml(l,i,still){
     const lean=l.grade==='Lean', period=/^(?:game|full_game)$/.test(l.period||'')?'':l.period_label;
     const state=l.st==='started'?'<i class="cs-flag">Started</i>':l.st==='closed'?'<i class="cs-flag">Off the board</i>':
       l.st==='moved'&&l.now!=null&&l.now!==l.line?'<i class="cs-flag cs-now">now '+esc(l.now)+'</i>':'';
     const kind=l.kind==='goblin'||l.kind==='demon'?'<i class="cs-kind" data-kind="'+l.kind+'">'+(l.kind==='goblin'?'Goblin':'Demon')+'</i>':'';
     const est=l.grader?'<span class="cs-est cs-other">Grader: '+side(l.grader)+'</span>':
       '<span class="cs-est">'+(l.grade&&!lean?'<b data-tone="'+tone(l)+'">'+esc(l.grade)+'</b>':'')+(finite(l.chance)?'<span>'+pct(l.chance)+'</span>':'')+'</span>';
     const inner=avatar({sport:l.sport,player:{id:l.pid,key:l.pkey,name:l.player,team:l.team,team_abbr:l.abbr}},28)+
       '<span class="cs-line"><span class="cs-row"><strong>'+esc(l.player)+'</strong>'+est+'</span><span class="cs-row"><span class="cs-pick"><b>'+(lean?'Lean ':'')+side(l.side)+' '+esc(l.line)+'</b> '+
       esc(l.stat_label||l.stat)+(period?' <i>'+esc(period)+'</i>':'')+kind+'</span>'+state+(finite(l.units)?'<span class="cs-stake">'+esc(l.units)+'U</span>':'')+'</span></span>';
     const attr=' class="cs-leg" data-st="'+esc(l.st||'')+'" title="'+esc(l.team&&l.opp?l.team+' vs '+l.opp:l.match||'')+'"';
     return still?'<div'+attr+'>'+inner+'</div>':'<button type="button" data-cs="leg" data-i="'+i+'"'+attr+'>'+inner+'</button>';
   }
   function meta(s){
     return [s.ours?'Auto-build':s.at?'<time datetime="'+esc(s.at)+'">'+esc(ago(s.at))+'</time>':'just now',
       esc((s.sports||[]).map(sportName).join(' + ')),plural(s.legs.length,'pick')].join(' · ');
   }
   // When the first game that can still be added begins.
   function starts(s){
     const t=openLegs(s).map(l=>Date.parse(l.start)).filter(x=>finite(x)&&x>now());
     return t.length?svg(CLOCK,14)+'<span><i>'+(s.legs.some(l=>l.st==='started')?'Next game':'First game')+' </i>'+esc(env.when(new Date(Math.min(...t)).toISOString()))+'</span>':'';
   }
   // still: the copy inside the confirm sheet. It is this same card without its buttons, so it shows exactly what others will see.
   function cardHtml(s,o={}){
     const foot=o.still?'<div class="cs-acts"><span class="cs-starts">'+starts(s)+'</span></div>':'<div class="cs-acts">'+(s.ours?'':
       (o.mine||readOnly?'<span class="cs-like" data-role="like">'+svg(HEART)+'<span></span></span>':'<button type="button" class="cs-like" data-cs="like" data-role="like" aria-pressed="false">'+svg(HEART)+'<span></span></button>')+
       (demo?'':'<button type="button" class="cs-icon" data-cs="copy" aria-label="Copy link to this slip" title="Copy link">'+icon('link',18)+'</button>'))+
       '<span class="cs-starts">'+starts(s)+'</span><button type="button" class="cs-add" data-cs="add"><span></span></button></div>';
     return (o.label?'<p class="cs-label">'+esc(o.label)+'</p>':'')+
       '<div class="cs-top">'+badge(s)+'<div class="cs-who"><strong>'+(s.ours?'Built by ':'')+esc(s.by)+'</strong><span class="cs-meta">'+meta(s)+'</span></div>'+
       '<span class="cs-app" title="'+esc(s.app_label||appName(s.app))+'">'+bookLogo(s.app)+'<span>'+esc(s.app_label||appName(s.app))+'</span></span>'+
       (o.still||s.ours||readOnly?'':'<button type="button" class="cs-icon cs-menu" data-cs="menu" aria-haspopup="dialog" aria-label="Options for this slip">'+svg(DOTS,20,3)+'</button>')+'</div>'+
       (o.held?'<p class="cs-held">'+esc(o.held)+'</p>':'')+
       '<div class="cs-legs">'+s.legs.map((l,i)=>legHtml(l,i,o.still)).join('')+'</div>'+foot;
   }
   function cardEl(s,o){
     const el=D.createElement('article');
     el.className='cs-card'+(s.ours?' cs-ours':'');el.dataset.slip=s.id;
     el.style.setProperty('--cs-strip',strip(s.legs));el.innerHTML=cardHtml(s,o);
     return el;
   }
   const changedOffer=l=>l.nid!=null||l.st==='moved'||l.wait;
   const matchesOffer=(l,id,line)=>id===(l.nid??l.id)&&(!changedOffer(l)||line===(l.st==='moved'?l.now:l.line));
   const isOn=(s,l)=>T.legs.some(x=>x.sport===l.sport&&x.book===s.app&&x.side===l.side&&matchesOffer(l,x.row_id,x.line));
   const openLegs=s=>s.legs.filter(l=>!['started','closed'].includes(l.st)), left=s=>openLegs(s).filter(l=>!isOn(s,l));      // left: to add
   // l.wait: the app changed this line since the last full board. Its new line is there to look at and is a pick once the next board has it.
   const changed=legs=>legs.map(l=>l.st==='moved'?l.player+' is now '+l.now:l.player+'’s line changed').join(', ')+
     '. The new line'+(legs.length>1?'s':'')+' can be added after the next board update.';
   // The parts that change without a new card: time, likes, and whether its picks are on my slip.
   function sync(el,s){
     const put=(q,html)=>{const n=el.querySelector(q);if(n&&n.innerHTML!==html)n.innerHTML=html;return n;};
     put('.cs-meta',meta(s));put('.cs-starts',starts(s));
     const n=S.doc?.likes?.[s.id]||0, on=!!S.doc?.liked?.includes(s.id), like=el.querySelector('[data-role=like]');
     if(like){
       put('[data-role=like]>span',n?String(n):'');
       like.setAttribute(like.tagName==='BUTTON'?'aria-label':'title',(like.tagName==='BUTTON'?'Like this slip':'Likes')+(n?', '+plural(n,'like'):''));
       if(like.tagName==='BUTTON')like.setAttribute('aria-pressed',String(on));
     }
     const add=el.querySelector('[data-cs=add]'), open=openLegs(s), rest=left(s);
     if(add){
       const have=open.length>0&&!rest.length, wait=rest.length>0&&rest.every(l=>l.wait),
         text=S.adding===s.id?'Adding':!open.length?'Every pick closed':have?'On your slip':wait?(rest.length>1?'Lines':'Line')+' changed':'Add to my slip';
       put('[data-cs=add]>span',text);
       add.disabled=!open.length||S.adding===s.id;add.toggleAttribute('data-have',have);add.toggleAttribute('data-wait',wait);      // a tap says when they can be added
     }
   }

   /* ---------------------------------------------------------------- the page */
   const HEAD=demo?'Private demo. Shares, reactions and reports stay in this workspace for up to 24 hours.':readOnly?'Demo access. Add picks to your own slip. Sharing and reactions are off.':'Grader’s numbers as they were when shared.';
   const frame='<section class="cs" aria-label="Community slips"><div class="cs-head"><h2><span class="rx-symbol">'+icon('community',19)+'</span>Community</h2>'+
     '<div class="cs-tabs" role="group" aria-label="Show"></div><p>'+HEAD+'</p></div><div class="cs-room"></div><div class="cs-feed"><p class="cs-note" role="status"></p>'+
     '<button type="button" class="cs-late" data-cs="late" hidden></button><div class="cs-grid"></div><div class="cs-end"></div></div><div class="cs-tracked" hidden></div></section>';
   const part=q=>root.querySelector('.cs '+q);
   const filters=()=>({sport:H.sport&&H.sport!=='all'?H.sport:'',app:slipApp(H.book)?H.book:''});
   // The search box of the board narrows the slips too: any pick with that player, team or game.
   const hunt=()=>['mine','review'].includes(S.view)?'':String(H.q||'').trim().toLowerCase();
   const named=(s,q)=>s.legs.some(l=>[l.player,l.team,l.abbr,l.opp,l.match].some(x=>String(x||'').toLowerCase().includes(q)));
   const size=()=>hunt()?PAGE_MAX:S.n;
   function path(withPage){
     const f=filters(), q=new URLSearchParams();
     if(demo)q.set('demo','private');
     if(['mine','review'].includes(S.view))q.set('view',S.view);
     else{if(f.sport)q.set('sport',f.sport);if(f.app)q.set('app',f.app);if(S.view==='liked')q.set('sort','liked');}
     if(withPage?size()!==PAGE:hunt())q.set('n',size());
     if(S.link)q.set('slip',S.link);
     return ROUTE+(String(q)?'?'+q:'');
   }
   const onPage=()=>env.pane()==='community'&&!!root.querySelector('.cs');
   // On screen means: this tab of the browser is in front, the Community pane is open and no player card covers it.
   const live=()=>S.view!=='tracked'&&!D.hidden&&onPage()&&!root.hidden&&H.section==='board'&&D.documentElement.classList.contains('hub-open')&&!env.cardOpen?.();
   function tick(){
     clearTimeout(S.timer);S.timer=0;
     if(!onPage())return;
     const due=S.key!==path()?0:Math.max(S.at+EVERY,S.wait)-Date.now();
     if(live()&&due<=0){if(!S.busy||S.busy!==path(true))void load();return;}
     S.timer=setTimeout(tick,live()?Math.max(500,due):EVERY);
   }
   const past=()=>{const g=part('.cs-grid'),c=$('hub-center');return !!g&&!!c&&g.getBoundingClientRect().top<c.getBoundingClientRect().top-60;};
   async function load(){
     const ask=path(true), key=path(), mine=++S.seq;
     S.busy=ask;part('.cs-feed')?.toggleAttribute('data-stale',S.key!==key&&!!S.doc);
     try{
       const doc=await api(ask);
       if(mine!==S.seq)return;
       if(!doc||!Array.isArray(doc.slips)||demo!==(doc.demo_private===true))throw new Error('Incomplete answer');
       const before=S.key===key&&S.doc?new Set(S.doc.slips.map(s=>s.id)):null;
       // Someone reading further down keeps their place: new slips wait behind a small button.
       if(before&&past()){for(const s of doc.slips)if(!before.has(s.id)&&!doc.mine.includes(s.id))S.late.add(s.id);}else S.late.clear();
       S.doc=doc;S.key=key;S.error='';S.wait=0;
       for(const s of doc.slips)if(doc.mine.includes(s.id))shared.set(signature(s.app,s.legs),s.id);
     }catch(x){
       if(mine!==S.seq)return;
       if(S.key!==key){S.doc=null;S.key=key;}
       S.error=why(x,TRY);S.wait=x?.retryAt||0;
     }
     S.busy=false;S.at=Date.now();draw();tick();
   }
   // A write makes any read that is still under way out of date.
   function wrote(reload){S.seq++;S.busy=false;if(reload)S.at=0;tick();}

   function chips(){
     const d=S.doc, one=(v,label,n)=>'<button type="button" class="cs-chip" data-cs="view" data-v="'+v+'" aria-pressed="'+(S.view===v)+'"><span>'+label+(n?' <b>'+n+'</b>':'')+'</span></button>';
     return one('new','Newest')+one('liked','Most liked today')+(d?.own||S.view==='mine'?one('mine','My slips',d?.own):'')+
       (S.tracked||S.view==='tracked'?one('tracked','Most tracked'):'')+(d?.owner?one('review','Reported',d.review):'');
   }
   const box=(title,copy,buttons)=>'<div class="rx-empty cs-empty"><span class="rx-symbol">'+icon('community',25)+'</span><h3>'+title+'</h3><p>'+copy+'</p><div class="cs-empty-acts">'+buttons+'</div></div>';
   const btn=(act,label,cls='')=>'<button type="button" data-cs="'+act+'"'+(cls?' class="'+cls+'"':'')+'>'+(cls==='cs-go'?'<span>'+label+'</span>':label)+'</button>';
   function endHtml(list){
     const d=S.doc, f=filters(), narrowed=!!(f.sport||f.app), q=hunt();
     if(!d)return S.error?box('Community could not load',esc(S.error),btn('retry','Try again','cs-go')):'';
     const members=list.filter(s=>!s.ours).length;
     let out='';
     if(S.view==='mine'&&!members)out=box('You have not shared a slip yet','Build a slip of 2 to 6 picks, then share it here. You can delete it at any time.',btn('compose','Share my slip','cs-go'));
     else if(S.view==='review'&&!members)out=box('Nothing to look at','No shared slip has a report.','');
     else if(!members&&q)out=box('No shared slip has “'+esc(String(H.q).trim())+'”','Members’ open slips have no pick with that player, team or game.','<button type="button" data-hub="filter-remove" data-id="q">Clear search</button>');
     else if(!members){
       const place=[f.sport&&esc(sportName(f.sport)),f.app&&esc(appName(f.app))].filter(Boolean).join(' on ');
       out=d.ours?'<p class="cs-quiet">No member has an open slip here right now. '+(d.can_share&&!demo?'Yours can be the first.':'')+(narrowed?' '+btn('unfilter','Show every sport and app'):'')+'</p>':
         box(narrowed?'No open slips for '+place:'No open slips right now',narrowed?'Members have shared none that are still open. Other sports and apps may have some.':'Slips leave this page when every game has started. Share yours and it shows here first.',
           (narrowed?btn('unfilter','Show every sport and app'):'')+(d.can_share?btn('compose','Share my slip','cs-go'):''));
     }
     if(d.more&&size()<PAGE_MAX)out+='<button type="button" class="cs-more" data-cs="more">Show more slips</button>';
     // Members the owner stopped, by number: one who deleted every slip leaves no slip to open.
     if(S.view==='review')out+=(d.off||[]).map(n=>'<p class="cs-quiet">Member '+n+' cannot share. <button type="button" data-cs="allow" data-n="'+n+'">Allow sharing again</button></p>').join('');
     if(d.hidden&&['new','liked'].includes(S.view))out+='<p class="cs-quiet">You hid '+plural(d.hidden,'member')+'. '+btn('unhide','Show their slips again')+'</p>';
     return out;
   }
   const HELD={reports:'Hidden after three reports. Only you and the owner see it.',owner:'Removed by the owner. Only you and the owner see it.'};
   function heldText(s){
     const st=S.doc?.held?.[s.id], names=Object.fromEntries(S.doc?.reasons||[]), whyOf=S.doc?.why?.[s.id];
     const reasons=whyOf?Object.entries(whyOf).map(([k,n])=>n+' × '+(names[k]||k)).join(', '):'';
     return [st&&(S.view==='review'?(st==='owner'?'Removed':'Hidden after reports'):HELD[st]),reasons].filter(Boolean).join(' · ');
   }
   function draw(){
     const feed=part('.cs-feed'), grid=part('.cs-grid');
     if(!grid)return;
     const d=S.doc, tracked=S.view==='tracked';
     setMarkup(part('.cs-tabs'),chips());
     root.closest('#hub-board-section')?.toggleAttribute('data-cs-feed',!tracked);
     part('.cs-tracked').hidden=!tracked;feed.hidden=part('.cs-head p').hidden=tracked;
     part('.cs-room').hidden=['mine','review'].includes(S.view);
     if(tracked)return;
     feed.toggleAttribute('data-stale',!!d&&S.key!==path());
     const other=H.book&&H.book!=='all'&&!slipApp(H.book)&&!['mine','review'].includes(S.view);
     const lost=S.link&&d&&d.linked===null;
     const q=hunt(), list=[];
     if(d){
       if(d.linked&&!S.gone.has(d.linked.id))list.push(d.linked);
       if(d.ours&&(!q||named(d.ours,q)))list.push(d.ours);
       for(const s of d.slips)if(!S.gone.has(s.id)&&!S.late.has(s.id)&&s.id!==d.linked?.id&&(!q||named(s,q)))list.push(s);
     }
     const note=lost?'That slip is no longer open. Here are the ones that are.':other?'Slips are made for PrizePicks and Underdog, so both are shown here.':'';
     setMarkup(part('.cs-note'),(note||q&&list.length?'<span>'+[note,q&&list.length?'Slips with “'+esc(String(H.q).trim())+'”.':''].filter(Boolean).join(' ')+'</span>':'<span hidden></span>')+
       (q&&list.length?' <button type="button" data-hub="filter-remove" data-id="q">Show all</button>':''));
     const keep=new Set();let at=grid.querySelector('.cs-card');
     if(d)grid.querySelectorAll('.cs-skel').forEach(x=>x.remove());
     else if(!S.error&&!grid.firstElementChild)grid.innerHTML='<div class="cs-skel" aria-hidden="true"></div>'.repeat(3);
     else if(S.error)grid.replaceChildren();
     for(const s of list){
       const o={mine:!!d.mine.includes(s.id),held:heldText(s),label:s.id===d.linked?.id?(d.mine.includes(s.id)?'Your slip':'Shared with you'):''};
       const sig=JSON.stringify([s.by,s.at,s.app,s.legs,o]);
       let el=cards.get(s.id);
       if(!el||el._sig!==sig){
         const next=cardEl(s,o);next._sig=sig;
         if(el&&grid.contains(el)){
           const f=el.contains(D.activeElement)?D.activeElement:null, q=f?.dataset.cs&&'[data-cs="'+f.dataset.cs+'"]'+(f.dataset.i?'[data-i="'+f.dataset.i+'"]':'');
           el.replaceWith(next);if(at===el)at=next;
           if(q)next.querySelector(q)?.focus({preventScroll:true});
         }else if(!el&&cards.size)next.classList.add('cs-in');
         el=next;cards.set(s.id,el);
       }
       el._slip=s;keep.add(s.id);
       if(el===at){at=at.nextElementSibling;}else grid.insertBefore(el,at);
       sync(el,s);
     }
     for(const [id,el] of cards)if(!keep.has(id)){el.remove();cards.delete(id);}
     setMarkup(part('.cs-end'),endHtml(list)||'<span hidden></span>');
     const late=part('.cs-late');
     late.hidden=!S.late.size;late.textContent=plural(S.late.size,'new slip')+' ↑';
     feed.setAttribute('aria-busy',String(!!S.busy&&!d));
   }
   // Called by research.js each time the board repaints while this pane is open. The feed's own nodes stay in place.
   function paint(p){
     S.tracked=p.count;
     if(p.room!=null)setMarkup(part('.cs-room'),p.room||'<span hidden></span>');
     setMarkup(part('.cs-tracked'),p.tracked);
     draw();tick();
   }
   function view(v){
     if(S.view===v)return;
     S.view=v;S.n=PAGE;S.link='';S.late.clear();
     draw();tick();env.refresh();
   }
   function openTab(id){
     S.view=demo&&id?'mine':'new';S.n=PAGE;S.late.clear();S.link=demo?'':id||'';S.at=0;
     if(sheet.open)sheet.close();
     if(env.cardOpen?.())actions['card-close']();
     if(H.section!=='board')env.section('board');
     env.show('community');tick();
     $('hub-center')?.scrollTo?.({top:0});
     D.querySelector('.rx-bar [data-rx=pane][data-rid=community]')?.focus({preventScroll:true});
   }

   /* ---------------------------------------------------------------- what a tap does */
   const find=id=>[S.doc?.linked,S.doc?.ours,...(S.doc?.slips||[])].find(s=>s&&s.id===id);
   const known=sport=>{const b=R.boards[sport];return b&&b.at&&!b.error?b:null;};       // a board this page has really read
   async function record(l,app,asked=new Set()){
     // A replacement is authoritative. The previous ID can still be on a
     // cached board and a provider can reuse the new ID at another number.
     const key=C.offerKey(app,l.nid??l.id), look=()=>{
       const r=R.boards[l.sport]?.recs.get(key);
       if(!r||!changedOffer(l))return r||null;
       if(!matchesOffer(l,r.offer.offer_id,r.offer.line)||r.offer.platform!==app||r.sport!==l.sport||
          r.market.stat!==l.stat||r.market.period!==l.period||String(r.event.id)!==l.event||
          (r.player.key!==l.pkey&&r.player.name!==l.player)||!r.offer[l.side]?.offered||
          C.started(r)||env.unavailableReason(r))return null;
       return r;
     };
     const current=look();
     if(current||!R.boards[l.sport]||asked.has(l.sport)||(l.st==='closed'&&known(l.sport)))return current;
     asked.add(l.sport);await C.loadBoard(l.sport,true);
     return look();
   }
   async function add(s){
     if(S.adding)return;
     const rest=left(s);
     if(!rest.length&&openLegs(s).length)return actions['studio-open']('slip');
     if(rest.length&&rest.every(l=>l.wait))return C.say(changed(rest));
     S.adding=s.id;draw();
     const done=[], moved=[], out=[], later=[], asked=new Set(), no=new Map();let already=0;        // no: a reason -> the players it is true for
     try{
       for(const l of s.legs){
         const name=l.player;
         if(l.wait){if(isOn(s,l))already++;else later.push(l);continue;}
         if(l.st==='started'){out.push(name+' has started');continue;}
         let r=null;
         try{r=await record(l,s.app,asked);}catch{/* said below */}
         if(!r){out.push(name+(known(l.sport)?' is off the board':' could not be read just now'));continue;}
         if(C.started(r)){out.push(name+' has started');continue;}
         const id=C.makeLeg(r,l.side).id;
         if(T.legs.some(x=>x.id===id)){already++;continue;}
         const refused=C.addRefusal(r,l.side);
         if(refused){
           const twin=T.legs.some(x=>x.book===s.app&&x.sport===l.sport&&x.player_key===r.player.key);
           if(twin)out.push(name+' is already on your slip with another pick');
           else{const text=refused.replace(/\.$/,'');no.set(text,[...(no.get(text)||[]),name]);}
           continue;
         }
         if(!C.addLeg(r,l.side))continue;
         done.push(id);
         if(r.offer.line!==l.line)moved.push(name+' is now '+r.offer.line);
       }
     }finally{S.adding='';}
     for(const [text,names] of no)out.push(text+' ('+names.join(', ')+')');                       // each reason once
     const said=[done.length?'Added '+plural(done.length,'pick')+' to your slip.':already&&!out.length&&!later.length?'These picks are on your slip already.':'Nothing was added.',
       moved.length?moved.join(', ')+'.':'',out.length?(done.length?'Left out: ':'')+out.join(', ')+'.':'',later.length?changed(later):''].filter(Boolean).join(' ');
     C.say(said,done.length?()=>{for(const id of done)C.removeLeg(id);draw();}:undefined);
     draw();
   }
   async function openLeg(s,i){
     const l=s.legs[i];if(!l)return;
     let r=null;
     try{r=await record(l,s.app);}catch{}
     if(!r&&changedOffer(l))return C.say(l.player+'’s updated line isn’t available. Try again after the next board update.');
     if(!r)return C.say(l.player+(l.st==='started'?' has started.':known(l.sport)?' is off the board now.':' could not be read just now. Try again.'));
     env.openCard([l.sport,s.app,r.offer.offer_id].join('|'),'overview');
   }
   async function like(s){
     const d=S.doc, had=d.liked.includes(s.id), n=d.likes[s.id]||0;
     const set=(on,count)=>{d.liked=d.liked.filter(x=>x!==s.id).concat(on?[s.id]:[]);d.likes[s.id]=count;draw();};
     set(!had,Math.max(0,n+(had?-1:1)));S.seq++;S.busy=false;
     try{const a=await write({action:'like',slip:s.id,on:!had});if(S.doc===d)set(a.liked,a.likes);}
     catch(x){if(S.doc===d)set(had,n);C.say(why(x,'Your like was not saved. Try again.'));}
     wrote();
   }
   const linkOf=id=>location.origin+'/?cslip='+encodeURIComponent(id)+'#/board';
   async function copy(id){
     if(demo||!/^[a-z0-9]{4,24}$/.test(id))return;
     try{await navigator.clipboard.writeText(linkOf(id));C.say('Link copied. It opens for any signed-in member.');}
     catch{
       openSheet('Copy this link','<input type="text" readonly aria-label="Link to this slip" value="'+esc(linkOf(id))+'">',btn('close','Done','rx-primary'));
       sheet.querySelector('input').select();
     }
   }
   async function act(body,ok,fail){
     try{const a=await write(body);if(sheet.open)sheet.close();if(ok)C.say(ok);return a;}
     catch(x){
       if(x?.status===404){if(sheet.open)sheet.close();C.say(why(x,'This slip is no longer shared.'));return {gone:true};}
       C.say(why(x,fail||TRY));return null;
     }
   }
   async function leave(s,body,ok){
     const a=await act(Object.assign({slip:s.id},body),ok);
     if(!a)return;
     S.gone.add(s.id);
     for(const [k,id] of shared)if(id===s.id)shared.delete(k);
     draw();decorate();wrote(true);
   }

   /* ---------------------------------------------------------------- the sheet: confirm, options, how to */
   const sheet=D.createElement('dialog');
   sheet.className='rx-sheet u-dialog cs-sheet';sheet.dataset.kind='cslip';sheet.setAttribute('aria-labelledby','cs-title');       // on the page only while it is open
   let opener=null, draft=null, chosen=null;
   function openSheet(title,body,foot,from){
     const on=sheet.open&&sheet.contains(D.activeElement)?D.activeElement.dataset:{}, hold=on.csf?'[data-csf]':on.cs?'[data-cs="'+on.cs+'"]':'';
     sheet.innerHTML='<div class="rx-x">'+'<button type="button" data-cs="close" aria-label="Close">'+icon('close',20)+'</button></div><div class="rx-inner"><h2 id="cs-title" tabindex="-1">'+title+'</h2>'+body+'</div>'+
       '<footer>'+foot+'</footer><div class="u-toast" role="status" aria-live="polite"></div>';
     if(!sheet.open){opener=from||D.activeElement;D.body.append(sheet);sheet.showModal();}
     const again=hold&&[...sheet.querySelectorAll(hold)].find(x=>!x.disabled);
     (again||sheet.querySelector('#cs-title')).focus({preventScroll:true});
   }
   sheet.addEventListener('close',()=>{
     if(sheet.open)return;                        // reopened before this event arrived: the content is the new sheet's
     draft=null;chosen=null;
     if(!env.cardOpen?.())(opener?.isConnected?opener:onPage()?D.querySelector('.rx-share-slip'):null)?.focus({preventScroll:true});
     opener=null;sheet.replaceChildren();sheet.remove();
   });

   const wire=legs=>legs.map(l=>({sport:l.sport,app:l.app,id:l.id,side:l.side}));
   // The server names the pick it cannot take. For a line it does not know, the name is the one on this screen.
   function refusal(x,legs){
     const p=x?.doc?.problems;
     return Array.isArray(p)&&p.length?p.map(q=>(q.player||legs[q.pick]?.player||'Pick '+(q.pick+1))+': '+q.text):[why(x,TRY)];
   }
   const listed=lines=>lines.length>1?'<ul>'+lines.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>':esc(lines[0]||'');
   async function askFor(legs,from,inTab){
     const d=draft={legs,inTab,first:false,doc:null,busy:true,problem:null,note:'',key:signature(legs[0].app,legs)};
     paintConfirm(from);
     await preview(d);
   }
   async function preview(d){
     d.busy=true;d.problem=null;paintConfirm();
     try{d.doc=await write({action:'preview',legs:wire(d.legs)});}
     catch(x){d.problem=refusal(x,d.legs);d.again=!x?.status||x.status>=500||x.status===429;}
     d.busy=false;if(draft===d&&sheet.open)paintConfirm();
   }
   function paintConfirm(from){
     const d=draft, doc=d.doc;
     if(!doc){
       openSheet(shareLabel,d.problem?'<div class="cs-problem" role="alert">'+listed(d.problem)+'</div>':'<p>Reading your picks off the board.</p><div class="cs-skel" aria-hidden="true"></div>',
         d.problem?(d.again?btn('again','Try again'):'')+btn('close','Close','rx-primary'):btn('close','Cancel')+'<button type="button" class="rx-primary" disabled>'+shareLabel+'</button>',from);
       return;
     }
     const s=Object.assign({id:'preview',by:d.first&&doc.first?doc.first:doc.name},doc.slip), left=doc.left||{}, none=!left.hour||!left.day;
     const card='<article class="cs-card" style="--cs-strip:'+strip(s.legs)+'">'+cardHtml(s,{still:true})+'</article>';
     if(doc.shared){
       shared.set(d.key,doc.shared);decorate();
       openSheet(demo?'Already in this demo':'Already in Community',(demo?'<p>Only this workspace can see it.</p>':'<p>You shared this slip. It stays there until every game has started.</p>')+card,seeSlip(),from);
       return;
     }
     const who=doc.first?'<label class="cs-switch"><span><b>Show my first name</b><small>'+(d.first?'Members see “'+esc(doc.first)+'”.':'Off: members see “'+esc(doc.name)+'”.')+'</small></span><input type="checkbox" role="switch" data-csf="first"'+(d.first?' checked':'')+'></label>':'';
     const limit=none?'You have shared '+(left.day?'3 slips in the past hour':'10 slips today')+'. The next one opens '+(left.next?'at '+esc(env.when(left.next)):'later')+'.':'You can delete it at any time.';
     openSheet(shareLabel,(demo?'<p>Private preview. Only this workspace sees your slip. It clears on restart or within 24 hours.</p>':'<p>This is exactly what other members see.</p>')+(d.note?'<p class="cs-problem" role="alert">'+esc(d.note)+'</p>':'')+card+who+(d.problem?'<div class="cs-problem" role="alert">'+listed(d.problem)+'</div>':'')+'<p class="cs-fine">'+limit+'</p>',
       btn('close','Cancel')+'<button type="button" class="rx-primary" data-cs="share"'+(d.busy||none?' disabled':'')+'>'+(d.sending?'Sharing':shareLabel)+'</button>',from);
   }
   async function share(){
     const d=draft;
     if(!d?.doc||d.busy)return;
     d.busy=d.sending=true;d.note='';d.problem=null;paintConfirm();
     try{
       const a=await write({action:'share',legs:wire(d.legs),proof:d.doc.proof,first:d.first});
       shared.set(d.key,a.id);S.gone.delete(a.id);
       if(draft!==d||!sheet.open){decorate();wrote(true);return;}
       if(d.inTab){openTab(a.id);C.say(demo?'Shared privately in this demo.':'Shared. Your slip is in Community.');}
       else{
         openSheet(demo?'Shared in this demo':'Shared to Community',(demo?'<p>Only this workspace can see it.</p>':'<p>Members can see it until every game has started.</p>')+'<article class="cs-card" style="--cs-strip:'+strip(a.slip.legs)+'">'+cardHtml(a.slip,{still:true})+'</article>',seeSlip());
         chosen=a.id;
       }
       decorate();wrote(true);
       return;
     }catch(x){
       if(x?.doc?.error==='changed'&&x.doc.preview){d.doc=x.doc.preview;d.note='A pick changed since you opened this. Check it, then share.';}
       else{
         d.problem=refusal(x,d.legs);
         if(x?.doc?.error==='limit'&&x.doc.next)d.doc=Object.assign({},d.doc,{left:Object.assign({},d.doc.left,{hour:0,next:x.doc.next})});
       }
     }
     d.busy=d.sending=false;if(draft===d&&sheet.open)paintConfirm();
   }
   // "Share my slip" on the page itself: the picks on my slip now, one app at a time.
   function compose(from){
     if(readOnly)return;
     const by=[...new Set(T.legs.map(l=>l.book))].filter(slipApp).map(app=>({app,legs:slipLegs(app)}));
     const fits=by.filter(x=>x.legs.length>=MIN&&x.legs.length<=MAX);
     if(fits.length===1&&by.length===1)return void askFor(fits[0].legs,from,true);
     if(fits.length)return openSheet('Which slip?','<p>A shared slip is for one app.</p><div class="rx-menu">'+fits.map(x=>'<button type="button" data-cs="pick-app" data-app="'+esc(x.app)+'"><span class="cs-appline">'+bookLogo(x.app)+
       '<b>'+esc(appName(x.app))+'</b></span><small>'+plural(x.legs.length,'pick')+'</small></button>').join('')+'</div>',btn('close','Cancel'),from);
     const one=by[0], text=!one?'Your slip is empty.':one.legs.length<MIN?'Your '+esc(appName(one.app))+' slip has 1 pick.':'Your '+esc(appName(one.app))+' slip has '+one.legs.length+' picks.';
     openSheet('Share a slip','<p>'+text+' A shared slip has 2 to 6 picks for one app. Build one, then press '+shareLabel+' on it.</p>',btn('build','Auto-build')+btn('props','Find props','rx-primary'),from);
   }
   function options(s,from){
     const mine=!!S.doc?.mine.includes(s.id), held=S.doc?.held?.[s.id], row=(actName,pic,label,copyText='')=>'<button type="button" data-cs="'+actName+'">'+pic+'<span><b>'+label+'</b>'+(copyText?'<small>'+copyText+'</small>':'')+'</span></button>';
     chosen=s.id;
     const report=mine?'':'<h3 class="cs-sub">Report this slip</h3><div class="cs-reasons">'+(S.doc?.reasons||[]).map(([k,label])=>'<button type="button" data-cs="report" data-reason="'+esc(k)+'">'+esc(label)+'</button>').join('')+'</div>'+
       (demo?'<p class="cs-fine">This hides the slip in your demo. No report goes to staff.</p>':'<p class="cs-fine">You stop seeing it at once. Three reports hide it for everyone.</p>');
     const stopped=!!S.doc?.stopped?.includes(s.id);
     const owner=!S.doc?.owner?'':'<h3 class="cs-sub">Owner</h3><div class="rx-menu cs-options">'+(held?row('restore',svg(BACK,19),'Put it back','Reports so far no longer count.'):row('remove',svg(EYE,19),'Remove for everyone','You can put it back.'+(mine?'':' Their first name is off for 30 days.')))+
       (mine?'':stopped?row('allow',svg(BACK,19),'Allow sharing again','This member can share new slips.'):row('stop',svg(STOP,19),'Stop this member from sharing','Slips already here stay. You can allow it again.'))+'</div>';
     openSheet('Slip by '+esc(s.by),'<div class="rx-menu cs-options">'+(held||demo?'':row('copy-chosen',icon('link',19),'Copy link'))+(mine?row('delete',svg(BIN,19),'Delete this slip',demo?'It leaves your private demo.':'It is gone for everyone, with its likes.'):row('hide',svg(EYE,19),'Hide '+esc(s.by),'You no longer see any of their slips.'))+'</div>'+report+owner,btn('close','Close','rx-primary'),from);
     chosen=s.id;
   }

   /* ---------------------------------------------------------------- Share to Community where slips are made */
   const notStarted=iso=>{const t=Date.parse(iso||'');return !finite(t)||t>now();};
   function slipLegs(app){return T.legs.filter(l=>l.book===app).map(l=>({sport:l.sport,app,id:l.row_id,side:l.side,player:l.player}));}
   function sourceLegs(kind,id){
     if(kind==='slip')return T.legs.some(l=>l.book===id&&!notStarted(l.start_utc))?[]:slipLegs(id);
     if(kind==='batch'){
       const s=H.batch?.slips?.[Number(id)];
       return s?s.legs.map(l=>({sport:l.sport,app:l.book,id:l.row_id,side:l.side,player:l.player})):[];
     }
     const all=(T.mine?.receipts||[]).filter(r=>r.slip_id===id);
     // A pick has to be open still: not started, and not known to have left the board.
     const gone=r=>r.status!=='pending'||!notStarted(r.start_utc)||!!known(r.sport)&&!known(r.sport).recs.has(C.offerKey(r.platform,r.row_id));
     return all.some(gone)?[]:all.map(r=>({sport:r.sport,app:r.platform,id:r.row_id,side:r.side,player:r.player}));
   }
   const sharable=legs=>legs.length>=MIN&&legs.length<=MAX&&slipApp(legs[0].app)&&legs.every(l=>l.app===legs[0].app&&l.id);
   function shareButton(kind,id){
     if(readOnly)return '';
     const legs=sourceLegs(kind,id);
     if(!sharable(legs))return '';
     const there=shared.get(signature(legs[0].app,legs));
     return there?'<button type="button" class="cs-share" data-cs-see="'+esc(there)+'">'+icon('community',17)+'<span>'+(demo?'In demo':'In Community')+'</span><b>View</b></button>':
       '<button type="button" class="cs-share" data-cs-share="'+kind+'" data-id="'+esc(id)+'" aria-haspopup="dialog">'+icon('community',17)+'<span>'+shareLabel+'</span></button>';
   }
   function place(parent,html){
     const old=parent.querySelector(':scope>.cs-share');
     if(old?._html===html||!old&&!html)return;
     old?.remove();
     if(html){parent.insertAdjacentHTML('beforeend',html);parent.querySelector(':scope>.cs-share')._html=html;}
   }
   function decorate(){
     for(const box of ['hub-studio-body','hub-slip-content'])for(const entry of $(box)?.querySelectorAll('.u-entry')||[]){
       const app=entry.querySelector('.u-acts [data-u=track]')?.dataset.id, acts=entry.querySelector('.u-acts');
       if(app&&acts)place(acts,shareButton('slip',app));
     }
     $('hub-generated')?.querySelectorAll('.h-generated-card').forEach(card=>{
       const foot=card.querySelector('footer'), id=card.querySelector('[data-hub="use-generated"]')?.dataset.id;
       if(foot&&id!=null)place(foot,['current','needs_recheck'].includes(card.dataset.state)?shareButton('batch',id):'');
     });
     for(const group of $('hub-picks-body')?.querySelectorAll('.h-picks-group')||[]){
       const first=group.querySelector('[data-u=pick]')?.dataset.id, slip=first&&T.mine?.receipts?.find(r=>r.id===first)?.slip_id;
       if(slip)place(group,shareButton('saved',slip));
     }
   }
   // My slip changed or one of these pages was drawn again: the buttons there, and "On your slip" on the cards here.
   const watch=new MutationObserver(()=>{decorate();if(onPage())for(const el of cards.values())sync(el,el._slip);});
   for(const id of ['hub-studio-body','hub-slip-content','hub-generated','hub-picks-body'])if($(id))watch.observe($(id),{childList:true});
   if($('hub-card'))new MutationObserver(tick).observe($('hub-card'),{attributes:true,attributeFilter:['hidden']});      // back from a player card
   decorate();
   const more=$('hub-more');
   if(more&&!more.querySelector('[data-v3x-community]'))more.insertAdjacentHTML('beforeend','<button type="button" data-v3x-community>Community slips</button>');

   /* ---------------------------------------------------------------- one listener per place */
   root.addEventListener('click',ev=>{
     const b=ev.target.closest('[data-cs]');
     if(!b||b.disabled||!root.contains(b))return;
     const s=find(b.closest('.cs-card')?.dataset.slip);
     switch(b.dataset.cs){
       case 'compose':return compose(b);
       case 'view':return view(b.dataset.v);
       case 'late':S.late.clear();draw();$('hub-center')?.scrollTo?.({top:Math.max(0,$('hub-center').scrollTop+part('.cs-grid').getBoundingClientRect().top-$('hub-center').getBoundingClientRect().top-70)});return;
       case 'more':S.n=Math.min(PAGE_MAX,S.n+PAGE);b.disabled=true;void load();return;
       case 'retry':S.error='';S.wait=0;S.at=0;draw();void load();return;
       case 'unfilter':if(H.book!=='all')actions.book('all');if(H.sport!=='all')actions.sport('all');return;
       case 'allow':b.disabled=true;void act({action:'allow',number:Number(b.dataset.n)},'This member can share again.').then(a=>{b.disabled=false;if(a)wrote(true);});return;
       case 'unhide':b.disabled=true;void act({action:'show_hidden'},'You see every member’s slips again.').then(a=>{b.disabled=false;if(a){S.gone.clear();wrote(true);}});return;
     }
     if(!s)return;
     switch(b.dataset.cs){
       case 'leg':return void openLeg(s,Number(b.dataset.i));
       case 'like':return void like(s);
       case 'copy':return void copy(s.id);
       case 'add':return void add(s);
       case 'menu':return options(s,b);
     }
   });
   sheet.addEventListener('change',ev=>{if(ev.target.dataset.csf==='first'&&draft){draft.first=ev.target.checked;paintConfirm();}});
   sheet.addEventListener('click',ev=>{
     const b=ev.target.closest('[data-cs]');
     if(!b||b.disabled)return;
     const s=find(chosen);
     switch(b.dataset.cs){
       case 'close':return sheet.close();
       case 'share':return void share();
       case 'again':return void preview(draft);
       case 'see':return openTab(chosen||draft?.doc?.shared);
       case 'copy-shared':return void copy(chosen||draft?.doc?.shared);
       case 'copy-chosen':{const id=chosen;sheet.close();return void copy(id);}
       case 'pick-app':{const legs=slipLegs(b.dataset.app);return void askFor(legs,opener,true);}
       case 'props':sheet.close();return env.show('board');
       case 'build':sheet.close();return actions['studio-open']('build');
       case 'delete':return openSheet('Delete this slip?',demo?'<p>It leaves your private demo. This cannot be undone.</p>':'<p>It leaves Community for everyone and its likes go with it. This cannot be undone.</p>',btn('close','Keep it')+btn('delete-yes','Delete','cs-danger'));
     }
     if(!s)return;
     b.disabled=true;
     const again=()=>{b.disabled=false;};
     switch(b.dataset.cs){
       case 'delete-yes':return void leave(s,{action:'delete'},'Your slip was deleted.').then(again);
       case 'report':return void leave(s,{action:'report',reason:b.dataset.reason},demo?'Hidden in this demo. No report was sent.':'Reported. You no longer see this slip.').then(again);
       case 'hide':return void leave(s,{action:'hide_member'},'You no longer see slips from '+s.by+'.').then(again);
       case 'remove':return void act({action:'remove',slip:s.id},'Removed for everyone.').then(a=>{again();if(a)wrote(true);});
       case 'restore':return void act({action:'restore',slip:s.id},'It is back in Community.').then(a=>{again();if(a)wrote(true);});
       case 'stop':return void act({action:'stop',slip:s.id},'This member can no longer share.').then(a=>{again();if(a)wrote(true);});
       case 'allow':return void act({action:'allow',slip:s.id},'This member can share again.').then(a=>{again();if(a)wrote(true);});
     }
   });
   D.addEventListener('click',ev=>{
     const go=ev.target.closest?.('[data-cs-share],[data-cs-see],[data-v3x-community]');
     if(!go)return;
     if(go.hasAttribute('data-v3x-community'))return openTab('');
     if(go.dataset.csSee)return openTab(go.dataset.csSee);
     if(readOnly)return;
     const legs=sourceLegs(go.dataset.csShare,go.dataset.id);
     if(!sharable(legs)){decorate();return C.say('This slip changed. A game may have started.');}
     void askFor(legs,go,false);
   });
   D.addEventListener('visibilitychange',()=>{if(!D.hidden)tick();});
   return {frame,paint,compose,opened:!!S.link,tracked:()=>S.view==='tracked',open:openTab};
 }
 W.ScoutCommunity={create};
})(window);
