/* Explicitly marked, saved forecasts only. No browser storage or publishing client. */
(function (W) {
  'use strict';
  const BOOKS = new Map([['underdog','Underdog'],['prizepicks','PrizePicks']]);
  const finite = Number.isFinite;
  const e = s => String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const word = x => x==='over'?'Over':'Under';
  const fmt = at => Number.isFinite(Date.parse(at)) ? new Date(at).toLocaleString([], {
    month:'short',day:'numeric',hour:'numeric',minute:'2-digit'
  }) : '';
  const text = (x,n=180) => typeof x==='string' && x.trim().length>0 && x.length<=n;
  const valid = p => p?.sport==='cs2' && BOOKS.has(p.book) && text(p.id) && text(p.event) &&
    p.pid!=null && text(p.player) && text(p.stat) && text(p.period) && text(p.rev) && text(p.read_rev) &&
    ['over','under'].includes(p.side) && finite(p.line) && finite(p.chance) && p.chance>0 && p.chance<1 &&
    /^(?:A[+-]?|B[+-]?)$/.test(p.grade) && finite(Date.parse(p.start)) && finite(Date.parse(p.lock));
  const match = (p,r) => !!(valid(p) && r?.sport===p.sport && r.event?.id===p.event &&
    r.player?.id===p.pid && r.market?.stat===p.stat && r.market.period===p.period &&
    r.market.line_type==='standard' && r.offer?.platform===p.book && r.offer.offer_id===p.id);
  function exact(p,r,now) {
    return match(p,r) && p.state==='same' && now<Math.min(Date.parse(p.lock),Date.parse(p.start),
      Date.parse(r.event.start_utc),Date.parse(r.event.lock_utc || r.event.start_utc)) &&
      r.event.status==='scheduled' && r.state?.kind==='ok' && !r.inventory_only &&
      r.offer.line===p.line && r.offer.revision===p.rev && r.offer[p.side]?.offered===true &&
      r.scout?.side===p.side && r.scout.read_rev===p.read_rev && r.scout.grade===p.grade &&
      !r.scout.hold && !r.scout.letter_held && !r.scout.chance_withheld &&
      r.scout.offer_fact?.actionable!==false && finite(r.scout.p_side) && Math.abs(r.scout.p_side-p.chance)<=.0005;
  }
  function publicLink(p, now) {
    const link=p?.tail;
    if (p?.book!=='underdog'||p.state!=='same'||!text(link?.url,2048)||!(now<link.until)||
        !Number.isInteger(link.n)||link.n<2||link.n>8) return '';
    try {
      const u=new URL(link.url);
      if (u.protocol!=='https:'||u.username||u.password||u.port||u.hash||
          !['play.underdogsports.com','app.underdogsports.com','underdogfantasy.onelink.me'].includes(u.host)) return '';
      const id='[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
      if (new RegExp('^\\?deep_link_value=entry_slip&deep_link_sub1='+id+'$','i').test(u.search) ||
          (u.host!=='underdogfantasy.onelink.me' && new RegExp('^\\?entrySlipShareId='+id+'$','i').test(u.search)) ||
          (u.host==='play.underdogsports.com'&&!u.search&&new RegExp('/'+id+'/?$','i').test(u.pathname))) return u.href;
    } catch (_) { /* A malformed link never becomes a member action. */ }
    return '';
  }
  function create(env) {
    const {api,root,R,H,C,key,refresh}=env;
    const who=()=>R.me?.features?.onetime_room && R.me?.scratch===false && R.me.member || '';
    const owner=()=>!!who() && R.me?.owner===true;
    const clock=()=>C.serverNow();
    let actor='', doc=null, pool=[], pending=false, next=0, timer=0, serial=0, page=0;
    let drafts=null, draftPage=0, confirm='', message='', busy=false;
    const size=4;
    function reset() {
      actor=who(); doc=null; pool=[]; pending=false; next=0; page=0; ++serial; clearTimeout(timer);
      drafts=null; draftPage=0; confirm=''; message=''; busy=false;
    }
    const gate=()=>who() && (!H.sport||['all','cs2'].includes(H.sport)) && env.allowed().includes('cs2');
    const current=()=>doc?.version==='room-1' && doc.at<=clock() && clock()<doc.until && doc.until-doc.at<=15000;
    const alive=()=>root.isConnected && !root.hidden && !!root.querySelector('.ot-room');
    function bookRow(p) {
      const rows=Array.isArray(H.records)?H.records:pool;
      const hits=rows.filter(r=>r.sport==='cs2'&&r.offer?.platform===p.book&&r.offer.offer_id===p.id);
      return hits.length===1 && match(p,hits[0]) ? hits[0] : null;
    }
    function active(p,r) {
      return current() && exact(p,r,clock()+999) && !env.unavailableReason(r) && !C.started(r);
    }
    const button=(action,label,i='',kind='')=>`<button type="button" data-ot="${action}" data-ot-index="${e(i)}" class="${kind}"${busy?' disabled':''}>${e(label)}</button>`;
    function badge(r) {
      if (gate() && actor===who() && current() && doc.rows.some(p=>active(p,r))) {
        return '<span class="ot-tag" aria-label="Posted by 1Time" title="Posted by 1Time">1T</span>';
      }
      return '';
    }
    function update() {
      if (root.isConnected&&!root.hidden&&H.section==='board') refresh();
    }
    function accept(answer) {
      const at=clock();
      doc=answer?.version==='room-1'&&Array.isArray(answer.rows)&&answer.rows.length<=64 &&
        finite(answer.at)&&finite(answer.until)?{...answer,rows:answer.rows.filter(valid)}:null;
      next=at+10000;
      if (doc?.rows.length && current()) next=Math.min(next,doc.until);
      clearTimeout(timer);
      if (doc?.rows.length) {
        const earliest=Math.min(next,...doc.rows.map(p=>Math.min(Date.parse(p.lock),p.tail?.until??Infinity)).filter(t=>t>at));
        timer=setTimeout(()=>{if(alive()&&!W.document.hidden)update();},Math.max(80,Math.ceil(earliest-at)+20));
      }
    }
    async function load() {
      if (!gate()||pending||busy||clock()<next||W.document.hidden) return;
      const n=++serial, user=who(); pending=true;
      try {
        const answer=await api('onetime-room');
        if(n===serial&&user===who())accept(answer);
      } catch (_) {
        if(n===serial) {doc=null; next=clock()+30000;}
      } finally {
        if(n===serial){pending=false; if(user===who())update();}
      }
    }
    function state(p,r) {
      if (p.state==='started'||Date.parse(p.lock)<=clock()) return 'Started';
      if (!current()||p.state==='stale') return 'Check pending';
      if (p.state==='moved'&&finite(p.current_line)) return 'Moved to '+p.current_line;
      if (p.state==='changed') return 'Offer or grade changed';
      if (p.state==='unavailable') return 'No longer available';
      return active(p,r)?'Still '+p.line:'Check the board';
    }
    function card(p,i,admin) {
      const r=bookRow(p), same=!admin&&active(p,r), link=same&&publicLink(p,clock());
      const confirming=admin&&p.proof===confirm;
      const info=`<span>${e(BOOKS.get(p.book))} · CS2</span><h4>${e(p.player)}</h4>
          <strong>${word(p.side)} ${p.line} ${e(p.stat_label||p.stat)}</strong> · ${e(p.period_label||p.period)}
          <small>${e(p.match)} · <time>${e(fmt(p.start))}</time></small>`;
      let tools='';
      if (admin) tools=confirming ? `<p>Confirm this pick was already posted. Members will see its saved forecast in the room.</p>
        ${button('mark','Confirm already posted',i,'ot-main')}${button('cancel','Cancel')}` :
        button('confirm','Mark as posted',i);
      else {
        if (same) tools+=button('add','Add to slip',i,'ot-main');
        if (r && Date.parse(p.lock)>clock()) tools+=button('open','View card',i);
        if (link) tools+=`<a href="${e(link)}" target="_blank" rel="noreferrer noopener" data-ot="tail" data-ot-index="${i}">Tail on Underdog · ${p.tail.n} picks</a>`;
      }
      return `<article class="ot-card">
        <div class="ot-line"><div>${info}</div><span class="ot-status${same?' ot-live':''}">${admin?'Saved draft':e(state(p,r))}</span></div>
        <div class="ot-numbers"><span>Saved chance <b>${(100*p.chance).toFixed(1)}%</b></span><span>Grade <b>${e(p.grade)}</b></span>
        ${finite(p.projection)?`<span>Projection <b>${Number(p.projection.toFixed(2))}</b></span>`:''}
        ${finite(p.units)&&p.units>0?`<span>Stake <b>${p.units}U</b></span>`:''}</div>
        <small>${admin?'Saved '+e(fmt(p.forecast_at)):'Posted '+e(fmt(p.posted_at))}${!admin&&Number.isSafeInteger(p.tails)&&p.tails>=10?' · '+(p.tails_rounded?'≈':'')+p.tails+' members tracked since posting':''}</small>
        ${tools?`<div class="ot-actions">${tools}</div>`:''}</article>`;
    }
    function section(rows,admin) {
      const start=Math.min(admin?draftPage:page,Math.max(0,Math.ceil(rows.length/size)-1))*size;
      const items=rows.slice(start,start+size).map(([item,index])=>card(item,index,admin)).join('');
      const pager=rows.length>size?`<div class="ot-actions">${start?button(admin?'dp':'prev','Previous'):''}
        <span>${start+1}–${Math.min(rows.length,start+size)} of ${rows.length}</span>
        ${start+size<rows.length?button(admin?'dn':'next','Next'):''}</div>`:'';
      return `<div class="ot-grid">${items}</div>${pager}`;
    }
    function view(records) {
      if (actor!==who()) reset();
      if (!gate()) return '';
      if (!owner()) {drafts=null;confirm='';}
      pool=Array.isArray(records)?records:[];
      void load();
      const rows=(doc?.rows||[]).map((r,i)=>[r,i]).filter(([r])=>!H.book||H.book==='all'||H.book===r.book);
      if (!rows.length&&!owner()) return '';
      const admin=owner()?button(drafts?'hide':'drafts',drafts?'Hide drafts':'Verified drafts'):'';
      return `<section class="ot-room" aria-label="1Time Room">
        <div class="ot-head"><h3><span class="ot-tag" aria-hidden="true">1T</span>1Time Room</h3>
          <div class="ot-actions">${admin}${rows.length?button('check','Refresh'):''}</div></div>
        <p>Owner picks from the past 48 hours. Forecasts show the numbers saved at posting.</p>
        ${message?`<p class="ot-note" role="status">${e(message)}</p>`:''}
        ${owner()&&drafts?`<div class="ot-admin"><h4>Owner drafts</h4><p>Mark only picks you have already posted. This records them here and sends nothing elsewhere.</p>
          ${drafts.length?section(drafts.map((d,i)=>[d,i]),true):'<p>No other current drafts with a verified saved forecast.</p>'}</div>`:''}
        ${section(rows,false)}</section>`;
    }
    async function run(fn) {
      if (busy) return;
      const n=++serial, user=who();
      busy=true;pending=false;message='';update();
      const check=()=>n===serial && user===who() && !!gate();
      try { await fn(check,user); }
      catch (err) {
        if(check()) message=({changed:'The line or saved forecast changed. Reopen verified drafts.',
          rate_limit:'Please wait before checking again.',room_full:'The room is full. The oldest pick expires after 48 hours.',
          owner_only:'Your owner session is no longer available.'})[err?.doc?.error]||'The room could not refresh. Try again.';
      } finally {if(n===serial){busy=false;update();}}
    }
    root.addEventListener('click', event=>{
      const b=event.target.closest('[data-ot]');
      if(!b||!root.contains(b))return;
      const action=b.dataset.ot, i=Number(b.dataset.otIndex);
      if(action!=='tail') event.preventDefault();
      if(busy||!gate()||actor!==who()){event.preventDefault();return;}
      const p=doc?.rows[i], d=drafts?.[i];
      if(action==='tail'){
        if(!p||!active(p,bookRow(p))||publicLink(p,clock())!==b.href){event.preventDefault();update();}
        return;
      }
      if(action==='prev'||action==='next'){page=Math.max(0,page+(action==='next'?1:-1));update();return;}
      if(action==='check')return run(async check=>{const answer=await api('onetime-room?verify=1');if(check())accept(answer);});
      if(action==='open'||action==='add') {
        if(!p)return;
        const r=bookRow(p);
        if(action==='open'||!active(p,r)){if(r)env.openCard(key(r),'overview');return;}
        return run(async check=>{
          const answer=await api('onetime-room?verify=1');
          if(!check()||!alive())return;
          accept(answer);
          const after=doc?.rows.find(x=>x.posted_at===p.posted_at&&x.id===p.id&&x.book===p.book&&x.rev===p.rev&&x.read_rev===p.read_rev);
          const live=bookRow(p);
          if(after&&active(after,live)&&active(p,live))env.actions.add(key(live));
          else if(live)env.openCard(key(live),'overview');
          else message='This line is no longer on the board.';
        });
      }
      if(!owner())return;
      if(action==='drafts')return run(async (check,user)=>{
        const data=await api('onetime-drafts');
        if(!check()||!owner()||data?.member!==user||!Array.isArray(data.rows))return;
        drafts=data.rows.filter(x=>valid(x)&&/^[a-f0-9]{32}$/.test(x.proof));confirm='';draftPage=0;
      });
      if(action==='mark'&&d&&d.proof===confirm)return run(async (check,user)=>{
        const result=await api('onetime-room',{action:'mark',member:user,book:d.book,id:d.id,proof:d.proof});
        if(!check()||!owner()||result?.member!==user||!result.posted_at)return;
        confirm='';drafts=null;page=0;message='Saved to the room.';next=0;
        const answer=await api('onetime-room'); if(check())accept(answer);
      });
      if(action==='hide')drafts=null;
      if(action==='dn'||action==='dp')draftPage=Math.max(0,draftPage+(action==='dn'?1:-1));
      confirm=action==='confirm'&&d?d.proof:'';
      update();
    });
    return {view,badge};
  }
  const api={create,exact,publicLink};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  if(W)W.ScoutRoom=api;
})(typeof window==='undefined'?null:window);
