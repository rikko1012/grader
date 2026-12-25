"""The names of a typed request, looked up on the page's loaded boards (web/upgrade-hub.js findName, genieNames, genieTest), with the real reader
in front: which lines a request leaves on the board, and what its line says. Run in node on a small made-up board."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace_genie_ask as reader

HUB = Path(__file__).resolve().parents[1] / "web" / "upgrade-hub.js"
SPORTS = {"nba": "NBA", "nfl": "NFL", "cs2": "CS2", "tennis": "Tennis"}
ROWS = [("nba", *r.split(":")) for r in """LeBron James:LAL:WAS|Luka Doncic:LAL:WAS|Bub Carrington:WAS:LAL|Jayson Tatum:BOS:NYK|Jalen Brunson:NYK:BOS|Trae Young:ATL:MIA|Jalen Williams:OKC:PHX|Jaylin Williams:OKC:PHX
|Mark Williams:PHX:OKC|Grant Williams:CHA:CHI|Patrick Williams:CHI:CHA|Ziaire Williams:BKN:UTA|LeBron James + Luka Doncic:LAL:WAS""".replace("\n", "").split("|")] + [
    ("nfl", "Bijan Robinson", "ATL", "DET"), ("nfl", "Jared Goff", "DET", "ATL"), ("cs2", "NiKo", "Falcons", "Spirit"), ("cs2", "donk", "Spirit", "Falcons"),
    ("tennis", "Aryna Sabalenka", "", "Iga Swiatek"), ("tennis", "Iga Swiatek", "", "Aryna Sabalenka")]


@pytest.fixture(scope="module")
def page():
    if not shutil.which("node"):
        pytest.skip("node")
    hub = HUB.read_text(encoding="utf-8")
    fold = next(x for x in hub.splitlines() if x.startswith("  const fold=s=>"))
    code = fold + "\n" + hub[hub.index("  const TEAMS={nba:"):hub.index("  async function genieRequest(")]

    def run(*requests):
        """[(line, names of the players left, answer)] of each (text, surface)"""
        read = [reader.read(t, s) for t, s in requests]
        js = f"""const SPORTS={json.dumps(SPORTS)},ROWS={json.dumps(ROWS)},H={{}},EXTRA=[],C={{PLATFORMS:{{}}}},launched=()=>true,allowed=()=>Object.keys(SPORTS),gradeAll=['C-','C','C+','B-','B','B+','A-','A','A+'];
const L=ROWS.map(([sport,name,team,opponent])=>({{sport,player:{{name,team,team_abbr:team,opponent}},market:{{stat:'points',stat_label:'Points'}},event:{{}}}}));
const R={{me:{{features:{{genie:true}}}},boards:Object.fromEntries(Object.keys(SPORTS).map(s=>[s,{{recs:new Map(L.filter(r=>r.sport===s).map((r,i)=>[i,r]))}}]))}};
{code}
console.log(JSON.stringify({json.dumps(read)}.map(d=>{{const n=genieNames(d.names,d.command?.sports),t=genieTest(n.found),s=d.command?.sports;
return [genieWords(d.command,n.found),L.filter(r=>(!s||s.includes(r.sport))&&t(r)).map(r=>r.player.name),n];}})));"""
        return json.loads(subprocess.run(["node", "-"], input=js, capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    return run


def test_the_opponent_of_a_request(page):
    a, b, c, d, e, f, g = page(("overs vs lakers", "board"), ("points against the wizards", "board"), ("4 pick vs wizards no lebron", "build"), ("lakers vs celtics", "board"),
                               ("lebron vs wizards", "board"), ("overs vs luka", "board"), ("overs against swiatek", "board"))
    assert a[0] == "Against Los Angeles Lakers · Over" and a[1] == ["Bub Carrington"]
    assert b[1] == ["LeBron James", "Luka Doncic", "LeBron James + Luka Doncic"]
    assert c[1] == ["Luka Doncic"] and c[0] == "4 picks · against Washington Wizards · without LeBron James"
    assert {"LeBron James", "Jayson Tatum"} <= set(d[1]) and "against" not in d[0]          # a match is named by its two teams
    assert e[1] == ["LeBron James", "LeBron James + Luka Doncic"] and f[1] == ["Bub Carrington"] and g[1] == ["Aryna Sabalenka"]


def test_a_left_out_name_takes_everyone_it_can_be(page):
    a, b, c, d, e = page(("4 pick nba no williams", "build"), ("4 pick no falcons", "build"), ("4 pick nfl and cs2 no falcons", "build"), ("4 pick cs2 no falcons", "build"), ("4 pick no jalen williams", "build"))
    assert not [n for n in a[1] if "Williams" in n] and len(a[1]) == 7 and a[0] == "4 picks · NBA · without every Williams"
    for x in (b, c):
        assert not {"NiKo", "Bijan Robinson"} & set(x[1]) and "donk" in x[1] and "Atlanta Falcons" in x[0] and "Falcons" in x[0].replace("Atlanta Falcons", ""), x
    assert "Atlanta" not in d[0] and d[1] == ["donk"]                                       # the sports asked for only
    assert "Jalen Williams" not in e[1] and "Jaylin Williams" in e[1]


def test_a_name_that_fits_too_many_is_not_called_missing(page):
    a, b, c = page(("williams overs", "board"), ("luka d points", "board"), ("jalen williams overs", "board"))
    assert a[2]["many"] == ["williams"] and not a[2]["missing"] and not a[2]["found"]
    assert b[0] == "Luka Doncic · points" and "Bub Carrington" not in b[1] and c[1] == ["Jalen Williams"]


def test_a_left_out_name_we_cannot_find_is_told_apart(page):
    a, b, c = page(("4 pick nba no lakrs", "build"), ("4 pick nba with lakrs", "build"), ("nba no raptors", "board"))
    assert a[2]["missing"] == a[2]["lost"] == ["lakrs"] and b[2]["missing"] == ["lakrs"] and not b[2]["lost"]
    assert not c[2]["missing"] and c[2]["found"][0]["idle"]                                 # a team we know, without a line today
