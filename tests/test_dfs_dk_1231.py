"""Offline DK salary imports, including mixed position and daylight-saving cases."""
import csv
import io
import pytest

from dfs_sources import draftkings as dk


HEADER = "Position,Name + ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame"
GAME = "DEN@MIN 12/31/2026 08:15PM ET"
OTHER = "LAC@CLE 12/31/2026 10:00PM ET"
LOCK = "2027-01-01T01:15:00Z"


@pytest.fixture(autouse=True)
def freeze(monkeypatch):
    monkeypatch.setattr(dk, "_now", lambda: "2026-12-01T15:00:00Z")


def row(pid=12345, name="A. O’Neil, Jr.", position="PG/SG", roster="PG/SG/G/UTIL",
        salary=7000, team="DEN", game=GAME, average="34.50"):
    return [position, f"{name} ({pid})", name, str(pid), roster, str(salary), game, team, average]


def sheet(*rows):
    out = io.StringIO(newline="")
    out.write("\ufeff" + HEADER + "\r\n")
    csv.writer(out).writerows(rows)
    return out.getvalue()


def classic():
    return sheet(row(12346, "A. León", "C", "C/UTIL", 4200, "CLE", OTHER, ""), row())


def showdown(position="PG", slot="UTIL"):
    lines = []
    for i in range(6):
        arg = dict(position=position, team=("DEN", "MIN")[i % 2], name=f"Player {i}")
        lines += [row(20+i, roster="CPT", salary=10500, **arg),
                  row(30+i, roster=slot, salary=7000, **arg)]
    return lines


def test_classic():
    slate, players = dk.import_csv(classic(), "nba", start="2026-12-31T20:15:00-05:00")
    assert slate["id"].startswith("csv-") and slate["site"] == "draftkings"
    assert slate["start"] == LOCK and slate["format"] == "classic"
    assert [g["away"] for g in slate["games"]] == ["DEN", "LAC"]
    assert players[0]["team"] == "CLE" and players[0]["opponent"] == "LAC"
    assert players[0]["game"] == slate["games"][1]["id"] and "average" not in players[0]
    assert players[1]["id"] == "12345" and players[1]["average"] == 34.5
    assert players[1]["name"] == "A. O’Neil, Jr." and players[1]["positions"] == ["PG", "SG"]
    assert players[1]["salary"] == 7000 and players[1]["game"] == slate["games"][0]["id"]
    assert "url" not in slate and "prize" not in slate
    assert dk.import_csv(classic(), "nba")[0]["id"] == slate["id"]
    assert dk.import_csv(classic().replace("7000", "7600"), "nba")[0]["id"] != slate["id"]


@pytest.mark.parametrize("sport,pos,roster", [
    ("nba", "SG/SF", "SG/SF/G/F/UTIL"), ("cbb", "G/F", "G/F/UTIL"),
    ("nfl", "D/ST", "D/ST"), ("nfl", "TE", "TE/FLEX"),
    ("cfb", "WR", "WR/FLEX/S-FLEX"), ("cfb", "QB", "QB/S-FLEX"),
    ("nhl", "G", "G"), ("nhl", "LW", "W/UTIL"), ("nhl", "RW", "RW/UTIL"),
])
def test_official_positions(sport, pos, roster):
    data = sheet(row(position=pos, roster=roster), row(999, "B", pos, roster, team="LAC", game=OTHER))
    _, players = dk.import_csv(data, sport)
    assert players[0]["positions"] == pos.replace("D/ST", "DST").split("/")


@pytest.mark.parametrize("sport,pos,slot", [
    ("nba", "PG/SF", "UTIL"), ("nfl", "K", "FLEX"), ("nhl", "G", "FLEX"),
    ("cfb", "K", "UTIL"), ("cbb", "G", "UTIL"),
])
def test_captain_is_one_athlete(sport, pos, slot):
    slate, players = dk.import_csv(sheet(*showdown(pos, slot)), sport)
    assert len(players) == 6 and len(slate["games"]) == 1 and slate["format"] == "showdown"
    assert players[0]["salary"] == 7000 and players[0]["captain_salary"] == 10500
    assert players[0]["captain_id"] == "20" and players[0]["id"] == "30"
    assert players[0]["average"] == 34.5


@pytest.mark.parametrize("old,new", [
    ("Player 0 (20)", "Player 0 (30)"), ("10500", "10499"), ("CPT,", "PG/G/UTIL,"),
    ("MIN,34.50", "DEN,34.50"), ("PG,", "SG,"), ("10500", "99999"),
    ("Player 0", "=1+2"), ("PG,", "C/PG/PG,"), ("PG,", "C/G,"),
])
def test_captain_conflicts_fail_the_whole_sheet(old, new):
    with pytest.raises(ValueError):
        dk.import_csv(sheet(*showdown()).replace(old, new, 1), "nba")


def test_classic_defense_export_padding():
    defense = row(102, "Eagles ", "DST", "DST", 3000, "PHI", GAME.replace("DEN", "PHI"))
    other = row(103, "Second Team", "DST", "DST", 2900, "CLE", OTHER)
    for combined in ("Eagles  (102)", "Eagles (102)"):
        defense[1] = combined
        _, players = dk.import_csv(sheet(defense, other), "nfl")
        assert (players[0]["name"], players[0]["id"]) == ("Eagles", "102")


def test_showdown_repeated_spaces_keep_slot_identity():
    rows = showdown("DST", "FLEX")
    rows[0][1:3] = ["Team Name   (20)", "Team  Name "]
    rows[1][1:3] = ["Team  Name (30)", "Team Name"]
    _, players = dk.import_csv(sheet(*rows), "nfl")
    assert (players[0]["name"], players[0]["id"], players[0]["captain_id"]) == ("Team Name", "30", "20")


@pytest.mark.parametrize("combined", [
    "Eagle  (102)", "eagles (102)", "Eagles (103)", "Eagles (10 2)",
    "Eagles(102)", "Eagles (102) extra", "Eag les (102)", "Eagles\t(102)",
])
def test_padded_names_still_require_exact_name_and_id(combined):
    defense = row(102, "Eagles ", "DST", "DST", 3000, "PHI", GAME.replace("DEN", "PHI"))
    defense[1] = combined
    with pytest.raises(ValueError):
        dk.import_csv(sheet(defense, row(103, "Other", "DST", "DST", team="CLE", game=OTHER)), "nfl")


def test_duplicate_and_incomplete():
    for text in [sheet(*showdown()[:-1]), sheet(*showdown(), showdown()[0]), sheet(row(), row()),
                 sheet(*showdown(), row(99, "Bench", "C", "C/UTIL", 4000, "CLE", OTHER)),
                 sheet(row(), row(12345, "B", team="CLE", game=OTHER)),
                 sheet(row(), row(12346, "B", team="DEN", game=OTHER.replace("CLE", "DEN")))]:
        with pytest.raises(ValueError):
            dk.import_csv(text, "nba")


@pytest.mark.parametrize("original,replacement", [
    ("Game Info", "Salary"), ("Name + ID", "Unknown"), ("12345", "001"),
    ("PG/SG/G/UTIL", "C/UTIL"), ("PG/SG/G/UTIL", "PG/SG/G/G/UTIL"),
    ("PG/SG/G/UTIL", "PG/SG/F/UTIL"), ("7000", "0"), ("7000", "50001"),
    ("7000", "1000.50"), ("34.50", "NaN"), ("34.50", "1e20"), ("34.50", "=33+1"),
    ("A. León", "<div>"), ("A. León", "'=1+1"), ("A. León", "A.\tB."), ("A. León", "A\u202eB"),
    ("A. León", "A" * 101), ("LAC@CLE", "LAC@BOS"), ("LAC@CLE", "LAC@LAC"),
    ("12/31/2026", "02/29/2025"), ("PM ET", "PM"), ("PM ET", "PM EDT"), ("PM ET", "PM PST"),
    ("08:15PM", "24:15PM"), ("12/31/2026", "12/31/9999"),
])
def test_invalid_classic_rows(original, replacement):
    with pytest.raises(ValueError):
        dk.import_csv(classic().replace(original, replacement), "nba")


@pytest.mark.parametrize("data", [None, [], b"abc", "/path.csv", "https://example.org/file",
                                  pytest.param("a" * (512 * 1024 + 1), id="oversized"),
                                  pytest.param("é" * (270 * 1024), id="oversized-utf8"), "\x00", HEADER + '\n"a'])
def test_bounded_data_only(data):
    with pytest.raises(ValueError):
        dk.import_csv(data, "nba")


def test_reject_wrong_sport_or_start_and_elapsed(monkeypatch):
    with pytest.raises(ValueError):
        dk.import_csv(classic(), "cbb")
    for start in ("2026-12-31T20:15:00", "2027-01-01T01:15:01Z", "2027-01-01T01:15:00+03:69", "bad-date"):
        with pytest.raises(ValueError):
            dk.import_csv(classic(), "nba", start=start)
    monkeypatch.setattr(dk, "_now", lambda: LOCK)
    with pytest.raises(ValueError):
        dk.import_csv(classic(), "nba")


def test_new_york_dst_gap_and_fold():
    for day in ("03/14/2027 02:15AM ET", "11/07/2027 01:15AM ET", "01/31/2027 01:15PM EDT"):
        with pytest.raises(ValueError):
            dk._csv_event("BUF@NE " + day)
    assert dk._csv_event("BUF@NE 11/07/2027 01:15AM EST")["start"] == "2027-11-07T06:15:00Z"
    assert dk._csv_event("BUF@NE 11/07/2027 01:15AM EDT")["start"] == "2027-11-07T05:15:00Z"
    assert dk._csv_event("BUF@NE 07/04/2027 12:00PM ET")["start"] == "2027-07-04T16:00:00Z"
