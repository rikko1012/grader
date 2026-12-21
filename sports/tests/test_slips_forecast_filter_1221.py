"""The hot event can have forecasts for several books and many old lines."""
import pickle
import random

import pytest

from sports import store
from sports.slips import pool
from sports.tests import slip_world as w, test_prebuilt_mem_1118 as fixture


def test_materialize_only_the_exact_revisions_including_multi_offer(monkeypatch):
    con = store.connect(":memory:")
    try:
        offers = [w.offer("7", "T", 1, platform=p) for p in ("underdog", "prizepicks")]
        first, second = [store.put(con, o)["record_id"] for o in offers]
        f1 = w.forecast(first, offers[0])
        f2 = w.forecast(second, offers[1])
        shared = store.Forecast.build(**dict(vars(f1), offer_snapshot_ids=(first, second)))
        # Another forecast reads first as input but is FOR the second offer only.
        other = store.Forecast.build(**dict(vars(f2), input_snapshot_ids=(first,)))
        for f in (other, f1, shared):
            store.put(con, f)
        built = []
        original = store.from_dict

        def decode(d):
            built.append(d["forecast_id"])
            return original(d)

        monkeypatch.setattr(store, "from_dict", decode)
        monkeypatch.setenv("SPORTS_SLIP_READ_1213", "1")
        selected = pool._forecasts_by_offer(con, "nba", w.NOW, [f1.event_id], want={first})
        assert built == [f1.forecast_id, shared.forecast_id]
        assert selected == {first: [f1, shared]}
        assert pool._forecasts_by_offer(con, "nba", w.NOW, want={second}) == {second: [other, shared]}
        built.clear()
        monkeypatch.setenv("SPORTS_SLIP_READ_1213", "0")
        assert pool._forecasts_by_offer(con, "nba", w.NOW, [f1.event_id], want={first}) == selected
        assert sorted(built) == sorted(f.forecast_id for f in (other, f1, shared))
    finally:
        con.close()


def test_incomplete_payload_keeps_decoder_failure(monkeypatch):
    con = store.connect(":memory:")
    try:
        o = w.offer("7", "T", 1)
        f = w.forecast(store.put(con, o)["record_id"], o)
        store.put(con, f)
        bad = f.to_dict()
        del bad["line"]
        con.execute("UPDATE records SET payload=? WHERE kind='forecast'", (store._pack(bad),))
        for switch in ("0", "1"):
            monkeypatch.setenv("SPORTS_SLIP_READ_1213", switch)
            with pytest.raises(TypeError):
                pool._forecasts_by_offer(con, "nba", w.NOW, [f.event_id], want={"another"})
    finally:
        con.close()


def test_all_four_pools_keep_exact_output_on_mixed_events(monkeypatch):
    con = store.connect(":memory:")
    try:
        rng = random.Random(1118)
        for league in ("nba", "nfl"):
            cur = fixture._world(con, rng, league, players=2)
            mk, ca = fixture._inputs(cur, rng)
            for platform in ("underdog", "prizepicks"):
                def build(fast):
                    monkeypatch.setenv("SPORTS_SLIP_READ_1213", fast)
                    p = pool.build(con, league, platform, now=w.NOW, market_at=mk, cal_at=ca)
                    assert p["offers"] and p["legs"] and p["excluded"]
                    return pickle.dumps(p, protocol=5)

                assert build("1") == build("0")
    finally:
        con.close()
