"""Offline refusal recovery on the existing Dabble reader and request budget."""
import json

import pytest

import book_providers as bp
from tests.test_feeds_noblock_1221 import NOW, Slate


@pytest.fixture(autouse=True)
def reader(monkeypatch):
    bp.reset()
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.delenv("SCOUT_DABBLE_POLITE", raising=False)
    monkeypatch.delenv("SCOUT_DABBLE_RECOVERY_1228", raising=False)
    monkeypatch.delenv("SCOUT_DABBLE_RESUME", raising=False)
    monkeypatch.setenv("SCOUT_PICKEM_EXTRA", "0")
    monkeypatch.setattr(bp, "start", lambda *a: False)
    yield
    bp.reset()


def poll(src, offset, fetch=None):
    t = NOW + offset
    before = len(src.calls)
    st = bp.poll_dabble(None, now=t, fetch=fetch or src, sleep=lambda _: None, clock=lambda: t)
    calls = src.calls[before:]
    assert all(tries == 1 for _, _, tries in calls)
    return st, [url.rsplit("/", 1)[-1] for url, _, _ in calls]


def health(offset):
    return next(h for h in bp.health(NOW + offset) if h["id"] == "dabble")


def recover(src):
    src.err = bp.FetchError("HTTP 403", 403)
    st, calls = poll(src, -21600)
    assert len(calls) == 1 and st["next_at"] == st["backoff_until"] == NOW
    src.err = None
    assert poll(src, -1)[1] == []
    st, calls = poll(src, 0)
    assert len(calls) == 1 and src.calls[-1][0].endswith("/competitions/active/")
    assert st["ramp_step"] == 0 and st["at"] is None and not bp.offers("dabble", now=NOW)
    return st


def test_first_ramp_reads_a_detail_and_checks_the_owed_lists_next():
    src = Slate(per_sport=3)
    recover(src)
    h = health(1)
    assert h["state"] == "starting" and h["last_ok"] is None and h["recovery_retry_at"] == NOW+180
    assert "fixture" in h["note"].lower()
    assert poll(src, 179)[1] == []
    st, calls = poll(src, 180)
    assert calls == ["sport-fixtures", "sport-fixtures", "cs2-00"]
    assert st["lists_owed"] == ["nba", "nfl"]
    assert health(181)["state"] == "ok" and st["failures"] == 0
    prices = bp.offers("dabble", "cs2", NOW+181)
    assert prices and all(o["observed_at"] == NOW+180 for o in prices)
    assert not bp.offers("dabble", "cs2", NOW+1080)
    st, calls = poll(src, 360)
    assert calls[:2] == ["sport-fixtures", "sport-fixtures"] and len(calls) <= 6
    assert "lists_owed" not in st and st["ramp_step"] is None
    assert len(poll(src, 540)[1]) <= 15


@pytest.mark.parametrize("all_empty", [True, False])
def test_only_a_confirmed_empty_list_can_finish_without_a_detail(all_empty):
    src = Slate(per_sport=1)
    for cid, sport in src.comps.items():
        if all_empty or sport != "nfl":
            src.lists[cid] = b'{"data":[]}'
    recover(src)
    st, calls = poll(src, 180)
    assert calls == ["sport-fixtures"] * 3
    h = health(181)
    assert st["at"] is None and h["state"] == "starting" and h["recovery_retry_at"] == NOW+360
    assert st["failures"] == 1 and not bp.offers("dabble", now=NOW+181)
    st, calls = poll(src, 360)
    assert calls == (["sport-fixtures"] if all_empty else ["sport-fixtures", "nfl-00"])
    assert st["at"] == NOW+360 and health(361)["state"] == "ok" and st["failures"] == 0
    if all_empty:
        assert not st["offers"] and not health(361)["offers"]


@pytest.mark.parametrize("bad", [b'{}', b'{"data":{}}', b'{"data":[{"status":"Open"}]}'])
def test_unreadable_list_cannot_prove_a_clear(bad):
    src = Slate(per_sport=0)
    src.lists[next(iter(src.lists))] = bad
    recover(src)
    poll(src, 180)
    st, _ = poll(src, 360)
    assert health(361)["state"] == "starting" and st["at"] is None and not st["offers"]


@pytest.mark.parametrize("bad", ["id", "competition", "missing", "invalid_price_table"])
def test_unverified_detail_never_confirms_recovery(bad):
    src = Slate(per_sport=1)
    doc = json.loads(src.details["cs2-00"])
    if bad == "id":
        doc["data"]["id"] = "other"
    elif bad == "competition":
        doc["data"]["competitionId"] = "other"
    elif bad == "missing":
        doc = {}
    else:
        doc["data"]["prices"] = None
    src.details["cs2-00"] = json.dumps(doc).encode()
    recover(src)
    st, calls = poll(src, 180)
    assert calls[-1] == "cs2-00" and st["at"] is None
    assert not st["offers"] and health(181)["state"] == "starting"


@pytest.mark.parametrize("status,delay,expected", [(403, None, 21600), (403, 30000, 30000), (429, 9000, 9000)])
def test_detail_refusal_always_stops_and_honors_the_new_hold(status, delay, expected):
    src = Slate(per_sport=2)
    recover(src)

    def refused(url, **kw):
        if url.endswith("/cs2-00"):
            src.err = bp.FetchError("declined", status, delay)
        return src(url, **kw)

    st, calls = poll(src, 180, refused)
    assert calls[-1] == "cs2-00" and len(calls) == 3
    assert st["backoff_until"] == st["next_at"] == NOW+180+expected
    assert health(181)["state"] == ("refused" if status == 403 else "backoff")
    assert not bp.offers("dabble", now=NOW+181)
    src.err = None
    assert poll(src, 179+expected)[1] == []
    assert len(poll(src, 180+expected)[1]) == 1
    assert src.calls[-1][0].endswith("/competitions/active/")


def test_exhausted_hour_does_not_refresh_a_quote(monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_REQ_PER_H", "1")
    src = Slate(per_sport=3)
    recover(src)
    for offset in (180, 360, 540):
        st, calls = poll(src, offset)
        assert calls == [] and st["at"] is None and health(offset)["state"] == "starting"
    assert health(541)["requests_last_hour"] == 1


def test_switch_restores_previous_ramp(monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_RECOVERY_1228", "0")
    src = Slate(per_sport=2)
    recover(src)
    st, calls = poll(src, 180)
    assert calls == ["sport-fixtures"] * 3 and st["lists_owed"] == ["nfl"]
    assert st["at"] == NOW+180 and not st["offers"]


def test_pending_sport_and_earlier_empty_detail_do_not_count_as_a_clear():
    src = Slate(per_sport=1)
    detail = json.loads(src.details["cs2-00"])
    detail["data"].update(markets=[], prices=[], playerProps=[])
    src.details["cs2-00"] = json.dumps(detail).encode()
    recover(src)
    st, calls = poll(src, 180)
    assert calls[-1] == "cs2-00" and st["at"] is None and health(181)["state"] == "starting"
    st, calls = poll(src, 360)
    assert calls[:2] == ["sport-fixtures"] * 2 and st["at"] == NOW + 360
    assert health(361)["state"] == "ok"


def test_a_changed_competition_cannot_reuse_the_previous_list():
    src = Slate(per_sport=1)
    st, _ = poll(src, -360)
    original = bp.offers("dabble", "cs2", NOW-359)
    assert original
    src.err = bp.FetchError("HTTP 429", 429, 180)
    st, _ = poll(src, -180)
    assert st["probe"]
    src.err = None
    doc = json.loads(src.comp_doc)
    doc["data"]["activeCompetitions"] = [dict(doc["data"]["activeCompetitions"][0], id="new")]
    src.comp_doc = json.dumps(doc).encode()
    src.etags = False
    st, calls = poll(src, 0)
    assert len(calls) == 1 and health(1)["state"] == "starting"
    st, calls = poll(src, 180)
    assert calls == [] and st["at"] == NOW-360
    assert bp.offers("dabble", "cs2", NOW+181) == original
    assert not bp.offers("dabble", "cs2", NOW+540)


def test_confirmed_unchanged_details_can_finish_recovery():
    src = Slate(per_sport=1)
    st, _ = poll(src, -360)
    src.err = bp.FetchError("HTTP 429", 429, 180)
    st, _ = poll(src, -180)
    assert st["probe"]
    src.err = None
    st, calls = poll(src, 0)
    assert len(calls) == 1 and st["at"] == NOW-360
    st, calls = poll(src, 180)
    assert 0 < len(calls) <= 3 and all(c != "sport-fixtures" for c in calls)
    assert st["not_modified"] >= 2 and health(181)["state"] == "ok"
    assert st["at"] == NOW+180 and st["failures"] == 0


def test_one_request_cap_eventually_reaches_a_detail_without_a_burst(monkeypatch):
    monkeypatch.setenv("SCOUT_DABBLE_REQ_PER_POLL", "1")
    src = Slate(per_sport=2)
    recover(src)
    for offset in range(180, 1801, 180):
        st, calls = poll(src, offset)
        assert len(calls) <= 1
        if health(offset)["state"] == "ok":
            assert st["offers"]
            break
        assert st["at"] is None and health(offset)["state"] == "starting"
    else:
        pytest.fail("Deferred lists prevented detail verification")
