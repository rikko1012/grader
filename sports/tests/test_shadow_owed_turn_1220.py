"""svc-1220 (NS-6): a sport whose whole capture turn the budget skipped (the cold-warm skip) is owed one turn next run,
even when the rotation rescue does not move the cursor (live 2026-12-20: CBB 0 forecasts in both post-deploy runs while
NHL inserted 32 / 191). Rollback SCOUT_NS_OWED_TURN=0 = the skip as before."""
from contextlib import closing

from sports.new_sports import shadow
from sports.tests.test_shadow_resume_1217 import _passes


def test_skipped_sport_gets_its_owed_turn_next_run(tmp_path):
    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    on, recs_on = _passes(tmp_path / "on", "0", owed="1")         # rescue rotation off: only the owed turn can help
    off, recs_off = _passes(tmp_path / "off", "0", owed="0")
    # run 1 identical: CBB skipped on its cold-warm cost
    assert on[0]["capture_by_sport"] == off[0]["capture_by_sport"]
    assert on[0]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    # run 2: the rotation puts WNBA first either way; off = CBB skipped again, on = CBB attempted
    assert on[1]["capture_order"][0] == off[1]["capture_order"][0] == "wnba"
    assert off[1]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    assert on[1]["owed_turn"] == ["cbb"] and on[1]["capture_by_sport"]["cbb"] == {"inserted:ok": 1}
    assert on[1]["capture_by_sport"]["wnba"] == off[1]["capture_by_sport"]["wnba"] == {"inserted:ok": 1}
    assert [r for r in recs_on if r["sport"] != "cbb"] == recs_off            # nothing else changes
    with closing(shadow._ledger(tmp_path / "on" / shadow.LEDGER)) as db:
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 0               # cleared by its attempt
    with closing(shadow._ledger(tmp_path / "off" / shadow.LEDGER)) as db:
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 2               # counted, never used with the flag off


def test_note_skipped_counts_only_budget_skips(tmp_path):
    from collections import Counter
    with closing(shadow._ledger(tmp_path / "l.db")) as db:
        out = Counter({("cbb", "not_attempted_budget"): 3, ("nhl", "not_attempted_memory"): 2})
        shadow._note_skipped(db, {"cbb", "nhl", "val"}, Counter({"val": 4}), out, {})
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 1
        assert shadow._int_cursor(db, "skipped_runs:nhl") == 0            # memory stop: not owed
        shadow._note_skipped(db, {"cbb"}, Counter({"cbb": 1}), out, {})
        assert shadow._int_cursor(db, "skipped_runs:cbb") == 0
