"""Independent checker (numbers). A page with live lines, a server whose boards AND card documents are made by the real server code from the
fixtures' raw feeds: CS2 from the grader's rows, NBA / NFL from the sports service's files, LoL from the worker's board.json."""
import copy
import json
import os
import time

import pytest

import live_lines as ll
import server
import whop_auth
import workspace_api
import workspace_lol
import workspace_sports
from tests.test_upgrade_browser import env  # noqa: F401
from tests.test_workspace_api import fresh

sync_api = pytest.importorskip("playwright.sync_api")
PHONE, DESK = {"width": 402, "height": 778}, {"width": 1440, "height": 900}


@pytest.fixture(scope="module")
def play():
    with sync_api.sync_playwright() as pw:
        yield pw


@pytest.fixture(scope="module", params=os.environ.get("NUM_ENGINES", "chromium,webkit").split(","))
def engine(request, play):
    try:
        b = getattr(play, request.param).launch()
    except sync_api.Error as e:
        pytest.skip(f"{request.param} missing: {e}")
    b.kind = request.param
    yield b
    b.close()


@pytest.fixture
def world(env, monkeypatch):  # noqa: F811
    for k in server.DEFAULT_ON:                                   # as on the site; without the parts that read other companies' servers
        monkeypatch.setenv(k, "1")
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k, raising=False)
    for k, v in {"SCOUT_MY_SPORTS_ASK": "0", "SCOUT_CLASSIC_BOARD": "0", "SCOUT_UI_V3": "1", "SCOUT_FAST_PAGES": "1", "UI_NEXT": "0", "SCOUT_CARD_LAYOUT": "3", "SCOUT_LEAGUES_READY": "0", "SCOUT_LIVE_LINES": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(ll, "EVERY_S", 1)
    monkeypatch.setattr(ll, "PUMP_S", .3)
    monkeypatch.setattr("board_first.on", lambda: False)
    monkeypatch.setattr(workspace_sports, "BOARD_TTL", 1)
    monkeypatch.setattr(workspace_lol, "BOARD_TTL", 1)
    monkeypatch.setattr("workspace_ready.FRESH_S", 1.0)            # NBA / NFL keep their finished board 15 s: the same path, sooner
    monkeypatch.setattr("workspace_ready.LEAST_S", .3)
    ll.reset()
    env.mp = monkeypatch
    yield World(env)
    ll.reset()


def state_of(r):
    s, o = r["scout"], r["offer"]
    side = s["side"]
    g = s.get("grade")
    out = {"line": o["line"], "side": side, "over": s["p_over"], "under": s["p_under"], "units": s["units"], "proj": s["projection"], "grade": g, "rev": o["revision"], "read_rev": s["read_rev"]}
    for k in ("over", "under"):
        if out[k] is None and s.get("p_side") is not None:
            out[k] = s["p_side"] if side == k else round(1 - s["p_side"], 4)
    return out


class World:
    def __init__(self, env):  # noqa: F811
        self.env, self.url = env, env.url

    def again(self):
        """The server's short copies go: the next read makes the board from the feeds."""
        fresh()

    def record(self, sport, key):
        """This row as the server's own board says it now."""
        import urllib.request
        q = urllib.request.Request(f"{self.url}/api/upgrade/board?sport={sport}", headers={"Cookie": f"{whop_auth.COOKIE}=good-truth"})
        for _ in range(40):
            try:
                with urllib.request.urlopen(q, timeout=20) as r:
                    doc = json.loads(r.read())
                return next((r for r in doc["records"] if key == f"{sport}|{r['offer']['platform']}|{r['offer']['offer_id']}"), None)
            except OSError:
                time.sleep(.2)
        raise AssertionError("no board")

    def told(self, sport, key, was):
        """The row's next state once the server's board has it: a dict of what the page prints; None = the row is gone."""
        for _ in range(60):
            r = self.record(sport, key)
            now = r and state_of(r)
            if now != was:
                return now
            time.sleep(.1)
            self.again()
        raise AssertionError(("the board never changed", was))

    # one prop of each sport: change(p_over=, proj=, line=, grade=, units=)
    def cs2(self, rid, **kw):
        for r in self.env.rows:
            if r["id"] == rid:
                p = kw.pop("p_over", None)
                if p is not None:
                    r["side"] = "More" if p >= .5 else "Less"
                    r["p"] = max(p, round(1 - p, 4))
                    r["model_outcomes"] = {"over": p, "under": round(1 - p, 4), "push": 0.0}
                if "line" in kw:
                    r["graded_line"] = kw["line"]
                if "grade" in kw:
                    r["model_grade"] = kw["grade"]
                r.update(kw)
        self.again()

    def both(self, rid, mate="pp:7001", **kw):
        """The prop at two apps on one line has one reading: both rows get it (the line only the first)."""
        self.cs2(rid, **kw)
        a = next(r for r in self.env.rows if r["id"] == rid)
        b = next(r for r in self.env.rows if r["id"] == mate)
        if a["line"] == b["line"]:
            self.cs2(mate, **{k: v for k, v in dict(p_over=a["model_outcomes"]["over"], proj=a.get("proj"), grade=a.get("model_grade"), units=a.get("units")).items() if v is not None})

    def sport(self, lg, oid, p_over=None, proj=None, line=None, x=None, drop=False):
        doc, view = copy.deepcopy(self.env.sports.boards[lg])
        for m in doc["markets"]:
            for q in list(m["q"]):
                if q["r"].split(":", 2)[2].startswith(oid + ":"):
                    if drop:
                        m["q"].remove(q)
                        continue
                    n = getattr(self, "n", 10) + 1
                    self.n = n
                    fid = f"fc-dddddddd{n:08x}"
                    f = dict(doc["fc"][q["f"]])
                    if p_over is not None:
                        f.update(po=p_over, pu=round(1 - p_over - f["pp"], 4))
                    if proj is not None:
                        f["mu"] = proj
                        if f.get("iv"):
                            f.update(iv=[round(proj - 6.8, 1), round(proj + 6.8, 1)], md=proj)
                    if line is not None:
                        f["ln"] = q["l"] = line
                        parts = q["r"].split(":")
                        q["r"] = ":".join(parts[:-2] + [f"r{n}", f"{n:010x}"])
                        had = view["rows"].get(m["k"])
                        if had:
                            had["lines"].setdefault(f"{line:g}" if line % 1 else f"{line:.1f}", [3, 7, 0, 10, 1, 4, 0, 5])
                    if x:
                        q["x"] = {**(q.get("x") or {}), **x}
                    doc["fc"][fid] = f
                    q["f"] = fid
        doc["built_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.env.sports.boards[lg] = (doc, view)
        self.again()


    def lol_row(self, name, book, p_over=None, proj=None, line=None, letter=None):
        lol = self.env.lol
        for r in lol.rows:
            if r["player"] == name and r["platform"] == book:
                f = r["forecast"]
                self.n = getattr(self, "n", 500) + 1
                side = "over" if p_over >= .5 else "under"
                f.update(id=self.n, line=line, projection=proj, p_over=p_over, p_under=round(1 - p_over, 4), model_side=side, grade=letter)
                f["inputs"].update(median=round(proj), range80=[max(0, round(proj) - 5), round(proj) + 6])
                r["line"], r["grade"] = line, letter
        lol.con.execute("DELETE FROM lol_forecasts")
        lol.seed_forecasts()
        lol.write()
        self.again()


class Page:
    def __init__(self, browser, w, size=PHONE, sport="cs2", init=None, hash_=None, user="good-live"):
        self.c, self.w = browser.new_context(viewport=size), w
        self.c.add_cookies([{"name": whop_auth.COOKIE, "value": user, "url": w.url}])
        self.c.add_init_script("""try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}
          window.__hide=v=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>v});document.dispatchEvent(new Event('visibilitychange'))};""")
        if init:
            self.c.add_init_script(init)
        self.c.route("https://**/*", lambda r: r.abort())
        self.p = self.c.new_page()
        self.errs, self.reads = [], []
        self.p.on("pageerror", lambda e: "ResizeObserver loop" in str(e) or self.errs.append(str(e)))
        self.p.on("response", lambda r: self.reads.append((round(time.time(), 2), r.status, r.url.split("/api/upgrade/", 1)[1])) if "/api/upgrade/" in r.url else None)
        self.p.goto(w.url + (hash_ or f"/#/board?sport={sport}"))

    def rows(self, sport):
        self.p.wait_for_selector(f'#hub-rows>tr[data-record^="{sport}|"]', state="attached", timeout=30000)
        self.p.wait_for_timeout(1200)
        return self.p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t=>[t.dataset.record,t.innerText.replace(/\\s+/g,' ')])")

    def open(self, key):
        self.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()", key)
        self.p.wait_for_function("()=>!document.getElementById('hub-card').hidden&&/[\\d.]+%/.test((document.querySelector('#hub-detail .h-dec-chance')||{textContent:''}).textContent)&&!!document.querySelector('#hub-detail .v3p-sel3 h4')", timeout=20000)
        self.p.wait_for_timeout(2500)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.c.close()


# ------------------------------------------------------------------------------------------------ what the page says, every 50 ms
REC = r"""()=>{
 const vis=e=>e&&e.getClientRects().length>0,T=(s,r=document)=>{const e=typeof s==='string'?r.querySelector(s):s;return vis(e)?e.innerText.replace(/\s+/g,' ').trim():null};
 window.__see=()=>{const o=document.getElementById('hub-card'),open=o&&!o.hidden,d=document.getElementById('hub-detail');let c=null;
   if(open&&d){const bl=d.querySelector('.v3p-lines')||d.querySelector('section.bl'),sel=d.querySelector('#hub-card-line'),on=d.querySelector('.bl-row.is-on');
     let all=d.innerText;const b=bl&&vis(bl)?bl.innerText:'';if(b&&all.includes(b))all=all.replace(b,'\n');
     const s=sel&&vis(sel)?sel.innerText:'';if(s&&all.includes(s))all=all.replace(s,'\n');
     c={id:d.dataset.id,head:T('.v3p-sel3 h4',d),lh:T('.v3p-lh b',d),opt:sel?sel.selectedOptions[0]?.textContent||'':null,cap:T('.h-dec-chance',d),
       add:T('#hub-decision [data-hub=detail-add]',d),side:d.querySelector('.h-side-toggle [aria-pressed=true]')?.dataset.id,dot:d.querySelector('.v3p-scoutdot')?.closest('button')?.dataset.id||null,
       test:d.querySelector('[data-split-line]')?.value??null,tab:d.dataset.v3tab,own:on?{line:T('.bl-ln',on),ch:T('.bl-ch',on),book:T('.bl-nm b',on),age:T('.bl-nm small',on)}:null,block:b.replace(/\s+/g,' '),rest:all}}
   const tr=window.__key&&document.querySelector(`#hub-rows>tr[data-record="${window.__key}"]`);
   return {card:c,row:tr?tr.innerText:null,slip:(document.getElementById('hub-slip-content')?.innerText||''),extra:window.__more?window.__more():''}};
 window.__log=[];let last='';
 const look=()=>{const s=__see(),k=JSON.stringify(s);if(k!==last){last=k;__log.push([Math.round(performance.now()),s])}window.__ticks=(window.__ticks||0)+1;window.__at=Math.round(performance.now())};
 const raf=()=>{look();requestAnimationFrame(raf)};requestAnimationFrame(raf);setInterval(look,50);look()}"""
import re  # noqa: E402

AGE = re.compile(r"\b(just now|\d+ ?(s|sec|m|min|h|d)( ago)?|in \d+[hm].*|checked .*)\b", re.I)


def lines(text):
    """The words of a block, line by line; a figure with its neighbour line as its name. Times and ages are left out."""
    out = []
    for x in (text or "").replace("\t", "\n").split("\n"):
        x = re.sub(r"\s+", " ", x).strip()
        x = re.sub(r"\s*·?\s*\d+(s|m|h)\b( ago)?", "", x)
        if x and not AGE.fullmatch(x) and re.search(r"\d|Over|Under|Lean|^[A-F][+-]?$", x):
            out.append(x)
    return out


def only(a, b):
    b = set(b)
    return [x for x in dict.fromkeys(a) if x not in b]


def mixed(log, part, states):
    """[(ms from, ms to, {state: its own words here})] of the moments when the words of more than one state stand together.
    states: {name: text}; a word belongs to a state when no other state says it."""
    own = {n: {x for x in lines(t) if all(x not in lines(o) for m, o in states.items() if m != n)} for n, t in states.items()}
    out = []
    for i, (t, s) in enumerate(log):
        if not s.get(part):
            continue
        here = lines(s[part])
        has = {n: [x for x in dict.fromkeys(here) if x in w] for n, w in own.items()}
        has = {n: w for n, w in has.items() if w}
        end = log[i + 1][0] if i + 1 < len(log) else t
        if len(has) > 1:
            if out and out[-1][1] == t and out[-1][2] == has:
                out[-1][1] = end
            else:
                out.append([t, end, has])
    return out


LINE = r"(\d+(?:\.\d+)?)"


def pc(x):
    return f"{x * 100:.1f}%"


def not_letter(said, st):
    g = st["grade"] or ""
    if said.startswith("Lean"):
        return bool(re.match(r"[A-F][+-]?$", g)) or said.split()[1].lower() != st["side"]
    return said != g


def of_card(c, st):
    """What is wrong on this card if the row is in state st = {line, side, p (that side's chance), letter, units, proj}; [] = all of it is st's.
    The member's side may be the other one: its chance is then 1 - p (nothing here has pushes unless st says so)."""
    bad, L = [], f"{st['line']:g}"
    side = c["side"]
    if c["head"] and c["head"].split()[-1] != L:
        bad.append(f"headline {c['head']} != {L}")
    if c["head"] and not c["head"].lower().startswith(side):
        bad.append(f"headline {c['head']} on side {side}")
    if c["lh"] and c["lh"] != L:
        bad.append(f"line {c['lh']} != {L}")
    if c["opt"] and not re.search(rf"(?<![\d.]){re.escape(L)}(?![\d.])", c["opt"]):
        bad.append(f"line menu {c['opt']} != {L}")
    p = st[side]
    said = re.findall(r"\d+\.\d%", c["cap"] or "")
    if said and set(said) != {pc(p)}:
        bad.append(f"chance {said} != {pc(p)}")
    if st["side"] and side == st["side"]:
        m = re.search(r"(?<![A-Za-z])([A-F][+-]?|Lean (?:Over|Under))(?![A-Za-z])", re.sub(r"chance of \w+ [\d.]+", "", c["cap"] or ""))
        if m and not_letter(m.group(1), st):
            bad.append(f"letter {m.group(1)} != {st['grade']}")
        m = re.search(r"Stake ([\d.]+)U", c["cap"] or "")
        if m and st.get("units") is not None and float(m.group(1)) != st["units"]:
            bad.append(f"stake {m.group(1)} != {st['units']}")
    if c["dot"] and st["side"] and c["dot"] != st["side"]:
        bad.append(f"Grader tag on {c['dot']}, Grader is {st['side']}")
    if c["add"] and (m := re.search(rf"(Over|Under) {LINE}", c["add"])) and (m.group(2) != L or m.group(1).lower() != side):
        bad.append(f"Add {m.group(0)} != {side} {L}")
    r = re.sub(r"\s+", " ", c["rest"])
    test = c["test"] if c["test"] not in (None, "", L) and float(c["test"] or 0) != st["line"] else None
    for m in re.finditer(rf"(Over|Under) {LINE}(?![\d%/])|(?:line |dashed line = |vs ){LINE}(?![\d%/])|against the {LINE} line|{LINE} line\b", r):
        v = next(x for x in m.groups()[1:] if x)
        if v != L and v != (f"{float(test):g}" if test else None):
            bad.append(f"text '{r[max(0, m.start() - 25):m.end() + 12]}' != {L}")
    P = st["proj"]
    for m in re.finditer(rf"(?:Projected|Projection|projects|Projection vs line) {LINE}|{LINE} (?:Proj\b|projected)", r):
        v = float(m.group(1) or m.group(2))
        if P is not None and abs(v - round(P, 1)) > .051:
            bad.append(f"projection '{m.group(0)}' != {P}")
    return bad


def of_row(t, st):
    t = re.sub(r"[\u25b2\u25bc] [\d.]+ from [\d.]+ ", "", re.sub(r"\s+", " ", t))
    if (d := re.search(rf"{LINE}\s*(?:Standard)?\s*(?:PrizePicks|Underdog)\s*checked .*?\s{LINE}\s*[\u25b2\u25bc]\s*(Over|Under)\s*(\d+\.\d%)\s*(Lean \w+|[A-F][+-]?)\s*Stake ([\d.]+)U", t)):      # the wide board
        bad = [f"row line {d[1]} != {st['line']:g}"] if float(d[1]) != st["line"] else []
        bad += [f"row projection {d[2]} != {st['proj']}"] if abs(float(d[2]) - round(st["proj"] if st["proj"] is not None else -99, 1)) > .051 else []
        bad += [f"row side {d[3]} != {st['side']}"] if d[3].lower() != st["side"] else []
        bad += [f"row chance {d[4]} != {pc(st[st['side']])}"] if st["side"] and d[4] != pc(st[st["side"]]) else []
        bad += [f"row letter {d[5]} != {st['grade']}"] if not_letter(d[5], st) else []
        return bad + ([f"row stake {d[6]} != {st['units']}"] if float(d[6]) != st["units"] else [])
    bad, r, L = [], re.sub(r"\s+", " ", t), f"{st['line']:g}"
    if st["side"] is None:                                         # letters switched off: both chances beside a line without a side
        o, u = st["over"], st["under"]
        for want in (rf" {re.escape(L)} QB", rf"Over {pc(o)}", rf"Under {pc(u)}", rf"Proj {st["proj"] or 0:.1f}"):
            if not re.search(want, r):
                bad.append(f"row lacks '{want}'")
        return bad
    if not (m := re.search(rf"(Over|Under) {LINE}", r)) or m.group(2) != L or m.group(1).lower() != st["side"]:
        bad.append(f"row {m and m.group(0)} != {st['side']} {L}")
    if (m := re.search(r"(\d+\.\d%)", r)) and m.group(1) != pc(st[st["side"]]):
        bad.append(f"row chance {m.group(1)} != {pc(st[st['side']])}")
    if (m := re.search(r"\d% (Lean \w+|[A-F][+-]?) ", r)) and not_letter(m.group(1), st):
        bad.append(f"row letter {m.group(1)} != {st['grade']}")
    if (m := re.search(r"Stake ([\d.]+)U", r)) and st.get("units") is not None and float(m.group(1)) != st["units"]:
        bad.append(f"row stake {m.group(1)} != {st['units']}")
    if (m := re.search(rf"Proj {LINE}", r)) and abs(float(m.group(1)) - round(st["proj"] if st["proj"] is not None else -99, 1)) > .051:
        bad.append(f"row projection {m.group(1)} != {st['proj']}")
    return bad


def judge(log, states, end=None, key=None):
    """[[from ms, for ms, what]]: every stretch in which the card, the row, or card and row together are no single one of these states; and the
    card's Lines block naming the selected line otherwise than the headline."""
    out = []

    def add(t, e, what):
        for x in out:
            if x[2] == what and x[0] + x[1] >= t - 1:
                x[1] = e - x[0]
                return
        out.append([t, e - t, what])
    for i, (t, s) in enumerate(log):
        e = log[i + 1][0] if i + 1 < len(log) else end or t
        c, r = s["card"], s["row"]
        cs = rs = None
        if c and c["head"] is not None and (key is None or c["id"] == key):
            by = {n: of_card(c, st) for n, st in states.items()}
            cs = {n for n, b in by.items() if not b}
            if not cs:
                n = min(by, key=lambda n: len(by[n]))
                add(t, e, f"CARD is no single state (nearest {n}): " + "; ".join(by[n][:4]))
            o = c["own"]
            if o:
                L = c["head"].split()[-1]
                if re.findall(r"[\d.]+", o["line"] or "")[-1:] != [L]:
                    add(t, e, f"LINES BLOCK selected row {o['book']} {o['line']} {o['ch']}, headline {c['head']}")
                a, b = re.findall(r"\d+\.\d%", o["ch"] or ""), re.findall(r"\d+\.\d%", c["cap"] or "")
                if a and b and a[0] != b[0]:
                    add(t, e, f"LINES BLOCK selected row chance {a[0]} at {o['line']}, headline {b[0]} at {L}")
        if r:
            by = {n: of_row(r, st) for n, st in states.items()}
            rs = {n for n, b in by.items() if not b}
            own = {"underdog": "UD", "prizepicks": "PP"}.get((key or "||").split("|")[1])
            for m in re.finditer(rf"\b([OU]) {LINE} {own}\b( [\d.]+)?", re.sub(r"\s+", " ", r)) if own else ():
                if all(float(m.group(2)) != states[n]["line"] for n in rs or by):
                    add(t, e, f"ROW books cell says {m.group(0)}, the row's own line at {own} is {[states[n]['line'] for n in rs or by]}")
            if not rs:
                n = min(by, key=lambda n: len(by[n]))
                add(t, e, f"ROW is no single state (nearest {n}): " + "; ".join(by[n][:4]))
        if cs and rs and not cs & rs:
            add(t, e, f"CARD {sorted(cs)} but ROW {sorted(rs)}")
    return out


class Flow:
    """One page, some steps, and what the server's board said after each: every sample is judged against those states."""

    def __init__(self, engine, w, size, sport, name, book, capfd, case, rnd=.12, hash_=None, open_=True):
        self.w, self.sport, self.size, self.engine, self.capfd, self.rnd = w, sport, size, engine, capfd, rnd
        self.case = f"{engine.kind} {size['width']} {sport} {case}"
        self.g = Page(engine, w, size, sport, hash_=hash_)
        self.p = self.g.p
        rows = self.g.rows(sport)
        self.key = next(k for k, t in rows if name in t and f"|{book}|" in k)
        self.p.evaluate("k=>{window.__key=k}", self.key)
        if open_:
            self.g.open(self.key)
        self.states, self.notes, self.n = {}, [], 0

    def track(self, *keys):
        for k in keys:
            r = self.w.record(self.sport, k)
            self.states[k] = {"0": state_of(r) if r else None}

    def start(self):
        self.p.evaluate(REC)
        self.track(*{self.key, self.p.evaluate("()=>__see().card?.id") or self.key})
        a = self.p.evaluate("()=>__see()")
        bad = judge_all([[0, a]], self.states, self.key, 1)
        self.first = a
        if bad:
            self.notes.append(["BEFORE ANY CHANGE", bad])
        self.p.evaluate("r=>{Math.random=()=>r}", self.rnd)
        self.g.reads.clear()
        self.t0 = self.p.evaluate("()=>__at")
        return self

    def change(self, fn, wait=1500, told=True):
        """fn changes the feeds; every tracked row's new state is remembered."""
        self.n += 1
        fn()
        end = time.time() + 8
        while told:
            got = {k: (lambda r: r and state_of(r))(self.w.record(self.sport, k)) for k in self.states}
            if any(got[k] != list(v.values())[-1] for k, v in self.states.items()):
                for k, v in self.states.items():
                    v[str(self.n)] = got[k]
                break
            assert time.time() < end, "the board never changed"
            time.sleep(.1)
            self.w.again()
        self.p.wait_for_timeout(wait)
        return self

    def end(self, wait=5000, fresh=True, side=None, tab=None, shot=True):
        p = self.p
        p.wait_for_timeout(wait)
        log, ticks, at, last = p.evaluate("()=>[__log,__ticks,__at,__see()]")
        o = {"case": self.case, "errs": self.g.errs, "ticks": ticks, "ms": at - self.t0, "states": self.states, "notes": self.notes,
             "reads": [f"{r[1]} {r[2].split('&rev')[0][:60]}" for r in self.g.reads if not r[2].startswith("live?on")][:30],
             "found": [[a - self.t0, b, c] for a, b, c in judge_all(log, self.states, self.key, at)]}
        os.makedirs("out", exist_ok=True)
        name = re.sub(r"[^\w+-]", "_", self.case)
        if shot:
            p.screenshot(path=f"out/{name}.png")
        self.g.c.close()
        if fresh and last["card"]:
            b = fresh_view(self.engine, self.w, self.size, self.sport, last["card"]["id"], side, tab, self.key)
            x, y = last["card"]["rest"], b["card"]["rest"]
            o["end"] = {"page_only": only(lines(x), lines(y)), "fresh_only": only(lines(y), lines(x))}
            o["fresh_own_block"] = [b["card"]["head"], b["card"]["own"]]
        o["last"] = {"head": last["card"] and last["card"]["head"], "row": last["row"] and re.sub(r"\s+", " ", last["row"])[:160]}
        with self.capfd.disabled():
            print("\nNUM|" + json.dumps(o, ensure_ascii=True), flush=True)
        o["log"] = log
        with open(f"out/{name}.json", "w", encoding="utf-8") as f:
            json.dump(o, f, ensure_ascii=False)
        return o


def judge_all(log, by_key, row_key, end):
    out = []
    for k, states in by_key.items():
        states = {n: s for n, s in states.items() if s}
        part = [[t, {"card": s["card"] if s["card"] and s["card"]["id"] == k else None, "row": s["row"] if k == row_key else None}] for t, s in log]
        if states:
            out += judge(part, states, end, k)
    return sorted(out)


def fresh_view(engine, w, size, sport, key, side=None, tab=None, row_key=None):
    """The same server state, a page opened now, live lines off."""
    w.env.mp.setenv("SCOUT_LIVE_LINES", "0")
    try:
        with Page(engine, w, size, sport, user="good-other") as g:
            have = [k for k, _ in g.rows(sport)]
            g.p.evaluate("k=>{window.__key=k}", row_key or key)
            if key in have:
                g.open(key)
            else:
                g.open(row_key)
                g.p.evaluate("k=>{const s=document.getElementById('hub-card-line');s.value=k;s.dispatchEvent(new Event('change',{bubbles:true}))}", key)
                g.p.wait_for_function("k=>document.getElementById('hub-detail').dataset.id===k", arg=key, timeout=9000)
                g.p.wait_for_timeout(1500)
            if side:
                g.p.evaluate("s=>{const b=document.querySelector(`#hub-decision .h-side-toggle [data-id=${s}]`);if(b.getAttribute('aria-pressed')!=='true')b.click()}", side)
                g.p.wait_for_timeout(600)
            if tab:
                g.p.evaluate("t=>document.querySelector(`#hub-detail [data-v3p-tab=\"${t}\"]`)?.click()", tab)
                g.p.wait_for_timeout(900)
            g.p.wait_for_timeout(1500)
            g.p.evaluate(REC)
            return g.p.evaluate("()=>__see()")
    finally:
        w.env.mp.setenv("SCOUT_LIVE_LINES", "1")
