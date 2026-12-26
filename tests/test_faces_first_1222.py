"""instant-1222, the pictures of the first board (web/v3/faces.js, img_index.first; SCOUT_FACES_FIRST).

Server: img_index.first gives the first page's players the addresses the full list gives them, from the built list or, right after a
start, from the files on disk. It builds no list, registers nothing, queues nothing and opens no socket. Page: with those addresses in
hand the pictures start before a row exists and are in the row's own first paint; the full list is still read and decides. The phone
side that writes window.scoutFirstPics is a stand-in here. No network: every upstream answer is a stub."""
import json
import re
import socket

import pytest

import img_cache as ic
import img_dota
import img_hltv
import img_index as ix
import img_profiles
import img_restart
import server
from tests.test_img_cache import cache, png, _rec  # noqa: F401
from tests.test_ui_v3_browser import DESK, PHONE
from tests.test_ui_v3_faces_browser import flags, seed_cs2_hltv, seed_pictures, track_img  # noqa: F401
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401

EMPTY = {"p": {}, "n": {}, "tn": {}}


# ---------------------------------------------------------------------------------------------------------------- img_index.first
def waiting():
    """Everything a picture read could leave behind for the warmer."""
    return (list(ic._QUEUE), dict(ic._SRC), dict(ic._MISS), dict(img_hltv._WANT), dict(img_hltv._NEED), dict(img_profiles._WANT),
            dict(img_dota._WANT), img_restart._current, ic._WARMER[0])


@pytest.fixture
def quiet(cache, monkeypatch):                         # noqa: F811
    """No list build, no socket and nothing queued while first() runs."""
    for m in (img_hltv, img_profiles, img_dota):
        m.reset()

    def run(sport, recs, snap):
        with monkeypatch.context() as m:
            for name in ("build", "index", "_snap", "_records"):
                m.setattr(ix, name, lambda *a, **k: pytest.fail("first() built a list"))
            m.setattr(socket, "socket", lambda *a, **k: pytest.fail("first() opened a socket"))
            for name in ("register", "enqueue", "start_warmer"):
                m.setattr(ic, name, lambda *a, **k: pytest.fail("first() queued a picture"))
            before = waiting()
            out = ix.first(None, sport, recs, snap)
            assert waiting() == before
        return out
    yield run
    for m in (img_hltv, img_profiles, img_dota):
        m.reset()


def board(monkeypatch, recs, **snap):
    body = json.dumps({"records": recs}).encode()
    snap = {"body": body, **snap}
    monkeypatch.setattr(ix, "_records", lambda srv, sport: (body, json.loads(body)["records"], snap))
    return snap


def fill():
    """The warmer's work: every registered picture is fetched (stub) and stored."""
    for i, k in enumerate(list(ic._SRC)):
        ic.fetch_one(k, get=lambda u, i=i: png(300, 300, (i * 9 % 250, 40, 90, 255)))


def restart():
    """A new process: files stay, memory is gone."""
    ic.reset()
    ix.reset()


NBA = [_rec("nba", "nba:player:espn:12", "Bo", "BKN", "bkn"), _rec("nba", "nba:player:espn:11", "Al", "LAL", "lal"),
       _rec("nba", "nba:player:espn:14", "Twin", "LAL", "lal"), _rec("nba", "nba:player:espn:15", "Twin", "BKN", "bkn"),
       _rec("nba", "nba:player:bref:9", "No Id", "LAL", "lal"), _rec("nba", "nba:player:espn:13", "Cy", "MIA", "mia")]


def test_first_copies_only_these_players_from_the_built_list(quiet, monkeypatch):
    snap = board(monkeypatch, NBA)
    ix.build(None, "nba")
    fill()
    full = json.loads(ix.index(None, "nba"))
    out = quiet("nba", NBA[:5], snap)
    assert list(out["p"]) == ["nba:player:espn:12", "nba:player:espn:11", "nba:player:espn:14", "nba:player:espn:15", "nba:player:bref:9"]
    assert all(out["p"][k] == full["p"][k] for k in out["p"]) and set(full["p"]) - set(out["p"]) == {"nba:player:espn:13"}
    assert out["n"] == {k: v for k, v in full["n"].items() if k != "Cy"} and "Twin" not in out["n"]     # two players: no name
    assert out["tn"] == {k: full["tn"][k] for k in ("BKN", "LAL")}
    assert out["p"]["nba:player:bref:9"][0] == "" and out["p"]["nba:player:bref:9"][1]                   # never a guessed face


def test_after_a_start_the_files_on_disk_give_the_same_addresses_and_no_names(quiet, monkeypatch):
    snap = board(monkeypatch, NBA)
    ix.build(None, "nba")
    fill()
    full = json.loads(ix.index(None, "nba"))
    restart()
    out = quiet("nba", NBA, snap)
    assert out["p"] == full["p"] and out["tn"] == full["tn"] and out["n"] == {}


def test_nothing_known_is_empty_and_the_switch_turns_it_off(quiet, monkeypatch):
    snap = board(monkeypatch, NBA)
    assert quiet("nba", NBA, snap) == {} == quiet("nba", [], snap) == quiet("golf", NBA, snap) == quiet("nba", NBA, None)
    assert quiet("nba", [{"player": 7}], snap) == {}                                                    # malformed: the list brings them
    ix.build(None, "nba")
    fill()
    assert quiet("nba", NBA, snap)["p"]
    monkeypatch.setenv("SCOUT_FACES_FIRST", "0")
    assert quiet("nba", NBA, snap) == {}


def test_soccer_art_shared_on_the_whole_board_is_refused_from_its_first_page_too(quiet, monkeypatch):
    recs = [_rec("soccer", f"soccer:prizepicks:{n}", f"P{n}", oid=f"e-{n}") for n in (77, 78, 79)]
    art = {n: f"https://static.prizepicks.com/images/players/soccer/{n}.webp" for n in (77, 78, 79)}
    index = {("prizepicks", f"e-{n}"): {"offer": {"player_id": f"soccer:prizepicks:{n}"}, "research": {}} for n in art}
    images = {f"soccer:prizepicks:{n}": u for n, u in art.items()}
    ix.build(None, "soccer") if board(monkeypatch, recs, images=images, index=index) else None
    fill()
    restart()
    images["soccer:prizepicks:79"] = art[77]                            # 77 and 79 now share one picture: not a face
    snap = board(monkeypatch, recs, images=images, index=index)
    out = quiet("soccer", recs[:2], snap)                               # 79 is not on the first page
    assert list(out["p"]) == ["soccer:prizepicks:78"]
    assert out["p"] == json.loads(ix.build(None, "soccer")[1])["p"]


@pytest.mark.parametrize("sport,pid", [("valorant", "valorant:vlr:9"), ("cod", "cod:breakingpoint:9"), ("dota", "pp-1"), ("nhl", "nhl:nhl:8471214")])
def test_no_lookup_is_queued_for_the_sports_whose_list_queues_one(quiet, monkeypatch, sport, pid):
    rec = {"sport": sport, "player": {"id": pid, "name": "Nine", "team": "T"}, "offer": {"offer_id": "o", "platform": "prizepicks"}}
    snap = board(monkeypatch, [rec], index={}, images={})
    assert quiet(sport, [rec], snap) == {}
    if sport == "dota":
        return
    key = ("p", sport, "".join(pid.split(":")[1:]))
    ic._write(key, png())
    assert quiet(sport, [rec], snap)["p"] == {pid: [ic.url_path(key, ic.ready(key)[0]), "", "T"]}
    assert json.loads(ix.build(None, sport)[1])["p"] == quiet(sport, [rec], snap)["p"]


def test_first_dota_reads_only_existing_unambiguous_provider_art(quiet, monkeypatch):
    row = {"sport":"dota","offer":{"platform":"prizepicks","offer_id":"o"},
           "player":{"id":"pp-1","source_id":"7","name":"One","team":"Team"}}
    key, index_key = ("p", "dota", "pp1"), ("prizepicks", "o")
    url = "https://static.prizepicks.com/images/players/dota/a.png"
    snap = board(monkeypatch, [row], index={index_key: row},
                 player_src={index_key: {"p":{"id":7,"rows":[(123,)]}}},
                 portrait_sources={"verified":{"pp-1":"7"}, "pp":[("1",url,True)]})
    monkeypatch.setattr(img_dota, "lookup", lambda *_: pytest.fail("first page must never look up the archive"))
    assert quiet("dota", [row], snap) == {}
    ic._write(key, png())
    assert quiet("dota", [row], snap)["p"] == {"pp-1":[ic.url_path(key, ic.ready(key)[0]), "", "Team"]}
    snap["portrait_sources"]["pp"].append(("2", url, True))
    assert quiet("dota", [row], snap) == {}
    snap["portrait_sources"]["pp"].pop()
    snap["index"][index_key] = {"player":{"id":"pp-1","source_id":"8"}}
    assert quiet("dota", [row], snap) == {}


def _cs2(pid):
    return {"sport": "cs2", "event": {"id": "hltv:9"}, "player": {"id": str(pid), "name": f"n{pid}", "team": "Seven", "opponent": "Eight"},
            "offer": {"offer_id": str(pid)}}


def test_cs2_uses_checked_portraits_after_a_start_and_never_a_list_from_before_a_removal(quiet, monkeypatch):
    monkeypatch.setattr(img_restart, "enabled", lambda: True)
    monkeypatch.setattr(img_restart, "native", lambda r: True)
    recs = [_cs2(11), _cs2(12)]
    assert quiet("cs2", recs, {}) == {}
    monkeypatch.setattr(img_restart, "_ready", {(11, "n11", "Seven"): ((11, "n11", "Seven", 7, 9e9), "/img/p/cs2/11.webp?v=ab")})
    assert quiet("cs2", recs, {}) == {"p": {"11": ["/img/p/cs2/11.webp?v=ab", "", "Seven"]}, "n": {}, "tn": {}}
    listed = {"p": {"12": ["/img/p/cs2/12.webp?v=cd", "/img/t/cs2/7.webp?v=ef", "Seven"]}, "n": {"n12": "12"},
              "tn": {"Seven": "/img/t/cs2/7.webp?v=ef", "Other": "/img/t/cs2/8.webp"}}
    ix._MEMO["cs2"] = (1, (0, (0, img_restart.removals())), 0.0, json.dumps(listed).encode())
    out = quiet("cs2", recs, {})
    assert out == {**listed, "tn": {"Seven": listed["tn"]["Seven"]}}
    monkeypatch.setattr(img_restart, "_removals", img_restart._removals + 1)                            # a portrait was taken back
    assert list(quiet("cs2", recs, {})["p"]) == ["11"]


def test_picture_store_limits_are_unchanged():
    assert (ic.MEM_BYTES, ic.MAX_FILES, ic.MAX_BYTES, ic.QUEUE_MAX, ic.MAX_OUT_BYTES) == (6_000_000, 20_000, 200_000_000, 5000, 120_000)


# ------------------------------------------------------------------------------------------------------------------------- the page
@pytest.fixture(scope="module", params=["chromium", "webkit"])
def browser(request):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except sync_api.Error as e:
            pytest.skip(f"{request.param} missing: {e}")
        yield b
        b.close()


LOG = """(() => { window.__log = []; const t0 = performance.now();
  const d = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  Object.defineProperty(HTMLImageElement.prototype, 'src', {...d, set(v) { if (/^\\/img\\//.test(v)) __log.push(['ask', v, this.fetchPriority]); d.set.call(this, v); }});
  // the count is taken once every observer of that change has run: still before the browser can draw
  new MutationObserver(l => { for (const m of l) if (m.target.id === 'hub-rows' && m.addedNodes.length) { const x = ['rows', -1]; __log.push(x);
    Promise.resolve().then(() => { x[1] = document.querySelectorAll('#hub-rows .v3f-img.is-in').length; }); } })
    .observe(document, {childList: true, subtree: true}); })();"""
ROWS = """[...document.querySelectorAll('#hub-rows tr[data-record]')].map(r => { const f = r.querySelector('td.h-c-player > .u-face'); return [r.dataset.record,
  f && f.className, f && [...f.querySelectorAll('img')].map(i => [i.className, i.getAttribute('src')]).sort(), f && [f.offsetWidth, f.offsetHeight, f.offsetLeft, f.offsetTop]]; })"""
SEND = """x => { window.scoutFirstPics = {...(window.scoutFirstPics || {}), [x.sport]: x.pics};
  document.dispatchEvent(new CustomEvent('scout-first-pics', {detail: {sport: x.sport, now: x.now}})); }"""


def pack(sport):
    ix._MEMO.clear()
    full = json.loads(ix.index(server, sport))
    body, recs, snap = ix._records(server, sport)
    out = ix.first(server, sport, recs, snap)
    assert out["p"] and out["p"] == full["p"]
    return out


@pytest.fixture
def pics(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")                         # the stand-in sends the pictures here; the real copy: test_board_instant_1222
    seed_pictures(monkeypatch, tmp_path)


def opened(browser, env, size=PHONE, *, flags_js="{first:0,faces:1,idle:1}", first=None, extra="", sport="nba"):   # noqa: F811
    """One sport opened with its board and its picture list held back: -> context, page, {"board": release, "list": release}."""
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}\n" + LOG + f"Object.defineProperty(window, 'scoutFlags', {{value: {flags_js}}});" + extra     # over the page head's own
                      + (f"window.scoutFirstPics={json.dumps(first)};" if first else ""))
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    track_img(p)
    held = {"board": [], "list": []}
    where = {"board": re.compile(r"/api/upgrade/board$" if sport == "cs2" else rf"/api/upgrade/board\?sport={sport}"),
             "list": re.compile(rf"/img/index/{sport}\.json")}
    p.route(where["board"], lambda r: held["board"].append(r))
    p.route(where["list"], lambda r: held["list"].append(r))

    def release(what, body=None):
        got, held[what] = held[what], []
        for r in got:
            r.fulfill(status=200, body=body, content_type="application/json") if body else r.continue_()
        p.unroute(where[what])
        return len(got)
    p.goto(env.url + f"/#/board?sport={sport}")
    p.wait_for_function("window.ScoutV3 && document.querySelector('#u-hub') && window.scoutFacesSettled")
    for _ in range(100):
        if held["board"]:
            break
        p.wait_for_timeout(50)
    return c, p, release


def rows_in(p, sport="nba"):
    p.wait_for_function("document.querySelectorAll('#hub-rows tr[data-record]').length && "
                        "[...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('" + sport + "|'))")


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_pictures_start_before_the_rows_and_are_in_their_first_paint(browser, env, pics, size, when):   # noqa: F811
    x = pack("nba")
    c, p, release = opened(browser, env, size, first={"nba": x} if when == "before" else None)
    try:
        if when == "after":
            assert not [u for u in p.img_requests if "/img/p/" in u]
            p.evaluate(SEND, {"sport": "nba", "pics": x, "now": True})
        p.evaluate("() => scoutFacesSettled")
        asked = p.evaluate("__log.filter(x => x[0] === 'ask').map(x => x.slice(1))")
        assert {u for u, _ in asked} == {u for f in x["p"].values() for u in f[:2] if u}
        assert all(pr == "high" for u, pr in asked if "/p/" in u) and all(pr == "auto" for u, pr in asked if "/t/" in u)
        p.wait_for_function("performance.getEntriesByType('resource').filter(e => /\\/img\\/[pt]\\//.test(e.name)).length >= " + str(len({u for u, _ in asked})))
        n = len(p.evaluate("__log"))
        release("board")
        rows_in(p)
        log = p.evaluate("__log")
        assert log[n][0] == "rows" and log[n - 1][0] == "ask"            # every picture was asked for before the first row
        want = p.evaluate("x => [...document.querySelectorAll('#hub-rows tr[data-record]')].filter(r => (x.p[r.dataset.faceId] || [])[0]).length", x)
        assert want and log[n][1] == want                                # in the rows at once: before the browser draws them
        assert p.evaluate("document.querySelector('#hub-rows').getAnimations({subtree: true}).filter(a => a.effect.target.matches('.v3f img')).length") == 0
        p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-badge.is-in').length > 0")
        early = p.evaluate(ROWS)
        p.evaluate("window.__im = [...document.querySelectorAll('#hub-rows .v3f-img')]")
        release("list")
        p.wait_for_timeout(700)
        assert any("/img/index/nba.json" in u for u in p.img_requests)   # the full list is still read
        assert p.evaluate(ROWS) == early                                 # and changes nothing: same faces, addresses and boxes
        assert p.evaluate("__im.every(i => i.isConnected)")
        assert not p.external_portraits and not p.errors, (p.external_portraits, p.errors)
    finally:
        c.close()


@pytest.mark.parametrize("sport", ["nba", "cs2"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_the_rows_equal_todays_and_the_switch_gives_todays_page(browser, env, pics, monkeypatch, tmp_path, size, sport):   # noqa: F811
    if sport == "cs2":                                                   # its rows get their avatar box from faces.js, not from the hub
        seed_cs2_hltv(monkeypatch, tmp_path, "vargo")
    x, seen = pack(sport), {}
    for name, flag in (("on", "{first:0,faces:1,idle:1}"), ("off", "{first:0,faces:0,idle:1}"), ("none", "undefined")):
        c, p, release = opened(browser, env, size, flags_js=flag, first={sport: x}, sport=sport)
        try:
            if name != "on":
                p.evaluate(SEND, {"sport": sport, "pics": x, "now": True})
                p.wait_for_timeout(200)
                assert not p.evaluate("__log.filter(x => x[0] === 'ask').length")
                p.evaluate("() => scoutFacesSettled")                    # always there, never waited for
            release("board")
            rows_in(p, sport)
            if name == "on":
                p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length")
                p.wait_for_timeout(200)
                early = p.evaluate(ROWS)
            else:
                p.wait_for_timeout(300)
                assert not p.evaluate("document.querySelectorAll('#hub-rows .v3f-img').length")          # faces wait for the list
            release("list")
            p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length && ![...document.querySelectorAll('#hub-rows .v3f img')].some(i => !i.classList.contains('is-in'))")
            p.wait_for_timeout(300)
            seen[name] = p.evaluate(ROWS)
            assert not p.errors, p.errors
        finally:
            c.close()
    assert seen["on"] == seen["off"] == seen["none"] == early


def test_a_player_without_a_ready_picture_keeps_the_monogram_and_starts_no_retry(browser, env, pics):   # noqa: F811
    x = pack("nba")
    gone = next(k for k, v in x["p"].items() if v[0])
    name = next((n for n, k in x["n"].items() if k == gone), None)
    x["p"].pop(gone)
    x["n"] = {**{n: k for n, k in x["n"].items() if k != gone}, **({name: next(iter(x["p"]))} if name else {})}   # a wrong name entry
    count = "const st = window.setTimeout; window.__timers = []; window.setTimeout = (f, ms, ...a) => { __timers.push(ms); return st(f, ms, ...a); };"
    c, p, release = opened(browser, env, flags_js="{first:0,faces:0,idle:1}", extra=count)                                       # the page without them: its own timers
    try:
        release("board")
        rows_in(p)
        p.wait_for_timeout(500)
        today = p.evaluate("__timers.filter(ms => ms === 22500).length")
    finally:
        c.close()
    c, p, release = opened(browser, env, first={"nba": x}, extra=count)
    try:
        release("board")
        rows_in(p)
        p.wait_for_timeout(500)
        row = f"#hub-rows tr[data-face-id='{gone}']"
        assert p.locator(row).count() and not p.locator(f"{row} .v3f-img").count()                       # its own id or nothing
        assert p.locator(f"{row} .u-face > i").first.text_content().strip()
        assert p.evaluate("__timers.filter(ms => ms === 22500).length") <= today                          # only the list read's own
    finally:
        c.close()


def test_a_repaint_and_a_new_team_mark_keep_the_loaded_picture(browser, env, pics):   # noqa: F811
    x = pack("nba")
    late = json.loads(json.dumps(x))
    for v in late["p"].values():
        v[1] = ""                                                        # the first answer has no team marks yet
    c, p, release = opened(browser, env, first={"nba": late})
    try:
        p.evaluate("() => scoutFacesSettled")
        release("board")
        rows_in(p)
        p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length")
        p.evaluate("window.__im = [...document.querySelectorAll('#hub-rows .v3f-img')]")
        release("list")
        p.wait_for_selector("#hub-rows .v3f-badge.is-in", state="attached")
        # every mark has arrived: a repaint takes over finished pictures only, one still on its way is asked for again
        p.wait_for_function("[...document.querySelectorAll('#hub-rows .v3f img')].every(i => i.classList.contains('is-in'))")
        assert p.evaluate("__im.every(i => i.isConnected && i.parentNode.classList.contains('v3f-on'))")
        n = p.evaluate("""async () => { const b = document.querySelector('#hub-rows'); __log.length = 0;
            const clean = document.createElement('template'); clean.innerHTML = b.innerHTML; clean.content.querySelectorAll('.v3f img').forEach(i => i.remove());
            clean.content.querySelectorAll('.v3f').forEach(f => { f.classList.remove('v3f', 'v3f-on'); f.removeAttribute('data-v3f'); });
            b.innerHTML = clean.innerHTML; await 0;
            return [__im.filter(i => i.isConnected).length, __im.length, __log.filter(x => x[0] === 'ask').length, JSON.stringify(__log)]; }""")
        assert n[0] == n[1] > 0 and n[2] == 0, n                         # new rows, the same picture elements, nothing asked for
        assert not p.errors, p.errors
    finally:
        c.close()


def test_other_sports_load_six_rows_one_by_one_and_not_when_hidden_or_saving_data(browser, env, pics, monkeypatch):   # noqa: F811
    many = {"p": {f"nfl:player:espn:{i}": [f"/img/p/nfl/{i}.webp?v=aa", "", "KC"] for i in range(1, 12)}, "n": {}, "tn": {}}
    many["p"]["nfl:player:espn:99"] = ["https://evil.example/x.webp", "//evil.example/y.webp", "KC"]
    for how, extra in (("on", ""), ("saver", "Object.defineProperty(navigator, 'connection', {value: {saveData: true}});"),
                       ("hidden", "Object.defineProperty(document, 'hidden', {get: () => window.__hid !== false});")):
        c, p, release = opened(browser, env, extra=extra)
        try:
            live = []
            p.route("**/img/p/nfl/**", lambda r: live.append(r))
            p.evaluate(SEND, {"sport": "nfl", "pics": many, "now": False})
            p.wait_for_timeout(300)
            if how == "hidden":
                assert not live
                p.evaluate("window.__hid = false; document.dispatchEvent(new Event('visibilitychange'))")
            if how == "saver":
                assert not live
                continue
            for i in range(1, 7):
                p.wait_for_timeout(150)
                assert len(live) == i, (how, len(live))                  # one after the other
                live[-1].fulfill(status=404, body="") if i == 3 else live[-1].fulfill(status=200, body=png(160, 160), content_type="image/png")
            p.wait_for_timeout(300)
            assert len(live) == 6
            assert {a[2] for a in p.evaluate("__log") if a[0] == "ask"} == {"low"}
            assert not any("evil" in u for u in p.img_requests)
        finally:
            c.close()


def test_an_empty_cs2_list_wins_at_once(browser, env, pics, monkeypatch, tmp_path):   # noqa: F811
    """There it can mean that a portrait was taken back: a wrong face never stays."""
    seed_cs2_hltv(monkeypatch, tmp_path, "vargo")
    c, p, release = opened(browser, env, first={"cs2": pack("cs2")}, sport="cs2")
    try:
        release("board")
        rows_in(p, "cs2")
        p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length")
        assert release("list", json.dumps(EMPTY)) == 1
        p.wait_for_function("!document.querySelectorAll('#hub-rows .v3f-img').length")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_unused_pictures_make_room_for_the_next_board(browser, env, pics):   # noqa: F811
    """Many boards opened in one visit: the pictures no row ever took do not stop the next board's from starting early."""
    c, p, release = opened(browser, env)
    try:
        got = p.evaluate("""async () => { const send = """ + SEND + """; const out = [];
            for (let k = 0; k < 8; k++) { const p = {}; for (let i = 1; i <= 96; i++) p['nfl:player:espn:' + (k * 100 + i)] = [`/img/p/nfl/${k * 100 + i}.webp?v=aa`, '', 'KC'];
              __log.length = 0; send({sport: 'nfl', pics: {p, n: {}, tn: {}}, now: true}); await 0; await 0; out.push(__log.filter(x => x[0] === 'ask').length); }
            return out; }""")
        assert got == [96] * 8
    finally:
        c.close()


def test_all_shares_the_page_between_its_sports(browser, env, pics):   # noqa: F811
    packs = {s: {"p": {f"{s}:player:espn:{i}": [f"/img/p/{s}/{i}.webp?v=aa", f"/img/t/{s}/kc.webp?v=bb", "KC"] for i in range(1, 91)}, "n": {}, "tn": {}}
             for s in ("nfl", "soccer", "tennis", "mlb")}
    c, p, release = opened(browser, env)
    try:
        p.evaluate("packs => { for (const s in packs) (" + SEND + ")({sport: s, pics: packs[s], now: true}); }", packs)
        asked = [a for a in p.evaluate("__log") if a[0] == "ask" and "/p/" in a[1]]
        assert [sum(f"/{s}/" in a[1] for a in asked) for s in packs] == [24, 24, 24, 24]
        assert sum(a[2] == "high" for a in asked) == 12
        p.evaluate("() => scoutFacesSettled")
    finally:
        c.close()


def test_settled_ends_on_failure_after_a_second_and_a_half_and_at_sign_out(browser, env, pics):   # noqa: F811
    x = pack("nba")
    c, p, release = opened(browser, env)
    try:
        p.route("**/img/p/nba/**", lambda r: r.abort())
        took = "async x => { const t = performance.now(); (" + SEND + ")(x); await scoutFacesSettled; return performance.now() - t; }"
        assert p.evaluate(took, {"sport": "nba", "pics": x, "now": True}) < 1000                          # every one failed: at once
        release("board")
        rows_in(p)
        p.wait_for_timeout(300)
        assert not p.evaluate("document.querySelectorAll('#hub-rows .v3f-img, #hub-rows .v3f-on').length")  # the monograms stay
    finally:
        c.close()
    c, p, release = opened(browser, env)
    try:
        p.route("**/img/p/nba/**", lambda r: None)                       # never answered
        assert 1400 < p.evaluate(took, {"sport": "nba", "pics": x, "now": True}) < 2500
        p.evaluate("delete window.scoutFirstPics")                       # the page drops them: signed out, or another member
        release("board")
        rows_in(p)
        p.wait_for_timeout(300)
        assert not p.evaluate("document.querySelectorAll('#hub-rows .v3f-img').length")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_an_empty_list_right_after_a_start_leaves_the_first_pictures(browser, env, pics):   # noqa: F811
    x = pack("nba")
    c, p, release = opened(browser, env, first={"nba": x})
    try:
        release("board")
        rows_in(p)
        p.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length")
        before = p.evaluate(ROWS)
        assert release("list", json.dumps(EMPTY)) == 1                   # what every reader but the first gets while it is built
        p.wait_for_timeout(500)
        assert p.evaluate(ROWS) == before
    finally:
        c.close()
