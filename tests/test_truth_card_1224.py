"""Owner order Dec 25, 2026, faults 2, 4, 5 and 6: what one card says about dates, lines and numbers never disagrees with itself.
Every number is a TEST FIXTURE, except the dates and prices named as seen on Dec 24."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import card_books as cb
import workspace_newsports as wn
import workspace_sports as ws
from game_day import game_day

ROOT = Path(__file__).resolve().parents[1]
node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run(code, *args):
    return json.loads(subprocess.run(["node", "-e", code, *map(str, args)], capture_output=True, check=True, encoding="utf-8").stdout)


# ------------------------------------------------------------------------------------------------------------- 5: the arena's day

@pytest.mark.parametrize("start,sport,day", [
    ("2026-12-24T01:00:00Z", "nba", "2026-12-23"),              # 8 PM Eastern, Dec 23
    ("2026-12-24T03:30:00Z", "nba", "2026-12-23"),              # 7:30 PM in Los Angeles
    ("2026-07-02T02:10:00+00:00", "wnba", "2026-07-01"),        # summer time
    ("2026-12-25T17:00:00Z", "nba", "2026-12-25"),              # noon Eastern
    ("2026-11-24T01:15:00Z", "nfl", "2026-11-23"),
    ("2026-10-11T13:30:00Z", "nfl", "2026-10-11"),              # London, 2:30 PM there
    ("2026-09-13T04:00:00Z", "cfb", "2026-09-12"),              # Hawaii, 6 PM there: midnight Eastern
    ("2026-12-24T01:00:00Z", "cs2", "2026-12-24"), ("2026-12-24T01:00:00Z", "lol", "2026-12-24"),    # the source's own day stays
    ("2026-12-24", "nba", "2026-12-24"), (None, "nba", ""), ("", "nfl", "")])
def test_a_game_is_dated_by_the_arenas_day(start, sport, day):
    assert game_day(start, sport) == day


def test_the_card_the_split_panels_and_the_research_agree_on_the_day():
    import research_sports
    games = [{"start_utc": "2026-12-24T01:00:00Z", "played": True, "opponent": "BOS", "opp_id": 2, "values": {"assists": 4}, "parts": {}},
             {"start_utc": "2026-12-22T00:30:00Z", "played": True, "opponent": "MIA", "opp_id": 3, "values": {"assists": 3}, "parts": {}}]
    want = ["2026-12-23", "2026-12-21"]
    assert [s["date"] for s in ws.series_of({"games": games}, "assists", "nba")] == want
    assert [r["date"] for r in research_sports.rows_of({"games": games})] == want
    assert ws.card_h2h({"games": games}, "assists", "BOS", 2, 3.5, "nba")["series"][0]["date"] == want[0]
    x = {"st": "assists", "scope": "full_game", "fid": None}
    assert [g["d"] for g in ws.sports_card(x, {"games": games}, {}, "nba")["games"]] == want


def test_the_newer_sports_logs_use_the_same_day():
    row = {"offer": {"scope": "full_game", "stat": "points"}, "quote": {"evaluated_at": "2026-12-24T12:00:00Z"},
           "research_log": {"scope": "full_game", "stat": "points", "player_id": "nhl:p:1", "event_id": "nhl:e:9",
                            "games": [["nhl:e:1", "2026-12-24T00:00:00Z", "BOS", 1]]}}
    got = wn._past_games(row, "nhl")
    assert got and got[0]["date"] == "2026-12-23"


CUT = r"""
const fs=require('fs');const src=fs.readFileSync(process.argv[1],'utf8').replace(/\r\n/g,'\n');
const cut=(a,b)=>{const i=src.indexOf(a);if(i<0)throw new Error('no '+a);return src.slice(i,src.indexOf(b,i)+b.length)};
"""


@node
def test_a_chart_over_two_years_says_which_year():
    out = run(CUT + r"""
const code=cut('  var shortDate = ',"\n")+cut('  var ymd = ',"\n")+'var esc=String;'+cut("    var nowY = ","\n    };\n");
const day=new Function('list',code+'const t=list.map(axisDay).reverse();return [t,years];');
const g=d=>({date:d});
console.log(JSON.stringify([day([g('2026-12-20'),g('2026-11-01'),g('2025-11-23')]),day([g('2026-12-20'),g('2026-11-01')])]));
""", ROOT / "web/v3/player.js")
    assert out == [[["Nov 23<u>2025</u>", "Nov 1", "Dec 20"], True], [["Nov 1", "Dec 20"], False]]


# -------------------------------------------------------------------------------------------------- 2: one newest map per card

@node
def test_an_old_list_beside_a_newer_map_never_says_no_newer_result():
    """relaxxie, Dec 24, 2026: headshots through Oct 29, last map Dec 23 (the counts of those maps were not in the store yet)."""
    out = run(CUT + r"""
const code=cut('  var shortDate = ',"\n")+cut('  var ymd = ',"\n")+cut('  var isHsProp = ',"\n")+cut('  function afterThrough(',"\n  }\n");
const f=new Function('series',code+'return afterThrough;')(d=>d.s);
const s=[{date:'2026-10-29',value:9}],r=(stat,label)=>({market:{stat,stat_label:label}});
const hs=r('hs','Headshots'),k=r('kills','Kills');
const v=(newest,newestHs,rest)=>({s,cs2_card:Object.assign({hltv_v3:newestHs===undefined?{newest}:{newest,newestHs}},rest)});
console.log(JSON.stringify([f(hs,v('2026-12-23','2026-12-20')),f(hs,v('2026-12-23',null)),
 f(hs,v('2026-12-23','2026-12-23')),f(hs,v('2026-12-23')),f(hs,{s,cs2_card:{hltv:{newest_map:'2026-12-23'}}}),
 f(hs,v('2026-12-22','2026-12-20',{hltv:{newest_map:'2026-12-23'}})),
 f(k,v('2026-12-23','2026-12-20')),f(k,v('2026-10-29')),f(k,{s})]));
""", ROOT / "web/v3/player.js")
    # the count of that map is missing (older count, or none at all) | it is on file (a single-map match), an older answer without
    # the key, a day only the other source knows (twice): the list simply does not hold it | kills
    assert out == ["Last map played Dec 23, 2026: no headshot count on file."] * 2 + [
        "Last map played Dec 23, 2026: not in this list."] * 5 + ["No newer result on file."] * 2


def test_the_card_carries_the_day_the_headshot_counts_reach():
    js = (ROOT / "web/v3/player.js").read_text(encoding="utf-8")
    assert "if ('newest_hs_map' in d) out.newestHs = d.newest_hs_map;" in js


def test_every_place_that_said_it_asks_that_one_function():
    js = (ROOT / "web/v3/player.js").read_text(encoding="utf-8")
    assert js.count("No newer result on file") == 2                  # the comment and the function
    assert "thru ? afterThrough(r, doc) : ''" in js and "afterThrough(r, doc, study ? study.rows : null)" in js


# ------------------------------------------------------------------------------------------------------------- 6: the numbers

def rec(p, **kw):
    return {"event": {"id": "e1", "start_utc": "2099-01-01T00:00:00Z", "lock_utc": "2099-01-01T00:00:00Z"}, "player": {"key": "p1", "name": "P"},
            "market": {"stat": "receptions", "period": "full_game", "line_type": "standard"},
            "offer": {"platform": "underdog", "platform_label": "Underdog", "offer_id": "o1", "line": 5.5, "seen_at": "2026-12-24T09:50:00Z",
                      "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
            "scout": {"side": "under", "p_over": round(1 - p, 6), "p_under": p, "p_side": p, "grade": "A"}, **kw}


@pytest.mark.parametrize("p", [.634512, .510507, .531518, .468482])
def test_the_head_and_the_row_round_the_same_chance_once(p):
    x = cb.line_of(rec(p), "multiplier", open_id="nfl|underdog|o1")
    assert f"{x['p_under'] * 100:.1f}" == f"{p * 100:.1f}"           # 63.5% in the head, never 63.4% in the row below


@node
def test_averages_and_percentages_have_one_decimal_and_ratios_two():
    out = run(CUT + r"""
const code=cut('  const num = ',"\n")+cut('  const plain = ',"\n")+cut('  const one = ',"\n")+cut('  const two = ',"\n")+cut('  const niceDay = ',"\n  };\n");
const [one,two,day]=new Function(code+'return [one,two,niceDay];')();
const y=new Date().getFullYear();
console.log(JSON.stringify([one(0),one(16.17),one(11.81),one(33),two(.7),two(1),one(null),day(y+'-12-24'),day('2019-11-03'),day('')]));
""", ROOT / "web/v3/splits.js")
    assert out == ["0.0", "16.2", "11.8", "33.0", "0.70", "1.00", "\u2014", "Dec 24", "Nov 3, 2019", ""]
    js = (ROOT / "web/v3/splits.js").read_text(encoding="utf-8")
    assert "one(z.pct) + '%</text>" in js and "numbers.push([label, one(avg(recorded)), avg(recorded)" in js


@node
def test_a_day_is_never_printed_as_a_database_date():
    out = run(CUT + r"""
const code=cut('  var shortDate = ',"\n")+cut('  var ymd = ',"\n")+cut('  var niceDate = ',"\n");
const f=new Function(code+'return niceDate;')(),y=new Date().getFullYear();
console.log(JSON.stringify([f(y+'-12-24'),f('2020-02-10'),f('2020-02-10T03:00:00Z'),f(''),f(null)]));
""", ROOT / "web/v3/player.js")
    assert out == ["Dec 24", "Feb 10, 2020", "Feb 10, 2020", "", ""]
    js = (ROOT / "web/v3/player.js").read_text(encoding="utf-8")
    assert "since ' + s.matching.since" not in js and "'Latest result', s.latest" not in js
    hub = (ROOT / "web/upgrade-hub.js").read_text(encoding="utf-8")
    assert "<td>${esc(g.date)}</td>" not in hub and hub.count("<td>${esc(dayTxt(g.date))}</td>") == 3


# ------------------------------------------------------------------------------------------------- 4: the tab and the block, one answer

LINES = r"""
const B=require(process.argv[1]);const now=Date.parse('2026-12-24T09:53:00Z');
const L=(book,label,line,x)=>Object.assign({book,book_label:label,kind:'dfs',line,line_type:'standard',price_kind:'multiplier',over:{offered:true,price:1},
 under:{offered:true,price:1},seen_at:'2026-12-24T09:50:00Z',main:true,id:'nba|'+book+'|1'},x);
const odds=d=>d>=2?'+'+Math.round((d-1)*100):'\u2212'+Math.round(100/(d-1)),ctx={side:'under',now,odds,id:'nba|underdog|1',here:{line:5.5}};
const same=[L('prizepicks','PrizePicks',5.5,{over:{offered:true,price:null},under:{offered:true,price:null}}),L('underdog','Underdog',5.5),L('hotstreak','HotStreak',5.5)];
const S={kind:'same',line:5.5,book:'prizepicks',label:'PrizePicks',books:['prizepicks','underdog','hotstreak']};
const d1={lines:same,other:[],over:{order:[0,1,2],say:S},under:{order:[0,1,2],say:S}};
const two=[L('underdog','Underdog',5.5),L('hotstreak','HotStreak',6.5),L('fanduel','FanDuel',5.5,{price_kind:'decimal',over:{offered:true,price:1.95},under:{offered:true,price:1.85}}),
 L('draftkings','DraftKings',5.5,{price_kind:'decimal',over:{offered:true,price:1.9},under:{offered:true,price:1.85}})];
const d2={lines:two,other:[],over:{order:[2,3,0,1],say:{kind:'better',line:5.5,book:'fanduel',label:'FanDuel',books:['fanduel','draftkings','underdog'],price:{book:'fanduel',label:'FanDuel',price:1.95,price_kind:'decimal'}}},
 under:{order:[1,0,2,3],say:{kind:'better',line:6.5,book:'hotstreak',label:'HotStreak',books:['hotstreak']}}};
console.log(JSON.stringify([B.tabHtml(d1,ctx),B.tabHtml(d2,ctx),B.html(d1,Object.assign({logo:()=>''},ctx)),B.tabBest(d1,'over',odds),B.tabBest(d2,'over',odds),B.tabBest(d2,'under',odds)]));
"""


@node
def test_the_lines_tab_lists_what_the_block_lists_and_best_is_really_better():
    same, two, block, b1, b2, b3 = run(LINES, ROOT / "web/v3/book-lines.js")
    assert same.count("<tr") == 3 and same.count("PrizePicks") == 1 and "HotStreak" in same and same.count("checked 3 min ago") == 6
    assert block.count("3 min ago") == 3 and "Best" not in same      # one number everywhere at no better price: nothing is best
    cells = {r.split('scope="row">')[1].split("<")[0]: r for r in two.split("<tr")[1:]}
    assert two.count("Best") == 2 and "Best" in cells["FanDuel"].split("<td")[2] and "Best" in cells["HotStreak"].split("<td")[3]
    assert b1["who"] == "Same at every book" and b1["price"] == "" and b2["who"] == "FanDuel" and b2["price"] == "\u2212105"
    assert b3["line"] == 6.5 and b3["who"] == "HotStreak"


@node
def test_without_that_answer_the_hubs_own_table_marks_no_best_on_equal_lines():
    out = run(CUT + r"""
const f=new Function(cut('  function bestOf(rows, sd) {',"\n  }\n")+'return bestOf;')();
const o={offered:true},R=(line,x)=>Object.assign({line,over:o,under:o},x);
const a=R(5.5),b=R(5.5),c=R(6.5),p=R(5.5,{over:{offered:true,dec:1.95}}),q=R(5.5,{over:{offered:true,dec:1.9}});
console.log(JSON.stringify([f([a,b],'over'),f([a,b],'under'),f([a],'over'),f([a,c],'over')===a,f([a,c],'under')===c,f([q,p],'over')===p]));
""", ROOT / "web/upgrade-cards.js")
    assert out == [None, None, None, True, True, True]
