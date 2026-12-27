"""One moment (Dec 25, 2026): the words of a freshly opened page with live lines OFF are collected for two states of a row, on every tab and both
sides. A word only one of them says is that state's own. An open live page whose row says the new state may hold none of the old one's, however
long the card's document takes. Nothing here knows which figure is which: projections, ranges, factors, tallies and sentences are held to one rule."""
import copy
import json
import re
import time
import urllib.request

import whop_auth
from tests.live4_harness import NAMES, PHONE, Page, REC, S as S4, engine, env, play, put as put4, st, state_of, world  # noqa: F401


AGE = re.compile(r"· \d+[mhs]\b|\b(just now|\d+ ?(s|sec|m|min|h|d) ago|in \d+[hm][^·]*|checked [^·]*|starts in [^·]*|\d+:\d\d ?(am|pm)?)", re.I)


def words(t):
    out = []
    for x in (t or "").replace("\t", "\n").split("\n"):
        x = AGE.sub("", re.sub(r"\s+", " ", x)).strip(" ·,")
        if x and re.search(r"\d|Over|Under|Lean|^[A-F][+-]?$", x):
            out.append(x)
    return out


class Sport:
    """put(state name) changes what the server reads; key = the row; mate = the prop's row at the other app, or None"""
    def __init__(self, w, sport, exp=None):
        self.w, self.sport, self.exp, self.n = w, sport, exp, 0
        self.S = S4.get(sport) or X[sport]
        self.first = copy.deepcopy(w.env.sports.boards[sport]) if sport in ("nba", "nfl") else None
        if sport in ("soccer", "tennis"):                            # his first-half line would stand for him on a phone: only the followed one stays
            exp[sport]["offers"][:] = [o for o in exp[sport]["offers"] if o["offer_id"] != "half"]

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
                self.key = f"{self.sport}|{rec['offer']['platform']}|{rec['offer']['offer_id']}"
                q = bare(self.w.record(self.sport, self.key))
                self.said[what] = self.before = q
                return q
            time.sleep(.15)
            self.w.again()
        raise AssertionError((what, self.S[what], q, self.said))

    def all(self):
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
            w.sport(self.sport, "ud:1" if self.sport == "nba" else "ud:n1", drop=True)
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
# the card's words. Not "Line movement": its chances are the estimate at each reading, so an earlier one is history there and not a leftover
# WebKit writes the label "Line" and the first entry of its closed menu as one word: which app stands first there is no number
CARD = "()=>{const d=document.getElementById('hub-detail');let t=d.innerText;for(const e of d.querySelectorAll('.rt-panel'))if(e.innerText)t=t.replace(e.innerText,'');return t.replace(/(^|\\n)Line(?=[A-Z])/g,'$1Line\\n')}"


def find(rows, sport):
    name, book = WHO[sport]
    return next(k for k, t in rows if name in t and f"|{book}|" in k)


def opened(p, key):
    p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"] .h-player`).click()", key)
    p.wait_for_function("()=>!document.getElementById('hub-card').hidden&&/[\\d.]+%/.test(document.getElementById('hub-detail').innerText)&&!!document.querySelector('#hub-detail .v3p-sel3 h4')", timeout=25000)


def fresh_words(engine, w, size, sport, key=None):
    """{"row": words, "card": words} of this server state on a page opened now with live lines off"""
    w.env.mp.setenv("SCOUT_LIVE_LINES", "0")
    try:
        with Page(engine, w, size, sport, user="good-fresh") as g:
            rows = g.rows(sport)
            key = key or find(rows, sport)
            g.p.wait_for_timeout(700)
            row = words(g.p.evaluate("k=>document.querySelector(`#hub-rows>tr[data-record=\"${k}\"]`).innerText", key))
            opened(g.p, key)
            # the first card a server just started makes takes seconds: no tabs before its document is there
            g.p.wait_for_selector("#hub-detail [data-v3p-tab]", state="attached", timeout=30000)
            g.p.wait_for_timeout(1800)
            own = g.p.evaluate("()=>document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id")
            tabs = g.p.evaluate("()=>[...document.querySelectorAll('#hub-detail [data-v3p-tab]')].map(b=>b.dataset.v3pTab)")
            got, before = {}, None
            for _ in range(4):                                     # until two walks say the same: on a slow machine a part comes late
                for side in dict.fromkeys([own, "over", "under"] if own else [None]):
                    if side:
                        g.p.evaluate(SIDE, side)
                    for t in tabs:
                        g.p.evaluate(TAB, t)
                        g.p.wait_for_timeout(260)
                        got[f"{side}|{t}"] = words(g.p.evaluate(CARD))
                if got == before:
                    break
                before = dict(got)
            assert got and all(got.values()), (tabs, {k: len(v) for k, v in got.items()})
            return {"key": key, "row": row, "card": sorted({x for v in got.values() for x in v}), "by": got, "own": own, "tabs": tabs, "errs": g.errs}
    finally:
        w.env.mp.setenv("SCOUT_LIVE_LINES", "1")


def own_words(states):
    """{state: words only this state says, on its row or its card}"""
    every = {n: set(v["row"]) | set(v["card"]) for n, v in states.items()}
    return {n: {x for x in ws if all(x not in o for m, o in every.items() if m != n)} for n, ws in every.items()}
