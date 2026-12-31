"""Offline contract for FanDuel Players List imports. No network or entry."""
import pytest

from dfs_sources import fanduel as fd


HEADER = ("Id,Position,First Name,Nickname,Last Name,FPPG,Played,Salary,Game,Team,Opponent,"
          "Injury Indicator,Injury Details,Min Exposure,Max Exposure,Projected Ownership,Roster Position\n")
WR = '11-101,WR,Jo,"Jo Doe, Jr.",Doe,12.35,6,6500,PIT@BUF,BUF,PIT,Q,Foot,,,,WR/FLEX\n'
DEF = '11-102,D,New,New York,Club,6.2,4,4000,NYJ@NE,NYJ,NE,,,,,,DEF\n'
TEXT = HEADER + WR + DEF
T0 = "2032-01-12T17:59:59Z"
T1 = "2032-01-12T18:00:00Z"
T2 = "2032-01-12T21:00:00Z"
STARTS = {"PIT@BUF": T2, "NYJ@NE": T1}


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(fd, "_now", lambda: T0)


def test_exact_draft_ids_positions_salary_and_earliest_clock():
    slate, pool = fd.import_csv("\ufeff" + TEXT.replace("\n", "\r\n"), "nfl", start=STARTS)
    assert (slate["id"], slate["format"], slate["site"], slate["start"]) == ("11", "classic", "fanduel", T1)
    assert {g["id"]: g["start"] for g in slate["games"]} == STARTS
    assert pool[0] == {"id": "11-101", "name": "Jo Doe, Jr.", "team": "BUF", "opponent": "PIT",
                       "positions": ["WR"], "game": "PIT@BUF", "salary": 6500, "average": 12.35,
                       "out": False, "status": "Q"}
    assert pool[1]["positions"] == ["DST"]
    assert not any(k in slate for k in ("fee", "prize", "capacity"))
    assert not any(k in pool[0] for k in ("chance", "units", "projection"))


def test_global_lock_does_not_invent_start_times():
    slate, _ = fd.import_csv(TEXT, "nfl", start="2032-01-12T13:00:00-05:00")
    assert slate["start"] == T1
    assert all(g["start"] is None for g in slate["games"])
    slate, _ = fd.import_csv(TEXT, "nfl")
    assert slate["start"] is None and all(g["start"] is None for g in slate["games"])


@pytest.mark.parametrize("start", [T0, T0[:-1], "today", "", 0, {}, {"PIT@BUF": T1},
                                   "2032-01-12T13:00:00-04:60",
                                   {**STARTS, "NYJ@NE": T0}, {**STARTS, "NE@NYJ": T2},
                                   {**STARTS, "NYJ@NE": "2032-01-12"},
                                   {**STARTS, "NYJ@NE": "9999-12-31T23:00:00-03:00"}])
def test_incomplete_or_closed_schedule_rejected(start):
    with pytest.raises(ValueError):
        fd.import_csv(TEXT, "nfl", start=start)


@pytest.mark.parametrize("sport,pos,roster,out", [
    ("nba", "PG/SG", "PG/SG", ["PG", "SG"]), ("nba", "SG/SF", "SF", ["SF"]),
    ("nba", "PG/SG", "PG / SG", ["PG", "SG"]),
    ("nfl", "D/ST", "DEF", ["DST"]), ("nhl", "RW", "W/UTIL", ["RW"]),
    ("nhl", "G", "G", ["G"]), ("nhl", "C", "C/UTIL", ["C"]),
    ("cbb", "G/F", "G/F", ["G", "F"]), ("cfb", "TE", "WR/SFLEX", ["WR"]),
])
def test_eligibility_and_unavailable(sport, pos, roster, out):
    r1 = WR.replace(",WR,", f",{pos},").replace("WR/FLEX", roster).replace(",Q,", ",O,")
    r2 = DEF.replace(",D,", f",{pos},").replace(",DEF", "," + roster).replace("6.2,4", "NaN,0")
    _, pool = fd.import_csv(HEADER + r1 + r2, sport)
    assert pool[0]["positions"] == out and pool[0]["out"] and pool[0]["status"] == "OUT"
    assert "average" not in pool[1]


def test_explicit_single_game_has_the_correct_multiplier():
    multi = WR.replace("WR/FLEX", "MVP/FLEX")
    slate, pool = fd.import_csv(HEADER + multi, "nfl", start={"PIT@BUF": T1})
    assert slate["format"] == "showdown"
    assert pool[0]["captain_salary"] == 9750 and pool[0]["salary"] == 6500
    assert pool[0]["captain_id"] == "11-101"
    with pytest.raises(ValueError):
        fd.import_csv(HEADER + multi + DEF, "nfl")


def test_repeat_receipt_is_counted_once():
    _, pool = fd.import_csv(TEXT + WR, "nfl")
    assert len(pool) == 2


@pytest.mark.parametrize("text", [
    "", None, "x" * 1000001, "é" * 500001, HEADER, HEADER + WR, TEXT + "\x00",
    TEXT.replace("Salary", "Id"), TEXT.replace("Nickname", "Player"), TEXT + "a,b", TEXT + '"unclosed',
    TEXT.replace("11-102", "12-102"), TEXT.replace("11-102", "11-101"), TEXT.replace("11-102", "=A5"),
    TEXT.replace("11-102", "11-1０２"), TEXT.replace("6500", "65００"),
    TEXT.replace("6500", "0"), TEXT.replace("6500", "NaN"), TEXT.replace("6500", "6500.2"),
    TEXT.replace("6500", "70000"), TEXT.replace("PIT@BUF", "NYJ@BUF"), TEXT.replace("PIT@BUF", "PIT@PIT"),
    TEXT.replace("NYJ@NE,NYJ,NE", "NYJ@BUF,NYJ,BUF"), TEXT.replace("WR/FLEX", "QB"),
    TEXT.replace("WR/FLEX", "STAR/PRO"), TEXT.replace("Jo Doe", "=SUM(A1)"),
    TEXT.replace("Jo Doe", "<script>"), TEXT.replace(",WR,", ",PG,"),
    TEXT + WR.replace("6500", "7000"), TEXT + WR.replace("11-101", "11-103"),
    HEADER + WR * 2501 + DEF,
], ids=lambda _: "invalid")
def test_reject_wrong_slate_malformed_or_conflicting_payload(text):
    with pytest.raises(ValueError):
        fd.import_csv(text, "nfl")


def test_reject_unknown_league():
    with pytest.raises(ValueError):
        fd.import_csv(TEXT, "cs2")


# Dec 27, 2026 NFL Players List column layout. Keep player rows synthetic.
SPACED = TEXT.replace("Min Exposure,Max Exposure,Projected Ownership", "Tier,,")


def test_fanduel_tier_spacers_keep_player_and_roster_alignment():
    assert fd.import_csv("\ufeff" + SPACED.replace("\n", "\r\n"), "nfl", start=STARTS) == \
        fd.import_csv(TEXT, "nfl", start=STARTS)


@pytest.mark.parametrize("text", [
    SPACED.replace("Foot,,,,WR/FLEX", "Foot,,QB,,WR/FLEX"),
    SPACED.replace("Foot,,,,WR/FLEX", "Foot,,,QB,WR/FLEX"),
    SPACED.replace("Tier,,,", "Other,,,"),
    SPACED.replace("Tier,,,Roster Position", "Tier,,,Other"),
    SPACED.replace("Last Name", ""),
    SPACED.replace("First Name", "Salary"),
    SPACED.replace("WR/FLEX", "QB"),
    SPACED.replace("Foot,,,,WR/FLEX", "Foot,,,WR/FLEX"),
    "entry_id,contest_id,QB,RB,RB,WR,WR,WR,TE,FLEX,DEF,,Instructions\n" + SPACED,
], ids=lambda _: "bad-spacer")
def test_tier_spacers_never_hide_unknown_fields_or_accept_lineup_templates(text):
    with pytest.raises(ValueError):
        fd.import_csv(text, "nfl", start=STARTS)
