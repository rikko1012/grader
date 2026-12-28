"""The optional PP pass can prove finished games on a pinned WAL even if its file stamp changed."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research, nhl_pp_keep, nhl_sources, store
from sports.tests.test_nhl_pp_facts_1227 import db, publish  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import box_correction, files, logs, split_correction
from sports.tests.test_pp_nhl_period_research_1226 import NOW


@pytest.fixture(autouse=True)
def keep(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_PIN_1228", "1")


def commit_during_pin(monkeypatch, path, change):
    """Commit between the physical stamp and history_snapshot's read transaction."""
    original = nhl_sources.start
    opened = nhl_sources.open_window
    missed = []

    def start(where, **kw):
        before = original(where, **kw)
        if where == path:
            assert before
            change()
        return before

    def window(where, before, con):
        view = opened(where, before, con)
        if where == path:
            assert view is None and con is not None and con.in_transaction
            missed.append(where)
        return view
    monkeypatch.setattr(nhl_sources, "start", start)
    monkeypatch.setattr(nhl_sources, "open_window", window)
    return missed


@pytest.mark.parametrize("target", ["base", "splits"])
def test_coverage_write_during_open_preserves_games_without_an_extra_read(db, monkeypatch, target):
    _, old = publish(db)
    path = files(db)[target == "splits"]
    missed = commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "2025020412", NOW.isoformat(), 40))
    clock = SimpleNamespace(at=0.0)
    clock.monotonic = lambda: clock.at
    monkeypatch.setattr(member_research, "time", clock)
    monkeypatch.setattr(nhl_pp_keep, "time", clock)
    direct = store.history
    cold = []

    def slow(*args, **kw):
        cold.append(args[0])
        clock.at += 3
        return direct(*args, **kw)
    monkeypatch.setattr(store, "history", slow)
    doc, current = publish(db, 100)
    assert missed == [path]
    assert doc["counts"]["nhl_pp_fact_hits"] == doc["counts"]["nhl_pp_facts_kept"] == 5
    assert doc["counts"]["nhl_pp_unstamped_" + ("box" if target == "base" else "detail")] == 1
    assert not cold and logs(current) == logs(old)
    at = wire.iso(NOW.timestamp() + 100)
    for row in current[1:]:
        assert nhl_period.checked(row["offer"], row["research_log"], at)
        assert row["period_until"] == wire.ts(at) + wire.ANALYSIS_LIFE


@pytest.mark.parametrize("target", ["base", "splits"])
def test_a_second_missed_stamp_does_not_hide_new_rows(db, monkeypatch, target):
    _, old = publish(db)
    path = files(db)[target == "splits"]
    changes = iter((lambda: store.coverage(path, "2025020412", NOW.isoformat(), 40),
                    lambda: (box_correction if target == "base" else split_correction)(db)))
    missed = commit_during_pin(monkeypatch, path, lambda: next(changes)())
    first, _ = publish(db, 25)
    doc, current = publish(db, 100)
    assert missed == [path, path]
    assert first["counts"]["nhl_pp_fact_hits"] == 5
    assert doc["counts"]["nhl_pp_fact_hits"] == (0 if target == "base" else 1)
    assert logs(current) != logs(old)


def test_a_missing_player_cannot_reappear_from_the_pinned_reader(db, monkeypatch):
    publish(db)
    path = files(db)[0]

    def removed():
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("DELETE FROM observations WHERE player='nhl:nhl:4'")
    missed = commit_during_pin(monkeypatch, path, removed)
    doc, current = publish(db, 100)
    assert missed == [path] and not doc["counts"]["nhl_pp_fact_hits"]
    assert not any(logs(current))


@pytest.mark.parametrize("switch", ["SPORTS_NHL_PP_PIN_1228", "SPORTS_NHL_LARGE_SLATE_1217"])
def test_disabled_guard_stays_on_the_ordinary_reader(db, monkeypatch, switch):
    _, old = publish(db)
    monkeypatch.setenv(switch, "0")
    path = files(db)[0]
    missed = commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "2025020412", NOW.isoformat(), 40))
    doc, current = publish(db, 100)
    assert missed == [path] and logs(current) == logs(old)
    assert doc["counts"]["nhl_pp_no_box_pin"] == 1
    assert doc["counts"]["nhl_pp_fact_hits"] == doc["counts"]["nhl_pp_facts_kept"] == 0


def test_ended_snapshot_never_authorizes_ready_games(db, monkeypatch):
    _, old = publish(db)
    path = files(db)[0]
    missed = commit_during_pin(monkeypatch, path, lambda: store.coverage(path, "2025020412", NOW.isoformat(), 40))
    original = nhl_pp_keep.Kept._load

    def end(self):
        original(self)
        assert self.box.stamp is None and len(self.ready) == 5
        self.box.con.rollback()
    monkeypatch.setattr(nhl_pp_keep.Kept, "_load", end)
    doc, current = publish(db, 100)
    assert missed == [path] and logs(current) == logs(old)
    assert doc["counts"]["nhl_pp_fact_hits"] == doc["counts"]["nhl_pp_facts_kept"] == 0
