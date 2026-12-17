"""One physical count per player/game, priced separately at each book."""
from dataclasses import replace
import json
import math
from pathlib import Path

import pytest

from forecast_feedback import line_worker as worker
from gradecore import conditional_counts as cc, line_feedback as lf
from sports.tests.test_line_feedback_1214 import DAY, op, sample, make_source, native_store


def history(key="key"):
    return [lf.Example(key, str(i // 4), str(i), "app1", DAY-2000, DAY-1000, DAY-10,
                       8.5 + i % 3, 10 + i % 3, .75, 6 + i % 7) for i in range(96)]


def test_contract():
    file = Path(cc.__file__).with_name("conditional_counts_1217.json")
    assert lf.digest(json.loads(file.read_bytes())) == cc.PROTOCOL
    r = sample("nba", 123, DAY+1)
    key = cc.route(r)
    assert key and key == cc.route(dict(r, platform="other", candidate_version="new", line=4.5))
    for field in ("stat", "sport", "period", "version"):
        assert key != cc.route(dict(r, **{field: "other"}))
    for stat in ("rec_yds", "fantasy_goalie", "fantasy_tennis", "sets_played", "games_won"):
        assert cc.route(dict(r, sport="tennis", stat=stat)) is None


def test_one_actual_no_price_or_challenger_dependence():
    vals = history()
    fit = cc.fit(vals, "key", DAY)
    assert fit["events"] == 24 and fit["n"] == 96
    later = [replace(v, issued=DAY-1500, offer="app2", line=17.5, over=.01) for v in vals]
    assert fit == cc.fit(later + vals, "key", DAY)
    assert fit == cc.fit(vals + [replace(v, player="later", settled=DAY) for v in vals], "key", DAY)
    assert fit == cc.fit(vals + [replace(v, player="other", cohort="another") for v in vals], "key", DAY)
    assert cc.fit(vals[:59], "key", DAY)["reason"] == "pending_history"
    assert cc.fit([replace(v, event="single") for v in vals], "key", DAY)["reason"] == "pending_history"
    check = cc.fit(vals + [replace(vals[0], actual=100)], "key", DAY)
    assert check["n"] == 95 and check["conflict"] == 1
    assert cc.predict(fit, "key", "0", DAY+1, 8., 11.) == {"reason": "same_event"}
    for k,t in (("other", DAY+1), ("key", DAY-1), ("key", DAY + lf.DAY)):
        with pytest.raises(ValueError):
            cc.predict(fit, k, "next", t, 8., 11.)


def test_uniform_integral_and_push():
    # Rounded counts 0,0,0,1,2,3 with the three left observations censored.
    assert cc.distribution([.5], 3, 0.) == pytest.approx((1., .5, 0.))
    assert cc.distribution([.5], 3, 1.) == pytest.approx((1., 2/6, .5))
    assert cc.distribution([.5], 3, 1.5) == pytest.approx((1., 2/6, 4/6))
    fit = cc.fit(history(), "key", DAY)
    a = cc.predict(fit, "key", "next", DAY+1, 9., 10.)
    b = cc.predict(fit, "key", "next", DAY+1, 9.5, 10.)
    assert 0 < a["push"] < 1 and b["push"] == 0
    assert 0 < a["over"] < 1 and math.isfinite(a["point"])
    assert cc.predict(fit, "key", "next", DAY+1, 9., 10., cap=True)["over"] <= .78


@pytest.mark.parametrize("sport", sorted(op.SPORTS | {"nba", "nfl"}))
def test_signed_reader_all_sports(tmp_path, monkeypatch, sport):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "1")
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture")
    monkeypatch.setattr(op, "MIN_FREE", 0)
    path = tmp_path / op.FILE
    if sport in ("nba", "nfl"):
        native_store(path, sport)
    else:
        make_source(tmp_path, sport)
    model = worker.prepare(path, sport, DAY+101)
    row = sample(sport, 555, DAY+120)
    if sport == "tennis":
        row = dict(row, stat="aces")
    new = worker.annotate(model, row)
    assert new["baseline"] == row["baseline"] and new["candidate"] == row["candidate"]
    assert "count_distribution" not in row
    assert new["count_distribution"]["version"] == worker.COUNT_VERSION
    a = dict(row, platform="other", quote={"sides": [{"side":"over","offered":True,"multiplier":2}]})
    assert worker.annotate(model, a)["count_distribution"] == new["count_distribution"]
    assert "count_distribution" not in worker.annotate(model, dict(row, variant="goblin"))
    monkeypatch.setenv("SCOUT_COUNT_DISTRIBUTION_" + sport.upper(), "0")
    assert "count_distribution" not in worker.annotate(model, row)



def test_count_report_and_exact_identity():
    from scripts import distribution_report
    row = sample("cbb", 555, DAY+120)
    k = cc.route(row)
    model = cc.fit(history(k), k, DAY)
    est = cc.predict(model, k, row["event"], DAY+120, row["line"], row["baseline"])
    est.update(version=worker.COUNT_VERSION,day=DAY,n=model["n"],events=model["events"])
    first = dict(row,count_distribution=est)
    v = dict(verified=True,status="played",actual=8)
    entries = [(first,v),(dict(row,line=8),v),(dict(row,event="other"),v)]
    result = distribution_report.summarize(entries,"count_distribution")
    assert result["eligible"] == 3
    assert result["comparisons"]["adjusted"]["point_direction"]["n"] == 1
    assert result["comparisons"]["all"]["chance"]["adjusted"] == 1
    est["events"] = 1
    with pytest.raises(ValueError):
        distribution_report.summarize(entries,"count_distribution")



def test_latest_settlements_after_midnight_do_not_change_daily_fit(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","1")
    monkeypatch.setenv("RENDER_SERVICE_ID","fixture")
    monkeypatch.setattr(op,"MIN_FREE",0)
    make_source(tmp_path,"cbb",when=DAY + 600)
    early = worker.prepare(tmp_path/op.FILE, "cbb", DAY+3600)
    fresh = worker.prepare(tmp_path/op.FILE, "cbb", DAY + cc.WINDOW + 90)
    assert early["groups"] == fresh["groups"] == {}
    assert not early["counts"] and fresh["counts"]
    assert fresh["counts_at"] == DAY + cc.WINDOW
    original = sample("cbb", 999, DAY+1000)
    assert "count_distribution" not in worker.annotate(fresh, original)
    later = sample("cbb",999,DAY+cc.WINDOW+100)
    scored = worker.annotate(fresh,later)
    assert scored["line_feedback"]["reason"] == "no_settled_cohort"
    assert scored["count_distribution"]["n"] == 60
    assert "point" in scored["count_distribution"]
    assert worker.prepare(tmp_path/op.FILE,"cbb",DAY+cc.WINDOW+600) == fresh



def test_timeout_does_not_discard_original_calculation(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","1")
    monkeypatch.setenv("RENDER_SERVICE_ID","fixture")
    monkeypatch.setattr(op,"MIN_FREE",0)
    make_source(tmp_path,"nhl")
    path = tmp_path / op.FILE
    clock = [0.]
    def budget():
        return clock[0]
    original = cc.fit
    def secondary(*args):
        val = original(*args)
        clock[0] += 3
        return val
    with monkeypatch.context() as patch:
        patch.setattr(worker.time, "monotonic", budget)
        patch.setattr(cc, "fit", secondary)
        m = worker.prepare(path, "nhl", DAY + 25)
    assert m["counts_deferred"] and m["groups"]
    early = sample("nhl", 555, DAY+30)
    assert "line_feedback" in worker.annotate(m, early)
    assert "count_distribution" not in worker.annotate(m,early)
    recovered = worker.prepare(path,"nhl",DAY+500)
    assert recovered["groups"] == m["groups"]
    assert "count_distribution" in worker.annotate(recovered,early)
