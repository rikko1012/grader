"""Cold card reads reuse an index of one tab and decode just the requested offer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from types import SimpleNamespace
import threading
import time

import pytest

import background_turn
import book_tabs
import card_books
import workspace_books as wb


@pytest.fixture
def state(monkeypatch):
    monkeypatch.setattr(wb, "_BY_ID", {})
    monkeypatch.setattr(book_tabs, "_TAIL", {})
    turns = []
    @contextmanager
    def turn(mb, **kw):
        turns.append(mb)
        yield True
    monkeypatch.setattr(background_turn, "allocation", turn)
    return turns


def sample(i, player="Café ⚽"):
    return {"player": {"key":str(i), "name":player}, "offer":{"offer_id":str(i), "platform":"fanduel"},
            "market":{"stat":"points","period":"full_game"}, "history":[{"key":"[}]],\"records\":[é"}],
            "notes":"end } ]"}


@pytest.mark.parametrize("ascii", [True, False])
def test_card_uses_original_byte_ranges_and_does_not_share_mutable_values(state, monkeypatch, ascii):
    rows = [sample(12), sample("11"), sample(25,"Ølóf")]
    doc = {"meta":{"records":[sample(11, "wrong")]}, "records":rows,"other":[sample(25,"wrong")]}
    source = [json.dumps(doc,ensure_ascii=ascii,indent=2).encode()]
    monkeypatch.setattr(wb, "board", lambda *a: (200, source[0]))
    def get(i):
        return wb.record_by_id(None, "nhl", "fanduel", str(i))
    hit = get(11)
    assert hit == (200, rows[1])
    hit[1]["player"]["name"] = "another caller"
    assert get(11) == (200, rows[1])
    assert get(25) == (200, rows[2])
    assert get(12) == (200, rows[0])
    assert get(9) == (200, None)
    held, offsets = wb._BY_ID["nhl", "fanduel"]
    assert held is source[0]
    for oid, (begin, end) in offsets.items():
        assert json.loads(held[begin:end]) == get(oid)[1]
    assert len(state) == 1
    source[0] = json.dumps({"records":[sample(11,"new")]}).encode()
    assert get(11) == (200, sample(11,"new"))
    assert get(12) == (200,None)
    assert len(state) == 2


def test_readers_share_the_first_scan_and_never_unpack_the_entire_book(state,monkeypatch):
    source = json.dumps({"records":[sample(i) for i in range(12)]}).encode()
    calls, barrier = [], threading.Barrier(8)
    def observe(body):
        calls.append(body is source)
        if body is source:
            time.sleep(.04)
        return json.loads(body)
    monkeypatch.setattr(wb, "json", SimpleNamespace(loads=observe, JSONDecoder=json.JSONDecoder,decoder=json.decoder))
    monkeypatch.setattr(wb, "board", lambda *a: (200, source))
    def read(i):
        barrier.wait(timeout=4)
        return wb.record_by_id(None,"nhl","fanduel",str(i))
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(read,range(8))) == [(200,sample(i)) for i in range(8)]
    assert calls == [False]*8 and len(state)==1


def test_pressure_never_publishes_an_empty_index(state,monkeypatch):
    source = json.dumps({"records":[sample(1)]}).encode()
    monkeypatch.setattr(wb, "board", lambda *a: (200,source))
    @contextmanager
    def pause(*a, **kw):
        yield False
    with monkeypatch.context() as m:
        m.setattr(background_turn,"allocation",pause)
        assert wb.record_by_id(None,"nhl","fanduel","1") == (503,None)
    assert not wb._BY_ID
    assert wb.record_by_id(None,"nhl","fanduel","1") == (200,sample(1))


def test_several_books_opening_share_one_tail_parse(state, monkeypatch):
    qs = [dict(sample(i), offer={"platform":p}) for i,p in enumerate(("fanduel","betrivers"))]
    part = b',' + json.dumps({"comparison_rows":qs}).encode()[1:-1]
    monkeypatch.setattr(card_books,"attached",lambda *a:part)
    calls, barrier = [], threading.Barrier(8)
    def read(body):
        calls.append(1)
        time.sleep(.03)
        return json.loads(body)
    monkeypatch.setattr(book_tabs,"json",SimpleNamespace(loads=read))
    def rows(i):
        barrier.wait(timeout=4)
        return book_tabs._rows(None,"nhl",{},qs[i%2]["offer"]["platform"],100)
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(rows,range(8)))==[[qs[i%2]] for i in range(8)]
    assert len(calls)==len(state)==1
    monkeypatch.setattr(card_books,"attached",lambda *a:False)
    assert book_tabs._rows(None,"nhl",{},"fanduel",101)==qs[:1]
    assert len(calls)==1
    assert book_tabs._rows(None,"nhl",{},"fanduel",101+card_books.STALE_S) is None

@pytest.mark.parametrize("empty", [None, b""])
def test_empty_publication_cannot_be_undone_by_a_busy_refresh(state, monkeypatch, empty):
    row = sample(1)
    part = b',' + json.dumps({"comparison_rows":[row]}).encode()[1:-1]
    monkeypatch.setattr(card_books,"_TAIL",{})
    monkeypatch.setattr(card_books,"line_of",lambda *args,**kw:row)
    monkeypatch.setattr(card_books,"_key",lambda r:1)
    def read(value, t):
        monkeypatch.setattr(card_books,"attached",lambda *a:value)
        return (book_tabs._rows(None,"nhl",{},"fanduel",t), list(card_books._comparison_lines(None,"nhl",{},t)))
    assert read(part, 100) == ([row],[(1,row)])
    assert read(False, 101) == ([row],[(1,row)])
    assert read(empty, 102) == ([],[])
    assert read(False, 103) == (None,[])
    assert "nhl" not in book_tabs._TAIL and "nhl" not in card_books._TAIL


def test_older_tails_cannot_reappear_after_a_budget_rejection(state, monkeypatch):
    part = b',' + json.dumps({"comparison_rows":[sample(1)]}).encode()[1:-1]
    assert book_tabs._book_rows("nhl","fanduel",part,100,60) == [sample(1)]
    @contextmanager
    def busy(*args,**kw):
        yield False
    monkeypatch.setattr(background_turn, "allocation", busy)
    assert book_tabs._book_rows("nhl","fanduel",b',"comparison_rows":[]',101,60) is None
    assert book_tabs._book_rows("nhl","fanduel",False,102,60) is None
