"""An earlier PrizePicks NBA price must never inherit the delayed fixture lock."""
from copy import deepcopy

import pytest

from history_point import ladders
from sports import listed
from sports.tests.test_nba_single_tip_1226 import shooting
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def slate(kind="standard", period=False):
    doc, r = shooting()
    del doc["data"][-4:-2]
    doc["meta"]["total_count"] = len(doc["data"])
    r["game"].update(status="created", start_time=listed.iso(NOW + 4200))
    r["meta"]["status"] = "created"
    r["single"]["start_time"] = r["game"]["start_time"]
    r["shot"].update(start_time=listed.iso(NOW + 3600), odds_type=kind,
                     allowed_wager_types="over" if kind != "standard" else "under_or_over")
    if period:
        r["player"]["league"] = "NBA1Q"
        r["duration"]["name"] = "1Q"
        next(x for x in doc["included"] if x["type"] == "league" and x["id"] == "9091")["attributes"]["name"] = "NBA1Q"
        for a in (r["single"], r["shot"]):
            a.update(event_type="team_with_duration", description="GSW 1Q",
                     stat_type="Points", stat_display_name="Points")
    return doc, r


def rows(table, now=NOW):
    return table["rows"] + [r for _, choices in ladders.unpack(table, now) for _, r in choices]


@pytest.mark.parametrize("kind,period", [("standard", False), ("goblin", False), ("demon", False), ("demon", True)])
@pytest.mark.parametrize("flip", [False, True])
def test_earliest_independent_lock_and_original_terms(tmp_path, kind, period, flip):
    doc, _ = slate(kind, period)
    if flip:
        doc["data"].reverse()
    report, table = publish(tmp_path, doc, "nba")
    assert report["expected"] == report["same"] == 2 and report["state"] == "ok"
    by_id = {r[0]: r for r in rows(table, NOW + 3599)}
    assert by_id["1002"][1] == NOW + 4200
    assert by_id["1900"][1] == NOW + 3600
    assert by_id["1900"][10:14] == ["q1" if period else "full_game", 16, True, True if kind == "standard" else None]
    if kind != "standard":
        assert not list(ladders.unpack(table, NOW + 3600))


@pytest.mark.parametrize("where,field,value", [
    ("single", "game_id", None), ("single", "description", "SAS"), ("shot", "description", "SAS"),
    ("shot", "game_id", "NBA_game_other"), ("shot", "event_type", "combo"), ("shot", "league_ppid", "NFL"),
    ("single", "event_type", "combo"), ("game", "is_live", True), ("meta", "status", "scheduled"),
    ("shot", "start_time", listed.iso(NOW + 3599)), ("shot", "start_time", listed.iso(NOW + 3601)),
    ("shot", "start_time", listed.iso(NOW + 3600).replace("Z", ".100Z")),
    ("single", "is_live", None), ("shot", "is_promo", True), ("shot", "in_game", True),
    ("player", "combo", True), ("player", "team", "SAC"), ("player", "league", "NBA1Q"),
])
def test_unverified_earlier_ordinal_is_not_recovered(tmp_path, where, field, value):
    doc, r = slate("demon")
    r[where][field] = value
    _, table = publish(tmp_path, doc, "nba")
    assert all(row[0] != "1900" for row in rows(table))


@pytest.mark.parametrize("case", ["no_anchor", "same_stat", "new_id", "duplicate", "same_clock", "off",
                                  "closed", "after", "wrong_duration", "same_player_different_period"])
def test_no_guessing_or_extension(tmp_path, monkeypatch, case):
    doc, r = slate()
    if case == "no_anchor":
        doc["data"].pop(-2)
    elif case == "same_stat":
        r["single"].update(stat_type="FG Attempted", stat_display_name="FG Attempted")
    elif case == "new_id":
        dup = deepcopy(doc["included"][-1])
        dup["id"] = "124"
        doc["included"].append(dup)
        doc["data"][-2]["relationships"]["new_player"]["data"]["id"] = "124"
    elif case == "duplicate":
        doc["data"].append(deepcopy(doc["data"][-2]))
    elif case == "same_clock":
        r["single"]["start_time"] = r["shot"]["start_time"]
    elif case == "off":
        monkeypatch.setenv("SPORTS_PP_EARLY_NBA_1227", "0")
    elif case in ("closed", "after"):
        at = NOW if case == "closed" else NOW - 1
        r["single"]["start_time"] = r["game"]["start_time"] = listed.iso(at + 600)
        r["shot"]["start_time"] = listed.iso(at)
    elif case == "wrong_duration":
        r["duration"]["name"] = "1Q"
    else:
        doc, r = slate("demon", True)
        r["single"].update(event_type="team", description="GSW")
    doc["meta"]["total_count"] = len(doc["data"])
    _, table = publish(tmp_path, doc, "nba")
    assert all(row[0] != "1900" for row in rows(table))


@pytest.mark.parametrize("raw,period", [("1Q Points", True), ("Points ", False)])
def test_a_different_spelling_does_not_supply_an_independent_stat(tmp_path, raw, period):
    doc, r = slate("standard", period)
    r["shot"].update(stat_type=raw, stat_display_name="Points")
    _, table = publish(tmp_path, doc, "nba")
    assert [row[0] for row in rows(table)] == ["1002"]


@pytest.mark.parametrize("kind,period", [("standard", False), ("goblin", False), ("demon", True)])
@pytest.mark.parametrize("lag", [-1, 0, 1, 599, 600])
def test_late_quotes_count_the_parent_lock_without_claiming_play(tmp_path, kind, period, lag):
    doc, r = slate(kind, period)
    r["game"]["start_time"] = listed.iso(NOW - lag)
    r["single"]["start_time"] = r["shot"]["start_time"] = listed.iso(NOW - lag + 600)
    report, table = publish(tmp_path, doc, "nba")
    assert report["state"] == "ok" and not report["started_fixture"]
    assert report["locked_fixture"] == (2 if 0 <= lag < 600 else 0)
    assert report["expected"] == report["same"] == len(rows(table)) == (2 if lag < 0 else 0)


@pytest.mark.parametrize("where,key,value", [
    ("game", "is_live", True), ("meta", "status", "scheduled"),
    ("meta", "game_id", "different"), ("shot", "game_id", "different"),
    ("shot", "event_type", "wrong"), ("player", "league", "NBA1H"),
    ("shot", "start_time", listed.iso(NOW + 581)),
    ("shot", "start_time", listed.iso(NOW + 580).replace("Z", ".333Z")),
])
def test_bad_fixture_still_alerts(tmp_path, where, key, value):
    doc, r = slate("demon")
    r["game"]["start_time"] = listed.iso(NOW - 20)
    r["single"]["start_time"] = r["shot"]["start_time"] = listed.iso(NOW + 580)
    r[where][key] = value
    report, table = publish(tmp_path, doc, "nba")
    assert not rows(table) and report["state"] == "partial" and report["missing"] >= 1


def test_expired_publication_remains_an_alarm(monkeypatch, tmp_path):
    from sports import listed_coverage
    doc, r = slate("demon")
    r["game"]["start_time"] = listed.iso(NOW - 20)
    r["single"]["start_time"] = r["shot"]["start_time"] = listed.iso(NOW + 580)
    real = listed_coverage.Read._locked_nba

    def verify(self):
        real(self)
        self._compare("nba", "standard", ["1002"])
    monkeypatch.setattr(listed_coverage.Read, "_locked_nba", verify)
    report, _ = publish(tmp_path, doc, "nba")
    assert report["locked_fixture"] == 2
    assert report["unexpected"] == 1 and report["state"] == "partial"
