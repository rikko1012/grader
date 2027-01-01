"""Synthetic FanDuel CSV Edit templates. Practice can never produce an entry."""
import json
import shutil
import subprocess
import time
from urllib.parse import urlsplit

import pytest

from dfs_sources import fanduel
from tests.test_dfs_custom_1231 import member  # noqa: F401
from tests.test_dfs_fd_entries_0101 import HEAD, ROOT, encode


def files(sport, start="2099-03-01T15:00:00Z"):
    # The examples exercise slot constraints only. They are not contest presets.
    header, positions = {
        "cbb": ("G G F UTIL", [("F", "F/UTIL"), ("G", "G/UTIL"), ("F", "F/UTIL"), ("G", "G/UTIL")]),
        "cfb": ("QB RB WR SFLX", [("QB", "QB/SFLEX"), ("RB", "RB/SFLX"), ("TE", "WR/SUPERFLEX"),
                                   ("WR", "WR/SFLX")]),
        "nhl": ("G C W UTIL", [("G", "G"), ("C", "C/UTIL"), ("LW", "W/UTIL"), ("D", "D/UTIL")]),
    }[sport]
    names = ["CONN", "BUT", "CREI", "MARQ"]
    slots = header.split()
    salary = [HEAD]
    entries = [["entry_id", "contest_id", "contest_name", "entry_fee", *slots, "", "Instructions"],
               ["970000001", "789-777", "PrivateCup", "0.00", *([""] * (len(slots)+1)), "Local only"],
               ["970000002", "789-979", "Secret, Cup", "0.05", *([""] * (len(slots)+1)),
                "Player ID + Player Name", *HEAD]]
    for i, (position, eligible) in enumerate(positions):
        game = "CONN@BUT" if i < 2 else "CREI@MARQ"
        row = [f"789-{i+1}", position, "A", f"Player {i+1}", "Example", "12", "3", "5300", game, names[i],
               names[i ^ 1], "", "", "", "", "", eligible]
        salary.append(row)
        entries.append([""] * (len(slots)+5) + [row[0]+":"+row[3], *row])
    raw = encode(salary)
    slate, players = fanduel.import_csv(raw, sport, start=start)
    return {"slate": slate, "players": players, "text": encode(entries)}, raw


def run(body):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    program = """
const assert = require('node:assert/strict');
const CSV = require('./web/v3/dfs-csv.js'), FD = require('./web/v3/dfs-fd-entries.js');
const custom = require('./web/v3/dfs-custom.js');
const docs = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
function args(sport) {
  const doc = docs[sport], first = Date.parse(doc.slate.start);
  return {...doc,now:first-45000.125,starts:new Map(doc.slate.games.map(g=>[g.id,first]))};
}
function reject(data) {
  assert.throws(()=>FD.inspectPractice(data),e=>e instanceof Error&&!/PrivateCup|Secret|970000|789-/i.test(e.message));
}
function change(sport, fn) {
  const data = args(sport), rows = CSV.parse(data.text);
  fn(rows);
  return {...data,text:CSV.stringify(rows)};
}
"""
    docs = {sport: files(sport)[0] for sport in ("cbb", "cfb", "nhl")}
    result = subprocess.run([node, "-e", program + body], cwd=ROOT, input=json.dumps(docs),
                            encoding="utf-8", capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_prefill_proves_only_slots_and_preserves_exact_roles():
    run("""
for(const [sport,slots] of Object.entries({cbb:'G G F G/F',cfb:'QB RB WR QB/RB/WR',nhl:'G C W C/W/D'})){
  const a=args(sport), proof=FD.inspectPractice(a);
  assert.deepEqual(proof,{slots,contests:['789-777','789-979']});
  const form=custom.form(a.slate,proof);
  assert(form.includes('readonly value="'+slots+'"'));
  assert(!form.includes('PrivateCup')&&!form.includes('970000001'));
  assert(!form.includes('value="21200"'));
  const terms={slots,cap:21200,minTeams:3,maxTeam:4};
  for(const key of Object.keys(terms))assert.throws(()=>custom.forSlate(a.slate,{...terms,[key]:''},proof));
  assert.throws(()=>custom.forSlate(a.slate,{...terms,slots:'G F F G'},proof));
  const rules=custom.forSlate(a.slate,terms,proof);
  assert.equal(rules.custom,true);
  assert.equal(rules.slots.length,4);
  if(sport==='nhl') {
    assert.deepEqual(rules.slots[0].positions,['G']);
    assert.deepEqual(rules.slots[2].positions,['W','LW','RW']);
    assert.deepEqual(rules.slots[3].positions,['C','W','D','LW','RW']);
  }
  assert.throws(()=>FD.inspect({...a,rules}));
  assert.throws(()=>FD.fill({...a,rules,assignments:[]}));
  assert.equal(custom.form(a.slate,{slots:'G F <script>'}),'');
  assert.throws(()=>FD.inspect({...a,practice:true}));
}
const narrow=change('cbb',r=>{r[4][26]='G';r[6][26]='G';});
assert.equal(FD.inspectPractice(narrow).slots,'G G F F');
const direct=change('cbb',r=>{r[0][7]='F';for(const x of r.slice(3))x[26]=x[11];});
assert.equal(FD.inspectPractice(direct).slots,'G G F F');
""")


def test_rejects_broadened_flex_cross_slate_malformed_and_expired():
    run("""
const a=args('cbb'),first=Date.parse(a.slate.start);
for(const bad of [
  {...a,now:first}, {...a,now:NaN}, {...a,starts:new Map()},
  {...a,players:a.players.slice(1)}, {...a,players:[...a.players,a.players[0]]},
  {...a,starts:new Map([['CONN@BUT',first],['CREI@MARQ',first+86400000]])},
  {...a,text:a.text.replace('PrivateCup','=SUM(B2)')},
  {...a,text:a.text.replace('PrivateCup','<script>')},
  ...[{sport:'nba'},{sport:'nfl'},{sport:'__proto__'},{site:'draftkings'},
      {format:'showdown'},{period:'first_half'},{id:'199'}].map(x=>({...a,slate:{...a.slate,...x}}))
]) reject(bad);
for(const fn of [
  r=>r[0][4]='TE', r=>r[0][7]='MVP', r=>r[0][7]='G', r=>r[0][7]='FLEX',
  r=>r[1][1]='222-777', r=>r[1][0]=r[2][0],r=>r[2][1]=r[1][1],
  r=>r[1][4]='999-1', r=>r.pop(), r=>r[3][17]='5999', r=>r[3][18]='CONN@MARQ',
  r=>r[3][11]='G',r=>r[3][26]='F',r=>r[3][26]='',r=>r[3][26]='F/G/UTIL',
  r=>r[3][26]='F/SUPERFLEX',r=>r[3][21]='OUT',r=>r[3][26]='F/Unknown'
])reject(change('cbb',fn));
reject(change('nhl',r=>r[3][26]='G/UTIL'));
reject(change('cfb',r=>r[0][6]='TE'));
reject(change('cfb',r=>r[5][26]='WR'));
""")


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_signed_in_practice_slots_confirmation_privacy_and_reset(member, monkeypatch, engine, width):  # noqa: F811
    import workspace_api
    import workspace_newsports
    from tests.test_board_first_1222 import board_of, line, stamp
    from tests.test_upgrade_browser import context, sync_api

    for k in ("SCOUT_UI_V3", "SCOUT_TOOLS_NEW", "SCOUT_NEWSPORT_MEMBER_CBB"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setattr(workspace_newsports, "inventory", lambda *a, **k: ({"cbb"}, False))
    now = int(time.time()) // 60 * 60
    doc, salaries = files("cbb", stamp(now + 7200))
    lines = []
    for i, player in enumerate(doc["players"]):
        for stat, mean in [("points", 17 + i), ("rebounds", 6), ("assists", 4),
                           ("steals", 1), ("blocks", 1), ("turnovers", 2)]:
            lines.append(line(i+1, now, sport="cbb", game=f"cbb:espn:{720+i//2}",
                              event__id_kind="canonical", event__label=player["game"].replace("@", " @ "),
                              player__team=player["team"], player__opponent=player["opponent"],
                              player__role=player["positions"][0], player__id=f"cbb:espn:{901+i}",
                              stat=stat, period="full_game", ln=mean-.5, scout__projection=mean,
                              offer__offer_id=f"{i}-{stat}", offer__revision="1"))
    board = board_of(lines, sport="cbb", board_at=stamp(now))
    original = workspace_api.GET["board"]

    def answer(h, srv, q, *rest):
        if q.get("sport") == "cbb":
            return h.send(200, board, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(route):
        if not route.request.url.startswith(member.url + "/"):
            return route.abort()
        if urlsplit(route.request.url).path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "cbb", "games": []})
        return route.continue_()

    def upload(text):
        return {"name": "test.csv", "mimeType": "text/csv", "buffer": text.encode()}

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch(timeout=75000)
        except sync_api.TimeoutError:
            raise
        except sync_api.Error as exc:
            pytest.skip(f"{engine} missing: {exc}")
        ctx = context(browser, member, {"width": width, "height": 844})
        try:
            ctx.route("**/*", local)
            ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            p = ctx.new_page()
            p.set_default_timeout(12000)
            get = p.locator
            errors, sent = [], []
            p.on("pageerror", lambda err: errors.append(str(err)))
            p.on("request", lambda r: sent.append((r.url, r.post_data or "")))
            p.goto(member.url + "/#/tools?v3=dfs&lg=cbb", wait_until="domcontentloaded", timeout=25000)
            get("[data-desk=site][data-key=fanduel]").click()
            get(".pgd-dfs-head [data-desk=import]").click()
            lock = p.evaluate("""ms=>{const d=new Date(ms);
                return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""", (now + 7200) * 1000)
            get("[data-field=fdTime]").fill(lock)
            get("[data-field=fdTime]").dispatch_event("change")
            get("[data-field=file]").set_input_files(upload(salaries))
            get("details[data-slate] summary").click()
            file = get("[data-field=practice-file]")
            contest = get("[data-field=practice-contest]")
            form = get("form.pgd-custom")
            cap, slots = form.locator("[name=cap]"), form.locator("[name=slots]")
            file.set_input_files(upload(doc["text"].replace("789-777", "289-777")))
            get("details[data-slate] [role=alert]").wait_for()
            assert not contest.count() and slots.input_value() == ""
            cap.fill("51234")
            slots.fill("G F F F")
            file.set_input_files(upload(doc["text"]))
            contest.wait_for()
            assert not form.count() and not get("[data-desk=solve]").count()
            contest.select_option("789-777")
            assert slots.input_value() == "G G F G/F" and not slots.is_editable()
            assert cap.input_value() == ""
            cap.fill("21200")
            assert not form.evaluate("f=>f.checkValidity()")
            form.locator("[name=minTeams]").fill("4")
            form.locator("[name=maxTeam]").fill("1")
            assert form.evaluate("f=>f.checkValidity()")
            contest.select_option("789-979")
            assert cap.input_value() == "" and form.locator("[name=maxTeam]").input_value() == ""
            assert not form.evaluate("f=>f.checkValidity()")
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            assert "PrivateCup" not in get("body").inner_text()
            cap.fill("21200")
            form.locator("[name=minTeams]").fill("4")
            form.locator("[name=maxTeam]").fill("1")
            form.locator("button").click()
            get("[data-desk=solve]:visible").first.click()
            get("[data-desk=slot]").first.wait_for()
            assert not get("[data-desk=handoff-open]").count() and not contest.count()
            if get(".pgd-sheet-top [data-desk=hide]").is_visible():
                get(".pgd-sheet-top [data-desk=hide]").click()
            get("[data-desk=practice-clear]").click()
            assert slots.input_value() == cap.input_value() == "" and not contest.count()
            assert not get("[data-desk=solve]").count()
            get("details[data-slate] summary").click()
            file.set_input_files(upload(doc["text"]))
            contest.select_option("789-777")
            get("[data-desk=practice-manual]").click()
            assert slots.input_value() == "" and slots.is_editable()
            # An old async read must never repopulate a different slate.
            p.evaluate("""() => {
              const original=PGDfsCSV.read;
              window.PGDfsCSV={...PGDfsCSV,read:f=>new Promise(ok=>{window.doneRead=()=>original(f).then(ok)})};
            }""")
            file.set_input_files(upload(doc["text"]))
            get("[data-desk=forget]").click()
            p.evaluate("()=>doneRead()")
            assert not get("details[data-slate]").count() and not contest.count()
            assert not any("PrivateCup" in v or "970000001" in v for req in sent for v in req)
            assert p.evaluate("""() => !/PrivateCup|970000001|789-777/.test(
                JSON.stringify([localStorage,sessionStorage,location.href]))""")
            assert not errors
        finally:
            ctx.close()
            browser.close()
