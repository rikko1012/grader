"""sports-fast-1223: the same answers with less work. Each test compares with the previous read or fails on its cost."""
from contextlib import closing
from dataclasses import replace

from sports import store
from sports.model import forward_read
from sports.tests import helpers as h
from sports.tests.test_line_correctness import at, t

E = ["nba:espn:1", "nba:espn:2"]


def plans(con, work):
    """[(statement, its query plan)] of every read `work` runs on `con`."""
    seen = []
    con.set_trace_callback(seen.append)
    try:
        work()
    finally:
        con.set_trace_callback(None)
    return [(q, " / ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q)))
            for q in seen if q.lstrip().upper().startswith("SELECT")]


def test_the_rows_since_the_last_read_are_found_by_their_row_range(tmp_path):
    """SQLite chose a walk of every stored offer of every league for this query: ~70 s twice a league in each live run."""
    db = tmp_path / "s.db"
    with closing(store.connect(db)) as con, closing(store.connect(db)) as other:
        base = h.offer(event_id=E[0])
        for n in range(40):
            store.put(other, at(replace(base, offer_id=f"o{n}"), 0))
        win = forward_read.Window(con, "nba")
        assert len(win.read(E, t(1))) == 40
        store.put(other, at(replace(base, offer_id="o7", line=33.5), 2))
        got = plans(con, lambda: win.read(E, t(3)))
        assert win.delta == 1 and sum(o.line == 33.5 for _, o in win.rows) == 1
        since = [plan for q, plan in got if "rid<=" in q and "known_at FROM records" in q]
        assert since and all("INTEGER PRIMARY KEY" in p for p in since), since
