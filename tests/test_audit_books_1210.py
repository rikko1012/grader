"""audit-books-1210: the Sportsbooks page's coverage table reads two more keys from /api/upgrade/book-lines (no new route, no new
build): "feeds" (each book's feed state and last read time per sport, from the same shared book-board build the counts come from)
and "about" (the book's kind - sportsbook / pickem / reference - and the sports where its prices may enter Price check, from the
tools' own gates). Only this member's sports; the "books" / "kept" keys are unchanged. Hard Rock off = absent."""
import time

import pytest

import book_providers as bp
import workspace_api
import workspace_books as wb
from tests.test_phase4_books import _sleeper_cs2
from tests.test_workspace_api import env, get  # noqa: F401

FLAGS = ("SCOUT_BOOK_SLEEPER", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_ODDSAPI", "SCOUT_BOOK_HARDROCK",
         "SCOUT_BOOK_DRAFTKINGS", "SCOUT_BOOK_UNIBET_AU")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
    bp.reset()
    wb.reset()
    workspace_api._BOOK_LINES_GOOD.clear()
    workspace_api._BOOK_LINES_AT.clear()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()


def test_book_lines_names_each_books_feed_state_and_last_read(env, monkeypatch):
    import server
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}}, doc         # unchanged
    f = doc["feeds"]["sleeper"]["cs2"]
    assert f["state"] == "ok" and f["at"], f
    assert doc["about"]["sleeper"] == {"group": "pickem", "priced": []}
    bp.state("sleeper")["at"] = now - 3600                                     # stale feed: the state says so, the last read time stays
    server._RESULTS.clear()
    st, doc = get(env, "book-lines")
    assert doc["feeds"]["sleeper"]["cs2"]["state"] == "stale" and doc["feeds"]["sleeper"]["cs2"]["at"], doc
    assert doc["kept"] == {"sleeper": ["cs2"]}                                 # the kept count rule is unchanged


def test_failed_build_names_no_state_and_keeps_the_last_read_time(env, monkeypatch):
    import server
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, doc = get(env, "book-lines")
    at = doc["feeds"]["sleeper"]["cs2"]["at"]
    monkeypatch.setattr(wb, "records", lambda srv, sport: (None, None))      # board snapshot missing -> the book board is 503
    server._RESULTS.clear()
    st, doc = get(env, "book-lines")
    assert doc["feeds"]["sleeper"]["cs2"] == {"at": at}, doc                  # no state invented, never a 0


def test_about_reads_the_tools_own_gates():
    sp = ("cs2", "lol", "nba", "nfl")
    about = {pid: workspace_api._book_about(pid, p, sp) for pid, p in bp.providers().items()}
    assert about["draftkings"] == {"group": "reference", "priced": []}        # ESPN-reported, no side: never a price input
    assert about["fanduel"] == {"group": "sportsbook", "priced": ["nba", "nfl"]}
    assert about["betrivers"]["priced"] == ["nba", "nfl"]
    assert about["bovada"]["priced"] == ["nfl"]                               # its NBA sit-out rule was not read
    assert about["unibet_au"] == {"group": "sportsbook", "priced": []}        # NOT_FOR_US
    assert about["pointsbet_au"]["priced"] == []
    for pid in ("sleeper", "dabble", "splash", "epick", "hotstreak"):
        assert about[pid] == {"group": "pickem", "priced": []}, pid
    assert workspace_api._book_about("fanduel", bp.providers()["fanduel"], ("cs2", "lol"))["priced"] == []   # member sports only


def test_hard_rock_off_is_absent_from_me_and_book_lines(env, monkeypatch):
    import server
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, me = get(env, "me")
    assert "hardrockbet" not in [x["id"] for x in me["features"].get("extra_books") or []]
    st, doc = get(env, "book-lines")
    assert "hardrockbet" not in doc["about"] and "hardrockbet" not in doc["feeds"]
    monkeypatch.setenv("SCOUT_BOOK_HARDROCK", "1")
    server._RESULTS.clear()
    st, me = get(env, "me")
    assert "hardrockbet" in [x["id"] for x in me["features"].get("extra_books") or []]
