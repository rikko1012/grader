"""audit-matching-1210: Dabble (and Splash NFL, same table) full team names map to the BOARD's team codes.

Live 2026-12-10 (book-board?sport=nba&book=dabble): 254 of 1,375 Dabble NBA offers were 'team does not match' and no
matched row belonged to GSW / NOP / NYK / SAS / UTA / WAS - the table printed ESPN's GS / NO / NY / SA / UTAH / WSH while
the board's player team is workspace_sports.team_code (GSW ...). The match rule itself is unchanged: a line whose team
is not the board player's team is still left out."""
import book_providers as bp
import workspace_books as wb
import workspace_sports as ws

RULE = bp.providers()["dabble"]["match"]
START = 1_800_000_000.0


def test_every_dabble_code_is_the_boards_code():
    for sport in ("nba", "nfl"):
        for full, code in bp.DABBLE_TEAM_CODES[sport].items():
            assert ws.team_code(sport, code) == code, (sport, full, code)
    assert len(set(bp.DABBLE_TEAM_CODES["nba"].values())) == 30 and len(set(bp.DABBLE_TEAM_CODES["nfl"].values())) == 32
    want = {"Golden State Warriors": "GSW", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK",
            "San Antonio Spurs": "SAS", "Utah Jazz": "UTA", "Washington Wizards": "WAS"}
    assert {k: bp._dabble_team("nba", k) for k in want} == want
    assert bp._dabble_team("nfl", "Washington Commanders") == "WAS"


def _board(team, teams, name="Stephen Curry"):
    return [{"player": {"name": name, "team": team}, "market": {"stat": "points", "period": "full_game"},
             "event": {"id": "nba:espn:1", "teams": teams, "start_utc": "2027-01-15T08:00:00Z"}, "offer": {}}]


def _offer(team_full, teams_full, name="Stephen Curry"):
    team = bp._dabble_team("nba", team_full)
    return {"player_norm": bp.norm(name), "stat": "points", "period": "full_game", "team": team, "team_norm": bp.norm(team),
            "event_teams": sorted(bp.norm(bp._dabble_team("nba", t)) for t in teams_full), "event_start": START}


def test_a_warriors_line_joins_the_boards_gsw_player():
    subj = wb.subjects(_board(ws.team_code("nba", "GS"), ["DEN", "GSW"]))
    got, why = wb.match(subj, _offer("Golden State Warriors", ["Denver Nuggets", "Golden State Warriors"]), RULE)
    assert why is None and got and got[0]["player"]["team"] == "GSW"


def test_a_wrong_team_line_is_still_left_out():
    subj = wb.subjects(_board("GSW", ["DEN", "GSW"]))
    assert wb.match(subj, _offer("Denver Nuggets", ["Denver Nuggets", "Golden State Warriors"]), RULE) == (
        None, "team does not match")
    assert wb.match(subj, _offer("Unknown Team", ["Denver Nuggets", "Golden State Warriors"]), RULE) == (
        None, "team does not match")


def _rec(name, team, teams, sport="nba"):
    r = _board(team, teams, name)[0]
    r["sport"] = sport
    return r


def _o(name, team_full, teams_full, sport="nba"):
    o = _offer(team_full, teams_full, name)
    o["sport"] = sport
    return o


def test_verified_spellings_join_the_board_player():
    """Live Dabble 2026-12-10: 'Alexandre Sarr' (WAS, IND / WAS) = board 'Alex Sarr'; 'Robert Williams' (POR, DAL / POR) =
    board 'Robert Williams III' - sports/player_aliases.json groups, exact."""
    subj = wb.subjects([_rec("Alex Sarr", "WAS", ["IND", "WAS"]), _rec("Robert Williams III", "POR", ["POR", "DAL"])])
    got, why = wb.match(subj, _o("Alexandre Sarr", "Washington Wizards", ["Indiana Pacers", "Washington Wizards"]), RULE)
    assert why is None and got[0]["player"]["name"] == "Alex Sarr"
    got, why = wb.match(subj, _o("Robert Williams", "Portland Trail Blazers", ["Dallas Mavericks", "Portland Trail Blazers"]), RULE)
    assert why is None and got[0]["player"]["name"] == "Robert Williams III"
    # same spelling, wrong team: still left out (the alias never loosens the team rule)
    assert wb.match(subj, _o("Alexandre Sarr", "Indiana Pacers", ["Indiana Pacers", "Washington Wizards"]), RULE) == (
        None, "team does not match")


def test_alias_keys_are_exact_and_nba_nfl_only():
    assert wb.name_key(bp.norm("Alexandre Sarr"), "nba") == bp.norm("Alex Sarr")
    assert wb.name_key(bp.norm("Alexander Sarr"), "nba") == bp.norm("Alexander Sarr")       # never fuzzy
    assert wb.name_key(bp.norm("Alexandre Sarr"), "cs2") == bp.norm("Alexandre Sarr")       # esports untouched
    assert wb.name_key(bp.norm("Devin Singletary"), "nfl") == bp.norm("Devin Singletary")   # no verified group
