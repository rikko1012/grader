"""Only synthetic player inputs. Compare every roster to an independent direct scorer."""
from collections import Counter
from itertools import combinations, permutations
import random

import pytest

from tests.test_dfs_solver_1231 import player, run, score, slots, verify


def portfolios(*cases):
    return run("""
const assert = require('node:assert/strict');
const {solveDfsPortfolio: solve, verifyDfsPortfolio: verify} = require('./web/v3/dfs-solver.js');
const inputs = JSON.parse(require('fs').readFileSync(0, 'utf8')), copy=JSON.stringify(inputs);
const out = inputs.map(x => {
  const result=solve(x);
  assert.equal(verify(x,result),result.ok);
  return result;
});
assert.equal(JSON.stringify(inputs),copy);
console.log(JSON.stringify(out));
""", cases)


def check_set(args, result):
    lines = result["lineups"]
    assert result["ok"] and not result["optimal"] and 1 <= len(lines) <= args["count"]
    assert result["complete"] == (len(lines) == result["requested"] == args["count"])
    assert result["ids"] == lines[0]["ids"]
    for line in lines:
        verify(args, line)
    for a, b in combinations(lines, 2):
        assert len(set(a["ids"]) - set(b["ids"])) >= args.get("minUnique", 1)
    uses = Counter(p for l in lines for p in l["ids"])
    assert max(uses.values()) <= result["maxUses"] == len(lines) * args.get("maxExposure", 100) // 100


def test_every_next_roster_exact_against_enumeration_even_when_captain_and_goalie_rotate():
    rng = random.Random(12123)
    cases = []
    for i in range(110):
        size = rng.randrange(2, 5)
        pool = [player(j, rng.choice(["W", "C", "C/W", "D", "G"]),
                       rng.randint(-10, 90) * .2, rng.randint(27, 68) * 100,
                       rng.randrange(6), out=rng.random() < .04)
                for j in range(rng.randrange(5, 9))]
        lineup = slots(*(rng.choice(["", "", "", "C", "W", "W/C", "C/D", "D/G"]) for _ in range(size)))
        case = dict(players=pool, slots=lineup, count=rng.randrange(2, 6), maxMs=1600,
                    minUnique=rng.randint(1, min(2, size - 1)), cap=rng.randrange(45, 71) * size * 100,
                    minGames=rng.choice([1, 2]), minTeams=rng.choice([1, 2]), maxTeam=rng.choice([2, size]),
                    minSkaterTeams=rng.choice([0, 0, 1, 2]))
        if i % 4 == 0:
            case["lock"] = ["0"]
        if i % 5 == 1:
            case["exclude"] = ["1"]
        if i % 3 == 0:
            lineup[0].update(cost=1.5, multiplier=1.5)
            pool[0]["captain_salary"] = 6000
            if i % 2 == 0:
                case["captain"] = "0"
        cases.append(case)
    proven = 0
    for args, result in zip(cases, portfolios(*cases), strict=True):
        options = []
        for group in permutations(args["players"], len(args["slots"])):
            tested = score(args, group)
            if tested:
                options.append((tested[0], {p["id"] for p in group}))
        assert not result["timedOut"]
        if not options:
            assert not result["ok"] and not result["lineups"] and not result["ids"]
            continue
        check_set(args, result)
        for lineup in result["lineups"]:
            assert lineup["optimal"] and lineup["points"] == pytest.approx(max(x[0] for x in options))
            prior = set(lineup["ids"])
            options = [x for x in options if len(x[1] - prior) >= args["minUnique"]]
            proven += 1
        assert result["complete"] or not options
    assert proven > 100


def test_exposure_applies_to_actual_returned_count_and_does_not_silently_override_locks():
    base = dict(players=[player(i, "A", 20-i) for i in range(6)], slots=slots("", "", ""),
                cap=15000, count=4, minUnique=1, maxExposure=50)
    tight = dict(base, players=[player(i, "A" if i == 0 else "B", 17-i) for i in range(7)],
                 slots=slots("A", "B", "B"))
    expensive = dict(tight, players=tight["players"] + [player(9, "A", 30, salary=9600)])
    partial = dict(base, count=5, minUnique=3, maxExposure=80)
    one = dict(base, count=3, maxExposure=66, slots=slots("", ""))
    good, blocked_slot, unsafe, short, rounded, pin, captain = portfolios(
        base, tight, expensive, partial, one, dict(base, lock=["0"]), dict(base, captain="2"))
    check_set(base, good)
    assert good["complete"] and good["lineups"][0]["optimal"]
    check_set(one, rounded)
    assert rounded["complete"] and rounded["maxUses"] == 1
    check_set(partial, short)
    assert not short["complete"] and len(short["lineups"]) == 2 and short["maxUses"] == 1
    assert short["error"] and not short["timedOut"]
    assert not blocked_slot["ok"] and "for A " in blocked_slot["error"]
    # Two rosters using the sole affordable A player would be 100% exposure, even though
    # both fit the requested 2/4 maximum. No prefix is safe to display.
    assert not unsafe["ok"] and not unsafe["lineups"] and not unsafe["ids"]
    assert "exposure" in unsafe["error"]
    for blocked in [pin, captain]:
        assert not blocked["ok"] and "100%" in blocked["error"]


def test_captain_swap_does_not_make_the_same_roster_distinct():
    rules = dict(players=[player(i, "A", 2+i) for i in range(4)], count=3, cap=25000,
                 slots=[dict(name="CPT", cost=1.5, multiplier=1.5, positions=[]), *slots("", "", "")])
    single, constrained = portfolios(rules, dict(rules, lock=["0", "1", "2"], minUnique=2))
    check_set(rules, single)
    assert len(single["lineups"]) == 1 and not single["complete"]
    assert not constrained["ok"] and "locks" in constrained["error"]


def test_invalid_portfolio_controls_and_exhausted_clock_never_fall_back_to_single():
    base = dict(players=[player(i, "A", 7-i) for i in range(10)], count=3, cap=12000, slots=slots("", ""))
    invalid = [dict(count=v) for v in [None, True, 0, -1, 2.5, "3", 21]]
    invalid += [dict(maxExposure=v) for v in [None, 0, 20, 99.5, 101, "66"]]
    invalid += [dict(minUnique=v) for v in [None, 0, 3, 1.1]]
    invalid += [dict(players=[]), dict(players=base["players"]+[base["players"][0]]),
                dict(lock=["0"], exclude=["0"])]
    timed, *errors = portfolios(dict(base, maxMs=0), *[dict(base, **v) for v in invalid])
    assert timed["timedOut"] and not timed["ok"] and not timed["lineups"]
    for failure in errors:
        assert not failure["ok"] and not failure["timedOut"] and failure["error"]
        assert not failure["lineups"] and not failure["ids"] and not failure["complete"]


def test_one_shared_worker_deadline_limits_late_answers_by_actual_exposure():
    args = dict(players=[player(i, "G", 20-i) for i in range(12)], count=5,
                slots=slots("G", "G"), cap=11000, maxMs=999999)
    safe, blocked = run("""
const fs=require('node:fs'),vm=require('node:vm');
const data=JSON.parse(fs.readFileSync(0)),src=fs.readFileSync('web/v3/dfs-solver.js','utf8');
const results=[100,80].map(maxExposure=>{
  // The unconstrained first assignment is exact. Time advances before #2.
  let n=0;
  const worker={performance:{now(){return n++ < 3 ? 0 : 3001;}},
                postMessage(msg){this.answer=msg;}};
  vm.runInNewContext(src,worker);
  worker.onmessage({data:{...data,maxExposure}});
  return worker.answer;
});
console.log(JSON.stringify(results));
""", args)
    check_set(args, safe)
    assert safe["timedOut"] and len(safe["lineups"]) == 1 and safe["lineups"][0]["optimal"]
    assert not blocked["ok"] and blocked["timedOut"] and not blocked["lineups"]


def test_verifier_recomputes_both_contracts_and_rejects_tampering_and_stale_evidence():
    args = dict(players=[player(i, "C" if i < 4 else "W", 50-i, team=i%4) for i in range(10)],
                slots=slots("C", "W", "W"), count=3, cap=17000, minUnique=1)
    assert run("""
const assert=require('node:assert/strict'),fs=require('node:fs');
const {solveDfsLineup: one,solveDfsPortfolio: many,verifyDfsPortfolio: valid}=require('./web/v3/dfs-solver.js');
const a=JSON.parse(fs.readFileSync(0,'utf8')), b={...a,count:1}, r=many(a), s=one(b);
assert.deepEqual(s,many(b));
assert.deepEqual(s,many({...a,count:undefined}));
assert.ok(valid(b,s)&&valid(a,r));
for (const [args,out] of [[a,r],[b,s]]) {
 const first=out.ids[0], other=args.players.find(p=>!out.ids.includes(p.id)).id;
 for(const edits of [{cap:14999},{lock:[other]},{captain:other},{exclude:[first]},{maxTeam:1,minTeams:4},
   {minSkaterTeams:4},{minGames:3},{players:[...args.players,args.players[0]]}])
   assert.equal(valid({...args,...edits},out),false);
 for (const key of ['salary','points']) assert.equal(valid(args,{...out,[key]:out[key]+1}),false);
 for (const edits of [{out:true},{points:null},{points:0},{positions:['Z']},{salary:5001}])
   assert.equal(valid({...args,players:args.players.map(p=>p.id===first?{...p,...edits}:p)},out),false);
 for(const ids of [[first,first,out.ids[2]],out.ids.slice().reverse(),[],['X',...out.ids.slice(1)]])
   assert.equal(valid(args,{...out,ids}),false);
}
for(const edits of [{requested:8},{maxUses:6},{lineups:[...r.lineups,r.lineups[0]]},{lineups:r.lineups.slice(1)},
  {lineups:r.lineups.map((v,i)=>i===2?r.lineups[0]:v)},{complete:false},{lineups:[null]}, {optimal:true}])
 assert.equal(valid(a,{...r,...edits}),false);
assert.equal(valid({...a,maxExposure:67},{...r,maxUses:2}),false);
assert.equal(valid({...a,minUnique:3},r),false);
console.log('true');
""", args)


def test_large_pool_twenty_rosters_deterministic_and_worker_sequence_preserved():
    rng = random.Random(803)
    args = dict(players=[player(i, ["PG","SG","SF","PF","C"][i%5],rng.randint(0,450)/10,
                                salary=4000 + 100*(i%10),team=i%26) for i in range(420)],
                slots=slots("PG","SG","SF","PF","C","PG/SG","SF/PF","PG/SG/SF/PF/C"),
                cap=50000, count=20, maxExposure=70, minUnique=1, minGames=2, maxMs=2600, seq=518)
    result = run("""
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('web/v3/dfs-solver.js','utf8'),data=JSON.parse(fs.readFileSync(0));
const api=require('./web/v3/dfs-solver.js');
const worker={performance,postMessage(msg){this.received=msg;}};
vm.runInNewContext(src,worker);
worker.onmessage({data});
const r=worker.received;
assert.ok(api.verifyDfsPortfolio(data,r));
assert.equal(JSON.stringify(r.lineups.map(p=>p.ids)),JSON.stringify(api.solveDfsPortfolio(data).lineups.map(p=>p.ids)));
console.log(JSON.stringify(r));
""", args)
    assert result["seq"] == args["seq"]
    check_set(args, result)
    assert result["complete"] and result["lineups"][0]["optimal"]
