"""A changed Underdog multiplier can leave a skater without a sibling market."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import time

import pytest

from sports.new_sports import forecast, member, member_research, nhl_sources, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, UD, at, facts


def _queue():
    o, receipt, events, players, boxes = facts()
    o["line"] = receipt["line"]
    o["sides"] = deepcopy(o["sides"])
    o["sides"]["over"]["multiplier"] = 1.26
    wait = Pending(NOW)
    wait.stage(member.row_id("nhl","underdog",o["offer_id"]), o, receipt)
    assert wait.n == 1
    return wait, events, players, boxes


def _deny(*a, **k):
    pytest.fail("optional recovery tried to open or read another source")


@pytest.mark.parametrize("case", ["same", "fresh_import", "unknown", "deadline", "other_team", "paused"])
def test_only_an_exact_already_pinned_player_box_can_restore_history(tmp_path, monkeypatch, case):
    wait, events, players, boxes = _queue()
    pid = players[0]["id"]
    db = tmp_path / "nhl" / "history.db"
    store.append(db, boxes)
    with store.history_batch(reuse_nhl=True) as prime:
        assert prime(db, "nhl", pid, 40, as_of=ASOF)
    assert db.with_name(".nhl-card-sources-v1.bin").exists()
    if case == "fresh_import":
        newer = deepcopy(boxes[0])
        newer["stats"]["goals"] = 0
        store.append(db, [newer])
    if case == "other_team":
        players[0]["team_id"] = 999
    if case == "paused":
        wait.remaining = 0
    end = time.monotonic() + (-1 if case == "deadline" else 3)
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        # A different skater opened the snapshot. Do not read the missing player.
        if case != "unknown":
            read(db, "nhl", "nhl:nhl:101", 40, as_of=ASOF)
        with monkeypatch.context() as m:
            m.setattr(nhl_sources.Window, "single", _deny)
            m.setattr(store, "history", _deny)
            m.setattr(store.source_archive, "history_snapshot", _deny)
            wait.finish_warm(read, db, events, players, ASOF, {}, end, metrics)
    doc = {"rows": [], "counts": {}}
    wait.publish(doc, 50, 50000)
    if case == "same":
        assert metrics["nhl_pending_warm"] == 1
        row, = doc["rows"]
        assert row["research_log"]["games"][0][3] == 1
        assert "forecast" not in row and "join" not in row and "point" not in row["research_log"]
        assert row["offer"]["sides"]["over"]["multiplier"] == 1.26
        assert row["quote"]["missing_reason"] == "refresh_pending"
    else:
        assert not doc["rows"] and not metrics.get("nhl_pending_warm")


def test_missing_box_and_interrupted_read_cannot_borrow_another_skaters_history(tmp_path):
    wait, events, players, boxes = _queue()
    db = tmp_path / "nhl" / "history.db"
    store.append(db, boxes)
    with store.history_batch(reuse_nhl=True) as read:
        assert read(db, "nhl", players[0]["id"], 40, as_of=ASOF)
        assert not read.warm_nhl(db, "nhl:nhl:7", as_of=ASOF)
        assert not read.warm_nhl(db, players[0]["id"], as_of="2000-01-01T00:00:00+00:00")
        assert not read.warm_nhl(db.parent / "splits" / "history.db", players[0]["id"], as_of=ASOF)
        assert not read.warm_nhl(db, "nhl:underdog:4", as_of=ASOF)


def test_full_build_preserves_games_for_lone_repriced_skater_without_extra_reads(tmp_path, monkeypatch):
    offer, receipt, events, players, source = facts()
    offer["line"] = receipt["line"]
    offer["sides"] = deepcopy(offer["sides"])
    offer["sides"]["over"]["multiplier"] = 1.26
    other = dict(offer, player="Skater 6", player_id=offer["player_id"].replace("aa000011", "bb000022"),
                 offer_id="b", revision="b"*64, label="Shots on Goal", stat="shots_on_goal")
    players.append(dict(players[0], name=other["player"], id="nhl:nhl:6"))
    db = tmp_path / "nhl" / "history.db"
    store.append(db, source + [dict(g, player_id=players[1]["id"]) for g in source])
    with closing(sqlite3.connect(tmp_path / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)", ("old", json.dumps(receipt), "nhl", UD,
                    "a", forecast.VERSION, "ok", at(-115)))

    def read(root, sport, now, counts, feeds, *args):
        feeds[UD] = {"state": "ok", "at": at(-2)}
        return [(UD, o) for o in [offer, other]]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *args: NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover, "load", lambda *args: (events, players))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    with store.history_batch(reuse_nhl=True) as prime:
        assert all(prime(db, "nhl", p["id"], 40, as_of=ASOF) for p in players)
    single = nhl_sources.Window.single
    requests = []

    def allowed(window, pid, cutoff):
        requests.append(pid)
        return single(window, pid, cutoff)

    monkeypatch.setattr(nhl_sources.Window, "single", allowed)
    monkeypatch.setattr(store, "history", _deny)
    snapshots = []
    original = store.source_archive.history_snapshot

    def counted(path):
        snapshots.append(path)
        return original(path)

    monkeypatch.setattr(store.source_archive, "history_snapshot", counted)

    def build(enabled):
        monkeypatch.setenv("SPORTS_NHL_PENDING_WARM_1226", enabled)
        return member.build(tmp_path, "nhl", now=NOW,
                            env=dict(SCOUT_MEMBER_WORKLOAD="0", SCOUT_RESEARCH_1220="0"))

    prior, after = build("0"), build("1")
    assert requests == ["nhl:nhl:6", "nhl:nhl:6"]
    assert snapshots == [db, db]  # One for the other player's ordinary line in each build.
    assert len(prior["rows"]) == 1
    assert after["rows"][:1] == prior["rows"]
    assert after["counts"]["nhl_pending_staged"] == 1
    assert after["counts"]["nhl_pending_warm"] == after["counts"]["nhl_pending_logs"] == 1
    got = after["rows"][1]
    assert got["offer"]["sides"] == offer["sides"] and got["quote"]["missing_reason"] == "refresh_pending"
    assert got["research_log"]["player_id"] == "nhl:nhl:4" and got["research_log"]["games"]
    assert not got.get("forecast") and not got.get("join")


def test_interrupted_optional_peek_does_not_throw_or_publish(tmp_path):
    wait, events, players, boxes = _queue()

    def closed(*args, **kwargs):
        raise sqlite3.ProgrammingError("interrupted snapshot")

    closed.warm_nhl = closed
    metrics = {}
    wait.finish_warm(closed, tmp_path, events, players, ASOF, {}, time.monotonic()+1, metrics)
    assert not wait.done
    assert metrics["nhl_pending_box_unseen"] == metrics["nhl_pending_staged"] == 1
