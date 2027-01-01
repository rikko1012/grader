"""A returning member must load the desk, style sheet and solver from one build."""
import re
import time
from urllib.parse import urlsplit

import pytest

import asset_versions as av
import server
import ui_v3
import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI, OWNER, env, webkit  # noqa: F401
from tests.test_dfs_export_1231_browser import fixture as salary_fixture


FILES = {"js": "market-desk.js", "css": "market-desk.css", "worker": "dfs-solver.js"}
HTML = (b'<html lang="en"><head><meta name="viewport" content="width=device-width">'
        b'<link rel="stylesheet" href="/scout-ui.css?v=3"></head><body></body></html>')


@pytest.fixture(autouse=True)
def release(monkeypatch):
    for name in ("SCOUT_ASSET_VERSIONS", "SCOUT_FAST_PAGES", "SCOUT_UI_V3", "SCOUT_APP_FEEL",
                 "SCOUT_TOOLS_NEW", "SCOUT_UPGRADE"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(av, "_SEEN", {"until": 0, "vs": None})
    monkeypatch.setattr(av, "_PAGES", {})
    monkeypatch.setattr(av, "_HASH", {})
    monkeypatch.setattr(ui_v3, "_BUNDLE", {})


def page(agent):
    h = server.Handler.__new__(server.Handler)
    h.headers = {"User-Agent":agent}
    key, code, body = h._v3(("asset-test",), server.upgrade_page(HTML, "cs2"), "cs2")
    assert code == 200 and ("app" in key) == (agent == APP)
    return body


def stamps(body):
    tag, = re.findall(rb'<script src="/v3/member\.js[^>]+>', body)
    return dict(re.findall(r'data-desk-(\w+)="([a-f0-9]{16})"', tag.decode()))


@pytest.mark.parametrize("agent", [SAFARI, APP])
def test_desk_assets_have_exact_immutable_headers_without_eager_loading(agent):
    body = page(agent)
    tags = stamps(body)
    assert tags.keys() == FILES.keys()
    for kind, name in FILES.items():
        path = "/v3/" + name
        assert path.encode() not in body
        bundle = ui_v3.route(path)[0]
        assert av.headers(path, bundle, tags[kind]) == av.LONG
        assert av.headers(path, bundle, "") is None


@pytest.mark.parametrize("part,changed", [
    ("desk-live.css", {"css"}), ("dfs-set.js", {"js"}), ("dfs-solver.js", {"worker", "js"})])
def test_only_composed_assets_that_changed_get_new_hashes(part, changed, monkeypatch):
    initial = page(APP)
    before = stamps(initial)
    original = ui_v3._file
    def next_release(path):
        return original(path) + (b"\n/* second build */" if path.name == part else b"")
    monkeypatch.setattr(ui_v3, "_file", next_release)
    ui_v3._BUNDLE.clear()
    av._SEEN["until"] = 0
    updated = page(APP)
    after = stamps(updated)
    assert updated != initial and page(APP) is updated
    assert {k for k in FILES if before[k] != after[k]} == changed
    assert stamps(page(SAFARI)) == after
    for kind in changed:
        path = "/v3/" + FILES[kind]
        bundle = ui_v3.route(path)[0]
        assert not av.headers(path, bundle, before[kind])
        assert av.headers(path, bundle, after[kind]) == av.LONG


@pytest.mark.parametrize("off", ["SCOUT_TOOLS_NEW", "SCOUT_ASSET_VERSIONS"])
def test_rollback_never_advertises_desk_hashes(off, monkeypatch):
    assert stamps(page(APP))
    monkeypatch.setenv(off, "0")
    assert not stamps(page(APP)) and not stamps(page(SAFARI))


def test_installed_webkit_constructs_and_runs_the_matching_solver(webkit, env, tmp_path, monkeypatch):
    board, csv = salary_fixture(int(time.time())//60*60)
    (tmp_path/"nba-draftkings.csv").write_bytes(csv)
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path.resolve()))
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    seen = []
    def local(route):
        req = route.request
        if not req.url.startswith(env.url+"/"):
            return route.abort()
        u = urlsplit(req.url)
        if u.path == "/api/upgrade/board":
            return route.fulfill(body=board, content_type="application/json")
        if u.path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"sport":"nba","v":1,"groups":[]})
        if u.path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport":"nba","games":[]})
        if u.path.startswith("/v3/market-desk."):
            seen.append(u.path+"?"+u.query)
        return route.continue_()
    def setup(p):
        p.route("**/*", local)
        p.add_init_script("""window.workersAsked=[];window.workersAnswered=[];
        window.Worker=new Proxy(window.Worker,{construct(target,args){
            const w=Reflect.construct(target,args);
            window.workersAsked.push(args[0]);
            w.addEventListener("message",()=>window.workersAnswered.push(args[0]));
            return w;
        }});""")
    ctx = webkit.new_context(user_agent=APP, viewport={"width":390,"height":830}, has_touch=True,
                             device_scale_factor=2, is_mobile=True, reduced_motion="reduce")
    try:
        ctx.add_cookies([{"name":whop_auth.COOKIE,"value":f"good-{OWNER}","url":env.url}])
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = ctx.new_page()
        p.set_default_timeout(12000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        setup(p)
        p.goto(env.url+"/#/tools?v3=dfs&lg=nba", wait_until="domcontentloaded")
        p.locator("[data-desk=slot]").first.wait_for(state="attached")
        expected = {kind: "/v3/"+name+"?v="+av.version("/v3/"+name, ui_v3.bundle(name))
                    for kind, name in FILES.items()}
        assert set(seen) == {expected["css"], expected["js"]}
        asked, answered = p.evaluate("[workersAsked, workersAnswered]")
        assert set(asked) == set(answered) == {expected["worker"]}
        assert p.locator('html[data-fe-fit]').count() and not errors
    finally:
        ctx.close()
