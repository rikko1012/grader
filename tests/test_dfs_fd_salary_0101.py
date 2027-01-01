"""The private portion of an entry file never belongs in a salary request."""
import csv
import io
import json
import shutil
import subprocess

import pytest

from dfs_sources import fanduel
from tests.test_dfs_fd_entries_0101 import ROOT, sample
from tests.test_dfs_fd_practice_template_0101 import files


def run(program):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    data = [sample(s, single, legacy) for s in ("nba", "nfl") for single in (False, True) for legacy in (False, True)]
    data += [files(s)[0] for s in ("cfb", "nhl", "cbb")]
    prefix = """
const docs=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const csv=require('./web/v3/dfs-csv.js'), FD=require('./web/v3/dfs-fd-entries.js');
"""
    result = subprocess.run([node, "-e", prefix + program], cwd=ROOT, input=json.dumps(data),
                            capture_output=True, encoding="utf-8", timeout=14)
    assert result.returncode == 0, result.stderr
    return data, result.stdout


def test_private_columns_excluded_and_every_sport_roundtrips():
    docs, lines = run("""
const converted=docs.map(d=>{
  const raw=FD.salaryFile(d.text);
  assert.equal(FD.salaryFile(raw),null);
  assert(!/PrivateCup|Secret|Demo|Other contest|entry_id|Instructions|First line|9007199|970000/.test(raw));
  return raw;
});
assert.equal(FD.salaryFile('Entry ID,Contest Name,Contest ID,Entry Fee'),null);
assert.equal(FD.salaryFile('Id,Position,Nickname,Salary,Game,Team,Opponent'),null);
const rows=csv.parse(docs[1].text),offset=5+9;
for(const i of [3,5,13,14,15,16]) rows[7][offset+i]='Private data';
assert.equal(FD.salaryFile(csv.stringify(rows)),converted[1]);
process.stdout.write(JSON.stringify(converted));
""")
    for doc, raw in zip(docs, json.loads(lines), strict=True):
        assert next(csv.reader(io.StringIO(raw))) == [
            "Id", "Position", "Nickname", "Salary", "Game", "Team", "Opponent", "Injury Indicator",
            "Roster Position", "FPPG", "Played"]
        slate, players = fanduel.import_csv(raw, doc["slate"]["sport"], start=doc["slate"]["start"])
        assert slate == doc["slate"] and players == doc["players"]


def test_never_forward_malformed_or_mixed_entries():
    run("""
const start=14;
for(const mutate of [
  r=>r[0][4]='PG<script>', r=>r[0][1]='draft', r=>r[0][13]='unexpected',
  r=>r[2][4]='54321-9999', r=>r[1][1]='123456-100', r=>r[2][0]=r[1][0],
  r=>r[6][start+3]='Unknown',r=>r.pop(),r=>r[8]=r[7],
  r=>r[7][start]='bad label',r=>r[7][start+4]='Secret',r=>r[7][start+2]='QB',
  r=>r[7][start+6]='unsure',r=>r[7][start+7]='-12',r=>r[7][start+8]='001',
  r=>r[7][start+9]='AAA@DDD',r=>r[7][start+10]='BZZ',r=>r[7][start+11]='AAA',
  r=>r[7][start+12]='Secret',r=>r[7][start+17]='MVP',
  r=>{r[7][start+4]='me@example.com';r[7][start]=r[7][start+1]+':me@example.com';}
]) {
  const r=csv.parse(docs[0].text);
  mutate(r);
  assert.throws(()=>FD.salaryFile(csv.stringify(r)),e=>!/(Secret|54321|9007199|me@example)/.test(e.message));
}
assert.throws(()=>FD.salaryFile(docs[0].text.replace('First line','=SUM(B5)')));
""")


def test_first_start_only_when_each_club_is_uniquely_matched_now():
    run("""
const D=require('./web/v3/desk-data.js'), now=1800000000000, docsN=docs[0];
const first=now+7200000, second=first+3600000;
const rows=docsN.players.map((p,i)=>({
  sport:'nba',state:{kind:'ok'},
  player:{id:'nba:player:espn:'+(100+i),name:p.name,role:p.positions[0],team:p.team,opponent:p.opponent},
  event:{id:p.game,id_kind:'canonical',label:'unrelated display name',teams:[p.team,p.opponent],
    status:'scheduled',start_utc:p.game==='AAA@BBB'?second:first},
  market:{period:'full_game',stat:'points'},
  offer:{platform:'prizepicks',offer_id:'offer'+i,revision:'1',line:18.5,seen_at:now,over:{offered:true}},
  scout:{projection:19}
}));
const board=records=>D.build({records},{sport:'nba',now,maxAgeMs:50000});
const actual=board(rows),salary=FD.salaryFile(docsN.text);
assert.equal(actual.groups.length,rows.length);
assert.equal(FD.startTime(docsN.text,actual,now+.15),first);
assert.equal(FD.startTime(salary,actual,now),first);
assert.equal(FD.startTime(salary,actual,actual.expires),null);
assert.equal(FD.startTime(salary,actual,now-100),null);
assert.equal(FD.startTime(salary,actual,first),null);
assert.equal(FD.startTime(salary,board(rows.filter(r=>r.player.team!=='CCC')),now),null);
assert.equal(FD.startTime(salary,board(rows.filter(r=>r.event.id==='AAA@BBB')),now),null);
const rival=structuredClone(rows[0]);
rival.event.id='other';rival.player.id='nba:player:espn:123456';
assert.equal(FD.startTime(salary,board([...rows,rival]),now),null);
rival.event.start_utc+=1000;
assert.equal(FD.startTime(salary,board([...rows,rival]),now),null);
const changed=structuredClone(rows);
for (const r of changed) if(r.player.team==='CCC')r.player.name+=' Jones';
assert.equal(FD.startTime(salary,board(changed),now),null);
for (const r of changed) r.event.id_kind='temporary';
assert.equal(FD.startTime(salary,board(changed),now),null);
assert.equal(FD.startTime('bogus',actual,now),null);
assert.equal(FD.startTime(salary,{...actual,sport:'nfl'},now),null);
""")
