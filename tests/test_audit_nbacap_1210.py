"""audit-nbacap-1210 (live audit 2026-12-10 ~18:30Z: the NBA board API held 7,000 rows and left 7,261 book quotes out - BetRivers 403,
Bovada 2,554, FanDuel 305, Polymarket 3,331, Unibet 668).
  (a) the cut never drops a PrizePicks / Underdog row or a prop's primary line: a prop no pick'em app lists keeps one book main
      line; extra-book quotes and alternates leave first, and each book's main line goes before its rungs;
  (b) a sportsbook's own tab reads that book's left-out rows in bounded pages (book-board ?cursor=), each row exactly as a kept
      row reads (the board's own record of that line), never on the main board; the main board's size is unchanged;
  (c) the board and the tab state a plain count of loaded vs available lines."""
import json
import re
from pathlib import Path

import pytest

import workspace_books as wb
import workspace_sports as ws
from tests.test_boardfix_cap_1130 import _build, _docs, _graded, _market, _q, _upstream

ROOT = Path(__file__).resolve().parents[1]


class _Srv:
    def __init__(self):
        self.keys = []

    def shared(self, key, compute, ttl=None, **kw):
        self.keys.append(key)
        return compute()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("SCOUT_BOOK_BOVADA", "SCOUT_BOOK_FANDUEL"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    ws.reset()
    wb.reset()
    yield
    ws.reset()
    wb.reset()


def _with_bare(n_props=400, n_bare=60):
    """_docs plus props no pick'em app lists: a FanDuel and a Bovada main line, and 8 Bovada rungs, one of them lettered."""
    head, more = _docs(n_props=n_props)
    for j in range(n_bare):
        i = 10_000 + j
        line = 5.5 + j % 4
        qs = [_q("fanduel", line, f"b{i}"), _q("bovada", line + 1, f"b{i}")]
        qs += [_q("bovada", line - 4 + k, f"b{i}-{k}", "ladder_rung") for k in range(8)]
        _graded(qs[-1], "over", "A")                   # a lettered rung ranks above unlettered rows, never above a primary line
        head["markets"].append(_market(j % 4, i, "steals", qs))
    return head, more


def _tab(monkeypatch, sport="nba"):
    monkeypatch.setattr(wb, "snap", lambda srv, s: ws._SNAP[s])
    monkeypatch.setattr(wb, "reader", lambda srv, s, snap_: None)


def test_pickem_rows_and_every_primary_line_stay(monkeypatch):
    head, more = _with_bare()
    doc, snap = _build(monkeypatch, head, more, cap=2500)
    recs = doc["records"]
    plat = [r["offer"]["platform"] for r in recs]
    assert len(recs) == 2500 and plat.count("prizepicks") == 400 and plat.count("underdog") == 400
    bare = {(m["pid"], m["st"]) for m in head["markets"] if m["st"] == "steals"}
    kept = {}
    for r in recs:
        if r["market"]["stat"] == "steals":
            kept.setdefault((r["player"]["id"], "steals"), []).append(r)
    assert set(kept) == bare                                       # no prop left the board
    for rows in kept.values():
        assert any(r["market"]["line_type"] == "standard" for r in rows)   # its primary line is a book's main line
    assert doc["omitted"]["records"] == len(_upstream(head, more)) - 2500


def test_main_lines_before_alternates_of_the_same_book(monkeypatch):
    head, more = _docs(n_props=300)
    for i, m in enumerate(head["markets"]):                         # Bovada also lists a main line 2 away from the pick'em line
        m["q"].append(_q("bovada", m["q"][0]["l"] + 2, f"main{i}"))
    doc, _ = _build(monkeypatch, head, more, cap=2700)
    bov = {}
    for r in doc["records"]:
        if r["offer"]["platform"] == "bovada":
            bov.setdefault(r["player"]["id"], []).append(r["market"]["line_type"])
    assert bov and all("standard" in v for v in bov.values())       # the main line stays even where nearer rungs leave


def test_book_tab_pages_through_the_left_out_rows(monkeypatch):
    head, more = _with_bare()
    _build(monkeypatch, head, more, cap=2500)
    snap = ws._SNAP["nba"]
    assert "bovada" in snap["cut"] and "polymarket" not in snap["cut"]     # Polymarket has no book tab: counted on the board only
    _tab(monkeypatch)
    srv = _Srv()
    st, doc = wb.build(srv, "nba", "bovada")
    assert st == 200 and doc["cut"]["loaded"] == len(doc["records"]) and doc["cut"]["next"] == 0
    total = doc["cut"]["available"]
    upstream_bov = {(m["pid"], q["l"]) for d in (head, more) for m in d["markets"] for q in m["q"] if q["p"] == "bovada"}
    assert total == len(upstream_bov)                              # every Bovada line is reachable from the tab
    got, ids, cur, pages = list(doc["records"]), {r["offer"]["offer_id"] for r in doc["records"]}, 0, 0
    while cur is not None:
        st, body = wb.cut_page(srv, "nba", "bovada", cur)
        assert st == 200
        pg = json.loads(body)
        assert len(pg["records"]) <= wb.CUT_PAGE
        for r in pg["records"]:
            assert r["offer"]["platform"] == "bovada" and r["offer"]["offer_id"].startswith("x-") and r["offer"]["offer_id"] not in ids
            assert r["extra"]["own_record"] is True and r["offer"]["slip"] is False
            ids.add(r["offer"]["offer_id"])
        got += pg["records"]
        assert doc["cut"]["loaded"] + pg["cut"]["available_cut"] == total
        cur, pages = pg["cut"]["next"], pages + 1
    assert len(got) == total and pages == -(-(total - doc["cut"]["loaded"]) // wb.CUT_PAGE)
    assert {(r["player"]["id"], r["offer"]["line"]) for r in got} == upstream_bov
    # a lettered left-out rung reads as the board's own record of that line (letter, side) on the tab
    lettered = [r for r in got if r["scout"].get("grade") == "A"]
    assert lettered and all(r["scout"]["side"] == "over" for r in lettered)
    # a card opened from a paged row finds it (line_doc -> record_by_id)
    paged = next(r for r in got if r["offer"]["offer_id"] not in {x["offer"]["offer_id"] for x in doc["records"]})
    monkeypatch.setattr(wb, "board", lambda srv_, s, pid: (200, json.dumps(doc).encode()))
    st, rec = wb.record_by_id(srv, "nba", "bovada", paged["offer"]["offer_id"])
    assert st == 200 and rec["offer"]["offer_id"] == paged["offer"]["offer_id"] and rec["offer"]["line"] == paged["offer"]["line"]


def test_under_the_cap_no_cut(monkeypatch):
    head, more = _docs(n_props=60)
    _build(monkeypatch, head, more, cap=6000)
    assert ws._SNAP["nba"]["cut"] is None
    _tab(monkeypatch)
    st, doc = wb.build(_Srv(), "nba", "bovada")
    assert st == 200 and "cut" not in doc
    st, body = wb.cut_page(_Srv(), "nba", "bovada", 0)
    assert st == 200 and json.loads(body)["records"] == [] and json.loads(body)["cut"]["next"] is None


def test_memory_and_payload(monkeypatch):
    """The main board stays at the cap (same body size as before); the left-out rows are held compressed, a few hundred bytes each."""
    n = ws.MAX_RECORDS // 17 + 400                                 # ~14,000 quotes, as the audited slate
    head, more = _docs(n_props=n)
    doc, snap = _build(monkeypatch, head, more)
    assert len(doc["records"]) == ws.MAX_RECORDS
    held = sum(len(b) for b, _ in snap["cut"].values())
    rows = sum(c for _, c in snap["cut"].values())
    assert rows == doc["omitted"]["by_platform"]["bovada"]
    assert held / rows < 400, held / rows
    monkeypatch.setattr(ws, "cut_platform_ok", lambda: (lambda p: False))
    _, snap_off = _build(monkeypatch, head, more)
    assert snap_off["cut"] is None and snap_off["body"] == snap["body"]     # the board body never carries the left-out rows


def test_route_cursor_is_bounded():
    src = (ROOT / "workspace_api.py").read_text(encoding="utf-8")
    assert 'cur.isdigit() or len(cur) > 6' in src and "workspace_books.cut_page(srv, sport, pid, int(cur))" in src


def test_member_wording():
    js = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    i = js.index("function cutNote()")
    note = js[i:js.index("function extraOffer(", i)]
    assert "lines loaded" in note and "Load more lines" in note
    for bad in ("hit rate", "beta", "coming soon", "unconfirmed", "may ", "might", "approximately", "about "):
        assert bad not in note.lower(), bad
    assert "cutNote()+heldSports" in js and "'extra-more'(){loadExtraMore();}" in js
    assert re.search(r"omitted: doc\.omitted \|\| null", (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8"))
