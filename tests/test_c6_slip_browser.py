"""Independent checker 6 (throwaway): a slip of two legs (one of them changes): the picks page and the panel with slow, failing and normal
answers of slip-explain / slip-advice / genie-slip. Printed: every state of the slip's text beside the row's numbers, sampled each 150 ms."""
import json, re
import pytest
import live_lines as ll
from tests.live5_harness import *  # noqa
from tests.n5_harness import DESK, PHONE, Page, Sport, engine, world  # noqa
from tests.test_expansion_main_board import expansion  # noqa
from tests.test_n5_places_browser import add

V = "cs2|underdog|11111111-0000-4000-8000-000000000001"
TX = """()=>{const T=e=>e.innerText.replace(/\\s+/g,' ').trim(),S=q=>[...document.querySelectorAll(q)].filter(e=>e.getClientRects().length).map(T).join(' ## ');
  return {row:T(document.querySelector(`#hub-rows>tr[data-record="%s"]`)||{innerText:'-'}).slice(0,230),leg:S('.u-leg').slice(0,500),dx:S('[id^=dx-slip]').slice(0,900),sum:S('.sb-sum--slip,.u-slip-metrics').slice(0,300),chk:S('.u-check,.u-checked,[class*=u-check]').slice(0,400)}}""" % V


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desk"])
@pytest.mark.parametrize("mode", ["plain", "slow", "503"])
@pytest.mark.parametrize("what", ["nums", "flip", "both"])
def test_slip(engine, world, size, mode, what, monkeypatch, capfd):
    monkeypatch.setenv("SCOUT_WB_SLIP_CHECK", "1"); monkeypatch.setenv("SCOUT_GENIE", "1"); monkeypatch.setenv("SCOUT_WB_GENIE_SLIP", "1")
    ll.EVERY_S = 2.0
    sp = Sport(world, "cs2"); sp.put("A"); sp.settle("A", V)
    with Page(engine, world, size, "cs2") as g:
        p = g.p
        rows = g.rows("cs2")
        other = [k for k, t in rows if "|underdog|" in k and k != V][0]
        add(p, V); add(p, other)
        if size is PHONE:
            p.evaluate("()=>document.querySelector('.sc-v3-tabs [data-v3-nav=slips],[data-hub=slip-open]')?.click()")
        p.wait_for_timeout(4500)
        chips = p.evaluate("()=>[...document.querySelectorAll('.dx-ask .dx-chips button')].filter(e=>e.getClientRects().length).map(e=>e.textContent)")
        p.evaluate("()=>{const b=[...document.querySelectorAll('[id^=dx-slip] button')].filter(e=>e.getClientRects().length&&/Explain this slip/.test(e.textContent))[0];b&&b.click()}")
        p.wait_for_timeout(2500)
        before = p.evaluate(TX)

        def held(r):
            p.wait_for_timeout(0)
            if mode == "503":
                r.fulfill(status=503, body='{"error":"busy"}', content_type="application/json", headers={"Retry-After": "2"})
            else:
                q.append(r)
        q = []
        if mode != "plain":
            for u in ("slip-explain", "slip-advice", "genie-slip"):
                p.route(re.compile(r"/api/upgrade/" + u), held)
        sp.put(what)
        said, last = [], None
        for n in range(80):
            p.wait_for_timeout(150)
            t = p.evaluate(TX)
            if t != last:
                said.append([n * 150, {k: v for k, v in t.items() if last is None or last[k] != v}]); last = t
        if mode != "plain":
            for u in ("slip-explain", "slip-advice", "genie-slip"):
                p.unroute(re.compile(r"/api/upgrade/" + u))
            for r in q:
                try: r.continue_()
                except Exception: pass
        p.wait_for_timeout(7000)
        end = p.evaluate(TX)
        with capfd.disabled():
            print("\nC6|" + json.dumps(["SLIP", engine.kind, size["width"], mode, what, chips, before, said, end, g.errs], ensure_ascii=True), flush=True)
