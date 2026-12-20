/* The sportsbook group is independent of player entries. Drafts live only in memory.
   Only an explicit price check, save or record lookup makes a request. */
((root) => {
  'use strict';
  const books = {nba:['DraftKings'],nfl:['DraftKings'],cs2:['Thunderpick'],
    soccer:['BetRivers','DraftKings'],tennis:['BetRivers','DraftKings']};
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const expiry = q => Math.min(...[q.start,q.expires_at,q.market_expires_at].map(Date.parse));
  const live = (q,now) => Date.parse(q.seen_at)<=now && expiry(q)>now;
  const chosen = q => q.teams[q.side] || 'Draw';
  const format = q => {
    const value = q.prices[q.side];
    return q.kind === 'american' ? (value>0?'+':'')+value : Number.isInteger(value*10)?value.toFixed(2):String(value);
  };
  const exact = (a,b) => !!a && !!b && Object.keys(a).length===Object.keys(b).length &&
    Object.keys(a).every(k => JSON.stringify(a[k]) === JSON.stringify(b[k]));
  const same = (a,b) => ['sport','event','market_id','scope','start','kind','source','jurisdiction','side'].every(k=>a[k]===b[k])
    && a.prices[a.side]===b.prices[b.side] && JSON.stringify(a.teams)===JSON.stringify(b.teams);
  const region = (q) => q.source + (q.jurisdiction ? ' · ' + q.jurisdiction : '');
  const hasFinal = q => q.sport==='nba'||q.sport==='nfl';
  const terms = q => ({
    nba:'Full game. Only a verified ESPN final can show the winning team.',
    nfl:'Full game. Only a verified ESPN final can show the winning team. A tie stays unresolved.',
    soccer:'90 minutes plus stoppage time. Extra time and penalties are excluded. Results are unavailable.',
    tennis:'Match winner. Retirement and walkover rules vary by book. Results are unavailable.',
    cs2:'Series winner. Map results do not decide this record. Results are unavailable.'
  })[q.sport];
  const messages = {
    changed:'The price or its details changed. Remove this selection and choose the current quote.',
    expired:'This quote expired. Choose a current quote in Games.',
    refreshing:'The feed is refreshing. Check the quote again in a moment.',
    unverified:'The event or book could not be verified. Choose another quote.',
    invalid_offer:'This selection needs a current quote from Games.',
    unavailable:'This market is no longer available. Remove it or return to Games.',
    already_tracked:'This price is already in your records. Check the archive too.',
    missing:'This record is no longer available. Refresh your records.',
    limit:'You have 100 records. Remove an archived record to make room.',
    no_final:'No verified final is available yet. The saved price is unchanged.',
    rate_limit:'Please wait a moment before checking again.',
    account_changed:'Your account changed. Reload to see your records.'
  };

  function offers(r,info,now,hidden=[]) {
    const sport=r?.sport, event=r?.event;
    if (!books[sport] || !event?.id || !info?.market_id || !info.scope ||
        Math.floor(Date.parse(event.start_utc)/1000)!==Math.floor(Date.parse(info.start)/1000)) return [];
    const groups=[];
    for (const b of info.books||[]) {
      if (!b || b.reference_only || !books[sport].includes(b.source) || hidden.includes(b.source.toLowerCase()) ||
          b.kind!==(sport==='cs2'?'decimal':'american') || !Array.isArray(b.teams) || b.teams.length!==2 ||
          !b.teams.every(t=>typeof t==='string' && t.trim()) || b.teams[0]===b.teams[1] ||
          !Array.isArray(b.prices) || b.prices.length!==2 || (['soccer','tennis'].includes(sport) && !b.jurisdiction)) continue;
      const prices=sport==='soccer' ? [...b.prices,b.draw] : [...b.prices];
      if (!prices.every(v=>Number.isFinite(v) && (b.kind==='american'?Math.abs(v)>=100:v>1) && Math.abs(v)<=100000)) continue;
      const q={sport,event:event.id,market_id:info.market_id,start:info.start,scope:info.scope,
        source:b.source,kind:b.kind,prices,teams:[...b.teams],seen_at:b.seen_at,expires_at:b.expires_at,
        market_expires_at:info.market_expires_at,jurisdiction:b.jurisdiction||''};
      if (live(q,now)) groups.push((prices.length===3?[0,2,1]:[0,1]).map(side=>({...q,side})));
    }
    return groups.filter(group=>groups.filter(other=>other[0].source===group[0].source).length===1);
  }
  let instance;
  function create(env) {
    const {R,H,C,api}=env, doc=root.document, route='research-tickets';
    const now=()=>C.serverNow(), allowed=()=>env.allowed(), who=()=>R.me?.scratch===false && typeof R.me.member==='string'?R.me.member:'';
    const hidden=()=>H.research?.apps?.()?.hide||[];
    const pending=new Map(), listed=new Map(), panels=new Set();
    const act=(verb,label,id='',disabled=false,klass='')=>
      `<button type="button" data-rt="${verb}" data-rt-id="${esc(id)}" class="${klass}"${disabled?' disabled':''}>${esc(label)}</button>`;
    const when=stamp=>new Date(stamp).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
    let actor=who(), busy=false, history=null, serial=0, generation=0, due, raf, note='', confirm='', showArchive=false;
    let selectedPanel='', fault=false;
    const visible=q=>allowed().includes(q.sport);
    function reset() {
      generation++; pending.clear(); listed.clear(); panels.clear();
      busy=false; history=null; note=''; confirm=''; showArchive=false; selectedPanel=''; fault=false;
      actor=who();
    }
    function ready() {
      if (actor!==who()) reset();
      return !!actor && (!env.ready || env.ready());
    }
    function cleanBoard(sp) {
      const b=R.boards?.[sp];
      return !!b && !b.error && !b.invalid && !b.refreshFailed && !b.retry && !b.coverage?.quote_only;
    }
    function panel(where) {
      listed.clear();
      if (!ready()) return '';
      root.cancelAnimationFrame(raf);
      raf=root.requestAnimationFrame(paint);
      return `<section data-scout-tickets="${esc(where)}"></section>`;
    }
    function offer(r,info) {
      if (!ready() || !allowed().includes(r?.sport) || !cleanBoard(r.sport)) return '';
      return offers(r,info,now(),hidden()).map(group=>{
        const groupName=region(group[0]);
        return `<div class="rt-offer" role="group" aria-label="${esc(groupName)} moneyline">
          <small>${esc(groupName)} · Add to sportsbook slip</small>
          <div>${group.map(q=>{
            const id=String(++serial); listed.set(id,q);
            const text=chosen(q)+' '+format(q);
            return `<button type="button" data-rt="add" data-rt-id="${id}" aria-pressed="false" aria-label="${esc(text+' · '+groupName)}"><span aria-hidden="true">☆</span>${esc(text)}</button>`;
          }).join('')}</div>
          <button type="button" data-rt="review" class="rt-jump" hidden>Review sportsbook slip ↑</button></div>`;
      }).join('');
    }
    function row(q,entry,draft) {
      const id=entry.id, age=live(q,now()), checked=draft && entry.checked && entry.checked>now() && age;
      const line=chosen(q)+' '+format(q);
      const title=q.teams.join(' vs '), time=when(q.start);
      const price=`<div class="rt-info"><strong>${esc(line)}</strong><span>${esc(region(q))} · ${esc(q.scope)}</span></div>
        <div class="rt-desc">${esc(q.sport.toUpperCase())} · ${esc(title)} · ${esc(time)}</div>
        <div class="rt-desc">Price seen ${esc(when(q.seen_at))}${draft?'':' · Tracked '+esc(when(entry.tracked_at))}</div>`;
      let actions='',state='';
      if (draft) {
        const available=age&&cleanBoard(q.sport)&&!hidden().includes(q.source.toLowerCase());
        state=!age?'Quote expired':!available?'Market unavailable':checked?'Price verified. Tracking checks it again.':'Check the current price before tracking.';
        actions=act(checked?'track':'check',checked?'Track price':'Recheck price',id,busy||!available,'rt-main')+
          act('drop','Remove',id,busy);
      } else {
        const final=entry.result;
        if (final) {
          state='ESPN final · '+q.teams[0]+' '+final.scores[0]+' – '+q.teams[1]+' '+final.scores[1]+
            ' · '+q.teams[final.winner]+' won · Verified '+when(final.fetched_at);
        } else if (!hasFinal(q)) state='Price recorded. Result unavailable.';
        else state=Date.parse(q.start)>now()?'Awaiting game start':'No verified final on this record.';
        if (hasFinal(q) && Date.parse(q.start)<=now()) actions+=act('result',final?'Recheck result':'Check result',id,busy,'rt-main');
        actions+=act(entry.archived?'restore':'archive',entry.archived?'Restore':'Archive',id,busy);
        if (entry.archived) actions+=confirm===id ?
          act('delete','Delete permanently',id,busy)+act('cancel','Cancel',id,busy) : act('remove','Remove',id,busy);
      }
      return `<article class="rt-item" data-rt-item="${esc(id)}">${price}
        ${draft?'<div class="rt-terms">'+esc(terms(q))+'</div>':''}<div class="rt-state">${esc(state)}</div>
        <div class="rt-actions">${actions}</div></article>`;
    }
    function render(where) {
      const drafts=[...pending.values()].filter(x=>visible(x.offer));
      const active=(history||[]).filter(x=>visible(x.offer) && !x.archived);
      const archived=(history||[]).filter(x=>visible(x.offer) && x.archived);
      const mine=where==='mine', expanded=panels.has(where), showRecords=mine||selectedPanel===where;
      const text=mine?'Sportsbook picks':'Sportsbook slip';
      const count=mine?(history?active.length:null):drafts.length;
      const num=count===null?'':`<b>${count}</b>`;
      let body='';
      if (expanded) {
        const intro=(mine?'Research only. ':'Drafts stay in this tab. ')+'Tracking records a price and never places a bet.';
        const list=showArchive?archived:active;
        body=`<div class="rt-body"><div class="rt-desc">${intro}</div>
          ${mine?'':drafts.map(x=>row(x.offer,x,true)).join('')||
             '<div class="rt-empty">Choose a star next to a sportsbook price in Games. Selections stay in this tab until tracked.</div>'}
          <div class="rt-actions">${!mine?act('records',showRecords?'Hide records':'View records',where,busy):''}
          ${showRecords?act('reload','Refresh records','',busy)+act('archive-tab',showArchive?'Active ('+active.length+')':'Archive ('+archived.length+')','',busy):''}</div>
          <div class="rt-note" role="status"${fault?' data-error="true"':''}>${esc(note)}</div>
          ${showRecords&&history?`<div class="rt-desc">${showArchive?'Archived':'Tracked'} · ${active.length+archived.length} of 100 records used</div>
            <div class="rt-history">${list.map(x=>row(x.offer,x,false)).join('')||'<div class="rt-empty">No records here yet.</div>'}</div>`:''}
        </div>`;
      }
      return `<div class="rt-wrap"><button type="button" class="rt-head" data-rt="panel" data-rt-id="${where}" aria-expanded="${expanded}">
          <span>${text} ${num}</span><span>${expanded?'Hide':mine?'View records':drafts.length?'Review':'Show'} <i aria-hidden="true">${expanded?'−':'+'}</i></span>
        </button>${body}</div>`;
    }
    function paint() {
      const on=ready(), time=now(), stamps=[];
      for (const el of doc.querySelectorAll('[data-scout-tickets]')) {
        const html=on?render(el.dataset.scoutTickets):'';
        el.hidden=!on;
        if (el._rtMarkup===html && (html===''||el.childElementCount)) continue;
        const focus=el.contains(doc.activeElement)?doc.activeElement:null;
        const scroll=el.querySelector('.rt-history')?.scrollTop || 0;
        el.innerHTML=html; el._rtMarkup=html;
        const scrollBox=el.querySelector('.rt-history');
        if (scrollBox) scrollBox.scrollTop=scroll;
        if (focus) {
          const all=[...el.querySelectorAll('button')], id=focus.dataset.rtId, type=focus.dataset.rt;
          const target=all.find(x=>x.dataset.rt===type && x.dataset.rtId===id) ||
            all.find(x=>x.dataset.rtId===id) || all[0];
          if (target && !target.disabled) target.focus({preventScroll:true});
        }
      }
      for (const button of doc.querySelectorAll('[data-rt="add"]')) {
        const q=listed.get(button.dataset.rtId);
        const usable=on&&q&&live(q,time)&&visible(q)&&cleanBoard(q.sport)&&!hidden().includes(q.source.toLowerCase());
        button.disabled=!!busy||!usable;
        const picked=q&&[...pending.values()].some(d=>same(d.offer,q));
        button.setAttribute('aria-pressed',String(!!picked));
        if (button.firstElementChild) button.firstElementChild.textContent=picked?'★':'☆';
        if (usable) stamps.push(expiry(q));
      }
      for (const button of doc.querySelectorAll('.rt-jump')) {
        button.hidden=!button.parentElement.querySelector('[data-rt="add"][aria-pressed="true"]');
        button.disabled=busy;
      }
      for (const {offer:q,checked} of pending.values()) {
        if (expiry(q)>time) stamps.push(expiry(q));
        if (checked>time) stamps.push(checked);
      }
      if (panels.size) for (const saved of history||[]) {
        const starts=Date.parse(saved.offer.start);
        if (starts>time) stamps.push(starts);
      }
      root.clearTimeout(due);
      if (stamps.length) due=root.setTimeout(paint,Math.min(2147483000,Math.max(50,Math.min(...stamps)-time+20)));
    }
    function say(text,error=false) { note=text;fault=error; }
    async function run(label,fn) {
      if (busy||!ready()) return;
      const user=actor, turn=++generation;
      const ensure=answer=>{
        if (user!==who() || turn!==generation) throw Error('account_changed');
        if (answer && user!==answer.member) throw Error('account_changed');
        return answer;
      };
      busy=true; say(label); paint();
      try { await fn(ensure); }
      catch (err) {
        if (generation!==turn) return;
        const key=err?.doc?.error||err?.message;
        if (key==='account_changed'||err?.status===401||err?.status===403||user!==who()) {
          reset(); paint(); return;
        }
        say(messages[key]||(err?.status===429?messages.rate_limit:'Could not verify this request. Refresh records before trying again.'),true);
      } finally {
        if (generation===turn) { busy=false; paint(); }
      }
    }
    function load() {
      return run('Loading your records…',async ensure=>{
        const data=ensure(await api(route));
        if (!Array.isArray(data.tickets)) throw Error('missing');
        history=data.tickets; say('');
      });
    }
    function stage(id) {
      const q=listed.get(id);
      if (!q||!visible(q)||!cleanBoard(q.sport)||!live(q,now())||hidden().includes(q.source.toLowerCase())) return;
      const prior=[...pending.values()].find(d=>same(d.offer,q));
      panels.add('games'); selectedPanel=''; confirm='';
      if (prior) { pending.delete(prior.id); say('Selection removed.'); }
      else if (pending.size>=12) say('Review the 12 selections in this tab before adding another.',true);
      else {
        const draft='d'+(++serial);
        pending.set(draft,{offer:q,id:draft,checked:0,idem:root.crypto?.randomUUID?.()||'rt-'+Date.now()+'-'+serial});
        say('Added to your sportsbook slip.');
      }
    }
    async function edit(verb,id,where) {
      const x=pending.get(id), q=x?.offer;
      if (!x || !visible(q)) return;
      if (verb==='drop') { pending.delete(id); say('Selection removed.'); return paint(); }
      const check=verb==='check', time=now();
      if (!live(q,time)||!cleanBoard(q.sport)||hidden().includes(q.source.toLowerCase()) || !check && !(x.checked>time)) {
        x.checked=0; say(live(q,time)?messages.unavailable:messages.expired,true); return paint();
      }
      x.checked=0;
      return run(check?'Checking the current book price…':'Verifying and saving this price…',async ensure=>{
        if (check) {
          await api('team-odds?sport='+q.sport);
          ensure();
        }
        const result=ensure(await api(route,{member:actor,action:verb,offer:q,...(check?{}:{idem:x.idem})}));
        if (check) {
          if (!exact(result.offer,q) || !live(q,now())) throw Error('changed');
          x.checked=Math.min(expiry(q),Date.parse(result.checked_at)+20000);
          say('');
        } else {
          if (!exact(result.ticket?.offer,q)) throw Error('changed');
          pending.delete(id);
          history=history?[result.ticket,...history.filter(y=>y.id!==result.ticket.id)]:null;
          say('Price tracked. View it in My picks under Sportsbook picks.');
          if (history && where!=='mine') { selectedPanel=where;showArchive=false; }
        }
      });
    }
    async function modify(verb,id) {
      const record=history?.find(x=>x.id===id);
      if (!record||!visible(record.offer)) return;
      if (verb==='remove') { confirm=id; return paint(); }
      if (verb==='delete' && (confirm!==id||!record.archived)) return;
      confirm='';
      const action=verb==='delete'?'remove':verb;
      return run(action==='result'?'Checking the final score…':'Updating your records…', async ensure=>{
        if (action==='result') {
          if (!hasFinal(record.offer)) throw Error('no_final');
          await api('game-books?league='+record.offer.sport);
          ensure();
        }
        const result=ensure(await api(route,{action,member:actor,id}));
        if (action==='remove') history=history.filter(y=>y.id!==id);
        else {
          if (result.ticket?.id!==id) throw Error('missing');
          history=history.map(y=>y.id===id?result.ticket:y);
        }
        say(({archive:'Record archived.',restore:'Record restored.',remove:'Record removed.',result:'Final score verified.'})[action]);
      });
    }
    function click(e) {
      const target=e.target.closest?.('[data-rt]');
      if (!target || !target.closest('[data-scout-tickets],.rt-offer') || target.disabled) return;
      e.preventDefault(); e.stopPropagation();
      if (!ready() || busy) return paint();
      const verb=target.dataset.rt,id=target.dataset.rtId,where=target.closest('[data-scout-tickets]')?.dataset.scoutTickets;
      say('');
      if (verb==='add') stage(id);
      else if (verb==='review') {
        panels.add('games');selectedPanel='';paint();
        const area=doc.querySelector('[data-scout-tickets="games"]');
        area?.scrollIntoView({block:'center'});
        const first=area?.querySelector('[data-rt="check"]:not(:disabled),[data-rt="track"]:not(:disabled)');
        (first||area?.querySelector('.rt-head'))?.focus({preventScroll:true});
        return;
      }
      else if (verb==='panel') {
        if (panels.has(id)) panels.delete(id);
        else { panels.add(id); if (id==='mine') return void load(); }
      } else if (verb==='records') {
        selectedPanel=where===selectedPanel?'':where;
        if (selectedPanel) { showArchive=false;return void load(); }
      } else if (verb==='reload') return void load();
      else if (verb==='archive-tab') { showArchive=!showArchive;confirm=''; }
      else if (verb==='cancel') confirm='';
      else if (['check','track','drop'].includes(verb)) return void edit(verb,id,where);
      else if (['archive','restore','remove','delete','result'].includes(verb)) return void modify(verb,id);
      paint();
    }
    function dispose() {
      doc.removeEventListener('click',click,true);
      root.removeEventListener('pagehide',purge);
      root.removeEventListener('pageshow',paint);
      doc.removeEventListener('visibilitychange',paint);
      root.clearTimeout(due);root.cancelAnimationFrame(raf);
      reset();
    }
    function purge() { reset();paint(); }
    instance?.dispose();
    doc.addEventListener('click',click,true);
    root.addEventListener('pagehide',purge);
    root.addEventListener('pageshow',paint);
    doc.addEventListener('visibilitychange',paint);
    instance={offer,panel,paint,dispose};
    return instance;
  }
  const api={create,paint:()=>instance?.paint()};
  if (typeof module!=='undefined' && module.exports) module.exports={...api,offers,live,terms,exact,same};
  else root.ScoutTickets=api;
})(typeof window!=='undefined'?window:globalThis);
