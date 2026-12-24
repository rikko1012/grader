"""Long player names in the ACTIVE member interface (v3, html[data-ui-v3="1"]): shared harness for tests/test_v3_names_matrix_browser.py
(real web fonts, font-loading failure, a wide fallback font; 320 / 360 / 390 / 414 px; 100%, 125% and 150%). Fixture data only, no network unless a caller asks for
the same self-hosted font files served on the member pages.

Every measurement first proves it is reading the v3 interface: html[data-ui-v3="1"], the /v3/member.css bundle loaded with
web/v3/board.css inside it, and the legacy redesign stylesheet (web/upgrade-next.css, /upgrade/next.css) not applied.

What a surface fails on, per long name it shows:
  cut        the name's own text runs outside a box that clips it (overflow hidden / clip / auto / scroll sideways), ends in an
             ellipsis, is line-clamped, or runs off the screen
  overlap    the name's text boxes cross any other text in the same row / leg / receipt / header
  missing    a name the surface is meant to show is not drawn in full anywhere visible on it (abbreviated, initials, or absent)
  tap        the control the name sits in answers a tap on less than 44 px in height or width (phone and tablet widths only, <= 768
             CSS px); a control drawn smaller is pressed around its middle: its ::after may reach further than its box
  hscroll    the page scrolls sideways
and, reported on its own (nothing is hidden, but the name does not read whole):
  midword    a word of the name broken across two lines ('Antetok' / 'ounmpo')"""
import sqlite3

# fixture name -> long real-world name (each sport's own fixture players)
CS2 = {"vargo": "electroNic", "brandr": "headtr1ck", "orlo": "w0nderful", "raiko": "Paulo Andre Saraiva Dos Santos", "mika7": "nicoodoz", "sable": "XANTARES"}
LOL = {"Guigo": "BrokenBlade", "Harky": "Hans Sama", "Ayu": "Doublelift", "Chika": "Sergio Luis Hernandez Ramirez", "Kratos": "Odoamne"}
NBA = {"Karl Anders": "Giannis Antetokounmpo", "Jay Brown": "Shai Gilgeous-Alexander", "Alex Hold": "Nickeil Alexander-Walker", "Reed Lean": "Karl-Anthony Towns"}
NFL = {"Sam Field": "Amon-Ra St. Brown", "Dee Route": "Jaxon Smith-Njigba"}
SOCCER = "Trent Alexander-Arnold"
TENNIS = "Alejandro Davidovich Fokina"
SPORT_NAMES = {"cs2": sorted(set(CS2.values())), "lol": sorted(set(LOL.values())), "nba": sorted(set(NBA.values())), "nfl": sorted(set(NFL.values())),
               "soccer": [SOCCER], "tennis": [TENNIS]}
ALL_NAMES = sorted({n for v in SPORT_NAMES.values() for n in v}, key=len, reverse=True)
BOARD_FLAGS = ("SCOUT_BOARD_H2H", "SCOUT_PARITY_EDGE", "SCOUT_PARITY_HIT_SAMPLES", "SCOUT_PARITY_HIT_SORT", "SCOUT_PARITY_EV_BAND", "SCOUT_PARITY_PLAYS",
               "SCOUT_PICKEM_EV", "SCOUT_MARKET_EDGE")
ROW = "#hub-rows>tr[data-record]"


def rename(env, expansion):
    """Give every sport's fixture players long real-world names, in the data the server reads (board rows, pick log, LoL board file,
    the sports service's board and player docs, the soccer / tennis source offers). Nothing is renamed in the page."""
    import picklog
    for r in env.rows:
        new = CS2.get(r["nick"])
        if new:
            r.update(player=new, nick=new)
            if r.get("ud_player_id"):
                r["ud_player_id"] = "u" + new
    con = sqlite3.connect(picklog.DB, timeout=10)
    for old, new in CS2.items():
        con.execute("UPDATE picks SET player = ?, slug = ? WHERE player = ?", (new, new, old))
    con.commit()
    con.close()
    for r in env.lol.rows:
        if r.get("player") in LOL:
            r["player"] = LOL[r["player"]]
    env.lol.write()
    for lg, names in (("nba", NBA), ("nfl", NFL)):
        doc, _view = env.sports.boards[lg]
        for m in doc["markets"]:
            if m.get("n") in names:
                m["n"] = names[m["n"]]
    for d in env.sports.players.values():
        if d.get("player") in NBA:
            d["player"] = NBA[d["player"]]
    import workspace_expansion as adapter
    from tests.test_expansion_main_board import forecast_fixture, forecast_key
    for sport, name in (("soccer", SOCCER), ("tennis", TENNIS)):
        doc = expansion[sport]
        for o in doc["offers"]:
            if o["offer_id"] in ("native1", "half"):        # the two lines with history (the third waits for history, off the board)
                o["player"] = name
        # the full-match line carries a saved forecast (side, chance, grade: the row's right-hand cell competes with the name, as live);
        # the first-half / first-set line stays without one (the ungraded row)
        offer = next(o for o in doc["offers"] if o["offer_id"] == "native1")
        doc["forecasts"] = {forecast_key(offer): forecast_fixture(offer, doc["research"][adapter._key(offer)])}


# ----------------------------------------------------------------------------------------------------------------- font modes
WIDE_CSS = ("html,html[data-ui-v3]{--pg-title:Verdana,sans-serif!important;--sc-font:Verdana,'DejaVu Sans',sans-serif!important}"
            # any face a v3 or hub rule names (Manrope / Inter / Geist) is drawn with Verdana's (DejaVu Sans') wide letters
            + "".join(f"@font-face{{font-family:'{fam}';font-weight:{w};src:local('Verdana{b}'),local('DejaVu Sans{b}'),local('DejaVuSans{bb}')}}"
                      for fam in ("Manrope", "Inter", "Geist") for w, b, bb in (("100 500", "", ""), ("600 900", " Bold", "-Bold")))
            # the phone card's own faces (web/v3/research.css), at the same weights: of two equal faces the later one draws
            + "".join(f"@font-face{{font-family:{fam};font-weight:{w};font-style:normal;src:local('Verdana Bold'),local('DejaVu Sans Bold'),local('DejaVuSans-Bold')}}"
                      for fam, w in (("PGBoardStrong", "600 750"), ("PGBoardDisplay", "700 800"))))
WIDE_JS = """(() => { const s = document.createElement('style'); s.id = 'v3names-wide'; s.textContent = %r;
  const add = () => { const r = document.head || document.documentElement; if (r && r.lastElementChild !== s) r.appendChild(s); };   /* after the page's own sheets */
  add(); document.addEventListener('DOMContentLoaded', add); })();""" % WIDE_CSS
FONT_MODES = ("webfont", "blocked", "wide")


def font_routes(ctx, mode):
    """webfont: the real self-hosted Manrope and Inter; blocked: font requests fail, the system fallback draws; wide: blocked +
    Verdana / DejaVu Sans widths (what Linux and many Android phones draw)."""
    ctx.route("https://fonts.*/**", lambda r: r.abort())
    if mode != "webfont":
        ctx.route("**/v3/font/**", lambda r: r.abort())
        ctx.route("**/iphone/*.woff2", lambda r: r.abort())             # the phone card's names (PGBoardStrong)
    if mode == "wide":
        ctx.add_init_script(WIDE_JS)


# ----------------------------------------------------------------------------------------------------------------- text size
def set_text(p, mode):
    """100 / root125 / root150: the root font size (what a desktop browser's font-size setting changes; rem / em text grows, px text
    does not). Page zoom is a narrower CSS viewport at the same device width (caller sets the viewport)."""
    pct = {"100": None, "root125": 125, "root150": 150}[mode]
    p.evaluate("""(pct) => { let s = document.getElementById('v3names-text'); if (!pct) { if (s) s.remove(); return; }
      if (!s) { s = document.createElement('style'); s.id = 'v3names-text'; document.head.appendChild(s); }
      s.textContent = 'html{font-size:' + pct + '%!important}'; }""", pct)
    p.wait_for_timeout(120)


# ----------------------------------------------------------------------------------------------------------------- v3 proof
V3_PROOF = """() => {
  const sheets = [...document.styleSheets];
  const member = sheets.find(s => s.href && /\\/v3\\/member\\.css(\\?|$)/.test(s.href));
  let board = false;
  if (member) { try { board = [...member.cssRules].some(r => (r.selectorText || '').includes('#hub-table .h-player b')); } catch (e) { board = 'unreadable'; } }
  const nextSheet = sheets.some(s => s.href && /upgrade\\/next\\.css|upgrade-next\\.css/.test(s.href)) || !!document.querySelector('link[href*="next.css"]');
  return {v3: document.documentElement.getAttribute('data-ui-v3'), member: !!member, board, next: nextSheet,
          ui: document.documentElement.getAttribute('data-ui') || ''};
}"""


def assert_v3(p):
    got = p.evaluate(V3_PROOF)
    assert got["v3"] == "1", got
    assert got["member"] and got["board"] is True, got       # /v3/member.css with web/v3/board.css's rules in it
    assert not got["next"] and got["ui"] != "next", got       # the legacy redesign stylesheet is not applied
    return got


FONT_PROOF = """async () => { await document.fonts.ready;
  const faces = [...document.fonts].filter(f => /manrope/i.test(f.family)).map(f => f.status);
  const name = document.querySelector('#hub-rows .h-player b') || document.querySelector('.h-player b');
  const cs = name && getComputedStyle(name), family = cs ? cs.fontFamily : '', first = family.split(',')[0].replace(/["']/g, '').trim();
  const pen = document.createElement('canvas').getContext('2d'), long = 'Alejandro Davidovich Fokina';
  const px = f => { pen.font = `${cs ? cs.fontWeight : 700} 40px ${f}`; return Math.round(pen.measureText(long).width); };
  return {manrope_loaded: faces.filter(s => s === 'loaded').length, manrope_faces: faces.length, family: name ? family : null, first,
          first_loaded: [...document.fonts].filter(f => f.family.replace(/["']/g, '') === first && f.status === 'loaded').length,
          drawn_px: name ? px(family) : 0, wide_px: px("Verdana,'DejaVu Sans'"), plain_px: px("Arial,'Liberation Sans'"),
          name_px: name ? Math.round(name.getBoundingClientRect().width * 10) / 10 : null}; }"""


# ----------------------------------------------------------------------------------------------------------------- measurement
# Board rows below the screen are not laid out (content-visibility:auto, web/v3/board.css): until a member scrolls to one, its boxes are
# squeezed into a placeholder height and are never drawn. So every row is scrolled into view and read there, exactly as a member sees it.
MEASURE = r"""async ([rootSel, unitSel, names, tapMax]) => {
  const drawn = (u) => { const c = [...u.children].find(e => e.checkVisibility()); return !c || c.checkVisibility({contentVisibilityAuto: true}); };   /* a skipped row itself counts as visible, what is in it does not */
  const frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)));
  const show = async (u) => { if (drawn(u)) return; u.scrollIntoView({block: 'center', behavior: 'instant'}); for (let i = 0; i < 60 && !drawn(u); i++) await frame(); await frame(); };
  const vw = document.documentElement.clientWidth;
  const shown = (el) => { for (let e = el; e && e !== document.documentElement; e = e.parentElement) { const cs = getComputedStyle(e);
      if (e.hidden || cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false; } return true; };
  const srOnly = (el) => { for (let e = el; e && e !== document.body; e = e.parentElement) { const cs = getComputedStyle(e), r = e.getBoundingClientRect();
      if ((r.width <= 2 || r.height <= 2) && cs.overflow !== 'visible') return true;
      if (cs.position === 'absolute' && ((cs.clip && cs.clip !== 'auto') || /inset\(50%\)/.test(cs.clipPath || ''))) return true; } return false; };
  const roots = rootSel ? [...document.querySelectorAll(rootSel)] : [document.body];
  // what a thumb really gets: from the middle of the control outwards, pixel by pixel, as far as a press still lands on it (60 px at most)
  const reach = (ctl) => { ctl.scrollIntoView({block: 'center', behavior: 'instant'}); const b = ctl.getBoundingClientRect(), x = (b.left + b.right) / 2, y = (b.top + b.bottom) / 2;
    const on = (dx, dy) => { const e = document.elementFromPoint(x + dx, y + dy); return !!e && ctl.contains(e); };
    const far = (dx, dy) => { let i = 0; while (i < 60 && on(dx * (i + 1), dy * (i + 1))) i++; return i; };
    return on(0, 0) ? [far(-1, 0) + far(1, 0) + 1, far(0, -1) + far(0, 1) + 1] : [0, 0]; };
  const units = []; roots.forEach(r => r.querySelectorAll(unitSel).forEach(u => { if (shown(u) && u.getBoundingClientRect().height > 0) units.push(u); }));
  const textRects = (node, a, b) => { const rg = document.createRange(); rg.setStart(node, a); rg.setEnd(node, b);
      return [...rg.getClientRects()].filter(r => r.width > 0.5 && r.height > 0.5).map(r => ({l: r.left, t: r.top, r: r.right, b: r.bottom})); };
  const out = {units: units.length, items: [], found: {}, undrawn: 0, vw};
  const scrolled = []; for (let e = units[0]; e; e = e.parentElement) scrolled.push([e, e.scrollTop]);
  for (const u of units) {
    await show(u);
    if (!drawn(u)) { out.undrawn++; continue; }
    const w = document.createTreeWalker(u, NodeFilter.SHOW_TEXT); const nodes = []; let n;
    while ((n = w.nextNode())) { if (n.textContent.trim() && shown(n.parentElement) && !srOnly(n.parentElement)) nodes.push(n); }
    for (const node of nodes) {
      const txt = node.textContent;
      for (const name of names) {
        const at = txt.indexOf(name);
        if (at < 0) continue;
        if (names.some(o => o !== name && o.length > name.length && o.includes(name) && txt.includes(o))) continue;
        const el = node.parentElement, rects = textRects(node, at, at + name.length);
        if (!rects.length) continue;
        out.found[name] = (out.found[name] || 0) + 1;
        const issues = [];
        // cut: a clipping ancestor (or the screen edge) hides part of the name's text
        for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
          const cs = getComputedStyle(e);
          const ox = cs.overflowX, oy = cs.overflowY, box = e.getBoundingClientRect();
          const L = box.left + e.clientLeft, T = box.top + e.clientTop, R = L + e.clientWidth, B = T + e.clientHeight;
          if (e === el && cs.textOverflow === 'ellipsis' && e.scrollWidth > e.clientWidth + 1) issues.push('ellipsis:' + e.className);
          if (cs.webkitLineClamp && cs.webkitLineClamp !== 'none' && e.scrollHeight > e.clientHeight + 1) issues.push('clamp:' + e.className);
          const clipX = ox !== 'visible', clipY = oy === 'hidden' || oy === 'clip';
          if (e.clientWidth === 0 && e.clientHeight === 0) continue;
          for (const r of rects) {
            if (clipX && (r.l < L - 1 || r.r > R + 1)) { issues.push('cutx:' + e.tagName + '.' + e.className + ' ' + Math.round(r.r - R)); break; }
            if (clipY && (r.t < T - 1 || r.b > B + 1)) { issues.push('cuty:' + e.tagName + '.' + e.className + ' ' + Math.round(r.b - B)); break; }
          }
          if (cs.position === 'fixed') break;
        }
        if (rects.some(r => r.l < -1 || r.r > vw + 1)) issues.push('offscreen');
        // overlap: any other text in the same unit crossing the name's text boxes
        for (const other of nodes) {
          if (other === node) continue;
          const ors = textRects(other, 0, other.textContent.length);
          for (const a of rects) for (const b of ors) {
            const ix = Math.min(a.r, b.r) - Math.max(a.l, b.l), iy = Math.min(a.b, b.b) - Math.max(a.t, b.t);
            if (ix > 1 && iy > 1) { issues.push('overlap:' + other.parentElement.className + ' "' + other.textContent.trim().slice(0, 24) + '" ' + Math.round(ix) + 'x' + Math.round(iy)); break; }
          }
        }
        // a word broken across two lines ('Antetok' / 'ounmpo'): the name no longer reads whole even though nothing is hidden
        if (new Set(rects.map(r => Math.round(r.t))).size > 1) {
          let prev = null;
          for (let i = 0; i < name.length; i++) {
            if (name[i] === ' ') continue;
            const cr = textRects(node, at + i, at + i + 1)[0];
            if (!cr) continue;
            if (prev && cr.t > prev.t + 2 && !/[\s\-\u00ad]/.test(name[i - 1] || ' ')) { issues.push('midword:' + name.slice(Math.max(0, i - 4), i) + '|' + name.slice(i, i + 4)); break; }
            prev = cr;
          }
        }
        // tap target: the control the name sits in
        const ctl = el.closest('button, a[href], [role=button], [data-hub], [data-u]');
        const lh = parseFloat(getComputedStyle(el).lineHeight) || (rects[0].b - rects[0].t);
        const ub = u.getBoundingClientRect();
        let tap = null;
        if (ctl && u.contains(ctl)) { const r = ctl.getBoundingClientRect(); tap = [Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10];
          if (vw <= tapMax && (r.height < 44 - 0.5 || r.width < 44 - 0.5)) { tap = reach(ctl); if (tap[0] < 44 || tap[1] < 44) issues.push('tap:' + tap.join('x')); } }
        out.items.push({name, cls: el.tagName + '.' + el.className, rel: [Math.round((Math.min(...rects.map(r => r.l)) - ub.left) * 10) / 10, Math.round((Math.min(...rects.map(r => r.t)) - ub.top) * 10) / 10], font: getComputedStyle(el).fontFamily.split(',')[0], size: getComputedStyle(el).fontSize,
                        lines: new Set(rects.map(r => Math.round(r.t))).size, width: Math.round(Math.max(...rects.map(r => r.r)) - Math.min(...rects.map(r => r.l))),
                        top: Math.round(Math.min(...rects.map(r => r.t))), tap, issues: [...new Set(issues)]});
      }
    }
  }
  out.hscroll = document.documentElement.scrollWidth > vw + 1;
  for (const [e, top] of scrolled) e.scrollTop = top;
  await frame();
  return out;
}"""


def measure(p, root, unit, names, tap_max=768):
    return p.evaluate(MEASURE, [root, unit, list(names), tap_max])


def problems(m, expect=(), midword=True):
    """-> list of failure strings for one surface measurement. midword=False leaves out a word broken across two lines (reported
    on its own: nothing of the name is hidden, but it does not read whole)."""
    bad = [f"{i['name']} {x}" for i in m["items"] for x in i["issues"] if midword or not x.startswith("midword")]
    bad += [f"{n} missing" for n in expect if not m["found"].get(n)]
    if m["undrawn"]:
        bad.append(f"{m['undrawn']} rows never drawn")
    if m["hscroll"]:
        bad.append("hscroll")
    return bad


# ----------------------------------------------------------------------------------------------------------------- opening + surfaces
def open_member(browser, env, monkeypatch, size, font_mode, path="/#all-sports", group=None, dsf=1, user="a-member"):
    """A signed-in member's v3 page (a plain member cookie, not the owner's)."""
    import whop_auth
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    for k in BOARD_FLAGS:
        monkeypatch.setenv(k, "1")
    c = browser.new_context(viewport=size, device_scale_factor=dsf)
    font_routes(c, font_mode)
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{user}", "url": env.url}])
    if group:
        c.add_init_script(f"try{{localStorage.setItem('scout-board-group','{group}')}}catch(e){{}}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    if path.startswith("/#all-sports") or path == "/":
        board_ready(p)
    return c, p


def board_ready(p):
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("!!window.ScoutV3 && !!document.querySelector('#hub-rows>tr[data-sc=\"1\"]')", timeout=30000)
    p.wait_for_function("!!document.querySelector('#sc-bd-legend') && !document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')", timeout=30000)
    p.wait_for_function("!document.querySelector('#hub-rows .h-hit-wait')", timeout=20000)
    p.wait_for_timeout(250)


def sport_tab(p, sport):
    """'all' or a sport id: the hub's own sport tab."""
    tab = p.locator(f"#hub-sports [data-hub=sport][data-id={sport}]")
    if not tab.count():
        return False
    tab.click()
    p.wait_for_function("(s) => document.querySelector('#hub-sports [data-hub=sport][data-id=\"' + s + '\"]').getAttribute('aria-pressed') === 'true'", arg=sport)
    p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")
    p.wait_for_function("!document.querySelector('#hub-rows .h-hit-wait')", timeout=20000)
    p.wait_for_timeout(200)
    return True


BOARD = ("#hub-rows", "tr[data-record]")   # v3 has no By player grouping (no tr.h-player-row: the group control is UI_NEXT only)
CARD = ("#hub-detail", ":scope>.h-card-head, :scope>.v3p-dock")
SLIP = ("#hub-studio-body, #hub-slip-content", ".u-leg")
PICKS = ("#hub-picks-body", ".u-pick")


def search(p, text):
    """The header's search button, then the hub's own search box (the board narrows to the matching rows)."""
    btn = p.locator(".sc-v3-bar [data-v3=search]")
    if btn.is_visible():
        btn.click()
    q = p.locator("#hub-q")
    q.wait_for(state="visible", timeout=5000)
    q.fill(text)
    p.wait_for_timeout(450)
    p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")


def clear_search(p):
    q = p.locator("#hub-q")
    if q.count():
        q.fill("")
        p.wait_for_timeout(400)


def open_card(p, name):
    row = p.locator(f"{ROW} .h-player", has_text=name).first
    row.click()
    p.wait_for_selector("#hub-detail>.h-card-head", timeout=20000)
    p.wait_for_function("(n) => (document.querySelector('#hub-detail>.h-card-head h3')||{}).textContent && document.querySelector('#hub-detail>.h-card-head h3').textContent.includes(n)", arg=name, timeout=20000)
    p.wait_for_timeout(400)


def close_card(p):
    b = p.locator("#hub-detail [data-hub=card-close]")
    if b.count() and b.first.is_visible():
        b.first.click()
        p.wait_for_timeout(400)
    if p.locator("#hub-card:not([hidden])").count():
        p.evaluate("(document.querySelector('#hub-detail [data-hub=card-close]')||{click(){}}).click()")
        p.wait_for_timeout(400)


def add_to_slip(p, names):
    """Each name's first line onto the slip with the row's own + button (pressed in the page, so an open card never covers it)."""
    for n in names:
        p.evaluate("""(n) => { const tr = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(t => (t.querySelector('.h-player b') || {}).textContent === n);
          const b = tr && tr.querySelector('.h-add:not(.h-add-info):not(.is-on)'); if (b) b.click(); }""", n)
        p.wait_for_timeout(300)
        # 'Side' rows (no Grader side on this app): the card opens on its side chooser; add the side it shows
        if p.locator("#hub-card:not([hidden])").count():
            try:
                p.wait_for_selector("#hub-card:not([hidden]) #hub-decision [data-hub=detail-add]:not([disabled]):not(.is-on)", timeout=6000)
            except Exception:  # noqa: BLE001  (a line the slip does not take)
                pass
        if p.locator("#hub-card:not([hidden]) #hub-decision [data-hub=detail-add]:not([disabled]):not(.is-on)").count():
            p.evaluate("document.querySelector('#hub-card:not([hidden]) #hub-decision [data-hub=detail-add]:not([disabled]):not(.is-on)').click()")
            p.wait_for_timeout(300)
        close_card(p)
    close_card(p)
