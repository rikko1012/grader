"""PC-07 (cards audit, Dec 31, 2026): a forecast card names whom the player met and where, from the stored final box of that very player
and game. The receipt, the row and the chance stay byte for byte. Made-up players and games."""
from copy import deepcopy
from datetime import datetime, timezone

from sports.new_sports import history, member, store

NOW = "2026-12-11T09:00:00+00:00"
HIM = "nhl:nhl:9000001"


def box(event, opponent, home, *, player="9000001", day="05", seen="2026-12-06T08:00:00+00:00"):
    return history._row("nhl", "nhl", event, player, "Some Skater", 1, opponent, f"2026-12-{day}T00:00:00+00:00", seen,
                        {"hits": 2, "minutes": 14.0}, home=home, completed=True)


def doc(*events, player=HIM):
    games = [{"event_id": f"nhl:nhl:{e}", "start": "2026-12-05T00:00:00+00:00", "value": 2} for e in events]
    return {"rows": [{"row_id": "n-1", "offer": {"scope": "full_game"}, "forecast": {"id": "nsf-1", "p_over": .6},
                      "identity": {"player_id": player}, "history": {"games": games}, "policy": {"letter": "B"}},
                     {"row_id": "n-2", "offer": {"scope": "full_game"}, "research_log": {"player_id": player}}]}


def fill(d, path, known=None, room=10 ** 7, seconds=5, as_of=NOW):
    before = deepcopy(d)
    member.add_game_teams(d, path, "nhl", known if known is not None else {}, as_of, room, seconds)
    assert {k: v for k, v in d.items() if k != "game_teams"} == before            # no row, receipt or chance moved
    return d.get("game_teams")


def test_stored_games_name_the_opponent_and_an_unknown_one_stays_out(tmp_path):
    path = tmp_path / "history.db"
    store.append(path, [box(1, 15, True), box(2, 14, False), box(3, 8, True, player="9000002")])
    got = fill(doc(1, 2, 3, 4), path)
    assert got == {HIM: {"nhl:nhl:1": ["15", True], "nhl:nhl:2": ["14", False]}}   # 3 is another player's box, 4 is not stored


def test_the_newest_correction_known_then_counts(tmp_path):
    path = tmp_path / "history.db"
    store.append(path, [box(1, 15, True), box(1, 15, False, seen="2026-12-07T08:00:00+00:00"),
                        box(1, 14, True, seen="2026-12-12T08:00:00+00:00")])
    assert fill(doc(1), path) == {HIM: {"nhl:nhl:1": ["15", False]}}


def test_games_already_read_cost_no_lookup_and_a_full_board_goes_first(tmp_path):
    path = tmp_path / "history.db"
    store.append(path, [box(1, 15, True), box(2, 14, False)])
    known = {HIM: {"nhl:nhl:1": ["22", None]}}
    assert fill(doc(1, 2), path, known, seconds=0) == {HIM: {"nhl:nhl:1": ["22", None]}}
    assert fill(doc(1, 2), path, room=200) is None
    assert fill({"rows": []}, path) is None
