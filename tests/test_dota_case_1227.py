"""PrizePicks uses lineup and matchup spellings for one team on the same offer."""
from copy import deepcopy
from datetime import timedelta

import pytest

import dota_identity as di
from tests.test_dota_identity import START, fixture, state


def lines(platform="prizepicks"):
    return [state(nick, team, opp, pid=str(100*i+j), match_id="213405", platform=platform,
                  team_id=str(41+i) if platform == "underdog" else None, event="same")
            for i,(team, opp, names) in enumerate((
                ("YeS", "Rise", ("ana", "topson", "ceb", "saksa", "n0tail")),
                ("RISE", "YeS", ("p1", "p2", "p3", "p4", "p5"))))
            for j,nick in enumerate(names)]


def game(sid=101):
    return fixture(sid=sid, names=("Yellow Submarine", "RISE"))


@pytest.mark.parametrize("platform", ["prizepicks", "underdog"])
def test_lineup_case_resolves_once_and_preserves_quote_rows(tmp_path, monkeypatch, platform):
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path/"journal"))
    rows = lines(platform)
    rows[5]["team"] = "Rise"
    before = deepcopy(rows)
    con = di.aliases_db()
    try:
        result = di.resolve(rows, [game()], con)
        assert len(result) == 10 and all(p["status"] == "matched" for p in result.values())
        assert {p["dltv_player_id"] for p in result.values()} == set(range(101,106)) | set(range(201,206))
        assert result[rows[0]["state_id"]]["team_basis"] == "roster_core_5"
        assert result[rows[-1]["state_id"]]["team_basis"] == "exact_name"
        for order in [rows[::-1], rows[3:]+rows[:3]]:
            replay = di.resolve(order, [game()], con)
            assert {k:r["dltv_player_id"] for k,r in result.items()} == {k:r["dltv_player_id"] for k,r in replay.items()}
            assert all(s["event_basis"] == "stable_event_id_alias" for s in replay.values())
        assert con.execute("SELECT count(*) FROM alias_events WHERE kind='event'").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM alias_events WHERE kind='team'").fetchone()[0] == (2 if platform=="underdog" else 0)
        assert rows == before
    finally:
        con.close()


@pytest.mark.parametrize("case", ["third_club", "both_sides_same", "team_ids", "crossed", "match_id",
                                  "ambiguous", "not_enough_roster", "different_start"])
def test_case_does_not_override_identity_conflicts(case):
    rows = lines("underdog")
    fixtures = [game()]
    if case == "third_club":
        rows[0]["opponent"] = "Rise Academy"
    if case == "both_sides_same":
        rows[0]["opponent"] = "YES"
    if case == "team_ids":
        rows[6]["team"] = "Rise"
        rows[6]["ids"]["ud_team_id"] = "43"
    if case == "crossed":
        for r in rows:
            r["ids"]["ud_team_id"] = "41"
    if case == "match_id":
        rows[-1]["ids"]["ud_match_id"] = "44"
    if case == "ambiguous":
        fixtures.append(game(102))
    if case == "not_enough_roster":
        rows = rows[:2]+rows[5:]
    if case == "different_start":
        rows[-1]["start_utc"] = (START+timedelta(hours=1)).isoformat()
    res = di.resolve(rows, fixtures)
    assert len(res) == len(rows) and not any(r["status"] == "matched" for r in res.values())
