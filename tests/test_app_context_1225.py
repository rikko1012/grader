"""Follow the extra action in each study, including the exact offer and Back."""
import json
import re

import pytest

from tests.test_app_tour_1223 import env, kit, phone, sells, site  # noqa: F401


def open_study(phone, sport):
    make, show = phone
    p = show(make((393, 852), shell="apple", direct=True))
    if sport != "nba":
        p.locator(f"#cover [data-id={sport}]").tap()
    p.locator("#cover .sample").tap()
    return p, json.loads(p.locator("#pg-tour-data").text_content())


def back(p, target):
    p.go_back()
    p.wait_for_selector(target)


def edit_build(p, site, change):
    def alter(route):
        response = route.fetch()
        html = response.body().decode()
        part = re.search(r'id="pg-tour-data">(.*?)</script>', html, re.S)
        data = json.loads(part[1])
        for m in data["modes"]:
            for leg in m["legs"]:
                change(leg, data["props"]["nba"])
        payload = json.dumps(data).replace("</", r"<\/")
        route.fulfill(response=response, body=html[:part.start(1)] + payload + html[part.end(1):])
    p.route(site.base + "/", alter)


def test_chart_window_survives_the_build_and_reload(phone, sells):
    p, _ = open_study(phone, "nba")
    p.locator("#cover [data-act=games][data-id='5']").tap()
    p.locator(".continue-study").tap()
    back(p, "#cover .return:focus")
    assert p.locator("#cover .lines [aria-pressed=true]").get_attribute("data-id") == "5"
    p.reload()
    assert p.locator("#cover .game").count() == 5


def test_irving_build_remembers_the_actual_leg_and_rejects_a_changed_offer(phone, site, sells):
    p, data = open_study(phone, "nba")
    nba = data["props"]["nba"]
    p.locator(".continue-study").tap()
    mode = next(m for m in data["modes"] if m["id"] == p.evaluate("history.state.pgTour.mode"))
    selected = p.locator("#slip [data-act=leg][aria-expanded=true]")
    recorded = mode["legs"][int(selected.get_attribute("data-id"))]
    offer = next(l for l in nba["lines"] if l["app"] == mode["app"])
    assert mode["app"] == "prizepicks"
    assert all(recorded[k] == nba[k] for k in ("name", "team", "sport", "stat", "per"))
    assert all(recorded[k] == offer[k] for k in ("line", "side", "p", "g"))
    other = p.locator("#slip [data-act=leg][aria-expanded=false]").first
    index = other.get_attribute("data-id")
    other.tap()
    p.locator("#skip").tap()
    assert p.locator(".ticket-who b").all_text_contents() == [l["name"] for l in mode["legs"]]
    back(p, "#slip [data-act=leg]")
    assert selected.get_attribute("data-id") == index
    p.reload()
    assert selected.get_attribute("data-id") == index
    selected.tap()
    p.reload()
    assert not selected.count()
    p.locator(f"#slip [data-act=leg][data-id='{index}']").tap()
    edit_build(p, site, lambda leg, _: leg.update(line=leg["line"] + 1))
    p.reload()
    assert not selected.count()


def test_offer_on_a_different_match_cannot_open_the_studied_build(phone, site, sells):
    p, _ = open_study(phone, "nba")
    edit_build(p, site, lambda leg, nba: leg.update(match="Elsewhere") if leg["name"] == nba["name"] else None)
    p.reload()
    p.locator(".continue-study").tap()
    assert p.locator(".sports [aria-pressed=true]").get_attribute("data-id") == "nba"
    p.locator("#skip").tap()
    assert p.locator(".study-snapshot[data-sport=nba]").is_visible()
    assert not p.locator(".replay-ticket").count()


@pytest.mark.parametrize("sport,book", [("nfl", "prizepicks"), ("cs2", "underdog")])
def test_selected_offer_reaches_the_right_action_and_plan(phone, sells, sport, book):
    p, data = open_study(phone, sport)
    prop = data["props"][sport]
    offer = next(l for l in prop["lines"] if l["app"] == book)
    selector = f"#cover .inspect [data-id={book}]"
    p.locator(selector).tap()
    if sport == "cs2":
        p.locator("#cover [data-act=rival][data-id='4']").tap()
    p.locator("#skip").tap()
    chosen = p.locator(f".study-snapshot[data-sport={sport}] .snapshot-offer[data-chosen]")
    assert chosen.locator("b").inner_text() == next(a[1] for a in data["apps"] if a[0] == book)
    assert chosen.locator("span").first.inner_text() == f'{offer["side"].title()} {offer["line"]:.1f}'
    assert chosen.locator("strong").inner_text() == f'{offer["p"]:.1f}%'
    assert chosen.locator(".g").text_content() == offer["g"]
    p.locator("#signin").tap()
    p.wait_for_selector("#in-title:focus")
    back(p, ".study-snapshot")
    assert chosen.is_visible()
    back(p, "#cover .return:focus")
    p.locator(".continue-study").tap()
    if sport == "nfl":
        assert p.locator("#rails [aria-pressed=true]").get_attribute("data-id") == book
    else:
        assert p.locator(".sports [aria-pressed=true]").get_attribute("data-id") == sport
        p.locator(".sports [data-id=nfl]").tap()
        p.locator("#dock [data-act=next]").tap()
        back(p, ".sports")
        assert p.locator(".sports [aria-pressed=true]").get_attribute("data-id") == "nfl"
    back(p, "#cover .return:focus")
    assert p.locator(selector).get_attribute("aria-pressed") == "true"
    if sport == "cs2":
        assert p.locator("[data-act=rival][aria-pressed=true]").get_attribute("data-id") == "4"
    assert not p.context.away and not p.evaluate("__sent.some(([k,m]) => k==='buy' && m.action!=='prices')")
