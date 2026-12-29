"""A CFB standard opens its independently verified alternate only inside the player card."""
from copy import deepcopy
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from offer_contracts import new_sports_prices as prices
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
import workspace_newsports as ns


def card_fixture(monkeypatch):
    for flag in ("SCOUT_NEWSPORT_MEMBER_CFB", "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setattr(ns, "inventory", lambda *_a, **_kw: ({"cfb"}, False))
    monkeypatch.setattr(ns, "_SNAP", {})
    now = int(time.time())
    seen, start, stop = (prices.iso(now+t) for t in (-5, 7200, 180))
    main = dict(event_id="cfb:prizepicks:101", player_id="cfb:prizepicks:202",
                player="Fixture Player", team="AA", opponent="BB", teams=["BB", "AA"],
                role="WR", match="BB @ AA", platform="prizepicks", sport="cfb", offer_id="700",
                scope="full_game", stat="rec_yds", label="Receiving Yards", start=start,
                revision="1"*64, observed_at=seen, variant="standard", line=25.5,
                sides={"over": {"multiplier": None}, "under": {"multiplier": None}})
    event, player = "cfb:espn:401", "cfb:espn:501"

    def log(o, pid, n):
        return dict(event_id=event, player_id=pid, stat=o["stat"], scope=o["scope"],
                    games=[[f"cfb:espn:{i}", prices.iso(now-86400*i), "CC", n+i] for i in range(1, 6)])

    rid = prices.rid(main)
    row = dict(offer=main, row_id=rid, quote=dict(fresh=True, observed_at=seen, evaluated_at=seen,
               expires_at=stop), no_forecast="stat_not_graded", link=dict(event_id=event),
               research_log=log(main, player, 22))
    extra = []
    wanted = []
    for i, (variant, stat, label, line) in enumerate((
        ("goblin", "rec", "Receptions", 1.5), ("demon", "rush_yds", "Rushing Yards", 5.5),
        ("demon", "rec", "Receptions", 7.5),
    )):
        # Same name, team and event in the last offer. Neither player ID agrees.
        o = dict(main, offer_id=str(701+i), stat=stat, label=label, line=line, variant=variant,
                 revision=str(2+i)*64, sides={"over": {"multiplier": None}})
        if i == 2:
            o["player_id"] = "cfb:prizepicks:303"
        compact = prices.pack(o)
        choices = [[variant, line, 1]]
        hist = log(o, player if i < 2 else "cfb:espn:502", i)
        proof = [prices.digest(["cfb", seen, compact, seen, stop, hist]), seen, stop, hist]
        extra.append([compact, [prices.seal(o, choices), choices], proof])
        wanted.append(prices.rid(o))
    block = dict(platform="prizepicks", sport="cfb", seen=seen, main={}, other=extra)
    source = dict(schema=ns.SCHEMA, built_at=seen, sport="cfb", rows=[row],
                  research_prices={"prizepicks": block}, feeds={"prizepicks": {"state": "ok", "at": seen}})
    with monkeypatch.context() as patch:
        patch.setattr(ns.remote, "call", lambda *a, **kw: (deepcopy(source), None))
        status, board = ns._build(None, "cfb")
    assert status == 200
    payload = json.loads(board)
    assert len(payload["records"]) == 4
    docs = {}
    for key in [rid, *wanted]:
        status, docs[key] = ns.line_doc(None, "cfb", "prizepicks", key, ns._SNAP["cfb"])
        assert status == 200 and ("pp_card_pair" in docs[key]["record"]) == (key != wanted[2])
    return board, docs, rid, wanted


@pytest.mark.parametrize("width", [320, 390])
def test_cfb_alternate_tap_stays_with_the_right_player(phone, monkeypatch, width):
    board, docs, rid, (easy, hard, other) = card_fixture(monkeypatch)
    requests = []

    def setup(page):
        page.add_init_script("Object.defineProperty(navigator,'connection',{value:{saveData:true}})")

        def serve(route):
            url = urlsplit(route.request.url)
            args = parse_qs(url.query)
            if args.get("sport") != ["cfb"]:
                return route.fallback()
            if url.path.endswith("/board"):
                return route.fulfill(status=200, body=board, content_type="application/json")
            key = args["id"][0]
            requests.append(key)
            route.fulfill(json=docs[key])
        page.route(re.compile(r"/api/upgrade/(?:line|board)[?]"), serve)

    p = phone(w=width, h=730, theme="dark", path="/#/board?sport=cfb", setup=setup, wait=None)
    prefix = "cfb|prizepicks|"
    primary = prefix + rid
    panel = p.locator("#hub-detail .v3p-more-lines")
    row = p.locator(f'#hub-rows [data-record="{primary}"] .h-player').first
    row.wait_for(timeout=12000)
    if width == 390:
        p.locator(".rx-book-list").tap()
        p.locator('dialog[open] .rx-book-menu [data-rid="prizepicks"]').tap()
        p.locator('#hub-platform [data-id="prizepicks"][aria-pressed="true"]').wait_for(state="attached")
        row.wait_for()
    assert p.locator("#hub-rows [data-record]").evaluate_all("els=>els.map(el=>el.dataset.record)") == [primary]
    row.tap()
    panel.locator("summary").tap()
    assert panel.locator('button[data-line-type="goblin"],button[data-line-type="demon"]').count() == 2
    assert not panel.locator(f'[data-id="{prefix+other}"]').count()
    assert panel.evaluate("el=>[el,...el.querySelectorAll('summary,button')].every(n=>n.scrollWidth<=n.clientWidth+1)")
    # A reused name and quote ID cannot rescue a response with a different canonical athlete.
    good = docs[easy]
    docs[easy] = deepcopy(good)
    docs[easy]["record"]["player"].update(id="cfb:espn:502", key="cfb:espn:502")
    panel.locator(f'[data-id="{prefix+easy}"]').tap()
    p.wait_for_function("!document.querySelector('.v3p-more-lines [aria-busy=true]')")
    assert easy in requests and p.locator("#hub-detail").get_attribute("data-id") == primary
    docs[easy] = good
    for key in (easy, hard):
        button = panel.locator(f'[data-id="{prefix+key}"]')
        button.tap()
        p.wait_for_function("id=>document.querySelector('#hub-detail').dataset.id===id", arg=prefix+key)
        assert p.locator("#hub-detail .h-card-head").evaluate("el=>el.__v3Card.row.player.id") == "cfb:espn:501"
        assert not p.locator('#hub-detail [data-hub="detail-add"]:enabled').count()
        assert other not in requests and not p.errors
    # A different-stat alternate must retain a direct path back to the standard.
    panel.locator(f'button[data-id="{primary}"][data-line-type="standard"]').tap()
    p.wait_for_function("id=>document.querySelector('#hub-detail').dataset.id===id", arg=primary)
    assert p.locator("#hub-detail .h-card-head").evaluate("el=>el.__v3Card.row.player.id") == "cfb:prizepicks:202"
    assert panel.locator(f'details[open] [aria-current="true"][data-id="{primary}"]').count() == 1
    p.locator('#hub-card [data-hub="card-close"]:visible').first.tap()
    row.wait_for()
    assert p.locator("#hub-rows [data-record]").evaluate_all("els=>els.map(el=>el.dataset.record)") == [primary]
    row.tap()
    panel.locator("summary").wait_for()
    assert p.locator("#hub-detail").get_attribute("data-id") == primary
    assert p.locator("#hub-detail .h-card-head").evaluate("el=>el.__v3Card.row.player.id") == "cfb:prizepicks:202"
    assert not p.errors
