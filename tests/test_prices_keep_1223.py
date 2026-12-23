"""feeds-1223: the exchange and extra-book prices left the NBA board although they had been read seconds before (live, December 23 16:31Z
and 16:47Z). A source that publishes again, one slow read or a new board no longer takes them down; a withdrawal still does at once.
Synthetic data, no network."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import novig_quotes as n
import supplemental_quotes as sq
from tests.test_comparison_prices_1221 import T, board, seed

SW = ("fanduel",), ("1",)


def flags(dabble=1.0, secondary=1, sleeper=(), switches=SW):
    return switches, (("dabble", dabble, ()),) if dabble else (), (("s", secondary),) if secondary else None, "1", sleeper


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for k in ("SCOUT_BOOK_NOVIG", "SCOUT_RESEARCH_1220", "SCOUT_PRICE_COMPARISON"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SCOUT_PRICE_ROWS_KEEP", raising=False)
    monkeypatch.setattr(n, "STARTED", True)
    monkeypatch.setattr(n, "SLOTS", {s: {} for s in n.LEAGUES})
    monkeypatch.setattr(n, "GATE", {"after": 0, "running": False})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_BUILDING", {})
    monkeypatch.setattr(sq, "_other", lambda *a: [])


def _live(monkeypatch, at=T - 1):
    """One NBA line with a Novig price; every build ends on a newer publication than it began with."""
    e, m, r = seed("nba")
    n.SLOTS["nba"]["data"] = n.parse("nba", [e], [m], at, T)
    raw, snap = board(r)
    return raw, snap, e, m


def _moving(monkeypatch, **last):
    seen = []

    def inputs(sport, now):
        seen.append(now)
        return flags(dabble=float(len(seen)), **last)
    monkeypatch.setattr(sq, "_inputs", inputs)
    return seen


def test_a_source_that_publishes_during_the_build_does_not_empty_the_board(monkeypatch):
    raw, snap, *_ = _live(monkeypatch)
    _moving(monkeypatch)
    got = sq.attach("nba", snap, raw, lambda: T)
    assert len(json.loads(got)["novig_rows"]) == 1
    assert sq.CACHE["nba"][4] == T + sq.CHANGED_S                    # the newer prices come with the next build, not in 45 s
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
    sq.CACHE.clear()
    assert sq.attach("nba", snap, raw, lambda: T) is raw             # as it was


@pytest.mark.parametrize("later,stay", [(flags(switches=(("fanduel",), ("0",))), None), (flags(secondary=None), ["novig"]),
                                        (flags(), ["kalshi", "novig"])])
def test_a_switch_takes_every_row_off_and_a_withdrawn_source_only_its_own(monkeypatch, later, stay):
    raw, snap, quotes = _two(T + 100, T + 500)
    e, m, _ = seed("nba")
    n.SLOTS["nba"]["data"] = n.parse("nba", [e], [m], T - 1, T)
    monkeypatch.setattr(sq, "_other", lambda *a: quotes)
    seen = []
    monkeypatch.setattr(sq, "_inputs", lambda s, now: seen.append(1) or (flags() if len(seen) == 1 else later))
    got = sq.attach("nba", snap, raw, lambda: T)
    assert got is raw if stay is None else _books(got) == stay


def test_a_refused_novig_read_during_the_build_takes_its_rows_off(monkeypatch):
    raw, snap, *_ = _live(monkeypatch)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    real = sq.build

    def build(*a):
        out = real(*a)
        n._swap(("nba",), {}, n.Failure("http_403"), T)
        return out
    monkeypatch.setattr(sq, "build", build)
    assert sq.attach("nba", snap, raw, lambda: T) is raw


def _books(body):
    doc = json.loads(body)
    return sorted({r["offer"]["platform"] for f in ("novig_rows", "comparison_rows") for r in doc.get(f) or ()})


def _both(monkeypatch, ends=T + 100):
    """One line with a Novig price and two Kalshi prices, all of them on the board."""
    raw, snap, quotes = _two(ends, T + 500)
    e, m, _ = seed("nba")
    n.SLOTS["nba"]["data"] = n.parse("nba", [e], [m], T - 1, T)
    monkeypatch.setattr(sq, "_other", lambda *a: quotes)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    first = sq.attach("nba", snap, raw, lambda: T)
    assert _books(first) == ["kalshi", "novig"]
    return raw, snap, first


def test_one_late_novig_read_takes_only_the_novig_rows_off(monkeypatch):
    """Live, December 23: with Novig's rows every Kalshi, Polymarket and extra-book row left the board as well."""
    raw, snap, _ = _both(monkeypatch)
    n.SLOTS["nba"] = {}
    new = json.dumps(dict(json.loads(raw), made=2), separators=(",", ":")).encode()
    for body, at, lines in ((new, T + 20, [5.5, 6.5]), (new, T + 95, [6.5]), (raw, T + 299, [6.5])):     # each row at its own end
        cur = sq._carry("nba", dict(snap, body=body), body, None, flags(), at, sq.CACHE["nba"])
        assert cur[0] is body and _books(cur[5]) == ["kalshi"] and cur[7] is None
        assert sorted(r["offer"]["line"] for r in json.loads(cur[5])["comparison_rows"]) == lines or at == T + 95
        assert sq._last(cur, body, None, flags(), at + 1) is cur[5]            # everybody else takes this very copy


def test_a_board_that_arrives_while_the_old_one_gets_its_prices_is_not_shown_without_any(monkeypatch):
    """Live, December 23 18:34Z and 18:38Z: a card had the prices matched to the board of before while the next board came. That board's
    answer waited two seconds, went out without one of 4,096 rows and was kept for everybody."""
    raw, snap, first = _both(monkeypatch)
    monkeypatch.setattr(sq, "WAIT_S", .05)
    monkeypatch.setattr(sq, "BACK_S", .05)
    sq.BARE.clear()
    gate, inside, real = threading.Event(), threading.Event(), sq.build

    def build(*a):
        inside.set()
        assert gate.wait(10)
        return real(*a)
    monkeypatch.setattr(sq, "build", build)
    card = threading.Thread(target=sq.attach, args=("nba", snap, raw, lambda: T + 50))     # the card: the board of before
    card.start()
    assert inside.wait(5)
    new = json.dumps(dict(json.loads(raw), made=2), separators=(",", ":")).encode()
    with ThreadPoolExecutor(max_workers=32) as pool:
        got = list(pool.map(lambda i: sq.attach("nba", dict(snap, body=new), new, lambda: T + 51, ahead=12.0 if i % 2 else 0.0), range(200)))
    gate.set()
    card.join(10)
    assert all(g is got[0] for g in got) and json.loads(got[0])["made"] == 2 and _books(got[0]) == ["kalshi", "novig"]
    assert not sq.BARE


def test_a_first_price_that_ends_during_a_long_build_leaves_alone(monkeypatch):
    raw, snap, _ = _both(monkeypatch, ends=T + 40)
    monkeypatch.setattr(sq, "WAIT_S", .05)
    gate, inside, real = threading.Event(), threading.Event(), sq.build

    def build(*a):
        inside.set()
        assert gate.wait(10)
        return real(*a)
    monkeypatch.setattr(sq, "build", build)
    slow = threading.Thread(target=sq.attach, args=("nba", snap, raw, lambda: T + 39, 12.0))
    slow.start()
    assert inside.wait(5)
    got = sq.attach("nba", snap, raw, lambda: T + 45)                           # the 5.5 line's price ended at T + 40
    gate.set()
    slow.join(10)
    assert [r["offer"]["line"] for r in json.loads(got)["comparison_rows"]] == [6.5] and _books(got) == ["kalshi", "novig"]


def test_a_failed_build_keeps_the_last_prices_until_their_own_end(monkeypatch):
    raw, snap, first = _both(monkeypatch)
    sq.BARE.clear()

    def boom(*a):
        raise RuntimeError("x")
    monkeypatch.setattr(sq, "build", boom)
    assert sq.attach("nba", snap, raw, lambda: T + 50) is first and sq.CACHE["nba"][4] == T + 50 + sq.NEGATIVE_S and not sq.BARE
    n.SLOTS["nba"]["data"]["at"] = T + 400                                      # Novig read again; both Kalshi prices have ended
    assert sq.attach("nba", snap, raw, lambda: T + 600) is raw and sq.BARE == {"a build failed": 1}
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
    sq.CACHE.clear()
    assert sq.attach("nba", snap, raw, lambda: T + 10) is raw


def test_the_card_takes_the_rows_the_board_just_matched(monkeypatch):
    import card_books
    import workspace_api as api
    raw, snap, _ = _both(monkeypatch)
    snap = dict(snap, body=raw, exchange_on=True)
    calls = []
    monkeypatch.setattr(sq, "attach", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(api, "_member_body", lambda *a: raw)
    monkeypatch.setattr("workspace_listings.view", lambda *a: None)
    monkeypatch.setattr(card_books.time, "time", lambda: T + 30)
    assert card_books.attached(None, "nba", snap) is sq.CACHE["nba"][7] and not calls
    monkeypatch.setattr(card_books.time, "time", lambda: T + 60)                # a minute later: brought up to date first
    card_books.attached(None, "nba", snap)
    assert len(calls) == 1


def test_only_a_background_pass_waits_for_a_running_build(monkeypatch):
    import grade_every
    import workspace_api as api
    import workspace_listings
    import workspace_ready
    seen, snap = [], {"body": b"{}", "exchange_on": True}

    class Adapter:
        @staticmethod
        def snapshot(srv, sport):
            return snap
    monkeypatch.setattr(api, "_adapter", lambda sport: Adapter)
    monkeypatch.setattr(workspace_listings, "view", lambda *a: None)
    monkeypatch.setattr(api, "_held_body", lambda sport, body, s: body)
    monkeypatch.setattr(grade_every, "board_body", lambda sport, body, *a, **k: body)
    monkeypatch.setattr(grade_every, "tail_body", lambda sport, base, attached, wait=False: attached)
    monkeypatch.setattr(api, "_with_comparison", lambda sport, s, body, ahead=0.0: seen.append(ahead) or body)
    api._league_board(None, "nba")
    monkeypatch.setattr(workspace_ready._BEHIND, "on", True, raising=False)
    api._league_board(None, "nba")
    assert seen == [0.0, workspace_ready.LEAD_S]


def test_a_new_board_carries_the_last_prices_while_one_build_runs(monkeypatch):
    raw, snap, *_ = _live(monkeypatch)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    first = sq.attach("nba", snap, raw, lambda: T)
    new = json.dumps(dict(json.loads(raw), made=2), separators=(",", ":")).encode()
    gate, builds, real = threading.Event(), [], sq.build

    def build(*a):
        builds.append(1)
        assert gate.wait(10)
        return real(*a)
    monkeypatch.setattr(sq, "build", build)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags(dabble=2.0))        # and Dabble has published since
    leader = threading.Thread(target=sq.attach, args=("nba", dict(snap, body=new), new, lambda: T + 5))
    leader.start()
    end = time.time() + 5
    while not builds and time.time() < end:
        time.sleep(.005)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=64) as pool:                            # 700 members at once: nobody waits, nobody copies
        got = list(pool.map(lambda _: sq.attach("nba", dict(snap, body=new), new, lambda: T + 5), range(700)))
    took = time.time() - t0
    gate.set()
    leader.join(10)
    assert builds == [1] and all(g is got[0] for g in got) and took < sq.WAIT_S
    doc = json.loads(got[0])
    assert doc["made"] == 2 and doc["novig_rows"] == json.loads(first)["novig_rows"]
    assert json.loads(sq.attach("nba", dict(snap, body=new), new, lambda: T + 6))["made"] == 2


def test_carried_prices_end_at_their_own_time_and_with_the_switch(monkeypatch):
    raw, snap, *_ = _live(monkeypatch)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    sq.attach("nba", snap, raw, lambda: T)
    cur, new = sq.CACHE["nba"], raw[:-1] + b',"made":2}'
    args = "nba", dict(snap, body=new), new, None, flags()
    data = cur[1]
    assert sq._carry(*args[:3], data, flags(), T - 2 + n.TTL, cur)[0] is new
    assert sq._carry(*args[:3], data, flags(), T - 1 + n.TTL, cur) is cur                    # Novig: TTL s after its read
    assert sq._carry(*args[:3], None, flags(), T + 5, cur) is cur                            # withdrawn, and it had the only rows
    assert sq._carry(*args[:3], data, flags(switches=(("fanduel",), ("0",))), T + 5, cur) is cur


def test_one_price_about_to_end_does_not_end_the_others(monkeypatch):
    raw, snap, *_ = _live(monkeypatch)
    from tests.test_comparison_prices_1221 import quote
    base = {"sport": "nba", "teams": ["BOS", "NYK"], "start": json.loads(raw)["records"][0]["event"]["start_utc"]}
    start = n.nv.timestamp(base["start"]).timestamp()
    teams = json.loads(raw)["records"][0]["event"]["teams"]
    ends = quote("nba", source_id="k:1", book="kalshi", kind="ask", teams=teams, start=start, line=5.5, over=.5, under=.52, expires=T + 5)
    stays = dict(ends, source_id="k:2", line=6.5, expires=T + 100)
    monkeypatch.setattr(sq, "_other", lambda *a: [ends, stays])
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    sq.attach("nba", snap, raw, lambda: T)
    assert sq.CACHE["nba"][6] >= T + 100 or sq.CACHE["nba"][6] == pytest.approx(T + 100)


def _two(ends, stays):
    """A board with one NBA line and two Kalshi prices of it that end at these times."""
    e, m, r = seed("nba")
    raw, snap = board(r)
    ev = json.loads(raw)["records"][0]["event"]
    from tests.test_comparison_prices_1221 import quote
    first = quote("nba", source_id="k:1", book="kalshi", kind="ask", teams=ev["teams"], start=n.nv.timestamp(ev["start_utc"]).timestamp(), line=5.5,
                  over=.5, under=.52, expires=ends)
    return raw, snap, [first, dict(first, source_id="k:2", line=6.5, expires=stays)]


def test_a_build_that_outlives_its_first_price_keeps_all_the_others(monkeypatch):
    """Live, December 23 17:53Z: a build took 33 s on the busy server and the NFL board came without one of its 4,096 price rows."""
    raw, snap, quotes = _two(T + 20, T + 500)
    monkeypatch.setattr(sq, "_other", lambda *a: quotes)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    clock = iter([T] + [T + 33] * 9)
    got = json.loads(sq.attach("nba", snap, raw, lambda: next(clock)))
    assert [r["offer"]["line"] for r in got["comparison_rows"]] == [6.5] and sq.CACHE["nba"][6] == T + 500
    assert T + 33 < sq.CACHE["nba"][4] <= T + 45
    sq.CACHE.clear()
    clock = iter([T] + [T + 1000] * 9)                                          # every price ended meanwhile: none is shown
    assert sq.attach("nba", snap, raw, lambda: next(clock)) is raw
    sq.CACHE.clear()
    monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
    clock = iter([T] + [T + 33] * 9)
    assert sq.attach("nba", snap, raw, lambda: next(clock)) is raw              # as it was


def test_the_background_pass_makes_rows_again_before_they_end(monkeypatch):
    raw, snap, quotes = _two(T + 40, T + 500)
    monkeypatch.setattr(sq, "_other", lambda *a: quotes)
    monkeypatch.setattr(sq, "_inputs", lambda s, now: flags())
    first = sq.attach("nba", snap, raw, lambda: T)
    assert sq.CACHE["nba"][6] == T + 40 and sq.attach("nba", snap, raw, lambda: T + 30) is first      # a reader: still fresh
    assert sq.attach("nba", snap, raw, lambda: T + 20, ahead=12.0) is first                         # a pass long before the end: too
    later = sq.attach("nba", snap, raw, lambda: T + 30, ahead=12.0)
    assert [r["offer"]["line"] for r in json.loads(later)["comparison_rows"]] == [6.5] and sq.CACHE["nba"][6] == T + 500


def test_one_slow_novig_read_keeps_the_last_prices_until_their_own_end():
    e, m, _ = seed()
    held = n.SLOTS["nba"]["data"] = n.parse("nba", [e], [m], T - 1, T)

    def slow(resource, params, deadline):
        if resource == "events":
            return {"items": [e]}, T
        raise n.Failure("budget")
    n.tick(slow, lambda: T)
    slot = n.SLOTS["nba"]
    assert n.snapshot("nba", T) is held and held["at"] == T - 1                 # its own read time, never a new one
    assert n.snapshot("nba", T - 1 + n.TTL) is None
    assert slot["next"] == T + 30 and n.health()["nba"]["error"] == "budget"     # once more soon: the next turn may come too late
    for i in range(5):                                                          # our own clock: the ordinary turn, not 48 minutes
        n._swap(("nba",), {}, n.Failure("budget"), T)
    assert n.SLOTS["nba"]["next"] == T + n.POLL
    n._swap(("nba",), {}, n.Failure("read_failed"), T)
    assert n.SLOTS["nba"]["next"] > T + n.POLL                                  # any other failure waits longer, as before


@pytest.mark.parametrize("code", ["http_401", "http_403"])
def test_a_refusal_clears_every_novig_price(code):
    e, m, _ = seed()
    for s in ("nba", "nfl"):
        n.SLOTS[s]["data"] = n.parse("nba", [e], [m], T - 1, T)
    n._swap(("nba",), {}, n.Failure(code), T)
    assert not n.snapshot("nba", T) and not n.snapshot("nfl", T)


def test_the_novig_thread_gives_every_group_the_whole_window(monkeypatch):
    e, m, _ = seed()
    nfl = dict(e, eventId="event2", league="NFL", sport="FOOTBALL")
    clock = [0.0]
    monkeypatch.setattr(n.time, "monotonic", lambda: clock[0])

    def fetch(resource, params, deadline):
        if resource == "events":
            return {"items": [e, nfl]}, T
        if params["league"] == "NBA":
            clock[0] += n.WINDOW + 1
            if clock[0] >= deadline:
                raise n.Failure("budget")
        return {"items": []}, T
    n.tick(fetch, lambda: T)
    assert "next" not in n.SLOTS["nfl"]                                         # the shared reader still stops with the window
    n.SLOTS["nba"].clear(), n.GATE.update(after=0)
    t = threading.Thread(target=n.tick, args=(fetch, lambda: T), name="novig-quotes")
    t.start(), t.join(10)
    assert n.SLOTS["nfl"].get("data")
