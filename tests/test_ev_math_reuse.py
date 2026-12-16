"""Only identical price arithmetic is reusable. Eligibility belongs to each quote."""
from collections import Counter
from datetime import datetime, timezone

import pytest

import workspace_ev as we
from gradecore import ev_board, fair
from tests.book_rules_fixture import like_the_app


@pytest.mark.parametrize("method", fair.METHODS)
def test_each_ev_scan_solves_each_price_once_without_sharing_decisions(monkeypatch, method):
    like_the_app(monkeypatch)
    now = 1800000000
    age_limit = we.price_limits()["sportsbook"]
    p = ("underdog", "power", 2, "equal", method, 2, (), (), 0, fair.MAX_WIDTH)

    def prices(line=20.5, age=30, over=1.83, under=2.04):
        return [dict(platform=book, kind="devig", line=line, over=over, under=under,
                     seen_at=datetime.fromtimestamp(now - age, timezone.utc).isoformat())
                for book in ("fanduel", "betrivers")]

    rows = [prices(), prices(line=21.5), prices(age=age_limit+1), prices(under=None),
            prices(over=1.83001), prices(over=2.04, under=1.83), prices()[:1], prices(age=age_limit)]
    legs = [dict(sport="nba", key=str(i), side=side, line=20.5, book_rows=books)
            for i, books in enumerate(rows * 4) for side in ("over", "under")]
    monkeypatch.setattr(we, "_legs", lambda _: ("synthetic", legs))
    monkeypatch.setattr(we, "_FAIR", {})

    def expected(at):
        raw = {}
        for leg in legs:
            result = ev_board.price_leg(we.quotes_of(leg["book_rows"], "nba"), leg["side"], 20.5,
                                        at, be=None, p_model=None, p_model_other=None, exact=True,
                                        freshness=we.price_limits(), **we._fair_opts(p))
            raw[leg["key"], leg["side"]] = result["fair"], result["hidden"]
        return raw

    early, late = expected(now), expected(now + we.TTL + 1)
    assert early["0", "over"][0]["p"] > 0.5
    assert early["0", "under"][0]["p"] < 0.5
    assert all(early[str(i), "over"][0]["p"] is None for i in (1, 2, 3, 6))
    assert early["7", "over"][0]["p"] and late["7", "over"][0]["p"] is None
    calls = Counter()
    direct = fair.devig_side

    def counted(o, u, side, name):
        calls[o, u, side, name] += 1
        return direct(o, u, side, name)

    monkeypatch.setattr(fair, "devig_side", counted)
    for at, reference in ((now, early), (now + we.TTL + 1, late)):
        calls.clear()
        assert we._priced(None, p, at)[1] == reference
        assert calls and max(calls.values()) == 1
