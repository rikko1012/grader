"""Treat a stalled optional NHL lookup as a scheduling problem, never a new source."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_period
from sports.new_sports import member_research as mr, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_residency_1227 import _primary, _source
from sports.tests.test_nhl_window_1213 import AT as WINDOW, IDS, NOW, game
from sports.tests.test_pp_nhl_priority_1226 import ASOF, AT, NEXT, _entry, enabled  # noqa: F401


@pytest.mark.parametrize("case", ["exact", "clock", "stamp", "other", "inactive"])
def test_only_an_open_matching_snapshot_suggests_player_ids(tmp_path, monkeypatch, case):
    path = _source(tmp_path, monkeypatch)
    pages = _primary(path)
    if case == "stamp":
        store.append(path, [game(IDS[0], 0, 88, -1)])
    if case == "inactive":
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True)
        assert not read.resident_nhl(path, NOW)
        assert read(path, "nhl", IDS[0], 40, as_of=NOW) == store.history(path, "nhl", IDS[0], 40, as_of=NOW)
        clock = (WINDOW + timedelta(minutes=1)).isoformat() if case == "clock" else NOW
        db = path.parent / "splits" / path.name if case == "other" else path
        hints = read.resident_nhl(db, clock)
        assert set(hints) == (set(IDS) if case == "exact" else set())


def test_whole_player_moves_with_both_sources_and_only_unambiguous_aliases():
    players = [dict(id=f"nhl:nhl:{p}", name=f"Player {p}") for p in range(4, 9)]
    players.append(dict(players[-1], id="nhl:nhl:90"))
    plain, pp = _entry(4), _entry(4, "power_play_points")
    no_box, hot, ambiguous = _entry(5), _entry(6), _entry(8)
    late = _entry(4, period=True)
    rows = [no_box, plain, pp, ambiguous, hot, late]
    old = deepcopy(rows)
    aliases = {}
    mr._pp_order_hint(rows, players, aliases=aliases)
    ids = {"nhl:nhl:4", "nhl:nhl:6", "nhl:nhl:8"}
    assert mr._pp_resident_first(rows, aliases, ids, set()) == [hot, no_box, plain, pp, ambiguous, late]
    assert mr._pp_resident_first(rows, aliases, ids, ids) == [plain, pp, hot, no_box, ambiguous, late]
    assert rows == old
    for guard in (dict(plain, forecast={}), _entry(7, platform="underdog")):
        mixed = rows + [guard]
        assert mr._pp_resident_first(mixed, aliases, ids, ids) == mixed


@pytest.fixture
def pressure(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    (root / "splits").mkdir(parents=True)
    for folder in (root, root / "splits"):
        (folder / "history.db").touch()
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    players = [dict(sport="nhl", name=f"Player {i}", id=f"nhl:nhl:{i}", team_id=1,
                    observed_at=AT, role="D") for i in range(4, 155)]
    monkeypatch.setattr(mr.discover, "load", lambda *a: ([event], players))
    for flag in ("SHARED_PAGES", "PP_BATCH", "PP_COMPANIONS"):
        monkeypatch.setenv(f"SPORTS_NHL_{flag}_1226", "1")
    boxes, facts = details()
    cold = [_entry(i, stat) for i in range(5, 155) for stat in ("goals", "assists", "shots_on_goal")]
    hot = [_entry(4, "power_play_points", player_id="nhl:prizepicks:19000"),
           _entry(4, player_id="nhl:prizepicks:19000"), _entry(4, period=True)]

    def run(switch=True, *, delay=.055, elapsed=241, filled=0, room=3_000_000, fault=None):
        monkeypatch.setenv("SPORTS_NHL_PP_RESIDENT_1227", str(int(switch)))
        now, reads, hints, stats = [0.0], [], [], {}
        data = deepcopy(cold + hot)
        if fault == "identity":
            for r in data[-3:]:
                r["link"] = {"player_id": "nhl:nhl:331"}
        if fault == "event":
            for r in data[-3:]:
                r["offer"].update(opponent="XXX", teams=["AAA", "XXX"])
        monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: now[0]))

        def read(path, sport, pid, limit, *, as_of):
            assert as_of == ASOF and limit == 40
            detail = path.parent.name == "splits"
            reads.append((pid, detail))
            if len(reads) == 1:
                stats.update(nhl_bulk_ms=elapsed, nhl_bulk_players=filled)
                now[0] += elapsed / 1000
            if pid != "nhl:nhl:4":
                now[0] += delay
                return []
            return (facts if fault != "missing" else []) if detail else boxes

        def resident(path, clock):
            assert clock == ASOF
            hints.append(path)
            return {"nhl:nhl:4"}

        read.plan_nhl = lambda *a: None
        read.resident_nhl = resident
        n = mr._attach(root, "nhl", data, ASOF, room, 3, read, metrics=stats, nhl_prices=True)
        assert n == sum("research_log" in r for r in data)
        assert [r["offer"]["player_id"] for r in data] == [r["offer"]["player_id"] for r in cold + hot]
        assert all("forecast" not in r for r in data)
        return data, reads, hints
    return run


def test_stalled_batch_reaches_pages_that_were_stranded(pressure):
    old, prior, _ = pressure(False)
    new, visits, hints = pressure()
    full, _, _ = pressure(False, delay=0)
    assert not any("research_log" in r for r in old)
    assert len(hints) == 2
    assert new == full and all("research_log" in row for row in new[-3:])
    assert nhl_period.checked(new[-1]["offer"], new[-1]["research_log"], ASOF)
    assert [r for r in visits if r[0] != "nhl:nhl:4"] == prior
    assert sum(pid == "nhl:nhl:4" for pid, _ in visits) == 2


@pytest.mark.parametrize("override", [dict(elapsed=10, delay=.001), dict(filled=8, delay=.001), dict(room=100_000)])
def test_ordinary_pass_is_unchanged(pressure, override):
    old, prior, _ = pressure(False, **override)
    new, visits, hints = pressure(**override)
    assert not hints and visits == prior and new == old


@pytest.mark.parametrize("fault", ["identity", "event", "missing"])
def test_residency_never_proves_an_offer(pressure, fault):
    data, _, _ = pressure(fault=fault)
    assert not data[-1].get("research_log") and not data[-3].get("research_log")
    if fault != "missing":
        assert not any("research_log" in r for r in data)
