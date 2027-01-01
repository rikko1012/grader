"""Offline FanDuel CSV Edit tests. The identifiers, contests and players here
are synthetic. The player list goes through the actual salary importer.
"""
import csv
import io
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from dfs_sources import fanduel


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

HEAD = ["Id", "Position", "First Name", "Nickname", "Last Name", "FPPG", "Played", "Salary",
        "Game", "Team", "Opponent", "Injury Indicator", "Injury Details",
        "Tier", "", "", "Roster Position"]


def encode(rows):
    output = io.StringIO(newline="")
    csv.writer(output).writerows(rows)
    return output.getvalue()


def sample(sport="nfl", single=False, legacy=False):
    slots = ("PG PG SG SG SF SF PF PF C" if sport == "nba" else "QB RB RB WR WR WR TE FLEX DEF").split()
    positions = ("PG/SG PG SG SG SF SF PF PF C" if sport == "nba" else "QB RB RB WR WR WR TE RB D").split()
    if single:
        slots = "MVP FLEX FLEX FLEX FLEX FLEX".split()
        positions = ("PG/SG SF SG PF C SF" if sport == "nba" else "QB RB WR TE K D").split()
    head = HEAD.copy()
    if legacy:
        head[13:16] = ["Min Exposure", "Max Exposure", "Projected Ownership"]
    salaries = []
    for i, role in enumerate(positions):
        team, opponent = [("AAA", "BBB"), ("BBB", "AAA"), ("CCC", "DDD"), ("DDD", "CCC")][i % (2 if single else 4)]
        game = "AAA@BBB" if team in ("AAA", "BBB") else "CCC@DDD"
        eligible = {"D": "DEF", "TE": "TE/FLEX", "RB": "RB/FLEX", "WR": "WR/FLEX"}.get(role, role)
        if single:
            eligible = "MVP/AnyFLEX" if sport == "nba" else "MVP/FLEX"
        name = f"Athlète {i}" if i else 'Example, "Junior"'
        salaries.append([f"54321-{i+11}", role, "A", name, "Example", "10.3", "3", "6000",
                         game, team, opponent, "", "", "", "", "", eligible])
    slate, pool = fanduel.import_csv(encode([head, *salaries]), sport, start="2099-01-10T18:00:00Z")
    width = len(slots)
    rows = [["entry_id", "contest_id", "contest_name", "entry_fee", *slots, "", "Instructions"]]
    for i in range(5):
        rows.append([str(9007199254740993 + i), "54321-97", "Demo, day 1", "0.05",
                     *([""] * width), "", "First line\nsecond line" if i == 0 else ""])
    rows[2][4] = pool[0]["id"] + ":" + pool[0]["name"]
    rows[2][5] = pool[1]["id"]
    rows.append(["9007199254740998", "54321-98", "Other contest", "1.00",
                 *([""] * width), "", "Player ID + Player Name", *head])
    for i, row in enumerate(salaries):
        left = [""] * (5 + width)
        if not i:
            left[:4] = ["9007199254740999", "54321-98", "Other contest", "1.00"]
        rows.append([*left, row[0] + ":" + row[3], *row])
    return {"slate": slate, "players": pool, "text": "\ufeff" + encode(rows)}


SETUP = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const CSV = require('./web/v3/dfs-csv.js');
const FD = require('./web/v3/dfs-fd-entries.js');
const {forSlate} = require('./web/v3/dfs-rules.js');
const {solveDfsLineup} = require('./web/v3/dfs-solver.js');
const raw = JSON.parse(fs.readFileSync(0,'utf8'));
const rules = forSlate(raw.slate);
const first = Date.parse(raw.slate.start);
const starts = new Map(raw.slate.games.map((g,i)=>[g.id,first+7200000*i]));
const args = {...raw,now:first-10000.25,starts,rules};
const rows = CSV.parse(raw.text);
const n = rules.slots.length, side = 5+n;
const target = rows[7][0];
const lineup = solveDfsLineup({...rules,players:raw.players.map((p,i)=>({...p,points:100-i}))});
assert.ok(lineup.ok);
const selected = {id:target,contest:rows[7][1],lineup};
const task = {...args,assignments:[selected]};
function blocked(fn, note){
  assert.throws(fn, e=>e instanceof Error && !/secret|54321|9007199/i.test(e.message),note);
}
function changed(fn){
  const copy = structuredClone(rows);
  fn(copy);
  return CSV.stringify(copy);
}
"""


def check(js, *args):
    result = subprocess.run([NODE, "-e", SETUP + js], input=json.dumps(sample(*args)),
                            cwd=ROOT, capture_output=True, text=True, encoding="utf8", timeout=12)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("sport", ["nfl", "nba"])
@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_only_selected_roster_cells_change(sport, single, legacy):
    check(r"""
const original = JSON.stringify(task);
const {entries} = FD.inspect(args);
assert.equal(entries.length,7);
assert.deepEqual(entries[0],{id:'9007199254740993',contest:'54321-97',name:'Demo, day 1',fee:'0.05',occupied:false});
assert.equal(entries[1].occupied,true);
assert.equal(entries.at(-1).id,target);
assert.equal(lineup.salary,n===6?39000:54000);
const saved = FD.fill(task);
assert.equal(saved.count,1);
const expected = structuredClone(rows);
expected[7].splice(4,n,...lineup.ids);
assert.deepEqual(CSV.parse(saved.csv),expected);
assert.equal(FD.inspect({...args,text:saved.csv}).entries.at(-1).occupied,true);
const other = {...lineup,ids:lineup.ids.slice()};
const ids = other.ids, k = raw.slate.sport==='nba' && n===9 ? 2 : 1;
[ids[k],ids[k+1]]=[ids[k+1],ids[k]];
const two = FD.fill({...args,assignments:[selected,{id:entries[1].id,lineup:other}]});
expected[2].splice(4,n,...ids);
assert.equal(two.count,2);
assert.deepEqual(CSV.parse(two.csv),expected);
assert.equal(JSON.stringify(task),original);
""", sport, single, legacy)


def test_header_template_contest_and_catalog_binding():
    check(r"""
for (const mutate of [
  r=>r[0][0]='entry', r=>r[0][4]='WR', r=>r[0][side]='Picks',
  r=>r[0][side+1]='custom', r=>r[1][side-1]='slot', r=>r[1][0]='',
  r=>r[1][0]=r[2][0], r=>r[1][0]='123.4', r=>r[1][1]='12222-97',
  r=>r[1][1]='97', r=>r[1][2]='<script>secret', r=>r[1][3]='0',
  r=>r[1][2]='conflict', r=>r[1][3]='1e2', r=>r[2][4]='111-22',
  r=>r[2][4]=r[2][5], r=>r[2][4]=raw.players[0].id+':Other',
  r=>r[6][side]='Instructions', r=>r[6][side+2]='Role',
  r=>r[6][side+15]='Salary', r=>r[7][side+16]='hidden',
  r=>r[7][side+1]='2222-11', r=>r[7][side]='2222-11:Wrong',
  r=>r[7][side+4]='secret', r=>r[7][side+8]='5900', r=>r[7][side+9]='BBB@AAA',
  r=>r[7][side+10]='BBB', r=>r[7][side+11]='CCC', r=>r[7][side+17]='RB',
  r=>r[7][side+17]='MVP/FLEX', r=>r[7].pop(), r=>r.pop(), r=>r.push(r[8]),
  r=>r.splice(6), r=>r.slice(1).forEach(x=>x.fill('',0,side))
]) {
  const text=changed(mutate);
  blocked(()=>FD.inspect({...args,text}));
  blocked(()=>FD.fill({...task,text}));
}
for (const bad of ['=SECRET()', '  @secret', '+secret', '\u200b-secret', '\u202esecret']) {
  blocked(()=>FD.inspect({...args,text:raw.text.replace('Athlète 1',bad)}));
  blocked(()=>FD.fill({...task,text:raw.text.replace('Demo',bad)}));
}
""")


def test_missing_lock_bad_assignment_or_salary_never_generates_a_file():
    check(r"""
for(const mutate of [
  x=>x.now=first, x=>x.now=NaN, x=>x.slate.site='draftkings', x=>x.slate.id='12345',
  x=>x.slate.sport='nhl', x=>x.slate.format='showdown', x=>x.rules.custom=true,
  x=>x.rules.slots[0].positions=['WR'], x=>x.rules.cap=65000, x=>x.rules.maxTeam=5,
  x=>x.starts.delete('AAA@BBB'), x=>x.starts.delete('CCC@DDD'),
  x=>x.starts.set('CCC@DDD',x.now), x=>x.starts.set('CCC@DDD',first+604800000),
  x=>x.starts.set('CCC@DDD',Infinity), x=>x.starts.set('EEE@FFF',first),
  x=>x.slate.games[1].start=x.slate.start, x=>x.players[0].out=true,
  x=>x.players[1].status='D', x=>x.players.push(x.players[0]),
  x=>x.players[0].game='CCC@DDD', x=>x.players[0].positions=['RB'],
  x=>x.assignments=[], x=>x.assignments.push(x.assignments[0]),
  x=>x.assignments[0].contest='54321-97', x=>x.assignments[0].id='secret',
  x=>x.assignments[0].lineup.ids.reverse(), x=>x.assignments[0].lineup.ids.pop(),
  x=>x.assignments[0].lineup.ids[0]='999-1', x=>x.assignments[0].lineup.salary++,
  x=>x.assignments[0].lineup.ok=false, x=>x.assignments[0].lineup.points=Infinity,
  x=>x.assignments[0].lineup.ids[2]=x.assignments[0].lineup.ids[1],
  x=>x.text=changed(r=>r[8][side+12]='OUT'),
]) {
  const args2=structuredClone(task);mutate(args2);
  blocked(()=>FD.fill(args2),String(mutate));
}
const expensive=structuredClone(task);
expensive.players[0].salary=15000;
expensive.text=changed(r=>r[7][side+8]='15000');
expensive.assignments[0].lineup.salary+=9000;
blocked(()=>FD.fill(expensive));
const crowded=structuredClone(task);
crowded.text=changed(r=>{
  for(const i of [1,5]) {
    const p=crowded.players[i];
    [p.team,p.opponent]=[p.opponent,p.team];
    r[i+7][side+10]=p.team;r[i+7][side+11]=p.opponent;
  }
});
blocked(()=>FD.fill(crowded));
assert.equal(FD.fill(task).count,1);
""")


def test_mvp_rules_and_both_teams():
    check(r"""
assert.equal(lineup.ids[0],raw.players[0].id);
const oneTeam=structuredClone(task);
oneTeam.text=changed(r=>{
  for(const [i,p] of oneTeam.players.entries()){
    p.team='AAA';p.opponent='BBB';
    r[i+7][side+10]='AAA';r[i+7][side+11]='BBB';
  }
});
blocked(()=>FD.fill(oneTeam));
for(const mutate of [
 x=>x.rules.slots[0].multiplier=1,
 x=>x.players[0].captain_salary=x.players[0].salary,
 x=>x.players[1].captain_id=x.players[0].id,
 x=>x.text=changed(r=>r[0][4]='CPT'),
 x=>x.text=changed(r=>r[0][5]='STAR')
]){
 const y=structuredClone(task);mutate(y);blocked(()=>FD.fill(y));
}
""", "nfl", True)


def test_standalone_browser_module_never_touches_storage_or_network():
    check(r"""
const vm = require('node:vm');
const page = vm.createContext({args:task,Map});
vm.runInContext('globalThis.window=globalThis',page);
for(const script of ['dfs-csv','dfs-rules','dfs-fd-entries']){
  vm.runInContext(fs.readFileSync('./web/v3/'+script+'.js','utf8'),page);
}
const answer=vm.runInContext('PGDfsFDEntries.fill(args)',page);
assert.equal(answer.csv,FD.fill(task).csv);
assert.equal(answer.count,1);
""")
