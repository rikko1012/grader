"""Verify the linkage itself. Fixtures here use actual public event and athlete keys."""

from copy import deepcopy

import pytest

from sports import expansion_history as h
from sports import tennis_draw_links as dl

NOW = "2026-12-14T23:44:11Z"
LATER = "2026-12-16T10:30:00Z"

ATP = [
    (
        "353798",
        "e2f6dab0-e8af-4602-a3fc-ee0ccd1fe77a",
        "James van Herzeele",
        "M Rifqi Fitriadi",
        "4922026",
        "90142",
        "James Van Herzeele",
        "74568",
        "M Rifki Fitriadi",
    ),
    (
        "353799",
        "4a4c4212-edb6-4e0b-ab30-b01124fcfc99",
        "Spencer Johnson",
        "Seongchan Hong",
        "4922028",
        "80912",
        "Spencer Johnson",
        "25644",
        "Seong Chan Hong",
    ),
]
WTA = [
    ("297611", "229fb5ce-3126-4736-8b82-bbe7c43be038", "Vendula Valdmannova", "77631", "Vendula Valdmannova"),
    ("234854", "67e4d2b6-b7ef-4118-bd72-e2e09435e629", "Tina Nadine Smith", "75154", "Tina Smith"),
]


def offer(b, e, p, name, rival, start, tour=None, competition=None):
    return dict(
        sport="tennis",
        platform=b,
        player=name,
        opponent=rival,
        player_id=f"tennis:{b}:{p}",
        event_id=f"tennis:{b}:{e}",
        competition=competition,
        tour=tour,
        start=start,
        observed_at=NOW,
        stat="games_won",
        scope="set1",
        variant="balanced" if b == "underdog" else "standard",
    )


def make_fixture(case):
    if case < 2:
        e, p, name, rival, mid, pid, spelling, oid, other = ATP[case]
        o = offer("underdog", e, p, name, rival, "2026-12-15T03:00:00Z", "atp", "ATP Challenger Nonthaburi 4")
        m = dict(
            event_id=f"atp:365scores:atp_challenger:7862:{mid}",
            status="scheduled",
            start=o["start"],
            name="Nonthaburi",
            competition="atp_challenger",
            participants=[
                dict(id="atp:player:365scores:" + pid, name=spelling),
                dict(id="atp:player:365scores:" + oid, name=other),
            ],
        )
        return o, [], m
    p, u, n, pid, spelling = WTA[case - 2]
    other = WTA[3 - case]
    o = offer("prizepicks", "210936", p, n, other[2], "2026-12-16T09:00:00Z")
    b = offer("underdog", "353514", u, n, other[2], o["start"], "wta", "WTA 125K Limoges")
    m = dict(
        event_id="wta:365scores:wta125:6192:4921592",
        status="scheduled",
        start=o["start"],
        name="Limoges Challenger",
        competition="wta125",
        participants=[
            dict(id="wta:player:365scores:" + pid, name=spelling),
            dict(id="wta:player:365scores:" + other[3], name=other[4]),
        ],
    )
    return o, [b], m


def verified(o, others, m, *extra):
    return dl.checked([o, *others], [m, *extra], NOW).lookup(o, o)


@pytest.mark.parametrize("case", range(4))
def test_observed_book_participants_and_starts(case):
    o, b, m = make_fixture(case)
    expected = dict(event_id=m["event_id"], competition=m["competition"], player_id=m["participants"][0]["id"])
    assert h.resolve(o, [m]) is None  # replay resolver remains exactly as it was
    assert verified(o, b, m) == expected
    assert verified(o, b, dict(m, participants=m["participants"][::-1])) == expected
    if b:
        assert h.resolve(b[0], [m]) == expected
    for k, v in dict(
        start=LATER,
        observed_at="2026-12-14T23:39:10Z",
        player_id=o["player_id"] + "2",
        opponent="Some Other Player",
        player=o["player"] + " Jr",
        competition_code="elsewhere",
    ).items():
        assert not verified(dict(o, **{k: v}), b, m)
    for k, v in dict(start=LATER, status="cancelled", name="Another tournament").items():
        assert not verified(o, b, dict(m, **{k: v}))
    for ix in (0, 1):
        for k in ("id", "name"):
            wrong = deepcopy(m)
            wrong["participants"][ix][k] += "2"
            assert not verified(o, b, wrong)
    # The opponent cannot simultaneously be playing someone else either.
    concurrent = deepcopy(m)
    concurrent["event_id"] += "1"
    concurrent["participants"][0] = dict(name="Other Player", id="other-id")
    assert not verified(o, b, m, concurrent)
    assert not verified(o, b, m, dict(m, event_id=m["event_id"] + "3"))
    assert not verified(
        o, b, m, dict(m, event_id=m["event_id"] + "3", start=m["start"].replace(":00:00Z", ":10:00Z"))
    )


@pytest.mark.parametrize("case", [2, 3])
def test_missing_conflicting_or_old_confirmation(case):
    o, [b], m = make_fixture(case)
    assert not verified(dict(o, competition="Unrelated"), [b], m)
    assert not verified(o, [], m)
    for k, v in dict(
        start=LATER,
        observed_at="2026-12-14T23:39:10Z",
        player_id="tennis:underdog:abc",
        tour="atp",
        competition="WTA 125K Elsewhere",
        player="Other Name",
        opponent="Other Name",
        variant="boost",
    ).items():
        assert not verified(o, [dict(b, **{k: v})], m)
    assert not verified(o, [b, dict(b, event_id=b["event_id"] + "1")], m)
    assert not verified(
        o,
        [b],
        m,
        dict(
            m,
            event_id="wta:espn:wta:504-2026:187598",
            competition="wta",
            name="Open BLS de Limoges",
            start=LATER,
            participants=[
                dict(name=x["player"], id="wta:player:espn:" + str(i))
                for i, x in enumerate((o, dict(o, player=o["opponent"])))
            ],
        ),
    )
    old = {"x": dict(identity=verified(o, [b], m), event=m, current_draw_link=dl.context(o))}
    assert dl.recheck(old, {"x": o}, {"x": o}, dl.checked([o], [m], NOW)) == {}


@pytest.mark.parametrize("case", range(4))
def test_rollbacks(monkeypatch, case):
    o, b, m = make_fixture(case)
    for flag in ("SCOUT_TENNIS_CURRENT_DRAW", "SCOUT_TENNIS_NAMES_1213"):
        with monkeypatch.context() as mp:
            mp.setenv(flag, "0")
            links = dl.checked([o, *b], [m], NOW)
            assert not links or not links.lookup(o, o)
