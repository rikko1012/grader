"""Live lines, what a member does while the open card still waits for its own reading (Dec 27, 2026). The row is a step ahead of the card then: a tap on Add, a
question and the results chart are of the numbers the card shows, never of the ones it has not said yet."""
import json
import time
import urllib.error
import urllib.request

import pytest

import live_lines as ll
import whop_auth
from tests.live4_harness import PHONE, Page, engine, env, play, world  # noqa: F401

RID = "11111111-0000-4000-8000-000000000001"
KEY = "cs2|underdog|" + RID
SAID = "This pick just updated. Check it, then add it."
TAB = "t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`).click()"
SEE = r"""()=>{const T=e=>(e?.innerText||'').replace(/\s+/g,' ').trim(),d=document.getElementById('hub-detail'),c=T(document.querySelector('#hub-decision'));
  return {head:T(d.querySelector('.v3p-sel3 h4')),chance:(T(d.querySelector('.h-dec-chance')).match(/[\d.]+%/)||[''])[0],stake:(c.match(/Stake ([\d.]+)U/)||['',''])[1],
    add:T(document.querySelector('#hub-decision [data-hub=detail-add]')),chart:(T(d).match(/dashed line = ([\d.]+)/)||['',''])[1],tiles:(T(d).match(/% vs ([\d.]+)/)||['',''])[1],
    answer:T(document.getElementById('hub-ask-out')),legs:(document.getElementById('hub-slip-content')?.textContent.match(/(?:Over|Under) [\d.]+ Kills/g)||[])}}"""
PRESS = "()=>document.querySelector('#hub-decision [data-hub=detail-add]').click()"
HEAR = f"()=>{{window.__said=0;new MutationObserver(()=>{{if(document.body.innerText.includes({json.dumps(SAID)}))__said=1}}).observe(document.body,{{childList:true,subtree:true,characterData:true}})}}"
FRAMES = "()=>{const see=" + SEE + ";window.__f=[];let was='';const f=()=>{const s=see(),k=JSON.stringify(s);if(k!==was){was=k;__f.push(s)}requestAnimationFrame(f)};f()}"


class Card:
    """vargo's Underdog card on a phone, open on one tab. busy = the server refuses the card's own reading, as it does when hundreds ask at once"""
    def __init__(self, g, world):  # noqa: F811
        self.p, self.w, self.busy = g.p, world, False
        self.p.route("**/api/upgrade/line?**", lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"temporarily_busy"}') if self.busy else r.fallback())
        self.p.evaluate(HEAR)

    def see(self):
        return self.p.evaluate(SEE)

    def step(self, **kw):
        """the server's row changes; back when the page's own row has it"""
        self.w.both(RID, **kw)
        self.p.wait_for_function("([k,l,p])=>{const r=ScoutV3.boardRecs()[k];return r&&r.offer.line===l&&Math.abs((r.scout.p_over??r.scout.p_side)-p)<.0006}", arg=[KEY, kw["line"], kw["p_over"]], timeout=30000)
        self.p.wait_for_timeout(300)

    def press(self):
        self.p.evaluate(PRESS)
        self.p.wait_for_timeout(400)
        return self.see()


@pytest.fixture
def card(engine, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setattr(ll, "EVERY_S", 1.0)
    with Page(engine, world, PHONE, "cs2", init="Math.random=()=>.9") as g:      # the card's own reading comes late in its time, never at once
        g.rows("cs2")
        g.open(KEY)
        yield Card(g, world)
        assert not g.errs, g.errs


def test_a_line_that_moved_is_shown_before_it_is_added(card):
    card.busy = True
    card.step(line=28.5, p_over=.655, proj=44.7, grade="B", units=.5)
    was = card.see()
    assert was["head"] == "Over 38.5" and was["add"] == "Add Over 38.5" and not was["legs"], was
    one = card.press()
    assert not one["legs"] and one["head"] == "Over 28.5" and one["add"] == "Add Over 28.5" and one["chance"] == "65.5%", one
    assert card.p.evaluate("()=>__said")
    assert card.press()["legs"] == ["Over 28.5 Kills"]


def test_a_letter_and_stake_that_changed_are_shown_before_they_are_added(card):
    card.busy = True
    was = card.see()
    card.step(line=38.5, p_over=.671, proj=46.6, grade="A", units=2.0)
    now = card.see()
    assert (now["chance"], now["stake"]) == (was["chance"], was["stake"]) and was["stake"] != "2", (was, now)
    one = card.press()
    assert not one["legs"] and (one["chance"], one["stake"]) == ("67.1%", "2"), one
    assert card.p.evaluate("()=>__said")
    assert card.press()["legs"] == ["Over 38.5 Kills"]


def test_add_takes_one_tap_when_the_card_says_the_present(card):
    one = card.press()
    assert one["legs"] == ["Over 38.5 Kills"] and not card.p.evaluate("()=>__said"), one


def test_an_answer_stands_on_the_card_it_is_about(card):
    p = card.p
    p.evaluate(TAB, "ask")
    p.wait_for_selector("#hub-detail [data-hub=genie-ask]", state="attached")
    was = card.see()["chance"]
    card.step(line=38.5, p_over=.655, proj=44.7, grade="B", units=.5)
    assert card.see()["chance"] == was != "65.5%"               # the card waits
    p.evaluate(FRAMES)
    p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-hub=genie-ask]')].find(b=>/projection/i.test(b.innerText+b.dataset.id)).click()")
    p.wait_for_function("()=>/\\d\\d\\.\\d/.test(document.getElementById('hub-ask-out')?.innerText||'')", timeout=45000)
    p.wait_for_timeout(1000)
    frames = p.evaluate("()=>__f")
    mixed = [f for f in frames if "44.7" in f["answer"] and f["chance"] != "65.5%"]
    assert not mixed, mixed[:2]
    assert "44.7" in frames[-1]["answer"], frames[-1]
    p.wait_for_timeout(33000)                                  # the card's own reading has come by now: the answer about these numbers stays
    end = card.see()
    assert "44.7" in end["answer"] and end["chance"] == "65.5%", end


def test_the_results_chart_goes_with_a_line_that_moved_and_lost_its_letter(card):
    p = card.p
    p.evaluate(TAB, "results")
    p.wait_for_function("()=>/dashed line = 38\\.5/.test(document.getElementById('hub-detail').innerText)", timeout=20000)
    card.busy = True
    p.evaluate(FRAMES)
    card.step(line=49.5, p_over=.523, proj=50.9, grade=None, units=0.0)
    p.wait_for_function("()=>document.querySelector('#hub-detail .v3p-sel3 h4').innerText.includes('49.5')", timeout=20000)
    p.wait_for_timeout(1500)
    frames = p.evaluate("()=>__f")
    assert frames[-1]["head"] == "Over 49.5" and frames[-1]["chart"] == "49.5", frames[-1]
    mixed = [f for f in frames if f["head"] and f["chart"] and not f["head"].endswith(" " + f["chart"]) or f["head"] and f["tiles"] and not f["head"].endswith(" " + f["tiles"])]
    assert not mixed, mixed[:2]


def test_live_answers_only_a_paying_member(world, monkeypatch):  # noqa: F811
    had = whop_auth.session
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": "unpaid", "name": "Tester", "ok": False} if v == "good-unpaid" else had(v))

    def ask(path, user):
        q = urllib.request.Request(world.url + path, headers={"Cookie": f"{whop_auth.COOKIE}={user}"} if user else {})
        try:
            with urllib.request.urlopen(q, timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    end = time.time() + 40
    while b'"cs2"' not in (a := ask("/api/upgrade/live?on=cs2", "good-live"))[1] and time.time() < end:
        ask("/api/upgrade/board?sport=cs2", "good-live")
        time.sleep(.5)
    v = json.loads(a[1])["b"]["cs2"]["v"]
    for path in ("/api/upgrade/live?on=cs2,nba", f"/api/upgrade/live?board=cs2&since={v}", "/api/upgrade/live?board=cs2&since=" + "0" * 24):
        for user in (None, "forged", "good-unpaid"):
            code, body = ask(path, user)
            assert code in (401, 402, 403, 404) and b'"b"' not in body and b"steps" not in body and v.encode() not in body and b"vargo" not in body, (path, user, code, body[:200])
            assert ask("/api/upgrade/board?sport=cs2", user)[0] == code, (path, user, code)
