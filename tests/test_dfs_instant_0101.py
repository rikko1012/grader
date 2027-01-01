"""Position-based research needs no manual lineup or salary on any scoring site."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_workspace_desk_1231 import isolate, request, MEMBER  # noqa: F401
import workspace_desk_live
import workspace_desk_slates
import workspace_desk

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_850_000_000_000
ROLE = {"nba":"PG SG SF PF C PG F C", "nfl":"QB RB RB WR WR WR TE RB",
        "cfb":"QB RB RB WR WR WR QB RB", "cbb":"G G G F F F C G", "nhl":"C C LW RW W D D F"}


def run(players, sport="nba", site="fanduel", now=NOW):
    if not shutil.which("node"):
        pytest.skip("Node not installed")
    body = json.dumps([players, sport, site, now], ensure_ascii=True)
    proc = subprocess.run(["node", "-e", """
     const m = require('./web/v3/dfs-instant.js');
     const input = JSON.parse(require('fs').readFileSync(0,'utf8'));
     const before = JSON.stringify(input);
     const result = m.build(...input);
     if(before !== JSON.stringify(input)) throw Error('player mutated');
     process.stdout.write(JSON.stringify(result));"""],
     cwd=ROOT, capture_output=True, text=True, timeout=10, check=True, input=body)
    return json.loads(proc.stdout)


def player(i, role="PG", **kw):
    o=dict(id=f"slot-{i}",pid=f"athlete-{i}",game=f"event-{i%2}",name=f"Player {i}",team=f"team-{i%4}",
           positions=role.split("/"), start=NOW+25000,score={"coverage":{"core":True},"parts":[]},
           basis="projection",points=25+i)
    o.update(kw)
    return o


@pytest.mark.parametrize("sport", ROLE)
@pytest.mark.parametrize("site", ["draftkings","fanduel"])
def test_no_salaries_uses_only_covered_current_players_and_roles(sport,site):
    original = [player(i,r) for i,r in enumerate(ROLE[sport].split())]
    result = run(original,sport,site)
    assert result["kind"]=="lineup" and result["games"]==2 and result["total"]==228
    assert {row["id"] for row in result["rows"]}=={r["id"] for r in original}
    assert not any(t in json.dumps(result) for t in ("salary","site","entry","unit","stake"))
    assert run(list(reversed(original)),sport,site)==result


def test_flexible_role_reassignment_beats_greedy_and_never_counts_a_second_alias():
    # The top dual-role player is essential at center. A naive pass assigning F
    # first would incorrectly drop a higher forward.
    ps=[player(i,role,points=100-i) for i,role in enumerate("F/C G G G F F F F C".split())]
    duplicate=[player(31,"C",points=91,pid="athlete-0"), player(32,"C",points=90,name="Pláyer 0",team="team-0")]
    r=run(ps+duplicate)
    assert r["total"]==772 and len(r["rows"])==8
    assert [p["id"] for p in r["rows"] if p["slot"]=="C"]==["slot-0"]


def test_incomplete_research_cannot_fill_a_roster_or_raise_a_total():
    ps=[player(i,x) for i,x in enumerate(ROLE["nba"].split())]
    for i,patch in enumerate([dict(start=NOW), dict(basis="average"),dict(basis="partial"),
                               dict(unavailable=True),dict(score={"coverage":{"core":False}}),
                               dict(score={"coverage":{"core":True},"parts":[{"until":NOW}]}),
                               dict(positions=[]),dict(pid=""),dict(ambiguous=True),dict(sport="nfl")],10):
        ps.append(player(i,"C",points=1000,**patch))
    r=run(ps)
    assert r["total"]==228
    assert run(ps[:3])["kind"]=="leaders"
    assert run([{**x,"game":"only"} for x in ps])["kind"]=="leaders"
    assert run(ps,now=NOW+25000)["rows"]==[]
    assert run(ps,site="arbitrary")["rows"]==[]


@pytest.mark.parametrize("mode",["slate","live"])
def test_session_eligibility_and_sport_gate_every_automatic_read(mode,monkeypatch):
    called=[]
    monkeypatch.setattr(workspace_desk_live,"read",lambda sport,q: (200, {"receipt":called.append(sport)}))
    monkeypatch.setattr(workspace_desk_slates,"read",lambda sport,site,t,*,encoded: {"published":called.append(sport),"encoded":encoded})
    def get(site="draftkings",**options):
        h=request(expected=MEMBER,**options)
        h.path+=f"&desk_mode={mode}&site={site}"
        return h._do_get()
    assert get(member=None)[0] in (401,403,404)
    assert get(member="inactive",paid=False)[0] in (401,403,404)
    assert get(member="someone-else")[0]==409
    assert get(leagues=False)[0]==404
    if mode=="slate":
        assert get(site="private-file")[0]==400
    assert not called
    code,body,headers=get()
    assert code==200 and called==["nfl"],(code,body)
    assert headers["Cache-Control"]=="private, no-store"
    monkeypatch.setattr(workspace_desk,"READS_PER_MINUTE",0)
    assert get()[0]==429 and called==["nfl"]

@pytest.mark.parametrize("sport", ROLE)
@pytest.mark.parametrize("site", ["draftkings", "fanduel"])
def test_a_single_game_winner_is_repaired_from_the_complete_pool(sport, site):
    ps = [player(i, role, points=100-i, game="A") for i, role in enumerate(ROLE[sport].split())]
    role = ps[-1]["positions"][0]
    # The last outsider can be below the original position cut. It must
    # displace the weakest starter, even with an expired higher alternative.
    ps.extend([player(8, role, points=92, game="B"), player(9, role, points=90, game="C"),
               player(10, role, points=105, game="D", start=NOW)])
    got = run(ps, sport, site)
    assert got["games"] == 2 and got["kind"] == "lineup" and got["total"] == 771
    assert {r["id"] for r in got["rows"]} == {f"slot-{n}" for n in (0,1,2,3,4,5,6,8)}
    assert run(ps[::-1], sport, site) == got


def test_outsider_can_reassign_slots_but_not_use_missing_positions():
    ps = [player(i, role, points=100-i, game="A")
          for i, role in enumerate("PG PG SG SF PF SF C C".split())]
    assert run(ps + [player(8, "NOT-ELIGIBLE", game="B")])["kind"] == "leaders"
    # Top score outside A is a guard. It should replace the second center,
    # with one of the guards moved into the utility position.
    ps.extend([player(8, "G", game="B", points=92), player(9, "C", game="B", points=85)])
    result = run(ps)
    assert result["games"] == 2 and result["total"] == 771
    assert {r["id"] for r in result["rows"]} == {f"slot-{n}" for n in (0,1,2,3,4,5,6,8)}

def test_pending_is_neither_a_withdrawal_nor_a_site_change(monkeypatch):
    calls = []
    def held(sport, site, t, *, encoded):
        calls.append((sport, site, encoded))
        return {"pending": True, "retryAfter": 3}
    monkeypatch.setattr(workspace_desk_slates, "read", held)
    h = request(expected=MEMBER)
    h.path += "&desk_mode=slate&site=auto"
    code, body, headers = h._do_get()
    assert (code, body) == (202, {"pending": True, "retryAfter": 3})
    assert headers["Retry-After"] == "3" and headers["Cache-Control"] == "private, no-store"
    assert calls == [("nfl", "draftkings", True)]
