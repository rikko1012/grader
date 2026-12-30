"""Exercise All with empty sports that come back on a member refresh."""
import time
from collections import Counter

from tests import test_member_fetch_1226_browser as page
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_book_refresh_1228_browser import tab  # noqa: F401
from tests.test_upgrade_browser import browser, ctx, env  # noqa: F401


def test_all_only_prices_returning_sport_when_its_rows_arrive(ctx, env, monkeypatch):
    def initial(rows, sport, **kwargs):
        return board_of([] if sport in ("nfl", "nba") else rows, sport, **kwargs)

    monkeypatch.setattr(page, "board_of", initial)
    p, calls, pending, release = page.visit(ctx, env, monkeypatch, "all", {"board"})
    page.until(p, lambda: len(pending["board"]) >= 2)
    release("board")
    active = Counter(s for s in page.SPORTS if s not in ("nfl", "nba"))
    page.until(p, lambda: len(calls["market-edge"]) >= sum(active.values()))
    assert Counter(calls["board"]) == Counter(page.SPORTS)
    assert Counter(calls["market-edge"]) == active

    now = time.time()
    back = board_of([line(7, now, "nfl")], "nfl", board_at=stamp(now))
    p.route("**/api/upgrade/board?sport=nfl", lambda r: r.fulfill(content_type="application/json", body=back))
    p.locator("#u-hub .h-refresh").first.evaluate("el=>el.click()")
    expected = active + active + Counter(["nfl"])
    page.until(p, lambda: len(calls["market-edge"]) >= sum(expected.values()))
    assert Counter(calls["market-edge"]) == expected
    assert not p.errors


def test_extra_book_can_bring_the_only_available_rows_back_on_all(tab):
    tab("""window.edges=[];window.edgeIfStale=s=>edges.push(...s);
      R.boards={nba:{recs:new Map()},nhl:{recs:new Map()}};choose('a','all')""")
    tab("answer(0,board('only','nba'));answer(1,{...board('none','nhl'),records:[]})")
    assert tab("[ids(),edges]") == [["only"], ["nba"]]
