"""Coverage reproducer for a final ESPN score with only pre-match and FotMob evidence."""

from copy import deepcopy
from datetime import datetime, timezone, timedelta
import pytest
from sports import soccer_final as sf, expansion_history as h
from sports.tests.test_expansion_soccer import summary
from sports.expansion_soccer import parse_summary


def pair():
    data = summary()
    header = data["header"]
    header["league"] = {"slug": "eng.1"}
    header["competitions"][0]["competitors"] = [{"type": "team", "id": i} for i in ("2", "3")]
    box = data["rosters"][0]
    box["team"]["id"] = "2"
    game = deepcopy(box)
    game["team"]["id"] = "3"
    game["roster"][0]["athlete"]["id"] = "y"
    data["rosters"].append(game)
    match = dict(
        competition="eng.1",
        event_id="soccer:espn:eng.1:1:1",
        start="2026-12-12T17:30:00Z",
        participants=[{"id": f"soccer:team:espn:{i}"} for i in (2, 3)],
        status="final",
        summary_attempt_at="2026-12-12T16:57:32Z",
        summary_checked_at="2026-12-12T16:57:32Z",
        summary_status="scheduled",
    )
    return match, data


def records(body):
    return parse_summary(body, "eng.1", "1", "2026-12-13T10:32:58Z").records


NOW = datetime(2026, 12, 13, 10, 32, 58, tzinfo=timezone.utc)


def test_missing_final_default(monkeypatch):
    monkeypatch.delenv("SOCCER_SUMMARY_FINAL_REREAD", raising=False)
    match, body = pair()
    assert h.summary_due(match, {}, NOW)
    assert not h.summary_due(
        {**match, "summary_attempt_at": (NOW - timedelta(seconds=1799)).isoformat()}, {}, NOW
    )
    assert not h.summary_due({**match, "summary_status": "final"}, {}, NOW)
    assert not h.summary_due({**match, "start": (NOW - timedelta(days=4)).isoformat()}, {}, NOW)
    complete, n = sf.inspect(body, match, records(body))
    assert complete and n == 2
    sf.stamp(match, NOW.isoformat(), complete)
    assert not h.summary_due(match, {}, NOW + timedelta(hours=2))
    monkeypatch.setenv("SOCCER_SUMMARY_FINAL_REREAD", "0")
    assert not h.summary_due(pair()[0], {}, NOW)


@pytest.mark.parametrize("mutation", ["old", "one", "empty", "lineup"])
def test_final_score_does_not_certify_summary(monkeypatch, mutation):
    monkeypatch.setenv("SOCCER_SUMMARY_FINAL_REREAD", "1")
    m, b = pair()
    if mutation == "old":
        b["header"]["competitions"][0]["status"]["type"]["completed"] = False
    if mutation == "one":
        b["rosters"].pop()
    if mutation == "empty":
        b["rosters"] = []
    if mutation == "lineup":
        for roster in b["rosters"]:
            roster["roster"][0]["stats"] = []
    ok, n = sf.inspect(b, m, records(b))
    assert not ok and n < 2
    t = NOW
    for delay in [1800, 3600, 7200, 14400, 14400]:
        m["summary_attempt_at"] = t.isoformat()
        sf.stamp(m, t.isoformat(), False)
        assert not h.summary_due(m, {}, t + timedelta(seconds=delay - 1))
        t += timedelta(seconds=delay)
        assert h.summary_due(m, {}, t)
    sf.stamp(m, t.isoformat(), True)
    assert "summary_empty_runs" not in m


@pytest.mark.parametrize(
    "mutation", ["team", "contest", "event", "league", "duplicate", "extra", "malformed"]
)
def test_wrong_game_is_never_a_completed_read(mutation):
    m, b = pair()
    h = b["header"]
    g = h["competitions"][0]
    if mutation == "team":
        g["competitors"][0]["id"] = "90"
    if mutation == "event":
        h["id"] = "20"
    if mutation == "contest":
        g["id"] = "9"
    if mutation == "league":
        h["league"]["slug"] = "esp.1"
    if mutation == "duplicate":
        b["rosters"][1]["roster"][0]["athlete"]["id"] = "x"
    if mutation == "extra":
        g["competitors"].append(g["competitors"][0])
    if mutation == "malformed":
        b["rosters"] = [None]
    with pytest.raises(ValueError, match="invalid final"):
        sf.inspect(b, m, [])


def test_real_collection_path_budget_persistence_retry_and_identity(tmp_path, monkeypatch):
    import json
    from contextlib import closing
    from sports.expansion import isolated_database

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SOCCER_SUMMARY_FINAL_REREAD", "1")
    monkeypatch.setattr("sports.expansion_collect.PHASES", {"soccer": (), "tennis": ()})
    monkeypatch.setattr("sports.expansion_collect.graded_inline", lambda *a, **k: [])
    monkeypatch.setattr(h, "collect_soccer_teams", lambda *a, **k: [])
    monkeypatch.setattr(h, "first_rosters", lambda *a, **k: [])
    monkeypatch.setattr("sports.expansion_research.publish", lambda *a, **k: {})
    m, body = pair()
    at = datetime.now(timezone.utc).replace(microsecond=0)
    m.update(
        start=(at - timedelta(hours=3)).isoformat(),
        summary_checked_at=(at - timedelta(hours=4)).isoformat(),
        summary_attempt_at=(at - timedelta(hours=4)).isoformat(),
    )
    p = isolated_database(tmp_path, "eng.1")
    p.parent.mkdir(parents=True, exist_ok=True)
    table = p.parent / "matches.json"
    h.atomic_json(table, {m["event_id"]: m})
    calls = []

    def get(sport, url, params, **kwargs):
        if url.endswith("scoreboard"):
            return {"events": []}
        assert url.endswith("eng.1/summary") and params == {"event": "1"}
        calls.append(params)
        return body

    monkeypatch.setattr("sports.expansion_sources.get_json", get)

    def read():
        return json.loads(table.read_text())[m["event_id"]]

    r = h.collect("soccer", max_requests=1)
    assert r["requests"] <= 1 and not calls and read()["summary_status"] == "scheduled"
    roster = body["rosters"].pop()
    r = h.collect("soccer", max_requests=12)
    assert not r["errors"] and r["final_boxes"]["pending"] == 1 and read()["summary_status"] == "pending_box"
    body["rosters"].append(roster)
    h.collect("soccer", max_requests=12)
    assert len(calls) == 1
    match = read()
    match["summary_attempt_at"] = (at - timedelta(hours=1)).isoformat()
    h.atomic_json(table, {m["event_id"]: match})
    r = h.collect("soccer", max_requests=12)
    assert not r["errors"] and r["final_boxes"]["recovered"] == 1 and read()["summary_status"] == "final"
    assert r["final_boxes"]["players"] == 2 and r["requests"] <= 12
    assert h.history_run_status(tmp_path / "soccer")["final_boxes"] == r["final_boxes"]
    h.collect("soccer", max_requests=12)
    assert len(calls) == 2
    with closing(h.store.connect(p)) as db:
        counts = db.execute(
            "select count(*),min(known_at) from records where kind='stat' and stat='shots'"
        ).fetchone()
        assert counts[0] == 2 and h.parse_utc(counts[1]) >= at
