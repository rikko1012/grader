/* Salary files and lineups exist only in this signed-in tab. */
(function(w){
  'use strict';
  const {e,icon,num,short,sign,pct,money,finite,sportLabel,ago,when,button,toggle,select,field,input,search,empty,mini,tabs,face,logo}=w.PGDeskUI;
  const D=w.PGDeskData,Score=w.PGDfsScore,Rules=w.PGDfsRules;
  const brands={draftkings:'DraftKings',fanduel:'FanDuel'},sides=['draftkings','fanduel'];
  const describe={projection:'Projected stats',partial:'Partial',average:'CSV average',none:'No estimate'};
  const label=a=>a?.positions?.join('/')||a?.role||'Position unlisted';
  const full=(s,r)=>r?.positions?.length?r.positions:String(r?.role||'').split(/[-/]/).filter(Boolean);
  const byName=(a,b)=>a.name.localeCompare(b.name,'en');
  // Avoid a minus sign when a deduction rounds to zero at the displayed precision.
  const pts=(n,d=1)=>finite(n)?num(Math.abs(n)<.5*10**-d?0:n,d):'N/A';
  const headline=name=>'<h3>'+e(name)+'</h3>';
  const stamp=x=>'<span class="pgd-pill">'+e(x)+'</span>';
  function compact(g){return g.away+' @ '+g.home;}
  const norm=s=>String(s||'').toLowerCase().trim();
  const playerKey=r=>[r.event,r.id].join('|');
  // A quoted CSV cell alone does not prevent spreadsheet formula execution.
  // Never treat text as numbers. Only values computed by the scorer are numeric.
  function csvCell(value){
    if(typeof value==='number'){
      if(!Number.isFinite(value))throw Error('Invalid lineup total');
      return String(Math.round(value*100000)/100000);
    }
    const s=String(value??'').replace(/[\p{Cc}\p{Cf}\u2028\u2029]/gu,' ').trim();
    const prefix=/^[=+@-]/.test(s.normalize('NFKC').trimStart())?"'":'';
    return '"'+prefix+s.replace(/"/g,'""')+'"';
  }
  w.PGDeskDFS=function(C){
    const {S,now,active,notify,draw}=C;
    const slates=new Map();
    let site='draftkings',doc=null,rules=null,until=Infinity,players=[],byId=new Map(),lock=new Set(),omit=new Set(),captain='',accepted=new Set();
    let chosen='',sortBy='points',pos='',q='',which='',transferring=false,prompt=false,fdTime='',msg='',limit=30,shown=[];
    let proof='',autoSolve=true,market=null,marketUntil=Infinity,practice=null,quick=null;
    let playerCutoff=Infinity;
    let shared=null,sharedTicket=0,checkedAlternate=-1,interacted=false,renewBy=Infinity,nextCheck=Infinity;
    let previewBoard=null,retryUntil=0,busyUntil=0,alternateMisses=0,memberEpoch=0;
    let parked=null,retryRead=0,misses=0;
    let siteChosen=false,manual=false,checking=false,attached=null,autoPaused=false,quickOpen=false,inspecting=false;
    let practiceSheet=null,practiceRevision=0,practiceBusy=false,practiceError='';
    function clearPracticeSheet(){practiceSheet=null;practiceBusy=false;practiceError='';practiceRevision++;}
    let dates=[],datesOpen=false,dateRevision=0;
    const approvals=new Set();
    function clearDates(){dates=[];datesOpen=false;dateRevision++;approvals.clear();}
    let worker=null,request=0,job=0,lineup=null,prior=null,blockedGames=new Set(),games=[],building=false,roster=false,form='all',loaded=null;
    const fp=()=>doc?.slate,brand=()=>brands[site],available=()=>rules&&slateOpen();
    const sport=()=>S.sport,formatted=t=>when(t,S.settings.zone);
    const find=id=>byId.get(id);
    const clean=()=>{limit=30;pos=which=q='';form='all';sortBy='points';};
    const handoff=w.PGDfsHandoff({site:()=>site,sport,brand,player:find,draw,
      allowed:()=>S.panel==='dfs'&&!!lineup&&rules&&!rules.custom&&slateOpen()&&active(),
      pending:()=>S.loading||building||transferring,
      items:()=>set.items(),current:currentResult,download,
      context:()=>({slate:fp(),players:doc.players,starts:new Map(games.map(g=>[g.id,g.start])),rules,now:now()})});
    const set=w.PGDfsSet({basis:rosterProof,player:find,slots:()=>rules?.slots?.length||0,locked:()=>lock.size,
      forget:handoff.reset,dirty,draw,change:next=>{lineup=next;}});
    function stop(){
      if(worker){worker.terminate();worker=null;}
      job++;building=false;
    }
    function reset(options){
      parked=null;
      clearPracticeSheet();
      stop();set.clear(true,options);proof='';autoSolve=true;autoPaused=false;attached=null;inspecting=false;chosen='';lineup=prior=null;blockedGames.clear();lock.clear();accepted.clear();omit.clear();captain='';msg='';roster=prompt=false;clean();
    }
    function release(full=false){
      cancelImport();clearDates();practice=null;
      pauseCentral();manual=quickOpen=interacted=false;shared=quick=null;
      reset();market=null;marketUntil=playerCutoff=Infinity;players=shown=games=[];byId.clear();doc=rules=loaded=null;fdTime='';until=Infinity;
      if(full){slates.clear();site='draftkings';siteChosen=false;memberEpoch++;retryUntil=busyUntil=alternateMisses=0;}
      // A previous NBA/NFL fallback is not the member's site preference.
      // College and hockey have automatic roster rules only for DraftKings.
      else if(!siteChosen&&!slates.size)site='draftkings';
    }
    // A lost base board is not a change of member or league. Revoke the
    // entire pool and every pending read, retaining only IDs and build settings.
    function boardOutage(){
      if(shared)suspend();
      const saved=parked,source=site,wait=retryRead,attempts=misses;
      release();
      retryRead=wait;misses=attempts;
      if(saved){site=source;interacted=true;holdSelections(saved);}
    }
    function cancelImport(){request++;transferring=false;}
    function chooseDoc(id){
      manual=true;pauseCentral();shared=null;
      reset();clearDates();practice=null;doc=slates.get(id)||null;
      if(doc&&(doc.slate.site!==site||doc.slate.sport!==sport()))doc=null;
      prompt=!doc;loaded=null;prepare();schedule();
    }
    function perSport(){return Array.from(slates.entries()).filter(([,v])=>v.slate.sport===sport()&&v.slate.site===site);}
    function pauseCentral(){
      parked=null;retryRead=misses=0;
      sharedTicket++;checking=false;renewBy=nextCheck=Infinity;previewBoard=null;
    }
    const jitter=ms=>ms+Math.floor(Math.random()*Math.min(3000,ms/5));
    // The desk rate limit applies to the member across sites and leagues.
    // It must survive a tab change or a proof expiring without renewing that proof.
    function respectLimit(err,epoch){
      if(epoch!==memberEpoch||err?.status!==429)return;
      const wait=Math.max(60000,Number.isFinite(err.retryAt)?err.retryAt-Date.now():0);
      retryUntil=Math.max(retryUntil,now()+jitter(wait));
      nextCheck=Math.max(nextCheck,retryUntil);
    }
    // A pending salary read is a wait request for this member. Do not
    // reset it on navigation, treat it as a withdrawal, or renew a lease.
    const canReadAt=()=>Math.max(retryUntil,busyUntil,retryRead);
    function waitForSalary(result,attempt){
      const seconds=Number.isSafeInteger(result.retryAfter)?result.retryAfter:3;
      const minimum=Math.min(30000,3000*2**Math.min(attempt,4));
      busyUntil=Math.max(busyUntil,now()+jitter(Math.max(minimum,seconds*1000)));
      nextCheck=canReadAt();
    }
    const identity=x=>JSON.stringify([x.revision,x.slate.site,x.slate.sport,x.slate.id,x.slate.format,x.slate.start]);
    const constrained=()=>!!(lock.size||omit.size||accepted.size||blockedGames.size||captain||
      set.count()>1||!autoSolve||autoPaused);
    // The lease bounds the use of salaries, including exports. Save only
    // IDs and controls, never the old players, scores, lineup or average approvals.
    function suspend(){
      if(!shared)return;
      const saved=constrained()&&slateDeadline()>now()?{
        key:identity(shared),lock:new Set(lock),omit:new Set(omit),blocked:new Set(blockedGames),
        captain,autoSolve,autoPaused,options:set.config()
      }:null;
      const opened=prompt;
      shared=doc=null;renewBy=Infinity;
      reset();clearDates();practice=null;S.panelOpen=false;prompt=opened;shown=[];
      holdSelections(saved);prepare();
    }
    function holdSelections(saved){
      parked=saved;
      if(saved)msg='Rechecking contest salaries. Your selections are saved.';
    }
    function withdraw(){
      if(!shared&&!parked)return;
      const paused=!!parked||constrained();
      shared=null;renewBy=Infinity;
      if(paused)manual=true;
      const opened=prompt;
      reset();clearDates();practice=null;doc=null;S.panelOpen=false;prompt=opened;
      prepare();
      if(paused)msg='The contest changed. Your previous lineup was cleared. Showing current projections.';
    }
    function issuedPublication(result,league,sent,t){
      return !!(result?.available===true&&result.slate?.id&&Number.isSafeInteger(result.now)&&Number.isSafeInteger(result.until)&&
        result.now<=t+4000&&result.now>=sent-8000&&result.until>result.now&&result.until<=D.parse(result.slate?.start)&&
        sent+75000>t&&sides.includes(result.slate?.site)&&result.slate.sport===league&&
        Array.isArray(result.players)&&result.players.length&&/^[a-f0-9]{32}$/.test(result.revision)&&Rules.forSlate(result.slate));
    }
    function currentPublication(result,league,sent,t){
      return issuedPublication(result,league,sent,t)&&result.until>t;
    }
    // A file passing the import checks need not support a complete lineup.
    // Try the other source once per renewal, with no UI switch until its
    // roster, rules, times and cap have all been checked on this board.
    function tryAlternate(withdrawn=false){
      const ticket=sharedTicket,league=sport(),board=S.data,original=shared,sent=now();
      const usable=()=>ticket===sharedTicket&&shared===original&&doc===original&&
        (withdrawn?!original:!!original&&slateOpen())&&
        !interacted&&!siteChosen&&!manual&&!slates.size&&!transferring&&!prompt&&!inspecting&&!S.panelOpen&&
        S.panel==='dfs'&&S.data===board&&loaded===board&&S.cfg?.slates&&board?.expires>now()&&
        sport()===league&&active()&&!document.hidden&&!S.loading&&
        autoSolve&&!autoPaused&&!building&&!lineup&&!prior&&!lock.size&&!omit.size&&!accepted.size&&!blockedGames.size&&!captain&&set.count()===1;
      if(sent<canReadAt()||checkedAlternate===ticket||!['nba','nfl'].includes(league)||!usable())return;
      checkedAlternate=ticket;
      const target=site==='draftkings'?'fanduel':'draftkings',epoch=memberEpoch;
      w.GraderBoard.deskGames('/api/upgrade/desk?sport='+league+'&desk_mode=slate&site='+target).then(result=>{
        // Honor a wait even if the phone went into the background.
        // Installing a roster still requires the full foreground check.
        if(epoch!==memberEpoch||ticket!==sharedTicket||sport()!==league||
           shared!==original||doc!==original||manual||S.panel!=='dfs')return;
        if(result?.pending===true){
          waitForSalary(result,alternateMisses++);
          C.next();
          return;
        }
        if(!usable())return;
        alternateMisses=0;
        const fresh=()=>usable()&&result?.slate?.site===target&&currentPublication(result,league,sent,now())&&
          D.dfsDeadline(result.slate)>now();
        if(!fresh())return;
        const layout=Rules.forSlate(result.slate),match=D.match(board,result.players,result.slate,new Set());
        const at=now();
        const pool=result.players.map(a=>projection(a,match.matched.get(a.id),match.starts.get(a.game),
          match.limits?.get(a.id),target,at)).filter(ready);
        if(pool.length<layout.slots.length||gaps(pool,layout).length)return;
        stop();
        const seq=++job,input={...inputs(pool,layout),seq,maxMs:1900};
        launch(input,resultSet=>{
          if(seq!==job)return;
          stop();
          if(!fresh()||pool.some(p=>!ready(p))||!w.verifyDfsPortfolio(input,resultSet))return;
          pauseCentral();reset();clearDates();practice=null;
          site=target;doc=shared=result;
          renewBy=Math.min(result.until,sent+75000);nextCheck=now()+45000;
          prepare();
          const eligibleNow=eligible();
          if(w.verifyDfsPortfolio(inputs(eligibleNow),resultSet)){
            proof=signature(eligibleNow);lineup=set.install(resultSet);roster=true;
          }else schedule();
          draw();C.next();
        });
      }).catch(err=>{
        respectLimit(err,epoch);
        if(ticket===sharedTicket&&active()&&[401,403,409].includes(err?.status))C.deny();
        // A missing optional file cannot withdraw the primary source.
      });
    }
    function central(){
      if(S.panel!=='dfs'||manual||!active()||!S.data)return;
      if(!S.cfg?.slates){withdraw();pauseCentral();return;}
      if(checking||transferring||document.hidden)return;
      if(now()<canReadAt()){nextCheck=canReadAt();return;}
      const ticket=++sharedTicket,league=sport(),sent=now(),epoch=memberEpoch;
      let source=site,delay=45000;
      const automatic=!siteChosen&&!shared&&!parked&&!prompt&&!slates.size&&['nba','nfl'].includes(league);
      const sameView=()=>ticket===sharedTicket&&active()&&S.panel==='dfs'&&sport()===league&&site===source;
      const current=()=>sameView()&&!manual;
      function defer(minimum=0){
        const backoff=Math.min(30000,3000*2**Math.min(misses++,4));
        delay=jitter(Math.max(backoff,minimum));
        retryRead=now()+delay;
      }
      checking=true;nextCheck=Infinity;
      // A preview and the completed receipt share the identical board. Only
      // the preview leaves loading set after the synchronous install returns.
      if(S.loading&&S.board&&S.cfg.receipts?.pending){
        const board=S.board;
        queueMicrotask(()=>{if(current()&&S.loading&&S.board===board)previewBoard=board;});
      }
      w.GraderBoard.deskGames('/api/upgrade/desk?sport='+encodeURIComponent(league)+'&desk_mode=slate&site='+(automatic?'auto':source))
        .then(result=>{
          if(!current())return;
          const t=now();
          if(shared&&renewBy<=t)suspend();
          // Admission pressure has no evidence of a withdrawal. Retry without
          // extending the current proof or resetting locks and exclusions.
          if(result?.pending===true){
            return waitForSalary(result,misses++);
          }
          const target=result?.slate?.site;
          if(result?.available===false&&!result.error&&!result.slate&&!result.players){
            misses=retryRead=0;
            if(!shared&&!parked)return;
            // A publication disappeared. Clear every old export first, then
            // check the other site now instead of missing a whole renewal.
            const untouched=!interacted&&!siteChosen&&!prompt&&!inspecting&&!S.panelOpen;
            withdraw();
            if(untouched)tryAlternate(true);
            return;
          }
          if(!issuedPublication(result,league,sent,t)||
             source!==target&&(!automatic||siteChosen||slates.size||inspecting||S.panelOpen))return defer();
          // A valid response can cross an earlier lock in transit. Its
          // deadline still supersedes the old export on this exact site.
          if(result.until<=t){
            if(source===target&&(shared||parked)){
              if((shared?identity(shared):parked.key)!==identity(result))withdraw();
              else suspend();
            }
            return defer();
          }
          misses=retryRead=0;
          // Initial auto already tried DraftKings when FanDuel came back.
          // Later renewals read only one site, so either one may need a fallback.
          if(automatic&&target==='fanduel')checkedAlternate=ticket;
          const key=identity(result);
          if(shared&&identity(shared)!==key||parked&&parked.key!==key)withdraw();
          // An in-flight CSV may still fail. Apply withdrawals above and
          // tighten the existing deadline, but never replace or extend
          // a shared lineup while the member's file is being checked.
          if(transferring){
            if(shared&&source===target)renewBy=Math.min(renewBy,result.until);
            return;
          }
          if(manual||prompt&&!shared)return;
          renewBy=Math.min(result.until,sent+75000);
          if(!shared){
            const saved=parked;
            reset(saved?.options);clearDates();practice=null;S.panelOpen=false;
            site=source=target;
            if(saved){
              lock=saved.lock;omit=saved.omit;blockedGames=saved.blocked;captain=saved.captain;
              autoSolve=saved.autoSolve;autoPaused=saved.autoPaused;
            }
            const locked=lock.size;
            doc=shared=result;prepare();
            if(lock.size!==locked){
              autoPaused=true;msg='A locked player is unavailable. Check the new pool before rebuilding.';
            }
          }
          schedule();
        }).catch(err=>{
          respectLimit(err,epoch);
          if(!current())return;
          if([401,403,409].includes(err?.status))return C.deny();
          if(err?.status===429){delay=0;return;}
          defer(Math.max(5000,Number.isFinite(err?.retryAt)?err.retryAt-Date.now():0));
        }).finally(()=>{
          // A withdrawn lineup with member locks pauses automation. The
          // original view still needs to clear its previous export controls.
          if(!sameView())return;
          if(shared&&renewBy<=now())suspend();
          checking=false;
          const t=now(),retry=canReadAt();
          nextCheck=manual?Infinity:retry>t?retry:t+delay;
          draw();C.next();
        });
    }
    function activate(){
      if(S.panel!=='dfs'){stop();handoff.reset();attached=null;clearPracticeSheet();if(transferring)cancelImport();
        if(shared){doc=shared=null;reset();loaded=null;}pauseCentral();return;}
      if(!doc&&loaded==null&&perSport().length){doc=perSport().slice(-1)[0][1];manual=true;}
      if(loaded!==S.data)prepare();
      central();schedule();
    }
    function expire(t){
      if(renewBy<=t){suspend();if(!manual)nextCheck=t;}
      if(nextCheck<=t){nextCheck=Infinity;central();}
      if(marketUntil<=t)marketUntil=Infinity;
      if(playerCutoff<=t){
        playerCutoff=Infinity;
        if(until>t){
          const refreshLeaders=quick?.unfilled;
          prepare();
          // If a salary changes eligibility, replace the entire strip from
          // today's eligible pool. A positional shortfall takes priority.
          if(refreshLeaders&&!quick)showLeaders();
        }
      }
      if(until<=t){
        clearPracticeSheet();
        stop();set.clear(true);proof='';autoSolve=false;lineup=prior=null;lock.clear();omit.clear();accepted.clear();captain='';until=Infinity;
        clearDates();attached=null;
        if(doc)msg='This contest has locked. Choose a later salary file.';
      }
    }
    const slateDeadline=()=>Math.min(D.parse(fp().start)||0,D.dfsDeadline(fp()));
    const slateOpen=()=>!!doc&&slateDeadline()>now()&&(!shared||now()<renewBy);
    function hasAverage(p){return !!(p&&['average','partial'].includes(p.basis)&&finite(p.score.average));}
    function avgAccepted(p){return hasAverage(p)&&accepted.has(p.id);}
    function inputPoints(p){return avgAccepted(p)?p.score.average:p.points;}
    function coverage(p){
      const c=p.score.coverage;
      return c?.total?c.count+'/'+c.total:'';
    }
    function grade(p){
      return p.basis==='partial'?'Partial':p.score.coverage?.complete?'Full':'Core';
    }
    function used(p){
      return avgAccepted(p)?'CSV avg':grade(p)+' '+coverage(p);
    }
    function approvable(p){
      return !!(available()&&hasAverage(p)&&!p.unavailable&&!blockedGames.has(p.game)&&!omit.has(p.id)&&
        p.start>now()&&p.dfsUntil>now()&&active()&&loaded===S.data&&S.data.expires>now()&&!S.loading&&!transferring);
    }
    function ready(a){
      return !!(a&&!a.unavailable&&a.start>now()&&a.dfsUntil>now()&&!blockedGames.has(a.game)&&!omit.has(a.id)&&
        ((a.basis==='projection'&&a.score.coverage?.core)||avgAccepted(a))&&finite(inputPoints(a)));
    }
    function objective(a){
      if(!a)return '';
      return JSON.stringify([a.id,a.team,a.game,a.positions,a.salary,a.captain_salary,a.points,a.basis,a.status,a.start,a.unavailable,
        a.score.average,a.score.coverage,a.score.missing,a.score.parts.map(p=>[p.stat,p.mean,p.source,p.weight]),a.profile?.formProof]);
    }
    // An unselected substitute can change the optimum just as a starter can.
    // Ignore clock-only refreshes so they cannot starve the solver.
    const signature=pool=>JSON.stringify([fp()?.id,site,captain,set.config(),[...lock].sort(),pool.map(objective).sort()]);
    function reconcile(fresh){
      if(S.panel!=='dfs'){loaded=null;return;}
      if(!doc&&loaded===null&&perSport().length){doc=perSport().slice(-1)[0][1];manual=true;}
      prepare(!fresh&&S.loading);
      if(fresh){
        const covered=S.loading&&previewBoard&&previewBoard===S.board;
        previewBoard=null;
        if(!covered)central();
      }
      schedule();
    }
    // Score the primary and the optional alternate with the same inputs and deadlines.
    function projection(a,profile,start,limit,target,at){
      const score=Score.score(sport(),target,a,profile?.stats||{});
      const dfsUntil=Math.min(D.dfsDeadline(a),profile?.dfsUntil??Infinity,limit??Infinity);
      const unavailable=!!profile?.out||!(dfsUntil>at);
      return {...a,pid:profile?.pid,profile,start,dfsUntil,score,points:score.points,basis:score.type,unavailable,
        text:norm([a.name,a.team,a.opponent,...a.positions].join(' '))};
    }
    function prepare(expiring=false){
      if(!S.data||S.panel!=='dfs')return;
      if(shared&&renewBy<=now()){suspend();return;}
      const old=byId;
      loaded=S.data;
      market=w.PGDfsMarket?.build(S.data,S.cfg);marketUntil=Infinity;
      rules=doc?(Rules.forSlate(fp())||practice):null;
      until=doc?slateDeadline():Infinity;
      playerCutoff=Infinity;
      let profiles,rosters,limits;
      if(doc){
        const match=D.match(S.data,doc.players,fp(),approvals);
        const current=match.dates||[];
        // Expiry, a different event or a different start always needs a
        // fresh confirmation. An old click cannot approve a changed list.
        if(current.length!==dates.length||current.some((x,i)=>x.proof!==dates[i].proof)){
          datesOpen=false;dateRevision++;
        }
        dates=current;
        approvals.clear();
        for(const g of dates)if(g.confirmed)approvals.add(g.proof);
        profiles=match.matched;
        limits=match.limits;
        games=fp().games.map(g=>({...g,label:compact(g),start:match.starts.get(g.id)}));
        rosters=doc.players;
      }else{
        const source=D.profiles(S.data);
        profiles=new Map(source.map(p=>[playerKey(p),p]));
        games=Array.from(S.data.games.values());
        rosters=source.filter(p=>Object.keys(p.stats).length).map(p=>({...p,id:playerKey(p),game:p.event,positions:full(sport(),p)}));
      }
      const starts=new Map(games.map(g=>[g.id,g.start]));
      if(practiceSheet&&practiceSheet.times!==practiceTimes())clearPracticeSheet();
      const at=now();
      players=rosters.map(a=>{
        const p=projection(a,profiles.get(a.id),starts.get(a.game),limits?.get(a.id),site,at);
        if(!p.unavailable)playerCutoff=Math.min(playerCutoff,p.dfsUntil);
        if(accepted.has(p.id)&&(!hasAverage(p)||p.unavailable||!old.has(p.id)||objective(old.get(p.id))!==objective(p)))accepted.delete(p.id);
        return p;
      });
      byId=new Map(players.map(x=>[x.id,x]));
      // The odds board also tracks combined props, provider-specific event
      // aliases and periods that cannot produce a fantasy row. Only list
      // games represented in the current pool. Keep imported slates intact.
      if(!doc){
        const visible=new Set(players.filter(inPool).map(p=>p.game));
        games=games.filter(g=>visible.has(g.id));
        if(which&&!visible.has(which))which='';
        if(pos&&!players.some(p=>inPool(p)&&p.positions.includes(pos)))pos='';
        if(form!=='all'&&!players.some(p=>inPool(p)&&p.basis===form))form='all';
      }
      quick=doc?null:w.PGDfsInstant.build(players,sport(),site,now());
      // Do not make a member open the roster to discover that a published
      // contest lacks a role. Show eligible players from that exact pool,
      // without a lineup total, CSV averages or an invalid export.
      if(shared&&rules&&slateOpen()){
        const pool=eligible(),missing=gaps(pool);
        if(missing.length){
          quick=w.PGDfsInstant.build(pool,sport(),site,at,true);
          const roles={DST:'a team defense',C:'a center',G:sport()==='nhl'?'a goalie':'a guard',F:'a forward',
            W:'a wing',D:'a defenseman',PG:'a point guard',SG:'a shooting guard',SF:'a small forward',PF:'a power forward',
            QB:'a quarterback',RB:'a running back',WR:'a receiver',TE:'a tight end',UTIL:'utility players',
            FLEX:'flex players',SFLX:'a superflex player',CPT:'a captain',MVP:'an MVP'};
          quick.missing=missing.length>2?'more eligible players':missing.map(name=>roles[name]||name).join(' and ');
        }
      }
      if(prior&&prior.basis!==rosterProof(prior.ids))prior=null;
      // The old board can expire while its replacement is in flight.
      // Pause before ordinary availability pruning forgets a locked ID.
      if(expiring&&shared&&Array.from(lock).some(id=>!ready(find(id)))){
        sharedTicket++;checking=false;nextCheck=Infinity;previewBoard=null;
        suspend();return;
      }
      const oldLocks=lock.size;
      for(const id of lock)if(!ready(find(id)))lock.delete(id);
      if(captain&&!ready(find(captain)))captain='';
      if((lineup||building)&&proof!==signature(eligible())){
        const lostLock=oldLocks!==lock.size;
        stop();set.clear();proof='';lineup=prior=null;
        msg='Player inputs changed. Rebuild to use the current numbers.';
        // Never silently undo a user constraint to force a new solution.
        if(lostLock){autoPaused=true;msg='A locked player is unavailable. Check the new pool before rebuilding.';}
        else schedule();
      }
      if(!find(chosen))chosen='';
      if(doc&&!slateOpen())expire(now());
    }
    const practiceTimes=()=>JSON.stringify(games.map(g=>[g.id,g.start]));
    const canPrefill=()=>active()&&S.panel==='dfs'&&site==='fanduel'&&!!doc&&!rules&&
      !transferring&&!S.loading&&loaded===S.data&&S.data?.expires>now()&&slateOpen()&&w.PGDfsCustom?.allowed(fp());
    async function practiceFile(file){
      if(!file||!canPrefill())return;
      clearPracticeSheet();practiceBusy=true;msg='';
      const turn=practiceRevision,source=doc,times=practiceTimes();
      const valid=()=>turn===practiceRevision&&source===doc&&canPrefill()&&practiceTimes()===times;
      draw();
      try{
        const text=await w.PGDfsCSV.read(file);
        if(!valid())return;
        const {contests,slots}=w.PGDfsFDEntries.inspectPractice({text,slate:fp(),players:doc.players,
          starts:new Map(games.map(g=>[g.id,g.start])),now:now()});
        if(valid())practiceSheet={contests,slots,times,selected:contests.length===1?contests[0]:''};
      }catch(err){
        if(valid())practiceError=err.message||'Check your FanDuel CSV Edit file.';
      }finally{
        if(turn===practiceRevision){practiceBusy=false;draw();}
      }
    }
    function custom(values){
      if(!doc||!slateOpen()||Rules.forSlate(fp()))return;
      if(practiceBusy||practice||transferring)return;
      try{
        if(practiceSheet&&(!canPrefill()||practiceSheet.times!==practiceTimes()||
            !practiceSheet.contests.includes(practiceSheet.selected)))throw Error('Choose a contest and check the current slate.');
        const config=w.PGDfsCustom.forSlate(fp(),values,practiceSheet);
        reset();practice=config;prepare();roster=true;
      }catch(err){
        msg=err.message||'Review the practice roster settings.';
      }
      draw();
    }
    function practiceForm(){
      if(!doc||!slateOpen())return '';
      if(practice)return '<div class="pgd-line pgd-practice"><b>Practice · '+practice.slots.length+' slots</b>'+
        button('practice-clear','Clear practice rules','','','pgd-text')+'</div>';
      if(rules)return '';
      const form=w.PGDfsCustom?.form(fp(),practiceSheet);
      if(!form)return '';
      let controls='';
      if(w.PGDfsFDEntries?.inspectPractice){
        const sheet=practiceSheet;
        const choose=sheet?select('practice-contest',[['','Choose contest'],...sheet.contests.map(id=>[id,'Contest '+id])],
          sheet.selected,'Practice contest'):'';
        controls='<div class="pgd-handoff">'+(sheet?
          '<div class="pgd-upload-row">'+choose+button('practice-manual','Clear template','','','pgd-text')+'</div>'+
          '<p class="pgd-note">Only roster slots were copied. Check the cap and team limits for this contest.</p>':
          '<label class="pgd-btn pgd-upload">'+icon('upload')+(practiceBusy?'Reading slots…':'Import roster slots')+
          '<input type="file" data-field="practice-file" accept=".csv,text/csv" aria-label="Import roster slots from CSV Edit" '+
          (practiceBusy||!canPrefill()?'disabled':'')+'></label>'+
          '<p class="pgd-note">Use a matching FanDuel CSV Edit file or enter the slots below. The file stays in this tab.</p>')+
          (practiceError?'<p role="alert" class="pgd-warn">'+e(practiceError)+'</p>':'')+'</div>';
      }
      // The desk restores in-progress form values across redraws. Never
      // restore a different file's cap, roster or contest confirmation.
      return '<details class="pgd-why" data-slate="'+e(fp().id)+'|'+practiceRevision+'"><summary>Set your own practice rules '+
        icon('down')+'</summary>'+controls+(practiceBusy||practiceSheet&&!practiceSheet.selected?'':form)+'</details>';
    }
    function eligible(){
      return available()?players.filter(ready):[];
    }
    function gaps(pool,layout=rules){
      if(!layout)return [];
      const missing=new Set(),represented=new Set(pool.map(p=>p.team));
      const positions=slot=>slot.positions;
      for(const slot of layout.slots){
        const list=positions(slot);
        const needed=layout.slots.filter(x=>x.name===slot.name).length;
        if(pool.filter(a=>!list.length||a.positions.some(p=>list.includes(p))).length<needed)missing.add(slot.name);
      }
      if(!missing.size){
        const seats=w.PGDfsInstant.vacancies(pool,layout.slots);
        if(seats)missing.add(seats===1?'one more eligible player':seats+' more eligible players');
      }
      if(layout.minGames>new Set(pool.map(p=>p.game)).size)missing.add('another game');
      if(layout.minTeams>represented.size)missing.add('another team');
      if(layout.minSkaterTeams>new Set(pool.filter(p=>!p.positions.includes('G')).map(p=>p.team)).size)missing.add('more skater teams');
      return [...missing];
    }
    function help(pool){
      const missing=gaps(pool);
      if(missing[0]?.includes('more eligible player'))return 'Needs '+missing.join(' and ')+'.';
      return missing.length?'Missing eligible players for '+missing.join(', ')+'.':'';
    }
    function schedule(){
      if(autoPaused||!autoSolve||building||lineup||!available()||!active()||document.hidden)return;
      const ticket=job;
      queueMicrotask(()=>{
        if(ticket!==job||!autoSolve||autoPaused||S.panel!=='dfs'||document.hidden||!active()||
            building||lineup||S.loading||transferring||loaded!==S.data||!(S.data?.expires>now())||
            !available())return;
        if(help(eligible())){tryAlternate();return;}
        run(true);
      });
    }
    function dirty(){
      autoPaused=true;
      stop();set.clear();if(lineup)prior=lineup;
      lineup=null;msg='';
    }
    async function upload(file){
      if(!file||transferring)return;
      const sportId=sport(),target=site,req=++request;
      if(!/\.csv$/i.test(file.name)||!file.size||file.size>2097152){msg='Choose a contest CSV up to 2 MB.';draw();return;}
      transferring=true;msg='';draw();
      const valid=()=>req===request&&active()&&S.panel==='dfs'&&sportId===sport()&&target===site;
      try{
        const raw=await w.PGDfsCSV.read(file);
        if(!valid())return;
        const {csv,entries}=w.PGDfsImport.read(raw,target);
        const body={csv,site:target};
        if(target==='fanduel'){
          const first=w.PGDfsFDEntries.startTime(csv,S.data,now());
          const chosen=fdTime?Date.parse(fdTime):null;
          const start=chosen===null?first:Math.min(chosen,first??Infinity);
          if(!Number.isFinite(start)||start<=now()){
            msg='Enter the first lock in device time. The board could not confirm every game start.';return;
          }
          body.start=new Date(start).toISOString();
        }
        const value=await w.GraderBoard.deskRules(sportId,body);
        if(!valid())return;
        if(value.slate?.sport!==sportId||value.slate?.site!==target||!(D.parse(value.slate.start)>now())||!Array.isArray(value.players)||!value.players.length)throw Error('slate');
        const key=target+'|'+sportId+'|'+value.slate.id;
        slates.delete(key);
        if(slates.size>=5)slates.delete(slates.keys().next().value);
        slates.set(key,value);
        chooseDoc(key);prompt=false;fdTime='';
        if(entries&&rules)attached={raw,doc};
        if(!rules)msg=w.PGDfsCustom?.form(fp())?'Salaries imported. Use your contest rules to build a practice lineup.':'Salaries imported. Player research is available for this format.';
        notify('Imported '+value.players.length+' players from '+brand()+'.');
      }catch(err){
        if(!valid())return;
        // A rejected upload did not invalidate the existing slate. Do not
        // blame the salary file or silently re-send it on capacity limits.
        if([401,403,409].includes(err.status))return C.deny();
        msg=[400,413,415,422,429].includes(err.status)&&typeof err.doc?.error==='string'&&err.doc.error?err.doc.error:
          err.status===429?'Salary imports are busy. Try again in a moment.':
          'Check the selected sport and site. Use the original CSV with its player list.';
      }finally{
        if(req===request){
          transferring=false;
          if(valid()){
            // The renewal timer can fire during a file read. Resume a
            // missed check without bypassing a delay or a manual import.
            if(!manual&&!checking&&nextCheck===Infinity)central();
            draw();schedule();C.next();
          }
        }
      }
    }
    function inputs(pool,layout=rules){
      return {...layout,...set.config(),players:pool.filter(ready).map(p=>({id:p.id,team:p.team,game:p.game,positions:p.positions,
        salary:p.salary,captain_salary:p.captain_salary,points:inputPoints(p)})),captain:captain||undefined,lock:Array.from(lock)};
    }
    function showLeaders(){
      if(shared&&slateOpen()&&!constrained()&&set.count()===1&&!lineup&&!building){
        quick=w.PGDfsInstant.build(eligible(),sport(),site,now(),true);
        quick.unfilled=true;
      }
    }
    function run(automatic=false){
      if(!available()||building||!slateOpen()||!(S.data?.expires>now())){msg='Choose an upcoming supported contest first.';draw();return;}
      autoPaused=false;
      const pool=eligible();msg=help(pool);
      if(msg){draw();return;}
      stop();
      proof=signature(pool);
      const seq=++job,importAtStart=request;
      const jobInput={seq,...inputs(pool),maxMs:1900};
      handoff.reset();
      const finish=result=>{
        if(!active()||job!==seq||S.panel!=='dfs')return;
        stop();
        if(!(until>now())||!(S.data?.expires>now())||!slateOpen()||proof!==signature(eligible())){
          msg='Inputs changed during the build. Check current lines and try again.';lineup=null;set.clear();
        }else if(!result.ok){
          msg=result.error||'No eligible lineup fits the current cap and locks.';
          if(automatic){
            // Even with every role present the cap or team limits can
            // prevent a lineup. Show only this publication's ready players.
            showLeaders();
            tryAlternate();
          }
        }
        else if(!w.verifyDfsPortfolio(jobInput,result)||result.ids?.length!==rules.slots.length||new Set(result.ids).size!==rules.slots.length||result.ids.some(id=>!ready(find(id)))||
            result.salary>rules.cap||!finite(result.points)||!finite(result.salary))msg='A lineup slot changed. Rebuild to check the cap again.';
        else{
          if(lineup)prior=lineup;
          lineup=set.install(result);
          // A newer replacement attempt may already have explained a rate limit.
          if(request===importAtStart)msg='';
          if(attached?.doc===doc&&!rules.custom){
            const raw=attached.raw;attached=null;
            handoff.prepare(raw);roster=true;
          }
          if(automatic){
            if(!inspecting&&!S.panelOpen)roster=true;
            // The in-page roster is the confirmation. A toast would cover
            // the Lineup and Review buttons on phones during every refresh.
          }else{
            roster=true;
            if(document.querySelector('.pgd-dfs-layout')?.clientWidth<900&&!S.panelOpen)C.showDrawer('lineup','');
          }
        }
        draw();
      };
      building=true;msg='';draw();
      launch(jobInput,finish);
    }
    function launch(jobInput,finish){
      const seq=jobInput.seq;
      const fallback=()=>{if(seq!==job)return;setTimeout(()=>{if(job===seq)finish(w.solveDfsPortfolio({...jobInput,maxMs:100}));},0);};
      try{
        worker=new Worker(w.ScoutV3?.tools?.deskAsset?.('dfs-solver.js')||'/v3/dfs-solver.js');
        worker.onmessage=ev=>{if(ev.data?.seq===seq)finish(ev.data);};
        worker.onerror=ev=>{ev.preventDefault();if(job===seq){worker?.terminate();worker=null;fallback();}};
        worker.postMessage(jobInput);
        setTimeout(()=>{if(job===seq)finish({error:'The builder timed out. Try again with a smaller player pool.'});},4300);
      }catch{fallback();}
    }
    function importForm(){
      const picker=e(JSON.stringify([memberEpoch,request,sport(),site,fp()?.id,shared?.revision]));
      return '<section class="pgd-card pgd-import"><div class="pgd-line"><h3>Import '+e(brand())+' salaries</h3>'+button('import',icon('close'),'Close import','','pgd-icon')+'</div>'+
        '<p class="pgd-note">'+(site==='draftkings'?'Use DKSalaries.csv or an Edit Entries CSV with the complete player list. A lineup builds as soon as the roster fits.':'Use a Players List or CSV Edit file. Game times come from the board. Enter an earlier contest lock if it applies.')+'</p>'+
        '<div class="pgd-upload-row">'+(site==='fanduel'?field('First lock override · device time',input('fdTime',fdTime,'First lock in device time','type="datetime-local"')):'')+
        '<label class="pgd-btn pgd-upload">'+icon('upload')+(transferring?'Reading salaries…':'Choose CSV')+'<input data-field="file" type="file" data-picker="'+picker+'" accept=".csv,text/csv" aria-label="Choose salary CSV" '+(transferring?'disabled':'')+'></label></div>'+
        '<p class="pgd-note">Only player and salary fields go to Prop Grader. Your entry details stay in this tab. Nothing is submitted to the contest.</p></section>';
    }
    function dateReview(){
      if(!dates.length||!slateOpen())return '';
      const count=dates.length-approvals.size,all=!count,stamp=String(dateRevision);
      const disabled=!available()||S.loading||transferring||loaded!==S.data||!(S.data?.expires>now());
      const heading=all?'Later kickoffs confirmed':count+' later kickoff'+(count===1?'':'s')+' to review';
      let list='';
      if(datesOpen){
        const byTime=new Map();
        for(const [i,g] of dates.entries()){
          if(!byTime.has(g.start))byTime.set(g.start,[]);
          const label=g.id.replace('@',' @ ');
          byTime.get(g.start).push(button('kickoff',(g.confirmed?icon('check',14):'')+e(label),
            label+' at '+when(g.start,'local')+' device time',stamp+'|'+i,g.confirmed?'is-on':'',
            'aria-pressed="'+g.confirmed+'"'+(disabled?' disabled':'')));
        }
        const rows=Array.from(byTime,([start,items])=>'<div class="pgd-source-toggles"><strong>'+
          e(when(start,'local'))+'</strong>'+items.join('')+'</div>').join('');
        list='<div id="pgd-kickoffs"><p class="pgd-note">Check these dates against your FanDuel contest. Times use your device’s time zone. Select games or confirm the full list.</p>'+
          '<div class="pgd-date-grid">'+rows+'</div>'+
          button('kickoffs-all',all?'Clear confirmed dates':'Confirm listed dates','',stamp,'pgd-primary',disabled?'disabled':'')+'</div>';
      }
      return '<section class="pgd-card pgd-dates">'+button('kickoffs',icon('games')+'<b>'+e(heading)+'</b><span>'+
        approvals.size+' / '+dates.length+'</span>'+icon('down'),'Review later game dates',stamp,'pgd-date-head',
        'aria-expanded="'+datesOpen+'"')+list+'</section>';
    }
    function reviewDate(k,key){
      const [version,n]=key.split('|');
      if(version!==String(dateRevision)||!dates.length||!slateOpen())return;
      if(k==='kickoffs'){datesOpen=!datesOpen;draw();return;}
      if(!datesOpen||!available()||S.loading||transferring||loaded!==S.data||!(S.data?.expires>now()))return;
      const single=k==='kickoff',item=dates[Number(n)];
      if(single&&!item)return;
      const select=single?!item.confirmed:approvals.size!==dates.length;
      for(const d of single?[item]:dates){
        if(select)approvals.add(d.proof);
        else approvals.delete(d.proof);
      }
      stop();set.clear();proof='';lineup=prior=null;msg='';autoSolve=false;dateRevision++;
      if(!single)datesOpen=false;
      prepare();draw();
      // Each confirmation invalidates the previous button keys. Keep the
      // selected game focused, or return to the summary when a long list
      // closes on a phone so the updated pool is still visible.
      const anchor=document.querySelector('.pgd-dates [data-desk=kickoffs]');
      const target=single?document.querySelectorAll('.pgd-dates [data-desk=kickoff]')[Number(n)]:anchor;
      target?.focus({preventScroll:true});
      if(!single&&anchor){
        const overview=document.querySelector('.pgd-dfs-overview');
        const b=(overview||anchor).getBoundingClientRect();
        const node=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
        if(!(overview||anchor).contains(node))anchor.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      }
    }
    // A research lineup exists on the very first board render. Positions
    // come from the sport, never from a different site's contest file.
    const sharedLeaders=()=>!!(shared&&(quick?.missing||quick?.unfilled)&&!lineup&&!building&&slateOpen()&&
      autoSolve&&!autoPaused&&!lock.size&&!omit.size&&!accepted.size&&!blockedGames.size&&!captain);
    const roleGap=()=>!!(quick?.missing&&sharedLeaders());
    function instantBlock(){
      if(!(S.data.expires>now()))return '';
      const priced=!!(doc&&rules&&!rules.custom&&lineup&&!building&&slateOpen()&&
        lineup.ids.every(id=>ready(find(id))&&!avgAccepted(find(id))));
      const gap=roleGap();
      if(!priced&&!gap&&((doc&&!sharedLeaders())||!quick?.rows?.length))return '';
      const rows=priced?lineup.ids.map((id,i)=>({id,slot:rules.slots[i].name,multiplier:rules.slots[i].multiplier||1})):quick.rows;
      const full=priced||quick.kind==='lineup',count=rows.length;
      const names=full?{nfl:'Projected offense',nhl:'Projected skaters'}:{};
      const title=gap&&!count?'Waiting for projections':priced?(set.count()>1?'Selected lineup':'Projected lineup'):names[sport()]||(full?'Projection lineup':'Projected leaders');
      const total=full?'<span class="pgq-total"><strong>'+pts(priced?lineup.points:quick.total)+'</strong> pts</span>':'';
      const subtitle=gap?(count?'Needs '+e(quick.missing)+' · Auto-build on':'Auto-build starts as soon as all positions are covered.'):priced?money(lineup.salary)+' used · '+money(rules.cap-lineup.salary)+' left':full?'By role · No salary cap':'By projected fantasy points';
      const cards=rows.map((r,i)=>{
        const p=find(r.id);
        if(!ready(p))return '';
        const value=pts(p.points*(r.multiplier||1));
        return button('instant','<span class="pgq-role">'+e(r.slot)+'</span>'+face(sport(),p,32)+
          '<span class="pgq-identity"><strong>'+e(p.name)+'</strong><small>'+e(p.team)+' vs '+e(p.opponent)+'</small></span>'+
          '<b>'+value+'</b>',p.name+', '+r.slot+', '+value+' projected points. Open breakdown',p.id,
          'pgq-player'+(chosen===p.id?' is-picked':''),chosen===p.id?'aria-pressed="true"':'aria-pressed="false"');
      }).join('');
      return '<section class="pgq'+(quickOpen?' is-open':'')+'"'+(gap?' data-gap="true"':'')+' aria-label="Automatic fantasy projections">'+
        '<div class="pgq-title"><div><h3>'+title+'</h3><p>'+subtitle+'</p></div>'+total+'</div>'+
        '<div class="pgq-grid" data-count="'+count+'">'+cards+'</div>'+
        (count>3?button('quick-more',(quickOpen?'Show fewer':'View all '+count+' players')+icon('down',14),'','','pgq-expand','aria-expanded="'+quickOpen+'"'):'')+
        '</section>';
    }
    function top(){
      const current=perSport(),type=fp()?.format;
      if(shared)current.unshift(['active',shared]);
      const slatesList=[['','Board projections'],...current.map(([k,a])=>{
        const label=a.slate.format==='showdown'?compact(a.slate.games[0]):'Classic · '+a.slate.games.length+' games';
        const time=formatted(D.parse(a.slate.start));
        return [k,a===shared?'Auto · '+time:current.length===1&&a.slate.format==='classic'?'Lock · '+time:label+' · '+time];
      })];
      const siteTabs='<div class="pgd-seg pgd-sites" role="group" aria-label="Scoring site">'+sides.map(k=>toggle('site',logo(k,brands[k])+brands[k],site===k,brands[k],k)).join('')+'</div>';
      const eligibleCount=players.filter(p=>p.basis==='projection'&&!p.unavailable).length;
      const head='<div class="pgd-controls pgd-dfs-head'+(doc?' pgd-imported':'')+'">'+siteTabs+(current.length?select('slate',slatesList,current.find(([,v])=>doc===v)?.[0]||'','Contest','pgd-contest'):'')+
        button('import',icon('upload')+'<span>Use contest CSV</span>','Import salary CSV','','pgd-soft','aria-expanded="'+prompt+'"')+(doc?button('forget',icon('close'),'Remove this slate','','pgd-icon'):'')+'</div>';
      return head+(prompt?importForm():'')+
        '<div class="pgd-dfs-overview'+(doc?' is-slate':quick?.rows.length?' pgq-intro':'')+'"><div><h2>'+e(sportLabel(sport()))+' '+e(doc?(type==='showdown'?'single game':'Classic'):'fantasy points')+'</h2><p>'+
        (doc?e(formatted(D.parse(fp().start)))+' · '+games.length+' game'+(games.length===1?'':'s')+' · '+num(players.length,0)+' players':'Full-game projections scored with '+e(brand())+' rules')+'</p></div>'+
        '<div>'+mini('Projected',num(eligibleCount,0),'is-accent')+(rules?mini('Salary cap',money(rules.cap)):mini('Games',num(games.length,0)))+'</div></div>'+
        instantBlock()+dateReview()+(msg?'<p role="status" class="pgd-warn">'+e(msg)+'</p>':'')+practiceForm();
    }
    function inPool(p){return !!doc||p.basis!=='none';}
    function poolFilters(){
      const positions=[...new Set(players.filter(inPool).flatMap(p=>p.positions))].filter(Boolean).sort();
      const gOpts=[['','All games'],...games.map(g=>[g.id,g.label])];
      return '<div class="pgd-pool-filter">'+search('find',q,'Find a player or team')+select('position',[['','All positions'],...positions.map(k=>[k,k])],pos,'Position')+
        select('gameOnly',gOpts,which,'Matchup')+select('basis',[['all','All sources'],['projection','Projected stats'],['partial','Partial'],...(doc?[['average','CSV averages'],['eligible','Eligible only'],['locked','Locked'],['omitted','Excluded']]:[])],form,'Fantasy source')+
        select('order',[['points','Points'],...(doc?[['value','Points / $1k'],['salary','Salary']]:[]),['name','A to Z']],sortBy,'Order players')+'</div>';
    }

    function status(p){
      const t=now();
      if(p.start&&p.start<=t)return 'Locked game';
      if(p.locked||(p.dfsUntil>0&&p.dfsUntil<=t)||(doc&&(fp().locked||slateDeadline()<=t)))return 'Locked';
      if(p.unavailable)return 'Unavailable';
      if(doc&&!p.start)return 'Check game time';
      if(blockedGames.has(p.game))return 'Game excluded';
      if(avgAccepted(p))return p.basis==='partial'?'CSV avg '+coverage(p):'Using CSV avg';
      if(p.basis==='partial'||p.basis==='projection')return used(p);
      return describe[p.basis];
    }
    function focusHeader(p,size=38){
      return '<span class="pgd-person">'+face(sport(),p,size)+'<span><b>'+e(p.name)+'</b><small>'+e([label(p),p.team,p.opponent?'vs '+p.opponent:''].filter(Boolean).join(' · '))+'</small></span></span>';
    }
    function poolRows(){
      const words=norm(q).split(/\s+/);
      const pool=players.filter(p=>inPool(p)&&(!pos||p.positions.includes(pos))&&
        (!which||p.game===which)&&words.every(k=>p.text.includes(k))&&
        (form==='all'||form===p.basis||form==='eligible'&&ready(p)||form==='locked'&&lock.has(p.id)||form==='omitted'&&omit.has(p.id)));
      const order=p=>p.unavailable?5:p.basis==='projection'?0:avgAccepted(p)?1:p.basis==='partial'?2:p.basis==='average'?3:4;
      const score=p=>inputPoints(p)??-10000;
      pool.sort((a,b)=>{
        if(sortBy==='name')return byName(a,b);
        if(sortBy==='salary')return b.salary-a.salary||byName(a,b);
        return order(a)-order(b)||(sortBy==='value'?(score(b)/b.salary-score(a)/a.salary):score(b)-score(a))||byName(a,b);
      });
      shown=pool.slice(0,limit);
      if(!inspecting&&chosen&&!pool.some(p=>p.id===chosen))chosen='';
      if(!doc&&!pool.length&&players.length&&players.every(p=>p.basis==='none'))return empty('More stats needed','These players have lines, but too few full-game stats to calculate fantasy points.',button('import','Import salaries','','','pgd-soft'));
      if(!pool.length)return empty(players.length?'No players match':'No current stat projections',players.length?'Try another position or change your filters.':'Import contest salaries for player research or choose another sport.',button(players.length?'clear':'import',players.length?'Reset filters':'Import salaries','','','pgd-soft'));
      if(!chosen||!find(chosen))chosen=pool[0].id;
      const orderById=(p,i)=>'<div class="pgd-pool-player'+(chosen===p.id?' is-selected':'')+(omit.has(p.id)||p.unavailable?' is-out':'')+'">'+
        button('athlete',focusHeader(p)+
          '<span class="pgd-cell pgd-dfs-points"><b>'+pts(inputPoints(p))+'</b><small>'+e(status(p))+'</small></span>'+
          (doc?'<span class="pgd-cell"><b>'+money(p.salary)+'</b><small>'+(finite(inputPoints(p))?pts(1000*inputPoints(p)/p.salary,2)+' / $1k':'')+'</small></span>':
            '<span class="pgd-cell"><b>'+e(coverage(p))+'</b><small>stats</small></span>')+
          icon('go',14),'View '+p.name+' scoring',i,'pgd-pool-data')+
          (doc?'<div class="pgd-pin-actions">'+(rules?button('lock',icon('lock',16),lock.has(p.id)?'Unlock '+p.name:'Lock '+p.name,p.id,'pgd-icon'+(lock.has(p.id)?' is-on':''),'aria-pressed="'+lock.has(p.id)+'" '+(ready(p)?'':'disabled')):'')+
            toggle('omit',icon('omit',16),omit.has(p.id),(omit.has(p.id)?'Restore ':'Exclude ')+p.name,p.id,'pgd-icon pgd-omit')+'</div>':'')+'</div>';
      return '<div class="pgd-pool-bar"><b>'+num(pool.length,0)+' players</b><span>'+e(doc?'Points · Salary':'Projected components')+'</span></div>'+
        '<div class="pgd-card pgd-pool'+(doc?' has-doc':'')+'">'+shown.map(orderById).join('')+
        (pool.length>limit?button('more-players','Show '+Math.min(30,pool.length-limit)+' more '+icon('down'),'More players','','pgd-text pgd-full'):'')+'</div>';
    }
    function marketRead(p){
      const rows=p.profile&&market?.forPlayer(p.profile,now());
      if(!rows?.length)return '';
      const content=rows.map(r=>{
        marketUntil=Math.min(marketUntil,r.until);
        const m=r.median,marker=finite(m.lo)&&finite(m.hi)?(m.lo===m.hi?short(m.lo):short(m.lo)+' to '+short(m.hi)):null;
        const bound=marker||(finite(m.lo)?'at least '+short(m.lo):finite(m.hi)?'at most '+short(m.hi):'');
        const data=r.anchors.map(a=>{
          const delta=r.comparison?.line===a.line?r.comparison.delta:null;
          const sources=a.sources.map(s=>'<div class="pgd-line"><span>'+logo(s.book,s.label)+' '+e(s.label)+'</span>'+
            '<span>'+e(ago(now(),s.seen))+'</span><b>'+pct(s.over)+'</b></div>').join('');
          return '<div class="pgd-ladder-price"><div class="pgd-line"><b>Over '+short(a.line)+'</b><small>'+a.n+(a.n===1?' source':' sources')+'</small><b>'+pct(a.over)+'</b></div>'+
            '<div class="pgd-track"><i style="width:'+Number((a.over*100).toFixed(2))+'%"></i></div>'+sources+
            (a.conditional?'<small>Pushes excluded</small>':'')+
            (finite(delta)?'<small>Grader '+pct(r.comparison.modelOver)+' · '+sign(delta*100)+' pts vs market</small>':'')+'</div>';
        }).join('');
        return '<details class="pgd-price-source"><summary><b>'+e(r.label)+'</b><span>Over '+short(r.nearest.line)+'</span><b>'+pct(r.nearest.over)+'</b>'+icon('down',13)+'</summary>'+
          (bound?'<p class="pgd-note">Market median · '+bound+'</p>':'')+
          (r.coherent?'':'<p class="pgd-note">These prices disagree across lines. No range calculated.</p>')+data+'</details>';
      }).join('');
      return '<section class="pgd-independent"><div class="pgd-line"><h3>What the books imply</h3><small>Over</small></div>'+
        '<p class="pgd-note">Tap a stat for the market prices. Each independent source has one vote after removing the margin. Fantasy points use the player projections above.</p>'+content+'</section>';
    }
    function assignedRole(p){
      const slot=rules?.slots?.[0];
      // A captain pin is only a request. Use the inspected player's actual
      // seat in the current solution and the salary from that exact slate.
      if(!lineup||lineup.ids[0]!==p.id||find(p.id)!==p||rules?.custom||
          fp()?.format!=='showdown'||fp().site!==site||fp().sport!==sport()||
          slot?.name!==(site==='draftkings'?'CPT':'MVP')||!(slot.multiplier>1)||
          !Number.isSafeInteger(p.captain_salary)||p.captain_salary!==p.salary*slot.cost||
          lineup.basis!==rosterProof(lineup.ids)||!currentResult())return null;
      const base=inputPoints(p),salary=priceAt(p,0);
      return {label:slot.name+' points',points:base*slot.multiplier,salary,
        detail:'<p class="pgd-note pgd-slot-math"><b>'+(avgAccepted(p)?'Approved CSV average':'Base points')+
          '</b> '+e(base)+' × '+short(slot.multiplier)+'<br><b>Base salary</b> '+
          money(p.salary)+' × '+short(slot.cost)+' = '+money(salary)+'</p>'};
    }
    function breakdown(p){
      if(!p)return empty('Select a player','Open a row to see where the fantasy points come from.');
      const parts=p.score.parts,all=parts.reduce((s,a)=>s+Math.abs(a.points),0)||1;
      const canUse=approvable(p),c=p.score.coverage,role=assignedRole(p);
      const title=role?role.label:p.basis==='partial'?'Partial points':'Fantasy points';
      const top='<div class="pgd-line">'+focusHeader(p,46)+(doc?stamp(money(role?.salary??p.salary)):'')+'</div>'+
        '<div class="pgd-hero"><div><strong>'+pts(role?.points??p.points)+'</strong><span>'+title+'<small>'+e(brand())+'</small></span></div>'+
        stamp(!role&&p.basis==='partial'&&avgAccepted(p)?'Partial '+coverage(p):status(p))+'</div>'+(role?.detail||'');
      const scale='<div class="pgd-mix" aria-hidden="true">'+parts.map((a,i)=>'<i class="pgd-part-'+(a.points<0?'loss':i%5)+'" style="flex:'+Math.abs(a.points)/all+'"></i>').join('')+'</div>';
      const note=p.basis==='average'?'The contest file supplies this average. It has no matchup adjustment.':
        p.basis==='partial'?c.count+' of '+c.total+' stats available. This subtotal lacks key stats and cannot enter a lineup.':
        p.basis==='none'?'There are too few matched stats to calculate a fantasy score.':
        c.count+' of '+c.total+' stats covered. '+(c.complete?'Each stat uses its contest weight.':'Core stats are included. Unavailable stats are omitted, so player totals can cover different stats.');
      const sourceWarning=p.status?'<p class="pgd-warn">Contest status · '+e(p.status)+'</p>':'';
      const list=parts.map((a,i)=>{
        const model=p.profile?.stats[a.stat];
        const form=model?.model==='history-p1'&&model.through;
        const title=form?'Weighted game history':a.probability?'Probability':'Projection';
        const range=model&&finite(model.lo)&&finite(model.hi)&&!a.probability?'<small>Model range '+short(model.lo)+' to '+short(model.hi)+'</small>':'';
        return '<div class="pgd-component"><span class="pgd-swatch pgd-part-'+(a.points<0?'loss':i%5)+'"></span>'+
          '<div><b>'+e(a.label)+'</b><small>'+e(a.source||brand())+(finite(a.line)?' · Line '+short(a.line):'')+'</small>'+
          (form?'<small>Through '+e(form)+'</small>':'')+range+'</div>'+
          '<span title="'+title+' × fantasy weight">'+(a.probability?pct(a.mean):pts(a.mean,2))+' × '+short(a.weight)+'</span><strong>'+pts(a.points,2)+'</strong></div>';
      }).join('');
      const formula='<p class="pgd-note">'+e(note)+'</p>'+sourceWarning+scale+list+
        (p.score.missing.length?'<details class="pgd-why"><summary>'+p.score.missing.length+' missing inputs'+icon('down')+'</summary><p>'+e(p.score.missing.join(', '))+'</p></details>':'');
      const accept=canUse?'<div class="pgd-fallback"><p>'+(avgAccepted(p)?'Lineup uses ':'Use ')+pts(p.score.average,2)+
        ' CSV points'+(p.basis==='partial'?' instead of the '+pts(p.points,2)+' subtotal':'')+'. This average has no matchup adjustment.</p>'+
        toggle('approve',avgAccepted(p)?'Remove CSV average':'I checked availability. Use CSV average',avgAccepted(p),'',p.id,'pgd-full')+'</div>':'';
      const pin=available()&&ready(p)?'<div class="pgd-pin-row">'+toggle('lock',icon('lock')+(lock.has(p.id)?'Locked':'Lock'),lock.has(p.id),'',p.id,'pgd-soft')+
        (fp().format==='showdown'?toggle('captain','1.5× '+rules.slots[0].name,captain===p.id,'',p.id,'pgd-soft'):'')+
        button('omit','Exclude','Exclude this player',p.id)+'</div>':'';
      const bonus=p.score.rangeKind==='components'?'<p class="pgd-note">If all components reach their individual low or high numbers together, the total spans '+pts(p.score.low)+' to '+pts(p.score.high)+' points. This is a scenario range.</p>':'';
      return top+pin+accept+scoringPair(p)+formula+marketRead(p)+bonus+(doc&&rules?button('lineup','See lineup '+icon('go',15),'See lineup','','pgd-full pgd-soft'):'');
    }
    // One board snapshot and one player. A contest average, captain slot or
    // salary is specific to its file and never follows a player to another site.
    function scoringPair(p){
      const at=now();
      if(doc||!p?.profile?.stats||p.basis!=='projection'||!p.score.coverage?.core||
          p.unavailable||p.ambiguous||!active()||S.loading||S.panel!=='dfs'||loaded!==S.data||
          !(p.start>at&&p.dfsUntil>at&&S.data?.expires>at))return '';
      const scores=sides.map(id=>id===site?p.score:Score.score(sport(),id,p,p.profile.stats));
      if(scores.some(s=>s.type!=='projection'||!s.coverage?.core||!finite(s.points)))return '';
      const [dk,fd]=scores.map(s=>new Map(s.parts.map(t=>[t.stat,t])));
      // The scorer retains four decimals. Use the two displayed amounts for
      // the explanation so subtracting the visible numbers always works.
      const cents=part=>!part?0:Math.sign(part.points)*Math.floor((Math.round(Math.abs(part.points)*1e4)+50)/100);
      const rows=Array.from(new Set([...dk.keys(),...fd.keys()]),key=>{
        const a=dk.get(key),b=fd.get(key);
        return {a,b,label:(a||b).label,diff:cents(a)-cents(b)};
      }).sort((a,b)=>Math.abs(b.diff)-Math.abs(a.diff));
      const top=rows[0];
      if(!top)return '';
      const deduction=(top.a?.points??0)<0||(top.b?.points??0)<0;
      const scoringSite=(top.diff>0)!==deduction?brands.draftkings:brands.fanduel;
      const amount=pts(Math.abs(top.diff)/100,top.diff%100?2:0)+(top.a&&top.b?' more':'')+(Math.abs(top.diff)===100?' point':' points');
      const summary=!top.diff?'The available stats score alike on both sites.':
        '<b>'+e(top.label)+'</b> · '+scoringSite+(deduction?' deducts ':' adds ')+amount+'.';
      const cell=part=>part?'<td>'+pts(part.points,2)+'</td>':'<td class="pgd-unused">N/A</td>';
      return '<details class="pgd-why pgd-scores"><summary>Compare scoring '+icon('down',15)+'</summary>'+
        '<table aria-label="Fantasy points by site"><thead><tr><th scope="col">Stat</th>'+
        '<th scope="col">Draft<wbr>Kings</th><th scope="col">Fan<wbr>Duel</th></tr></thead><tbody>'+
        rows.map(r=>'<tr><th scope="row">'+e(r.label)+'</th>'+cell(r.a)+cell(r.b)+'</tr>').join('')+
        '</tbody><tfoot><tr><th scope="row">Total</th>'+scores.map(s=>'<td>'+pts(s.points,2)+'</td>').join('')+
        '</tr></tfoot></table><p>'+summary+'</p><small>Base points from the same projections.'+
        (rows.some(r=>!r.a||!r.b)?' N/A means the stat adds no separate points on that site.':'')+
        '</small></details>';
    }
    // Compare only builds made from still-current inputs. A manually omitted
    // player can still be compared, but an unavailable, changed or withdrawn
    // forecast (or a withdrawn CSV approval) retires the old comparison.
    function rosterProof(ids){
      return JSON.stringify(ids.map(id=>{
        const p=find(id);
        return p&&[p.name,p.pid,avgAccepted(p),objective(p)];
      }));
    }
    function priceAt(p,i){
      return i===0&&fp().format==='showdown'?p.captain_salary??Math.round(p.salary*1.5):p.salary;
    }
    function changes(){
      if(!prior||!lineup||prior.basis!==rosterProof(prior.ids)||!slateOpen()||!(S.data.expires>now()))return '';
      const entries=r=>r.ids.map((id,i)=>({id,i,mul:rules.slots[i].multiplier||1}));
      const a=entries(prior),b=entries(lineup);
      const unique=(from,to)=>from.filter(x=>!to.some(y=>x.id===y.id&&x.mul===y.mul));
      const exits=unique(a,b),joins=unique(b,a);
      if(!exits.length&&!joins.length)return '';
      const moved=joins.some(x=>prior.ids.includes(x.id));
      const captainOnly=moved&&joins.every(x=>prior.ids.includes(x.id));
      const change=Math.round(lineup.points*100)-Math.round(prior.points*100);
      const cost=lineup.salary-prior.salary;
      const item=({id,i,mul})=>{
        const p=find(id);
        return '<li><span><strong>'+e(p.name)+'</strong><small>'+e(p.team)+' · '+e(rules.slots[i].name)+
          (mul===1?'':' · '+short(mul)+'×')+(avgAccepted(p)?' · CSV avg':'')+'</small></span><span>'+
          pts(inputPoints(p)*mul,2)+' pts<small>'+money(priceAt(p,i))+'</small></span></li>';
      };
      const list=(label,items)=>'<section><h4>'+label+'</h4><ul>'+items.map(item).join('')+'</ul></section>';
      return '<details class="pgd-why pgd-build-diff"><summary>'+(captainOnly?'1.5× change':'Lineup changes')+'<b>'+sign(change/100,2)+' pts</b>'+icon('down')+'</summary>'+
        '<p>Projected points '+pts(prior.points,2)+' → '+pts(lineup.points,2)+'</p>'+
        '<p>'+(cost===0?'Same salary':money(Math.abs(cost))+(cost>0?' more used':' freed'))+' · '+money(rules.cap-lineup.salary)+' left</p>'+
        list(moved?'Current slots':'In',joins)+list(moved?'Previous slots':'Out',exits)+'</details>';
    }
    function rosterBody(){
      if(!rules)return empty('Roster rules unavailable','You can still inspect individual scores and salaries.');
      const pool=eligible(),rosterSet=lineup?.ids.map(find)||[];
      const projections=rosterSet.filter(avgAccepted).length;
      const left=rules.cap-(lineup?.salary??0);
      const mode=fp().format==='showdown';
      const header='<div class="pgd-line"><h2>'+(S.panelOpen?e(sportLabel(sport())+' '+(mode?'Showdown':'Classic')):'Lineup')+'</h2>'+stamp(rules.custom?'Custom practice':brand())+'</div><div class="pgd-breakdown">'+
        mini('Points',lineup?pts(lineup.points,2):'Open','is-accent')+mini('Used',money(lineup?.salary||0))+mini('Left',money(left))+'</div>'+
        '<div class="pgd-track pgd-used"><i style="width:'+Math.min(100,(lineup?.salary||0)*100/rules.cap)+'%"></i></div>';
      const slots=rules.slots.map((slot,i)=>{
        const p=rosterSet[i],salary=p&&priceAt(p,i);
        const part='<span class="pgd-slot-name">'+e(slot.name)+'</span>';
        if(!p)return '<div class="pgd-slot">'+part+'<span>Open</span><small>'+e(slot.positions.join('/'))+'</small></div>';
        return button('slot',part+'<span><strong>'+e(p.name)+'</strong><small>'+e(p.team)+' · '+money(salary)+' · '+used(p)+'</small></span>'+
          (lock.has(p.id)?icon('lock',14):'')+'<b>'+pts(inputPoints(p)*(slot.multiplier||1))+'</b>','Inspect '+p.name+' · '+used(p),p.id,'pgd-slot');
      }).join('');
      const warning=help(pool);
      const old=changes();
      const first=mode?'<span>Captain scores 1.5×</span>':'';
      const controls='<div class="pgd-line"><b>'+pool.length+' eligible</b><span>'+lock.size+' locked · '+omit.size+' excluded</span></div>'+
        (lock.size?'<div class="pgd-locks">'+[...lock].map(id=>button('lock',e(find(id)?.name)+(id===captain?' 1.5×':'')+icon('close',13),'Unlock '+find(id)?.name,id,'pgd-soft')).join('')+'</div>':'')+
        (warning?'<p class="pgd-warn">'+e(warning)+'</p>':'')+first+set.controls()+
        button('solve',building?'Building…':set.caption(lineup),set.count()===1?'Build lineup':set.caption(lineup),'','pgd-primary pgd-full',building||!slateOpen()||roleGap()?'disabled':'')+
        (slateOpen()?'<div class="pgd-auto">'+toggle('auto-solve',icon(autoSolve?'check':'refresh',15)+'Rebuild when projections change',autoSolve,'Rebuild when projections change','','pgd-full')+
          (autoSolve?'<p class="pgd-note">Updates automatically while this tab is open. A lost player lock stops the rebuild.</p>':'')+'</div>':'')+
        '<div class="pgd-line'+(lineup?' pgd-locks':'')+'">'+button('reset-lineup',lineup?'Clear':'Clear choices','Clear choices','','pgd-text')+
        (lineup?button('copy',icon('copy',15)+'Copy','Copy lineup','','pgd-soft')+
          button('save-csv','Save CSV','Save CSV for research','','pgd-soft'):'')+'</div>';
      return header+(S.panelOpen&&msg?'<p role="status" class="pgd-warn">'+e(msg)+'</p>':'')+controls+set.summary()+old+handoff.view()+(lineup?'<p class="pgd-note">'+(set.count()>1?'Each lineup accounts for earlier selections.':lineup.optimal?'Highest eligible total under current inputs.':'Best total found before the time limit.')+(projections?' Includes '+projections+' approved CSV average'+(projections===1?'':'s')+'.':'')+'</p>':'')+slots+
        '<p class="pgd-note">Core totals omit uncovered stats. Partial scores are excluded. Approved CSV averages replace the whole player score. Check starters before lock. This builder does not submit entries.</p>';
    }
    function eventSelection(){
      if(!doc||!rules||games.length<2)return '';
      const inTime=games.filter(g=>g.start>now());
      return '<details class="pgd-why pgd-pool-games"><summary>Games in lineup · '+inTime.filter(g=>!blockedGames.has(g.id)).length+' of '+games.length+icon('down')+'</summary>'+
        '<div class="pgd-source-toggles">'+inTime.map(g=>toggle('game',e(g.label),!blockedGames.has(g.id),g.label,g.id)).join('')+'</div><p class="pgd-note">'+
        (inTime.length<games.length?'Only upcoming games with confirmed times can be included. ':'')+
        'Exclude a game here to keep it out of the lineup. The player list filters only change what you see.</p></details>';
    }
    function view(){
      if(loaded!==S.data)prepare();
      marketUntil=Infinity;
      const rows=poolRows(),p=find(chosen),gap=sharedLeaders();
      const menu=doc&&rules?'<div class="pgd-dfs-tools">'+tabs('right-pane',[['profile','Breakdown'],['lineup','Lineup']],roster?'lineup':'profile','View')+
        button('lineup',icon('dfs')+(lineup?'Lineup · '+pts(lineup.points):'Lineup · '+lock.size+' locked'),'View lineup','','pgd-show-lineup pgd-soft')+'</div>':'';
      const layout='<section class="pgd-results">'+eventSelection()+poolFilters()+rows+'</section>';
      const right=roster&&rules?rosterBody():breakdown(p);
      const details='<aside class="pgd-card pgd-focus" data-scroll="dfs">'+(S.panelOpen?'<div class="pgd-sheet-top"><strong>'+e(roster?'Lineup':'Player detail')+'</strong>'+button('hide',icon('close'),'Close details','','pgd-icon')+'</div>':menu)+right+'</aside>';
      return top()+'<div class="pgd-dfs-layout pgd-main">'+layout+
        (S.panelOpen?'<div class="pgd-overlay" role="dialog" aria-modal="true" aria-label="Fantasy research"><button type="button" class="pgd-backdrop" data-desk="hide" aria-label="Dismiss" tabindex="-1"></button>'+details+'</div>':details)+
        (doc&&rules?'<div class="pgd-floating">'+button('lineup',icon('dfs')+(gap?'View roster':lineup?'Review lineup':'Lineup · '+lock.size+' locked'),'Open your lineup','',lineup||gap?'pgd-primary':'pgd-soft')+
          (gap?'':button('solve',building?'Building…':set.caption(lineup,true),'','',lineup?'pgd-soft':'pgd-primary',building||!slateOpen()?'disabled':''))+'</div>':'')+'</div>';
    }

    function fieldAction(k,v,el){
      interacted=true;
      if(set.field(k,v)||handoff.field(k,v,el))return;
      if(k==='practice-file')return practiceFile(el.files?.[0]);
      if(k==='practice-contest'&&practiceSheet){
        practiceSheet.selected=practiceSheet.contests.includes(v)?v:'';
        practiceRevision++;msg='';draw();return;
      }
      if(k==='file')return upload(el.files?.[0]);
      if(k==='slate'){
        cancelImport();
        if(v==='active'&&shared)return;
        chooseDoc(v);
      }
      else if(k==='fdTime'){
        if(transferring&&fdTime!==v){cancelImport();fdTime=v;draw();}
        else fdTime=v;
        return;
      }
      else if(k==='find'){if(q===v)return;q=v;}
      else if(k==='position')pos=v;
      else if(k==='gameOnly')which=v;
      else if(k==='basis')form=v;
      else if(k==='order')sortBy=v;
      else return;
      if(k!=='order')inspecting=false;
      limit=30;draw();
    }
    function currentResult(){
      if(!active()||S.panel!=='dfs'||!lineup||!rules||!slateOpen()||loaded!==S.data||
         S.loading||building||transferring||proof!==signature(eligible())||
         lineup.ids.length!==rules.slots.length||!lineup.ids.every(id=>ready(find(id))))return false;
      // The check of a large salary pool itself takes time.
      if(!set.validate(inputs(eligible())))return false;
      const t=now();
      return t<until&&t<playerCutoff&&t<renewBy&&t<S.data.expires;
    }
    function saveCsv(all=false){
      if(!currentResult()){notify('Check the current lineup before saving.');return;}
      const rows=[['Slot','Player','Provider ID','Team','Position','Salary','Projected fantasy points',
        'Basis','Player source','Site','Sport','Purpose']];
      if(all)rows[0].unshift('Lineup');
      for(const [n,entry] of (all?set.items():[lineup]).entries())for(const [i,id] of entry.ids.entries()){
        const p=find(id),slot=rules.slots[i],special=i===0&&fp().format==='showdown';
        const basis=avgAccepted(p)?'Approved CSV average':used(p)+' stats';
        const sources=avgAccepted(p)?brand():[...new Set(p.score.parts.map(a=>a.source))].join(' / ');
        rows.push([...(all?[n+1]:[]),slot.name,p.name,special?p.captain_id:p.id,p.team,label(p),
          special?p.captain_salary:p.salary,inputPoints(p)*(slot.multiplier||1),basis,sources,brand(),
          sportLabel(sport()),rules.custom?'Custom practice':'Research']);
      }
      try{
        const body='\uFEFF'+rows.map(row=>row.map(csvCell).join(',')).join('\r\n')+'\r\n';
        const name='prop-grader-'+sport()+'-'+site+'-'+(rules.custom?'practice':'research')+(all?'-set':'')+'.csv';
        download(name,body);
      }catch{notify('CSV saving is unavailable here. Try Copy instead.');}
    }
    function download(name,body){
        const data=new Blob([body],{type:'text/csv;charset=utf-8'});
        if(!currentResult())throw Error('Lineup expired. Check the latest inputs.');
        if(document.documentElement.hasAttribute('data-pg-iphone')){
          // Some iPhone WebViews cannot share CSV via Web Share. The native
          // download delegate accepts local text/csv blobs on the same tap.
          // Never retry after opening the share sheet, including on cancel.
          let files;
          try{
            const candidate=[new File([data],name,{type:'text/csv'})];
            if(typeof navigator.share==='function'&&navigator.canShare?.({files:candidate}))files=candidate;
          }catch{}
          if(files){
            navigator.share({files}).catch(err=>{
              if(err?.name!=='AbortError'&&active())notify('Could not save the file. Try Copy instead.');
            });
            return;
          }
        }
        const a=document.createElement('a');
        if(!('download' in a))throw Error('Downloads unavailable');
        const url=URL.createObjectURL(data);
        try{a.href=url;a.download=name;a.hidden=true;document.body.appendChild(a);a.click();}
        finally{a.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);}
    }
    function copy(){
      if(!currentResult()){notify('Check the current lineup before copying.');return;}
      const lines=[(rules.custom?'Custom practice · ':'')+brand()+' · '+sportLabel(sport())+' · '+formatted(D.parse(fp().start)),...lineup.ids.map((id,i)=>{
        const p=find(id);return rules.slots[i].name+'  '+p.name+' ('+p.team+') · '+used(p);
      }),money(lineup.salary)+' · '+pts(lineup.points,2)+' estimated points'];
      if(!navigator.clipboard?.writeText){notify('Copy is unavailable in this browser.');return;}
      try{navigator.clipboard.writeText(lines.join('\n')).then(()=>notify('Lineup copied.'),()=>notify('Clipboard access is unavailable.'));}
      catch{notify('Clipboard access is unavailable.');}
    }
    function act(k,key,el){
      interacted=true;
      if(handoff.act(k))return;
      if(k==='site'&&sides.includes(key)){
        siteChosen=true;
        if(key!==site){release();site=key;activate();}
      }
      else if(k==='practice-clear'&&doc){reset();practice=null;prepare();}
      else if(k==='practice-manual'&&doc){clearPracticeSheet();msg='';}
      else if(k==='forget'&&doc){cancelImport();const item=perSport().find(([,v])=>v===doc);if(item)slates.delete(item[0]);chooseDoc('');}
      else if(k==='import'){if(prompt)cancelImport();prompt=!prompt;msg='';if(!prompt)central();}
      else if(k==='kickoffs'||k==='kickoff'||k==='kickoffs-all')return reviewDate(k,key);
      else if(k==='clear')clean();
      else if(k==='more-players')limit+=30;
      else if(k==='solve')return run();
      else if(k==='auto-solve'&&available()){autoSolve=!autoSolve;if(autoSolve){autoPaused=false;schedule();}}
      else if(k==='copy')return copy();
      else if(k==='save-csv')return saveCsv();
      else if(k==='save-set')return saveCsv(true);
      else if(k==='reset-lineup'){reset();roster=true;}
      else if(k==='game'){
        if(!games.some(g=>g.id===key&&g.start>now()))return;
        dirty();if(blockedGames.has(key))blockedGames.delete(key);
        else{blockedGames.add(key);for(const id of lock)if(find(id)?.game===key){lock.delete(id);if(captain===id)captain='';}}
        roster=true;
      }else if(k==='right-pane'){roster=key==='lineup';inspecting=!roster;}
      else if(k==='quick-more'){quickOpen=!quickOpen;}
      else if(k==='athlete'||k==='slot'||k==='instant'||k==='lineup'){
        if(k!=='lineup'){
          const p=k==='athlete'?shown[Number(key)]:find(key);
          if(k==='instant'&&(!(doc&&!sharedLeaders()?lineup?.ids?.includes(key)&&slateOpen():quick?.rows.some(r=>r.id===key))||
              !ready(p)||!(S.data.expires>now())))return;
          if(!p)return;chosen=p.id;roster=false;inspecting=true;
        }else{roster=true;inspecting=false;}
        if(document.querySelector('.pgd-dfs-layout')?.clientWidth<900&&!S.panelOpen)return C.showDrawer(k,key);
        draw();const box=document.querySelector('.pgd-focus');if(box)box.scrollTop=0;
        if(k==='instant'&&box)box.scrollIntoView({block:'nearest',behavior:'instant'});
        return;
      }else if(['lock','omit','captain','approve'].includes(k)){
        const p=find(key);if(!p||!doc||!slateOpen())return;
        if(k==='approve'){
          if(!approvable(p))return;
          dirty();
          if(accepted.has(key)){accepted.delete(key);lock.delete(key);if(captain===key)captain='';}
          else accepted.add(key);
        }
        if(k==='omit'){
          dirty();
          if(omit.has(key))omit.delete(key);
          else{omit.add(key);lock.delete(key);if(captain===key)captain='';}
        }
        if(k==='lock'||k==='captain'){
          if(!ready(p)||!rules)return;
          if(k==='captain'&&fp()?.format!=='showdown')return;
          if(!lock.has(key)&&lock.size>=rules.slots.length){notify('All slots are locked. Unlock a player first.');return;}
          dirty();
          if(k==='captain'){captain=captain===key?'':key;if(captain)lock.add(key);}
          else if(lock.has(key)){lock.delete(key);if(captain===key)captain='';}
          else lock.add(key);
        }
      }else return;
      draw();
    }
    function resume(){if(shared&&now()>=renewBy)suspend();if(!checking&&nextCheck===Infinity)central();schedule();C.next();}
    return {view,custom,activate,reconcile,release,boardOutage,expire,resume,expiry:()=>S.panel==='dfs'?Math.min(until,playerCutoff,marketUntil,renewBy,nextCheck):Infinity,field:fieldAction,act};
  };
})(window);
