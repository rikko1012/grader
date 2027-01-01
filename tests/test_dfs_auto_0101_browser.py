"""Automatic fantasy views exercised in a member shell with local, synthetic evidence."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import pytest
import workspace_api
import workspace_desk
from tests.test_desk_hub_1231_browser import sample
from tests.test_dfs_export_1231_browser import fixture
from tests.test_dfs_handoff_0101_browser import template, file
from tests.test_dfs_fd_handoff_0101_browser import files as fd_entries
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


@contextmanager
def local(env,monkeypatch,engine,width,board,dark=True):
    for k,v in {"SCOUT_UI_V3":"1","SCOUT_TOOLS_NEW":"1","SCOUT_BOARD_FIRST":"0"}.items():
        monkeypatch.setenv(k,v)
    monkeypatch.setattr(workspace_desk,"_UPLOADS",{})
    monkeypatch.setattr(workspace_desk,"_READS",{})
    original=workspace_api.GET["board"]
    def answer(h,srv,q,*rest):
        if q.get("sport")=="nba":
            return h.send(200,board,headers={"Cache-Control":"private, no-store"})
        return original(h,srv,q,*rest)
    monkeypatch.setitem(workspace_api.GET,"board",answer)
    requests=[]
    def isolate(route):
        r=route.request
        u=urlsplit(r.url)
        if not r.url.startswith(env.url+"/"):
            return route.abort()
        if u.path.startswith("/api/upgrade/"):
            requests.append((r.method,u.path,parse_qs(u.query),r.post_data))
        if u.path=="/api/upgrade/desk-prices":
            return route.fulfill(json={"sport":"nba","v":1,"groups":[]})
        if u.path=="/api/upgrade/game-books":
            return route.fulfill(json={"sport":"nba","games":[]})
        return route.continue_()
    with sync_api.sync_playwright() as pw:
        with getattr(pw,engine).launch() as browser:
            ctx=context(browser,env,{"width":width,"height":884})
            try:
                ctx.route("**/*",isolate)
                ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
                p=ctx.new_page()
                p.emulate_media(color_scheme="dark" if dark else "light",reduced_motion="reduce")
                p.set_default_timeout(9000)
                errors=[]
                p.on("pageerror",lambda e:errors.append(str(e)))
                p.goto(env.url+"/#/tools?v3=dfs&lg=nba",wait_until="domcontentloaded")
                p.locator(".pgd-dfs-overview").wait_for()
                yield p,requests
                assert not errors
            finally:
                ctx.close()


def check_size(p):
    assert not p.evaluate("""()=>{
      const nodes=[document.documentElement,...document.querySelectorAll('.pgq,.pgq-title,.pgq-player,.pgd-focus,.pgd-dfs-overview,.pgd-handoff,.pgd')];
      return nodes.filter(x=>x.clientWidth&&x.scrollWidth>x.clientWidth+2).map(n=>[n.className,n.clientWidth,n.scrollWidth])
    }""")


def snap(p,name):
    folder=os.getenv("PG_DESK_SHOTS")
    if folder:
        p.screenshot(path=str(Path(folder)/f"auto-{name}.png"))


@pytest.mark.parametrize("engine,width",[("chromium",1440),("webkit",320),("webkit",390)])
def test_no_csv_no_taps_current_leaders_and_drilldown(env,monkeypatch,engine,width):
    raw,_=sample(int(time.time())-5)
    board=json.loads(raw)
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR",raising=False)
    with local(env,monkeypatch,engine,width,board,width!=390) as (p,requests):
        get=p.locator
        rows=get(".pgq-player")
        assert rows.count()==8 and len(set(rows.evaluate_all("a=>a.map(x=>x.dataset.key)")))==8
        assert "No salary cap" in get(".pgq").inner_text()
        assert not get("[data-desk=copy],[data-desk=handoff-open],[data-desk=solve]").count()
        assert not any(r[0]=="POST" or r[2].get("desk_mode")==["slate"] for r in requests if r[1].endswith("desk"))
        check_size(p)
        snap(p,f"projections-{width}")
        if width<600:
            assert get(".pgq-player:visible").count()==3
            get("[data-desk=quick-more]").click()
            assert get(".pgq-player:visible").count()==8
        name=rows.last.locator("strong").inner_text()
        rows.last.click()
        detail=get(".pgd-focus")
        detail.wait_for()
        assert name in detail.inner_text()
        check_size(p)
        if width<600:
            get(".pgd-sheet-top [data-desk=hide]").click()
        old=rows.first.locator("b").inner_text()
        get("[data-desk=site][data-key=fanduel]").click()
        assert get(".pgq-player").first.locator("b").inner_text()!=old
        board["records"]=[]
        get(".pgd-header [data-desk=refresh]").click()
        get(".pgq").wait_for(state="detached")
        assert not get("[data-desk=slot]").count()


@pytest.mark.parametrize("engine,width",[("chromium",1340),("webkit",320)])
def test_published_salary_auto_builds_and_withdraws_without_post(tmp_path,env,monkeypatch,engine,width):
    board,salary=fixture(int(time.time())//60*60)
    path=tmp_path/"nba-draftkings.csv"
    path.write_bytes(salary)
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR",str(tmp_path.resolve()))
    import workspace_desk_slates as slates
    assert slates.read("nba","draftkings",time.time()).get("available")
    with local(env,monkeypatch,engine,width,board) as (p,requests):
        get=p.locator
        try:
            get("[data-desk=slot]").first.wait_for(state="attached",timeout=5500)
        except sync_api.TimeoutError:
            pytest.fail(f'{get(".pgd").inner_text()[:470]} {[(r[1],r[2]) for r in requests if r[1].endswith("desk")]}')
        assert get("[data-desk=slot]").count()==6
        assert get("[data-desk=auto-solve]").get_attribute("aria-pressed")=="true"
        assert get("[data-desk=save-csv]").count()==1
        assert any(r[2].get("desk_mode")==["slate"] for r in requests)
        assert not any(r[0]=="POST" and r[1].endswith("desk") for r in requests)
        check_size(p)
        snap(p,f"managed-{width}")
        if width<600:
            get(".pgd-floating [data-desk=lineup]").click()
            get(".pgd-sheet-top [data-desk=hide]").wait_for()
            snap(p,f"managed-lineup-{width}")
            get(".pgd-sheet-top [data-desk=hide]").click()
        path.unlink()
        get(".pgd-header [data-desk=refresh]").click()
        get("[data-desk=save-csv]").wait_for(state="detached")
        assert not get("[data-desk=slot]").count()
        get(".pgq-player").first.wait_for()
        path.write_bytes(salary)
        get(".pgd-header [data-desk=refresh]").click()
        get("[data-desk=slot]").first.wait_for(state="attached")
        p.evaluate("document.dispatchEvent(new Event('scout:session-ended'))")
        assert not get(".pgd-focus,.pgq").count()


@pytest.mark.parametrize("engine,site,width",[("webkit","draftkings",320),("chromium","fanduel",1340)])
def test_one_export_auto_assigns_only_empty_rows_and_never_posts_privates(env,monkeypatch,engine,site,width):
    now=int(time.time())//60*60
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR",raising=False)
    if site=="draftkings":
        board,salary=fixture(now)
        source=template(salary)
        source[3][:4]=[""]*4
    else:
        board,salary=sample(now)
        source=fd_entries(salary)[1]
    with local(env,monkeypatch,engine,width,board) as (p,requests):
        get=p.locator
        if site=="fanduel":
            get("[data-desk=site][data-key=fanduel]").click()
        get(".pgd-dfs-head [data-desk=import]").click()
        get("[data-field=file]").set_input_files(file(source))
        get("[data-desk=handoff-save],.pgd-warn").first.wait_for(state="attached")
        assert not get(".pgd-warn").count(),get(".pgd-warn").all_text_contents()
        if width<600:
            get(".pgd-floating [data-desk=lineup]").click()
        save=get("[data-desk=handoff-save]")
        save.wait_for()
        assert save.is_disabled()
        empty=0 if site=="draftkings" else 1
        assert get(f"[data-field=assign-{empty}]").input_value()=="0"
        assert get(f"[data-field=assign-{1-empty}]").input_value()==""
        reqs=[r for r in requests if r[0]=="POST" and r[1].endswith("desk")]
        assert len(reqs)==1
        assert not any(t in str(requests) for t in ("900719925474099","9100000456","Friday, Night","PrivateCup","entry_id","Entry ID"))
        assert set(json.loads(reqs[0][3]))==({"csv","site","start"} if site=="fanduel" else {"csv","site"})
        check_size(p)
        get("[data-desk=handoff-confirm]").click()
        assert save.is_enabled()
        snap(p,f"entry-{width}")
        get("[data-desk=handoff-close]").click()
        assert not get(".pgd-handoff").count()
        assert not p.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('PrivateCup')")



def test_automatic_fanduel_only_and_explicit_draftkings_choice(tmp_path,env,monkeypatch):
    from datetime import datetime, timezone
    from hashlib import sha256
    now=int(time.time())//60*60
    board,salary=sample(now)
    path=tmp_path/"nba-fanduel.csv"
    path.write_bytes(salary)
    path.with_suffix(".json").write_text(json.dumps({
        "start":datetime.fromtimestamp(now+7200,timezone.utc).isoformat(),
        "sha256":sha256(salary).hexdigest(),
    }))
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR",str(tmp_path.resolve()))
    import workspace_desk_slates as slates
    assert slates.read("nba","fanduel",time.time()).get("available")
    with local(env,monkeypatch,"webkit",320,board) as (p,requests):
        get=p.locator
        get("[data-desk=slot]").first.wait_for(state="attached")
        assert get("[data-desk=slot]").count()==9
        assert get("[data-desk=site][data-key=fanduel]").get_attribute("aria-pressed")=="true"
        assert "Review lineup" in get(".pgd-floating").inner_text()
        assert any(r[2].get("site")==["auto"] for r in requests)
        assert not any(r[0]=="POST" and r[1].endswith("desk") for r in requests)
        check_size(p)
        get("[data-desk=site][data-key=draftkings]").click()
        get(".pgq-player").first.wait_for()
        get(".pgd-header [data-desk=refresh]").click()
        get(".pgd-header [data-desk=refresh]:enabled").wait_for()
        assert get("[data-desk=site][data-key=draftkings]").get_attribute("aria-pressed")=="true"
        assert not get("[data-desk=slot]").count()
        assert any(r[2].get("site")==["draftkings"] for r in requests)


def test_partial_publication_shows_leaders_and_recovers_without_an_action(tmp_path,env,monkeypatch):
    """Use actual timers, a real desk handler and an atomic two-file publication."""
    from datetime import datetime, timezone
    from hashlib import sha256
    now=int(time.time())//60*60
    board,full=sample(now)
    path=tmp_path/"nba-fanduel.csv"
    def publish(raw):
        body=tmp_path/"replacement.csv"
        body.write_bytes(raw)
        body.replace(path)
        note=tmp_path/"replacement.json"
        note.write_text(json.dumps({"start":datetime.fromtimestamp(now+7200,timezone.utc).isoformat(),
            "sha256":sha256(raw).hexdigest()}))
        note.replace(path.with_suffix(".json"))
    # The contest lacks a required position. No invented substitute or export.
    publish(b"\n".join(row for row in full.splitlines() if row.split(b",")[1]!=b"C"))
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR",str(tmp_path.resolve()))
    with local(env,monkeypatch,"webkit",320,board) as (p,requests):
        get=p.locator
        banner=get(".pgq[data-gap]")
        banner.wait_for(timeout=6500)
        assert "Needs a center" in banner.inner_text()
        assert get(".pgq-player").count()==5
        assert not get("[data-desk=slot],[data-desk=copy],[data-desk=save-csv],.pgq-total").count()
        assert not get(".pgd-floating [data-desk=solve]").count()
        check_size(p)
        snap(p,"automatic-short-320")
        publish(full)
        get("[data-desk=slot]").first.wait_for(state="attached",timeout=57000)
        assert get("[data-desk=slot]").count()==9 and not banner.count()
        assert get(".pgq-total").is_visible()
        assert not any(r[0]=="POST" and r[1].endswith("desk") for r in requests)
        assert sum(r[2].get("desk_mode")==["slate"] for r in requests)>=2
        check_size(p)
