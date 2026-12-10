"""QA 2026-12-10 books fixes in a real browser (real Handler, fixture data, 390x844 and 1280x900).

books-1: the layout-3 card (the member default) is a dark surface in every theme. In the light theme (a saved "light", or the OS light
scheme with no saved theme) its tables, headers, back link, date line and stat chips read the light theme's ink on that dark surface
(contrast ~1.0: "FanDuel 23.5 · 1.82 · 1.93" invisible). Every text on every card tab must read at WCAG AA (4.5, large text 3) in
light and in dark."""
import json
import os
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, search
from tests.test_ui_v3_card_layout3_browser import ready3
from tests import test_upgrade_browser as tub

SHOTS = Path(os.environ.get("QA_SHOTS") or "")

# every visible element that owns a text node: its colour against the first opaque background up its ancestors (alpha blended)
CONTRAST = r"""(sel) => {
  const P = s => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const v = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
    return [v[0], v[1], v[2], v.length > 3 ? v[3] : 1]; };
  const lum = c => { const f = x => { x /= 255; return x <= .03928 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4); };
    return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const mix = (top, under) => { const a = top[3]; return [0, 1, 2].map(i => top[i] * a + under[i] * (1 - a)).concat(1); };
  const bgOf = el => { const layers = []; for (let e = el; e; e = e.parentElement) { const c = P(getComputedStyle(e).backgroundColor);
      if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } }
    let b = [255, 255, 255, 1]; if (layers.length && layers[layers.length - 1][3] >= 1) b = layers.pop();
    for (let i = layers.length - 1; i >= 0; i--) b = mix(layers[i], b); return b; };
  const out = [], box = document.querySelector(sel);
  for (const el of box.querySelectorAll('*')) {
    if (!el.getClientRects().length) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || +cs.opacity === 0 || el.closest('svg,[aria-hidden="true"],.v3p-dock,.sr-only,.u-sr')) continue;
    const own = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).map(n => n.textContent.trim()).join(' ');
    if (!own) continue;
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) continue;
    let fg = P(cs.color); if (!fg) continue; const bg = bgOf(el); fg = mix(fg, bg);
    const L1 = lum(fg), L2 = lum(bg), ratio = (Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05);
    const px = parseFloat(cs.fontSize), large = px >= 24 || (px >= 18.66 && +cs.fontWeight >= 700);
    if (ratio < (large ? 3 : 4.5)) out.push({text: own.slice(0, 50), tag: el.tagName, cls: String(el.className).slice(0, 60), ratio: +ratio.toFixed(2),
      fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')'});
  }
  return out; }"""


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def themed_page(browser, env, size, mode):
    """mode: 'light' (saved), 'dark' (saved), 'os-light' (no saved theme, the OS light scheme)."""
    c = browser.new_context(viewport=size, color_scheme="light" if mode == "os-light" else "dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": tub.whop_auth.COOKIE, "value": f"good-{tub.OWNER}", "url": env.url}])
    saved = "" if mode == "os-light" else f"localStorage.setItem('scout-theme','{mode}');"
    c.add_init_script("try{" + saved + "localStorage.setItem('scout-card-layout','3')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def open_l3(p, sport, q):
    search(p, "")
    p.wait_for_timeout(200)
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}'))")
    search(p, q)
    p.wait_for_timeout(300)
    p.locator("#hub-rows tr[data-record] .h-player").first.click()
    ready3(p)


def low_cells(p, name):
    """every card tab in turn: the texts under AA on each"""
    bad = {}
    tabs = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
    assert tabs
    for t in tabs:
        p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{t}"]').click()
        p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{t}'", timeout=20000)
        p.wait_for_timeout(450)
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.screenshot(path=str(SHOTS / f"{name}_{t}.png"))
        got = p.evaluate(CONTRAST, "#hub-detail")
        if got:
            bad[t] = got
    return bad


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
@pytest.mark.parametrize("mode", ["light", "os-light", "dark"])
def test_layout3_card_text_reads_at_aa_in_every_theme(browser, env, monkeypatch, size, mode):
    setup(env, monkeypatch, "dark")
    c, p = themed_page(browser, env, size, mode)
    try:
        bad = {}
        for sport in ("nba", "cs2"):
            open_l3(p, sport, WANT[sport][0])
            got = low_cells(p, f"{sport}_{mode}_{size['width']}")
            if got:
                bad[sport] = got
            p.keyboard.press("Escape")
            p.wait_for_timeout(300)
        if SHOTS.parts:
            (SHOTS / f"contrast_{mode}_{size['width']}.json").write_text(json.dumps(bad, indent=1), encoding="utf-8")
        assert not bad, bad
        assert not p.errors, p.errors
    finally:
        c.close()
