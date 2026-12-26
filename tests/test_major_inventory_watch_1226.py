"""Monitor the existing admin report. Never request or log a provider response."""
import json

import pytest

import site_watch as sw

NOW, M = 1800000000, sw.M
PP, UD = "prizepicks", "underdog"


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SCOUT_MAJOR_INVENTORY_WATCH", "1")


def sample(now=NOW, lg="nba", bk=PP, **changes):
    src = {"at": now - 10, "leagues": {"7": [lg.upper(), 5], "352": [lg.upper() + "1H", 2],
                                      "8": [lg.upper() + "A", 999]}} if bk == PP else {
        "at": now - 10, "state": "current", "lines": {lg.upper(): 7}}
    r = dict(at=src["at"], book=bk, sport=lg, source_rows=7, received=7, inactive=1, no_side=1, disabled=1,
             invalid=0, duplicate=0, truncated=0, expected=4, same=4, published=4, missing=0, changed=0,
             unexpected=0, incomplete=0, source_gap=0, state="ok", private_data="SECRET_PLAYER_AND_ID")
    r.update(changes)
    b = {"counts": {"events": 4, "markets": 150, "offers": 600},
         "freshness": {"snapshot": {"age_s": 2}, "source": {bk: {"offers": 8, "age_s": 5}}}}
    return {"scheduler": {"jobs": {}}, "scheduler_alive": True, "board_builds": {lg: b},
            "major_inventory_expected": [bk], bk + "_listed": src, "major_inventory": [r]}


def read(doc, mem=None, now=NOW, rid="nba_prizepicks"):
    return sw.read_sports_doc(doc, mem if mem is not None else {}, now, up=True)[rid]


@pytest.mark.parametrize("bk", [PP, UD])
@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_exact_same_slate_only(lg, bk):
    rid = lg + "_" + bk
    d = sample(lg=lg, bk=bk)
    assert read(d, rid=rid) == sw.Seen("good", 5)
    d["major_inventory"][0].update(state="partial", same=3, changed=1)
    s = read(d, rid=rid)
    assert s.level == "wrong" and s.still and "changed 1" in s.note
    assert "SECRET" not in s.note
    d["major_inventory"][0]["at"] -= 0.001
    assert read(d, rid=rid).level == "unknown"


@pytest.mark.parametrize("change", [
    dict(missing=1, same=3, published=3), dict(unexpected=2, published=6),
    dict(incomplete=1), dict(disabled=0, invalid=1), dict(no_side=0, duplicate=1),
    dict(inactive=0, truncated=1), dict(received=6, inactive=0, source_gap=1)])
def test_confirmed_discrepancy_even_if_the_board_has_nothing_to_show(change):
    d = sample(state="partial", **change)
    d.pop("board_builds")
    assert read(d).level == "wrong"


@pytest.mark.parametrize("failure", ["lost", "bad", "duplicate", "stuck", "wrong_count", "unknown", "empty", "inconsistent"])
def test_failed_verifications_age_across_new_fresh_provider_reads(failure):
    mem = {}
    def failed(now):
        d = sample(now)
        row = d["major_inventory"][0]
        if failure == "lost":
            d.pop("major_inventory")
        elif failure == "bad":
            row.update(missing=True, state="partial")
        elif failure == "duplicate":
            d["major_inventory"].append(row)
        elif failure == "stuck":
            row.update(at=NOW-11)
        elif failure == "wrong_count":
            d["prizepicks_listed"]["leagues"]["7"][1] += 1
        elif failure == "empty":
            d["major_inventory"] = []
        elif failure == "inconsistent":
            row.update(published=0)
        else:
            d["major_inventory"] = [{"book": PP, "state": "unknown"}]
        return read(d, mem, now)
    for dt, level in ((0, "unknown"), (5*M, "look"), (15*M, "wrong")):
        result = failed(NOW + dt)
        assert result.level == level and result.age_s == dt
        assert result.note == "Inventory verification unavailable"
    assert read(sample(NOW+20*M), mem, NOW+20*M).level == "good"
    assert failed(NOW+25*M).level == "unknown"


def test_old_or_future_sources_do_not_accuse_current_lines_or_clear_an_incident():
    mem = {}
    d = sample(state="partial", changed=1, same=3)
    for stamp in (NOW - 225, NOW + 1, "n/a", False):
        d["prizepicks_listed"]["at"] = d["major_inventory"][0]["at"] = stamp
        assert read(d, mem).level == "unknown"


def test_rollout_disablement_empty_slate_and_more_urgent_incident(monkeypatch):
    d = sample(state="partial", changed=1, same=3)
    expected = d.pop("major_inventory_expected")
    assert read(d).level == "good"
    d["major_inventory_expected"] = []
    assert read(d).level == "good"
    d["major_inventory_expected"] = expected
    monkeypatch.setenv("SCOUT_MAJOR_INVENTORY_WATCH", "0")
    assert read(d).level == "good"
    monkeypatch.setenv("SCOUT_MAJOR_INVENTORY_WATCH", "1")
    d["board_builds"]["nba"]["freshness"]["source"][PP]["age_s"] = 2 * sw.H
    assert read(d) == sw.Seen("wrong", 2 * sw.H)
    d = sample()
    d["prizepicks_listed"]["leagues"] = {}
    d["major_inventory"] = []
    assert read(d).level == "good"


def test_fixed_rule_delivery_recovery_and_parent_suppression(monkeypatch):
    state, rid, mem = sw.fresh_state(), "nba_prizepicks", {}
    def step(dt, parent=False, **changes):
        now = NOW + dt
        seen = read(sample(now, **changes), mem, now)
        updates = ({"sports_jobs": sw.Seen("wrong")} if parent else {})
        updates[rid] = seen
        state["looked_at"] = now
        return sw.update(state, updates, now)
    broken = dict(state="partial", same=3, changed=1)
    for parent in (True, False):
        state = sw.fresh_state()
        assert not step(0, parent, **broken)
        assert step(5*M, parent, **broken) == [("wrong", "sports_jobs" if parent else rid)]
    monkeypatch.setattr(sw, "_MEM", {"state":state})
    monkeypatch.setattr(sw, "enabled", lambda env=None:True)
    sw._publish()
    public = sw.public(now=NOW+5*M)
    assert [v["text"] for v in public["wrong"]] == [sw.BY_ID[rid].wrong]
    assert all(s not in json.dumps(public) for s in ("SECRET", "Inventory", "changed 1"))
    assert not step(10*M)
    assert not step(15*M, at=NOW) and state["open"][rid]["good"] is None
    assert not step(20*M)
    assert step(30*M) == [("over", rid)]
