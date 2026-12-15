"""Isolated pregame worker, two independent input stores and controlled opponent changes."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from forecast_feedback import opportunity as op
from forecast_feedback import single_offer
from sports import expansion_feedback, soccer_period_results, store
from sports import soccer_team_boxes as boxes
from sports import soccer_team_trial as trial
from sports.contracts import ContextSnapshot, Event, StatObservation
from sports.expansion import isolated_database
from sports.tests.test_opportunity_expansion_1214 import example

NOW = "2026-12-19T10:00:00Z"
AT = op.ts(NOW)
START = "2026-12-20T17:00:00Z"
PAST = "2026-12-18T09:30:00Z"
PID = boxes.PLAYER + "731"
A, B, C = [boxes.TEAM + str(i) for i in (11, 12, 13)]
TARGET = "soccer:espn:eng.1:900:900"


def game(i, *, opp=False):
    first = B if opp else A
    key = f"soccer:espn:eng.1:{i}:{i}"
    start = f"2026-12-{i:02d}T14:00:00Z"
    participants = [{"id": k, "name": k.split(":")[-1] + " FC"} for k in (first, C)]
    players = [
        {"id": boxes.PLAYER + ("725" if opp else "731"), "team_id": first},
        {"id": boxes.PLAYER + "733", "team_id": C},
    ]
    match = {
        "event_id": key,
        "competition": "eng.1",
        "status": "final",
        "start": start,
        "participants": participants,
        "players": players,
        "scores": {first: 1, C: 0},
        "source_status": "STATUS_FULL_TIME",
        "period": 2,
        "summary_checked_at": PAST,
    }
    g = {
        "id": str(i),
        "date": start,
        "competitors": [],
        "status": {"type": {"completed": True, "state": "post", "name": "STATUS_FULL_TIME"}},
    }
    summary = {
        "header": {"id": str(i), "league": {"slug": "eng.1"}, "competitions": [g]},
        "boxscore": {"teams": []},
        "rosters": [],
    }
    for n, p in enumerate(players):
        tid = p["team_id"].split(":")[-1]
        g["competitors"].append({"id": tid, "homeAway": ("home", "away")[n], "score": str(1 - n)})
        stats = {
            "totalPasses": 500,
            "accuratePasses": 400,
            "possessionPct": 50,
            "totalShots": 14,
            "shotsOnTarget": 5,
        }
        summary["boxscore"]["teams"].append(
            {"team": {"id": tid}, "statistics": [{"name": k, "displayValue": str(v)} for k, v in stats.items()]}
        )
        summary["rosters"].append(
            {
                "team": {"id": tid},
                "roster": [
                    {"athlete": {"id": p["id"].split(":")[-1]}, "stats": [{"name": "appearances", "value": 1}]}
                ],
            }
        )
    return summary, match


def set_stat(summary, index, name, value):
    stats = summary["boxscore"]["teams"][index]["statistics"]
    old = next(x for x in stats if x["name"] == name)
    if value is None:
        stats.remove(old)
    else:
        old.update(displayValue=str(value))


def market():
    entries = []
    for pid, label, price in ((A, "home", 0.6), (B, "away", 0.17), (None, "Draw", 0.23)):
        entries.append(
            {
                "participant_id": pid,
                "market_id": label,
                "label": label,
                "bid": price - 0.01,
                "ask": price + 0.01,
                "mid": price,
            }
        )
    return {"kalshi": {"start": START, "venue": "kalshi", "checked_at": NOW, "outcomes": entries}}


def test_registration():
    p = Path(__file__).parents[2] / "gradecore" / "soccer_team_1215.json"
    data = json.loads(p.read_bytes())
    assert op.digest(data) == boxes.PROTOCOL and data["registered"] == boxes.REGISTERED


@pytest.mark.parametrize(
    "problem", ["league", "event", "contest", "status", "period", "rosters", "club", "score", "date", "extra"]
)
def test_unverified_final(problem):
    s, m = game(1)
    h = s["header"]
    g = h["competitions"][0]
    if problem == "league":
        h["league"]["slug"] = "ita.1"
    if problem == "event":
        h["id"] = "55"
    if problem == "contest":
        g["id"] = "55"
    if problem == "status":
        g["status"]["type"]["completed"] = False
    if problem == "period":
        g["status"]["period"] = 3
    if problem == "extra":
        g["status"]["type"]["name"] = "STATUS_FINAL_AET"
    if problem == "club":
        s["boxscore"]["teams"][0]["team"]["id"] = "88"
    if problem == "score":
        g["competitors"][0]["score"] = "0"
    if problem == "date":
        g["date"] = START
    if problem == "rosters":
        s["rosters"][1]["roster"] = s["rosters"][0]["roster"]
    with pytest.raises(ValueError):
        boxes.final(s, m)


@pytest.mark.parametrize("value", [None, "", True, "NaN", -1, 15, 1.5, 0])
def test_explicit_zero_and_missing_stats_are_different(value):
    s, m = game(1)
    set_stat(s, 0, "shotsOnTarget", value)
    set_stat(s, 0, "possessionPct", "5.5")
    d = boxes.final(s, m)
    assert d["teams"][A]["possession"] is None and d["teams"][C]["possession"] is None
    assert d["teams"][A]["sot"] == (0 if value == 0 else None)
    assert d["teams"][C]["sot"] == 5
    assert not trial._series([d], (A, B), False)[0]


def test_team_revisions_as_of_and_gates(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    root = tmp_path / "soccer"
    root.mkdir()
    s, m = game(1)

    def snapshot(at=AT):
        return boxes.histories(root, (A, B), "eng.1", TARGET, at, {}, saves=False)

    assert soccer_period_results.on_final(root, s, m, PAST, clock=lambda: AT) == {}
    assert snapshot(AT - 1) == {}
    assert snapshot()[m["event_id"]]["teams"][A]["passes"] == 500
    boxes.capture(root, s, m, NOW, clock=lambda: AT)
    set_stat(s, 0, "totalPasses", 600)
    boxes.capture(root, s, m, NOW, clock=lambda: AT + 5)
    assert snapshot()[m["event_id"]]["teams"][A]["passes"] == 500
    assert snapshot(AT + 5)[m["event_id"]]["teams"][A]["passes"] == 600
    with closing(sqlite3.connect(root / boxes.FILE)) as con:
        assert con.execute("select count(*) from boxes").fetchone()[0] == 2
    assert not boxes.histories(root, (A, B), "eng.1", m["event_id"], AT + 5, {}, saves=False)
    assert not boxes.histories(root, (A, B), "ita.1", TARGET, AT + 5, {}, saves=False)
    monkeypatch.setenv("SCOUT_SOCCER_TEAM_TRIAL", "0")
    s, m = game(2)
    boxes.capture(root, s, m, NOW, clock=lambda: AT)
    assert m["event_id"] not in snapshot()
    monkeypatch.setattr(boxes, "capture", lambda *a, **k: 1 / 0)
    assert soccer_period_results.on_final(root, s, m, PAST, clock=lambda: AT) == {}


def prepare(tmp_path, monkeypatch, stat="passes_attempted", *, single=False, fd=False):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    path = isolated_database(tmp_path, "eng.1")
    root = tmp_path / "soccer"
    root.mkdir(exist_ok=True)
    o, f, ps, g = example("soccer")
    o.update(stat=stat, start=START, observed_at=NOW, line=3.5 if stat == "saves" else 51)
    f.update(
        stat=stat,
        start=START,
        made_at=NOW,
        projection=3.7 if stat == "saves" else 56.7,
        line=o["line"],
        p_over=0.55,
        p_under=0.45,
        p_push=0,
    )
    if single:
        o.update(
            platform="underdog", sides={"over": {"offered": True}}, single_checked=True, variant="balanced"
        )
        f["platform"] = "underdog"
    f["identity"].update(event_id=TARGET, competition="eng.1", player_id=PID)
    ps.update(checked_at=NOW)
    g.update(
        start=START,
        event_id=TARGET,
        competition="eng.1",
        participants=[{"id": A}, {"id": B}],
        players=[{"id": PID, "team_id": A, "identity_source": "espn_team_roster", "identity_known_at": PAST}],
    )
    canonical = [
        Event(
            TARGET,
            "soccer",
            2026,
            "unknown",
            A,
            B,
            START,
            "espn",
            status="scheduled",
            observed_at=PAST,
            known_at=PAST,
        )
    ]
    catalog = {}
    for i in range(1, 7):
        s, m = game(i, opp=i > 3)
        eid = m["event_id"]
        catalog[eid] = m
        canonical.append(
            Event(
                eid,
                "soccer",
                2026,
                "unknown",
                B if i > 3 else A,
                C,
                m["start"],
                "espn",
                status="final",
                observed_at=PAST,
                known_at=PAST,
            )
        )
        if fd:
            fixture = {
                "file": "E0",
                "slug": "eng.1",
                "home": m["participants"][0]["name"],
                "away": "13 FC",
                "fthg": 1,
                "ftag": 0,
                "start": m["start"],
                "closing": {},
                "stats": {k: {"shots": 12, "shots_on_target": 5} for k in ("home", "away")},
            }
            assert boxes.fd.store(root, [fixture], [m], PAST) == (1, 1)
        else:
            boxes.capture(root, s, m, PAST, clock=lambda: op.ts(PAST))
        if i > 3:
            continue
        for name, value, source in [
            ("minutes", 90, "fotmob"),
            (stat, 3 if stat == "saves" else 50, trial.STATS[stat]),
        ]:
            canonical.append(
                StatObservation(
                    eid,
                    "soccer",
                    PID,
                    "player",
                    "regulation",
                    "no",
                    name,
                    "minutes" if name == "minutes" else "count",
                    value,
                    "played",
                    source,
                    str(i),
                    True,
                    PAST,
                    PAST,
                )
            )
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, canonical).get("quarantined")
    (root / "current-matches.json").write_text(json.dumps([g]))
    (path.parent / "matches.json").write_text(json.dumps(catalog))
    (root / "market-prices.json").write_text(json.dumps({TARGET: market()}))
    monkeypatch.setattr(trial.exp.boards, "board", lambda r: (200, {"offers": [o, o]}))
    monkeypatch.setattr(trial.exp.research, "saved", lambda s: {"players": {trial.exp.research.key(o): ps}})
    doc = {"forecasts": {trial.exp.forecasts.offer_key(o): f}, "sport": "soccer", "at": NOW}
    return root, doc, o, f, ps, g


@pytest.mark.parametrize(
    "stat,single,fd",
    [
        ("passes_attempted", False, False),
        ("saves", False, False),
        ("saves", True, False),
        ("saves", False, True),
    ],
)
def test_seals_one_prediction_per_native_offer(tmp_path, monkeypatch, stat, single, fd):
    root, doc, o, f, ps, _g = prepare(tmp_path, monkeypatch, stat, single=single, fd=fd)
    original = deepcopy((doc, o, ps))

    def run():
        return trial.observe(root, "soccer", doc, clock=lambda: AT, budget=5)

    r = run()
    assert r["single_forecast" if single else "paired_forecast"] == 1, r
    assert run()["repeat"] == 1
    with closing(op.reader(single_offer.journal(root) if single else root)) as con:
        (row,) = [
            op.verified(body, rc)["forecasts"][0] for body, rc in con.execute("select body,receipt from pairs")
        ]
    assert row["baseline"] == f["projection"]
    assert row["candidate"] == (3 if stat == "saves" else 50)
    assert row["candidate_version"] == trial.version()
    e = row["evidence"]
    assert e["team"] == A and e["opponent"] == B and e["appearances"] == 3
    assert e["team_sources"] == {("football-data" if fd else "espn"): 6}
    assert e["market_diagnostic"]["win_draw_loss"] == [0.6, 0.23, 0.17]
    assert e["scope_protocol"] == boxes.PROTOCOL and not e["newer_input"]
    assert "raw_candidate_over" not in row if single else 0 < row["raw_candidate_over"] < 1
    if single:
        assert single_offer.valid(row)
    else:
        assert op.ts(row["quote_until"]) == AT + trial.exp.boards.MAX_AGE
    assert (doc, o, ps) == original and not (root / "forecasts.db").exists()


def read_now(case):
    root, _, _, f, ps, g = case
    return trial.Reader(root, AT, time.monotonic() + 4).project(f, ps, g, {})


@pytest.mark.parametrize("stat", ["passes_attempted", "saves"])
def test_only_the_opponent_changes(tmp_path, monkeypatch, stat):
    case = prepare(tmp_path, monkeypatch, stat)
    old = read_now(case)
    for i in range(4, 7):
        s, m = game(i, opp=True)
        if stat == "passes_attempted":
            set_stat(s, 0, "possessionPct", 70)
            set_stat(s, 1, "possessionPct", 30)
            set_stat(s, 1, "totalPasses", 300)
            set_stat(s, 1, "accuratePasses", 250)
        else:
            set_stat(s, 0, "shotsOnTarget", 9)
        boxes.capture(case[0], s, m, NOW, clock=lambda: AT)
    new = read_now(case)
    assert old["candidate"] == (50 if stat == "passes_attempted" else 3)
    assert new["candidate"] == (40 if stat == "passes_attempted" else 4.2)
    assert old["evidence"]["own_opportunities"] == new["evidence"]["own_opportunities"]
    if stat == "passes_attempted":
        assert new["evidence"]["expected_possession"] == 0.4
        # No new passes. Only the opponent's recorded possession changes.
        set_stat(s, 0, "possessionPct", 60)
        set_stat(s, 1, "possessionPct", 40)
        boxes.capture(case[0], s, m, NOW, clock=lambda: AT)
        assert read_now(case)["candidate"] != new["candidate"]
    assert old["evidence"]["history_hash"] != new["evidence"]["history_hash"]


@pytest.mark.parametrize(
    "change",
    [
        "late",
        "wrong_team",
        "unknown_at",
        "player",
        "extra",
        "wrong_scope",
        "club_duplicate",
        "schedule",
        "stat",
    ],
)
def test_wrong_scope_identity_or_clock_cannot_feed_model(tmp_path, monkeypatch, change):
    case = prepare(tmp_path, monkeypatch)
    _, _, _, f, ps, g = case
    if change == "late":
        ps["checked_at"] = START
    if change == "wrong_team":
        g["players"][0]["team_id"] = C
    if change == "unknown_at":
        g["players"][0].pop("identity_known_at")
    if change == "player":
        f["identity"]["player_id"] = PID + "a"
    if change == "extra":
        f["extra_time"] = {"p": 0.1}
    if change == "wrong_scope":
        f["settlement_scope"] = "full_game"
    if change == "club_duplicate":
        g["participants"].append(g["participants"][0])
    if change == "schedule":
        g["start"] = NOW
    if change == "stat":
        f["history_scope"] = "first_half"
    assert read_now(case)["candidate"] is None


@pytest.mark.parametrize(
    "modifier",
    [
        "late",
        "earlier",
        "wrong",
        "same",
        "played",
        "unknown",
        "partial",
        "overtime",
        "source",
        "negative",
        "bool",
        "fraction",
    ],
)
def test_player_pair_integrity(modifier):
    r = StatObservation(
        TARGET,
        "soccer",
        PID,
        "player",
        "regulation",
        "no",
        "saves",
        "count",
        0,
        "played",
        "espn",
        "900",
        True,
        PAST,
        PAST,
    )
    rows = [r]
    if modifier == "late":
        rows = [replace(r, observed_at=START)]
    if modifier == "earlier":
        rows = [replace(r, known_at=START)]
    if modifier == "wrong":
        rows = [replace(r, participant_id=PID + "1")]
    if modifier == "same":
        rows.append(replace(r, value=1))
    if modifier == "played":
        rows = [replace(r, participation="did_not_play")]
    if modifier == "unknown":
        rows = [replace(r, value=None)]
    if modifier == "partial":
        rows = [replace(r, final=False)]
    if modifier == "overtime":
        rows = [replace(r, includes_overtime="yes")]
    if modifier == "source":
        rows = [replace(r, source="fotmob")]
    if modifier == "negative":
        rows = [replace(r, value=-1)]
    if modifier == "bool":
        rows = [replace(r, value=False)]
    if modifier == "fraction":
        rows = [replace(r, value=1.5)]
    assert trial._counts([r], "saves", PID, AT)[TARGET][0] == 0
    assert not trial._counts(rows, "saves", PID, AT)


def test_missing_opponent_and_half_keeper_cannot_be_scaled(tmp_path, monkeypatch):
    case = prepare(tmp_path, monkeypatch, "saves")
    root, doc, _, _, _, _ = case
    path = root / "eng.1" / "canonical.db"
    r = StatObservation(
        "soccer:espn:eng.1:1:1",
        "soccer",
        PID,
        "player",
        "regulation",
        "no",
        "minutes",
        "minutes",
        38,
        "played",
        "fotmob",
        "1",
        True,
        NOW,
        NOW,
    )
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, [r]).get("quarantined")
    assert read_now(case)["missing"] == "insufficient_matched_team_minutes"
    s, m = game(6, opp=True)
    set_stat(s, 0, "shotsOnTarget", None)
    boxes.capture(root, s, m, NOW, clock=lambda: AT)
    r = trial.observe(root, "soccer", doc, clock=lambda: AT, budget=5)
    assert r.get("paired_missing:insufficient_team_history") == 1, r
    set_stat(s, 1, "totalShots", 8)
    boxes.capture(root, s, m, NOW, clock=lambda: AT)
    assert trial.observe(root, "soccer", doc, clock=lambda: AT, budget=5)["repeat"] == 1


@pytest.mark.parametrize(
    "issue", ["stale", "future", "price", "undated", "wide", "draw", "other", "start", "id", "partial", "venue"]
)
def test_exchange_quote_must_be_complete_before_lock(issue):
    data = market()
    q = data["kalshi"]
    p = q["outcomes"][0]
    assert trial._market(data, (B, A), op.ts(START), AT)["win_draw_loss"] == [0.17, 0.23, 0.6]
    if issue == "stale":
        q["checked_at"] = op.iso(AT - 900)
    if issue == "future":
        q["checked_at"] = op.iso(AT + 1)
    if issue == "undated":
        q.pop("checked_at")
    if issue == "price":
        p.update(mid=0.45)
    if issue == "wide":
        p.update(bid=0.5, ask=0.7)
    if issue == "draw":
        q["outcomes"][2]["label"] = "Winner"
    if issue == "other":
        p.update(participant_id=C)
    if issue == "start":
        q["start"] = NOW
    if issue == "id":
        p["market_id"] = "Draw"
    if issue == "partial":
        q["outcomes"].pop()
    if issue == "venue":
        q["venue"] = "other"
    assert trial._market(data, (A, B), op.ts(START), AT) is None


def test_complete_pregame_eleven_changes_minutes_and_no_postgame_use(tmp_path, monkeypatch):
    case = prepare(tmp_path, monkeypatch)
    root, _, _, _, _, g = case
    records = []
    for idx in range(22):
        pid = boxes.PLAYER + str(300 + idx)
        g["players"].append({"id": pid, "team_id": A if idx < 11 else B})
        records.append(
            ContextSnapshot(
                "soccer",
                "starter",
                pid,
                TARGET,
                "source_listed",
                "yes",
                source="espn",
                observed_at=NOW,
                known_at=NOW,
            )
        )
    bench = replace(records[0], subject_id=PID, present="no")
    records.append(bench)
    assert trial._lineup(records, g, AT)[0][PID] == "bench"
    assert not trial._lineup(records[1:], g, AT)[0]
    assert PID not in trial._lineup([*records[:-1], replace(bench, known_at=START)], g, AT)[0]
    prior = read_now(case)
    with closing(store.connect(root / "eng.1" / "canonical.db")) as con:
        records.append(
            StatObservation(
                "soccer:espn:eng.1:1:1",
                "soccer",
                PID,
                "player",
                "regulation",
                "no",
                "minutes",
                "minutes",
                30,
                "played",
                "fotmob",
                "1",
                True,
                NOW,
                NOW,
            )
        )
        assert not store.put_many(con, records).get("quarantined")
    result = read_now(case)
    assert result["evidence"]["lineup"] == "bench"
    assert result["evidence"]["expected_minutes"] < prior["evidence"]["expected_minutes"]
    assert result["candidate"] < prior["candidate"]


@pytest.mark.parametrize("issue", ["clock", "score", "club", "period", "source", "unknown", "team", "blank"])
def test_football_data_revalidation(tmp_path, monkeypatch, issue):
    case = prepare(tmp_path, monkeypatch, "saves", fd=True)
    root = case[0]
    path = root / "eng.1" / "matches.json"
    catalog = json.loads(path.read_text())
    m = catalog["soccer:espn:eng.1:1:1"]
    assert read_now(case)["candidate"] == 3
    if issue == "clock":
        m["summary_checked_at"] = START
    if issue == "score":
        m["scores"][A] = 0
    if issue == "club":
        m["participants"][0]["name"] = "other"
    if issue == "period":
        m["period"] = 3
    if issue == "source":
        m["source_status"] = "STATUS_FINAL_AET"
    if issue == "unknown":
        m["players"][0]["identity_source"] = "espn_team_roster"
    if issue == "team":
        m["players"][0]["team_id"] = C
    if issue == "blank":
        with closing(boxes.fd.connect(root)) as con, con:
            con.execute("update fixtures set stats='{}' where event_id=?", (m["event_id"],))
    path.write_text(json.dumps(catalog))
    assert read_now(case)["candidate"] is None


def test_job_isolated_and_private(tmp_path, monkeypatch):
    root, doc, offer, f, _, _ = prepare(tmp_path, monkeypatch)

    def run():
        return trial.observe(root, "soccer", doc, clock=lambda: AT, budget=5)

    offer["observed_at"] = op.iso(AT - trial.exp.boards.MAX_AGE)
    assert not run().get("eligible")
    offer["observed_at"] = NOW
    offer["promotional"] = True
    assert not run().get("eligible")
    offer.pop("promotional")
    offer["sides"]["over"]["offered"] = False
    assert not run().get("eligible")
    offer["sides"]["over"]["offered"] = True
    f["offer_revision"] = "old"
    assert not run().get("eligible")
    f["offer_revision"] = offer["revision"]
    monkeypatch.setenv("SCOUT_SOCCER_TEAM_TRIAL", "0")
    assert not run()
    assert not (root / op.FILE).exists()
    monkeypatch.setattr(trial.exp, "observe", lambda *a, **kw: {"ok": 1})
    monkeypatch.setattr(trial, "observe", lambda *a, **kw: 1 / 0)
    stats = {}
    expansion_feedback._opportunities(root, "soccer", {}, stats)
    assert stats["opportunity"] == stats["one_side"] == {"ok": 1}
    assert stats["team_pressure"] == {"error": "ZeroDivisionError"}
