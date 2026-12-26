"""Existing polls report each source market before refusals. No collector traffic."""
from datetime import datetime, timezone
import json

import pytest

from sports import pp_slate
from sports.new_sports import capture_health as health, quotes, source_counts as audit
from sports.tests.test_combined_slate_1213 import NOW, chunks, prize


def status(root, tally, rows, total, excluded, **changes):
    data = dict(status="captured", sport="nhl", platform="prizepicks", checked_at=NOW, received=total,
                offers=len(rows), excluded=excluded, source="combined",
                observed_at=datetime.fromtimestamp(NOW, timezone.utc).isoformat(), **tally.report(rows,total))
    data.update(changes)
    path = root / "nhl" / "quote-status.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data))
    return next(r for r in health.status(root, env={"SCOUT_NEW_SPORTS_PRIZEPICKS":"1"}, now=NOW)
                if r["sport"] == "nhl")


def test_equal_total_different_markets_triggers_loss_even_with_valid_exclusion(tmp_path):
    counts = audit.Capture()
    counts.observe("goals", "full_game")
    counts.observe("points", "full_game")
    counts.observe("points", "full_game")
    counts.reject("alternate_line")
    rows = [dict(stat="points",scope="full_game")] * 2
    row = status(tmp_path, counts, rows, 3, {"alternate_line": 1})
    assert row["state"] == "fresh" and row["accounted"] is False
    assert row["unaccounted"] == row["overcounted"] == 1
    assert health.alerts([row])[0]["code"] == "new_sports_capture_loss"


def test_unclassified_source_row_is_not_empty(tmp_path):
    row = status(tmp_path, audit.Capture(), [], 1, {})
    assert row["unaccounted"] == 1 and row["accounted"] is False
    assert health.alerts([row])


def test_explicit_empty_and_filtered_source_are_distinct(tmp_path):
    counts = audit.Capture()
    empty = status(tmp_path, counts, [], 0, {})
    assert empty["state"] == "empty" and empty["accounted"] and not health.alerts([empty])
    counts.observe(None, None, "Skater Fantasy Score", "Full")
    counts.reject("unsupported_market_period")
    filtered = status(tmp_path, counts, [], 1, {"unsupported_market_period":1})
    assert filtered["state"] == "fresh" and filtered["accounted"]
    assert filtered["market_counts"] == [["raw_skater_fantasy_score","full",1,0]]
    assert filtered["market_exclusions"] == [{"unsupported_market_period":1}]
    assert not health.alerts([filtered])


def test_limit_preserves_exact_omitted_totals_including_unique_key_flood(tmp_path):
    counts, rows = audit.Capture(), []
    for i in range(450):
        counts.observe("stat_" + str(i), "full_game")
        rows.append(dict(stat="stat_" + str(i), scope="full_game"))
    row = status(tmp_path, counts, rows, 450, {})
    assert len(row["market_counts"]) == audit.MAX_GROUPS
    assert row["market_truncated"] == row["market_offers_truncated"] == 450 - audit.MAX_GROUPS
    assert row["unaccounted"] == row["overcounted"] == 0 and row["accounted"] is None
    assert health.alerts([row])[0]["code"] == "new_sports_capture_incomplete"


@pytest.mark.parametrize("spoof", [
    {"market_counts":[["bad\ntext", "map1", 1, 1]]}, {"market_exclusions":[{"unsupported":False}]},
    {"market_exclusions":[]}, {"observed_at":"2012-02-02T01:00:00Z"}, {"market_truncated":-1},
    {"market_counts":[["goals", "full_game", 1, True]]}, {"market_counts":[["goals", "full_game", 1, 0]]*2,
                                                              "market_exclusions":[{},{}]},
])
def test_malformed_health_summary_remains_unknown_and_bounded(tmp_path, spoof):
    counts = audit.Capture()
    counts.observe("goals","full_game")
    row = status(tmp_path, counts, [dict(stat="goals",scope="full_game")], 1, {}, **spoof)
    assert row["accounted"] is None and row["market_counts_invalid"]
    assert "market_counts" not in row and "market_exclusions" not in row
    assert health.alerts([row])[0]["code"] == "new_sports_capture_incomplete"


def test_same_read_combined_status_preserves_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(quotes,"record_quote_history",lambda *a,**kw:{"state":"ok"})
    def read(path):
        return pp_slate.save_stream(path, chunks(prize()), NOW)
    result=quotes.combined(tmp_path,clock=lambda:NOW,reader=read)
    assert result["status"] == "captured"
    row = next(r for r in health.status(tmp_path, env={"SCOUT_NEW_SPORTS_PRIZEPICKS":"1"}, now=NOW)
               if r["sport"] == "nhl")
    board=json.loads((tmp_path/"nhl"/"offers.json").read_text())
    assert "market_audit" not in board and "market_counts" not in board
    assert board["built_at"] == row["observed_at"] and row["accounted"] is True
    assert sum(r[2] for r in row["market_counts"]) == len(prize()["data"])
    assert sum(r[3] for r in row["market_counts"]) == len(board["offers"])
    assert sum(sum(r.values()) for r in row["market_exclusions"]) == sum(row["excluded"].values())
