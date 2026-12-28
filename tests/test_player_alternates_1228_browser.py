"""The open card routes real alternate offers without changing the board or the player's scroll."""
from copy import deepcopy
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

import workspace_listings as listings
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests import test_fantasy_parts_view_1226 as sample
from tests.test_market_ladders_1226 import slate, doc
from tests.test_line_ladder_1226_browser import shot


def open_player(phone, monkeypatch, width, *, save_data=False):
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setattr(listings, "pulled_on", lambda: False)
    now = int(time.time())
    monkeypatch.setattr(sample, "NOW", now)
    view = listings.build("nba", None, slate(), now)
    main, = json.loads(view["body"])["records"]
    primary = main["offer"]["offer_id"]
    first = doc(view, primary)
    docs = {q["offer_id"]: doc(view, q["offer_id"]) for q in first["price_ladder"]}
    docs[primary] = first
    rows = [main]
    choices = first["price_ladder"]
    for n in range(16):
        # Distinct single-stat leads with no standard price or own history.
        # Never reuse the fantasy score's full-game log for this half.
        source = deepcopy(docs[choices[0 if n % 2 == 0 else 2]["offer_id"]])
        r = source["record"]
        rid = "alt-" + str(n)
        r["offer"].update(offer_id=rid, revision="own-revision-" + str(n))
        r["market"].update(stat=f"prop_{n:02d}", stat_label=f"Player stat {n}",
                           period="first_half", period_label="First half")
        r["key"] = "player-stat-" + str(n)
        r["history"] = dict.fromkeys(("l5", "l10", "l20", "avg", "recent"))
        r.pop("point_estimate", None)
        source["history"] = dict(scope="first_half", scope_label="First half", series=[])
        for k in ("price_ladder", "primary_offer_id", "primary_line", "primary_over", "primary_under"):
            source.pop(k, None)
        if n == 9:
            r["player"]["id"] = "other-player"
        if n == 10:
            r["event"]["id"] = "other-match"
        if n == 11:
            r["offer"]["platform"] = "underdog"
        if n == 12:
            r["stale"] = True
        if n == 13:
            r["inventory_until"] = now - 1
        if n == 14:
            r["offer"]["over"]["offered"] = False
        if n == 15:
            r["market"]["line_type"] = "unsupported"
        rows.append(deepcopy(r))
        docs[rid] = source
    board = board_of(rows, sport="nba", board_at=stamp(now))
    requests = []

    def setup(p):
        if save_data:
            # Isolate one selection from the separate background read of nearby props.
            p.add_init_script("Object.defineProperty(navigator,'connection',{value:{saveData:true}})")

        def serve(route):
            url = urlsplit(route.request.url)
            args = parse_qs(url.query)
            if args.get("sport") != ["nba"]:
                return route.fallback()
            if url.path.endswith("/board"):
                return route.fulfill(status=200, body=board, content_type="application/json")
            rid = args["id"][0]
            requests.append(rid)
            if rid not in docs:
                return route.fulfill(status=404, json={})
            route.fulfill(json=docs[rid])
        p.route(re.compile(r"/api/upgrade/(?:line|board)[?]"), serve)

    page = phone(w=width, h=730, theme="dark" if width == 390 else "light",
                 path="/#/board?sport=nba", setup=setup, wait=None)
    original = "nba|prizepicks|" + primary
    page.locator(f'#hub-rows [data-record="{original}"] .h-player').first.click(timeout=15000)
    panel = page.locator("#hub-detail .v3p-more-lines")
    panel.locator("summary").wait_for(timeout=7000)
    page.wait_for_load_state("networkidle", timeout=7500)
    return page, panel, docs, requests, original


def assert_heading_contrast(hint):
    # Paint the actual CSS layers, including translucent color-mix fills, to
    # compute contrast against the card in each tested theme.
    ratios = hint.evaluate("""el => {
      const ctx=document.createElement('canvas').getContext('2d');
      const luminance=()=>{
        const rgb=Array.from(ctx.getImageData(0,0,1,1).data).slice(0,3).map(channel=>{
          const v=channel/255;
          return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;
        });
        return .2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2];
      };
      return ['b','small'].map(tag=>{
        const text=el.querySelector('span:not(.pg-book-logo) '+tag), layers=[];
        for(let n=text;n;n=n.parentElement)layers.unshift(getComputedStyle(n));
        ctx.fillStyle='white';ctx.fillRect(0,0,1,1);
        for (const s of layers){ctx.fillStyle=s.backgroundColor;ctx.fillRect(0,0,1,1);}
        const bg=luminance();
        ctx.fillStyle=getComputedStyle(text).color;
        ctx.globalAlpha=layers.reduce((v,s)=>v*Number(s.opacity),1);
        ctx.fillRect(0,0,1,1);ctx.globalAlpha=1;
        const fg=luminance();
        return (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05);
      });
    }""")
    print("PrizePicks heading and legend", ratios)
    assert min(ratios) >= 4.5


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_alternates_open_in_place_on_the_current_player(phone, monkeypatch, width):
    p, panel, docs, requests, original = open_player(phone, monkeypatch, width)
    hint = panel.locator("summary")
    assert_heading_contrast(hint)
    assert "Goblin · Easier" in hint.inner_text() and "Demon · Harder" in hint.inner_text()
    assert "Goblin · Easier" in p.locator(".v3p-ladder summary").inner_text()
    hint.tap()
    p.wait_for_timeout(140)
    assert_heading_contrast(hint)
    shot(p, width, "more")
    assert panel.locator("button").count() == 9
    assert panel.evaluate("el=>[el,...el.querySelectorAll('summary,button')].every(n=>n.scrollWidth<=n.clientWidth+1)")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.evaluate("window.firstHead = document.querySelector('#hub-detail > .h-card-head')")
    for n, side, how in ((7, "under", "Demon · Harder"), (8, "over", "Goblin · Easier")):
        rid = "alt-" + str(n)
        pick = panel.get_by_role("button", name=re.compile(f"Player stat {n}, First half, {how}, {side.title()} "))
        pick.evaluate("el=>{el.scrollIntoView({block:'center', behavior:'instant'});el.focus({preventScroll:true})}")
        p.wait_for_timeout(150)
        y = pick.bounding_box()["y"]
        rail = panel.locator(".v3p-more-lines__rows")
        before = rail.evaluate("el=>el.scrollTop")
        assert before > 0
        if n == 7:
            pick.press("Enter")
        else:
            pick.tap()
        wanted = "nba|prizepicks|" + rid
        p.wait_for_function("key => document.querySelector('#hub-detail').dataset.id===key", arg=wanted, timeout=6000)
        p.wait_for_timeout(220)
        current = panel.locator("details[open] [aria-current]")
        assert current.get_attribute("data-id") == wanted
        assert abs(y - current.bounding_box()["y"]) <= 3
        assert abs(rail.evaluate("el=>el.scrollTop") - before) <= 2
        assert p.evaluate("window.firstHead===document.querySelector('#hub-detail > .h-card-head')")
        assert p.locator("#hub-detail").get_attribute("data-v3side") == side
        if n == 7:
            assert current.evaluate("n=>n===document.activeElement")
        assert not p.locator('#hub-detail [data-hub="detail-add"]:enabled').count()
        assert rid in requests and not p.errors
        shot(p, width, f"alternate-{n}")


def test_changed_answer_keeps_current_card_and_never_transfers_a_quote(phone, monkeypatch):
    p, panel, docs, requests, original = open_player(phone, monkeypatch, 390, save_data=True)
    panel.locator("summary").click()
    pick = panel.locator('[data-id="nba|prizepicks|alt-0"]')
    template = deepcopy(docs["alt-0"])
    for path, value in (
        (("offer", "line"), 123.5), (("offer", "revision"), "replacement"), (("offer", "platform"), "underdog"),
        (("player", "id"), "other"), (("event", "id"), "other"), (("market", "period"), "full_game"),
        (("market", "stat"), "another"), (("market", "line_type"), "demon"), (("stale",), True),
        (("event", "status"), "cancelled"), (("event", "lock_utc"), stamp(time.time()-5)),
        (("offer", "expires_at"), stamp(time.time()-10)), (("inventory_until",), time.time()-10),
        (("offer", "over"), {"offered": False}), (("offer", "over"), {"offered": True, "payout": 3.}),
        (("slip_ok",), True), (("offer", "status"), "suspended"),
    ):
        answer = docs["alt-0"] = deepcopy(template)
        target = answer["record"]
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        count = requests.count("alt-0")
        pick.click()
        p.wait_for_function("!document.querySelector('.v3p-more-lines [aria-busy=true]')")
        assert requests.count("alt-0") == count + 1, path
        assert p.locator("#hub-detail").get_attribute("data-id") == original, path
        assert panel.locator("details[open]").count() == 1 and not p.errors


def test_clock_crosses_expiry_during_the_line_request(phone, monkeypatch):
    p, panel, docs, requests, original = open_player(phone, monkeypatch, 390, save_data=True)
    panel.locator("summary").click()
    pick = panel.locator('[data-id="nba|prizepicks|alt-0"]')
    stopped = []
    p.route(re.compile(r"/line\?.*id=alt-0$"), lambda route: stopped.append(route))
    pick.click()
    p.wait_for_function("!!document.querySelector('.v3p-more-lines [aria-busy=true]')")
    assert len(stopped) == 1
    end = docs["alt-0"]["record"]["inventory_until"] * 1000
    p.evaluate("now => { window.scoutNow = () => now; }", end)
    stopped[0].fulfill(json=docs["alt-0"])
    p.wait_for_function("!document.querySelector('.v3p-more-lines [aria-busy=true]')")
    assert p.locator("#hub-detail").get_attribute("data-id") == original
    assert not p.errors


def test_both_player_shortcuts_require_the_same_fresh_alternate(phone, monkeypatch):
    p, _, docs, requests, original = open_player(phone, monkeypatch, 1280, save_data=True)
    for rail in (".h-player-markets", ".rx-markets"):
        links = p.locator(f'#hub-detail {rail} [data-hub="player-market"]')
        keys = links.evaluate_all("els=>els.map(e=>e.dataset.id)")
        assert original in keys
        assert {k.rsplit("|", 1)[1] for k in keys if "alt-" in k} == {f"alt-{i}" for i in range(9)}
    # Delay the ordinary shortcut past its 250ms skeleton threshold. A
    # mismatched player on return must never dislodge the current card.
    stopped = []
    p.route(re.compile(r"/line\?.*id=alt-3$"), lambda route: stopped.append(route))
    p.locator('#hub-detail .rx-markets [data-id="nba|prizepicks|alt-3"]').click()
    p.wait_for_timeout(350)
    assert len(stopped) == 1 and p.locator("#hub-detail").get_attribute("data-id") == original
    changed = deepcopy(docs["alt-3"])
    changed["record"]["player"]["id"] = "replacement"
    stopped[0].fulfill(json=changed)
    p.wait_for_function("!document.querySelector('.rx-markets [aria-busy=true]')")
    assert p.locator("#hub-detail").get_attribute("data-id") == original
    # The deadline is inclusive even if the page has not repainted yet.
    p.evaluate("now=>{const fixed=Date.now()+now-window.scoutNow();Date.now=()=>fixed;}",
               docs["alt-4"]["record"]["inventory_until"] * 1000)
    p.locator('#hub-detail .h-player-markets [data-id="nba|prizepicks|alt-4"]').click()
    p.wait_for_timeout(300)
    assert "alt-4" not in requests and p.locator("#hub-detail").get_attribute("data-id") == original
    assert not p.errors
