"""Coverage failures survive a web restart and need a verified owner on the outside issue."""
import json

import pytest

import site_watch as sw
from tests.test_site_watch_1223 import LOOK, alone, watch
from tests.test_site_watch_outside_1223 import hub, out

RID = "coverage_nba"


def unread(facts, now):
    facts["coverage"].pop("nba")


def test_unread_deadline_survives_restarts_and_waits_for_confirmation(watch):
    watch.broken = unread
    first = watch.now
    for tick in range(6):
        sw.reset()
        watch.up = 120
        reading = watch.look()[RID]
        assert sw.state()["mem"]["member_boards"]["nba"]["blind"] == first
        assert reading.level == ("unknown" if tick < 4 else "wrong")
        assert bool(sw.public(now=watch.now)["wrong"]) == (tick == 5)
    assert sw.public(now=watch.now)["wrong"][0]["id"] == RID
    assert sw.state()["open"][RID]["first"] == first + 4 * LOOK


def test_cold_unverified_board_cannot_close_existing_outside_issue(watch, hub):
    hub.doc = hub.inside({RID: 1200})
    hub.look()
    watch.broken = unread
    assert watch.look()[RID].level == "unknown"
    hub.doc = sw.public(now=watch.now)
    assert not hub.doc["wrong"] and RID in hub.doc["watching"]
    hub.look()
    assert len(hub.titles()) == 1
    watch.broken = None
    watch.look()
    hub.doc = sw.public(now=watch.now)
    hub.look()
    assert hub.titles() == []


def test_real_price_loss_is_private_and_survives_disk_reload_until_checked(watch):
    watch.broken = lambda f, now: f["coverage"]["nba"]["counts"].update(missing_prices=17)
    watch.look(2)
    sw.reset()
    assert sw.state()["mem"]["member_boards"]["nba"]["price_loss"]
    watch.broken = None
    assert watch.look()[RID].level == "unknown"
    public = sw.public(now=watch.now)
    assert public["wrong"][0]["id"] == RID
    assert "missing prices" not in json.dumps(public) and "price_loss" not in json.dumps(public)
    watch.broken = lambda f, now: f["coverage"]["nba"].update(price_checked=True)
    assert watch.look()[RID].level == "good"
    watch.look(3)
    assert not sw.public(now=watch.now)["wrong"]


def test_save_failure_is_visible_only_to_the_owner_then_clears(watch, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(sw, "save", lambda: False)
        watch.look()
    assert "not saved" in sw.status(now=watch.now)["last_error"]
    assert "not saved" not in json.dumps(sw.public(now=watch.now))
    watch.look()
    assert sw.status(now=watch.now)["last_error"] is None


def test_future_price_loss_is_still_due_after_the_normal_grace_period(watch):
    evidence = {"price_loss": watch.now + 86400}
    sw.state()["mem"]["member_boards"] = {"nba": evidence}
    assert watch.look()[RID].level == "unknown"
    assert evidence["price_loss"] == watch.now - LOOK
    sw.reset()
    assert watch.look(4)[RID].level == "wrong"


def test_grouped_issue_requires_the_same_owner_confirmation(hub):
    ids = ("coverage_nba", "coverage_nfl", "coverage_cs2")
    hub.doc = hub.inside(dict.fromkeys(ids, 1200))
    hub.look()
    assert len(hub.issues) == 1 and hub.issues[0]["assignees"] == ["someone"]
    hub.issues[0]["assignees"] = ["wrong-person"]
    hub.doc = hub.inside(dict.fromkeys(ids, 1800))
    hub.look(ends=1)
    assert "owner assignment" in hub.said and len(hub.issues) == 1 and not hub.comments
    hub.doc = hub.inside()
    hub.look()
    assert not hub.titles()


@pytest.mark.parametrize("returned", [{}, {"assignees": []}, {"assignees": [{"login": "someone-else"}]}])
def test_201_without_the_owner_is_not_a_delivery_receipt(hub, monkeypatch, returned):
    real = hub.req

    def masked(method, path, body=None):
        code, result = real(method, path, body)
        if path == "/issues" and method == "POST" and code == 201:
            hub.issues[0]["assignees"] = []
            return 201, returned
        return code, result

    monkeypatch.setattr(out.gh, "_req", masked)
    hub.doc = hub.inside({RID: 900})
    hub.look(ends=1)
    assert "owner assignment" in hub.said and "Told:" not in hub.said
    hub.doc = hub.inside({RID: 1500})  # same incident, ten minutes later
    hub.look(ends=1)
    assert "owner assignment" in hub.said
    assert len(hub.issues) == 1 and not hub.comments
    hub.issues[0]["assignees"] = ["Someone"]
    hub.doc = hub.inside({RID: 2100})
    hub.look()
    assert len(hub.issues) == 1 and not hub.comments
