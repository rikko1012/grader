"""A change to fantasy coverage only invalidates the college basketball cache."""
from datetime import datetime, timezone


def test_ready_switch_applies_only_to_cbb(monkeypatch):
    import workspace_ready as ready
    import supplemental_quotes
    NOW = datetime(2027, 1, 1, 13, tzinfo=timezone.utc)
    FLAG = "SPORTS_CBB_DFS_BOXES_0101"
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(supplemental_quotes, "_inputs", lambda *a: ((), (), (), (), ()))
    import self_audit
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    state = lambda sport: ready._sources(sport, NOW.timestamp())[0]
    on, other = state("cbb"), state("cfb")
    monkeypatch.setenv(FLAG, "0")
    assert state("cbb") != on and state("cfb") == other
