"""Time alone may end an eligible quote while every publication remains unchanged."""
from datetime import datetime, timedelta, timezone
import json
import pytest
import workspace_api as api


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        at = datetime.now(timezone.utc).replace(microsecond=0)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "_gen_publication", lambda *args: b"published")
    import self_audit, workspace_listings
    monkeypatch.setattr(self_audit, "drop_legs", lambda sport, rows: rows)
    monkeypatch.setattr(workspace_listings, "drop_legs", lambda sport, rows: rows)
    return Clock


def item(clock, **fields):
    return dict(sport="nba", book="underdog", row_id="o1",
                start=(clock.at + timedelta(hours=1)).isoformat(), **fields)


def batch(rows, **opts):
    return api._gen_batch({"slips":[{"legs":[{"row_id": x["row_id"]} for x in rows]}]},
                          ("nba",), {}, selected_slips=[{"legs":rows}], **opts)


def test_expiry_checked_on_first_delivery_cache_and_reuse(clock):
    at = clock.at + timedelta(seconds=19, milliseconds=250)
    a, b = item(clock, quote_until=at.timestamp()), item(clock)
    b["row_id"] = "other"
    rows = [b, a]
    hit = (object(), object(), rows, {"grade":2}, {}, (), True)
    assert api._pool_result("nba", {}, hit)[0] is rows
    body = batch(rows)
    assert json.loads(body)["slips"][0]["legs"] == [{"row_id":"other"},{"row_id":"o1"}]
    clock.at = at - timedelta(milliseconds=1)
    assert api._gen_current(body, ("nba",))
    assert batch(rows)
    clock.at = at
    assert not api._gen_current(body, ("nba",))
    assert batch(rows) is None
    assert api._pool_result("nba", {}, hit)[0] == [b]
    assert rows == [b, a]  # never destructively filter the shared selection
    assert batch([b])
    a["quote_until"] += 90
    assert batch(rows)
    assert not api._gen_current(body, ("nba",))  # new proof cannot extend an old selection


@pytest.mark.parametrize("bad", [True, None, 0, -1, "123", float("nan"), float("inf"), 1e39])
def test_invalid_explicit_deadline_stays_out(clock, bad):
    rows = [item(clock, quote_until=bad)]
    assert api._held_legs("nba", rows) == []
    assert batch(rows) is None


def test_shortest_deadline_wins_without_double_subtracting_start_buffer(clock):
    now = clock.at.timestamp()
    rows = [item(clock, quote_until=now + 23), item(clock, quote_until=now + 15)]
    assert batch(rows).receipt[1] == now + 15
    assert batch(rows, valid_until=now+9).receipt[1] == now+9
    rows[0]["start"] = (clock.at + timedelta(seconds=api.sq.LEAD_S+3)).isoformat()
    assert batch(rows).receipt[1] == now+3


def test_ready_ev_slips_use_the_shorter_internal_offer_deadline(clock, monkeypatch):
    import workspace_price_slips as price
    from tests.test_auto_offer_integrity_1226 import offer
    now = clock.at.timestamp()
    monkeypatch.setattr(price.time, "time", lambda: now)
    leg, prices = offer(now)
    assert price.positive_pool([leg], prices)
    leg["quote_until"] = now + 20
    assert not price.positive_pool([leg], prices, horizon=20)
    current = price.positive_pool([leg], prices, horizon=19)
    assert len(current) == 1 and price.ev_expiry(current, prices) == now + 20
    leg["quote_until"] = float("nan")
    assert not price.positive_pool([leg], prices, horizon=0)
    assert price.ev_expiry([leg], prices) is None
