"""Keep the same comparison under a member's finger as an NHL period log expires."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import server
import workspace_api as api
import workspace_newsports as web
from offer_contracts import new_sports_prices as prices, nhl_period
from sports.new_sports import member_research
from sports.tests.test_pp_nhl_period_research_1226 import attach, offer, setup
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of
from tests.test_new_sports_prices_1226_web import fixture


def documents(directory, mp, cuts):
    """Real worker renewal and member serializers. Leave 20s on the history clock."""
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        mp.setenv(name, "1")
    mp.setenv("SCOUT_WEB_HEADROOM", "0")
    for key, val in (("_RESULTS", {}), ("_RES_BYTES", [0., 0.]), ("_INFLIGHT", {}), ("_SWEPT", [0.])):
        mp.setattr(server, key, val)
    mp.setattr(web, "_SNAP", {})
    mp.setattr(api, "pools_due", lambda: None)
    doc, _, _, now = fixture(mp)
    mp.setattr(web, "time", SimpleNamespace(time=lambda: now))
    block = doc["research_prices"][prices.PP]
    built = datetime.fromisoformat(doc["built_at"])
    checked = built - timedelta(seconds=160)
    seen, start = prices.iso(checked.timestamp()-1), prices.iso(now+3000)
    setup(directory, mp)
    events, players = member_research.discover.load()
    events[0].update(observed_at=seen, start=start)
    players[0]["observed_at"] = seen
    old = [offer(stat, start=start, observed_at=seen) for stat in nhl_period.LABELS]
    prior = attach(directory, old, now=checked)
    fresh = [dict(o, observed_at=block["seen"]) for o in old]
    response = attach(None, fresh, now=built, previous=prior)
    if cuts > 2:
        for compact, menu, proof in response["research_prices"][prices.PP]["other"]:
            menu[1].extend([["demon", n + .5, 1] for n in range(2, cuts)])
            menu[0] = prices.seal(prices.unpack("nhl", block["seen"], compact), menu[1])
    block["other"].extend(response["research_prices"][prices.PP]["other"])
    snap = web.snapshot(server, "nhl")
    cards = {key: web.line_doc(server, "nhl", app, key, snap=snap)[1] for app, key in snap["index"]}
    return json.loads(snap["body"]), cards, int(snap["history_until"] * 1000), int(now * 1000)


@pytest.mark.parametrize("width,height,fold,cuts", [(320, 590, False, 2), (390, 763, True, 2),
                                                    (440, 918, False, 2), (390, 763, False, 16)])
def test_renewed_period_comparison_holds_position(phone, tmp_path, monkeypatch, width, height, fold, cuts):
    with monkeypatch.context() as mp:
        board, docs, end, now = documents(tmp_path / "nhl", mp, cuts)
    # The fixture owns the clock, including the /me response sent on app resume.
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, timestamp=None: "")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    hits = []

    def serve(page):
        page.add_init_script("""
          let t = %d;
          Date.now = () => t;
          window.tickTo = at => {
            t += at - window.scoutNow();
            document.dispatchEvent(new Event('visibilitychange'));
          };
        """ % now)

        def route(call):
            url = urlsplit(call.request.url)
            if url.hostname not in ("127.0.0.1", "localhost"):
                return call.abort()
            args = parse_qs(url.query)
            sport = args.get("sport", ["cs2"])[0]
            if url.path == "/api/upgrade/me":
                res = call.fetch()
                me = res.json()
                me["sports"] = {"nhl": True}
                me["features"]["new_sports"] = {"nhl": "NHL"}
                return call.fulfill(response=res, json=me)
            if url.path in ("/api/upgrade/board-first", "/api/upgrade/lines"):
                return call.fulfill(status=404, json={})
            if url.path == "/api/upgrade/board":
                hits.append("board")
                if sport == "nhl":
                    return call.fulfill(json=board)
                return call.fulfill(content_type="application/json", body=board_of([], sport=sport))
            if url.path == "/api/upgrade/line" and sport == "nhl":
                rid = args["id"][0]
                hits.append(rid)
                return call.fulfill(json=docs[rid])
            if url.path.startswith("/img/"):
                return call.fulfill(json={"p": {}, "n": {}, "tn": {}})
            return call.fallback()

        page.route("**/*", route)

    p = phone("/#/board?sport=all", w=width, h=height, setup=serve, wait="#u-hub")
    card = p.locator('#hub-rows>tr[data-record^="nhl|prizepicks|"]').filter(has_text="Fixture Player").first
    # Mixed boards start on standard lines. Open the verified goblin
    # comparison through the same filter a member uses.
    alt = p.locator('.rx-markets-nav [data-rx="include-alts"]')
    alt.wait_for(timeout=8000)
    assert not card.is_visible()
    alt.tap()
    card.wait_for(timeout=8000)
    key = card.get_attribute("data-record")
    rid = key.split("|")[-1]
    assert docs[rid]["record"]["market"]["period"] == "first_period"
    for selector in (".h-player", ".pc-name", ".h-c-player"):
        name = card.locator(selector).first
        if name.is_visible():
            name.tap()
            break
    else:
        card.tap()
    label = p.locator("#hub-detail .v3p-ladder summary").first
    label.wait_for(timeout=8000)
    p.wait_for_load_state("networkidle", timeout=8000)
    if fold:
        label.tap()
    label.evaluate("""s => {
      s.closest('.v3p-ladder').scrollIntoView({block:'center',behavior:'instant'});
      s.focus({preventScroll:true});
    }""")
    p.wait_for_timeout(110)
    if cuts > 2:
        strip = p.locator("#hub-detail .v3p-ladder__rows")
        strip.evaluate("el => {el.scrollTop = 340}")
        p.wait_for_timeout(100)
        def visible_line():
            return strip.evaluate("""el => {
              const box = el.getBoundingClientRect();
              const row = document.elementFromPoint(box.x+12, box.y+17).closest('.v3p-ladder__rung');
              return [el.scrollTop, row && row.querySelector('b').innerText];
            }""")
        position = visible_line()
        assert position[0] > 300 and position[1]
    rect = label.bounding_box()
    x, y = rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2
    count = hits.count("board")
    for offset in (-1, 0, 1):
        p.evaluate("at => tickTo(at)", end + offset)
        p.wait_for_timeout(120)
        assert p.evaluate("scoutNow()") == end + offset
        assert abs(label.bounding_box()["y"] - rect["y"]) <= 2
        assert label.evaluate("""(s, pos) => s === document.activeElement &&
          document.elementFromPoint(...pos).closest('summary') === s""", [x, y])
        assert label.evaluate("s=>s.parentNode.open") != fold
        assert p.locator("#hub-detail .v3p-ladder__rung").count() == cuts
        assert p.locator("#hub-detail .v3p-ladder__dots i").count() == (cuts if offset < 0 else 0)
        if cuts > 2:
            assert visible_line() == position
        assert p.locator("#hub-detail [data-ladder-id]").get_attribute("data-ladder-id") == key
        assert not p.locator('#hub-detail button[data-hub="detail-add"]:enabled').count()
        assert hits.count("board") == count and hits.count(rid) == 1
    p.touchscreen.tap(x, y)
    p.wait_for_timeout(120)
    assert label.evaluate("s=>s.parentNode.open") == fold
    assert p.locator("#hub-detail [data-ladder-id]").get_attribute("data-ladder-id") == key
    assert not p.errors
