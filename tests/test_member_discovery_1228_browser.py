"""First visit and subsequent player taps in WebKit, using only local pages and fixture offers."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_frame_1222_browser import APP, SAFARI, webkit  # noqa: F401
from tests.test_cards_1223_browser import record
from tests.test_edge_1224_browser import CARD, phone, tap  # noqa: F401
from tests.test_tour5_1225_browser import READY, SEE, press
from tests.test_upgrade_browser import env, no_h_scroll  # noqa: F401


def open_board(phone, monkeypatch, ua, width, *, first=False, basis="guide", reference=False, genie=True, clocks=False):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    monkeypatch.setenv("SCOUT_TOUR", "1")
    monkeypatch.setenv("SCOUT_GENIE", "1" if genie else "0")
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    clock = datetime.now(timezone.utc)
    def stamp(minutes):
        return (clock - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    scout = dict(units_model=0)
    if basis == "board":
        scout.update(stake_basis="board", stake_until=clock.timestamp() + 600)
    records = [
        record(11, "Test Guard", p=.66, scout=scout, offer=dict(seen_at=stamp(3.6 if clocks else 3))),
        record(11, "Test Guard", p=.65, app="underdog", scout=scout,
               offer=dict(offer_id="o11ud", seen_at=stamp(.2 if clocks else 2), over=dict(offered=True, payout=1.12), under=dict(offered=False))),
        record(12, "Other Guard", p=.58, scout=scout),
    ]
    monkeypatch.setattr("tests.test_cards_1223_browser.board", lambda: records)
    def card(route):
        query = parse_qs(urlsplit(route.request.url).query)
        chosen = next(r for r in records if r["offer"]["offer_id"] == query["id"][0])
        if clocks:
            detail = stamp(.5 if chosen["offer"]["platform"] == "prizepicks" else 4)
            chosen = dict(chosen, offer=dict(chosen["offer"], seen_at=detail))
        # The board and the older player document have independent clocks.
        books = [dict(r["offer"], row_id=r["offer"]["offer_id"], line_type="standard",
                      seen_at=stamp(12), over=dict(offered=True), under=dict(offered=True)) for r in records[:2]]
        quotes = [dict(platform="fanduel", label="FanDuel", line=23.5, seen_at=stamp(6),
                       over=dict(offered=True, price=1.91, price_format="decimal"),
                       under=dict(offered=True, price=1.85, price_format="decimal"))] if reference else []
        return route.fulfill(json=dict(record=chosen, books=books, history={}, sports_card={"quotes": quotes},
                                       market=dict(available=False, reason="No market price at this exact line.")))
    def setup(p):
        if clocks:
            p.clock.set_fixed_time(clock)
        p.route("**/api/upgrade/line?*", card)
        p.route("**/api/upgrade/market-edge?*", lambda r: r.fulfill(json={"rows": {}, "props": {}}))
    p = phone((ua, width, 780), setup=setup, tour=first)
    return p, records, stamp


@pytest.mark.parametrize("ua,width", [(APP, 320), (SAFARI, 390)], ids=["app-320", "site-390"])
def test_selected_clock_follows_the_actionable_offer_on_switch(phone, monkeypatch, ua, width):
    p, records, stamp = open_board(phone, monkeypatch, ua, width, clocks=True)
    tap(p, CARD + " .h-compare")
    pane = p.locator('#hub-detail[data-v3tab="lines"]')
    rows = pane.locator('.h-line-shop [data-hub="detail-line"]')
    rows.first.wait_for()
    for i, expected in enumerate(("3 min ago", "just now")):
        if i:
            rows.locator('xpath=self::*[@aria-pressed="false"]').first.tap()
        offer = records[i]["offer"]
        selected = rows.locator('xpath=self::*[@aria-pressed="true"]').locator('xpath=ancestor::tr')
        p.wait_for_function("""name => document.querySelector('#hub-detail .v3p-lmeta span')
            ?.textContent.startsWith(name)""", arg=offer["platform_label"])
        label = pane.locator('.v3p-lmeta span').first.inner_text()
        assert label == offer["platform_label"] + " · checked " + expected
        seen = selected.locator('td').last
        assert seen.get_attribute("title") == offer["seen_at"]
        assert seen.inner_text().lower().replace("3m ago", "3 min ago") == expected
        # Both readings remain intact. Neither clock can renew the other.
        assert pane.locator(':scope > .h-card-head').evaluate("""head => {
            const c=head.__v3Card;return [c.row.offer.seen_at,c.doc.record.offer.seen_at];
        }""") == [offer["seen_at"], stamp(.5 if not i else 4)]
    # A repaint alone can cross a minute. The existing table keeps each
    # original timestamp and counts forward on the same clock as the header.
    p.clock.set_fixed_time(datetime.fromisoformat(stamp(-1)))
    pane.evaluate("box => box.__paint()")
    p.wait_for_function("""() => document.querySelector('#hub-detail .v3p-lmeta span')
        ?.textContent.endsWith('checked 1 min ago')""")
    for label, expected in (("Underdog", 1), ("PrizePicks", 4)):
        seen = rows.locator('xpath=ancestor::tr').filter(has_text=label).locator('td').last
        assert seen.inner_text() == (f"{expected}m ago" if width == 320 else f"{expected} min ago")
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize("ua,width,reference", [(APP, 320, False), (SAFARI, 390, False), (APP, 390, True), (SAFARI, 320, True)],
                         ids=["app-320", "site-390", "app-390-extra", "site-320-extra"])
def test_prices_open_at_the_selectable_lines_and_keep_the_offer_clock(phone, monkeypatch, ua, width, reference):
    p, records, stamp = open_board(phone, monkeypatch, ua, width, reference=reference)
    tap(p, CARD + " .h-compare")
    pane = p.locator('#hub-detail[data-v3tab="lines"] #hub-card-body')
    rows = pane.locator('.h-line-shop [data-hub="detail-line"]')
    rows.first.wait_for()
    assert rows.count() == 2 and pane.locator('table').first.locator('[data-hub="detail-line"]').count() == 2
    assert "No market estimate for this exact line." in pane.inner_text()
    for rec in records[:2]:
        o = rec["offer"]
        row = rows.locator('xpath=ancestor::tr').filter(has_text=o["platform_label"])
        assert row.locator('td').last.get_attribute("title") == o["seen_at"]
        if o["platform"] == "underdog":
            assert "1.12" in row.inner_text() and "Not offered" in row.inner_text()
    assert not pane.locator('time[datetime="' + stamp(12) + '"]').count()
    more = pane.locator('details.h-price-references')
    if reference:
        assert more.count() == 1 and not more.locator('table').is_visible()
        more.locator('summary').tap()
        assert more.locator('tbody tr').count() == 1
        assert "FanDuel" in more.inner_text() and "1.91" in more.inner_text()
        assert more.locator('time').get_attribute('datetime') == stamp(6)
        assert not more.locator('button').count()
        more.locator('summary').tap()
    else:
        assert not more.count() and not pane.locator('.h-odds-table').count()
    other = rows.locator('xpath=self::*[@aria-pressed="false"]').first
    target = other.get_attribute("data-id")
    other.tap()
    p.wait_for_selector('#hub-detail[data-id="' + target + '"] [data-hub="detail-line"][aria-pressed="true"][data-id="' + target + '"]')
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize("ua,width,basis,genie", [(APP, 320, "board", False), (SAFARI, 390, "guide", True),
                                                  (APP, 390, "guide", True), (SAFARI, 320, "board", False)],
                         ids=["app-320", "site-390", "app-390", "site-320"])
def test_tour_and_accessible_amount_match_the_read(phone, monkeypatch, ua, width, basis, genie):
    p, _, _ = open_board(phone, monkeypatch, ua, width, first=True, basis=basis, genie=genie)
    p.wait_for_function(READY % "sports")
    press(p, "next")
    p.wait_for_function(READY % "read")
    read = p.evaluate(SEE)
    source = "Board stake" if basis == "board" else "Grade guide"
    assert "0.5U the " + source.lower() + " (sport model 0U)" in read["body"], read
    press(p, "next")
    p.wait_for_function(READY % "open")
    p.wait_for_function("document.getElementById('sc-tour-b').innerText.includes('compare apps in Lines')")
    said = p.evaluate(SEE)
    assert source.lower() in said["body"] and ("Ask Genie" in said["body"]) == genie, said
    assert "compare apps in Lines" in said["body"]
    if "Matchup" in said["body"]:
        assert p.locator('#hub-detail [data-v3p-tab="matchup"]').count()
    stake = p.locator('#hub-decision .h-dec-stake')
    assert stake.text_content() == source + " 0.5U"
    assert stake.get_attribute("title") == source + ". The sport model assigned 0U."
    assert p.locator('#hub-decision .v3p-sk span').inner_text().lower() == ("board" if basis == "board" else "guide")
    assert p.locator('#hub-decision .v3p-sk b').text_content() == "0.5U"
    for step in (read, said):
        assert len(step["body"].split()) <= 20 and not step["cut"] and not step["lost"] and step["inner"] <= 0
    if ua == SAFARI and width == 390:
        # The short landscape strip must also work when turning on step 3,
        # with no change to the active card or additional tour tap.
        initial = p.viewport_size
        p.set_viewport_size({"width": 667, "height": 375})
        p.locator(".sc-tour__card[data-low] .sc-tour__tools").wait_for(state="attached")
        p.locator(".sc-tour__tools").wait_for(state="hidden")
        compact = p.evaluate(SEE)
        assert source.lower() in compact["body"] and compact["inner"] <= 0
        assert "compare apps" not in compact["body"] and compact["n"] == said["n"]
        p.set_viewport_size(initial)
        p.locator(".sc-tour__tools").wait_for(state="visible")
        assert p.evaluate(SEE)["body"] == said["body"]
    no_h_scroll(p)
    assert not p.errors


def test_build_notice_tracks_the_selected_apps_sports(webkit):
    p = webkit.new_page(viewport={"width": 320, "height": 700})
    try:
        p.set_content('<dialog></dialog>')
        p.evaluate("window.ScoutMetrics = {pick: () => 'over', chance: () => .6}")
        p.add_script_tag(path=str(Path(__file__).resolve().parents[1] / "web/v3/research-build.js"))
        p.evaluate("""() => {
          const dlg = document.querySelector('dialog');
          const build = ScoutResearchBuild.create({
            dlg, env: {H: {book:'prizepicks'}, C: {serverNow:Date.now}, R: {me: {features: {view_build:['cs2','nba']}}}},
            unavailable:()=>false, category:()=>'standard', spName:x=>x, e:x=>x,
            button:(key,label,id)=>'<button data-rx="'+key+'" data-rid="'+id+'">'+label+'</button>',
            openSheet:(title,footer)=>{dlg.innerHTML=title+footer;dlg.showModal();}
          });
          const offer = (sport,platform)=>({sport,offer:{offer_id:'x',revision:'r',line:2.5,platform},scout:{read_rev:'a'}});
          build.open('board','Props',[offer('nba','prizepicks'),offer('cs2','underdog')]);
        }""")
        label = p.locator(".rx-pool-detail")
        assert "AWPer" not in label.inner_text()
        p.locator('[data-rid="underdog"]').click()
        assert "Excludes AWPer headshots." in label.inner_text()
        p.locator('[data-rid="prizepicks"]').click()
        assert "AWPer" not in label.inner_text()
    finally:
        p.close()
