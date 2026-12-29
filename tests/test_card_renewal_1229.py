"""A foreground player read must not queue for a superseded league pass."""
import json
import time

import pytest

import card_ready
import grade_every as grades
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests.test_current_player_grades_1229 import _expired, _get, _never_wait, _replace_rows


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_current_proof_expires_during_player_read(monkeypatch, sport):
    p = _expired(monkeypatch, sport)
    p.old["zero_unsupported"] = grades._zero_unsupported()
    p.old["funding"]["donor_until"] = p.now + 1
    assert grades.mark(sport) == p.old["id"]
    timings = []

    def files(*args):
        monkeypatch.setattr(time, "time", lambda: p.now + 1)
        return None, None

    monkeypatch.setattr(ws, "_player_files", files)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    monkeypatch.setattr(card_ready, "note", lambda lg, key, ms: timings.append(key))
    status, answer = _get(p)
    assert status == 200 and timings[-2:] == ["player_grade", "whole_line"]
    assert grades._OUT[sport, None] is p.old and grades.mark(sport) is None
    raw = api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    grades.board_body(sport, p.view["body"], wait=True)
    assert answer == grades.card_body(sport, *p.key, raw)
    if sport == "nba":
        s = json.loads(answer)["record"]["scout"]
        assert s["point_hold"] and s["side"] is None and s["units"] == 0


def test_old_snapshot_refresh_invalidates_proof_before_grading(monkeypatch):
    p = _expired(monkeypatch, "nfl")
    p.old["zero_unsupported"] = grades._zero_unsupported()
    p.old["funding"]["donor_until"] = p.now + 1
    p.snap["at"] = p.now - ws.BOARD_TTL - 6
    p.view["at"] = p.now - listings.READ_TTL - 6
    assert grades.mark(p.lg) == p.old["id"] and ws.current_line(p.lg, *p.key) is None
    prices = []

    def refresh(*a):
        monkeypatch.setattr(time, "time", lambda: p.now + 1)
        p.snap["at"] = p.now
        return p.snap

    def listing(*a):
        pays = (1.09, 1.01)
        rows = json.loads(p.view["body"])["records"]
        rows[-1] = listings._with_payout(rows[-1], pays)
        _replace_rows(p, rows, payouts={p.key: pays}, at=p.now)
        return p.view

    read = api._line_for
    def detail(*args):
        got = read(*args)
        prices.append(json.loads(got[1])["record"]["offer"]["over"]["payout"])
        return got

    monkeypatch.setattr(ws, "snapshot", refresh)
    monkeypatch.setattr(listings, "view", listing)
    monkeypatch.setattr(api, "_line_for", detail)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    status, answer = _get(p)
    assert status == 200 and prices[-1] == 1.09
    assert json.loads(answer)["record"]["offer"]["over"]["payout"] == 1.09
    assert grades._OUT[p.lg, None] is p.old


@pytest.mark.parametrize("source", ["snapshot", "listing", "withdrawal"])
def test_replaced_pin_does_not_enter_the_league_queue(monkeypatch, source):
    p = _expired(monkeypatch)

    class Busy:
        def __enter__(self):
            pytest.fail("joined the league queue for an obsolete publication")

        def __exit__(self, *args):
            pass

    def publish(*args):
        if source == "snapshot":
            ws._SNAP[p.lg] = dict(p.snap, at=p.now)
        else:
            listings.LIVE[p.lg] = dict(p.view, at=p.now, omit={p.key} if source == "withdrawal" else set())
        return None, None

    monkeypatch.setattr(api, "_STD_READY", {p.lg: Busy()})
    monkeypatch.setattr(ws, "_player_files", publish)
    monkeypatch.setattr(ws, "snapshot", lambda *a: ws._SNAP[p.lg])
    monkeypatch.setattr(listings, "view", lambda *a: listings.LIVE[p.lg])
    status, body = _get(p)
    if source == "withdrawal":
        assert status == 404
    else:
        assert status == 200 and json.loads(body)["record"]["scout"]["point_hold"]
    assert p.lg not in api._STD_FAILED and grades._OUT[p.lg, None] is p.old


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_reference_price_withdrawn_during_private_pass(monkeypatch, sport):
    import nfl_listing_prices as prices
    p = _expired(monkeypatch, sport)
    original = grades.build
    checked = []

    def withdraw(*args, **kwargs):
        result = original(*args, **kwargs)
        assert "listing_panel" in kwargs["funding"]
        def token(now, league="nfl"):
            checked.append(league)
            return ("replacement",) if sport == league else None
        monkeypatch.setattr(prices, "token", token)
        return result

    monkeypatch.setattr(grades, "build", withdraw)
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: False)
    assert _get(p)[0] == 404
    assert checked and set(checked) == {sport}


@pytest.mark.parametrize("cause", ["group", "audit", "record", "sibling", "clock", "unverified"])
def test_slow_fallback_reports_the_gate_without_offer_data(monkeypatch, cause):
    p = _expired(monkeypatch)
    elapsed = [0.]
    marks = []
    monkeypatch.setattr(time, "perf_counter", lambda: elapsed[0])
    monkeypatch.setattr(card_ready, "note", lambda sport, step, ms: marks.append((step, round(ms))))
    if cause == "group":
        p.view.pop("card_groups")
    elif cause == "audit":
        import self_audit
        monkeypatch.setattr(self_audit, "board_body", lambda sport, body, snap: bytes(bytearray(body)))
    elif cause in ("record", "sibling"):
        raw = json.loads(api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1])
        if cause == "record":
            raw["record"]["offer"]["revision"] = "different"
        else:
            raw["books"].append(dict(raw["books"][0], row_id="missing"))
        monkeypatch.setattr(api, "_line_for", lambda *a: (200, listings._dump(raw)))
    elif cause == "clock":
        original = grades.build

        def expire(*args, **kwargs):
            result = original(*args, **kwargs)
            kwargs["funding"]["donor_until"] = p.now
            return result

        monkeypatch.setattr(grades, "build", expire)
    elif cause == "unverified":
        p.view["hold"] = p.now
        monkeypatch.setattr(ws, "snapshot", lambda *a: p.snap)
        monkeypatch.setattr(listings, "view", lambda *a: p.view)

    def wait(*a, **kw):
        elapsed[0] += 2
        return False

    monkeypatch.setattr(api, "std_ready", wait)
    assert _get(p)[0] == 404
    assert marks == [("standard_slow", 2000), ("standard_" + cause, 2000)]
