"""Team odds without a full-board slot: the small join needs none, and no slot is held while prices are read or a board is built elsewhere."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import background_turn as bt
import board_handoff
import feedgate
import membudget
import server
import team_odds as team
import workspace_api as api
import workspace_game_books as books
from tests.test_web_headroom_1226 import limits  # noqa: F401

try:
    import team_turn
except ImportError:                          # the code before this change: every test below fails on what it does
    team_turn = None

REAL_GATE = feedgate.wrap_get
ROUTE = "ws_team_odds"


class Feed:
    """Polymarket's list: one open match per sport, `wait` seconds per request."""
    def __init__(self, start):
        self.start, self.wait, self.sent, self.status, self.error, self.now, self.most = start, .15, [], 200, None, 0, 0
        self.lock = threading.Lock()

    def get(self, url, timeout=None, headers=None, params=None):
        with self.lock:
            self.sent.append(params["tag_id"])
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            time.sleep(self.wait)
            if self.error:
                raise self.error
        finally:
            with self.lock:
                self.now -= 1
        slug = next(s for t, s in team.POLY.values() if t == params["tag_id"])
        return Answer(self.status, [{"id": "7", "question": "Alpha vs Beta", "outcomes": '["Alpha", "Beta"]', "gameStartTime": self.start,
                                     "bestBid": .5, "bestAsk": .52, "active": True, "acceptingOrders": True, "closed": False, "archived": False,
                                     "sportsMarketType": "moneyline", "events": [{"seriesSlug": slug}]}])


class Answer:
    def __init__(self, status, rows):
        self.status_code, self.rows, self.headers = status, rows, {"Retry-After": "40"}

    def raise_for_status(self):
        if self.status_code != 200:
            raise RuntimeError(self.status_code)

    def json(self):
        return self.rows


@pytest.fixture
def site(limits, monkeypatch, tmp_path):  # noqa: F811
    start = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0).isoformat()
    feed = Feed(start)
    monkeypatch.setattr(team, "_HTTP", feed)
    monkeypatch.setattr(team, "_POLY", {})
    monkeypatch.setattr(team, "_EVENTS", {})
    monkeypatch.setattr(feedgate, "wrap_get", lambda get, *a, **k: get)
    monkeypatch.setattr(server, "FAIL_KEEP", .3)
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    if team_turn:
        team_turn.reset()

    class Site:
        memory, builds = limits, []

        def snap(self, sport, n=3):
            now = time.time()
            rec = {"sport": sport, "event": {"id": sport + ":espn:1", "teams": ["Alpha", "Beta"], "start_utc": start, "lock_utc": start,
                                             "status": "scheduled"}}
            big = sport in ("nba", "nfl")
            row = {"e": rec["event"]["id"], "rec": json.dumps(rec).encode()} if big else {"rec": rec, "row": {"offer": {}}}
            return {"body": b'{"sport":"' + sport.encode() + b'"}', "index": {i: dict(row) for i in range(n)}, "at": now, "built_at": now, "gen": 1,
                    "ua": api.units_all.key()}

        def board(self, sport):
            """The sport's board is there, as its own builder leaves it."""
            s = self.snap(sport)
            api._adapter(sport)._SNAP[sport] = s
            server._RESULTS[board_handoff.primary_key(sport)] = (s["at"], 200, s["body"], s["at"] + 80)
            return s

        def read(self, sport, wait=None):
            def snapshot():
                st, _ = server.shared(board_handoff.primary_key(sport), lambda: self.build(sport), ttl=20)
                return api._adapter(sport)._SNAP.get(sport)
            t = time.monotonic()
            out = team.shared(server, sport, snapshot, team.index_record)
            return (*out, time.monotonic() - t)

        def build(self, sport, cost=0., fail=False):
            self.builds.append(sport)
            time.sleep(cost)
            if fail:
                raise RuntimeError("board")
            s = self.board(sport)
            return 200, s["body"]

        def full(self, seconds):
            """Three other builds hold the slots."""
            def one():
                with bt.allocation(210, kind="cards") as ok:
                    assert ok
                    time.sleep(seconds)
            threads = [threading.Thread(target=one) for _ in range(3)]
            [t.start() for t in threads]
            while bt.COUNTS["running"] < 3:
                time.sleep(.002)
            return threads
    for sport in ("nhl", "valorant", "cod", "cbb", "cfb", "mlb", "wnba", "nba"):
        monkeypatch.setitem(api._adapter(sport)._SNAP, sport, None)
    s = Site()
    s.feed, s.start, s.builds = feed, start, []
    yield s
    end = time.monotonic() + 8
    while time.monotonic() < end and (feed.now or bt.COUNTS["running"] or server._INFLIGHT):
        time.sleep(.01)
    time.sleep(.03)
    assert not server._INFLIGHT and not bt.COUNTS["running"] and not bt._WAITING
    assert not membudget._OPTIONAL_RESERVED
    if team_turn:
        assert team_turn._PERMITS._value == team_turn.READS


def prices(body):
    return json.loads(body)["events"]


def test_slots_full_the_reader_is_answered_as_soon_as_the_prices_are_read(site):
    snap = site.board("nhl")
    held = site.full(1.2)
    st, body, took = site.read("nhl")
    assert st == 200 and took < .5 and len(site.feed.sent) == 1
    want = team.payload(server, "nhl", snap, team.index_record)
    assert body == json.dumps(want, separators=(",", ":")).encode() and want["events"]["nhl:espn:1"]["prices"] == [.51, .49]
    assert bt.COUNTS["running"] == 3                                  # the others still have every slot
    [t.join() for t in held]


def test_a_read_slower_than_the_wait_is_refused_on_time_and_fills_the_memory_for_the_next(site):
    site.board("nhl")
    site.feed.wait = 1.
    held = site.full(2.)
    st, body, took = site.read("nhl")
    assert (st, body) == server._ADMISSION_BUSY and took < bt.COLD_WAIT_S + .25
    time.sleep(.35)                                                   # the pause after a refusal is over, the read is not
    site.board("nhl")
    st, body, took = site.read("nhl")
    assert st == 200 and prices(body) and len(site.feed.sent) == 1
    [t.join() for t in held]


def test_no_slot_is_held_while_the_prices_are_read(site):
    site.board("nhl")
    site.feed.wait = .5
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(site.read, "nhl")
        time.sleep(.2)
        assert site.feed.now == 1 and bt.COUNTS["running"] == 0
        assert answer.result()[0] == 200


def test_no_slot_is_held_while_somebody_else_builds_the_board(site):
    with ThreadPoolExecutor(2) as pool:
        board = pool.submit(server.shared, board_handoff.primary_key("nhl"), lambda: site.build("nhl", .6), 20)
        time.sleep(.1)
        answer = pool.submit(site.read, "nhl")
        time.sleep(.2)
        assert bt.COUNTS["running"] == 1                              # the board's own turn, not a second one for waiting
        assert board.result()[0] == 200
        st, body, took = answer.result()
    assert st == 200 and prices(body) and site.builds == ["nhl"] and took < 1.2


@pytest.mark.parametrize("last", [True, False])
@pytest.mark.parametrize("switch", ["0", "1"])
def test_a_board_that_fails_elsewhere_ends_as_before_also_when_the_slots_are_taken_again(site, monkeypatch, switch, last):
    """With a slot in the hand the reader got the last good board's prices, or an empty answer. Never "busy" because the slot went back."""
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", switch)
    if last:
        api._adapter("nhl")._SNAP["nhl"] = site.snap("nhl")
    key = board_handoff.primary_key("nhl")

    def snapshot():
        try:
            server.shared(key, lambda: pytest.fail("built again"), ttl=20)
        except RuntimeError:
            pass
        return api._adapter("nhl")._SNAP["nhl"]

    def quiet():
        with pytest.raises(RuntimeError):
            server.shared(key, lambda: site.build("nhl", .4, fail=True), ttl=20)
    t = threading.Thread(target=quiet)
    t.start()
    time.sleep(.1)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(team.shared, server, "nhl", snapshot, team.index_record)
        time.sleep(.1)
        taken = []
        while bt._HEAVY.acquire(False):                               # every slot there is, the moment it is there
            taken.append(1)
        st, body = answer.result()
    t.join()
    [bt._HEAVY.release() for _ in taken]
    assert st == 200 and bool(prices(body)) is last and len(site.feed.sent) == int(last)


@pytest.mark.parametrize("switch", ["0", "1"])
@pytest.mark.parametrize("empty", ["no lines", "no pair", "no board"])
def test_a_board_without_matches_never_reads_prices(site, monkeypatch, switch, empty):
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", switch)
    site.feed.wait = .5
    snap = site.board("nhl")
    if empty == "no lines":
        snap["index"].clear()
    elif empty == "no pair":
        for x in snap["index"].values():
            x["rec"]["event"]["teams"] = ["Alpha"]
    else:
        api._adapter("nhl")._SNAP["nhl"] = None
    st, body, took = site.read("nhl")
    assert (st, body) == (200, b'{"sport":"nhl","events":{}}') and not site.feed.sent and took < .3
    server._RESULTS.pop((ROUTE, "nhl"))
    held = site.full(.9)
    assert site.read("nhl")[:2] == server._ADMISSION_BUSY and not site.feed.sent
    [t.join() for t in held]


def test_a_board_that_still_queues_for_its_own_slot_does_not_take_the_readers(site, monkeypatch):
    """That build can be refused, and then it is the reader's turn to build: with its slot, as before."""
    key = board_handoff.primary_key("nhl")
    event = server._INFLIGHT[key] = threading.Event()
    event.failed = None
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(site.read, "nhl")
        time.sleep(.2)
        assert bt.COUNTS["running"] == 1
        with server._RG:
            server._INFLIGHT.pop(key)
        event.set()
        assert answer.result()[0] == 200 and site.builds == ["nhl"]


@pytest.mark.parametrize("busy", [True, False])
def test_a_provider_that_is_down_keeps_the_last_list_and_is_not_asked_more_often(site, busy):
    site.board("nhl")
    assert site.read("nhl")[0] == 200
    at, rows = team._POLY["nhl"]
    team._POLY["nhl"] = at - 130, rows                                # older than its two minutes, inside its ten
    team_turn and team_turn.reset()                                   # two minutes on, the last read is no longer remembered
    server._RESULTS.pop((ROUTE, "nhl"))
    site.feed.error, site.feed.wait = RuntimeError("down"), .7 if busy else .05       # slower than the wait: refused first
    held = site.full(3.) if busy else []
    got = []
    for _ in range(3):
        site.board("nhl")
        got.append(site.read("nhl")[0])
        server._RESULTS.pop((ROUTE, "nhl"), None)
        time.sleep(.35)
    assert got == ([503, 200, 200] if busy else [200] * 3) and len(site.feed.sent) == 2
    [t.join() for t in held]


def test_a_slot_that_frees_up_keeps_the_reader_as_long_as_before(site):
    """Live takes the slot after .2 s, reads for .9 s and answers. Refusing at the end of the queue time would be worse."""
    site.board("nhl")
    site.feed.wait = .9
    held = site.full(.2)
    st, body, took = site.read("nhl")
    assert st == 200 and prices(body) and took < 1.3 and len(site.feed.sent) == 1
    [t.join() for t in held]


@pytest.mark.parametrize("error", [RuntimeError("down"), KeyboardInterrupt()])
@pytest.mark.parametrize("busy", [True, False])
def test_a_failed_read_wakes_everybody_and_keeps_its_pause(site, error, busy):
    site.board("nhl")
    site.feed.error = error
    held = site.full(1.2) if busy else []
    with ThreadPoolExecutor(40) as pool:
        out = list(pool.map(lambda _: site.read("nhl"), range(40)))
    assert all(st == 503 and took < bt.COLD_WAIT_S + .6 for st, _, took in out)
    if busy:
        assert all(body == server._ADMISSION_BUSY[1] for _, body, _ in out)
    sent = len(site.feed.sent)
    assert sent == 1
    site.read("nhl")
    assert len(site.feed.sent) == sent                                # inside FAIL_KEEP: no second request
    [t.join() for t in held]


def test_no_thread_for_the_read_means_the_ordinary_turn(site, monkeypatch):
    site.board("nhl")
    real = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda t: (_ for _ in ()).throw(RuntimeError("no thread")) if t.name == "team-prices" else real(t))
    st, body, _ = site.read("nhl")
    assert st == 200 and prices(body) and len(site.feed.sent) == 1


def test_eight_sports_at_once_read_three_at_a_time_and_once_each(site):
    sports = ("nhl", "valorant", "cod", "cbb", "cfb", "mlb", "wnba")
    [site.board(s) for s in sports]
    site.feed.wait = .1
    held = site.full(1.5)
    with ThreadPoolExecutor(70) as pool:
        out = list(pool.map(site.read, sports * 10))
    assert all(st == 200 and prices(body) for st, body, _ in out)
    assert site.feed.most <= 3 and len(site.feed.sent) == len(set(site.feed.sent)) == len(sports)
    [t.join() for t in held]


def test_700_readers_share_one_read_and_get_the_same_answer(site):
    site.board("nhl")
    site.feed.wait = .3
    held = site.full(2.)
    gate, out, old = threading.Barrier(700), [], threading.stack_size(256 * 1024)
    try:
        def one():
            gate.wait(timeout=30)
            out.append(site.read("nhl"))
        threads = [threading.Thread(target=one) for _ in range(700)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    finally:
        threading.stack_size(old)
    assert len(out) == 700 and {st for st, _, _ in out} == {200} and len({body for _, body, _ in out}) == 1
    assert len(site.feed.sent) == 1
    [t.join() for t in held]


def test_the_small_path_leaves_a_whole_boards_memory_and_its_place_in_the_queue(site):
    site.board("nhl")
    limit = site.memory["container_limit_mb"] * membudget.ADMIT_SHARE
    site.memory["container_anon_mb"] = limit - 8 - 460                  # a 440 MB board still fits, not 32 MB beside it
    with bt.allocation(440, kind="boards") as ok:
        assert ok
        assert team_turn and team_turn._start(server, "nhl") is None and not site.feed.sent
    site.memory["container_anon_mb"] = 1650
    site.feed.wait = .5
    held = site.full(.25)
    with ThreadPoolExecutor(2) as pool:
        answer = pool.submit(site.read, "nhl")
        time.sleep(.05)
        t = time.monotonic()
        with bt.allocation(440, kind="boards") as ok:
            assert ok and time.monotonic() - t < .35
        assert answer.result()[0] == 200
    [t.join() for t in held]


def test_a_429_holds_the_next_read_as_before(site, monkeypatch, tmp_path, gate_clock):
    site.board("nhl")
    monkeypatch.setenv("FEEDGATE_DB", str(tmp_path))                  # a folder is no database: the gate's own in-memory store
    monkeypatch.setattr(feedgate, "wrap_get", REAL_GATE)
    site.feed.status, site.feed.wait = 429, 0
    for _ in range(3):
        st, body, _ = site.read("nhl")
        assert st == 503
        time.sleep(.35)                                               # past our own pause: only the provider's Retry-After (40 s) holds now
        site.board("nhl")
    assert len(site.feed.sent) == 1
    gate_clock[0] += 41
    site.feed.status = 200
    assert site.read("nhl")[0] == 200 and len(site.feed.sent) == 2


def test_sports_read_from_our_own_service_use_it_too(site, monkeypatch):
    site.board("nba")
    calls = []

    def compute():
        calls.append(1)
        time.sleep(.15)
        return 200, json.dumps({"league": "nba", "games": [{"id": "espn:1", "teams": ["Alpha", "Beta"], "start": site.start,
                                "seen_at": datetime.now(timezone.utc).isoformat(), "quotes": [{"source": "DraftKings", "kind": "american", "prices": [-110, 105]}]}]}).encode()
    monkeypatch.setattr(books, "moneylines", lambda srv, sport: srv.shared(("winner_games", sport), compute, ttl=30))
    held = site.full(1.)
    st, body, took = site.read("nba")
    assert st == 200 and took < .5 and prices(body)["nba:espn:1"]["prices"] == [-110, 105] and calls == [1]
    [t.join() for t in held]


@pytest.mark.parametrize("busy", [True, False])
@pytest.mark.parametrize("sport", ["dota", "lol", "cs2"])
def test_the_three_esports_boards_with_their_own_shape(site, monkeypatch, sport, busy):
    """Dota keeps its records bare, LoL beside its lines, CS2 as feed rows; LoL and CS2 prices are our own shared answers."""
    import workspace_dota
    import workspace_lol
    now = time.time()
    seen = datetime.now(timezone.utc).isoformat()
    event = {"id": sport + ":1", "teams": ["Alpha", "Beta"], "start_utc": site.start, "lock_utc": None, "status": "scheduled"}
    rec = {"sport": sport, "event": event}
    snap = {"body": b"{}", "at": now, "ua": api.units_all.key(), "gen": 1, "built_at": seen}
    if sport == "dota":
        snap["index"], record, key = {1: rec}, (lambda x: x), ("ws_dota",)
        monkeypatch.setattr(workspace_dota, "_SNAP", snap)
    elif sport == "lol":
        snap["index"], record, key = {1: {"rec": rec}}, team.index_record, ("ws_lol", api.units_all.key())
        monkeypatch.setattr(workspace_lol, "_SNAP", snap)
        doc = {"league": "lol", "games": [{"id": "7", "teams": ["Alpha", "Beta"], "start": site.start, "seen_at": seen,
                                            "quotes": [{"source": "Polymarket", "kind": "midpoint", "prices": [.51, .49]}]}]}
        monkeypatch.setattr(books, "moneylines", lambda srv, s: srv.shared(("winner_games", s), lambda: (200, json.dumps(doc).encode()), ttl=30))
    else:
        snap["index"] = {1: {"id": "pp:1", "team": "Alpha", "opponent": "Beta", "match_id": "hltv:44", "start": site.start, "prop": "kills", "line": 10}}
        record, key = api.record_of, ("ws_board", api.units_all.key())
        monkeypatch.setattr(api, "_SNAP", snap)
        monkeypatch.setattr(server, "moneylines_payload", lambda: {"at": datetime.now(timezone.utc).isoformat(), "matches": [
            {"match_id": "hltv:44", "teams": {"a": "Alpha", "b": "Beta"}, "start": site.start,
             "thunderpick": {"eligible": True, "odds_a": 1.96, "odds_b": 2.04, "retrieved_at": seen}}]})
    server._RESULTS[key] = (now, 200, snap["body"], now + 60)
    held = site.full(1.) if busy else []
    st, body = team.shared(server, sport, lambda: snap, record)
    assert st == 200 and list(prices(body).values())[0]["prices"] in ([.51, .49], [1.96, 2.04])
    assert bt.COUNTS["running"] == len(held)
    [t.join() for t in held]


@pytest.mark.parametrize("what", ["started", "locked", "board replaced", "price ended", "no match"])
def test_full_slots_never_bring_out_an_unproven_or_empty_answer(site, what):
    snap = site.board("nhl")
    event = snap["index"][0]["rec"]["event"]
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    if what == "started":
        event["start_utc"] = past
    elif what == "locked":
        event["lock_utc"] = past
    elif what == "board replaced":
        snap["body"] = b"other"
    elif what == "price ended":
        snap["price_due"] = time.time() - 1
    elif what == "no match":
        event["teams"] = ["Gamma", "Delta"]
    held = site.full(1.)
    assert site.read("nhl")[:2] == server._ADMISSION_BUSY
    [t.join() for t in held]


def test_switch_off_is_the_path_before(site, monkeypatch):
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", "0")
    site.board("nhl")
    held = site.full(1.)
    assert site.read("nhl")[:2] == server._ADMISSION_BUSY and not site.feed.sent
    [t.join() for t in held]
    time.sleep(.35)
    site.board("nhl")
    site.feed.wait = .4
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(site.read, "nhl")
        time.sleep(.2)
        assert bt.COUNTS["running"] == 1                              # the slot is held during the read, as before
        assert answer.result()[0] == 200


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_one_record_per_match_is_read_with_the_same_result(site, monkeypatch, sport):
    snap = site.snap(sport, 0)
    for i in range(60):
        teams = ["A%d" % (i % 4), "B%d" % (i % 4)] if i > 8 else ["only one"]       # the first lines of a match can lack its pair
        event = {"id": "%s:%s" % (sport, "combo:9" if i % 9 == 8 else i % 4), "teams": teams, "start_utc": site.start}
        snap["index"][i] = {"e": event["id"], "rec": json.dumps({"event": event}).encode()}
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", "0")
    before = team.board_events(snap, team.index_record)
    monkeypatch.setenv("SCOUT_TEAM_TURN_0101", "1")
    real, reads = team.index_record, []
    monkeypatch.setattr(team, "index_record", lambda x: reads.append(1) or real(x))
    after = team.board_events(snap, team.index_record)
    assert list(after.items()) == list(before.items()) and len(after) == 4 and len(reads) < 30


def test_declined_or_none_read_in_finish_never_runs_unguarded_load(site, monkeypatch):
    """Audit Bug A: if read.begun.wait(1) timed out before optional_turn declined the read,
    Job.finish() must return UNAVAILABLE rather than calling team_odds.payload(..., prices=None)
    synchronously without a permit or heavy slot."""
    snap = site.board("nhl")
    job = team_turn.Job(server, "nhl", lambda: snap, team.index_record)
    declined = team_turn._Read()
    declined.declined = True
    declined.ended = time.monotonic()
    declined.begun.set()
    declined.done.set()
    job.read = declined
    monkeypatch.setattr(team, "poly_read", lambda *a, **k: pytest.fail("unguarded synchronous read"))
    assert job.finish() == team_turn.UNAVAILABLE


def test_hung_price_read_is_bounded_by_read_max_s(site, monkeypatch):
    """Audit Bug B: a hung provider read must not hold a heavy slot forever in prices_for()
    or hold 32 MB + _INFLIGHT for 900 s in Job.finish()."""
    snap = site.board("nhl")
    monkeypatch.setattr(team_turn, "READ_MAX_S", 0.15)
    hung = team_turn._Read()
    hung.begun.set()
    with team_turn._LOCK:
        team_turn._READS["nhl"] = hung

    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="team prices unavailable"):
        team_turn.prices_for(server, "nhl")
    assert time.monotonic() - t0 < 1.0

    job = team_turn.Job(server, "nhl", lambda: snap, team.index_record)
    job.read = hung
    t1 = time.monotonic()
    assert job.finish() == team_turn.UNAVAILABLE
    assert time.monotonic() - t1 < 1.0
    assert not membudget._OPTIONAL_RESERVED
    hung.done.set()
