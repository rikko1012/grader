"""Real, signed-in local research exports. No lineup submission or provider access."""
import csv
from datetime import datetime
import io
import time
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest

import workspace_api
import workspace_desk
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_dfs_dk_1231 import row, sheet
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


def fixture(now, partial=False, *, deductions=False):
    start = datetime.fromtimestamp(now + 7200, tz=ZoneInfo("America/New_York"))
    game = "DEN@MIN " + start.strftime("%m/%d/%Y %I:%M%p %Z")
    names = ["A. León, Jr.", *(f"Player {i}" for i in range(2, 7))]
    sources = ['  =2+2', '\t+SUM(1,2)', '\r-3', '\n@name', '\ufeff＝1+2', '\u200b@"test"']
    records, rows = [], []
    for i, name in enumerate(names):
        team, opp = ("DEN", "MIN") if i % 2 else ("MIN", "DEN")
        for offset, role, salary in ((200, "CPT", 10500), (300, "UTIL", 7000)):
            rows.append(row(offset+i, name, "PG", role, salary, team, game, "19"))
        # Additional core stats net zero under DK, preserving the known score.
        for stat, mean in (("points", 25-i), ("rebounds", 4), ("assists", 6),
                           ("steals", .5), ("blocks", .5), ("turnovers", 4)):
            if partial and i==5 and stat in ("steals","blocks","turnovers"):
                continue
            if deductions and stat == 'turnovers':
                mean = [0, .006, .01, 1, 2, 4][i]
            records.append(line(i+1, now, game="nba:espn:345", event__id_kind="canonical",
                                event__label="DEN @ MIN", player__name=name, player__role="PG",
                                player__team=team, player__opponent=opp, player__id=f"nba:player:espn:{700+i}",
                                stat=stat, period="full_game", ln=max(.5, mean-.5) if deductions else mean-.5, scout__projection=mean,
                                offer__platform_label=sources[i], offer__revision="private-revision",
                                offer__offer_id=f"underdog-{i}-{stat}"))
    return board_of(records, board_at=stamp(now)), sheet(*rows).encode()


@pytest.fixture
def local_member(env, monkeypatch, request):  # noqa: F811
    # Each browser fixture has its own server but uses the same synthetic member.
    monkeypatch.setattr(workspace_desk, "_UPLOADS", {})
    for k, v in {"SCOUT_UI_V3": "1", "SCOUT_TOOLS_NEW": "1", "SCOUT_BOARD_FIRST": "0"}.items():
        monkeypatch.setenv(k, v)
    mode = getattr(request, 'param', False)
    board, salary = fixture(int(time.time())//60*60, partial=mode is True, deductions=mode == 'deductions')
    original = workspace_api.GET["board"]

    def answer(h, srv, q, *rest):
        if q.get("sport") == "nba":
            return h.send(200, board, headers={"Cache-Control": "private, no-store"})
        return original(h, srv, q, *rest)

    def local(route):
        if not route.request.url.startswith(env.url + "/"):
            return route.abort()
        if urlsplit(route.request.url).path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "nba", "games": []})
        return route.continue_()

    monkeypatch.setitem(workspace_api.GET, "board", answer)
    with sync_api.sync_playwright() as pw:
        sessions = []

        def opened(engine, width):
            try:
                browser = getattr(pw, engine).launch()
            except sync_api.Error as exc:
                pytest.skip(f"{engine} missing: {exc}")
            ctx = context(browser, env, {"width": width, "height": 844})
            sessions.append((ctx, browser))
            ctx.route("**/*", local)
            ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            p = ctx.new_page()
            p.set_default_timeout(10000)
            p.errors = []
            p.posts = []
            p.on("pageerror", lambda e: p.errors.append(str(e)))
            p.on("request", lambda r: p.posts.append(urlsplit(r.url).path) if r.method == "POST" else None)
            p.goto(env.url + "/#/tools?v3=dfs&lg=nba")
            p.locator(".pgd-dfs-head [data-desk=import]").click()
            file = {"name": "test.csv", "mimeType": "text/csv", "buffer": salary}
            with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as res:
                p.locator("[data-field=file]").set_input_files(file)
            assert res.value.status == 200
            p.locator("[data-desk=forget]").wait_for()
            return p, file

        yield opened
        for ctx, browser in sessions:
            ctx.close()
            browser.close()


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_research_csv_is_local_current_and_uses_slot_ids(local_member, engine, width):
    p, _ = local_member(engine, width)
    get = p.locator
    if not get("[data-desk=solve]:visible").count():
        get("[data-desk=right-pane][data-key=lineup]:visible").first.click()
    get("[data-desk=solve]:visible").first.click()
    get("[data-desk=slot],.pgd-warn").first.wait_for()
    assert not get(".pgd-warn").count(), get(".pgd-warn").all_text_contents()
    assert get("[data-desk=slot]").count() == 6
    save = p.get_by_role("button", name="Save CSV for research")
    assert save.is_visible()
    assert save.evaluate("e=>e.parentNode.scrollWidth<=e.parentNode.clientWidth+1")
    posts = p.posts[:]
    with p.expect_download() as dl:
        save.click()
    assert dl.value.suggested_filename == "prop-grader-nba-draftkings-research.csv"
    text = dl.value.path().read_bytes().decode("utf-8-sig")
    assert "private-revision" not in text and "nba:player:" not in text
    assert len(text.splitlines()) == 7 and "\t" not in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 6
    assert list(rows[0]) == ["Slot", "Player", "Provider ID", "Team", "Position", "Salary",
                             "Projected fantasy points", "Basis", "Player source", "Site", "Sport", "Purpose"]
    for result in rows:
        assert result["Basis"] == "Core 6/9 stats" and result["Purpose"] == "Research"
        assert result["Site"] == "DraftKings" and result["Sport"] == "NBA"
        assert result["Player source"].startswith("'")
        assert all(not unicodedata.normalize("NFKC", value).lstrip().startswith(("=", "@", "+", "-"))
                   for value in result.values())
    assert rows[0]["Player"] == "A. León, Jr." and rows[0]["Slot"] == "CPT"
    assert rows[0]["Provider ID"] == "200" and rows[0]["Salary"] == "10500"
    assert float(rows[0]["Projected fantasy points"]) == (25 + 4*1.25 + 6*1.5)*1.5
    assert {r["Provider ID"] for r in rows[1:]} == {str(i) for i in range(301, 306)}
    assert sum(int(r["Salary"]) for r in rows) == 45500
    assert p.posts == posts
    # Exercise the iPhone file handoff without sending or saving outside this fixture.
    p.evaluate("""() => {
      document.documentElement.setAttribute('data-pg-iphone','');
      Object.defineProperty(navigator,'canShare',{value:x=>{
        if(window.shareMode==='throws')throw new Error('File shares unavailable');
        return window.shareMode!=='no'&&x.files?.length===1;
      }});
      Object.defineProperty(navigator,'share',{value:async x=>{
        if(window.shareMode==='cancel')throw new DOMException('Cancelled','AbortError');
        window.testCSV=await x.files[0].text();
      }});
    }""")
    save.click()
    p.wait_for_function("!!window.testCSV")
    assert p.evaluate("window.testCSV") == text
    # WKDownload supports the same CSV even without Web Share file support.
    for refusal in ("no", "throws"):
        p.evaluate("mode=>{window.testCSV=null;window.shareMode=mode}", refusal)
        with p.expect_download(timeout=5000) as fallback:
            save.click()
        assert fallback.value.path().read_bytes().decode("utf-8-sig") == text
        assert not p.evaluate("window.testCSV")
        assert p.posts == posts
    # Never reopen a download when a member cancels their share sheet.
    p.evaluate("""() => {
      window.shareMode='cancel';
      window.downloads=0;
      document.addEventListener('click',e=>{if(e.target.closest('a[download]'))window.downloads++}, true);
    }""")
    save.click()
    p.evaluate("async()=>{await new Promise(requestAnimationFrame);window.shareMode='';}")
    assert not p.evaluate("window.testCSV || window.downloads") and p.posts == posts
    # Race a hard lock before the background expiry timer. Neither path can export it.
    p.evaluate("""() => {
      window.testCSV=null;
      const real=Date.now;
      Date.now=()=>real()+10800000;
      document.querySelector('[data-desk=save-csv]').click();
    }""")
    assert not get("[data-desk=save-csv],[data-desk=copy]").count()
    assert not p.evaluate("window.testCSV")
    assert not p.errors


def test_late_import_does_not_restore_a_removed_slate(local_member):
    p, file = local_member("chromium", 1440)
    p.evaluate("""() => {
      const importFile=GraderBoard.deskRules;
      GraderBoard.deskRules=async (...args)=>{
        const result=await importFile(...args);
        if(!args[1])return result;
        return new Promise(resolve=>window.releaseImport=()=>resolve(result));
      };
    }""")
    p.locator(".pgd-dfs-head [data-desk=import]").click()
    p.locator("[data-field=file]").set_input_files(file)
    p.wait_for_function("!!window.releaseImport")
    p.locator("[data-desk=forget]").click()
    assert not p.locator("[data-desk=forget]").count()
    p.evaluate("async()=>{releaseImport();await new Promise(requestAnimationFrame)}")
    assert not p.locator("[data-desk=forget],[data-desk=solve]").count()
    assert p.locator("[data-field=file]").is_enabled()
    assert not p.errors


@pytest.mark.parametrize("local_member", [True], indirect=True)
@pytest.mark.parametrize("engine,width", [("chromium",1440), ("webkit",320)])
def test_partial_needs_individual_average_approval_and_preserves_subtotal(local_member, engine, width):
    p,_ = local_member(engine,width)
    get = p.locator
    row = get('.pgd-pool-player:has([data-desk=lock][data-key="305"])')
    assert row.locator('[data-desk=lock]').is_disabled()
    assert 'Partial 3/9' in row.inner_text()
    row.locator('[data-desk=athlete]').click()
    focus=get('.pgd-focus:visible')
    assert '3 of 9 stats' in focus.inner_text() and '34.00 subtotal' in focus.inner_text()
    assert '19.00 CSV points' in focus.inner_text()
    assert not focus.locator('[data-desk=lock]').count()
    focus.locator('[data-desk=approve]').click()
    assert 'Lineup uses 19.00' in focus.inner_text()
    assert '34.00 subtotal' in focus.inner_text()
    focus.get_by_role('button',name='See lineup').click()
    focus.locator('[data-desk=solve]').click()
    slot=get('[data-desk=slot][data-key="305"]')
    slot.wait_for()
    assert 'CSV avg' in slot.inner_text() and '19.0' in slot.inner_text()
    assert 'Core 6/9' in focus.inner_text() and '1 approved CSV average' in focus.inner_text()
    with p.expect_download() as dl:
        focus.locator('[data-desk=save-csv]').click()
    rows=list(csv.DictReader(io.StringIO(dl.value.path().read_text(encoding='utf-8-sig'))))
    sub=next(r for r in rows if r['Provider ID']=='305')
    assert sub['Player source']=='DraftKings' and sub['Basis']=='Approved CSV average'
    assert float(sub['Projected fantasy points'])==19
    slot.click()
    focus.locator('[data-desk=approve]').click()
    assert row.locator('[data-desk=lock]').is_disabled()
    assert not get('[data-desk=save-csv]').count() and not p.errors


@pytest.mark.parametrize("local_member", ["deductions"], indirect=True)
@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_scoring_zero_has_no_false_deduction_and_negative_points_stay_negative(local_member, engine, width):
    p, _ = local_member(engine, width)
    for key, shown in [(300, "0.00"), (301, "0.00"), (302, "-0.01"), (303, "-0.50")]:
        row = p.locator(f'.pgd-pool-player:has([data-desk=lock][data-key="{key}"])')
        row.locator('[data-desk=athlete]').click()
        focus = p.locator('.pgd-focus:visible')
        amount = focus.locator('.pgd-component').filter(has_text="Turnovers").locator('strong')
        assert amount.inner_text() == shown
        close = p.locator('.pgd-sheet-top [data-desk=hide]:visible')
        if close.count():
            close.first.click()
    assert not p.errors


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_captain_swap_explains_multiplier_without_inventing_a_new_player(local_member, engine, width):
    p, _ = local_member(engine, width)
    get = p.locator
    if not get("[data-desk=solve]:visible").count():
        get("[data-desk=right-pane][data-key=lineup]:visible").first.click()
    get("[data-desk=solve]:visible").first.click()
    slots = get("[data-desk=slot]")
    slots.first.wait_for(state="attached")
    assert slots.first.get_attribute("data-key") == "300"
    assert not get(".pgd-build-diff").count()
    get('[data-desk=slot][data-key="301"]').click()
    get('[data-desk=captain][data-key="301"]').click()
    get('.pgd-focus [data-desk=lineup]').last.click()
    get("[data-desk=solve]:visible").first.click()
    changes = get(".pgd-build-diff")
    changes.locator("summary").click()
    assert slots.first.get_attribute("data-key") == "301"
    assert "1.5× change" in changes.locator("summary").inner_text()
    assert "-0.50 pts" in changes.locator("summary").inner_text()
    assert "Same salary" in changes.inner_text()
    assert changes.locator("section h4").all_text_contents() == ["Current slots", "Previous slots"]
    new, old = changes.locator("section").all()
    for group, name, value in [(new, "Player 2", "57.00"), (old, "A. León, Jr.", "58.50")]:
        first = group.locator("li").first.inner_text()
        assert name in first and value in first and "CPT" in first and "$10,500" in first
        assert group.locator("li").count() == 2
    assert changes.evaluate("el => el.scrollWidth <= el.clientWidth + 1 && el.querySelector('li > span').clientWidth >= el.clientWidth * .42")
    assert not p.errors


@pytest.mark.parametrize("limit,wait,reason", [(1, "60", "in a minute"), (12, "2", "are busy")])
def test_throttled_import_distinguishes_capacity_from_bad_csv(local_member, monkeypatch, limit, wait, reason):
    import threading
    p, file = local_member("chromium", 1440)
    # The first upload already succeeded. Make a second upload compete
    # with that user or with the server's simultaneous parser cap.
    monkeypatch.setattr(workspace_desk, "UPLOADS_PER_MINUTE", limit)
    if wait == "2":
        monkeypatch.setattr(workspace_desk, "_IMPORTS", threading.BoundedSemaphore(0))
    assert p.locator("[data-desk=forget]").is_visible()
    count = len(p.posts)
    p.locator(".pgd-dfs-head [data-desk=import]").click()
    with p.expect_response(lambda r: "/api/upgrade/desk?" in r.url and r.request.method == "POST") as res:
        p.locator("[data-field=file]").set_input_files(file)
    assert res.value.status == 429 and res.value.headers["retry-after"] == wait
    warning = p.locator(".pgd-warn").first
    warning.wait_for()
    assert reason in warning.inner_text()
    assert "sport, contest file" not in warning.inner_text()
    assert p.locator("[data-desk=forget]").is_visible()
    assert p.locator("[data-field=file]").is_enabled()
    assert len(p.posts) == count + 1 and not p.errors
