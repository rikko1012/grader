/* Keep original exports in the tab. Only allowlisted salary values,
   reconstructed below, may be sent to the authenticated salary importer. */
(function(root){
  'use strict';
  const node=typeof module==='object'&&module.exports;
  const csv=node?require('./dfs-csv.js'):root.PGDfsCSV;
  const dk=node?require('./dfs-dk-entries.js'):root.PGDfsDKEntries;
  const fd=node?require('./dfs-fd-entries.js'):root.PGDfsFDEntries;
  const DK=['Position','Name + ID','Name','ID','Roster Position','Salary','Game Info','TeamAbbrev','AvgPointsPerGame'];
  const FD=['Id','Position','Nickname','Salary','Game','Team','Opponent','Injury Indicator','Roster Position','FPPG','Played'];
  const bytes=s=>new TextEncoder().encode(s).length;
  const fail=()=>{throw Error('Check the selected site and use its original salary or entry CSV with the complete player list.');};
  const lower=s=>s.trim().toLowerCase();
  const upper=s=>s.trim().toUpperCase();
  const plain=s=>s.replace(/ +/g,' ');
  const base=/^(PG|SG|SF|PF|C|G|F|D|LW|RW|W|QB|WR|TE|RB|K|DST|DEF)$/;
  function roles(raw,isFD,slot){
    const s=upper(raw).replace(/ *\/ */g,'/').replace(/D\/ST/g,'DST');
    if(!s&&isFD&&slot)return '';
    const labels=s.split('/');
    const extra=isFD?/^(MVP|FLEX|ANYFLEX|UTIL|SFLX|SFLEX|SUPERFLEX)$/:/^(CPT|FLEX|UTIL|SFLX|SUPERFLEX|SUPER FLEX|S-FLEX)$/;
    if(labels.length>(slot?6:3)||new Set(labels).size!==labels.length||
        labels.some(x=>!base.test(x)&&!(slot&&extra.test(x))))fail();
    return s;
  }
  function name(s,isFD){
    if(!/^[\p{L}\p{N}]/u.test(s)||!/\p{L}/u.test(s)||s.replace(/\D/g,'').length>6||
        !(isFD?/^[\p{L}\p{N}\p{M} .,’‘'"&()-]{1,96}$/u:/^[\p{L}\p{N}\p{Mn} .,’'()-]{1,100}$/u).test(s))fail();
    return s;
  }
  function dkRow(row){
    const [pos,full,player,id,slot,cost,info,team,avg]=row;
    const fixture=/^([A-Z0-9][A-Z0-9&.-]{0,11}) *@ *([A-Z0-9][A-Z0-9&.-]{0,11}) +(\d{1,2})\/(\d{1,2})\/(\d{4}) +(0?[1-9]|1[0-2]):[0-5]\d *(?:AM|PM) +E[SD]?T$/.exec(info);
    if(!fixture||fixture[1]===fixture[2]||![fixture[1],fixture[2]].includes(team)||
        !/^[1-9]\d{0,11}$/.test(id)||!/^[1-9]\d{0,4}$/.test(cost)||+cost>50000||
        plain(full)!==plain(player)+' ('+id+')'||
        (avg&&avg!=='N/A'&&(!/^-?\d{1,3}(?:\.\d{1,6})?$/.test(avg)||+avg< -100||+avg>300)))fail();
    const [, , ,month,day,year]=fixture;
    const date=new Date(Date.UTC(+year,+month-1,+day));
    if(+year<2000||+year>9998||date.getUTCFullYear()!==+year||date.getUTCMonth()+1!==+month||date.getUTCDate()!==+day)fail();
    const athlete=plain(name(player,false));
    return [roles(pos,false,false),athlete+' ('+id+')',athlete,id,roles(slot,false,true),cost,info,team,avg];
  }
  function fdRow(values){
    const [id,pos,player,cost,fixture,a,b,indicator,slot,fppg,played]=values;
    const game=upper(fixture),team=upper(a),opp=upper(b),status=upper(indicator);
    const avg=played==='0'&&/^nan$/i.test(fppg)?'':fppg;
    const salary=cost.replace(/[$,]/g,'');
    if(!/^[1-9]\d{0,11}-[1-9]\d{0,11}$/.test(id)||
        !/^\$?(?:[1-9]\d{2,4}|[1-9]\d?,\d{3})$/.test(cost)||+salary>60000||
        team===opp||![team+'@'+opp,opp+'@'+team].includes(game)||
        ![team,opp].every(t=>/^[A-Z0-9][A-Z0-9&. '()-]{0,15}$/.test(t)&&/[A-Z]/.test(t))||
        (played&&!/^\d{1,4}$/.test(played))||(avg&&!/^-?\d{1,3}(?:\.\d{1,16})?$/.test(avg))||
        (status&&!/^(O|OUT|Q|P|D|S|IR|IR-LT|IR-R|OUT FOR SEASON|INJURED RESERVE|SUSPENDED|SUSP|SUS|PUP|NFI|COVID|IL|DNP|NA|N\/A|GTD|DTD|INACTIVE|ACTIVE|QUESTIONABLE|DOUBTFUL|PROBABLE|GTD-LT|DAY TO DAY)$/.test(status)))fail();
    return [id,roles(pos,true,false),name(player,true),salary,game,team,opp,status,roles(slot,true,true),avg,played];
  }

  function sanitize(text,isFD){
    const rows=csv.parse(text),head=rows.shift().map(lower),expected=isFD?FD:DK;
    const lookup=new Map(),blanks=[];
    if(head.length>42)fail();
    for(const [i,key] of head.entries()){
      if(!key){blanks.push(i);continue;}
      if(key.length>80||lookup.has(key)||/[\p{Cc}\p{Cf}]/u.test(key)||
          /^(entry[ _]?(?:id|fee)|contest[ _]?(?:name|id)|instructions|player id \+ player name)$/.test(key))fail();
      lookup.set(key,i);
    }
    const gap=head.indexOf('tier')+1;
    if(blanks.length&&(!isFD||blanks.length!==2||blanks[0]!==gap||blanks[1]!==gap+1||
        head[gap-1]!=='tier'||head[gap+2]!=='roster position'))fail();
    const keys=expected.map(s=>lookup.get(lower(s)));
    if(keys.slice(0,isFD?7:DK.length).some(k=>k==null))fail();
    if((isFD?['name + id','game info','teamabbrev']:['nickname','game','opponent']).some(k=>lookup.has(k)))fail();
    const output=[expected],ids=new Set(),names=new Map(),teams=new Map(),games=new Set();
    let slate='',style='';
    for(const row of rows){
      if(row.length===1&&row[0]==='')continue;
      if(row.length!==head.length||blanks.some(i=>row[i].trim())||output.length>(isFD?2500:4096))fail();
      const raw=keys.map(i=>i==null?'':row[i].trim());
      if(raw.some(v=>v.length>160||/[\p{Cc}\p{Cf}]/u.test(v)))fail();
      const clean=isFD?fdRow(raw):dkRow(raw),id=clean[isFD?0:3],game=clean[isFD?4:6];
      const role=clean[isFD?8:4],team=clean[isFD?5:7],cost=+clean[isFD?3:5];
      if(ids.has(id))fail();
      ids.add(id);games.add(game);
      const fixture=isFD?game:game.replace(/ *@ */,'@').split(' ')[0];
      for(const club of fixture.split('@')){
        if(teams.has(club)&&teams.get(club)!==game)fail();
        teams.set(club,game);
      }
      const key=team+'|'+lower(clean[2].normalize('NFC'));
      const pair=names.get(key)||{};
      let single;
      if(isFD){
        const prefix=id.split('-')[0],labels=role.split('/');
        if(slate&&slate!==prefix)fail();
        slate=prefix;
        single=labels.includes('MVP');
        if(single?(labels.length!==2||!labels.some(x=>x==='FLEX'||x==='ANYFLEX')||cost%2):labels.includes('ANYFLEX'))fail();
      }else single=['CPT','FLEX','UTIL'].includes(role);
      const kind=single?'single':'classic';
      if(style&&style!==kind)fail();
      style=kind;
      const type=!isFD&&role==='CPT'?'captain':'base';
      if(pair[type])fail();
      pair[type]={pos:clean[isFD?1:0],cost,name:clean[2]};
      names.set(key,pair);
      output.push(clean);
    }
    if(!ids.size||games.size>64||(style==='single')!==(games.size===1))fail();
    if(!isFD&&style==='single')for(const {base,captain} of names.values()){
      if(!base||!captain||base.pos!==captain.pos||base.name!==captain.name||base.cost*1.5!==captain.cost)fail();
    }
    const cleaned=csv.stringify(output);
    if(bytes(cleaned)>(isFD?1000000:524288))fail();
    return cleaned;
  }
  function read(text,site){
    try{
      if(typeof text!=='string'||!text||text.length>2097152||bytes(text)>2097152||
          (site!=='draftkings'&&site!=='fanduel'))fail();
      const isFD=site==='fanduel';
      // DraftKings also encodes a missing average as a single or double
      // hyphen. Recognize only the exact final cell on its nine-column export,
      // before the generic CSV reader rejects text beginning with a minus.
      if(!isFD&&text.replace(/^\ufeff/,'').split(/[\r\n]/,1)[0]===DK.join(',')){
        text=text.replace(/,(?:"--?"|--?)(?=[\r\n]|$)/g,',');
      }
      const embedded=(isFD?fd:dk).salaryFile(text);
      // A failed template check must never fall through to the raw file.
      return {csv:sanitize(embedded===null?text:embedded,isFD),entries:embedded!==null};
    }catch{fail();}
  }
  root.PGDfsImport=Object.freeze({read});
  if(node)module.exports=root.PGDfsImport;
})(globalThis);
