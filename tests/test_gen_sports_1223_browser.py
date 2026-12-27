"""gen-1 in a real browser on the Slips page members see (v3): a box for every sport of the board, unticked at first; a made slip from a newer
sport goes Auto-build -> My slip -> Track -> My picks with the board's grade, chance and stake. V3_SHOTS=<folder> keeps the pictures."""
import re
import pytest

from tests.test_every_track_1223 import mine
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_gen_sports_1223 import lines
from tests.test_ui_v3_browser import v3_page, shot
from tests.test_upgrade_browser import OWNER, browser, no_h_scroll  # noqa: F401
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.test_workspace_newsports_1211 import S, SW, ns, offer, publish  # noqa: F401

SIZES = [(402, 700), (390, 763), (320, 568), (1440, 900)]
BOX = '#hub-generation-sports input[value={}]'
DONE = (r"/\w/.test(document.querySelector('#hub-generation-status').textContent) && !document.querySelector('#hub-generate').disabled")


@pytest.fixture
def gen(ns, every, monkeypatch):  # noqa: F811
    import league_ready
    league_ready.reset()                          # the kept board answer of the test before
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    publish(ns, monkeypatch, "nhl", lines("nhl", 6), p_over=.7)
    publish(ns, monkeypatch, "cfb", lines("cfb", 6), p_over=.62)
    one_side = lines("cbb", 4)
    for o in one_side:
        o["sides"] = {"over": {}}
    publish(ns, monkeypatch, "cbb", one_side, p_over=.7)
    for s in ("nhl", "cfb", "cbb"):
        monkeypatch.setenv(SW[s], "1")
    return ns


def studio(p, fx):
    p.goto(fx.url + "/#/slips?tab=build")
    p.wait_for_selector('.sb-seg[data-for="hub-generation-book"]', timeout=20000)


def tick(p, *sports):
    for x in p.locator("#hub-generation-sports input").all():
        want = x.get_attribute("value") in sports
        if x.is_checked() != want:
            x.set_checked(want)


def build(p):
    p.locator("#hub-generate").click()
    p.wait_for_function(DONE, timeout=45000)
    return p.locator("#hub-generation-status").inner_text()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("w,h", SIZES)
def test_the_page_offers_every_sport_and_stays_calm(browser, gen, monkeypatch, w, h, theme):
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": w, "height": h}, theme)
    try:
        studio(p, gen)
        for s in ("nhl", "cfb", "cbb"):
            assert p.locator(BOX.format(s)).count() == 1 and not p.locator(BOX.format(s)).is_checked()
        assert p.locator(BOX.format("cs2")).is_checked()
        assert p.locator(".h-goblin-rule:not(.h-awp-rule)").count() == 0 and "Goblins" not in p.locator(".h-generator").inner_text()
        boxes = [lab.bounding_box() for lab in p.locator("#hub-generation-sports label").all()]
        assert len({b["height"] for b in boxes}) == 1 and all(b["x"] >= 0 and b["x"] + b["width"] <= w for b in boxes)      # one kind of box, none cut off
        row = p.locator("#hub-generation-sports").bounding_box()
        assert all(b["x"] + b["width"] <= row["x"] + row["width"] + .5 for b in boxes), (row, boxes)                          # nor past its own row
        taps = [x.bounding_box()["height"] for x in p.locator("#hub-generation-sports input").all()]
        assert min(taps) >= 44, taps                                                                                        # the box is drawn as before, the tap is 44 px
        no_h_scroll(p)
        shot(p, f"gen-form-{w}-{theme}")
        p.locator("#hub-generation-sports").scroll_into_view_if_needed()
        shot(p, f"gen-sports-{w}-{theme}")
        tick(p, "nhl")
        assert "slips generated and rechecked" in build(p)
        no_h_scroll(p)
        p.wait_for_timeout(500)
        shot(p, f"gen-made-{w}-{theme}")
        p.locator('#hub-generated .h-batch-about > summary').click()
        made = p.locator("#hub-generated").inner_text()
        amounts = p.locator("#hub-generated .h-gen-stake").all_inner_texts()
        assert amounts and all("Board stake " in label and not label.endswith(" 0U") for label in amounts), amounts
        # These are per-pick allocations. The draft itself is still research.
        assert "No stake is recommended" not in made and "0U for this entry" in made
        assert "Each stake is for that pick, not for the whole slip. Check the final payout in your app." in made
        assert "A pick with no settled record yet counts closer to 50% in it." in made and "All-hit chance" in made
        assert not p.errors
    finally:
        c.close()


def test_every_newer_sport_at_once_does_not_crowd_the_page(browser, gen, monkeypatch, tmp_path):
    for s in ("wnba", "mlb"):
        publish(gen, monkeypatch, s, lines(s, 3), p_over=.7)
    for s in ("valorant", "cod"):                                 # Underdog only, so the PrizePicks page counts none
        publish(gen, monkeypatch, s, [offer(s, s + "1", stat="kills", scope="maps1_2", line=32.5, platform="underdog", sides=("over",))], p_over=.7, platform="underdog",
                art=S.artifact(tmp_path, sport=s, stat="kills", scope="maps1_2", platform="underdog"))
    for s in SW:
        monkeypatch.setenv(SW[s], "1")
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 700}, "dark")
    try:
        for w, h, rows in ((402, 700, 4), (320, 568, 4), (1440, 900, 3)):
            p.set_viewport_size({"width": w, "height": h})
            studio(p, gen)
            for s in SW:
                try:
                    p.wait_for_function("s=>/\\d+ open$/.test(document.querySelector(`#hub-generation-sports input[value=${s}]`).parentElement.textContent)", arg=s, timeout=20000)
                except Exception as e:
                    raise AssertionError((w, s, p.locator("#hub-generation-sports").inner_text(), p.errors, p.evaluate(
                        "async s=>{const r=await fetch('/api/upgrade/board?sport='+s);return [r.status,(await r.text()).slice(0,300)]}", s))) from e
            tops = {round(p.locator(BOX.format(s)).evaluate("e=>e.parentElement.getBoundingClientRect().top+scrollY")) for s in SW}
            assert len(tops) <= rows, (w, len(tops))
            no_h_scroll(p)
            p.locator("#hub-generation-sports").scroll_into_view_if_needed()
            shot(p, f"gen-all-{w}-dark")
        assert not p.errors
    finally:
        c.close()


def test_a_sport_whose_board_comes_late_gets_its_count_without_a_tap(browser, gen, monkeypatch):
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 700}, "dark")
    held, let_go = [], []
    try:
        late = re.compile(r"/api/upgrade/.*sport=cbb")
        p.route(late, lambda r: r.continue_() if let_go else held.append(r))
        studio(p, gen)
        p.reload()                                                    # the page had read them before the route stood
        p.wait_for_selector('.sb-seg[data-for="hub-generation-book"]', timeout=20000)
        text = "s=>document.querySelector(`#hub-generation-sports input[value=${s}]`).parentElement.textContent"
        p.wait_for_function(f"()=>/\\d+ open$/.test(({text})('nhl'))", timeout=20000)
        for _ in range(100):
            if held:
                break
            p.wait_for_timeout(100)
        assert held and "open" not in p.evaluate(text, "cbb")
        let_go.append(1)
        for r in held:
            r.continue_()
        p.wait_for_function(f"()=>/\\d+ open$/.test(({text})('cbb'))", timeout=10000)
        assert not p.errors
    finally:
        c.close()


def test_a_made_slip_is_shared_from_its_card(browser, gen, monkeypatch):
    import community_slips as cs
    monkeypatch.delenv("SCOUT_COMMUNITY_SLIPS", raising=False)
    cs.reset()
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 778}, "dark")
    try:
        studio(p, gen)
        tick(p, "nhl")
        assert "slips generated and rechecked" in build(p)
        p.locator("#hub-generated [data-cs-share]").first.click()
        p.wait_for_function("()=>[...document.querySelectorAll('dialog[open],[role=dialog]')].some(d=>/Robin Vale|Casey Moor|Jordan Pike|Taylor Reed|Morgan Lake|Avery Holt/.test(d.innerText))", timeout=20000)
        said = p.evaluate("()=>[...document.querySelectorAll('dialog[open],[role=dialog]')].map(d=>d.innerText).join(' ')")
        shot(p, "gen-share-402-dark")
        assert "viewing only" not in said, said
        assert not p.errors
    finally:
        c.close()
        cs.reset()


def test_a_made_newer_slip_is_opened_and_tracked_with_the_boards_numbers(browser, gen, monkeypatch):
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 778}, "dark")
    try:
        studio(p, gen)
        tick(p, "nhl", "cfb")
        assert "8 of 8 slips generated and rechecked" in build(p)
        assert not p.locator(".h-batch-state").inner_text().startswith("Needs")            # these picks are not "refused" on the page
        p.locator("#hub-generated [data-hub=use-generated]").first.click()
        p.locator("[role=tab][data-hub=studio-tab][data-id=slip]").click()
        p.wait_for_selector("#hub-studio-body .u-entry.ready", timeout=20000)
        shot(p, "gen-slip-402-dark")
        p.locator('#hub-studio-body [data-u="track"]').first.click()
        p.wait_for_selector("#hub-studio-body .u-note.good", timeout=20000)
        got = mine(gen, OWNER)["receipts"]
        assert len(got) == 2 and all(v["sport"] in ("nhl", "cfb") and v["grade"] and v["units"] > 0 and v["displayed_p"] for v in got), got
        assert not p.errors
    finally:
        c.close()


def test_a_sport_with_nothing_to_pick_is_said_in_one_sentence(browser, gen, monkeypatch):
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 700}, "dark")
    try:
        studio(p, gen)
        tick(p, "cbb")
        said = build(p)
        assert said == "PrizePicks offers one side only on every CBB line right now, so none of them can go on a slip."
        assert p.locator("#hub-generation-why .h-elig-short").inner_text() == said          # the phone's bar cuts it: whole beside the counts
        shot(p, "gen-none-402-dark")
        tick(p, "cbb", "nhl")                                                              # and with slips: where the batch is read
        assert "slips generated and rechecked" in build(p)
        assert said in p.locator("#hub-generated .h-batch-status").inner_text()
        shot(p, "gen-short-402-dark")
        assert not p.errors
    finally:
        c.close()


def test_switched_off_the_page_is_the_one_before(browser, gen, monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")
    c, p = v3_page(browser, gen, monkeypatch, "slips", {"width": 402, "height": 700}, "dark")
    try:
        studio(p, gen)
        assert p.locator(BOX.format("nhl")).count() == 0 and p.locator('.sb-seg[data-for="hub-generation-lines"] button').count() == 4
        shot(p, "gen-off-402-dark")
        p.set_viewport_size({"width": 1440, "height": 900})
        shot(p, "gen-off-1440-dark")
        assert not p.errors
    finally:
        c.close()
