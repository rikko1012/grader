"""Direct worker recovery uses the same endpoints, clocks and provider holds."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

import book_providers as bp
import epick_hold
import pickem_extra
from tests.test_dabble_recovery_1228 import health, poll, recover
from tests.test_feeds_noblock_1221 import NOW, Slate
from tests.test_pickem_extra_1221 import Recorded, tick
from tests.test_pickem_readers import NOW as SAMPLE_AT


BOARD = json.loads((Path(__file__).parent / "fixtures/dfs_more_1209/epick_board.json").read_bytes())
AT = bp._iso_ts(BOARD["generatedAt"]) + 10


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.setenv("SCOUT_BOOK_EPICK", "1")
    monkeypatch.setenv("SCOUT_DFS_EPICK", "1")
    monkeypatch.setenv("SCOUT_PICKEM_EXTRA", "0")
    monkeypatch.delenv("SCOUT_DABBLE_RESUME", raising=False)
    monkeypatch.delenv("SCOUT_DABBLE_POLITE", raising=False)
    monkeypatch.delenv("SCOUT_DABBLE_RECOVERY_1228", raising=False)
    yield
    bp.reset()


def expired(path):
    def gone(*args, **kwargs):
        raise bp.FetchError("HTTP 410", 410)
    state = bp.poll_epick(path, now=AT - epick_hold.DAY, fetch=gone)
    assert state["withdrawn"] and state["next_at"] == AT
    bp.reset()
    state = bp.poll_epick(path, now=AT - .001, fetch=lambda *a, **kw: pytest.fail("withdrawal still active"))
    assert state["requests"] == 0 and state["withdrawn"]


def answer(doc, when, path):
    def get(url, **kw):
        assert url == bp.providers()["epick"]["feed"]["board_url"] and kw["etag"] is None
        return 200, json.dumps(doc).encode(), "answer"
    return bp.poll_epick(path, now=when, fetch=get)


@pytest.mark.parametrize("bad", [
    {"markets": [], "sportEvents": [], "error": "private upstream detail"},
    dict(BOARD, errors=[{"message": "private upstream detail"}]),
    dict(BOARD, success=False), dict(BOARD, ok=False),
    {"markets": [None], "sportEvents": [None]},
    {"markets": [], "sportEvents": [{"eventId": 123}]},
    {"markets": [None], "sportEvents": BOARD["sportEvents"]},
    {"markets": [{"eventId": "wrong", "markets": []}], "sportEvents": BOARD["sportEvents"]},
    {"markets": [{"eventId": BOARD["sportEvents"][0]["eventId"], "markets": [None]}],
     "sportEvents": BOARD["sportEvents"]},
])
def test_false_recovery_cannot_release_epick_withdrawal(tmp_path, bad):
    expired(tmp_path)
    state = answer(bad, AT, tmp_path)
    assert state.get("withdrawn") and state["requests"] == 1 and state["at"] is None
    assert not state["offers"] and not state["extra_rows"] and not state["etag"] and not state["parsed_at"]
    assert state["next_at"] == state["backoff_until"] == AT + epick_hold.DAY
    assert b"private upstream detail" not in epick_hold.path(tmp_path).read_bytes()
    assert "private upstream detail" not in str(bp.health(AT))
    bp.reset()
    state = bp.poll_epick(tmp_path, now=AT + epick_hold.DAY - .001,
                          fetch=lambda *a, **kw: pytest.fail("must not send again"))
    assert state["withdrawn"] and state["requests"] == 0


@pytest.mark.parametrize("case", ["empty", "event", "other_sport", "mixed", "healthy"])
def test_real_empty_or_complete_epick_group_reopens_on_schedule(tmp_path, case):
    expired(tmp_path)
    doc = deepcopy(BOARD)
    if case == "empty":
        doc = {"markets": [], "sportEvents": []}
    elif case == "event":
        doc["markets"] = []
    elif case == "other_sport":
        doc = {"sportEvents": doc["sportEvents"][:1], "markets": doc["markets"][:1]}
    elif case == "mixed":
        doc["sportEvents"].extend([None, {"eventId": [], "tournamentName": "NBA"}])
        doc["markets"].extend([None, {"eventId": [], "markets": 42}])
        doc["markets"][1]["markets"].append(None)
    doc.update(error=None, errors=[], success=True)
    state = answer(doc, AT, tmp_path)
    assert not state.get("withdrawn") and not epick_hold.path(tmp_path).exists()
    assert state["at"] == AT and state["requests"] == 1 and state["etag"] == "answer"
    assert state["next_at"] == AT + 300 and not state["failures"]
    if case in ("healthy", "mixed"):
        p = bp.providers()["epick"]
        assert state["offers"] == bp.parse_epick(BOARD, AT, p["stats"], p["feed"]["tournaments"])[0]
        assert state["offers"]
    else:
        assert state["offers"] == []


@pytest.mark.parametrize("tag", [None, "verified"])
def test_only_a_conditional_epick_reply_renews_prices(tmp_path, tag):
    expired(tmp_path)
    state = bp.poll_epick(tmp_path, now=AT, fetch=lambda *a, **kw: (200, json.dumps(BOARD).encode(), tag))
    assert state["offers"] and not state.get("withdrawn")

    def unchanged(url, **kw):
        assert kw["etag"] == tag
        return 304, None, tag

    state = bp.poll_epick(tmp_path, now=AT + 300, fetch=unchanged)
    assert state["not_modified"] == int(bool(tag)) and state["failures"] == int(not tag)
    expected = AT + 300 if tag else AT
    assert state["at"] == state["parsed_at"] == expected
    assert {row["observed_at"] for row in state["offers"]} == {expected}


@pytest.mark.parametrize("phase", ["competitions", "lists", "detail"])
@pytest.mark.parametrize("fault", [{"error": "private upstream detail"}, {"status": "error"}, {"success": False}])
def test_dabble_error_cannot_prove_a_price_or_empty_slate(phase, fault):
    src = Slate(per_sport=int(phase == "detail"))
    if phase == "competitions":
        src.comp_doc = json.dumps(dict(json.loads(src.comp_doc), **fault)).encode()
        src.err = bp.FetchError("HTTP 403", 403)
        assert poll(src, -21600)[1] and not poll(src, -1)[1]
        src.err = None
        state, calls = poll(src, 0)
        when = 0
    else:
        recover(src)
        table = src.lists if phase == "lists" else src.details
        for key, data in table.items():
            table[key] = json.dumps(dict(json.loads(data), **fault)).encode()
        state, calls = poll(src, 180)
        when = 180
    assert len(calls) == (3 if phase == "detail" else 1)
    assert state["probe"] and state["failures"] == 2 and health(when)["state"] == "backoff"
    assert not state["at"] and not state["offers"] and "private upstream detail" not in str(health(when))
    assert not poll(src, when + 1)[1]


def test_clean_dabble_siblings_still_recover_on_the_three_request_ramp():
    src = Slate(per_sport=1)
    recover(src)
    doc = json.loads(src.details["cs2-00"])
    original = bp.parse_dabble(doc, NOW + 180, "cs2", bp.providers()["dabble"]["stats"])[0]
    doc.update(status="success", error=None, errors=[])
    for key in ("markets", "prices", "playerProps"):
        doc["data"][key].extend([None, {"id": [], "marketId": {}}, {"marketId": "x", "value": []}])
    src.details["cs2-00"] = json.dumps(doc).encode()
    state, calls = poll(src, 180)
    assert calls == ["sport-fixtures", "sport-fixtures", "cs2-00"]
    assert state["offers"] == original and original and health(180)["state"] == "ok"


@pytest.mark.parametrize("bad", [[None], [{}], [{"marketId": []}]])
def test_unreadable_dabble_detail_tables_cannot_confirm_an_empty_slate(bad):
    src = Slate(per_sport=1)
    good = src.details.copy()
    for key, raw in good.items():
        doc = json.loads(raw)
        doc["data"].update(markets=bad, playerProps=bad, prices=bad)
        src.details[key] = json.dumps(doc).encode()
    recover(src)
    assert len(poll(src, 180)[1]) <= 3
    state, calls = poll(src, 360)
    assert len(calls) <= 6 and state["failures"] == 2 and state["at"] is None
    assert not state["offers"] and health(360)["state"] == "backoff"
    src.details = good
    due = state["next_at"] - NOW
    assert due >= 540 and not poll(src, due - 1)[1]
    assert len(poll(src, due)[1]) == 1
    state, calls = poll(src, due + 180)
    assert len(calls) <= 3 and state["offers"] and health(due + 180)["state"] == "ok"


def test_readable_dabble_detail_with_empty_tables_can_confirm_recovery():
    src = Slate(per_sport=1)
    for key, raw in src.details.items():
        doc = json.loads(raw)
        doc["data"].update(markets=[], playerProps=[], prices=[])
        src.details[key] = json.dumps(doc).encode()
    recover(src)
    poll(src, 180)
    state, _ = poll(src, 360)
    assert not state["offers"] and health(360)["state"] == "ok"


@pytest.mark.parametrize("phase", ["competitions", "lists"])
def test_unsolicited_not_modified_cannot_reconfirm_a_pre_hold_dabble_slate(phase):
    src = Slate(per_sport=0, etags=False)
    poll(src, -25000)
    src.err = bp.FetchError("HTTP 403", 403)
    assert poll(src, -21600)[1] and not poll(src, -1)[1]
    src.err = None

    def get(url, **kw):
        if url.endswith("/sport-fixtures") != (phase == "lists"):
            return src(url, **kw)
        assert kw["etag"] is None
        src.calls.append((url, None, kw["tries"]))
        return 304, None, None

    state, calls = poll(src, 0, get)
    assert len(calls) == 1 and state["not_modified"] == 0
    if phase == "lists":
        poll(src, 180, get)
        state, _ = poll(src, 360, get)
        assert state["not_modified"] == 0
    assert state["at"] == NOW - 25000 and state["failures"] and not state["offers"]


@pytest.mark.parametrize("phase", ["lists", "details"])
def test_unreadable_pre_hold_dabble_rows_cannot_supply_a_recovery_validator(phase):
    src = Slate(per_sport=int(phase == "details"))
    table = src.lists if phase == "lists" else src.details
    for key, raw in table.items():
        doc = json.loads(raw)
        if phase == "lists":
            doc["data"] = [None]
        else:
            doc["data"].update(markets=[None], playerProps=[None], prices=[None])
        table[key] = json.dumps(doc).encode()
    poll(src, -25000)
    src.err = bp.FetchError("HTTP 403", 403)
    assert poll(src, -21600)[1] and not poll(src, -1)[1]
    src.err = None
    assert len(poll(src, 0)[1]) == 1
    poll(src, 180)
    state, _ = poll(src, 360)
    # Only the clean competitions response and, if present, the four clean lists can be reused.
    assert state["not_modified"] == (1 if phase == "lists" else 5)
    assert state["at"] == NOW - 25000 and state["failures"] and not state["offers"]


@pytest.mark.parametrize("phase", ["list", "details"])
def test_extra_dabble_error_stops_without_discarding_confirmed_main_prices(tmp_path, monkeypatch, phase):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PICKEM_EXTRA", "1")
    src = Recorded()

    def get(url, **kw):
        status, raw, etag = src(url, **kw)
        if src.event[int(phase == "list")] in url:
            raw = json.dumps(dict(json.loads(raw), error="private upstream detail")).encode()
        return status, raw, etag

    state = tick(tmp_path, SAMPLE_AT, get)
    assert state["read_phase"] == "extra fixture " + phase + " nhl" and state["probe"]
    assert len(state["offers"]) == 5 and not pickem_extra.offers("nhl", SAMPLE_AT)
    count = len(src.calls)
    assert count == (8 if phase == "list" else 9)
    tick(tmp_path, SAMPLE_AT + 1, get)
    assert len(src.calls) == count
