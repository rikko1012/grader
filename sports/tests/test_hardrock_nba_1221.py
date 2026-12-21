"""No external requests. Exercise the saved 12/09 league and market identifiers
with unmodified selection ladders from the repo's existing Hard Rock fixture.
"""
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import collect_hardrock as collector
from sports import config, worker
from sports.books import bridge, hardrock_relay as relay, store, worker as book_worker
from sports.tests.test_hardrock_1209 import F, NOW, game, hr


TYPES = (
    ("PTS", "Points", "points"), ("REB", "Rebounds", "rebounds"), ("3PM", "Threes Made", "threes"),
    ("AST", "Assists", "assists"), ("PPR", "Points + Rebounds", "pr"),
    ("PPA", "Points + Assists", "pa"), ("PPAP", "Points + Assists + Rebounds", "pra"),
    ("APR", "Assists + Rebounds", "ra"),
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("no network access")
    monkeypatch.setattr(collector, "request", forbidden)
    monkeypatch.setattr(hr.net, "get", forbidden)
    monkeypatch.delenv("SPORTS_HARDROCK_STATE", raising=False)
    monkeypatch.delenv("SPORTS_HARDROCK_RELAY", raising=False)


def sample(key="PTS", suffix="Points"):
    e = game()
    e.update(compId="7594438161586061565", sport="BASKETBALL", displayed=True)
    m = e["markets"][2]
    m.update(type="BASKETBALL:FT:PROP" + key + "MULTILINE", name=m["name"].partition(" - ")[0] + " - " + suffix)
    e["markets"] = [m]
    return e


def capture(e, league, observed=NOW):
    return relay.pack(dict(observed_at=observed.isoformat(), league=league, event=e, state="oh", ladder=F["ladder"]))


@pytest.mark.parametrize("key,label,stat", TYPES)
def test_nba_exact_full_market_and_verified_prices_survive_transport(key, label, stat):
    e = sample(key, label)
    ev = hr.event_of(e, "nba", NOW)
    assert ev and not hr.event_of(e, "nfl", NOW)
    lad = hr.ladder(F["ladder"])
    rows = hr.parse_props(e, ev, "nba", lad)
    assert rows and {x["market"] for x in rows} == {stat}
    assert all(x["period"] == "game" and x["league"] == "nba" and x["jurisdiction"] == "oh" for x in rows)
    trimmed = collector.compact(e, lad, NOW, "nba")
    assert hr.parse_props(trimmed, ev, "nba", lad) == rows
    accepted = relay.decode(capture(trimmed, "nba"), now=NOW)
    assert accepted["league"] == "nba" and accepted["observed_at"] == NOW.isoformat()
    # The worker normalizes the relay timestamp before handing it to sc-1.
    stamp = book_worker.iso(book_worker.dt(accepted["observed_at"]))
    batch = bridge.to_offers(rows, config.league("nba"), "espn:1", stamp)
    assert batch.records and all(r.platform == "hardrockbet" and r.variant == "ladder_rung" for r in batch.records)
    assert all(r.side("over").offered and r.side("under").offered for r in batch.records)


@pytest.mark.parametrize("change", [
    {"sport": "AMERICAN_FOOTBALL"}, {"compId": hr.COMP["nfl"]}, {"displayed": False}, {"inplay": True},
    {"outright": True}, {"eventTime": NOW.timestamp() * 1000},
])
def test_misidentified_or_started_nba_events_rejected(change):
    with pytest.raises(ValueError):
        relay.decode(capture(dict(sample(), **change), "nba"), now=NOW)


def test_no_inference_for_unmatched_sport_period_label_or_hidden_selection():
    for key, label in [("PTS", "First Quarter Points"), ("FGSMADE", "Field Goals Made"), ("PPR", "Points + Assists")]:
        e = sample(key, label)
        assert not hr.parse_props(e, hr.event_of(e, "nba", NOW), "nba", hr.ladder(F["ladder"]))
    e = sample()
    for side in e["markets"][0]["selection"]:
        if side["name"].startswith("Under"):
            side["displayed"] = False
    assert not hr.parse_props(e, hr.event_of(e, "nba", NOW), "nba", hr.ladder(F["ladder"]))
    with pytest.raises(ValueError):
        relay.decode(capture(e, "nfl"), now=NOW)
    with pytest.raises(ValueError):
        relay.decode(capture(e, "nhl"), now=NOW)
    with pytest.raises(ValueError):
        relay.decode(capture(e, "nba", NOW - timedelta(seconds=121)), now=NOW)


def test_nba_never_uses_a_local_service_request(monkeypatch):
    provider = hr.HardRock()
    assert provider.leagues == ("nfl",)
    assert not list(provider.read_batches(None, {"key": "nba"}, now=NOW))
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    assert provider.leagues == ("nfl", "nba")
    monkeypatch.setattr(relay, "read_batches", lambda db, league, now: [league])
    assert list(provider.read_batches(None, {"key": "nba"}, now=NOW)) == ["nba"]
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="GitHub"):
        collector.main()


def test_same_numeric_event_id_keeps_two_independent_league_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(relay, "root", lambda: tmp_path / "relay")
    monkeypatch.setattr(relay, "now_utc", lambda: NOW)
    db = store.connect(path=tmp_path / "books.db", dsn="")
    try:
        a = relay.decode(capture(game(), "nfl"), now=NOW)
        b = relay.decode(capture(sample(), "nba", NOW - timedelta(seconds=10)), now=NOW)
        assert a["event_id"] == b["event_id"]
        for entry in (a, b, b):
            relay.flush(entry)
        for league, saved in (("nfl", a), ("nba", b)):
            batch, = relay.read_batches(db, league, NOW)
            assert batch.observed_at == saved["observed_at"]
            assert {o["league"] for o in batch.offers} == {league}
        later = NOW + timedelta(seconds=595)
        assert not list(relay.read_batches(db, "nba", later))
        assert len(list(relay.read_batches(db, "nfl", later))) == 1
    finally:
        db.close()


def test_shared_finite_collector_budget_nfl_first_no_jurisdiction_change(monkeypatch):
    calls, gaps = [], []
    def read(url):
        if url == hr.BASE + hr.LADDER_PATH:
            return F["ladder"]
        assert url.startswith(hr.BASE + hr.EVENTS_PATH + "?")
        q = parse_qs(urlsplit(url).query)
        assert q["segment"] == ["oh"] and q["region"] == ["us"]
        assert q["limit"] == ["1"] and q["inplay"] == ["false"] and q["outright"] == ["false"]
        league = {v: k for k, v in hr.COMP.items()}[q["compIds"][0]]
        calls.append((league, int(q["offset"][0])))
        return {"data": {"betSync": {"events": {"count": 2, "data": [game() if league == "nfl" else sample()]}}}}
    monkeypatch.setattr(collector, "request", read)
    monkeypatch.setattr(collector, "time", SimpleNamespace(sleep=gaps.append))
    monkeypatch.setattr(hr, "MAX_PAGES", 3)
    result = list(collector._pages({"nfl", "nba"}))
    assert len(result) == 3 and calls == [("nfl", 0), ("nfl", 1), ("nba", 0)]
    assert gaps == [1, 1]
    calls.clear()
    def reject(url):
        calls.append(url)
        raise RuntimeError("refused")
    monkeypatch.setattr(collector, "request", reject)
    with pytest.raises(RuntimeError, match="refused"):
        list(collector._pages())
    assert len(calls) == 1


def test_sports_worker_reuses_existing_job_and_budget(monkeypatch):
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.setattr(worker, "_BookResolvers", lambda *a: SimpleNamespace(builds=0))
    reports, calls = [], []
    monkeypatch.setattr(worker, "_print", reports.append)
    def run(con, lg, **kwargs):
        calls.append((lg, kwargs["tiers"], kwargs.get("budget")))
        if lg == "nba" and kwargs["tiers"] == (-1,):
            raise ValueError("local read failed")
        return {"due": True}
    monkeypatch.setattr(worker, "books_league", run)
    worker.cmd_books(SimpleNamespace(leagues=["nba", "nfl"]), None)
    assert [(league, tier) for league, tier, _ in calls[:2]] == [("nfl", (-1,)), ("nba", (-1,))]
    assert all(budget is calls[0][2] for _, _, budget in calls) and calls[0][2] is not None
    assert reports[0]["hardrock_relay_nba"]["state"] == "failed"
    assert {league for league, tier, _ in calls[2:]} == {"nba", "nfl"}


def test_capabilities_are_only_advertised_to_authorized_collectors(monkeypatch):
    from sports.api_hardrock import collect
    from sports.web import Request
    def status(role):
        return collect(Request(path="/api/sports/admin/hardrock/collect", role=role, method="GET"))
    assert status("admin")[0] == 404
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    assert status("member")[0] == 403
    code, answer = status("admin")
    assert code == 200 and answer["supported_leagues"] == ["nfl", "nba"]
    assert collector._supported(answer) == {"nfl", "nba"}


@pytest.mark.parametrize("initial,after,expected", [
    (False, False, ["nfl"]), (True, False, ["nfl"]),
    (False, True, ["nfl"]), (True, True, ["nfl", "nba"]),
])
def test_live_receiver_then_writer_acknowledgments_bound_the_contacted_leagues(monkeypatch, initial, after, expected):
    # No token, files, HTTP or production data. A pre-upgrade receiver has
    # the same writer counters but omits the supported_leagues field.
    target, contact, uploads, statuses = "fake-local-receiver", [], [], []
    monkeypatch.setattr(collector, "datetime", SimpleNamespace(now=lambda tz: NOW))
    monkeypatch.setattr(collector, "time", SimpleNamespace(sleep=lambda _: None))
    def read(url, headers=None, data=None):
        if url == target:
            assert headers == {}
            if data is not None:
                receipt = relay.decode(data, now=NOW)
                uploads.append(receipt["league"])
                return {"queued": True, "id": str(len(uploads))}
            upgraded = after if statuses else initial
            statuses.append(upgraded)
            state = dict(queue=0, errors=0, written=len(uploads), queued=len(uploads), last_id=str(len(uploads)))
            if upgraded:
                state["supported_leagues"] = ["nba", "nfl", "unknown"]
            return state
        assert statuses and headers is None and data is None
        if url == hr.BASE + hr.LADDER_PATH:
            return F["ladder"]
        assert url.startswith(hr.BASE + hr.EVENTS_PATH + "?")
        q = parse_qs(urlsplit(url).query)
        league = {v: k for k, v in hr.COMP.items()}[q["compIds"][0]]
        contact.append(league)
        return {"data": {"betSync": {"events": {"count": 1, "data": [game() if league == "nfl" else sample()]}}}}
    monkeypatch.setattr(collector, "request", read)
    collector._collect(target, {})
    assert uploads == contact == expected
    assert len(statuses) == len(uploads) + 1


@pytest.mark.parametrize("response", [
    None, {}, {"error": "not_enabled"}, {"supported_leagues": ["nfl", "nba"]},
    dict(queue=0, queued=1, errors=0, written=1, supported_leagues="nfl,nba"),
    dict(queue=32, queued=32, errors=0, written=0, queue_full=True),
])
def test_receiver_outage_does_not_contact_the_book(monkeypatch, response):
    calls = []
    def read(url, headers=None):
        calls.append(url)
        assert url == "receiver"
        if response is None:
            raise OSError("receiver offline")
        return response
    monkeypatch.setattr(collector, "request", read)
    with pytest.raises((RuntimeError, OSError)):
        collector._collect("receiver", {})
    assert calls == ["receiver"]


def test_redirects_never_forward_a_request():
    assert collector._StopRedirect().redirect_request(None, None, 302, "", {}, "unused") is None
