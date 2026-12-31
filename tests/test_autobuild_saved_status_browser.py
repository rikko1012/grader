"""R1 2026-11-30, finding A (a saved Auto-build batch looked current after its games had passed), in a real browser against the real
Handler with fixture data only (tests/test_upgrade_browser.py env; the v3 interface, SCOUT_UI_V3=1), at 390x844 and 1280x900.

A saved batch reads Current / Needs recheck / Partly started / Historical by the SERVER's clock (the Date header of the API answers),
its saved start times, the boards on the page and this visit's recheck answers; each leg says what changed since generation (Started /
No longer on the board / Line moved a -> b / side no longer offered); old chances and payouts are labelled as the values at generation;
a slip with a started pick cannot be opened (no recheck is even sent) and Generate a fresh batch is one click away, with the saved
batch's own settings; a batch saved before batches carried the server's build time reads Needs recheck, never Historical by inference;
an unreadable batch says so; a failed recheck keeps the batch and the draft; a failed Generate keeps the earlier batch with its status.
Nothing is deleted and no chance, side, stake or grade changes. AB_SHOTS=<folder> keeps a screenshot per state (all are fixture data)."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.test_ui_v3_browser import v3_page, PHONE, DESK
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401

SHOTS = Path(os.environ.get("AB_SHOTS") or "")
GEN_DONE = ("!document.querySelector('#hub-generate').disabled && (document.querySelector('#hub-generated .h-generated-card li')"
            " || /\\w/.test(document.querySelector('#hub-generation-status').textContent))")
RECHECK = "**/api/upgrade/recheck"


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        w = p.viewport_size["width"]
        p.screenshot(path=str(SHOTS / f"fixture-{name}-{w}.png"), full_page=False)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def state(p):
    return p.evaluate("fetch('/api/upgrade/state').then(r=>r.json())")


def save_studio(p, studio):
    st = state(p)
    code = p.evaluate("([rev,studio])=>fetch('/api/upgrade/state',{method:'POST',headers:{'Content-Type':'application/json'},"
                      "body:JSON.stringify({rev,studio})}).then(r=>r.status)", [st["rev"], studio])
    assert code == 200, code


def generate(p, env, slips=2):
    p.goto(env.url + "/#/slips?tab=build")
    p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
    p.locator('#hub-generation-sports input[value=lol]').uncheck()
    p.evaluate(f"(()=>{{const s=document.getElementById('hub-generation-slips');s.value='{slips}';s.dispatchEvent(new Event('change',{{bubbles:true}}))}})()")
    p.locator('#hub-generate').click()
    p.wait_for_function(GEN_DONE, timeout=30000)
    assert p.locator('#hub-generated .h-generated-card').count() == slips, p.locator('#hub-generation-status').inner_text()
    for _ in range(50):                                       # saved to the account
        st = state(p)
        if len((st.get("studio") or {}).get("slips") or []) == slips:
            return st["studio"]
        p.wait_for_timeout(200)
    pytest.fail("batch not saved")


def reopen(p, env):
    p.goto(env.url + "/#/slips?tab=build")
    p.reload()
    p.wait_for_selector('#hub-generated .h-generated-card', timeout=30000, state="attached")   # a historical batch is folded


def head_state(p):
    return p.locator('#hub-generated .h-batch-head .h-batch-state').text_content().strip()   # also inside a folded batch


def count_rechecks(p):
    seen = []
    p.on("request", lambda r: seen.append(r.url) if "/api/upgrade/recheck" in r.url else None)
    return seen


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_research_decision_and_build_time_note_survive_reload(browser, env, monkeypatch, size):
    import entry_comparison
    import slip_quality

    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    monkeypatch.setenv("CS2_COMPARE_ENTRY", "1")
    note = "At build time on Underdog · <player> Over 25.5 → 24.5. Confirm both payouts in-app."
    monkeypatch.setattr(entry_comparison, "compare", lambda *args: {"note": note})
    monkeypatch.setattr(slip_quality, "payout", lambda book, entry, legs: {"entry_type": entry, "multiple": 3.0})
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        batch = generate(p, env, slips=1)
        s = batch["slips"][0]
        assert s["decision"]["kind"] == "research"
        assert s["decision"]["units_final"] == 0 and s["decision"]["eligible"] is False
        assert s["payout"]["multiple"] and s["why"].endswith(note)
        for reload_page in (False, True):
            if reload_page:
                reopen(p, env)
                first = p.locator("#hub-generated .h-history-note").text_content()  # the boards may not be read yet: no stake is denied
                assert "Check the final payout in your app." in first and "No stake is recommended" not in first
                p.wait_for_selector("#hub-generated .h-gen-stake", timeout=20000)  # they come without a tap when the board does
            p.locator('#hub-generated .h-batch-about > summary').click()     # launch 2.11: what explains a batch is behind one line
            generated = p.locator("#hub-generated")
            text = generated.inner_text()                                    # the picks print the board's stakes, so the sentence says whose they are
            assert re.search(r"Stake [\d.]+U", text) and "Each stake is for that pick, not for the whole slip. Check the final payout in your app." in text
            assert "Research drafts" not in text and "No stake is recommended" not in text
            metrics = generated.locator(".h-batch-range").inner_text()
            assert "Base payout" in metrics and "All-hit payout" not in metrics
            why = generated.locator(".h-batch-why")
            assert why.is_visible() and note in why.inner_text()
            assert why.evaluate("e=>e.scrollWidth<=e.clientWidth+1 && e.scrollHeight<=e.clientHeight+1")
            no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_batch_whose_picks_print_no_stake_says_so(browser, env, monkeypatch):
    def no_stakes(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k != "if-none-match"})
        d = r.json()
        for x in d.get("records") or []:
            x["scout"]["units"] = 0
        route.fulfill(response=r, json=d)
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        p.route("**/api/upgrade/board**", no_stakes)
        p.reload()                                                # a board read in the last ten seconds is not asked for again by Generate
        p.wait_for_function("!!window.ScoutV3")
        assert generate(p, env, slips=1)["slips"][0]["decision"]["kind"] == "research"
        assert set(p.locator("#hub-generated .h-gen-stake").all_inner_texts()) <= {"Stake 0U"}
        p.locator('#hub-generated .h-batch-about > summary').click()
        text = p.locator("#hub-generated").inner_text()
        assert "Research drafts \u00b7 0U. Check the final payout in your app. No stake is recommended." in text and "Each stake is for" not in text
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_fresh_batch_reads_current_and_keeps_server_built_at(browser, env, monkeypatch, size, theme):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, theme)
    try:
        studio = generate(p, env)
        assert studio["built_at"] and re.match(r"^\d{4}-\d\d-\d\dT", studio["built_at"])          # the server's build time is kept
        assert {"cs2", "nba", "nfl"} <= set(studio["snapshots"])                                    # each ticked sport's board build
        assert all(l["start_utc"] for s in studio["slips"] for l in s["legs"])
        assert head_state(p) == "Current"
        assert p.locator('#hub-generated .h-gen-at').count() == 0                                   # fresh values carry no label
        assert "at generation" not in p.locator('#hub-generated .h-batch-range').first.inner_text()
        assert p.locator('#hub-generated [data-hub=use-generated]:not([disabled])').count() == 2
        no_h_scroll(p)
        p.locator('#hub-generated').scroll_into_view_if_needed()
        shot(p, f"after-current-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_saved_batch_with_started_legs_reads_historical(browser, env, monkeypatch, size, theme):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, theme)
    try:
        studio = generate(p, env)
        past = iso(datetime.now(timezone.utc) - timedelta(hours=5))
        for s in studio["slips"]:
            for l in s["legs"]:
                l["start_utc"] = past
        studio["built_at"] = iso(datetime.now(timezone.utc) - timedelta(hours=6))
        save_studio(p, studio)
        reopen(p, env)
        seen = count_rechecks(p)
        assert head_state(p) == "Historical"
        status = p.locator('#hub-generated .h-batch-status').inner_text()
        assert "Every game in this batch has started" in status and "values at generation" in status
        legs = p.locator('#hub-generated .h-generated-card li')
        assert p.locator('#hub-generated .h-leg-state[data-state=started]').count() == legs.count()
        assert p.locator('#hub-generated .h-gen-at').count() == legs.count()
        assert "All-hit chance at generation" in p.locator('#hub-generated .h-batch-range').first.text_content()
        for b in p.locator('#hub-generated .h-generated-card footer [data-hub=use-generated], #hub-generated .h-generated-card footer [data-hub=open-generated]').all():
            assert b.is_disabled()
            reason = p.locator('#' + b.get_attribute('aria-describedby'))
            assert "has started" in reason.text_content() and "cannot be opened" in reason.text_content()
        p.locator('#hub-generated [data-hub=use-generated]').first.dispatch_event('click')         # even a forced press sends nothing
        p.wait_for_timeout(300)
        assert seen == []
        assert p.locator('#hub-generated .h-batch-status [data-hub=fresh-batch]').is_visible()
        assert state(p)["studio"]["slips"] == studio["slips"]                                      # kept, never deleted
        # audit-ev-1210: the expired batch folds under the generation controls (its status and fresh batch stay out); one tap opens it
        fold = p.locator('#hub-generated details.h-batch-old')
        assert fold.count() == 1 and fold.get_attribute('open') is None
        assert 'Earlier batch' in fold.locator(':scope > summary').inner_text() and 'every game has started' in fold.locator(':scope > summary').inner_text()
        assert not p.locator('#hub-generated .h-generated-card').first.is_visible()
        no_h_scroll(p)
        shot(p, f"after-historical-{theme}")
        fold.locator(':scope > summary').click()
        assert fold.get_attribute('open') is not None and p.locator('#hub-generated .h-generated-card').first.is_visible()
        p.locator('#hub-generated .h-generated-card').first.scroll_into_view_if_needed()
        shot(p, f"after-historical-card-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_partly_started_batch_marks_each_leg(browser, env, monkeypatch, size):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        studio = generate(p, env)
        first = studio["slips"][0]["legs"][0]["id"]
        past = iso(datetime.now(timezone.utc) - timedelta(minutes=30))
        n = 0
        for s in studio["slips"]:
            for l in s["legs"]:
                if l["id"] == first:
                    l["start_utc"] = past
                    n += 1
        save_studio(p, studio)
        reopen(p, env)
        assert head_state(p) == "Partly started"
        assert p.locator('#hub-generated .h-leg-state[data-state=started]').count() == n
        assert f"{n} of " in p.locator('#hub-generated .h-batch-status').inner_text()
        card = p.locator('#hub-generated .h-generated-card').first
        assert card.locator('[data-hub=use-generated]').is_disabled()
        assert card.get_attribute('data-state') in ("partly_started", "historical")
        assert card.locator('[data-hub=fresh-batch]').is_visible()
        others = [x for x in p.locator('#hub-generated .h-generated-card').all() if x.locator('.h-leg-state[data-state=started]').count() == 0]
        for o in others:                                                   # a slip with no started pick can still be opened (rechecked first)
            assert not o.locator('[data-hub=use-generated]').is_disabled()
            assert o.locator('[data-hub=use-generated]').inner_text().startswith('Recheck and ')
        no_h_scroll(p)
        shot(p, "after-partly-started")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_legacy_batch_without_timestamps_reads_needs_recheck(browser, env, monkeypatch, size):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        studio = generate(p, env)
        studio.pop("built_at")
        studio.pop("snapshots")
        for s in studio["slips"]:
            for l in s["legs"]:
                l.pop("start_utc")
        save_studio(p, studio)
        reopen(p, env)
        assert head_state(p) == "Needs recheck"                            # never Historical by inference
        status = p.locator('#hub-generated .h-batch-status').inner_text()
        assert "Saved before batches recorded the server build time" in status and "values at generation" in status
        assert p.locator('#hub-generated .h-leg-state[data-state=started]').count() == 0
        use = p.locator('#hub-generated [data-hub=use-generated]').first
        assert not use.is_disabled() and use.inner_text() == 'Recheck and open in My slip'
        assert p.locator('#hub-generated .h-gen-at').count() == p.locator('#hub-generated .h-generated-card li').count()
        no_h_scroll(p)
        shot(p, "after-legacy-needs-recheck")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_aged_batch_reads_needs_recheck_and_labels_values(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        studio = generate(p, env)
        studio["built_at"] = iso(datetime.now(timezone.utc) - timedelta(minutes=11))      # past the 10-minute window, no leg started
        save_studio(p, studio)
        reopen(p, env)
        assert head_state(p) == "Needs recheck"
        assert "Generated more than 10 minutes ago" in p.locator('#hub-generated .h-batch-status').inner_text()
        assert p.locator('#hub-generated .h-gen-at').count() > 0
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_device_clock_two_days_ahead_still_reads_current(browser, env, monkeypatch):
    """The status is anchored to the server's clock (the Date header), not the device's: a phone two days fast does not call a fresh
    batch historical, and a phone two days slow would not call a passed one current."""
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        p.add_init_script("""(()=>{const off=2*86400000,D=Date;class F extends D{constructor(...a){if(a.length)super(...a);else super(D.now()+off)}
          static now(){return D.now()+off}}window.Date=F;})()""")
        p.reload()                                       # a hash change keeps the document: reload so the fast clock is in from the start
        p.wait_for_selector('#hub-studio-section:not([hidden])', timeout=30000, state="attached")
        generate(p, env)
        assert p.evaluate("Date.now()") - datetime.now(timezone.utc).timestamp() * 1000 > 86400000      # the fake clock is in place
        assert head_state(p) == "Current"
        assert p.locator('#hub-generated .h-leg-state[data-state=started]').count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


def test_recheck_refusal_marks_each_changed_leg_and_keeps_the_draft(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        studio = generate(p, env)
        legs = studio["slips"][0]["legs"]

        def refuse(route):
            r = route.fetch()
            d = r.json()
            a, b = legs[0]["id"], legs[1]["id"]
            if a in d["legs"]:
                d["legs"][a].update(ok=False, problems=[{"check": 0, "code": "locked", "text": "Match started."}])
            if b in d["legs"]:
                cur = dict(d["legs"][b].get("current") or {}, line=legs[1]["line"] + 1)
                d["legs"][b].update(ok=False, current=cur, problems=[{"check": 1, "code": "moved", "text": "Line moved.", "swap": True}])
            for e in d["entries"].values():
                e["ok"] = False
            route.fulfill(response=r, json=d)
        p.route(RECHECK, refuse)
        card = p.locator('#hub-generated .h-generated-card').first
        card.locator('[data-hub=use-generated]').click()
        p.wait_for_function("document.querySelector('#hub-batch-message-0').textContent.startsWith('Not opened')", timeout=15000)
        card = p.locator('#hub-generated .h-generated-card').first
        msg = p.locator('#hub-batch-message-0').inner_text()
        assert "Started: " + legs[0]["player"] in msg and "Your draft was kept." in msg
        assert card.locator('.h-leg-state[data-state=started]').count() == 1
        moved = card.locator('.h-leg-state[data-state=moved]').inner_text()
        assert moved == f"Line moved {legs[1]['line']:g} → {legs[1]['line'] + 1:g}"
        assert card.locator('[data-hub=use-generated]').is_disabled()           # now known started: it cannot be opened
        assert not (state(p).get("slip") or {}).get("legs")                       # My slip untouched
        assert len(state(p)["studio"]["slips"]) == 2
        shot(p, "after-recheck-refusal")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_recheck_outage_keeps_batch_draft_and_status(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        generate(p, env)
        p.route(RECHECK, lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"busy"}'))
        p.locator('#hub-generated [data-hub=use-generated]').first.click()
        p.wait_for_function("document.querySelector('#hub-batch-message-0').textContent.length>0", timeout=15000)
        assert p.locator('#hub-batch-message-0').inner_text() == 'Could not recheck this slip. Your draft was kept. Try again.'
        assert p.locator('#hub-generated .h-generated-card').count() == 2
        assert head_state(p) == "Current"                                          # an outage says nothing about the legs
        assert p.locator('#hub-generated .h-leg-state').count() == 0
        assert not (state(p).get("slip") or {}).get("legs")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_failed_generate_keeps_the_earlier_batch_with_its_status(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        studio = generate(p, env)
        p.route(RECHECK, lambda r: r.fulfill(status=503, content_type="application/json", body='{"error":"busy"}'))
        p.locator('#hub-generate').click()
        p.wait_for_function("document.querySelector('#hub-generation-status').textContent.includes('draft was kept')", timeout=20000)
        assert 'Your earlier batch stays below with its status.' in p.locator('#hub-generation-status').inner_text()
        assert p.locator('#hub-generated .h-generated-card').count() == 2
        assert 'The latest Generate did not finish.' in p.locator('#hub-generated .h-batch-status').inner_text()
        assert head_state(p) in ("Current", "Needs recheck")
        assert state(p)["studio"]["slips"] == studio["slips"]
        shot(p, "after-failed-generate-keeps-batch")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_unreadable_saved_batch_says_so(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        studio = generate(p, env)
        for s in studio["slips"]:
            s["legs"][0]["sport"] = "darts"                                         # a leg this page cannot read
        save_studio(p, studio)
        p.goto(env.url + "/#/slips?tab=build")
        p.reload()
        p.wait_for_function("(document.querySelector('#hub-generated .h-empty h3')||{}).textContent==='An earlier batch could not be read'",
                            timeout=30000)      # the first paint shows the plain empty state until the saved state arrives
        assert p.locator('#hub-generated .h-empty h3').inner_text() == 'An earlier batch could not be read'
        assert p.locator('#hub-generated [data-hub=fresh-batch]').is_visible()
        shot(p, "after-unreadable-batch")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_fresh_batch_regenerates_with_the_saved_settings(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        studio = generate(p, env)
        past = iso(datetime.now(timezone.utc) - timedelta(hours=2))
        for s in studio["slips"]:
            for l in s["legs"]:
                l["start_utc"] = past
        studio["options"]["count"] = 1
        save_studio(p, studio)
        reopen(p, env)
        p.evaluate("(()=>{const s=document.getElementById('hub-generation-slips');s.value='4';s.dispatchEvent(new Event('change',{bubbles:true}))})()")
        asked = []
        p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/generate?" in r.url else None)
        assert head_state(p) == "Historical"
        p.locator('#hub-generated .h-batch-status [data-hub=fresh-batch]').click()
        p.wait_for_function(GEN_DONE + " && document.querySelector('#hub-generated .h-batch-state').textContent==='Current'", timeout=30000)
        assert asked and "slips=1" in asked[0] and "platform=prizepicks" in asked[0]
        assert p.evaluate("document.getElementById('hub-generation-slips').value") == "1"
        assert p.locator('#hub-generated .h-generated-card').count() == 1
        assert not p.errors, p.errors
    finally:
        c.close()


def test_prizepicks_flex_cannot_pick_two_and_cards_name_the_entry_type(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        generate(p, env)
        assert p.locator('#hub-generated .h-generated-card > header strong').first.text_content() == 'PrizePicks · Power'
        p.evaluate("(()=>{const s=document.getElementById('hub-generation-count');s.value='2';s.dispatchEvent(new Event('change',{bubbles:true}))})()")
        p.evaluate("(()=>{const s=document.getElementById('hub-generation-type');s.value='flex';s.dispatchEvent(new Event('change',{bubbles:true}))})()")
        assert p.evaluate("document.querySelector('#hub-generation-count option[value=\"2\"]').disabled")
        assert p.evaluate("document.getElementById('hub-generation-count').value") == "3"        # the nearest allowed count, never 6
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_changed_chance_or_an_outage_never_reads_as_a_moved_line(browser, env, monkeypatch):
    """A refusal whose line is unchanged (the chance changed: display_mismatch) shows the server's own words, never 'Line moved x -> x';
    a problem the server marks retry (board_failed) says nothing about the leg and puts no change chip on it."""
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        studio = generate(p, env)
        legs = studio["slips"][0]["legs"]

        def refuse(route):
            r = route.fetch()
            d = r.json()
            a, b = legs[0]["id"], legs[1]["id"]
            if a in d["legs"]:
                d["legs"][a].update(ok=False, problems=[{"check": 2, "code": "display_mismatch", "text": "Grader's read changed: now Over 57.0%.", "swap": True}])
            if b in d["legs"]:
                d["legs"][b].update(ok=False, problems=[{"check": 1, "code": "board_failed", "text": "Grader could not read the board just now.", "retry": True}])
            for e in d["entries"].values():
                e["ok"] = False
            route.fulfill(response=r, json=d)
        p.route(RECHECK, refuse)
        card = p.locator('#hub-generated .h-generated-card').first
        card.locator('[data-hub=use-generated]').click()
        p.wait_for_function("document.querySelector('#hub-batch-message-0').textContent.startsWith('Not opened')", timeout=15000)
        card = p.locator('#hub-generated .h-generated-card').first
        chip = card.locator('.h-leg-state[data-state=moved]')
        assert chip.count() == 1 and chip.inner_text() == "Grader's read changed: now Over 57.0%."
        assert "→" not in card.inner_text()
        assert card.locator('li').nth(1).locator('.h-leg-state').count() == 0          # not checked: no chip, not even Unchanged
        assert "Grader's read changed" in p.locator('#hub-batch-message-0').inner_text()
        assert not (state(p).get("slip") or {}).get("legs")
        assert not p.errors, p.errors
    finally:
        c.close()
