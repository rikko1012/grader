"""A cold PP slate uses the same rows and limits as the ordinary NHL history reader."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import member_research, nhl_window, nhl_sources, store
from sports.tests.test_nhl_window_1213 import AT, IDS, NOW, game


def _seed(path):
    store.append(path, [game(p, i, i % 6, -5) for p in IDS for i in range(47)])
    store.append(path, [game(p, 0, 12, -2) for p in IDS])
    store.append(path, [game(p, 1, 99, 3) for p in IDS])
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("""INSERT INTO import_availability SELECT revision, ? FROM observations
            WHERE player=? AND observed=?""",
            ((AT + timedelta(hours=1)).isoformat(), IDS[0], (AT - timedelta(minutes=2)).isoformat()))


def _cold(db, *, deadline=10, metrics=None):
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl({}, NOW, True, metrics)
        read.plan_nhl(db, IDS, NOW, time.monotonic() + deadline)
        return {p: read(db, "nhl", p, 40, as_of=NOW) for p in IDS}


def test_ten_skater_groups_match_cold_sql_and_do_not_expand_disk_window(tmp_path, monkeypatch):
    db = tmp_path / "nhl" / "history.db"
    _seed(db)
    expected = {p: store.history(db, "nhl", p, 40, as_of=NOW) for p in IDS}
    def forbidden(*a, **k):
        pytest.fail("a cold batch leaked into the shared disk window")
    monkeypatch.setattr(nhl_sources.Window, "cache", forbidden)
    metrics = {}
    assert _cold(db, metrics=metrics) == expected
    assert metrics["nhl_bulk_players"] == len(IDS) and metrics["nhl_bulk_ms"] >= 0
    assert not db.with_name(".nhl-card-sources-v1.bin").exists()
    assert expected[IDS[0]][0]["stats"]["shots_on_goal"] == 0
    assert expected[IDS[1]][0]["stats"]["shots_on_goal"] == 12
    assert all(len(rows) == 40 and rows[1]["stats"]["shots_on_goal"] == 1 for rows in expected.values())


@pytest.mark.parametrize("problem", ["too_late", "short_read", "legacy", "huge", "off", "replaced"])
def test_no_partial_group_or_retry_loop(tmp_path, monkeypatch, problem):
    db = tmp_path / "nhl" / "history.db"
    _seed(db)
    expected = {p: store.history(db, "nhl", p, 40, as_of=NOW) for p in IDS}
    visits, original = [], nhl_window.pp_batch
    def observe(window, group, *args):
        visits.append(len(group))
        assert len(group) <= 10
        return original(window, group, *args)
    monkeypatch.setattr(nhl_window, "pp_batch", observe)
    if problem == "short_read":
        monkeypatch.setattr(nhl_window, "MAX_OBSERVATIONS", 10)
    elif problem == "legacy":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("DROP INDEX revision_latest")
    elif problem == "huge":
        monkeypatch.setattr(nhl_window, "MAX_TEXT", 128)
    elif problem == "off":
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    elif problem == "replaced":
        monkeypatch.setattr(nhl_sources, "open_window", lambda *a, **kw: None)
    assert _cold(db, deadline=.02 if problem == "too_late" else 10) == expected
    assert visits == ([] if problem in ("off", "replaced", "too_late") else [10])


def test_ambiguous_names_and_unrelated_sources_are_not_cold_hints():
    players = [dict(id=IDS[0], name="duplicate"), dict(id=IDS[1], name="Duplicate"),
               dict(id=IDS[2], name="player", aliases=["Nickname"]),
               dict(id="cfb:espn:3", name="college")]
    def row(name, platform="prizepicks", scope="full_game"):
        return dict(offer=dict(player=name, scope=scope, platform=platform))
    rows = [row("DUPLICATE"), row("college"), row("nickname"), row("player")]
    assert member_research._pp_order_hint(rows, players) == [IDS[2]]
    assert not member_research._pp_order_hint([row("player", "underdog"),
                                               row("nickname", scope="first_period")], players)


def test_cold_lookahead_cannot_expand_the_original_slot_count(monkeypatch):
    pids = [f"nhl:nhl:{i+100}" for i in range(nhl_window.MAX_PLAYERS)]
    pending = dict.fromkeys(pids)
    order = nhl_window.PPReads(None, IDS, NOW, time.monotonic() + 5, {})
    active = SimpleNamespace(wide=True, players={})
    calls = []
    def chunk(window, group, *args):
        calls.append(group)
        return dict.fromkeys(group, ["ok"])
    monkeypatch.setattr(nhl_window, "pp_batch", chunk)
    assert order.take(active, IDS[0], NOW, pending) is None and not calls
    for pid in pids[:8]:
        pending.pop(pid)
    assert order.take(active, IDS[1], NOW, pending) == ["ok"]
    assert len(pending) + len(order.ready) < nhl_window.MAX_PLAYERS and len(calls[0]) == 8
