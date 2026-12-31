/* Shared controls and formatting. Inputs are escaped here, including CSV text. */
(function(w){
  'use strict';
  const finite=Number.isFinite;
  const e=s=>String(s??'').replace(/[&<>"']/g,a=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[a]));
  const paths={
    mark:'M3 19v-5h3v5zm7 0V9h3v10zm7 0V3h3v16M3 9l5-5',
    refresh:'M4 11a8 8 0 0 1 14-5l2 2m0-5v5h-5M20 13a8 8 0 0 1-14 5l-2-2m0 5v-5h5',
    back:'M15 6l-6 6 6 6',go:'M9 6l6 6-6 6',down:'M6 9l6 6 6-6',plus:'M5 12h14M12 5v14',close:'M5 5l14 14M5 19L19 5',
    gear:'M3 6h5m4 0h9M3 18h9m4 0h5M3 12h11m4 0h3M8 4v4M12 16v4M18 10v4',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6',
    star:'M12 2.7l2.95 6 6.6 1-4.8 4.64 1.1 6.6L12 17.8l-5.85 3.14 1.1-6.6-4.8-4.64 6.6-1z',
    lock:'M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5zm7 5v2',omit:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM6 6l12 12',
    check:'M4 12l5 5L20 6',info:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v5m0-9v.3',
    upload:'M12 15V3M7 8l5-5 5 5M4 14v6h16v-6',copy:'M8 8h12v13H8zM4 16V3h12',
    odds:'M3 6h18M3 12h18M3 18h18M8 3v18',arbs:'M2 7h19l-4-4M22 17H3l4 4',
    outliers:'M2 17l7-7 4 4 8-9M15 5h6v6',pickem:'M4 4h16v16H4zM8 12l3 3 5-6',
    changes:'M2 12h5l3-8 4 16 3-8h5',
    dfs:'M4 20a5 5 0 0 1 10 0M13 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM16 5a3 3 0 0 1 0 6M17 15c2 0 4 2 4 5',
    games:'M3 5h18v14H3zM12 5v14M9 12a3 3 0 1 1 6 0 3 3 0 0 1-6 0Z',
    sliders:'M4 6h16M4 12h11M4 18h6',calendar:'M3 5h18v16H3zM8 3v4m8-4v4M3 10h18'
  };
  const icon=(name,size=17,fill=false)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="'+(fill?'currentColor':'none')+'" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+(paths[name]||paths.info)+'"/></svg>';
  // Reuse the formatter, never a player's number or a price. A 32-row
  // refresh formats hundreds of values, including every visible multiplier.
  const numbers=new Map(),compact=new Intl.NumberFormat('en-US',{maximumFractionDigits:3});
  function num(n,d=1){
    if(!finite(n))return 'N/A';
    if(!numbers.has(d))numbers.set(d,new Intl.NumberFormat('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}));
    return numbers.get(d).format(n);
  }
  const short=n=>finite(n)?compact.format(n):'N/A';
  const sign=(n,d=1)=>finite(n)?(n>0?'+':'')+num(n,d):'N/A';
  const pct=(n,d=1)=>finite(n)?num(100*n,d)+'%':'N/A';
  const money=(n,d=0)=>finite(n)?(n<0?'-$':'$')+num(Math.abs(n),d):'N/A';
  const sportNames={nba:'NBA',nfl:'NFL',wnba:'WNBA',cbb:'CBB',cfb:'CFB',soccer:'Soccer',mlb:'MLB',tennis:'Tennis',nhl:'NHL',cs2:'CS2',lol:'LoL',dota:'Dota 2',cod:'CoD',valorant:'Valorant',val:'Valorant'};
  const sportLabel=s=>sportNames[s]||String(s).toUpperCase();
  const periods={full_game:'Game',first_half:'1H',first_period:'1P',first_quarter:'1Q',q1:'1Q'};
  const subtitle=g=>g.label+(g.period==='full_game'?'':' · '+(periods[g.period]||g.periodLabel));
  const odds=(n,kind='us')=>!finite(n)||n<=1?'N/A':kind==='decimal'?num(n,2):kind==='implied'?pct(1/n):kind==='cents'?num(100/n,1)+'¢':n>=2?'+'+Math.round((n-1)*100):String(-Math.round(100/(n-1)));
  const ago=(now,t)=>{const a=Math.floor((now-t)/1000);return a<0||!finite(a)?'Unknown':a<60?'Just now':a<3600?Math.floor(a/60)+'m ago':Math.floor(a/3600)+'h ago';};
  const clocks=new Map();
  function when(t,zone,mode='short'){
    if(!finite(t))return 'Time unlisted';
    const k=zone+'|'+mode;
    if(!clocks.has(k)){
      const opt=mode==='clock'?{hour:'numeric',minute:'2-digit',second:'2-digit'}:mode==='day'?{month:'short',day:'numeric'}:
        {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'};
      if(zone&&zone!=='local')opt.timeZone=zone;
      clocks.set(k,new Intl.DateTimeFormat('en-US',opt));
    }
    return clocks.get(k).format(t);
  }
  const button=(act,html,title='',v='',cls='',opt='')=>'<button type="button" class="pgd-btn '+cls+'" data-desk="'+e(act)+'" data-key="'+e(v)+'"'+(title?' aria-label="'+e(title)+'" title="'+e(title)+'"':'')+' '+opt+'>'+html+'</button>';
  const toggle=(act,html,on,title='',v='',cls='')=>button(act,html,title,v,cls+(on?' is-on':''),'aria-pressed="'+!!on+'"');
  function select(k,items,val,title,cls=''){
    return '<label class="pgd-select '+cls+'"><select data-field="'+k+'" aria-label="'+e(title)+'">'+items.map(([v,l,disabled])=>'<option value="'+e(v)+'"'+(String(val)===String(v)?' selected':'')+(disabled?' disabled':'')+'>'+e(l)+'</option>').join('')+'</select>'+icon('down',13)+'</label>';
  }
  const field=(name,control)=>'<label class="pgd-field"><span>'+e(name)+'</span>'+control+'</label>';
  const input=(k,val,title,extra='',cls='')=>'<input class="pgd-input '+cls+'" data-field="'+k+'" value="'+e(val)+'" aria-label="'+e(title)+'" '+extra+'>';
  const search=(key,val,hint)=>'<div class="pgd-search">'+icon('search',18)+input(key,val,hint,'type="search" autocomplete="off" maxlength="80" placeholder="'+e(hint)+'"')+'</div>';
  const empty=(a,b,c='')=>'<div class="pgd-empty"><strong>'+e(a)+'</strong><p>'+e(b)+'</p>'+c+'</div>';
  const mini=(a,b,cls='')=>'<span class="pgd-mini '+cls+'"><small>'+e(a)+'</small><strong>'+b+'</strong></span>';
  const tabs=(key,options,value,title)=>'<div class="pgd-seg" role="group" aria-label="'+e(title)+'">'+options.map(([id,label])=>toggle(key,e(label),id===value,'',id)).join('')+'</div>';
  function face(sport,p,size=36){
    const meta=p.pid?' data-rx-portrait="'+e(sport)+'" data-face-id="'+e(p.pid)+'" data-name="'+e(p.name)+'"':'';
    const pic=p.pid&&w.GraderBoard.deskFace?.(sport,{id:p.pid,key:p.player,name:p.name,team:p.team,size,cls:'h-face pgd-face'});
    const initials=String(p.name||'').split(/\s+/).slice(0,2).map(x=>x[0]).join('').toUpperCase();
    return pic?pic.replace('<span ',()=>'<span'+meta+' '):'<span aria-hidden="true" class="u-face h-face pgd-face"'+meta+' style="--face:'+size+'px"><i>'+e(initials)+'</i></span>';
  }
  const logo=(book,label='')=>w.GraderBoard.deskLogo?.(book)||'<i aria-hidden="true" class="pgd-logo-alt">'+e((label||book).slice(0,2).toUpperCase())+'</i>';
  const bookmaker=q=>'<span class="pgd-book">'+logo(q.book,q.label)+'<span>'+e(q.label)+'</span></span>';
  // Use the exact offer's stored counts. Never apply a full-game record
  // to a period, reuse a donor line, or treat a push as a past hit.
  function sample(g,q,key,t) {
    const r=q?.row,h=r?.history;
    if(!h||q.extra||q.unconfirmed||!Number.isFinite(t)||!(q.until>t)||q.open!==true||r.state?.kind!=='ok'||
      r.offer?.line!==g.line||r.event?.id!==g.event||r.market?.stat!==g.stat||r.market?.period!==g.period||
      r.sport!==g.sport||(r.player?.key||r.player?.id)!==g.player||
      (h.scope==null?g.period!=='full_game':h.scope!==g.period)||
      (r.history_until!=null&&!(w.PGDeskData.parse(r.history_until)>t)))return null;
    const x=h[key];
    if(!x||![x.over,x.under,x.push,x.n].every(v=>Number.isSafeInteger(v)&&v>=0)||
       !x.n||x.n!==x.over+x.under+x.push||x.n>({l5:5,l10:10,l20:20}[key]||10000))return null;
    if(key==='h2h'&&x.opponent&&g.opponent&&x.opponent!==g.opponent)return null;
    return x;
  }
  function history(g,q,side,t){
    if(side!=='over'&&side!=='under')return '';
    let ties=false;
    const rows=[['l5','L5'],['l10','L10'],['l20','L20'],['h2h','H2H'],['season','Season']].map(([k,label])=>{
      const x=sample(g,q,k,t);
      if(!x)return '';
      if(x.push)ties=true;
      const hits=x[side],all=x.n;
      return '<span class="pgd-hist"><small>'+label+'</small><b>'+hits+'<small>/'+all+'</small></b>'+
        '<span class="pgd-track"><i style="width:'+Math.round(100*hits/all)+'%"></i></span>'+
        (x.push?'<small>'+x.push+(x.push===1?' tie':' ties')+'</small>':'')+'</span>';
    }).join('');
    if(!rows)return '';
    return '<section class="pgd-history"><div class="pgd-line"><h3>Past results</h3><small>'+(side==='under'?'Under':'Over')+' '+e(short(g.line))+'</small></div>'+
      '<div class="pgd-history-bars">'+rows+'</div>'+(ties?'<p class="pgd-note">Totals include ties. Only clear results count as hits.</p>':'')+'</section>';
  }
  const tools={sample,history,e,icon,num,short,sign,pct,money,finite,sportNames,sportLabel,subtitle,odds,ago,when,button,toggle,select,field,input,search,empty,mini,tabs,face,logo,bookmaker};
  w.PGDeskUI=tools;
})(window);
