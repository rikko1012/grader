"""lc-3 test helper: the earlier lu-1 / lu-2 tests are about closings, blocks, reasons and the side store, not event status. Their
fixture events have no competition store, so under the lc-3 eligibility rule (fail closed) none of their prior closings would
count. all_final() stands in for expansion_line_usual.read_status and reports every asked event as a definite final at its
latest stored closing start; the eligibility rules themselves are tested against real stores in test_line_usual_eligibility.py."""
import sqlite3
from pathlib import Path

from sports import expansion_line_usual as X


def all_final(directory, sport, events, now, deadline):
    out = {}
    con = sqlite3.connect(Path(directory) / X.DB_NAME)
    try:
        for e in events:
            r = con.execute("SELECT start FROM closings WHERE event = ? ORDER BY id DESC LIMIT 1", (e,)).fetchone()
            out[e] = {"status": "final", "detail": None, "source": "test", "start": r[0] if r else None, "known_at": None}
    finally:
        con.close()
    return out
