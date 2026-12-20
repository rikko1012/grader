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


def test_a_worker_killed_during_the_owed_turn_does_not_keep_it_first(tmp_path, monkeypatch):
    """Review fix: the debt is paid when the turn is granted (beside the capture_sport cursor), so a worker killed during
    the owed sport's cold read cannot put that sport first on every later run."""
    from datetime import timedelta

    from sports.new_sports import forecast, store
    from sports.tests.test_new_sports_shadow_1211 import NOW, ON, build, game, iso, offer

    _rescue_misses(monkeypatch)
    order = ("cfb", "wnba", "cbb")
    config = dict(ON, SCOUT_NS_RESCUE_ROTATION="1", SCOUT_NS_OWED_TURN="1")
    with closing(shadow._ledger(tmp_path / shadow.LEDGER)) as db:
        shadow._set_cursor(db, "warm_seconds:cbb", 110)
    store.append(tmp_path / "cbb" / "history.db",
                 [game(f"q{j}", i, pts=10 + j % 3, sport="cbb") for j in range(12) for i in range(6)]
                 + [game("p1", i, pts=16, sport="cbb") for i in range(10)])
    real = forecast.forecast_from_history

    class Killed(BaseException):
        pass

    def killed_on_cbb(root, offer_row, *a, **k):
        if offer_row.get("sport") == "cbb":
            raise Killed
        return real(root, offer_row, *a, **k)

    reports = []
    for idx in range(3):
        at = NOW + timedelta(minutes=5 * idx)
        for sport in order:
            row = offer(oid=f"o{idx}", sport=sport)
            row["observed_at"] = iso(at - timedelta(minutes=1))
            if sport == "cfb":
                row.update(stat="pass_att", role="QB")
            build(tmp_path, [row], at=at, sport=sport, history=not idx)
        if idx == 1:
            monkeypatch.setattr(forecast, "forecast_from_history", killed_on_cbb)
            try:
                shadow.run(tmp_path, env=config, sports=order, now=iso(at), rss=lambda: 32)
            except Killed:
                reports.append(None)
            else:
                raise AssertionError("the owed cbb turn should have run first and been killed")
            monkeypatch.setattr(forecast, "forecast_from_history", real)
            continue
        reports.append(shadow.run(tmp_path, env=config, sports=order, now=iso(at), rss=lambda: 32))
    assert reports[0]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}        # run 1: skipped -> owed
    # run 2 granted cbb its owed turn and was killed inside it; run 3 must not hand cbb the first place again
    assert reports[2].get("owed_turn") != "cbb"
    assert set(reports[2]["capture_by_sport"]["cfb"]) <= {"inserted:ok", "inserted:insufficient_history"}   # cfb served
