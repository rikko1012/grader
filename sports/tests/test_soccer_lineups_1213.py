"""PG-05C collection must never promote a lineup or alter the final queue."""

import copy
import json

import pytest
from sports import expansion_history as history
from sports import expansion_sources, net, store

OBS = "2026-12-13T13:53:40Z"
START = "2026-12-13T14:30:00Z"


def fixture(event=401884706):
    ids = ["2950", "126"]
    match = {
        "competition": "ger.1",
        "event_id": f"soccer:espn:ger.1:{event}:{event}",
        "participants": [{"id": "soccer:team:espn:" + t} for t in ids],
        "players": [{"id": "generic-roster", "team_id": "soccer:team:espn:126"}],
        "start": START,
        "status": "scheduled",
        "summary_checked_at": "2026-12-13T12:00:00Z",
    }
    game = {
        "id": str(event),
        "date": "2026-12-13T14:30Z",
        "status": {"type": {"state": "pre"}},
        "competitors": [{"id": i} for i in ids],
    }
    body = {"header": {"id": str(event), "league": {"slug": "ger.1"}, "competitions": [game]}, "rosters": []}
    for index, tid in enumerate(ids):
        body["rosters"].append(
            {
                "team": {"id": tid},
                "roster": [
                    {
                        "athlete": {"id": str(index * 100 + player), "displayName": "Player" + str(player)},
                        "position": {"displayName": "Defender"},
                        "starter": player <= 11,
                    }
                    for player in range(1, 21)
                ],
            }
        )
    return match, body


def test_six_hour_window_does_not_skip_starting_eleven(tmp_path, monkeypatch):
    m, raw = fixture()
    before = copy.deepcopy(m)
    # The live summary queue is not due for hours. This must remain so.
    assert not history.summary_due(m, {}, history.parse_utc(OBS))
    from sports import soccer_lineups as xi

    monkeypatch.setattr(xi, "now_utc", lambda: OBS)
    calls = []

    def get(s, url, **kw):
        calls.append((s, url, kw))
        return raw

    monkeypatch.setattr(expansion_sources, "get_json", get)
    captured = []

    def persist(feed, comp):
        assert comp == "ger.1" and not feed.matches
        con = store.connect(tmp_path / "facts.db")
        try:
            store.put_many(con, feed.records)
        finally:
            con.close()
        captured.extend(feed.records)
        return True

    def run():
        return xi.run({"ger.1": {m["event_id"]: m}}, {}, persist, tmp_path, xi.time.monotonic() + 20)

    r = run()
    assert r["complete"] == 1 and r["rows"] == 80
    assert all(
        row.known_at == OBS and row.observed_at == OBS and row.kind in {"role", "starter"} for row in captured
    )
    assert sum(row.kind == "starter" and row.present == "yes" for row in captured) == 22
    assert calls[0][0] == "soccer" and "ger.1/summary" in calls[0][1] and calls[0][2]["tries"] == 1
    assert run()["requests"] == 0
    monkeypatch.setattr(xi, "now_utc", lambda: "2026-12-13T14:17:00Z")
    assert run()["requests"] == 1 and run()["requests"] == 0
    assert m == before


@pytest.mark.parametrize(
    "bad",
    [
        "club",
        "id",
        "league",
        "contest",
        "time",
        "live",
        "absent",
        "missing",
        "duplicated",
        "cross",
        "kickoff",
        "invalid",
        "unknown",
    ],
)
def test_reject_invalid_or_unconfirmed(bad):
    from sports import soccer_lineups as xi

    m, raw = fixture()
    g = raw["header"]["competitions"][0]
    p = raw["rosters"][0]["roster"]
    if bad == "club":
        g["competitors"][1]["id"] = "123"
    if bad == "id":
        raw["header"]["id"] = "42"
    if bad == "league":
        raw["header"]["league"]["slug"] = "eng.1"
    if bad == "contest":
        g["id"] = "123"
    if bad == "time":
        g["date"] = "2026-12-13T15:30:00Z"
    if bad == "live":
        g["status"]["type"]["state"] = "in"
    if bad == "absent":
        raw["rosters"].pop()
    if bad == "missing":
        p[0]["starter"] = False
    if bad == "duplicated":
        p[-1]["athlete"]["id"] = "1"
    if bad == "cross":
        p[-1]["athlete"]["id"] = "101"
    if bad == "invalid":
        p[1]["athlete"]["id"] = "None"
    if bad == "unknown":
        p[0]["starter"] = "true"
    with pytest.raises(ValueError):
        xi.evidence(raw, m, START if bad == "kickoff" else OBS)


def test_deadline_stop_switch_and_throttle(monkeypatch, tmp_path):
    from sports import soccer_lineups as xi

    top = {}
    hits = []
    for n in range(4):
        m, _ = fixture(200 + n)
        top[m["event_id"]] = m
    # Give a board fixture priority even when there are non-offered candidates.
    slate = {"teams": {"a": {"matches": [m, m]}}}

    def blocked(s, url, **kwargs):
        hits.append(kwargs["params"]["event"])
        raise net.HttpError(429, url)

    monkeypatch.setattr(xi, "now_utc", lambda: OBS)
    monkeypatch.setattr(expansion_sources, "get_json", blocked)

    def run(t=25):
        return xi.run({"ger.1": top}, slate, lambda *_: False, tmp_path, xi.time.monotonic() + t)

    monkeypatch.setenv("SCOUT_SOCCER_LINEUPS_1213", "0")
    assert run()["requests"] == 0
    monkeypatch.delenv("SCOUT_SOCCER_LINEUPS_1213")
    assert run(3)["requests"] == 0
    monkeypatch.setattr(history, "stopping", lambda: True)
    assert run()["requests"] == 0
    monkeypatch.setattr(history, "stopping", lambda: False)
    assert run()["state"] == "failed" and hits == ["203"]
    monkeypatch.setattr(expansion_sources, "get_json", lambda *a, **k: {})
    assert run()["requests"] == 2
    assert run()["requests"] == 2
    assert run()["requests"] == 0
    assert len(json.loads((tmp_path / xi.STATE).read_text())) == 4
    (tmp_path / xi.STATE).write_text("corrupt")
    assert run()["requests"] == 2


def test_full_cannot_report_success_or_store_lineup_after_start(tmp_path, monkeypatch):
    from sports import soccer_lineups as xi

    m, raw = fixture()
    monkeypatch.setattr(expansion_sources, "get_json", lambda *a, **k: raw)
    monkeypatch.setattr(xi, "now_utc", lambda: OBS)

    def run():
        return xi.run({"ger.1": {m["event_id"]: m}}, {}, lambda *_: False, tmp_path, xi.time.monotonic() + 20)

    result = run()
    assert result["complete"] == result["rows"] == 0 and result["outcomes"] == {"storage": 1}
    clock = iter(["2026-12-13T14:28:45Z", START])
    monkeypatch.setattr(xi, "now_utc", lambda: next(clock))
    assert run()["outcomes"] == {"not_confirmed": 1}


def test_history_job_can_still_collect_after_scoreboard_queue_full(tmp_path, monkeypatch):
    """One real worker pass, with fake transport only. No write to the summary fields."""
    from sports import soccer_lineups as xi
    from sports import expansion_collect, expansion_research
    from datetime import datetime, timezone, timedelta
    from contextlib import closing

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    clock = datetime.now(timezone.utc)
    m, raw = fixture()
    m["start"] = xi.utc(clock + timedelta(minutes=37))
    m["summary_checked_at"] = xi.utc(clock - timedelta(hours=2))
    raw["header"]["competitions"][0]["date"] = m["start"]
    root = history.boards.root("soccer")
    loc = history.isolated_database(root.parent, "ger.1")
    loc.parent.mkdir(parents=True, exist_ok=True)
    path = loc.parent / "matches.json"
    path.write_text(json.dumps({m["event_id"]: m}))

    def read(s, url, **params):
        if "summary" in url:
            return raw
        return {"events": []}

    monkeypatch.setattr(expansion_sources, "get_json", read)
    monkeypatch.setattr(expansion_collect, "research_on", lambda s: True)
    monkeypatch.setattr(expansion_collect, "run", lambda *a: {})
    monkeypatch.setattr(expansion_research, "publish", lambda *a, **k: {})
    result = history.collect("soccer", max_requests=1, max_seconds=15)
    assert result["sources"]["lineups"]["complete"] == 1
    with closing(store.connect(loc)) as db:
        assert db.execute("select count(*) from records where kind='context'").fetchone()[0] == 80
    saved = json.loads(path.read_text())[m["event_id"]]
    assert (
        saved["summary_checked_at"] == m["summary_checked_at"]
        and "summary_attempt_at" not in saved
        and saved["players"] == m["players"]
    )
    monkeypatch.setenv("SCOUT_SOCCER_LINEUPS_1213", "0")
    assert history.collect("soccer", max_requests=1, max_seconds=15)["sources"]["lineups"]["state"] == "off"


def test_unoffered_early_observations_never_cross_new_competition_ramp():
    from sports import soccer_lineups as xi

    assert xi.WITH_MINUTES <= set(history.BASE_COMPETITIONS)
