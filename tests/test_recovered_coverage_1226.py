"""Real site transitions and a fake outside reader. No GitHub or service requests."""
import json

import pytest

import site_watch as sw
from tests.test_site_watch_1223 import LOOK, alone, watch
from tests.test_site_watch_outside_1223 import hub, out

NBA, NHL, NFL = "coverage_nba", "coverage_nhl", "coverage_nfl"
TODAY = "2026-09-21"
TITLE = f"Recovered player data checks on {TODAY} UTC"


def episode(key=NBA, begin=1800, end=600, day=TODAY):
    return {"id": key, "confirmed_s": begin, "closed_s": end, "day": day}


def loss(facts, now):
    facts["coverage"]["nba"]["counts"].update(missing=1)


def read(watch, hub):
    hub.now, hub.doc = watch.now, sw.public(now=watch.now)
    hub.look(wait=0)
    return hub.doc


def test_confirmation_and_recovery_survive_restarts_between_polls(watch, hub, monkeypatch):
    monkeypatch.setattr(sw.time, "time", lambda: watch.now)
    watch.broken = loss
    watch.look()
    assert NBA in read(watch, hub)["watching"]
    sw.reset()
    watch.look()
    assert sw.public(now=watch.now)["wrong"][0]["id"] == NBA
    sw.reset()
    watch.broken = None
    watch.look()
    provisional = read(watch, hub)
    assert NBA in provisional["watching"] and not provisional["wrong"] and "recovered" not in provisional
    sw.reset()
    watch.look(2)
    assert not hub.issues
    sw.reset()
    public = read(watch, hub)
    assert public["recovered"] == [episode(begin=4 * LOOK, end=LOOK)]
    assert not public["wrong"] and not public["watching"] and public["state"] == "ok"
    assert not hub.titles() and hub.titles("closed") == [TITLE]
    ticket, = hub.issues
    assert ticket["assignees"] == ["someone"] and ticket["labels"] == ["site-watch"]
    assert "NBA player data" in ticket["body"] and "Wrong now" not in ticket["body"]
    assert "missing" not in ticket["body"] and out.MARK.search(ticket["body"]) is None
    assert out.load_issues() == []
    sw.reset()
    watch.look()
    read(watch, hub)
    assert len(hub.mails) == 1
    assert "recovered" not in sw.public(now=watch.now + sw.DAY)


def test_one_bad_read_does_not_create_a_recovery(watch, hub):
    watch.broken = loss
    watch.look()
    watch.broken = None
    watch.look(4)
    assert "recovered" not in read(watch, hub) and not hub.issues


def test_active_assignment_suppresses_historical_duplicate_during_and_after_recovery(watch, hub):
    watch.broken = loss
    watch.look(2)
    assert read(watch, hub)["wrong"]
    watch.broken = None
    watch.look()
    assert NBA in read(watch, hub)["watching"] and len(hub.titles()) == 1
    watch.look(2)
    assert read(watch, hub)["recovered"]
    watch.look(15)
    read(watch, hub)
    assert not hub.titles() and len(hub.mails) == 1


def test_removed_group_member_retains_delivery_receipt(hub):
    hub.doc = hub.inside({NBA: 300, NHL: 300, NFL: 300})
    hub.look(wait=1200)
    assert len(hub.issues) == 1
    hub.doc = hub.inside({NHL: 1500, NFL: 1500}, recovered=[episode(begin=1500, end=300)])
    hub.look()
    assert "NBA player data" not in hub.issues[0]["body"]
    hub.doc = hub.inside({NHL: 2100, NFL: 2100}, recovered=[episode(begin=2100, end=900)])
    hub.look()
    assert len(hub.mails) == len(hub.issues) == 1


@pytest.mark.parametrize("change", [{"age": 1201}, {"starting": True}, {"watching": [NBA]},
                                   {"ended": {NBA: "off"}}, {"ended": {NBA: "refused"}}, {"on": False}])
def test_no_history_on_unverified_or_held_site(hub, change):
    hub.doc = hub.inside(recovered=[episode()], **change)
    hub.look()
    assert not any(i["title"].startswith("Recovered") for i in hub.issues)


@pytest.mark.parametrize("rows", [None, {}, [None], [episode(begin=True)], [episode(end=-1)],
                                  [episode(end=0)], [episode(begin=86400)], [episode(begin=1100)],
                                  [episode("domain_down")], [episode([])], [episode("coverage_zz")],
                                  [episode(), episode()], [episode()] * 169, [episode(day="2026-12-26")]])
def test_only_credible_bounded_coverage_rows_are_accepted(hub, rows):
    hub.doc = hub.inside(recovered=rows)
    hub.look()
    assert not hub.issues


def test_current_recurrence_always_wins(hub):
    hub.doc = hub.inside({NBA: 300}, recovered=[episode()])
    hub.look()
    assert len(hub.issues) == 1 and hub.titles()[0].startswith("Wrong now")


def test_one_consolidated_receipt_no_supplied_words_or_private_data(hub):
    rows = [{**episode(k), "text": "secret member information"} for k in sw.COVERAGE_ROWS]
    hub.doc = hub.inside(recovered=rows)
    hub.look()
    issue, = hub.issues
    assert issue["state"] == "closed" and issue["body"].count("cleared at") == 14
    assert "secret" not in json.dumps([hub.writes, hub.said])
    hub.doc = hub.inside(recovered=[episode(k, 2400, 1200) for k in sw.COVERAGE_ROWS])
    hub.look(wait=3600)
    hub.doc = hub.inside(recovered=[episode(k, 6000, 4800) for k in sw.COVERAGE_ROWS])
    hub.look()
    assert len(hub.mails) == 1


def test_late_same_day_recovery_updates_closed_issue_once_without_notifying(hub):
    hub.doc = hub.inside(recovered=[episode()])
    hub.look()
    existing = hub.issues[0]["body"]
    hub.doc = hub.inside(recovered=[episode(begin=2400, end=1200), episode(NHL)])
    hub.look(wait=3000)
    updated = hub.issues[0]["body"]
    assert updated.startswith(existing) and "NHL player data" in updated
    assert not hub.titles() and len(hub.mails) == 1 and not hub.comments
    writes = len(hub.writes)
    hub.doc = hub.inside(recovered=[episode(begin=5400, end=4200), episode(NHL, 4800, 3600)])
    hub.look()
    assert len(hub.mails) == 1 and len(hub.writes) == writes


def test_lost_post_or_close_reply_retries_closure_without_duplicate(hub, monkeypatch):
    def lost_reply(method, path, body=None):
        result = hub.req(method, path, body)
        return (0, {}) if method == "POST" and path == "/issues" else result

    hub.doc = hub.inside(recovered=[episode()])
    with monkeypatch.context() as m:
        m.setattr(out.gh, "_req", lost_reply)
        hub.look(ends=1, wait=0)
    assert hub.titles() == [TITLE]
    hub.fail["PATCH /issues/#"] = 500
    hub.look(ends=1, wait=0)
    hub.fail.clear()
    hub.look()
    assert len(hub.mails) == 1 and not hub.titles()


def test_recurrence_keeps_both_intervals_through_failed_active_delivery(watch, hub, monkeypatch):
    monkeypatch.setattr(sw.time, "time", lambda: watch.now)
    for recovery in (3, 13):
        watch.broken = loss
        watch.look(2)
        watch.broken = None
        watch.look(recovery)
        sw.reset()
    hub.now = watch.now
    hub.doc = sw.public(now=watch.now)
    assert len(hub.doc["recovered"]) == 2
    hub.doc["wrong"] = hub.inside({NHL: 300})["wrong"]
    hub.fail["POST /issues"] = 500
    hub.look(ends=1, wait=0)
    assert not hub.issues
    sw.reset()
    assert len(sw.public(now=watch.now)["recovered"]) == 2
    hub.fail.clear()
    hub.look()
    assert len(hub.titles()) == 1 and hub.titles("closed") == [TITLE]
    assert hub.issues[1]["body"].count("NBA player data") == 2


def test_two_days_are_distinct_and_rolling_clocks_do_not_move_a_digest(hub):
    hub.now -= hub.now % 86400 - 1200
    previous = "2026-09-20"
    hub.doc = hub.inside(recovered=[episode(begin=3000, end=1201, day=previous), episode(NHL)])
    hub.look()
    assert len(hub.issues) == 2 and not hub.titles()
    assert previous in hub.issues[0]["title"] and TODAY in hub.issues[1]["title"]
    hub.now += 4
    hub.doc = hub.inside(recovered=[episode(begin=3600, end=1801, day=previous),
                                    episode(NHL, 2400, 1200), episode(NFL, 4200, 2400, previous)])
    hub.look()
    assert len(hub.mails) == 2 and "NFL player data" in hub.issues[0]["body"]
    assert "NFL player data" not in hub.issues[1]["body"]


def test_partial_update_failure_retains_all_evidence_and_retries_only_body(hub):
    hub.doc = hub.inside(recovered=[episode()])
    hub.look()
    body = hub.issues[0]["body"]
    hub.doc = hub.inside(recovered=[episode(begin=2400, end=1200), episode(NHL)])
    hub.fail["PATCH /issues/#"] = 403
    hub.look(ends=1, wait=0)
    assert hub.issues[0]["body"] == body
    hub.fail.clear()
    hub.look()
    assert len(hub.mails) == 1 and not hub.titles() and not hub.comments
    assert hub.issues[0]["body"].startswith(body) and "NHL player data" in hub.issues[0]["body"]


def test_manual_edits_are_neither_overwritten_nor_copied_and_duplicates_block_updates(hub):
    hub.doc = hub.inside(recovered=[episode()])
    hub.look()
    original = hub.issues[0]["body"]
    hub.issues[0]["body"] += "\nprivate note"
    writes = len(hub.writes)
    hub.doc = hub.inside(recovered=[episode(NHL)])
    hub.look(ends=1, wait=0)
    assert "private note" not in hub.said and len(hub.writes) == writes
    hub.issues[0]["body"] = original
    hub.issues.append({**hub.issues[0], "number": 2})
    hub.look(ends=1, wait=0)
    assert len(hub.writes) == writes


def test_previous_or_malformed_site_records_cannot_manufacture_digest(watch):
    watch.look()
    saved = sw.state()
    saved["mem"]["coverage_recovered"] = {
        NBA: [["corrupt"], [1, 2], [True, False], [watch.now - 600, watch.now + 1]],
        NHL: [watch.now - 900, watch.now - 300],
        "coverage_random": [[watch.now - 900, watch.now - 300]],
    }
    sw.save()
    sw.reset()
    assert "recovered" not in sw.public(now=watch.now)


def test_old_site_and_anonymous_issue_remain_untouched(hub):
    hub.look()
    assert not hub.issues
    hub.doc = hub.inside(recovered=[episode()])
    hub.look()
    hub.issues[0].update(user={"login": "person"}, state="open")
    hub.doc = hub.inside()
    writes = len(hub.writes)
    hub.look()
    assert hub.titles() == [TITLE] and len(hub.writes) == writes


def test_group_records_every_already_delivered_recurrence_for_the_day(hub):
    hub.doc = hub.inside({NBA: 300, NHL: 300, NFL: 300})
    hub.look(wait=1200)
    hub.doc = hub.inside({NHL: 1500, NFL: 1500}, recovered=[episode(begin=1500, end=300)])
    hub.look(wait=1200)
    hub.doc = hub.inside({NHL: 2700, NFL: 2700, NBA: 300, "coverage_soccer": 300, "coverage_tennis": 300})
    hub.look(wait=4200)
    hub.doc = hub.inside({NHL: 6900, NFL: 6900}, recovered=[episode(begin=6900, end=5700), episode(begin=4500, end=300)])
    hub.look()
    hub.doc = hub.inside({NHL: 7500, NFL: 7500}, recovered=[episode(begin=7500, end=6300), episode(begin=5100, end=900)])
    hub.look()
    assert len(hub.issues) == 1 and len(hub.mails) == 2 and not hub.titles("closed")


@pytest.mark.parametrize("recent", [False, True])
def test_full_page_only_blocks_delivery_when_recent_receipts_might_be_hidden(hub, recent):
    date = hub.inside()["looked_at"] if recent else "2001-01-01T00:00:00Z"
    hub.issues.extend({"number": n + 1, "user": {"login": "person"}, "updated_at": date, "state": "closed"}
                      for n in range(100))
    hub.doc = hub.inside(recovered=[episode()])
    hub.look(ends=int(recent))
    assert len(hub.mails) == (0 if recent else 1)


def test_unassigned_current_delivery_does_not_trigger_recovery_or_erase_proof(hub):
    hub.doc = hub.inside({NBA: 300})
    hub.look(wait=1200)
    hub.issues[0]["assignees"] = []
    body = hub.issues[0]["body"]
    hub.doc = hub.inside(recovered=[episode(begin=1500, end=300)])
    hub.look(ends=1, wait=0)
    assert len(hub.mails) == 1 and hub.issues[0]["body"] == body
    hub.issues[0]["assignees"] = ["someone"]
    hub.look()
    assert len(hub.mails) == 1 and not hub.titles()


def test_silent_assignment_failure_never_passes_as_delivery(hub, monkeypatch):
    def unassigned(method, path, body=None):
        if method == "POST" and path == "/issues":
            body = {**body, "assignees": []}
        return hub.req(method, path, body)

    hub.doc = hub.inside(recovered=[episode()])
    monkeypatch.setattr(out.gh, "_req", unassigned)
    hub.look(ends=1, wait=0)
    hub.look(ends=1, wait=0)
    assert "owner assignment" in hub.said and len(hub.mails) == 1
    hub.issues[0]["assignees"] = ["someone"]
    hub.look()
    assert not hub.titles() and len(hub.mails) == 1


def test_no_unassigned_fallback_or_extra_retries(hub, monkeypatch):
    hub.doc = hub.inside(recovered=[episode()])
    with monkeypatch.context() as m:
        m.delenv("GITHUB_REPOSITORY_OWNER")
        hub.look(ends=1, wait=0)
    hub.fail["POST /issues"] = 422
    hub.look(ends=1, wait=0)
    assert not hub.mails
    hub.fail.clear()
    hub.look()
    assert len(hub.mails) == 1 and not hub.titles()
