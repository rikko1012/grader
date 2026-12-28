"""Real soccer roster, prior game ledger and current provider ladder under a restricted job budget."""
import json
from copy import deepcopy
from datetime import timedelta, datetime
from types import SimpleNamespace

from sports import expansion_history as history
from sports import expansion_ladder as ladder
from sports import expansion_research as research
from sports import soccer_ladder_history as front
from sports.tests.test_soccer_front_history_1228 import RNOW, NOW, rung, slate


def test_visible_supplement_never_implies_a_completed_regular_fact_sheet(slate, monkeypatch):
    root, fields, _, board = slate
    k = research.key(fields)
    # Prime the regular sheet. Since the new market was absent, it cannot have any prior sheet.
    source = board["sources"].pop("prizepicks")
    research.publish("soccer", results_at=RNOW)
    board["sources"]["prizepicks"] = source
    original = history.research_stats
    queries = []
    def spy(*args, **kwargs):
        queries.append(args[2])
        return original(*args, **kwargs)
    monkeypatch.setattr(history, "research_stats", spy)
    result = research.publish("soccer", results_at=RNOW)
    assert not queries
    assert result["ladder_with_history"] == 1
    doc = research.saved("soccer")
    assert k not in doc["players"] and "stats" not in doc["ladder_players"][k]
    ordinary = next(iter(doc["players"].values()))
    assert ordinary.get("stats")
    assert doc["ladder_players"][k]["games"]
    # A normal line at the same exact market later replaces the alternate.
    # Even on a budget miss it cannot acquire a partial primary fact sheet.
    active = dict(deepcopy(board["offers"][0]), stat=fields["stat"], label=fields["label"], offer_id="9")
    board["offers"].append(active)
    assert k not in research.attach("soccer", board)["research"]
    research.publish("soccer", results_at=RNOW, budget_s=0)
    assert k not in research.saved("soccer")["players"]
    research.publish("soccer", results_at=RNOW)
    assert queries and research.saved("soccer")["players"][k]["stats"]
    assert k not in research.saved("soccer").get("ladder_players", {})


def test_sidecar_uses_remaining_room_without_moving_regular_entries():
    players = {"c"*32: {"games":[{"value":1}], "stats":[123]}}
    side = {"a"*32: {"games":[{"value":4}], "checked_at":RNOW}, "b"*32: {"games":[{"value":3}]}}
    for left in (-1, 0, 10, 135, 2000):
        doc = dict(players=deepcopy(players), at=RNOW)
        size = len(json.dumps(doc, separators=(",", ":")))
        retained = front.store(doc, side, size+left)
        assert doc["players"] == players
        assert len(json.dumps(doc, separators=(",", ":"))) <= size + max(0,left)
        assert retained == doc.get("ladder_players", {})
        if left <= 10:
            assert not retained
        if left==135:
            assert len(retained) == 1
        if left>1000:
            assert retained == side


def test_exact_five_minute_refresh_is_optional_and_never_outlives_evidence(slate, monkeypatch):
    root, fields, _, board = slate
    key = research.key(fields)
    research.publish("soccer", results_at=RNOW)
    first = research.saved("soccer")["ladder_players"][key]
    assert first["checked_at"] == RNOW
    def clock(offset):
        when=(datetime.fromisoformat(RNOW)+timedelta(seconds=offset)).isoformat().replace("+00:00","Z")
        monkeypatch.setattr(research, "now_utc", lambda:when)
        doc = dict(sport="soccer", observed_at=when, groups=[[fields,[rung(fields)]]])
        board["sources"]["prizepicks"].update(checked_at=when, ladder=ladder._receipt(doc))
        board["built_at"] = when
        history.atomic_json(root/ladder.FILE,doc)
        return when
    clock(5)
    research.publish("soccer", results_at=RNOW)
    assert research.saved("soccer")["ladder_players"][key]["checked_at"] == RNOW
    clock(300)
    # The current ladder must be checked first. Exhaust the budget after
    # verification, before the first new local history read.
    with monkeypatch.context() as ctx:
        original = front.candidates
        tick = [1.]
        def checked(*args):
            pending = original(*args)
            tick[0] += 50.
            return pending
        ctx.setattr(front, "candidates", checked)
        ctx.setattr(research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
        research.publish("soccer", results_at=RNOW)
    assert research.saved("soccer")["ladder_players"][key]["checked_at"] == RNOW
    refreshed=clock(301)
    research.publish("soccer", results_at=RNOW)
    assert research.saved("soccer")["ladder_players"][key]["checked_at"] == refreshed
    clock(901)
    research.publish("soccer", results_at=RNOW,budget_s=0)
    data = research.attach("soccer",board)
    assert "alternate_history" not in json.loads(ladder.append(b"{}",root,"soccer",data,NOW+901))["pp_ladder"]
