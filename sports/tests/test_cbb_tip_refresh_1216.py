"""A fresh CBB offer should have one last check before tip without moving a different sport's slot."""
import json
import sqlite3
from datetime import timedelta

import pytest

from sports.new_sports import forecast, member, shadow, store
from sports.tests.test_new_sports_shadow_1211 import NOW, ON, build, game, iso, offer, receipts

SWITCH = "SPORTS_CBB_TIP_REFRESH"


def _slate(root, sport, at, start, *, first=False):
    near = offer("near", start=start, sport=sport)
    later = dict(offer("later", start=start + timedelta(days=1), sport=sport), event_id=f"{sport}:prizepicks:g2")
    refresh = [dict(o, observed_at=iso(at - timedelta(seconds=30))) for o in ([near] if first else [later, near])]
    build(root, refresh, at=at, history=False, sport=sport, start=start)
    if first:
        store.append(root / sport / "history.db",
                     [game(f"q{j}", i, pts=10 + j % 3, sport=sport) for j in range(12) for i in range(6)]
                     + [game("p1", i, pts=16, sport=sport) for i in range(10)])
    else:
        path = root / sport / "calendar" / "2026-09-01.json"
        calendar = json.loads(path.read_text())
        calendar["events"].append(dict(calendar["events"][0], id=f"{sport}:espn:E2", start=later["start"]))
        path.write_text(json.dumps(calendar))


@pytest.mark.parametrize("sport,on,minutes,age,winner", [
    ("cbb", "1", 40, 199, "near"),    # expired, same quote, game imminent
    ("cbb", "1", 60, 150, "near"),    # expires before tip
    ("cbb", "1", 40, 110, "later"),   # valid until after tip
    ("cbb", "1", 61, 199, "later"),   # outside the last attempt window
    ("cbb", "0", 40, 199, "later"),
    ("wnba", "1", 40, 199, "later"),
])
def test_refresh_only_expiring_college_projection_in_final_turn(tmp_path, sport, on, minutes, age, winner):
    at = NOW + timedelta(minutes=age)
    start = at + timedelta(minutes=minutes)
    _slate(tmp_path, sport, NOW, start, first=True)
    settings = {**ON, SWITCH: on}
    result = shadow.run(tmp_path, env=settings, now=iso(NOW), max_offers=1, rss=lambda: 60.)
    assert result["capture"] == {"inserted:ok": 1}
    saved, = receipts(tmp_path)
    _slate(tmp_path, sport, at, start)
    result = shadow.run(tmp_path, env=settings, now=iso(at), max_offers=1, rss=lambda: 60.)
    assert result["forecasts_attempted"] == 1
    with sqlite3.connect(tmp_path / shadow.LEDGER) as db:
        picked = [key.split("|")[2] for key, stamp in db.execute("SELECT offer_key,last_attempt FROM capture_attempts")
                  if stamp == iso(at)]
    assert picked == [winner]
    assert saved in receipts(tmp_path)
    if winner == "near":
        # Once renewed, the next turn can work on tomorrow, never the same quote again.
        _slate(tmp_path, sport, at + timedelta(minutes=1), start)
        shadow.run(tmp_path, env=settings, now=iso(at + timedelta(minutes=1)), max_offers=1, rss=lambda: 60.)
        assert {r["offer_id"] for r in receipts(tmp_path) if r["status"] == "ok"} == {"near", "later"}
    assert all(row["artifact_sha256"] == forecast.ARTIFACT_SHA256 for row in receipts(tmp_path))


def test_expiry_order_has_no_urgency_for_a_stale_quote_or_refusal():
    start = NOW + timedelta(seconds=shadow.RECAPTURE_MIN_S)
    fresh = iso(NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S))
    old = iso(NOW - timedelta(seconds=member.FORECAST_MAX_AGE_S + 5))
    def rank(age, status):
        need = shadow.need_key(iso(start), "x", old, status)
        return shadow._college_order(need, start, NOW, age, status)
    assert rank(fresh, "ok")[0] == -1
    assert rank(iso(NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 1)), "ok")[0] == 1
    assert rank(iso(NOW + timedelta(seconds=1)), "ok")[0] == 1
    assert rank(None, "ok")[0] == 1
    assert rank("broken", "ok")[0] == 1
    assert rank(fresh, "insufficient_history")[0] == 2
    assert rank(fresh, None)[0] == 1
    new = shadow.need_key(iso(start), "z", None, None)
    assert shadow._college_order(new, start, NOW, fresh, None) < rank(fresh, "ok")
    assert shadow._college_order(new, start, NOW, None, None) == new
    exact = iso(start - timedelta(seconds=member.FORECAST_MAX_AGE_S))
    through_tip = shadow.need_key(iso(start), "k", exact, "ok")
    assert shadow._college_order(through_tip, start, NOW, fresh, "ok") == through_tip


def test_deadline_is_within_college_slots_and_keeps_other_sports_unchanged(tmp_path):
    at = NOW + timedelta(hours=3, minutes=10)
    start = at + timedelta(minutes=30)
    for sport in ("cbb", "wnba"):
        _slate(tmp_path, sport, NOW, start, first=True)
    run = shadow.run(tmp_path, env=ON, now=iso(NOW), max_offers=2, rss=lambda: 60.)
    assert run["capture"] == {"inserted:ok": 2}
    for sport in ("cbb", "wnba"):
        _slate(tmp_path, sport, at, start)
    run = shadow.run(tmp_path, env=ON, now=iso(at), max_offers=2, rss=lambda: 60.)
    assert run["forecasts_attempted"] == 2
    with sqlite3.connect(tmp_path / shadow.LEDGER) as db:
        attempted = {(key.split("|")[0], key.split("|")[2]) for key, stamp in db.execute(
            "SELECT offer_key,last_attempt FROM capture_attempts") if stamp == iso(at)}
    assert attempted == {("cbb", "near"), ("wnba", "later")}
