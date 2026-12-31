"""Full-game roster formats and their normalized salary import boundaries."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from dfs_sources import draftkings, fanduel


NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def check(js, payload=None):
    setup = """
const assert = require('node:assert/strict');
const {forSlate} = require('./web/v3/dfs-rules.js');
const {solveDfsLineup:solve} = require('./web/v3/dfs-solver.js');
"""
    proc = subprocess.run([NODE, "-e", setup + js], cwd=ROOT, input=json.dumps(payload),
                          capture_output=True, text=True, encoding="utf8", timeout=15)
    assert proc.returncode == 0, proc.stderr


def test_classic_slot_eligibility_and_limits():
    check("""
for (const [site,sport,names] of [
  ['draftkings','nba','PG SG SF PF C G F UTIL'],
  ['draftkings','cbb','G G G F F F UTIL UTIL'],
  ['draftkings','nfl','QB RB RB WR WR WR TE FLEX DST'],
  ['draftkings','cfb','QB RB RB WR WR WR FLEX SFLX'],
  ['draftkings','nhl','C C W W W D D G UTIL'],
  ['fanduel','nba','PG PG SG SG SF SF PF PF C'],
  ['fanduel','nfl','QB RB RB WR WR WR TE FLEX DST'],
]) {
  const slate = {site, sport, format:'classic'};
  const rules = forSlate(slate), slots = rules.slots;
  assert.deepEqual(slots.map(s=>s.name), names.split(' '));
  assert.equal(rules.cap, site === 'fanduel' ? 60000 : 50000);
  if (site === 'fanduel') {
    assert.equal(rules.minTeams,3);
    assert.equal(rules.maxTeam,4);
  } else if (sport === 'nhl') {
    assert.equal(rules.minSkaterTeams,3);
    assert.deepEqual(slots[2].positions,['W','LW','RW']);
    assert(!slots[8].positions.includes('G'));
  } else assert.equal(rules.minGames,2);
  if (sport==='cfb') {
    assert.deepEqual(slots[6].positions,['RB','WR']);
    assert.deepEqual(slots[7].positions,['QB','RB','WR']);
  }
  if (sport==='nfl') assert.deepEqual(slots[7].positions,['RB','WR','TE']);
  if (sport==='nba' && site==='draftkings') {
    assert.deepEqual(slots[5].positions,['PG','SG']);
    assert.deepEqual(slots[6].positions,['SF','PF']);
  }
  const players=slots.map((s,i)=>({id:'id'+i,team:'t'+i%4,game:'g'+(i%4<2?1:2),
    salary:5000, points:20, positions:[s.positions[0]]}));
  assert(solve({...rules,players}).ok);
  assert(!solve({...rules,players:players.map(p=>({...p,team:'A',game:'G1'}))}).ok);
  slots[1].positions.push('bad');
  assert(!slots[2].positions.includes('bad'));
  assert(!forSlate(slate).slots[1].positions.includes('bad'));
}
""")


def test_single_game_pinned_captain_and_flex_must_use_both_teams():
    check("""
for (const [site, sports] of [['draftkings',['nfl','nba','cbb','cfb','nhl']], ['fanduel',['nba','nfl']]]) {
  for (const sport of sports) {
    const rules = forSlate({site,sport,format:'showdown',games:[{id:'G1'}]});
    assert.equal(rules.minTeams,2);
    assert.equal(rules.slots.length,6);
    assert.equal(rules.slots[0].name, site==='draftkings'?'CPT':'MVP');
    const generic = site==='fanduel' || ['nfl','nhl'].includes(sport) ? 'FLEX' : 'UTIL';
    assert(rules.slots.slice(1).every(s=>s.name===generic && !s.multiplier));
    const pos = {nfl:'K',nba:'SF',cbb:'G',cfb:'K',nhl:'G'}[sport];
    const players = Array.from({length:7},(_,i)=>({id:'id'+i, salary:6000, captain_salary:9000,
      points:10+i, positions:[pos], game:'X', team:i===0?'A':'B'}));
    const lineup = solve({...rules,players,captain:'id2'});
    assert.equal(lineup.ids[0],'id2');
    assert.equal(lineup.salary,39000);
    assert.equal(lineup.points,86);
    assert(lineup.ids.includes('id0'));
    assert(!solve({...rules,players,exclude:['id0']}).ok);
  }
}
""")


def test_unsupported_formats_fail_closed_in_browser_and_node():
    check("""
const vm = require('node:vm'), fs=require('node:fs'), win={};
vm.runInNewContext(fs.readFileSync('web/v3/dfs-rules.js','utf8'),{window:win});
const supported = {site:'fanduel',sport:'nba',format:'classic'};
assert.equal(JSON.stringify(win.PGDfsRules.forSlate(supported)),JSON.stringify(forSlate(supported)));
for (const mix of [{site:'unknown'}, {sport:'toString'}, {sport:'nhl'}, {sport:'cfb'}, {sport:'cbb'},
  {format:'single-stat'}, {format:'showdown',games:[{},{}]}, {format:'tiers'}, {cap:50000},
  {format:''}, {games:[]}, {games:null}, {games:[{}]}, {site:'draftkings',sport:'mlb'}]) {
  assert.equal(forSlate({...supported,...mix}),null);
  assert.equal(win.PGDfsRules.forSlate({...supported,...mix}),null);
}
assert.equal(forSlate(null),null);
""")


def test_direct_salary_imports_feed_verified_rosters(monkeypatch):
    monkeypatch.setattr(draftkings, "_now", lambda: "2027-01-01T00:00:00Z")
    monkeypatch.setattr(fanduel, "_now", lambda: "2027-01-01T00:00:00Z")
    dk = "Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame\n"
    fd = "Id,Position,Nickname,FPPG,Salary,Game,Team,Opponent,Roster Position\n"
    for i in range(6):
        team, other = ("DET", "GB") if i % 2 else ("GB", "DET")
        dk += f"K,Player {i} ({i+10}),Player {i},{i+10},CPT,9000,GB@DET 02/06/2027 05:20PM ET,{team},14\n"
        dk += f"K,Player {i} ({i+20}),Player {i},{i+20},FLEX,6000,GB@DET 02/06/2027 05:20PM ET,{team},14\n"
        fd += f"204-{i+15},K,Player {i},14,6000,GB@DET,{team},{other},MVP/FLEX\n"
    inputs = [draftkings.import_csv(dk, "nfl"),
              fanduel.import_csv(fd, "nfl", start={"GB@DET": "2027-02-06T22:20:00Z"})]
    check("""
for (const [slate,pool] of JSON.parse(require('node:fs').readFileSync(0,'utf8'))) {
  const rules = forSlate(slate);
  assert(rules);
  const players = pool.map(p=>({...p,points:12}));
  const out = solve({...rules,players});
  assert.equal(out.salary,39000);
  assert.equal(out.points,78);
  assert.equal(new Set(out.ids).size,6);
}
""", inputs)
