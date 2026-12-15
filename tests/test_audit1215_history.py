"""audit-1215 #31: the lol_calibration freshness check. The lc-1 autofit's last result lived only in the LoL worker's memory
(STATE), so every worker restart emptied it and the 25 h start-up grace read it as 'starting' (ok) - with deploys more often
than every 25 h the check never left the grace, and a failing autofit was masked the same way. The last result is now kept in
the LoL store meta (read back by the status file after a restart), and an error result is never masked by the grace.
Monitoring only: no grade, chance, stake or settlement changes."""
import time
from datetime import datetime, timezone

import ops_freshness


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Proc:
    def poll(self):
        return None


def _lol(now, started_ago, lc=None):
    """lol_checks() for a worker that (re)started `started_ago` seconds ago; lc = the status file's lc1_autofit."""
    st = {"at": iso(now - 30), "started_at": iso(now - started_ago), "lc1_autofit": lc}
    sup = {"proc": _Proc(), "starts": 2, "started_at": iso(now - started_ago)}
    return ops_freshness.lol_checks(st, sup, now, {}, iso(now - started_ago))["lol_calibration"]


def test_no_result_inside_the_grace_still_reads_starting():
    now = time.time()
    c = _lol(now, 3600, None)
    assert c["state"] == "ok" and c.get("starting") and c["would_be"] == "fail" and c.get("missing")


def test_a_kept_success_after_a_restart_is_ok_without_the_grace():
    now = time.time()
    c = _lol(now, 600, {"at": iso(now - 20 * 3600), "code": 0})
    assert c["state"] == "ok" and not c.get("starting") and c["last_success_at"] == iso(now - 20 * 3600)


def test_an_error_result_is_not_masked_by_the_start_up_grace():
    now = time.time()
    c = _lol(now, 600, {"at": iso(now - 300), "code": 1, "error": "boom", "try": 3, "retry_at": None})
    assert c["state"] == "warn" and not c.get("starting") and c["last_result_error"] is True
    # outside the grace the check is unchanged (missing success -> fail)
    assert _lol(now, 30 * 3600, {"at": iso(now - 300), "code": 1, "error": "boom"})["state"] == "fail"


def test_switched_off_autofit_is_unchanged():
    now = time.time()
    st = {"at": iso(now - 30), "lc1_autofit": {"at": iso(now - 300), "code": 1, "error": "boom"}}
    c = ops_freshness.lol_checks(st, {"proc": _Proc()}, now, {"LOL_CAL_AUTOFIT": "0"}, iso(now - 600))["lol_calibration"]
    assert c["state"] == "ok" and c["enabled"] is False


def test_the_build_loop_keeps_each_result_and_the_status_reads_it_back():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "lol" / "center" / "worker.py").read_text(encoding="utf-8")
    i_fit, i_keep, i_board = src.index('"lc1_autofit", lambda'), src.index('"lc1_autofit_keep", lambda'), src.index('_step(con, "board"')
    assert i_fit < i_keep < i_board
    assert '"lc1_autofit": lc1_last(con)' in src
