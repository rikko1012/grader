"""ar-1130 finding D: the line doc's history.matching (card_sample.py) - how many completed results of the card's exact stat and
period the card's own read holds, and the date that read starts at. Over real HTTP with server.Handler and fixture data (no network).
The card lists 20 results at most; matching is the separate, larger count ("Matching games: 45 since <date>"), never the list length
dressed up as the whole database, and never counts a DNP."""
from datetime import datetime, timedelta, timezone

import pytest

import card_sample
from tests.test_workspace_all_sports import env, get, recs  # noqa: F401


def test_matching_counts_numeric_results_from_the_oldest_date():
    rows = [{"date": "2026-11-20", "value": 3}, {"date": "2026-11-10", "value": 0}, {"date": "2026-10-01T12:00:00Z", "value": 2.5}]
    assert card_sample.matching(rows) == {"n": 3, "since": "2026-10-01"}
    # a missing value is left out (never a 0); a zero is a real result
    assert card_sample.matching(rows + [{"date": "2026-09-01", "value": None}]) == {"n": 3, "since": "2026-10-01"}
    assert card_sample.matching([]) is None and card_sample.matching(None) is None
    assert card_sample.matching([{"date": "", "value": 1}]) is None             # no date: no "since", so no count
    assert card_sample.matching([{"date": "2026-11-01", "value": True}]) is None   # a flag is not a result


def _history(n, dnp=(), hour=20):
    """games every second day, all at the same hour UTC, so no test depends on the time it runs at"""
    t = (datetime.now(timezone.utc) - timedelta(days=2)).replace(hour=hour, minute=30, second=0, microsecond=0)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"version": "ui-snap-1", "league": "nba", "player_id": "x", "family": "basketball",
            "games": [{"event_id": f"e{i}", "start_utc": iso(t - timedelta(days=2 * i)), "season": 2027, "team": {"abbr": "NY"},
                       "opponent": {"team_id": "t", "abbr": "BOS", "name": "BOS"}, "home": bool(i % 2),
                       "participation": "dnp" if i in dnp else "played", "parts": {}, "values": {} if i in dnp else {"points": float(15 + i % 9)},
                       "source": ["espn"]} for i in range(n)]}


@pytest.mark.parametrize("hour,back", [(20, 0), (2, 1)], ids=["afternoon", "past-midnight-utc"])
def test_nba_card_lists_20_and_counts_every_played_game_in_its_file(env, hour, back):
    """the date is the day the game was played in the US (game_day.py): a tip at 02:30 UTC belongs to the evening before"""
    h = _history(45, dnp=(3, 9, 30), hour=hour)
    env.sports.history["nba:player:espn:301"] = h
    rec = next(r for (name, _bk), r in recs(env, "nba").items() if name.startswith("Karl") and r["market"]["stat"] == "points")
    st, doc = get(env, f"line?sport=nba&book={rec['offer']['platform']}&id={rec['offer']['offer_id']}")
    assert st == 200
    ser, m = doc["history"]["series"], doc["history"]["matching"]
    played = [g for g in h["games"] if g["participation"] == "played"]
    assert len(ser) == 20                                                       # the card's list stays the newest 20
    first = datetime.strptime(played[-1]["start_utc"], "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=back)
    assert m == {"n": len(played), "since": f"{first:%Y-%m-%d}"}                 # 42 played games, DNPs left out
    assert m["n"] == 42 and m["n"] > len(ser)
    assert doc["record"] == rec                                                 # the board record is untouched


def test_lol_card_counts_the_series_its_read_holds(env):
    rows = recs(env, "lol")
    for rec in rows.values():
        st, doc = get(env, f"line?sport=lol&book={rec['offer']['platform']}&id={rec['offer']['offer_id']}")
        assert st == 200
        ser, m = doc["history"]["series"] or [], doc["history"].get("matching")
        if not ser:
            assert m is None                                                    # nothing read: no count, never 0
            continue
        assert m["n"] >= len(ser) and m["since"] <= ser[-1]["date"]
        assert doc["record"] == rec
