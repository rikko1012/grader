"""The real player card handles a deferred calls archive without leaking between players."""
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401


def archive(row):
    over = row["side"] == "More"
    side = "over" if over else "under"
    call = dict(start="2023-01-09T18:00:00Z", logged_at="2023-01-09T17:45:00Z",
                match="hltv-7000123", player_source="hltv", player_id=row["player_id"],
                opponent="Against " + row["nick"], book=row["book"], line_type=row.get("odds_type", "standard"),
                stat=row["prop"], scope=row["scope"], line=35.5, actual=37 if over else 34,
                result=side, grader_side_won=True, counted=True, call=dict(side=side, p=0.63))
    return dict(sport="cs2", tab="calls", version="arch-1", player={"id": row["player_id"]}, calls=[call])


def score_packet(p):
    row = p.locator("#hub-detail .h-card-head").first.evaluate("el => el.__v3Card.row")
    return dict(identity=dict(sport="cs2", book=row["offer"]["platform"], id=row["offer"]["offer_id"],
                              revision=row["offer"]["revision"], stat=row["market"]["stat"],
                              period=row["market"]["period"], player=row["player"]["key"],
                              event_id=row["event"]["id"], history_until=row.get("history_until")),
                source="HLTV", details={"source": "HLTV"})


def shorten_calls_wait(p):
    # Complete the short retry intervals then control only the long pause.
    p.evaluate("""() => {
        const timer = window.setTimeout.bind(window);
        window.setTimeout = (fn,ms,...args) => {
            if (ms===18000) {
                window.delayedCalls=fn;
                return timer(fn,60000,...args);
            }
            return timer(fn,[3000,4000,6000,8000,10000,12000].includes(ms)?80:ms,...args);
        };
    }""")


@pytest.mark.parametrize("mode", ["arrive", "reverse", "leave", "complete", "partial", "error", "mismatch", "hidden"])
def test_only_partial_calls_can_recheck_once_when_the_same_scores_arrive(phone, env, monkeypatch, mode):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    monkeypatch.setenv("SCOUT_WB_CALLS", "1")
    rows = {r["id"]: r for r in env.rows}
    requested, scores, delayed = [], [], []

    def handle(route):
        q = parse_qs(urlsplit(route.request.url).query)
        if q.get("tab") != ["calls"]:
            return route.fulfill(json={"available": False})
        reply = archive(rows[q["id"][0]])
        requested.append(q)
        if len(requested) == 1 or mode == "partial":
            reply.update(calls=[], complete=mode == "complete")
            if mode == "reverse":
                delayed.append((route, reply))
                return
        route.fulfill(json=reply)

    def setup(page):
        page.route("**/api/upgrade/archive?*", handle)
        page.route("**/api/upgrade/player-research?*", lambda route: scores.append(route))

    p = phone("/#/board?sport=cs2", w=375, h=812, setup=setup)
    panel = p.locator("#hub-detail .rc-panel")
    picker = p.locator("#hub-detail .v3p-picker3 select")
    p.locator('#hub-rows tr[data-record^="cs2|"]').filter(has_text="vargo").first.locator(".h-player").first.click()
    picker.select_option("history")
    panel.wait_for()
    if mode == "reverse":
        panel.get_by_text("Checking saved records", exact=False).wait_for()
    elif mode == "complete":
        panel.get_by_text("No verified calls", exact=False).wait_for()
    else:
        panel.get_by_text("Checking match results", exact=False).wait_for()
    for _ in range(20):
        if scores and requested:
            break
        p.wait_for_timeout(50)
    assert len(requested) == len(scores) == 1
    if mode == "leave":
        picker.select_option("results")
    if mode == "hidden":
        p.evaluate("() => { Object.defineProperty(document, 'hidden', {value:true, configurable:true}) }")
    data = score_packet(p)
    if mode == "mismatch":
        data["identity"]["id"] = "another"
    scores[0].fulfill(json=data, status=503 if mode == "error" else 200)
    if mode == "hidden":
        p.wait_for_timeout(350)
        assert len(requested) == 1
        p.evaluate("() => { delete document.hidden; document.dispatchEvent(new Event('visibilitychange')) }")
    if delayed:
        p.wait_for_timeout(250)
        delayed[0][0].fulfill(json=delayed[0][1])
    if mode in ("arrive", "reverse", "hidden"):
        panel.get_by_text("vs Against vargo").wait_for(timeout=5000)
    elif mode in ("partial", "mismatch", "error"):
        panel.get_by_role("button", name="Check again").wait_for(timeout=5000)
    p.wait_for_timeout(250)
    assert picker.input_value() == ("results" if mode == "leave" else "history")
    assert len(requested) == (2 if mode in ("arrive", "reverse", "partial", "hidden") else 1)
    assert requested[-1] == requested[0] and len(scores) == 1


@pytest.mark.parametrize("view,outcome", [
    ("calls", "503"), ("calls", "pending"), ("picks", "503"), ("picks", "pending"),
    ("calls", "wrong-player"), ("picks", "empty"),
])
def test_score_recheck_keeps_partial_history(phone, env, monkeypatch, view, outcome):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    monkeypatch.setenv("SCOUT_WB_CALLS", "1")
    packets, picks, asked, scores = {}, [], [], []
    # Use the real /mine join even if a different vargo offer leads the board.
    for pick_id, row in enumerate((r for r in env.rows if r["nick"] == "vargo"), 70001):
        packets[row["id"]] = payload = archive(row)
        call = payload["calls"][0]
        call["pick_id"] = pick_id
        picks.append(dict(id=f"saved-{pick_id}", pick_id=pick_id, sport="cs2", platform=call["book"],
                          player_id=call["player_id"], nick=row["nick"], line_type=call["line_type"],
                          prop=call["stat"], scope=call["scope"], side=call["call"]["side"], line=call["line"],
                          tracked_at=call["logged_at"], start_utc=call["start"], match_slug=call["match"],
                          opponent="Tracked opponent", final=call["actual"], status="hit"))

    def handle(route):
        q = parse_qs(urlsplit(route.request.url).query)
        if q.get("tab") != ["calls"]:
            return route.fulfill(json={"available": False})
        asked.append(q)
        reply = packets[q["id"][0]]
        if len(asked) == 1:
            return route.fulfill(json=dict(reply, complete=False))
        if outcome == "pending" and len(asked) <= 8:
            return route.fulfill(status=202, json=dict(sport="cs2", tab="calls", pending=True))
        if len(asked) == 2:
            if outcome == "503":
                return route.fulfill(status=503, json={"error": "unavailable"})
            if outcome == "wrong-player":
                return route.fulfill(json=dict(reply, complete=True, player={"id": 99999}, calls=[]))
            if outcome == "empty":
                return route.fulfill(json=dict(reply, complete=True, calls=[]))
        original = reply["calls"][0]
        extra = dict(original, match="hltv-7000124", opponent="Recovered opponent", pick_id=80001,
                     start="2023-01-10T18:00:00Z", logged_at="2023-01-10T17:45:00Z")
        route.fulfill(json=dict(reply, complete=True, calls=[original, extra]))

    def setup(page):
        page.route("**/api/upgrade/archive?*", handle)
        page.route("**/api/upgrade/player-research?*", lambda route: scores.append(route))
        page.route("**/api/upgrade/mine", lambda route: route.fulfill(json=dict(
            member=route.request.headers["x-upgrade-member"], receipts=picks, slips=[], rev=1)))

    p = phone("/#/board?sport=cs2", w=375, h=812, setup=setup)
    panel = p.locator("#hub-detail .rc-panel")
    picker = p.locator("#hub-detail .v3p-picker3 select")
    p.locator('#hub-rows tr[data-record^="cs2|"]').filter(has_text="vargo").first.locator(".h-player").first.click()
    picker.select_option("history")
    hint = "Only part of this archive is available."
    panel.get_by_text(hint, exact=False).wait_for()
    mine = panel.get_by_role("button", name="My picks · 1")
    mine.wait_for()
    if view == "picks":
        mine.click()

    def check_view(partial):
        assert picker.input_value() == "history"
        assert panel.locator(f'[data-rc-action="{view}"]').get_attribute("aria-pressed") == "true"
        assert panel.evaluate("el => el.__rc.incomplete") is partial
        text = panel.inner_text()
        assert "Past calls are unavailable" not in text and "37 · Hit" in text
        if view == "picks":
            assert "My past picks" in text and "vs Tracked opponent" in text
            assert "vs Against vargo" not in text and "vs Recovered opponent" not in text
        else:
            assert "vs Against vargo" in text and "You · Over 35.5 · Hit" in text
            assert (hint in text) is partial

    check_view(True)
    assert len(asked) == len(scores) == 1
    if outcome == "pending":
        shorten_calls_wait(p)
    scores[0].fulfill(json=score_packet(p))
    if outcome == "empty":
        panel.get_by_text("No verified calls", exact=False).wait_for()
        assert not panel.locator("table, .rc-mode, .rc-retry").count()
        assert not panel.evaluate("el => el.__rc.incomplete")
        assert picker.input_value() == "history" and asked == [asked[0]] * 2
    else:
        retry = panel.get_by_role("button", name="Check now" if outcome == "pending" else "Retry", exact=True)
        retry.wait_for()
        count = 8 if outcome == "pending" else 2
        assert asked == [asked[0]] * count
        check_view(True)
        retry.click()
        panel.get_by_role("button", name="Calls · 2").wait_for()
        check_view(False)
        assert not panel.locator(".rc-retry").count()
        if view == "picks":
            panel.get_by_role("button", name="Calls · 2").click()
        assert "vs Recovered opponent" in panel.inner_text()
        assert asked == [asked[0]] * (count + 1)
    assert len(scores) == 1 and not p.errors, p.errors


@pytest.mark.parametrize("mode", ["complete", "leave", "close", "switch", "late", "long", "manual", "abandon"])
def test_calls_pending_on_history(phone, env, monkeypatch, mode):
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "1")
    monkeypatch.setenv("SCOUT_WB_CALLS", "1")
    rows = {r["id"]: r for r in env.rows}
    asked, held = [], []

    def handle(route):
        q = parse_qs(urlsplit(route.request.url).query)
        if q.get("tab") != ["calls"]:
            return route.fulfill(json={"available": False})
        row = rows[q["id"][0]]
        asked.append((row["nick"], q))
        if len(asked) == 1 or (mode in ("long", "manual", "abandon") and len(asked) <= 7):
            return route.fulfill(status=202, json={"sport": "cs2", "tab": "calls", "pending": True})
        if mode == "late" and row["nick"] == "vargo":
            held.append((route, row))
            return
        route.fulfill(json=archive(row))

    def setup(page):
        page.route("**/api/upgrade/archive?*", handle)

    p = phone("/#/board?sport=cs2", w=390, h=844, setup=setup)
    panel = p.locator("#hub-detail .rc-panel")
    picker = p.locator("#hub-detail .v3p-picker3 select")

    def history(player):
        p.locator('#hub-rows tr[data-record^="cs2|"]').filter(has_text=player).first.locator(".h-player").first.click()
        picker.select_option("history")
        panel.wait_for()

    if mode in ("long", "manual", "abandon"):
        shorten_calls_wait(p)
    history("vargo")
    if mode in ("long", "manual", "abandon"):
        check = panel.get_by_role("button", name="Check now")
        check.wait_for()
        assert len(asked) == 7
        assert "No verified calls" not in panel.inner_text() and "unavailable" not in panel.inner_text()
        if mode == "abandon":
            picker.select_option("results")
            p.evaluate("() => window.delayedCalls()")
            p.wait_for_timeout(200)
            assert len(asked) == 7 and not panel.is_visible()
            return
        if mode == "manual":
            check.click()
        p.evaluate("() => window.delayedCalls()")
        panel.get_by_text("vs Against vargo").wait_for()
        assert "37 · Hit" in panel.inner_text()
        assert len(asked) == 8 and asked[-1] == asked[0]
        return
    panel.get_by_text("Checking past calls for this line", exact=False).wait_for()
    assert asked[0][1].get("defer") == ["1"]
    if mode == "complete":
        panel.get_by_text("vs Against vargo").wait_for()
        assert "37 · Hit" in panel.inner_text()
        assert len(asked) == 2 and asked[0] == asked[1]
    elif mode in ("leave", "close"):
        if mode == "leave":
            picker.select_option("results")
        else:
            p.keyboard.press("Escape")
            p.locator("#hub-card").wait_for(state="hidden")
        p.wait_for_timeout(3400)
        assert len(asked) == 1 and not panel.is_visible()
    else:
        if mode == "late":
            p.wait_for_timeout(3400)
            assert len(held) == 1
        p.keyboard.press("Escape")
        p.locator("#hub-card").wait_for(state="hidden")
        # Check even a result immediately replaced during the next card's draw.
        p.evaluate("""() => {
            window.ghostCall = false;
            new MutationObserver(changes => {
                if (changes.some(c => [...c.addedNodes].some(n => n.textContent.includes('Against vargo'))))
                    window.ghostCall = true;
            }).observe(document.getElementById('hub-detail'), {subtree:true, childList:true});
        }""")
        history("orlo")
        panel.get_by_text("vs Against orlo").wait_for()
        if mode == "late":
            route, row = held.pop()
            with p.expect_response(lambda response: response.url == route.request.url):
                route.fulfill(json=archive(row))
            p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        else:
            p.wait_for_timeout(3400)
        names = [name for name, _ in asked]
        assert names == (["vargo", "vargo", "orlo"] if mode == "late" else ["vargo", "orlo"])
        assert "Against orlo" in panel.inner_text() and "Against vargo" not in panel.inner_text()
        assert not p.evaluate("window.ghostCall")
    assert not p.errors, p.errors
