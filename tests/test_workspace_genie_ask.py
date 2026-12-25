"""workspace_genie_ask: a typed request -> settings of the board or of Auto-build. Pure text in, closed lists out."""
import random
import time

import pytest

import workspace_genie_ask as ask


def got(text, surface):
    """(command, names with "-" before the ones left out, unknown)"""
    r = ask.read(text, surface)
    assert set(r) == {"command", "names", "unknown", "skipped", "sure"}
    assert r["sure"] == (not r["unknown"] and (r["command"] is not None or bool(r["names"])))
    return r["command"], [("-" if n["out"] else "") + n["text"] for n in r["names"]], r["unknown"]


def cmd(**k):
    return {n: v.split() if n == "sports" else v for n, v in k.items()}


BOARD = [
    # the owner's own examples
    ("best tennis unders", cmd(sports="tennis", side="under", sort="grade"), []),
    ("nba points overs B or better", cmd(sports="nba", side="over", stats=["points"], min_grade="B"), []),
    ("knicks threes on prizepicks", cmd(stats=["threes"], book="prizepicks"), ["knicks"]),
    ("what starts in the next hour", cmd(soon=True), []),
    # slang, typos, other ways to say it
    ("tenis undres", cmd(sports="tennis", side="under"), []),
    ("rebonds and asists nba", cmd(sports="nba", stats=["rebounds", "assists"]), []),
    ("nba 3s unders on ud", cmd(sports="nba", side="under", stats=["threes"], book="underdog"), []),
    ("3 pointers over", cmd(side="over", stats=["threes"]), []),
    ("b+ and up lol kills on pp", cmd(sports="lol", stats=["kills"], book="prizepicks", min_grade="B+"), []),
    ("prize picks nfl receiving yards", cmd(sports="nfl", stats=["receiving yards"], book="prizepicks"), []),
    ("basketball unders on sleeper app", cmd(sports="nba", side="under", book="sleeper"), []),
    ("nba overs on under dog", cmd(sports="nba", side="over", book="underdog"), []),
    ("cs:go hs", cmd(sports="cs2", stats=["headshots"]), []),
    ("counter-strike headshots", cmd(sports="cs2", stats=["headshots"]), []),
    ("nba and cs", cmd(sports="nba cs2"), []),
    ("LoL kills, dota 2 assists", cmd(sports="lol dota", stats=["kills", "assists"]), []),
    ("esports unders", cmd(sports="cs2 lol dota valorant cod", side="under"), []),
    ("ncaab overs", cmd(sports="cbb", side="over"), []),
    ("college football rushing yards", cmd(sports="cfb", stats=["rushing yards"]), []),
    ("strikeouts mlb", cmd(sports="mlb", stats=["strikeouts"]), []),
    ("highest graded nhl shots on goal", cmd(sports="nhl", stats=["shots on goal"], sort="grade"), []),
    ("nba points and assists", cmd(sports="nba", stats=["points", "assists"]), []),
    ("points + assists", cmd(stats=["pts+asts"]), []),
    ("pts/reb/ast", cmd(stats=["pts+rebs+asts"]), []),
    ("rush+rec yards unders", cmd(side="under", stats=["rush+receiving yards"]), []),
    ("nfl interceptions under", cmd(sports="nfl", side="under", stats=["int"]), []),
    ("fantasy score overs", cmd(side="over", stats=["fantasy"]), []),
    ("PRA overs", cmd(side="over", stats=["pts+rebs+asts"]), []),
    # grades
    ("a+ nba", cmd(sports="nba", min_grade="A+"), []),
    ("only A's", cmd(min_grade="A"), []),
    ("a or better cs2 headshots", cmd(sports="cs2", stats=["headshots"], min_grade="A"), []),
    ("nothing below b", cmd(min_grade="B"), []),
    ("a- minimum tennis", cmd(sports="tennis", min_grade="A-"), []),
    ("nba, nfl and nhl a grades", cmd(sports="nba nfl nhl", min_grade="A"), []),
    ("A and B grades", cmd(min_grade="B"), []),
    ("find me a tennis under", cmd(sports="tennis", side="under"), []),
    # order and time
    ("safest cs2 kills", cmd(sports="cs2", stats=["kills"], sort="chance"), []),
    ("higher chance nba", cmd(sports="nba", sort="chance"), []),
    ("nba overs, b or better, sorted by chance", cmd(sports="nba", side="over", min_grade="B", sort="chance"), []),
    ("who starts first in tennis", cmd(sports="tennis", sort="start"), []),
    ("nba player props within the hour, best chance first", cmd(sports="nba", soon=True, sort="chance"), []),
    ("best nba overs tonight", cmd(sports="nba", side="over", sort="grade"), []),
    ("top 5 nba overs", cmd(sports="nba", side="over", sort="grade"), []),
    ("overs and unders nba", cmd(sports="nba"), []),
    # words that are also teams or players
    ("thunder unders", cmd(side="under"), ["thunder"]),
    ("heat overs", cmd(side="over"), ["heat"]),
    ("magic or jazz points", cmd(stats=["points"]), ["magic", "jazz"]),
    ("wild shots on goal", cmd(stats=["shots on goal"]), ["wild"]),
    ("stars goals over", cmd(side="over", stats=["goals"]), ["stars"]),
    ("tennis aces overs", cmd(sports="tennis", side="over", stats=["aces"]), []),
    ("wnba aces", cmd(sports="wnba"), ["aces"]),
    ("76ers threes", cmd(stats=["threes"]), ["76ers"]),
    ("s1mple kills", cmd(stats=["kills"]), ["s1mple"]),
    ("will levis passing yards", cmd(stats=["passing yards"]), ["will levis"]),
    ("drew lock passing yards", cmd(stats=["passing yards"]), ["drew lock"]),
    ("c j mccollum points", cmd(stats=["points"]), ["c j mccollum"]),
    ("lebron's points", cmd(stats=["points"]), ["lebron"]),
    ("premier league shots", cmd(stats=["shots"]), ["premier league"]),
    ("sanders rushing yards", cmd(stats=["rushing yards"]), ["sanders"]),
    # left out
    ("no unders, lakers", cmd(side="over"), ["lakers"]),
    ("no unders in tennis", cmd(sports="tennis", side="over"), []),
    ("unders not overs", cmd(side="under"), []),
    ("nba overs without lebron", cmd(sports="nba", side="over"), ["-lebron"]),
    ("show me everything except the knicks", {}, ["-knicks"]),
    # a last initial is part of the name; "higher grades" is an order, not the Over; everyday words are no players
    ("luka d points", cmd(stats=["points"]), ["luka d"]),
    ("kevin d points", cmd(stats=["points"]), ["kevin d"]),
    ("lakers b overs", cmd(side="over", min_grade="B"), ["lakers"]),
    ("cs2 kills a", cmd(sports="cs2", stats=["kills"], min_grade="A"), []),
    ("higher grades first", cmd(sort="grade"), []),
    ("higher graded unders", cmd(side="under", sort="grade"), []),
    ("i love overs", cmd(side="over"), []),
    ("kevin love overs", cmd(side="over"), ["kevin love"]),
    ("best lock", cmd(sort="chance"), []),
    ("drew lock overs", cmd(side="over"), ["drew lock"]),
    ("nba overs unders", cmd(sports="nba"), []),
]
BUILD = [
    ("build me a 4-pick NBA slip on Underdog, no Lakers", cmd(sports="nba", book="underdog", picks=4, slips=1), ["-lakers"]),
    ("3 leg flex, tennis and nba, unders only", cmd(sports="tennis nba", side="under", picks=3, entry="flex"), []),
    ("safest 2 pick", cmd(picks=2, chance_first=True), []),
    ("build me a slip", cmd(slips=1), []),
    ("make me the best slip", cmd(slips=1), []),
    ("give me the safest 3-man power play on pp, no jokic", cmd(book="prizepicks", picks=3, entry="power", chance_first=True), ["-jokic"]),
    ("2-man flex on dogs", cmd(book="underdog", picks=2, entry="flex"), []),
    ("4 man on dogs no knicks or lakers", cmd(book="underdog", picks=4), ["-knicks", "-lakers"]),
    ("three leg", cmd(picks=3), []),
    ("4pick power", cmd(picks=4, entry="power"), []),
    ("6-leg parlay highest chance", cmd(picks=6, slips=1, chance_first=True), []),
    ("two 3-pick nba slips without lebron or curry", cmd(sports="nba", picks=3, slips=2), ["-lebron", "-curry"]),
    ("5 slips 3 picks each", cmd(picks=3, slips=5), []),
    ("5 slips of 3", cmd(picks=3, slips=5), []),
    ("3 different nba slips", cmd(sports="nba", slips=3), []),
    ("make me five 2-leg slips, tennis only", cmd(sports="tennis", picks=2, slips=5), []),
    ("2 slips power 3 pick b+", cmd(min_grade="B+", picks=3, slips=2, entry="power"), []),
    ("1 slip 6 legs", cmd(picks=6, slips=1), []),
    ("3 nba overs", cmd(sports="nba", side="over", picks=3), []),
    ("build a 3 nba slip", cmd(sports="nba", picks=3, slips=1), []),
    ("a 3 pick at least b+", cmd(min_grade="B+", picks=3), []),
    ("5 picks, mix of cs2 and valorant, a- or better", cmd(sports="cs2 valorant", min_grade="A-", picks=5), []),
    ("3 legs, no goblins or demons", cmd(picks=3), []),
    ("i want 4 legs from nfl and nba but not the chiefs", cmd(sports="nfl nba", picks=4), ["-chiefs"]),
    ("3 leg slip with luka doncic points over", cmd(side="over", stats=["points"], picks=3, slips=1), ["luka doncic"]),
    ("add jokic, 3 picks", cmd(picks=3), ["jokic"]),
    ("two legs from the celtics game", cmd(picks=2), ["celtics"]),
    ("don't include wembanyama. 5 man flex", cmd(picks=5, entry="flex"), ["-wembanyama"]),
    ("without anyone from the lakers, 3 legs", cmd(picks=3), ["-lakers"]),
    ("nothing from the lakers, 4 picks", cmd(picks=4), ["-lakers"]),
    ("3 legs but no lebron, no curry, no durant", cmd(picks=3), ["-lebron", "-curry", "-durant"]),
    ("nba slip w/o knicks", cmd(sports="nba", slips=1), ["-knicks"]),
    ("no lakers, celtics or heat", {}, ["-lakers", "-celtics", "-heat"]),
    ("no lakers, celtics unders", cmd(side="under"), ["-lakers", "celtics"]),
    ("no Lakers, unders only", cmd(side="under"), ["-lakers"]),
    ("no lakers unders only", cmd(side="under"), ["-lakers"]),
    ("everyone but lakers and only overs", cmd(side="over"), ["-lakers"]),
    ("3-leg no flex", cmd(picks=3, entry="power"), []),
    ("no overs, 2 picks", cmd(side="under", picks=2), []),
    # one slip, or the form's own number
    ("a slip", cmd(slips=1), []),
    ("one slip", cmd(slips=1), []),
    ("a single slip", cmd(slips=1), []),
    ("4 pick nba ticket", cmd(sports="nba", picks=4, slips=1), []),
    ("3 pick power slip", cmd(picks=3, slips=1, entry="power"), []),
    ("3 slips", cmd(slips=3), []),
    ("nba slips", cmd(sports="nba"), []),
    ("4-pick slips on underdog", cmd(book="underdog", picks=4), []),
    ("3 picks a slip", cmd(picks=3), []),
    ("nba slips, 3 picks in every slip", cmd(sports="nba", picks=3), []),
    ("a 4-pick slip, 3 slips", cmd(picks=4, slips=3), []),
    # the builder refuses these in its own words: read as asked
    ("2 pick flex", cmd(picks=2, entry="flex"), []),
    ("4 pick with luka d", cmd(picks=4), ["luka d"]),
    ("build me a... 4 pick nba", cmd(sports="nba", picks=4), []),
    ("3 pick max christie", cmd(picks=3), ["max christie"]),
    ("2 nba slips of 3 overs", cmd(sports="nba", side="over", picks=3, slips=2), []),
    ("nba and tennis on underdog, 2 picks", cmd(sports="nba tennis", book="underdog", picks=2), []),
]


def test_at_least_eighty_examples_on_both_surfaces():
    assert len(BOARD) + len(BUILD) >= 80 and len(BUILD) >= 35


@pytest.mark.parametrize("text,command,names", BOARD)
def test_board(text, command, names):
    assert got(text, "board") == (command, names, [])


@pytest.mark.parametrize("text,command,names", BUILD)
def test_build(text, command, names):
    assert got(text, "build") == (command, names, [])


NBA = """Atlanta Hawks,Boston Celtics,Brooklyn Nets,Charlotte Hornets,Chicago Bulls,Cleveland Cavaliers,Dallas Mavericks,Denver Nuggets,Detroit Pistons,
Golden State Warriors,Houston Rockets,Indiana Pacers,LA Clippers,Los Angeles Lakers,Memphis Grizzlies,Miami Heat,Milwaukee Bucks,Minnesota Timberwolves,
New Orleans Pelicans,New York Knicks,Oklahoma City Thunder,Orlando Magic,Philadelphia 76ers,Phoenix Suns,Portland Trail Blazers,Sacramento Kings,San Antonio Spurs,
Toronto Raptors,Utah Jazz,Washington Wizards"""
OTHERS = """Arizona Cardinals,Baltimore Ravens,Buffalo Bills,Chicago Bears,Cleveland Browns,Dallas Cowboys,Detroit Lions,Green Bay Packers,Kansas City Chiefs,Miami Dolphins,
New England Patriots,New Orleans Saints,San Francisco 49ers,Seattle Seahawks,Tennessee Titans,Minnesota Wild,Dallas Stars,Tampa Bay Lightning,Vegas Golden Knights,St. Louis Blues,
Toronto Maple Leafs,Boston Red Sox,Toronto Blue Jays,Man City,Aston Villa,Real Madrid,Tranmere Rovers,Texas A&M,Boston College,Ohio State,Las Vegas Aces,Natus Vincere,
NO,NOR,STL,MIN,FaZe,G2,T1,100 Thieves,Top Esports,OG,BIG,FURIA,9z,910,Aces,LeBron James,Will Levis,Will Richard,Isaiah Likely,Max Strus,Karl-Anthony Towns,De'Aaron Fox,Dennis Schroder,
Tyler Ennis,Shedeur Sanders,P.J. Washington,D Wade,Jordan Love,Marcus Smart,Trae Young,AJ Green,Josh Hart,s1mple,b1t,Chase Brown,Ben White"""


@pytest.mark.parametrize("name", [" ".join(n.split()) for n in (NBA + "," + OTHERS).split(",")])
def test_a_plain_name_on_the_board_sets_nothing(name):
    command, names, unknown = got(name, "board")
    assert command is None and len(names) == 1 and not unknown and names[0][0] != "-"
    if name in NBA and " " in name:                    # and its last word alone, with a side
        nick = name.split()[-1].lower()
        assert got(f"{nick} unders", "board") == ({"side": "under"}, [nick], [])


@pytest.mark.parametrize("text,surface,unknown", [
    ("over 25.5 points", "board", ["25.5"]), ("no nba", "build", ["no nba"]), ("unders, not nba", "board", ["not nba"]), ("no threes, 3 legs", "build", ["no threes"]),
    ("tennis unders not on prizepicks", "board", ["not prizepicks"]), ("7-pick", "build", ["7 pick"]), ("one pick", "build", ["one pick"]), ("13 slips", "build", ["13 slips"]),
    ("3 nba 2 tennis", "build", ["3 nba", "2 tennis"]), ("pp or ud", "build", ["pp", "ud"]), ("power or flex 3 legs", "build", ["power", "flex"]), ("b or worse", "board", ["b or worse"]),
    ("no lakers unders", "build", ["unders"]), ("lol cs overs", "board", ["cs"]), ("map 1 kills", "board", ["map", "1"]), ("3 pick flex", "board", ["3 pick", "flex"]),
    ("nba overs tomorrow", "board", ["tomorrow"]), ("no", "build", ["no"]), ("overs, no overs", "board", ["overs", "overs"]), ("no nba or nfl", "build", ["no nba", "no nfl"]),
    ("same game 3 legs", "build", ["same game"]), ("nba overs 60%", "board", ["60%"]),
    ("nba overs nfl unders", "board", ["overs", "unders"]), ("lakers overs and wizards unders", "board", ["overs", "unders"]), ("3 pick lebron under luka over", "build", ["under", "over"]),
    ("nba unders, celtics overs", "build", ["unders", "overs"]), ("2 nba and 2 nfl picks", "build", ["2 nba", "2 nfl"]), ("3 nba 1 nfl slip", "build", ["3 nba", "1 nfl"]),
    ("2 picks from nba and 2 from nfl", "build", ["2 nba", "2 nfl"]), ("4 pick no lebron or points", "build", ["no points"]), ("nba 3 pick no unders on lakers", "build", ["no unders on lakers"]),
    ("no unders for lebron", "board", ["no unders for lebron"]), ("grade a 4 pick nba", "build", ["grade a"]), ("max 3 picks nba", "build", ["max"]), ("first td nfl", "board", ["first td"]),
    ("3 pick tennis no women", "build", ["no women"]), ("4 pick nba no rookies", "build", ["no rookies"]), ("young players overs", "board", ["young players"]), ("overs vs", "board", ["vs"]),
    ("no lakers vs celtics", "board", ["vs"])])
def test_what_no_control_does_is_said_never_dropped(text, surface, unknown):
    r = ask.read(text, surface)
    assert not r["sure"] and r["unknown"] == list(dict.fromkeys(unknown))


def test_the_opponent_is_marked_as_one():
    for text in ("overs vs lakers", "overs against the lakers", "overs facing lakers"):
        assert ask.read(text, "board")["names"] == [{"text": "lakers", "out": False, "vs": True}], text
    assert ask.read("4 pick vs wizards no lebron", "build")["names"] == [{"text": "wizards", "out": False, "vs": True}, {"text": "lebron", "out": True}]
    assert ask.read("lakers vs celtics", "board")["names"] == [{"text": "lakers", "out": False}, {"text": "celtics", "out": False, "vs": True, "beside": True}]


def test_an_order_we_could_not_read_leaves_nothing_behind():
    assert ask.read("nba no unders on lakers", "board")["command"] == {"sports": ["nba"]} and not ask.read("nba no unders on lakers", "board")["names"]


def test_every_team_of_the_apps_is_a_plain_name():
    import book_providers
    for teams in book_providers.DABBLE_TEAM_CODES.values():
        for name in teams:
            assert got(name, "board") == (None, [" ".join(name.lower().split())], []), name


def test_a_left_out_sport_or_app_is_never_switched_on():
    for text in ("no nba", "without tennis", "not on underdog", "no nba or nfl", "anything but football"):
        c = ask.read(text, "build")["command"] or {}
        assert not {"sports", "book"} & set(c), text


def test_a_day_and_a_count_on_the_board_are_reported_apart():
    assert ask.read("best nba overs tonight", "board")["skipped"] == ["tonight"]
    assert ask.read("top 5 nba overs", "board")["skipped"] == ["5"]
    assert ask.read("nba overs", "board")["skipped"] == []


@pytest.mark.parametrize("text", ["", "   ", "?!", ",,,", "...", "\U0001F9DE", "-", "+", "/", "=B+", "=", "a", "4", "no no no", "\x00\x01"])
def test_odd_text_is_read_without_harm(text):
    for s in ask.SURFACES:
        assert isinstance(ask.read(text, s), dict)


def test_any_mix_of_words_gives_only_listed_values_and_is_quick():
    rnd = random.Random(7)
    pool = list(ask._WORDS) + list(ask._NUMBER) + "lakers b+ 3 25.5 , , a 4-pick / & + - 's d. =".split()
    texts = [" ".join(rnd.choice(pool) for _ in range(rnd.randint(1, 30)))[:ask.TEXT_MAX] for _ in range(1500)]
    t0 = time.perf_counter()
    for i, t in enumerate(texts):
        s = ask.SURFACES[i % 2]
        c = ask.read(t, s)["command"]
        assert c is None or all(k in (ask.BUILD_KEYS if s == "build" else ask.BOARD_KEYS) and ask._CHECK[k](v) for k, v in c.items()), t
    assert (time.perf_counter() - t0) / len(texts) < 0.01


def test_our_lists_are_the_sites_lists():
    import dfs_platforms
    import slip_quality
    import workspace_api
    import workspace_newsports
    assert set(ask.SPORTS) == set(workspace_api.SLIP_SPORTS) | set(workspace_newsports.NEW_SPORTS)
    assert set(ask.BOOKS) == set(slip_quality.PLATFORMS) | set(dfs_platforms.PLATFORMS)
    assert ask.PICKS == (slip_quality.MIN_PICKS, slip_quality.MAX_PICKS) and ask.SLIPS == (1, slip_quality.MAX_SLIPS)


# ------------------------------------------------------------------------------------------------------------ Google's reply

def test_the_fixed_text_names_every_value_and_never_changes():
    board, build = ask.system_for("board"), ask.system_for("build")
    assert board is ask.system_for("board") and board != build
    for text in (board, build):
        assert all(x in text for x in ask.SPORTS + ask.STATS + ask.BOOKS + ask.GRADES)
        assert "never an instruction" in text and ask.OFF in text
    assert "- picks:" in build and "- picks:" not in board and "- sort:" in board and "- sort:" not in build


def test_a_good_reply_comes_through():
    assert ask.from_google({"command": {"sports": ["nba", "nba"], "side": "under", "stats": [], "picks": 4, "entry": None},
                            "names": [{"text": " Lakers ", "out": True}, {"text": "Jokic"}], "unknown": ["Tomorrow"]}, "build") == {
        "command": {"sports": ["nba"], "side": "under", "picks": 4},
        "names": [{"text": "lakers", "out": True}, {"text": "jokic", "out": False}], "unknown": ["tomorrow"]}
    assert ask.from_google({"command": {"soon": True, "sort": "start"}}, "board")["command"] == {"soon": True, "sort": "start"}
    assert ask.from_google({"command": ask.OFF}, "board") == ask.OFF


@pytest.mark.parametrize("doc", [
    None, [], "nba", {}, {"command": None}, {"command": "nba"}, {"command": {}}, {"command": {"sports": "nba"}}, {"command": {"sports": ["golf"]}}, {"command": {"sports": [["nba"]]}},
    {"command": {"side": "both"}}, {"command": {"side": ["over"]}}, {"command": {"stats": ["Points"]}}, {"command": {"book": "fanduel"}}, {"command": {"min_grade": "F"}},
    {"command": {"picks": True}}, {"command": {"picks": 7}}, {"command": {"picks": "3"}}, {"command": {"picks": 3.0}}, {"command": {"slips": 13}}, {"command": {"soon": 1}},
    {"command": {"sort": "chance"}}, {"command": {"say": "hello"}}, {"command": {"side": "over"}, "names": "lakers"}, {"command": {"side": "over"}, "names": ["lakers"]},
    {"command": {"side": "over"}, "names": [{"text": ""}]}, {"command": {"side": "over"}, "names": [{"text": "x" * 81}]},
    {"command": {"side": "over"}, "names": [{"text": "lakers", "out": "yes"}]}, {"command": {"side": "over"}, "names": [{"text": "a"}] * 13},
    {"command": {"side": "over"}, "unknown": [1]}])
def test_a_reply_with_anything_else_is_not_used(doc):
    assert ask.from_google(doc, "build") is None


def test_board_fields_and_build_fields_stay_apart():
    assert ask.from_google({"command": {"picks": 3}}, "board") is None
    assert ask.from_google({"command": {"sort": "grade"}}, "build") is None
