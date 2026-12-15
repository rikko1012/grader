"""NBA/NFL price feed delivery. Synthetic events, real market rules, no network."""

import copy
import json
from types import SimpleNamespace

import pytest

import workspace_books as wb
import workspace_markets as wm
import workspace_sports as sports
from tests.test_phase4_markets import iso, rec

NOW = 1797333700
GAME = "nba:espn:401910115"
PID = "nba:player:espn:5104157"
KEY = sports._norm(PID)


def row(over=2.20, under=1.78, line=22.5, pid=PID, stat="points", scope="full_game"):
    return [pid, stat, scope, line, over, under, "main"]


def group(book="fanduel", rows=None, age=14, complete=True, game=GAME):
    return {
        "book": book,
        "event": game,
        "at": iso(NOW - age),
        "complete": complete,
        "rows": [row()] if rows is None else rows,
    }


def board(age=1340):
    r = rec(22.5, pkey=KEY, eid=GAME)
    r["player"]["id"] = PID
    r["event"]["start_utc"] = iso(NOW + 1200)
    prices = [
        {
            "platform": b,
            "line": 22.5,
            "seen_at": iso(NOW - age),
            "variant": "main",
            "over": 1.9,
            "under": 1.89,
        }
        for b in ("fanduel", "betrivers")
    ]
    x = {
        "e": GAME,
        "pid": PID,
        "pkey": KEY,
        "st": "points",
        "scope": "full_game",
        "p": "underdog",
        "rec": json.dumps(r),
        "start": r["event"]["start_utc"],
        "started": False,
        "books": (prices, []),
    }
    return {
        "body": json.dumps({"records": [r]}),
        "index": {("underdog", "u"): x},
        "props": {(GAME, KEY, "points", "full_game"): [("underdog", "u")]},
    }


@pytest.fixture
def fixture(monkeypatch):
    srv = SimpleNamespace()
    calls = []
    source = {
        "version": "live-1",
        "league": "nba",
        "groups": [group(), group("betrivers", [row(1.86, 1.99)])],
    }
    s = board()

    def feed(app, path, query, **options):
        assert app is srv
        calls.append((path, query, options))
        return copy.deepcopy(source), "sample"

    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")
    monkeypatch.setattr(sports, "call", feed)
    monkeypatch.setattr(wb, "records", lambda app, lg: ([], s))
    monkeypatch.setattr(wm, "direct_pickem", lambda: ())
    monkeypatch.setattr(wm, "model_released", lambda *a: False)
    return srv, source, s, calls


def test_light_prices_reach_arb_and_expire_at_original_time(fixture):
    app, _source, s, calls = fixture
    before = copy.deepcopy(s)
    fresh = wm.sheet(app, "nba", NOW)
    assert fresh["arb_window"] == {"lines": 1, "met": 1, "limit_s": 300, "freshest_s": 14, "median_s": 14}
    assert [leg["odds"] for leg in fresh["arbitrage"][0]["legs"]] == [2.20, 1.99]
    for _ in range(4):
        assert wm.sheet(app, "nba", NOW + 2)["arb_window"]["freshest_s"] == 16
    assert len(calls) == 1 and calls[0][:2] == ("/api/sports/board", {"league": "nba", "part": "prices"})
    assert not wm.sheet(app, "nba", NOW + 287)["arbitrage"]
    assert s == before


def test_disable_or_legacy_server_uses_original_age(fixture, monkeypatch):
    app, _doc, _s, calls = fixture
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "0")
    assert wm.sheet(app, "nba", NOW)["arb_window"]["freshest_s"] == 1340
    assert not calls
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")

    def down(*args, **kwargs):
        raise sports.Down("upgrade in progress")

    monkeypatch.setattr(sports, "call", down)
    assert wm.sheet(app, "nba", NOW)["arb_window"]["freshest_s"] == 1340
    assert sports._hold("/api/sports/board", {"league": "nba", "part": "prices"}) is not sports._BREAK


@pytest.mark.parametrize(
    "change",
    [
        group(rows=[]),
        group(rows=[], complete=False),
        group(rows=[row(), row(1.71)]),
        group(rows=[row(over=None)]),
        group(rows=[row(pid=PID + "1")]),
        group(rows=[row(stat="assists")]),
        group(rows=[row(scope="regulation")]),
        group(rows=[row(line=23.5)]),
        group(rows=[row(over=True)]),
        group(rows=[row(over=float("inf"))]),
        group(rows=[row(over="2.2")]),
        group(rows=[row() + ["extra"]]),
        group(rows=[row(), row(None, None)]),
        group(rows=[row(), row(True)]),
        group(rows=[row(), row("2.2")]),
    ],
)
def test_replacement_never_splices_a_side_or_inherits_withdrawn_entry(fixture, change):
    app, doc, _s, _ = fixture
    doc["groups"][0] = change
    fresh = wm.groups(app, "nba", NOW)
    base = fresh[(GAME, KEY, "points", "game", 22.5)]
    assert not any(q["book"] == "fanduel" and q["over"] for q in base["quotes"])
    assert not wm.sheet(app, "nba", NOW)["arbitrage"]


@pytest.mark.parametrize(
    "bad",
    [
        group(game=GAME + "0"),
        group(age=-1),
        group(age=1400),
        group(book="underdog"),
        group(game="nfl:espn:401910115"),
    ],
)
def test_future_foreign_or_older_cannot_replace_fanduel(fixture, bad):
    app, doc, _s, _ = fixture
    doc["groups"][0] = bad
    assert wm.sheet(app, "nba", NOW)["arb_window"]["freshest_s"] == 1340


def test_partial_and_304_do_not_revive_a_withdrawn_price(fixture, monkeypatch):
    app, doc, s, _calls = fixture
    s.update(board(age=30))
    doc["groups"][0] = group(complete=False, rows=[])
    assert wm.sheet(app, "nba", NOW)["arb_window"]["lines"] == 0
    monkeypatch.setattr(sports, "call", lambda *args, **kw: (sports._NOT_MODIFIED, "sample"))
    assert wm.sheet(app, "nba", NOW + 45)["arb_window"]["lines"] == 0
    monkeypatch.setattr(sports, "call", lambda *args, **kw: (None, None))
    assert wm.sheet(app, "nba", NOW + 90)["arb_window"]["lines"] == 0


def test_never_give_an_unseen_offer_a_prior_model_verdict(fixture, monkeypatch):
    app, _doc, s, _calls = fixture
    monkeypatch.setattr(wm, "model_released", lambda *a: True)
    assert not wm.sheet(app, "nba", NOW)["ev_model"]
    assert not wm.sheet(app, "nba", NOW)["ev"]
    assert wb.book_quotes(s)[0][0][1]["over"] == 1.9


def test_started_event_cannot_go_back_in(fixture):
    app, _doc, s, _calls = fixture
    s["index"][("underdog", "u")]["started"] = True
    assert not wm.sheet(app, "nba", NOW)["arbitrage"]


def test_board_already_moved_to_another_number(fixture):
    app, _doc, s, _calls = fixture
    x = next(iter(s["index"].values()))
    x["books"][0][0].update(seen_at=iso(NOW - 3), line=23.5)
    result = wm.sheet(app, "nba", NOW)
    assert not result["arbitrage"] and result["arb_window"]["lines"] == 0


def test_late_request_cannot_restore_withdrawn_on_early_or_next_read(fixture):
    app, doc, _s, calls = fixture
    doc["groups"][0] = group(rows=[], age=0)
    assert not wm.sheet(app, "nba", NOW)["arbitrage"]
    doc["groups"][0] = group(age=2)
    assert not wm.sheet(app, "nba", NOW - 1)["arbitrage"]
    assert not wm.sheet(app, "nba", NOW + 1)["arbitrage"]
    assert len(calls) == 1


def test_future_group_does_not_suppress_a_later_withdrawal(fixture, monkeypatch):
    app, doc, _s, _calls = fixture
    doc["groups"][0] = group(rows=[], age=-1)
    assert wm.sheet(app, "nba", NOW)["arb_window"]["met"] == 0

    def read(app, path, query, **options):
        if options.get("etag"):
            return sports._NOT_MODIFIED, "sample"
        return doc, "sample"

    monkeypatch.setattr(sports, "call", read)
    assert wm.sheet(app, "nba", NOW + 40)["arb_window"]["lines"] == 0


def test_pickem_prices_refresh_on_board_with_unchanged_identifier(fixture, monkeypatch):
    import workspace_ev as we

    app, doc, s, _calls = fixture
    x = next(iter(s["index"].values()))
    r = json.loads(x["rec"])
    r["offer"].update(offer_id="u", over={"offered": True}, under={"offered": True})
    monkeypatch.setattr(wb, "records", lambda app, lg: ([r], s) if lg == "nba" else (None, None))
    monkeypatch.setattr(we, "_LEGS", {})
    monkeypatch.setattr(we.time, "time", lambda: NOW)
    before, legs = we._legs(app)
    assert len(legs) == 2
    quotes = we.quotes_of(legs[0]["book_rows"], "nba")
    assert {q.book for q in quotes} == {"fanduel", "betrivers"}
    assert all(q.observed_at == NOW - 14 for q in quotes)
    doc["groups"][0] = group(rows=[], age=-1)
    monkeypatch.setattr(we.time, "time", lambda: NOW + we.TTL + 45)
    after, legs = we._legs(app)
    assert {q.book for q in we.quotes_of(legs[0]["book_rows"], "nba")} == {"betrivers"}
    assert before != after


def test_shared_draft_recheck_rejects_withdrawal_before_full_ttl(fixture, monkeypatch):
    from workspace_price_slips import DraftRefused, draft

    app, doc, s, _calls = fixture
    # A slow member may still have the original shared sheet in a second tab.
    saved = {}

    def cached(key, compute, ttl):
        if key not in saved:
            saved[key] = compute()
        return saved[key]

    app.shared = cached
    monkeypatch.setattr(wb, "records", lambda app, lg: ([], s) if lg == "nba" else (None, None))
    monkeypatch.setattr(wm, "_log", lambda doc: None)
    monkeypatch.setattr(wm.time, "time", lambda: NOW)

    def cut():
        return wm.for_member(wm.shared(app)[1], {"nba": True})

    before = cut()
    pair = before["sports"]["nba"]["arbitrage"][0]
    expected = [[leg[k] for k in ("book", "side", "odds")] for leg in pair["legs"]]
    books = ",".join(leg["book"] for leg in pair["legs"])
    assert len(draft(before, "arb", pair["leg_id"], books, 100, now=NOW, expected=expected)["slips"]) == 2
    monkeypatch.setattr(wm.time, "time", lambda: NOW + 16)
    doc["groups"][0] = group(rows=[], age=-2)
    with pytest.raises(DraftRefused):
        draft(cut(), "arb", pair["leg_id"], books, 100, now=NOW + 16, expected=expected)
    assert len(saved) == 2


def test_reader_does_not_multiply_fetches_with_members(fixture):
    from concurrent.futures import ThreadPoolExecutor

    from workspace_live_prices import active

    app, _doc, _s, calls = fixture
    with ThreadPoolExecutor(max_workers=16) as pool:
        sizes = list(pool.map(lambda i: len(active(app, "nba", NOW)), range(700)))
    assert sizes == [2] * 700 and len(calls) == 1
