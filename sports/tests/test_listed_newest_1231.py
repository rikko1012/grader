"""truth-1231: an app's list row ends at the same last final game as the board row of the same prop. Made-up names only."""
import json
import time

import pytest

from sports import listed, listed_newest as newest, listed_research as research
from sports.tests.service_contract_1215 import web_record
from sports.tests.test_listing_continuity_1213 import KEY, NOW, PP, base, line, run, send  # noqa: F401
from sports.tests.test_period_inventory_1213 import read

DAY = 86400


def game(eid, at, value, opp="SA", lg="nba", stat="points", **kw):
    return dict(dict(event_id=f"{lg}:espn:{eid}", start_utc=listed.iso(at), season_type="regular", participation="played",
                     team={"abbr": "GS"}, opponent={"abbr": opp}, home=False, values={stat: value}), **kw)


def history(root, games, pid="77", lg="nba", as_of=NOW - 60):
    folder = root.parent / "snapshots" / lg / "history"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{lg}_player_espn_{pid}.json").write_text(json.dumps(dict(
        version=1, league=lg, player_id=f"{lg}:player:espn:{pid}", as_of=listed.iso(as_of), games=games)))


def whole():
    """Games 1-3 are in games.db. Game 7's stored box is partial there, so the list row never had it."""
    return [game(1, NOW - DAY, 0.0), game(2, NOW - 2 * DAY, 1.0), game(3, NOW - 3 * DAY, 2.0), game(7, NOW - 7 * DAY, 31.0),
            game(6, NOW - 6 * DAY, 50.0, season_type="preseason"), game(9, NOW - 9 * DAY, 44.0, participation="did_not_play"),
            game(10, NOW + DAY, 44.0), game(11, NOW - 11 * DAY, None)]


def test_a_game_whose_first_box_was_not_whole_is_back(base):
    root, _ = base
    send(root, PP, NOW, [line("points")])
    history(root, whole())
    proof = run(root, NOW)["research"]
    assert [g[2] for g in proof["series"][KEY][1]] == [0, 1, 2]                  # the first list stays: grades read it
    series, point = proof["newest"][KEY]
    assert [g[2] for g in series] == [0, 1, 2, 31] and point["n"] == 4 and series[-1][1] == "SA"
    assert all(type(g[2]) is int for g in series)
    days = " ".join(d for v in proof.get("game_days", {}).values() for d in v)
    assert "GS@SA" in days


def test_the_newest_game_is_added_first(base):
    root, db = base
    db.execute("UPDATE sports_game_games SET box_source='partial' WHERE event_id='1'")
    db.commit()
    send(root, PP, NOW, [line("points")])
    history(root, whole())
    proof = run(root, NOW)["research"]
    assert proof["series"][KEY][1][0][0] == listed.iso(NOW - 2 * DAY)[:10]
    assert proof["newest"][KEY][0][0][:1] + proof["newest"][KEY][0][0][2:] == [listed.iso(NOW - DAY)[:10], 0]
    assert proof["newest"][KEY][1]["through"] == listed.iso(NOW - DAY)[:10]


@pytest.mark.parametrize("case", ["off", "same", "no_file", "other_player", "newer_file", "broken", "no_opponent"])
def test_nothing_is_added_without_proof(base, case, monkeypatch):
    root, _ = base
    send(root, PP, NOW, [line("points")])
    games = whole()
    if case == "off":
        monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "0")
    if case == "same":
        games = games[:3]
    if case == "no_opponent":
        games[3]["opponent"] = None
    if case != "no_file":
        history(root, games, as_of=NOW + 3600 if case == "newer_file" else NOW - 60)
    path = root.parent / "snapshots" / "nba" / "history" / "nba_player_espn_77.json"
    if case == "broken":
        path.write_text("{")
    if case == "other_player":
        path.write_text(path.read_text().replace("nba:player:espn:77", "nba:player:espn:78"))
    proof = run(root, NOW)["research"]
    assert "newest" not in proof and proof["series"][KEY][1]


HOUR = 3600


@pytest.mark.parametrize("ago,seen,source,made,counts", [
    (HOUR / 3, 60, ["espn_gamelog"], 60, False),                  # began 20 minutes ago: the game log's row of a game still going on
    (4 * HOUR, 60, ["espn_gamelog"], 60, False),                  # it may be in overtime
    (4 * HOUR, 60, ["espn", "espn_gamelog"], 60, True),           # its box is settled
    (6 * HOUR, 60, ["espn_gamelog"], 60, True),                   # read after its certain end
    (7 * HOUR, 4 * HOUR, ["espn_gamelog"], 60, False),            # read 3 h after the start and perhaps not since
    (9 * HOUR, 6 * HOUR, ["espn_gamelog"], 60, True)])            # such a row was read again before this file was made
def test_a_game_still_going_on_never_enters(tmp_path, ago, seen, source, made, counts):
    root = tmp_path / "new_sports"
    root.mkdir()
    live = game(8, NOW - ago, 4.0, source=source, observed_at=listed.iso(NOW - seen))
    history(root, [live, *whole()], as_of=NOW - made)
    got = [g["event_id"] for g in newest.games_of(tmp_path / "snapshots" / "nba" / "history", "nba", "77", NOW)]
    assert ("nba:espn:8" in got) is counts and "nba:espn:1" in got


def test_the_row_of_an_unchecked_list_is_marked(base, monkeypatch):
    root, _ = base
    rows = dict(points=line("points"), double_double=line("double_double"), quarter=line("points", "q1"))
    send(root, PP, NOW, [rows["points"]])
    proof = run(root, NOW)["research"]
    for r in rows.values():
        proof["series"][research.binding("nba", r)] = proof["series"][KEY]
    got = {k: web_record("nba", r, book=PP, proof=proof, at=NOW + 5) for k, r in rows.items()}
    assert all(r["history"]["l5"] for r in got.values())
    assert got["double_double"]["history_part"] is got["quarter"]["history_part"] is True and "history_part" not in got["points"]
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "0")
    assert "history_part" not in web_record("nba", rows["double_double"], book=PP, proof=proof, at=NOW + 5)


def test_quarters_and_app_only_stats_are_left_alone(base):
    root, _ = base
    rows = [line("points", "q1"), line("ud_7540d786231be34e")]
    log = {}
    assert not any(newest.covers("nba", r[8]) and r[10] == "full_game" for r in rows)
    research.compute(base[1], "nba", [line("points")], NOW, time.monotonic() + 2, log=log)
    assert list(log) == [KEY]


def test_an_nfl_game_without_a_target_counts_as_zero():
    """The box names nobody without a touch. The history's own rule: he played and has no receiving line = 0 receptions."""
    first = [("1", listed.iso(NOW - DAY), 3, "CLE"), ("3", listed.iso(NOW - 15 * DAY), 2, "PIT")]
    full = [game(1, NOW - DAY, 3.0, "CLE", "nfl", "rec"), game(2, NOW - 8 * DAY, 0.0, "BAL", "nfl", "rec"),
            game(3, NOW - 15 * DAY, 2.0, "PIT", "nfl", "rec")]
    assert [(x[2], x[3]) for x in newest.merge(first, full, "rec")] == [(3, "CLE"), (0, "BAL"), (2, "PIT")]
    unknown = [dict(full[1], values={}), full[0], full[2]]
    assert newest.merge(first, unknown, "rec") is None                            # no value is never a 0


def test_games_are_matched_by_id_and_a_corrected_final_wins():
    first = [("1", listed.iso(NOW - DAY), 20, "SA"), ("2", listed.iso(NOW - DAY - 60), 11, "BOS")]
    got = newest.merge(first, [game(1, NOW - DAY + 300, 22.0)], "points")
    assert [(x[0], x[2]) for x in got] == [("1", 22), ("2", 11)]
    many = [game(i, NOW - i * DAY, float(i)) for i in range(1, 40)]
    assert len(newest.merge(first, many, "points")) == newest.GAMES


def test_out_of_time_adds_nothing_at_all(tmp_path):
    root = tmp_path / "new_sports"
    root.mkdir()
    history(root, whole())
    log = {KEY: ("77", "points", "99", NOW + 5400, [("1", listed.iso(NOW - DAY), 0, "SA")])}
    folder = tmp_path / "snapshots" / "nba" / "history"
    assert newest.extension(folder, "nba", log, NOW, time.monotonic() + 5)[KEY][0]
    assert newest.extension(folder, "nba", log, NOW, time.monotonic() - 1) == {}


# ---- the member's side: facts move, the number does not

def test_the_card_shows_every_game_and_no_number_moves(base, monkeypatch):
    root, _ = base
    send(root, PP, NOW, [line("points")])
    history(root, whole())
    proof = run(root, NOW)["research"]
    row = line("points")
    row[11] = 1.5
    on = web_record("nba", row, book=PP, proof=proof, at=NOW + 5)
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "0")
    off = web_record("nba", row, book=PP, proof=proof, at=NOW + 5)
    assert "history_newest" not in off and off["history"] == on["history"] and off["history"]["l10"]["n"] == 3
    assert on["history_newest"]["l10"] == dict(n=4, over=2, under=2, push=0) and on["history_newest"]["avg"] == 34 / 4
    assert {k: v for k, v in on.items() if k != "history_newest"} == off
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "1")
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_GRADES_1231", "1")
    moved = web_record("nba", row, book=PP, proof=proof, at=NOW + 5)
    assert "history_newest" not in moved and moved["history"] == on["history_newest"]
    assert moved["point_estimate"]["n"] == 4 and on["point_estimate"]["n"] == 3


# ---- the stored final itself (SCOUT_LISTED_NEWEST_GRADES_1231 only)

@pytest.mark.parametrize("stored,body,switch,again", [
    (("partial", None, "post"), ("full", True), "1", True), (("partial", None, "post"), ("full", True), "0", False),
    (("full", "x", "post"), ("full", True), "1", False), (("partial", None, "post"), ("partial", True), "1", False),
    (("full", None, "post"), ("full", False), "1", False), (None, ("full", True), "1", False)])
def test_a_final_stored_too_early_is_stored_again_once(stored, body, switch, again, monkeypatch):
    from sports import worker
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_GRADES_1231", switch)

    class Db:
        def one(self, sql, args):
            assert args == ("nba", "9")
            return dict(zip(("box_source", "ended_at", "state"), stored)) if stored else None

    raw = {"header": {"competitions": [{"boxscoreSource": body[0]}]}, "meta": {"lastPlayWallClock": "2026-12-01T00:00:00Z" if body[1] else None}}
    assert worker._stored_early(Db(), {"key": "nba"}, "9", raw) is again
