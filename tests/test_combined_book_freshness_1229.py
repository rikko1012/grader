"""The NFL tab held 132 current BetRivers offers when its older group said stale."""
import pytest

import book_tabs
import card_books
import workspace_books as wb

NOW = 1_798_507_400


def render(monkeypatch, sport="nfl", pid="betrivers", primary=None, *, extra=-22, end=30, disabled=False):
    def row(dt, key):
        side = {"offered": True, "price": 1.89}
        return {"event": {"id": "e", "start_utc": wb._iso(NOW + 2400)},
                "player": {"key": "p", "name": "Player"},
                "market": {"stat": key, "period": "full_game"},
                "sport": sport, "extra": {"same_line_as": None},
                "offer": {"platform": pid, "offer_id": key, "line": 1.5, "over": side, "under": side,
                          "seen_at": wb._iso(NOW + dt), "expires_at": wb._iso(NOW + end)}}

    monkeypatch.setattr(book_tabs.all_props, "on", lambda: not disabled)
    monkeypatch.setattr(wb, "_LINES", {})
    monkeypatch.setattr(book_tabs, "_GAMES", {})
    monkeypatch.setattr(wb, "reader", lambda *a: None)
    monkeypatch.setattr(wb, "own_on", lambda: False)
    quotes = [] if primary is None else [(("k",), {"seen_at": wb._iso(NOW + primary)}, {})]
    monkeypatch.setattr(wb, "display_book_quotes", lambda *a: (quotes, {}))
    monkeypatch.setattr(wb, "_recs_of", lambda *a: [row(primary, "main")])
    monkeypatch.setattr(wb, "_quote_row", lambda *a: row(primary, "main"))
    monkeypatch.setattr(card_books, "counts", lambda *a: {})
    monkeypatch.setattr(book_tabs, "_rows", lambda *a: [row(extra, "extra")])
    # Keep the real book_tabs.build time, lock, matching, aggregation and expiry checks.
    extra_row = row(extra, "extra")
    monkeypatch.setattr(wb, "records", lambda *a: ([extra_row], {}))
    monkeypatch.setattr(wb, "derive", lambda *a, **kw: extra_row)
    status, doc = wb.build(object(), sport, pid, now=NOW)
    assert status == 200
    body = b"published"
    wb._note_lines(sport, pid, body, doc)
    monkeypatch.setattr(wb, "board", lambda *a: (200, body))
    return doc


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("pid", ["betrivers", "unibet_au", "fanduel", "bovada"])
@pytest.mark.parametrize("main", [None, -129600, -68, -10])
def test_picker_uses_both_groups_without_extending_any_price(monkeypatch, sport, pid, main):
    d = render(monkeypatch, sport, pid, main)
    expected = wb._iso(NOW + max(main or -129600, -22))
    assert d["feed"]["state"] == "ok"
    assert wb.feed_note(sport, pid) == ("ok", expected)
    n = 2 if main in (-68, -10) else 1
    assert len(d["records"]) == wb.open_lines(None, sport, pid, NOW) == n
    assert d["coverage"]["stale"] == int(main == -129600)
    assert wb.open_lines(None, sport, pid, NOW + 30) == 0


@pytest.mark.parametrize("extra,end,disabled", [(-50, 0, False), (1, 2400, False), (-5, 600, True)])
def test_expired_future_and_disabled_do_not_clear_stale(monkeypatch, extra, end, disabled):
    d = render(monkeypatch, primary=-129600, extra=extra, end=end, disabled=disabled)
    assert d["feed"]["state"] == "stale" and d["feed"]["at"] == wb._iso(NOW - 129600)
    assert d["coverage"]["stale"] == (1 if disabled else 2)
    assert d["records"] == []
    assert wb.open_lines(None, "nfl", "betrivers", NOW) is None


def test_future_main_cannot_override_valid_oldest_deadline(monkeypatch):
    d = render(monkeypatch, primary=180)
    assert d["feed"]["at"] == wb._iso(NOW - 22)
    assert [r["offer"]["offer_id"] for r in d["records"]] == ["extra"]


@pytest.mark.parametrize("at", [NOW, NOW + 1, None, True, float("nan")])
def test_pagination_cannot_restore_unknown_or_future_quotes(monkeypatch, at):
    import workspace_sports as ws
    pid = "betrivers"
    provider = wb.bp.providers()[pid]
    platform = provider["platforms"][0]
    snap = {"cut": {platform: True}, "props": {("e", ws._norm("p"), "pts", "full_game"): [{}]}}
    raw = [({}, {"e": "e", "pid": "p", "st": "pts"}, {"l": 1.5, "t": at})]
    monkeypatch.setattr(ws, "cut_rows", lambda *a: (raw, {}))
    assert len(wb._cut_eligible(snap, pid, provider, NOW, set())) == int(at == NOW)
