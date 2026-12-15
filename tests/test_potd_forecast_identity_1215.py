"""Daily publication and settlement must use the same saved CS2 forecast."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import picklog
import posts
import potd
import workspace_api
from tests.workspace_fixture import Fixture, iso, row

NOW = datetime(2026, 12, 15, 7, 35, tzinfo=UTC)
DAY = "2026-12-15"


@pytest.fixture
def slate(tmp_path, monkeypatch):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(potd, "path", lambda: tmp_path / "potd.json")
    monkeypatch.setattr(workspace_api, "_slip_table", lambda *_: None)
    monkeypatch.setattr(workspace_api, "_line_for", lambda *_: None)
    monkeypatch.setenv("SCOUT_POTD_EVIDENCE", "1")
    potd.reset()
    fx = Fixture(tmp_path)
    start = iso(NOW + timedelta(hours=2))
    fx.rows = [
        row(
            "pp:100",
            "prizepicks",
            "Top",
            "Home",
            "Away",
            27.5,
            "More",
            0.608,
            700,
            start,
            match_slug=None,
            settle_slug="hltv-700",
        ),
        row("pp:200", "prizepicks", "Next", "A", "B", 29.5, "More", 0.587, 701, start),
    ]
    for x in fx.rows:
        x.update(graded_at=iso(NOW - timedelta(minutes=5)), updated_at=iso(NOW))
    fx.seed()
    srv = SimpleNamespace(
        picklog=picklog, shared=lambda key, load, ttl: load(), slip_leg_check=lambda *a, **kw: None
    )
    snap = {
        "index": {(potd.BOOK, x["id"]): x for x in fx.rows},
        "feeds": {potd.BOOK: {"state": "ok"}},
        "at": NOW.timestamp(),
    }
    yield srv, snap, fx
    potd.reset()


def choose(srv, snap, fx):
    items = [(k, workspace_api.record_of(x)) for k, x in snap["index"].items()]
    return potd.choose(srv, "cs2", DAY, NOW, snap, items)


def test_verified_hltv_fallback_uses_the_checked_slug_for_its_draft(slate):
    srv, snap, fx = slate
    top = fx.rows[0]
    rec = workspace_api.record_of(top)
    check = workspace_api.check_leg(srv, potd.leg_of(rec), snap, {}, NOW)
    assert check["ok"]
    assert check["_ident"]["match_slug"] == "hltv-700"
    frozen = choose(*slate)
    assert frozen["player"] == "Top"
    assert frozen["forecast_id"] == frozen["settle"]["forecast_id"] == check["_fc"]["id"]
    assert frozen["settle"]["pick_id"] == check["_fc"]["pick_id"]
    assert frozen["settle"]["match_slug"] == "hltv-700"
    assert frozen["p"] == 0.608
    assert top["match_slug"] is None


@pytest.mark.parametrize("bad_event", ["hltv:701", "other:700"])
def test_no_fallback_on_conflicting_event_id(slate, bad_event):
    _srv, _snap, fx = slate
    fx.rows[0]["match_id"] = bad_event
    assert choose(*slate)["player"] == "Next"


@pytest.mark.parametrize(
    "grade,chance,pick", [("B", 0.587, "More"), ("B+", 0.65, "More"), ("B", 0.587, "Less")]
)
def test_regrade_after_check_stops_pass_without_rejecting_top(slate, monkeypatch, grade, chance, pick):
    _srv, snap, fx = slate
    top = fx.rows[0]
    top["match_slug"] = top["settle_slug"]
    draft = posts.drafts
    seen = []

    def update(rows, book, path, **kw):
        seen.append(rows[0]["id"])
        if len(seen) == 1:
            with sqlite3.connect(path) as con:
                con.execute(
                    """INSERT INTO forecasts(pick_id, kind, logged_at, match_start, line, pick, p_pick, p_more, grade, units, lambda, model_version)
                      SELECT pick_id, 'update', ?, match_start, line, ?, ?, ?, ?, units, lambda - 1, model_version
                      FROM forecasts WHERE pick_id = (SELECT id FROM picks WHERE market_id = 'pp:100')""",
                    (
                        iso(NOW - timedelta(seconds=1)),
                        pick,
                        chance,
                        chance if pick == "More" else 1 - chance,
                        grade,
                    ),
                )
        return draft(rows, book, path, **kw)

    monkeypatch.setattr(posts, "drafts", update)
    assert choose(*slate) is None
    assert seen == ["pp:100"]
    assert not potd._NO.get(("cs2", DAY))
    top.update(p=chance, side=pick, grade=grade, model_grade=grade, proj=top["proj"] - 1)
    # Remove the runner-up to isolate the refreshed forecast even on a probability tie.
    snap["index"].pop(("prizepicks", "pp:200"))
    current = choose(*slate)
    assert current["forecast_id"] == current["settle"]["forecast_id"]
    assert current["p"] == chance


def test_an_owner_test_cannot_supply_a_publication_over_the_real_pick(slate):
    _srv, _snap, fx = slate
    top = fx.rows[0]
    top["match_slug"] = top["settle_slug"]
    with sqlite3.connect(picklog.DB) as con:
        extra = fx.seed_row(con, dict(top, id="pp:other"), p_saved=0.59)
        con.execute("UPDATE picks SET test = 1 WHERE id = ?", (extra,))
    assert choose(*slate)["player"] == "Next"


@pytest.mark.parametrize("changed", ["id", "revision", "read_rev", None])
def test_a_cached_detail_can_only_explain_its_own_forecast(slate, monkeypatch, changed):
    srv, _snap, fx = slate
    top = fx.rows[0]
    top["match_slug"] = top["settle_slug"]
    rec = workspace_api.record_of(top)
    fc = workspace_api.forecast_for(srv, top)
    if changed == "id":
        fc["id"] += 1
    if changed == "revision":
        rec["offer"]["revision"] = "replaced"
    if changed == "read_rev":
        rec["scout"]["read_rev"] = "replaced"
    doc = {
        "record": rec,
        "forecast": fc,
        "grade_inputs": {"factors": [{"live": True, "label": "Opponent pace", "effect": 2}]},
    }
    monkeypatch.setattr(workspace_api, "_line_for", lambda *_: (200, json.dumps(doc)))
    current = choose(*slate)
    assert current["player"] == "Top"
    assert "Projection 29 against the 27.5 line" in current["read"]
    assert ("Opponent pace" in current["read"]) is (changed is None)


@pytest.mark.parametrize(
    "change",
    [
        {"stake_reason": "recent record disagrees"},
        {"proj": 28.0},
        {"model_outcomes": {"over": 0.59, "under": 0.38, "push": 0.03}},
    ],
)
def test_updated_ranking_inputs_require_a_fresh_pass_even_when_read_revision_is_unchanged(slate, change):
    srv, snap, fx = slate
    top = fx.rows[0]
    top["match_slug"] = top["settle_slug"]
    rec = workspace_api.record_of(top)
    snap["index"][("prizepicks", "pp:100")] = dict(top, **change)
    assert workspace_api.check_leg(srv, potd.leg_of(rec), snap, {}, NOW)["ok"]
    assert potd.verify(srv, "cs2", rec, NOW, snap)[0] == "retry"


def test_no_extra_database_read_on_an_unchanged_eligible_row(slate, monkeypatch):
    _srv, _snap, fx = slate
    fx.rows[0]["match_slug"] = fx.rows[0]["settle_slug"]
    reads = []
    fetch = workspace_api._fc_read

    def counted(srv, x):
        reads.append(x["id"])
        return fetch(srv, x)

    monkeypatch.setattr(workspace_api, "_fc_read", counted)
    assert choose(*slate)["player"] == "Top"
    assert reads == ["pp:100"]


def test_unavailable_confirmation_on_a_rejected_draft_does_not_promote_another_row(slate, monkeypatch):
    _srv, _snap, fx = slate
    fx.rows[0]["match_slug"] = fx.rows[0]["settle_slug"]

    def busy_draft(*args, **kwargs):
        monkeypatch.setattr(workspace_api, "_fc_read", lambda *_: (200, {"state": "busy"}, 1))
        return {"drafts": []}

    monkeypatch.setattr(posts, "drafts", busy_draft)
    assert choose(*slate) is None
    assert not potd._NO.get(("cs2", DAY))
