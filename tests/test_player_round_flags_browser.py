"""Round filters on the member map card, served locally with controlled historical scores."""
import pytest

import player_research
from offer_contracts import research_maps
from tests.test_upgrade_browser import browser, env, context, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import ns, SW, publish, offer  # noqa: F401
from tests.test_card_factors_browser import FLAGS


def _series(sport):
    val = sport == "valorant"
    counts = ([[18, 19], [24, 21], [26, 21], [18, 26], [None, 20]] if val else
              [[None, r] for r in (7, 8, 10, 11, None)])
    for i, pair in enumerate(counts):
        game = dict(date=f"2026-12-{12-i:02}", opponent=f"Team {i}", value=26+i,
                    maps=["Haven", "Summit"] if val else ["Lotus", "Coal"])
        more = {"v": [20, 6+i], "r": pair}
        if not val:
            more["m"] = ["Hardpoint", "Search & Destroy"]
        research_maps._add_segments(sport, game, [1, 2], more)
        yield game


@pytest.mark.parametrize("sport", ["valorant", "cod"])
def test_only_known_round_scores_enter_member_splits(browser, env, ns, monkeypatch, sport):
    for flag in (*FLAGS, "SCOUT_UI_V3", "SCOUT_RESEARCH_1220", SW[sport]):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    publish(ns, monkeypatch, sport, [offer(sport, "v1", player="Kaito", stat="kills", scope="maps1_2", line=28.5)])
    original = player_research.for_line

    def scores(srv, doc):
        result = original(srv, doc)
        if doc["record"]["sport"] == sport:
            result["series"] = list(_series(sport))
        return result

    monkeypatch.setattr(player_research, "for_line", scores)
    ctx = context(browser, env, PHONE)
    errors = []
    try:
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(env.url + "/") else r.abort())
        page = ctx.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("localStorage.setItem('scout-card-layout', '3')")
        page.goto(env.url + "/#/board?sport=" + sport)
        page.locator("#hub-rows tr[data-record]").filter(has_text="Kaito").locator(".h-player").first.click()
        log = page.locator(".v3s-log")
        # The saved five-row summary can render before the map-score response.
        # Keep the whole assertion, but wait for the enriched header before
        # opening the details so the response cannot replace an open table.
        log.locator("thead").filter(has_text="Flags").wait_for(state="attached")
        log.locator("summary").filter(has_text="5 results").click()
        assert log.locator("thead").inner_text().lower().count("flags") == 1
        assert "overtime" not in log.locator("thead").inner_text().lower()
        cells = log.locator("tbody td").all_text_contents()
        if sport == "valorant":
            assert "Long map · Overtime" in cells and "Long map · Overtime · Blowout" in cells
        else:
            assert "Long map" in cells and "Blowout" in cells and "Overtime" not in cells
        page.locator('[data-split-action="open"]').first.press("Enter")
        dialog = page.locator("dialog.v3s-modal[open]")
        dialog.wait_for()

        def pick(key, name, hint, side, expected):
            details = dialog.locator(f'[data-group="{key}"]')
            if not details.evaluate("el => el.open"):
                details.locator("summary").press("Enter")
            options = details.get_by_role("group", name=name, exact=True)
            assert options.evaluate("el => document.getElementById(el.getAttribute('aria-describedby')).textContent") == hint
            choice = options.locator(f'[data-value="{side}"]')
            choice.press("Enter")
            assert choice.get_attribute("aria-pressed") == "true"
            assert f"{expected} of 5" in dialog.locator("[data-split-count]").inner_text()

        val = sport == "valorant"
        pick("high_round", "Long map", "24+ rounds on a selected map" if val else
             "10+ rounds on a selected Search & Destroy map", "Yes", 3 if val else 2)
        if val:
            # A 24-round map is long, but it did not go to overtime.
            pick("overtime", "Overtime", "More than 24 rounds on a selected map", "No", 1)
        else:
            assert not dialog.locator('[data-group="overtime"]').count()
        dialog.locator('[data-split-action="reset"]').click()
        pick("blowout", "Blowout", "18 or fewer rounds on a selected map" if val else
             "7 or fewer rounds on a selected Search & Destroy map", "No", 2 if val else 3)
        no_h_scroll(page)
        dialog.locator('[data-split-action="apply"]').click()
        assert page.locator(".v3p-c2__bar").count() == (2 if val else 3)
        assert not errors
    finally:
        ctx.close()
