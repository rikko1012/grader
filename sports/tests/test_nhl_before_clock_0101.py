"""The scheduler clock starts before the first sport. Measure it without changing any member wire."""
import json
from datetime import datetime, timezone
import pytest
from sports.new_sports import member, nhl_pp_clock as nc, nhl_member_status

AT = datetime(2027, 1, 1, 4, tzinfo=timezone.utc)

@pytest.mark.parametrize("enabled,match", [(False, True), (True, False), (True, True)])
def test_total_clock_starts_before_the_first_sport_and_stays_private(tmp_path, monkeypatch, enabled, match):
    ns = [0]
    def advance(ms):
        ns[0] += ms * 1_000_000
    monkeypatch.setattr(nc, "perf_counter_ns", lambda: ns[0])
    monkeypatch.setattr(nc, "thread_time_ns", lambda: ns[0] // 2)
    order = ["cbb", "cfb", "nhl", "cod"]
    for sport in order:
        (tmp_path / sport).mkdir()
    writes, deadlines = {}, {}
    def build(root, sport, **kw):
        deadlines[sport] = kw["form_deadline"]
        clock = nc.current.get()
        assert bool(clock) == (enabled and sport == "nhl")
        if sport == "nhl":
            for key, ms in zip(("inputs", "sources", "joins", "pack"), [300, 400, 7800, 120]):
                advance(ms)
                if clock:
                    clock.before.finish(key)
            advance(5364)  # Must not get included in joins or pack.
        else:
            advance(1020 if sport == "cbb" else 2370)
        return {"rows": [], "counts": {"rows": 0}, "built_at": AT.isoformat()}
    def write(path, doc):
        if path.name == member.SNAPSHOT_NAME:
            advance(130)
            writes[path.parent.name] = json.dumps(doc)
        return 1
    def read(root, sport, *args, **kw):
        advance(30)
        doc = json.loads(writes[sport])
        if not match and sport == "nhl":
            doc["built_at"] = "2027-01-01T04:02:00+00:00"
        return doc
    monkeypatch.setattr(member, "build", build)
    monkeypatch.setattr(member, "write", write)
    monkeypatch.setattr(member, "read_snapshot", read)
    monkeypatch.setattr(member, "_status", lambda *args, **kw: None)
    cfg = {member.SNAPSHOT_ENV: "1", nc.SWITCH: str(int(enabled)), "SCOUT_QUOTE_HISTORY":"0",
           "SPORTS_CBB_GAME_LOGS_1228":"0"}
    result = member.run(tmp_path, now=AT, sports=order, env=cfg)
    assert result["status"] == "ok", result
    assert list(writes) == order and len(set(deadlines.values())) == 1
    assert nc.current.get() is None
    assert all("nhl_before" not in s for s in writes.values())
    counts = nhl_member_status.recent(tmp_path)[0]["counts"]
    observed = {k:v for k,v in counts.items() if k in nc.BEFORE_NAMES}
    if not enabled or not match:
        assert not observed
    else:
        expected = {"cbb":1180, "cfb":2530, "inputs":300, "sources":400, "joins":7800, "pack":120}
        assert observed == {f"nhl_before_{k}_{unit}_ms":t//factor
                            for k,t in expected.items() for unit,factor in (("wall",1),("off_cpu",2))}

def test_actual_hockey_build_measures_receipts_but_keeps_timers_off_every_member_row(tmp_path, monkeypatch):
    (tmp_path / "nhl").mkdir()
    ns = [0]
    monkeypatch.setattr(nc,"perf_counter_ns",lambda:ns[0])
    monkeypatch.setattr(nc,"thread_time_ns",lambda:0)
    def empty(*args):
        ns[0] += 13_000_000
        return []
    def source(*args):
        ns[0] += 2_000_000
        return AT.timestamp()
    monkeypatch.setattr(member, "read_offers", empty)
    monkeypatch.setattr(member, "source_success", source)
    with nc.measure(nc.Before()) as c:
        doc = member.build(tmp_path, "nhl", now=AT, env={"SCOUT_RESEARCH_1220":"0"})
        assert c.before.out["nhl_before_inputs_wall_ms"] == 13
        assert c.before.out["nhl_before_sources_wall_ms"] == 2
        assert c.before.out["nhl_before_joins_wall_ms"] == 0
        assert "nhl_before_pack_wall_ms" not in c.before.out
        assert "nhl_before" not in json.dumps(doc)

def test_omit_unknown_sport_and_hostile_admin_values(tmp_path):
    b = nc.Before()
    b.enter("user text")
    b.enter("nhl")
    assert b.out == {}
    counts = {"nhl_before_input_wall_ms": 22, "nhl_before_cfb_wall_ms": True,
              "nhl_before_cbb_wall_ms": -2, "nhl_before_joins_wall_ms": 3000,
              "nhl_before_sources_off_cpu_ms": 10**9, "nhl_before_mlb_off_cpu_ms": "name"}
    row = {"status": "ok", "counts": counts, "built_at": AT.isoformat()}
    (tmp_path / "member-runs.jsonl").write_text(json.dumps({"sports":{"nhl":row}}) + "\n")
    assert nhl_member_status.recent(tmp_path)[0]["counts"] == {"nhl_before_joins_wall_ms": 3000}
