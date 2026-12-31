"""PC-08 / C4 (cards audit, Dec 31, 2026): one game has one day on a card. The listing series stays bound to the UTC day; the card prints
the day at the arena, and home / away where the match says it. Made-up players."""
import json

import pytest

import player_research
import workspace_listings as lists
from history_point import offer_stats

NOW = 1799000000                                 # Jan 3, 2027
GAMES = [["2027-01-01", "POR", 9.0], ["2026-12-30", "SAC", 7.0], ["2026-12-28", "POR", 11.0], ["2026-12-26", "DEN", 4.0]]


def view(days=None, games=GAMES, league="nba", team="UTA", opp="POR"):
    row = ["offer", NOW + 3600, "game", "a", "One Player", team, opp, "G", "points", "Points", "q1", 8.5, 1, 1, 0]
    point = {"model": "history-p1", "n": len(games), "through": games[0][0], "projection": 7.9}
    series = {offer_stats.binding(league, row): ["123", games, point]}
    research = dict(v=1, league=league, at=NOW - 60, series=series, **({"game_days": days} if days is not None else {}))
    return lists.build(league, None, dict(books=[dict(v=1, book="underdog", league=league, at=NOW, rows=[row])], research=research), NOW)


def opened(v, monkeypatch):
    monkeypatch.setattr(lists.time, "time", lambda: NOW)
    (key,) = v["cards"]
    st, raw = lists._line(v, *key)
    assert st == 200
    return json.loads(raw)


# Jan 1, 03:00Z = the evening of Dec 31, 2026; Dec 28 is an afternoon game
DAYS = {"2027-01-01": ["POR@UTA 03:00", "BOS@NYK 03:00"], "2026-12-30": ["UTA@SAC 03:00"], "2026-12-28": ["UTA@POR 20:30"], "2026-12-26": ["DEN@UTA 03:00"]}


def test_every_tab_gets_the_arenas_day(monkeypatch):
    doc = opened(view(DAYS), monkeypatch)
    got = [(g["date"], g["opponent"], g["value"], g.get("home")) for g in doc["history"]["series"]]
    assert got == [("2026-12-31", "POR", 9.0, True), ("2026-12-29", "SAC", 7.0, False), ("2026-12-28", "POR", 11.0, False),
                   ("2026-12-25", "DEN", 4.0, True)]
    assert [g["date"] for g in doc["h2h"]["series"]] == ["2026-12-31", "2026-12-28"]
    research = player_research.for_line(None, doc)
    assert [(g["date"], g.get("home")) for g in research["series"]] == [(g[0], g[3]) for g in got]


def test_the_stored_days_and_every_count_stay(monkeypatch):
    a, b = view(DAYS), view()
    assert a["cards"] == b["cards"] and json.loads(next(iter(a["cards"].values()))[1]) == GAMES
    x, y = opened(a, monkeypatch), opened(b, monkeypatch)
    assert x["record"] == y["record"] and x["record"].get("point_estimate", {}).get("through") in (None, "2027-01-01")
    assert {k: x["history"][k] for k in ("tally", "avg", "scope")} == {k: y["history"][k] for k in ("tally", "avg", "scope")}


@pytest.mark.parametrize("days", [None, {}, {"2027-01-01": "broken"}, {"2027-01-01": [None, "POR", "@UTA 03:00", "POR@UTA", 3]}, []])
def test_a_file_from_before_still_loads(monkeypatch, days):
    doc = opened(view(days), monkeypatch)
    assert [g["date"] for g in doc["history"]["series"]] == [g[0] for g in GAMES]
    assert all("home" not in g for g in doc["history"]["series"])


def test_two_matches_of_one_opponent_on_one_utc_day(monkeypatch):
    """The opponent's afternoon game and its evening game before can share a UTC day: the player's own team settles it, else nothing is said."""
    both = {"2026-12-28": ["POR@BOS 03:00", "UTA@POR 20:30"]}
    rows = opened(view(both), monkeypatch)["history"]["series"]
    assert rows[2]["date"] == "2026-12-28" and rows[2]["home"] is False
    traded = {"2026-12-28": ["POR@BOS 03:00", "NYK@POR 20:30"]}          # he played for another club then
    rows = opened(view(traded), monkeypatch)["history"]["series"]
    assert rows[2]["date"] == "2026-12-28" and "home" not in rows[2]


def test_the_other_boxes_of_the_card_use_the_same_day():
    days = lists._game_days("nba", {"game_days": DAYS})
    assert lists._dated(days, None, "UTA", row=["2026-12-30", "SAC", [1, 2]]) == ["2026-12-29", "SAC", [1, 2]]
    assert lists._dated(days, None, "UTA", row=["2026-12-28", "POR", [1]]) == ["2026-12-28", "POR", [1]]
