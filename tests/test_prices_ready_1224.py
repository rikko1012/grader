"""prices-ready-1224: the read of the whole moneyline log (over 40 s on the live disk after a restart) never holds a member's request."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import moneyline
import research_cache as cache
import research_cs2 as R

ROWS = [("hltv:7", "A", "B", .6), ("hltv:8", "C", "D", .4)]
WANT = {7: ("A", "B", .6), 8: ("C", "D", .4)}


@pytest.fixture
def log(monkeypatch, tmp_path):
    """The log's folder and a read that lasts until it is let go."""
    cache.clear()
    go, reads = threading.Event(), []

    def slow():
        reads.append(time.time())
        assert go.wait(20)
        return list(ROWS)
    monkeypatch.setattr(moneyline, "db_path", lambda: tmp_path / "ml_snapshots.db")
    monkeypatch.setattr(R, "PRICES_LOADER", None)
    monkeypatch.setattr(R, "_load_prices", slow)
    yield type("Log", (), {"go": go, "reads": reads, "file": tmp_path / R.PRICES_FILE})
    go.set()
    settle()
    cache.clear()


def settle():
    until = time.time() + 10
    while R._PRICES_BG[0] and time.time() < until:
        time.sleep(.01)
    assert not R._PRICES_BG[0]


def took(fn):
    t = time.time()
    return fn(), time.time() - t


def test_the_first_start_waits_a_moment_then_answers_without_prices(log):
    got, s = took(R.prices)
    assert got == {} and s < cache.WAIT + 1
    log.go.set()
    settle()
    assert R.prices() == WANT and len(log.reads) == 1 and json.loads(log.file.read_text())["rows"][0] == [7, "A", "B", .6]


@pytest.mark.parametrize("stamp", [{}, {"cutoff": "priced-rows-only"}])
def test_restart_cannot_serve_a_copy_with_the_previous_start_rule(log, stamp, monkeypatch):
    old = dict(model=moneyline.MODEL_VERSION, rows=[[7, "A", "B", .91]], **stamp)
    log.file.write_text(json.dumps(old))
    monkeypatch.setattr(cache, "WAIT", .05)
    assert R._prices_file() is None
    assert R.prices() == {}
    log.go.set()
    settle()
    assert R.prices() == R._prices_file() == WANT
    assert len(log.reads) == 1


def test_after_a_restart_the_saved_copy_answers_at_once(log):
    R._prices_file(WANT)
    got, s = took(R.prices)
    assert got == WANT and s < .5 and len(log.reads) <= 1          # the big read runs behind this answer
    log.go.set()
    settle()
    assert R.prices() == WANT and len(log.reads) == 1


def test_an_hour_later_the_old_copy_stands_in_while_one_read_runs(log, monkeypatch):
    log.go.set()
    R.prices()
    settle()
    cache.keep_old(("r1220-prices",), {1: ("X", "Y", .5)})          # the kept hour has passed
    log.go.clear()
    out = []
    crowd = [threading.Thread(target=lambda: out.append(took(R.prices))) for _ in range(60)]
    [t.start() for t in crowd]
    [t.join(5) for t in crowd]
    assert len(out) == 60 and all(g == {1: ("X", "Y", .5)} and s < 1 for g, s in out)
    log.go.set()
    settle()
    assert len(log.reads) == 2 and R.prices() == WANT


def test_a_failed_or_empty_read_keeps_the_copy(log, monkeypatch):
    R._prices_file(WANT)
    monkeypatch.setattr(R, "_load_prices", lambda: 1 / 0)
    R.prices()
    settle()
    assert R.prices() == WANT
    settle()
    cache.clear()
    monkeypatch.setattr(R, "_load_prices", list)
    R.prices()
    settle()
    assert json.loads(log.file.read_text())["rows"]


@pytest.mark.parametrize("text", ["", "{", "[]", '{"model":"other","rows":[]}', '{"rows":3}'])
def test_a_bad_copy_is_ignored(log, text):
    log.file.write_text(text)
    assert R._prices_file() is None
    log.go.set()


def test_a_copy_of_last_week_is_ignored(log, monkeypatch):
    R._prices_file(WANT)
    monkeypatch.setattr(R, "PRICES_FILE_H", -1)
    assert R._prices_file() is None
    log.go.set()


def test_the_switch_brings_the_waiting_read_back(log, monkeypatch):
    monkeypatch.setenv("SCOUT_PRICES_READY", "0")
    log.go.set()
    assert R.prices() == WANT and not log.file.exists()


@pytest.fixture
def similar(log, monkeypatch):
    """One proven player line, independent of whether the team price reader has finished."""
    import research_api as api
    import research_focus as focus
    import workspace_api as wa
    from tests.test_matchup_board_pair_1231 import GAME, PICK

    monkeypatch.setenv("SCOUT_PRICES_READY", "1")
    monkeypatch.setattr(api, "on", lambda: True)
    monkeypatch.setattr(wa, "_sport_q", lambda *a: "cs2")
    monkeypatch.setattr(focus, "_anchor_source", lambda *a: (PICK, {}, None))
    monkeypatch.setattr(focus, "_tag", lambda *a: {"player": "other"})
    monkeypatch.setattr(R, "opponent_rows", lambda _: {"series": [GAME]})
    monkeypatch.setattr(focus, "_picks", lambda *a, **kw: [PICK])
    monkeypatch.setattr(R, "time", SimpleNamespace(time=time.time, monotonic=time.monotonic,
                        sleep=lambda _: pytest.fail("Similar waited for the price scan")))
    kept = []

    def shared(key, fn, ttl, wait):
        response = fn()
        kept.append(response[2] if len(response) == 3 else ttl)
        return response[:2]

    srv = SimpleNamespace(shared=shared, studio_rate_ok=lambda *a, **k: True)
    h = SimpleNamespace(send=lambda status, body, **k: (status, body))
    q = dict(sport="cs2", book="underdog", tab="similar", id="xx", revision="1")

    def read():
        status, body = focus.get_focus(h, srv, q, "test", None, None)
        assert status == 200
        data = json.loads(body)["data"]
        row, = data["rows"]
        assert (row["value"], row["line"], row["projection"]) == (8, 12.5, 11.9)
        return data, kept[-1]

    return read


@pytest.mark.parametrize("rows, expected", [
    ([("hltv:123", "A Team", "B Team", .615)], .615),
    (ROWS, None),  # the completed archive contains only other matches
    ([], None),
])
def test_similar_only_retries_an_unfinished_price_read(similar, log, monkeypatch, rows, expected):
    log.file.write_text(json.dumps(dict(model=moneyline.MODEL_VERSION, rows=[[123, "A Team", "B Team", .91]])))
    wait = R._load_prices
    monkeypatch.setattr(R, "_load_prices", lambda: wait() and rows)
    partial, ttl = similar()
    assert ttl == 1 and partial["archive_pending"] and partial["rows"][0]["win_p"] is None
    assert similar() == (partial, 1)
    log.go.set()
    settle()
    complete, ttl = similar()
    assert len(log.reads) == 1 and ttl == 40 and "archive_pending" not in complete
    assert complete["rows"] == [dict(partial["rows"][0], win_p=expected)]


def test_similar_failed_price_read_and_verified_empty_override(similar, log, monkeypatch):
    def unavailable():
        raise OSError("temporarily unavailable")

    monkeypatch.setattr(R, "_load_prices", unavailable)
    partial, ttl = similar()
    settle()
    assert ttl == 1 and partial.pop("archive_pending") is True
    monkeypatch.setattr(R, "prices", lambda: {})
    assert similar() == (partial, 40)
