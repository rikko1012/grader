"""Member batch identity, overlaps and persisted player limits on real local UI."""

# ruff: noqa: F811  # pytest injects the imported browser and env fixtures by name.
from urllib.parse import parse_qs, urlparse

import pytest

from tests.test_autobuild_saved_status_browser import GEN_DONE, generate, shot, state
from tests.test_ui_v3_browser import DESK, PHONE, v3_page
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("size,theme", [(PHONE, "dark"), (DESK, "light")], ids=["phone", "desktop"])
def test_batch_overlap_counts_real_slips_and_strict_player_mode(browser, env, monkeypatch, size, theme):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, theme)
    try:
        studio = generate(p, env, slips=4)
        p.locator('#hub-generated .h-batch-about > summary').click()                            # launch 2.11: what explains a batch is behind one line
        address = p.locator("#hub-generated .h-batch-coverage")
        header = address.locator("summary")
        assert "Batch overlap" in header.inner_text()
        header.focus()
        header.press("Enter")
        groups = {}
        for i, s in enumerate(studio["slips"]):
            for l in s["legs"]:
                groups.setdefault((l["sport"], l["event_id"]), set()).add(i + 1)
        matches = (
            address.locator("section")
            .filter(has=p.get_by_text("Same match", exact=True))
            .locator(".h-batch-share")
        )
        assert matches.count() == sum(len(v) > 1 for v in groups.values())
        for x in matches.all():
            assert int(x.locator("b").inner_text().split("/")[0]) == x.locator("i.on").count()
        no_h_scroll(p)
        address.evaluate("node=>node.scrollIntoView({block:'center'})")
        shot(p, "batch-coverage-" + theme)
        with p.expect_response(
            lambda r: (
                "/api/upgrade/generate?" in r.url
                and parse_qs(urlparse(r.url).query).get("repeats") == ["players"]
            )
        ) as ref:
            p.locator('#hub-generated [data-id="unique-players"]').click()
        res = ref.value.json()
        assert res["options"]["no_repeat_players"]
        p.wait_for_function(GEN_DONE, timeout=30000)
        for _ in range(50):
            new = state(p).get("studio") or {}
            if (new.get("options") or {}).get("noRepeatPlayers"):
                break
            p.wait_for_timeout(150)
        assert new["options"]["noRepeatPlayers"]
        names = [(l["sport"], l["player_key"]) for s in new["slips"] for l in s["legs"]]
        assert names and len(names) == len(set(names))
        p.reload()
        p.wait_for_function("document.querySelector('#hub-generation-repeats')?.value==='players'")
        no_h_scroll(p)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("change", ["line", "revision", "read_rev"])
def test_changed_server_offer_cannot_use_a_different_board_row(browser, env, monkeypatch, change):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        attempts = []

        def changed(route):
            res = route.fetch()
            data = res.json()
            attempts.append(len(data.get("slips", [])))
            for s in data["slips"]:
                for leg in s["legs"]:
                    leg[change] = leg["line"] + 2 if change == "line" else "a-different-forecast"
            route.fulfill(response=res, json=data)

        p.route("**/api/upgrade/generate?*", changed)
        p.goto(env.url + "/#/slips?tab=build")
        p.wait_for_selector("[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]")
        p.locator("#hub-generation-sports input[value=lol]").uncheck()
        p.locator("#hub-generate").click()
        p.wait_for_function(GEN_DONE, timeout=30000)
        assert len(attempts) >= 2 and attempts[0] > 0
        assert p.locator("#hub-generated .h-generated-card").count() == 0
        assert not (state(p).get("studio") or {}).get("slips")
        assert not p.errors
    finally:
        c.close()
