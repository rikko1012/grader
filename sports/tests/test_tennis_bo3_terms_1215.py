"""Exercise real Underdog conversion. Private terms must not affect a public byte."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy

import pytest

from sports import expansion_board as board
from sports import expansion_offers as offers
from sports import tennis_bo3_terms_1215 as terms
from sports.tests import test_tennis_bo3_reconciliation_1215 as base


def raw():
    body = {
        "players": [],
        "appearances": [],
        "solo_games": [
            {
                "id": 472,
                "status": "scheduled",
                "home_player_id": "p0",
                "away_player_id": "p1",
                "scheduled_at": base.START,
                "title": "First v Second",
                "sport_group_name": "ATP Challenger Example",
            }
        ],
        "over_under_lines": [],
    }
    for i, name in enumerate(("First", "Second")):
        body["players"].append(
            {"id": f"p{i}", "sport_id": "TENNIS", "first_name": "Test", "last_name": name}
        )
        body["appearances"].append(
            {"id": f"app{i}", "player_id": f"p{i}", "match_id": 472, "match_type": "SoloGame"}
        )
    for i, o in enumerate(base.source()[0]):
        line = {
            "id": o["offer_id"],
            "line_type": "balanced",
            "status": "active",
            "stat_value": o["line"],
            "over_under": {
                "id": f"ml-{i}",
                "category": "player_prop",
                "appearance_stat": {
                    "appearance_id": f"app{i % 2}",
                    "stat": o["stat"],
                    "display_stat": o["label"],
                },
            },
            "options": [
                {"choice": c, "payout_multiplier": v, "status": "active", "updated_at": base.ISSUE}
                for c, v in (("higher", 0.87), ("lower", 1.08))
            ],
        }
        body["over_under_lines"].append(line)
    return body


def collect(root, monkeypatch, body, enabled):
    monkeypatch.setenv(base.capture.SWITCH, enabled)
    monkeypatch.setattr(board, "root", lambda sport: root)
    monkeypatch.setattr(board, "now_utc", lambda: base.OBS)
    monkeypatch.setattr(board, "_shared_pp", lambda sport: ([], {"ok": True}))
    monkeypatch.setattr("sports.expansion_sources.get_json", lambda *a, **kw: deepcopy(body))
    monkeypatch.setattr("sports.expansion_odds.collect", lambda *a: ([], {}))
    snap = board.collect("tennis")
    with closing(sqlite3.connect(root / "quotes.db")) as db:
        history = db.execute("SELECT * FROM revisions ORDER BY id").fetchall()
    return snap, (root / "board.json").read_bytes(), history


@pytest.mark.parametrize("failure", ["none", "save", "prepare"])
def test_terms_do_not_change_member_bytes_revisions_or_archive(monkeypatch, tmp_path, failure):
    body = raw()
    a = collect(tmp_path / "off", monkeypatch, body, "0")
    assert not (tmp_path / "off" / terms.FILE).exists()
    if failure != "none":

        def fail(*args):
            raise OSError("disk pressure")

        monkeypatch.setattr(terms, failure, fail)
    b = collect(tmp_path / "on", monkeypatch, body, "1")
    assert a == b
    assert a[0]["offers"] == offers.underdog(body, base.OBS) and len(a[-1]) == 3
    path = tmp_path / "on" / terms.FILE
    if failure == "none":
        saved = json.loads(path.read_bytes())
        assert len(saved["lines"]) == 3 and saved["observed"] == base.OBS
        assert all(terms.key(o) in saved["lines"] for o in b[0]["offers"])
        assert b"Test First" not in path.read_bytes()
    else:
        assert not path.exists()


@pytest.mark.parametrize(
    "case",
    [
        "boost",
        "supercharge",
        "discount",
        "future_side",
        "duplicate",
        "ambiguous",
        "other_id",
        "missing_clock",
    ],
)
def test_provider_fields_discarded_by_public_converter_cannot_admit_a_trio(case):
    body = raw()
    previous = offers.underdog(body, base.OBS)
    line = body["over_under_lines"][0]
    if case == "boost":
        line["over_under"]["boost"] = True
    if case == "supercharge":
        line["over_under"]["supercharge_type"] = "yes"
    if case == "discount":
        line["non_discounted_stat_value"] = 0
    if case == "future_side":
        line["options"][1]["updated_at"] = base.START
    if case == "duplicate":
        body["over_under_lines"].append(deepcopy(line))
    if case == "ambiguous":
        line["options"].append(deepcopy(line["options"][0]))
    if case == "other_id":
        line["over_under_id"] = "wrong"
    if case == "missing_clock":
        line["options"][1].pop("updated_at")
    rows = offers.underdog(body, base.OBS)
    assert rows[0]["revision"] == previous[0]["revision"]
    proof = terms.prepare(body, rows, base.OBS)
    assert terms.key(rows[0]) not in proof["lines"] and len(proof["lines"]) == 2


@pytest.mark.parametrize(
    "case", ["later_offer", "missing_sidecar", "earlier_board", "different_revision", "carried"]
)
def test_withhold_private_group_when_proof_is_old_missing_or_post_forecast(tmp_path, monkeypatch, case):
    doc = base.install(tmp_path, monkeypatch)
    path = tmp_path / terms.FILE
    proof = json.loads(path.read_bytes())
    if case == "later_offer":
        next(iter(proof["lines"].values()))["under"] = base.OBS
    if case == "earlier_board":
        proof["observed"] = base.ISSUE
    if case == "different_revision":
        proof["lines"].popitem()
    if case == "carried":
        base.capture.exp.boards.board(None)[1]["sources"]["underdog"]["carried"] = 3
    terms.save(tmp_path, proof)
    if case == "missing_sidecar":
        path.unlink()
    result = base.capture.observe(tmp_path, "tennis", doc, clock=lambda: base.NOW, budget=2)
    assert result.get("sealed_trios", 0) == 0
    with closing(base.op.reader(tmp_path)) as con:
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 0
