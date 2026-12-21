"""WebKit must never animate a ready phone coach through its own spotlight."""
from tests.test_changelog_bell_1220_browser import (
    BASELINE_DONE, BELL_BASELINE, PHONE, board, env, flags, member, press, pw, seeded, webkit,  # noqa: F401
)


def test_phone_tour_paints_clear_through_reflow(webkit, seeded, monkeypatch):
    flags(monkeypatch)
    context, p = member(webkit, seeded, PHONE, phone=True, init=BASELINE_DONE + BELL_BASELINE)
    try:
        board(p, seeded)
        press(p, ".sc-v3-bar [data-v3-help]", True)
        p.evaluate("""() => {
          window.framesSeen = 0;
          window.clashes = [];
          function check() {
            const card = document.querySelector('.sc-tour:not([hidden]) .sc-tour__card[data-step=filters]:not([aria-busy])');
            if (card) {
              const a = card.getBoundingClientRect();
              const b = document.querySelector('.sc-tour__spot').getBoundingClientRect();
              if (b.width && b.height && a.left < b.right - 1 && a.right > b.left + 1 &&
                  a.top < b.bottom - 1 && a.bottom > b.top + 1 && clashes.length < 5)
                clashes.push([framesSeen, a.top, a.bottom, b.top, b.bottom]);
              framesSeen++;
            }
            window.checkFrame = requestAnimationFrame(check);
          }
          check();
        }""")
        press(p, '#sc-help [data-help="page"]', True)
        p.wait_for_function("framesSeen > 1")
        p.wait_for_timeout(450)
        # Text metrics change late when a font settles. Force a second layout
        # pass while the overlay is visible and its buttons are actionable.
        p.add_style_tag(content="#sc-tour-b {font-size: 20px;line-height:1.8}")
        p.set_viewport_size({"width": 375, "height": 667})
        p.wait_for_timeout(500)
        assert not p.evaluate("clashes"), p.evaluate("clashes")
        p.evaluate("cancelAnimationFrame(checkFrame)")
        press(p, ".sc-tour__card [data-tour=next]", True)
        p.wait_for_selector(".sc-tour__card[data-step=row]")
        assert not p.errors, p.errors
    finally:
        context.close()
