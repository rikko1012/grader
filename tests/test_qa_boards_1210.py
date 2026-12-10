"""qa-boards-1210 unit tests (display data only: no grade, chance, side, stake or selection change).

boards-3: /book-lines names a kept last good count (the feed is stale / failing now) so the hub never shows a count for a tab it cannot
fill; the count itself still stands (transient-failure rule)."""
import time

import pytest

import book_providers as bp
import workspace_books as wb
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    wb.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()


def test_book_lines_names_a_kept_count(env, monkeypatch):  # noqa: F811
    """The route: a stale feed's last good count still stands (transient-failure rule) and is named under 'kept'; a fresh read is not."""
    import server
    import workspace_api
    from tests.test_phase4_books import _sleeper_cs2
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    workspace_api._BOOK_LINES_GOOD.clear()
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and "kept" not in doc, doc
    bp.state("sleeper")["at"] = now - 3600
    server._RESULTS.clear()
    st, doc = get(env, "book-lines")
    assert st == 200 and doc["books"] == {"sleeper": {"cs2": 1}} and doc["kept"] == {"sleeper": ["cs2"]}, doc
