"""A generated slip must retire a stake on its own, on the phone's running clock."""
import time

import pytest

from tests.test_app_native_1223_browser import phone, webkit  # noqa: F401
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import OWN, get, put, rows
from tests.test_gen_board_letters_1224_browser import nba  # noqa: F401
from tests.test_gen_sports_1223_browser import build, tick
from tests.test_upgrade_browser import env as page_env  # noqa: F401


@pytest.mark.parametrize("donor", [False, True], ids=["board", "donor"])
def test_generated_stake_retires_without_a_visibility_event(phone, nba, monkeypatch, donor):
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "0" if donor else "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1" if donor else "0")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    if donor:
        for flag in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_SELECTION_PRICE"):
            monkeypatch.setenv(flag, "1")
        board = rows(8, own=8)
        for market in board[0]:
            ud, _ = market["q"]
            ud["x"]["pl"] = .69
            board[2][ud["f"]].update(po=.69, pu=.31)
    else:
        board = rows(8, x=dict(OWN, pl=.72, ga="ga-1"))
    put(nba, board)
    doc, view = nba.sports.boards["nba"]
    for market in doc["markets"]:
        view["rows"][market["k"]] = {"lines": {"7.5": [7, 3, 0, 10, 4, 1, 0, 5]}, "played": 10}
    status, data = get(nba, "board?sport=nba")
    assert status == 200 and data["records"]

    # Start once on the first local delivery, excluding WebKit startup. Repeated
    # board reads retain the same deadline. The quote itself stays open.
    end = None

    def offer(route):
        nonlocal end
        if end is None:
            end = int(time.time()) + 12
            field = "donor_until" if donor else "stake_until"
            for row in data["records"]:
                if donor and row["offer"]["platform"] != "underdog":
                    continue
                scout = row["scout"]
                assert scout[field] > end and scout["units"] == 1
                if donor:
                    assert scout["p_side"] == .72 and "stake_basis" not in scout
                else:
                    assert scout["stake_basis"] == "board" and scout["units_model"] == 0
                scout[field] = end
        route.fulfill(json=data)

    def setup(page):
        page.route("**/api/upgrade/board?sport=nba*", offer)

    page = phone("/#/slips?tab=build", w=320, setup=setup, wait='.sb-seg[data-for="hub-generation-book"]')
    tick(page, "nba")
    if donor:
        page.locator('.sb-seg[data-for="hub-generation-book"] [data-v="underdog"]').first.tap()
    status = build(page)
    assert "slips generated and rechecked" in status, status
    assert end
    # Only observe DOM changes. No fake clocks, calls into the renderer, taps or
    # visibility events after generation. Observe the container, as the app
    # replaces the entire card when a source or allocation expires.
    before, after = page.locator("#hub-generated").evaluate("""(box, due) => new Promise(resolve => {
      function read() {
        const card = box.querySelector('.h-generated-card');
        const picks = [...(card?.querySelectorAll('li') || [])];
        return {wall: Date.now(), tick: performance.now(), now: window.scoutNow(), hidden: document.hidden,
                picks: picks.length, positive: picks.filter(p => p.textContent.includes('1U')).length,
                stakes: picks.filter(p => p.querySelector('.h-gen-stake')).length,
                shared: picks.filter(p => p.textContent.includes('72.0%')).length};
      }
      const first = read();
      const observer = new MutationObserver(() => {
        const current = read();
        if (current.picks === 2 && current.stakes === 0) finish(current);
      });
      function finish(current) {
        observer.disconnect();
        clearTimeout(stop);
        resolve([first, current]);
      }
      const stop = setTimeout(() => finish(read()), Math.max(1, due - first.now + 2000));
      observer.observe(box, {subtree:true, childList:true, characterData:true});
    })""", end * 1000, timeout=20000)
    print("Generated slip clock", end * 1000, before, after)
    assert before["now"] < end * 1000 and before["picks"] == before["stakes"] == before["positive"] == 2
    assert not before["hidden"] and not after["hidden"]
    assert after["wall"] > before["wall"] and after["tick"] > before["tick"]
    assert end * 1000 <= after["now"] <= end * 1000 + 1000
    assert after["picks"] == 2 and after["positive"] == after["stakes"] == 0
    if donor:
        assert before["shared"] == 2 and after["shared"] == 0
    assert not page.errors
