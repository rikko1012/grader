"""Second independent check of the numbers. Instrument: the words of a freshly opened page with live lines OFF, for every state of a row, are
collected first (both sides, every tab). A word that only one state says is that state's own. On the live page no moment may hold own words
of two states. Nothing here knows which figure is which, so tallies, gaps, chances by line and sentences are held to the same rule."""
import copy
import json
import os
import re
import time

import pytest

import live_lines as ll
from tests.num_harness import DESK, PHONE, Page, engine, play, state_of, world  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_num_scan import NAMES, S as S4, put as put4, st

OUT = os.environ.get("N5_OUT", "out")
AGE = re.compile(r"· \d+[mhs]\b|\b(just now|\d+ ?(s|sec|m|min|h|d) ago|in \d+[hm][^·]*|checked [^·]*|starts in [^·]*|\d+:\d\d ?(am|pm)?)", re.I)


def words(t):
    out = []
    for x in (t or "").replace("\t", "\n").split("\n"):
        x = AGE.sub("", re.sub(r"\s+", " ", x)).strip(" ·,")
        if x and re.search(r"\d|Over|Under|Lean|^[A-F][+-]?$", x):
            out.append(x)
    return out


SEE = r"""()=>{
 const vis=e=>e&&e.getClientRects().length>0,T=(s,r)=>{const e=r.querySelector(s);return vis(e)?e.innerText.replace(/\s+/g,' ').trim():null};
 const short=r=>r&&{line:r.offer.line,side:r.scout.side,over:r.scout.p_over,under:r.scout.p_under,proj:r.scout.projection,grade:r.scout.grade,units:r.scout.units};
 window.__see=()=>{const o=document.getElementById('hub-card'),d=document.getElementById('hub-detail'),R=ScoutV3.boardRecs();let c=null;
  if(o&&!o.hidden&&d){c={id:d.dataset.id,side:d.querySelector('.h-side-toggle [aria-pressed=true]')?.dataset.id||null,tab:d.dataset.v3tab,head:T('.v3p-sel3 h4',d),cap:T('.h-dec-chance',d),text:d.innerText,say:T('.bl-say',d),
    bl:[...d.querySelectorAll('.bl-row')].filter(vis).map(e=>({id:e.dataset.id||e.dataset.blOpen||null,on:e.classList.contains('is-on'),line:T('.bl-ln',e),ch:T('.bl-ch',e),age:T('.bl-nm small',e),held:short(R[e.dataset.id])}))}}
  const rows={};for(const k of window.__keys||[]){const t=document.querySelector(`#hub-rows>tr[data-record="${CSS.escape(k)}"]`);rows[k]=vis(t)?t.innerText:null}
  return {card:c,rows,held:Object.fromEntries((window.__keys||[]).map(k=>[k,short(R[k])||null]))}};
 window.__log=[];let last='',dirty=true;
 const look=()=>{dirty=false;const s=__see(),k=JSON.stringify(s);if(k!==last){last=k;__log.push([Math.round(performance.now()),s])}};
 new MutationObserver(()=>{dirty=true}).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true});
 const raf=()=>{if(dirty)look();requestAnimationFrame(raf)};requestAnimationFrame(raf);setInterval(look,90);look()}"""


# ------------------------------------------------------------------------------------------------------------------------------- the sports
class Sport:
    """put(state name) changes what the server reads; key = the row; mate = the prop's row at the other app, or None"""
    def __init__(self, w, sport, exp=None):
        self.w, self.sport, self.exp, self.n = w, sport, exp, 0
        self.S = S4.get(sport) or X[sport]
        self.first = copy.deepcopy(w.env.sports.boards[sport]) if sport in ("nba", "nfl") else None

    def put(self, what):
        s = self.S[what] if isinstance(what, str) else what
        if self.sport in S4:
            put4(self.w, self.sport, s)
            if self.sport == "cs2" and s["line"] != 38.5:          # the other app stays on the first line with the first numbers
                self.w.cs2("pp:7001", p_over=.6123, proj=41.3, grade="B", units=.5)
        elif self.sport == "dota":
            self.dota(s)
        else:
            self.expansion(s)

    def settle(self, what, key):
        """until the server's own board says this state; the first time a state is seen: what the board says once it has changed"""
        self.said = getattr(self, "said", {})
        bare = lambda r: {k: v for k, v in state_of(r).items() if k not in ("rev", "read_rev")}         # noqa: E731
        end, q = time.time() + 25, None
        while time.time() < end:
            if key is None:
                rec = next((r for r in self.all() if WHO[self.sport][0] in r["player"]["name"] and r["offer"]["platform"] == WHO[self.sport][1] and r["market"]["line_type"] == "standard"), None)
            else:
                rec = self.w.record(self.sport, key)
            q = rec and bare(rec)
            if q and what in self.said:
                if q == self.said[what]:
                    return q
            elif q and q["line"] == self.S[what]["line"] and q != getattr(self, "before", None) and (self.said or time.time() > end - 22):
                time.sleep(1.2)
                q = bare(self.w.record(self.sport, f"{self.sport}|{rec['offer']['platform']}|{rec['offer']['offer_id']}"))
                self.said[what] = self.before = q
                return q
            time.sleep(.15)
            self.w.again()
        raise AssertionError((what, self.S[what], q, self.said))

    def all(self):
        import urllib.request
        import whop_auth
        q = urllib.request.Request(f"{self.w.url}/api/upgrade/board?sport={self.sport}", headers={"Cookie": f"{whop_auth.COOKIE}=good-truth"})
        with urllib.request.urlopen(q, timeout=20) as r:
            return json.loads(r.read())["records"]

    # the row leaves the board, and comes back
    def gone(self):
        w = self.w
        if self.sport == "cs2":
            self.had = next(r for r in w.env.rows if r["id"].startswith("11111111-0000-4000-8000-000000000001"))
            w.env.rows.remove(self.had)
        elif self.sport in ("nba", "nfl"):
            w.sport(self.sport, "pp:1" if self.sport == "nba" else "ud:n1", drop=True)
        elif self.sport == "lol":
            self.had = [r for r in w.env.lol.rows if r["player"] == "Kratos" and r["platform"] == "underdog"]
            w.env.lol.rows = [r for r in w.env.lol.rows if r not in self.had]
            w.env.lol.write()
        else:
            self.had = self.exp[self.sport]["offers"].pop(0)
        w.again()

    def back(self, what):
        w = self.w
        if self.sport == "cs2":
            w.env.rows.insert(0, self.had)
        elif self.sport in ("nba", "nfl"):
            w.env.sports.boards[self.sport] = self.first
        elif self.sport == "lol":
            w.env.lol.rows += self.had
        else:
            self.exp[self.sport]["offers"].insert(0, self.had)
        self.put(what)

    def expansion(self, s):
        from tests.test_expansion_main_board import forecast_fixture, forecast_key
        import workspace_expansion as adapter
        self.n += 1
        doc = self.exp[self.sport]
        o = doc["offers"][0]
        if o["line"] != s["line"]:
            o["line"], o["revision"] = s["line"], f"rev{self.n}"
        o["observed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        facts = doc["research"][adapter._key(o)]
        f = forecast_fixture(o, facts)
        over = s["p"] if s["side"] == "over" else round(1 - s["p"], 4)
        f.update(id=f"fx-{self.n}", p_over=over, p_under=round(1 - over, 4), p_side=s["p"], side=s["side"], projection=s["proj"], range80=[max(0, round(s["proj"] - 2, 1)), round(s["proj"] + 2.5, 1)], grade=s["letter"])
        doc["forecasts"] = {forecast_key(o): f}
        self.w.again()

    def dota(self, s):
        import workspace_dota as dota
        from tests.test_dota_grades_on_browser import _est
        self.n += 1
        r = next(r for r in self.exp if r["offer"]["platform"] == "prizepicks" and "Kills" in r["market"]["stat"])
        if r["offer"]["line"] != s["line"]:
            r["offer"].update(line=s["line"], revision=f"rev{self.n}")
        over = s["p"] if s["side"] == "over" else round(1 - s["p"], 4)
        e = _est(r, s["letter"], over, s["units"])
        e.update(chosen_side=s["side"], chosen_p=s["p"], projection=s["proj"], median=round(s["proj"]), label=f"{s['letter']} {s['side'].title()}", forecast_id=f"fc-{self.n}",
                 range80=[round(s["proj"]) - 6, round(s["proj"]) + 7])
        r["dota_estimate"] = {k: e[k] for k in ("label", "explanation", "chances", "projection", "median", "range80", "p_push", "p_void", "made_at")}
        r["scout"].update(read_rev=f"rr{self.n}")
        dota._graded(r, e)
        snap = dota._SNAP
        snap["estimates"][r["offer"]["platform"], r["offer"]["offer_id"]] = e
        snap["at"] = time.time()
        d = json.loads(snap["body"])
        d["records"] = self.exp
        snap["body"] = json.dumps(d).encode()
        self.w.again()


X = {"soccer": {"A": st(2.5, "over", .6123, "B", 0, 3.7), "nums": st(2.5, "over", .6471, "B+", 0, 4.1), "flip": st(2.5, "under", .5871, "B-", 0, 2.1), "both": st(4.5, "under", .6671, "A-", 0, 3.3)},
     "dota": {"A": st(15.5, "over", .6123, "B", .5, 16.9), "nums": st(15.5, "over", .6471, "B+", 1.0, 18.2), "flip": st(15.5, "under", .5971, "B-", .5, 13.4), "both": st(19.5, "under", .6671, "A-", 1.5, 17.7)}}
X["tennis"] = X["soccer"]
WHO = {**NAMES, "soccer": ("Verified Player", "prizepicks"), "tennis": ("Verified Player", "prizepicks"), "dota": ("Player", "prizepicks")}
TAB = "t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`)?.click()"
SIDE = "s=>{const b=document.querySelector(`#hub-decision .h-side-toggle [data-id=${s}]`);if(b&&b.getAttribute('aria-pressed')!=='true')b.click()}"
BOOK = "k=>{const s=document.getElementById('hub-card-line');s.value=k;s.dispatchEvent(new Event('change',{bubbles:true}))}"


def find(rows, sport):
    name, book = WHO[sport]
    return next(k for k, t in rows if name in t and f"|{book}|" in k and (sport != "dota" or "Kill" in t or True))


def opened(p, key):
    p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()", key)
    p.wait_for_function("()=>!document.getElementById('hub-card').hidden&&/[\\d.]+%/.test(document.getElementById('hub-detail').innerText)&&!!document.querySelector('#hub-detail .v3p-sel3 h4')", timeout=25000)


def fresh_words(engine, w, size, sport, key=None, card=None):
    """{"row": words, "card": words} of this server state on a page opened now with live lines off"""
    w.env.mp.setenv("SCOUT_LIVE_LINES", "0")
    try:
        with Page(engine, w, size, sport, user="good-fresh") as g:
            rows = g.rows(sport)
            key = key or find(rows, sport)
            g.p.wait_for_timeout(700)
            row = words(g.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText", key))
            opened(g.p, key)
            if card:
                g.p.evaluate(BOOK, card)
                g.p.wait_for_function("k=>document.getElementById('hub-detail').dataset.id===k", arg=card, timeout=9000)
            g.p.wait_for_timeout(1800)
            own = g.p.evaluate("()=>document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id")
            tabs = g.p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b=>b.dataset.v3pTab)")
            got = {}
            for side in dict.fromkeys([own, "over", "under"] if own else [None]):
                if side:
                    g.p.evaluate(SIDE, side)
                for t in tabs:
                    g.p.evaluate(TAB, t)
                    g.p.wait_for_timeout(260)
                    got[f"{side}|{t}"] = words(g.p.evaluate("()=>document.getElementById('hub-detail').innerText"))
            return {"key": key, "row": row, "card": sorted({x for v in got.values() for x in v}), "by": got, "own": own, "tabs": tabs, "errs": g.errs}
    finally:
        w.env.mp.setenv("SCOUT_LIVE_LINES", "1")


def own_words(states):
    """{state: words only this state says, on its row or its card}"""
    every = {n: set(v["row"]) | set(v["card"]) for n, v in states.items()}
    return {n: {x for x in ws if all(x not in o for m, o in every.items() if m != n)} for n, ws in every.items()}


def pc(x):
    return f"{x * 100:.1f}%"


def look(log, own, key, end):
    """[[ms, for ms, what, detail]] over the samples: words of two states together on the card, on the row, on both; a listed line that is a row of
    the board saying otherwise than the row the page holds; headline against the marked line."""
    out = []

    def add(t, e, what, detail):
        for x in reversed(out):
            if x[2] == what and x[0] + x[1] >= t - 1:
                x[1] = e - x[0]
                return
        out.append([t, e - t, what, detail])
    for i, (t, s) in enumerate(log):
        e = log[i + 1][0] if i + 1 < len(log) else end
        c, r = s["card"], s["rows"].get(key)
        cw, rw = set(words(c["text"])) if c else set(), set(words(r))
        has = lambda ws: {n: sorted(ws & o)[:7] for n, o in own.items() if ws & o}                      # noqa: E731
        a, b = has(cw), has(rw)
        if len(a) > 1:
            add(t, e, "CARD says " + "+".join(sorted(a)), a)
        if len(b) > 1:
            add(t, e, "ROW says " + "+".join(sorted(b)), b)
        if len(a) == 1 and len(b) == 1 and set(a) != set(b):
            add(t, e, f"CARD {list(a)[0]} beside ROW {list(b)[0]}", [a, b])
        if c:
            L = (c["head"] or "-").split()[-1]
            for x in c["bl"]:
                n = re.findall(r"[\d.]+", x["line"] or "")[-1:]
                ch = re.findall(r"\d+\.\d%", x["ch"] or "")
                if x["on"]:
                    if n != [L]:
                        add(t, e, "marked line is not the headline's", [x, c["head"]])
                    if ch and (h := re.findall(r"\d+\.\d%", c["cap"] or "")) and h[0] != ch[0]:
                        add(t, e, "marked chance is not the headline's", [x["ch"], c["cap"]])
                h = x["held"]
                if h:
                    if n and float(n[0]) != h["line"]:
                        add(t, e, f"listed line {x['id'].split('|')[1]} is not its row's", [x])
                    p = h.get(c["side"] or "over")
                    if ch and p is not None and ch[0] != pc(p):
                        add(t, e, f"listed chance {x['id'].split('|')[1]} is not its row's", [x])
            for x in re.findall(r"(?:Proj\w*|projects|Stake|chance)\D{0,12}\b0(?:\.0)?(?:%|U)?\b(?![.\d])", re.sub(r"\s+", " ", c["text"])):
                add(t, e, "a zero: " + x, x)
            for x in re.findall(r"NaN|undefined|\bnull\b", c["text"] + (r or "")):
                add(t, e, "word " + x, x)
    return out


def scenario(engine, w, sp, size, own, sc, key, card=None, rnd=.12):
    """sc = {"name", "tab", "pre": f(page), "steps": [(wait before ms, state name or f())], "route": f(page), "wait": ms at the end}"""
    sp.put(sc.get("from", "A"))
    sp.settle(sc.get("from", "A"), key)
    with Page(engine, w, size, sp.sport) as g:
        p = g.p
        g.rows(sp.sport)
        p.evaluate("ks=>{window.__keys=ks}", [key] + ([card] if card else []))
        if sc.get("open", True):
            opened(p, key)
            if card:
                p.evaluate(BOOK, card)
                p.wait_for_function("k=>document.getElementById('hub-detail').dataset.id===k", arg=card, timeout=9000)
            p.wait_for_timeout(2200)
            if sc.get("tab"):
                p.evaluate(TAB, sc["tab"])
                p.wait_for_timeout(500)
        if sc.get("pre"):
            sc["pre"](p)
            p.wait_for_timeout(500)
        p.evaluate("r=>{Math.random=()=>r}", sc.get("rnd", rnd))
        if sc.get("route"):
            sc["route"](p)
        p.evaluate(SEE)
        t0 = p.evaluate("()=>performance.now()")
        g.reads.clear()
        for wait, what in sc["steps"]:
            p.wait_for_timeout(wait)
            what(p) if callable(what) else sp.gone() if what == "GONE" else sp.back(what[5:]) if what.startswith("BACK ") else sp.put(what)
        p.wait_for_timeout(sc.get("wait", 9000))
        log, at, last = p.evaluate("()=>[__log,Math.round(performance.now()),__see()]")
        os.makedirs(OUT, exist_ok=True)
        name = re.sub(r"[^\w+-]", "_", f"{engine.kind}_{size['width']}_{sp.sport}_{sc['name']}")
        p.screenshot(path=f"{OUT}/{name}.png")
        found = [[round(a - t0), round(b), c, d] for a, b, c, d in look(log, own, key, at)]
        # when the row, and when the card, first said the last state
        lastn = [x.split()[-1] for _, x in sc["steps"] if isinstance(x, str)][-1:]
        first = {}
        for t, s in log:
            for n, ws in (("card", set(words(s["card"]["text"])) if s["card"] else set()), ("row", set(words(s["rows"].get(key))))):
                if lastn and ws & own[lastn[0]]:
                    first.setdefault(n, round(t - t0))
        with open(f"{OUT}/{name}.json", "w", encoding="utf-8") as f:
            json.dump({"found": found, "log": log, "t0": t0}, f)
        return {"case": name, "found": found, "first": first, "samples": len(log), "errs": g.errs, "last": last,
                "reads": [f"{r[1]} {r[2].split('&')[0][:46]}" for r in g.reads if not r[2].startswith("live?on")][:16]}
