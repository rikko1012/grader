"""GitHub-only soccer archive retries use a committed historical day, never aggregate counts."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from scripts import github_sport_backfill as worker
from sports import expansion_history as h, net

DAY = "20260929"


def failed():
    return dict(storage="ok", records=2811, errors=["HttpError"], phases=dict(live="ok", backfill="partial"),
                source_errors=[dict(stage="scoreboard", competition="all", type="HttpError",
                                    subject=DAY, deferred=False)])


def good():
    return dict(storage="ok", records=962, errors=[], source_errors=[], phases=dict(live="ok", backfill="ok"),
                archive_scoreboard=dict(competition="all", date=DAY, stored_finals=1))


def update(tracker, report, sport="soccer"):
    tracker.update(sport, report, worker.outcome(sport, report))


@pytest.mark.parametrize("change", [
    dict(competition="eng.1"), dict(type=None), dict(stage="summary"), dict(deferred=True),
    dict(http=403), dict(http=429), dict(http=503), dict(subject="20260230"), dict(subject="20260929-20261001"),
])
def test_only_one_sent_archive_failure_is_eligible(change):
    t = worker.SourceRetries()
    r = failed()
    r["source_errors"][0].update(change)
    update(t, r)
    update(t, good())
    assert not t.pending() and not t.recovered


def test_mixed_and_live_errors_stay_visible():
    t = worker.SourceRetries()
    for r in [dict(failed(), storage="backfill_paused"), dict(failed(), errors=["HttpError", "OSError"]),
              dict(failed(), source_errors=failed()["source_errors"] * 2), dict(failed(), errors=[None]),
              dict(failed(), phases=dict(live="partial", backfill="ok")),
              dict(failed(), sources={"other": {"errors": ["HttpError"]}})]:
        update(t, r)
    update(t, good())
    assert not t.pending() and not t.recovered


def test_only_clean_same_day_same_competition_and_sport_can_reconcile_once():
    t = worker.SourceRetries()
    update(t, failed())
    update(t, failed())
    update(t, good(), "tennis")
    assert t.pending() == [dict(sport="soccer", source="espn_scoreboard", target="all:" + DAY, batches=1)]
    for change in (dict(date="20260930"), dict(competition="eng.1"), dict(stored_finals=True), dict(stored_finals=0)):
        update(t, dict(good(), archive_scoreboard=dict(good()["archive_scoreboard"], **change)))
    for change in (dict(archive_scoreboard=None), dict(storage="full"), dict(records=0), dict(stopped="sigterm"),
                   dict(errors=["ValueError"]), dict(source_errors=["summary"]), dict(phases={"live":"ok"})):
        update(t, dict(good(), **change))
    assert not t.recovered and t.pending()
    update(t, good())
    update(t, good())
    assert t.recovered == 1 and not t.pending()


def final():
    sides = [dict(type="team", id=str(i), team=dict(displayName=team, abbreviation=team[:3]),
                  score=str(i), homeAway=side) for i, team, side in [(1, "Alpha", "home"), (2, "Bravo", "away")]]
    match = dict(id="88", date="2026-09-29T14:00Z", competitors=sides,
                 status=dict(type=dict(completed=True, name="STATUS_FULL_TIME", state="post")))
    return dict(id="88", uid="s:600~l:700~e:88", competitions=[match])


@pytest.fixture
def archive(monkeypatch, tmp_path):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 27, 2, 8, tzinfo=timezone.utc)

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(h, "datetime", Clock)
    monkeypatch.setattr("sports.expansion_collect.PHASES", {"soccer": ()})
    monkeypatch.setattr("sports.expansion_collect.graded_inline", lambda *a, **k: [])
    monkeypatch.setattr("sports.expansion_research.publish", lambda *a, **k: {})
    monkeypatch.setattr(h, "collect_soccer_teams", lambda *a, **k: [])
    folder = tmp_path / "soccer"
    folder.mkdir()
    h.atomic_json(folder / "history-state.json", {"offset": 89})
    calls = []

    def run(response, enabled=True):
        def get(sport, url, params, **kwargs):
            assert url.endswith("soccer/all/scoreboard")
            calls.append(params["dates"])
            if params["dates"] != DAY:
                return {"events": []}
            if isinstance(response, Exception):
                raise response
            return response
        monkeypatch.setattr("sports.expansion_sources.get_json", get)
        return h.collect("soccer", max_requests=5, archive_scoreboard=enabled)
    return run, calls, folder


def test_real_cursor_retries_same_day_without_more_requests_and_saves_the_match(archive):
    run, calls, folder = archive
    t = worker.SourceRetries()
    miss = run(net.HttpError(None, "https://example.invalid", "private"))
    assert miss["source_errors"] == failed()["source_errors"]
    assert "private" not in str(miss) and json.loads((folder / "history-state.json").read_text())["offset"] == 89
    update(t, miss)
    saved = run({"events": [final()]})
    assert saved["archive_scoreboard"] == good()["archive_scoreboard"]
    assert saved["records"] == 3 and calls[:5] == calls[5:] and calls.count(DAY) == 2
    assert json.loads((folder / "history-state.json").read_text())["offset"] == 90
    game = json.loads((folder / "eng.1" / "matches.json").read_text())["soccer:espn:eng.1:88:88"]
    assert len(game["scores"]) == 2
    update(t, saved)
    assert t.recovered == 1 and not t.pending()


@pytest.mark.parametrize("case", ["absent", "empty", "error", "malformed", "other_date", "unresolved",
                                  "unknown_shape", "missing_score", "partial", "write_error", "no_opt_in",
                                  "second_missing_score", "bad_competitor"])
def test_invalid_or_unstored_scoreboard_cannot_clear_a_failure(archive, monkeypatch, case):
    run, _, _ = archive
    event = final()
    body = {"events": [event]}
    if case == "absent":
        body = {}
    elif case == "empty":
        body = {"events": []}
    elif case == "error":
        body["error"] = "unavailable"
    elif case == "malformed":
        body["events"].append(None)
    elif case == "unknown_shape":
        body["events"].append({})
    elif case == "other_date":
        event["competitions"][0]["date"] = "2026-09-30T14:00Z"
    elif case == "unresolved":
        body["events"].append(dict(id="89", uid="s:600~l:700~e:89", competitions=[]))
    elif case == "missing_score":
        del event["competitions"][0]["competitors"][0]["score"]
    elif case in ("second_missing_score", "bad_competitor"):
        other = final()
        other["id"] = other["competitions"][0]["id"] = "89"
        if case == "second_missing_score":
            del other["competitions"][0]["competitors"][1]["score"]
        else:
            other["competitions"][0]["competitors"][1] = None
        body["events"].append(other)
    elif case == "partial":
        monkeypatch.setattr(h.store, "put_many", lambda *a: {"record_ids": [1, 2], "invalid": 1})
    elif case == "write_error":
        def fail(*args):
            raise OSError
        monkeypatch.setattr(h.store, "put_many", fail)
    result = run(body, enabled=case != "no_opt_in")
    assert "archive_scoreboard" not in result
    t = worker.SourceRetries()
    update(t, failed())
    update(t, result)
    assert t.pending() and not t.recovered


@pytest.mark.parametrize("proof", [False, True])
def test_github_archive_preserves_incident_and_requires_the_receipt(tmp_path, monkeypatch, proof):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("SPORTS_DATA_DIR", str(tmp_path / "job"))
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    monkeypatch.delenv("CS2_DATA_DIR", raising=False)
    monkeypatch.setattr("sys.argv", ["backfill", "--sport", "soccer", "--minutes", "1"])
    monkeypatch.setattr(worker, "storage_check", lambda root: {"state": "ok"})
    elapsed = [0]
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: elapsed[0],
                        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)))
    second = good()
    if not proof:
        del second["archive_scoreboard"]
    reports = iter([failed(), second])

    def collect(sport, *, archive_scoreboard, max_requests, max_seconds):
        assert sport == "soccer" and archive_scoreboard and max_requests == 12
        return next(reports)

    monkeypatch.setattr(h, "collect", collect)
    if proof:
        worker.main()
    else:
        with pytest.raises(SystemExit, match="incomplete"):
            worker.main()
    saved = json.loads((tmp_path / "job" / "backfill-report.json").read_text())
    assert saved["reports"] == [failed(), second]
    assert saved["degraded_batches"] == 1 and saved["batches"] == 1 and not saved["coverage_complete"]
    assert saved["recovered_source_batches"] == int(proof)
    assert bool(saved["source_retries_due"]) != proof
    assert saved["state"] == ("collecting" if proof else "attention")
