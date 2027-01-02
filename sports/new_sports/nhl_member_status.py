"""Read only bounded, numeric counts of the last completed hockey builds for admin ops."""
from datetime import datetime, timezone
import json
from pathlib import Path

from .nhl_pp_clock import BEFORE_NAMES, NAMES as PP_CLOCKS

LIMIT = 128 * 1024
PASSES = 6
COUNTS = frozenset(
    "rows rows_joined history_time_deferred history_size_deferred history_read_errors "
    "nhl_early_rosters_later nhl_early_rosters_confirmed "
    "nhl_wait_limit_ms nhl_finish_limit_ms nhl_wall_deferred nhl_cpu_deferred nhl_prepare_ms "
    "nhl_primed_reordered nhl_prev_prioritized nhl_deferred_carried "
    "nhl_carry_candidates nhl_carry_new_rows nhl_carry_no_mark nhl_carry_timed_out nhl_carry_db_error "
    "nhl_kept_last nhl_carry_no_saved nhl_carry_skip_quote nhl_carry_skip_identity nhl_carry_ms "
    "nhl_period_hints history_wait_rechecked nhl_finish_checked "
    "nhl_elapsed_ms nhl_cpu_ms nhl_verified_game_logs nhl_game_log_error nhl_box_reads nhl_detail_reads "
    "nhl_pending_turn nhl_pending_logs nhl_pending_later_bound nhl_pending_later_logs nhl_pending_carried nhl_position_forms nhl_peers "
    "nhl_pending_staged nhl_pending_warm nhl_pending_box_unseen nhl_board_check_ms nhl_board_check_errors "
    "nhl_board_mark_timeouts nhl_price_id_checks nhl_price_id_verified nhl_price_id_ms "
    "nhl_board_check_interrupted nhl_board_check_sqlite nhl_board_check_timeout nhl_board_check_io "
    "nhl_board_check_compressed nhl_board_check_invalid "
    "nhl_board_fact_hits nhl_board_fact_candidates".split()
) | {
    "nhl_pp_" + name for name in (
        "candidates logs sent_logs unavailable 1p_candidates 1p_attempted 1p_logs 1p_sent_logs 1p_finish_logs "
        "1p_warm 1p_time_deferred 1p_size_deferred 1p_source_deferred 1p_no_score_packet "
        "elapsed_ms cpu_ms finish_ms spare_rows time_deferred size_deferred read_errors box_reads detail_reads "
        "reused_box reused_detail reordered bulk_players bulk_ms fact_hits 1p_fact_hits facts_kept fact_errors "
        "unstamped_box unstamped_detail no_box_pin facts_changed facts_waiting facts_carried column_logs "
        "grouped_keys limited_keys unverified_lines unstored_lines "
        "full_seal_before full_seal_during 1p_seal_before 1p_seal_during "
        "rosters_later rosters_confirmed"
    ).split()
} | {
    f"nhl_board_{kind}_{name}"
    for kind in ("boxes", "splits")
    for name in ("no_pin", "unstamped", "prime_skipped", "batch_marks", "delta_marks", "read_marks", "hit", "exact", "changed", "saved")
} | PP_CLOCKS | BEFORE_NAMES


def recent(root):
    """Newest first. Never expose provider data or free text from a worker error."""
    try:
        with (Path(root) / "member-runs.jsonl").open("rb") as f:
            offset = max(0, f.seek(0, 2) - LIMIT)
            f.seek(offset)
            lines = f.read(LIMIT).split(b"\n")
    except OSError:
        return []
    out = []
    # The writer appends a newline. Drop an interrupted final write and any
    # first fragment cut off by our seek, even if it happens to parse.
    for line in reversed(lines[bool(offset):-1][-24:]):
        try:
            row = json.loads(line)["sports"]["nhl"]
            counts = row["counts"]
            if row["status"] != "ok" or not isinstance(counts, dict):
                continue
            built = datetime.fromisoformat(row["built_at"])
            if built.tzinfo is None:
                continue
            out.append({"built_at": built.astimezone(timezone.utc).isoformat(),
                        "counts": {k: v for k, v in counts.items()
                                   if k in COUNTS and type(v) is int and 0 <= v <= 100_000_000}})
            if len(out) >= PASSES:
                break
        except (KeyError, IndexError, ValueError, TypeError, OverflowError, RecursionError):
            continue
    return out
