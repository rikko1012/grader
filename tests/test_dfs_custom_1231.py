"""Practice never overrides official slate rules or infers missing CSV terms."""
import json
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlsplit

import pytest

from dfs_sources import fanduel

ROOT = Path(__file__).resolve().parents[1]


def run_js(test, payload=None):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    prelude = """
const assert = require('node:assert/strict');
const {forSlate,form} = require('./web/v3/dfs-custom.js');
const official = require('./web/v3/dfs-rules.js');
const {solveDfsLineup: solve} = require('./web/v3/dfs-solver.js');
const games = [{away:'A',home:'B',id:'A@B'}, {away:'C',home:'D',id:'C@D'}];
const slate = {site:'fanduel',sport:'cbb',format:'classic',games};
const valid = {cap:20200,slots:'G G F/C C'};
"""
    result = subprocess.run([node, "-e", prelude + test], cwd=ROOT, input=json.dumps(payload),
                            capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_only_unsupported_full_game_multi_game_fanduel_imports():
    run_js("""
for (const override of [
  {site:'draftkings'}, {site:'other'}, {sport:'nba'}, {sport:'nfl'}, {sport:'tennis'},
  {sport:'constructor'}, {sport:'__proto__'}, {sport:['cbb']}, {format:'showdown'},
  {format:'single-stat'}, {period:'first_half'}, {games:[]}, {games:[games[0]]},
  {games:[games[0],games[0]]}, {games:[null,games[1]]}, {games:[games[0],{id:'B@D',away:'B',home:'D'}]},
  {games:[games[0],{id:'C@D',away:'C',home:'X'}]}, {games:null}
]) {
  const s={...slate,...override};
  assert.equal(form(s),'');
  assert.throws(()=>forSlate(s,valid), /multi-game/);
}
assert.equal(form(null),'');
assert.throws(()=>forSlate(null,valid));
for (const sport of ['cfb','cbb','nhl']) {
  const s={...slate,sport,period:'full_game'};
  assert.equal(official.forSlate(s),null);
  const html=form(s);
  assert.match(html,/^<form class="pgd-custom"/);
  assert.match(html,/practice/i);
  assert.doesNotMatch(html,/value=|placeholder=|data-field|data-desk|onsubmit/);
  assert.equal(form({...s,name:'<img src=x onerror=alert(1)>'}),html);
}
assert.equal(official.forSlate({...slate,sport:'nba'}).cap,60000);
assert.equal(official.forSlate({...slate,site:'draftkings'}).cap,50000);
""")


def test_member_cap_slots_and_stricter_team_limits():
    run_js("""
for (const cap of [undefined,null,0,99,100,120001,'60.1','6e4','1,2,3','0xCAFE',true,[43000]])
  assert.throws(()=>forSlate(slate,{...valid,cap}));
for (const slots of [null,'',' ',[], 'G F','G F,','G, ,F C','G G F//C','G G F/F','G G FLEX',
  'G G C*2','G G MVP', 'G G WR','G F /C','G G __proto__','G G <svg>','G '.repeat(11)])
  assert.throws(()=>forSlate(slate,{...valid,slots}));
for (const x of [null,{}, {cap:22000}, {slots:'G G F'}]) assert.throws(()=>forSlate(slate,x));
for (const key of ['minTeams','maxTeam']) {
  for (const val of ['-1',0,5,1.5,'1e1',false,['4']])
    assert.throws(()=>forSlate(slate,{...valid,[key]:val}));
}
assert.throws(()=>forSlate(slate,{...valid,minTeams:2}));
assert.throws(()=>forSlate(slate,{...valid,slots:'G F G F C',maxTeam:1}),/Too few teams/);
assert.throws(()=>forSlate({...slate,cap:16000},valid));
const d=forSlate(slate,{cap:'$20,200',slots:'g,  G, F/C c ',minTeams:'',maxTeam:''});
assert.deepEqual(d,{custom:true,cap:20200,minTeams:3,maxTeam:4,slots:[
  {name:'G',positions:['G']},{name:'G',positions:['G']},
  {name:'F/C',positions:['F','C']},{name:'C',positions:['C']}
]});
d.slots[0].positions.push('C');
assert.deepEqual(d.slots[1].positions,['G']);
assert.deepEqual(forSlate(slate,valid).slots[0].positions,['G']);
const duplicate=new URLSearchParams('cap=20000&cap=20001&slots=G+G+F');
assert.throws(()=>forSlate(slate,duplicate),/one value/);
const cfb={...slate,sport:'cfb'},nhl={...slate,sport:'nhl'};
assert.throws(()=>forSlate(cfb,{...valid,slots:'QB RB TE'}),/TE/);
assert.throws(()=>forSlate(cfb,{...valid,slots:'QB RB SUPERFLEX'}));
assert.throws(()=>forSlate(nhl,{...valid,slots:'C W G/D'}),/goalies/);
assert.deepEqual(forSlate(nhl,{...valid,slots:'C W LW RW G'}).slots.map(s=>s.positions),
  [['C'],['W','LW','RW'],['LW'],['RW'],['G']]);
""")


def test_normalized_salary_csv_feeds_same_solver(monkeypatch):
    monkeypatch.setattr(fanduel, "_now", lambda: "2027-01-01T00:00:00Z")
    # These are intentionally tiny, member-defined practice cases.
    cases = []
    for sport, positions, slots in [
        ("nhl", ["C", "LW", "D", "G"], "C W D G"),
        ("cfb", ["QB", "RB", "TE", "RB"], "QB RB WR QB/RB/WR"),
        ("cbb", ["G", "G/F", "F", "C"], "G G/F F C"),
    ]:
        rows = ["Id,Position,Nickname,Salary,Game,Team,Opponent,Roster Position"]
        for i, pos in enumerate(positions):
            team = "ABCD"[i]
            opp = "BADC"[i]
            game = "A@B" if i < 2 else "C@D"
            eligibility = {"LW": "W", "TE": "WR"}.get(pos, pos)
            rows.append(f"101-{i+1},{pos},Player {i},5000,{game},{team},{opp},{eligibility}")
        slate, pool = fanduel.import_csv("\n".join(rows), sport, start="2027-01-01T16:00:00Z")
        cases.append([slate, pool, slots])
    run_js("""
for (const [s,pool,slots] of JSON.parse(require('node:fs').readFileSync(0,'utf8'))) {
  const rule=forSlate(s,{cap:20000,slots,minTeams:4,maxTeam:1});
  const players=pool.map((p,i)=>({...p,points:20+i}));
  const result=solve({...rule,players});
  assert(result.ok && result.optimal);
  assert.equal(new Set(result.ids).size,4);
  assert.equal(result.salary,20000);
  assert.equal(result.points,86);
  assert(!solve({...rule,cap:19999,players}).ok);
  assert(!solve({...rule,players,lock:[players[0].id],exclude:[players[0].id]}).ok);
  assert(!solve({...rule,players:[...players,players[0]]}).ok);
  assert(!solve({...rule,players:[...players.slice(0,3),{...players[3],out:true}]}).ok);
  const fewer=[...players.slice(0,3),{...players[3],team:'C'}];
  assert(solve({...forSlate(s,{cap:20000,slots}),players:fewer}).ok);
  assert(!solve({...rule,players:fewer}).ok);
}
""", cases)


def test_native_form_accessibility_and_formdata():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"Chromium missing: {exc}")
        try:
            page = browser.new_page(viewport={"width": 320, "height": 650})
            for name in ("dfs-rules.js", "dfs-custom.js"):
                page.add_script_tag(path=str(ROOT / "web/v3" / name))
            page.evaluate("""() => {
              const games=[{away:'A',home:'B',id:'A@B'},{away:'C',home:'D',id:'C@D'}];
              window.slate={site:'fanduel',sport:'cfb',format:'classic',games};
              document.body.innerHTML=PGDfsCustom.form(slate);
            }""")
            form = page.get_by_role("form", name="Custom practice roster")
            assert not form.evaluate("f=>f.checkValidity()")
            assert form.locator("input").count() == 4
            assert form.locator("input").evaluate_all("nodes=>nodes.every(n=>n.labels.length===1&&!n.value)")
            assert form.get_by_role("button", name="Apply practice rules").count() == 1
            form.get_by_label("Salary cap ($)").fill("23700")
            form.get_by_label("Roster slots in order").fill("QB RB WR RB/WR")
            assert form.evaluate("f=>f.checkValidity()")
            form.get_by_label("Minimum teams").fill("4")
            form.get_by_label("Max per team").fill("1")
            rule = form.evaluate("f=>PGDfsCustom.forSlate(slate,new FormData(f))")
            assert rule["custom"] and rule["minTeams"] == 4 and rule["maxTeam"] == 1
            assert rule["cap"] == 23700 and rule["slots"][-1]["positions"] == ["RB", "WR"]
        finally:
            browser.close()


@pytest.fixture
def member(monkeypatch, tmp_path):
    # Keep the pure parser and solver tests runnable without browser dependencies.
    from tests.test_upgrade_browser import env
    import workspace_desk
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    yield from env.__wrapped__(monkeypatch, tmp_path)


@pytest.mark.parametrize("engine,width", [("webkit", 320), ("chromium", 1440)])
def test_signed_in_cbb_practice_apply_solve_and_clear(member, monkeypatch, engine, width):
    import workspace_api
    import workspace_newsports
    from tests.test_board_first_1222 import board_of, line, stamp
    from tests.test_upgrade_browser import context, sync_api

    for key, value in {"SCOUT_UI_V3": "1", "SCOUT_TOOLS_NEW": "1", "SCOUT_BOARD_FIRST": "0",
                       "SCOUT_NEWSPORT_MEMBER_CBB": "1"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(workspace_newsports, "inventory", lambda *a, **k: ({"cbb"}, False))
    now = int(time.time()) // 60 * 60
    records = []
    rows = ["Id,Position,Nickname,Salary,Game,Team,Opponent,Roster Position"]
    for i, team in enumerate(["CONN", "BUT", "CREI", "MARQ"]):
        role = "G" if i % 2 else "F"
        away, home = ("CONN", "BUT") if i < 2 else ("CREI", "MARQ")
        opp = away if home == team else home
        rows.append(f"789-{i+1},{role},Player {i+1},5300,{away}@{home},{team},{opp},{role}")
        for stat, mean in [("points", 17 + i), ("rebounds", 6), ("assists", 4),
                           ("steals", 1), ("blocks", 1), ("turnovers", 2)]:
            records.append(line(i + 1, now, sport="cbb", game=f"cbb:espn:{720+i//2}",
                                event__id_kind="canonical", event__label=f"{away} @ {home}",
                                player__team=team, player__opponent=opp, player__role=role,
                                player__id=f"cbb:espn:{901+i}", stat=stat, period="full_game",
                                ln=mean-.5, scout__projection=mean, offer__offer_id=f"{i}-{stat}",
                                offer__revision="1"))
    data = board_of(records, sport="cbb", board_at=stamp(now))
    original = workspace_api.GET["board"]

    def answer(h, srv, q, *rest):
        if q.get("sport") == "cbb":
            return h.send(200, data, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(route):
        if not route.request.url.startswith(member.url + "/"):
            return route.abort()
        if urlsplit(route.request.url).path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "cbb", "games": []})
        return route.continue_()

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch()
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        ctx = context(browser, member, {"width": width, "height": 844})
        try:
            ctx.route("**/*", local)
            ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            page = ctx.new_page()
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(member.url + "/#/tools?v3=dfs&lg=cbb")
            get = page.locator
            get("[data-desk=site][data-key=fanduel]").click()
            get(".pgd-dfs-head [data-desk=import]").click()
            lock = page.evaluate("""ms=>{const d=new Date(ms);
                return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""",
                                 (now + 7200) * 1000)
            get("[data-field=fdTime]").fill(lock)
            get("[data-field=fdTime]").dispatch_event("change")
            with page.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as res:
                get("[data-field=file]").set_input_files(
                    {"name": "practice.csv", "mimeType": "text/csv", "buffer": "\n".join(rows).encode()})
            assert res.value.status == 200
            get("details[data-slate] summary").click()
            assert "4" in get(".pgd-dfs-overview .pgd-mini").first.inner_text()
            form = get("form.pgd-custom")
            # A general form layout can force the help into a 70 px column
            # without triggering horizontal overflow. Check the real geometry.
            dimensions = form.evaluate("""f=>{
              const inner=f.getBoundingClientRect().width-
                parseFloat(getComputedStyle(f).paddingLeft)-parseFloat(getComputedStyle(f).paddingRight);
              const widths=[...f.querySelectorAll(':scope > .pgd-note,.pgd-custom-fields,button')]
                .map(n=>n.getBoundingClientRect().width);
              const heights=[...f.querySelectorAll('input,button')].map(n=>n.getBoundingClientRect().height);
              return {inner,widths,heights};
            }""")
            assert len(dimensions["widths"]) == 5
            assert min(dimensions["widths"]) >= dimensions["inner"] - 4, dimensions
            assert min(dimensions["heights"]) >= 44, dimensions
            cap, slots = form.locator("[name=cap]"), form.locator("[name=slots]")
            assert not get("[data-desk=solve]").count()
            cap.fill("21200")
            slots.fill("G G F MVP")
            form.locator("[name=maxTeam]").fill("1")
            form.locator("button").click()
            assert "slot 4" in get(".pgd-warn").first.inner_text()
            assert cap.input_value() == "21200" and slots.input_value() == "G G F MVP"
            assert not get("[data-desk=solve]").count()
            slots.fill("G G F F")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            form.locator("button").click()
            get("[data-desk=practice-clear]").wait_for()
            get("[data-desk=solve]:visible").first.click()
            rows_out = get("[data-desk=slot]")
            get("[data-desk=slot], .pgd-warn").first.wait_for()
            assert not get(".pgd-warn").count(), get(".pgd-warn").all_text_contents()
            assert set(rows_out.evaluate_all("xs=>xs.map(x=>x.dataset.key)")) == {f"789-{i}" for i in range(1, 5)}
            assert "Custom practice" in get(".pgd-focus").inner_text()
            assert get("[data-desk=copy]").is_visible()
            if get(".pgd-sheet-top [data-desk=hide]").is_visible():
                get(".pgd-sheet-top [data-desk=hide]").click()
            get("[data-desk=practice-clear]").click()
            assert not get("[data-desk=slot],[data-desk=solve],[data-desk=copy]").count()
            assert cap.input_value() == slots.input_value() == ""
            assert not errors
        finally:
            ctx.close()
            browser.close()
