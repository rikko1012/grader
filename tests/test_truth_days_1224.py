"""Owner order Dec 24, 2026, after the check of claude/truthfix-1224: a game is SHOWN with the arena's day, and nothing else moves
because of it. Every number is a TEST FIXTURE."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import player_research
import research_games
import workspace_listings as wl
import workspace_newsports as ns

ROOT = Path(__file__).resolve().parents[1]
node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
SPORTS = ("cfb", "cbb", "nhl", "wnba", "mlb")


def raw(sport, clock, through="2026-12-10", stat="points"):
    """A line without a forecast; its projection comes from the player's own past games ("through" = the UTC day of the newest)."""
    return {"row_id": "rid", "no_forecast": "stat_not_graded",
            "offer": {"platform": "underdog", "event_id": sport + ":ud:e", "player_id": sport + ":ud:p", "stat": stat, "scope": "full_game",
                      "line": 17.5, "start": "2026-12-14T03:00:00Z", "observed_at": "2026-12-12T01:50:00Z", "revision": "abc",
                      "sides": {"over": {}, "under": {}}},
            "quote": {"evaluated_at": "2026-12-12T02:00:00Z"},
            "research_log": {"player_id": sport + ":espn:p", "event_id": sport + ":espn:e", "stat": stat, "scope": "full_game",
                             "point": {"model": "history-p1", "projection": 18, "n": 3, "through": through},
                             "games": [[f"{sport}:espn:{d}", f"2026-12-{d:02d}T{clock}Z", "UT", 18] for d in (10, 8, 1)]}}


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("clock,shown", [("01:00:00", "2026-12-09"), ("04:30:00", "2026-12-09"), ("18:00:00", "2026-12-10")])
def test_an_evening_game_keeps_the_projection_and_is_shown_on_its_own_day(sport, clock, shown):
    row = raw(sport, clock)
    assert ns._record(row, sport)["point_estimate"]["projection"] == 18
    assert ns._past_games(row, sport)[0]["date"] == shown
    # still bound to its own newest game: a projection of any other day is refused, the arena's day too when it is not the UTC day
    for wrong in {"2026-12-11", "2026-12-08", "2026-12-09"}:
        assert "point_estimate" not in ns._record(raw(sport, clock, wrong), sport)


@pytest.mark.parametrize("sport", SPORTS)
def test_the_day_on_the_card_changes_nothing_else_in_the_record(sport, monkeypatch):
    rows = [raw(sport, c) for c in ("00:10:00", "03:00:00", "07:59:00", "08:01:00", "23:30:00")]
    now = [ns._record(r, sport) for r in rows]
    monkeypatch.setattr(ns, "game_day", lambda start, _sport: str(start or "")[:10])      # the UTC day, as before
    assert now == [ns._record(r, sport) for r in rows]


def test_the_split_list_of_an_nba_card_has_the_cards_days_and_rest():
    """The chart comes from the card, the splits and the game log from this list: both name Dec 23, and Dec 21 to Dec 23 is one day
    of rest (an afternoon game after an evening game had lost it)."""
    import workspace_sports as ws
    games = [{"event_id": f"nba:espn:{i}", "start_utc": s, "played": True, "values": {"points": 20 + i}, "opponent": o}
             for i, (s, o) in enumerate([("2026-12-24T01:00:00Z", "BOS"), ("2026-12-21T20:00:00Z", "MIA"), ("2026-12-20T00:30:00Z", "NYK")])]
    got = player_research._boxes(games, "points", "full_game", "nba", {})
    assert [g["date"] for g in got] == ["2026-12-23", "2026-12-21", "2026-12-19"]
    assert [g["date"] for g in got] == [g["date"] for g in ws.series_of({"games": games}, "points", "nba")]
    assert [g["stats"].get("rest_days") for g in got] == [1, 1, None]


def test_the_rest_of_a_team_counts_the_arenas_days():
    seen = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    row = lambda at: {"margins": [4, -2], "n": 2, "last_at": at}
    form = research_games._form([row("2026-12-24T01:00:00Z"), row("2026-12-23T20:00:00Z")], seen, datetime(2026, 12, 25, 20, tzinfo=timezone.utc), "nba")
    assert [f["rest_days"] for f in form] == [1, 1]            # both played on Dec 23; the evening team read 0


def test_a_two_player_form_never_prints_the_utc_day():
    import time
    from tests.test_paired_board_1214 import source
    now = time.time()
    view = wl.build("nba", None, source(now), now)
    cards = [json.loads(wl.line(view, *key)[1]) for key in view["cards"]]
    rows = [r["value"] for doc in cards for r in doc["context"]["rows"] if r["group"] == "Form total"]
    assert rows and all(re.fullmatch(r"-?\d+\.\d\d · \d+ games", v) for v in rows)
    assert "games through" not in (ROOT / "web/upgrade-hub.js").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------- the pages' own code

def run(code, path):
    cut = r"""const fs=require('fs');const src=fs.readFileSync(process.argv[1],'utf8').replace(/\r\n/g,'\n');
const cut=(a,b)=>{const i=src.indexOf(a);if(i<0)throw new Error('no '+a);const j=src.indexOf(b,i);if(j<0)throw new Error('no '+b);return src.slice(i,j+b.length)};
"""
    return json.loads(subprocess.run(["node", "-e", cut + code, str(path)], capture_output=True, check=True, encoding="utf-8").stdout)


@node
def test_the_game_log_never_says_under_beside_the_line_itself():
    out = run(r"""
const code=cut('  const num = ',"\n")+cut('  const plain = ',"\n")+cut('  const one = ',"\n")+cut('  const two = ',"\n")+cut('  const niceDay = ',"\n  };\n")
 +'const esc=String,button=(a,b)=>b,flagKeys=[],flags=()=>"",mapName=String,numberAt=(g,k)=>g[k],categories=()=>[];'
 +cut('  function compareLog(',"\n  }\n")+cut('  function log(c, rows, stat) {',"\n  }\n");
const log=new Function(code+'return log;')();
const c={line:18.5,fields:new Map([['minutes',{key:'minutes',label:'Minutes',numeric:true}]])};
const rows=[18.46,18.54,18.5,18,0].map((value,i)=>({date:'2026-12-0'+(9-i),opponent:'UT',value,minutes:31.26}));
const html=log(c,rows,'Fantasy');
console.log(JSON.stringify([...html.matchAll(/<tr data-v3s-row="\d+">(.*?)<\/tr>/g)].map(m=>[...m[1].matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(x=>x[1].replace(/<[^>]*>/g,'')).slice(2))));
""", ROOT / "web/v3/splits.js")
    assert out == [["18.46", "Under", "31.3"], ["18.54", "Over", "31.3"], ["18.5", "Push", "31.3"], ["18", "Under", "31.3"], ["0", "Under", "31.3"]]


@node
def test_books_and_lines_names_the_side_of_a_chance_without_a_letter():
    """Bovada 4.5 read "Graded at 3.5 · C 67.5%" while the Lines block above said 32.5% for the Over."""
    out = run(r"""
const cell=cut('${C.oneSided(q)?esc(C.oneSided(q))',"pct(nfP(q))}</b>`:''}");
const f=new Function('q','C','notOffered','offFact','sideWord','nfSide','nfText','holdText','nfP','num','pct','esc','return `'+cell+'`');
const go=(scout,off)=>f({scout},{oneSided:()=>null,verdictText:r=>'C Under'},()=>!!off,()=>off,s=>s==='over'?'Over':'Under',q=>q.scout.side,()=>off&&off.text,
 s=>s.hold.short,q=>q.scout.p_side,x=>typeof x==='number',x=>(x*100).toFixed(1)+'%',String).replace(/<[^>]*>/g,'');
console.log(JSON.stringify([go({side:'under',p_side:.675,hold:{short:'Graded at 3.5 · C'}}),go({side:'under',p_side:.571,grade:'C'}),
 go({side:null,p_side:null,hold:{short:'No forecast'}}),go({side:'under',p_side:.7,hold:{short:'x'}},{kind:'model_side_not_offered',text:'only Over offered'})]));
""", ROOT / "web/upgrade-hub.js")
    assert out == ["Graded at 3.5 · C Under 67.5%", "C Under 57.1%", "No forecast", "Model Under · only Over offered 70.0%"]


@node
def test_the_minutes_table_and_the_meetings_print_no_database_date():
    """The table under "Points and minutes, game by game" said "2026-12-22 at BOS" beside charts that say "Dec 22"."""
    out = run(r"""
const y=new Date().getFullYear(),code=cut('  const shortDate = ',"\n")+cut('  const dayYear = ',"\n");
const f=new Function('esc',code+'return dayYear;')(String);
console.log(JSON.stringify([f(y+'-12-22'),f('2019-03-05'),f(null)]));
""", ROOT / "web/upgrade-cards.js")
    assert out == ["Dec 22", "Mar 5, 2019", ""]
    cards, player = ((ROOT / f).read_text(encoding="utf-8") for f in ("web/upgrade-cards.js", "web/v3/player.js"))
    assert "esc(g.d)" not in cards and "esc(sm.from" not in cards and "dayYear(sm.from)" in cards
    assert "esc(g.d ||" not in player and "esc(niceDate(g.d) || '\u2014')" in player
