"""svc-1220 (NS-6): a sport whose whole capture turn the budget skipped while another sport went first is owed its first
turn next run, when the rotation rescue (SCOUT_NS_RESCUE_ROTATION, on in production) did not move it first - e.g. a
prior sport only partly served (test_shadow_resume_1217: any partial / refused queue keeps the cursor). Live 2026-12-20:
CBB 0 forecasts in both post-deploy runs (not_attempted_budget 93 / 221) while NHL inserted 32 / 191.
Rollback SCOUT_NS_OWED_TURN=0 = the skip as before (and no ledger write)."""
from collections import Counter
from contextlib import closing

from sports.new_sports import shadow
from sports.tests.test_shadow_resume_1217 import _passes


def _rescue_misses(monkeypatch):
    """The rescue is ON but its condition is not met (a partly served prefix): it keeps the cursor."""
    monkeypatch.setattr(shadow, "_resume_unserved", lambda sports, cursor, queues, outcomes: cursor)


def test_owed_sport_goes_first_when_the_rescue_does_not_fire(tmp_path, monkeypatch):
    _rescue_misses(monkeypatch)
    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    on, recs_on = _passes(tmp_path / "on", "1", owed="1")
    off, recs_off = _passes(tmp_path / "off", "1", owed="0")
    # run 1 identical: CBB skipped on its cold-warm cost while CFB / WNBA went first
    assert on[0]["capture_by_sport"] == off[0]["capture_by_sport"]
    assert on[0]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    assert "capture_resume" not in on[0] and "capture_resume" not in off[0]
    # run 2: the rotation puts WNBA first; off = CBB skipped again, on = CBB's owed first turn
    assert on[1]["capture_order"][0] == off[1]["capture_order"][0] == "wnba"
    assert off[1]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    assert on[1]["owed_turn"] == "cbb" and on[1]["capture_by_sport"]["cbb"] == {"inserted:ok": 1}
    assert on[1]["capture_by_sport"]["wnba"] == off[1]["capture_by_sport"]["wnba"] == {"inserted:ok": 1}
    assert [r for r in recs_on if r["sport"] != "cbb"] == recs_off            # nothing else changes here
    with closing(shadow._ledger(tmp_path / "on" / shadow.LEDGER)) as db:
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 0               # cleared by its turn
    with closing(shadow._ledger(tmp_path / "off" / shadow.LEDGER)) as db:
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 0               # flag off: never written


def test_rescue_that_fires_is_unchanged(tmp_path):
    """With the rescue's condition met (test_shadow_resume_1217's shape) the owed turn changes nothing."""
    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    on, recs_on = _passes(tmp_path / "on", "1", owed="1")
    off, recs_off = _passes(tmp_path / "off", "1", owed="0")
    assert [r["capture_by_sport"] for r in on] == [r["capture_by_sport"] for r in off]
    assert [r["capture_order"] for r in on] == [r["capture_order"] for r in off]
    assert recs_on == recs_off


def test_debt_clears_on_the_first_turn_whatever_the_outcome(tmp_path):
    with closing(shadow._ledger(tmp_path / "l.db")) as db:
        out = Counter({("cbb", "not_attempted_budget"): 3, ("nhl", "not_attempted_memory"): 2})
        shadow._note_skipped(db, {"cbb", "nhl", "val"}, "val", Counter({"val": 4}), out, {})
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 1
        assert shadow._int_cursor(db, "skipped_runs:nhl") == 0            # memory stop: not owed
        shadow._note_skipped(db, {"cbb", "val"}, "val", Counter(), out, {})
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 2
        # its owed first turn ran out of read budget (ReadBudget -> not_attempted_budget, no forecast): cleared anyway,
        # so a population that never fits never holds the first place twice in a row
        shadow._note_skipped(db, {"cbb", "val"}, "cbb", Counter(), out, {})
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 0
