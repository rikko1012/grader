"""One-side projections are pregame diagnostics, never recommendations."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

from forecast_feedback import event_clock, opportunity as op, single_offer as single
from forecast_feedback.workload_evidence import response
from scripts.opportunity_report import evaluate
from sports import expansion_feedback, expansion_offers as offers, opportunity_expansion as exp
from sports.projection_candidates import soccer_tennis_single_1217 as trial
from sports.tests import test_soccer_tennis_capture_1217 as fx
from sports.tests.test_expansion_offers import ud_soccer


def _setup(tmp_path, monkeypatch, sport, side="over", price=.86, carried=False):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_ONE_SIDE", "1")
    monkeypatch.setenv(trial.SWITCH, "1")
    o, f, facts, game, root, doc = fx._install(tmp_path, monkeypatch, sport)
    if sport == "soccer":
        raw = ud_soccer(choices=("higher" if side == "over" else "lower",))
        raw["games"][0]["scheduled_at"] = fx.START
        raw["over_under_lines"][0]["options"][0]["payout_multiplier"] = price
        raw["over_under_lines"][0]["stat_value"] = f["line"]
        o, = offers.underdog_soccer(raw, fx.NOW)
        f["offer_id"] = o["offer_id"]
    else:
        o.update(platform="underdog", sides={side: {"multiplier": price}}, single_checked=True,
                 tour="atp", competition="ATP Challenger Blumenau")
        o.pop("revision")
        o = offers.finish(o)
    f.update(platform="underdog", side=side, offer_revision=o["revision"])
    if carried:
        f["made_at"] = "2026-12-16T17:38:01Z"
    board = [o, o]
    data = {exp.research.key(o): facts}
    doc["forecasts"] = {exp.forecasts.offer_key(o): f}
    monkeypatch.setattr(exp.boards, "board", lambda _: (200, {"offers": board}))
    monkeypatch.setattr(exp.research, "saved", lambda _: {"players": data})
    return o, f, facts, game, root, doc


@pytest.mark.parametrize("sport,side,price", [("soccer", "over", .86), ("tennis", "under", None)])
def test_real_schedule_reads_one_side_without_changing_member_offer(tmp_path, monkeypatch, sport, side, price):
    o, f, facts, game, root, doc = _setup(tmp_path, monkeypatch, sport, side, price)
    original = deepcopy((o, f, facts, game, doc))
    execute = expansion_feedback._opportunity_step

    def only_new(step, *args):
        if step.__name__ != "_single_roles":
            return {}
        return execute(step, *args[:-1], dict(args[-1], clock=lambda: fx.AT))

    monkeypatch.setattr(expansion_feedback, "_opportunity_step", only_new)
    stats = {}
    expansion_feedback._opportunities(root, sport, doc, stats)
    assert stats.get("single_roles", {}).get("forecast") == 1, stats
    expansion_feedback._opportunities(root, sport, doc, stats)
    assert stats["single_roles"]["repeat"] == 1
    assert not exp.history._RESEARCH_READERS
    assert original == (o, f, facts, game, doc)
    assert not (root / "forecasts.db").exists()
    assert response(root, sport, {})[1]["status"] == "no_capture"
    page = response(root, sport, {"basis": "single"})[1]
    receipt, = page["rows"]
    row = receipt["row"]
    assert row["candidate"] > 0 and single.valid(row)
    assert row["ref"] == op.digest([sport, f["id"]])
    assert row["sides_offered"] == [side] and row["side_multiplier"] == price
    assert row["offer"] == o["offer_id"] and row["revision"] == o["revision"]
    assert row["line"] == o["line"] and row["baseline"] == f["projection"]
    assert row["evidence"]["input_cutoff"] == f["made_at"]
    assert row["evidence"]["baseline_side"] == side
    assert op.ts(row["quote_until"]) == fx.AT + exp.boards.MAX_AGE
    assert {"grade", "units", "side", "raw_candidate_over", "tail_protocol", "price_law",
            "count_distribution", "raw_baseline_over"}.isdisjoint(row)
    assert "hold_probability" not in row["evidence"]
    group, = evaluate([page], now=fx.AT+1)["groups"]
    assert not group["projection_review"] and not group["probability_review"]
    assert group["actual_entry_roi"] is None and group["offered_side"] == side


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_registered_live_control_keeps_original_clock_and_never_repeats(tmp_path, monkeypatch, sport):
    o, f, _, _, root, doc = _setup(tmp_path, monkeypatch, sport, carried=True)
    assert trial.observe(root, sport, doc, clock=lambda: fx.AT)["forecast"] == 1
    page = response(root, sport, {"basis": "single"})[1]
    row = page["rows"][0]["row"]
    assert row["evidence"]["scope_protocol"] == trial.PROTOCOL
    assert row["evidence"]["cohort"] == "carried" and "-single-carried@" in row["candidate_version"]
    assert row["evidence"]["input_cutoff"] == f["made_at"]
    assert op.ts(row["baseline_at"]) < op.ts(trial.REGISTERED) < op.ts(row["issued"])
    assert trial.PROTOCOL != fx.worker.PROTOCOL
    # A moved line on the same offer with a new control must not be counted twice.
    o["line"] += 1
    o.pop("revision")
    offers.finish(o)
    f.update(made_at=fx.NOW, line=o["line"], offer_revision=o["revision"], id=f["id"] + "moved")
    doc["forecasts"] = {exp.forecasts.offer_key(o): f}
    monkeypatch.setattr(trial, "_estimate", lambda *_: pytest.fail("reread a sealed player"))
    assert trial.observe(root, sport, doc, clock=lambda: fx.AT)["repeat"] == 1
    assert response(root, sport, {"basis": "single"})[1] == page


@pytest.mark.parametrize("case", [
    "unsupported_side", "two_sides", "invalid_raw", "price_changed", "expired", "promo", "revision",
    "future_quote", "future_native", "not_current", "old_control", "old_quote", "old_publish",
    "player", "foreign_offer", "single_off", "sport_off", "disabled", "small_budget",
])
def test_block_invalid_terms_or_inputs_before_opening_history(tmp_path, monkeypatch, case):
    o, f, facts, _, root, doc = _setup(tmp_path, monkeypatch, "soccer")
    first = op.ts(trial.REGISTERED)
    now = fx.AT
    if case == "unsupported_side":
        f["side"] = "under"
    elif case == "two_sides":
        o["sides"]["under"] = {}
    elif case == "invalid_raw":
        o.pop("single_checked")
    elif case == "price_changed":
        o["sides"]["over"]["multiplier"] += .2
    elif case == "expired":
        o["observed_at"] = op.iso(now - 300)
    elif case == "promo":
        o["promotional"] = True
    elif case == "revision":
        f["offer_revision"] = "other-line"
    elif case == "future_quote":
        o["source_updated_at"] = op.iso(now + 1)
    elif case == "future_native":
        f["made_at"] = op.iso(now + 1)
    elif case == "not_current":
        doc["at"] = op.iso(now - 301)
    elif case == "old_control":
        f["made_at"] = op.iso(op.ts(single.REGISTERED) - 1)
    elif case in ("old_quote", "old_publish"):
        now = first + 5
        o["observed_at"] = op.iso(first + (-1 if case == "old_quote" else 1))
        doc["at"] = op.iso(first + (-1 if case == "old_publish" else 1))
        facts["checked_at"] = f["made_at"] = op.iso(first - 30)
    elif case == "player":
        f["identity"] = dict(f["identity"], player_id="alien")
    elif case == "foreign_offer":
        f["offer_id"] += "-other"
    elif case == "single_off":
        monkeypatch.setenv("SCOUT_OPPORTUNITY_ONE_SIDE", "0")
    elif case == "sport_off":
        monkeypatch.setenv(fx.worker.SWITCH["soccer"], "0")
    elif case == "disabled":
        monkeypatch.setenv(trial.SWITCH, "0")
    monkeypatch.setattr(trial, "_estimate", lambda *_: pytest.fail("invalid offer entered projection"))
    stats = trial.observe(root, "soccer", doc, clock=lambda: now, budget=0 if case == "small_budget" else 1)
    assert not stats.get("forecast")
    assert not (root / single.STORE / op.FILE).exists() and not (root / op.FILE).exists()


def test_offered_side_only_with_verified_result_corrections_push_and_void(tmp_path, monkeypatch):
    o, f, _, game, root, doc = _setup(tmp_path, monkeypatch, "soccer")
    assert trial.observe(root, "soccer", doc, clock=lambda: fx.AT)["forecast"] == 1
    # A later schedule sighting supplies the independent timing record.
    schedule = event_clock.log_schedule
    monkeypatch.setattr(event_clock, "log_schedule",
                        lambda *a: schedule(*a, clock=lambda: fx.AT + 33))
    game["source_status"] = "STATUS_SCHEDULED"
    assert event_clock.record("expansion", root, "soccer", [game], op.iso(fx.AT + 30))["single"]["added"] == 1
    db = root / "forecasts.db"
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("CREATE TABLE forecasts(id TEXT PRIMARY KEY,payload);"
                          "CREATE TABLE reviews(forecast_id,payload);")
        con.execute("INSERT INTO forecasts VALUES(?,?)", (f["id"], json.dumps(f)))
    receipt = response(root, "soccer", {"basis": "single"})[1]["rows"][0]["digest"]
    for i, value in enumerate([2, 0, 1, None, 3]):
        t = op.ts(o["start"]) + (5 + i) * 3600
        review = dict(forecast_id=f["id"], result_ids=["canonical"], actual=value, known_at=op.iso(t),
                      participation=["did_not_play" if value is None else "played"])
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("INSERT INTO reviews VALUES(?,?)", (f["id"], json.dumps(review)))
        status = exp.observe(root, "soccer", {}, clock=lambda: t + 5, single=True)
        assert status["corrected" if i else "settled"] == 1
        page = response(root, "soccer", {"basis": "single"})[1]
        assert page["rows"][0]["digest"] == receipt
        group, = evaluate([page], now=t+10)["groups"]
        assert group["offered_wins"] == (value in (2, 3)) and group["offered_losses"] == (value == 0)
        assert group["pushes"] == (value == 1) and group["voids"] == (value is None)
        assert group["actual_entry_roi"] is None and not group["projection_review"]
    with closing(op.reader(root / single.STORE)) as con:
        assert [r[0] for r in con.execute("SELECT status FROM results ORDER BY id")] == [
            "played", "played", "played", "void", "played",
        ]
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 1
    assert not (root / op.FILE).exists()


def test_resumes_large_board_even_when_first_slice_contains_no_new_offers(tmp_path, monkeypatch):
    o, f, _, _, root, doc = _setup(tmp_path, monkeypatch, "soccer")
    monkeypatch.setattr(trial, "MAX_SCAN", 3)
    monkeypatch.setattr(trial, "MAX_ROWS", 1)
    board = [dict(o, single_checked=False)] * 3
    for i in range(5):
        q = dict(o, offer_id="book-" + str(i))
        q.pop("revision")
        offers.finish(q)
        board.append(q)
        doc["forecasts"][exp.forecasts.offer_key(q)] = dict(
            f, id=str(i), offer_id=q["offer_id"], offer_revision=q["revision"])
    monkeypatch.setattr(exp.boards, "board", lambda _: (200, {"offers": board}))
    sealed = 0
    for i in range(12):
        status = trial.observe(root, "soccer", doc, clock=lambda: fx.AT, budget=5)
        assert status["visited"] == 3 and status["scan_deferred"] == 5
        assert status.get("forecast", 0) <= 1
        assert status["elapsed_ms"] >= status["join_ms"] >= 0
        sealed += status.get("forecast", 0)
        if i == 0:
            assert not sealed and status["ineligible_quote"] == 3
    assert sealed == 5
    page = response(root, "soccer", {"basis": "single"})[1]
    assert {v["row"]["locator"] for v in page["rows"]} == set("01234")
    assert not (root / op.FILE).exists()
    # Leave the existing clock and settlement process room before the hard stop.
    monkeypatch.setattr(op, "CAP", 2000)
    assert trial.observe(root, "soccer", doc, clock=lambda: fx.AT) == {"reserve_full": 1}
    assert response(root, "soccer", {"basis": "single"})[1] == page


def test_writer_rechecks_expiry_and_keeps_stale_quotes_out(tmp_path, monkeypatch):
    _, _, _, _, root, doc = _setup(tmp_path, monkeypatch, "soccer")
    stamps = iter([fx.AT, fx.AT + exp.boards.MAX_AGE])
    late = trial.observe(root, "soccer", doc, clock=lambda: next(stamps, fx.AT + exp.boards.MAX_AGE))
    assert late["late"] == 1 and not late.get("forecast")
    assert response(root, "soccer", {"basis": "single"})[1]["rows"] == []


def test_carried_control_loads_asof_native_issue(tmp_path, monkeypatch):
    _, f, _, _, root, doc = _setup(tmp_path, monkeypatch, "soccer", carried=True)
    live = fx.worker._inputs
    seen = []

    def inspect(con, path, sig, sport, game, people, native, *args):
        seen.append(native["made_at"])
        return live(con, path, sig, sport, game, people, native, *args)

    monkeypatch.setattr(fx.worker, "_inputs", inspect)
    assert trial.observe(root, "soccer", doc, clock=lambda: fx.AT)["forecast"] == 1
    assert seen == [f["made_at"]]
    assert op.ts(f["made_at"]) < op.ts(trial.REGISTERED)
