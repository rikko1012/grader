"""Visible alternates may share a file read, never a player's series or freshness."""
import json
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from sports import archive, expansion_compact, expansion_history as history, expansion_ladder as ladder
from sports import expansion_research as research, soccer_ladder_history as front, store
from sports.expansion import isolated_database
from sports.tests.test_soccer_front_history_1228 import NOW, RNOW, rung, slate
from sports.tests.test_soccer_history_1203 import PID


@pytest.fixture
def pair(slate, monkeypatch):
    root, fields, _, board = slate
    path = isolated_database(root.parent, "ita.1")
    with closing(store.connect(path)) as con:
        shots = [store._rec(r) for r in store._latest_rows(con, "stat", "player_id=?", [PID], RNOW, 20)]
        assert len(shots) == 6
        assert store.put_many(con, [replace(s, stat="fouls", value=s.value + 2) for s in shots])["inserted"] == 6
    assert expansion_compact.compact(path, 10, now=datetime(2026, 12, 26, tzinfo=timezone.utc))["rows"] == 12
    fouls = dict(fields, stat="fouls", label="Fouls")
    def renew(offset):
        when = datetime.fromtimestamp(NOW + offset, timezone.utc).isoformat().replace("+00:00", "Z")
        doc = dict(sport="soccer", observed_at=when, groups=[[fields, [rung(fields)]], [fouls, [rung(fouls, 284)]]])
        board["sources"]["prizepicks"].update(checked_at=when, ladder=ladder._receipt(doc))
        board["built_at"] = when
        history.atomic_json(root / ladder.FILE, doc)
        monkeypatch.setattr(research, "now_utc", lambda: when)
        return when
    renew(0)
    return path, shots, renew, board


def test_ordered_archive_read_matches_hot_corrections_cutoffs_and_conflicting_sources(pair, monkeypatch):
    path, shots, _, _ = pair
    pairs = [(PID, "shots"), (PID, "fouls"), ("absent", "fouls")]
    later = "2026-12-03T17:02:00Z"
    with closing(store.connect(path)) as con:
        corrected = replace(shots[0], value=8, observed_at=later, known_at=later)
        conflict = replace(shots[1], source="fotmob", value=9, observed_at=later, known_at=later)
        assert not store.put_many(con, [corrected, conflict]).get("quarantined")
    monkeypatch.setattr(archive, "LRU_BYTES", 1)
    for cutoff in (RNOW, later):
        sig = history._file_signature(path)
        normal = {p: history.history_games(str(path), sig, *p, "regulation", cutoff) for p in pairs[:2]}
        assert len(normal[pairs[0]]) == (6 if cutoff == RNOW else 5)
        assert normal[pairs[0]][0]["value"] == (0 if cutoff == RNOW else 8)
        monkeypatch.setattr(archive, "FILES", archive._Files())
        with closing(store.connect(path, read_only=True)) as con:
            grouped = front._archive_games(con, path, sig, pairs, cutoff, 1, lambda: 0)
            assert grouped == normal
            assert archive.FILES.stats["loads"] == 6
            with monkeypatch.context() as ctx:
                ctx.setattr(history, "_PLAYER_ROWS", {"primary": {"other": [None] * 1991}})
                assert not front._archive_games(con, path, sig, pairs, cutoff, 1, lambda: 0)
            with monkeypatch.context() as ctx:
                ctx.setattr(front, "MAX_BYTES", 1)
                assert not front._archive_games(con, path, sig, pairs, cutoff, 1, lambda: 0)
            ticks = iter([0, 0, 0, 0, 1])
            assert not front._archive_games(con, path, sig, pairs, cutoff, 1, lambda: next(ticks))


def test_stale_proof_alone_never_authorizes_an_archive_read(pair, monkeypatch):
    path, _, renew, board = pair
    research.publish("soccer", results_at=RNOW)
    previous = research.saved("soccer")["ladder_players"]
    stamp = renew(600)
    root = path.parent.parent
    offers = front.candidates(root, board, {}, {}, NOW + 600)
    assert offers.keys() == previous.keys() and len(offers) == 2
    matches = json.loads((root / "current-matches.json").read_text())
    identity = next(iter(previous.values()))["identity"]
    monkeypatch.setattr(history, "_EVENTS_ON", [True])
    monkeypatch.setenv("SPORTS_SOCCER_LADDER_BATCH_1228", "1")
    def check(proof=identity, fixtures=matches):
        assert not front.refresh_group(offers, offers, previous, lambda _: proof,
                                       lambda _: pytest.fail("opened a store for unproved alternates"),
                                       fixtures, stamp, 1, lambda: 0)
    check(None)
    check(dict(identity, player_id="other"))
    check(dict(identity, event_id="other"))
    check(fixtures=[])
    check(fixtures=[dict(matches[0], start=stamp)])
    check(fixtures=[dict(matches[0], status="cancelled")])
    check(fixtures=[dict(matches[0], competition="eng.1")])
    # One mismatched fixture leaves just one exact stat. No batch is due.
    next(iter(previous.values()))["fixture_binding"] = "changed"
    check()


@pytest.mark.parametrize("case", ["normal", "disabled", "minute", "signature", "deadline"])
def test_worker_only_batches_due_proofs_after_primary_and_rechecks_before_delivery(pair, monkeypatch, case):
    path, _, renew, board = pair
    monkeypatch.setenv("SPORTS_SOCCER_LADDER_BATCH_1228", "0" if case == "disabled" else "1")
    first = research.publish("soccer", results_at=RNOW)
    assert first["ladder_grouped"] == 0 and first["ladder_ready"] == 2
    old = research.saved("soccer")["ladder_players"]
    stamp = renew(600)
    tick = [0]
    monkeypatch.setattr(research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    normal, batch = history.history_games, front._archive_games
    calls = []
    def individual(*args):
        calls.append(args[3])
        if args[3] == "assists":
            tick[0] = 8
        return normal(*args)
    def grouped(*args, **kwargs):
        assert calls == ["assists"] and tick[0] == 8
        assert args[-2] == 9.5
        calls.append("batch")
        result = batch(*args, **kwargs)
        assert len(result) == 2
        if case == "minute":
            monkeypatch.setattr(research, "now_utc", lambda: "2026-12-03T17:11:00Z")
        if case == "signature":
            signature = history._file_signature(path)
            monkeypatch.setattr(history, "_file_signature", lambda _: (signature[0], (123, 46)))
        if case == "deadline":
            tick[0] = 15
        return result
    monkeypatch.setattr(history, "history_games", individual)
    monkeypatch.setattr(front, "_archive_games", grouped)
    status = research.publish("soccer", budget_s=15, results_at=RNOW)
    assert status["ladder_with_history"] == 2 and status["member_missing"] == 0
    assert status["ladder_grouped"] == (2 if case == "normal" else 0)
    assert status["ladder_group_timeout"] == status["ladder_group_capped"] == 0
    assert calls[0] == "assists" and ("batch" in calls) == (case != "disabled")
    current = research.saved("soccer")["ladder_players"]
    assert {k: v["games"] for k, v in current.items()} == {k: v["games"] for k, v in old.items()}
    data = research.attach("soccer", board)
    page = json.loads(ladder.append(b"{}", path.parent.parent, "soccer", data, NOW + 665))["pp_ladder"]
    if case == "deadline":
        assert current == old and status["ladder_ready"] == 0 and "alternate_history" not in page
    else:
        assert status["ladder_ready"] == len(page["alternate_history"]) == 2
        if case == "normal":
            assert calls == ["assists", "batch"]
            assert all(q["checked_at"] == stamp for q in current.values())
        else:
            assert set(calls[-2:]) == {"shots", "fouls"}


@pytest.mark.parametrize("stop", ["time", "bytes"])
def test_cold_archive_keeps_only_complete_series_before_slow_fallback(pair, monkeypatch, stop):
    path, _, renew, board = pair
    monkeypatch.setenv("SPORTS_SOCCER_LADDER_BATCH_1228", "1")
    research.publish("soccer", results_at=RNOW)
    old = research.saved("soccer")["ladder_players"]
    stamp = renew(600)
    tick, calls = [0], []
    monkeypatch.setattr(research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    normal, order, batch = history.history_games, archive.fetch_order, front._archive_games

    def individual(*args):
        calls.append(args[3])
        if args[3] == "assists":
            tick[0] = 8
            return normal(*args)
        tick[0] = 15  # An individual miss would consume the remaining window.
        return []

    def parts(con, rids, *args, **kwargs):
        rids = list(rids)
        if len(rids) != 12:
            yield from order(con, rids, *args, **kwargs)
            return
        # A cold file holds all six observations for the second market, but
        # only five of six for the market normally first in the queue.
        yield rids[6:] + rids[:5]
        if stop == "time":
            tick[0] = 9.5
        yield rids[5:6]

    def grouped(*args, **kwargs):
        assert calls == ["assists"] and args[-2] == 9.5
        with monkeypatch.context() as ctx:
            if stop == "bytes":
                rows = args[0].execute("SELECT payload FROM records_all WHERE kind='stat' AND player_id=?", [PID])
                ctx.setattr(front, "MAX_BYTES", sum(len(row[0]) for row in rows) - 1)
            ctx.setattr(archive, "fetch_order", parts)
            result = batch(*args, **kwargs)
        assert list(result) == list(args[3])[1:]
        calls.append("batch")
        return result

    monkeypatch.setattr(history, "history_games", individual)
    monkeypatch.setattr(front, "_archive_games", grouped)
    status = research.publish("soccer", budget_s=15, results_at=RNOW)
    assert status["member_missing"] == 0 and status["ladder_grouped"] == status["ladder_ready"] == 1
    assert status["ladder_group_timeout"] == int(stop == "time")
    assert status["ladder_group_capped"] == int(stop == "bytes")
    assert calls[:2] == ["assists", "batch"] and len(calls) == 3
    current = research.saved("soccer")["ladder_players"]
    ready = [k for k, v in current.items() if v["games"] and v["checked_at"] == stamp]
    assert len(ready) == 1 and current[ready[0]]["games"] == old[ready[0]]["games"]
    data = research.attach("soccer", board)
    page = json.loads(ladder.append(b"{}", path.parent.parent, "soccer", data, NOW + 665))["pp_ladder"]
    assert len(page["alternate_history"]) == 1
