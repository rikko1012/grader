"""ns-estimates-1212 web side: the member board shows every current new-sport line (live CBB 2,168 lines read exactly 2,000 on
da8ba3ca: the sports snapshot AND workspace_newsports both cut at 2,000). Real member.py over a tmp root, real HTTP (the
test_workspace_newsports_1211 harness). Fails on da8ba3ca."""
from datetime import timedelta

from tests.test_workspace_all_sports import env  # noqa: F401  (fixture)
from tests.test_workspace_newsports_1211 import _job, ns, offer, recs  # noqa: F401  (ns is the fixture)
import workspace_newsports as wn


def test_board_shows_every_current_cbb_line_past_2000(ns, monkeypatch):
    offers = [offer("cbb", oid=f"c{i}", line=10.5 + i % 9, player=f"Player {i}") for i in range(2168)]
    out = _job(ns, monkeypatch, "cbb", offers, [(offers[0], 0.6)])
    assert out["sports"]["cbb"]["rows"] == 2168
    rows = recs(ns, "cbb")
    assert len(rows) == 2168 and wn._SNAP["cbb"]["rows"] == 2168
    shown = sum(1 for r in rows.values() if r["scout"]["p_side"] is not None)
    assert shown == 1                                                        # one estimate; every other line is "No forecast"
