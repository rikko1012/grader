"""PC-07 (cards audit, Dec 31, 2026): a forecast card names whom the player met and where, from the stored final box of that very player
and game. The receipt, the row and the chance stay byte for byte. Made-up players and games."""
from copy import deepcopy
from datetime import datetime, timezone

from sports.new_sports import game_teams, history, member, store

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
    game_teams.add(d, path, "nhl", known if known is not None else {}, as_of, room, seconds)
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
    assert fill(doc(1), path, known) == {HIM: {"nhl:nhl:1": ["15", True]}}          # read without home or away: its box has it
    assert fill(doc(1, 2), path, room=200) is None
    assert fill({"rows": []}, path) is None
    two = doc(1)
    other = doc(3, player="nhl:nhl:9000002")["rows"][0]
    two["rows"].insert(0, dict(other, policy={}))
    store.append(path, [box(3, 8, True, player="9000002")])
    full = fill(deepcopy(two), path)
    assert set(full) == {HIM, "nhl:nhl:9000002"}
    room = member._size(two) + 128 + member._size({HIM: full[HIM]}) + 5
    assert set(fill(two, path, room=room)) == {HIM}                 # short of space: the graded player keeps his, never all or nothing


def test_the_whole_build_names_the_games_and_moves_nothing_else(tmp_path):
    """Through member.build and the current-quote pass: the research pass still runs, a forecast row gets its games named, and every
    row (receipt, projection, chance, policy, history) equals the one built without the stored boxes."""
    from datetime import timedelta
    from sports.new_sports import current_quotes
    from sports.tests import test_new_sports_member_1211 as sample
    sample.clock()
    o = sample.offer("wnba")
    r = sample.receipt(o)
    sample.offers_file(tmp_path, "wnba", [o])
    sample.put(tmp_path, r)
    env, now = sample.on("wnba"), datetime.now(timezone.utc)
    plain = member.build(tmp_path, "wnba", now=now, env=env)
    row, = plain["rows"]
    pid, shown = row["identity"]["player_id"], [g["event_id"] for g in row["history"]["games"]]
    assert "forecast" in row and "game_teams" not in plain

    games = []
    for i, g in enumerate(r["inputs"][:3]):
        game = history._row("wnba", "espn", g["event_id"].split(":")[2], pid.split(":")[2], "Some Player", 1, 20 + i, g["start"],
                            g["known_at"], {"pts": g["value"], "min": 30.0}, home=i == 0, completed=True)
        games.append(game)
    store.append(tmp_path / "wnba" / "history.db", games)
    doc = member.build(tmp_path, "wnba", now=now, env=env)
    assert "research_unavailable" not in doc["counts"] and "game_teams_unavailable" not in doc["counts"]
    assert doc["game_teams"] == {pid: {shown[i]: [str(20 + i), i == 0] for i in range(3)}}
    assert doc["rows"][0]["forecast"] == row["forecast"] and doc["rows"][0]["history"] == row["history"]
    assert doc["rows"][0].get("policy") == row.get("policy") and doc["rows"][0]["offer"] == row["offer"]
    member.write(tmp_path / "wnba" / member.SNAPSHOT_NAME, doc)
    served = current_quotes.current(tmp_path, "wnba", env, now + timedelta(seconds=1))
    assert served["rows"] and served["game_teams"] == doc["game_teams"]
    for flag in ("1", "0"):                                          # the research switch takes it off a file built before, too
        import json
        status, body = member.board(tmp_path, "wnba", env=dict(env, SCOUT_RESEARCH_1220=flag), now=now)
        assert status == 200 and ("game_teams" in json.loads(body)) == (flag == "1")
    off = member.build(tmp_path, "wnba", now=now, env=dict(env, SCOUT_RESEARCH_1220="0"))
    assert "game_teams" not in off


def test_the_research_pass_hands_over_what_it_read(tmp_path):
    """A listing row's own games fill the same list, through the real reader (its wrapper once dropped the argument)."""
    from sports.new_sports import member_research as mr
    from sports.tests import test_research_athlete_boxes as boxes
    seen, real = [], mr._attach
    mr._attach = lambda *a, **k: (seen.append(a[-1]), real(*a, **k))[1]
    try:
        game, built = boxes.build(tmp_path, "mlb", "hits", "hits")
    finally:
        mr._attach = real
    assert "research_unavailable" not in built["counts"] and built["rows"][0]["research_log"]
    assert seen == [{game["player_id"]: {game["event_id"]: [str(game["opponent"]), game["context"]["home"]]}}]
