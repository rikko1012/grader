"""A historical team's chance must survive a cold alias index without a weaker identity test."""
from datetime import date
import json
import sys
from types import SimpleNamespace

import pytest

import hltv
import matchid
import research_cs2 as R
import research_focus as focus


MATCH, TEAM, OPP = 2400283, 12916, 13117
BOOK, OTHER = "Betclic Apogee Esports", "Apogee Esports"
OPPONENT = "Inner Circle"
ALIAS = dict(name=BOOK, hltv_name="Betclic", team_id=TEAM, proof="Verified platform spelling")
SECOND = dict(ALIAS, name=OTHER)
# Official November 17 series, kills/deaths/headshots on Nuke and Mirage.
PLAYERS = [
    (18070, "Demho", (6, 13, 4), (6, 17, 4)),
    (18979, "Prism", (10, 15, 5), (12, 13, 4)),
    (20960, "ex1st", (6, 15, 3), (11, 18, 6)),
    (21763, "ultimate", (7, 14, 2), (25, 15, 7)),
    (22473, "Qlocuu", (14, 14, 6), (14, 13, 8)),
]


@pytest.fixture
def sample(monkeypatch, tmp_path):
    monkeypatch.setattr(R.cache, "fetch", lambda key, read, *a, **kw: read())
    monkeypatch.setitem(sys.modules, "cs2_roles", SimpleNamespace(card_role=lambda *a, **kw: None))

    def forbidden(*args, **kw):
        pytest.fail("Historical alias lookup must not initialize HLTV or make another read")

    monkeypatch.setattr(hltv, "_connect", forbidden)
    monkeypatch.setattr(matchid, "_ensure", forbidden)
    monkeypatch.setattr(matchid, "_IDENT", {})
    monkeypatch.setattr(matchid, "_ALIAS_T", {"sig": None, "fwd": {}, "rev": {}, "checked": 0.})

    def run(*, quote=(OPPONENT, BOOK, .635), aliases=(ALIAS, SECOND), team=TEAM, ready=False,
            conflict=False, second_id=None, omit_id=False, entry=MATCH, opponent=OPPONENT,
            opponent_id=OPP, players=PLAYERS, first_id=None):
        path = tmp_path / f"teams-{len(list(tmp_path.iterdir()))}.json"
        if aliases is not None:
            path.write_text(json.dumps({"aliases": aliases}), encoding="utf8")
        monkeypatch.setattr(matchid, "ALIASES_PATH", path)
        monkeypatch.setattr(matchid, "ready", lambda: ready)
        teams = [(TEAM, "Betclic"), (OPP, OPPONENT)]
        if conflict:
            teams.append((99999, BOOK))
        if ready:
            index = matchid._build_index(teams, [])
            monkeypatch.setattr(matchid, "_index", lambda: index)
        else:
            monkeypatch.setattr(matchid, "_index", forbidden)

        rows = []
        for pid, name, first, second in players:
            for n, plate, stats, score in ((1, "Nuke", first, 5), (2, "Mirage", second, 9)):
                kills, deaths, hs = stats
                tid = second_id if n == 2 and second_id is not None else team
                if pid == PLAYERS[0][0] and first_id is not None:
                    tid = first_id
                rows.append((MATCH, "2026-11-17", n, plate, pid, name, tid, "Betclic",
                             kills, deaths, None, hs, score, 13, 0, 2))
        monkeypatch.setattr(R, "OPP_LOADER", lambda name, since: (OPP, rows))
        data = R.opponent_rows(OPPONENT, today=date(2026, 12, 31))
        data["team_id"] = opponent_id
        if omit_id:
            for series in data["series"]:
                series.pop("team_id", None)
        raw = R.similar({"opp_name": opponent, "prop": "hs", "scope": "12"}, data, {entry: quote})
        doc = focus._public(raw, "cs2", "similar", {"player": "sausol"})
        return data["series"], doc["data"]["rows"] if doc else []
    return run


@pytest.mark.parametrize("quote", [(OPPONENT, BOOK, .635), (OTHER, OPPONENT, .365),
                                   ("Inner Circle Esports", BOOK, .635)])
def test_cold_public_history_equals_warm_for_both_prices(sample, quote):
    source, cold = sample(quote=quote)
    _, warm = sample(quote=quote, ready=True)
    assert cold == warm and len(cold) == 5
    assert [r["win_p"] for r in cold] == [.365] * 5
    assert {s.get("team_id") for s in source} == {TEAM}
    assert {r["player"]: r["value"] for r in cold} == {
        "Demho": 8, "Prism": 9, "ex1st": 9, "ultimate": 9, "Qlocuu": 14}
    assert all(r["result"] == "L" and r["line"] is None for r in cold)
    assert all(not {"team_id", "id", "player_id", "match_id", "aliases", "proof"}.intersection(r) for r in cold)


@pytest.mark.parametrize("args", [
    {"team": 99999}, {"omit_id": True}, {"entry": MATCH + 1},
    {"first_id": 99999}, {"opponent_id": None}, {"opponent_id": TEAM},
    {"quote": ("Inner Circle Academy", BOOK, .635)}, {"quote": (BOOK, OTHER, .365)},
    {"quote": (OPPONENT, BOOK + " Academy", .635)}, {"quote": (OPPONENT, BOOK, 1.01)},
    {"aliases": None}, {"aliases": []}, {"aliases": [dict(ALIAS, proof="")]},
    {"aliases": [dict(ALIAS, proof="  ")]}, {"aliases": [dict(ALIAS, team_id=None)]},
    {"aliases": [dict(ALIAS, proof=True)]}, {"aliases": [dict(ALIAS, name=[BOOK])]},
    {"aliases": [dict(ALIAS, hltv_name=["Betclic"])]},
    {"aliases": [dict(ALIAS, hltv_name="")]},
    {"aliases": [{k: v for k, v in ALIAS.items() if k != "proof"}]},
    {"aliases": [dict(ALIAS, hltv_name="Another Team")]},
    {"aliases": [dict(ALIAS, team_id=99999)]},
    {"aliases": [ALIAS, dict(ALIAS, team_id=99999)]},
    {"aliases": [dict(ALIAS, team_id=99999), ALIAS]},
    {"aliases": [ALIAS, dict(ALIAS, hltv_name="Other", team_id=88888)]},
    {"aliases": [ALIAS, dict(ALIAS, name=OPPONENT)]},
    {"aliases": [ALIAS, dict(ALIAS, name="BETCLIC-APOGEE ESPORTS", team_id=99999)]},
    {"aliases": [ALIAS, dict(ALIAS, name=OPPONENT, hltv_name="Other", team_id=99999)]},
    {"quote": ("Inner Circle Esports", BOOK, .635),
     "aliases": [ALIAS, dict(ALIAS, name="Inner Circle Esports", hltv_name="Other", team_id=99999)]},
    {"ready": True, "conflict": True},
])
def test_no_price_without_an_unambiguous_authenticated_pair(sample, args):
    _, rows = sample(**args)
    assert len(rows) == 5 and all(r["win_p"] is None for r in rows)


def test_mixed_team_ids_never_authenticate_a_series(sample):
    source, rows = sample(second_id=99999)
    assert not source and not rows


@pytest.mark.parametrize("players", [PLAYERS[:-1], PLAYERS + PLAYERS[:1]])
def test_partial_or_duplicated_players_cannot_supply_a_verified_five(sample, players):
    source, rows = sample(players=players)
    assert len(source) == len(rows) == 4
    assert all(r["win_p"] is None and r["spot"] is None for r in rows)


def test_warm_canonical_resolution_remains_authoritative(sample):
    _, warm = sample(ready=True)
    _, exact = sample(quote=("Betclic", OPPONENT, .365), aliases=[])
    assert len(warm) == 5 and warm == exact and all(r["win_p"] == .365 for r in warm)
