"""g10-0101: a tab that cannot be refreshed shows its last good rows that are still inside their own end, never an ended one."""
import json
import threading
import time
from datetime import datetime, timezone

import pytest

import book_providers as bp
import book_tabs
import server
import tab_trim
import team_odds
import workspace_books as wb
import workspace_market_edge as wme


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("SCOUT_TAB_LAST_GOOD_0101", "1")
    monkeypatch.setenv("SCOUT_TAB_TRIM_0101", "1")
    monkeypatch.setattr(wb, "withdrawn", lambda pid: False)

    def wipe():
        with server._RG:
            for d in (server._RESULTS, server._INFLIGHT, server._HARD_END, bp._DABBLE_LAST, bp._DABBLE_BG):
                d.clear()
            server._RES_BYTES[0] = 0
    wipe()
    yield
    wipe()


def edge(now):
    return {"sport": "nba", "as_of": iso(now), "why": None,
            "rows": {"a": {"fav": {"p": .6}, "until": (now + 20) * 1000}, "b": {"fav": {"p": .55}, "evidence": {"until": (now + 230) * 1000}},
                     "c": {"why": "no price"}},
            "props": {"p1": {"expires_at": iso(now + 20), "n": 2}, "p2": {"expires_at": iso(now + 235), "n": 3}, "p3": {"n": 1}}}


def more(now):
    def row(i, **ends):
        return {"id": i, "offer": {"platform": "sleeper", "expires_at": iso(now + ends.get("price", 290))},
                "event": {"start_utc": iso(now + ends.get("start", 900)), "lock_utc": None}}
    return {"sport": "nba", "records": [row("old", price=20), row("started", start=20), row("good")]}


def odds(now):
    return {"sport": "nba", "events": {"old": {"expires_at": iso(now + 20), "home": .6}, "good": {"expires_at": iso(now + 290), "home": .4}}}


CASES = [("edge", edge, lambda: wme._edge_hard_until("nba"), lambda d: (sorted(d["rows"]), sorted(d["props"])), (["b", "c"], ["p2", "p3"])),
         ("more", more, lambda: book_tabs._more_hard_until, lambda d: [r["id"] for r in d["records"]], ["good"]),
         ("odds", odds, lambda: team_odds._hard_until, lambda d: list(d["events"]), ["good"])]


def served(monkeypatch, make, rule, later):
    """One good build, then a refused refresh `later` seconds on."""
    t0 = time.time()
    clock = [t0]
    monkeypatch.setattr(server.time, "time", lambda: clock[0])
    body = json.dumps(make(t0), separators=(",", ":")).encode()
    answers = iter([(200, body)])
    run = lambda: server.shared(("trim_0101", later), lambda: next(answers, (503, b"{}")), ttl=10, wait=1, stale=5, hard_until=rule)
    assert run() == (200, body)
    clock[0] = t0 + later
    return body, run


@pytest.mark.parametrize("name,make,rule,ids,left", CASES, ids=[c[0] for c in CASES])
def test_only_the_rows_still_valid_go_out(monkeypatch, name, make, rule, ids, left):
    body, run = served(monkeypatch, make, rule(), 60)
    st, got = run()
    assert st == 200 and ids(json.loads(got)) == left
    whole, part = json.loads(body), json.loads(got)
    assert part.get("as_of") == whole.get("as_of")
    if name == "edge":
        assert all(part[k][i] == whole[k][i] for k in ("rows", "props") for i in part[k])


@pytest.mark.parametrize("name,make,rule,ids,left", CASES, ids=[c[0] for c in CASES])
def test_nothing_changes_before_the_first_end_and_nothing_goes_out_past_the_age_limit(monkeypatch, name, make, rule, ids, left):
    body, run = served(monkeypatch, make, rule(), 18)
    assert run() == (200, body)
    _, run = served(monkeypatch, make, rule(), 301)
    assert run()[0] == 503


@pytest.mark.parametrize("name,make,rule,ids,left", CASES, ids=[c[0] for c in CASES])
def test_switch_off_is_as_before(monkeypatch, name, make, rule, ids, left):
    monkeypatch.setenv("SCOUT_TAB_TRIM_0101", "0")
    _, run = served(monkeypatch, make, rule(), 60)
    assert run()[0] == 503


def test_all_rows_ended_is_a_refusal(monkeypatch):
    def one(now):
        return dict(odds(now), events={"old": {"expires_at": iso(now + 20), "home": .6}})
    _, run = served(monkeypatch, one, team_odds._hard_until, 60)
    assert run()[0] == 503


def test_a_withdrawn_book_still_ends_the_copy(monkeypatch):
    _, run = served(monkeypatch, more, book_tabs._more_hard_until, 60)
    monkeypatch.setattr(wb, "withdrawn", lambda pid: True)
    assert run()[0] == 503


def test_fifty_readers_trim_once():
    calls = []

    def fn(body, now):
        calls.append(now)
        time.sleep(.05)
        return b"short", now + 100
    copy, got = tab_trim.Copy(fn, 0), []
    threads = [threading.Thread(target=lambda: got.append(copy.get(b"whole", 10.0))) for _ in range(50)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got == [b"short"] * 50 and len(calls) == 1
    copy.get(b"whole", 111.0)
    assert len(calls) == 2                                  # a further row ended


def test_the_edge_tab_gets_the_short_copy_through_the_dabble_wrapper(monkeypatch):
    t0 = time.time()
    clock = [t0]
    monkeypatch.setattr(server.time, "time", lambda: clock[0])
    monkeypatch.setattr(bp, "_dabble_key", lambda sports: ())
    monkeypatch.setattr(bp, "state", lambda pid: {"deadlines": {}})
    monkeypatch.setattr(bp, "_dabble_refresh", lambda *a: None)
    answers = iter([(200, json.dumps(edge(t0)).encode())])
    run = lambda: bp.shared_with_dabble(server, wme._shared_key("nba"), lambda: next(answers, (503, b"{}")), ("nba",), ttl=10, wait=1, stale=5,
                                        hard_until=wme._edge_hard_until("nba"))
    assert run()[0] == 200
    clock[0] = t0 + 60
    st, got = run()
    assert st == 200 and sorted(json.loads(got)["props"]) == ["p2", "p3"]
