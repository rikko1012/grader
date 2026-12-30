"""nhl-blink-1230. A first period's finished games stand 300 s from the pass which proved them, so that they do not all go out together
before the next document is on the board. Made-up players and ids. Real worker proofs, offer files, reader (current) and web build."""
from copy import deepcopy
from datetime import timedelta
import json
import threading
import time as real

import pytest

import league_ready
import server
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import current_quotes as cq, member, price_options as po
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, item, offer, setup

C = NOW.timestamp()
ENV = dict(SCOUT_NEWSPORT_MEMBER_SNAPSHOT="1", SCOUT_RESEARCH_1220="1")
at = lambda s: wire.iso(C + s)
# Dec 30, 2026, seconds from the pass: PrizePicks as that pass saw it, the later PrizePicks feeds, the later Underdog feed, and the next
# document on the board (read by the member at 20:54:26, 20:55:40 and, at the latest, 21:01:07).
BLINKS = {"20:53:50": (-113, (22, 145), 156, 216), "20:55:17": (-65, (58,), 69, 203), "20:59:22": (-35, (88,), 122, 285)}


class Site:
    def __init__(self, path, monkeypatch):
        self.path, self.mp, self.now = path, monkeypatch, C
        self.dir = path / "nhl"
        self.dir.mkdir()
        self.offers = [offer(k) for k in nhl_period.LABELS]
        self.offers.append(offer("goals", scope="full_game", label="Goals", offer_id="8000"))

    def doc(self, seen=-1, checked=0, offers=None):
        offers = [dict(o, observed_at=at(seen)) for o in offers or self.offers]
        doc = attach(self.path, offers, now=NOW + timedelta(seconds=checked))
        assert doc["counts"]["nhl_pp_1p_sent_logs"] == 4
        return dict(doc, schema=member.SCHEMA, version=member.VERSION, built_at=at(checked), expires_at=at(checked + 180),
                    feeds={wire.PP: dict(at=at(seen), state="ok")})

    def worker(self, doc):
        member.write(self.dir / member.SNAPSHOT_NAME, doc)

    def feed(self, seen, change=None, second=None, drop=()):
        offers = [dict(o, observed_at=at(seen)) for o in self.offers if o["offer_id"] not in drop]
        if change:
            offers[0].update(change)
        other = [item(o) for o in offers]
        if second:
            o, prices = offers[0], other[0][1]
            prices[1][1][1] = second
            prices[0] = wire.seal(o, prices[1])
        block = dict(sport="nhl", platform=wire.PP, seen=at(seen), main={}, other=other)
        (self.dir / "offers.json").write_text(json.dumps(dict(sport="nhl", platform=wire.PP, inventory_v=1, offers=[], received=len(other),
                                                              inventory_rows=0, built_at=at(seen), research_prices=block)), encoding="utf-8")

    def underdog(self, seen):
        (self.dir / "underdog-offers.json").write_text(json.dumps(dict(
            sport="nhl", platform=wire.UD, inventory_v=1, offers=[], received=0, inventory_rows=0, built_at=at(seen))), encoding="utf-8")

    def read(self, t):
        return cq.current(self.path, "nhl", ENV, now=NOW + timedelta(seconds=t))

    def shown(self, doc, t):
        """{offer: its games are on the member's board} by the web's own build at second t; None = no board."""
        self.now = C + t
        self.mp.setattr(web, "_SNAP", {})
        self.mp.setattr(web.remote, "call", lambda *a, **k: (json.loads(json.dumps(doc)), None))
        if doc is None or web._build(server, "nhl")[0] != 200:
            return None
        snap = web._SNAP["nhl"]
        for x in snap["index"].values():
            end = x["rec"].get("history_until")
            assert end is None or C + t < end <= wire.ts(x["offer"]["observed_at"]) + wire.LIFE
        return {x["offer"]["offer_id"]: bool(x["rec"]["history"]["l10"]) for x in snap["index"].values()}

    def board(self, t):
        return self.shown(self.read(t), t)


@pytest.fixture
def site(tmp_path, monkeypatch):
    for key in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key, "1")
    monkeypatch.delenv(wire.PROOF_SWITCH, raising=False)
    monkeypatch.setattr(po, "_WATCHED", {})
    monkeypatch.setattr(cq, "_CACHE", {})
    monkeypatch.setattr(member, "_READ", {})
    monkeypatch.setattr(server, "_RESULTS", {})
    setup(tmp_path, monkeypatch)
    s = Site(tmp_path, monkeypatch)

    class Clock:
        time = staticmethod(lambda: s.now)
        __getattr__ = lambda self, k: getattr(real, k)
    monkeypatch.setattr(web, "time", Clock())
    monkeypatch.setattr(server, "time", Clock())
    return s


def periods(board):
    return sum(board.get(str(8100 + i), False) for i in range(4))


@pytest.mark.parametrize("switch", ["1", "0"])
@pytest.mark.parametrize("name", BLINKS)
def test_the_three_blinks_of_dec_30(site, monkeypatch, name, switch):
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    seen, feeds, other, arrival = BLINKS[name]
    site.worker(site.doc(seen))
    bare, left = [], sorted(feeds)
    site.feed(seen)
    for t in range(max(1, feeds[0] if seen < -100 else 1), arrival):
        while left and left[0] <= t:
            site.feed(left.pop(0))
        if t == other:
            site.underdog(t)
        if t % 5 and t not in (179, 180, 181, arrival - 1):
            continue
        got = site.board(t)
        assert len(got) == 5                                        # no price is ever lost over a proof
        assert t == 180 or got["8000"] == (t < 180)                 # a full-game alternate keeps its 180 s, switch on or off
        if periods(got) < 4:
            assert not periods(got)                                 # all together, as members saw it
            bare.append(t)
    assert (not bare) if switch == "1" else (bare[0] == 180 and bare[-1] == arrival - 1)


@pytest.mark.parametrize("t,left", [(179, 4), (180, 4), (299, 4), (299.999, 4), (300, 0), (301, 0)])
def test_the_end_is_the_pass_plus_300_cached_or_not(site, t, left):
    site.worker(site.doc())
    for seen in (s for s in (100, 220) if s < t):
        site.feed(seen)
        site.board(seen + 1)
    first = site.read(min(t, 299))                                  # an answer kept by the reader and by the web cannot stretch it
    assert periods(site.shown(first, t)) == left
    assert periods(site.board(t)) == left
    cq._CACHE.clear()
    assert periods(site.board(t)) == left
    ends = {x["rec"]["history_until"] for x in web._SNAP["nhl"]["index"].values() if "history_until" in x["rec"]}
    assert ends == ({C + 300} if left else set())


def test_the_web_drops_them_itself_at_the_end(site):
    site.worker(site.doc())
    site.feed(200)
    assert periods(site.board(290)) == 4
    snap = web._SNAP["nhl"]
    assert snap["history_until"] == C + 300 == league_ready._hard("nhl", snap)
    key = next(k for k, x in snap["index"].items() if x["offer"]["scope"] == "first_period")
    assert web.line_doc(server, "nhl", *key, snap=snap)[1]["history"]["series"]
    site.now = C + 301
    assert not web.line_doc(server, "nhl", *key, snap=snap)[1]["history"]["series"]
    after = web._retire_periods(server)
    assert set(after["index"]) == set(snap["index"])
    assert not any(x["rec"]["history"]["l10"] for k, x in after["index"].items() if x["offer"]["scope"] == "first_period")


@pytest.mark.parametrize("t", [200, 299, 301])
@pytest.mark.parametrize("change", [dict(line=1.5), dict(revision="b" * 64), dict(start=wire.iso(wire.ts(offer()["start"]) + 60)),
                                    dict(player_id="nhl:prizepicks:777"), dict(event_id="nhl:prizepicks:777"), "second", "gone"])
def test_a_changed_offer_falls_at_once_and_stays_down(site, t, change):
    site.worker(site.doc())
    site.feed(100)
    assert periods(site.board(101)) == 4
    kw = dict(second=2.5) if change == "second" else dict(drop=("8100",)) if change == "gone" else dict(change=change)
    site.feed(198, **kw)
    got = site.board(t)
    assert not got.get("8100") and (("8100" in got) != (change == "gone"))
    assert periods(got) == (3 if t < 300 else 0)                    # its neighbours are not touched
    site.feed(199)                                                  # A, B, A: the old price is back, the proof is not
    got = site.board(t)
    assert got["8100"] is False and periods(got) == (3 if t < 300 else 0)
    if t < 300:
        site.worker(site.doc(seen=199, checked=t - 1))              # only a new pass proves it again
        assert periods(site.board(t)) == 4


def test_a_feed_without_any_alternate_line_ends_them_too(site):
    site.worker(site.doc())
    site.feed(100, drop=[o["offer_id"] for o in site.offers])
    site.board(101)
    site.feed(190)
    assert periods(site.board(200)) == 0


@pytest.mark.parametrize("feeds,left", [((100, 200, 290), 4), ((290,), 4), ((299,), 0)])
def test_a_proof_follows_the_offer_from_feed_to_feed_and_never_over_a_gap(site, feeds, left):
    site.worker(site.doc(seen=-5))
    for seen in feeds:
        site.feed(seen)
        got = site.board(seen + .5)
    assert periods(got) == left


@pytest.mark.parametrize("t,left", [(299, 4), (301, 0)])
def test_late_feed_within_the_life_of_the_one_before(site, t, left):
    site.worker(site.doc(seen=-100))
    for seen in (30, 160, 298):                                     # 398 s after the pass's own feed, never 300 between two
        site.feed(seen)
        got = site.board(max(seen, .5) + .5)
        assert periods(got) == 4 and len(got) == 5
    assert periods(site.board(t)) == left


@pytest.mark.parametrize("age,t,left", [(21400, 199, 4), (21400, 200, 0), (21400, 299, 0), (21600, 1, 0), (21100, 299, 4), (21100, 301, 0)])
def test_six_hours_of_the_source_count_from_its_own_time(site, monkeypatch, age, t, left):
    from sports.new_sports import member_research
    events, players = member_research.discover.load()
    players[0]["observed_at"] = at(-age)
    site.worker(site.doc())
    if t > 100:
        site.feed(150)
    assert periods(site.board(t)) == left
    setup_age = at(-21602)
    players[0]["observed_at"] = setup_age                           # PG4, Dec 28: 21,602 s old evidence is not issued at all
    doc = attach(site.path, [dict(o, observed_at=at(-1)) for o in site.offers], now=NOW)
    assert not doc["counts"].get("nhl_pp_1p_sent_logs")


def test_a_lock_or_the_start_ends_it(site):
    doc = site.doc()
    block = doc["research_prices"][wire.PP]
    compact, prices, (stamp, checked, _, log) = block["other"][0]
    for lock, shown in ((C + 40, True), (C + 20, False)):
        proof = [checked, wire.iso(lock), log]
        row = wire.extra("nhl", block["seen"], [compact, prices, [wire.digest(["nhl", block["seen"], compact, *proof]), *proof]], C + 30, 300)
        assert bool(row) == shown
        if row:
            assert row[0]["period_until"] == lock


@pytest.mark.parametrize("sports,site_on,until", [("1", "1", 300), ("1", "0", 180), ("0", "1", 180), ("0", "0", 180)])
def test_both_sides_read_the_same_end_and_no_mix_costs_a_price(site, monkeypatch, sports, site_on, until):
    for t in (170, 200, 299):
        monkeypatch.setenv(wire.PROOF_SWITCH, sports)
        cq._CACHE.clear()
        site.worker(site.doc())
        site.feed(150)
        doc = site.read(t)
        monkeypatch.setenv(wire.PROOF_SWITCH, site_on)
        got = site.shown(doc, t)
        assert len(got) == 5 and periods(got) == (4 if t < until else 0)
        assert {x["rec"]["history_until"] for x in web._SNAP["nhl"]["index"].values() if x["rec"].get("history_until")} <= {C + until}


def test_a_web_of_before_reads_the_price_and_no_old_proof(site):
    """Its own rule: groups() and extra() without a life. An older proof inside the offer would take the whole offer away."""
    site.worker(site.doc())
    site.feed(210)
    block = site.read(220)["research_prices"][wire.PP]
    assert len(block["nhl_1p_held"]) == 4 and block["nhl_1p_life"] == 300
    old = [wire.extra("nhl", block["seen"], x, C + 220) for x in wire.groups("nhl", block["other"])]
    assert len(old) == 5 and all(old) and not any("research_log" in r for r, _ in old)
    inside = [wire.extra("nhl", block["seen"], x, C + 220) for x in wire.with_held("nhl", block)]
    assert sum(x is None for x in inside) == 4


def test_a_broken_proof_takes_only_its_own_offer_down(site):
    """As a broken receipt inside the offer always did. The price is not asked for again without it: it could have carried a lock."""
    site.worker(site.doc())
    site.feed(210)
    doc = deepcopy(site.read(220))
    held = doc["research_prices"][wire.PP]["nhl_1p_held"]
    held["8100"][0] = "broken"
    held["8101"][3]["games"][0][3] += 1
    got = site.shown(doc, 220)
    assert set(got) == {"8000", "8102", "8103"} and periods(got) == 2


def test_the_switch_does_not_lengthen_what_a_pass_already_issued(site, monkeypatch):
    monkeypatch.setenv(wire.PROOF_SWITCH, "0")
    doc = site.doc()
    monkeypatch.setenv(wire.PROOF_SWITCH, "1")
    site.worker(doc)
    site.feed(150)
    assert periods(site.board(179)) == 4 and periods(site.board(181)) == 0


def test_off_is_the_board_of_before_to_the_byte(site, monkeypatch):
    monkeypatch.setenv(wire.PROOF_SWITCH, "0")
    site.worker(site.doc())
    site.feed(150)
    for t in (170, 200):
        block = site.read(t)["research_prices"][wire.PP]
        assert not {"nhl_1p_life", "nhl_1p_held"} & set(block)
    assert not po._WATCHED


@pytest.mark.parametrize("switch,left", [("1", 4), ("0", 0)])
def test_the_web_no_longer_strips_an_old_copy_while_the_newer_one_waits(site, monkeypatch, switch, left):
    """20:53:50Z: the next document stood at the sports service, the web still held its copy of up to 80 s and took every log out of it."""
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    monkeypatch.setattr(web, "enabled", lambda: ("nhl",))
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    site.worker(site.doc())
    site.feed(100)
    doc, gate = site.read(120), threading.Event()
    gate.set()

    def call(*a, **k):
        assert gate.wait(10)
        return json.loads(json.dumps(doc)), None
    monkeypatch.setattr(web.remote, "call", call)
    site.now = C + 120
    count = lambda s: sum(bool(x["rec"]["history"]["l10"]) for x in s["index"].values() if x["offer"]["scope"] == "first_period")
    assert count(web.snapshot(server, "nhl")) == 4
    gate.clear()
    site.now = C + 185
    try:
        assert count(web.snapshot(server, "nhl")) == left
    finally:
        gate.set()
        for event in list(server._INFLIGHT.values()):
            event.wait(10)


@pytest.mark.parametrize("switch", ["1", "0"])
def test_a_price_feed_alone_sends_no_reader_of_the_ready_board_away(site, monkeypatch, switch):
    """The end belongs to the proof. Were it to move with the quote, every feed would count as new research: a repair, up to 9 s, a 503."""
    from types import SimpleNamespace
    import board_handoff
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    monkeypatch.setattr(web, "_SNAP", {})
    for name, value in (("_READY", {}), ("_first_page", lambda *_: None), ("_trim", lambda: None),
                        ("_sources", lambda *_: ((), set(), ())), ("time", web.time)):
        monkeypatch.setattr(league_ready, name, value)
    monkeypatch.setattr(board_handoff, "drop", lambda *_: None)
    import supplemental_quotes
    monkeypatch.setattr(supplemental_quotes, "CACHE", {})          # price rows another test left here give the board UNKNOWN_S only
    srv = SimpleNamespace(compress_br=lambda *_: ("tag", b"br"), GZIP_MIN=1)

    def publish(t):
        site.now, doc = C + t, site.read(t)
        monkeypatch.setattr(web.remote, "call", lambda *a, **k: (json.loads(json.dumps(doc)), None))
        assert web._build(server, "nhl")[0] == 200
        return web._SNAP["nhl"]

    site.worker(site.doc(seen=-60))
    snap = publish(20)
    ready = league_ready._keep(srv, "nhl", snap["body"], snap, ((), set(), ()))
    assert ready["hard"] == C + 180                                 # this document's own 180 s; the proofs may outlive it
    for seen in (60, 120):
        site.feed(seen)
        publish(seen + 2)
        assert league_ready._why_not("nhl", ready, C + seen + 2) in (None, "board too old")
    assert league_ready._why_not("nhl", dict(ready, snap_at=C + 122, hard=C + 300), C + 122) is None
    site.feed(125, change=dict(line=1.5))                           # a changed line is news, as before
    publish(126)
    assert league_ready._why_not("nhl", ready, C + 126) == "switch or hold changed"


@pytest.mark.parametrize("t", [329, 330, 331])
def test_no_view_shows_the_games_past_the_offers_own_end(site, t):
    """The quote (feed at 30 s: open to 330) ends inside the proof's life. The board, its record, a kept card and the price state all stop."""
    site.worker(site.doc(seen=20, checked=60))                      # proof to 360
    site.feed(30)
    assert periods(site.board(100)) == 4
    snap = web._SNAP["nhl"]
    keys = [k for k, x in snap["index"].items() if x["offer"]["scope"] == "first_period"]
    assert all(x["rec"]["history_until"] <= C + 330 for k, x in snap["index"].items() if k in keys)
    state = {k: web.price_state(snap, *k) for k in keys}
    site.now = C + t
    after = web._retire_periods(server)
    for s in (snap, after):                                         # the same snapshot kept by a card, and the board's own
        for k in keys:
            status, card = web.line_doc(server, "nhl", *k, snap=s)
            open_ = t < 330
            assert (status == 200 and bool(card["history"]["series"])) == open_
            if open_:
                assert web.price_state(s, *k) == state[k]
            else:
                assert status == 404 and web.price_state(s, *k) != state[k]
    assert snap["price_due"] <= C + 330 and league_ready._hard("nhl", snap) <= C + 330


def lock_at(block, scope, when):
    """The pass had verified that this offer's game closes at `when`: its receipt says so, sealed."""
    pos, oid = wire.OFFER.index("scope"), wire.OFFER.index("offer_id")
    entry = next(x for x in block["other"] if x[0][pos] == scope)
    entry[2][2] = at(when)
    entry[2][0] = wire.digest(["nhl", block["seen"], entry[0], *entry[2][1:]])
    return entry[0][oid]


@pytest.mark.parametrize("switch", ["1", "0"])
@pytest.mark.parametrize("scope", ["first_period", "full_game"])
@pytest.mark.parametrize("lock,t", [(100, 99.999), (100, 100), (100, 100.001), (100, 170)])
def test_a_lock_takes_the_price_away_on_the_web(site, monkeypatch, switch, scope, lock, t):
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    doc = site.doc()
    oid = lock_at(doc["research_prices"][wire.PP], scope, lock)
    got = site.shown(doc, t)
    assert (oid in got) == (t < lock) and len(got) == 4 + (t < lock)
    if t < lock:                                                    # a board and a card kept from before it end there too
        snap = web._SNAP["nhl"]
        key = next(k for k, x in snap["index"].items() if x["offer"]["offer_id"] == oid)
        assert web.line_doc(server, "nhl", *key, snap=snap)[0] == 200
        assert snap["price_due"] <= C + lock and league_ready._hard("nhl", snap) <= C + lock
        site.now = C + lock
        assert web.line_doc(server, "nhl", *key, snap=snap)[0] == 404


@pytest.mark.parametrize("switch", ["1", "0"])
@pytest.mark.parametrize("scope", ["first_period", "full_game"])
@pytest.mark.parametrize("lock,t", [(150, 149.999), (150, 150), (150, 150.001), (240, 239.999), (240, 240), (240, 240.001), (240, 290)])
def test_a_lock_of_the_pass_holds_through_every_later_feed(site, monkeypatch, switch, scope, lock, t):
    """Before and after the document's own 180 s. The lock belongs to the game, so every offer of it goes."""
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    doc = site.doc()
    oid = lock_at(doc["research_prices"][wire.PP], scope, lock)
    site.worker(doc)
    for seen in (60, 140, 220):
        if seen < t:
            site.feed(seen)
            assert oid in site.board(seen + 1)
    read = site.read(t)
    got = site.shown(read, t) or {}
    assert bool(got) == (oid in got) == (t < lock)
    if t < lock:                                                    # the web still holds this answer when the lock comes
        assert not site.shown(read, lock)


@pytest.mark.parametrize("t", [239.999, 240, 240.001])
def test_a_lock_inside_a_proof_beside_the_offer_wins_too(site, t):
    """The reader never writes one there. Should one arrive, the price goes with it."""
    site.worker(site.doc())
    site.feed(210)
    block = (doc := deepcopy(site.read(220)))["research_prices"][wire.PP]
    entry = next(x for x in block["other"] if x[0][wire.OFFER.index("offer_id")] == "8100")
    assert entry[2] is None and all(p[2] is None for p in block["nhl_1p_held"].values())
    proof = block["nhl_1p_held"]["8100"]
    proof[2] = at(240)
    proof[0] = wire.digest(["nhl", block["seen"], entry[0], *proof[1:]])
    got = site.shown(doc, t)
    assert ("8100" in got) == (t < 240) and len(got) == 4 + (t < 240)


@pytest.mark.parametrize("switch", ["1", "0"])
@pytest.mark.parametrize("left", [.001, 0, -.001])
def test_the_start_wins_over_a_held_proof(site, monkeypatch, switch, left):
    monkeypatch.setenv(wire.PROOF_SWITCH, switch)
    from sports.new_sports import member_research
    start = wire.ts(offer()["start"]) - C
    for reading in member_research.discover.load():
        reading[0]["observed_at"] = at(start - 300)
    site.worker(site.doc(seen=start - 251, checked=start - 250))
    site.feed(start - 50)
    got = site.board(start - left) or {}
    assert len(got) == (5 if left > 0 else 0) and periods(got) == (4 if left > 0 and switch == "1" else 0)
