"""Ask Genie about more than the open line (genie_board, workspace_genie): the independent check of 2026-12-25. The boards here are small and go
through the site's own grading (grade_every.board_body), so an answer is held against the very row a member reads."""
import json
import re
import threading
from datetime import datetime, timezone

import pytest

import distinct_api
import genie_board
import grade_every
import workspace_api as wa
import workspace_books as wb
import workspace_genie as genie
from tests.test_workspace_api import env, post  # noqa: F401 - env and genv are fixtures
from tests.test_workspace_genie import body, genv  # noqa: F401

NOW = datetime(2026, 12, 23, 18, tzinfo=timezone.utc).timestamp()
EVE, DAY3 = "2026-12-24T00:30:00Z", "2026-12-27T00:00:00Z"
_N = [0]


def row(who, stat="assists", label="Assists", line=5.5, p=.60, side="over", proj=6.0, grade="B", app="prizepicks", team="ATL", opp="BOS", ev="e1", start=EVE,
        sport="nba", offered=("over", "under"), avg=5.0, kind="standard", key=None, teams=None, name=None, period=("full_game", "Full game"), **sc):
    _N[0] += 1
    over = p if side == "over" else 1 - p
    return {"sport": sport, "event": {"id": ev, "label": name or f"{team} at {opp}", "teams": teams or [team, opp], "start_utc": start, "lock_utc": start, "status": "scheduled"},
            "player": {"key": key or who, "name": who, "team": team, "opponent": opp},
            "market": {"stat": stat, "stat_label": label, "period": period[0], "period_label": period[1], "line_type": kind},
            "offer": {"platform": app, "platform_label": {"prizepicks": "PrizePicks", "underdog": "Underdog", "polymarket": "Polymarket"}.get(app, app), "offer_id": f"o{_N[0]}", "revision": "r", "line": line,
                      "over": {"offered": "over" in offered, "payout": None, "price": None}, "under": {"offered": "under" in offered, "payout": None, "price": None}},
            "scout": {"side": side, "p_side": p, "p_over": over, "p_under": 1 - over, "p_push": 0.0, "projection": proj, "grade": grade, "units": 1.0, "hold": None, "model_version": "t", **sc},
            "history": {"avg": avg}, "state": {"kind": "ok", "reason": None}}


def unread(who, **kw):
    """An app's one-sided line the sport's own model gave no side: the site grades it."""
    r = row(who, offered=("over",), p=.24, grade=None, hold={"short": "Model estimate", "reason": "x"}, **kw)
    r["scout"].update(side=None, p_side=None)
    return r


@pytest.fixture
def boards(monkeypatch):
    """boards(nba=[rows], cbb=[rows]): what the site holds now, graded as it grades them."""
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_CBB_WIDTH", "SCOUT_NEWSPORT_HONEST", "SCOUT_ONE_CHANCE", "SCOUT_LETTER_PAYS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(genie_board.time, "time", lambda: NOW)
    snaps = {}
    monkeypatch.setattr(wb, "snap", lambda srv, sport: snaps.get(sport))
    monkeypatch.setattr(wa, "_league_snapshot", lambda srv, sport: snaps.get(sport))

    def clean():
        wb.reset()
        grade_every.reset()
        distinct_api.reset()
        genie_board._KEPT.clear()
        wa._STD_FAILED.clear()

    def put(**sports):
        clean()
        snaps.clear()
        for s, recs in sports.items():
            snaps[s] = {"body": json.dumps({"records": recs}).encode(), "at": NOW}
    yield put
    clean()


def ctx(rec, q, allowed=None):
    need = set(genie.topics_of(q)) & wa._GENIE_BOARD_TOPICS
    assert need, q
    return wa._genie_board_context(None, rec["sport"], rec, q, need, allowed)


def ask(rec, q, allowed=None):
    doc = {"record": rec, "board_context": ctx(rec, q, allowed)}
    out = genie.answer(doc, q, "over")
    assert out["removed_numbers"] == 0, out
    return out


def said(rec, q, **kw):
    return " ".join(ask(rec, q, **kw)["sentences"])


# ---- the letters, sides, chances and projections a member reads

def test_every_named_prop_is_the_boards_own_row(boards):
    cbb = [row(f"P{i}", sport="cbb", p=.78 - i * .03, side="under", grade="A+", proj=4 + i, line=6.5) for i in range(4)] + [
        unread("One Side", sport="cbb", proj=2.0), row("Q", sport="cbb", stat="points", label="Points", line=12.5, proj=11.0, p=.7, side="under", grade="A")]
    nba = [row(f"N{i}", p=.56 + i * .01, grade="C", proj=5 + i) for i in range(4)]
    boards(cbb=cbb, nba=nba)
    changed = 0
    for sport, recs in (("cbb", cbb), ("nba", nba)):
        for r in recs:
            got = ctx(r, "best props on the board")
            got.update(ctx(r, "best pick in this game"), **{k: v for k, v in ctx(r, "best player on this team").items() if k.startswith("team")})
            named = [x for k in ("team_players", "team_top", "match_top", "board_top") for x in got[k]]
            assert named
            for x in named:
                raw = next(v for v in recs if (v["player"]["name"], v["market"]["stat_label"], v["offer"]["line"]) == (x["player"], x["stat"], x["line"]))
                s = grade_every.member_row(sport, raw)["scout"]
                assert (x["grade"], x["side"].lower(), x["projection"]) == (s["grade"], s["side"], s["projection"]) and x["chance"] == genie_board.chance_of(s, s["side"]), x
                changed += x["grade"] != raw["scout"]["grade"]
    assert changed                                                        # the grading did change letters: this compares something


def test_a_lean_is_a_grade_and_a_d_comes_last(boards):
    d = unread("Low", proj=2.0)
    lean = row("Leaning", p=.52, grade="Lean", units=0)
    boards(nba=[d, lean])
    assert [x["grade"] for x in ctx(lean, "best pick in this game")["match_top"]] == ["Lean"]
    boards(nba=[d])
    assert [x["grade"] for x in ctx(d, "best pick in this game")["match_top"]] == ["D"]
    assert genie_board.RANK["D"] < genie_board.RANK["Lean"] < genie_board.RANK["C"] < genie_board.RANK["A+"]


def test_a_letter_the_board_holds_is_a_lean_here_too():
    x = genie_board._row(row("Held", grade="B", letter_held=True), "nba", NOW)
    assert x.grade == "Lean"


# ---- one stat, the one that was named

def test_the_stat_in_the_question_is_the_stat_of_the_answer(boards):
    a = [row(n, proj=v, line=v) for n, v in (("Passer", 9.0), ("Scorer", 3.0))]
    pts = [row(n, stat="points", label="Points", proj=v, line=v) for n, v in (("Passer", 11.0), ("Scorer", 27.0))]
    combo = [row("Scorer", stat="pr", label="Pts+Rebs", proj=35.0, line=35.0, p=.70, grade="A")]
    boards(nba=a + pts + combo)
    assert said(a[0], "who leads the team in points").startswith("Scorer leads ATL in projected Points (Proj 27")
    assert said(a[0], "who leads this team").startswith("Passer leads ATL in projected Assists")
    assert {x["stat"] for x in ctx(a[0], "best points prop on the board")["board_top"]} == {"Points"}
    assert said(a[0], "which teammate has the most rebounds") == "No open rebounds props for ATL are on the board right now."
    assert said(a[0], "best rebounds prop on the board") == "No open graded rebounds props are on the NBA board right now."


@pytest.mark.parametrize("q, label, same", [("best threes prop", "3-pointers made", True), ("best passing yards prop", "Pass Yards", True), ("best points prop", "Pts+Rebs+Asts", False),
                                            ("best pra prop", "Pts+Rebs+Asts", True), ("top shots props", "Shots Attempted", True), ("top shots props", "Shots on Target", False),
                                            ("best rushing yards prop", "Rush+Rec yards", False), ("top three picks", "3-pointers made", False), ("best goals prop", "1H Goals", True), ("who has the most kills", "Kills on Maps 1+2", True), ("best 3 point props", "3-pointers made", True), ("best 3 point props", "Points", False),
                                            ("best three point props", "Points", False), ("best headshots prop", "Kills", False),
                                            ("best shots prop", "Shots on Goal", True), ("best shots on goal prop", "Shots On Goal", True), ("best plus minus prop", "Plus/Minus", True), ("best goalscorer props", "Anytime Goalscorer", True),
                                            ("best rushing props", "Rush Yards", True), ("best rushing props", "Rush attempts", True), ("best rushing props", "Pass Yards", False), ("best receiving props", "Rec Yards", True),
                                            ("best passing props", "Pass TDs", True), ("best kicking props", "Kicking Points", True), ("best rushing yards prop", "Rush attempts", False),
                                            ("best interceptions prop", "INTs Thrown", True), ("best interceptions prop", "Defensive INTs", True), ("best interceptions prop", "Interceptions thrown", True),
                                            ("best field goals prop", "FG Made", True), ("best goals prop", "FG Made", False), ("best kicking points prop", "Kicking Points", True), ("best points prop", "Kicking Points", False),
                                            ("best points prop", "Power Play Points", False), ("best carries props", "Rush attempts", True), ("best passes props", "Passes Attempted", True), ("best receptions prop", "Longest Reception", False)])
def test_a_stat_by_any_of_its_names(q, label, same):
    assert genie.names_stat(genie.board_ask(q, "nba")["parts"], label) is same


# ---- who leads, and by what

def test_nobody_leads_when_one_has_no_number(boards):
    rows = [row("Known", proj=4.7, line=4.5), row("Hidden", proj=None, line=6.5, avg=None, side=None, grade=None, p=.5, hold={"short": "Held", "reason": "x", "code": "av_x"}), row("Third", proj=3.0, line=3.5, avg=4.0)]
    rows[1]["scout"]["hold"]["code"] = "other"
    boards(nba=rows)
    made = genie_board.load(None, "nba")
    for x in made.rows:
        if x.name == "Hidden":
            x.projection = None                                           # whatever the grading filled in
    q = "best player on this team"
    text = said(rows[0], q)
    assert "leads" not in text and text.startswith("Listed for Assists on ATL: ") and "not ranked" in text and "Hidden" in text
    for x in made.rows:
        x.avg = {"Known": 5.0, "Hidden": 7.0, "Third": 4.0}[x.name]
    assert said(rows[0], q).startswith("Hidden leads ATL in average Assists")
    for x in made.rows:
        x.projection = {"Known": 4.7, "Hidden": 6.0, "Third": 3.0}[x.name]
    out = ask(rows[0], q)
    assert out["sentences"][0].startswith("Hidden leads ATL in projected Assists") and out["cards"][0]["small"] == "Leads ATL in projected Assists"


def test_the_highest_projection_is_one_answer(boards):
    rows = [row("A", proj=6.1), row("B", proj=5.9)]
    boards(nba=rows)
    out = ask(rows[0], "who on this team has the highest projection")
    assert out["topics"] == ["team"] and not any("saved projection" in s for s in out["sentences"])


def test_one_player_leads_nobody(boards):
    one = row("Alone")
    boards(nba=[one, row("Other", team="BOS", opp="ATL", name="ATL at BOS")])
    assert "is the only player listed for Assists on ATL right now" in said(one, "best player on this team") and "leads" not in said(one, "best player on this team")


# ---- the line that speaks for a player

def test_the_standard_line_speaks_for_a_player_not_the_highest_rung(boards):
    yards = lambda who, line, app="prizepicks", **kw: row(who, stat="rec_yds", label="Receiving yards", line=line, app=app, sport="nfl", team="HOU", opp="PHI", **kw)
    main, main2 = yards("Nico", 54.5, proj=57.8), yards("Tank", 28.5, proj=38.6)
    poly = [yards(n, x, app="polymarket", proj=pr, p=.9, side="under", grade=None) for n, x, pr in (("Nico", 99.5, 57.8), ("Tank", 69.5, 38.6))]
    boards(nfl=[*poly, main, main2, yards("Nico", 55.5, app="underdog", proj=57.8)])
    got = {x["player"]: x for x in ctx(main, "best player on this team")["team_players"]}
    assert (got["Nico"]["line"], got["Tank"]["line"]) == (54.5, 28.5) and got["Tank"]["grade"]
    other = next(r for r in wb.records(None, "nfl")[0] if r["offer"]["line"] == 55.5)
    assert next(x for x in ctx(other, "best player on this team")["team_players"] if x["player"] == "Nico")["line"] == 55.5      # the open card's own


# ---- which question is about the board at all

@pytest.mark.parametrize("q, want", [
    ("top NBA picks", ["board_top"]), ("top picks", ["board_top"]), ("best football picks tonight", ["board_top"]), ("best grade on the board", ["board_top"]), ("top 5 picks", ["board_top"]),
    ("best NFL props", ["board_top"]), ("best nba prop", ["board_top"]), ("best hockey props tonight", ["board_top"]), ("best LoL props tonight", ["board_top"]), ("best rebounds props tonight", ["board_top"]),
    ("best underdog props on the board", ["board_top"]), ("best college football props", ["board_top"]), ("who is the best player in the league", ["board_top"]),
    ("best prop on the other team", ["team"]), ("who's the best player on the opposing team", ["team"]), ("best player in this game", ["match"]), ("best over in this game", ["match"]),
    ("best under on this team", ["team"]), ("whats the projection and who is the best on this team", ["projection", "team"]),
    # about this line, as before 2026-12-25
    ("when is this match", ["start"]), ("should I take the over in this game", ["pick"]), ("what is his projection for this game", ["projection"]), ("will he hit the over in this game", ["history"]),
    ("does he have a good chance in this game", ["chance"]), ("what are the odds in this game", ["market"]), ("does the line move before this game", ["move"]),
    ("how often does he go over in the last 10 on this team", ["history"]), ("is he the best player to bet on tonight", ["pick"]), ("does he own this matchup", ["h2h"]),
    ("is there a better line on the board", ["books"]), ("is the under a better play in this game", ["pick"]), ("why is this the top pick", ["pick", "grade"]), ("any other lines for him", ["books"]),
    ("any other lines for this", ["books"]), ("which book pays best right now", ["books"]), ("highest line for the under", ["books"]), ("what's the top line on any app tonight", ["books"]),
    ("who else offers this tonight", ["books"]),
    ("which book has the best over", ["books"]), ("which app has the best under", ["books"]), ("where can I get the best over", ["books"]), ("lowest over line", ["books"]), ("highest line on this team", ["team"]), ("highest line in this game", ["match"]), ("highest line on the board", ["board_top"]), ("where can i find his stats", ["stats"]),
    ("who has the highest line on this team", ["team"]), ("which teammate has the highest line", ["team"]), ("who has the highest line in this game", ["match"]), ("which app has the best props tonight", ["board_top"]),
    ("best props for Sunday", ["board_top"]), ("best anytime td props", ["board_top"]), ("who else has it lower right now", ["books"]), ("who pays the most for this tonight", ["books"]), ("should I take the best over", ["pick"]),
    ("which is better over or under", ["pick"]), ("what is the better play, over or under", ["pick"]), ("is over or under the better bet", ["pick"]), ("what is the best play over or under", ["pick"]),
    ("is over the best play", ["pick"]), ("any better lines out there", ["books"]), ("which book has a better line out there", ["books"]), ("which one is better tonight", []),
    # nothing saved answers these
    ("are any teammates out", []), ("which teammates are injured", []), ("who is out on this team", []), ("worst player on this team", []), ("who starts on this team", []),
    ("what is the starting lineup of this team", []), ("who is the best player", []),
    # a player or a team no rule here looks up: never the whole board instead
    ("best prop for Luka Doncic tonight", []), ("best pick for the Lakers tonight", []), ("best props in the Celtics game tonight", []), ("best pick for pat freiermuth", []), ("best props for Pat Mahomes", [])])
def test_what_a_question_is_about(q, want):
    assert genie.topics_of(q) == want
    known = genie.sure(q, "Rebounds", 6.5, "nba", "IND")
    assert known is None or known[0] == want
    if want == ["board_top"]:
        assert known == (["board_top"], None)                             # plain: nothing leaves the server for it


def test_no_list_for_who_is_out_whoever_sorted_the_question():
    out = genie.answer({"record": row("Any"), "board_context": {"team": "ATL", "team_top": [{"player": "X", "grade": "A"}]}}, "are any teammates out", "over", ["team"])
    assert not out["matched"] and out["topics"] == []


def test_no_list_beside_an_answer_about_this_line_whoever_sorted_the_question():
    doc = {"record": row("Any"), "board_context": {"match": "ATL at BOS", "match_top": [{"player": "X", "grade": "A"}]}}
    assert genie.answer(doc, "when is this match", "over", ["start", "match"])["topics"] == ["start"]
    assert genie.answer(doc, "best pick in this game", "over", ["match"])["topics"] == ["match"]


@pytest.mark.parametrize("q, own, sport", [
    ("best props in the league", "nba", None), ("top picks in the premier league", "soccer", "soccer"), ("best league of legends props", "nba", "lol"), ("best football props on the board", "soccer", "soccer"),
    ("best football props on the board", "nba", "nfl"), ("best college basketball prop on the board", "nhl", "cbb"), ("best college football props", "nba", "cfb"), ("best ncaa props", "nfl", "cfb"),
    ("best basketball props", "cbb", "cbb"), ("best basketball props", "cs2", "nba"), ("top NHL picks", "nhl", "nhl"), ("top picks", "nhl", None)])
def test_which_sport_is_meant(q, own, sport):
    assert genie.board_ask(q, own)["sport"] == sport


def test_whole_words_only():
    a = genie.board_ask("best underdog props on the board", "nba")
    assert a["side"] is None and a["app"] == ("underdog", "Underdog")
    assert genie.board_ask("best unders on the board")["side"] == "Under" and genie.board_ask("top over tonight")["side"] == "Over"
    assert genie.board_ask("best pp points props", "nhl")["app"] is None and genie.board_ask("best pp points props", "nba")["app"][0] == "prizepicks"


# ---- one side, one app

def test_a_side_or_an_app_that_was_named_is_kept_and_said(boards):
    top, over, ud = row("Under Guy", p=.70, side="under", grade="A", proj=4.0), row("Over Guy", p=.58, grade="B"), row("Dog Guy", p=.57, grade="B", app="underdog", line=4.5, proj=5.5)
    boards(nba=[top, over, ud])
    text = said(top, "best over on the board")
    assert text.startswith("Top graded Overs on the NBA board: ") and "Under Guy" not in text and ask(top, "best over on the board")["cards"][0]["small"] == "Top graded Overs on the NBA board"
    assert {x["side"] for q, k in (("best over in this game", "match_top"), ("best over on this team", "team_top")) for x in ctx(top, q)[k]} == {"Over"}
    text = said(top, "best underdog props on the board")
    assert text.startswith("Top graded props from Underdog on the NBA board: Dog Guy") and "Over Guy" not in text
    assert said(top, "best kalshi props on the board") == "No open graded props from Kalshi are on the NBA board right now."


# ---- one player and one game under two apps' ids

def test_two_apps_names_are_one_player_one_team_one_game(boards):
    pp = dict(app="prizepicks", ev="pp-1", start="2026-12-23T21:00:00Z", sport="dota", stat="kills", label="Kills", teams=["MODUS", "IC"])
    ud = dict(app="underdog", ev="ud-9", start="2026-12-23T21:10:00Z", sport="dota", stat="kills", label="Kills", teams=["MODUS", "IC x Insanity"])
    rows = [row("bottega", team="MODUS", opp="IC", key="p1", line=15.5, proj=15.6, **pp), row("Hellscream", team="MODUS", opp="IC", key="p2", line=8, proj=7.1, **pp), row("yowaai", team="IC", opp="MODUS", key="p3", line=9.5, proj=9.0, **pp),
            row("bottega", team="MODUS", opp="IC x Insanity", key="u1", line=17.5, proj=15.6, **ud), row("Hellscream", team="MODUS", opp="IC x Insanity", key="u2", line=9.5, proj=7.1, **ud),
            row("Yowaai", team="IC x Insanity", opp="MODUS", key="u3", line=10.5, proj=9.0, **ud), row("Norma", team="IC x Insanity", opp="MODUS", key="u4", line=11.5, proj=12.0, **ud)]
    boards(dota=rows)
    for r in (rows[0], rows[4]):
        assert [x["player"] for x in ctx(r, "best player on this team")["team_players"]] == ["bottega", "Hellscream"]
    assert {x["player"].lower() for x in ctx(rows[2], "best player on this team")["team_players"]} == {"yowaai", "norma"}
    assert {x["player"].lower() for x in ctx(rows[2], "best player in this game")["match_players"]} == {"yowaai", "norma", "bottega", "hellscream"}
    assert "Norma leads IC x Insanity" in said(rows[4], "best player on the other team")


@pytest.mark.parametrize("sport, label, period", [("valorant", "Kills on Maps 1+2", ("maps1_2", "Maps 1-2")), ("cs2", "Kills", ("maps13", "Maps 1-3")), ("dota", "Kills", ("MAPS 1-2", "Maps 1-2")), ("lol", "Kills", ("maps13", "Maps 1-3"))])
def test_an_esports_stat_is_found_whatever_maps_it_covers(boards, sport, label, period):
    kw = dict(sport=sport, team="TRT", opp="KRU", stat="kills", label=label, period=period)
    rows = [row("Izzy", line=34.5, proj=37.3, **kw), row("Anima", line=31.5, proj=32.8, **kw), row("Foe", line=30.5, proj=31.0, **{**kw, "team": "KRU", "opp": "TRT"})]
    boards(**{sport: rows})
    for q in ("who leads this team in kills", "who has the most kills on this team", "top fragger on this team"):
        assert said(rows[1], q).startswith("Izzy leads TRT in projected"), q
    assert "Izzy" in said(rows[0], "best kills props on the board") and "No open" not in said(rows[0], "best kills props on the board")


def test_a_part_of_the_game_that_was_named_is_kept_and_said(boards):
    q1 = dict(stat="points", label="Points", period=("q1", "First quarter"))
    rows = [row("Whole", stat="points", label="Points", p=.75, grade="A", line=20.5, proj=24.0), row("Quarter", line=5.5, proj=6.0, **q1)]
    boards(nba=rows)
    for q in ("best first quarter props", "best 1st quarter points props", "best q1 props on the board"):
        out = ctx(rows[0], q)
        assert [x["player"] for x in out["board_top"]] == ["Quarter"], q
    assert said(rows[0], "best first quarter props").startswith("Top graded first quarter props on the NBA board: Quarter")
    assert said(rows[0], "best second half props") == "No open graded second half props are on the NBA board right now."
    assert "Whole" in said(rows[0], "best props on the board")


def test_two_apps_names_of_clubs_are_two_sides_even_when_no_player_is_shared(boards):
    s = dict(sport="soccer", ev="e", start="2026-12-23T21:00:00Z", stat="shots", label="Shots", period=("full_game", "Full match"))
    pp = dict(app="prizepicks", teams=["Man City", "Newcastle"], **s)
    ud = dict(app="underdog", teams=["Newcastle United", "Manchester City"], **s)
    rows = [row("Keeper One", team="Man City", opp="Newcastle", key="a", **pp), row("Keeper Two", team="Newcastle", opp="Man City", key="b", **pp),
            row("Haaland", team="Manchester City", opp="Newcastle United", key="c", **ud), row("Barnes", team="Newcastle United", opp="Manchester City", key="d", **ud)]
    boards(soccer=rows)
    city, castle = {"Keeper One", "Haaland"}, {"Keeper Two", "Barnes"}
    for r in rows:
        own, other = (city, castle) if r["player"]["name"] in city else (castle, city)
        assert {x["player"] for x in ctx(r, "best player on this team")["team_players"]} == own
        assert {x["player"] for x in ctx(r, "best player on the other team")["team_players"]} == other
    for r in rows:                                   # two clubs of one city: no word tells which is which, so nothing is said about "the other"
        swap = {"Man City": "Reds", "Newcastle": "Blues"}
        r["player"].update(team=swap.get(r["player"]["team"], r["player"]["team"]), opponent=swap.get(r["player"]["opponent"], r["player"]["opponent"]))
        r["event"]["teams"] = [swap.get(t, t) for t in r["event"]["teams"]]
    boards(soccer=rows)
    assert "cannot be told apart" in said(rows[0], "best player on the other team")


def test_one_person_under_two_spellings_is_no_teammate(boards):
    s = dict(sport="soccer", team="Liverpool", opp="Hull", stat="saves", label="Goalie Saves")
    rows = [row("Alisson Becker", app="prizepicks", line=2.5, **s), row("Alisson", app="underdog", line=2.5, **s), row("Isak", **{**s, "stat": "shots", "label": "Shots"})]
    for r in rows[:2]:
        r["player"]["id"] = "soccer:player:espn:196876"
    boards(soccer=rows)
    assert len(ctx(rows[0], "who has the most saves on this team")["team_players"]) == 1


def test_a_negative_average_keeps_its_sentence(boards):
    r = dict(sport="nhl", stat="plus_minus", label="Plus/Minus", line=.5)
    rows = [row("Poitras", proj=.2, avg=.1, **r), row("Clifton", proj=-.2, avg=-.3, **r)]
    boards(nhl=rows)
    assert "Clifton" in said(rows[0], "who's the best player on this team")


def test_tomorrow_is_not_tonight(boards):
    rows = [row("Now"), row("Next", start="2026-12-25T01:00:00Z", ev="e2", team="DET", opp="NSH"), row("Later", start=DAY3, ev="e3", team="LAL", opp="DEN")]
    boards(nba=rows)
    assert [x["player"] for x in ctx(rows[0], "best props tomorrow")["board_top"]] == ["Next"]
    assert [x["player"] for x in ctx(rows[0], "best props for Saturday")["board_top"]] == ["Later"]         # Dec 26, 7 pm in New York
    assert "for Sat, Dec 26" in said(rows[0], "best props for Saturday")
    assert [x["player"] for x in ctx(rows[0], "best Wednesday props")["board_top"]] == ["Now"]
    boards(nba=rows[1:])                             # today by its name, and nothing left to play today: the next games, as for "today"
    for q in ("best props for Wednesday", "best props today"):
        assert said(rows[1], q).startswith("No graded props on the NBA board start") and "Next" in said(rows[1], q), q
    boards(nba=rows)
    assert said(rows[0], "best props for Sunday") == "No open graded props are on the NBA board for Sun, Dec 27 right now."


def test_two_schools_with_one_name_stay_two(boards):
    s = dict(sport="cfb", ev="e", start="2026-12-23T21:00:00Z", stat="rush_yds", label="Rush Yards")
    rows = [row("A", team="MICH", opp="MSU", app="prizepicks", teams=["MICH", "MSU"], **s), row("B", team="MSU", opp="MICH", app="prizepicks", teams=["MICH", "MSU"], **s),
            row("C", team="Michigan", opp="Michigan State", app="underdog", teams=["Michigan", "Michigan State"], **s), row("D", team="Michigan State", opp="Michigan", app="underdog", teams=["Michigan", "Michigan State"], **s)]
    boards(cfb=rows)
    for r in rows:
        mates = {x["player"] for x in ctx(r, "best player on this team")["team_players"]}
        assert not {"C", "D"} <= mates and not {"A", "B"} <= mates and not {"A", "D"} <= mates and not {"B", "C"} <= mates


def test_a_suffix_makes_no_second_player_and_a_combo_is_no_team(boards):
    a = dict(sport="nfl", team="HOU", opp="PHI", stat="rec_yds", label="Receiving yards")
    rows = [row("Anthony Rich Sr.", key="n1", app="underdog", line=50.5, proj=50.0, **a), row("Anthony Rich", key="n2", line=51.5, proj=50.0, **a), row("Tank Dell", line=28.5, proj=30.0, **a)]
    both = row("Kick One + Kick Two", sport="nfl", team="HOU/PHI", opp="HOU @ PHI", stat="pp_combo_1", label="Field Goal Yards (Combo)", line=135.5, ev="nfl:combo:1", teams=["HOU", "PHI"], name="HOU @ PHI", proj=130.0, p=.51, grade="Lean")
    boards(nfl=[*rows, both])
    assert len(ctx(rows[0], "best player on this team")["team_players"]) == 2
    out = ask(both, "Who's the best player on this team?")
    assert not out["matched"] and "leads" not in out["sentences"][0] and "two players" in out["sentences"][0]
    assert {"Tank Dell"} < {x["player"] for x in ctx(both, "best pick in this game")["match_top"]}
    assert "Kick" not in said(rows[0], "best player in this game")


def test_other_props_and_two_different_people_with_one_name(boards):
    a = row("Same Name", team="ATL", opp="BOS")
    boards(nba=[a, row("Same Name", stat="points", label="Points", line=20.5, proj=22.0), row("Same Name", stat="steals", label="Steals", line=1.5, proj=1.0, team="LAL", opp="DEN", ev="e2")])
    assert [x["stat"] for x in ctx(a, "what other props does he have")["player_other"]] == ["Points"]


# ---- the day

def test_tonight_is_tonight(boards):
    late = row("Later", start=DAY3, ev="e3", team="DET", opp="NSH", p=.72, grade="A")
    boards(nba=[late, row("Now")])
    assert [x["player"] for x in ctx(late, "best prop tonight")["board_top"]] == ["Now"]
    assert "Later (" in said(late, "best props on the board") and "Sat, Dec 26" in said(late, "best props on the board")
    assert not re.search(r"Now \([^)]*Dec", said(late, "best props on the board"))
    boards(nba=[late])
    out = ask(late, "best prop tonight")
    assert out["sentences"][0] == "No graded props on the NBA board start tonight. The next games are on Sat, Dec 26." and "for Sat, Dec 26: Later" in out["sentences"][1]


def test_a_game_that_starts_leaves_the_kept_copy(boards, monkeypatch):
    r = row("Now")
    boards(nba=[r])
    assert ctx(r, "best props on the board")["board_top"]
    monkeypatch.setattr(genie_board.time, "time", lambda: NOW + 86400)
    assert not ctx(r, "best props on the board")["board_top"]


# ---- what was not read

@pytest.mark.parametrize("q", ["best tennis props on the board", "best player on this team", "other props", "best prop in this match"])
def test_a_board_that_was_not_read_is_not_an_empty_board(boards, q):
    boards()
    out = ask(row("Any"), q)
    assert not out["matched"] and "could not be read" in out["sentences"][0] and "No o" not in out["sentences"][0]


def test_a_sport_that_is_off_is_not_read(boards):
    r = row("Card")
    boards(nba=[r], cbb=[row("Secret", sport="cbb")])
    genie_board.load(None, "cbb")
    out = ask(r, "best college basketball props", allowed={"nba"})
    assert not out["matched"] and "Secret" not in json.dumps(out) and "not available" in out["sentences"][0]
    assert "Secret" not in said(r, "best props all sports", allowed={"nba"}) and "Secret" in said(r, "best props all sports", allowed={"nba", "cbb"})


@pytest.mark.parametrize("how", ["none", "raises", "off"])
def test_http_what_was_not_read_is_free(genv, monkeypatch, how):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    _, d = body(genv)
    if how == "none":
        monkeypatch.setattr(genie_board, "load", lambda srv, sport: None)
    if how == "raises":
        monkeypatch.setattr(genie_board, "context", lambda *a: 1 / 0)
    st, out = post(genv, "genie", dict(d, question="best nba props on the board" if how == "off" else "What are the best props on the board?"))
    assert st == 200 and out["matched"] is False and out["quota"]["questions_used"] == 0
    assert ("is not available" if how == "off" else "could not be read") in out["sentences"][0]


# ---- one copy for everybody

def _together(n, f):
    gate, out = threading.Barrier(n), []

    def one():
        gate.wait()
        out.append(f())
    ts = [threading.Thread(target=one) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    return out


def test_twenty_askers_on_a_new_board_share_one_copy(boards, monkeypatch):
    rows = [row(f"P{i}", ev=f"e{i % 5}", team=f"T{i % 5}") for i in range(300)]
    boards(nba=rows)
    n = {"parse": 0, "rows": 0, "slips": 0}

    def counted(mod, name, key):
        real = getattr(mod, name)

        def f(*a, **k):
            n[key] += 1
            return real(*a, **k)
        monkeypatch.setattr(mod, name, f)
    if hasattr(wb, "_parse"):
        counted(wb, "_parse", "parse")
    counted(grade_every, "member_rows", "rows")
    counted(grade_every, "for_slips", "slips")
    got = _together(20, lambda: said(rows[0], "best props on the board"))
    assert len(got) == 20 and len(set(got)) == 1 and n == {"parse": 1, "rows": 1, "slips": 0}
    assert len({id(b[0]) for b in _together(20, lambda: distinct_api.board(None, "nba"))}) == 1 and n["slips"] == 1 and n["parse"] == 1
    said(rows[1], "best player on this team")
    assert n["rows"] == 1                                                 # the next question reads the same copy
    assert not any(isinstance(v, dict) for v in (getattr(genie_board._KEPT["nba"][1].rows[0], k) for k in genie_board.Row.__slots__))      # and it holds no board row


def test_indexing_one_sport_never_waits_for_another(boards):
    boards(nba=[row("A")], cbb=[row("B", sport="cbb")])
    with distinct_api._board_lock("nba"):
        assert _together(1, lambda: distinct_api.board(None, "cbb")[0] is not None) == [True]
