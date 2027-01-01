"""Jan 1, 05:35:16 to 05:37:20. The period skaters already have full-game links."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
import sqlite3
import time

import pytest

from sports.new_sports import nhl_window

from sports.tests.test_nhl_mid_pages_0101 import (
    ASOF, MARKETS, NOW, at, coverage, details, facts, member, mr, nhl_board_pages,
    run, seal, splits, store, wire,
)


SWITCH = "SPORTS_NHL_UD_SCORER_PAGES_0101"


@pytest.fixture
def scorers(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    template, _, schedule, roster, _ = facts()
    games, parts = details()
    rows, players, events, boxes, packets = [], [], [], [], []
    for game in range(8):
        clubs = [dict(id=2*game+j+1, aliases=[chr(65+2*game+j)*3]) for j in range(2)]
        events.append(dict(schedule[0], id=f"nhl:nhl:{900+game}", teams=clubs))
    for i in range(119):
        game = i % len(events)
        event = events[game]
        own, other = event["teams"]
        team, opponent = own["aliases"][0], other["aliases"][0]
        pid, name = f"nhl:nhl:{8470000+i}", f"Skater {i}"
        players.append(dict(roster[0], id=pid, name=name, team_id=own["id"]))
        # Preserve the canonical NHL first-period report and bind it to
        # each player's own official box, including both team identifiers.
        # The first skater in each game scored. The other canonical report
        # verifies zero first goals and zero first-period shots.
        slot = int(i >= len(events))
        prior = f"nhl:nhl:{2025020412 + game}"
        box = dict(games[slot], player_id=pid, team=own["id"], opponent=other["id"], event_id=prior,
                   stats=dict(games[slot]["stats"], plus_minus=1),
                   context=dict(games[slot]["context"], opponent_id=other["id"]))
        boxes.append(box)
        packets.append(dict(parts[slot], player_id=pid, team=box["team"], opponent=box["opponent"], event_id=prior,
                            context=dict(parts[slot]["context"], base=splits.binding(box))))
        markets = ["first", "plus"] if i < 104 else ["sog"]
        if i < 57:
            markets.append("sog")
        if i < 32:
            markets.append("power")
        for key in markets:
            stat, label, line = MARKETS[key]
            o = dict(template, player=name, player_id=template["player_id"].replace("aa000011", f"{i:08x}"),
                     offer_id=f"{i}-{key}", event_id=f"nhl:underdog:{45+game}", stat=stat,
                     label=label, line=line, observed_at=at(-26), team=team, opponent=opponent,
                     teams=[opponent, team], match=f"{opponent} @ {team}",
                     scope="first_period" if key == "sog" else "full_game")
            seal(o)
            row = member._bare_row("nhl", wire.rid(o), o, NOW)
            if i < 104:
                row["link"] = dict(event_id=event["id"], player_id=pid)
            rows.append(row)
    assert len(rows) == 312 and not mr._period_batch(rows)
    assert sum(r["offer"]["scope"] == "first_period" and "link" in r for r in rows) == 57
    for i in range(508):
        rows.append(dict(offer=dict(template, player=f"Rated {i}", offer_id=f"rated-{i}"),
                         forecast={"untouched": True},
                         identity=dict(player_id=f"nhl:nhl:{20000+i}", event_id=events[0]["id"])))
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", packets)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, players))
    monkeypatch.delenv(SWITCH, raising=False)
    return root, rows, players


def stalled(board, monkeypatch, enabled, allowance, *, paid=None, cost=.055):
    source, start, elapsed, reads = store.history_batch, time.monotonic(), [0.], Counter()

    bulk = nhl_window._read
    attempted = set()

    def first_batch(con, ids, *args, **kwargs):
        if len(ids) == 32 and con not in attempted:
            attempted.add(con)
            return bulk(con, ids, *args, **kwargs)
        error = sqlite3.OperationalError("interrupted")
        error.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
        raise error

    @contextmanager
    def delayed(**kwargs):
        with source(**kwargs) as reader:
            def read(path, *args, **kw):
                if paid is None or args[1] not in paid.get(path.parent.name, ()):
                    reads[path.parent.name] += 1
                    elapsed[0] += cost
                return reader(path, *args, **kw)

            def interrupted(path, *args):
                # An interrupted batch can leave an already completed prefix.
                if paid is not None:
                    reader.prime_nhl(path, *args)
                    paid[path.parent.name] = reader.primed_nhl(path, args[1])
                elapsed[0] += 2.675 if path.parent.name == "nhl" else 2.724

            read.__dict__.update(reader.__dict__)
            read.prime_nhl = interrupted
            yield read

    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, str(int(enabled)))
        mp.setattr(store, "history_batch", delayed)
        if paid is not None:
            mp.setattr(nhl_window, "_read", first_batch)
        clock = SimpleNamespace(monotonic=lambda: start + elapsed[0])
        mp.setattr(mr, "time", clock)
        mp.setattr(nhl_board_pages, "time", clock)
        n, rows, stats = run(board, 124, allowance=allowance)
    return n, rows, stats, reads


@pytest.mark.parametrize("allowance,served,per_file", [(11., 138, 51), (16.891, 274, 105)])
def test_paid_scorer_reads_complete_the_same_games_within_the_original_clock(
        scorers, monkeypatch, allowance, served, per_file):
    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, "0")
        total, expected, ordinary = run(scorers, 124, allowance=allowance)
    assert total == 312 and "nhl_board_check_ms" not in ordinary
    n, initial, first = run(scorers, allowance=allowance)
    assert n == total and first["nhl_period_hints"] == 15
    assert first["nhl_board_boxes_saved"] == first["nhl_board_splits_saved"] == 119
    coverage(scorers, 1)
    old, before, off, cold = stalled(scorers, monkeypatch, False, allowance)
    n, after, on, reads = stalled(scorers, monkeypatch, True, allowance)
    assert old == served < n == total and after == expected and initial[0]["quote"] != after[0]["quote"]
    assert off["nhl_wall_deferred"] == total - served and abs(off["nhl_prepare_ms"] - 5399) <= 1
    assert "nhl_board_check_ms" not in off and "history_time_deferred" not in on
    assert all(a == b for a, b in zip(before, after, strict=True) if "research_log" in a)
    assert on["nhl_wait_limit_ms"] == off["nhl_wait_limit_ms"] == round(allowance * 1000)
    assert "nhl_finish_limit_ms" not in on and "nhl_finish_limit_ms" not in off
    assert on["nhl_board_boxes_hit"] == on["nhl_board_splits_hit"] == 119
    assert cold == {"nhl": per_file, "splits": per_file} and not reads
    logs = [r["research_log"] for r in after if "research_log" in r]
    goals = [log for log in logs if log["stat"] == "first_goal_scorer"]
    shots = [log for log in logs if log["scope"] == "first_period"]
    assert all(log["verified_splits"] for log in goals + shots)
    assert Counter(log["games"][0][3] for log in goals) == {1: 8, 0: 96}
    assert Counter(log["games"][0][3] for log in shots) == {1: 8, 0: 64}


def test_scoring_links_do_not_authorize_changed_sources_or_ambiguous_players(scorers):
    root, _, players = scorers
    assert run(scorers)[0] == 312
    players.append(dict(players[0], id="nhl:nhl:9999999"))
    path = root / "splits" / "history.db"
    changed, = store.history(path, "nhl", players[1]["id"], 40, as_of=ASOF)
    changed.update(known_at=at(5), observed_at=at(5))
    changed["context"]["base"] = "0"*64
    store.append(path, [changed])
    _, rows, stats = run(scorers, 124)
    assert stats["nhl_board_splits_changed"] == 1
    assert all("research_log" not in r for r in rows if r["offer"]["player"] == players[0]["name"])
    remaining = [r["offer"]["stat"] for r in rows if "research_log" in r and r["offer"]["player"] == players[1]["name"]]
    assert remaining == ["plus_minus"]


def test_only_distinct_linked_scorers_on_multiple_games_qualify(scorers):
    root, raw, players = scorers
    for count, duplicate, single, active in ((24, False, False, True), (23, False, False, False),
                                              (24, True, False, False), (24, False, True, False)):
        rows = deepcopy(raw)
        scorers_only = [r for r in rows if r["offer"]["stat"] == "first_goal_scorer"]
        assert len(scorers_only) == 104
        for row in scorers_only[count:]:
            row.pop("link")
        if duplicate:
            scorers_only[23]["link"] = scorers_only[0]["link"].copy()
        if single:
            for row in scorers_only[:count]:
                row["link"]["event_id"] = "nhl:nhl:900"
        _, _, stats = run((root, rows, players))
        assert ("nhl_board_check_ms" in stats) == active, (count, duplicate, single)


def test_scorer_reuse_respects_external_limits(scorers, monkeypatch):
    # The scorer branch is nested inside the same worker policies as the
    # period branch. An inactive / undersized pass must not open a page.
    _, rows, _ = scorers
    assert mr._scorer_batch(rows) and not mr._period_batch(rows)
    for switch in ("SPORTS_NHL_MIDDLE_1227", "SPORTS_NHL_MIDDLE_PAGES_1230", "SPORTS_NHL_BOARD_PAGES_1229",
                   "SPORTS_NHL_SHARED_PAGES_1226", "SPORTS_NHL_PRIMED_FIRST_1228", SWITCH):
        with monkeypatch.context() as mp:
            mp.setenv(switch, "0")
            assert "nhl_board_check_ms" not in run(scorers)[2], switch
    assert "nhl_board_check_ms" not in run(scorers, room=2048 * len(rows) - 1)[2]
    assert "nhl_board_check_ms" not in run(scorers, allowance=None)[2]


def warm_games(scorers, games):
    root, _, players = scorers
    with store.history_batch(reuse_nhl=True) as reader:
        pages = nhl_board_pages.Slate(reader, ASOF, time.monotonic() + 11)
        for i in (i for i in range(104) if i % 8 in games):
            for directory in (root, root / "splits"):
                assert pages.read(directory / "history.db", players[i]["id"])
    counts = {}
    pages.finish(counts)
    assert counts["nhl_board_boxes_saved"] == counts["nhl_board_splits_saved"] == 13 * len(games)
    coverage(scorers, 1)


@pytest.mark.parametrize("game", [6, 7])
def test_a_partial_scorer_cache_preserves_the_original_disk_prefix(scorers, monkeypatch, game):
    # Only one game has reusable pages. Giving a later cold group a new
    # early turn would displace offers at the 11-second cutoff.
    warm_games(scorers, (game,))
    old, cold, _, misses = stalled(scorers, monkeypatch, False, 11.)
    n, warm, on, reads = stalled(scorers, monkeypatch, True, 11.)
    total, complete, _ = run(scorers, 124)
    assert 0 < old < n <= total == 312 and reads == misses
    assert on["nhl_board_boxes_hit"] == on["nhl_board_splits_hit"] == 13
    for before, after, full in zip(cold, warm, complete, strict=True):
        if "research_log" in before:
            assert before == after, before["offer"]["offer_id"]
        if "research_log" in after:
            assert after == full, after["offer"]["offer_id"]


@pytest.mark.parametrize("games", [(0, 1), (6, 7)])
def test_partial_pages_cannot_turn_the_first_32_paid_reads_into_one_interrupted_query(scorers, monkeypatch, games):
    # 119 - 26 would be 93, below the 96-player threshold for the
    # interruptible 32-row batches. Keep the original roster and cutoff.
    warm_games(scorers, games)
    paid, repeated = {}, {}
    old, cold, _, _ = stalled(scorers, monkeypatch, False, 11., paid=paid)
    coverage(scorers, 2)
    n, warm, on, _ = stalled(scorers, monkeypatch, True, 11., paid=repeated)
    assert {k: len(v) for k, v in paid.items()} == {"nhl": 32, "splits": 32}
    assert repeated == paid
    assert "nhl_board_boxes_prime_skipped" not in on and "nhl_board_splits_prime_skipped" not in on
    assert old <= n <= 312 and all(a == b for a, b in zip(cold, warm, strict=True) if "research_log" in a)


@pytest.mark.parametrize("warm_path", ["nhl", "splits"])
def test_scorer_reads_skip_the_bulk_pair_only_when_both_complete(scorers, monkeypatch, warm_path):
    # One fully cached file must not change the timing of the paid
    # prefix on the other. Both reads use their original deadlines.
    root, _, players = scorers
    directory = root if warm_path == "nhl" else root / "splits"
    with store.history_batch(reuse_nhl=True) as reader:
        pages = nhl_board_pages.Slate(reader, ASOF, time.monotonic() + 11)
        for player in players:
            assert pages.read(directory / "history.db", player["id"])
    stats = {}
    pages.finish(stats)
    coverage(scorers, 1)
    paid, repeated = {}, {}
    old, cold, _, _ = stalled(scorers, monkeypatch, False, 11., paid=paid, cost=.200)
    coverage(scorers, 2)
    n, warm, on, _ = stalled(scorers, monkeypatch, True, 11., paid=repeated, cost=.200)
    assert set(paid) == {"nhl", "splits"} and repeated == paid
    assert abs(on["nhl_prepare_ms"] - 5399) <= 1
    assert old <= n <= 312 and all(a == b for a, b in zip(cold, warm, strict=True) if "research_log" in a)
