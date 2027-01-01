"""Operator list renewal failures in the member UI. All requests stay local."""
import json
import re

import pytest

import workspace_desk_slates as slates
from tests.test_dfs_dual_0101_browser import REFRESH, SLOTS, assert_lineup, local, publish, settle
from tests.test_upgrade_browser import env  # noqa: F401

SALARY = re.compile(r"/api/upgrade/desk\?[^#]*desk_mode=slate(?:&|$)")
SAVE = "[data-desk=save-csv]"
ACTIONS = SAVE + ",[data-desk=copy],.pgd-imported,.pgd-dfs-overview.is-slate," + SLOTS


def pin_first(p):
    slot = p.locator(SLOTS).first.get_attribute("data-key")
    pin = p.locator(f'.pgd-pin-actions [data-desk=lock][data-key="{slot}"]')
    pin.click()
    assert pin.get_attribute("aria-pressed") == "true"
    p.locator("[data-desk=solve]:visible:enabled").first.click()
    p.locator(SAVE).wait_for(state="attached")
    return pin


def fault(p, status):
    def fail(route):
        assert route.request.method == "GET"
        if status == "drop":
            return route.abort("connectionreset")
        return route.fulfill(status=status, body="unavailable", content_type="text/plain")
    p.route(SALARY, fail)
    check = lambda r: bool(SALARY.search(r.url))
    event = (p.expect_event("requestfailed", predicate=check) if status == "drop"
             else p.expect_response(lambda r: check(r) and r.status == status))
    with event:
        p.locator(REFRESH).click()
    settle(p)


@pytest.mark.parametrize("engine,width,status", [("chromium",1340,"drop"), ("webkit",320,500)])
def test_temporary_failure_keeps_verified_lineup_until_positive_withdrawal(tmp_path,env,monkeypatch,engine,width,status):
    board = publish(tmp_path, monkeypatch, "ok")
    with local(env,monkeypatch,engine,width,board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        pin = pin_first(p) if width >= 600 else None
        before = p.locator(SLOTS).evaluate_all("a=>a.map(b=>b.dataset.key)")
        fault(p,status)
        assert p.locator(SLOTS).evaluate_all("a=>a.map(b=>b.dataset.key)") == before
        assert_lineup(p, "draftkings", 8)
        assert not pin or pin.get_attribute("aria-pressed") == "true"
        assert "contest changed" not in p.locator(".pgd").inner_text().lower()
        p.unroute(SALARY)
        (tmp_path/"nba-draftkings.csv").replace(tmp_path/"removed.csv")
        (tmp_path/"nba-fanduel.csv").replace(tmp_path/"removed-fd.csv")
        with p.expect_response(lambda r:SALARY.search(r.url) and r.status==200,timeout=19000) as reply:
            p.locator(REFRESH).click()
        assert reply.value.json().get("available") is False
        p.locator(SAVE).wait_for(state="detached")
        assert not p.locator(SLOTS).count()
        assert not any(method=="POST" and path.endswith("/desk") for method,path,*_ in requests)


def test_unverified_contest_hides_exports_then_recovers_same_lock(tmp_path,env,monkeypatch):
    board = publish(tmp_path,monkeypatch,"ok")
    original = slates.read
    def brief(sport,site,now,*,encoded=False):
        answer = original(sport,site,now)
        if answer.get("available"):
            answer["until"] = answer["now"]+6500
            if encoded:
                return json.dumps(answer).encode()
        return answer
    monkeypatch.setattr(slates,"read",brief)
    with local(env,monkeypatch,"chromium",1340,board) as (p,requests):
        assert_lineup(p, "draftkings", 8)
        pin = pin_first(p)
        fault(p,523)
        assert pin.get_attribute("aria-pressed") == "true"
        p.locator(SAVE).wait_for(state="detached",timeout=10000)
        assert not p.locator(ACTIONS).count()
        # The independent board projection uses no file, salary or stale ID.
        assert "No salary cap" in p.locator(".pgq-title").inner_text()
        assert "selections are saved" in p.locator(".pgd").inner_text().lower()
        monkeypatch.setattr(slates,"read",original)
        p.unroute(SALARY)
        with p.expect_response(lambda r:SALARY.search(r.url) and r.status==200,timeout=23000):
            p.locator(REFRESH).click()
        pin.wait_for(state="attached")
        assert pin.get_attribute("aria-pressed") == "true"
        assert "contest changed" not in p.locator(".pgd").inner_text().lower()
        assert not any(method=="POST" and path.endswith("/desk") for method,path,*_ in requests)
