"""Signed-in research only. No external URLs, entries, or real accounts."""
from collections import Counter
import csv
from datetime import datetime
import io
from itertools import combinations
from zoneinfo import ZoneInfo

import pytest

from tests import test_dfs_export_1231_browser as exports
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_dfs_dk_1231 import row, sheet
from tests.test_dfs_export_1231_browser import local_member  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401


def twelve(now, **_):
    start = datetime.fromtimestamp(now + 7200, tz=ZoneInfo("America/New_York"))
    game = "DEN@MIN " + start.strftime("%m/%d/%Y %I:%M%p %Z")
    records, rows = [], []
    for i in range(12):
        name = f"Player {i + 1}"
        team, opp = ("DEN", "MIN") if i % 2 else ("MIN", "DEN")
        for offset, role, salary in ((200, "CPT", 10500), (300, "UTIL", 7000)):
            rows.append(row(offset+i, name, "PG", role, salary, team, game, "19"))
        for stat, mean in (("points", 30-i), ("rebounds", 4), ("assists", 6),
                           ("steals", 1), ("blocks", 1), ("turnovers", 4)):
            records.append(line(i+1, now, game="nba:espn:345", event__id_kind="canonical",
                                event__label="DEN @ MIN", player__role="PG",
                                player__team=team, player__opponent=opp, player__id=f"nba:player:espn:{700+i}",
                                stat=stat, period="full_game", ln=mean-.5, scout__projection=mean,
                                offer__revision="test-revision", offer__offer_id=f"ud-{i}-{stat}"))
    return board_of(records, board_at=stamp(now)), sheet(*rows).encode()


@pytest.fixture
def contest(monkeypatch, request):
    # Keep the same authenticated server and CSV import as single-lineup export.
    monkeypatch.setattr(exports, "fixture", twelve)
    return request.getfixturevalue("local_member")


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_roster_changes_exposure_and_both_research_downloads(contest, engine, width):
    p, _ = contest(engine, width)
    get = p.locator
    panel = get(".pgd-focus")
    count = get("[data-field=set-count]")
    selection = get("[data-field=set-view]")
    bars = get(".pgd-set-bar")
    seats = get("button.pgd-slot")
    solve = panel.locator("[data-desk=solve]")
    save = get("[data-desk=save-csv]")
    save_all = get("[data-desk=save-set]")

    def inspect():
        return seats.locator("strong").all_text_contents()

    def no_clipping():
        overflow = p.evaluate("""() => {
            const nodes = document.querySelectorAll(
              '.pgd-focus,.pgd-set-config,.pgd-set-header,.pgd-set-overview,.pgd-bar-list,.pgd-set-split,.pgd-set-bar');
            return [...nodes].filter(e => e.clientWidth && e.scrollWidth>e.clientWidth+2)
                    .map(e=>[e.className,e.clientWidth,e.scrollWidth]);
        }""")
        assert not overflow
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

    def download(button, suffix):
        with p.expect_download() as done:
            button.click()
        assert done.value.suggested_filename == f"prop-grader-nba-draftkings-research{suffix}.csv"
        content = done.value.path().read_bytes().decode("utf-8-sig")
        assert "test-revision" not in content
        data = list(csv.DictReader(io.StringIO(content)))
        for item in data:
            assert item["Purpose"] == "Research" and item["Basis"] == "Core 6/9 stats"
            player = int(item["Player"].split()[-1])-1
            assert int(item["Provider ID"]) == (200 if item["Slot"] == "CPT" else 300) + player
        return data

    if not count.is_visible():
        if get(".pgd-floating [data-desk=lineup]").is_visible():
            get(".pgd-floating [data-desk=lineup]").click()
        else:
            get("[data-desk=right-pane][data-key=lineup]:visible").first.click()
    assert count.input_value() == "1"
    solve.click()
    save.wait_for()
    assert len(inspect()) == 6 and not save_all.count()
    previous = inspect()
    posts = p.posts[:]
    count.select_option("3")
    assert not (save.count() or save_all.count() or selection.count())
    get("[data-field=set-unique]").select_option("2")
    get("[data-field=set-exposure]").select_option("70")
    assert "up to 2 of 3" in panel.inner_text()
    no_clipping()
    solve.click()
    selection.wait_for()
    assert selection.locator("option").count() == 3 and inspect() == previous
    builds = []
    for i in range(3):
        selection.select_option(str(i))
        assert f"Lineup {i+1} of 3" in panel.inner_text()
        builds.append(inspect())
        assert len(set(builds[-1])) == 6
    assert all(len(set(x)-set(y)) >= 2 for x, y in combinations(builds, 2))
    uses = Counter(name for lineup in builds for name in lineup)
    assert max(uses.values()) <= 2
    get(".pgd-set-overview summary").click()
    assert bars.count() == len(uses)
    for name, tally, chosen in bars.evaluate_all("""rows=>rows.map(r=>[
        r.querySelector('span').firstChild.nodeValue, r.querySelector('b').textContent,
        r.classList.contains('here')])"""):
        assert tally == f"{uses[name]}/3"
        assert chosen == (name in builds[-1])
    no_clipping()
    selected = download(save, "")
    assert [item["Player"] for item in selected] == builds[-1]
    whole = download(save_all, "-set")
    assert len(whole) == 18
    for n, expected in enumerate(builds, 1):
        lineup = [item for item in whole if item["Lineup"] == str(n)]
        assert [item["Player"] for item in lineup] == expected
        assert sum(int(item["Salary"]) for item in lineup) == 45500

    # With only 12 players, there can be two disjoint six-player rosters.
    get("[data-field=set-unique]").select_option("6")
    assert not save.count() and not save_all.count() and not selection.count()
    get("[data-field=set-exposure]").select_option("100")
    solve.click()
    selection.wait_for()
    assert selection.locator("option").count() == 2
    assert "2 of 3 lineups" in get(".pgd-set-overview").inner_text()
    get(".pgd-set-overview summary").click()
    assert bars.locator("b").all_text_contents() == ["1/2"] * 12
    assert len(download(save_all, "-set")) == 12
    count.select_option("1")
    assert not (selection.count() or save.count() or save_all.count())
    solve.click()
    save.wait_for()
    assert inspect() == previous
    assert p.posts == posts and not p.errors
