"""Opening a hand-picked entry is a new check of the exact chosen lines. Losing origin never relaxes the generated check."""
from datetime import datetime, timezone

import pytest

import pplink
import server
from tests.test_board_first_phone_1222_browser import engine, play  # noqa: F401
from tests.test_upgrade_browser import DESK, PHONE, context, env, open_page  # noqa: F401

OPEN = "#hub-studio-body [data-u=open-entry]"
DIALOG = "#u-book-open[open]"


@pytest.fixture
def hand(engine, env, monkeypatch, request):
    book = getattr(request, "param", "prizepicks")
    if book == "underdog":
        # This synthetic fixture's default row is 20 minutes old. Model a quote from its current feed read for the allowed case.
        for name in ("vargo", "orlo"):
            env.by(name, book)["seen_at"] = datetime.fromtimestamp(env.updated, timezone.utc).isoformat()
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    monkeypatch.setattr(server, "ud_row_link", lambda rid: pplink.ud_link(rid))
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_DRAFT_TERMS"):
        monkeypatch.setenv(flag, "1")
    ctx = context(engine, env, DESK)
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(env.url + "/") else route.abort())

    def expose(route):
        # Inspect changes to the actual draft and simulate a saved or generated replacement.
        # Keep the manual-origin map private even to the test.
        response = route.fetch()
        marker = "const handPicked = new WeakMap();"
        assert response.text().count(marker) == 1
        route.fulfill(response=response, body=response.text().replace(marker, marker + "window.__draft={T,R,openGenerated,handSeal:typeof handSeal==='function'?handSeal:null};"))

    ctx.route("**/upgrade/upgrade.js*", expose)
    try:
        p = open_page(ctx, env, "/#/board?sport=cs2")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=10000)
        p.locator(f"#hub-platform [data-id={book}]").click()
        for name in ("vargo", "orlo"):
            p.locator("#hub-q").fill(name)
            p.locator("#hub-rows tr[data-record]", has_text=name).locator(".h-add:not([disabled])").first.click(timeout=6000)
        if engine.browser_type.name == "webkit":
            p.set_viewport_size(PHONE)
        p.evaluate("location.hash='/slips?tab=slip'")
        p.wait_for_selector(OPEN, timeout=10000)
        assert p.evaluate("__draft.T.legs.map(l=>l.player)") == ["vargo", "orlo"]
        yield p
        assert not [e for e in p.errors if "due to access control checks" not in e], p.errors      # WebKit words for a request a reload cut off
    finally:
        ctx.close()


def submit(p):
    with p.expect_request("**/api/upgrade/recheck", timeout=5000) as check:
        p.locator(OPEN).first.click()
    return check.value.post_data_json


def test_explicit_choices_keep_their_origin_through_unrelated_edits(hand):
    p = hand
    before = p.evaluate("__draft.T.legs.map(l=>l.id)")
    p.evaluate("__draft.T.legs[0].shown_label='Updated display label'")
    p.locator("#hub-studio-body [data-u=etype][aria-pressed=false]").first.click()
    p.wait_for_selector(OPEN, timeout=10000)
    body = submit(p)
    assert body["automated"] is False and [leg["id"] for leg in body["legs"]] == before
    p.wait_for_selector(DIALOG, timeout=6000)
    assert p.locator(DIALOG + " a").first.get_attribute("href").startswith("https://app.prizepicks.com/board?projections=")


@pytest.mark.parametrize("hand", ["underdog"], indirect=True)
def test_underdog_rechecks_both_manual_markets_and_returns_their_exact_links(hand):
    p = hand
    body = submit(p)
    assert body["automated"] is False
    p.wait_for_selector(DIALOG, timeout=6000)
    assert p.locator(DIALOG + " a").evaluate_all("links=>links.map(a=>a.href)") == [
        pplink.UD_HOME, *(pplink.ud_link(l["row_id"]) for l in body["legs"])]
    p.evaluate("""() => {
      const {R,T}=__draft,l=T.legs[1];
      R.boards[l.sport].recs.get(l.book+'|'+l.row_id).offer.seen_at='2000-01-01T00:00:00Z';
      window.dispatchEvent(new Event('pageshow'));
    }""")
    assert not p.locator(DIALOG).count()


@pytest.mark.parametrize("change", ["generated", "copy", "altered", "altered_copy", "unsealed", "restored", "in_place"])
def test_only_proven_hand_picks_take_the_manual_path(hand, change):
    """a saved or copied pick is the member's own by its seal; a generated, changed or unsealed one takes the stricter check"""
    p = hand
    ids = p.evaluate("""change => {
      const legs=__draft.T.legs;
      if (change==='restored') __draft.T.legs=JSON.parse(JSON.stringify(legs));
      if (change==='generated') legs[1]={...legs[1],gen:{source:'batch'}};
      if (change==='copy') legs[1]={...legs[1]};
      if (change==='altered') legs[1].team='Another team';
      if (change==='altered_copy') legs[1]={...legs[1],team:'Another team'};
      if (change==='unsealed') { legs[1]={...legs[1]}; delete legs[1].hand; }
      if (change==='in_place') legs[1].gen={source:'batch'};
      return legs.map(l=>l.id);
    }""", change)
    body = submit(p)
    assert body["automated"] == (False if change in ("restored", "copy") else [ids[1]])
    assert [leg["id"] for leg in body["legs"]] == ids


def test_generated_actions_never_take_manual_origin_even_for_the_same_objects(hand):
    p = hand
    with p.expect_request("**/api/upgrade/recheck", timeout=5000) as check:
        p.evaluate("""()=>{__draft.openGenerated({platform:'prizepicks',entry_type:'power',legs:__draft.T.legs}).catch(()=>{});}""")
    assert check.value.post_data_json["automated"] is True


@pytest.mark.parametrize("change", ["expired", "revised", "forecast", "audit", "closed", "withheld", "member", "refused"])
def test_late_or_unverified_check_has_no_link(hand, monkeypatch, change):
    p = hand
    if change == "audit":
        monkeypatch.setattr("self_audit.held_key", lambda sport, book, row: row == "pp:7001")
    pending = []
    p.route("**/api/upgrade/recheck", lambda route: pending.append(route), times=1)
    body = submit(p)
    assert body["automated"] is False
    for _ in range(100):
        if pending:
            break
        p.wait_for_timeout(20)
    assert pending
    route = pending.pop()
    answer = route.fetch().json()
    entry = answer["entries"]["prizepicks"]
    if change == "audit":
        assert entry["ok"] and "open" not in entry
    else:
        assert entry["ok"] and "open" in entry
    first = answer["legs"][body["legs"][0]["id"]]
    if change == "expired":
        answer["ttl_s"] = 0
    elif change == "revised":
        first["current"]["rev"] = "different"
    elif change == "forecast":
        first["current"]["read_rev"] = "different"
    elif change == "refused":
        first["ok"] = False
    elif change == "member":
        p.evaluate("__draft.R.me.member='different'")
    elif change in ("closed", "withheld"):
        p.evaluate("""kind => {
          const {R,T}=__draft,l=T.legs[0],r=R.boards[l.sport].recs.get(l.book+'|'+l.row_id);
          if(kind==='closed') r.event.lock_utc='2000-01-01T00:00:00Z';
          else r.scout.chance_withheld=true;
        }""", change)
    route.fulfill(json=answer)
    p.wait_for_function("!__draft.T.openBusy", timeout=5000)
    assert not p.locator(DIALOG + " a").count() and not p.locator(DIALOG + " button").count()


@pytest.mark.parametrize("wake", ["copy", "restore"])
def test_checked_draft_link_cannot_outlive_an_earlier_lock(hand, wake):
    p = hand
    assert submit(p)["automated"] is False
    p.wait_for_selector(DIALOG, timeout=6000)
    p.evaluate("""kind => {
      const {R,T}=__draft,l=T.legs[0],r=R.boards[l.sport].recs.get(l.book+'|'+l.row_id);
      r.event.lock_utc='2000-01-01T00:00:00Z';
      window.copied=[];
      Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>copied.push(text)}});
      if(kind==='copy')document.querySelector('#u-book-open [aria-label^="Copy link"]').click();
      else window.dispatchEvent(new Event('pageshow'));
    }""", wake)
    assert not p.locator(DIALOG).count() and not p.evaluate("copied")
