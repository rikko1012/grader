"""Both ID and label must match. Opponent-only evidence cannot alias the selected athlete."""

import pytest
from sports.expansion_history import resolve


ROWS = [
    (
        74594,
        "Karan Singh",
        "Karan (IND) Singh",
        69413,
        "Robert Strombachs",
        "b1a96abf-92ec-4a09-a2da-85086eb9d8a6",
    ),
    (
        50384,
        "Alvaro Gullien Meza",
        "Alvaro Guillen Meza",
        93336,
        "Carlos Eduardo Lino",
        "8f6569b0-648a-4d40-b31e-dbf936de72b7",
    ),
    (
        79979,
        "Victor Remondy Pagotto",
        "Victor Hugo Remondy Pagotto",
        25199,
        "Nicolas Kicker",
        "fcef8539-7615-4aaa-824a-057c1c8c9848",
    ),
]
TIME = "2026-12-14T13:30:00Z"


def source(pid, name, opp, other):
    return dict(
        competition="atp_challenger",
        event_id="atp:365scores:atp_challenger:9183:4921405",
        start=TIME,
        participants=[dict(id=f"atp:player:365scores:{n}", name=v) for n, v in ((pid, name), (opp, other))],
    )


def offer(name, rival, uid):
    return dict(
        sport="tennis",
        competition="ATP Challenger Blumenau",
        platform="underdog",
        start=TIME,
        player_id="tennis:underdog:" + uid,
        tour="atp",
        stat="games_won",
        player=name,
        opponent=rival,
    )


@pytest.mark.parametrize("pid,name,label,opp,other,uid", ROWS)
def test_reconciled_athlete(pid, name, label, opp, other, uid, monkeypatch):
    m = source(pid, name, opp, other)
    o = offer(label, other, uid)
    assert resolve(o, [m])["player_id"] == m["participants"][0]["id"]
    assert resolve(dict(o, player_id="tennis:underdog:other"), [m]) is None
    assert resolve(o, [source(888, name, opp, other)]) is None
    assert resolve(o, [dict(m, start="2026-12-14T16:00:00Z")]) is None
    assert resolve(o, [m, dict(m, event_id=m["event_id"] + "1")]) is None
    monkeypatch.setenv("SCOUT_TENNIS_NAMES_1213", "0")
    assert resolve(o, [m]) is None


def test_hong_spelling_is_checked_only_against_sach():
    m = source(86156, "Tai Leonard Sach", 25644, "Seong Chan Hong")
    o = offer("Tai Leonard Sach", "Seongchan Hong", "549b10dc-0e1b-45be-b6c9-a3d924909e15")
    assert resolve(o, [m])["player_id"] == m["participants"][0]["id"]
    assert resolve(dict(o, player_id="tennis:underdog:other"), [m]) is None
    assert resolve(o, [source(86157, "Tai Leonard Sach", 25644, "Seong Chan Hong")]) is None
    assert resolve(offer("Seongchan Hong", "Tai Leonard Sach", "other"), [m]) is None
