"""Check the exact client search functions with offer identities and periods."""
from pathlib import Path
import shutil
import subprocess

import pytest


PROBE = r"""
const fs=require('node:fs'),assert=require('node:assert/strict');
const hub=fs.readFileSync('web/upgrade-hub.js','utf8').replace(/\r\n/g,'\n');
function part(a,b){const i=hub.indexOf(a),j=hub.indexOf(b,i+1);assert(i>=0&&j>i,a);return hub.slice(i,j);}
const SPORTS=Object.fromEntries('cs2 lol dota nba nfl soccer tennis cbb cfb wnba nhl mlb valorant cod'.split(' ').map(x=>[x,x]));
const shared=[
  part('  const fold=s=>','\n'),
  part('  const TEAMS=','  const GENIE='),
  part('  const plainWords=','  const listOf='),
  part('  const STAT_WORD=','  const statWords='),
  part('  const GENIE_PERIOD=','  function genieChoiceReply'),
  part('  const genieSportWords=','\n'),
  part('  /* Board and market finder.', '  const additionalCount'),
].join('\n');
const {searchLine,searchDirectory}=eval("'use strict';\n"+shared+'\n({searchLine,searchDirectory})');
const row=(sport,stat,stat_label,period='full_game')=>({sport,market:{stat,stat_label,period},event:{label:'Denver vs Vegas'},player:{name:'A.J. Ølsen',aka:['A.J.']}});

for(const [s,stat,label,query] of [
 ['nba','pra','Pts+Rebs+Asts','nba points + rebounds + assists'],
 ['nfl','pass_yds','Passing yards','nfl pass yds'],
 ['cfb','rec_yds','Rec Yards','cfb receiving yards'],
 ['cbb','threes','3-pointers made','cbb 3pm'],
 ['wnba','stocks','BLK + STL','wnba stocks'],
 ['nhl','shots_on_goal','Shots On Goal','nhl sog'],
 ['mlb','strikeouts','Strikeouts','mlb ks'],
 ['tennis','breakpoints_won','Break Points Won','tennis breakpoints'],
 ['soccer','shots_on_target','Shots on target','soccer sot'],
 ['cs2','hs','Headshots','counter strike 2 head shots'],
 ['lol','kills','Kills','league of legends kills'],
 ['dota','assists','Assists','dota 2 ast'],
 ['cod','kills','Kills','call of duty kills'],
 ['valorant','kills','Kills','valorant kill'],
]){
 const r=row(s,stat,label);
 assert(searchLine(r,'olsen '+query),query);
 assert(!searchLine({...r,sport:'wrong'},query),query);
 assert(!searchLine(r,'nobody '+query),query);
}
const hs=row('cs2','hs','Headshots','maps_1_2');
const numbered={...hs, player:{name:'Player 17',team:'Halcyon'}};
assert(searchLine(numbered,'player 1'));
assert(searchLine(numbered,'cs2 player 1'));
assert(!searchLine(numbered,'nba player 1'));
assert(!searchLine(numbered,'player 2'));
assert(!searchLine(numbered,'player 1 map 1'));
assert(searchLine({...numbered,player:{name:'Nikola Jokić'}},'nikola jo'));
assert(searchLine(hs,'AJ hs maps 1-2'));
assert(!searchLine(hs,'AJ hs map 1'));
assert(!searchLine(hs,'hs maps 1 and 3'));
assert(!searchLine(row('wnba','assists','Assists'),'nba ast'));
assert(!searchLine(row('soccer','goals_assists','Goals + Assists'),'soccer assists'));
assert(!searchLine(row('nba','pr','Pts + Rebs'),'nba points'));
assert(!searchLine(row('nba','pp_3667b89283deb190','Fantasy Points'),'nba points'));
assert(!searchLine(row('nfl','rush_rec_yds','Rush+Rec yards'),'rec yds'));
const market={sport:'nba',stat:'pp_3667b89283deb190',labels:['Fantasy Score'],short:'Fantasy Score',ids:['prizepicks'],apps:['PrizePicks']};
assert(searchDirectory(market,'NBA PP fantasy',['PP']));
assert(!searchDirectory(market,'NBA UD fantasy',['PP']));
assert(!searchDirectory(market,'WNBA PP fantasy',['PP']));

// Book labels and terms from the member feed. The search and the market
// directory must agree, including opaque provider-specific market keys.
for(const [sport,stat,label,terms,excluded] of [
  ['nba','pp_1939385109c478dd','FG Attempted',['field goal attempts','FGA'],['field goals made','FGM']],
  ['nba','pp_f1973d98d0395e7a','FG Made',['field goals made','FGM'],['field goals attempted','FGA']],
  ['nba','pp_e73a9a3566e44abc','FTA',['free throws','free throw attempts'],['free throws made','FTM']],
  ['nba','pp_77408b7675c6a070','FTM',['free throws','FT made'],['free throws attempted','FTA']],
  ['nba','pp_92c194fe5cbf0afa','3PTA',['3-pointers attempted','three point attempts','3PA'],['3PT','threes','3PM','2PA']],
  ['nba','threes','3-pointers made',['three pointers made','3pt','3pm'],['3PTA','3 point attempts','2PT made']],
  ['nba','pp_502d72e91362013f','2-PT Made',['2PT made','two pointers made','2PM'],['2PTA','2-point attempts','3PM']],
  ['nba','pp_479e67f850136a6a','2-PT Att',['2 point attempts','2pa'],['2pm','2pt made','3pa']],
  ['nba','double_double','To Record a Double Double',['double double','double-double'],['triple double']],
  ['nba','pp_81edc39ed44cc71a','Triple-Double',['triple double'],['double double']],
  ['nba','pa','Pts+Asts',['points plus assists','pts and ast'],['PR','PRA','points plus rebounds']],
  ['nba','pra','Pts+Rebs+Asts',['points plus rebounds plus assists','PRA'],['PR','PA','points plus assists']],
  ['nba','pr','Points + Rebounds',['points plus rebounds','PR'],['PRA','PA']],
  ['nhl','plus_minus','Plus/Minus',['plus minus'],['points plus assists']],
  ['soccer','shots_on_target','Shots On Target',['shots on goal','sog','sot'],['goals']],
  ['soccer','shots','Shots',['shots'],['shots on goal','sog','sot']],
  ['nhl','shots_on_goal','Shots On Goal',['shots on goal','sog'],['sot']],
  ['nfl','pass_int','INT',['QB interceptions','interceptions thrown','pass INTs'],['defensive interceptions']],
  ['nfl','defensive_ints','Defensive INTs',['defensive interceptions'],['QB INT','interceptions thrown']],
  ['cfb','pass_int','INTs Thrown',['interceptions thrown','pass INT'],['defensive INTs']],
]){
  const r=row(sport,stat,label);
  const x={...market,sport,stat,labels:[label],short:label};
  for(const q of [label,...terms]){
    assert(searchLine(r,sport+' Olsen '+q),[sport,label,q].join(' / '));
    assert(searchDirectory(x,sport+' PP '+q,['PP']),[sport,label,q].join(' / '));
  }
  for(const q of excluded){
    assert(!searchLine(r,sport+' '+q),[sport,label,q].join(' / '));
    assert.equal(searchDirectory(x,sport+' '+q,['PP']),false,[sport,label,q].join(' / '));
  }
}
assert.equal(searchDirectory({...market,stat:'pp_92c194fe5cbf0afa',labels:['3PTA'],short:'3PTA'},'3pt',['PP']),false);
for(const [period,label,text] of [['q1','1st Quarter','q1'],['first_half','1st Half','H1']]){
  const r=row('nba','points','Points',period);
  r.market.period_label=label;
  assert(searchLine(r,'nba '+text+' pts'));
  assert(!searchLine(row('nba','points','Points'),'nba '+text+' pts'));
  assert(!searchLine(r,'nba '+text+' ast'));
}

// A short piece of the athlete's name can also be a basketball stat.
const receiver={...row('nfl','rec_yds','Receiving Yards'),player:{name:'Amon-Ra St. Brown'}};
for(const q of ['Amon-Ra','Amon Ra St Brown','NFL Amon-Ra St. Brown rec yds','receiving yards amon-ra']){
  assert(searchLine(receiver,q),q);
}
for(const q of ['RA','NBA Amon-Ra','Amon-Ra rushing yards','Amon-Ra rec yards Q1']){
  assert(!searchLine(receiver,q),q);
}
assert(!searchLine({...receiver,player:{name:'Amon Smith',team:'RA'}},'Amon-Ra'));
assert(searchLine({...receiver,player:{name:'Robin Parker'}},'Robin Pa'));
const guard={...row('nba','points','Points'),player:{name:'Robin Parker'}};
assert(!searchLine(guard,'Robin PA'));
assert(searchLine({...guard,market:{stat:'pa',stat_label:'Points + Assists'}},'Robin PA'));
assert(!searchLine({...guard,market:{stat:'pra',stat_label:'PRA'}},'Robin PA'));
for(const sport of ['soccer','tennis']){
  const full=row(sport,'fantasy','Fantasy Score');
  assert(searchLine(full,'fantasy score full match'));
  assert(!searchLine({...full,market:{...full.market,period:'first_half'}},'fantasy full match'));
}
const quarter=row('cfb','rec','1Q Receptions','q1');
quarter.market.period_label='1st quarter';
assert(searchLine(quarter,'CFB 1Q Receptions · 1st quarter'));
assert(!searchLine(quarter,'CFB 1Q Receptions · 1st half'));
assert(!searchLine(quarter,'CFB 1Q Receptions · 2nd quarter'));

const first={...market,...quarter.market,sport:'cfb',labels:['1Q Receptions'],short:'Receptions'};
assert(searchDirectory(first,'CFB PP 1Q Receptions',['PP']));
assert(!searchDirectory(first,'CFB UD 1Q Receptions',['PP']));
assert(!searchDirectory(first,'CFB PP 1H Receptions',['PP']));
assert(!searchDirectory({...first,period:'fullgame',period_label:'Full game'},'CFB PP 1Q Receptions',['PP']));
const M=require('./web/v3/research-metrics.js');
const scope={stat:'cfb|rec',label:'1st quarter',period:'q1'};
const saved=M.clean(JSON.parse(JSON.stringify({marketPeriod:scope,apps:['prizepicks']})));
assert.deepEqual(saved,{marketPeriod:scope,apps:['prizepicks']});
quarter.offer={platform:'prizepicks'};
assert(M.matches(quarter,saved));
assert(!M.matches({...quarter,market:{...quarter.market,period:'first_half'}},saved));
assert(!M.matches({...quarter,sport:'nfl'},saved));
assert(!M.matches({...quarter,market:{...quarter.market,stat:'rec_td'}},saved));
assert(!M.matches({...quarter,offer:{platform:'underdog'}},saved));
assert.deepEqual(M.clean({marketPeriod:{...scope,period:'q1  invalid'}}),{});
assert.equal(M.familyName('1H Rush TDs'),'Rush TDs');
assert.equal(M.familyName('First TD Scorer'),'First TD Scorer');
assert.equal(M.periodKey('maps1-2'),'maps12');
assert.notEqual(M.periodKey('maps1-2'),M.periodKey('maps1-3'));

const nameRows=[
  {name:'Kills',short:'Kills',sport:'dota',period:'MAPS 1-2',period_label:'Maps 1-2'},
  {name:'Kills',short:'Kills',sport:'dota',period:'MAP 3',period_label:'Map 3'},
  {name:'Kills',sport:'dota',period:'MAP 3',pair:true},
  {name:'Kills',sport:'cs2',period:'maps12'},
  {name:'Headshots',sport:'cs2',period:'maps12'},
  {name:'Points',sport:'nba',period:'full_game'},
  {name:'Points',sport:'nba',period:'first_half',mixed:true},
  {name:'Goals',sport:'soccer',period:'full_game'},
  {name:'Goals',sport:'soccer',period:'Full Game'}
];
M.labelScopes(nameRows);
assert.deepEqual(nameRows.map(x=>x.name),['Kills · Maps 1-2','Kills · Map 3','Kills','Kills','Headshots','Points','Points','Goals','Goals']);
assert.equal(nameRows[0].short,nameRows[0].name);
assert.equal(nameRows[1].period,'MAP 3');

const offer=(r,platform)=>({...r,offer:{...r.offer,platform}});
const luka={...row('nba','points','Points'),player:{name:'Luka Dončić',team:'LAL',aka:['Luka Magic']}};
const pp=offer(luka,'prizepicks'),ud=offer(luka,'underdog');
for(const q of ['PP points','Luka PP','NBA PP Luka points','PrizePicks Luka Magic','PP doncic pts']){
  assert(searchLine(pp,q),q);
  assert(!searchLine(ud,q),q);
}
assert(searchLine(ud,'Underdog Luka'));
assert(!searchLine(pp,'Underdog Luka'));
assert(!searchLine(pp,'PP'));
assert(!searchLine(pp,'PP UD pts'));
assert(!searchLine(pp,'PP points first half'));
assert(!searchLine({...pp,market:{stat:'pra',stat_label:'PRA'}},'PP points'));
assert(!searchLine(pp,'P points'));
assert(searchLine(offer(hs,'underdog'),'UD HS maps 1-2'));
assert(!searchLine(offer(hs,'prizepicks'),'UD HS maps 1-2'));
assert(searchLine(offer(receiver,'fanduel'),'FD Amon-Ra rec yds'));
const fantasy=row('nfl','fantasy','Fantasy Score');
const dk={...fantasy,player:{name:'DK Metcalf',team:'PIT'}};
assert(searchLine(offer(dk,'prizepicks'),'DK Metcalf fantasy score'));
assert(!searchLine(offer({...dk,player:{name:'Ty Metcalf'}},'draftkings'),'DK Metcalf'));
assert(searchLine(offer(fantasy,'draftkings'),'DK fantasy score'));
assert(!searchLine(offer(dk,'underdog'),'DK fantasy score'));
assert(!searchLine(offer(fantasy,'pick6'),'DK fantasy score'));
const kia=offer({...row('lol','kills','Kills'),player:{name:'Pro',team:'Dplus KIA',team_abbr:'DK'}},'prizepicks');
assert(searchLine(kia,'Dplus KIA kills'));
assert(searchLine(kia,'LoL DK kills'));
assert(!searchLine(kia,'DraftKings kills'));
assert(searchLine(offer({...row('soccer','goals','Goals'),player:{name:'Pro',team:'UD Las Palmas'}},'fanduel'),'UD Las Palmas goals'));
assert(!searchDirectory({...market,labels:['PP Fantasy Points'],ids:['underdog']},'PP fantasy',['UD']));
assert(searchDirectory({...market,ids:new Set(['draftkings'])},'DK fantasy score',['DK']));
assert(!searchDirectory({...market,ids:new Set(['pick6'])},'DK fantasy score',['Pick6']));

const skater={...row('nhl','shots_on_goal','Shots On Goal'),player:{name:'Brayden Point'}};
assert(searchLine(skater,'Brayden Point'));
assert(searchLine(skater,'NHL Brayden Point SOG'));
assert(!searchLine(skater,'NHL point'));
assert(!searchLine(skater,'Brayden Point goals'));
assert(!searchLine(skater,'Brayden points'));
assert(!searchLine({...skater,player:{name:'Brayden Pointer'}},'Brayden point'));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
def test_member_search():
    subprocess.run(["node", "-e", PROBE], cwd=Path(__file__).resolve().parents[1], check=True)
