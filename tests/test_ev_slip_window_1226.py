"""A same-ID payout, withdrawal or eligibility change can race an EV Slip request."""
from datetime import datetime, timedelta
import json

import pytest

import self_audit
import workspace_api as api
import workspace_ev as ev
import workspace_price_slips as price
from tests.test_price_slips_api import ev_doc
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture
def prices(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: None)
    raw = json.dumps(ev_doc(env)).encode()
    monkeypatch.setattr(ev, "shared", lambda *a: (200, raw))
    return lambda: get(env, "ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2")


def test_identical_price_bytes_cannot_reopen_a_new_audit_hold(prices, monkeypatch):
    holds, generation = {}, [0]
    monkeypatch.setattr(self_audit, "gen", lambda: generation[0])
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: holds if sport=="cs2" else {})
    status, original = prices()
    assert status == 200 and original["slips"]
    held = {(r["book"], r["row_id"]) for r in original["slips"][0]["legs"]}
    generation[0] += 1
    holds.update(dict.fromkeys(held, True))
    status, fresh = prices()
    assert status == 200
    assert not held.intersection((l["book"], l["row_id"]) for s in fresh["slips"] for l in s["legs"])


def test_held_while_searching_does_not_send_old_selection(prices, monkeypatch):
    original, stamp = api._generate, [1]
    monkeypatch.setattr(self_audit, "gen", lambda: stamp[0])
    def interrupt(*args, **kwargs):
        reply = original(*args, **kwargs)
        assert reply[0] == 200 and json.loads(reply[1])["slips"]
        stamp[0] += 1
        return reply
    monkeypatch.setattr(api, "_generate", interrupt)
    status, doc = prices()
    assert status == 409 and not doc.get("slips")


def test_withdrawal_during_search_wins_before_sending_first_positive_batch(prices,monkeypatch):
    generation=[1]
    original=api._generate
    monkeypatch.setattr(ev, "publication", lambda *args: (generation[0],))
    def change(*args,**kwargs):
        out = original(*args,**kwargs)
        assert out[0]==200 and json.loads(out[1])["slips"]
        generation[0]+=1
        return out
    monkeypatch.setattr(api, "_generate", change)
    status, doc=prices()
    assert status == 409 and not doc.get("slips")


def test_price_expiry_is_a_hard_bound_even_with_warm_unchanged_bytes(prices,monkeypatch):
    class Clock(datetime):
        offset = timedelta()
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + cls.offset
    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(price, "ev_expiry", lambda *args: datetime.now().timestamp()+3)
    st, first = prices()
    assert st==200 and first["slips"]
    Clock.offset=timedelta(seconds=5)
    st, result = prices()
    assert st==409 and not result.get("slips")
