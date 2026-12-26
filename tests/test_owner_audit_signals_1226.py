"""A completed audit can contain an urgent finding or incomplete evidence."""
import json

import pytest

import self_audit
import site_watch as sw
from tests.test_site_watch_1223 import T0, alone, watch
from tests.test_site_watch_outside_1223 import hub


def report(now=T0, *, cards=None, health=None, dota=0, clean=False, held=0):
    at = sw._iso(now)
    last = {"at": at, "clean": clean, "health": health or [], "cards": {"nfl": cards or {}},
            "sports": {"dota": {"counts": {"dota_fail": dota}}}}
    return {"enabled": True, "last_run_at": at, "last": last, "held": held,
            "history": [{"at": at, "held": held, "clean": clean, "unread": []}]}


def read(monkeypatch, data):
    monkeypatch.setattr(self_audit, "status", lambda: data)
    doc = sw._audit()
    assert "private" not in json.dumps(doc)
    return sw.read_audit(doc, T0)


@pytest.mark.parametrize("kind", ["ladder_leak", "outside_validated_population"])
def test_current_card_violations_reach_existing_owner_alarm(monkeypatch, kind):
    data = report(cards={kind: 1, "examples": [{"key": "private"}]}, held=2)
    seen = read(monkeypatch, data)
    assert seen.level == "wrong" and "1" in seen.note
    assert "private" not in seen.note


@pytest.mark.parametrize("details", [{"cards": {"failed": 2}}, {"cards": {"unread": 5}},
                                     {"dota": 1}, {"health": ["sports_job_failed:private"]},
                                     {"health": ["nfl_cards_unread"]}, {}])
def test_incomplete_or_unclean_results_stay_visible_without_paging(monkeypatch, details):
    result = read(monkeypatch, report(**details))
    assert result.level == "look" and result.note and "private" not in result.note


def test_expected_holds_disabled_checks_and_verified_empty_are_quiet(monkeypatch):
    for data in (report(held=3), report(clean=True), report(clean=True, cards={"no_ladder": 4})):
        assert read(monkeypatch, data).level == "good"
    assert read(monkeypatch, {"enabled": False, "overdue": True}) == sw.SWITCHED_OFF
    assert read(monkeypatch, {"enabled": True, "overdue": False}) == sw.UNKNOWN
    assert read(monkeypatch, report(held=25)).level == "wrong"


def test_never_finished_and_overdue_is_actionable(monkeypatch):
    assert read(monkeypatch, {"enabled": True, "last_run_at": None, "overdue": True}).level == "wrong"


def test_incomplete_status_and_unrelated_receipts_never_claim_success(monkeypatch):
    assert read(monkeypatch, {}).level == "unknown"
    data = report(cards={"ladder_leak": 5})
    data["last"]["at"] = sw._iso(T0 - 10800)
    assert read(monkeypatch, data).level == "look"
    data["last_run_at"] = sw._iso(T0 - 86400)
    assert read(monkeypatch, data).level == "wrong"


def test_only_the_fixed_alert_reaches_the_owner_and_a_complete_recheck_closes_it(monkeypatch, watch, hub):
    data = report(cards={"ladder_leak": 1, "examples": [{"key": "private-player-id"}]})
    monkeypatch.setattr(self_audit, "status", lambda: data)
    watch.broken = lambda f, t: f.update(audit=sw._audit())
    watch.look()
    assert not sw.public(now=watch.now)["wrong"]
    sw.reset()
    watch.look()
    hub.now, hub.doc = watch.now, sw.public(now=watch.now)
    assert [w["id"] for w in hub.doc["wrong"]] == ["self_check"]
    hub.look(wait=0)
    assert len(hub.mails) == 1 and hub.issues[0]["assignees"] == ["someone"]
    assert "private" not in json.dumps([hub.doc, hub.writes, sw.state()["seen"]["self_check"]])
    data.update(report(watch.now, cards={"unread": 2}))
    watch.look(4)
    assert sw.public(now=watch.now)["wrong"]
    data.update(report(watch.now, clean=True))
    watch.look(4)
    hub.now, hub.doc = watch.now, sw.public(now=watch.now)
    hub.look()
    assert not hub.titles() and len(hub.mails) == 1


def test_audit_status_outage_keeps_its_original_deadline_over_restarts(watch):
    watch.look()
    watch.broken = lambda f, t: f.update(audit=None)
    watch.now = T0 + 10 * 3600
    sw.reset()
    assert watch.look()["self_check"].level == "look"
    watch.now = T0 + 16 * 3600
    sw.reset()
    assert watch.look(2)["self_check"].level == "wrong"
    assert "self_check" in [w["id"] for w in sw.public(now=watch.now)["wrong"]]
    watch.broken = lambda f, t: f.update(audit={"on": False})
    assert watch.look()["self_check"] == sw.SWITCHED_OFF
    assert "self_check" not in sw.state()["mem"]["first"]


def test_unverified_cards_hold_existing_incidents_but_unrelated_job_warnings_do_not(monkeypatch):
    assert read(monkeypatch, report(health=["nfl_cards_unread"])).still
    assert read(monkeypatch, report(cards={"failed": 2})).still
    service = read(monkeypatch, report(health=["sports_job_failed:private"]))
    assert service.level == "look" and not service.still
