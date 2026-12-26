"""A separate record of known starts. No new query, forecast input or regulation substitution."""
from contextlib import closing
from datetime import datetime
import json

from offer_contracts import soccer_first_half as log
from sports import expansion_research as research, soccer_starter_log, store
from sports.contracts import StatObservation
from sports.expansion import isolated_database
from sports.expansion_final_stats import FIRST
from sports.tests.test_soccer_history_1203 import _soccer_research_root, PID, RNOW


def test_exact_starts_published_separately_and_budgeted(tmp_path, monkeypatch):
    root, o = _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    o.update(platform="underdog", variant="balanced", event_id="soccer:underdog:777",
             player_id="soccer:underdog:77aa", stat="goals", scope="first_half")
    monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG", "1")
    monkeypatch.setattr(research, "now_utc", lambda: RNOW)
    path = isolated_database(tmp_path, "ita.1")
    catalog = json.loads((path.parent / "matches.json").read_text())
    rows = []
    for i in range(4):
        event = f"soccer:espn:ita.1:{800+i}:{800+i}"
        start, known = f"2026-11-{20+i}T18:00:00Z", f"2026-11-{20+i}T20:30:00Z"
        from sports.contracts import Event
        rows.append(Event(event, "soccer", 2026, "unknown", None, None, start, "espn",
                          status="final", observed_at=known, known_at=known))
        for scope, stat, value in [("regulation", "goals", 2), ("first_half", FIRST, i % 2)]:
            if i == 0 and stat == FIRST:
                continue
            rows.append(StatObservation(event, "soccer", PID, "player", scope, "no", stat, "count", value,
                                        "played", "espn", "mismatch" if i == 1 and stat == FIRST else str(800+i),
                                        True, known, known))
        catalog[event] = dict(event_id=event, competition="ita.1", start=start, status="final",
            players=[dict(id=PID, team_id="a")], participants=[dict(id="a", name="Juventus"), dict(id="b", name="Other")])
    (path.parent / "matches.json").write_text(json.dumps(catalog))
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, rows).get("invalid")
    now = datetime.fromisoformat(RNOW).timestamp()
    key = research.key(o)
    for i in range(2):
        research.publish("soccer", results_at=RNOW)
        doc = research.saved("soccer")
        player = doc["players"][key]
        assert player["games"] == [] and [r["value"] for r in player["model_games"]] == [2, 2, 2, 2]
        assert not player.get("point") and "soccer_first_half" not in player
        block = doc["soccer_first_half"][key]
        assert [g["value"] for g in log.games(o, player, block, now)] == [1, 0]
    too_small = {}
    soccer_starter_log.append(too_small, doc["players"], {key:o}, doc["soccer_first_half"], now, 1030)
    assert too_small == {}
    monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG", "0")
    research.publish("soccer", results_at=RNOW)
    after = research.saved("soccer")
    assert not after.get("soccer_first_half") and after["players"] == doc["players"]
