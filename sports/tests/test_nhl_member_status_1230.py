import json

from sports.new_sports import nhl_member_status as status


def _line(seq, **fields):
    row = {"status": "ok", "built_at": f"2026-12-30T23:{seq:02d}:11.101475+00:00",
           "counts": {"nhl_pp_1p_candidates": 626, "nhl_pp_1p_logs": 600 + seq,
                      "nhl_pp_1p_attempted": 0, "nhl_board_boxes_hit": True,
                      "nhl_pp_logs": -1, "nhl_pp_cpu_ms": "private", "nhl_pp_1p_warm": 1e50,
                      "nhl_pp_unknown": 22, "nhl_pp_fact_errors": ["private"]}}
    row.update(fields)
    return json.dumps({"sports": {"nhl": row, "nfl": {"message": "private"}}}).encode() + b"\n"


def test_compact_completed_builds_only(tmp_path):
    path = tmp_path / "member-runs.jsonl"
    assert status.recent(tmp_path) == []
    path.write_bytes(b"".join(_line(i) for i in range(12)) + _line(12, status="error", message="private")
                     + b"\xff\n{broken\n{}\n" + _line(13, built_at="private")
                     + _line(14, built_at="2026-12-30T23:59:59") + _line(15)[:-1])
    view = status.recent(tmp_path)
    assert len(view) == 6
    assert view[0] == {"built_at": "2026-12-30T23:11:11.101475+00:00",
                       "counts": {"nhl_pp_1p_candidates": 626, "nhl_pp_1p_logs": 611, "nhl_pp_1p_attempted": 0}}
    assert view[-1]["counts"]["nhl_pp_1p_logs"] == 606
    assert "private" not in str(view)


def test_pp_reorder_count_is_numeric_only(tmp_path):
    path = tmp_path / "member-runs.jsonl"
    path.write_bytes(b"".join(_line(i, counts={"nhl_pp_reordered": value, "nhl_pp_reused_box": 3})
                              for i, value in enumerate((711, True, -2, "private"))))
    counts = [r["counts"] for r in status.recent(tmp_path)]
    assert counts == [{"nhl_pp_reused_box": 3}] * 3 + [{"nhl_pp_reused_box": 3, "nhl_pp_reordered": 711}]


def test_fresh_checks_report_only_bounded_counts(tmp_path):
    keys = ("nhl_pp_grouped_keys", "nhl_pp_limited_keys", "nhl_pp_unverified_lines", "nhl_pp_unstored_lines")
    rows = [_line(i, counts=dict.fromkeys(keys, v)) for i, v in enumerate((83, True, -1, "private"))]
    (tmp_path / "member-runs.jsonl").write_bytes(b"".join(rows))
    assert [item["counts"] for item in status.recent(tmp_path)] == [{}, {}, {}, dict.fromkeys(keys, 83)]


def test_board_mark_deadlines_are_numeric_and_do_not_hide_other_errors(tmp_path):
    lines = [_line(i, counts={"nhl_board_mark_timeouts": value, "nhl_board_check_errors": 2})
             for i, value in enumerate((1, -1, True, "private"))]
    (tmp_path / "member-runs.jsonl").write_bytes(b"".join(lines))
    counts = [r["counts"] for r in status.recent(tmp_path)]
    assert counts == [{"nhl_board_check_errors": 2}] * 3 + [{"nhl_board_check_errors": 2, "nhl_board_mark_timeouts": 1}]


def test_oversized_tail_and_log_rotation(tmp_path):
    path = tmp_path / "member-runs.jsonl"
    path.write_bytes(_line(11) + b"x" * (2 * status.LIMIT) + b"\n" + _line(12))
    assert [v["counts"]["nhl_pp_1p_logs"] for v in status.recent(tmp_path)] == [612]
    path.rename(path.with_suffix(".jsonl.1"))
    assert status.recent(tmp_path) == []
    path.write_bytes(_line(13))
    assert status.recent(tmp_path)[0]["counts"]["nhl_pp_1p_logs"] == 613


def test_owner_ops_reads_worker_filename_without_exposing_error_text(tmp_path, monkeypatch):
    from sports import config, service
    from sports.new_sports import member

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    root = tmp_path / "new_sports"
    root.mkdir()
    (root / member.REPORT).write_bytes(_line(13) + _line(14, status="error", message="private"))
    state = service.ops_with_alerts()
    assert state["nhl_member_builds"] == status.recent(root)
    assert "private" not in json.dumps(state["nhl_member_builds"])
