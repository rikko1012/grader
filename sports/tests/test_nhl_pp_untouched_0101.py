"""22:13:50 UTC replay: 220 actual 1P hits, 219 timely receipts, 212 untouched."""
from sports.tests.test_nhl_pp_middle_1230 import (
    AT, board, clock, db, keep, nhl_period, wire,  # noqa: F401
)


def test_212_untouched_periods_never_retry_the_220th_lookup(board, clock, monkeypatch):
    replay, offers, _ = board
    del offers[948 + 432:]
    args = dict(roomy=True, cut=747 + 167.5, cost=.0085, lead=1.55)
    complete = replay(pressure=False, **args)[0]
    games = keep.Kept._games
    stops = []

    def stop_after_hit(reader, *a):
        result = games(reader, *a)
        # The lookup has read the frame. Its hit counter increments on return.
        if reader.periods_only and reader.first == 219:
            assert result
            stops.append(reader.late_stop)
            clock[0] = reader.late_stop
        return result

    monkeypatch.setattr(keep.Kept, "_games", stop_after_hit)
    with monkeypatch.context() as mp:
        mp.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
        before, old, issued = replay(**args)
    assert old["nhl_pp_1p_attempted"] == old["nhl_pp_1p_fact_hits"] == 220
    assert old["nhl_pp_1p_sent_logs"] == 219 and old["nhl_pp_1p_time_deferred"] == 212

    current, counts, turns = replay(**args)
    assert turns == issued and len(turns) == 52
    assert counts["nhl_pp_finish_ms"] == old["nhl_pp_finish_ms"]
    assert len(stops) == 2 and stops[0] == stops[1] <= clock[0] < 3.55
    assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
    assert counts["nhl_pp_column_logs"] == 212 and counts["nhl_pp_1p_sent_logs"] == 431
    assert counts["nhl_pp_1p_attempted"] == 432 and counts["nhl_pp_1p_time_deferred"] == 0
    missing, recovered = [], set()
    for a, b, expected in zip(before["other"], current["other"], complete["other"], strict=True):
        assert a[:2] == b[:2] == expected[:2]
        if not b[2]:
            assert not a[2] and expected[2]
            missing.append(b[0][wire.OFFER.index("offer_id")])
        elif a[2]:
            assert a == b
        else:
            assert b == expected
            offer = wire.unpack("nhl", current["seen"], b[0])
            _, checked, lock, log = b[2]
            assert offer["scope"] == "first_period" and offer["offer_id"] not in turns
            assert checked == AT.isoformat() and lock is None and nhl_period.checked(offer, log, checked)
            assert "point" not in log
            recovered.add(offer["offer_id"])
    assert missing == [issued[-1]] and len(recovered) == 212
