"""Phone cards with one offered side retain research labels and the entire history strip."""
import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_iphone_welcome_member_browser import phone, settled  # noqa: F401
from tests.test_ui_next_draftkings_browser import dk  # noqa: F401
from tests.test_exchange_filters_1221_browser import choose


def _one_side(route):
    response = route.fetch()
    data = response.json()
    record = data["records"][0]
    record["history"] = {}
    record["scout"].update(side=None, grade=None, units=0, p_side=None, hold={"label": "Over only"})
    record["offer"]["under"].update(offered=False)
    data["records"] = [record]
    route.fulfill(response=response, json=data, headers={k: v for k, v in response.headers.items()
                  if k.lower() not in ("etag", "content-length", "content-encoding")})


@pytest.mark.parametrize("width", [320, 390, 430])
def test_iphone_one_side_no_history(phone, width):
    p = phone("/#/board?sport=nba", width=width,
              setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", _one_side))
    settled(p, "nba")
    row = p.locator("#hub-rows tr[data-record].h-nohits").first
    assert row.locator(".h-direction-options").inner_text() == "Over only"
    assert row.locator(".h-strip-cell:visible").count() == 5
    assert row.locator(".h-add").inner_text().lower() == "info"
    assert row.evaluate("""row=>{
      const rect=s=>row.querySelector(s).getBoundingClientRect();
      const strip=rect('.h-strip'), player=rect('.h-c-player'), side=rect('.h-direction-options');
      const edge=row.querySelector('.h-c-edge')?.getBoundingClientRect();
      return strip.width > row.clientWidth*.83 && player.right<=side.left+1 &&
        (!edge || !edge.width || edge.bottom <= strip.top+1);
    }""")
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize("width", [320, 390])
def test_iphone_reference_odds_keep_prices_and_labels(phone, dk, width):
    p = phone("/#/board?sport=nba", width=width)
    settled(p, "nba")
    choose(p, "draftkings")
    row = p.locator('#hub-rows tr[data-record*="draftkings"]:has(.h-reported-odds)').first
    row.wait_for(state="visible")
    assert "side not supplied" in p.locator("#hub-board-section").inner_text().lower()
    assert "-" in row.locator(".h-reported-odds").inner_text().replace("−", "-")
    assert p.locator(".rx-book-list").evaluate("""button=>[...button.querySelectorAll('b,span')]
        .every(el=>getComputedStyle(el).color===getComputedStyle(button).color)""")
    assert row.locator(".h-strip-cell:visible").count() == 5
    assert row.locator(".h-add").inner_text().lower() == "info"
    assert row.evaluate("""r=>{
      const rect=s=>r.querySelector(s).getBoundingClientRect();
      return rect('.h-strip').width > r.clientWidth*.83 &&
             rect('.h-c-player').right <= rect('.h-direction').left+1;
    }""")
    assert not p.errors
    no_h_scroll(p)
