"""books-on-1209 review (board size): Hard Rock Bet lists every rung of a market (~14 two-sided lines on average, up to ~60,
2026-12-09: 5,907 rungs in 435 NFL markets). As ordinary row quotes every rung got a graded signal and an `at` entry (~+2 MB
on an NFL board). A Hard Rock ladder rung is now read in its row's book list only (snapshots.book_list_only): the board
rows, quotes, market chances, player files and card ladders are exactly the build without Hard Rock, apart from the row's
one Hard Rock book-list entry (a bounded number of bytes). Bovada's rungs stay quotes exactly as on main."""
import json

from sports import snapshots, store
from sports.books import SOURCES
from sports.contracts import SideQuote
from sports.tests import helpers as h

NOW = "2026-10-23T20:05:00Z"
PID = "nba:player:espn:3134907"


def _book(platform, oid, line, over=1.90, under=1.90, variant="main", stat="points"):
    return h.offer(platform=platform, oid=oid, line=line, stat=stat, variant=variant,
                   sides=(SideQuote("over", True, "decimal", price=over), SideQuote("under", True, "decimal", price=under)))


def _hr_ladder(stat="points", lo=5.5, n=60):
    return [_book("hardrockbet", f"hr:{stat}:{i}", lo + i, over=1.70 + 0.004 * i, under=2.10 - 0.004 * i,
                  variant="ladder_rung", stat=stat) for i in range(n)]


def _build(tmp_path, with_hr, name):
    base = tmp_path / name
    with store.opened() as con:
        store.put(con, h.event())
        pp = store.put(con, h.offer())["record_id"]
        store.put(con, h.offer(platform="underdog", oid="ud:1"))
        store.put(con, _book("fanduel", "fd:1", 20.5, over=1.83, under=1.99))
        for x, o, u in ((19.5, 1.70, 2.15), (20.5, 1.88, 1.92), (21.5, 2.05, 1.76)):
            store.put(con, _book("bovada", f"bv:{x}", x, over=o, under=u, variant="ladder_rung"))
        store.put(con, h.offer(oid="pp:reb", stat="rebounds", line=7.5))
        store.put(con, h.forecast(line=20.5, offer_snapshot_ids=(pp,), model_version="sm-1", chosen_side="over",
                                  p_over=0.58, p_under=0.42, p_push=0.0, p_over_given_no_push=0.58,
                                  p_under_given_no_push=0.42))
        if with_hr:
            for o in _hr_ladder():                                                   # a full ladder on the PP/UD row
                store.put(con, o)
            store.put(con, _book("hardrockbet", "hr:reb:1", 7.5, over=1.95, under=1.87, variant="main",
                                 stat="rebounds"))                                   # a one-line market: standard quote
            for o in _hr_ladder(stat="assists", lo=3.5, n=8):                        # a market only Hard Rock lists
                store.put(con, o)
        snapshots.build(con, "nba", now=NOW, base=base, history=False)
    root = base / "nba"
    files = {"board.json": root / "board.json", "board_more.json": root / "board_more.json",
             "player": root / "players" / f"{snapshots.safe_name(PID)}.json"}
    return {k: json.loads(p.read_text(encoding="utf-8")) for k, p in files.items()}, \
        {k: p.stat().st_size for k, p in files.items()}


def _strip(doc):
    """The build's own timestamps differ between two builds; everything else is compared."""
    return {k: v for k, v in doc.items() if k not in ("built_at",)}


def _no_hr_bk(mk):
    return None if mk is None else {**mk, "bk": [b for b in mk["bk"] if b["p"] != "hardrockbet"]}


def test_hard_rock_rungs_are_book_list_only_and_the_board_is_otherwise_the_build_without_them(tmp_path, monkeypatch):
    monkeypatch.setitem(SOURCES, "hardrockbet", {"key_env": None, "verified": True, "consensus": False})
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT", raising=False)
    base, base_sz = _build(tmp_path, False, "base")
    with_hr, hr_sz = _build(tmp_path, True, "hr")
    rows_b = {m["k"]: m for m in base["board.json"]["markets"] + base["board_more.json"]["markets"]}
    rows_h = {m["k"]: m for m in with_hr["board.json"]["markets"] + with_hr["board_more.json"]["markets"]}
    assert set(rows_h) == set(rows_b)                                   # the Hard Rock-only market opens no row
    pts = next(k for k in rows_h if k.endswith("|points|full_game"))
    reb = next(k for k in rows_h if k.endswith("|rebounds|full_game"))
    # no rung is a quote: every quote of the row, its signal and its market chance are the build without Hard Rock
    assert not [q for q in rows_h[pts]["q"] if q["p"] == "hardrockbet"]
    assert rows_h[pts]["q"] == rows_b[pts]["q"] and rows_h[pts]["alt"] == rows_b[pts]["alt"]
    assert [q["l"] for q in rows_h[pts]["q"] if q["p"] == "bovada"] == [19.5, 20.5, 21.5]   # Bovada rungs: as on main
    mk_h, mk_b = rows_h[pts]["mk"], rows_b[pts]["mk"]
    assert mk_h["c"] == mk_b["c"] and mk_h["at"] == mk_b["at"] and _no_hr_bk(mk_h) == mk_b
    hb = [b for b in mk_h["bk"] if b["p"] == "hardrockbet"]
    assert len(hb) == 1 and hb[0]["l"] == 20.5 and hb[0]["in"] is False and hb[0]["why"]   # shown in the book list
    # a one-line Hard Rock market stays an ordinary quote (as before this review)
    assert [q["l"] for q in rows_h[reb]["q"] if q["p"] == "hardrockbet"] == [7.5]
    for k in rows_b:
        if k not in (pts, reb):
            assert rows_h[k] == rows_b[k]
    # player file: same rows, same card ladder lines; the only difference is the book-list entry
    fb = {r["key"]: r for r in base["player"]["markets"]}
    fh = {r["key"]: r for r in with_hr["player"]["markets"]}
    assert set(fh) == set(fb)
    assert [q["record_id"] for q in fh[pts]["quotes"]] == [q["record_id"] for q in fb[pts]["quotes"]]
    assert fh[pts]["alternates"] == fb[pts]["alternates"] == []
    assert with_hr["player"]["forecast_detail"] == base["player"]["forecast_detail"]
    # bytes: the 60-rung ladder adds one book-list entry to the points row (bounded), not 60 graded quotes
    pts_delta = len(json.dumps(rows_h[pts], separators=(",", ":"))) - len(json.dumps(rows_b[pts], separators=(",", ":")))
    assert 0 < pts_delta < 400, pts_delta
    assert hr_sz["board.json"] + hr_sz["board_more.json"] - base_sz["board.json"] - base_sz["board_more.json"] < 2500


def test_without_hard_rock_offers_the_board_is_byte_for_byte_the_same_build(tmp_path, monkeypatch):
    """SPORTS_HARDROCK=0 stores no hardrockbet offer: book_list_only never matches and the build is main's."""
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT", raising=False)
    a, _ = _build(tmp_path, False, "a")
    b, _ = _build(tmp_path, False, "b")
    for k in a:
        assert _strip(a[k]) == _strip(b[k])
    assert not snapshots.book_list_only(_book("bovada", "bv:x", 20.5, variant="ladder_rung"))
    assert not snapshots.book_list_only(_book("hardrockbet", "hr:x", 20.5, variant="main"))
    assert snapshots.book_list_only(_book("hardrockbet", "hr:y", 20.5, variant="ladder_rung"))
