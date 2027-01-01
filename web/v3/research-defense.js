/* Rank like-for-like opponents only. No chart value can alter a graded prop. */
(function(root){
  'use strict';
  const {fold}=root.ScoutMetrics||(typeof require==='function'?require('./research-metrics.js'):{});
  const key=x=>JSON.stringify([x[9]||'',x[10]||'',x[0]||'']);
  const name=x=>x[0];
  const comparable=(x,c)=>Array.isArray(x)&&x.length>=10&&!!fold(name(x))&&!!fold(x[1])&&
    [x[2],x[3],x[4],x[5],x[6],x[7]].every(Number.isFinite)&&x[3]>=x[4]&&Number.isInteger(x[4])&&
    x[4]>=Math.max(c?.unit==='map'?10:5,c?.min_games||0)&&x[6]>0&&x[7]>=x[6];
  const safeUnit=(r,c)=>{
    const scope=r.market.period, unit=c.unit;
    if(unit==='map')return /^(?:map[1-7]|maps[1-7]_?[1-7]|[1-7]|12|123)$/.test(scope);
    // Soccer rows are regulation time. A full-match line fits only where the server says that is what it settles on (no extra time).
    if(r.sport==='soccer')return c.scope==='regulation'&&(scope==='regulation'||scope==='full_game'&&r.history?.settles_line===true);
    if(r.sport==='tennis')return ['match','full_match'].includes(scope);
    return unit==='game'&&scope==='full_game';
  };
  const sameClub=(sport,a,b)=>fold(a)===fold(b)||sport==='nhl'&&!!fold(a)&&CLUBS[fold(a)]===fold(b);
  const idx=(opp,stat)=>JSON.stringify([fold(opp),fold(stat)]);
  const metric=r=>{
    const stat=fold(r.market.stat).replace(/^maps? \d(-\d)? /,'');
    return r.sport==='cs2'&&stat==='hs'?'headshots':stat;
  };
  // Hockey groups its wings by side (L, R) in the index. The app writes four clubs shorter than the index does: price_contracts/nhl_clubs.py.
  const HOCKEY={c:'C',lw:'L',l:'L',rw:'R',r:'R',d:'D',g:'G'}, CLUBS={tb:'tbl',nj:'njd',la:'lak',sj:'sjs'};
  Object.entries(CLUBS).forEach(([a,b])=>{CLUBS[b]=a;});
  const cell=r=>r.sport==='nhl'?HOCKEY[fold(r.player.role)]||'':r.player.role||'';
  // Football without positions averages passers with receivers, so that number belongs to no player (listing: the Research page's own list).
  const FOOTBALL=/^(nfl|cfb)$/;
  function clubIndex(c,role='',listing=false){
    if(!role&&!listing&&FOOTBALL.test(c?.sport))return ()=>null;
    const names=new Map(), ids=new Map(), put=(map,k,x)=>{if(!map.has(k))map.set(k,[]);map.get(k).push(x);}, rows=(c?.defense||[]).filter(x=>comparable(x,c)&&x[8]===role);
    for(const x of rows){
      put(names,idx(name(x),x[1]),x);
      if(c.sport==='soccer'&&x[10])put(ids,JSON.stringify([String(x[10]),fold(x[1])]),x);
    }
    return r=>{
      if(!r||r.sport!==c?.sport||!safeUnit(r,c)||!fold(r.player.opponent)||!metric(r))return null;
      if(role&&fold(cell(r))!==fold(role))return null;
      // Soccer: the app's short team name ("Wolves") rarely is the index's. The server's team id decides where it is known.
      const club=r.sport==='soccer'&&r.player.opponent_id;
      let set=club?ids.get(JSON.stringify([String(club),metric(r)])):names.get(idx(r.player.opponent,metric(r)));
      if(!set?.length&&r.sport==='nhl')set=names.get(idx(CLUBS[fold(r.player.opponent)]||'',metric(r)));
      if(!set?.length)return null;
      const tid=r.player.opponent_id;
      const lg=fold(r.event.competition);
      if(tid!=null&&String(tid))set=set.filter(x=>!x[10]||String(x[10])===String(tid));
      // Missing IDs may only use a unique exact label within the matched competition.
      set=set.filter(x=>!x[9]||fold(x[9])===lg);
      return set.length===1?set[0]:null;
    };
  }
  // One row for one player: the position's own cell first. A hockey player with a known position gets that cell or nothing;
  // a forward without a side gets the row of all skaters.
  function allowedTo(c,r,read=role=>clubIndex(c,role)(r)){
    const role=cell(r), hockey=r.sport==='nhl', x=(role&&read(role))||(hockey&&role?null:read(''));
    return x?{rate:x[2],mean:x[5],rank:x[6],total:x[7],unit:c.unit,role:hockey?(role?String(r.player.role).trim().toUpperCase():'all skaters'):x[8]||''}:null;
  }
  function spokes(rows,selected,c){
    const points=rows.filter(x=>comparable(x,c)&&key(x)===key(selected)&&x[8]===selected[8]&&x[2]>=0&&x[5]>0)
      .sort((a,b)=>(b[1]===selected[1])-(a[1]===selected[1])||b[4]-a[4]||b[3]-a[3]||String(a[1]).localeCompare(b[1])).slice(0,6);
    if(points[0]?.[1]!==selected[1])return [];
    return points;
  }
  const shortLabels={points:'PTS',assists:'AST',rebounds:'REB',blocks:'BLK',steals:'STL',turnovers:'TOV',
    threes:'3PM',made_threes:'3PM',points_assists:'P+A',points_rebounds:'P+R',rebounds_assists:'R+A',fantasy_score:'FPTS',
    kills:'Kills',deaths:'DTH',hs:'HS',headshots:'HS',sog:'SOG',shots_on_goal:'SOG',shots_on_target:'SOT',shots:'Shots',
    pass_yds:'Pass',rush_yds:'Rush',rec_yds:'Rec',rec:'Catches',receptions:'Catches',targets:'TGT',saves:'Saves',aces:'Aces'};
  function radar(points,labels={}){
    const used=new Set();
    const names=points.map((x,i)=>{
      const short=shortLabels[x[1]]||(/^[\w+]{1,6}$/.test(x[1])?x[1].toUpperCase():'');
      const label=String(labels[x[1]]||x[1]), initial=label.match(/\b\w/g)?.join('').toUpperCase();
      const concise=short||(label.length<=7?label:(initial?.length>1&&initial.length<7?initial:''));
      if(!concise||used.has(concise)||/[^\w +.\-]/.test(concise))return '#'+(i+1);
      used.add(concise);return concise;
    });
    const count=points.length;if(count<3)return '';
    const center=126, radius=89;
    const max=Math.max(1.25,...points.map(p=>p[2]/p[5]));
    const xy=(i,r)=>[Math.sin(2*Math.PI*i/count),-Math.cos(2*Math.PI*i/count)].map(z=>(center+z*r).toFixed(2));
    const path=scale=>points.map((p,i)=>xy(i,radius*scale(p)).join(',')).join(' ');
    const circle=(i,value)=>xy(i,radius*value/max);
    const hue='currentColor';
    const dot=(pos,size,color)=>'<circle cx="'+pos[0]+'" cy="'+pos[1]+'" r="'+size+'" fill="'+color+'"/>';
    const ring=(r,attrs)=>'<polygon points="'+path(()=>r)+'" '+attrs+'/>';
    const rays=points.map((_,i)=>'<line x1="126" y1="126" x2="'+xy(i,radius)[0]+'" y2="'+xy(i,radius)[1]+'"/>').join('');
    const shade=points.map((p,i)=>dot(circle(i,p[2]/p[5]),3.4,hue)).join('');
    return '<svg viewBox="-29 0 310 252" aria-hidden="true" class="rx-radar"><g stroke="var(--sc-edge)" fill="none">'+
      [.25,.5,.75,1].map(r=>ring(r,'')).join('')+rays+'</g>'+
      '<polygon points="'+path(p=>p[2]/p[5]/max)+'" fill="currentColor" fill-opacity=".16" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round"/>'+
      ring(1/max,'stroke="var(--pg-right,var(--sc-text))" stroke-width="1.75" fill="none" stroke-dasharray="4 4"')+shade+
      points.map((_,i)=>{const [a,b]=xy(i,102);const align=+a<116?'end':+a>136?'start':'middle';return '<text x="'+a+'" y="'+b+'" text-anchor="'+align+'" dy=".35em" font-size="13" font-weight="700" fill="var(--sc-text)">'+names[i]+'</text>';}).join('')+
      '</svg>';
  }

  function render(c,rows,focus,offers,ui){
    if(!comparable(focus,c))return '';
    const {e,fix,button,icon}=ui, points=spokes(rows,focus,c), plot=radar(points,c.labels);
    const on=offers(focus);
    const link=(x,n)=>button('against',n+' '+(n===1?'line':'lines')+' '+icon('arrow'),key(x),'aria-label="Open '+n+' matching '+e(c.labels[x[1]]||x[1])+' lines against '+e(name(x))+'"');
    const available=rows.filter(x=>comparable(x,c)&&x[1]===focus[1]&&x[8]===focus[8]&&offers(x).length)
      .sort((a,b)=>a[6]-b[6]||name(a).localeCompare(name(b))).slice(0,4);
    const lead=available.length?'<section class="rx-shortlist"><header><h3>Most allowed on this board</h3><p>'+e(c.labels[focus[1]]||focus[1])+' per '+e(c.unit)+'</p></header><div>'+
      available.map(x=>'<div>'+button('lens','<span>#'+x[6]+'</span><b>'+e(name(x))+'</b><strong>'+fix(x[2],2)+'</strong>',key(x),'aria-pressed="'+(key(focus)===key(x))+'"')+link(x,offers(x).length)+'</div>').join('')+'</div></section>':'';
    const data=points.length?points:[focus];
    const body=data.map((x,i)=>{
      const max=Math.max(x[2],x[5],0);
      const bar=max>0&&Math.min(x[2],x[5])>=0?'<span class="rx-allowed-bar" aria-hidden="true"><i style="width:'+100*x[2]/max+'%"></i><i style="width:'+100*x[5]/max+'%"></i></span>':'';
      return button('spoke','<i>'+(i+1)+'</i><span><b>'+e(c.labels[x[1]]||x[1])+'</b><small>#'+x[6]+' of '+x[7]+' · '+x[4]+' '+e(c.unit)+'s</small></span>'+
        bar+'<strong>'+fix(x[2],2)+'</strong><em>'+fix(x[5],2)+'</em>',x[1],'aria-pressed="'+(x[1]===focus[1])+'"');
    }).join('');
    return lead+'<section class="rx-compare" data-defense="'+e(name(focus))+'"><header><div class="rx-focus-name"><span aria-hidden="true" class="rx-club" data-rx-sport="'+e(c.sport)+'" data-rx-club="'+e(name(focus))+'"></span><h3>'+e(name(focus))+'<small>'+e([focus[8],c.labels[focus[9]]||focus[9]].filter(Boolean).join(' · '))+'</small></h3>'+
      '<p>Allowed per player per '+e(c.unit)+' · '+focus[4]+' '+e(c.unit)+'s for '+e(c.labels[focus[1]]||focus[1])+'</p></div>'+(on.length?link(focus,on.length):'')+'</header>'+
      '<div class="rx-comparison '+(plot?'has-radar':'')+'">'+plot+'<div><div class="rx-legend"><b>Opponent</b><em>League mean</em></div>'+body+'</div></div>'+
      (plot?'<p>Each spoke compares the opponent’s rate with the same stat’s league mean. Pick a stat to rank every opponent.</p>':'')+'</section>';
  }
  const kit={key,comparable,clubIndex,allowedTo,sameClub,render,spokes,radar};
  if(typeof module==='object'&&module.exports)module.exports=kit;else root.ScoutDefense=kit;
})(globalThis);
