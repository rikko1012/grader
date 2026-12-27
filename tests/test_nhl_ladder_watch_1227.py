"""A ladder's history can disappear while every price and regular offer is still listed."""
from copy import deepcopy
import json

import pytest

import member_coverage as audit
from tests.test_member_watch_1226 import NOW, sample, summary


def _board(n=20, period="first_period", sport="nhl", book="prizepicks"):
    rows = []
    for i in range(n):
        r = sample(sport, rid=f"private-{i}", book=book)
        r["event"].update(status="scheduled", lock_utc=NOW+6000)
        r["market"].update(line_type="demon", period=period)
        r["player"].update(name=f"skater-{i}", team="AAA", opponent="BBB", role="D")
        r.update(price_ladder_only=True, view_only=True, scout={"units": 0})
        rows.append(r)
    return rows


def _lose(rows):
    for r in rows:
        r["history"] = {}
        r["player"]["id"] = "provider-id"
        r["event"]["id"] = "provider-game"
        r["offer"]["seen_at"] += 90


def _observe(rows, mem, seconds):
    sport = rows[0]["sport"]
    data = summary(*rows, sport=sport, at=NOW+seconds)
    return audit.assess(sport, data, mem, NOW+seconds, 3600)


@pytest.mark.parametrize("period", ["full_game", "first_period"])
@pytest.mark.parametrize("n", [1, 5, 19])
def test_partial_loss_even_with_a_healthy_primary_line(period, n):
    rows, mem = _board(period=period), {}
    ordinary = sample("nhl", rid="ordinary")
    ordinary["market"]["period"] = period
    rows.append(ordinary)
    before = deepcopy(rows)
    _observe(rows, mem, 0)
    _lose(rows[:n])
    for t in (60, 360):
        saved = json.dumps(mem)
        assert not any(word in saved for word in ["skater-", "provider-id", "private-"])
        mem = json.loads(saved)
        state, text, page = _observe(rows[::-1], mem, t)
        assert state == ("wrong" if n >= 5 else "look")
        assert page == (n >= 5)
        assert f"Unchanged PrizePicks ladder offers that lost history {n}" in text
        assert "became view-only" not in text
    state, text, page = _observe(before, mem, 720)
    assert state != "wrong" and not page and "lost history" not in text


def test_same_total_another_skater_does_not_hide_a_loss():
    old, new, mem = _board(), _board(), {}
    _lose(old[:6])
    _lose(new[-6:])
    _observe(old, mem, 0)
    state, text, page = _observe(new, mem, 60)
    assert state == "wrong" and "lost history 6" in text and page


@pytest.mark.parametrize("field,key,value", [
    ("offer", "revision", "other"), ("offer", "line", 1.5), ("offer", "offer_id", "replaced"),
    ("offer", "under", {"offered":False}), ("market", "line_type", "goblin"),
    ("event", "start_utc", NOW+7000), ("event", "lock_utc", NOW+5800), ("event", "status", "cancelled"),
    ("player", "team", "CCC"), ("player", "opponent", "DDD"), ("player", "name", "other"),
    ("player", "role", "F"),
])
def test_changed_receipt_cannot_prove_unchanged_loss(field,key,value):
    rows, mem = _board(), {}
    _observe(rows, mem, 0)
    _lose(rows[:6])
    for i, r in enumerate(rows[:6]):
        r[field][key] = f"new-{i}" if key == "offer_id" else value
    state, text, page = _observe(rows, mem, 60)
    assert state != "wrong" and not page and "Unchanged PrizePicks" not in text


@pytest.mark.parametrize("sport,book", [("nhl","underdog"), ("cfb","prizepicks"),
                                       ("nba","prizepicks"), ("soccer","prizepicks")])
def test_other_books_and_sports_do_not_change(sport,book):
    rows, mem = _board(sport=sport, book=book), {}
    _observe(rows, mem, 0)
    _lose(rows[:6])
    state, text, page = _observe(rows, mem, 360)
    assert not page and "Unchanged PrizePicks" not in text and not mem.get("provider_forms")
