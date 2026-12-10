"""QA 2026-12-10 books fixes (owner: "all books are clearly showing ... a half-done app is unacceptable").

books-2 (bt-1210, SCOUT_BOOK_TAB_OWN default on): a sportsbook tab row reads the All board's own record of that book and line
(side, chance, letter, stake, holds), never the PrizePicks / Underdog base grade copied onto it; a quote the board has no record of
gets po-1204's price-age hold (same limit, text and label as the hub board). Flag 0 = main's tab exactly."""
import json
import time

import pytest

import workspace_books as wb
import workspace_sports as ws

NOW = 2_000_000_000.0


def _iso(t):
    return wb._iso(t)


def srec(platform, line, side="under", p=0.537, grade="C", hold=None, rid="r", seen=NOW - 60, price=(1.82, 1.93)):
    lab = {"prizepicks": "PrizePicks", "underdog": "Underdog", "fanduel": "FanDuel"}[platform]
    return {"sport": "nba", "key": f"nba.e1.embiid.points.full_game.{line}",
            "event": {"id": "e1", "label": "A at B", "teams": ["A", "B"], "start_utc": _iso(NOW + 100 * 3600), "lock_utc": _iso(NOW + 100 * 3600), "status": "scheduled"},
            "player": {"id": "p1", "key": "embiid", "name": "Joel Embiid", "team": "PHI", "opponent": "BOS"},
            "market": {"stat": "points", "stat_label": "Points", "period": "full_game", "period_label": "Game", "line_type": "standard"},
            "offer": {"platform": platform, "platform_label": lab, "offer_id": rid, "line": line, "seen_at": _iso(seen),
                      "over": {"offered": True, "price": price[0], "payout": price[0]}, "under": {"offered": True, "price": price[1], "payout": price[1]}},
            "scout": {"side": side if not hold else None, "p_side": p if not hold else None, "p_over": 1 - p, "p_under": p, "p_push": 0.0,
                      "projection": 22.1, "grade": grade if not hold else None, "units": 0.5 if grade and not hold else None,
                      "stake_reason": None, "hold": hold, "model_version": "M", "read_rev": "rr-" + rid},
            "history": {"l10": {"over": 4, "under": 6, "n": 10}}, "market_chance": None, "state": {"kind": "ok", "reason": None}}


def snap(pp, own=(), book_quotes=()):
    """A sports snapshot: one PrizePicks row (the base) carrying `book_quotes` in its books list, plus the book's own records."""
    x0 = {"e": "e1", "pkey": "embiid", "st": "points", "scope": "full_game", "l": pp["offer"]["line"], "variant": None,
          "rec": json.dumps(pp).encode(), "books": (list(book_quotes), [])}
    index, props = {("prizepicks", "pp1"): x0}, {("e1", "embiid", "points", "full_game"): [("prizepicks", "pp1")]}
    for i, r in enumerate(own):
        rid = f"fd{i}"
        index[("fanduel", rid)] = {"e": "e1", "pkey": "embiid", "st": "points", "scope": "full_game", "l": r["offer"]["line"],
                                   "variant": "main", "rec": json.dumps(r).encode(), "books": ([], [])}
        props[("e1", "embiid", "points", "full_game")].append(("fanduel", rid))
    return {"index": index, "props": props, "body": b"{}"}


@pytest.fixture
def built(monkeypatch):
    def run(recs, s, pid="fanduel"):
        monkeypatch.setattr(wb, "records", lambda srv, sport: (recs, s))
        monkeypatch.setattr(wb, "reader", lambda srv, sport, s_: None)
        st, doc = wb.build(object(), "nba", pid, now=NOW)
        assert st == 200
        return doc
    return run


def test_tab_row_reads_the_boards_own_record_of_that_book_and_line(built, monkeypatch):
    """Live 2026-12-10: Embiid points 23.5 FanDuel (1.82 / 1.93) was C Under 53.7% on the FanDuel tab and B Under 56.5% on the All
    board's own FanDuel row. The tab now prints the All board's FanDuel record: same side, chance, letter and stake."""
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    pp = srec("prizepicks", 23.5, p=0.537, grade="C", rid="pp1")
    fd = srec("fanduel", 23.5, p=0.565, grade="B", rid="fd-own")
    doc = built([pp, fd], snap(pp, own=[fd]))
    rows = doc["records"]
    assert len(rows) == 1
    r = rows[0]
    assert (r["scout"]["side"], r["scout"]["p_side"], r["scout"]["grade"], r["scout"]["units"]) == ("under", 0.565, "B", 0.5)
    assert r["extra"]["own_record"] is True and r["extra"]["line_chance"] is False
    assert r["offer"]["offer_id"].startswith("x-") and r["offer"]["slip"] is False       # the derived envelope: card + no slip unchanged
    assert doc["coverage"]["own_record"] == 1


def test_tab_row_keeps_the_boards_price_too_old_hold(built):
    """The All board held 206 NFL FanDuel lines as 'Price too old' while the tab showed letters on them: the hold is copied too."""
    pp = srec("prizepicks", 23.5, rid="pp1")
    hold = {"label": ws.HOLD_LABEL, "reason": ws.PRICE_AGE_TEXT, "short": "Price too old"}
    fd = srec("fanduel", 23.5, hold=hold, rid="fd-own", seen=NOW - 40 * 60)
    fd["scout"].update(p_over=None, p_under=None, chance_withheld=True)
    r = built([pp, fd], snap(pp, own=[fd]))["records"][0]
    assert r["scout"]["hold"]["short"] == "Price too old"
    assert r["scout"]["grade"] is None and r["scout"]["side"] is None and r["scout"]["p_side"] is None and r["scout"]["units"] is None


def test_quote_with_no_board_record_gets_the_po1204_age_hold(built):
    """A FanDuel quote the board's row cap left out (only in the PrizePicks row's books list), last seen 40 min ago: no side, letter,
    stake or chance, the hub board's own label and text; at 10 min it keeps the copied read as before."""
    pp = srec("prizepicks", 23.5, side="over", p=0.61, grade="B", rid="pp1")
    q = {"platform": "fanduel", "line": 23.5, "over": 1.82, "under": 1.93, "seen_at": _iso(NOW - 40 * 60), "variant": "main"}
    doc = built([pp], snap(pp, book_quotes=[q]))
    r = doc["records"][0]
    s = r["scout"]
    assert s["hold"] == {"label": ws.HOLD_LABEL, "reason": ws.PRICE_AGE_TEXT, "short": "Price too old"}
    assert (s["side"], s["grade"], s["units"], s["p_side"], s["p_over"], s["p_under"]) == (None,) * 6
    assert s["chance_withheld"] is True and s["projection"] == 22.1
    assert doc["coverage"]["price_old"] == 1
    fresh = dict(q, seen_at=_iso(NOW - 10 * 60))
    r2 = built([pp], snap(pp, book_quotes=[fresh]))["records"][0]
    assert r2["scout"]["hold"] is None and r2["scout"]["side"] == "over" and r2["scout"]["grade"] == "B"


def test_flag_off_is_mains_tab_exactly(built, monkeypatch):
    pp = srec("prizepicks", 23.5, p=0.537, grade="C", rid="pp1")
    fd = srec("fanduel", 23.5, p=0.565, grade="B", rid="fd-own")
    monkeypatch.setenv("SCOUT_BOOK_TAB_OWN", "0")
    r = built([pp, fd], snap(pp, own=[fd]))["records"][0]
    assert (r["scout"]["p_side"], r["scout"]["grade"]) == (0.537, "C") and "own_record" not in r["extra"]
    assert wb.PRICE_OLD_SHORT == ws.HOLD_SHORT["price_old"]


def test_rollback_builds_under_its_own_shared_key(monkeypatch):
    keys = []

    class Srv:
        def shared(self, key, fn, ttl=None):
            keys.append(key)
            return 200, b"{}"
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    wb.board(Srv(), "nba", "fanduel")
    monkeypatch.setenv("SCOUT_BOOK_TAB_OWN", "0")
    wb.board(Srv(), "nba", "fanduel")
    assert keys[0] != keys[1] and "own-off" in keys[1] and "own-off" not in keys[0]
