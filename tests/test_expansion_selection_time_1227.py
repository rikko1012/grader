"""A native soccer or tennis pick can age out between selection and delivery."""
from datetime import datetime, timedelta, timezone

import pytest

import slip_quality as sq
import workspace_api as api
import workspace_expansion as expansion
from tests.test_audit1128_autobuild import rec
from tests.test_autobuild_stages import _opts


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        at = datetime(2026, 12, 27, 4, 58, 28, 965748, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(sq, "datetime", Clock)
    monkeypatch.setattr(api.time, "time", lambda: Clock.at.timestamp())
    monkeypatch.setattr(expansion, "_SNAP", {})
    return Clock


def offer(sport, observed, i=0, book="prizepicks"):
    row = rec(sport, event=f"e{i}", rid=f"r{i}", player=f"p{i}", team=f"t{i}", book=book,
              stat="shots" if sport == "soccer" else "aces", now=observed)
    row["offer"]["seen_at"] = observed.isoformat()
    return row


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_only_the_expired_price_leaves_the_pool(clock, sport, book):
    end = clock.at
    old = offer(sport, end - timedelta(seconds=300), book=book)
    fresh = offer(sport, end - timedelta(seconds=299), 1, book)
    legs = [sq.make_leg(row, None) for row in (old, fresh)]
    source = dict(sport=sport, observed_at=old["offer"]["seen_at"], start=old["event"]["start_utc"])
    clock.at = end - timedelta(microseconds=1)
    assert expansion._eligible(source, sport, clock.at.timestamp())
    assert sq.exclusion(old, clock.at, research_ok=True) is None
    assert api._held_legs(sport, legs) is legs
    clock.at = end
    assert not expansion._eligible(source, sport, clock.at.timestamp())
    assert sq.exclusion(old, clock.at, research_ok=True) == "feed"
    assert api._held_legs(sport, legs) == [legs[1]]
    assert len(legs) == 2
    assert sq.quote_end(legs[1]) == end.timestamp() + 1


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_search_crossing_300s_never_records_a_slip(clock, sport, monkeypatch):
    end = clock.at
    clock.at = end - timedelta(milliseconds=10)
    rows = [offer(sport, end - timedelta(seconds=300), i) for i in range(4)]
    snap = dict(at=clock.at.timestamp(), price_due=end.timestamp(), body=b"board",
                feeds={"prizepicks": {"state": "ok"}},
                index={("prizepicks", row["offer"]["offer_id"]): {"rec": row} for row in rows})
    expansion._SNAP[sport] = snap
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "_sport_snap", lambda srv, name: snap)
    logs = []
    monkeypatch.setattr(api, "_log_generated", lambda *args: logs.append(args[2]))
    opts = _opts(sports=(sport,), count=1)
    status, body = api._generate(None, opts)
    assert status == 200 and logs[0] and api._gen_current(body, (sport,))
    build = sq.build

    def during_search(*args, **kwargs):
        result = build(*args, **kwargs)
        assert result["slips"]
        clock.at = end
        return result

    monkeypatch.setattr(sq, "build", during_search)
    status, _ = api._generate(None, opts)
    assert not api._gen_current(body, (sport,))
    assert status == 503 and len(logs) == 1


def test_shorter_clocks_and_other_sports_are_unchanged(clock):
    row = offer("soccer", clock.at)
    row["offer"]["expires_at"] = clock.at.timestamp() + 17
    assert sq.quote_end(sq.make_leg(row, None)) == clock.at.timestamp() + 17
    other = rec("nba", now=clock.at)
    other["offer"]["seen_at"] = (clock.at - timedelta(minutes=8)).isoformat()
    # The later native-quote guard applies the NBA 30-minute window, not
    # the five-minute soccer/tennis clock or an unbounded lifetime.
    assert sq.quote_end(sq.make_leg(other, None)) == clock.at.timestamp() + 22 * 60
