"""An NBA or NFL price/hold change must retire CPU work as well as the final response."""
import json

import pytest

import grade_every as grades
import self_audit
import supplemental_quotes
import workspace_api as api
import workspace_listings as listings
import workspace_ready as ready
from tests.test_board_inline_recheck_1230 import expired  # noqa: F401


@pytest.mark.parametrize("during", ["price", "hold", "ordinary"])
@pytest.mark.parametrize("phase", ["read", "grade"])
def test_price_and_hold_interrupt_before_publishing_or_comparing(expired, monkeypatch, phase, during):
    p = expired
    doc = json.loads(p.prev["body"])
    doc["records"] *= 512
    p.prev["body"] = listings._dump(doc)
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(grades, "STATS", grades.STATS.copy())
    monkeypatch.setenv("SCOUT_GRADE_INTERRUPT_1229", "1")
    fn = "as_offered" if phase == "read" else "view"
    orig = getattr(grades, fn)
    calls, prices, comparisons = [], [1], []
    monkeypatch.setattr(supplemental_quotes, "_inputs", lambda *_: ((), (("x", prices[0], ()),), None, None, ()))
    def mid_pass(*args, **kwargs):
        calls.append(1)
        if len(calls) == 64:
            if during == "price":
                p.token = "later"
            elif during == "hold":
                self_audit._STATE.update(gen=11, holds={p.lg: {p.key: {}}})
            else:
                prices[0] += 1
        return orig(*args, **kwargs)
    def compare(s, snap, body, *args):
        comparisons.append(1)
        return body
    monkeypatch.setattr(grades, fn, mid_pass)
    monkeypatch.setattr(api, "_with_comparison", compare)
    before = grades.STATS.copy()
    if during == "ordinary":
        assert ready._make_checked(p.srv, p.lg, p.make)[0]
        assert comparisons == [1] and len(calls) >= len(doc["records"])
        return
    with pytest.raises(ready.Superseded):
        ready._make_checked(p.srv, p.lg, p.make)
    assert 64 <= len(calls) < len(doc["records"])
    assert not comparisons and not grades._OUT and ready._READY[p.lg] is p.old
    assert grades.STATS["built"] == before["built"] and grades.STATS["errors"] == before["errors"]
    got = ready._inline(p.srv, p.lg, p.make, "switch or hold changed")
    assert p.made == [p.lg, p.lg] and comparisons == [1]
    assert ready._why_not(p.srv, p.lg, got, p.now) is None
