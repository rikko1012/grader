from copy import deepcopy
import json
import pytest

from scripts import grading_direct as gd
from tests.test_grading_history_1213 import row


def offer(i=0):
    r = row(i)
    r["direct"] = r.pop("market")
    r["direct"]["state"] = "stored"
    for item in r["direct"]["sources"]:
        item["id"] = item["source"] + str(i)
    r["market"] = {"state": "absent"}
    return r


def test_secondary_pair_isolated_replay_and_unavailable_controls():
    rows = [offer(i) for i in range(70)]
    before = deepcopy(rows)
    counts, res = gd.compare(rows)
    rr = list(res)
    assert rows == before and len(rr) == counts["direct_matched"] == 70
    assert all(r["entry_roi"] is None and not r["release_allowed"] for r in rr)
    assert all(r["models"]["market"]["p"] == pytest.approx(2 / 3.88) for r in rr)
    assert rr[0]["models"]["hybrid"]["p"] is None
    assert rr[-1]["models"]["hybrid"]["p"] is not None
    assert rr[-1]["models"]["market_residual"]["p"] is not None
    rows[1]["direct"]["sources"][0]["quote"]["line"] = 21.5
    rows[3]["direct"]["sources"][1]["quote"]["observed_at"] -= 2000
    rows[6]["direct"] = dict(state="absent", sources=[])
    counts, changed = gd.compare(rows)
    items = list(changed)
    assert len(items) == 70 and counts["direct_matched"] == 67
    assert counts["direct_one_independent_price"] == 2
    assert counts["direct_no_verified_prices"] == 1
    assert all(items[i]["models"]["market"]["p"] is None for i in (1, 3, 6))


def test_price_gap_never_backtracks_to_prior_offer():
    old = offer()
    new = {
        **old,
        "forecast_at": old["forecast_at"] + 40,
        "forecast_id": "later",
        "direct": dict(state="absent", sources=[]),
    }
    counts, rows = gd.compare([old, new])
    (result,) = rows
    assert result["key"] == "later" and result["models"]["market"]["p"] is None
    assert counts["selected"] == 1


def test_invalid_or_wrong_sport_page_or_duplicated_quote_is_not_accepted():
    r = offer()
    page = dict(
        schema=gd.previous.SCHEMA,
        league="nba",
        band="all",
        before=12,
        next_before=10,
        rows=[r],
        scanned=2,
        counts=dict(paired=1, other=1),
        price_proof="direct-1",
    )
    assert list(gd._read([json.dumps(page)])) == [r]
    for extra in [dict(price_proof=None), dict(league="nfl"), dict(band="high"), dict(next_before=12)]:
        with pytest.raises(ValueError):
            list(gd._read([json.dumps({**page, **extra})]))
    with pytest.raises(ValueError):
        list(gd._read([json.dumps(page)] * 2))
    r["direct"]["sources"][0]["id"] = r["direct"]["sources"][1]["id"]
    with pytest.raises(ValueError):
        gd.compare([r])
