"""Regression checks for the 2026-12-13 tennis audit. Pair must be known before lock."""

from copy import deepcopy
import json
from pathlib import Path
import pytest
from sports.expansion_challenger import parse_games, parse_stats
from sports.expansion_history import resolve
from sports.contracts import StatObservation

AT = "2026-12-13T13:12:00Z"
START = "2026-12-14T09:00:00Z"

# Provider id, provider label, offered label, opponent id, opponent label, book participant
PAIRS = [
    (
        74905,
        "Luis Carlos Alvarez",
        "Luis Carlos Alvarez Valdes",
        81680,
        "Lucas Andrade Da Silva",
        "dc836109-812d-4ef2-8826-96483bca046c",
    ),
    (
        70030,
        "Juan Manzano",
        "Juan Cruz Martin Manzano",
        68193,
        "Arthur Cazaux",
        "67a04ef7-1c4c-4e06-9645-52a31862a548",
    ),
    (50338, "Vadyrn Ursu", "Vadym Ursu", 72379, "Antoine Ghibaudo", "cf0eae9f-d756-4fe4-9b2d-3797e720a0bf"),
    (
        75154,
        "Tina Smith",
        "Tina Nadine Smith",
        75874,
        "Diana Martynov",
        "67e4d2b6-b7ef-4118-bd72-e2e09435e629",
    ),
    (
        30026,
        "Jil Belen Teichmann",
        "Jil Teichmann",
        73210,
        "Alice Tubello",
        "bdb62be6-a91a-49f1-bbba-e3141c51d336",
    ),
]


def objects(index):
    pid, src, label, opp, rival, uid = PAIRS[index]
    tour, lvl, event = (
        ("atp", "atp_challenger", "ATP Challenger Guanzate")
        if index < 3
        else ("wta", "wta125", "WTA 125K Limoges")
    )
    players = [dict(id=f"{tour}:player:365scores:{n}", name=v) for n, v in [(pid, src), (opp, rival)]]
    match = dict(
        start=START, event_id=f"{tour}:365scores:{lvl}:9182:4921410", competition=lvl, participants=players
    )
    o = dict(
        sport="tennis",
        platform="underdog",
        start=START,
        tour=tour,
        competition=event,
        player=label,
        opponent=rival,
        player_id="tennis:underdog:" + uid,
        stat="aces",
        scope="full_game",
    )
    return o, match, players


@pytest.mark.parametrize("index", range(len(PAIRS)))
def test_names_and_reversed_pair(index, monkeypatch):
    o, m, players = objects(index)
    assert resolve(o, [m]) == dict(
        competition=m["competition"], event_id=m["event_id"], player_id=players[0]["id"]
    )
    rev = dict(o, player=o["opponent"], opponent=o["player"], player_id="tennis:underdog:other")
    assert resolve(rev, [m])["player_id"] == players[1]["id"]
    assert resolve(rev, [dict(m, participants=players[::-1])])["player_id"] == players[1]["id"]
    monkeypatch.setenv("SCOUT_TENNIS_NAMES_1213", "0")
    assert resolve(o, [m]) is None and resolve(rev, [m]) is None
    assert resolve(dict(o, player=players[0]["name"]), [m])


def test_no_weak_joins():
    o, m, players = objects(4)
    pp = dict(o, tour=None, competition=None, platform="prizepicks", player_id="tennis:prizepicks:202412")
    assert resolve(pp, [m])["player_id"] == players[0]["id"]
    for x in [
        dict(o, player="Jil T."),
        dict(o, player_id="tennis:underdog:bad"),
        dict(o, tour="atp"),
        dict(o, opponent="Alice Tubello II"),
        dict(o, start="2026-12-14T11:00:01Z"),
        dict(o, opponent=o["player"]),
        dict(o, platform="other"),
    ]:
        assert resolve(x, [m]) is None
    for edited in [dict(players[0], id="wta:player:365scores:42"), dict(players[0], name="J. Doe")]:
        assert resolve(o, [dict(m, participants=[edited, players[1]])]) is None
    assert resolve(o, [m, dict(m, event_id=m["event_id"] + "2")]) is None
    assert resolve(o, [dict(m, participants=[*players, players[1]])]) is None


def sample():
    b = json.loads((Path(__file__).parent / "fixtures/expansion_365.json").read_text())
    return b, parse_games(b, AT)["atp_challenger"].matches[0]


def splits(b, m):
    rec = parse_stats(b, m, AT, serve_splits=True).records
    assert all(isinstance(r, StatObservation) and not r.validate() and r.known_at == AT for r in rec)
    assert [r for r in rec if r.stat not in ("first_serve_in", "second_serve_opportunities")] == parse_stats(
        b, m, AT
    ).records
    return {
        (r.participant_id.split(":")[-1], r.stat): r.value
        for r in rec
        if r.stat in ("first_serve_in", "second_serve_opportunities")
    }


def test_opportunities_include_double_faults_and_reconcile():
    b, m = sample()
    assert splits(b, m) == {
        ("74804", "first_serve_in"): 31,
        ("74804", "second_serve_opportunities"): 21,
        ("73601", "first_serve_in"): 39,
        ("73601", "second_serve_opportunities"): 19,
    }
    # A feed that already counts faults in both second serve/return denominators.
    for row in b["statistics"]:
        if row["competitorId"] == 74804 and row["name"] == "2nd Serve Points Won":
            row["value"] = "5/21 (24%)"
        if row["competitorId"] == 73601 and row["name"] == "2nd Return Points Won":
            row["value"] = "16/21 (76%)"
    assert splits(b, m)[("74804", "second_serve_opportunities")] == 21
    b["statistics"].append(dict(b["statistics"][0], filterId=2, value="1"))
    assert len(splits(b, m)) == 4


@pytest.mark.parametrize(
    "bad",
    [
        "duplicate",
        "reversed",
        "bad_df",
        "bad_return",
        "bad_first",
        "no_second",
        "ace",
        "sum",
        "missing",
        "duplicate_game",
        "negative",
    ],
)
def test_no_split_when_incomplete_or_conflicting(bad):
    b, m = sample()
    rows = b["statistics"]

    def stat(name):
        return next(r for r in rows if r["name"] == name)

    if bad == "duplicate":
        rows.append(deepcopy(stat("1st Serve Points Won")))
    elif bad == "bad_df":
        stat("Double Faults")["value"] = "3"
    elif bad == "bad_return":
        stat("2nd Return Points Won")["value"] = "7/16 (44%)"
    elif bad == "bad_first":
        stat("1st Serve Points Won")["value"] = "20/31"
    elif bad == "no_second":
        rows.remove(stat("2nd Serve Points Won"))
    elif bad == "reversed":
        m["participants"].reverse()
    elif bad == "ace":
        stat("Aces")["value"] = "26"
    elif bad == "sum":
        stat("1st Serve Points Won")["value"] = "21/31 (68%)"
    elif bad == "missing":
        rows.remove(stat("Double Faults"))
    elif bad == "duplicate_game":
        b["games"].append(deepcopy(b["games"][0]))
    elif bad == "negative":
        stat("Double Faults")["value"] = "-1"
    assert not splits(b, m)
