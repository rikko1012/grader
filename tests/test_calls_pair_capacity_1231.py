import logging

from archive_cs2_pairs import Index, PAIR_BYTES


def test_capacity_records_totals_only_and_not_other_scopes(caplog):
    index = Index(1)
    index.pairs = {("private player", "kills"): {123: ["call one", "call two"], 456: ["call three"]}}
    index.room = PAIR_BYTES // 8 + 1
    with caplog.at_level(logging.INFO, logger="archive_cs2_pairs"):
        index.log_size(("kills", "1"))
        index.log_size(("kills", "12"))
        index.room = 127
        index.log_size(("kills", "12"))
        index.pairs.clear()
        index.room = -1
        index.log_size(None)
    assert caplog.record_tuples == [
        ("archive_cs2_pairs", logging.INFO, f"cs2_pair_index market=kills rows=3 room_bytes={PAIR_BYTES // 8 + 1} overflow=False"),
        ("archive_cs2_pairs", logging.WARNING, "cs2_pair_index market=kills rows=3 room_bytes=127 overflow=False"),
        ("archive_cs2_pairs", logging.WARNING, "cs2_pair_index market=all rows=0 room_bytes=0 overflow=True"),
    ]
