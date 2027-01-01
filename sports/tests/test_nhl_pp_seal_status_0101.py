from sports.new_sports import nhl_member_status as status
from sports.tests.test_nhl_member_status_1230 import _line


def test_first_period_seal_counts_are_distinct_and_bounded(tmp_path):
    before, during = "nhl_pp_1p_seal_before", "nhl_pp_1p_seal_during"
    valid = {before: 1, during: 0, "nhl_pp_full_seal_during": 1}
    rows = [_line(0, counts={**valid, "nhl_pp_1p_seal_debug": 8})]
    for i, value in enumerate((True, -1, 1.5, "private", 100_000_001), 1):
        rows.append(_line(i, counts={before: value, during: value}))
    (tmp_path / "member-runs.jsonl").write_bytes(b"".join(rows))
    assert [row["counts"] for row in status.recent(tmp_path)] == [{}] * 5 + [valid]
