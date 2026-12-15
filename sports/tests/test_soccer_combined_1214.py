"""Two-sided and single-sided native soccer result pairs stay independently verifiable."""

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest
from forecast_feedback import opportunity as op, single_offer
from sports import soccer_combined as sc, expansion_feedback, store
from sports.expansion import isolated_database
from sports.contracts import Event, StatObservation
from sports.tests.test_soccer_linked_minutes_1214 import PLAYER, fixture

NOW = "2026-12-15T03:10:00Z"
AT = op.ts(NOW)


def example(stat="goals_assists", single=False):
    o, f, facts, g, d = fixture()
    o.update(observed_at=NOW, stat=stat, line=0.5)
    f.update(
        stat=stat, component_model=stat, model_version="expansion-components-v1", line=0.5, projection=0.48
    )
    if single:
        o.update(
            platform="underdog", sides={"over": {"offered": True}}, single_checked=True, variant="balanced"
        )
        f["platform"] = "underdog"
    load = {"minutes": d["minutes"]}
    source, parts = sc.PARTS[stat]
    for i, k in enumerate(parts):
        load[k] = [dict(r, source=source, value=int(i == 0 or j == 2)) for j, r in enumerate(d["stat"])]
    return o, f, facts, g, load


def rate(case, catalog=None):
    _, f, ps, g, d = case

    def load(player, k, s):
        assert player == PLAYER and s == "regulation"
        return d[k]

    dist = {}
    result = sc.project(f, ps, g, catalog or {}, load, distribution=dist)
    return result, dist


def test_protocol():
    doc = json.loads((Path(__file__).parents[2] / "gradecore" / "soccer_combined_1214.json").read_bytes())
    assert op.digest(doc) == sc.PROTOCOL
    assert doc["registered"] == sc.REGISTERED


@pytest.mark.parametrize("stat", list(sc.PARTS))
def test_complete_rows_are_joint_and_zeros_are_valid(stat):
    case = example(stat)
    result, dist = rate(case)
    assert result["evidence"]["appearances"] == 5
    assert result["evidence"]["minutes"] == 450
    assert result["candidate"] == 1 if stat == "shots_assisted" else 1 < result["candidate"] < 1.3
    assert sorted(r[2] for r in dist["observations"]) == [1, 1, 1, 1, 1 if stat == "shots_assisted" else 2]
    k = sc.PARTS[stat][1][0]
    for row in case[4][k]:
        row["value"] = 0
    assert rate(case)[0]["candidate"] < 0.25


@pytest.mark.parametrize(
    "mistake",
    [
        "absent",
        "future",
        "scoped",
        "duplicated",
        "source",
        "player",
        "void",
        "unfinal",
        "other",
        "date",
        "known",
        "missing",
        "fraction",
        "wrong",
        "target",
    ],
)
def test_no_implicit_zero_or_leakage(mistake):
    case = example()
    rows = case[4]["assists"]
    for r in rows[:3]:
        if mistake == "absent":
            rows.remove(r)
        elif mistake == "future":
            r["known_at"] = NOW  # later than the control forecast
        elif mistake == "scoped":
            r["scope"] = "first_half"
        elif mistake == "duplicated":
            rows.append(dict(r))
        elif mistake == "source":
            r["source"] = "fotmob"
        elif mistake == "player":
            r["player_id"] = PLAYER + "2"
        elif mistake == "void":
            r["participation"] = "did_not_play"
        elif mistake == "unfinal":
            r["final"] = False
        elif mistake == "other":
            r["event_id"] = r["event_id"].replace("ksa.1", "eng.1")
        elif mistake == "date":
            r["date"] = r["date"].replace("T10:", "T11:")
        elif mistake == "known":
            r.pop("known_at")
        elif mistake == "missing":
            r["value"] = None
        elif mistake == "fraction":
            r["value"] = 0.5
        elif mistake == "wrong":
            r["stat"] = "goals"
        elif mistake == "target":
            r["event_id"] = case[1]["identity"]["event_id"]
    result, _ = rate(case)
    assert result["missing"] == "insufficient_complete_appearances"
    assert result["evidence"]["appearances"] == 2


def test_minutes_role_and_direct_matchups():
    case = example()
    d = case[4]
    for row in d["minutes"][:2]:
        row["value"] = 30
    a, _ = rate(case)
    case[2]["context_rows"] = [
        dict(label="Starting lineup", known_at=NOW, source="feed", value="Listed substitute")
    ]
    assert rate(case)[0] == a
    case[2]["context_rows"][0]["known_at"] = "2026-12-13T20:00:00Z"
    b, _ = rate(case)
    assert b["candidate"] < a["candidate"] and b["evidence"]["lineup"] == "bench"
    c, _ = rate(case, {d["minutes"][2]["event_id"]: case[3]})
    assert c["candidate"] > b["candidate"]
    assert c["evidence"]["opponent_matches"] == 1
    for row in d["minutes"]:
        row["value"] = 18
    assert rate(case)[0]["evidence"]["minutes"] == 90
    d["minutes"][0]["value"] = 17
    assert "missing" in rate(case)[0]


@pytest.mark.parametrize(
    "patch",
    [
        dict(history_scope="full_game"),
        dict(extra_time=True),
        dict(scope="first_half"),
        dict(settlement_scope="regulation_plus_extra_time"),
        dict(component_model=None),
        dict(model_version="v-future"),
        dict(line=1),
    ],
)
def test_exact_rule(patch):
    ex = example("cards")
    ex[1].update(patch)
    assert "missing" in rate(ex)[0]


def prepare(tmp_path, monkeypatch, single, stat, missing=False):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    o, f, ps, g, d = example(stat, single)
    root = tmp_path / "soccer"
    path = isolated_database(tmp_path, "ksa.1")
    rec = []
    for i, r in enumerate(d["minutes"]):
        eid = r["event_id"]
        known = r["known_at"]
        rec.append(
            Event(
                eid,
                "soccer",
                2026,
                "unknown",
                None,
                None,
                r["date"],
                "espn",
                status="final",
                observed_at=known,
                known_at=known,
            )
        )
        for k, values in d.items():
            if k == "assists" and missing:
                continue
            x = values[i]
            rec.append(
                StatObservation(
                    eid,
                    "soccer",
                    PLAYER,
                    "player",
                    "regulation",
                    "no",
                    k,
                    "minutes" if k == "minutes" else "count",
                    x["value"],
                    "played",
                    x["source"],
                    str(500 + i),
                    True,
                    x["known_at"],
                    x["known_at"],
                )
            )
    with closing(store.connect(path)) as con:
        assert not store.put_many(con, rec).get("quarantined")
    (root / "current-matches.json").write_text(json.dumps([g]))
    (path.parent / "matches.json").write_text("{}")
    monkeypatch.setattr(sc.exp.boards, "board", lambda r: (200, {"offers": [o, o]}))
    monkeypatch.setattr(sc.exp.research, "saved", lambda s: {"players": {sc.exp.research.key(o): ps}})
    doc = {"forecasts": {sc.exp.forecasts.offer_key(o): f}, "sport": "soccer", "at": NOW}
    return root, doc, o


@pytest.mark.parametrize(
    "single,stat",
    [(True, "goals_assists"), (False, "shots_assisted"), (True, "cards"), (False, "goals_assists")],
)
def test_worker_no_double_count_and_no_member_mutation(tmp_path, monkeypatch, single, stat):
    root, doc, offer = prepare(tmp_path, monkeypatch, single, stat)
    original = deepcopy((doc, offer))
    journal = single_offer.journal(root) if single else root
    old = sc.exp.observe(root, "soccer", doc, clock=lambda: AT, budget=5, single=single)
    assert old.get("missing:requires_component_inputs") == 1, old
    out = sc.observe(root, "soccer", doc, clock=lambda: AT, budget=5)
    assert out.get("single_forecast" if single else "paired_forecast") == 1, out
    assert sc.observe(root, "soccer", doc, clock=lambda: AT, budget=5)["repeat"] == 1
    with closing(op.reader(journal)) as con:
        rows = [
            op.verified(body, r)["forecasts"][0] for body, r in con.execute("SELECT body,receipt FROM pairs")
        ]
    assert len(rows) == 2 and len(set(x["ref"] for x in rows)) == 1
    (new,) = [x for x in rows if x["candidate"] is not None]
    assert new["candidate_version"] == sc.version()
    assert new["evidence"]["scope_protocol"] == sc.PROTOCOL
    assert new["evidence"]["input_cutoff"] < NOW
    assert new["evidence"]["appearances"] == 5
    assert new["baseline"] == 0.48
    if single:
        assert single_offer.valid(new)
        assert not any(k.startswith("raw_") for k in new)
    else:
        assert 0 < new["raw_candidate_over"] < 1
    assert (doc, offer) == original and not (root / "forecasts.db").exists()


def test_no_eligible_inputs_still_record_coverage(tmp_path, monkeypatch):
    root, doc, offer = prepare(tmp_path, monkeypatch, True, "goals_assists", True)

    def run():
        return sc.observe(root, "soccer", doc, clock=lambda: AT, budget=5)

    offer["observed_at"] = "2026-12-15T03:05:17Z"
    assert not run().get("eligible")
    offer["observed_at"] = NOW
    offer.update(promotional=True)
    assert not run().get("eligible")
    offer.pop("promotional")
    assert run().get("single_missing:insufficient_complete_appearances") == 1
    assert run()["repeat"] == 1
    monkeypatch.setenv("SCOUT_SOCCER_COMBINED", "0")
    assert not run()


def test_wiring_and_failure_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(sc.exp, "observe", lambda *a, **kw: {"healthy": 1})
    monkeypatch.setattr(sc, "observe", lambda *a: 1 / 0)
    stats = {}
    expansion_feedback._opportunities(tmp_path, "soccer", {}, stats)
    assert stats["opportunity"] == stats["one_side"] == {"healthy": 1}
    assert stats["paired_counts"] == {"error": "ZeroDivisionError"}
