"""Coverage debt follows a completely missed slate without changing admission or pricing."""

from collections import Counter
from contextlib import closing
from datetime import timedelta

from sports.new_sports import shadow, store
from sports.tests.test_new_sports_shadow_1211 import NOW, ON, build, game, iso, offer, receipts


def _passes(folder, rescue, owed="1"):
    order = ("cfb", "wnba", "cbb")
    config = dict(ON, SCOUT_NS_RESCUE_ROTATION=rescue, SCOUT_NS_OWED_TURN=owed)   # svc-1220: owed turn (own test)
    with closing(shadow._ledger(folder / shadow.LEDGER)) as db:
        # A CBB population is too costly for a late turn. Its first turn is
        # protected by the normal worker even when a cold load was expensive.
        shadow._set_cursor(db, "warm_seconds:cbb", 110)
    store.append(
        folder / "cbb" / "history.db",
        [game(f"q{j}", i, pts=10 + j % 3, sport="cbb") for j in range(12) for i in range(6)]
        + [game("p1", i, pts=16, sport="cbb") for i in range(10)],
    )
    reports = []
    for idx in range(2):
        at = NOW + timedelta(minutes=5 * idx)
        for sport in order:
            oid = "fresh" if sport == "wnba" and idx else "first"
            row = offer(oid=oid, sport=sport)
            row["observed_at"] = iso(at - timedelta(minutes=1))
            if sport == "cfb":
                row.update(stat="pass_att", role="QB")
            build(folder, [row], at=at, sport=sport, history=not idx)
        reports.append(shadow.run(folder, env=config, sports=order, now=iso(at), rss=lambda: 32))
    return reports, receipts(folder)


def test_retry_missed_slate_before_already_served_sport(tmp_path):
    current = tmp_path / "current"
    prior = tmp_path / "prior"
    current.mkdir()
    prior.mkdir()
    live, new = _passes(current, "1")
    old, base = _passes(prior, "0", owed="0")       # the code before both rules
    assert old[0]["capture_by_sport"] == live[0]["capture_by_sport"]
    assert old[0]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    assert old[0]["capture_by_sport"]["wnba"] == {"inserted:ok": 1}
    assert old[1]["capture_order"][0] == "wnba"
    assert old[1]["capture_by_sport"]["cbb"] == {"not_attempted_budget": 1}
    assert live[0]["capture_resume"] == "cbb"
    assert live[1]["capture_order"][0] == "cbb"
    assert live[1]["capture_by_sport"]["wnba"] == {"inserted:ok": 1}
    assert [r for r in new if r["sport"] != "cbb"] == base
    assert live[1]["capture_by_sport"]["cbb"] == {"inserted:ok": 1}
    assert len(new) == len(base) + 1
    assert sum(r["sport"] == "cbb" for r in new) == 1


def test_only_a_complete_success_can_yield_and_only_to_a_whole_miss():
    order = ("nhl", "valorant", "cbb", "cfb")
    queue = {s: [1, 2] for s in order}
    results = Counter(
        {("valorant", "inserted:ok"): 1, ("valorant", "duplicate:ok"): 1, ("cbb", "not_attempted_budget"): 2}
    )
    assert shadow._resume_unserved(order, 1, queue, results) == 2
    for cause in ("inserted:insufficient_history", "archive_required", "not_attempted_budget"):
        missing = results.copy()
        missing["valorant", "inserted:ok"] -= 1
        missing["valorant", cause] += 1
        assert shadow._resume_unserved(order, 1, queue, missing) == 1
    for delta in (
        {("cbb", "not_attempted_budget"): 0},
        {("cbb", "not_attempted_budget"): 1},
        {("valorant", "not_attempted_max_offers"): 1},
    ):
        changed = results.copy()
        for key, value in delta.items():
            changed[key] = value
        assert shadow._resume_unserved(order, 1, queue, changed) == 1


def test_empty_and_newly_active_sports_keep_their_place():
    order = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")
    queue = {"cbb": [1], "nhl": [1], "valorant": [1]}
    results = Counter({("valorant", "inserted:ok"): 1, ("cbb", "not_attempted_budget"): 1})
    # Advance past fully served VAL, leaving CoD and WNBA first if they return.
    assert shadow._resume_unserved(order, 5, queue, results) == 6
    assert shadow._resume_unserved(order, 6, queue, results) == 6
    assert shadow._resume_unserved(("cbb",), 0, queue, results) == 0


def test_seven_active_sports_skip_only_the_completed_prefix():
    from sports.new_sports.catalog import NEW_SPORTS

    for cursor in range(len(NEW_SPORTS)):
        for prefix in range(len(NEW_SPORTS) - 1):
            order = NEW_SPORTS[cursor:] + NEW_SPORTS[:cursor]
            queues = {name: [1] for name in order}
            outcomes = Counter({(name, "inserted:ok"): 1 for name in order[:prefix]})
            outcomes[order[prefix], "not_attempted_budget"] = 1
            result = shadow._resume_unserved(NEW_SPORTS, cursor, queues, outcomes)
            assert NEW_SPORTS[result] == order[prefix]


def test_optional_resume_busy_keeps_original_turn(tmp_path, monkeypatch):
    import sqlite3

    original = shadow._set_cursor
    failed = False

    def busy(con, key, value):
        nonlocal failed
        if key == "capture_sport" and value == 2 and not failed:
            failed = True
            raise sqlite3.OperationalError("database is locked")
        return original(con, key, value)

    monkeypatch.setattr(shadow, "_set_cursor", busy)
    reports, _ = _passes(tmp_path, "1")
    assert reports[0]["capture_resume_error"] == "OperationalError"
    assert reports[1]["capture_order"][0] == "wnba"
    assert reports[1]["capture_by_sport"]["wnba"] == {"inserted:ok": 1}
