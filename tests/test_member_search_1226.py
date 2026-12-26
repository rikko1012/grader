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
"""


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
def test_member_search():
    subprocess.run(["node", "-e", PROBE], cwd=Path(__file__).resolve().parents[1], check=True)
