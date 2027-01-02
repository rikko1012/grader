"""facts-0102: what the price comparison reads from a whole NBA / NFL board is worked out once per published index, gives the very same
answers, and leaves memory with that index. Made-up players only."""
from copy import deepcopy
import gc
import json
import weakref

import pytest

import prop_lines_all
import quote_identity as qi
import sleeper_links
import supplemental_quotes as sq
from tests.test_comparison_prices_1221 import K, T, isolated, quote, seed  # noqa: F401


def rows(sport):
    """One player at three numbers, a second player whose line locks ten minutes earlier, and a row nothing can be matched to."""
    _, _, r = seed(sport)
    out = []
    for i in range(3):
        x = deepcopy(r)
        x["offer"]["offer_id"], x["offer"]["line"] = f"a{i}", 5.5 + i
        x["key"] = x["key"].rsplit("|", 1)[0] + f"|{5.5 + i}"
        out.append(x)
    early, pid = deepcopy(r), sport + ":player:espn:42"
    early["player"].update(name="Early Example", id=pid, key=pid.replace(":", ""))
    early["event"]["lock_utc"] = sq._iso(K - 600)
    early["offer"]["offer_id"] = "b0"
    odd = deepcopy(r)
    odd["event"]["lock_utc"] = "soon"
    odd["offer"]["offer_id"] = "c0"
    return out + [early, odd]


def board(recs, at=T, gen=1):
    body = json.dumps({"records": recs}, separators=(",", ":")).encode()
    index = qi.published({(r["offer"]["platform"], r["offer"]["offer_id"]): {"rec": json.dumps(r).encode()} for r in recs})
    return {"body": body, "at": at, "as_of": sq._iso(at), "gen": gen, "index": index}


@pytest.fixture
def feed(monkeypatch):
    st = {"n": 0, "quotes": [], "reads": 0, "sleeper": ()}
    monkeypatch.setattr(sq, "_other", lambda sport, now: iter(st["quotes"]))
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: (sq._switches(), (("dabble", st["n"]),), None, None, st["sleeper"]))
    monkeypatch.setattr(sleeper_links, "_SEEN", {})
    monkeypatch.setattr(sq, "FACTS", type(sq.FACTS)())
    real = qi.record_iter

    def counted(*a):
        st["reads"] += 1
        return real(*a)
    monkeypatch.setattr(qi, "record_iter", counted)
    monkeypatch.setattr(sq, "record_iter", counted)

    def put(sport, now, **kw):
        st["n"] += 1
        r = seed(sport)[2]
        base = dict(quote(sport), seen=now - 5, expires=now + 300, teams=r["event"]["teams"], stat=r["market"]["stat"])
        st["quotes"] = [dict(base, source_id="1", **kw), dict(base, source_id="2", player="Early Example", line=7.5),
                        dict(base, source_id="3", book="dabble", kind="raw", line=5.5), dict(base, source_id="4", player="Nobody Example")]
    st["put"] = put
    return st


def sequence(sport, feed, monkeypatch):
    """Every kind of step a live board goes through -> what each of them answered and kept."""
    sq.CACHE.clear()
    sleeper_links._SEEN.clear()
    out, recs, start = [], rows(sport), K - 900

    def step(snap, now, **kw):
        feed["put"](sport, now, **kw)
        body = sq.attach(sport, snap, snap["body"], lambda: now)
        out.append((body, sq.CACHE[sport][3:], deepcopy(sleeper_links._SEEN)))
    a = board(recs, start)
    for i in range(4):
        step(a, start + 50 * i, line=6.5 + i)
    b = dict(a, body=a["body"][:-1] + b',"exchange_rows":[]}', gen=2)              # only Kalshi's prices changed: the same index
    step(b, start + 220)
    monkeypatch.setenv("SCOUT_ALL_PROPS", "0")
    step(b, start + 230)
    monkeypatch.delenv("SCOUT_ALL_PROPS")
    feed["sleeper"] = ("sleeper", sport, 1)
    step(b, start + 240)
    feed["sleeper"] = ()
    for at in (K - 601, K - 600.001, K - 600, K - 599, K - 1, K, K + 1, K - 700):    # one step around both locks, and a clock that went back
        step(b, at)
    step(board(recs[1:], start, 3), start + 250)
    step(board([dict(r, offer=dict(r["offer"], line=r["offer"]["line"] + 1)) for r in recs], start, 4), start + 260)
    return out


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_the_same_answers_at_every_step_with_fewer_readings(feed, monkeypatch, sport):
    new = sequence(sport, feed, monkeypatch)
    reads, feed["reads"] = feed["reads"], 0
    assert sq.FACTS[sport, "read again"] >= 8
    monkeypatch.setenv("SCOUT_QUOTE_FACTS_0102", "0")
    old = sequence(sport, feed, monkeypatch)
    assert new == old and reads < feed["reads"]
    names = [{r["player"]["name"] for r in json.loads(body).get("comparison_rows", [])} for body, *_ in new]
    assert {"Synthetic Fixture", "Early Example"} == names[0]
    assert names[9] == {"Synthetic Fixture"}                                       # the early player's line has locked: not one second later


def test_the_facts_end_with_the_index_and_hold_no_board(feed):
    snap = board(rows("nba"))
    feed["put"]("nba", T)
    sq.attach("nba", snap, snap["body"], lambda: T)
    games, people, _ = snap["index"].facts[3]
    assert people is not None and dict(snap["index"]) == snap["index"]
    assert all(set(r) <= set(qi._READ) for r in games.rows.values()), "no history, offer or grade is kept"
    gone = weakref.ref(games)
    del games, people, _
    gc.collect()
    gc.disable()
    try:
        snap["index"] = {}                                                         # the next board: nothing else names the old one
        assert gone() is None
    finally:
        gc.enable()


def test_meetings_are_noted_only_when_sleeper_is_read(feed, monkeypatch):
    import sleeper_extra
    snap, leagues = board(rows("nba")), ()
    monkeypatch.setattr(sleeper_extra, "leagues", lambda: leagues)
    for i, leagues in enumerate(((), (), ("nba",))):
        feed["put"]("nba", T + 50 * i)
        sq.attach("nba", snap, snap["body"], lambda: T + 50 * i)
        assert bool(snap["index"].facts[3][2]) is bool(leagues)
    assert feed["reads"] == 2


def test_a_plain_index_is_read_as_before(feed):
    snap = board(rows("nba"))
    snap["index"] = dict(snap["index"])
    for i in range(2):
        feed["put"]("nba", T + 50 * i)
        sq.attach("nba", snap, snap["body"], lambda: T + 50 * i)
    assert feed["reads"] == 2 and not sq.FACTS


def test_kept_parts_are_exact_and_shared():
    snap = board(rows("nba"))
    full, slim = list(qi.record_iter("nba", snap, b"")), list(qi.slim_records("nba", snap, b""))
    assert [({k: r[k] for k in qi._READ if k in r}, raw) for r, raw in full] == slim
    assert slim[0][0]["player"] is slim[1][0]["player"] and slim[0][0]["player"] is not slim[3][0]["player"]
    assert prop_lines_all.SPORTS and qi.published({1: 2}) == {1: 2}


def test_the_published_board_carries_it(monkeypatch):
    import workspace_sports as ws
    rec = {"scout": {}, "event": {}, "offer": {}}
    ident = ("prizepicks", "x1")
    old = dict(ws._empty(), body=b"{}", index=qi.published({ident: {"rec": json.dumps(rec).encode()}}))
    assert type(old["index"]) is qi.Index and type(dict(old, gen=2)["index"]) is qi.Index
    monkeypatch.setenv("SCOUT_QUOTE_FACTS_0102", "0")
    assert type(qi.published({})) is dict
