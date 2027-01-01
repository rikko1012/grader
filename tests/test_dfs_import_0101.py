"""Offline privacy boundary for salary and entry files, including local-only columns."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from dfs_sources import draftkings, fanduel
from tests.test_dfs_dk_entries_0101 import sample as dk_entry
from tests.test_dfs_fd_entries_0101 import sample as fd_entry
from tests.test_dfs_fd_practice_template_0101 import files


def run(program, payload):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    prefix = """
const assert=require('node:assert/strict'), fs=require('node:fs');
const {read}=require('./web/v3/dfs-import.js'), C=require('./web/v3/dfs-csv.js');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
function deny(raw,site) {
  assert.throws(()=>read(raw,site),err=>err instanceof Error &&
    !/Private|Secret|Owner|@|123456|789-|9007199|Alice/.test(err.message));
}
"""
    result = subprocess.run([node, "-e", prefix + program], cwd=Path(__file__).resolve().parents[1],
                            input=json.dumps(payload), encoding="utf-8", capture_output=True, timeout=18)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_all_formats_extract_only_salary_columns_and_preserve_players(monkeypatch):
    docs = [dk_entry(s, single) for s in ("nba", "nfl", "nhl", "cfb", "cbb") for single in (False, True)]
    docs += [fd_entry(s, single, old) for s in ("nba", "nfl") for single in (False, True) for old in (False, True)]
    docs += [files(s)[0] for s in ("nhl", "cbb", "cfb")]
    out = run("""
const answer=input.map(({text,slate:{site}})=>{
  const parsed=read(text,site);
  assert.equal(parsed.entries,true);
  assert.deepEqual(Object.keys(parsed).sort(),['csv','entries']);
  assert(!/Private|Secret|9007199|970000|Instruction|Contest Name|entry_id|Practice, example/.test(parsed.csv));
  const rows=C.parse(parsed.csv), head=rows[0];
  assert.equal(head.length,site==='fanduel'?11:9);
  const wider=rows.map((r,i)=>[i?'Owner Alice':'Owner',...r.slice().reverse(),i?'Alice@example.com':'Email',
      i?'Secret':'My projections',i?'99':'Max Exposure']);
  const cleaned=read('\ufeff'+C.stringify(wider),site);
  assert.deepEqual(cleaned,{csv:parsed.csv,entries:false});
  assert.deepEqual(read(parsed.csv,site),cleaned);
  deny(text,site==='fanduel'?'draftkings':'fanduel');
  deny(cleaned.csv,site==='fanduel'?'draftkings':'fanduel');
  return parsed.csv;
});
process.stdout.write(JSON.stringify(answer));
""", docs)
    monkeypatch.setattr(draftkings, "_now", lambda: "2031-01-01T00:00:00Z")
    for doc, text in zip(docs, json.loads(out), strict=True):
        s = doc["slate"]
        provider = draftkings if s["site"] == "draftkings" else fanduel
        slate, players = provider.import_csv(text, s["sport"], start=s["start"])
        # The DK identifier hashes source bytes. Canonical column order and whitespace can change it.
        assert all(slate[k] == s[k] for k in ("sport", "site", "games", "start", "format"))
        assert players == doc["players"]


def test_plain_modern_legacy_and_minimal_salaries_preserve_only_known_fields():
    run(r"""
const raw='Id,Position,First Name,Nickname,Last Name,FPPG,Played,Salary,Game,Team,Opponent,Injury Indicator,Injury Details,Tier,,,Roster Position\n'+
  '11-101,WR,Private,"Jo Doe, Jr.",Secret,12.35,6,"$6,500",PIT@BUF,BUF,PIT,Q,Private,,,,WR/FLEX\n'+
  '11-102,D,Secret,New York,Private,NaN,0,4000,NYJ@NE,NYJ,NE,,,,,,DEF\n';
const fd=read(raw,'fanduel');
assert.equal(fd.entries,false);
assert.deepEqual(C.parse(fd.csv).slice(1),[
  ['11-101','WR','Jo Doe, Jr.','6500','PIT@BUF','BUF','PIT','Q','WR/FLEX','12.35','6'],
  ['11-102','D','New York','4000','NYJ@NE','NYJ','NE','','DEF','','0']]);
const minimal='Id,Position,Nickname,Salary,Game,Team,Opponent\n'+
  '11-101,WR,Jo,6500,PIT@BUF,BUF,PIT\n11-102,D,New York,4000,NYJ@NE,NYJ,NE\n';
assert.equal(C.parse(read(minimal,'fanduel').csv)[1].length,11);
const old=raw.replace('Tier,,,','Min Exposure,Max Exposure,Projected Ownership,').replace('Private,,,,WR','Private,1,9,6,WR');
assert.deepEqual(read(old,'fanduel'),fd);
assert.deepEqual(read(C.stringify(C.parse(raw).map((r,i)=>[...r,i?'Alice@example.com':'Email'])),'fanduel'),fd);
deny(raw.replace('Private,,,,WR','Private,,Secret,,WR'),'fanduel');
deny(raw.replace('Tier,,,','Tier,,'),'fanduel');
deny(raw.replace('11-102','99-102'),'fanduel');
deny(raw.replace('11-102','11-101'),'fanduel');
deny(raw.replace('Jo Doe, Jr.','Alice@example.com'),'fanduel');
deny(raw.replace('Jo Doe, Jr.','Alice 123-456-7890'),'fanduel');
deny(raw.replace('Jo Doe, Jr.','\u200b=WEBSERVICE(2)'),'fanduel');
deny(raw.replace('PIT@BUF','BUF@NYJ'),'fanduel');
deny(raw.replace('WR/FLEX','Private'),'fanduel');
deny(raw.replace('12.35','Secret'),'fanduel');
deny(raw.replace('Q,Private','Owner,Private'),'fanduel');
deny(raw.replace('Nickname','Email'),'fanduel');
deny(raw.replace('First Name','id'),'fanduel');
deny(raw.replace('WR/FLEX','WR/FLEX,Secret'),'fanduel');
deny(raw.replace('Salary','Entry ID'),'fanduel');
deny(raw.replace('Opponent','Contest Name'),'fanduel');
""", None)


def test_draftkings_standard_bad_dates_ids_headers_and_untrusted_files():
    run(r"""
const [d,f]=input;
const valid=read(d.text,'draftkings').csv;
for(const cell of ['-','--','"-"','"--"']){
  const missing=read(valid.replace(',10.3\r\n',','+cell+'\r\n'),'draftkings');
  assert.equal(C.parse(missing.csv)[1][8],'');
}
deny(valid.replace(',10.3\r\n',',-2+2\r\n'),'draftkings');
for(const change of [
  r=>r[1][1]='Alice (505)',r=>r[1][3]='123456',r=>r[1][5]='999999',r=>r[1][6]='Private',
  r=>r[1][6]=r[1][6].replace('12/31','02/31'),r=>r[1][7]='ZZZ',r=>r[1][8]='Owner',
  r=>r[1][4]='Secret',r=>r[1][0]='Secret',r=>r[1].pop(),r=>r.push(r[1]),
  r=>r[0][0]='Entry ID',r=>r[0][1]='Instructions',r=>r[0][4]='Name',r=>r[0].push('Contest ID'),
  r=>r[1][2]='Alice@example.com',r=>r[1][2]='<img>',r=>r[1][2]='Alice\nOwner',
]){const rows=C.parse(valid);change(rows);deny(C.stringify(rows),'draftkings');}
for(const v of [null,undefined,'','private',{},[],1,true,'x'.repeat(2097153)])deny(v,'draftkings');
for(const v of ['dk','DraftKings','unknown',undefined,'constructor','__proto__',{},['draftkings']])deny(valid,v);
for(const {text,slate:{site}} of input){
  deny(text.split('\n').slice(0,3).join('\n'),site);
  deny(text.replace(/Entry ID|entry_id/,'Private'),site);
  deny(text.replace(/Instructions/,'Secret'),site);
  deny(text.replace(/Instructions/,'=4+4'),site);
  deny(text.replace(/Instructions/,'Owner@example.com'),site);
}
""", [dk_entry(), fd_entry()])
