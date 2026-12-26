"""Two teammates' five most recent individual games are not five shared games."""
import re
import time
from urllib.parse import urlsplit, parse_qs

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def sample(now, games):
    row = line(1, now, book="prizepicks", player__name="Ava Sample + Casey Example", ln=38.5,
               player__team="MIA/NYK", stat="pp_combo_74de51130861cbed", period="full_game",
               offer__revision="rev1", market__stat_label="Points", market__period_label="Full game",
               scout__projection=40., scout__units=0)
    players = []
    for i,(name,club) in enumerate((("Ava Sample","MIA"),("Casey Example","NYK"))):
        players.append(dict(name=name,team=club,id="nba:player:espn:"+str(i+1),
                    games=[dict(date=f"2025-01-{10-j:02}",opponent="OKC",value=i+j+11) for j in range(5)]))
    pair = dict(platform="prizepicks",stat="points",period="full_game",line=38.5,
                source="ESPN final box scores",players=players,common=[
                    dict(date="2024-11-23",parts=[18,23],value=41),
                    dict(date="2024-11-20",parts=[16,16],value=32)][:games])
    return dict(record=row,pair_history=pair,history={"series":[]},books=[],market_books=[],context=[])


@pytest.mark.parametrize("width,theme,games,sport", [(320,"light",0,"nba"),(390,"dark",1,"nba"),(1280,"light",2,"nba"),
    (320,"light",2,"cfb"),(390,"dark",1,"cfb")])
def test_pair_shows_only_verified_finishes(phone,monkeypatch,width,theme,games,sport):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT","3")
    now=time.time()
    doc=sample(now,games)
    row=doc["record"]
    if sport == "cfb":
        import workspace_newsports
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_CFB","1")
        monkeypatch.setattr(workspace_newsports,"inventory",lambda *_a,**_kw: ({"cfb"}, False))
        row["sport"]="cfb"
        row["market"].update(stat="combo_rush_yds",stat_label="Rush Yards (Combo)")
        pair=doc["pair_history"]
        pair["stat"]="rush_yds"
        for i,player in enumerate(pair["players"]):
            player["id"]="cfb:espn:"+str(i+1)
            player["games"][1]["value"]=-7
            player["games"][2]["value"]=123
        row["pair_verified"]=[p["id"] for p in pair["players"]]
        pair["common"][0].update(parts=[44,-3],value=41)
    body=board_of([row],sport=sport,board_at=stamp(now))

    def setup(p):
        def serve(route):
            url=urlsplit(route.request.url)
            if parse_qs(url.query).get("sport") != [sport]:
                return route.fallback()
            if url.path.endswith("/board"):
                return route.fulfill(status=200,body=body,content_type="application/json")
            route.fulfill(status=200,json=doc)
        p.route(re.compile(r"/api/upgrade/(?:line|board)[?]"),serve)

    p=phone(w=width,h=844,theme=theme,path="/#/board?sport="+sport,setup=setup)
    p.locator(ROW+" .h-player").first.click()
    pane=p.locator("#hub-detail .v3p-pair:visible").first
    pane.wait_for(state="visible")
    assert pane.locator(".v3p-pair__side").count()==2
    assert pane.locator(".v3p-pair__form i").count()==10
    assert pane.locator(".v3p-pair__meeting").count()==games
    assert pane.locator(".v3p-pair__past").count()==int(bool(games))
    if games:
        assert "41 Over" in pane.inner_text()
    if sport=="cfb":
        assert pane.locator(".v3p-pair__signed.negative").count()==2
        assert "44 − 3" in pane.inner_text()
        assert pane.locator(".v3p-pair__meeting i").first.evaluate("e=>e.getBoundingClientRect().width > 0")
        assert pane.locator(".v3p-pair__form b").evaluate_all("ns=>ns.every(el=>el.scrollWidth<=el.clientWidth+1)")
    pane.locator("summary").click()
    assert pane.locator(".v3p-pair__match:visible").count()==10
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors
