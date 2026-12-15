"""The CS2 collector updates two independent clocks on different schedules."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

import ops_freshness as ops


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


@pytest.mark.parametrize(
    ("schedule_hours", "role_hours", "schedule_state", "role_state"),
    [(1, 7, "ok", "ok"), (1, 21, "ok", "ok"), (7, 1, "warn", "ok"), (1, 25, "ok", "warn")],
)
def test_distinct_collection_schedules(schedule_hours, role_hours, schedule_state, role_state):
    now = 1797277123
    readings = {
        "hltv": {
            "schedule": {"at": _iso(now - schedule_hours * 3600)},
            "state": {"at": _iso(now - role_hours * 3600)},
        }
    }
    checks = ops.collector_checks(readings, now, now - 100000, dota_on=False)
    assert checks["hltv_collector_schedule"]["state"] == schedule_state
    assert checks["hltv_collector_state"]["state"] == role_state
    assert checks["hltv_collector_schedule"]["warn_s"] == 21600
    assert "roles_refreshed_at" in checks["hltv_collector_state"]["source"]


def test_only_explicit_role_write_can_advance_role_clock():
    # Schema migrations and fallback listing writes also touch scraper_state.
    con = MagicMock()
    cur = con.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = []
    cur.fetchone.return_value = (None,)
    result = ops.read_hltv_watermarks(con)
    sql = [call.args[0] for call in cur.execute.call_args_list if "FROM scraper_state" in call.args[0]]
    assert len(sql) == 1
    assert "WHERE key = 'roles_refreshed_at'" in sql[0]
    assert result["state"]["at"] is None
    assert ops.collector_checks({"hltv": result}, 1000000, 0)["hltv_collector_state"]["state"] == "warn"
