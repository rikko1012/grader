"""os-l1 on the page, phone and desktop: a line sold only on the side our model is against shows its letter beside the fact and 0U, on the
board and on the card, with no way onto a slip. With SCOUT_ONE_SIDED_LETTER=0 the page is the one of before.
OS_SHOTS=<folder> keeps the pictures."""
import os
from pathlib import Path

import pytest

import grade_every
from tests.test_upgrade_browser import browser, env, DESK, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import S, SW, ns, offer, publish  # noqa: F401
from tests.test_workspace_newsports_1211_browser import open_board

SHOTS = os.environ.get("OS_SHOTS")
SAID = "Underdog offers Over only; Under is the likelier side. Stake 0U."


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_EVERY_WAIT", "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE", "SCOUT_UI_V3"):
        monkeypatch.setenv(k, "1")
    grade_every.reset()
    yield
    grade_every.reset()


def one_line(ns, monkeypatch, tmp_path):
    publish(ns, monkeypatch, "valorant", [offer("valorant", "v1", stat="kills", scope="maps1_2", line=32.5, platform="underdog", sides=("over",),
                                                player="Kaito", team="Paper Rex", opponent="Sentinels", teams=["Paper Rex", "Sentinels"],
                                                match="Paper Rex vs Sentinels")], p_over=.31, platform="underdog", art=S.artifact(tmp_path))
    monkeypatch.setenv(SW["valorant"], "1")


def shot(page, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(300)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
@pytest.mark.parametrize("on", ["1", "0"])
def test_the_letter_stands_beside_the_fact_on_board_and_card(browser, env, ns, monkeypatch, tmp_path, size, on):  # noqa: F811
    monkeypatch.setenv("SCOUT_ONE_SIDED_LETTER", on)
    one_line(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, size, "valorant")
    try:
        row = page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first
        row.wait_for(timeout=10000)
        text = " ".join(row.inner_text().replace("↘", "").split()).casefold()          # the page upper-cases some of these words
        shot(page, f"board-{size['width']}-{on}")
        assert "model: under 69.0% only over offered" in text and "lean" not in text and "no bet" not in text, text
        assert row.locator("[data-hub=add]:not(.h-add-info)").filter(has_text="Add").count() == 0
        assert row.locator(".h-grade").all_inner_texts() == (["D"] if on == "1" else [])
        assert ("offered d 0u" in text) == (on == "1") and "stake" not in text, text
        assert "5-0" in text and "100%" not in text, text          # past results are counted as before the letter
        no_h_scroll(page)
        row.locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!/Loading/.test((document.querySelector('#hub-card .h-detail-loading')||{textContent:''}).textContent)", timeout=10000)
        page.wait_for_timeout(500)
        card = " ".join(page.locator("#hub-card").inner_text().split())
        shot(page, f"card-{size['width']}-{on}")
        assert (SAID in card) == (on == "1"), card[:900]
        assert "side is unavailable" not in card and "No bet" not in card
        if on == "1":
            assert "D" in page.locator("#hub-card .h-dec-pick .h-grade").all_inner_texts()
            assert "No grade" not in card and "pick tracking is not connected" not in card
        assert page.locator("#hub-card [data-hub=detail-add]:not([disabled])").count() == 0
        no_h_scroll(page)
        assert not page.errors
    finally:
        c.close()


FITS = """() => { const seen = e => e && e.getClientRects().length, box = e => e.getBoundingClientRect(), d = document.querySelector('#hub-decision');
  const pick = d.querySelector('.h-dec-pick'), stake = d.querySelector('.v3p-sk'), bad = [];
  for (const e of document.querySelectorAll('#hub-card .h-sold')) { if (!seen(e)) continue; const r = box(e);
    if (r.left < 0 || r.right > innerWidth + .5 || r.height > 60 || e.scrollWidth > e.clientWidth + 1) bad.push([e.textContent, r.left, r.right, r.height]); }
  const a = box(pick), s = box(stake), c = box(pick.querySelector('.h-sold'));
  if (c.left < a.left - .5 || c.right > a.right + .5) bad.push(['chip outside its place', c.left, c.right, a.left, a.right]);
  if (c.right > s.left && c.left < s.right && c.bottom > s.top && c.top < s.bottom) bad.push(['chip over the stake', c.right, s.left]);
  return {bad, grade: pick.innerText.replace(/\\s+/g, ' ').trim(), stake: stake.querySelector('b').innerText.trim()}; }"""


def card_says(page, name):
    """The three places of the open card: the summary, the grade and the stake, for both sides pressed."""
    out = {}
    for side in ("over", "under"):
        page.locator(f'#hub-card [data-hub="history-side"][data-id="{side}"]:visible').first.click()
        page.wait_for_timeout(500)
        got = page.evaluate(FITS)
        got["lead"] = " ".join(page.locator("#hub-card .v3p-pick").first.inner_text().split())
        got["tag"] = page.locator("#hub-card .v3p-pick .sc-scout-tag").count()
        out[side] = got
        for part, where in (("lead", "#hub-card .v3p-pick"), ("grade", "#hub-decision .h-dec-chance")):
            page.locator(where).first.evaluate("e => e.scrollIntoView({block: 'center'})")
            shot(page, f"{name}-{part}-{side}")
    return out


@pytest.mark.parametrize("width", [320, 402, 1280])
def test_the_nhl_card_names_the_side_of_the_letter_and_its_stake(browser, env, ns, monkeypatch, tmp_path, width):  # noqa: F811
    publish(ns, monkeypatch, "nhl", [offer("nhl", "n1", stat="goals", scope="full_game", line=.5, platform="underdog", sides=("over",), player="Sean Couturier",
                                           team="PHI", opponent="CHI", teams=["PHI", "CHI"], match="PHI @ CHI")], p_over=.1265, platform="underdog", art=S.artifact(tmp_path))
    monkeypatch.setenv(SW["nhl"], "1")
    c, page = open_board(browser, env, {"width": width, "height": 778}, "nhl")
    try:
        page.locator("#hub-table tr[data-record]").filter(has_text="Couturier").first.locator(".h-player").first.click()
        page.locator("#hub-decision .v3p-sk b").wait_for(state="attached", timeout=15000)
        for side, got in card_says(page, f"nhl-{width}").items():
            assert (got["bad"], got["grade"], got["stake"], got["tag"]) == ([], "Over D", "0U", 0), (side, got)
            assert "Over D" in got["lead"] and "Stake 0U" in got["lead"] and "only" not in got["lead"].casefold(), got
        page.goto(env.url + "/#/slips?tab=slip")
        page.locator(".sb-check__in").first.wait_for(state="attached", timeout=15000)
        said = page.evaluate("""() => { document.querySelector('.sb-check__in').value = 'Couturier'; document.querySelector('.sb-check__go').click();
            return document.querySelector('.sb-check__out').textContent; }""")
        assert "Over 0.5" not in said and "No open PrizePicks or Underdog line" in said, said
        assert not page.errors
    finally:
        c.close()
