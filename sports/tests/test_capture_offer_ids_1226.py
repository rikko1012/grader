"""Raw receipt accounting never publishes a provider key."""
from datetime import datetime, timezone
import json

import pytest

from sports.new_sports import capture_health as health, offers, source_counts
from sports.tests.test_combined_slate_1213 import prize, NOW
from sports.tests.test_source_counts_1226 import status


def offer(key, line=1.5):
    return dict(stat="goals", scope="full_game", offer_id=key, line=line)


def observe(capture, row):
    capture.observe(row["stat"], row["scope"], identity=(row["offer_id"], str(row["line"])))


@pytest.mark.parametrize("replacement", [offer("private-A"), offer("private-B", 2.5), offer("private-C")])
def test_same_size_same_stat_substitution_or_reprice_fails(tmp_path, replacement):
    capture = source_counts.Capture()
    observe(capture, offer("private-A"))
    observe(capture, offer("private-B"))
    row = status(tmp_path, capture, [offer("private-A"), replacement], 2, {})
    assert row["unaccounted"] == row["overcounted"] == 0
    assert row["price_ids_missing"] == row["price_ids_extra"] == 1
    assert row["accounted"] is False and "private-" not in json.dumps(row)
    assert health.alerts([row])[0]["code"] == "new_sports_capture_loss"


def test_order_multiplicity_and_deferred_refusal(tmp_path):
    capture = source_counts.Capture()
    a, b, c = [offer(key) for key in "abc"]
    for source in [a, a, b, c]:
        observe(capture, source)
    capture.reject("unverified_combo", b)
    capture.reject("alternate_line")
    row = status(tmp_path, capture, [a, a], 4, dict(unverified_combo=1, alternate_line=1))
    assert row["price_ids_checked"] and row["accounted"] and not health.alerts([row])
    assert capture.report([a, a], 4)["price_ids_missing"] == 0


def test_receiver_bounds_are_incomplete_not_green(monkeypatch, tmp_path):
    monkeypatch.setattr(source_counts, "MAX_PRICES", 1)
    capture = source_counts.Capture()
    rows = [offer(key) for key in "ab"]
    for source in rows:
        observe(capture, source)
    row = status(tmp_path, capture, rows, 2, {})
    assert row["accounted"] is None and row["market_counts_invalid"]
    assert health.alerts([row])[0]["code"] == "new_sports_capture_incomplete"


def test_prizepicks_parser_installs_price_proof():
    parsed = offers.prizepicks(prize(), "nhl", datetime.fromtimestamp(NOW, timezone.utc).isoformat())
    report = parsed["market_audit"]
    assert report["price_ids_checked"] and not report["price_ids_missing"] and not report["price_ids_extra"]
