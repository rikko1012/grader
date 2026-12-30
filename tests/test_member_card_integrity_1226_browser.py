"""Scoped and held offers must keep the same player card frame and exact visible evidence."""
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_cards_1223_browser import CARD, record, tally
from tests.test_img_cache import png


SCOPE = {
    "nba": ("Duncan Robinson", "SG", "DET", "OKC", "assists", "Assists"),
    "cfb": ("Luke Moga", "QB", "UNM", "LIB", "pass_att", "Pass Attempts"),
    "dota": ("saillyn", "Support", "Team Spirit Academy", "Kalmychata", "kills", "Kills"),
    "nhl": ("Hjalmar Østergård Roberts", "RW", "DET", "MIN", "shots_on_goal", "Shots on Goal"),
}


def snapshot(sport, *, longer=False):
    name, role, team, opp, stat, label = SCOPE[sport]
    row = record(17, name, grade="A", units=0, line=1.5, stat=stat, label=label, app="underdog",
                 team=team, opp=opp, role=role, proj=2.3, sport=sport, key=sport + ":17",
                 event={"id": sport + ":espn:101", "competition": sport.upper()},
                 player={"id": sport + "17", "key": sport + "17"})
    if sport != "nba":
        row.update(slip_ok=False, research_only=True)
        row["scout"].update(grade=None, side=None, p_side=None, p_over=None, p_under=None, projection=None)
    if sport == "cfb":
        row["offer"]["line"] = 34.5
        row["scout"].update(side="under", p_side=.961, p_under=.961, p_over=.039, projection=18.7,
                            model_grade="A+", hold={"short": "Model estimate", "reason": "Test estimate"})
        del row["history"]["h2h"], row["history"]["season"]
        row["history"].update(l10=tally(3, 7) if longer else tally(2, 6),
                              l20=tally(6, 14) if longer else tally(2, 6))
    if sport == "dota":
        row["market"].update(period="maps_1_2", period_label="Maps 1-2")
        row["history"].update(scope="maps_1_2", scope_label="Maps 1-2", season=tally(128, 112, 3))
        row["dota_estimate"] = {"projection": 2.5, "chances": {"over": .522, "under": .478},
                                "label": "Model estimate", "explanation": "No pick"}
    if sport == "nhl":
        row["scout"].update(reliability=True, chance_withheld=True,
                            hold={"short": "Projection far below line", "reason": "Projection far below line"})
    return board_of([row], sport=sport, board_at=stamp(time.time()))


def setup(page):
    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname not in ("localhost", "127.0.0.1"):
            return route.abort()
        if url.path == "/api/upgrade/me":
            res = route.fetch()
            me = res.json()
            me["sports"] = dict.fromkeys(SCOPE, True)
            me["features"]["new_sports"] = {"cfb": "CFB", "nhl": "NHL"}
            return route.fulfill(response=res, json=me)
        if url.path == "/api/upgrade/board":
            sport = parse_qs(url.query).get("sport", [""])[0]
            if sport in SCOPE:
                return route.fulfill(content_type="application/json", body=snapshot(sport))
        if url.path.startswith("/img/index/"):
            sport = url.path.split("/")[-1].split(".")[0]
            return route.fulfill(json={"p": {sport + "17": [f"/img/p/{sport}/17.webp", "", ""]}, "n": {}, "tn": {}})
        if url.path.startswith("/img/p/"):
            return route.fulfill(content_type="image/png", body=png(32, 32))
        return route.fallback()

    page.route(re.compile(r"/(api/upgrade/(me|board)|img/)"), serve)


def test_same_mobile_frame_and_exact_evidence(phone):
    page = phone(path="/#/board?sport=all", w=320, h=1460, setup=setup, wait=CARD)
    page.wait_for_function("document.querySelectorAll('#hub-rows .v3f-img.is-in').length===4")
    page.evaluate("document.fonts.ready")
    for width in (320, 390):
        page.set_viewport_size({"width": width, "height": 1460})
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        if dest := os.environ.get("SEARCH_SHOTS"):
            page.screenshot(path=Path(dest) / f"cards-integrity-{width}.png")
        for sport in SCOPE:
            card = page.locator(f'{CARD}[data-record^="{sport}|"]')
            assert card.locator(".v3f-img").get_attribute("src") == f"/img/p/{sport}/17.webp"
            assert card.locator(".pc-name").inner_text() == SCOPE[sport][0]
            # The CFB fixture has just eight games. L10 and L20 describe
            # those same eight, so only one Last 8 cell may be displayed.
            assert card.locator(".pc-w").count() == (2 if sport == "cfb" else 5)
            assert card.locator(".h-c-scout .pc-seal").count() == 1
            assert card.locator(".h-c-compare").count() == 1
            assert card.evaluate("e=>e.getBoundingClientRect().right<=innerWidth")
        choose = page.locator(f'{CARD}[data-record^="dota|"] .h-add')
        assert choose.get_attribute("aria-label") == "Choose a side for saillyn"
        assert choose.inner_text() == "Side"
        assert choose.evaluate("""e=>{
            const box=e.getBoundingClientRect();
            return box.width>=44 && box.height>=44 && parseFloat(getComputedStyle(e).fontSize)>=12
                && getComputedStyle(e,'::after').content==='none';
        }""")
        direct = page.locator(f'{CARD}[data-record^="nba|"] .h-add')
        assert direct.get_attribute("aria-label").startswith("Add Duncan Robinson")
        assert direct.evaluate("e=>getComputedStyle(e,'::after').content!=='none'")
        cfb = page.locator(f'{CARD}[data-record^="cfb|"]')
        assert cfb.locator(".pc-w-l5").count() == 1
        assert cfb.locator(".pc-w-l10 small").text_content() == "Last 8"
        assert cfb.locator(".pc-w-l10").inner_text().endswith("6/8")
        assert cfb.locator(".pc-w-l20").count() == 0
        assert cfb.locator(".pc-stake").inner_text().endswith("0U")
        assert cfb.locator(".h-add-info").count() == 1
        hold = page.locator(f'{CARD}[data-record^="nhl|"] .pc-seal')
        assert "Projection far below line" in hold.inner_text() and "%" not in hold.inner_text()
        assert not page.errors and page.evaluate("document.documentElement.scrollWidth<=innerWidth")


def test_equal_rates_keep_distinct_game_samples(phone, monkeypatch):
    original = snapshot
    monkeypatch.setitem(globals(), "snapshot", lambda sport: original(sport, longer=True))
    page = phone(path="/#/board?sport=all", w=320, h=1460, setup=setup, wait=CARD)
    cfb = page.locator(f'{CARD}[data-record^="cfb|"]')
    cfb.wait_for()
    assert cfb.locator(".pc-w").count() == 3
    for w, result in (("l10", "7/10"), ("l20", "14/20")):
        cell = cfb.locator(".pc-w-" + w)
        assert cell.locator("small").text_content() == w.upper()
        assert cell.inner_text().endswith(result)
    assert not page.errors


def test_very_long_names_do_not_leave_a_single_letter_or_suffix_on_a_new_line(phone, monkeypatch):
    cases = {
        "dota": "ExtraordinaryCaptainWithoutSpaces",
        "nhl": "Maximiliano Featherstonehaugh-Okonkwo Jr.",
    }
    for sport, name in cases.items():
        monkeypatch.setitem(SCOPE, sport, (name, *SCOPE[sport][1:]))
    page = phone(path="/#/board?sport=all", w=320, h=1460, setup=setup, wait=CARD)
    page.evaluate("document.fonts.ready")
    for width in (320, 390):
        page.set_viewport_size({"width": width, "height": 1460})
        for sport, expected in cases.items():
            card = page.locator(f'{CARD}[data-record^="{sport}|"]')
            label = card.locator(".pc-name")
            assert label.inner_text() == expected
            assert card.locator(".h-star").get_attribute("aria-label") == "Watch " + expected
            widths = label.evaluate("""el=>{
                const range=document.createRange(),sizes=new Map();
                range.selectNodeContents(el);
                for(const box of range.getClientRects())if(box.width>0){
                    const y=Math.round(box.top);
                    sizes.set(y,(sizes.get(y)||0)+box.width);
                }
                return [...sizes.values()];
            }""")
            assert 1 <= len(widths) <= 2 and min(widths) > 32, widths
        assert not page.errors and page.evaluate("document.documentElement.scrollWidth<=innerWidth")
