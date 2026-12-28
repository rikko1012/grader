"""An alternate-only game can spend spare roster slots on an existing scoreboard turn."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import automatic, discover, identity, quotes

NOW = datetime(2026, 12, 28, 0, 59, tzinfo=timezone.utc)
START = "2027-01-02T17:00:00+00:00"


def game(i=42, home="BBB", away="AAA", start=START, state="pre"):
    teams = [dict(team=dict(id=str(10 * i + j), abbreviation=t, displayName=f"{t} University {t} Mascot",
                            name=f"{t} Mascot")) for j, t in enumerate((home, away))]
    return dict(competitions=[dict(id=i, date=start, competitors=teams, status={"type": {"state": state}})])


def captured(age=1, primary=True):
    stamp = (NOW - timedelta(seconds=age)).isoformat()
    others = []
    for j, (club, opp) in enumerate((("AAA", "BBB"), ("BBB", "AAA"))):
        o = dict(sport="cfb", platform=wire.PP, event_id="cfb:prizepicks:123", player_id=f"cfb:prizepicks:12{j}",
                 player=f"Fixture {j}", role="WR", team=club, team_name=f"{club} Mascot", teams=["AAA", "BBB"],
                 opponent=opp, opponent_name=f"{opp} University {opp} Mascot", match="AAA @ BBB", stat="pp_anytime_td",
                 label="Anytime TDs", scope="full_game", start=START, offer_id=f"22{j}", variant="demon", line=.5,
                 sides={"over":{"multiplier":None}}, revision=str(j)*64, observed_at=stamp)
        choices = [["demon", .5, 1]]
        others.append([wire.pack(o), [wire.seal(o, choices), choices], None])
    offers = [dict(team="CCC", opponent="DDD", start=START, event_id="cfb:prizepicks:99")] if primary else []
    block = dict(sport="cfb", platform=wire.PP, seen=stamp, main={}, other=others)
    return quotes._inventory("cfb", wire.PP, stamp, dict(offers=offers, received=len(offers)+2, research_prices=block))


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(discover, "datetime", Clock)
    for switch in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SPORTS_CFB_SCORER_ROSTERS_1228", "SPORTS_ACTIVE_CALENDAR"):
        monkeypatch.setenv(switch, "1")


def run(root, board, limit=4, *, withdraw=False, slate=None, intercept=None, scheduler=False):
    directory = root / "cfb"
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / "offers.json"
    path.write_text(json.dumps(board))
    if slate is None:
        slate = [game(), game(43, "DDD", "CCC")]
    calls = []

    class Client:
        retry_slot = True

        def get(self, url):
            if "scoreboard?" in url:
                assert "dates=20270102" in url and "groups=80" in url
                calls.append("scoreboard")
                if withdraw == "schedule":
                    path.write_text(json.dumps(dict(board, research_prices={})))
                return json.dumps(dict(events=slate))
            assert url.endswith("/roster?limit=500")
            team = url.split("/")[-2]
            # GitHub's generic HTTP retry slot is for the primary collector.
            assert self.retry_slot is (team in ("430", "431"))
            calls.append(team)
            if team == withdraw:
                path.write_text(json.dumps(dict(board, research_prices={})))
            if intercept:
                alternate = intercept(team)
                if alternate is not None:
                    return alternate
            return json.dumps(dict(team={"id":team}, athletes=[dict(id=team, displayName=f"Fixture {int(team)%2 ^ 1}",
                                                                      position={"abbreviation":"WR"})]))
    if scheduler:
        def collect(*args, **kwargs):
            return discover.batch(*args, **kwargs, client=Client())
        report = automatic.tick(root, now=NOW.timestamp(), sport="cfb", kind="entities", entity_collector=collect)
    else:
        report = discover.batch("cfb", NOW.date(), root, max_details=limit, client=Client())
    assert len(calls) <= 1 + limit
    return report, calls


@pytest.mark.parametrize("limit", [0, 1, 2, 3, 4])
def test_primary_order_completion_and_calendar_progress_do_not_change(tmp_path, limit):
    board = captured()
    old, old_calls = run(tmp_path/"plain", dict(board, research_prices={}), limit)
    new, calls = run(tmp_path/"extra", board, limit)
    assert old_calls == ["scoreboard", "430", "431"][:limit+1]
    assert calls == old_calls + (["420", "421"] if limit == 4 else [])
    assert new["events"] == 1 + (limit == 4) and old["events"] == 1
    for key in ("date", "cycle_complete", "needs_calendar_followup"):
        assert new.get(key) == old.get(key)
    assert ((tmp_path/"plain/cfb/entities-progress.json").read_bytes()
            == (tmp_path/"extra/cfb/entities-progress.json").read_bytes())
    events, players = discover.load(tmp_path/"extra/cfb", NOW.isoformat())
    block = board["research_prices"]
    o = wire.unpack("cfb", block["seen"], block["other"][0][0])
    proof = identity.resolve(o, events, players, now=NOW.isoformat())
    assert proof["resolved"] is (limit == 4)
    if proof["resolved"]:
        assert proof["event_id"] == "cfb:espn:42" and proof["player_id"] == "cfb:espn:421"
        assert not identity.resolve(dict(o, player="Unlisted"), events, players, now=NOW.isoformat())["resolved"]


@pytest.mark.parametrize("fault", ["stale", "future", "partial", "off", "incomplete", "withdrawn", "corrupt",
                                    "other_sport", "unpaired", "unsealed", "nonmatching", "moved", "live", "duplicate"])
def test_invalid_or_ambiguous_hints_do_not_spend_a_slot(tmp_path, monkeypatch, fault):
    board = captured({"stale":300, "future":-1}.get(fault, 1))
    block = board["research_prices"]
    slate = [game(), game(43, "DDD", "CCC")]
    if fault == "partial":
        board["inventory_rows"] += 1
    if fault == "off":
        monkeypatch.setenv("SPORTS_CFB_SCORER_ROSTERS_1228", "0")
    if fault == "incomplete":
        board["received"] = len(board["offers"])
    if fault == "corrupt":
        block["other"][0][1][1][0][1] = 1.5
    if fault == "other_sport":
        block["sport"] = "nhl"
    if fault == "unpaired":
        block["other"].pop()
    if fault == "unsealed":
        block["other"][0][2] = ["bad", block["seen"], None, None]
    if fault == "nonmatching":
        slate[0] = game(home="EEE")
    if fault == "moved":
        slate[0] = game(start="2027-01-02T17:01:00+00:00")
    if fault == "live":
        slate[0] = game(state="in")
    if fault == "duplicate":
        slate.append(game(99))
    report, calls = run(tmp_path, board, withdraw="schedule" if fault=="withdrawn" else None, slate=slate)
    assert calls == ["scoreboard", "430", "431"]
    assert report["events"] == 1 and report["cycle_complete"]


def test_no_primary_turn_means_no_new_request(tmp_path):
    report, calls = run(tmp_path, captured(primary=False))
    assert report["reason"] == "no_offered_games" and not calls


@pytest.mark.parametrize("withdraw,expected", [("430", []), ("420", ["420"])])
def test_mid_roster_withdrawal_stops_the_optional_read(tmp_path, withdraw, expected):
    report, calls = run(tmp_path, captured(), withdraw=withdraw)
    assert calls == ["scoreboard", "430", "431"] + expected
    assert report["events"] == 1 and report["rosters_fetched"] == 2 and report["cycle_complete"]
    assert not (tmp_path/"cfb/rosters/420.json").exists()
    events, _ = discover.load(tmp_path/"cfb", NOW.isoformat())
    assert [e["id"] for e in events] == ["cfb:espn:43"]


def test_contradictory_abbreviation_elsewhere_on_the_same_slate_is_not_an_alias(tmp_path):
    third = game(44, "FFF", "GGG")
    third["competitions"][0]["competitors"][0]["team"]["abbreviation"] = "AAA"
    _, calls = run(tmp_path, captured(), slate=[game(), game(43, "DDD", "CCC"), third])
    assert calls == ["scoreboard", "430", "431"]


@pytest.mark.parametrize("duplicate", ["primary", "other", "in", "post", "empty"])
def test_raw_competition_id_must_be_unique_across_the_whole_response(tmp_path, duplicate):
    slate = [game(), game(43, "DDD", "CCC")]
    if duplicate == "primary":
        slate[0]["competitions"][0]["id"] = "43"
    else:
        collision = game(44, "EEE", "FFF", state=duplicate if duplicate in ("in", "post") else "pre")
        other = collision["competitions"][0]
        other["id"] = "42"
        if duplicate == "empty":
            other["competitors"] = []
        slate.append(collision)
    report, calls = run(tmp_path, captured(), slate=slate)
    assert report["events"] == 1 and calls == ["scoreboard", "430", "431"]
    events, _ = discover.load(tmp_path / "cfb", NOW.isoformat())
    assert [e["id"] for e in events] == ["cfb:espn:43"]


@pytest.mark.parametrize("case", ["one_missing", "second_price", "merged_half"])
def test_full_game_scorer_inventory_lower_bound(tmp_path, case):
    board = captured()
    items = board["research_prices"]["other"]
    if case == "one_missing":
        board["received"] -= 1
    else:
        o = wire.unpack("cfb", board["built_at"], items[0][0])
        choices = [["demon", .5, 1], ["demon", 1.5, 1]]
        if case == "second_price":
            items[0][1] = [wire.seal(o, choices), choices]
        else:
            half = dict(o, scope="first_half", stat="rec", label="Receptions", offer_id="330")
            items.append([wire.pack(half), [wire.seal(half, choices), choices], None])
    report, calls = run(tmp_path, board)
    assert calls == ["scoreboard", "430", "431"] + (["420", "421"] if case == "merged_half" else [])
    assert report["events"] == 1 + (case == "merged_half")


def assert_primary_only(root):
    folder = root / "cfb"
    events = json.loads((folder/"calendar/2027-01-02.json").read_bytes())["events"]
    assert [e["id"] for e in events] == ["cfb:espn:43"]
    progress = json.loads((folder/"entities-progress.json").read_bytes())
    assert progress["in_progress"] is False and progress["calendars"]["2027-01-02"]
    assert sorted(p.stem for p in (folder/"rosters").glob("*.json")) == ["430", "431"]


@pytest.mark.parametrize("failure", ["timeout", "invalid_json", "empty", "wrong_team", "withdraw", "withdraw_timeout"])
def test_failed_last_roster_does_not_publish_any_optional_data_or_retry_primary(tmp_path, failure):
    def fail(team):
        if team == "421":
            assert_primary_only(tmp_path)
            if "timeout" in failure:
                raise TimeoutError
            if failure == "empty":
                return json.dumps(dict(team=dict(id="421"), athletes=[]))
            if failure == "wrong_team":
                return json.dumps(dict(team=dict(id="420"), athletes=[dict(id=21, displayName="Fixture 0")]))
            if failure == "invalid_json":
                return "{"
    report, calls = run(tmp_path, captured(), intercept=fail, scheduler=True,
                        withdraw="421" if failure.startswith("withdraw") else None)
    assert calls == ["scoreboard", "430", "431", "420", "421"]
    assert report["status"] == "collected" and report["cycle_complete"]
    assert report["events"] == 1 and report["rosters_fetched"] == 2
    assert_primary_only(tmp_path)
    with automatic.connect(tmp_path) as db:
        assert tuple(db.execute("SELECT attempts, due FROM jobs WHERE sport='cfb' AND kind='entities'").fetchone()) == (
            0, NOW.timestamp() + 900)


@pytest.mark.parametrize("status", [403, 429])
def test_optional_source_blocks_keep_normal_cooldown_and_primary_progress(tmp_path, status):
    from requests import HTTPError, Response
    def block(team):
        if team == "420":
            response = Response()
            response.status_code = status
            response.headers["Retry-After"] = "4200"
            raise HTTPError(response=response)
    report, calls = run(tmp_path, captured(), scheduler=True, intercept=block)
    assert calls == ["scoreboard", "430", "431", "420"]
    assert report["status"] == "retry_scheduled" and report["retry_at"] == NOW.timestamp() + 4200
    with automatic.connect(tmp_path) as db:
        assert db.execute("SELECT until FROM source_holds WHERE source='espn'").fetchone()[0] == NOW.timestamp() + 4200
    assert_primary_only(tmp_path)


def test_first_failed_attempt_spends_a_slot_before_considering_the_next_pair(tmp_path):
    board = captured()
    items = board["research_prices"]["other"]
    for j, (tag, opp) in enumerate((("EEE", "FFF"), ("FFF", "EEE"))):
        offer = wire.unpack("cfb", board["built_at"], items[j][0])
        o = dict(offer, event_id="cfb:prizepicks:345", offer_id=str(401+j), player_id=f"cfb:prizepicks:40{j}",
                 team=tag, team_name=f"{tag} Mascot", opponent=opp, opponent_name=f"{opp} University {opp} Mascot",
                 teams=["EEE", "FFF"], match="EEE @ FFF")
        choices = items[j][1][1]
        items.append([wire.pack(o), [wire.seal(o, choices), choices], None])
    board["received"] += 2
    def fail(team):
        if team == "420":
            raise TimeoutError
    slate = [game(), game(43, "DDD", "CCC"), game(44, "FFF", "EEE")]
    report, calls = run(tmp_path, board, slate=slate, intercept=fail)
    assert calls == ["scoreboard", "430", "431", "420"]
    assert report["cycle_complete"] and report["events"] == 1
    assert_primary_only(tmp_path)
    # Positive control: with one more slot the second pair actually qualifies.
    report, calls = run(tmp_path/"control", board, 5, slate=slate, intercept=fail)
    assert calls == ["scoreboard", "430", "431", "420", "440", "441"]
    assert report["events"] == 2 and report["rosters_fetched"] == 4


def test_receipt_hits_its_deadline_during_second_read(tmp_path, monkeypatch):
    class Late(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW + timedelta(seconds=1)

    def expire(team):
        if team == "421":
            monkeypatch.setattr(discover, "datetime", Late)
    report, calls = run(tmp_path, captured(age=wire.LIFE-1), intercept=expire)
    assert calls[-2:] == ["420", "421"]
    assert report["events"] == 1 and report["rosters_fetched"] == 2
    assert_primary_only(tmp_path)


def test_primary_transport_still_uses_the_durable_retry(tmp_path):
    def fail(team):
        if team == "430":
            raise TimeoutError
    report, calls = run(tmp_path, captured(), intercept=fail, scheduler=True)
    assert calls == ["scoreboard", "430"]
    assert report["status"] == "retry_scheduled" and report["retry_at"] == NOW.timestamp() + 300
    events, _ = discover.load(tmp_path / "cfb", NOW.isoformat())
    assert [e["id"] for e in events] == ["cfb:espn:43"]
