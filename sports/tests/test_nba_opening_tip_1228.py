"""A complete, matched NBA opening board can precede the first fixture-clock stat."""
from copy import deepcopy

import pytest

from sports import listed
from sports.tests.test_nba_combo_tip_1226 import slate
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


@pytest.fixture(autouse=True)
def single_tips(monkeypatch):
    monkeypatch.delenv("SPORTS_PP_NBA_SINGLE_TIP", raising=False)
    monkeypatch.delenv("SPORTS_PP_NBA_OPENING_1228", raising=False)


def opening(lead=3600):
    doc, refs = slate()
    doc["data"].pop(-3)  # Only the two opposing singles, no combo.
    refs["game"]["start_time"] = listed.iso(NOW + lead)
    for i, quote in enumerate(doc["data"][-2:]):
        player = doc["included"][i-2]["attributes"]
        player["ppid"] = f"NBA_player_abc123{i}"
        attrs = quote["attributes"]
        attrs.update(league_ppid="NBA", game_id=refs["game"]["external_game_id"], event_type="team",
                     projection_type="Single Stat", description=("SAS", "GSW")[i],
                     start_time=listed.iso(NOW + lead + 600), line_score=27.5 + i)
        pra = deepcopy(quote)
        pra["id"] = str(2001 + i)
        pra["attributes"].update(stat_type="Pts+Rebs+Asts", stat_display_name="PRA", line_score=45.5)
        if i == 0:
            attrs["allowed_wager_types"] = "over"
        doc["data"].append(pra)
        refs[f"points{i}"], refs[f"pra{i}"], refs[f"player{i}"] = attrs, pra["attributes"], player
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, refs


@pytest.mark.parametrize("reverse", [False, True])
def test_opposing_openers_keep_individual_terms_and_earlier_clock(tmp_path, reverse):
    doc, _ = opening()
    if reverse:
        doc["data"].reverse()
    report, table = publish(tmp_path, doc, "nba")
    assert report["state"] == "ok"
    assert report["expected"] == report["published"] == report["same"] == 4
    assert not report["changed"] and not report["missing"]
    rows = {row[0]: row for row in table["rows"]}
    for i in range(2):
        for base, stat, label, line in ((1001, "points", "Points", 27.5+i), (2001, "pra", "PRA", 45.5)):
            row = rows[str(base+i)]
            assert row[1:4] == [NOW+3600, "999", str(101+i)]
            assert row[5:7] == (["GSW", "SAS"] if not i else ["SAS", "GSW"])
            assert row[8:] == [stat, label, "full_game", line, True, True, 0]


@pytest.mark.parametrize("lead", [1, 0, -1, -599, -600])
def test_opening_board_expires_at_the_earlier_lock(tmp_path, lead):
    doc, _ = opening(lead)
    report, table = publish(tmp_path, doc, "nba")
    assert report["state"] == "ok" and not report["started_fixture"]
    assert report["expected"] == report["same"] == len(table["rows"]) == (4 if lead > 0 else 0)
    assert report["locked_fixture"] == (4 if -600 < lead <= 0 else 0)


@pytest.mark.parametrize("part,field,value", [
    ("pra0", "game_id", "NBA_game_wrong"), ("points1", "description", "SAS"),
    ("points1", "event_type", "combo"), ("pra1", "projection_type", "Fantasy Score"),
    ("points0", "is_live", None), ("points0", "in_game", True), ("points0", "is_promo", True),
    ("points1", "start_time", listed.iso(NOW+4199)), ("pra1", "start_time", listed.iso(NOW+4201)),
    ("pra1", "start_time", listed.iso(NOW+4200.123)), ("pra0", "stat_display_name", "Points"),
    ("points1", "allowed_wager_types", ["over", "other"]), ("pra0", "odds_type", "demon"),
    ("pra1", "line_score", 0), ("points1", "line_score", None), ("pra0", "league_ppid", "NFL"),
    ("player0", "ppid", "CMBO_group_pair"), ("player1", "ppid", "NBA_player_abc1230"),
    ("player1", "name", "One Player"), ("player1", "league", "NBA1H"), ("player1", "combo", True),
    ("player0", "name", "One Player + Two Player"), ("player1", "display_name", "Different Player"),
    ("player0", "name", "A"*160+" B"), ("player1", "position", "G\nF"),
    ("player0", "team", "SAS"), ("game", "is_live", True), ("meta", "game_id", "NBA_game_wrong"),
    ("duration", "name", "1Q"),
])
def test_unverified_pair_leaves_the_gap_visible(tmp_path, part, field, value):
    doc, refs = opening()
    refs[part][field] = value
    report, table = publish(tmp_path, doc, "nba")
    assert not table["rows"] and not table.get("ladders")
    assert report["state"] == "partial" and report["missing"]


@pytest.mark.parametrize("case", ["absent", "same_stat", "duplicate", "two_games", "one_team",
                                  "disabled", "disabled_parent", "unverified_lock"])
def test_no_inference_from_incomplete_or_ambiguous_markets(tmp_path, monkeypatch, case):
    doc, refs = opening(0 if case == "unverified_lock" else 3600)
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PP_NBA_OPENING_1228", "0")
    elif case == "disabled_parent":
        monkeypatch.setenv("SPORTS_PP_NBA_SINGLE_TIP", "0")
    elif case == "same_stat":
        refs["pra0"].update(stat_type="Points", stat_display_name="Points")
    elif case == "duplicate":
        doc["data"].append(deepcopy(doc["data"][-1]))
    elif case == "two_games":
        game = deepcopy(doc["included"][-3])
        game["id"] = "998"
        doc["included"].append(game)
        doc["data"][-1]["relationships"]["game"]["data"]["id"] = game["id"]
    elif case == "one_team":
        refs["player0"]["team"] = "SAS"
        refs["points0"]["description"] = refs["pra0"]["description"] = "GSW"
    else:
        doc["data"].pop()
    doc["meta"]["total_count"] = len(doc["data"])
    report, table = publish(tmp_path, doc, "nba")
    assert not table["rows"] and not report["locked_fixture"]
    assert report["state"] == "partial" and report["missing"] > 0


def test_openers_cannot_confirm_a_shifted_combo(tmp_path):
    doc, _ = opening()
    pair = slate()[0]["data"][-3]
    pair["attributes"]["league_ppid"] = "NBA"
    doc["data"].append(pair)
    doc["meta"]["total_count"] += 1
    report, table = publish(tmp_path, doc, "nba")
    assert {r[0] for r in table["rows"]} == {"1001", "1002", "2001", "2002"}
    assert report["missing"] == 1 and report["state"] == "partial"


def test_expired_price_would_still_raise_an_alert(tmp_path, monkeypatch):
    from sports import listed_coverage

    doc, _ = opening(0)
    real = listed_coverage.Read._locked_nba

    def verify(self):
        real(self)
        self._compare("nba", "standard", ["1001"])

    monkeypatch.setattr(listed_coverage.Read, "_locked_nba", verify)
    report, _ = publish(tmp_path, doc, "nba")
    assert report["locked_fixture"] == 4
    assert report["unexpected"] == 1 and report["state"] == "partial"
