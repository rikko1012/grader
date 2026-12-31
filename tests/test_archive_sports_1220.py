"""arch-1 NBA / NFL member answer (archive_sports.py) over the sports service's stored history (sports/api_archive.py, faked here):
the chance trail only when it verifies against the chance the row prints, sportsbooks in the first-to-move comparison, a held
row shows no chance, a failed service read is a 503 (never data)."""
import json

import pytest

import archive_sports as S
import workspace_sports as ws


def _rec(p_side=0.47 / 1.0, side="under", hold=None, model="m-1", platform="prizepicks", shown=None):
    sc = {"side": side, "p_side": p_side, "p_over": None, "p_under": None, "grade": "B" if not hold else None, "hold": hold,
          "model_version": model}
    if shown:
        sc["shown"] = shown
    return {"offer": {"platform": platform, "offer_id": "pp:1"}, "player": {"name": "Karl-Anthony Towns", "id": "nba:player:1"},
            "market": {"stat": "points", "stat_label": "Points", "period": "full_game", "period_label": "Full game", "line_type": "standard"},
            "event": {"id": "nba:espn:1", "start_utc": "2026-10-23T23:00:00Z", "lock_utc": "2026-10-23T23:00:00Z"}, "scout": sc}


def _x(rec, line=22.5):
    return {"e": "nba:espn:1", "pid": "nba:player:1", "st": "points", "scope": "full_game", "l": line, "rev": "r1", "read_rev": "rr",
            "rec": json.dumps(rec).encode()}


DOC = {"series": [
    {"platform": "prizepicks", "kind": "app", "variant": "standard", "opened": {"at": "2026-10-23T12:00:00Z", "line": 20.5}, "moves": 2,
     "points": [{"at": "2026-10-23T12:00:00Z", "line": 20.5, "kind": "open"}, {"at": "2026-10-23T12:30:00Z", "line": 21.5, "kind": "move"},
                {"at": "2026-10-23T13:30:00Z", "line": 22.5, "kind": "move"}]},
    {"platform": "fanduel", "kind": "book", "variant": "standard", "opened": {"at": "2026-10-23T11:00:00Z", "line": 20.5}, "moves": 1,
     "points": [{"at": "2026-10-23T11:00:00Z", "line": 20.5, "kind": "open", "over": {"price": 1.91}},
                {"at": "2026-10-23T12:10:00Z", "line": 21.5, "kind": "move", "over": {"price": 1.95}}]}],
    "forecasts": [{"at": "2026-10-23T12:02:00Z", "line": 20.5, "side": "over", "p_over": 0.56, "p_under": 0.44, "p_push": 0.0, "model": "m-1"},
                  {"at": "2026-10-23T12:32:00Z", "line": 21.5, "side": "over", "p_over": 0.51, "p_under": 0.49, "p_push": 0.0, "model": "m-1"},
                  {"at": "2026-10-23T12:40:00Z", "line": 21.5, "side": "over", "p_over": 0.52, "p_under": 0.48, "p_push": 0.0, "model": "old"},
                  {"at": "2026-10-23T13:32:00Z", "line": 22.5, "side": "under", "p_over": 0.53, "p_under": 0.47, "p_push": 0.0, "model": "m-1"}],
    "complete": True}


@pytest.fixture
def svc(monkeypatch):
    calls = []

    def call(srv, path, query=None, **k):
        calls.append((path, query))
        return DOC, None
    monkeypatch.setattr(ws, "call", call)
    return calls


def test_verified_trail_books_and_first_to_move(svc):
    st, doc = S.build(None, "nba", _x(_rec()))
    assert st == 200 and svc[0][0] == "/api/sports/archive" and svc[0][1]["player"] == "nba:player:1"
    assert doc["chance_available"]
    pp = doc["apps"][0]
    assert pp["selected"] and [(c["line"], c["side"], c["p"]) for c in pp["chance"]] == [(20.5, "over", 0.56), (21.5, "over", 0.51), (22.5, "under", 0.47)]
    assert doc["books"]["available"] and doc["books"]["series"][0]["platform"] == "fanduel"
    assert doc["books"]["series"][0]["chance"] == [{"at": "2026-10-23T12:02:00Z", "line": 20.5, "side": "over", "p": 0.56},
                                                   {"at": "2026-10-23T12:32:00Z", "line": 21.5, "side": "over", "p": 0.51}]
    # review #4: no read gap is bounded on the sports service - PrizePicks has no stored reading at 20.5 after FanDuel's 12:10
    # move, so nobody is named
    assert doc["first_to_move"] is None
    assert doc["now"]["p"] == 0.47 and doc["events"][0]["at"] == "2026-10-23T13:30:00Z"
    body = json.dumps(doc).lower()
    assert "sharp" not in body and "hit rate" not in body


def test_no_trail_when_the_printed_chance_does_not_verify(svc):
    st, doc = S.build(None, "nba", _x(_rec(p_side=0.455)))         # a display layer between the forecast and the print
    assert st == 200 and not doc["chance_available"] and all(a["chance"] == [] for a in doc["apps"])
    assert doc["now"]["p"] == 0.455                                 # the row's own print is still the right-most point


def test_held_row_shows_no_chance(svc):
    st, doc = S.build(None, "nba", _x(_rec(p_side=None, side=None, hold={"label": "No grade"})))
    assert st == 200 and doc["now"] is None and not doc["chance_available"]


def test_service_down_is_503(monkeypatch):
    def down(*a, **k):
        raise ws.Down("no answer")
    monkeypatch.setattr(ws, "call", down)
    assert S.build(None, "nba", _x(_rec())) == (503, {"error": "archive_unavailable"})


def test_other_tabs_say_so(monkeypatch):
    sent = []

    class H:
        def send(self, st, body, headers=None):
            sent.append((st, body))
    monkeypatch.setattr(S, "_row", lambda srv, lg, q: _x(_rec()))
    S.handle(H(), None, {"book": "prizepicks", "id": "pp:1"}, "nba", "calls", None, {"line": 60})
    assert sent[0][0] == 200 and sent[0][1]["available"] is False and "hit rate" not in sent[0][1]["reason"].lower()


def test_first_to_move_needs_a_reading_at_the_old_line(monkeypatch):
    """review #4: FanDuel moved at 12:10; PrizePicks was read at its old 20.5 at 12:20 (a payout change) and moved at 12:30 -
    FanDuel moved first, provably."""
    import copy
    doc2 = copy.deepcopy(DOC)
    doc2["series"][0]["points"].insert(1, {"at": "2026-10-23T12:20:00Z", "line": 20.5, "kind": "payout"})
    monkeypatch.setattr(ws, "call", lambda srv, path, query=None, **k: (doc2, None))
    st, doc = S.build(None, "nba", _x(_rec()))
    f = doc["first_to_move"]
    assert f["platform"] == "fanduel" and f["toward"] == "over" and f["followed"][0]["platform"] == "prizepicks"
    assert f["followed"][0]["lag_s"] == 1200


# ----------------------------------------------------------------------------- speed-01: lines only the newest app list has
class _Sent(list):
    def send(self, st, body, headers=None):
        self.append((st, body))


@pytest.fixture
def board(monkeypatch):
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: {"index": {}})
    monkeypatch.setattr(ws, "call", lambda *a, **k: pytest.fail("no history read for this id"))


@pytest.mark.parametrize("rid", ["i-" + "a1" * 12, "i-v-" + "b2" * 12])
@pytest.mark.parametrize("tab,reason", [("line", S.NO_HISTORY), ("calls", S.NO_CALLS)])
def test_a_newest_list_line_says_its_history_is_not_available(board, rid, tab, reason):
    h = _Sent()
    S.handle(h, None, {"book": "prizepicks", "id": rid}, "nfl", tab, None, {"line": 60})
    assert h == [(200, {"sport": "nfl", "tab": tab, "available": False, "reason": reason})]
    assert "No earlier" not in reason                               # not looked up is not "there is none"


@pytest.mark.parametrize("book,rid", [("prizepicks", "s-" + "a1" * 12), ("prizepicks", "i-bad id"), ("prizepicks", None),
                                      ("nobook", "i-" + "a1" * 12), (None, "i-" + "a1" * 12), ("prizepicks", "i-" + "a" * 200)])
def test_an_unknown_or_malformed_id_is_still_not_found(board, book, rid):
    h = _Sent()
    S.handle(h, None, {"book": book, "id": rid}, "nfl", "line", None, {"line": 60})
    assert h == [(404, {"error": "not found"})]


# ----------------------------------------------------------------------------- speed-02: one slow history and a slow service
@pytest.fixture
def service(monkeypatch):
    """The sports service behind workspace_sports.call: bad = the players whose history times out."""
    import io
    import threading
    import time
    from types import SimpleNamespace
    ws.reset()
    s = SimpleNamespace(bad=set(), all_bad=False, reads=[], now=0, most=0, took=0.0, bad_took=0.0, lock=threading.Lock())
    monkeypatch.setattr(ws, "_token", lambda srv: ("t", "https://example.invalid"))
    monkeypatch.setattr(ws, "_hook", lambda srv, path, query: (404, b'{"error":"not_here"}', None, {}))

    def opened(base, path_q, head, timeout):
        from urllib.parse import parse_qs, urlsplit
        pid = parse_qs(urlsplit(path_q).query)["player"][0]
        with s.lock:
            s.reads.append(pid)
            s.now += 1
            s.most = max(s.most, s.now)
        try:
            time.sleep(s.bad_took if pid in s.bad else s.took)
            if s.all_bad or pid in s.bad:
                raise TimeoutError
            r = io.BytesIO(json.dumps(DOC).encode())
            r.headers = {}
            return r
        finally:
            with s.lock:
                s.now -= 1
    monkeypatch.setattr(ws, "_open_routed", opened)
    yield s
    ws.reset()


def _open(pid):
    return S.build(None, "nfl", {**_x(_rec()), "pid": pid})[0]


def test_one_slow_history_never_blocks_other_players(service):
    service.bad = {"slow"}
    for i in range(4):
        assert _open("slow") == 503
        assert _open(f"p{i}") == 200                                # before: 503 for every NFL player for 3 s
    assert service.reads.count("slow") == 1                         # its own pause stands: no read again within BREAK_S


def test_two_different_slow_histories_in_a_row_pause_the_league(service):
    service.bad = {"a", "b"}
    assert (_open("a"), _open("ok1"), _open("b"), _open("ok2")) == (503, 200, 503, 200)     # an answer in between: not in a row
    service.bad = {"c", "d"}
    assert (_open("c"), _open("d"), _open("ok3")) == (503, 503, 503)
    assert "ok3" not in service.reads
    assert ws._BREAK["until"] == 0.0 and not ws._waiting("/api/sports/archive", {"league": "nba", "player": "ok3"})
    ws._hold("/api/sports/archive", {"league": "nfl"})["until"] = 0.0
    assert _open("ok3") == 200                                      # the pause is over: it is asked again


@pytest.mark.parametrize("down", [True, False])
def test_a_crowd_on_different_cards_never_piles_up_on_the_sports_service(service, down):
    """120 members on 120 different cards at once: at most three history reads run there, and a service that answers nobody gets
    a handful of reads, not one per member."""
    from concurrent.futures import ThreadPoolExecutor
    service.all_bad, service.took = down, 0.05 if down else 0.01
    with ThreadPoolExecutor(120) as pool:
        got = list(pool.map(_open, [f"p{i}" for i in range(120)]))
    assert service.most <= 3
    if down:
        assert set(got) == {503} and len(service.reads) <= 6
    else:
        assert set(got) == {200} and len(service.reads) == 120


def test_two_slow_histories_leave_a_place_for_the_other_cards(service):
    """Both slow reads are still running while ten other cards open: every one of them is answered, none waits for the slow ones."""
    from concurrent.futures import ThreadPoolExecutor
    import time
    service.bad, service.bad_took, service.took = {"s1", "s2"}, 1.5, 0.02
    with ThreadPoolExecutor(12) as pool:
        slow = [pool.submit(_open, p) for p in ("s1", "s2")]
        while len(service.reads) < 2:
            time.sleep(0.005)
        assert [f.result() for f in [pool.submit(_open, f"p{i}") for i in range(10)]] == [200] * 10
        assert not any(f.done() for f in slow)
        assert [f.result() for f in slow] == [503, 503]


def test_a_cap_used_up_by_other_lines_is_not_an_empty_history(monkeypatch):
    monkeypatch.setattr(ws, "call", lambda *a, **k: ({"series": [], "forecasts": [], "complete": False}, None))
    st, doc = S.build(None, "nfl", _x(_rec()))
    assert st == 200 and doc["available"] is False and doc["reason"] == S.NO_HISTORY


def test_no_free_place_is_a_retry_and_never_a_pause(service, monkeypatch):
    monkeypatch.setattr(S, "SLOT_WAIT_S", 0.01)
    with S.READS, S.READS, S.READS:
        assert _open("p1") == 503
    assert not service.reads and _open("p1") == 200
