"""An identical successful poll is not another CS2 board. All genuine changes still supersede this build."""
from copy import deepcopy
from datetime import datetime, timezone
import time

import pytest

import server
import workspace_api as api
from tests.test_generate_overlap_1226 import env, mixed, nba, picks, race  # noqa: F401
from tests.workspace_fixture import default_rows


def _poller(monkeypatch):
    rows = default_rows()
    at = time.time()
    cut = dict(gen=0, at=0, body=None, index={}, props={}, last={}, feeds={})
    monkeypatch.setattr(api, "_SNAP", cut)

    def read(book):
        return dict(version="fixture", updated=at, error=None,
                    rows=deepcopy([r for r in rows if r["book"] == book]))

    monkeypatch.setattr(server, "graded_board", read)
    assert api._build(server)[0] == 200
    return cut, rows


@pytest.mark.parametrize("stage", ["search", "log"])
def test_real_repeated_poll_keeps_board_backed_mixed_batch(race, monkeypatch, stage):
    app, _, seen = race
    cut, _ = _poller(monkeypatch)
    # The shared fixture injects its own synthetic CS2 snapshot. Use the
    # actual publication here, with its league peers independently graded.
    generated = api._slip_pool

    def pool(srv, sport, table, at, stages, sources):
        if sport != "cs2":
            return generated(srv, sport, table, at, stages, sources)
        seen["read"].append(sport)
        sources[sport] = dict(cut, _selection=(api.grade_every.mark(sport) if api.gen_sports.board_on() else "off",
                                                api._gen_feeds(cut), api.sq.source_holds_on()))
        at[sport] = api._iso(cut["at"])
        return [], {}

    monkeypatch.setattr(api, "_slip_pool", pool)
    seen["native"] = False
    before = dict(cut)
    if stage == "search":
        seen["during"] = lambda: api._build(server)
    else:
        original = api._log_generated

        def logged(*args, **kwargs):
            original(*args, **kwargs)
            api._build(server)

        monkeypatch.setattr(api, "_log_generated", logged)
    status, reply = mixed(app, slips=8, picks=3)
    assert status == 200 and len(reply["slips"]) == 8 and len(picks(reply)) == 24
    assert any(not l["model_staked"] for l in picks(seen["search"][0]))
    assert cut["gen"] == before["gen"] and cut["index"] is before["index"] and cut["at"] >= before["at"]
    assert mixed(app, slips=8, picks=3) == (status, reply)
    assert len(seen["log"]) == len(seen["search"]) == 1


@pytest.mark.parametrize("change", ["private", "price", "clock", "expiry", "hold", "ua", "feeds", "order", "cards"])
def test_cs2_publication_identity_requires_all_evidence(monkeypatch, change):
    cut, rows = _poller(monkeypatch)
    before = dict(cut)
    if change == "private":
        rows[0]["private_decision"] = "corrected"
    elif change == "price":
        rows[0]["line"] += 1
    elif change == "clock":
        cut["at"] = time.time() + 15
    elif change == "expiry":
        cut["at"] = time.time() - api.SNAP_MAX_AGE_S
    elif change == "hold":
        cut["held_stats"] = 15
    elif change == "ua":
        cut["ua"] = "changed"
    elif change == "feeds":
        cut["feeds"]["underdog"]["state"] = "stale"
    elif change == "order":
        cut["index"] = dict(reversed(list(cut["index"].items())))
    elif change == "cards":
        cut["research_cards"] = {"changed": True}
    api._build(server)
    assert cut["gen"] == before["gen"] + 1 and cut["index"] is not before["index"]
    if change == "private":
        assert cut["body"] is before["body"]


def test_same_cs2_receipt_keeps_its_original_age_limit(monkeypatch):
    cut, _ = _poller(monkeypatch)
    monkeypatch.setenv("AUTOBUILD_POOL_AGE_MORE", "1")
    cut["at"] = time.time() - api.SNAP_MAX_AGE_S + 5
    original = cut["at"]
    body = api._gen_batch({"slips": []}, ("cs2",), {"cs2": dict(cut)})
    api._build(server)
    assert cut["at"] > original and api._gen_current(body, ("cs2",))

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(original + api.SNAP_MAX_AGE_S + .1, tz)
    monkeypatch.setattr(api, "datetime", Later)
    assert not api._gen_current(body, ("cs2",))
