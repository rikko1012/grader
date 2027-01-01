"""NHL price-only coverage may never consume a primary slot or provide a forecast."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import automatic, discover, identity, member_research, nhl_price_rosters as spare, nhl_pp_keep
from sports.new_sports import price_options, quotes, store
from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_period_research_1226 import NOW, NEXT, attach, item, offer, rows

REGULAR = ("NYR", "PHI")
PRICE = ("NJD", "NYI")
PEOPLE = {"NJD": (4, "Fixture Player"), "NYI": (6, "Other Skater"),
          "NYR": (3, "Primary Player"), "PHI": (7, "Second Primary")}
DAY = NEXT[:10]


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(discover, "datetime", Clock)
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES", "SPORTS_ACTIVE_CALENDAR",
                 "SPORTS_NHL_PP_ROSTERS_1229", "SPORTS_NHL_PP_FACTS_1227", "SPORTS_NHL_PP_KEEP_1227"):
        monkeypatch.setenv(name, "1")


def game(tags=PRICE, eid=2025020421):
    def club(tag):
        tid, abbr, name, _ = identity._BOOK_TEAMS["nhl"][tag]
        return dict(id=int(tid), abbrev=abbr, commonName={"default": name})
    return dict(id=eid, gameState="FUT", gameScheduleState="OK", startTimeUTC=NEXT, gameDate=DAY,
                season=20252026, gameType=2, awayTeam=club(tags[0]), homeTeam=club(tags[1]))


def roster(tag):
    who, name = PEOPLE[tag]
    first, last = name.split(" ", 1)
    player = dict(id=who, firstName={"default": first}, lastName={"default": last}, positionCode="D",
                  headshot=f"https://assets.nhle.com/mugs/nhl/20252026/{tag}/{who}.png")
    return dict(forwards=[], defensemen=[player], goalies=[])


def line(tag, *, period=False, now=NOW):
    tags = REGULAR if tag in REGULAR else PRICE
    other = tags[1 - tags.index(tag)]
    who, name = PEOPLE[tag]
    clubs = identity._BOOK_TEAMS["nhl"]
    o = offer("shots_on_goal" if period else "goals", event_id="nhl:prizepicks:" + ("202" if tag in REGULAR else "101"),
              player_id=f"nhl:prizepicks:{1000*int(period)+who}", player=name,
              offer_id=str(8100 + who + 500 * int(period)), team=tag, opponent=other, teams=list(tags),
              match=" @ ".join(tags), team_name=clubs[tag][2], opponent_name=clubs[other][3],
              observed_at=wire.iso(now.timestamp()-1))
    return o if period else dict(o, scope="full_game", label="Goals")


def captured(primary=True, *, now=NOW):
    regular = [dict(line(REGULAR[0], now=now), offer_id="23456")] if primary else []
    prices = [line(tag, now=now) for tag in PRICE] + [line(PRICE[0], period=True, now=now)]
    if primary:
        prices.insert(0, line(REGULAR[0], now=now))
    at = prices[0]["observed_at"]
    block = dict(sport="nhl", platform=wire.PP, seen=at, main={}, other=[item(o) for o in prices])
    return quotes._inventory("nhl", wire.PP, at, dict(offers=regular, received=len(regular) + 2*len(prices),
                                                      research_prices=block))


def publish(directory, board, now=NOW):
    active = [wire.unpack("nhl", board["built_at"], entry[0]) for entry in board["research_prices"]["other"]]
    return rows(attach(directory, active, now=now), now)


def run(root, board, *, games=None, limit=4, change=None, schedule=False):
    directory = root / "nhl"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "offers.json"
    path.write_text(json.dumps(board))
    history = directory / "history.db"
    if not history.exists():
        boxes, split = details()
        store.append(history, boxes)
        store.append(directory / "splits" / "history.db", split)
    calls = []

    class Client:
        retry_slot = True

        def get(self, url):
            if "/score/" in url:
                assert not calls and self.retry_slot
                calls.append("schedule")
                body = dict(games=[game(), game(REGULAR, 2025020422)] if games is None else games)
            else:
                assert url.endswith("/current")
                tag = url.split("/")[-2]
                assert self.retry_slot is (tag in REGULAR)
                calls.append(tag)
                body = roster(tag)
            if change:
                change(calls[-1], body, directory)
            return json.dumps(body)

    client = Client()
    if schedule:
        report = automatic.tick(root, now=NOW.timestamp(), sport="nhl", kind="entities",
                                entity_collector=lambda *a, **kw: discover.batch(*a, **kw, client=client))
    else:
        report = discover.batch("nhl", NOW.date(), root, max_details=limit, client=client)
    assert len(calls) <= limit + 1 and client.retry_slot
    return directory, calls, report


@pytest.mark.parametrize("primary", [True, False])
def test_exact_scheduled_pair_publishes_only_research_logs(tmp_path, primary):
    board = captured(primary)
    directory, calls, report = run(tmp_path, board)
    assert calls == ["schedule", *(REGULAR if primary else ()), *PRICE]
    assert report["cycle_complete"] and report["events"] == int(primary) and report["nhl_pp_events"] == 1
    events, players = discover.load(directory, NOW.isoformat())
    assert len(events) == int(primary) and len(players) == 2 * int(primary)
    assert not identity.resolve(line("NJD"), events, players, now=NOW.isoformat())["resolved"]
    shown = publish(directory, board)
    assert len(shown) == 3 + int(primary) and all("research_log" in r for r in shown)
    if primary:
        assert shown[0]["link"] == {"player_id": "nhl:nhl:3", "event_id": "nhl:nhl:2025020422"}
    assert shown[-1]["link"] == shown[-3]["link"] == {"player_id":"nhl:nhl:4", "event_id":"nhl:nhl:2025020421"}
    assert nhl_period.checked(shown[-1]["offer"], shown[-1]["research_log"], NOW.isoformat())
    assert all(r["price_ladder_only"] and not {"forecast", "grade", "units"}.intersection(r) for r in shown)
    assert [r["research_log"]["games"][0][-1] for r in shown[-3:]] == [1, 0, 1]


@pytest.mark.parametrize("limit", [0, 1, 2, 3])
def test_regular_cursor_and_partial_roster_budget_come_first(tmp_path, limit):
    directory, calls, report = run(tmp_path, captured(), limit=limit)
    assert calls == ["schedule", *REGULAR[:limit]]
    assert report["cycle_complete"] == (limit >= 2) and not report.get("nhl_pp_events")
    assert not (directory / "rosters" / "1.json").exists()


@pytest.mark.parametrize("variant", ["seal", "one_side", "cross", "start", "label", "offer", "empty",
                                     "withdrawn", "expired", "received", "inventory", "flag", "unverified"])
def test_a_bad_price_cannot_request_a_roster_or_open_a_date(tmp_path, monkeypatch, variant):
    board = captured(False)
    groups = board["research_prices"]["other"]
    base = line("NJD")
    if variant == "seal":
        groups[0][1][0] = "invalid"
    elif variant == "one_side":
        groups.pop(1)
    elif variant == "cross":
        groups[0] = item(dict(base, teams=list(reversed(PRICE)), match="NYI @ NJD"))
    elif variant == "start":
        groups[0] = item(dict(base, start=wire.iso(wire.ts(NEXT)+60)))
    elif variant == "label":
        groups[0] = item(dict(base, opponent_name="Other Team"))
    elif variant == "offer":
        groups[0] = item(dict(base, offer_id=line("NYI")["offer_id"]))
    elif variant == "empty":
        groups.clear()
    elif variant == "withdrawn":
        board.pop("research_prices")
    elif variant == "expired":
        board = captured(False, now=NOW-timedelta(seconds=wire.LIFE-1))
    elif variant == "received":
        board["received"] = 1
    elif variant == "inventory":
        board["inventory_rows"] += 1
    elif variant == "flag":
        monkeypatch.setenv("SPORTS_NHL_PP_ROSTERS_1229", "0")
    else:
        groups[0][2] = ["not a raw source"]
    _, calls, report = run(tmp_path, board)
    assert not calls and report["reason"] == "no_offered_games"


@pytest.mark.parametrize("fault", ["shift", "duplicate", "live", "postponed", "tag", "team", "order", "nickname",
                                   "duplicate_team", "other_date", "duplicate_alias", "rollover"])
def test_exact_official_schedule_required_before_any_spare_request(tmp_path, fault):
    extra = game()
    games = [game(REGULAR, 2025020422), extra]
    if fault == "shift":
        extra["startTimeUTC"] = wire.iso(wire.ts(NEXT)-60)
    elif fault == "duplicate":
        games.append(dict(extra, gameState="LIVE"))
    elif fault == "live":
        extra["gameState"] = "LIVE"
    elif fault == "postponed":
        extra["gameScheduleState"] = "PPD"
    elif fault == "tag":
        extra["homeTeam"]["abbrev"] = "BAD"
    elif fault == "team":
        extra["awayTeam"]["id"] = 99
    elif fault == "order":
        extra["awayTeam"], extra["homeTeam"] = extra["homeTeam"], extra["awayTeam"]
    elif fault == "nickname":
        extra["homeTeam"]["commonName"]["default"] = "Other"
    elif fault == "duplicate_team":
        games.append(game(eid=2025020423))
    elif fault == "other_date":
        extra["gameDate"] = "2025-12-11"
    elif fault == "duplicate_alias":
        other = game(eid=2025020424)
        other["awayTeam"]["id"], other["homeTeam"]["id"] = 12, 13
        games.append(other)
    elif fault == "rollover":
        extra["season"] = 20242025
    directory, calls, report = run(tmp_path, captured(), games=games)
    assert calls == ["schedule", *REGULAR] and report["events"] == 1 and not report.get("nhl_pp_events")
    assert publish(directory, captured())[0].get("link")


@pytest.mark.parametrize("fault", ["bad_roster", "wrong_club", "withdraw", "advance", "no_time", "identity",
                                   "duplicate_id", "same_name", "role", "missing_name", "moved"])
def test_broken_optional_proof_cannot_displace_standard_result(tmp_path, monkeypatch, fault):
    now = [0.]
    monkeypatch.setattr(spare, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(discover, "time", spare.time)

    def change(tag, body, directory):
        if tag == REGULAR[1] and fault == "no_time":
            now[0] = 39
        if tag != PRICE[0]:
            return
        player = body["defensemen"][0]
        if fault == "bad_roster":
            raise TimeoutError
        if fault == "wrong_club":
            player["headshot"] = player["headshot"].replace("/NJD/", "/NYI/")
        if fault == "withdraw":
            (directory / "offers.json").write_text("{}")
        if fault == "advance":
            now[0] = 91
        if fault == "identity":
            player["firstName"]["default"] = "Different"
        if fault == "duplicate_id":
            body["defensemen"].append(deepcopy(player))
        if fault == "same_name":
            body["defensemen"].append(dict(player, id=91, headshot=player["headshot"].replace("4.png", "91.png")))
        if fault == "role":
            player["positionCode"] = "L"
        if fault == "missing_name":
            body["defensemen"].clear()
        if fault == "moved":
            path = directory / "calendar" / (DAY + ".json")
            path.write_text(path.read_text() + " ")

    board = captured()
    directory, calls, report = run(tmp_path, board, change=change)
    assert calls[:3] == ["schedule", *REGULAR] and report["cycle_complete"] and report["events"] == 1
    if fault == "no_time":
        assert len(calls) == 3
    if fault in ("withdraw", "advance", "moved", "bad_roster"):
        assert calls[3:] == ["NJD"]
    result = publish(directory, board)
    assert result[0]["link"]["player_id"] == "nhl:nhl:3"
    assert "link" not in result[1] and "link" not in result[-1]


@pytest.mark.parametrize("code", [403, 429])
def test_source_holds_still_reach_the_scheduler(tmp_path, code):
    def fail(tag, body, directory):
        if tag == "NJD":
            error = OSError()
            error.response = SimpleNamespace(status_code=code, headers={})
            raise error

    _, calls, report = run(tmp_path, captured(), change=fail, schedule=True)
    assert calls == ["schedule", *REGULAR, "NJD"]
    assert report["status"] == "retry_scheduled" and report["retry_at"] >= NOW.timestamp()+3600


@pytest.mark.parametrize("case", ["file", "calendar", "disabled", "age", "role", "one_side", "revised_game"])
def test_even_saved_games_need_a_current_roster_and_quote(tmp_path, monkeypatch, case):
    board = captured()
    directory, _, _ = run(tmp_path, board)
    assert all(r.get("research_log") for r in publish(directory, board))
    now = NOW
    if case == "file":
        (directory / "rosters" / "1.json").write_text("{}")
    elif case == "calendar":
        path = directory / "calendar" / (DAY + ".json")
        path.write_text(path.read_text() + " ")
    elif case == "disabled":
        monkeypatch.setenv("SPORTS_NHL_PP_ROSTERS_1229", "0")
    elif case == "age":
        now += timedelta(seconds=21600)
        board = captured(now=now)
    elif case == "role":
        board["research_prices"]["other"][-1] = item(dict(line("NJD", period=True), role="F"))
    elif case == "one_side":
        board["research_prices"]["other"].pop(-2)
    else:
        for i, tag in enumerate((*PRICE, "NJD"), 1):
            board["research_prices"]["other"][i] = item(dict(line(tag, period=i==3), event_id="nhl:prizepicks:505"))
    current = publish(directory, board, now)
    assert current[0].get("research_log") and "research_log" not in current[-1]


def test_cache_corruption_and_forecast_access_never_make_a_binding(tmp_path):
    board = captured()
    directory, _, _ = run(tmp_path, board)
    path = spare._slot(directory, DAY + ".json")
    packet = json.loads(path.read_text())
    packet["games"][0]["teams"][0]["players"][0]["id"] = "nhl:nhl:3"
    path.write_text(json.dumps(packet))
    assert not publish(directory, board)[1].get("research_log")
    assert not member_research.attach(directory, "nhl", [dict(offer=line("NJD"))], NOW.isoformat(), 65536, 3)


def test_a_verified_pair_survives_a_fresh_calendar_without_new_or_stolen_sends(tmp_path):
    board = captured()
    directory, _, _ = run(tmp_path, board)
    state = directory / "entities-progress.json"
    state.write_text("{}")
    directory, calls, report = run(tmp_path, board, limit=0)
    assert calls == ["schedule"] and report["nhl_pp_events"] == 1
    assert all(r.get("research_log") for r in publish(directory, board))
    state.write_text("{}")
    _, calls, report = run(tmp_path, board, games=[game(REGULAR, 2025020422)])
    assert calls == ["schedule"] and not report.get("nhl_pp_events")
    assert not publish(directory, board)[1].get("research_log")


def test_another_primary_date_keeps_its_turn(tmp_path):
    board = captured()
    board["offers"].append(dict(board["offers"][0], offer_id="9988", start=wire.iso(wire.ts(NEXT) + 86400)))
    board["received"] += 1
    board["inventory_rows"] += 1
    _, calls, report = run(tmp_path, board)
    assert report["needs_calendar_followup"] and not report.get("nhl_pp_events")
    assert calls == ["schedule", *REGULAR]


def test_new_pair_goes_before_retry_and_renewal_preserves_primary_cursor(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_ROSTER_ROOM_0101", "0")      # the order within the shared four sends
    pair = ("PIT", "BOS")
    for index, tag in enumerate(pair):
        monkeypatch.setitem(PEOPLE, tag, (20+index, f"Spare Player{index}"))
    board = captured()
    for i, tag in enumerate(pair):
        o = dict(line(PRICE[i]), teams=list(pair), team=tag, opponent=pair[1-i], match="PIT @ BOS",
                 team_name=identity._BOOK_TEAMS["nhl"][tag][2], opponent_name=identity._BOOK_TEAMS["nhl"][pair[1-i]][3],
                 player=PEOPLE[tag][1], player_id=f"nhl:prizepicks:{20+i}", event_id="nhl:prizepicks:303",
                 offer_id=str(9910+i))
        board["research_prices"]["other"].append(item(o))
        board["received"] += 2
    games = [game(), game(REGULAR, 2025020422), game(pair, 2025020423)]

    def fail(tag, body, directory):
        if tag == "NYI":
            raise TimeoutError

    directory, calls, report = run(tmp_path, board, games=games, change=fail)
    assert calls == ["schedule", *REGULAR, *PRICE] and not report.get("nhl_pp_events")
    state = directory / "entities-progress.json"
    state.write_text("{}")
    _, calls, report = run(tmp_path, board, games=games, limit=2)
    assert calls == ["schedule", *pair] and report["nhl_pp_events"] == 1
    state.write_text("{}")
    _, calls, report = run(tmp_path, board, games=games, limit=2)
    assert calls == ["schedule", *PRICE] and report["nhl_pp_events"] == 2
    assert json.loads(state.read_text())["done_teams"] == []


def test_a_short_optional_turn_returns_the_regular_line_first(tmp_path, monkeypatch):
    board = captured()
    directory, _, _ = run(tmp_path, board)
    # The optional fixture sorts earlier by provider event ID and appears first on the wire.
    groups = board["research_prices"]["other"]
    groups[0], groups[1] = groups[1], groups[0]
    elapsed = [0.]
    monkeypatch.setattr(member_research, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    normal = nhl_pp_keep.Kept.lookup

    def slow(self, *args):
        elapsed[0] += 5
        return normal(self, *args)
    monkeypatch.setattr(nhl_pp_keep.Kept, "lookup", slow)
    shown = publish(directory, board)
    assert [r["offer"]["team"] for r in shown] == ["NJD", "NYR", "NYI", "NJD"]
    assert [r["offer"]["team"] for r in shown if "research_log" in r] == ["NYR"]


def test_optional_game_cannot_displace_a_regular_log_at_the_wire_cap(tmp_path, monkeypatch):
    board = captured()
    directory, _, _ = run(tmp_path, board)
    block = board["research_prices"]
    groups = block["other"]
    groups[0], groups[1] = groups[1], groups[0]
    data = dict(sport="nhl", rows=[], counts={})
    cost = sum(len(price_options._encode(g)) + 2 for g in groups)

    def limited(*args, **kw):
        for row in args[2]:
            if row["offer"]["team"] in ("NJD", "NYR") and row["offer"]["scope"] == "full_game":
                row["research_log"] = dict(games=["x"*240])
                row["_nhl_price_tail"] = row["offer"]["team"] == "NJD"
    monkeypatch.setattr(member_research, "attach", limited)
    packed = price_options._extras(data, block, cost+410, NOW, None, directory, float("inf"), 1000, None)
    assert [entry[0] for entry in packed] == [entry[0] for entry in groups]
    assert [i for i, entry in enumerate(packed) if entry[2]] == [1]
    assert "_nhl_price_tail" not in json.dumps(packed)


def test_a_goals_only_game_keeps_its_logs_after_the_first_hour(tmp_path, monkeypatch):
    """Live 2027-01-01: a date comes round about once an hour, so a one-hour roster was gone before it could be read again."""
    directory, _, _ = run(tmp_path, captured())
    later = NOW + timedelta(seconds=3700)
    board = captured(now=later)
    assert all(r.get("research_log") for r in publish(directory, board, later))
    monkeypatch.setenv("SPORTS_NHL_PP_ROSTER_ROOM_0101", "0")
    assert "research_log" not in publish(directory, board, later)[-1]


def test_a_newer_roster_of_the_same_club_is_used_and_a_broken_one_is_not(tmp_path):
    """Another date may read the same club. The saved game then goes on with that newer roster."""
    board = captured()
    directory, _, _ = run(tmp_path, board)
    packet = json.loads(spare._slot(directory, DAY + ".json").read_text())
    doc = {k: v for k, v in packet["games"][0]["teams"][0].items() if k != "origin"}
    path = directory / "rosters" / (str(doc["team"]["id"]) + ".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(doc))
    assert all(r.get("research_log") for r in publish(directory, board))
    path.write_text(json.dumps(dict(doc, team=dict(doc["team"], id=99))))
    assert "research_log" not in publish(directory, board)[-1]


@pytest.mark.parametrize("room,asked", [("1", True), ("0", False)])
def test_goals_only_games_do_not_depend_on_what_the_ordinary_rosters_left(tmp_path, monkeypatch, room, asked):
    """Four ordinary rosters in the turn used to leave nothing for the goals-only game."""
    monkeypatch.setenv("SPORTS_NHL_PP_ROSTER_ROOM_0101", room)
    board, teams = captured(), ("PIT", "BOS")
    for index, tag in enumerate(teams):
        monkeypatch.setitem(PEOPLE, tag, (20 + index, f"Spare Player{index}"))
    first = dict(line(REGULAR[0]), team="PIT", opponent="BOS", teams=list(teams), match="PIT @ BOS", player="Spare Player0",
                 player_id="nhl:prizepicks:20", event_id="nhl:prizepicks:303", offer_id="34567", team_name="Penguins",
                 opponent_name="Boston Bruins")
    board["offers"].append(first)
    board["received"] += 1
    board["inventory_rows"] += 1
    directory = tmp_path / "nhl"
    directory.mkdir()
    (directory / "offers.json").write_text(json.dumps(board))
    asked_for = []

    class Client:
        retry_slot = False

        def get(self, url):
            if "/score/" in url:
                return json.dumps(dict(games=[game(), game(REGULAR, 2025020422), game(teams, 2025020423)]))
            asked_for.append(url.split("/")[-2])
            return json.dumps(roster(asked_for[-1]))

    report = discover.batch("nhl", NOW.date(), tmp_path, client=Client())
    assert set(asked_for[:4]) == {*REGULAR, *teams} and report["cycle_complete"]
    assert asked_for[4:] == (list(PRICE) if asked else []) and bool(report.get("nhl_pp_events")) is asked


def test_a_date_without_a_coming_game_does_not_hold_the_next_one_back(tmp_path):
    def collector(*_, **__):
        return dict(sport="nhl", cycle_complete=True, events=collector.events)
    for collector.events, wait in ((0, 300), (3, 900)):
        root = tmp_path / str(wait)
        automatic.tick(root, now=NOW.timestamp(), sport="nhl", kind="entities", entity_collector=collector)
        due = [j["due"] for j in automatic.status(root, now=NOW.timestamp())["jobs"] if (j["sport"], j["kind"]) == ("nhl", "entities")]
        assert due == [NOW.timestamp() + wait]
