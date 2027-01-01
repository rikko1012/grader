"""432 primary offers of which 248 already have forecasts. Only 184 history turns remain."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import time
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_market
from sports.new_sports import member, member_research as mr, nhl_board_pages, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_middle_pages_1230 import ASOF, NOW, at, coverage, facts, seal
from sports.tests.test_pp_nhl_period_research_1226 import offer

SWITCH = "SPORTS_NHL_MID_PAGES_0101"
# Distribution of per-skater markets on the Jan 1 slate. No real player data.
GROUPS = (
    (18, "first"), (9, "plus"), (3, "first fantasy plus sog power"), (3, "first sog"), (3, "first plus"),
    (2, "first fantasy sog power"), (2, "first plus power"), (2, "first sog power"),
    (1, "first minutes plus sog power"), (1, "minutes first fantasy plus sog power"),
    (1, "faceoffs"), (1, "faceoffs first power"), (1, "sog power"),
    (1, "mismatch first plus power"), (1, "mismatch first plus"), (1, "minutes first fantasy sog power"),
    (1, "first minutes sog power"), (1, "first fantasy minutes plus sog power"),
    (1, "faceoffs first plus"), (1, "faceoffs first fantasy sog power"),
    (1, "first plus sog power"), (1, "first power"), (6, "mismatch"), (48, "sog"), (3, "mismatch"),
)
MARKETS = {
    "first": ("first_goal_scorer", "First Goalscorer", .5),
    "plus": ("plus_minus", "Plus Minus", .5),
    "power": ("power_play_points", "Power Play Points", .5),
    "fantasy": (nhl_market.STAT, nhl_market.TITLE, 12.5),
    "minutes": ("minutes", "Time On Ice", 13.5),
    "faceoffs": ("faceoffs_won", "Faceoffs Won", 9.5),
    "sog": ("shots_on_goal", "1st Period Shots on Goal", .5),
}


def make_board(directory, mp, depth=1):
    root = directory / "nhl"
    ud, _, events, roster, _ = facts()
    games, packets = details()
    boxes, split, rows, players = [], [], [], []
    profiles = [group for n, group in GROUPS for _ in range(n)]
    for i, group in enumerate(profiles):
        pid, name = f"nhl:nhl:{8470000+i}", f"Skater {i}"
        players.append(dict(roster[0], id=pid, name=name))
        for j in range(depth):
            changes = {}
            if j:
                changes = dict(event_id=f"nhl:nhl:{2025020412-j}", start=at(-172800*j-86000),
                               known_at=at(-172800*j-51000), observed_at=at(-172800*j-51000))
            box = dict(games[0], player_id=pid, stats=dict(games[0]["stats"], plus_minus=1), **changes)
            boxes.append(box)
            part = packets[0]
            split.append(dict(part, player_id=pid, context=dict(part["context"], base=splits.binding(box)),
                              stats={**part["stats"], "full_game:faceoffs_won": 10}, **changes))
        for j, market in enumerate(group.split()):
            # Eleven mismatching roles have no authority for an ordinary log.
            stat, label, line = MARKETS["sog" if market == "mismatch" else market]
            if market in ("fantasy", "minutes", "faceoffs"):
                o = dict(offer(), player=name, player_id=f"nhl:prizepicks:{3100+i}", stat=stat, label=label,
                         line=line, offer_id=str(64000+10*i+j), variant="standard", scope="full_game",
                         sides={s: {"multiplier": None} for s in ("over", "under")})
            else:
                o = dict(ud, player=name, player_id=ud["player_id"].replace("aa000011", f"{i:08x}"),
                         stat=stat, label=label, offer_id=f"{i}-{j}", line=line, observed_at=at(-26),
                         scope="first_period" if stat == "shots_on_goal" else "full_game",
                         role="LW" if market == "mismatch" else "D")
                seal(o)
            row = member._bare_row("nhl", wire.rid(o), o, NOW)
            if group not in ("sog", "mismatch"):
                row["link"] = dict(event_id=events[0]["id"], player_id=pid)
            rows.append(row)
    assert len(rows) == 184 and sum(r["offer"]["scope"] == "first_period" for r in rows) == 77
    for i in range(248):
        rated = offer() if i < 45 else ud
        rows.append(dict(offer=dict(rated, player=f"Rated {i}", offer_id=f"rated-{i}", scope="full_game",
                                    variant="standard"), forecast={"untouched": True},
                         identity={"player_id": f"nhl:nhl:{20000+i}", "event_id": events[0]["id"]}))
    for i in range(0, len(boxes), 1500):
        store.append(root / "history.db", boxes[i:i+1500])
        store.append(root / "splits" / "history.db", split[i:i+1500])
    mp.setattr(mr.discover, "load", lambda *a: (events, players))
    return root, rows, players


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    return make_board(tmp_path, monkeypatch)


def run(board, seconds=0, allowance=11., room=8_000_000):
    root, raw, _ = board
    rows, metrics = deepcopy(raw), {}
    for i, row in enumerate(rows):
        if "forecast" not in row:
            o = dict(row["offer"], observed_at=at(seconds-26))
            rows[i] = member._bare_row("nhl", wire.rid(o), o, NOW+timedelta(seconds=seconds))
            if "link" in row:
                rows[i]["link"] = row["link"]
    before = deepcopy(rows)
    deadline = mr.time.monotonic()+allowance if allowance is not None else None
    n = mr.attach(root, "nhl", rows, at(seconds), room, 30, metrics=metrics,
                  form_deadline=deadline, nhl_handoff={})
    assert n == sum("research_log" in r for r in rows)
    assert [r["offer"] for r in rows] == [r["offer"] for r in before]
    assert [r for r in rows if "forecast" in r] == [r for r in before if "forecast" in r]
    assert all("research_log" not in row for row in rows if row["offer"].get("role") == "LW")
    return n, rows, metrics


def test_same_current_games_and_clocks_on_a_repeated_board(board, monkeypatch):
    n, _, stats = run(board)
    assert n == 173
    assert stats["nhl_period_hints"] == 57 and stats["nhl_box_reads"] == 104 and stats["nhl_detail_reads"] == 95
    assert stats["nhl_wait_limit_ms"] == 11000 and "nhl_finish_limit_ms" not in stats
    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, "0")
        coverage(board, 1)
        count, normal, off = run(board, 60)
    coverage(board, 2)
    count2, warm, on = run(board, 60)
    assert count == count2 == n and normal == warm
    assert "nhl_board_check_ms" not in off
    assert on["nhl_board_boxes_hit"] == 104 and on["nhl_board_splits_hit"] == 95
    assert on["nhl_board_boxes_prime_skipped"] > 0 and on["nhl_board_splits_prime_skipped"] > 0


def pressure(board, monkeypatch, enabled, *, allowance=11., read_cost=.03725):
    """Reproduce an interrupted prime and charge each actual fallback read independently."""
    source, start, elapsed, seen = store.history_batch, time.monotonic(), [0.], Counter()

    @contextmanager
    def delayed(**options):
        with source(**options) as reader:
            def read(path, sport, pid, limit, *, as_of):
                seen[path.parent.name] += 1
                elapsed[0] += read_cost
                return reader(path, sport, pid, limit, as_of=as_of)

            def interrupted(path, ids, clock, deadline):
                # Both ordinary prime attempts timed out: neither returned a row.
                elapsed[0] += 2.675 if path.parent.name == "nhl" else 2.8

            read.__dict__ = reader.__dict__
            read.prime_nhl = interrupted
            yield read

    with monkeypatch.context() as mp:
        mp.setenv(SWITCH, "1" if enabled else "0")
        mp.setattr(store, "history_batch", delayed)
        mp.setattr(mr, "time", SimpleNamespace(monotonic=lambda: start + elapsed[0]))
        mp.setattr(nhl_board_pages, "time", mr.time)
        n, rows, stats = run(board, 60, allowance=allowance)
    return n, rows, stats, seen


@pytest.mark.parametrize("allowance,cost", [(11., .03725), (14.682, .04835), (17., .04835)])
def test_verified_pages_can_finish_inside_the_original_clock(board, monkeypatch, allowance, cost):
    total, baseline, _ = run(board, 60)
    coverage(board, 1)
    old, previous, prior, before = pressure(board, monkeypatch, False, allowance=allowance, read_cost=cost)
    n, rows, stats, after = pressure(board, monkeypatch, True, allowance=allowance, read_cost=cost)
    assert n == total == 173 and rows == baseline
    if allowance == 11:
        assert before == {"nhl": 79, "splits": 70}
        assert n == old + 25 and prior["nhl_wall_deferred"] == 28
    elif allowance < 17:
        assert old < n and prior["nhl_wall_deferred"]
    else:
        assert old == n and previous == rows
    assert all(b["offer"]["scope"] == "first_period" for a, b in zip(previous, rows) if a != b)
    assert all(a == b for a, b in zip(previous, rows) if "research_log" in a)
    assert stats["nhl_wait_limit_ms"] == prior["nhl_wait_limit_ms"] == round(allowance * 1000)
    assert "nhl_finish_limit_ms" not in stats and "nhl_wall_deferred" not in stats
    assert sum(after.values()) < sum(before.values())


def test_correction_and_duplicate_skater_drop_stored_games(board):
    root, _, players = board
    assert run(board)[0] == 173
    one, two = players[-4], players[-5]
    players.append(dict(one, id="nhl:nhl:9999999"))
    path = root / "splits" / "history.db"
    changed, = store.history(path, "nhl", two["id"], 40, as_of=ASOF)
    changed.update(known_at=at(5), observed_at=at(5))
    changed["context"]["base"] = "0"*64
    store.append(path, [changed])
    n, fresh, stats = run(board, 60)
    assert stats["nhl_board_splits_changed"] == 1
    assert n == 171
    assert all("research_log" not in r for r in fresh if r["offer"]["player"] in (one["name"], two["name"]))


def test_missing_page_confirmation_falls_back_to_current_reader(board):
    root, _, _ = board
    n, before, _ = run(board)
    (root / "splits" / nhl_board_pages.NAME).write_bytes(b"incomplete")
    current, after, stats = run(board)
    assert current == n and after == before
    assert not stats.get("nhl_board_splits_hit")


def test_quiet_large_and_opted_out_pages_use_only_existing_routes(board, monkeypatch):
    root, raw, players = board
    for toggle in (SWITCH, "SPORTS_NHL_MIDDLE_1227", "SPORTS_NHL_MIDDLE_PAGES_1230",
                   "SPORTS_NHL_BOARD_PAGES_1229", "SPORTS_NHL_UD_PRIMED_1230",
                   "SPORTS_NHL_PRIMED_FIRST_1228", "SPORTS_NHL_PERIOD_HINTS_1227"):
        with monkeypatch.context() as mp:
            mp.setenv(toggle, "0")
            assert "nhl_board_check_ms" not in run(board)[2]
    # Existing large and small paths are untouched, including a board
    # without 24 unlinked period skaters, or no shared deadline.
    assert "nhl_board_check_ms" not in run(board, allowance=None)[2]
    assert "nhl_board_check_ms" not in run(board, room=2048*len(raw)-1)[2]
    for fewer in (raw[25:], raw[:399]):
        assert "nhl_board_check_ms" not in run((root, fewer, players))[2]
    for row in raw:
        if row["offer"]["scope"] == "first_period":
            row["link"] = dict(player_id=players[int(row["offer"]["player"].split()[-1])]["id"], event_id="nhl:nhl:900")
    assert "nhl_board_check_ms" not in run(board)[2]
    assert not (root / nhl_board_pages.NAME).exists()
