"""Readable tools on both sides of a tap and legible numbers on tinted cells."""
import time
from urllib.parse import urlsplit

from tests.test_app_native_1223_browser import APP, SAFARI, env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_cards_1223_browser import record, tally


def _setup(page):
    rows = [
        record(1, "Alpha Player", sport="cs2", grade="A", stat="kills", label="Kills"),
        record(2, "Beta Player", sport="cs2", stat="hs", label="Headshots",
               history={"l5": tally(1, 4)}, offer={"over": {"offered": False}}),
    ]

    def serve(route):
        u = urlsplit(route.request.url)
        if u.hostname not in ("localhost", "127.0.0.1"):
            return route.abort()
        if u.path == "/api/upgrade/me":
            res = route.fetch()
            me = res.json()
            me["sports"] = {"cs2": True}
            me["features"].update(draft_terms=True, gen_board=True, board_1209=True)
            return route.fulfill(response=res, json=me)
        if u.path == "/api/upgrade/board":
            return route.fulfill(content_type="application/json", body=board_of(rows, sport="cs2", board_at=stamp(time.time())))
        return route.fallback()

    page.route("**/*", serve)


# Use a 1px canvas to resolve CSS color-mix and alpha, including ancestor opacity.
_INK = """e => {
  const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
  const layers=[];
  for (let n=e;n;n=n.parentElement) layers.unshift(getComputedStyle(n));
  function pixel(withInk){
    ctx.clearRect(0,0,1,1);
    const fill=c=>{ctx.fillStyle=c;ctx.fillRect(0,0,1,1)};
    for (const s of layers) {ctx.globalAlpha*=Number(s.opacity);fill(s.backgroundColor)}
    if (withInk) fill(e.tagName==='svg'?getComputedStyle(e).stroke:getComputedStyle(e).color);
    const [r,g,b]=Array.from(ctx.getImageData(0,0,1,1).data,x=>x/255)
      .map(x=>x<=.04045?x/12.92:Math.pow((x+.055)/1.055,2.4));
    ctx.globalAlpha=1;
    return .2126*r+.7152*g+.0722*b+.05;
  }
  const a=pixel(false), b=pixel(true);
  return Math.max(a,b)/Math.min(a,b);
}"""


def test_card_and_tool_contrast(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_BOARD_1209", "1")
    for width, theme in [(320, "dark"), (390, "light"), (1440, "dark"), (1440, "light")]:
        page = phone(path="/#/board?sport=cs2", setup=_setup, w=width, theme=theme, ua=APP if width < 600 else SAFARI)
        if width < 600:
            # Sample before the next paint, not after a click helper waits for stability.
            scores = page.locator(".pg-board-tools:visible").first.evaluate("""b=>{
              const measure=()=>(""" + _INK + """)(b.querySelector('svg'));
              const scores=[measure()];
              b.click();scores.push(measure());b.click();scores.push(measure());b.click();
              return scores;
            }""")
            assert min(scores) >= 3, (width, theme, scores)
        selectors = ["#hub-quick9 [data-zero] small", "#hub-quick9 :not([data-zero]) > small"]
        if width >= 1101:
            selectors.extend([".sc-hit-g b", ".sc-hit-g em", ".sc-hit-p b", ".h-c-add .h-add-info"])
        for selector in selectors:
            # A row redrawn between finding the cell and reading it has no colours any more: read the cell that took its place.
            for _ in range(20):
                ink = page.locator(selector + ":visible").first.evaluate("e=>e.isConnected?(" + _INK + ")(e):null", timeout=3000)
                if ink is not None:
                    break
            assert ink is not None, (width, theme, selector)
            assert ink >= 4.5, (width, theme, selector, ink)
        assert not page.errors
        page.context.close()
