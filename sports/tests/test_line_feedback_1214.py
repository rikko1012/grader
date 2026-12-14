"""Synthetic clocks and matched observations for a private estimate only."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import hashlib
import json
import sqlite3
import time

import pytest

from forecast_feedback import opportunity as op, line_worker as worker, tail_probability as tail, event_clock
from gradecore import line_feedback as lf
from sports.model import fwdrec

DAY = int(op.ts("2026-12-19T00:00:00Z"))
AT = DAY - 5000


def observations():
    # 15 events with four players each. All get one degree of vote.
    return [
        lf.Example(
            "group",
            "g" + str(i // 4),
            str(i),
            "id" + str(i),
            AT,
            AT + 60,
            AT + 1900,
            10,
            12,
            0.8,
            9 if i % 4 else 11,
        )
        for i in range(60)
    ]


def estimate(model, **changes):
    params = dict(cohort="group", issued=DAY + 1, event="next", point=12, line=10, over=0.8)
    return lf.estimate(model, **dict(params, **changes))


def test_registered_before_fit_and_bounded_warmup():
    path = Path(__file__).parents[2] / "gradecore" / "line_feedback_1214.json"
    text = path.read_text(encoding="utf-8")
    assert hashlib.sha256(text.encode()).hexdigest() == lf.PROTOCOL
    assert json.loads(text)["registered"] == lf.REGISTERED
    assert json.loads(text)["parent"] == op.PROTOCOL
    rows = observations()
    model = lf.fit(rows, "group", DAY)
    out = estimate(model)
    assert out["point_sample"] == out["probability_sample"] == [60, 15]
    # Weighted residual shrunk by 30 event units. No roster-size boost.
    assert out["point"] == pytest.approx(12 - 2.5 / 3)
    assert 0.25 < out["over"] < 0.8
    extra = [replace(x, player="a" + x.player, offer="a" + x.offer) for x in rows[:4]] * 3
    repeated = estimate(lf.fit(rows + extra, "group", DAY))
    assert repeated["point"] == pytest.approx(out["point"])
    assert repeated["over"] == pytest.approx(out["over"])
    assert estimate(lf.fit(rows[:-1], "group", DAY))["reason"] == "warmup"
    assert estimate(lf.fit([replace(x, event="only") for x in rows], "group", DAY))["reason"] == "warmup"
    assert estimate(model, event="g1")["reason"] == "same_event"
    assert estimate(lf.fit(rows, "group", DAY, exclude={"g1"}))["reason"] == "warmup"
    assert estimate(model, over=None).get("over") is None
    assert estimate(model, point=None).get("point") is None
    with pytest.raises(ValueError):
        estimate(model, issued=DAY - 1)
    with pytest.raises(ValueError):
        estimate(model, issued=DAY + lf.DAY)
    with pytest.raises(ValueError):
        estimate(model, cohort="wrong")


def test_push_and_revision_safety():
    rows = observations()
    model = lf.fit(rows, "group", DAY)
    new = replace(rows[0], actual=10, settled=DAY - 50)
    updated = lf.fit([new] + rows, "group", DAY)
    assert updated["point"]["offers"] == 60 and updated["probability"]["offers"] == 59
    assert "over" not in estimate(updated)
    assert estimate(updated)["point"] != estimate(model)["point"]
    for bad in [
        replace(new, cohort="other"),
        replace(new, settled=DAY),
        replace(new, start=AT),
        replace(new, settled=AT + 50),
        replace(new, issued=AT + 5, offer="later"),
        replace(new, start=DAY - 57 * lf.DAY, issued=DAY - 58 * lf.DAY),
    ]:
        assert lf.fit(rows + [bad], "group", DAY) == model
    with pytest.raises(ValueError):
        lf.fit(rows + [replace(rows[1], actual=0)], "group", DAY)
    assert estimate(model, cap=True, over=1)["over"] == 0.78


def sample(sp, i, at, kind="production"):
    number = 100 + i // 4
    event = {
        "tennis": f"atp:atp:espn:atp:1:{number}",
        "soccer": f"eng.1:soccer:espn:eng.1:{number}",
        "cs2": f"hltv:{number}",
        "dota": str(number),
        "lol": f"lol:{number}",
    }.get(sp, sp + ":" + event_clock.SOURCES.get(sp, "espn") + ":" + str(number))
    row = op.prediction(
        sport=sp if sp in op.SPORTS else "cbb",
        event=event,
        player=str(i),
        stat="stat",
        period="full",
        platform="underdog",
        offer="o" + str(i),
        revision="rev",
        line=10,
        base=12,
        model="v",
        variant="target",
        baseline_at=op.iso(at - 10),
        known=op.iso(at - 1),
        start=op.iso(at + 900),
        ref="ref" + str(i),
        result=op.estimate(11),
        quote=("standard", ["over", "under"], op.iso(at - 12)),
    )
    row.update(sport=sp, environment=kind, issued=op.iso(at))
    return tail.attach(row, (0.8, 0.2, 0), "example", lambda: (0.6, 0.4, 0))


@pytest.fixture(autouse=True)
def production(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "1")
    monkeypatch.setattr(op, "MIN_FREE", 0)


def make_source(path, sport="cbb", n=64, when=AT):
    examples = [sample(sport, i, when) for i in range(n)]
    summary = op.write(path, examples, budget=20, clock=lambda: when)
    assert summary["forecast"] == n
    first = sport in event_clock.FIRST
    observed = when + 1000 if first else when + 100
    proofs = {
        r["event"]: event_clock._proof(sport, r["event"], first, op.iso(observed), r["start"], r["event"])
        for r in examples
    }
    # Include one missing timing witness.
    if n == 64:
        proofs.pop(examples[-1]["event"])
    event_clock._persist(path, sport, proofs, clock=lambda: observed + 1)
    results = [op.resolution(sport, "ref" + str(i), 9 if i % 4 else 11, op.iso(when + 1400)) for i in range(n)]
    assert op.write(path, outcomes=results, budget=20, clock=lambda: when + 1600)["settled"] == n
    return examples


@pytest.mark.parametrize("sport", sorted(op.SPORTS))
def test_twelve_native_sources_use_verified_results_only(sport, tmp_path, monkeypatch):
    examples = make_source(tmp_path, sport)
    model = worker.prepare(tmp_path / op.FILE, sport, DAY + 5)
    assert model["rows"] == 60
    current = sample(sport, 999, DAY + 100)
    assert worker.annotate(model, current)["line_feedback"]["point"] < 12
    assert "line_feedback" not in current
    assert worker.annotate(model, dict(current, sides_offered=["over"])) == dict(
        current, sides_offered=["over"]
    )
    with monkeypatch.context() as m:
        m.setattr(op.time, "time", lambda: DAY + 101)
        assert op.write(tmp_path, [current], clock=lambda: DAY + 101, budget=1)["forecast"] == 1
    with closing(op.reader(tmp_path)) as db:
        saved = op.verified(
            *db.execute("SELECT body,receipt FROM pairs WHERE k=?", (op.identity(current),)).fetchone()
        )["forecasts"][0]
    assert saved["line_feedback"]["point"] < 12 and saved["baseline"] == 12 and saved["candidate"] == 11
    # A verified void discovered after training cannot leak into today's sealed estimates.
    late = op.resolution(sport, "ref0", None, op.iso(DAY + 10), void=True)
    assert op.write(tmp_path, outcomes=[late], clock=lambda: DAY + 150)["corrected"] == 1
    assert worker.train(tmp_path / op.FILE, sport, DAY, time.monotonic() + 4) == model
    assert worker.prepare(tmp_path / op.FILE, sport, DAY + 155) == model
    tomorrow = worker.prepare(tmp_path / op.FILE, sport, DAY + lf.DAY + 5)
    assert tomorrow["rows"] == 59
    assert worker.match(tomorrow, current) is None
    assert all("line_feedback" not in r for r in examples)


def native_store(path, sport):
    prefix = worker.NATIVE[sport]
    with closing(fwdrec.db(prefix, path)) as con, con:
        group = [
            dict(sample(sport, i, AT), first_observation=True, baseline_forecast_id=f"b{i}") for i in range(60)
        ]
        sealed = op.iso(AT + 1)
        digest = op.digest(dict(registered=op.REGISTERED, sealed=sealed, forecasts=group))
        con.execute(
            f"INSERT INTO {prefix}_seals VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                "batch",
                op.PROTOCOL,
                op.REGISTERED,
                sealed,
                digest,
                len(group),
                op.iso(AT),
                "stat",
                "v",
                "target",
            ),
        )
        for i, r in enumerate(group):
            con.execute(
                f"INSERT INTO {prefix}_rows VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(i),
                    "batch",
                    i,
                    r["offer"],
                    r["event"],
                    r["player"],
                    "stat",
                    "underdog",
                    10,
                    r["issued"],
                    r["start"],
                    r["candidate"],
                    None,
                    op.encode(r),
                    "detail",
                    "body",
                ),
            )
            result = {
                k: r[k]
                for k in op.IDENTITY
                + ("line", "protocol", "issued", "version", "candidate_version", "baseline_forecast_id")
            }
            result.update(
                available=op.iso(AT + 1500),
                actual=9 if i % 4 else 11,
                status="played",
                sealed=sealed,
                timing_unresolved=False,
                scheduled_start_changed=False,
                scheduled_start=r["start"],
                actual_start=dict(not_started_seen_at=op.iso(AT + 65)),
            )
            con.execute(
                "INSERT INTO fwd_results VALUES(?,?,?,?,?,?,?,?)",
                (prefix, str(i), r["event"], "stat", op.iso(AT + 1600), "played", 0, op.encode(result)),
            )


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_native_response_and_cache_day(sport, tmp_path, monkeypatch):
    path = tmp_path / "shadow.db"
    native_store(path, sport)
    data = worker.prepare(path, sport, DAY + 100)
    assert data["rows"] == 60
    row = sample(sport, 500, DAY + 100)
    assert worker.match(data, row)["point"] < 12
    changed = worker.annotate(data, row)
    assert changed["line_feedback"]["probability_sample"] == [60, 15]
    assert fwdrec._forecast_content(row) == fwdrec._forecast_content(changed)
    assert worker.match(data, dict(row, first_observation=False)) is None
    assert worker.match(data, dict(row, variant="demon")) is None
    assert worker.match(data, dict(row, version="next"))["reason"] == "no_settled_cohort"
    assert (
        worker.match(data, dict(row, quote=dict(sides=[dict(side="over", multiplier=2, offered=True)])))[
            "reason"
        ]
        == "no_settled_cohort"
    )
    # Regenerating a broken disposable cache leaves all signed receipts intact.
    path.with_name("line-feedback-" + sport + ".json").write_bytes(b"{")
    assert worker.prepare(path, sport, DAY + 250) == data
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    assert worker.prepare(path, sport, DAY + 500) is None


def test_bad_receipt_and_disabled_experiment_do_not_stop_base_rows(tmp_path, monkeypatch):
    make_source(tmp_path)
    current = sample("cbb", 1001, DAY + 100)
    monkeypatch.setattr(worker, "train", lambda *args: (_ for _ in ()).throw(sqlite3.OperationalError("busy")))
    monkeypatch.setattr(op.time, "time", lambda: DAY + 100)
    report = op.write(tmp_path, [current], clock=lambda: DAY + 100)
    assert report["forecast"] == 1 and report["line_fit_deferred"] == 1
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    assert op.write(tmp_path, [sample("cbb", 1005, DAY + 100)], clock=lambda: DAY + 100)["forecast"] == 1


def test_result_resolution_uses_reference_index_with_large_unrelated_table(tmp_path):
    # A sport index lookup scans the whole slate for every correction.
    # Enforce a bounded instruction count rather than a machine-dependent time.
    with closing(sqlite3.connect(tmp_path / op.FILE)) as con, con:
        op._schema(con)
        con.executemany(
            "INSERT INTO pairs VALUES(?,?,?,?,?,?,?)",
            [(j.to_bytes(4, "big"), "cbb", "ref" + str(j), AT, AT - 1, b"", "") for j in range(4000)],
        )
        operations = []
        con.set_progress_handler(lambda: operations.append(True) or 0, 100)
        assert op._resolve(con, ("cbb", "ref987", 4, AT + 100, "played"), lambda: AT + 200) == "settled"
        con.set_progress_handler(None, 0)
        assert len(operations) < 8
    assert op.sealed_times(tmp_path, "cbb", ["ref987", "ref2345"]) == dict(ref987=AT - 1, ref2345=AT - 1)


def test_replay_is_time_ordered_and_holds_same_event_out():
    from scripts.line_feedback_replay import replay

    known = observations()
    test = replace(known[0], issued=DAY + 15, start=DAY + 3600, settled=DAY + 7200, event="new", player="only")
    prediction = list(replay(known + [test], False))[-1][1]
    assert "point" in prediction and "over" in prediction
    assert list(replay([replace(test, actual=999), *known], False))[-1][1] == prediction
    assert list(replay([*known, replace(test, event="g2")], False))[-1][1]["reason"] == "warmup"
    assert (
        list(replay([*known[:-1], replace(known[-1], settled=DAY + 1), test], False))[-1][1]["reason"]
        == "warmup"
    )


def test_daily_report_reconciles_every_outcome_and_rejects_tampering(tmp_path):
    from scripts.line_feedback_report import summarize

    make_source(tmp_path)
    model = worker.prepare(tmp_path / op.FILE, "cbb", DAY + 5)

    def choice(i):
        return worker.annotate(model, sample("cbb", 900 + i, DAY + 500 + i))

    entries = [
        (choice(i), dict(verified=i != 2, status="played", actual=v)) for i, v in enumerate([9, 11, 4, 10])
    ]
    entries += [(choice(4), None), (choice(5), dict(verified=True, status="void", actual=None))]
    entries += [(dict(choice(0), offer="copy"), dict(verified=True, status="played", actual=9))]
    summary = summarize(entries)
    assert not summary["automatic_release"] and summary["actual_entry_roi"] is None
    (result,) = summary["cohorts"]
    assert result["offers"] == 6 and result["counts"]["later_offer_for_player"] == 1
    assert result["panels"]["point_all"]["n"] == 3 and result["panels"]["over_all"]["n"] == 2
    for k, v in (("day", DAY - 86400), ("point_sample", [60, 14]), ("cohort", "v2"), ("over", 1.05)):
        altered = choice(0)
        altered["line_feedback"][k] = v
        with pytest.raises(ValueError):
            summarize([(altered, None)])


def test_asof_replay_handles_actual_record_without_point_or_economic_claim():
    from scripts.line_feedback_replay import study

    archive = [
        dict(
            s="tennis",
            event=r.event,
            player=r.player,
            id=r.offer,
            v="v2",
            variant="unknown",
            line=r.line,
            at=r.issued,
            t=r.start,
            settled=r.settled,
            actual=r.actual,
            p=r.over,
            stat="games_won",
            period="set1",
            app="underdog",
            outcome="over" if r.actual > r.line else "under",
        )
        for r in observations()
    ]
    later = dict(archive[0], event="ep2", id="new", at=DAY + 15, t=DAY + 3600, settled=DAY + 7500)
    report, counts = study(archive + [later], "tennis")
    assert counts["unknown_terms_existing_predictions_only"] == 61
    assert all(row["metric"] == "over" and row["actual_entry_roi"] == "unavailable" for row in report)
    assert report[-1]["n"] == 1 and report[-1]["adjusted"] == 1
