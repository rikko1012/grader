"""The independent expansion trial observes only a published, exact, current quote."""

import json
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

from forecast_feedback import opportunity as op, workload_evidence as evidence
from sports.new_sports import forecast, member, store, published_trials as pt
from scripts import opportunity_report
from sports.tests import test_new_sports_member_1211 as mb
from sports.tests.test_workload_1214 import data, STATS, BASE, T

NOW = BASE + 1320


def scene(root, monkeypatch, sport="cbb", single=False):
    monkeypatch.setattr(pt, "_space", lambda size: True)
    monkeypatch.setenv("SCOUT_NEW_SPORTS_SHADOW", "1")
    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    monkeypatch.setenv(member.switch_name(sport), "1")
    at = datetime.fromtimestamp(NOW, timezone.utc)
    monkeypatch.setattr(mb, "NOW", at, raising=False)
    monkeypatch.setattr(mb, "START", at + timedelta(hours=2), raising=False)
    f, games = data(sport)
    platform = "underdog" if single else "prizepicks"
    o = mb.offer(
        sport=sport,
        stat=f["market"],
        line=f["line"],
        scope=f["period"],
        platform=platform,
        sides=("under",) if single else ("over", "under"),
    )
    prior = dict(o, observed_at=T)
    ident = mb.proof(prior)
    ident.update(team_id=1, opponent_id=2, checked_at=T)
    ident["proof"].update(event_observed_at=T, player_observed_at=T)
    for g in games:
        g["player_id"] = ident["player_id"]
    receipt = mb.receipt(prior, ident=ident)
    q, h, t = forecast.quote_of(prior, T)
    receipt.update(
        quote=q,
        quote_hash=h,
        quote_known_at=t,
        forecast_at=T,
        captured_at=op.iso(BASE + 1),
        inputs_known_through=T,
        prior=f["prior"],
        outcome_probs=dict(over=71 / 81, under=10 / 81, push=0),
        pmf=[1 / 81] * 81,
    )
    receipt["shadow"]["title_id"] = 3
    receipt["inputs"] = []
    mb.offers_file(root, sport, [o], platform, source=False)
    mb.source_ok(root, sport, at - timedelta(minutes=3))
    assert forecast.capture(root / forecast.DB_NAME, receipt, captured_at=receipt["captured_at"]) == "inserted"

    def history(path, s, p, limit, as_of):
        assert s == sport and p == ident["player_id"] and as_of == T and limit == 500
        return games

    monkeypatch.setattr(store, "history", history)
    report = member.run(root, now=at, sports=[sport])
    assert report["sports"][sport]["counts"]["rows_joined"] == 1, report
    return report


def run(root, report, stamp=NOW + 1, **kw):
    return pt.run(root, report, clock=lambda: stamp, budget=3, **kw)


@pytest.mark.parametrize("sp", list(STATS))
@pytest.mark.parametrize("single", [True, False])
def test_first_fresh_observation(tmp_path, monkeypatch, sp, single):
    report = scene(tmp_path, monkeypatch, sp, single)
    before = (tmp_path / sp / member.SNAPSHOT_NAME).read_bytes()
    runs = run(tmp_path, report)
    basis = "published_side" if single else "published"
    code, page = evidence.response(tmp_path, sp, {"basis": basis})
    assert code == 200 and len(page["rows"]) == 1, (runs, page)
    fact = page["rows"][0]
    r = fact["row"]
    assert r["candidate"] is not None and r["baseline_at"] == T and r["quote_at"] == op.iso(NOW - 30)
    assert r["published_at"] == op.iso(NOW) and fact["sealed"] == op.iso(NOW + 1)
    assert r["sides_offered"] == (["under"] if single else ["over", "under"])
    assert ("raw_candidate_over" in r) is (not single)
    assert (tmp_path / sp / member.SNAPSHOT_NAME).read_bytes() == before
    assert not (tmp_path / op.FILE).exists()
    run(tmp_path, report, NOW + 5)
    assert evidence.response(tmp_path, sp, {"basis": basis})[1] == page
    summary = opportunity_report.evaluate([page], now=NOW + 10)
    assert summary["selected"] == 1 and summary["automatic_release"] is False
    code, bad = evidence.response(tmp_path, sp, {"basis": "production"})
    assert code == 200 and bad["rows"] == []
    page["basis"] = "single" if single else "production"
    with pytest.raises(ValueError):
        opportunity_report.evaluate([page], now=NOW + 10)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("offer.revision", "new"),
        ("offer.start", T),
        ("offer.line", 10.5),
        ("offer.sport", "nhl"),
        ("offer.sides", {"over": {}}),
        ("offer.scope", "first_half"),
        ("offer.variant", "demon"),
        ("offer.observed_at", T),
        ("offer.player_id", "other"),
        ("identity.proof_sha256", "bad"),
        ("identity.event_id", "other"),
        ("forecast.p_over", 0.2),
        ("forecast.projection", 14),
        ("forecast.quote_hash", "wrong"),
        ("forecast.version", "wrong"),
        ("join.forecast_receipt_id", "new"),
        ("join.quote_fresh", False),
        ("join.forecast_confirmed_at", op.iso(NOW + 5)),
        ("join.source_checked_at", op.iso(NOW - 99999)),
        ("join.expires_at", op.iso(NOW + 1)),
    ],
)
def test_refuse_unmatched(tmp_path, monkeypatch, field, bad):
    report = scene(tmp_path, monkeypatch)
    path = tmp_path / "cbb" / member.SNAPSHOT_NAME
    doc = json.loads(path.read_bytes())
    cat, key = field.split(".")
    doc["rows"][0][cat][key] = bad
    member.write(path, doc)
    run(tmp_path, report)
    assert not evidence.response(tmp_path, "cbb", {"basis": "published"})[1]["rows"]


def test_no_stale_data_or_member_path(tmp_path, monkeypatch):
    report = scene(tmp_path, monkeypatch)
    assert not (tmp_path / pt.pub.STORES["published"]).is_dir()
    assert run(tmp_path, report, NOW + 200).get("forecast", 0) == 0
    monkeypatch.setenv("SCOUT_PUBLISHED_TRIALS", "0")
    assert run(tmp_path, report) == {}
    assert not (tmp_path / pt.pub.STORES["published"] / op.FILE).exists()


def test_status_keeps_counters_private(tmp_path):
    from sports.new_sports import capture_health

    sample = dict(
        now=T,
        workload_retry={
            "capture": {"scanned": 17, "forecast": 7, "not_a_counter": 64},
            "results": {"rejected": 1},
        },
        one_side={"error": "private sample"},
        workload={"excluded": {"ignored": 7}, "forecast": 2, "private": 3},
    )
    (tmp_path / "shadow-runs.jsonl").write_text(json.dumps(sample) + "\n")
    result = capture_health.shadow_status(tmp_path)
    assert result["workload_retry"]["capture"] == {"scanned": 17, "forecast": 7}
    assert result["workload"] == {"forecast": 2, "excluded": 7, "failed": False}
    assert result["one_side"] == {"failed": True}
    assert "private" not in str(result)


def test_member_path_and_pressure_switches(tmp_path, monkeypatch):
    report = scene(tmp_path, monkeypatch)
    with monkeypatch.context() as mp:
        mp.setattr(pt, "_space", lambda n: False)
        assert run(tmp_path, report)["memory_deferred"] == 1
    for flag in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_NEW_SPORTS_SHADOW",
        member.SNAPSHOT_ENV,
        member.switch_name("cbb"),
        "SCOUT_OPPORTUNITY_CBB",
    ):
        with monkeypatch.context() as mp:
            mp.setenv(flag, "0")
            assert not run(tmp_path, report)
    assert not (tmp_path / pt.pub.STORES["published"]).exists()
    assert run(tmp_path, report)["forecast"] == 1


def test_clock_arrives_separately_after_publication(tmp_path, monkeypatch):
    from forecast_feedback import event_clock

    report = scene(tmp_path, monkeypatch)
    assert run(tmp_path, report)["forecast"] == 1
    visited = []

    def capture(kind, folder, sport, events):
        visited.append(folder)
        return {"added": 1}

    monkeypatch.setattr(event_clock, "_record", capture)
    event_clock.record("schedule", tmp_path, "cbb", [])
    assert visited == [tmp_path, tmp_path / pt.pub.STORES["published"]]


def test_registered_and_result_identity(tmp_path, monkeypatch):
    assert op.digest(json.loads(Path("gradecore/published_trials_1214.json").read_text())) == pt.pub.PROTOCOL
    report = scene(tmp_path, monkeypatch)
    run(tmp_path, report)
    folder = tmp_path / pt.pub.STORES["published"]
    with closing(op.reader(folder)) as con:
        loc = json.loads(con.execute("select locator from pending").fetchone()[0])
    platform, offer, event, player, _, _, stat, scope, line = loc["identity"][:9]
    from sports.new_sports import settle

    path = tmp_path / settle.DB_NAME
    # Exercise identity checks with an append-only receipt chain. Both
    # the bounded reader and the original reader must reject the bad ID.
    result = dict(
        settle_version=settle.VERSION, outcome="win", reason=None, rule="test",
        revisions=[],
        platform=platform,
        sport="cbb",
        offer_id=offer,
        side="over",
        line=line,
        status="win",
        event_id=event,
        player_id="wrong",
        stat=stat,
        scope=scope,
        value=12,
        settled_at=op.iso(NOW + 9900),
        shadow={"clock": "wall", "forecast_inputs_hash": loc["inputs"]},
    )
    assert settle.record(path, result) == "inserted"

    def latest():
        return evidence.response(tmp_path, "cbb", {"basis": "published"})[1]["rows"][0]["result"]

    run(tmp_path, report, NOW + 10000)
    assert latest() is None
    result.update(player_id=player, settled_at=op.iso(NOW + 19000),
                  revisions=[dict(scope=scope, revision="fixed", observed_at=op.iso(NOW + 18000))])
    assert settle.record(path, result) == "correction"
    run(tmp_path, report, NOW + 20000)
    assert latest()["actual"] == 12
    result.update(value=11, settled_at=op.iso(NOW + 21000))
    assert settle.record(path, result) == "correction"
    run(tmp_path, report, NOW + 86400)
    assert latest()["actual"] == 11
    with closing(op.reader(folder)) as con:
        assert con.execute("select count(*) from results").fetchone() == (2,)
