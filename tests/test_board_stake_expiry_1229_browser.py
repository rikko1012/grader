"""Auto-build must recheck the active allocation on a tap, even before a repaint."""
from datetime import datetime, timezone
from email.utils import formatdate

import pytest

import server
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_grade_donor_clock_1228_browser import open_read, sample
from tests.test_grade_every_1223 import NOW
from tests.test_member_fetch_1226_browser import until
from tests.test_upgrade_browser import no_h_scroll


def board_read(phone, monkeypatch, sport, pricing, seconds=28):
    for key in ("SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GRADE_EVERY", "SCOUT_EVERY_TRACK",
                "SCOUT_DRAFT_TERMS", "SCOUT_BUILD_MODES", "SCOUT_GA_CLIENT_GUARD"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", pricing)
    monkeypatch.setenv("SCOUT_GRADE_VALUE", pricing)
    row = sample(2, "prizepicks", .743, 600)
    row.update(sport=sport, research_only=True, slip_ok=False, manual_track=sport == "nba")
    row["scout"].update(ga="ga-1", units_model=0, stake_basis="board", stake_until=NOW+seconds,
                        stake_reason="Board stake 1U. The sport model assigned 0U.")
    def paired_clock(*args, **kw):
        original = kw["setup"]

        def setup(page):
            original(page)
            # render() freezes Date.now and advances it on afterDeadline().
            # Feed performance.now the very same elapsed time in this fixture.
            # Otherwise a slow runner simulates a device-clock adjustment.
            page.add_init_script("""
                Object.defineProperty(performance, 'now', {
                    configurable: true, value: () => Date.now() - %d
                });
            """ % (NOW * 1000))
        return phone(*args, **dict(kw, setup=setup))

    page, line, card, _ = open_read(paired_clock, monkeypatch, row, NOW)
    # The shell and its stake paint before /line verifies the actionable offer.
    card.locator('[data-hub="detail-add"]:enabled').wait_for()
    return page, line, card


def test_expiry_during_split_paint_clears_the_source_note(phone, monkeypatch):
    page, line, card = board_read(phone, monkeypatch, "nba", "0")
    page.locator("#hub-detail > .v3p-tabs3").wait_for(state="attached")
    note = card.locator(".h-allocation")                     # the one sentence that says where the stake comes from
    assert note.inner_text() == "Board stake 1U. The sport model assigned 0U."
    assert not card.locator("[data-size-source]").count()
    # Exercise the interval before a slow second paint without relying on
    # how many milliseconds a given runner spends opening the card.
    head = page.locator("#hub-detail > .h-card-head")
    head.evaluate("h=>h.__v3pStep=2")
    page.evaluate("t=>afterDeadline(t)", (NOW+28)*1000)
    assert head.evaluate("h=>h.__v3pStep") == 2
    assert not card.locator('[data-hub="build-around"]').count()
    assert "1U" not in line.inner_text()
    assert note.inner_text() == "Board stake expired. Refresh this line. Stake 0U."
    assert "74.3%" in card.inner_text() and not page.errors


@pytest.mark.parametrize("slow_start", [False, True])
@pytest.mark.parametrize("initial_time", [True, False], ids=["dated", "undated"])
def test_late_comparison_cannot_restore_an_expired_board_stake(phone, monkeypatch, slow_start, initial_time):
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    skew = 2 if initial_time else 0
    pending, clock = [], [formatdate(NOW-2, usegmt=True) if initial_time else ""]

    def delayed(*args, **kw):
        original = kw["setup"]

        def setup(page):
            original(page)
            # Both an initial Date and no usable Date on the original board.
            monkeypatch.setattr(server.Handler, "date_time_string",
                                lambda self, timestamp=None: clock[0])
            page.route("**/api/upgrade/market-edge?*", lambda route: pending.append(route))
            page.add_init_script("""{
              const read = Response.prototype.json;
              Response.prototype.json = async function(...args) {
                const value = await read.apply(this, args);
                if (this.url.includes('/api/upgrade/market-edge?')) window.comparisonRead = window.scoutNow();
                return value;
              };
            }""")
        return phone(*args, **dict(kw, setup=setup))

    page, line, card = board_read(delayed, monkeypatch, "nba", "0", seconds=4)
    anchor = card.locator('[data-hub="build-around"]')
    assert anchor.is_visible() and "Board stake 1U" in card.inner_text()
    until(page, lambda: pending)
    assert page.evaluate("[Date.now(), scoutNow()]") == [NOW*1000, (NOW-skew)*1000]
    if slow_start:
        # Hold the same pending response across a slow startup and an intervening
        # advance. The stake is valid before the deadline, even on this path.
        page.wait_for_timeout(1250)
        page.evaluate("t=>afterDeadline(t)", NOW*1000)
        assert page.evaluate("[performance.now(), scoutNow()]") == [1000*skew, NOW*1000]
        assert anchor.is_visible() and "Board stake 1U" in card.inner_text()
    clock[0] = ""  # No later fixture can replace the delayed response's clock.
    due = (NOW+4)*1000
    page.evaluate("t=>afterDeadline(t)", due)
    assert page.evaluate("[performance.now(), scoutNow()]") == [(4+skew)*1000, due]
    assert not anchor.count() and "1U" not in card.inner_text()
    # A second paint or a side change must not hide a brief restoration.
    page.evaluate("""() => {
        window.restoredGrant = false;
        const card = document.querySelector('#hub-detail');
        new MutationObserver(() => {
            if (card.querySelector('[data-hub="build-around"]') || card.innerText.includes('1U'))
                window.restoredGrant = true;
        }).observe(card, {subtree:true, childList:true, characterData:true, attributes:true});
    }""")
    sent = NOW+2
    stamp = datetime.fromtimestamp(sent, timezone.utc).isoformat(timespec="milliseconds")
    pending[0].fulfill(json=dict(sport="nba", as_of=stamp, min_books=2, gap_min=1, props={}, rows={}),
                       headers={"Date": formatdate(sent, usegmt=True), "X-Served-At": stamp})
    page.wait_for_function("!!window.comparisonRead")
    assert page.evaluate("[window.comparisonRead, scoutNow()]") == [due, due]
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert not anchor.count() and "1U" not in card.inner_text() and not page.evaluate("restoredGrant")
    for side in ("under", "over"):
        card.locator(f'[data-hub="history-side"][data-id="{side}"]').tap()
    assert not page.evaluate("restoredGrant")
    assert not anchor.count() and "1U" not in card.inner_text() and "1U" not in line.inner_text()
    assert "74.3%" in card.inner_text() and card.locator('[data-hub="detail-add"]').is_enabled()
    assert len(pending) == 1 and not page.errors


@pytest.mark.parametrize("sport,pricing", [("nba", "0"), ("cfb", "0"), ("cfb", "1"), ("nhl", "1")])
def test_expired_board_stake_cannot_anchor_from_open_card(phone, monkeypatch, sport, pricing):
    page, line, card = board_read(phone, monkeypatch, sport, pricing)
    anchor = card.locator('[data-hub="build-around"]')
    due = (NOW+28)*1000
    page.evaluate("t=>afterDeadline(t)", due-1)
    if pricing == "1":
        assert not anchor.count(), card.inner_text()
    else:
        assert anchor.is_visible(), card.inner_text()
    assert "Board stake 1U" in card.inner_text()
    assert card.locator('[data-hub="detail-add"]').is_enabled()
    if pricing == "0":
        # A tap can reach the old button before the browser processes its deadline timer.
        anchor.evaluate("""(button, t) => {
            const real = Date.now, at = real() + t - window.scoutNow();
            Date.now = () => at;
            try { button.click(); } finally { Date.now = real; }
        }""", due)
    assert card.is_visible()
    for at in (due, due+1):
        page.evaluate("t=>afterDeadline(t)", at)
        assert page.evaluate("[performance.now(), scoutNow()]") == [at-NOW*1000, at]
        assert not anchor.count()
        assert "1U" not in card.inner_text() and "1U" not in line.inner_text()
        assert "74.3%" in card.inner_text()
        # Personal tracking explicitly permitted by the sport stays available.
        assert card.locator('[data-hub="detail-add"]').count() == (sport == "nba")
    assert not any(q.startswith(("generate?", "generate-view?")) for q in page.asked)
    no_h_scroll(page)
    assert not page.errors


@pytest.mark.parametrize("pricing", ["0", "1"])
def test_manual_draft_expires_board_size_without_removing_pick(phone, monkeypatch, pricing):
    page, _, card = board_read(phone, monkeypatch, "nba", pricing)
    add = card.locator('[data-hub="detail-add"]')
    add.tap()
    page.evaluate("t=>afterDeadline(t)", (NOW+1)*1000)  # outside the double-tap window
    page.wait_for_timeout(800)  # by the finger's own clock too: a busy page hears the second half of a double tap late
    add.filter(has_text="On slip").tap()
    leg = page.locator("#hub-studio-body .u-leg").first
    amount = leg.locator(".sb-stake")
    amount.wait_for()
    due = (NOW+28)*1000
    page.evaluate("t=>afterDeadline(t)", due-1)
    assert amount.inner_text() == "Board stake 1U"
    assert bool(leg.locator('[data-hub="build-around"]').count()) == (pricing == "0")
    for at in (due, due+1):
        page.evaluate("t=>afterDeadline(t)", at)
        assert not amount.count() and "1U" not in leg.inner_text()
        assert not leg.locator('[data-hub="build-around"]').count()
        assert "Example Player" in leg.inner_text()
    no_h_scroll(page)
    assert not page.errors
