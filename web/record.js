(()=>{'use strict';const root=document.getElementById('record'),sports=['cs2','lol','nba','nfl'],label={cs2:'CS2',lol:'LoL',nba:'NBA',nfl:'NFL'};let seq=0;
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=x=>typeof x==='number'&&Number.isFinite(x);const pct=x=>num(x)?(x*100).toFixed(1)+'%':'—';const count=x=>typeof x==='number'?x.toLocaleString():'—';
const range=c=>Array.isArray(c)&&c.length===2&&num(c[0])&&num(c[1])?pct(c[0])+' to '+pct(c[1]):'—';
const where=()=>{const [s,v]=location.hash.slice(1).split('/');return{sport:sports.includes(s)?s:'cs2',view:v==='slips'?'slips':'props'};};
async function get(url){const r=await fetch(url,{credentials:'omit'});if(!r.ok)throw Error();return r.json();}
const counts=items=>{const li=items.filter(x=>num(x[0])).map(x=>`<li><b>${count(x[0])}</b> ${esc(x[1])}</li>`).join('');return li?`<ul class="counts" aria-label="Counts">${li}</ul>`:'';};
const status=d=>d.status&&d.status.text?`<p class="status" role="status" data-letters="${esc(d.status.letters)}">${esc(d.status.text)}</p>`:'';
const switcher=(d,view)=>d.slips_tab?`<nav class="view" aria-label="Record view"><button data-view="props" aria-pressed="${view==='props'}">Props</button><button data-view="slips" aria-pressed="${view==='slips'}">Slips</button></nav>`:'';
function chart(bins){const pts=bins.filter(b=>num(b.stated)&&num(b.hit));if(!pts.length)return'';
 const vals=pts.flatMap(b=>[b.lo,b.hi,b.hit,...(Array.isArray(b.ci)?b.ci:[])]).filter(num);let lo=Math.max(0,Math.floor(Math.min(...vals)*20)/20),hi=Math.min(1,Math.ceil(Math.max(...vals)*20)/20);if(hi-lo<.1)hi=Math.min(1,lo+.1);
 const W=320,H=220,L=40,R=16,T=16,B=30,x=v=>L+(v-lo)/(hi-lo)*(W-L-R),y=v=>H-B-(v-lo)/(hi-lo)*(H-T-B);const step=hi-lo>.3?.1:.05;let ticks='';for(let t=Math.ceil(lo/step-1e-9)*step;t<=hi+1e-9;t+=step){const v=Math.round(t*100);ticks+=`<text x="${x(t)}" y="${H-B+14}" text-anchor="middle">${v}</text><text x="${L-6}" y="${y(t)+3}" text-anchor="end">${v}</text>`;}
 const dots=pts.map(b=>{const ci=Array.isArray(b.ci)&&num(b.ci[0])&&num(b.ci[1])?`<line x1="${x(b.stated)}" x2="${x(b.stated)}" y1="${y(b.ci[0])}" y2="${y(b.ci[1])}" stroke="#8bb8ff" stroke-width="2"/>`:'';return `${ci}<circle cx="${x(b.stated)}" cy="${y(b.hit)}" r="${Math.min(9,3+Math.sqrt(b.n)/4)}" fill="#2471ed" stroke="#eef3fb"><title>${num(b.lo)&&num(b.hi)?Math.round(b.lo*100)+'–'+Math.round(b.hi*100)+'%: ':''}${count(b.n)} ${b.n===1?'pick':'picks'} · stated ${pct(b.stated)} · actual ${pct(b.hit)}</title></circle>`;}).join('');
 return `<svg class="rel-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Stated chance against share of picks won, one dot per 5-point bin"><line x1="${x(lo)}" y1="${y(lo)}" x2="${x(hi)}" y2="${y(hi)}" stroke="#5b6b82" stroke-dasharray="4 4"/><line x1="${L}" y1="${H-B}" x2="${W-R}" y2="${H-B}" stroke="#344256"/><line x1="${L}" y1="${T}" x2="${L}" y2="${H-B}" stroke="#344256"/>${ticks}${dots}<text x="${(L+W-R)/2}" y="${H-2}" text-anchor="middle">Stated chance %</text></svg>`;}
function reliability(bins){if(!(bins||[]).length)return'';
 return `<h3>Stated vs actual, in 5-point bins</h3><p>Each bin holds the picks whose stated chance fell inside it. The dashed line is where stated equals actual; each bar is the bin's 95% range from resampling whole matches, and bigger dots hold more picks.</p>${chart(bins)}<div class="table-wrap"><table><thead><tr><th>Stated bin</th><th>Picks</th><th>Stated</th><th>Actual</th><th>95% range</th></tr></thead><tbody>${bins.map(b=>`<tr><td>${num(b.lo)&&num(b.hi)?Math.round(b.lo*100)+'–'+Math.round(b.hi*100)+'%':'—'}</td><td>${count(b.n)}</td><td>${pct(b.stated)}</td><td>${pct(b.hit)}</td><td>${range(b.ci)}</td></tr>`).join('')}</tbody></table></div>`;}
function props(d){const t=d.totals||{},decided=num(t.wins)&&num(t.losses)?t.wins+t.losses:null,bands=d.bands||[],hasCi=bands.some(b=>Array.isArray(b.ci)),rich=Array.isArray(d.reliability);
 return `<div class="scores"><div><b>${count(t.wins)}–${count(t.losses)}</b><span>Wins–losses · ${count(t.pushes)} pushes</span></div><div><b>${pct(t.observed)}</b><span>Won of decided picks${Array.isArray(t.ci)?' · 95% range '+range(t.ci):''}</span></div><div><b>${pct(t.printed)}</b><span>Average stated chance</span></div></div>${rich?counts([[decided,'decided (wins plus losses)'],[t.pushes,'pushes, counted apart'],[t.void,'voids, left out'],[t.matches,t.match_word||'matches']]):''}<p>${esc(d.population)}</p><details><summary>How this record is counted</summary><p>${esc(d.rule)}</p></details><h3>Stated vs actual, by tier</h3><div class="table-wrap"><table><thead><tr><th>Tier</th><th>Decided</th><th>Stated</th><th>Actual</th>${hasCi?'<th>95% range</th>':''}</tr></thead><tbody>${bands.map(b=>`<tr data-record-band="${esc(b.name)}"><td>${esc(b.name)}</td><td>${typeof b.wins==='number'&&typeof b.losses==='number'?count(b.wins+b.losses):count(b.picks)}</td><td>${pct(b.printed)}</td><td>${pct(b.observed)}</td>${hasCi?`<td>${range(b.ci)}</td>`:''}</tr>`).join('')}</tbody></table></div>${reliability(d.reliability)}${d.calendar?.days?.length?`<h3>Last 30 days</h3><p>${esc(d.calendar.basis)}</p><div class="calendar">${d.calendar.days.map(x=>`<details><summary aria-label="${esc(x.date)}"><small>${esc(((d)=>Number.isFinite(d.getTime())?d.toLocaleDateString("en-US",{month:"short",day:"numeric",timeZone:"UTC"}):x.date)(new Date(x.date+"T12:00:00Z")))}</small><b>${pct(x.hit_rate)}</b><small>${count(x.decided)} decided</small></summary><p>${count(x.wins)} wins · ${count(x.losses)} losses · ${count(x.pushes)} pushes</p></details>`).join('')}</div>`:''}<p>Snapshot: ${esc(d.as_of||'not yet available')}. Each sport is reported separately.</p>`;}
function slips(s,sport){const l=s.legs||{},rows=(xs,h)=>(xs||[]).length?`<h3>${h}</h3><div class="table-wrap"><table><thead><tr><th>${h==='By platform'?'Platform':'Size'}</th><th>Settled</th><th>Every leg hit</th><th>A leg missed</th><th>Push or void leg</th></tr></thead><tbody>${xs.map(g=>`<tr><td>${esc(g.name)}</td><td>${count(g.settled)}</td><td>${count(g.all_hit)}</td><td>${count(g.missed)}</td><td>${count(g.push_or_void)}</td></tr>`).join('')}</tbody></table></div>`:'';
 return `<div class="scores"><div><b>${count(s.all_hit)}–${count(s.missed)}</b><span>Every leg hit – a leg missed</span></div><div><b>${pct(s.all_hit_rate)}</b><span>Settled slips with every leg hit</span></div><div><b>${count(s.settled)}</b><span>Settled slips</span></div></div>${counts([[s.tracked,'slips tracked'],[s.pending,'still settling'],[s.push_or_void,'settled with a push or void leg, counted apart'],[s.mixed,'mixed-sport slips included']])}<p>Slips members tracked in Grader's workspace that hold at least one ${esc(label[sport])} pick, test slips left out. A slip is settled when every leg has a result. A push or void leg is never a hit.</p>${counts([[l.hit,label[sport]+' legs hit'],[l.miss,'legs missed'],[l.push,'legs pushed'],[l.void,'legs voided'],[l.pending,'legs settling']])}${rows(s.by_size,'By size')}${rows(s.by_platform,'By platform')}`;}
// A deep link is a convenience for a published group. Missing groups keep the
// sport visible and never select a nearby band or expose an individual pick.
function locateBand(sport,view){
 const parts=location.hash.slice(1).split('/');
 if(view!=='props'||parts.length!==3||parts[0]!==sport||parts[1]!=='props')return;
 let band;
 try{band=decodeURIComponent(parts[2]);}catch{return;}
 const ok=sport==='cs2'||sport==='lol'?/^[A-F][+-]?$/.test(band):['50-55%','55-60%','60-65%','65%+'].includes(band);
 if(!ok)return;
 const row=Array.from(root.querySelectorAll('tr[data-record-band]')).find(x=>x.dataset.recordBand===band);
 if(!row){
   const h=root.querySelector('h3');
   if(h){const info=document.createElement('p');info.setAttribute('role','status');info.textContent='No published group matches '+band+' in this snapshot.';h.after(info);}
   return;
 }
 row.classList.add('record-target');row.tabIndex=-1;
 row.setAttribute('aria-current','true');
 requestAnimationFrame(()=>{if(row.isConnected){row.focus({preventScroll:true});row.scrollIntoView({block:'center',behavior:'instant'});}});
}
async function load(){const id=++seq,{sport,view}=where();document.querySelectorAll('[data-sport]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.sport===sport)));
/* QoL 2026-11-07: switching sport or view keeps the last record on screen, dimmed, until the next one arrives (no jump to one line of text and back) */
if(root.querySelector('h2')&&!root.querySelector('.error'))root.setAttribute('aria-busy','true');else root.textContent='Loading saved results…';
try{const d=await get('/api/record?sport='+sport);if(id!==seq)return;let body;
 if(view==='slips'&&d.slips_tab){try{const s=await get('/api/record/slips?sport='+sport);if(id!==seq)return;body=slips(s,sport);}catch(e){if(id!==seq)return;body='<div class="error"><h3>Slip record temporarily unavailable</h3><p>No result has been replaced with zero.</p></div>';}}
 else body=props(d);
 root.removeAttribute('aria-busy');root.innerHTML=`<h2>${label[sport]}</h2>${status(d)}${switcher(d,view)}${body}`;
 locateBand(sport,view);
 root.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{if(b.dataset.view!==view)location.hash=sport+(b.dataset.view==='slips'?'/slips':'');});
}catch(e){if(id===seq){root.removeAttribute('aria-busy');root.innerHTML='<div class="error"><h2>Record temporarily unavailable</h2><p>No result has been replaced with zero.</p><button id="retry">Retry</button></div>';document.getElementById('retry').onclick=load;}}}
const skip=document.querySelector('a.skip');if(skip)skip.onclick=e=>{e.preventDefault();root.focus();};
document.querySelectorAll('[data-sport]').forEach(b=>b.onclick=()=>{const w=where();if(w.sport!==b.dataset.sport)location.hash=b.dataset.sport+(w.view==='slips'?'/slips':'');});addEventListener('hashchange',load);load();})();
