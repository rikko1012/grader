"""Exact NHL split rechecks through the ordinary bounded GitHub worker."""
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
import json

import pytest
from requests import HTTPError, ReadTimeout, Response

from scripts import github_sport_backfill as worker
from sports.new_sports import automatic, collect, split_collect, store
from sports.tests.nhl_period_case import fixture, GAME
from sports.tests.test_collector_recovery_1226 import NOW


def observe(tracker, report):
    tracker.update("nhl", report, worker.outcome("nhl", report))


@pytest.fixture
def runner(tmp_path, monkeypatch):
    game, boxes, feed, rail, reports = fixture()
    feed["plays"].insert(1, dict(eventId=7, periodDescriptor=dict(number=1, periodType="REG"),
                                 typeCode=502, typeDescKey="faceoff", timeInPeriod="00:00",
                                 details=dict(winningPlayerId=4, losingPlayerId=6, eventOwnerTeamId=1)))
    rail["teamGameStats"] = [dict(category="faceoffWins", homeValue="1/1", awayValue="0/1")]
    path = tmp_path / "nhl" / "history.db"
    store.append(path, boxes)
    faces = [dict(gameId=GAME, gameDate=game["gameDate"], gamesPlayed=1, playerId=p,
                  teamAbbrev=team, opponentTeamAbbrev=other, totalFaceoffs=1,
                  totalFaceoffWins=w, totalFaceoffLosses=1-w)
             for p, team, other, w in [(4, "AAA", "BBB", 1), (6, "BBB", "AAA", 0)]]
    with closing(automatic.connect(tmp_path)) as db:
        automatic.seed(db, NOW.date(), NOW.timestamp()+10000)
        db.commit()
    monkeypatch.setattr(collect, "hockey_gaps", lambda *_: [])
    original = split_collect.batch
    real_tick = automatic.tick
    calls = []
    class Fake:
        remaining = 28

        def get(self, url):
            self.remaining -= 1
            calls.append(url)
            if self.fail and self.fail in url:
                raise self.exc
            if "/score/" in url:
                return json.dumps(dict(currentDate=game["gameDate"], games=[game]))
            if "/skater/faceoffwins?" in url:
                return json.dumps(dict(total=len(faces), data=faces))
            if url.endswith("/play-by-play"):
                return json.dumps(feed)
            if url.endswith("/right-rail"):
                return json.dumps(rail)
            assert url in rail["gameReports"].values()
            rows = reports["home" if "TH020412" in url else "away"]
            return "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in rows) + "</table>"

    def run(seconds, fail=None, exc=None):
        at = NOW + timedelta(seconds=seconds)
        c = Fake()
        c.fail, c.exc = fail, exc or ReadTimeout("private request")
        monkeypatch.setattr(split_collect, "batch", lambda *a, **kw: original(*a, **kw, client=c, clock=lambda:at))
        return real_tick(tmp_path, now=at.timestamp(), sport="nhl", catch_up=True, include_splits=True)

    return run, calls, path, boxes, reports, faces


@pytest.mark.parametrize("endpoint", ["/score/", "faceoffwins", "play-by-play", "right-rail", "TH020412", "TV020412"])
def test_same_request_with_reconciled_records_clears_once_after_normal_cooldown(runner, endpoint):
    run, calls, path, boxes, _, _ = runner
    retries = worker.SourceRetries()
    miss = run(0, endpoint)
    assert miss["status"] == "retry_scheduled" and miss["retry_at"] == NOW.timestamp()+300
    assert "private" not in str(miss) and "https:" not in str(miss)
    observe(retries, miss)
    assert len(retries.pending()) == 1
    cursor = path.parent / "splits" / "progress.json"
    assert not cursor.exists()
    sent = calls[:]
    assert run(299)["status"] == "idle" and calls == sent
    hit = run(300)
    assert hit["new_rows"] == hit["period_verified"] == hit["period_expected"] == len(boxes)
    assert hit["deferred"] == {} and calls[len(sent):][:len(sent)] == sent and len(calls) == len(sent)+6
    assert miss["failed_target"] in hit["verified_split_reads"] and len(hit["verified_split_reads"]) == 6
    assert json.loads(cursor.read_text())[boxes[0]["event_id"]]["score_complete"]
    for changed in (dict(sport="cfb"), dict(kind="backfill"), dict(verified_split_reads=[]),
                    dict(split_started_at=miss["retry_at"]-.1), dict(deferred={"period_partial":1}),
                    dict(period_verified=True), dict(period_verified=0), dict(pages=0), dict(error="other")):
        observe(retries, dict(hit, **changed))
    assert not retries.recovered
    observe(retries, hit)
    observe(retries, hit)
    assert retries.recovered == 1 and not retries.pending()


@pytest.mark.parametrize("cause", ["revision", "missing_away", "faceoffs", "changed_url", "unlisted"])
def test_different_or_unconfirmed_read_never_clears(runner, monkeypatch, cause):
    run, calls, path, boxes, reports, faces = runner
    tracker = worker.SourceRetries()
    miss = run(0, "faceoffwins")
    observe(tracker, miss)
    if cause == "revision":
        later = (NOW+timedelta(seconds=1)).isoformat()
        boxes[0].update(observed_at=later, known_at=later)
        boxes[0]["stats"]["hits"] += 1
        store.append(path, [boxes[0]])
    elif cause == "missing_away":
        reports["away"] = []
    elif cause == "faceoffs":
        faces.clear()
    elif cause == "changed_url":
        from urllib import parse
        encode = parse.urlencode
        monkeypatch.setattr(parse, "urlencode", lambda params: encode(dict(params, start=100)))
    elif cause == "unlisted":
        response = Response()
        response.status_code = 404
    hit = run(300, "/score/", HTTPError(response=response)) if cause == "unlisted" else run(300)
    assert miss["failed_target"] not in hit.get("verified_split_reads", [])
    observe(tracker, hit)
    assert tracker.pending() and not tracker.recovered


def test_a_repeated_timeout_is_not_erased_by_one_clean_batch(runner):
    run, *_ = runner
    tracker = worker.SourceRetries()
    observe(tracker, run(0, "right-rail"))
    observe(tracker, run(300, "right-rail"))
    assert run(899)["status"] == "idle"
    hit = run(900)
    observe(tracker, hit)
    observe(tracker, hit)
    assert tracker.recovered == 1 and tracker.pending()[0]["batches"] == 1


@pytest.mark.parametrize("code", [403, 429, 503])
def test_other_transport_failures_do_not_gain_a_timeout_receipt(runner, code):
    run, calls, *_ = runner
    response = Response()
    response.status_code = code
    response.headers["Retry-After"] = "7200"
    miss = run(0, "/score/", HTTPError(response=response))
    assert "failed_target" not in miss and len(calls) == 1
    if code in (403, 429):
        assert miss["retry_at"] >= NOW.timestamp()+7200
        assert run(7199)["status"] == "idle"


def test_day_and_revision_cohort_are_part_of_the_source_request():
    class Client:
        def get(self, url):
            return "payload"
    games = [("nhl:nhl:2025020412", "2025-12-10T21:00:00Z", "2025-12-11T22:00:00Z")]
    def tag(day="2025-12-10", cohort=games):
        reads = split_collect._SplitReads(Client(), day, cohort)
        reads.get("https://api-web.nhle.com/v1/gamecenter/2025020412/right-rail")
        return reads.returned[0]
    assert tag() != tag("2025-12-11")
    assert tag() != tag(cohort=[("nhl:nhl:2025020413", *games[0][1:])])


@pytest.mark.parametrize("case", ["exact", "partial", "uncertified", "write_failure"])
def test_same_run_summary_keeps_the_incident_and_requires_proof(tmp_path, monkeypatch, runner, case):
    run, _, _, _, reports, _ = runner
    elapsed = [0]
    def tick(path, *, sport, catch_up, include_splits):
        assert sport == "nhl" and catch_up and include_splits
        if elapsed[0] == 0:
            miss = run(0, "right-rail")
            if case == "uncertified":
                miss.pop("failed_target")  # prior failures have no identifying receipt
            return miss
        if case == "partial":
            reports["away"] = []
        if case == "write_failure":
            def fail(*args):
                raise OSError("cannot commit")
            monkeypatch.setattr(split_collect, "save", fail)
        return run(elapsed[0])
    monkeypatch.setattr(automatic, "tick", tick)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("SPORTS_DATA_DIR", str(tmp_path / "job"))
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    monkeypatch.delenv("CS2_DATA_DIR", raising=False)
    monkeypatch.setattr("sys.argv", ["backfill", "--sport", "nhl", "--minutes", "6"])
    monkeypatch.setattr(worker, "storage_check", lambda _: {"state": "ok"})
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: elapsed[0],
                        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)))
    if case == "exact":
        worker.main()
    else:
        with pytest.raises(SystemExit, match="incomplete batches"):
            worker.main()
    saved = json.loads((tmp_path / "job" / "backfill-report.json").read_text())
    assert saved["failed_batches"] == 1 + (case == "write_failure")
    assert saved["reports"][0]["error"] == "ReadTimeout" and not saved["coverage_complete"]
    assert all(r["status"] == "idle" for r in saved["reports"][1:10])
    assert saved["recovered_source_batches"] == int(case == "exact")
    assert saved["state"] == ("collecting" if case == "exact" else "attention")


@pytest.mark.parametrize("endpoint", ["faceoffwins", "play-by-play", "TV020412"])
def test_a_successful_alternate_source_cannot_repair_the_missing_original(runner, endpoint):
    run, calls, *_ = runner
    tracker = worker.SourceRetries()
    miss = run(0, endpoint)
    observe(tracker, miss)
    response = Response()
    response.status_code = 400
    # The alternate proof is valid for the game, but it never validated the
    # official skater page. GameCenter calls reuse the original requested URL.
    hit = run(300, "faceoffwins", HTTPError(response=response))
    assert hit["deferred"] == {} and hit["period_verified"] == 3 and len(hit["verified_split_reads"]) == 5
    observe(tracker, hit)
    assert tracker.recovered == int(endpoint != "faceoffwins")
    assert bool(tracker.pending()) == (endpoint == "faceoffwins")
