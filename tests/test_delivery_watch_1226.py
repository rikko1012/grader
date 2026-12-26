"""Transport success, a running receiver and delivered history are different checks."""
import pytest

import site_watch as sw
from tests.test_site_watch_1223 import T0, facts


def read(age=0, *, mem=None, now=T0, worker=15, absent=False, disabled=False, **fields):
    d = facts(now)["ops"]
    j = d["scheduler"]["jobs"]["new-sports-import"]
    j.update(last_ok_at=now-worker, enabled=not disabled)
    if absent:
        j.pop("delivery")
    else:
        j["delivery"].update(pending=3 if age else 0, oldest_at=now-age if age else None)
        j["delivery"].update(fields)
    return sw.read_sports_doc(d, {} if mem is None else mem, now)["newer_delivery"]


@pytest.mark.parametrize("age,level", [(0,"good"), (57,"good"), (121,"look"), (301,"wrong"), (849,"wrong")])
def test_oldest_batch_even_with_new_success(age, level):
    r = read(age)
    assert r.level == level
    if age:
        assert r.age_s == age and "3" in r.note


def test_empty_queue_never_refreshes_worker():
    assert read(worker=888).level == "wrong"
    assert read(999, disabled=True).level == "off"


@pytest.mark.parametrize("fields", [dict(absent=True), dict(pending=-1), dict(pending=True),
                                    dict(pending=1), dict(oldest_at=T0-43),
                                    dict(at=T0+600), dict(unread=True), dict(pending=1001),
                                    dict(pending=3,oldest_at=T0+600), dict(pending=1.25)])
def test_missing_probe_cannot_silently_clear_or_stay_unknown(fields):
    mem = {}
    previous = read(799, mem=mem)
    assert previous.level == "wrong"
    r = read(now=T0+60, mem=mem, **fields)
    assert r.level in {"look","unknown"} and r.still
    assert read(now=T0+361, mem=mem, **fields).level == "wrong"
    assert read(now=T0+365, mem=mem).level == "good"
    assert read(now=T0+370, mem=mem, absent=True).level == "unknown"


def test_expired_empty_proof_is_not_a_recovery():
    r = read(at=T0-700)
    assert r.level == "wrong" and r.still
    assert read(301, at=T0-123).level == "look"
    assert read(301, at=T0-10).level == "wrong"
