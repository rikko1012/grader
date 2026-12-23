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
        def shared(self, key, fn, ttl=None, stale=None):
            keys.append(key)
            return 200, b"{}"
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    wb.board(Srv(), "nba", "fanduel")
    monkeypatch.setenv("SCOUT_BOOK_TAB_OWN", "0")
    wb.board(Srv(), "nba", "fanduel")
    assert keys[0] != keys[1] and "own-off" in keys[1] and "own-off" not in keys[0]


# ------------------------------------------------------------------------------------------ books-3 / 4 / 5 / 9 / 11 / 12 (QA 2026-12-10)

def test_card_row_carries_the_books_own_read_and_seen_time():
    """books-4: a Sleeper / Dabble row on the card's Books and lines prints that tab's read and seen time, never a withheld chance"""
    import workspace_market_edge as wme
    r = {"offer": {"seen_at": "2026-12-10T01:00:00+00:00"}, "scout": {"side": "over", "p_side": 0.6123456, "grade": "B"}}
    assert wme._fact(r) == {"t": "2026-12-10T01:00:00+00:00", "sd": "over", "g": "B", "p": 0.6123}
    r["scout"]["shown"] = {"p_side": 0.58}                                           # pb-2: the printed chance
    assert wme._fact(r)["p"] == 0.58
    held = {"offer": {"seen_at": "x"}, "scout": {"side": None, "p_side": 0.61, "chance_withheld": True,
                                                  "hold": {"label": "Research estimate", "short": "Price too old"}}}
    assert wme._fact(held) == {"t": "x", "h": "Price too old"}                       # withheld: no chance leaves the server
    assert wme._fact({"offer": {}, "scout": {}}) == {}
    cap = {"offer": {"seen_at": "x"}, "scout": {"side": None, "grade": None, "p_side": 0.78, "hold": {"reason": wb.CAP_TEXT, "label": "Research estimate"}}}
    assert "p" not in wme._fact(cap) and wme._fact(cap)["h"] == "Research estimate"   # cap-3: the chance the tab does not print
    payout = {"offer": {"seen_at": "x"}, "scout": {"side": "over", "grade": None, "p_side": 0.66, "hold": {"short": "Payout too high"}}}
    assert "p" not in wme._fact(payout)                                              # dfs-1 payout hold keeps its side, no chance
    view = {"offer": {"seen_at": "x"}, "scout": {"side": None, "p_side": 0.55, "p_over": 0.55}}
    assert "p" not in wme._fact(view)                                                # view only: no side, no chance


def test_short_codes_match_the_board_pills():
    """books-11: the Compare cell names each book with its pill's code (BV, not BOV); unknown books keep the local map"""
    import book_providers as bp
    import workspace_market_edge as wme
    pv = bp.providers()
    for pid in ("bovada", "fanduel", "sleeper", "unibet_au"):
        if pid in pv and pv[pid].get("short"):
            assert wme._short(pid) == pv[pid]["short"], pid
    assert wme._short("bovada") == "BV"
    assert wme._short("oddsapi:fanduel") == pv["fanduel"]["short"]
    assert wme._short("kalshi") == "Kalshi" and wme._short("polymarket") == "Poly"


def test_graded_dfs_book_is_marked_graded(monkeypatch):
    """books-12: /me marks a graded DFS book (its DFS flag and poller on), so its pill is never labelled 'view only'"""
    import book_providers as bp
    import dfs_platforms
    monkeypatch.setattr(dfs_platforms, "on", lambda pid: pid == "sleeper")
    assert bp.public("sleeper").get("graded") is True
    assert "graded" not in bp.public("dabble")
    assert "graded" not in bp.public("fanduel")                                     # a sportsbook: never this key


def test_member_rules_are_plain_member_text():
    """books-9: the tab banner's rule text is written for members: no field names, file paths, links or 'does not document'"""
    import re
    import book_providers as bp
    seen = 0
    for pid, p in bp.providers().items():
        m = (p.get("rules") or {}).get("member")
        if not m:
            continue
        seen += 1
        for k, t in m.items():
            assert isinstance(t, str) and t.strip(), (pid, k)
            assert "does not document" not in t.lower() and not re.search(r"\b[a-z]+_[a-z_]+\b|\.py\b|\.json\b|https?://", t), (pid, k, t)
    assert seen >= 10


def test_book_lines_names_the_counts_it_kept(monkeypatch):
    """books-3: when a book's board is unreadable the last good count stands (transient-failure rule) and is named under "kept",
    so the hub keeps the pill but prints no number its tab cannot show"""
    import book_providers as bp
    import workspace_api as wa

    class Srv:
        def shared(self, key, fn, ttl=None, stale=None):      # rel-1210b: health-5 reads /book-lines with stale=
            return fn()
    monkeypatch.setattr(bp, "enabled_ids", lambda: ["sleeper"])
    monkeypatch.setattr(wb, "open_lines", lambda srv, sport, pid, now: None)
    monkeypatch.setattr(wa, "_BOOK_LINES_GOOD", {("sleeper", "cs2"): (7, time.time())})
    st, body = wa._book_lines(Srv(), ("cs2",))
    doc = json.loads(body)
    assert doc["books"] == {"sleeper": {"cs2": 7}} and doc["kept"] == {"sleeper": ["cs2"]}, doc
    monkeypatch.setattr(wb, "open_lines", lambda srv, sport, pid, now: 4)              # a fresh count: nothing kept
    doc = json.loads(wa._book_lines(Srv(), ("cs2",))[1])
    assert doc["books"] == {"sleeper": {"cs2": 4}} and "kept" not in doc


def test_draftkings_reference_line_without_odds_is_left_off(monkeypatch):
    """books-5: ESPN's DraftKings NFL lines came with no odds ('Odds not supplied' on every row): such a line is not listed, so a
    sport with none counts 0 and its pill hides; a line with reported odds is unchanged"""
    import workspace_draftkings as dk
    base = {'sport': 'nfl', 'event': {'id': 'nfl:espn:1', 'start_utc': dk.wb._iso(3000)},
            'player': {'id': 'nfl:player:espn:7', 'key': '7', 'name': 'Example'}, 'market': {'stat': 'pass_yds', 'period': 'full_game'},
            'offer': {'platform': 'underdog', 'platform_label': 'Underdog', 'line': 220.5, 'offer_id': 'ud'},
            'scout': {'grade': None, 'side': None, 'projection': 230}, 'history': {}}
    prop = {'player_id': '7', 'market': 'pass_yds', 'period': 'game', 'kind': 'line', 'line': 220.5, 'revision_id': 1,
            'seen_at': dk.wb._iso(900), 'reported_prices': []}
    doc = {'league': 'nfl', 'events': [{'id': 'espn:1', 'start_utc': dk.wb._iso(3000), 'reference_props': [prop]}]}
    monkeypatch.setattr(dk.wb, 'records', lambda *a: ([base], {}))
    monkeypatch.setattr(dk.workspace_game_books, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    st, d = dk.build(None, 'nfl', 1000)
    assert st == 200 and d['records'] == [] and d['coverage']['no_price'] == 1, d['coverage']
    prop['reported_prices'] = [None, "n/a"]                                              # nothing readable is no price either
    assert dk.build(None, 'nfl', 1000)[1]['records'] == []
    prop['reported_prices'] = [-115]                                                      # one reported price: listed as before
    assert len(dk.build(None, 'nfl', 1000)[1]['records']) == 1
