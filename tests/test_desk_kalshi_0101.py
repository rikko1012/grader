"""Synthetic Kalshi receipts. No network, secrets, worker or disk state."""
import copy
from datetime import datetime, timezone
from email.utils import formatdate
import json

import pytest
import requests

import workspace_desk_kalshi as source


NOW = int(datetime(2031, 1, 1, 1, 30, tzinfo=timezone.utc).timestamp())
UID = "00000000-0000-0000-0000-000000000001"
AWAY = "00000000-0000-0000-0000-000000000011"
HOME = "00000000-0000-0000-0000-000000000022"


@pytest.fixture(autouse=True)
def isolated_exchange(monkeypatch):
    monkeypatch.setattr(source, "_BUDGET", source.Exchange(60))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Response:
    def __init__(self, obj, stamp=NOW-1):
        self.data = json.dumps(obj).encode()
        self.headers = {"Date": formatdate(stamp, usegmt=True)}
        self.status_code = 200
        self.closed = False

    def iter_content(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i+n]

    def close(self):
        self.closed = True


class Tape:
    def __init__(self, sport="nba"):
        self.sport = sport
        league, kind, series = {
            "nba": ("NBA", "basketball_game", "KXNBAGAME"),
            "nfl": ("NFL", "football_game", "KXNFLGAME"),
            "cfb": ("NCAAFB", "football_game", "KXNCAAFGAME"),
            "cbb": ("NCAAMB", "basketball_game", "KXNCAAMBGAME"),
        }[sport]
        self.series = series
        self.ev = ev = series + "-30DEC31AABBB"
        self.m = {
            "category": "Sports", "id": UID, "title": "Team A at Team B", "type": kind,
            "start_date": iso(NOW-3600), "primary_event_tickers": [ev, "OTHER"],
            "details": {"league": league, "status": "scheduled", "away_team_id": AWAY,
                        "home_team_id": HOME, "main_game_event_ticker": ev},
        }
        state = {"status": "inprogress", "last_updated_ts": NOW-8, "winner": "", "widget_status": "live",
                 "home_points": 0, "away_points": 10}
        if sport in ("nfl", "cfb"):
            state.update(quarter=1, clock="7:05", result_pending=False)
        else:
            state.update(period=1, period_type="quarter" if sport == "nba" else "half",
                         period_remaining_time="7:05", live_data_delayed=False)
        self.live = {"milestone_id": UID, "type": kind, "details": state}
        self.event = {"event_ticker": ev, "series_ticker": series, "category": "Sports",
                      "mutually_exclusive": True, "markets": []}
        for code, team, bid, ask, quantity in [
                ("BBB", HOME, "0.5300", "0.5600", "13.00"), ("AA", AWAY, "0.4200", "0.4500", "8.50")]:
            self.event["markets"].append({
                "event_ticker": ev, "ticker": ev+"-"+code, "status": "active", "result": "",
                "notional_value_dollars": "1.0000", "market_type": "binary",
                "custom_strike": {kind.split("_")[0]+"_team": team},
                "yes_sub_title": code, "yes_bid_dollars": bid, "yes_ask_dollars": ask,
                "yes_ask_size_fp": quantity, "yes_bid_size_fp": "10.00", "no_ask_dollars": "0.9910",
                "open_time": iso(NOW-7200), "close_time": iso(NOW+600), "updated_time": iso(NOW-9999),
            })
        self.data = {"milestones": [self.m], "live_datas": [self.live], "events": [self.event]}
        self.times = [NOW]
        self.calls, self.responses = [], []
        self.modify = lambda index, resp: None

    def get(self, url, **opts):
        index = len(self.calls)
        assert url == "https://external-api-read.kalshi.com/trade-api/v2/" + (
            "milestones", "live_data/batch", "events")[index]
        assert opts["stream"] and not opts["allow_redirects"] and opts["timeout"] <= 3
        assert set(opts) == {"params", "timeout", "stream", "headers", "allow_redirects"}
        assert set(opts["headers"]) == {"Accept", "Accept-Encoding"}
        self.calls.append(opts["params"])
        key = ("milestones", "live_datas", "events")[index]
        r = Response({key: self.data[key]})
        self.modify(index, r)
        self.responses.append(r)
        return r

    def fetch(self):
        try:
            return source.fetch(self.sport, get=self.get, now=lambda: self.times[-1])
        finally:
            assert all(r.closed for r in self.responses)


@pytest.mark.parametrize("sport", ["nba", "nfl", "cfb", "cbb"])
def test_live_pairs_use_actual_yes_prices_and_away_home_order(sport):
    tape = Tape(sport)
    game, = tape.fetch()
    assert tape.calls[0]["competition"] == tape.m["details"]["league"]
    assert tape.calls[0]["type"] == tape.m["type"]
    assert tape.calls[1]["milestone_ids"] == [UID]
    assert tape.calls[2] == {"tickers": tape.ev, "with_nested_markets": "true", "limit": 1}
    assert game["title"] == "Team A at Team B" and game["source"] == "kalshi"
    assert game["score"] == "10 : 0" and game["clock"] == "7:05"
    assert game["period"] == ("H1" if sport == "cbb" else "Q1")
    assert game["stamp"] == (NOW-8)*1000 and game["start"] == (NOW-3600)*1000
    assert game["until"] == (NOW+37)*1000
    quote, = game["markets"]
    assert quote["id"] == game["id"] == tape.ev
    assert quote["kind"] == "winner" and quote["seen"] == (NOW-1)*1000
    assert quote["until"] == (NOW+11)*1000
    assert quote["sides"] == [
        {"label": "AA", "ask": .45, "bid": .42, "size": 8.5},
        {"label": "BBB", "ask": .56, "bid": .53, "size": 13},
    ]


@pytest.mark.parametrize("sport", ["nba", "nfl", "cfb", "cbb"])
def test_open_exchange_without_provider_game_does_not_suffice(sport):
    tape = Tape(sport)
    tape.m["details"]["status"] = "inprogress"
    tape.data["live_datas"].clear()
    assert tape.fetch() == [] and len(tape.calls) == 2


@pytest.mark.parametrize("change", [
    {"type": "other"}, {"category": "Esports"}, {"primary_event_tickers": []},
    {"title": "Team A <link>"}, {"id": "untrusted/path"}, {"start_date": iso(NOW+1)},
    {"start_date": iso(NOW-4*3600)}, {"start_date": iso(NOW-1).rstrip("Z")},
    {"details": {"league": "NCAAMB"}}, {"details": {"home_team_id": AWAY}},
    {"details": {"main_game_event_ticker": "KXNBAGAME-30DEC31OTHER"}},
    {"details": {"main_game_event_ticker": "KXNCAAMBGAME-30DEC31AABBB"}},
])
def test_event_and_league_must_be_proven(change):
    t = Tape()
    for key, value in change.items():
        if key == "details":
            t.m[key].update(value)
        else:
            t.m[key] = value
    assert t.fetch() == [] and len(t.calls) == 1


@pytest.mark.parametrize("change", [
    {"status": "scheduled"}, {"status": "closed"}, {"status": "suspended"},
    {"widget_status": "finished"}, {"winner": HOME}, {"live_data_delayed": True},
    {"live_data_delayed": "false"}, {"result_pending": True}, {"last_updated_ts": None},
    {"last_updated_ts": NOW-45}, {"last_updated_ts": NOW-121}, {"last_updated_ts": NOW+10},
    {"period": 0}, {"period_type": "half"}, {"period_remaining_time": "13:32"},
    {"period_remaining_time": "4:61"}, {"home_points": False}, {"home_points": -1},
    {"away_points": "0"}, {"status": "halftime"},
])
def test_score_needs_fresh_provider_timestamp_status_and_clock(change):
    t = Tape()
    t.live["details"].update(change)
    assert t.fetch() == [] and len(t.calls) == 2


def test_explicit_halftime_and_provider_deadline():
    t = Tape("cfb")
    t.live["details"].update(status="halftime", quarter=2, clock="0:00", last_updated_ts=NOW-43)
    game, = t.fetch()
    assert game["period"] == "Halftime" and game["clock"] == ""
    assert game["markets"][0]["until"] == game["until"] == (NOW+2)*1000


@pytest.mark.parametrize("which", ["milestones", "live_datas", "events"])
def test_duplicates_invalidated(which):
    t = Tape()
    duplicate = copy.deepcopy(t.data[which][0])
    t.data[which].append(duplicate)
    result = t.fetch()
    if which == "events":
        assert result[0]["markets"] == []
    else:
        assert result == []


@pytest.mark.parametrize("change", [
    {"ticker": "NO-MATCH"}, {"event_ticker": "SWAPPED"}, {"custom_strike": {"basketball_team": AWAY}},
    {"custom_strike": {"football_team": HOME}}, {"market_type": "slider"}, {"notional_value_dollars": "0.5"},
    {"yes_ask_size_fp": "0.00"}, {"yes_bid_size_fp": None}, {"yes_bid_dollars": "NaN"},
    {"yes_ask_dollars": None}, {"yes_bid_dollars": "0.5600"}, {"yes_ask_dollars": "1.0000"},
    {"yes_bid_dollars": "0.60", "yes_ask_dollars": "0.65"},
    {"yes_bid_dollars": "0.51", "yes_ask_dollars": "0.52"},
    {"yes_sub_title": "AA"}, {"status": "suspended"}, {"result": "yes"},
    {"close_time": iso(NOW)}, {"open_time": iso(NOW+1)},
])
def test_no_mixed_book_no_derived_complement_no_one_sided_market(change):
    t = Tape()
    t.event["markets"][0].update(change)
    game, = t.fetch()
    assert game["markets"] == [] and not game.get("delayed")


def test_no_three_way_or_empty_book_while_score_is_valid():
    for markets in ([], [{}, {}, {}]):
        t = Tape()
        t.event["markets"] = markets
        game, = t.fetch()
        assert game["markets"] == []


def test_recheck_actual_time_after_price_fetch():
    t = Tape()
    t.live["details"]["last_updated_ts"] = NOW-44
    t.modify = lambda i,r: t.times.append(NOW+1) if i == 2 else None
    assert t.fetch() == []


def test_earliest_quote_expiry_follows_age_and_contract_close():
    t = Tape()
    t.event["markets"][0]["close_time"] = iso(NOW+4)
    t.modify = lambda i,r: r.headers.update(Age="3") if i == 2 else None
    game, = t.fetch()
    q, = game["markets"]
    assert q["seen"] == (NOW-3)*1000 and q["until"] == (NOW+4)*1000


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_shared_cooldown_propagates_headers_and_never_retries(index, status):
    t = Tape()
    def blocked(i, r):
        if i == index:
            r.status_code = status
            r.headers["Retry-After"] = "97"
    t.modify = blocked
    with pytest.raises(requests.HTTPError) as info:
        t.fetch()
    assert info.value.response.status_code == status
    assert info.value.response.headers["Retry-After"] == "97"
    assert len(t.calls) == index+1


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("failure", ["size", "age", "json", "invalid", "redirect", "timeout", "duplicate"])
def test_no_false_empty_success_and_no_stale_book_on_failed_stage(index, failure):
    t = Tape()
    def fail(i, r):
        if i != index:
            return
        if failure == "size":
            r.data = b" " * 1048577
        if failure == "age":
            r.headers["Age"] = "120"
        if failure == "json":
            r.data = b"truncated"
        if failure == "invalid":
            r.data = b'{"unexpected":[]}'
        if failure == "duplicate":
            key = ("milestones", "live_datas", "events")[index]
            r.data = ('{"'+key+'":[],"'+key+'":[]}').encode()
        if failure == "redirect":
            r.status_code = 302
        if failure == "timeout":
            raise requests.Timeout()
    t.modify = fail
    if index == 2:
        game, = t.fetch()
        assert game["markets"] == [] and game["delayed"]
    else:
        with pytest.raises(requests.RequestException):
            t.fetch()
    assert len(t.calls) == index+1


def test_supported_lookup_is_local_and_bounded():
    assert set(source.SUPPORTED) == {"nba", "nfl", "cfb", "cbb"}
    t = Tape()
    with pytest.raises(ValueError):
        source.fetch("nhl", get=t.get)
    assert not t.calls
    t.data["milestones"] = []
    assert t.fetch() == [] and len(t.calls) == 1


def test_huge_college_slate_uses_one_batch_each_and_marks_unread_books():
    t = Tape("cbb")
    for i in range(2, 70):
        m = copy.deepcopy(t.m)
        m["id"] = UID[:-4] + f"{i:04d}"
        m["primary_event_tickers"] = [t.ev+str(i)]
        m["details"]["main_game_event_ticker"] = t.ev+str(i)
        t.data["milestones"].append(m)
        t.data["live_datas"].append(dict(t.live, milestone_id=m["id"]))
    games = t.fetch()
    assert len(t.calls[1]["milestone_ids"]) == len(games) == 48
    assert len(t.calls[2]["tickers"].split(",")) == 16
    assert sum(bool(g.get("delayed")) for g in games) == 32


def test_small_clock_lead_never_gives_extra_lifetime():
    t = Tape()
    t.live["details"]["last_updated_ts"] = NOW+2
    t.modify = lambda i,r: r.headers.update(Date=formatdate(NOW+3, usegmt=True))
    game, = t.fetch()
    assert game["stamp"] == NOW*1000 and game["until"] == (NOW+45)*1000
    assert game["markets"][0]["until"] == (NOW+12)*1000
