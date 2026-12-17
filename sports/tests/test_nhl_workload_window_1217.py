"""Large hockey slates should not lose a valid estimate at the old two-second cutoff."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from sports.new_sports import member_rate


def slate(monkeypatch, sport="nhl", players=247, quotes=332, seconds=30.0,
          room=400_000, cost=0.017, fail=None):
    stat = "shots_on_goal" if sport == "nhl" else "rebounds"
    at = "2026-12-17T18:00:00Z"
    pending, seen = {}, []
    doc = dict(sport=sport, rows=[], counts={})
    now = [2.0]
    for i in range(quotes):
        key = str(i)
        pending[key] = (str(i % players), at, "game", "team", stat, "inputs")
        doc["rows"].append(dict(offer=dict(stat=stat, line=2.5),
                                forecast=dict(id=key, projection=2.1, grade=None)))
    original = deepcopy(doc["rows"])

    @contextmanager
    def history():
        def read(path, league, player, limit, *, as_of):
            assert league == sport and limit == 500 and as_of == at
            seen.append(player)
            now[0] += cost
            if player == fail:
                raise RuntimeError("incomplete history")
            return [player]

        yield read

    def estimate(f, data):
        assert data == [f["player_id"]]
        return {"candidate": 2.81, "evidence": {"games": 29, "history": data[0]}}

    monkeypatch.setattr(member_rate.store, "history_batch", history)
    monkeypatch.setattr(member_rate, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(member_rate.fitted, "candidate", estimate)
    monkeypatch.setattr(member_rate.contract, "seal", lambda r, p: r["forecast"]["id"])
    member_rate.attach(None, doc, pending, room, seconds)
    for row, source in zip(doc["rows"], original):
        assert {k: v for k, v in row.items() if k != "workload"} == source
        if "workload" in row:
            assert row["workload"][1] == source["forecast"]["id"]
    assert len(seen) == len(set(seen))
    return doc["counts"].get("workload", {}), seen


def test_large_nhl_window_delivers_the_tail_of_the_board(monkeypatch):
    monkeypatch.delenv("SPORTS_NHL_WORKLOAD_WINDOW_1217", raising=False)
    stats, seen = slate(monkeypatch)
    assert stats["display"] == stats["eligible"] == 332
    assert len(seen) == 247 and stats["errors"] == 0
    assert stats["ms"] == 4199


def test_operator_can_restore_original_window(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_WORKLOAD_WINDOW_1217", "0")
    stats, seen = slate(monkeypatch)
    assert len(seen) == 118 and stats["limited"] == 1
    assert stats["display"] < 332


def test_window_uses_only_spare_time_and_respects_byte_ceiling(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_WORKLOAD_WINDOW_1217", "1")
    stats, seen = slate(monkeypatch, seconds=1.55)
    assert 0 < len(seen) < 90 and stats["ms"] < 1550 and stats["limited"]
    assert slate(monkeypatch, room=511) == ({}, [])
    assert slate(monkeypatch, seconds=0.2) == ({}, [])


@pytest.mark.parametrize(("sport", "players"), [("cbb", 247), ("nhl", 32)])
def test_cbb_and_repeats_keep_the_original_limit(monkeypatch, sport, players):
    monkeypatch.setenv("SPORTS_NHL_WORKLOAD_WINDOW_1217", "1")
    stats, seen = slate(monkeypatch, sport=sport, players=players, cost=0.2)
    assert stats["limited"] and len(seen) <= 11


def test_even_huge_slates_stop_and_missing_data_does_not_leak(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_WORKLOAD_WINDOW_1217", "1")
    stats, seen = slate(monkeypatch, players=450, quotes=450, cost=0.05, fail="0")
    assert stats["limited"] and stats["ms"] <= 8051 and 160 <= len(seen) <= 161
    # One failed read, then one completed after the time limit. Neither may attach a total.
    assert stats["reads"] == len(seen) - 1
    assert stats["errors"] == 1 and stats["display"] == len(seen) - 2
