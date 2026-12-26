"""Only native, scheduled Underdog LoL fantasy offers can publish evidence."""
from datetime import datetime, timedelta, timezone
import json
from copy import deepcopy

import pytest

from lol.center import forecast, markets, settle
from lol.tests.conftest import fixture
from lol.tests.test_center import con  # noqa: F401


def archived():
    return fixture("underdog_lol_2026-10-17.json")


def fantasy(body):
    return [o for o in markets.parse_underdog(body) if o["stat"] == "fantasy_points"]


def test_lol_duplicate_suspended_side_cannot_replace_active_price():
    body = archived()
    row = next(r for r in body["over_under_lines"]
               if r["over_under"]["appearance_stat"]["stat"] == "period_1_2_3_fantasy_points")
    [original] = fantasy(body)
    side = row["options"][0]
    row["options"].append(dict(side, status="suspended", payout_multiplier="9"))
    assert fantasy(body) == [original]
    row["options"].reverse()
    assert fantasy(body) == [original]
    row["options"][0]["status"] = "active"
    assert not fantasy(body)


def test_lol_ladder_is_bound_to_last_committed_poll_and_never_part_of_the_forecast(con, monkeypatch):
    body = archived()
    anchor = next(r for r in body["over_under_lines"]
                  if r["over_under"]["appearance_stat"]["stat"] == "period_1_2_3_fantasy_points")
    extra = deepcopy(anchor)
    extra.update(id="alternate-id", line_type="alternate", stat_value="33.5")
    extra["options"][0]["payout_multiplier"] = "1.03"
    body["over_under_lines"] = [anchor, extra]
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=3)).isoformat()
    for game in body["games"]:
        game["scheduled_at"] = start
    monkeypatch.setattr(markets, "_UD_PRICES", {})
    get = lambda _: (200, json.dumps(body).encode())
    assert markets.poll(con, "underdog", fetcher=get)["ok"]
    member = fantasy(body)[0]
    con.execute("INSERT INTO c_series(sid, status, best_of, team1, team2, scheduled_utc) "
                "VALUES('lol:series:1', 'scheduled', 5, 'lol:team:2', 'lol:team:3', ?)", (start,))
    con.execute("INSERT INTO market_links(platform,market_key,status,sid,tid,opp_tid,pid,linked_at) "
                "VALUES('underdog', ?, 'matched', 'lol:series:1', 'lol:team:2', 'lol:team:3', 'lol:player:4', ?)",
                (member["market_key"], now.isoformat()))

    def read():
        return next(r for r in forecast.board(con)["rows"] if r["market_key"] == member["market_key"])

    row = read()
    assert row["forecast"] is None and not row["grade"]
    [price] = row["price_ladder"]
    assert price["line"] == 33.5 and price["over_multiplier"] == 1.03
    assert not price["under"] and "offer_id" not in price
    con.execute("UPDATE market_links SET status='unmatched'")
    assert "price_ladder" not in read()
    con.execute("UPDATE market_links SET status='matched'")
    con.execute("UPDATE market_state SET last_seen='2001-01-01T00:00:00Z'")
    assert "price_ladder" not in read()
    body["over_under_lines"].pop()
    assert markets.poll(con, "underdog", fetcher=get)["ok"]
    assert "price_ladder" not in read()


@pytest.mark.parametrize("numbers,label,display,best_of", [
    ("1", "Fantasy Points on Map 1", "Map 1", 1),
    ("1_2", "Fantasy Points on Maps 1+2", "Maps 1-2", 3),
    ("1_2_3", "Fantasy Points on Maps 1+2+3", "Maps 1-3", 5),
])
def test_higher_only_fantasy_offer_uses_its_own_maps_without_a_count_forecast(con, numbers, label, display, best_of):
    body = archived()
    # The raw fixture is Maps 1-3. Exercise the same provider code grammar
    # with the other two display labels and scopes from the quote archive.
    for item in body["over_under_lines"]:
        stat = item["over_under"]["appearance_stat"]
        if stat.get("stat") == "period_1_2_3_fantasy_points":
            stat.update(stat=f"period_{numbers}_fantasy_points", display_stat=label)
    assert len(markets.parse_underdog(body)) == 3
    offer, = fantasy(body)
    assert offer["scope"] == "maps_" + numbers and offer["extra"]["ud_fantasy"]
    assert set(offer["sides"]) == {"higher"}
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=3)).isoformat()
    offer.update(start_time=start)
    assert markets.record(con, "underdog", [offer], now.isoformat(), 1, 1) == 1
    con.execute("INSERT INTO c_series(sid, status, best_of, team1, team2, scheduled_utc) "
                "VALUES('lol:series:1', 'scheduled', ?, 'lol:team:2', 'lol:team:3', ?)", (best_of, start))
    con.execute("INSERT INTO market_links(platform,market_key,status,sid,tid,opp_tid,pid,linked_at) "
                "VALUES('underdog', ?, 'matched', 'lol:series:1', 'lol:team:2', 'lol:team:3', 'lol:player:4', ?)",
                (offer["market_key"], now.isoformat()))
    def read():
        return forecast.board(con, now)["rows"][0]
    row = read()
    assert row["scope"] == display and row["stat"] == "fantasy_points"
    assert row["ud_fantasy"] == dict(tid="lol:team:2", posted=start)
    assert row["forecast"] is None and row["grade"] is None
    for change, restore in (("market_events SET sport='dota'", "market_events SET sport='lol'"),
                            ("market_links SET status='unmatched'", "market_links SET status='matched'"),
                            ("market_links SET tid='lol:team:7'", "market_links SET tid='lol:team:2'"),
                            ("c_series SET status='in_progress'", "c_series SET status='scheduled'")):
        con.execute("UPDATE " + change)
        assert "ud_fantasy" not in read()
        con.execute("UPDATE " + restore)
    offer["extra"]["ud_fantasy"] = False
    assert markets.record(con, "underdog", [offer], now.isoformat(), 2, 2) == 1
    assert "ud_fantasy" not in read()


@pytest.mark.parametrize("change", [
    dict(display_stat="Fantasy Points on Maps 1+2"),
    dict(stat="period_1_fantasy_points"),
    dict(stat="period_1_3_fantasy_points", display_stat="Fantasy Points on Maps 1+3"),
    dict(match_id="other"),
    dict(match_type="SoloGame"),
])
def test_unknown_or_disagreeing_offer_terms_never_enable_a_score(change):
    body = archived()
    for line in body["over_under_lines"]:
        stat = line["over_under"]["appearance_stat"]
        if stat["stat"] == "period_1_2_3_fantasy_points":
            stat.update(change)
    assert all(not o["extra"]["ud_fantasy"] for o in fantasy(body))


@pytest.mark.parametrize("table", ["players", "games"])
def test_dota_identifiers_are_never_lol(table):
    body = archived()
    for row in body[table]:
        row["sport_id"] = "DOTA"
    assert not fantasy(body)


@pytest.mark.parametrize("mutation", ["grading", "discount", "live", "expiry", "unknown-sport"])
def test_unverified_terms_are_archived_without_enabling_a_score(mutation):
    body = archived()
    for line in body["over_under_lines"]:
        if mutation == "grading":
            line["over_under"]["appearance_stat"]["graded_by"] = None
        elif mutation == "discount":
            line["non_discounted_stat_value"] = 60
        elif mutation == "live":
            line["live_event"] = True
        elif mutation == "expiry":
            line["expires_at"] = "2000-01-01T00:00:00Z"
        else:
            for player in body["players"]:
                player.pop("sport_id", None)
    offer, = fantasy(body)
    assert not offer["extra"]["ud_fantasy"]


def test_scoring_uses_integer_hundredths_and_rejects_unconfirmed_provider(con):
    g = dict(kills=5, deaths=2, assists=9, cs=201)
    assert settle._value("fantasy_points", [g, g, g]) == 105.06
    for bad in (None, -1, 1.2, True):
        assert settle._value("fantasy_points", [g, dict(g, cs=bad)]) is None
    assert settle.settle(con, "prizepicks", "fantasy_points", "maps_1_2_3", "p", "s", 54.5)["status"] == "unsupported"
