"""Archive-only rechecks use source evidence and never invent player coverage."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json

import pytest

from scripts import github_sport_backfill as worker
from sports import expansion_footballdata as fd, expansion_collect as phases, expansion_sources, net
from sports.new_sports import archive, store
from sports.tests.test_cod_score_archive_1213 import DAY, final


@pytest.mark.parametrize("region", ["Latin America", "North America", "Asia Pacific", "EMEA"])
def test_bo7_cup_conflict_never_becomes_a_played_map(tmp_path, region):
    # Match 225954, archived series 5-1 in a listed BO7. No per-map data.
    when = "2026-06-22T02:00:00+00:00" if region == "Latin America" else "2026-06-21T19:00:00+00:00"
    c = final(region, when, 7, 1)
    for v in (c.scheduled, c.detail):
        v.update(team_1_score=5, team_2_score=1, winner_id=v["team_1_id"])
    report = archive.batch("cod", DAY, tmp_path, client=c)
    assert not report["errors"] and report["new_rows"] == 0
    item, = report["series_only"]
    assert item["reason"] == "series_format_conflict"
    assert item["reported_scores"] == [5, 1] and item["declared_best_of"] == 7
    assert "scores" not in item
    with closing(store.open_store(tmp_path/"cod"/"history.db")) as db:
        assert db.execute("select count(*) from observations").fetchone()[0] == 0
        assert db.execute("select problem from coverage").fetchone()[0] == "series_format_conflict"
    for v in (c.scheduled, c.detail):
        v["team_1_score"] = 4
    updated = archive.batch("cod", DAY, tmp_path, client=c)
    assert updated["series_only"][0]["reason"] == "series_score_without_map_boxes"
    assert not updated["new_rows"]


@pytest.mark.parametrize("invalid", ["different", "not_final", "games", "unknown",
                                     "tie", "wrong_winner", "wrong_clock", "live"])
def test_ambiguous_results_still_fail(tmp_path, invalid):
    c = final("Latin America", "2026-06-22T02:00:00+00:00", 7, 1)
    for v in (c.scheduled, c.detail):
        v.update(team_2_score=5)
    if invalid == "different":
        c.scheduled["team_2_score"] = 4
    if invalid == "not_final":
        c.detail["round"]["bracket_side"] = "elimination"
    if invalid == "games":
        c.detail["games"] = [{"game_num": 1, "player_stats": []}]
    if invalid == "unknown":
        c.tournament["name"] = c.detail["events"]["name"] = "CDC New Cup #1"
    if invalid == "tie":
        c.scheduled["team_1_score"] = c.detail["team_1_score"] = 5
    if invalid == "wrong_winner":
        c.scheduled["winner_id"] = c.detail["winner_id"] = c.detail["team_1_id"]
    if invalid == "wrong_clock":
        c.scheduled["datetime"] = c.detail["datetime"] = "2026-06-22T04:00:00+00:00"
    if invalid == "live":
        c.detail["status"] = "live"
    r = archive.batch("cod", DAY, tmp_path, client=c)
    assert r["errors"] and not r.get("series_only") and not r["new_rows"]


@pytest.fixture
def setup_csv(tmp_path, monkeypatch):
    class Clock(datetime):
        stamp = datetime(2026, 12, 14, 6, 6, 38, tzinfo=timezone.utc)
        @classmethod
        def now(cls, tz=None):
            return cls.stamp.astimezone(tz)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("SCOUT_HISTORY_PACE_1214", "1")
    monkeypatch.setattr(fd, "datetime", Clock)
    monkeypatch.setattr(fd, "now_utc", lambda: Clock.stamp.strftime("%Y-%m-%dT%H:%M:%SZ"))
    monkeypatch.setattr(fd, "MAIN", {})
    monkeypatch.setattr(fd, "EXTRA", {"ARG":"arg.1"})
    return Clock


CSV = ("Country,League,Season,Date,Time,Home,Away,HG,AG,AvgCH,AvgCD,AvgCA\n"
       "Argentina,Primera,2026,12/12/2026,18:30,A,B,1,0,2.4,3.1,3.2\n")


def broken(status, *, held=False, wait=None):
    def send(url, params, **kwargs):
        assert url == fd.url("ARG")
        raise net.HttpError(status, url, "never log response bodies", not_before=wait, held=held)
    return send


def run_csv(monkeypatch, path, send):
    monkeypatch.setattr(phases, "PHASES", {"soccer": (("football_data", 1, 10),)})
    monkeypatch.setattr(phases, "enabled", lambda x: True)
    monkeypatch.setattr(expansion_sources, "get_text", lambda sport, url, **kwargs: send(url, **kwargs))
    result = phases.run("soccer", {}, None, path, phases.time.monotonic()+20)
    stats = result["football_data"]
    return dict(storage="ok", records=4375, errors=stats["errors"], sources=result)


def test_csv_target_is_reverified_after_a_later_batch_only(setup_csv, tmp_path, monkeypatch):
    tracker = worker.SourceRetries()
    r = run_csv(monkeypatch, tmp_path, broken(None))
    phase = r["sources"]["football_data"]
    assert phase["requests"] == 1 and phase["state"] == "failed" and phase["ok"] == 0
    assert "never log" not in json.dumps(r)
    tracker.update("soccer", r, worker.outcome("soccer", r))
    assert tracker.pending()[0]["target"] == "ARG"
    setup_csv.stamp += timedelta(seconds=299)
    assert fd.collect(broken(500), tmp_path, {})["file"] is None
    setup_csv.stamp += timedelta(seconds=1)
    ok = run_csv(monkeypatch, tmp_path, lambda *a, **kw: CSV)
    current = ok["sources"]["football_data"]
    assert current["requests"] == current["ok"] == 1
    assert current["detail"]["rows"] == 1 and not ok["errors"]
    for key, value in (("file","USA"), ("rows",0), ("retry_of",""), ("retry_of","wrong")):
        false = json.loads(json.dumps(ok))
        false["sources"]["football_data"]["detail"][key] = value
        tracker.update("soccer", false, "collected")
        assert tracker.recovered == 0 and tracker.pending()
    tracker.update("soccer", ok, worker.outcome("soccer", ok))
    tracker.update("soccer", ok, worker.outcome("soccer", ok))
    assert tracker.recovered == 1 and not tracker.pending()
    setup_csv.stamp += timedelta(hours=23)
    assert fd.collect(broken(500), tmp_path, {})["file"] is None


@pytest.mark.parametrize("status,held,wait,archive,quick", [
    (None,False,None,True,True), (500,False,None,True,True), (502,False,None,True,True),
    (503,False,None,True,True), (504,False,None,True,True), (403,False,None,True,False),
    (429,False,None,True,False), (400,False,None,True,False), (500,False,None,False,False),
    (503,False,1900000000,True,False), (None,True,1900000000,True,False)])
def test_retry_never_shortens_provider_holds_or_loops(setup_csv, tmp_path, monkeypatch, status,
                                                       held, wait, archive, quick):
    if not archive:
        monkeypatch.delenv("GITHUB_ACTIONS")
    failed = fd.collect(broken(status, held=held, wait=wait), tmp_path, {})
    assert failed["errors"] == ["HttpError"]
    setup_csv.stamp += timedelta(seconds=301)
    second = fd.collect(broken(502), tmp_path, {})
    assert (second["file"] == "ARG") is quick
    setup_csv.stamp += timedelta(minutes=6)
    assert fd.collect(broken(None), tmp_path, {})["file"] is None


@pytest.mark.parametrize("bad", [CSV.splitlines()[0], CSV.replace("Argentina,", "Japan,"), "<html>no</html>"])
def test_invalid_recheck_does_not_replace_good_data_or_resolve_batch(setup_csv, tmp_path, bad):
    assert fd.collect(lambda *a: CSV, tmp_path, {})["rows"] == 1
    path = tmp_path/"football-data"/"state.json"
    last = json.loads(path.read_text())["ARG"]["checked_at"]
    setup_csv.stamp += timedelta(days=1)
    failed = fd.collect(broken(502), tmp_path, {})
    assert failed["errors"]
    setup_csv.stamp += timedelta(minutes=6)
    r = fd.collect(lambda *a: bad, tmp_path, {})
    assert r["file"] == "ARG" and r["errors"] and not r.get("retry_of")
    assert json.loads(path.read_text())["ARG"]["checked_at"] == last
    with closing(fd.connect(tmp_path)) as db:
        assert db.execute("select count(*) from fixtures").fetchone() == (1,)
        assert db.execute("select count(*) from closing").fetchone() == (1,)


@pytest.mark.parametrize("case", ["other_errors", "low_storage", "mixed", "hold", "rate", "dupe", "source"])
def test_csv_cannot_clear_an_unrelated_failure(setup_csv, tmp_path, monkeypatch, case):
    tracker = worker.SourceRetries()
    r = run_csv(monkeypatch, tmp_path, broken(502))
    d = r["sources"]["football_data"]
    if case == "other_errors":
        r["errors"] = ["HttpError", "ValueError"]
    if case == "low_storage":
        r["storage"] = "full"
    if case == "mixed":
        d["errors"] = ["HttpError", "ValueError"]
    if case == "hold":
        d["detail"]["held"] = True
    if case == "rate":
        d["detail"]["status"] = 429
    if case == "dupe":
        d["requests"] = 2
    if case == "source":
        r["source_errors"] = ["box"]
    tracker.update("soccer", r, worker.outcome("soccer", r))
    assert tracker.pending() == []
    setup_csv.stamp += timedelta(minutes=6)
    ok = run_csv(monkeypatch, tmp_path, lambda *a, **kw: CSV)
    tracker.update("soccer", ok, "collected")
    assert tracker.recovered == 0
