"""Offline salary-cap lineup proofs. Fixture points are test objectives only."""
import itertools
import json
import random
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = "web/v3/dfs-solver.js"
NODE = shutil.which("node")


def run(script, payload):
    if not NODE:
        pytest.skip("Node is required")
    proc = subprocess.run([NODE, "-e", script], cwd=ROOT, text=True, encoding="utf8",
                          input=json.dumps(payload), capture_output=True, timeout=25)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def solve(*inputs):
    return run("""
const assert = require('node:assert/strict');
const {solveDfsLineup: solve} = require('./web/v3/dfs-solver.js');
const inputs = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const copy = JSON.stringify(inputs);
const results = inputs.map(solve);
assert.equal(JSON.stringify(inputs), copy);
console.log(JSON.stringify(results));
""", inputs)


def player(i, pos, points, salary=5000, team=0, **more):
    return dict(id=str(i), positions=pos.split("/"), points=points, salary=salary,
                team=f"t{team}", game=f"g{team//2}", **more)


def slots(*positions):
    return [dict(name=p or "UTIL", positions=p.split("/") if p else []) for p in positions]


def score(args, lineup):
    """Validate by direct evaluation, independent of assignment and pruning."""
    ids = {p["id"] for p in lineup}
    if len(ids) != len(args["slots"]) or ids.intersection(args.get("exclude", [])):
        return
    if not ids.issuperset(args.get("lock", [])):
        return
    if args.get("captain") and lineup[0]["id"] != args["captain"]:
        return
    if any(p.get("out") or not isinstance(p.get("points"), (int, float)) for p in lineup):
        return
    teams = Counter(p["team"] for p in lineup)
    if max(teams.values()) > args.get("maxTeam", 99) or len(teams) < args.get("minTeams", 1):
        return
    if len({p["game"] for p in lineup}) < args.get("minGames", 1):
        return
    if len({p["team"] for p in lineup if "G" not in p["positions"]}) < args.get("minSkaterTeams", 0):
        return
    total = spent = 0
    for i, (p, s) in enumerate(zip(lineup, args["slots"])):
        if s["positions"] and not set(s["positions"]).intersection(p["positions"]):
            return
        total += p["points"] * s.get("multiplier", 1)
        cost = p["salary"] * s.get("cost", 1)
        if i == 0 and s.get("multiplier", 1) != 1:
            cost = p.get("captain_salary", cost)
        spent += cost
    if spent <= args["cap"]:
        return total, spent


def verify(args, result):
    by_id = {p["id"]: p for p in args["players"]}
    assert result["ok"], result
    assert len(result["ids"]) == len(args["slots"])
    pts, spend = score(args, [by_id[i] for i in result["ids"]])
    assert result["salary"] == spend
    assert result["points"] == pytest.approx(pts)


def test_matches_exhaustive_search_with_all_valid_and_invalid_combinations():
    rng = random.Random(1805)
    cases = []
    for i in range(360):
        k = rng.randint(2, 4)
        pool = [player(j, rng.choice(["LW", "C", "RW", "LW/RW", "C/LW", "G"]),
                       rng.randint(-15, 140) / 10, rng.randrange(20, 82) * 100,
                       rng.randrange(4), out=rng.random() < .06)
                for j in range(rng.randint(k + 1, 8))]
        names = [p["id"] for p in pool]
        lineup = slots(*(rng.choice(["", "C", "C/LW", "LW/RW", "G", "RW", ""])
                         for _ in range(k)))
        args = dict(players=pool, slots=lineup, cap=rng.randrange(40, 85) * k * 100,
                    lock=rng.sample(names, rng.choice([0, 0, 1, 2])),
                    exclude=rng.sample(names, rng.choice([0, 0, 1])),
                    minSkaterTeams=rng.choice([0, 0, 1, 2]), minTeams=rng.choice([1, 2]),
                    maxTeam=rng.choice([k, k, 2]), minGames=rng.choice([1, 1, 2]))
        if i % 3 == 0:
            lineup[0].update(cost=rng.choice([1, 1.5]), multiplier=1.5)
            if i % 2 == 0:
                args["captain"] = rng.choice(names)
            if i % 4 == 0:
                pool[0]["captain_salary"] = 7300
        cases.append(args)
    solvable = 0
    for args, result in zip(cases, solve(*cases), strict=True):
        options = (score(args, xs) for xs in itertools.permutations(args["players"], len(args["slots"])))
        optimum = max((v[0] for v in options if v), default=None)
        if optimum is None:
            assert not result["ok"] and not result["optimal"] and not result["ids"]
            assert "time limit" not in result["error"]
        else:
            verify(args, result)
            assert result["optimal"] and result["points"] == pytest.approx(optimum), args
            solvable += 1
    assert 80 < solvable < len(cases) - 80


def test_rules_duplicate_identity_unavailable_status_lock_conflicts_and_inaccessible_spots():
    players = [player(0, "PG", 22), player(1, "PG/SG", 18, team=2),
               player(2, "SG", 70, out=True), player(3, "SG", None),
               player(4, "PG", ""), player(5, "PG", False), player(6, "SF", 90),
               player(7, "C", 40, salary=0), player(8, "PF", -1)]
    args = dict(players=players, slots=slots("SG", "PG"), cap=10000, minGames=2)
    checks = [
        dict(lock=["0", "1"], exclude=["0"]), dict(lock=["2"]), dict(lock=["3"]),
        dict(lock=["4"]), dict(lock=["5"]), dict(lock=["6"]), dict(lock=["7"]),
        dict(lock=["missing"]), dict(captain="0"), dict(lock=["0", "1", "6"]),
        dict(cap=9999), dict(players=players + [players[0]]), dict(slots=slots("C")),
        dict(slots=slots("PG", "PG", "PG")), dict(minTeams=3), dict(minGames=3),
        dict(lock=["0", "6"], maxTeam=1), dict(players=[]), dict(slots=[]), dict(cap=None),
        dict(slots=[{"name": "G", "positions": [], "multiplier": -1}]),
    ]
    result, *errors = solve(args, *[dict(args, **change) for change in checks])
    assert result["ids"] == ["1", "0"] and result["optimal"]
    for error in errors:
        assert not error["ok"] and not error["optimal"] and error["error"]
        assert error["salary"] == error["points"] == 0 and not error["ids"]


def test_mandatory_negative_and_zero_projections_and_fixed_captain_price():
    args = dict(players=[player(0, "A", 15, 5200, captain_salary=8000),
                         player(1, "B", 12, 5000), player(2, "B", 0, 4900),
                         player(3, "B", -5, 4800, team=2)],
                slots=[dict(name="CPT", positions=[], multiplier=1.5, cost=1.5), *slots("", "")],
                cap=17700, lock=["3"], captain="0")
    lineup, impossible, flex = solve(args, dict(args, cap=17699), dict(args, captain=None))
    verify(args, lineup)
    assert lineup["ids"][0] == "0" and set(lineup["ids"]) == {"0", "2", "3"}
    assert lineup["salary"] == 17700 and lineup["points"] == 17.5
    assert not impossible["ok"]
    assert flex["ids"][0] == "1" and flex["points"] == 28


def test_hockey_goalie_does_not_count_as_third_skater_team():
    args = dict(players=[player(0, "G", 25, team=0), player(1, "C", 30, team=1),
                         player(2, "W", 17, team=2), player(3, "D", 20, team=2),
                         player(4, "D", 4, team=0)],
                slots=slots("C", "W", "D", "G"), cap=50000, minSkaterTeams=3)
    lineup, blocked = solve(args, dict(args, exclude=["4"]))
    assert lineup["ids"] == ["1", "2", "4", "0"]
    assert not blocked["ok"]


def test_large_projected_pool_and_explicit_deadline():
    rng = random.Random(2027)
    players = [player(j, rng.choice(["QB", "WR", "WR", "RB", "TE", "DST"]),
                      rng.randrange(5, 250) * .1, rng.randrange(20, 90) * 100, rng.randrange(26))
               for j in range(850)]
    args = dict(players=players, slots=slots("QB", "RB", "RB", "WR", "WR", "WR", "TE", "WR/RB/TE", "DST"),
                cap=50000, minGames=2, minTeams=3, maxTeam=4, maxMs=2000, lock=["3"])
    lineup, timeout = solve(args, dict(args, maxMs=0))
    verify(args, lineup)
    assert lineup["optimal"]
    assert not timeout["ok"] and not timeout["ids"] and "time limit" in timeout["error"]


def test_web_worker_echoes_sequence_without_overwriting_window_handler_or_faking_optimality():
    args = dict(players=[player(0, "A", 15, 6000), player(1, "B", 12, 5000),
                         player(2, "B", 10, 4000), player(3, "A", 4, 3000)],
                slots=slots("A", "B"), cap=10000, seq=42, maxMs=1)
    result = run("""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const code = fs.readFileSync('web/v3/dfs-solver.js', 'utf8'), data = JSON.parse(fs.readFileSync(0));
const window = {onmessage: 5, postMessage() {}};
window.window = window;
vm.runInNewContext(code, window);
assert.equal(window.onmessage, 5);
assert.equal(window.solveDfsLineup({...data,maxMs:100}).points,25);
let ticks = 0;
const worker = {
  performance: {now() { return ticks++ < 2 ? 0 : 2; }},
  postMessage(m) { console.log(JSON.stringify(m)); }
};
vm.runInNewContext(code, worker);
worker.onmessage({data});
""", args)
    verify(args, result)
    assert result["seq"] == 42 and not result["optimal"]
