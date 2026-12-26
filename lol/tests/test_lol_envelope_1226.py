"""An error page or incomplete result must not become a successful offer withdrawal."""
import json
from pathlib import Path

import pytest
from lol.center import markets, store


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    from lol.center import portraits
    monkeypatch.setattr(portraits, "remember_pp", lambda *_: None)
    conn = store.connect()
    yield conn
    conn.close()


def feed(con, book, body, status=200):
    return markets.poll(con, book, fetcher=lambda _: (status, json.dumps(body).encode()))


@pytest.mark.parametrize("book,field", [("prizepicks", "data"), ("underdog", "over_under_lines")])
def test_broken_or_failed_answer_never_counts_as_empty(con, book, field):
    fixture = Path(markets.__file__).parents[1] / "tests" / "fixtures" / f"{book}_lol_2026-10-17.json"
    body = json.loads(fixture.read_bytes())
    assert feed(con, book, body)["ok"]
    initial = [tuple(r) for r in con.execute("SELECT market_key,open,last_seen FROM market_state")]
    assert initial and all(r[1] for r in initial)
    bad = [{}, {field: None}, {field: {}}, {field: [{}]}, {field: [], "errors": ["wait"]},
           {field: [], "error": "unavailable"}, {field: body[field][:1] * 2},
           {field: [body[field][0]]}]
    bad += [{field: [], "links": {"next": "page_2"}}, {field: [], "meta": {"total_pages": 2}},
            {field: [], "meta": {"current_page": 2}}, {field: [], "meta": {"total_count": 4}},
            {field: [], "partial": True}, {field: [], "pagination": {"truncated": True}},
            {field: [], "meta": {"pagination": {"has_more": True}}}]
    for b in bad:
        assert not feed(con, book, b)["ok"]
    assert not feed(con, book, {field: []}, 503)["ok"]
    assert [tuple(r) for r in con.execute("SELECT market_key,open,last_seen FROM market_state")] == initial
    assert store.get_meta(con, f"empty_polls:{book}", 0) == 0
    assert con.execute("SELECT COUNT(*) FROM market_polls WHERE ok = 1").fetchone()[0] == 1
    for _ in range(2):
        assert feed(con, book, {field: []})["ok"]
    assert con.execute("SELECT COUNT(*) FROM market_state WHERE open = 1").fetchone()[0] == 0
