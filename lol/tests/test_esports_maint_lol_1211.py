"""esm-1211: LoL market polls back off per platform (moved from tests/test_esports_maint_1211.py for lol isolation)."""


def test_lol_market_polls_back_off_per_platform_and_reset():
    from lol.center import worker
    worker.MKT_BACKOFF.clear()
    t = 1000.0
    assert worker.market_due("underdog", t)
    waits = []
    for i in range(6):
        worker.market_result("underdog", False, t)
        waits.append(worker.MKT_BACKOFF["underdog"]["next"] - t)
    from lol.center import markets
    assert waits[0] == 0 and waits[1] == markets.EVERY_S and max(waits) == worker.MKT_BACKOFF_MAX
    assert waits == sorted(waits)
    assert not worker.market_due("underdog", t + 1) and worker.market_due("prizepicks", t + 1)   # one platform only
    worker.market_result("underdog", True, t)
    assert worker.market_due("underdog", t)
    worker.MKT_BACKOFF.clear()
