"""speed-05: a shared prop link opens its card from the short first copy while the full board is still on its way: the very player, stat,
period, app and line of the link or nothing, no Add until the full board is in, and that board then takes its place. Made-up lines."""
import copy
import json
import re
from collections import Counter
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

import server
import workspace_api
from tests.test_board_first_phone_1222_browser import CARD, Site, big, chrome, env, members, pack_of, play, today  # noqa: F401

SHUT = "()=>document.querySelector('#hub-card').hidden"
OPEN = "()=>{const c=document.querySelector('#hub-card');return c&&!c.hidden&&c.innerText.length>80}"
ADD = "()=>[...document.querySelectorAll('#hub-card [data-hub=\"detail-add\"],#hub-card [data-v3p=\"add\"],#hub-card .h-dec-alt,#hub-card .h-dec-add')].map(b=>!b.disabled&&!b.inert)"
SAID = "()=>(document.getElementById('u-toast')||{}).textContent||''"
READY = "()=>!!document.querySelector('#hub-decision')?.innerHTML"          # a card that could not be read has no decision
TAB = "()=>document.querySelector('#hub-detail').dataset.tab"
LEGS = "()=>fetch('/api/upgrade/state').then(r=>r.json()).then(d=>(d.slip?.legs||[]).length)"
NOTES = re.compile("no longer on the board|is not offered now|line changed", re.I)


def link(r):
    return "/?" + urlencode({"sport": r["sport"], "player": r["player"]["key"], "stat": r["market"]["stat"], "period": r["market"]["period"],
                             "book": r["offer"]["platform"], "line": r["offer"]["line"]})


def rid(r):
    return "|".join([r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"])])


@pytest.fixture
def shared(chrome, members):  # noqa: F811
    old = today(chrome, members)
    by = {rid(r): r for r in old["board"]["records"]}
    rec = next(r for r in (by[k] for k, _ in old["rows"]) if r["scout"].get("side") and r["offer"][r["scout"]["side"]]["offered"]
               and r["scout"].get("units") and r["offer"]["platform"] in ("prizepicks", "underdog"))
    return old, rec


def site(chrome, members, tag, old, hold=True, **kw):  # noqa: F811
    s = Site(chrome, members, tag, **kw)
    s.pack, s.hold = copy.deepcopy(pack_of(old, members)), hold
    # the fixture copies its board rows but has a card for its first ones only: the same card around the row asked for
    s.cards = {rid(r): r for r in (json.loads(s.boards["cs2"]) if s.boards else old["board"])["records"]}
    first = next(iter(workspace_api.snapshot(server)["index"]))

    def card(route):
        path = route.request.url.split("/api/upgrade/", 1)[1]
        s.calls.append(("GET", path))
        q = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
        row = s.cards.get("|".join([q.get("sport", "cs2"), q["book"], q["id"]]))
        if row is None:
            return s.send(route, {"error": "not found"}, 404)
        doc = route.fetch(url=members.url + "/api/upgrade/line?" + urlencode({"sport": "cs2", "book": first[0], "id": first[1]})).json()
        s.send(route, {**doc, "record": row})
    s.c.route("**/api/upgrade/line?**", card)
    s.p.add_init_script("addEventListener('DOMContentLoaded',()=>{window.__said=[];new MutationObserver(()=>{const t=(document.getElementById('u-toast')||{}).textContent;"
                        "if(t&&__said.at(-1)!==t)__said.push(t)}).observe(document.documentElement,{childList:true,subtree:true,characterData:true})})")
    return s


def settled(p):
    text = None
    for _ in range(30):
        p.wait_for_timeout(300)
        now = p.evaluate(CARD)
        if now == text:
            break
        text = now
    return text


def held(s):
    """The board has been asked for and has not answered; the copy had its time."""
    s.p.wait_for_selector("#u-hub", state="attached", timeout=30000)
    for _ in range(60):
        if s.held and s.asks:
            break
        s.p.wait_for_timeout(100)
    s.p.wait_for_timeout(2500)
    assert s.held and s.asks == ["board-first?sport=cs2"], (len(s.held), s.asks)


def said(p):
    return [t for t in p.evaluate("()=>window.__said||[]") if NOTES.search(t)]


def test_the_card_opens_before_the_board_and_ends_as_todays_card(chrome, members, shared):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "share0", old, hold=False)
    try:
        s.pack = None                                               # no short copy: the page as it was
        s.open(link(rec), rows=False).wait_for_function(OPEN, timeout=30000)
        s.live()
        want = settled(s.p)
        assert any(s.p.evaluate(ADD)), (s.p.evaluate(ADD), s.p.evaluate("(document.querySelector('#hub-decision')||{}).innerHTML"))
    finally:
        s.close()
    s = site(chrome, members, "share1", old)
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        settled(p)
        assert p.evaluate("GraderBell().records.length") == 0 and s.held and p.evaluate(READY), "opened while the full board was away"
        lines = {u for m, u in s.calls if u.startswith("line?")}
        assert lines and all(str(rec["offer"]["offer_id"]) in u for u in lines), lines
        assert not any(p.evaluate(ADD)), p.evaluate(ADD)
        p.evaluate("()=>document.querySelectorAll('#hub-card [data-hub=\"detail-add\"],#hub-card .h-dec-alt').forEach(b=>{b.disabled=false;b.click()})")
        p.wait_for_timeout(1200)
        assert p.evaluate(LEGS) == 0, "nothing is added from the short copy"
        p.evaluate("document.querySelector('#hub-tab-stats').click()")
        p.wait_for_timeout(400)
        assert p.evaluate(TAB) == "stats"
        s.release()
        s.live()
        settled(p)
        assert p.evaluate(TAB) == "stats", "the open card stays as the member left it"
        assert any(p.evaluate(ADD))
        p.evaluate("document.querySelector('#hub-tab-overview').click()")
        assert settled(p) == want
        assert p.evaluate("location.search+location.hash") == "#/board?sport=cs2"
        assert s.asks == ["board-first?sport=cs2"] and not said(p) and not s.errs, (s.asks, said(p), s.errs)
        assert len([1 for m, u in s.calls if u == "board" or u.startswith("board?")]) == 1
    finally:
        s.close()


@pytest.mark.parametrize("what", ["other line", "other app", "other period", "not in it", "past its time", "off"])
def test_nothing_else_is_opened_and_the_board_opens_the_link(chrome, members, shared, what):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "share-" + what.replace(" ", ""), old)
    mine = [r for r in s.pack["records"] if r["player"]["key"] == rec["player"]["key"] and r["market"]["stat"] == rec["market"]["stat"]]
    if what == "other line":
        for r in mine:
            r["offer"]["line"] += 1
    elif what == "other app":
        s.pack["records"] = [r for r in s.pack["records"] if r not in mine or r["offer"]["platform"] != rec["offer"]["platform"]]
    elif what == "other period":
        for r in mine:
            r["market"]["period"] = "another"
    elif what == "not in it":
        s.pack["records"] = [r for r in s.pack["records"] if r not in mine]
    elif what == "past its time":
        s.pack["first"]["until"] = members.at - 1
    else:
        s.pack = None
    try:
        p = s.open(link(rec), rows=False)
        held(s)
        assert p.evaluate(SHUT) and not said(p)
        s.release()
        p.wait_for_function(OPEN, timeout=20000)
        settled(p)
        assert p.evaluate(READY) and rid(rec) == p.evaluate("document.querySelector('#hub-detail').dataset.id") and not said(p) and not s.errs, (said(p), s.errs)
    finally:
        s.close()


@pytest.mark.parametrize("status", [404, 500])
def test_a_card_that_cannot_be_read_waits_for_the_board(chrome, members, shared, status):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, f"share{status}", old)
    s.p.route("**/api/upgrade/line?**", lambda r: s.send(r, {"error": "not found" if status == 404 else "no"}, status))
    try:
        p = s.open(link(rec), rows=False)
        held(s)
        assert p.evaluate(SHUT) and not said(p), said(p)
        s.p.unroute("**/api/upgrade/line?**")
        s.release()
        p.wait_for_function(OPEN, timeout=20000)
        assert not said(p) and not s.errs, (said(p), s.errs)
    finally:
        s.close()


@pytest.mark.parametrize("what", ["moved", "gone"])
def test_the_full_board_has_the_last_word(chrome, members, shared, what):  # noqa: F811
    old, rec = shared
    full = copy.deepcopy(old["board"])
    same = lambda r: (r["player"]["key"], r["market"]["stat"]) == (rec["player"]["key"], rec["market"]["stat"])  # noqa: E731
    if what == "moved":
        for r in full["records"]:
            if same(r):
                r["offer"].update(line=r["offer"]["line"] + 1, revision="moved-" + str(r["offer"]["revision"]))
    else:
        full["records"] = [r for r in full["records"] if not same(r)]
    s = site(chrome, members, "share" + what, old, boards={"cs2": json.dumps(full)})
    now, s.cards = s.cards, {rid(rec): rec}                         # the server's card is still the shared line's while the board is away
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        settled(p)
        assert p.evaluate(READY) and s.held
        s.cards = now
        s.release()
        s.live()
        p.wait_for_timeout(1500)
        notes = said(p)
        if what == "gone":
            assert p.evaluate(SHUT) and len(notes) == 1 and "no longer on the board" in notes[0], notes
        else:
            assert len(notes) == 1 and f"The shared line {rec['offer']['line']} is not offered now" in notes[0], notes
        assert not s.errs, s.errs
    finally:
        s.close()


def test_a_closed_card_stays_closed(chrome, members, shared):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "shareshut", old)
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        settled(p)
        p.keyboard.press("Escape")
        p.wait_for_function(SHUT, timeout=5000)
        s.release()
        s.live()
        p.wait_for_timeout(1000)
        assert p.evaluate(SHUT) and not said(p) and not s.errs, (said(p), s.errs)
    finally:
        s.close()


def test_a_member_who_went_to_another_sport_is_left_there(chrome, members, shared):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "sharesport", old, viewport={"width": 1440, "height": 900})
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        settled(p)
        other = p.evaluate("()=>{const b=[...document.querySelectorAll('#hub-sports [data-id]')].find(b=>b.dataset.id!=='cs2'&&b.dataset.id!=='all');b.click();return b.dataset.id}")
        s.release()
        p.wait_for_timeout(4000)
        assert p.evaluate("(document.querySelector('#hub-sports [aria-selected=true],#hub-sports [aria-pressed=true],#hub-sports [aria-current]')||{}).dataset?.id") in (other, None)
        assert other in p.evaluate("location.hash") and not said(p) and not s.errs, (p.evaluate("location.hash"), said(p), s.errs)
    finally:
        s.close()


def test_the_card_goes_when_the_copy_is_over_or_access_is(chrome, members, shared):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "shareend", old)
    s.pack["first"]["until"] = members.at + 10
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        p.wait_for_timeout(1500)
        assert p.evaluate(READY)
        p.wait_for_function(SHUT, timeout=15000)
        s.release()
        p.wait_for_function(OPEN, timeout=20000)
        assert not said(p) and not s.errs, (said(p), s.errs)
    finally:
        s.close()
    s = site(chrome, members, "sharegone", old)
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        settled(p)
        assert p.evaluate(READY)
        s.fail = 403
        s.release()
        p.wait_for_function("()=>{const c=document.querySelector('#hub-card');return !c||c.hidden}", timeout=8000)
    finally:
        s.close()


def row_of(rec, book, oid, sport="cs2"):
    r = copy.deepcopy(rec)
    r["sport"] = sport
    r["offer"].update(platform=book, platform_label={"prizepicks": "PrizePicks", "underdog": "Underdog"}[book], offer_id=oid)
    return r


@pytest.mark.parametrize("early", [True, False], ids=["early-card", "as-today"])
def test_another_sports_line_can_be_added_while_the_shared_one_waits(chrome, members, shared, early):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, f"sharelol{early}", old, viewport={"width": 1440, "height": 900})
    pack, lol = s.pack, row_of(rec, rec["offer"]["platform"], "lol-1", "lol")
    lol["player"].update(key="made-up-lol", name="Made Up Lol")
    s.pack = lambda sport: pack if sport == "cs2" and early else None
    s.cards[rid(lol)] = lol
    s.c.route("**/api/upgrade/board?sport=lol*", lambda r: s.send(r, {**{k: v for k, v in old["board"].items() if k != "records"}, "sport": "lol", "records": [lol]}))
    try:
        p = s.open(link(rec), rows=False)
        if early:
            p.wait_for_function(OPEN, timeout=15000)
            settled(p)
            assert not any(p.evaluate(ADD)), p.evaluate(ADD)
        else:
            held(s)
        p.evaluate("()=>document.querySelector('#hub-sports [data-id=lol]').click()")
        p.wait_for_selector('#hub-rows tr[data-record^="lol|"] .h-player', timeout=15000).evaluate("b=>b.click()")
        p.wait_for_function("id=>document.querySelector('#hub-detail').dataset.id===id", arg=rid(lol), timeout=10000)
        settled(p)
        assert s.held and all(p.evaluate(ADD)) and p.evaluate(ADD), p.evaluate("(document.querySelector('#hub-decision')||{}).innerHTML")
        p.evaluate("()=>document.querySelector('#hub-card [data-hub=\"detail-add\"]').click()")
        p.wait_for_function("()=>/On slip/.test(document.querySelector('#hub-decision').innerText)", timeout=8000)
        s.release()
        s.live()
        p.wait_for_timeout(1000)
        assert p.evaluate("document.querySelector('#hub-detail').dataset.id") == rid(lol) and not said(p) and not s.errs, (said(p), s.errs)
    finally:
        s.close()


@pytest.mark.parametrize("end", ["copy", "board", "gone"])
def test_a_line_chosen_in_the_early_card_stands(chrome, members, shared, end):  # noqa: F811
    """The member goes to the other app's line of the same prop. The board, or the copy's end and then the board, brings no jump back."""
    old, rec = shared
    twin = row_of(rec, "underdog" if rec["offer"]["platform"] == "prizepicks" else "prizepicks", "twin-1")
    full = copy.deepcopy(old["board"])
    full["records"] = [r for r in full["records"] if rid(r) == rid(rec) or (r["player"]["key"], r["market"]["stat"]) != (rec["player"]["key"], rec["market"]["stat"])]
    full["records"] += [] if end == "gone" else [twin]
    s = site(chrome, members, "sharetwin" + end, old, boards={"cs2": json.dumps(full)})
    s.pack["records"].append(twin)
    s.cards[rid(twin)] = twin
    at = "()=>document.querySelector('#hub-detail').dataset.id"
    if end != "board":
        s.pack["first"]["until"] = members.at + 12
    try:
        p = s.open(link(rec), rows=False)
        p.wait_for_function(OPEN, timeout=15000)
        p.wait_for_function(READY)
        p.evaluate("id=>{const b=document.createElement('button');b.dataset.hub='card-line';b.dataset.id=id;document.querySelector('#hub-detail').append(b);b.click()}", rid(twin))
        p.wait_for_function("id=>document.querySelector('#hub-detail').dataset.id===id", arg=rid(twin), timeout=8000)
        assert s.held and not any(p.evaluate(ADD)), p.evaluate(ADD)
        if end != "board":
            p.wait_for_function(SHUT, timeout=15000)                # no copy and no board behind it: not shown
        s.release()
        s.live()
        if end == "gone":
            p.wait_for_timeout(1500)
            assert p.evaluate(SHUT) and "no longer on the board" in p.evaluate(SAID), p.evaluate(SAID)
        else:
            p.wait_for_function(OPEN, timeout=20000)
            settled(p)
            assert p.evaluate(at) == rid(twin) and any(p.evaluate(ADD)) and not said(p), (p.evaluate(at), p.evaluate(ADD), said(p))
        assert not s.errs, s.errs
    finally:
        s.close()


def test_requests_of_one_shared_link(chrome, members, shared):  # noqa: F811
    old, rec = shared
    s = site(chrome, members, "sharecount", old, hold=False)
    try:
        s.open(link(rec), rows=False).wait_for_function(OPEN, timeout=30000)
        s.p.wait_for_timeout(8000)
        n = Counter(m + " " + u.split("?")[0] for m, u in s.calls)
        text = f"REQUESTS share: {sum(n.values())} in 8 s after the card: {dict(n.most_common())} boards {[u for m, u in s.calls if u.startswith('board')]}"
        print(text, flush=True)
        assert n["GET state"] == 1 and n["GET board-first"] == 1, text
    finally:
        s.close()
