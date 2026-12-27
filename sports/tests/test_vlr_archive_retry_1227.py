"""A VLR retry only clears the same archive request after storage. All transport is offline."""
import json
from pathlib import Path

import pytest
import requests

from scripts import github_sport_backfill as worker
from sports.new_sports import automatic, collect, vlr_priority

ORIGIN = "https://www.vlr.gg"
INDEX = ORIGIN + "/matches/results"
MATCH = ORIGIN + "/798094/example"
PAGE = '<a class="match-item" href="/798094/example"></a>'
RAW = (Path(__file__).parent / "fixtures/new_sports_1210/valorant.html").read_text("utf8")
START = 1798351139.8979745


@pytest.fixture
def runner(monkeypatch, tmp_path):
    now, calls = [START], []
    monkeypatch.setattr(worker.time, "time", lambda: now[0])
    monkeypatch.setenv("SCOUT_HISTORY_RECOVERY", "0")

    monkeypatch.setattr(worker.time, "sleep", lambda *args: None)

    def run(seconds, fail=None, *, code=500, headers=None, page=PAGE, raw=RAW, redirect=False, via=None):
        now[0] = START + seconds

        def read(url, **kwargs):
            calls.append(url)
            response = requests.Response()
            response.status_code = code if url == fail else 200
            response.url = url + ("/" if redirect and url == (fail or MATCH) else "")
            response.history = [object()] if url == via else []
            response.headers.update(headers or {})
            response.reason = "credential=secret"
            html = page if url.startswith(INDEX) else (raw(url) if callable(raw) else raw)
            response._content, response._content_consumed = html.encode(), True
            return response

        monkeypatch.setattr(requests, "get", read)
        return worker._vlr_tick(lambda *a, **kw: automatic.tick(*a, kind="archive", **kw), tmp_path)

    return run, calls


def observe(tracker, *reports):
    for r in reports:
        tracker.update("valorant", r, worker.outcome("valorant", r))


@pytest.mark.parametrize("target", [INDEX, MATCH])
def test_failed_target_needs_an_actual_clean_reread_at_deadline(runner, target):
    run, calls = runner
    tracker = worker.SourceRetries()
    miss = run(0, target)
    assert miss["failed_target"] == worker._vlr_target(target) and miss["retry_at"] == START + 300
    assert run(299.99) == {"status": "idle"}
    assert calls == ([INDEX] if target == INDEX else [INDEX, MATCH])
    hit = run(300)
    assert hit["new_rows"] == 30 and hit["verified_vlr_reads"] == list(map(worker._vlr_target, [INDEX, MATCH]))
    assert len(calls) == (3 if target == INDEX else 4)
    observe(tracker, miss)
    assert tracker.pending()[0]["target"] == miss["failed_target"]
    text = json.dumps([miss, hit, tracker.pending()])
    assert all(value not in text for value in ("secret", "https:", "example", "vlr.gg"))
    for change in (dict(vlr_started_at=miss["retry_at"] - .001), dict(vlr_started_at=float("inf")),
                   dict(verified_vlr_reads=[]), dict(fetched=True), dict(archive_page=2), dict(kind="recent"),
                   dict(sport="cod"), dict(errors=[{"reason":"completed_event_without_stats"}]),
                   dict(status="lease_lost"), dict(error="failed"), dict(unplayed_forfeits=[{}]),
                   dict(new_rows=False), dict(source_errors=["other"]), dict(deferred=True)):
        observe(tracker, dict(hit, **change))
    assert not tracker.recovered
    observe(tracker, hit, hit)
    assert tracker.recovered == 1 and not tracker.pending()
    other = worker.SourceRetries()
    observe(other, hit)
    assert not other.recovered


@pytest.mark.parametrize("options", [dict(headers={"rEtRy-AfTeR": "600"}), dict(code=403), dict(code=429),
                                     dict(code=503), dict(redirect=True), dict(via=INDEX), dict(via=MATCH)])
def test_blocked_or_redirected_never_qualifies(runner, options):
    run, calls = runner
    result = run(0, MATCH, **options)
    assert result["status"] == "retry_scheduled" and "failed_target" not in result
    assert calls == [INDEX, MATCH]
    if options.get("code") in (403, 429):
        assert run(300)["status"] == "idle"


def test_same_id_changed_request_and_existing_untagged_failures_stay_open(runner):
    run, _ = runner
    tracker = worker.SourceRetries()
    miss = run(0, MATCH)
    hit = run(300, page=PAGE.replace("example", "renamed"))
    observe(tracker, miss, hit)
    assert not tracker.recovered and tracker.pending()
    old = dict(miss)
    del old["failed_target"]
    observe(tracker, old, dict(miss, failed_target="https://user:secret@host"))
    assert "secret" not in json.dumps(tracker.pending())
    assert tracker.pending()[0]["batches"] == 1


def test_priority_event_does_not_prove_a_missing_main_box(runner, monkeypatch):
    run, _ = runner
    monkeypatch.setattr(vlr_priority, "missing", lambda *args: [(MATCH, {"id": "798094"})])
    other = PAGE.replace("798094","101")
    miss = run(0, MATCH, page=other)
    hit = run(300, page=other, raw="<html></html>")
    assert hit["errors"] and not hit.get("verified_vlr_reads")
    tracker = worker.SourceRetries()
    observe(tracker, miss, hit)
    assert not tracker.recovered


def test_mixed_batch_or_failed_storage_cannot_issue_proof(runner, monkeypatch):
    run, _ = runner
    page = PAGE.replace("798094", "101") + PAGE
    mixed = run(0, MATCH, page=page, raw="<html></html>")
    assert mixed["error"] == "HTTPError HTTP 500" and "failed_target" not in mixed
    monkeypatch.setattr(collect.store, "coverage", lambda *args: (_ for _ in ()).throw(OSError("secret")))
    broken = run(300)
    assert broken["error"] == "OSError" and not broken.get("verified_vlr_reads")


def test_repeated_server_errors_cannot_disappear_after_one_response(runner):
    run, _ = runner
    tracker = worker.SourceRetries()
    observe(tracker, run(0, MATCH), run(300, MATCH), run(900))
    assert tracker.recovered == 1 and tracker.pending()[0]["batches"] == 1


def test_later_page_requires_the_same_page_even_when_every_row_is_a_duplicate(runner):
    run, _ = runner
    assert run(0)["new_rows"] == 30
    tracker = worker.SourceRetries()
    miss = run(30, INDEX + "/?page=2")
    hit = run(330)
    assert miss["failed_target"] == "page:2" and hit["new_rows"] == 0
    assert hit["verified_vlr_reads"][0] == "page:2" and hit["archive_page"] == 2
    wrong = dict(hit, archive_page=3, verified_vlr_reads=["page:3", *hit["verified_vlr_reads"][1:]])
    observe(tracker, miss, wrong)
    assert not tracker.recovered
    observe(tracker, hit)
    assert tracker.recovered == 1


def test_priority_and_page_detail_have_distinct_receipts(runner, monkeypatch):
    run, _ = runner
    tracker = worker.SourceRetries()
    other = MATCH.replace("798094", "101")
    monkeypatch.setattr(vlr_priority, "missing", lambda *args: [(other, {"id": "101"})])
    data = lambda url: RAW.replace("798094/", "101/") if url == other else RAW
    miss = run(0, MATCH, raw=data)
    hit = run(300, raw=data)
    assert hit["related_details"] == 1 and hit["fetched"] == 1
    assert hit["verified_vlr_reads"] == list(map(worker._vlr_target, (INDEX, other, MATCH)))
    observe(tracker, miss, dict(hit, verified_vlr_reads=hit["verified_vlr_reads"][:-1], related_details=0))
    assert not tracker.recovered
    observe(tracker, hit)
    assert tracker.recovered == 1


def test_partial_player_map_is_not_a_retry_receipt(runner, monkeypatch):
    run, _ = runner
    tracker = worker.SourceRetries()
    miss = run(0, MATCH)
    parse = collect.history.vlr_match
    monkeypatch.setattr(collect.history, "vlr_match", lambda *a: parse(*a)[:-1])
    hit = run(300)
    assert hit["new_rows"] == 29 and "verified_vlr_reads" not in hit
    observe(tracker, miss, hit)
    assert not tracker.recovered and tracker.pending()


@pytest.mark.parametrize("via,redirect", [(INDEX, False), (MATCH, False), (None, True)])
def test_successful_redirect_is_not_a_receipt(runner, via, redirect):
    run, _ = runner
    tracker = worker.SourceRetries()
    miss = run(0, MATCH)
    hit = run(300, via=via, redirect=redirect)
    assert hit["new_rows"] == 30 and "verified_vlr_reads" not in hit
    observe(tracker, miss, hit)
    assert not tracker.recovered and tracker.pending()


@pytest.mark.parametrize("case", ["duplicate", "missing", "wrong", "no_stats", "bad_row",
                                  "kills_bool", "kills_nan", "kills_fraction", "kills_negative",
                                  "rounds_bool", "rounds_inf", "rounds_zero", "rounds_fraction"])
def test_bad_player_maps_never_prove_a_read_or_raise_after_storage(case):
    observer = worker._VlrArchive()
    observer.clean, observer.reads, observer.stored = True, [worker._vlr_target(MATCH)], []
    rows = [dict(event_id="valorant:vlr:798094", player_id="valorant:vlr:" + str(i+1), scope="map1",
                 context=dict(completed=True), stats=dict(kills=0, rounds=18)) for i in range(10)]
    if case == "duplicate":
        rows.append(rows[0])
    elif case == "missing":
        rows[0].pop("player_id")
    elif case == "wrong":
        rows[0]["event_id"] = "valorant:vlr:101"
    elif case == "no_stats":
        rows[0]["stats"] = None
    elif case == "bad_row":
        rows[0] = None
    else:
        field, reason = case.split("_")
        rows[0]["stats"][field] = dict(bool=True, nan=float("nan"), inf=float("inf"),
                                       fraction=0.5, negative=-1, zero=0)[reason]
    observer.vlr_stored("798094", rows)
    assert not observer.clean and not observer.stored
