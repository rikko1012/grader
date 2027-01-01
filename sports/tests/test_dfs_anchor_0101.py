"""A newer exact CBB offer can own the one proof, never the other book's identity."""
from copy import deepcopy
from datetime import timedelta, timezone
import time

from offer_contracts import research_boxes
from sports.new_sports import dfs_history, member
from sports.tests.test_dfs_history_0101 import NOW, _build


def test_fresher_identical_anchor_keeps_own_proof_and_checks_siblings(tmp_path, monkeypatch):
    doc, pp, logs, _ = _build(tmp_path, monkeypatch, joined=True)
    ud = deepcopy(pp)
    pid = pp["row_id"]
    uid = ud["row_id"] = member.row_id("cbb", "underdog", "92")
    ud["offer"].update(platform="underdog", offer_id="92", player_id="cbb:underdog:56",
                       event_id="cbb:underdog:78", revision="b"*64)
    ud["forecast"]["id"] = "f2"
    ud["join"].update(offer_revision="b"*64, forecast_receipt_id="f2")
    key, games = logs[uid] = deepcopy(logs[pid])
    key[0] = ud["offer"]["revision"]
    doc["feeds"] = {book: {"state": "ok"} for book in ("prizepicks", "underdog")}

    def result(age, reverse=False, detached=False):
        # Absolute time must win even if the displayed hour looks earlier.
        stamp = (NOW - timedelta(seconds=age)).astimezone(timezone(timedelta(hours=-5))).isoformat()
        ud["offer"]["observed_at"] = ud["join"]["quote_observed_at"] = stamp
        doc["rows"] = [ud, pp] if reverse else [pp, ud]
        packed = doc["research_boxes"] = research_boxes.collect("cbb", logs, NOW, time.monotonic()+2)
        if detached:
            packed[uid][0] = list(packed[uid][0])
        dfs_history.publish(doc, logs, NOW, member.MAX_BYTES, member._size, deadline=time.perf_counter()+2)
        return doc.pop("dfs_blocks", {}).get("rows", {})

    for reverse in (False, True):
        newer = result(3, reverse)
        assert list(newer) == [uid]
        assert newer[uid]["row_id"] == newer[uid]["offer_id"] == uid
        assert newer[uid]["observed_at"] == ud["offer"]["observed_at"]
        assert newer[uid]["revision"] == ud["offer"]["revision"]
        assert list(result(60, reverse)) == [pid]
    assert list(result(30)) == [pid]  # Equal clocks retain input order.
    assert list(result(3, detached=True)) == [pid]
    assert list(result(-1)) == [pid]  # Future clocks cannot win.
    games[0]["box_stats"]["blk"] += 1
    assert result(3) == result(60) == {}  # Check the older sibling too.
