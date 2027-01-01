"""Offline checks for optional player decision evidence on final boxes only."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest

from sports.new_sports import collect, history, nhl_goalie_history, store

AT = "2026-12-11T03:20:00+00:00"
LATER = "2026-12-11T04:00:00+00:00"
HOME, AWAY = "homeTeam", "awayTeam"


@pytest.fixture
def box():
    fixture = Path(__file__).parent / "fixtures" / "new_sports_1210" / "nhl.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def goalies(box, side=HOME):
    return box["playerByGameStats"][side]["goalies"]


def report(box, flag):
    return {"data": [{"gameId": box["id"], "playerId": 8481551, "gamesStarted": flag}], "total": 1}


def evidence(box, summary=None, *, at=AT):
    rows = history.nhl_box(box, at)
    if summary is not None:
        rows = history.nhl_goalie_starts(rows, summary, LATER)
    original = deepcopy(rows)
    out = nhl_goalie_history.attach(rows, box, summary)
    assert rows == original
    result = {}
    stripped = deepcopy(out)
    for item in stripped:
        record = item["context"].pop("goalie_history", None)
        if record:
            result[int(item["player_id"].split(":")[-1])] = record
    assert stripped == original
    return result


def test_final_pair_is_player_specific_and_does_not_identify_a_starter(box):
    assert evidence(box) == {
        8481551: {"decision": "L", "decision_source": "NHL boxscore.decision"},
        8477465: {"decision": "W", "decision_source": "NHL boxscore.decision"},
    }
    box["gameState"] = "OFF"
    goalies(box)[1].pop("decision")
    assert evidence(box) == {}  # The score and minutes do not replace an absent decision.
    assert evidence(box, report(box, 0))[8481551]["started"] is False


@pytest.mark.parametrize("state", ["LIVE", "PRE", "CRIT", "FUT", "FINAL "])
def test_nonfinal_receipts_cannot_supply_goaltender_evidence(box, state):
    box["gameState"] = state
    assert not evidence(box)


@pytest.mark.parametrize("bad", [
    "missing_team", "duplicate", "skater_id", "both_won", "tie", "reversed", "zero_minutes",
    "missing_saves", "inconsistent_shots", "backup_tag", "unknown", "limited", "postponed", "future",
    "unverified_status", "unknown_completeness",
])
def test_incomplete_or_conflicting_boxes_leave_existing_rows_alone(box, bad):
    bench, active = goalies(box)
    if bad == "missing_team":
        box["playerByGameStats"].pop(AWAY)
    if bad == "duplicate":
        goalies(box, AWAY)[1]["playerId"] = active["playerId"]
    if bad == "skater_id":
        active["playerId"] = box["playerByGameStats"][HOME]["forwards"][0]["playerId"]
    if bad == "both_won":
        active["decision"] = "W"
    if bad == "tie":
        box[HOME]["score"] = box[AWAY]["score"]
    if bad == "reversed":
        box[HOME]["score"] = 5
    if bad == "zero_minutes":
        active["toi"] = "00:00"
    if bad == "missing_saves":
        del active["saves"]
    if bad == "inconsistent_shots":
        active["shotsAgainst"] += 1
    if bad == "backup_tag":
        bench["decision"] = "L"
    if bad == "unknown":
        active["decision"] = "?"
    if bad == "limited":
        box["limitedScoring"] = True
    if bad == "unverified_status":
        box.pop("gameScheduleState")
    if bad == "unknown_completeness":
        box.pop("limitedScoring")
    if bad == "postponed":
        box["gameScheduleState"] = "PPD"
    if bad == "future":
        box["startTimeUTC"] = LATER
    assert not evidence(box)


def test_a_reliever_can_have_the_decision_and_a_starter_can_have_none(box):
    first, relief = goalies(box)
    first.update(starter=True, toi="17:00", saves=0, goalsAgainst=0, shotsAgainst=0)
    relief.update(starter=False, toi="40:25")
    data = evidence(box)
    assert data[first["playerId"]] == {"started": True, "started_source": "NHL boxscore.starter"}
    assert data[relief["playerId"]]["started"] is False
    assert data[relief["playerId"]]["decision"] == "L"
    goalies(box).reverse()
    assert evidence(box) == data
    # A contradictory secondary report cannot replace either start.
    agreed = evidence(box, report(box, 0))
    assert agreed[8481551]["started"] is False
    assert agreed[8481551]["started_source"] == "NHL goalie/summary.gamesStarted"
    conflict = evidence(box, report(box, 1))
    assert first["playerId"] not in conflict
    assert "started" not in conflict[8481551] and conflict[8481551]["decision"] == "L"


@pytest.mark.parametrize("flags", [(True, True), (None, True), (False, False), (False, 1)])
def test_incomplete_or_ambiguous_starts_stay_unknown(box, flags):
    for g, flag in zip(goalies(box), flags):
        g["starter"] = flag
    assert "started" not in evidence(box)[8481551]


@pytest.mark.parametrize("wrong", [
    {"source": "other"}, {"event_id": "nhl:nhl:2026020498"}, {"scope": "period_1"},
    {"known_at": LATER}, {"team": 22}, {"opponent": 7}, {"start": "2026-12-10T00:00:00Z"},
])
def test_never_attach_to_changed_identity_period_or_clock(box, wrong):
    rows = history.nhl_box(box, AT)
    next(r for r in rows if r["player_id"] == "nhl:nhl:8481551").update(wrong)
    assert nhl_goalie_history.attach(rows, box, None) == rows


def test_exact_start_report_only_and_original_availability_clock(box, tmp_path):
    summary = report(box, 1)
    wrong = deepcopy(summary)
    wrong["data"][0]["gameId"] += 1
    assert evidence(box, wrong) == evidence(box)
    for field, value in (("playerId", 1234), ("teamId", 22), ("gamesStarted", None)):
        wrong = deepcopy(summary)
        wrong["data"][0][field] = value
        assert evidence(box, wrong) == evidence(box)
    duplicate = {"total": 2, "data": summary["data"] + report(box, 0)["data"]}
    with pytest.raises(ValueError, match="conflicting"):
        evidence(box, duplicate)
    rows = history.nhl_box(box, AT)
    db = tmp_path / "history.db"
    assert store.append(db, nhl_goalie_history.attach(rows, box, None)) == len(rows)
    later = history.nhl_goalie_starts(rows, summary, LATER)
    enriched = nhl_goalie_history.attach(later, box, summary)
    assert store.append(db, enriched) == 1
    assert store.append(db, enriched) == 0
    def get(stamp):
        return store.history(db, "nhl", "nhl:nhl:8481551", as_of=stamp)[0]

    assert "started" not in get(AT)["context"]["goalie_history"]
    assert get(LATER)["context"]["goalie_history"]["started"] is True
    assert get(LATER)["known_at"] == LATER


@pytest.mark.parametrize("fallback", [False, True])
def test_collector_keeps_normal_bounded_requests_and_no_new_scoring_stat(box, tmp_path, monkeypatch, fallback):
    from requests import HTTPError, Response

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(AT)

    monkeypatch.setenv("SPORTS_NHL_GOALIE_HISTORY_0101", "1")
    monkeypatch.setattr(collect, "datetime", Clock)
    if fallback:
        for g, flag in zip(goalies(box), (False, True)):
            g["starter"] = flag
    calls = []

    class Local:
        def get(self, url):
            calls.append(url)
            if "goalie/summary" in url:
                if fallback:
                    response = Response()
                    response.status_code = 400
                    raise HTTPError(response=response)
                return json.dumps(report(box, 1))
            assert url == "local-box"
            return json.dumps(box)

    for repeat in (False, True):
        result = collect.collect("nhl", "2026-12-10", tmp_path, client=Local(),
                                 target_list=[("local-box", {"id": box["id"]})])
        assert (result["new_rows"] == 0) is repeat
    assert len(calls) == 4
    row = store.history(tmp_path / "nhl" / "history.db", "nhl", "nhl:nhl:8481551")[0]
    assert row["context"]["goalie_history"]["decision"] == "L"
    source = "NHL boxscore.starter" if fallback else "NHL goalie/summary.gamesStarted"
    assert row["context"]["goalie_history"]["started_source"] == source
    assert row["context"]["goalie_history"]["started"] is True
    assert row["context"]["goalie_started"] is True
    assert "win" not in row["stats"] and "wins" not in row["stats"]


@pytest.mark.parametrize("fallback", [False, True])
def test_goalie_history_rollback_matches_original_rows_and_preserves_prior_revisions(
        box, tmp_path, monkeypatch, fallback):
    from requests import HTTPError, Response

    switch = "SPORTS_NHL_GOALIE_HISTORY_0101"
    calls, batches = [], []

    class Clock(datetime):
        stamp = AT

        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(cls.stamp)

    class Local:
        def get(self, url):
            calls.append(url)
            if "goalie/summary" in url:
                if fallback:
                    response = Response()
                    response.status_code = 400
                    raise HTTPError(response=response)
                return json.dumps(report(box, 1))
            assert url == "local-box"
            return json.dumps(box)

    append = store.append

    def capture(path, rows):
        batches.append(json.dumps(rows, separators=(",", ":"), allow_nan=False).encode())
        return append(path, rows)

    def refresh():
        return collect.collect("nhl", "2026-12-10", tmp_path, client=Local(),
                               target_list=[("local-box", {"id": box["id"]})])

    pid = "nhl:nhl:8481551"
    db = tmp_path / "nhl" / "history.db"
    monkeypatch.setattr(collect, "datetime", Clock)
    monkeypatch.setattr(store, "append", capture)
    if fallback:
        for g, flag in zip(goalies(box), (False, True)):
            g["starter"] = flag

    monkeypatch.setenv(switch, "1")
    first = refresh()
    assert first["new_rows"] > 0
    original = store.history(db, "nhl", pid, as_of=AT)[0]
    assert original["context"]["goalie_history"]["decision"] == "L"
    monkeypatch.delenv(switch, raising=False)           # the default: nothing reads the field yet, so nothing stored is rewritten
    # Shutting off the writer cannot erase or retimestamp an earlier observation.
    assert store.history(db, "nhl", pid)[0] == original
    Clock.stamp = LATER
    baseline = history.nhl_box(deepcopy(box), LATER)
    if fallback:
        baseline = collect._box_starts(baseline, box)
    else:
        baseline = history.nhl_goalie_starts(baseline, report(box, 1), LATER)
    expected = json.dumps(baseline, separators=(",", ":"), allow_nan=False).encode()

    with monkeypatch.context() as off:
        off.setattr(nhl_goalie_history, "attach", lambda *_: pytest.fail("disabled writer"))
        assert refresh()["new_rows"] == sum("goalie_history" in r["context"] for r in json.loads(batches[0]))
        assert refresh()["new_rows"] == 0
    assert batches[1:] == [expected, expected] and len(calls) == 6
    latest = store.history(db, "nhl", pid)[0]
    assert "goalie_history" not in latest["context"]
    assert latest["context"]["goalie_started"] is True
    assert latest["stats"] == original["stats"]
    assert latest["known_at"] == LATER
    assert store.history(db, "nhl", pid, as_of=AT)[0] == original
    monkeypatch.setenv(switch, "1")
    Clock.stamp = "2026-12-11T04:10:00+00:00"
    assert refresh()["new_rows"] > 0
    assert store.history(db, "nhl", pid)[0]["context"] == original["context"]
    assert store.history(db, "nhl", pid, as_of=LATER)[0] == latest
