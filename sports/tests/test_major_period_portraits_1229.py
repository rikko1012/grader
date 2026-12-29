"""A native PP alias is independent of (often shared) art and cannot change a quote."""
import json

import pytest

from sports import board_images as images, listed


def actors(sport):
    name, club, other, role = ("First Player", "BOS", "MIA", "G") if sport == "nba" else ("Ball Runner", "BUF", "MIA", "RB")
    native = sport.upper() + "_player_" + "a"*24
    art = "https://static.prizepicks.com/images/players/" + sport.upper() + "/actor.webp"
    lines, players = [], []
    for i, (suffix, scope) in enumerate((("", "full_game"), ("1Q", "q1"), ("1H", "first_half"))):
        pid = str(44+i)
        players.append({"id":pid, "attributes":dict(name=name, display_name=name if i else "", team=club, position=role,
                        ppid=native, combo=False, league=sport.upper()+suffix, image_url=art)})
        lines.append([str(555+i), 2000000000, "432", pid, name, club, other, role, "example", "Example", scope, 1.5, True, True, 0])
    return players, lines


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_only_current_full_game_confirmations_escape_and_shared_art_stays_rejected(monkeypatch, sport):
    monkeypatch.setattr(images.cache, "get", lambda *a, **kw: {})
    players, rows = actors(sport)
    inv = images.Inventory("prizepicks")
    for p in players:
        inv.accept(p)
    assert inv.period_owners(sport, rows) == {"45":"44", "46":"44"}
    assert inv.images(sport, rows) == {}
    assert inv.period_owners(sport, rows[1:]) == {}
    assert inv.period_owners(sport, [rows[1], rows[0], rows[0]]) == {"45":"44"}
    assert inv.period_owners("nba" if sport == "nfl" else "nfl", rows) == {}
    assert not images.Inventory("underdog").period_owners(sport, rows)


@pytest.mark.parametrize("field, value", [(1, 2000000010), (2, "other"), (3, "999"), (4, "Other Player"),
                                          (5, "LAL"), (6, "NYK"), (7, "C"), (10, "full_game"), (14, 1)])
def test_any_disagreement_on_the_current_fixture_vetoes_the_alias(field, value):
    players, rows = actors("nba")
    inv = images.Inventory("prizepicks")
    for p in players:
        inv.accept(p)
    rows[1][field] = value
    assert "45" not in inv.period_owners("nba", rows)


@pytest.mark.parametrize("problem", ["duplicate", "second", "other", "wrong_sport", "combo", "name", "bad_role", "missing"])
def test_an_unavailable_or_conflicting_native_id_never_means_a_name_match(problem):
    players, rows = actors("nfl")
    if problem == "duplicate":
        players.append(players[1])
    elif problem == "second":
        players.append(dict(players[1], id="888"))
        rows.append(rows[1][:3] + ["888"] + rows[1][4:])
    else:
        field, value = {"other": ("ppid", "NFL_player_"+"b"*24), "wrong_sport": ("ppid", "NBA_player_"+"a"*24),
                        "combo": ("combo", True), "name": ("display_name", "Other"), "bad_role": ("position", "QB"),
                        "missing": ("ppid", None)}[problem]
        players[1]["attributes"][field] = value
    inv = images.Inventory("prizepicks")
    for p in players:
        inv.accept(p)
    assert "45" not in inv.period_owners("nfl", rows)


def test_optional_aliases_leave_before_a_ladder_or_quote(tmp_path, monkeypatch):
    body = dict(league="nfl", book="prizepicks", rows=[[1]], ladders=[["lead"]], images={"a": ["url"]})
    monkeypatch.setattr(listed, "MAX_BYTES", len(json.dumps(body, separators=(",", ":"))))
    listed.write(tmp_path, "nfl", "prizepicks", dict(body, portrait_owners={"45":"44"}))
    assert json.loads(listed._path(tmp_path, "nfl", "prizepicks").read_bytes()) == body
