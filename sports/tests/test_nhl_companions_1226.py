"""A tight quote deadline need not waste the verified split next to a regular skater."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_period
from sports.new_sports import member_research as mr
from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_priority_1226 import ASOF, AT, NEXT, _entry, enabled  # noqa: F401


@pytest.fixture
def replay(tmp_path, monkeypatch):
    path = tmp_path / "nhl"
    (path / "splits").mkdir(parents=True)
    for folder in (path, path / "splits"):
        (folder / "history.db").touch()
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    roster = [dict(sport="nhl", name=f"Player {i}", id=f"nhl:nhl:{i}", team_id=1,
                   observed_at=AT, role="D") for i in range(4, 152)]
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([event], roster))
    monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226", "1")
    base, split = details()
    full = [_entry(i, stat) for i in range(4,152) for stat in ("goals", "assists", "shots_on_goal")]
    full.insert(0, _entry(4, "power_play_points"))
    late = [_entry(4, stat, period=True) for stat in ("goals", "assists", "points", "shots_on_goal")]

    def run(switch=True, *, delay=.025, change=None, blank=False, mismatch=False, room=1_000_000):
        monkeypatch.setenv("SPORTS_NHL_PP_COMPANIONS_1226", "1" if switch else "0")
        data = deepcopy([*late, *full])
        seen, metrics = [], {}
        now = [0.]
        monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda:now[0]))
        for row in data[:4]:
            row["offer"].update(change or {})
            if mismatch:
                row["link"] = {"player_id":"nhl:nhl:98765"}
        def read(filename, sport, pid, cap, *, as_of):
            assert cap == 40 and as_of == ASOF
            now[0] += delay
            detail = filename.parent.name == "splits"
            seen.append((pid, detail))
            if pid != "nhl:nhl:4" or (detail and blank):
                return []
            return split if detail else base
        total = mr._attach(path, "nhl", data, ASOF, room, 3, read, metrics=metrics, nhl_prices=True)
        assert total == sum(bool(r.get("research_log")) for r in data)
        return data, seen, metrics
    return run


def test_tight_clock_original_reads_and_full_games_identical(replay):
    old, calls, old_stats = replay(False)
    fresh, used, stats = replay()
    all_rows, _, _ = replay(False, delay=0)
    assert old_stats.get("nhl_1p_attempted",0) == 0
    assert fresh[4:] == old[4:] and calls == used
    assert stats["nhl_1p_warm"] == stats["nhl_1p_attempted"] == 4
    assert old_stats["history_time_deferred"] == stats["history_time_deferred"] + 4
    assert fresh[:4] == all_rows[:4]
    for row in fresh[:4]:
        assert "forecast" not in row and "point" not in row["research_log"]
        assert nhl_period.checked(row["offer"], row["research_log"], ASOF)


@pytest.mark.parametrize("fail", [
    dict(blank=True), dict(mismatch=True), dict(room=100_000),
    dict(change={"opponent":"NNN", "teams":["AAA","NNN"]}),
    dict(change={"role":"G"}), dict(change={"player_id":"not_a_valid_id"}),
    dict(change={"start":AT}), dict(change={"player":"Unknown Skater"}),
])
def test_hint_never_supplies_missing_proof_or_additional_reads(replay,fail):
    before, calls, _ = replay(False, **fail)
    current, seen, stats = replay(**fail)
    assert calls == seen and current == before
    assert not stats.get("nhl_1p_warm")
    assert all(not r.get("research_log") for r in current[:4])


def test_no_double_counting_with_surplus_time(replay):
    before, _, base = replay(False,delay=0)
    current, _, stats = replay(delay=0)
    assert before == current and stats["nhl_1p_attempted"] == base["nhl_1p_attempted"] == 4
    assert not stats.get("history_time_deferred")
