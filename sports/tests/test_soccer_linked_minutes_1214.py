"""End to end with the two feeds as stored on Render. Exercises offer eligibility and the actual reader."""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest

from forecast_feedback import opportunity as op
from sports import opportunity_expansion as exp, store
from sports.contracts import Event, StatObservation
from sports.expansion import isolated_database
from sports.projection_candidates import opportunity_soccer as pitch
from sports.tests.test_opportunity_expansion_1214 import example

NOW = "2026-12-14T21:00:00Z"
START = "2026-12-15T12:00:00Z"
AT = op.ts(NOW)
PLAYER = "soccer:player:espn:91234"
EVENT = "soccer:espn:ksa.1:212:212"
STATUSES = ("shots", "shots_on_target", "goals", "assists", "fouls", "saves")


def fixture():
    o, f, facts, game = example("soccer")
    o.update(start=START, observed_at=NOW)
    f.update(start=START, made_at=NOW, p_over=0.56, p_under=0.44, p_push=0)
    f["identity"].update(event_id=EVENT, player_id=PLAYER, competition="ksa.1")
    game.update(start=START, event_id=EVENT, competition="ksa.1")
    game["players"][0]["id"] = PLAYER
    data = {"minutes": [], "stat": []}
    for i in range(1, 6):
        k = "soccer:espn:ksa.1:%d:%d" % (i, i)
        base = dict(event_id=k, date=f"2026-12-0{i}T10:00:00Z")
        data["minutes"].append(dict(base, known_at="2026-12-09T11:00:00Z", source="fotmob", value=90))
        data["stat"].append(
            dict(base, known_at="2026-12-10T11:00:00Z", source="espn", value=[2, 1, 0, 1, 4][i - 1])
        )
    return o, f, facts, game, data


def project(f, facts, game, data):
    def load(p, s, period):
        assert p == PLAYER and period == "regulation" and s in ("minutes", f["stat"])
        return data["minutes" if s == "minutes" else "stat"]

    return pitch.project(f, facts, game, {}, load, AT)


def test_registration():
    doc = json.loads(
        (Path(__file__).resolve().parents[2] / "gradecore" / "soccer_linked_minutes_1214.json").read_text()
    )
    assert doc["registered"] == pitch.LINKED_REGISTERED
    assert op.digest(doc) == pitch.LINKED_PROTOCOL


@pytest.mark.parametrize("stat", STATUSES)
def test_count_with_independently_linked_minutes(stat, monkeypatch):
    _, f, facts, g, data = fixture()
    f["stat"] = stat
    before = deepcopy(f)
    result = project(f, facts, g, data)
    assert result.get("candidate") and result["evidence"]["appearances"] == 5, result
    meta = result["evidence"]
    assert meta["scope_protocol"] == pitch.LINKED_PROTOCOL and meta["linked_appearances"] == 5
    assert meta["rate_source"] == "espn" and meta["minutes_source"] == "fotmob"
    assert meta["minutes"] == 450
    assert f == before
    monkeypatch.setenv("SCOUT_SOCCER_LINKED_MINUTES", "0")
    assert project(f, facts, g, data)["missing"] == "insufficient_matched_minutes"


@pytest.mark.parametrize(
    "field,value",
    [
        ("event_id", "soccer:espn:ita.1:2:2"),
        ("date", "2026-12-07T08:00:00Z"),
        ("known_at", START),
        ("value", 91),
        ("value", 0),
        ("value", 55.1),
        ("value", None),
        ("source", "unrelated"),
    ],
)
def test_drops_only_bad_pairs(field, value):
    _, f, facts, g, data = fixture()
    data["minutes"][2][field] = value
    assert project(f, facts, g, data)["evidence"]["appearances"] == 4


def test_no_fill_or_ambiguous_pair():
    _, f, facts, g, data = fixture()
    data["minutes"].append(data["minutes"][0])
    data["stat"].pop()
    assert project(f, facts, g, data)["evidence"]["appearances"] == 3
    data["stat"][1]["value"] = 0.2
    assert project(f, facts, g, data)["missing"] == "insufficient_matched_minutes"


@pytest.mark.parametrize(
    "mutate",
    [
        "competition",
        "count",
        "time",
        "event",
        "participant",
        "forecast",
        "stat",
        "wrongplayer",
        "no_status",
        "other",
    ],
)
def test_must_not_relax_identity(mutate):
    _, f, facts, g, data = fixture()
    facts = deepcopy(facts)
    for a, b in zip(data["minutes"], data["stat"]):
        if mutate == "competition":
            a["event_id"] = b["event_id"] = a["event_id"].replace("ksa.1", "ger.1")
        elif mutate == "count":
            b["source"] = "other"
        elif mutate == "time":
            b["known_at"] = START
        elif mutate == "event":
            a["event_id"] = b["event_id"] = EVENT
        elif mutate == "participant":
            facts["identity"]["player_id"] += "4"
        elif mutate == "forecast":
            f["made_at"] = "2026-12-13T17:00:00Z"
        elif mutate == "stat":
            f["stat"] = "tackles"
        elif mutate == "wrongplayer":
            a["player_id"] = "soccer:player:espn:100"
        elif mutate == "no_status":
            a["scope"] = "full_game"
        elif mutate == "other":
            f["extra_time"] = {"p": 0.33}
    assert "missing" in project(f, facts, g, data)


def test_capture_through_the_real_sport_database(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    o, f, facts, game, data = fixture()
    root = tmp_path / "soccer"
    path = isolated_database(tmp_path, "ksa.1")
    records = []
    for i, (a, b) in enumerate(zip(data["minutes"], data["stat"])):
        key = a["event_id"]
        known = b["known_at"]
        records.append(
            Event(
                key,
                "soccer",
                2026,
                "unknown",
                None,
                None,
                a["date"],
                "espn",
                status="final",
                observed_at=known,
                known_at=known,
            )
        )
        for r, stat, unit in [(a, "minutes", "minutes"), (b, "shots", "count")]:
            player = "soccer:player:espn:999" if stat == "minutes" and i == 0 else PLAYER
            scope = "full_game" if stat == "shots" and i == 1 else "regulation"
            records.append(
                StatObservation(
                    key,
                    "soccer",
                    player,
                    "player",
                    scope,
                    "no",
                    stat,
                    unit,
                    r["value"],
                    "played",
                    r["source"],
                    str(100 + i),
                    True,
                    known,
                    known,
                )
            )
    with closing(store.connect(path)) as db:
        assert not store.put_many(db, records).get("quarantined")
    (root / "current-matches.json").write_text(json.dumps([game]))
    (path.parent / "matches.json").write_text("{}")
    monkeypatch.setattr(exp.boards, "board", lambda req: (200, {"offers": [o]}))
    monkeypatch.setattr(exp.research, "saved", lambda _: {"players": {exp.research.key(o): facts}})
    doc = {"forecasts": {exp.forecasts.offer_key(o): f}, "sport": "soccer", "at": NOW}
    result = exp.observe(root, "soccer", doc, clock=lambda: AT, budget=5)
    assert result.get("forecast") == 1, result
    assert exp.observe(root, "soccer", doc, clock=lambda: AT, budget=5)["repeat"] == 1
    with closing(op.reader(root)) as trial:
        r = op.verified(*trial.execute("SELECT body,receipt FROM pairs").fetchone())["forecasts"][0]
    assert r["candidate_version"].startswith("soccer-linked-minutes-1@")
    assert r["evidence"]["linked_appearances"] == 3
    assert r["tail_method"] == "minutes_mixture"
    assert 0 < r["raw_candidate_over"] < 1
    assert r["baseline"] == f["projection"] and r["raw_baseline_over"] == f["p_over"]
    assert not (root / "forecasts.db").exists()
