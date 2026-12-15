"""A score index can prove the game hadn't started even when no team roster was due."""

from datetime import datetime, timezone
from email.utils import formatdate
from copy import deepcopy
import json
import time

import pytest
from forecast_feedback import opportunity as op, workload_evidence as api
from scripts import opportunity_report
from sports.new_sports import collect, entities, index_clocks as ic


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "clock-test")
    monkeypatch.setattr(op, "MIN_FREE", 0)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def make(tmp_path, sport="cbb"):
    now = int(time.time())
    at = op.iso(now + 1200)
    today = datetime.fromtimestamp(now, timezone.utc).date()
    pre = {"type": {"state": "pre", "completed": False, "name": "STATUS_SCHEDULED"}}
    teams = [dict(id="A"), dict(id="B")]
    if sport == "nhl":
        body = {
            "games": [
                dict(
                    gameState="FUT",
                    gameScheduleState="OK",
                    id=123,
                    startTimeUTC=at,
                    homeTeam=teams[0],
                    awayTeam=teams[1],
                )
            ]
        }
    elif sport == "mlb":
        body = {
            "dates": [
                {
                    "games": [
                        dict(
                            gamePk=123,
                            gameDate=at,
                            status=dict(detailedState="Scheduled", abstractGameState="Preview"),
                            teams={"away": {"team": teams[0]}, "home": {"team": teams[1]}},
                        )
                    ]
                }
            ]
        }
    else:
        comp = dict(id="123", date=at, status=pre, competitors=[dict(team=t) for t in teams])
        body = {"events": [dict(id="123", date=at, status=deepcopy(pre), competitions=[comp])]}
    old = op.iso(now - 300)
    events = entities.schedule(body, sport, old)
    calendar = tmp_path / sport / "calendar"
    calendar.mkdir(parents=True)
    (calendar / f"{today}.json").write_text(json.dumps({"events": events, "observed_at": old}))
    match = events[0]
    row = op.prediction(
        sport=sport,
        event=match["id"],
        player="p",
        stat="stat",
        period="full_game",
        platform="prizepicks",
        offer="abc",
        revision="a",
        line=3.5,
        base=3,
        model="base",
        variant="candidate",
        baseline_at=op.iso(now - 125),
        known=op.iso(now - 123),
        start=at,
        ref="entry",
        result=op.estimate(4),
        quote=("standard", ["over", "under"], op.iso(now - 126)),
    )
    assert op.write(tmp_path, [row], clock=lambda: now - 120, budget=1)["forecast"] == 1
    return today, body, (formatdate(now - 10, usegmt=True), "12", now), now


def score(tmp_path, sport, now):
    op.write(
        tmp_path,
        outcomes=[op.resolution(sport, "entry", 4, op.iso(now + 2400))],
        clock=lambda: now + 2700,
        budget=1,
    )
    status, view = api.response(tmp_path, sport, {})
    assert status == 200
    return opportunity_report.evaluate([view], now=now + 3600)["progress"]


@pytest.mark.parametrize("sport", ["cbb", "cfb", "wnba", "mlb", "nhl"])
def test_known_offer_clocked_from_single_regular_real_schedule_without_extra_request(
    tmp_path, monkeypatch, sport
):
    day, raw, response, now = make(tmp_path, sport)
    calls = []

    class Result:
        headers = {"Date": response[0], "Age": response[1]}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, *args):
            yield json.dumps(raw).encode()

    def get(url, *a, **kw):
        calls.append(url)
        return Result()

    monkeypatch.setattr("requests.get", get)
    report = collect.collect(sport, day, tmp_path)
    assert len(calls) == 1 and report["cycle_complete"] and report["found"] == 0
    assert report["index_proof"] == {"eligible": 1, "records": 1}
    assert score(tmp_path, sport, now)["matched"] == 1


@pytest.mark.parametrize(
    "reason",
    [
        "live",
        "conflict",
        "delayed",
        "unoffered",
        "postponed",
        "changed",
        "wrong_day",
        "duplicate",
        "missing_date",
        "stale",
        "early",
        "flag",
        "swapped",
        "other_start",
    ],
)
def test_no_inferred_starts(tmp_path, monkeypatch, reason):
    day, raw, response, now = make(tmp_path)
    g = raw["events"][0]
    c = g["competitions"][0]
    if reason == "live":
        g["status"]["type"]["state"] = "in"
    elif reason == "conflict":
        c["status"]["type"]["completed"] = True
    elif reason == "delayed":
        c["status"]["type"]["name"] = "STATUS_DELAYED"
    elif reason == "unoffered":
        g["id"] = c["id"] = "321"
    elif reason == "postponed":
        g["date"] = c["date"] = op.iso(now + 30000)
    elif reason == "changed":
        c["competitors"][0]["team"]["id"] = "C"
    elif reason == "wrong_day":
        day = "2026-01-01"
    elif reason == "duplicate":
        other = deepcopy(g)
        other["status"]["type"]["state"] = "in"
        raw["events"].append(other)
    elif reason == "missing_date":
        response = (None, None, now)
    elif reason == "stale":
        response = (response[0], "301", now)
    elif reason == "early":
        response = (response[0], "144", now)
    elif reason == "flag":
        monkeypatch.setenv("SPORTS_INDEX_CLOCKS", "0")
    elif reason == "swapped":
        c["id"] = "124"
    elif reason == "other_start":
        c["date"] = g["date"] = op.iso(now + 1400)
    result = ic.capture(tmp_path, "cbb", day, raw, response)
    if reason not in ("early", "other_start"):
        assert result.get("records", 0) == 0
    assert score(tmp_path, "cbb", now)["timing_unconfirmed"] == 1


def test_diagnostic_failure_does_not_suppress_finals_or_add_requests(monkeypatch, tmp_path):
    raw = dict(events=[dict(status=dict(type={"completed": True}), id="52")])
    check = []

    class Test:
        observe_index = tmp_path

        def get(self, url):
            check.append(url)
            return json.dumps(raw)

    client = Test()
    monkeypatch.setattr(ic, "capture", lambda *a: 1 / 0)
    todo = collect.targets("cbb", datetime.now(timezone.utc).date(), client)
    assert client.index_proof == {"error": "ZeroDivisionError"}
    assert len(check) == len(todo) == 1 and todo[0][1] == raw["events"][0]


def test_bad_dates_cannot_upgrade_a_cached_response():
    now = time.time()
    assert not ic.source_time("now", 0, now)
    assert not ic.source_time(formatdate(now + 60, usegmt=True), None, now)
    assert not ic.source_time(formatdate(now - 290, usegmt=True), "20", now)
    assert not ic.source_time(formatdate(now, usegmt=True), "-1", now)
