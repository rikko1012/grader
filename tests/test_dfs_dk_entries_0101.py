"""Synthetic DraftKings Edit Entries files and actual salary importer, entirely offline.

Structure: https://github.com/bobbymay/DraftKings-Lineup-Generator/blob/master/DKEntries.csv
Workflow: DraftKings KB0010800. No account or real contest or athlete data.
"""
import csv
import io
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import pytest

from dfs_sources import draftkings


ROOT = Path(__file__).resolve().parents[1]
SLOTS = {
    "nba": "PG SG SF PF C G F UTIL",
    "nfl": "QB RB RB WR WR WR TE FLEX DST",
    "cfb": "QB RB RB WR WR WR FLEX S-FLEX",
    "cbb": "G G G F F F UTIL UTIL",
    "nhl": "C C W W W D D G UTIL",
}
POS = {
    "nba": "PG/SG SG SF PF C PG PF/C C",
    "nfl": "QB RB RB WR WR WR TE WR D/ST",
    "cfb": "QB RB RB WR WR WR RB QB",
    "cbb": "G G/F G F F F G F",
    "nhl": "C C LW RW W D D G C",
}


def write_csv(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue()


def sample(sport="nba", single=False, *, mode="", salary=5000):
    slots = SLOTS[sport].split()
    positions = POS[sport].split()
    if single:
        slots = ["CPT"] + ["FLEX" if sport in ("nfl", "nhl") else "UTIL"] * 5
        positions = positions[:6]
    salary_rows = ["Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame".split(",")]
    info = ["AA@BB 12/31/2031 08:15PM ET", "CC@DD 12/31/2031 10:00PM ET"]
    existing, ids = [], []
    for i, pos in enumerate(positions):
        g = 0 if single or mode == "one-game" or i % 2 == 0 else 1
        team = (["AA", "BB", "CC", "DD"][(2 * g) + (i // 2 % 2)]) if not single else ["AA", "BB"][i % 2]
        if mode == "few-teams":
            team = "AA" if single else ["AA", "CC"][g]
        pid, name = str(500 + i), "J. León, Jr." if i == 0 else "Athlete " + str(i)
        ids.append(pid)
        roster = slots[1] if single else {
            "nba": pos + ("/G" if "G" in pos else "/F" if "F" in pos else "") + "/UTIL",
            "nfl": pos + ("/FLEX" if pos in ("RB", "WR", "TE") else ""),
            "cfb": pos + ("/FLEX" if pos != "QB" else "") + "/S-FLEX",
            "cbb": pos + "/UTIL", "nhl": "G" if pos == "G" else ("W" if pos in ["LW", "RW"] else pos) + "/UTIL"
        }[sport]
        if single:
            cid = str(900 + i)
            salary_rows.append([pos, name+" ("+cid+")", name, cid, "CPT", str(salary*3//2), info[g], team, "10.3"])
        salary_rows.append([pos, name+"  ("+pid+")", name+" ", pid, roster, str(salary), info[g], team, "10.3"])
        existing.append(name + " (" + (cid if single and not i else pid) + ")")
    if mode == "one-game":
        salary_rows.append(["C", "Reserve (700)", "Reserve", "700", "C/UTIL", "4900", info[1], "CC", "0"])
    with patch.object(draftkings, "_now", return_value="2031-01-01T00:00:00Z"):
        slate, players = draftkings.import_csv(write_csv(salary_rows), sport)
    end = len(slots) + 4
    rows = [["Entry ID", "Contest Name", "Contest ID", "Entry Fee", *slots, "", "Instructions"]]
    for i in range(1, len(salary_rows) + 7):
        left = [""] * end
        if i in (1, 2, 8) and (not mode and salary == 5000 or i == 1):
            left[:4] = [str(9007199254740992+i), "Practice, example", "721", "$0.25"]
            if i == 2:
                left[4:] = existing
        right = salary_rows[i-7] if i >= 7 else [str(i) + ". Instruction" if i < 6 else ""]
        rows.append([*left, "", *right])
    return {"slate": slate, "players": players, "text": "\ufeff"+write_csv(rows), "lineup": {
        "ids": ids, "salary": salary * len(slots) + (salary//2 if single else 0), "points": 72.25}}


PRELUDE = r"""
const assert = require('node:assert/strict');
const CSV = require('./web/v3/dfs-csv.js'), Rules = require('./web/v3/dfs-rules.js');
const DK = require('./web/v3/dfs-dk-entries.js');
assert.equal(globalThis.PGDfsDKEntries,DK);
const {slate,players,text,lineup} = doc;
const starts = new Map(slate.games.map(g=>[g.id,Date.parse(g.start)]));
const rules = Rules.forSlate(slate), end = 4+rules.slots.length, now = Date.parse(slate.start)-3600000;
const input = {slate,players,text,rules,starts,now};
const assignment = {id:'9007199254740993',contest:'721',lineup};
const fill = (changes={},assignments=[assignment])=>DK.fill({...input,...changes,assignments});
function deny(change) {
  const rows = CSV.parse(text);
  change(rows);
  const changed = CSV.stringify(rows);
  assert.throws(()=>DK.inspect({...input,text:changed}));
  assert.throws(()=>fill({text:changed}));
}
"""


def check(js, **kw):
    node = shutil.which("node")
    if not node:
        pytest.skip("Requires Node")
    src = "const doc=" + json.dumps(sample(**kw)) + ";\n" + PRELUDE + js
    p = subprocess.run([node, "-"], cwd=ROOT, text=True, encoding="utf-8", input=src,
                       capture_output=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return p.stdout


@pytest.mark.parametrize("sport", SLOTS)
@pytest.mark.parametrize("single", [False, True])
def test_only_named_slots_can_change(sport, single):
    check(r"""
    const before=JSON.stringify(input);
    const {entries}=DK.inspect(input);
    assert.equal(entries.length,3);
    assert.deepEqual(entries[0],{id:'9007199254740993',contest:'721',name:'Practice, example',fee:'$0.25',occupied:false});
    assert.equal(entries[1].occupied,true);
    assert.equal(entries[2].occupied,false);
    const {csv,count}=fill({},[assignment,{id:entries[2].id,lineup}]);
    assert.equal(count,2);
    const expected=CSV.parse(text), chosen=[...lineup.ids];
    if(slate.format==='showdown')chosen[0]=players[0].captain_id;
    for(const i of [1,8])expected[i].splice(4,chosen.length,...chosen);
    assert.deepEqual(CSV.parse(csv),expected);
    assert.ok(DK.inspect({...input,text:csv}).entries.every(e=>e.occupied));
    const edit=fill({},[{id:entries[1].id,lineup}]);
    assert.deepEqual(CSV.parse(edit.csv)[2].slice(4,end),chosen);
    assert.equal(JSON.stringify(input),before);
    """, sport=sport, single=single)


def test_no_template_invention_ids_and_cross_contest_changes():
    check(r"""
    for(const change of [
      r=>r[0][4]='FLEX', r=>r[0][1]='Other', r=>r[0].pop(),
      r=>r[1][0]='', r=>r[1][0]='1.29E+18',r=>r[1][0]='001',
      r=>r[1][0]=r[2][0],r=>r[1][1]='Swapped contest',r=>r[1][2]='9E+13',
      r=>r[1][3]='$5',r=>r[1][4]='500',r=>r[1][end]='extra',
      r=>r[2][4]='Different (500)',r=>r[2][4]='A (501) (LOCKED)',
      r=>r.splice(7),r=>r.pop(),r=>r.push(r[10]),r=>r[7][end+5]='Broken',
      r=>r.splice(1,0,...Array.from({length:498},(_,i)=>[String(i+1),...r[1].slice(1)]))
    ])deny(change);
    for(const a of [[],[assignment,assignment],[{...assignment,id:'82'}],[{...assignment,contest:'813'}],
        [{...assignment,id:Number(assignment.id)}]])assert.throws(()=>fill({},a));
    assert.throws(()=>fill({slate:{...slate,contest:'850'}}));
    assert.throws(()=>fill({slate:{...slate,site:'fanduel'}}));
    assert.throws(()=>fill({rules:{...rules,cap:100000}}));
    assert.throws(()=>fill({rules:{...rules,custom:true}}));
    """)


def test_salary_proof_and_clock_checked_on_each_fill():
    check(r"""
    DK.inspect(input);
    for(const [j,value] of [[0,'SF'],[1,'No match (500)'],[2,'Different'],[3,'501'],[4,'PG/G/UTIL'],
                         [5,'5100'],[6,'AA@BB 12/31/2031 08:15PM EDT'],[6,'BB@AA 12/31/2031 08:15PM ET'],
                         [6,'AA@BB 12/31/2031 08:14PM ET'],[6,'AA@BB 12/31/2032 08:15PM ET'],
                         [7,'BB'],[8,'unquoted']])deny(r=>r[8][end+1+j]=value);
    for(const change of [{now:now+3600000},{now:NaN},{now:undefined},{starts:new Map()},
        {starts:new Map(starts).set(players[0].game,now+1000)},
        {slate:{...slate,start:slate.games[1].start}},{slate:{...slate,locked:true}},
        {slate:{...slate,games:[{...slate.games[0],lock_utc:new Date(now).toISOString()},slate.games[1]]}},
        {players:players.slice(1)}])assert.throws(()=>fill(change));
    for(const cell of ['=hidden()', ' +cmd', '\u200B@trap', '－danger', '\u0000']) {
      const changed=text.replace('Instruction',cell).replace('1. ','');
      assert.throws(()=>fill({text:changed}),e=>!e.message.includes(cell));
    }
    """)


def test_wrong_athletes_slots_and_budget_rejected():
    check(r"""
    const ids=lineup.ids;
    for(const change of [{salary:0},{points:NaN},{ok:false},{ids:ids.slice(1)},
         {ids:['500','500',...ids.slice(2)]},{ids:['999',...ids.slice(1)]},
         {ids:[ids[2],ids[1],ids[0],...ids.slice(3)]}])
      assert.throws(()=>fill({},[{...assignment,lineup:{...lineup,...change}}]));
    for(const flags of [{out:true},{status:'Doubtful'},{locked:true},{unavailable:true},{draft_id:'503'}])
      assert.throws(()=>fill({players:[{...players[0],...flags},...players.slice(1)]}));
    """)


@pytest.mark.parametrize("config", [
    {"mode": "one-game"}, {"mode": "few-teams", "sport": "nhl"},
    {"mode": "few-teams", "single": True}, {"salary": 6500},
])
def test_site_team_game_and_cap_checks(config):
    check("DK.inspect(input); assert.throws(()=>fill());", **config)


def test_captain_is_one_athlete_and_cannot_be_substituted_as_flex():
    check(r"""
    deny(r=>r[2][4]=players[0].id);
    deny(r=>r[2][5]=players[1].captain_id);
    deny(r=>r[8][end+5]='FLEX');
    for(const id of [players[0].id,players[1].captain_id]){
      const ids=[...lineup.ids];ids[1]=id;
      assert.throws(()=>fill({},[{...assignment,lineup:{...lineup,ids}}]));
    }
    """, sport="nfl", single=True)


@pytest.mark.parametrize("sport", SLOTS)
@pytest.mark.parametrize("single", [False, True])
def test_extract_only_public_catalog_and_round_trip_through_real_importer(sport, single):
    salary = check(r"""
    const rows=CSV.parse(text);
    rows[1][end+1]='Private instructions go here';
    rows[8][0]='9911337799113377';
    rows[8][1]='Private account';
    rows[8][2]='90000010002';
    rows[8][3]='$12.75';
    const output=DK.salaryFile(CSV.stringify(rows));
    assert.deepEqual(CSV.parse(output),rows.slice(7).map(r=>r.slice(end+1)));
    assert.ok(CSV.parse(output).every(r=>r.length===9));
    for(const privateValue of ['Private','Practice','9911337799113377','90000010002','900719925474099',
       '$0.25','$12.75','Entry ID','Contest Name','Instructions']) assert.ok(!output.includes(privateValue));
    assert.equal(DK.salaryFile(output),null);
    process.stdout.write(output);
    """, sport=sport, single=single)
    with patch.object(draftkings, "_now", return_value="2031-01-01T00:00:00Z"):
        slate, players = draftkings.import_csv(salary, sport)
    expected = sample(sport, single)
    assert players == expected["players"]
    for key in ("start", "games", "site", "sport", "format"):
        assert slate[key] == expected["slate"][key]


def test_reject_malformed_entry_without_echo_or_upload_fallback():
    check(r"""
    assert.equal(DK.salaryFile('Player,Salary\nSomeone,6800'),null);
    for (const change of [
      rows=>rows[0][4]='NOT-A-SLOT',
      rows=>rows[0][end+1]='',
      rows=>rows[0][0]='',
      rows=>rows[0]=['renamed','metadata','fee','other'],
      rows=>rows[1][0]=rows[2][0],
      rows=>rows[1][0]='',
      rows=>rows[1][3]='hidden',
      rows=>rows[2][4]='None (8001)',
      rows=>rows.splice(7),
      rows=>rows[7][end+2]='',
      rows=>rows[8].push('Private'),
      rows=>rows[8][end+4]='9007199254740993',
      rows=>rows[8][end+1]='Private',
      rows=>rows[8][end+3]='private@example.net',
      rows=>rows[8][end+5]='Other',
      rows=>rows[8][end+7]='Private',
      rows=>rows[8][end+9]='Private',
      rows=>rows[8][end+6]='0',
      rows=>rows.push(rows[9]),
    ]){
      const r=CSV.parse(text);change(r);
      assert.throws(()=>DK.salaryFile(CSV.stringify(r)),e=>e instanceof Error&&!/Private|900719925|hidden|Practice|example.net/i.test(e.message));
    }
    assert.throws(()=>DK.salaryFile(text.replace('1. Instruction','=private()')));
    """)


def test_extract_missing_or_reassigned_captain_denied():
    check(r"""
    for (const change of [
        rows=>rows.splice(10,1),
        rows=>rows[8][end+6]='9000',
        rows=>rows[8][end+5]='FLEX',
        rows=>rows[2][4]='500',
    ]) {
      const r=CSV.parse(text);change(r);
      assert.throws(()=>DK.salaryFile(CSV.stringify(r)));
    }
    """, sport="nfl",single=True)
