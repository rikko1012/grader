"""The admin page tells who graded a board, who waited for it and why an early card was not ready. Nothing else moves."""
import threading
import time

import card_ready as cr
import grade_every as ge


def test_a_full_grade_is_counted_by_its_thread(monkeypatch):
    monkeypatch.setattr(ge, "WHO", {})
    monkeypatch.setattr(ge, "WORK", {})
    monkeypatch.setattr(ge, "_make_now", lambda *a: time.sleep(.02) or b"{}")
    for name in ("cards-ready", "board-repair-nfl", "Thread-77 (process_request_thread)", "Thread-9 (process_request_thread)", "pool-3_12"):
        t = threading.Thread(target=ge._make, args=(("nfl", None), b"{}"), name=name)
        t.start(); t.join()
    ge._make(("nfl", "+"), b"{}")
    who = ge.state()["who"]["nfl"]
    assert {k: v["n"] for k, v in who.items()} == {"cards-ready": 1, "board-repair-nfl": 1, "member read": 2, "pool": 1}
    assert who["member read"]["clock_s"] >= .04


def test_thread_names_cannot_fill_the_page(monkeypatch):
    monkeypatch.setattr(ge, "WHO", {})
    for i in range(60):
        t = threading.Thread(target=ge.count_who, args=("nba", 1), name="t" + chr(65 + i % 26) + chr(65 + i // 26))
        t.start(); t.join()
    assert len(ge.WHO["nba"]) <= 41 and sum(r[0] for r in ge.WHO["nba"].values()) == 60


def test_waits_are_kept_by_fixed_words(monkeypatch):
    monkeypatch.setattr(cr, "_WAITED", {})
    cr.waited("nba", "member s- pinned identity", 2.0)
    cr.waited("nba", "member s- pinned identity", 3.04)
    assert cr.stats()["waited_for_board"] == {"nba: member s- pinned identity": [2, 5.0]}


def test_why_an_early_card_is_not_ready(monkeypatch):
    key, now = ("nba", "prizepicks", "s-1"), 1000.0
    store = {}
    monkeypatch.setattr(cr, "_STORE", store)
    monkeypatch.setattr(cr, "_WANT", {})
    monkeypatch.setattr(cr, "signature", lambda *k, now=None: ("new", "x"))
    assert cr._why_not_ready(key, now) == "never made"
    store[key] = {"at": 900.0, "life": 90, "until": None, "sig": "old"}
    assert cr._why_not_ready(key, now) == "too old"
    store[key]["at"] = 990.0
    assert cr._why_not_ready(key, now) == "row changed"
    store[key]["until"] = 999.0
    assert cr._why_not_ready(key, now) == "its clock ended"
    store[key]["until"] = None
    monkeypatch.setattr(cr, "signature", lambda *k, now=None: None)
    assert cr._why_not_ready(key, now) == "no board to compare"
