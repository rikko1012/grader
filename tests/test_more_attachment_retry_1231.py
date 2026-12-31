"""Extra props should not ask again while the exact attachment has a negative cache entry."""
from collections import Counter
import time

import pytest

import background_turn as turn
import book_tabs
import card_books
import grade_every
import server
import supplemental_quotes as sq
import workspace_api as api
import workspace_books as wb
import workspace_listings
from tests.test_more_props_warm_1226 import Handler, route  # noqa: F401


@pytest.fixture
def negative(route, monkeypatch):
    now = [1_800_000_000.]
    snap = {"at": now[0], "body": b'{"records":[]}', "exchange_on": True}
    attempts = []
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(turn, "_COLD_FAILURES", {})
    monkeypatch.setattr(turn, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(book_tabs, "more_sports", lambda: ["nfl"])
    monkeypatch.setattr(book_tabs, "bp_enabled", lambda pid: pid == "fanduel")
    monkeypatch.setattr(book_tabs, "_TAIL", {})
    monkeypatch.setattr(card_books, "peek_ready", lambda *_: ({}, now[0]))
    monkeypatch.setattr(wb, "records", lambda *_: ([], snap))
    monkeypatch.setattr(workspace_listings, "view", lambda *_: None)
    monkeypatch.setattr(api, "_member_body", lambda sp, body, snap: body)
    monkeypatch.setattr(grade_every, "board_body", lambda sp, body, cut: body)
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_STATUS", {})
    monkeypatch.setattr(sq, "BARE", Counter())
    monkeypatch.setattr(sq.novig_quotes, "snapshot", lambda *_: None)
    monkeypatch.setattr(sq, "_inputs", lambda *_: ((), (), False, (), None))
    attach = sq.attach
    monkeypatch.setattr(sq, "attach", lambda sport, snap, body: attach(sport, snap, body, clock=time.time))

    def read(*_):
        attempts.append(now[0])
        if len(attempts) == 1:
            raise RuntimeError("offline injected attachment failure")
        return []

    monkeypatch.setattr(sq, "_other", read)
    return now, attempts


def ask():
    return book_tabs.send_more(Handler(), server, "nfl")


@pytest.mark.parametrize("late", [8.25, 9.85, 9.999])
def test_late_reader_does_not_extend_the_first_readers_hold(negative, late):
    now, attempts = negative
    start = now[0]
    assert ask()[2]["headers"]["Retry-After"] == "10"
    now[0] = start + late
    assert ask()[0] == 503
    assert ask()[0] == 503
    assert attempts == [start]
    now[0] = start + 10
    assert ask()[:2] == (200, {"sport": "nfl", "records": []})
    assert attempts == [start, now[0]]


@pytest.mark.parametrize("key,status", [(("ws_more_props", "nfl"), 500),
                                        (("ws_more_props", "nfl"), 202),
                                        (("ws_card_books", "nfl"), 503)])
def test_an_unrelated_failure_keeps_its_backoff(negative, key, status):
    now, _ = negative
    start = now[0]
    attempts = []

    def compute():
        attempts.append(now[0])
        return status, b"{}", start + 0.1

    for elapsed in (0., 0.3, server.FAIL_KEEP):
        now[0] = start + elapsed
        assert server.shared(key, compute)[0] == status
    assert attempts == [start, start + server.FAIL_KEEP]


def test_no_lifetime_extension_for_joiners_or_other_callers(negative):
    now, attempts = negative
    start = now[0]
    for elapsed, seconds in ((0., "10"), (1.25, "9"), (5., "5")):
        now[0] = start + elapsed
        assert ask() == (503, {"error": "more_props_unavailable"}, {"headers": {"Retry-After": seconds}})
        assert ("ws_more_props", "nfl") not in server._RESULTS
    assert attempts == [start]
    report = turn.report()
    assert report["cold_failures"]["more-props"]["nfl"]["read_503"] == {"leader_503": 2, "cached_503": 1}
    assert report["by_class"]["cold"]["prices"]["more_attachment_retry"] == 3
    now[0] = start + 10
    assert ask()[:2] == (200, {"sport": "nfl", "records": []})
    assert attempts == [start, start + 10]


def test_same_client_uses_real_header_once_and_keeps_rows(negative, tmp_path):
    from tests.test_page_restart_1223 import NODE, UP, cut, run
    from tests.test_more_resume_1226 import PAGE
    if not NODE:
        pytest.skip("requires node")
    now, attempts = negative
    start = now[0]
    st, body, meta = ask()
    assert st == 503 and body == {"error": "more_props_unavailable"}
    delay = int(meta["headers"]["Retry-After"])
    run(PAGE + cut(UP, "  function withRetryTime(", "  const discardBody =") + """
(async()=>{
  answer=()=>{throw withRetryTime({status:503,headers:{get:k=>k==='Retry-After'?'""" + str(delay) + """':null}}, {status:503},true);};
  const loading=loadMore();await settle();
  assert.equal(calls,1);
  answer=good;
  await tick(5000);await tick(4999);
  assert.equal(calls,1);
  assert.deepEqual(H.extraRecs,[{id:'kept'}]);assert.equal(paints,0);
  await tick(1);await loading;
  assert.equal(calls,2);assert.equal(paints,1);assert.equal(waiting.length,0);
  assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
})();
""", tmp_path)
    now[0] += delay
    assert ask()[:2] == (200, {"sport": "nfl", "records": []})
    assert attempts == [start, start + 10]
    assert turn.report()["cold_failures"]["more-props"]["nfl"]["read_503"] == {"leader_503": 1}


def test_previous_rows_do_not_turn_into_a_retry(negative):
    now, _ = negative
    book_tabs._TAIL["nfl"] = (b',"comparison_rows":[]', {}, now[0] - 1)
    assert ask()[:2] == (200, {"sport": "nfl", "records": []})
    assert sq.CACHE["nfl"][7] is None
    assert not turn.report()["by_class"]["cold"]["prices"].get("more_attachment_retry")


@pytest.mark.parametrize("case", ["other_board", "future", "expired", "board_missing", "unknown", "capacity"])
def test_unrelated_errors_never_borrow_a_hold(negative, monkeypatch, case):
    now, _ = negative
    start = now[0]
    before = start + 1 if case == "future" else start
    after = start if case == "expired" else before + 10

    def different(sport, snap, body):
        payload = b'{"records":[],"other":true}' if case == "other_board" else body
        sq._keep(sport, payload, None, None, before, after, payload)

    monkeypatch.setattr(sq, "attach", different)
    if case == "expired":
        details = {}
        assert card_books.attached(server, "nfl", {"body": b"{}", "exchange_on": True}, details) is None
        assert not details
        return
    if case == "board_missing":
        monkeypatch.setattr(wb, "records", lambda *_: (None, None))
    if case == "unknown":
        monkeypatch.setattr(book_tabs, "_rows", lambda *_: None)
    if case == "capacity":
        monkeypatch.setattr(server, "shared", lambda *a, **kw: server._ADMISSION_BUSY)
    assert ask() == (503, {"error": "more_props_unavailable"}, {})
