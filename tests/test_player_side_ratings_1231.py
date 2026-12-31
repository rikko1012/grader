"""CS2 side ratings are a read-only addition to the card's existing HLTV map answer."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

import hltv
import hltv_maps as hm
import workspace_api as api
from tests.test_cs2_verified_scoreboards_1226 import cur  # noqa: F401


TODAY = datetime.now(timezone.utc).date()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for attr in ("_CACHE", "_META", "_FLIGHTS"):
        monkeypatch.setattr(hltv, attr, {})
    monkeypatch.setattr(hltv.hltv_store, "save", lambda *_: None)
    monkeypatch.setattr(hltv.hltv_store, "load", lambda *_: None)


def row(mid, ct, t, *, days=1, pid=1, own=13, opp=7, team=5, versus=6, map_id=4):
    return ("Nuke", TODAY - timedelta(days=days), mid, 12, 10, 7, own, opp, 1.12, 80, 70,
            map_id, team, versus, ct, t, pid)


def card(**changes):
    x = dict(nick="One", team="Alpha", player_id=1, settle_slug="hltv-91", prop="hs", scope="12", line=13.5)
    x.update(changes)
    key, build = api._pmaps_job(x)
    status, raw = build()
    assert status == 200 and b"_side_rows" not in raw
    return key, json.loads(raw)


def test_query_preserves_primary_totals_and_rejects_unverified_sides(cur, monkeypatch):
    cur.db.execute("UPDATE match_overview SET date=?", (TODAY.isoformat(),))
    cur.db.executescript("""
        INSERT INTO player_stats VALUES(2401263,9,1,1,5,10,8,1.42,80,70),
                                       (2401263,9,2,1,5,8,4,1.11,80,70),
                                       (2401263,4,1,1,5,5,4,0.81,80,70),
                                       (2401263,4,2,1,6,4,4,3.4,80,70),
                                       (2401263,4,2,2,5,4,4,3.7,80,70),
                                       (2401264,4,2,1,5,4,4,3.8,80,70);
    """)
    monkeypatch.setattr(hltv, "_connect", lambda: SimpleNamespace(cursor=lambda: cur, close=lambda: None))
    monkeypatch.setattr(hltv, "_player_ids", lambda *_: [1])
    monkeypatch.setattr(hm, "LOADER", hm._load)
    first = hm.for_player("One", "Alpha")  # a map read can predate the card
    key, doc = card()
    assert len(cur.statements) == 1 and first["windows"] == doc["windows"]
    assert doc["windows"]["12m"]["overall"]["maps"] == 2
    assert doc["sides"] == dict(ct_rating=pytest.approx(1.115), ct_maps=2, t_rating=1.11, t_maps=1,
                                days=365, since=(TODAY-timedelta(days=364)).isoformat(),
                                as_of=TODAY.isoformat(), event="hltv:91")
    assert card(match_id="hltv:91", player_id="1", prop="kills", line=29.5) == (key, doc)
    assert "sides" not in card(match_id="hltv:2401263")[1]  # same cached player, this event excluded
    assert len(cur.statements) == 1
    hltv._CACHE.clear()
    cur.db.execute("INSERT INTO player_stats VALUES(2401263,9,1,1,5,6,6,3.0,80,70)")
    after = card()[1]
    assert after["windows"] == doc["windows"]
    assert after["sides"]["ct_maps"] == 1 and after["sides"]["ct_rating"] == .81
    assert after["sides"]["t_maps"] == 0 and after["sides"]["t_rating"] is None
    cur.db.execute("UPDATE match_overview SET source='other'")
    assert hm._load("One", "Alpha", TODAY.isoformat()) == (1, [])


@pytest.mark.parametrize("changes", [
    dict(player_id=2), dict(player_id=None), dict(player_id=True), dict(match_id="other:91"),
    dict(settle_slug=None), dict(settle_slug="hltv-0"), dict(settle_slug="hltv-91-extra"), dict(settle_slug="hltv:91"),
])
def test_no_cross_player_or_unverified_fixture_reuse(monkeypatch, changes):
    monkeypatch.setattr(hm, "LOADER", lambda *_: (1, [row(10, 0, 1.3)]))
    key, good = card()
    assert good["sides"]["ct_rating"] == 0
    other, doc = card(**changes)
    assert other != key and "sides" not in doc
    assert card() == (key, good)


def test_only_unique_finished_maps_in_comparison_window(monkeypatch):
    rs = [row(97, .95, None, days=0), row(96, Decimal("1.45"), Decimal("1.23"), days=364, own=19, opp=16),
          row(95, 3, 3, days=365), row(94, 3, 3, days=-1), row(93, 3, 3, pid=2), row(92, 3, 3, own=11),
          row(91, 3, 3), row(90, 3, 3, opp=12), row(89, 3, 3, team=6), row(88, 3, 3), row(88, 2, 2),
          row(87, None, float("nan")), row(86, float("inf"), False), row(85, -1, -1)]
    monkeypatch.setattr(hm, "LOADER", lambda *_: (1, rs))
    got = card()[1]["sides"]
    assert (got["ct_maps"], got["ct_rating"]) == (2, 1.2)
    assert (got["t_maps"], got["t_rating"]) == (1, 1.23)


def test_missing_or_stale_side_data_does_not_replace_or_hide_maps(monkeypatch):
    for rows, day in (([row(1, 1, 1)[:11]], TODAY), ([row(1, None, None)], TODAY),
                      ([row(1, 1, 1)], TODAY - timedelta(days=1))):
        hltv._CACHE.clear()
        monkeypatch.setattr(hm, "LOADER", lambda *_: (1, rows))
        hm.for_player("One", "Alpha", today=day)
        doc = card()[1]
        assert "sides" not in doc and doc["windows"]["12m"]["overall"]["maps"] == 1


def test_comparison_map_limit_follows_current_event_exclusion(monkeypatch):
    import cs2_matchups
    monkeypatch.setattr(cs2_matchups, "MAX_MAPS", 2)
    monkeypatch.setattr(hm, "LOADER", lambda *_: (1, [row(91, 3, 3), row(23, 1, None), row(22, 2, 1), row(21, 3, 3)]))
    got = card()[1]["sides"]
    assert (got["ct_maps"], got["ct_rating"], got["t_maps"], got["t_rating"]) == (2, 1.5, 1, 1)
