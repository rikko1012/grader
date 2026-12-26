"""A listing can use a score only for the same book, game, athlete and period."""

import json

import pytest

import every_track
import workspace_listings as listings
import workspace_sports
from history_point import offer_stats as rules

NOW = 1809000000
ROW = ["offer", NOW + 3600, "game", "a", "One Player", "SEA", "DAL", "WR",
       rules.UD_POINTS, "Fantasy Points", "full_game", 8.5, 1, 1, 0]


def card(r, *, app="underdog", projection=7.9, proof_row=ROW):
    games = [["2026-12-0" + str(n), "DAL", 7.9] for n in (9, 8, 7)]
    point = dict(model="history-p1", n=3, through=games[0][0], projection=projection)
    proof = dict(series={rules.binding("nfl", proof_row): ["123", games, point]})
    return listings._record("nfl", app, NOW, r, {}, proof, NOW)[1]


def test_price_change_uses_same_results_without_inventing_a_side():
    r = ROW.copy()
    r[11] = 7
    for line, n in ((ROW, 0), (r, 3)):
        record = card(line)
        assert record["point_estimate"]["projection"] == 7.9
        assert record["history"]["l10"]["over"] == n
        assert record["scout"]["side"] is None and record["scout"]["grade"] is None
    assert not card(ROW, projection=15.9).get("point_estimate")


@pytest.mark.parametrize("i,value", [(1, NOW + 60), (2, "other"), (3, "other"), (7, "K"),
                                     (8, rules.PP_NFL), (9, "Fantasy Score"), (10, "q1"), (14, 1)])
def test_changed_terms_cannot_reuse_another_score(i, value):
    r = ROW.copy()
    r[i] = value
    record = card(r)
    assert not record.get("point_estimate") and not record["history"]["l10"]


def test_cross_provider_or_unsupported_period_holds_even_if_cache_key_matches():
    assert not card(ROW, app="prizepicks")["history"]["l10"]
    r = ROW.copy()
    r[10] = "q1"
    assert not card(r, proof_row=r)["history"]["l10"]


def test_receipts_settle_only_their_own_book_player_event_and_period(monkeypatch):
    rows = []
    for stat, label, book in [(rules.UD_POINTS, "Fantasy Points", "underdog"),
                              (rules.PP_NFL, "Fantasy Score", "prizepicks")]:
        r = ROW.copy()
        r[8:10] = [stat, label]
        record = card(r, app=book, proof_row=r)
        record["event"]["id"] = "nfl:espn:1"
        got = every_track.settle_of(record, {"x": None}, "over")
        assert got["kind"] == "box"
        rows.append(dict(settle_key=got["key"], ref=got["ref"], start_utc="2026-12-01T00:00:00Z"))
        record["player"]["id"] = "nba:player:espn:123"
        assert every_track.settle_of(record, {"x": None}, "over")["kind"] is None
        record["player"]["id"] = "nfl:player:espn:123"
        record["offer"]["platform"] = "underdog" if book == "prizepicks" else "prizepicks"
        assert every_track.settle_of(record, {"x": None}, "over")["kind"] is None

    def service(_srv, path, q):
        assert path == "/api/sports/results/values"
        answers = [dict(status="final", value=7.9 if item[0] == "underdog" else 15.9, source=item[:5])
                   for item in json.loads(q["items"])]
        return dict(sport="nfl", values=answers[::-1] if swap else answers), None

    monkeypatch.setattr(workspace_sports, "call", service)
    swap = False
    final = every_track.settle(None, "nfl", rows, now=NOW)
    assert [final[r["settle_key"]]["result"] for r in rows] == ["miss", "hit"]
    swap = True
    assert not every_track.settle(None, "nfl", rows, now=NOW)
