"""Form grades stay tied to the current card, side and cutoff."""
from tests.test_upgrade_browser import no_h_scroll
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import server
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of
from tests.test_own_form_1228 import singles, document, copies  # noqa: F401


def snap(p, name):
    if "open" in name:
        p.locator("#hub-detail").evaluate("""async e => {
            await Promise.all(e.getAnimations({subtree:false}).filter(a => a.effect.getTiming().iterations !== Infinity)
              .map(a => a.finished.catch(()=>{})));
            await new Promise(f => requestAnimationFrame(()=>requestAnimationFrame(f)));
        }""")
        p.wait_for_function("""() => {
             const box = document.getElementById('hub-decision').getBoundingClientRect();
             return box.left >= -1 && box.right <= innerWidth+1;
        }""")
    if path := os.getenv("PG_FORM_REVIEW"):
        p.screenshot(path=str(Path(path) / (name + ".png")))


@pytest.mark.parametrize("width", [320,390,1280])
def test_price_independent_player_card(phone, monkeypatch, singles, width):
    document(singles, monkeypatch)
    r, detail, _ = copies()
    now = int(r["form_projection"]["at"] * 1000)
    end = int(r["scout"]["alternate_until"] * 1000)
    assert r["scout"]["model_grade"] and r["scout"]["p_side"] == .625
    p = render(phone, monkeypatch, r, detail, now, width)
    row = p.locator('#hub-rows tr[data-record]').filter(has_text="Zverev").first
    row.wait_for(timeout=7000)
    band = row.locator(".h-form-band b")
    assert band.inner_text() == r["scout"]["model_grade"]
    assert "62.5%" in row.inner_text()
    no_h_scroll(p)
    if width<640:
        assert row.evaluate("""r=>{const b=s=>r.querySelector(s).getBoundingClientRect();
            return b('.h-form-band b').right<=b('.pc-stake').left && b('.pc-name').bottom<=b('.pc-stake').top;}""")
    snap(p, f"form-row-{width}")
    for sel in [".h-player",".pc-name",".h-c-player"]:
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    card = p.locator("#hub-decision")
    card.locator(".h-form-band b").wait_for(timeout=5000)
    assert "0U" in card.text_content() and not card.locator("button.h-dec-add").count()
    assert "Recent form" in card.text_content()
    no_h_scroll(p)
    snap(p,f"form-open-{width}")
    p.locator('#hub-decision [data-hub="history-side"][data-id="under"]').tap()
    card.locator(".h-form-band").wait_for(state="detached")
    p.locator('#hub-decision [data-hub="history-side"][data-id="over"]').tap()
    card.locator(".h-form-band b").wait_for()
    p.evaluate("t => window.afterDeadline(t)", end+5)
    card.locator(".h-form-band").wait_for(state="detached")
    assert "62.5%" not in card.inner_text()
    assert not row.locator(".h-form-band").count()
    assert not p.errors, p.errors


def render(phone, monkeypatch, r, detail, now, width):
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, timestamp=None: "")
    monkeypatch.setenv("SCOUT_BOARD_FIRST","0")
    def serve(p):
        p.add_init_script("""
            let now = %s;
            Date.now = () => now;
            window.afterDeadline = at => {
              now += at - window.scoutNow();
              document.dispatchEvent(new Event('visibilitychange'));
            };
        """ % now)
        def route(call):
            url = urlsplit(call.request.url)
            if url.hostname not in ("127.0.0.1","localhost"):
                return call.abort()
            sport = parse_qs(url.query).get("sport", ["cs2"])[0]
            if url.path == "/api/upgrade/me":
                res = call.fetch()
                me = res.json()
                me["sports"] = {"tennis":True,"cfb":True,"nba":True,"soccer":True}
                me["sports"][r["sport"]] = True
                me["features"]["new_sports"]={"cfb":"CFB","cbb":"CBB"}
                if r["sport"] == "nhl":
                    me["features"]["new_sports"]["nhl"] = "NHL"
                return call.fulfill(response=res,json=me)
            if url.path in ("/api/upgrade/board-first","/api/upgrade/lines"):
                return call.fulfill(status=404,json={})
            if url.path == "/api/upgrade/board":
                return call.fulfill(content_type="application/json",body=board_of([r] if sport==r["sport"] else [],sport=sport))
            if url.path == "/api/upgrade/line" and sport==r["sport"]:
                return call.fulfill(json=detail)
            if url.path.startswith("/img/"):
                return call.fulfill(json={"p":{},"n":{},"tn":{}})
            return call.fallback()
        p.route("**/*",route)
    p=phone("/#/board?sport="+r["sport"], w=width, h=820, setup=serve, wait="#u-hub",theme="light" if width==320 else "dark")
    return p
def test_price_only_over_has_no_invitation_to_compare_missing_games(phone, monkeypatch, singles):
    document(singles, monkeypatch)
    r, detail, _ = copies()
    now = r.pop("form_projection")["at"]
    r.pop("research_sample")
    r.pop("point_estimate")
    r.update(sport="cbb", price_ladder_only=True, view_only=True, inventory_until=now+150,
             research_only=True, slip_ok=False)
    r["player"].update(name="Example Player",team="HOME",opponent="AWAY",role="G")
    r["event"].update(teams=["HOME","AWAY"],label="HOME vs AWAY",id_kind="canonical")
    r["offer"].update(platform="prizepicks",platform_label="PrizePicks",
                      over={"offered":True},under={"offered":False},line=.5)
    r["market"].update(stat="double_double",stat_label="Double-Double",period="full_game",
                       period_label="Full game",line_type="demon")
    r["history"].update(l5=None,l10=None,l20=None,h2h=None,season=None,recent=[],avg=None)
    s=r["scout"]
    for k in ("ap","model_grade","alternate_until","offered_estimate"):
        s.pop(k,None)
    s.update(grade=None,side=None,units=0,p_over=None,p_under=None,p_side=None,projection=None,
             hold=dict(short="Stat not graded",reason="No forecast"),
             validation=dict(kind="no_forecast",label="Listed line",detail="No matching game log for this market and period."))
    detail.update(record=r,books=[],history=dict(series=[],scope="full_game"))
    p=render(phone,monkeypatch,r,detail,int(now*1000),390)
    try:
        p.locator('#hub-empty [data-hub="include-alts"]').tap(timeout=7000)
        p.locator("#hub-rows tr[data-record] .h-player").first.tap(timeout=7000)
    except Exception:
        print(p.errors, p.locator("body").inner_text()[:600])
        raise
    card=p.locator("#hub-decision")
    card.get_by_text("PrizePicks offers only the Over.",exact=False).first.wait_for(timeout=5000)
    assert "Compare the results here" not in card.text_content()
    assert not card.locator("button.h-dec-add").count()
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize("kind,width", [("goblin",320), ("demon",390), ("goblin",1280)])
def test_goblin_and_demon_lines_print_the_chance_without_a_letter(phone, monkeypatch, singles, kind, width):
    """Letters stand on standard lines only. The chance, its note and Stake 0U stay."""
    document(singles, monkeypatch)
    r, detail, _ = copies()
    now = r.pop("form_projection")["at"]
    r.pop("research_sample")
    r.pop("point_estimate")
    end = now + 75
    r.update(sport="cfb", price_ladder_only=True, view_only=True, research_only=True, slip_ok=False, inventory_until=end+60)
    r["player"].update(name="Example Player", team="HOME", opponent="AWAY", role="WR")
    r["event"].update(teams=["HOME","AWAY"], label="HOME vs AWAY", id_kind="canonical")
    r["offer"].update(platform="prizepicks", platform_label="PrizePicks", over={"offered":True}, under={"offered":False}, line=44.5)
    r["market"].update(stat="rec_yds", stat_label="Receiving Yards", period="full_game", period_label="Full game", line_type=kind)
    s = r["scout"]
    s.update(ap="history", side="over", grade=None, model_grade="A", units=0, units_model=0, p_side=.714286, p_over=.714286, p_under=None, p_push=0,
             projection=58.4, alternate_until=end, hold=dict(short="Standard line 54.5", reason="A letter refers to the standard line only."),
             validation=dict(kind="alternate_history", label="Recent form", detail="History estimate from 20 decided games at this line, adjusted toward even."))
    detail.update(record=r, books=[], history=dict(series=[], scope="full_game"))
    p = render(phone, monkeypatch, r, detail, int(now*1000), width)
    p.locator('#hub-empty [data-hub="include-alts"]').tap(timeout=7000)
    row = p.locator("#hub-rows tr[data-record]").filter(has_text="Example Player").first
    row.locator(".h-form-band").wait_for(state="attached", timeout=7000)
    assert not row.locator(".h-form-band b").count() and "No grade" in row.inner_text() and "71.4%" in row.inner_text()
    no_h_scroll(p)
    snap(p, f"{kind}-row-{width}")
    for sel in [".h-player",".pc-name",".h-c-player"]:
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    card = p.locator("#hub-decision")
    card.locator(".h-form-band").wait_for(timeout=5000)
    text = card.text_content()
    assert not card.locator(".h-form-band b").count() and "Form grade" not in text and "Model grade" not in text
    assert "No grade" in text and "Recent form" in text and "71.4%" in text and "0U" in text and "from 20 decided games at this line" in text
    assert not card.locator("button.h-dec-add").count()
    no_h_scroll(p)
    snap(p, f"{kind}-open-{width}")
    assert not p.errors, p.errors


@pytest.mark.parametrize("sport,width", [("cfb",320), ("soccer",390), ("nba",320), ("nba",390), ("nba",1280), ("cfb",1280)])
def test_one_sided_display_only(phone, monkeypatch, singles, sport, width):
    document(singles, monkeypatch)
    r, detail, _ = copies()
    now = r["form_projection"]["at"]
    end = now + 75
    binary = sport == "nba"
    triple = binary and width != 320
    book = "prizepicks" if binary else "underdog"
    r.pop("form_projection")
    r.pop("research_sample")
    r.pop("point_estimate")
    r.update(sport=sport, price_ladder_only=binary, view_only=binary)
    if binary:
        # A current PrizePicks ladder receipt can outlive its estimate.
        r.update(inventory_until=end+60, research_only=True, slip_ok=False)
    r["player"].update(name="Example Player", team="HOME", opponent="AWAY",role="QB" if sport=="cfb" else "")
    r["event"].update(teams=["HOME","AWAY"],label="HOME vs AWAY", id_kind="canonical")
    r["offer"].update(platform=book, platform_label="PrizePicks" if binary else "Underdog",
                      under={"offered":False}, line=.5)
    stat,label = ("pp_a8a21b1a15eddda6","Double-Double") if binary else ("goals","Goals") if sport=="soccer" else ("pass_int","INTs Thrown")
    if triple:
        stat, label = "pp_81edc39ed44cc71a", "Triple-Double"
    r["market"].update(stat=stat,stat_label=label,period="full_game",period_label="Full game",line_type="demon" if binary else "standard")
    s = r["scout"]
    s.pop("ap")
    s.update(side=None,p_side=None,p_over=None if binary else .471153479,p_push=0,
             p_under=None if binary or sport=="soccer" else .528846521, projection=None if binary else .5807,
             validation=dict(kind="model_estimate",label="Model estimate",detail="Example"),
             hold=dict(short="Model estimate",reason="Example"),alternate_until=end)
    s.pop("model_grade")
    if not binary:
        s["offer_fact"]=dict(kind="model_side_not_offered",actionable=False,model_side="under",
                             text="Only Over offered",label="Only Over offered",chance_withheld=sport=="soccer")
    s["offered_estimate"] = dict(kind="binary" if binary else "model",side="over",
                                  p=.166667 if triple else .178571 if binary else .471153,model_grade="D",until=end,n=20)
    hits = 3 if triple else 1
    r["history"]["l20"]=dict(n=20,over=hits,under=20-hits,push=0)
    detail.update(record=r,books=[],history=dict(series=[],scope="full_game"))
    p=render(phone,monkeypatch,r,detail,int(now*1000),width)
    if binary:
        p.locator('#hub-empty [data-hub="include-alts"]').tap(timeout=7000)
    row=p.locator("#hub-rows tr[data-record]").filter(has_text="Example Player").first
    row.wait_for(timeout=7000)
    # a demon line prints its chance and note, never a letter; the standard Over-only line keeps its own
    if binary:
        assert not row.locator(".h-offered-band b").count()
    else:
        assert row.locator(".h-offered-band b").inner_text()=="D"
    percent="16.7%" if triple else "17.9%" if binary else "47.1%"
    assert percent in row.inner_text()
    snap(p,f"one-row-{sport}-{width}")
    for sel in [".h-player",".pc-name",".h-c-player"]:
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    card=p.locator("#hub-decision")
    card.locator(".h-offered-band" if binary else ".h-offered-band b").wait_for(timeout=5000)
    if binary:
        assert not card.locator(".h-offered-band b").count() and "Form grade" not in card.text_content()
    snap(p,f"one-open-{sport}-{width}")
    assert "0U" in card.text_content() and not card.locator("button.h-dec-add").count()
    assert percent in card.inner_text() and "52.9%" not in card.inner_text()
    if binary:
        expected = "Triple-double in 3 of 20 games" if triple else "Double-double in 1 of 20 games"
        assert expected in card.text_content()
        if triple:
            assert "double-double" not in card.text_content().lower()
    assert card.locator("[data-hub=history-side][data-id=under]").is_disabled()
    no_h_scroll(p)
    p.evaluate("t => window.afterDeadline(t)", end*1000+10)
    card.locator(".h-offered-band").wait_for(state="detached")
    assert not row.locator(".h-offered-band").count()
    assert not p.errors
