"""A reused pool can outlive the private receipt behind one selected offer."""
from datetime import datetime, timedelta, timezone

import pytest

import workspace_api as api
import workspace_newsports as ns


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        at = datetime(2026, 12, 27, 4, 58, 28, 965748, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api.time, "time", lambda: Clock.at.timestamp())
    monkeypatch.setattr(ns, "_SNAP", {})
    return Clock


def selection(clock, sport="nhl"):
    at = clock.at
    leg = dict(sport=sport, book="underdog", row_id="p1", start=(at + timedelta(hours=1)).isoformat())
    offer = dict(start=leg["start"], observed_at=at.isoformat())
    join = dict(expires_at=(at + timedelta(seconds=50)).isoformat(), forecast_confirmed_at=at.isoformat(),
                source_checked_at=at.isoformat())
    row = dict(offer=offer, join=join, forecast={})
    snap = dict(at=at.timestamp(), built_at=at.timestamp(), body=b"board", feeds={},
                index={("underdog", "p1"): {"row": row}, ("underdog", "p2"): {"row": {}}})
    ns._SNAP[sport] = snap
    return leg, snap, row


def batch(leg, snap, **kw):
    s = leg["sport"]
    return api._gen_batch({"slips": [{"legs": [{"row_id": leg["row_id"]}]}]}, (s,), {s: snap},
                          selected_slips=[{"legs": [leg]}], **kw)


@pytest.mark.parametrize("sport", api.NEW_SPORTS)
def test_expired_selected_offer_stops_first_and_cached_delivery(clock, sport):
    leg, snap, row = selection(clock, sport)
    until = clock.at + timedelta(seconds=50)
    body = batch(leg, snap)
    assert body and body.receipt[1] == until.timestamp()
    clock.at = until - timedelta(milliseconds=1)
    assert batch(leg, snap) and api._gen_current(body, (sport,))
    clock.at = until
    assert batch(leg, snap) is None and not api._gen_current(body, (sport,))


@pytest.mark.parametrize("cause", ["snapshot", "source", "forecast", "observation", "bare", "source_lock"])
def test_first_private_deadline_wins(clock, cause):
    leg, snap, row = selection(clock)
    until = clock.at + timedelta(seconds=5)
    if cause == "snapshot":
        snap["built_at"] = until.timestamp() - ns.SNAPSHOT_MAX_AGE_S
    elif cause == "source":
        row["join"]["source_checked_at"] = (until - timedelta(seconds=ns.SOURCE_MAX_AGE_S)).isoformat()
    elif cause == "forecast":
        row["join"]["forecast_confirmed_at"] = (until - timedelta(seconds=ns.FORECAST_MAX_AGE_S)).isoformat()
    elif cause == "observation":
        row["offer"]["observed_at"] = (until - timedelta(seconds=ns.QUOTE_MAX_AGE_S)).isoformat()
    elif cause == "bare":
        row.pop("forecast")
        row.pop("join")
        row["quote"] = {"expires_at": until.isoformat()}
    else:
        row["source_lock"] = until.isoformat()
    assert batch(leg, snap).receipt[1] == until.timestamp()
    assert batch(leg, snap, valid_until=until.timestamp()-2).receipt[1] == until.timestamp()-2
    assert batch(dict(leg, quote_until=until.timestamp()-1), snap).receipt[1] == until.timestamp()-1
    clock.at = until
    assert batch(leg, snap) is None


def test_same_display_and_pool_can_renew_without_reviving_an_old_batch(clock):
    leg, snap, row = selection(clock)
    hit = (snap["body"], None, [leg], {}, {}, api.grade_every.mark("nhl"),
           api._gen_feeds(snap), api.sq.source_holds_on())
    assert api._pool_matches(hit, snap, "nhl")
    old = batch(leg, snap)
    clock.at += timedelta(seconds=50)
    assert not api._gen_current(old, ("nhl",)) and batch(leg, snap) is None
    until = clock.at + timedelta(seconds=8)
    fresh = dict(row, join=dict(row["join"], expires_at=until.isoformat()))
    renewed = dict(snap, at=clock.at.timestamp(), index={("underdog", "p1"): {"row": fresh}})
    ns._SNAP["nhl"] = renewed
    assert api._pool_matches(hit, renewed, "nhl")
    assert api._pool_result("nhl", renewed, hit)[0] is hit[2]
    new = batch(leg, renewed)
    assert new and new.receipt[1] == until.timestamp() and api._gen_current(new, ("nhl",))
    assert not api._gen_current(old, ("nhl",)) and "quote_until" not in leg
    fresh["join"]["expires_at"] = None
    assert batch(leg, renewed) is None
