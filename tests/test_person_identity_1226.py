"""An athlete's grade must stay theirs when a teammate has a similar display name."""
from copy import deepcopy
from itertools import permutations

import pytest

import grade_every as g
from tests.test_grading_markets_1226 import offer, replay
from tests.test_standard_line_1223 import own


def pair(sport, names, stat="points"):
    a = offer(1, sport, stat, "prizepicks", stat.title(), name=names[0], mean=27)
    b = offer(2, sport, stat, "underdog", stat.title(), name=names[1], mean=11)
    for ix, row in enumerate((a, b)):
        row["player"]["key"] = f"provider-{ix}"
    return a, b


def separate(a, b):
    assert g.person(a) != g.person(b)
    for x, y in ((a, b), (b, a)):
        assert replay(x, y) == [replay(x)[0], replay(y)[0]]
    assert replay(a, b)[0]["side"] == "over" and replay(a, b)[1]["side"] == "under"


@pytest.mark.parametrize("sport", ["nba", "nfl", "wnba", "cbb", "cfb", "nhl", "mlb", "soccer", "tennis",
                                   "cs2", "lol", "dota", "valorant", "cod"])
@pytest.mark.parametrize("names", [("山田", "林"), ("Игрок7", "Тренер7")])
def test_unicode_names_and_shared_ascii_fragment_never_merge(sport, names):
    separate(*pair(sport, names))


@pytest.mark.parametrize("sport,authority", [
    ("cfb", "espn"), ("cbb", "espn"), ("wnba", "espn"), ("nhl", "nhl"), ("mlb", "mlb"),
    ("nba", "player:espn"), ("nfl", "player:espn"), ("soccer", "player:espn"),
    ("tennis", "player:espn"), ("cod", "breakingpoint"), ("valorant", "vlr"),
    ("cs2", None), ("lol", None), ("dota", None),
])
def test_different_verified_players_same_team_and_start(sport, authority):
    a, b = pair(sport, ("Athlete", "Athlete"))
    for i, row in enumerate((a, b), 1):
        pl = row["player"]
        if sport == "dota":
            pl.update(source_id=str(i))
        elif sport == "cs2":
            pl.update(id=i, key="athlete")
        elif sport == "lol":
            pl.update(id=f"p{i:016x}", key=f"p{i:016x}")
        else:
            prefix = "atp" if sport == "tennis" else sport
            pl["id"] = pl["key"] = f"{prefix}:{authority}:{i}"
    separate(a, b)
    # A provider's shared display key must not short-circuit the ID check.
    for row in (a, b):
        row["player"]["key"] = "shared"
    assert g.prop_key(a) != g.prop_key(b)
    separate(a, b)


@pytest.mark.parametrize("names", [("李", "王"), ("d1", "d!1")])
def test_cs2_stripped_card_keys_cannot_bypass_names(names):
    a, b = pair("cs2", names, "kills")
    for row in (a, b):
        row["player"]["key"] = "d1" if names[0] == "d1" else ""
    assert g.prop_key(a) != g.prop_key(b)
    separate(a, b)


def test_one_verified_alias_across_apps_keeps_its_form():
    a, b = pair("cfb", ("José Doe Jr.", "Jose Doe"), "pass_att")
    a["player"]["id"] = a["player"]["key"] = "cfb:espn:12"
    b["player"]["id"] = b["player"]["key"] = "cfb:prizepicks:45"
    b["history"] = {}
    for x, y in ((a, b), (b, a)):
        assert [s["projection"] for s in replay(x, y)] == [27, 27]
    # The binding is per pass. A later player's records never adopt that average.
    changed = deepcopy(a)
    changed["player"]["id"] = changed["player"]["key"] = "cfb:espn:90"
    changed["history"]["avg"] = 11
    assert [s["projection"] for s in replay(changed, b)] == [11, 11]


@pytest.mark.parametrize("names", [("さ", "ざ"), ("गौरव", "गरव")])
def test_voicing_and_nonlatin_vowels_survive_name_cleanup(names):
    separate(*pair("nba", names))


def test_unverified_spelling_cannot_choose_between_verified_namesakes(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    monkeypatch.setattr(g, "_OUT", {})
    a, b = pair("cfb", ("Same Name", "Same Name"), "pass_yds")
    c = offer(3, "cfb", "pass_yds", "dabble", "Pass Yards", name="Same Name")
    for row, pid in zip((a, b, c), ("cfb:espn:1", "cfb:espn:2", "cfb:prizepicks:3")):
        row["player"]["id"] = row["player"]["key"] = pid
    for rows in permutations((a, b, c)):
        assert replay(*rows) == [replay(r)[0] for r in rows]
    for row, p in zip((a, b, c), (.55, .62, .71)):
        row["scout"] = own(p, "B")
    for rows in permutations((a, b, c)):
        assert len({id(v) for v in g._leads("cfb", rows).values()}) == 3
        assert [r["scout"]["p_side"] for r in g.for_slips("cfb", rows)] == [r["scout"]["p_side"] for r in rows]


def test_same_dota_card_key_different_dltv_players():
    a, b = pair("dota", ("nickname", "nickname"), "kills")
    for i, row in enumerate((a, b), 10):
        row["player"].update(key="nickname", source_id=i)
    assert g.prop_key(a) != g.prop_key(b)
    separate(a, b)


def test_same_verified_player_on_two_apps_keeps_one_chance(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    monkeypatch.setattr(g, "_OUT", {})
    a, b = pair("cfb", ("José Doe Jr.", "Jose Doe"), "pass_yds")
    a["player"]["id"] = a["player"]["key"] = "cfb:espn:12"
    b["player"]["id"] = b["player"]["key"] = "cfb:underdog:82"
    for row, p in zip((a, b), (.55, .62)):
        row["scout"] = own(p, "B")
    for rows in ((a, b), (b, a)):
        assert [r["scout"]["p_side"] for r in g.for_slips("cfb", rows)] == [.55, .55]


@pytest.mark.parametrize("sport", ["cfb", "lol", "valorant"])
def test_unicode_handles_cannot_collapse_into_same_ascii_key(sport):
    a, b = pair(sport, ("Игрок7", "Тренер7"))
    for row in (a, b):
        row["player"]["key"] = "7"
    assert g.prop_key(a) != g.prop_key(b)
    separate(a, b)
