"""A repriced UD offer may observe an existing sibling read during a productive turn."""
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research as research, nhl_pending, member
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, facts


def _observe(tmp_path, monkeypatch, *, lag=12., stop=18., cpu=0., enabled=True,
             balance=.08, small=False, after=0., changed=False):
    offer, receipt, events, players, boxes = facts()
    pending = nhl_pending.Pending(NOW)
    pending.stage(member.row_id("nhl", "underdog", offer["offer_id"]), offer, receipt)
    assert pending.n == 1
    pending.remaining = balance
    earlier = dict(offer, player="Skater 3", player_id=offer["player_id"].replace("aa000011", "aa000010"),
                   offer_id="before", revision="c"*64, label="Shots on Goal", stat="shots_on_goal")
    sibling = dict(offer, offer_id="b", revision="b"*64, label="Shots on Goal", stat="shots_on_goal")
    players.append(dict(players[0], name=earlier["player"], id="nhl:nhl:3"))
    if changed:
        players[0]["role"] = "R"
    rows = [{"offer": earlier}] + [
        {"offer": dict(sibling, offer_id=f"other{i}")} for i in range(2 if small else 23)]
    (tmp_path / "history.db").touch(exist_ok=True)
    monkeypatch.setattr(research.discover, "load", lambda *a: (events, players))
    monkeypatch.setenv("SPORTS_NHL_PENDING_TURN_1227", "1" if enabled else "0")
    clock = [100.]
    timer = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(nhl_pending, "time", timer)
    monkeypatch.setattr(research, "time", timer)
    monkeypatch.setattr(research, "process_time", lambda: cpu if clock[0] > 100 else 0.)
    calls = []

    def history(path, sport, pid, limit, *, as_of):
        assert sport == "nhl" and limit == 40 and as_of == ASOF
        calls.append(pid)
        if pid == "nhl:nhl:3":
            clock[0] += lag
        else:
            assert pid == "nhl:nhl:4"
            clock[0] += after
        return [dict(g, player_id=pid) for g in boxes]

    metrics = {}
    research._attach(tmp_path, "nhl", rows, ASOF, 1000000, 26., history,
                     metrics=metrics, form_deadline=100.+stop, pending_hockey=pending)
    doc = {"rows": [], "counts": {}}
    pending.publish(doc, 100, 50000)
    assert pending.remaining <= balance
    return doc["rows"], rows, calls, metrics


def test_productive_sibling_pass_can_attach_history_only_once(tmp_path, monkeypatch):
    old, before, ids, _ = _observe(tmp_path, monkeypatch, enabled=False)
    got, after, seen, counts = _observe(tmp_path, monkeypatch)
    assert not old and len(got) == 1 and counts["history_wait_rechecked"] > 0
    assert before == after and seen == ids == ["nhl:nhl:3", "nhl:nhl:4"]
    log = got[0]
    assert set(log) == {"row_id", "no_forecast", "offer", "quote", "research_log"}
    assert log["quote"]["missing_reason"] == "refresh_pending"
    assert log["offer"]["line"] == .5 and log["offer"]["revision"] == "f"*64
    assert log["research_log"]["games"][0][3] == 1
    assert log["research_log"]["history_at"] == ASOF
    assert counts.get("nhl_pending_turn") == 1


@pytest.mark.parametrize("knobs", [
    {"lag":17.}, {"stop":12.}, {"cpu":11.}, {"balance":0.}, {"small":True},
    {"after":5.}, {"after":4.98}, {"cpu":10.95}, {"changed":True}, {"lag":16.99}])
def test_waiting_never_borrows_a_fresh_budget_or_another_proof(tmp_path, monkeypatch, knobs):
    rows, _, ids, metrics = _observe(tmp_path, monkeypatch, **knobs)
    assert not rows and not metrics.get("nhl_pending_turn")
    assert ids[0] == "nhl:nhl:3" and len(ids) <= 2

def test_ordinary_turn_preserves_existing_behavior(tmp_path, monkeypatch):
    old, before, ids, _ = _observe(tmp_path, monkeypatch, lag=.1, enabled=False)
    got, after, seen, counts = _observe(tmp_path, monkeypatch, lag=.1)
    assert old == got and len(got) == 1
    assert before == after and seen == ids
    assert "nhl_pending_turn" not in counts
