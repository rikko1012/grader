"""Personal CS2 buttons on the installed iPhone board and the separate grouped lines view."""
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import server
import underdog
from tests import test_every_track_1223 as every
from tests import test_workspace_all_sports as sports
from tests.test_app_frame_1222_browser import APP, app, env, webkit  # noqa: F401
from tests.test_cs2_personal_0u_1231 import MIXED, SECOND, setup_board
from tests.test_installed_member_1227_browser import tap
from tests.test_upgrade_browser import sync_api
from tests.test_workspace_api import fresh
from tests.workspace_fixture import row


SIZES = [(320, 568, "light"), (390, 844, "dark")]
OWN = re.compile(rf"^Add 0U: Made{MIXED} Over 32\.5, own slip only$")
GROUPED = re.compile(rf"^Add 0U: Made{MIXED} Over 32\.5 on Underdog, own slip only$")


def preview(p, name):
    if folder := os.environ.get("ZERO_PREVIEW"):
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(path / f"{p.viewport_size['width']}-{name}.png"))


def cs2_source(env, monkeypatch):
    setup_board(env, monkeypatch)
    feed = env.ud_feed

    def dated(*args, **kwargs):
        doc = feed(*args, **kwargs)
        at = datetime.fromtimestamp(env.updated, timezone.utc).isoformat()
        return dict(doc, rows=[dict(item, seen_at=at) for item in doc["rows"]])

    monkeypatch.setattr(underdog, "board", dated)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    fresh()


def open_phone(app, webkit, env, monkeypatch, width, height, theme, sport):
    create = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")

    def setup(page):
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(env.url + "/") else r.abort())

    p = app(ua=APP, w=width, h=height, theme=theme, setup=setup, path=f"/#/board?sport={sport}")
    p.evaluate("document.fonts.ready.then(() => true)")
    return p


def center(button):
    button.evaluate("b => b.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'})")


def personal_button(button, name=OWN):
    sync_api.expect(button).to_have_accessible_name(name)
    assert button.is_enabled()
    # Measure the actual hit area, including a transparent CSS extension.
    # The dock also has clipped long text, so inspect the phone label itself.
    info = button.evaluate("""b => {
        const label=b.querySelector('.v3p-dock-s') || b, r=b.getBoundingClientRect();
        const x=r.x+r.width/2, y=r.y+r.height/2, z=visualViewport.scale;
        const hit=(dx,dy)=>b.contains(document.elementFromPoint(x+dx/z,y+dy/z));
        return {text:label.innerText.trim(), font:parseFloat(getComputedStyle(label).fontSize),
            fits:label.scrollWidth<=label.clientWidth+1 && label.scrollHeight<=label.clientHeight+1,
            target:[0, -21.9, 21.9].every(d=>hit(d,0)&&hit(0,d)), w:r.width*z, h:r.height*z};
    }""")
    assert info["text"] == "Add 0U" and info["font"] > 0 and info["fits"] and info["target"], info


@pytest.mark.parametrize("width,height,theme", SIZES)
@pytest.mark.parametrize("case", ["personal", "staked", "nba"])
def test_installed_add_labels(app, webkit, env, monkeypatch, width, height, theme, case):
    if case == "nba":
        env.port = int(env.url.rsplit(":", 1)[1])
        monkeypatch.setattr(sports, "API", "/api/upgrade/")
        monkeypatch.setenv("SCOUT_EVERY_TRACK", "1")
        monkeypatch.delenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", raising=False)
        every.setup(env, monkeypatch)
        rec = every.pick(env, "rebounds", "underdog")
        assert rec["scout"]["units"] == 0 and rec["scout"]["no_stake"] == "missing_history"
        assert rec["scout"]["ap"] and not rec.get("personal_0u")
        sport, name, rid = "nba", rec["player"]["name"], rec["offer"]["offer_id"]
    else:
        cs2_source(env, monkeypatch)
        source = env.of(MIXED) if case == "personal" else env.of(SECOND, 1, "hs")
        sport, name, rid = "cs2", source["nick"], source["id"]
    p = open_phone(app, webkit, env, monkeypatch, width, height, theme, sport)
    p.wait_for_selector("html[data-app-feel][data-pg-iphone][data-fe-fit]")
    assert abs(p.evaluate("visualViewport.scale") - .75) < .01
    first = p.locator("#hub-rows > tr.pg-card:not(.is-sub)").filter(has_text=name).first
    first.wait_for()
    target = p.locator(f'#hub-rows > tr.pg-card[data-record="{sport}|underdog|{rid}"]')
    if not target.count():
        first.locator(".h-prop-toggle").evaluate("el=>el.click()")
    quick = target.locator(".h-add")
    quick.wait_for()
    center(quick)
    preview(p, case + "-board")
    if case == "personal":
        personal_button(quick)
    else:
        assert quick.is_enabled() and quick.text_content().strip() == "+ Add"
        assert quick.get_attribute("aria-label").startswith(f"Add {name} ")
        assert "0U" not in quick.get_attribute("aria-label")

    target.locator(".h-player").evaluate("el=>el.click()")
    dock = p.locator('#hub-detail > .v3p-dock [data-v3p="add"]')
    p.locator("#hub-decision").wait_for()
    # The mobile dock appears only once the main decision has scrolled away.
    p.locator("#hub-detail .v3p-tabs3").wait_for()
    p.locator("#hub-detail").evaluate("""e=>{
        const tabs=e.querySelector('.v3p-tabs3');
        e.scrollTop+=tabs.getBoundingClientRect().top-e.getBoundingClientRect().top-60;
    }""")
    if case in ("personal","nba"):
        p.locator("#hub-detail .v3p-picker3 select").select_option("lines")
        p.locator("#hub-detail .h-line-shop").first.wait_for()
    if case == "nba":
        # This small fixture has no result history. Use the full book list to
        # move the primary button off the tall phone as well.
        p.locator("#hub-detail").evaluate("e=>e.scrollTop=e.scrollHeight")
        preview(p, case + "-end")
    sync_api.expect(dock).to_be_visible(timeout=15000)
    sync_api.expect(dock).to_be_enabled(timeout=15000)
    preview(p, case + "-dock")
    if case == "personal":
        personal_button(dock)
    else:
        assert dock.locator(".v3p-dock-s").inner_text() == "Add"
        sync_api.expect(dock).to_have_accessible_name(re.compile(r"^Add (Over|Under) "))
    tap(p, dock)
    sync_api.expect(dock.locator(".v3p-dock-s")).to_have_text("On slip")
    sync_api.expect(dock).to_have_accessible_name(re.compile("On slip", re.I))
    sync_api.expect(quick).to_have_class(re.compile(r"\bis-on\b"))
    assert p.evaluate("window.GraderDistinct.legs().map(l=>l.row_id)") == [rid]
    preview(p, case + "-on-slip")
    assert not p.errors, p.errors


@pytest.mark.parametrize("width,height,theme", SIZES)
def test_grouped_comparison_personal_add(app, webkit, env, monkeypatch, width, height, theme):
    # ui_v3._build always sets NEXT=false. Only the separate grouped board
    # renders .h-ld-act, so exercise its actual viewport and click handler.
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    monkeypatch.setenv("UI_NEXT", "1")
    cs2_source(env, monkeypatch)
    source = env.of(MIXED)
    extra = row("pp:8871", "prizepicks", source["nick"], source["team"], source["opponent"],
                33.5, "More", .58, MIXED, source["start"], player_id=source["player_id"], dstat=["ok", ""])
    env.rows.append(extra)
    env.seed([extra])
    server.BOARD[extra["id"]] = extra
    p = open_phone(app, webkit, env, monkeypatch, width, height, theme, "cs2")
    show = p.locator('#hub-rows [data-hub=ladder]').filter(has=p.locator("b")).and_(
        p.get_by_role("button", name=re.compile(source["nick"] + " .*kills", re.I)))
    show.first.evaluate("el=>el.click()")
    add = p.locator(f'.h-ld-act[data-id="cs2|underdog|{source["id"]}"]')
    add.wait_for()
    center(add)
    preview(p, "grouped")
    personal_button(add, GROUPED)
    tap(p, add)
    sync_api.expect(add).to_have_text("On slip")
    assert p.evaluate("window.GraderDistinct.legs().map(l=>l.row_id)") == [source["id"]]
    assert not p.errors, p.errors
