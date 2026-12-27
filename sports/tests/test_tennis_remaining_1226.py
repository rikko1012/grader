"""The initial draw slice is not the end of a quiet worker, nor a reason to use expired evidence."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from offer_contracts import expansion_context, tennis_player_log
from sports import expansion_ingest as ingest, expansion_research as research
from tests.test_tennis_dynamic_links_1226 import at, offer


def listed(pid="205044", player="Aryna Sabalenka"):
    return dict(offer(), player_id="tennis:prizepicks:" + pid, player=player, team=player)


def block(o):
    return dict(athlete=tennis_player_log.athlete(o), as_of=at(), binding=expansion_context.binding(o),
                games=[dict(event_id="wta:espn:wta:505-2026:123", date=at(-86400), known_at=at(-81000),
                            opponent="Other Player", value=12, source="espn")])


@pytest.mark.parametrize("on,expected", [("1", 2), ("0", 1)])
def test_cpu_pressure_finishes_only_unread_player_log(monkeypatch, tmp_path, on, expected):
    a, b = listed(), listed("201377", "Iga Swiatek")
    b.update(event_id="tennis:prizepicks:901", opponent="Another Player")
    board = {"offers": [a, b]}
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_TENNIS_FINISH_LOGS", on)
    monkeypatch.setattr(research.boards, "board", lambda _: (200, board))
    monkeypatch.setattr(research, "_events", lambda *args: {})
    monkeypatch.setattr(research, "_line_usual", lambda *args: None)
    monkeypatch.setattr(ingest, "on", lambda: False)
    monkeypatch.setattr(research, "now_utc", at)
    t, calls = [0], []
    monkeypatch.setattr(research, "time", SimpleNamespace(monotonic=lambda: t[0]))
    def work(o, *args):
        assert o["player_id"] not in calls
        calls.append(o["player_id"])
        t[0] += 2.0 if len(calls)==1 else .25
        return block(o)
    monkeypatch.setattr(research, "_tennis_player_log", work)
    report = research.publish("tennis", budget_s=15, results_at=at())
    assert report["member_athlete_logs"] == len(calls) == expected
    assert report["athlete_logs_deferred"] == 1
    assert report["athlete_logs_completed"] == expected - 1
    players = research.saved("tennis")["players"]
    assert len(players) == 2
    for row in players.values():
        assert row["games"] == [] and not row["identity"]
        assert not row.get("point") and not row.get("forecast")


@pytest.mark.parametrize("case", ["blocked", "identity", "games", "doubles", "error", "draw_withdrawn",
                                 "schedule_history", "athlete_log", "binding", "unknown", "deadline",
                                 "read_late", "wrong_athlete", "future", "io_error"])
def test_spare_time_never_creates_or_overwrites_a_match(case, monkeypatch):
    o = listed() if case != "unknown" else offer()
    p = {"fixture_binding": expansion_context.binding(o)}
    if case == "binding":
        p["fixture_binding"] = "old"
    if case in ("identity", "games", "doubles", "error", "draw_withdrawn", "schedule_history", "athlete_log"):
        p[case] = {"prior": True}
    active = {1: p}
    original = deepcopy(active)
    t, calls = [0], []
    monkeypatch.setenv("SPORTS_TENNIS_FINISH_LOGS", "1")
    monkeypatch.setattr(research, "time", SimpleNamespace(monotonic=lambda: t[0]))
    monkeypatch.setattr(research, "now_utc", at)
    def work(o, *args):
        calls.append(True)
        if case == "io_error":
            raise OSError()
        t[0] += 2.6 if case == "read_late" else .1
        b = block(o)
        if case == "wrong_athlete":
            b["athlete"] = "wta:player:espn:1"
        if case == "future":
            b["games"][0]["known_at"] = at(1)
        return b
    monkeypatch.setattr(research, "_tennis_player_log", work)
    assert not research._finish_tennis_logs([1], active, {1:o}, {1} if case=="blocked" else set(),
                                            None, {}, None, .25 if case=="deadline" else 10)
    assert active == original
    assert len(calls) == int(case in {"read_late", "wrong_athlete", "future", "io_error"})
