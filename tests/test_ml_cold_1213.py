"""ML page cold-start. Same snapshot and exact day, one storage read under load."""
import threading
import time
import ml_model
import hltv_store


def test_miss_wave_shares_one_read_and_retries_next_window(monkeypatch):
    clock = [17]
    calls = []
    monkeypatch.setattr(ml_model, "_CTX", {"engine":None})
    monkeypatch.setattr(ml_model, "_ticks", lambda:clock[0], raising=False)
    def load(k):
        calls.append(k)
        return None
    monkeypatch.setattr(hltv_store, "load", load)
    for _ in range(700):
        assert ml_model._stored_context(("ml_ctx", "same")) is None
    assert len(calls)==1
    assert ml_model._stored_context(("ml_ctx", "other")) is None
    clock[0]+=1.1
    assert ml_model._stored_context(("ml_ctx", "same")) is None
    assert len(calls)==3


def test_concurrent_saved_read_never_waits_on_engine_or_expired_answer(monkeypatch):
    active=threading.Event()
    allow=threading.Event()
    calls=[]
    def load(k):
        calls.append(k)
        active.set()
        allow.wait(4)
        return (time.time()-hltv_store.MAX_AGE_DAYS*86400-10,{"x":1})
    monkeypatch.setattr(ml_model, "_CTX", {"engine":None})
    monkeypatch.setattr(hltv_store, "load", load)
    t=threading.Thread(target=ml_model._stored_context,args=(("ml_ctx","match"),))
    t.start()
    try:
        assert active.wait(2)
        at=time.monotonic()
        assert ml_model._stored_context(("ml_ctx","match")) is None
        assert time.monotonic()-at<.3 and len(calls)==1
    finally:
        allow.set()
        t.join(5)
    assert ml_model._stored_context(("ml_ctx","match")) is None
