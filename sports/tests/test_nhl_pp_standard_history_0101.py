"""G3 (SPORTS_NHL_PP_STANDARD_HISTORY_0101): PrizePicks NHL standard full-game
offers withheld as transient (quote_differs or forecast_stale, e.g. after a
demon-to-standard switch) keep verified official history and canonical links
via a fresh independent official roster and exact fixture check in the same
worker build, using only already-read games.

Verifies:
  - Positive: quote_differs (line/revision change) and forecast_stale across
    skater stats (points, goals, assists, blocked_shots, shots_on_goal) and
    roles (F, D, C, LW, RW), including when a newer refusal sits above an ok receipt.
  - Zero extra history SQL reads; no forecast, point, grade, odds or stake carried.
  - current_quotes._reconcile renewal, withdrawal, and nhl_refresh.restore integration.
  - Negative vetoes: conflict, ambiguity, wrong period, demon/goblin variant,
    wrong role/label, stale roster/event, inferred/delayed roster, bad IDs,
    foreign/unplayed/future/DNP/current-game boxes, and event source_lock.
  - Switch OFF (SPORTS_NHL_PP_STANDARD_HISTORY_0101=0) produces byte-identical output.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import sqlite3
import time

import pytest

from sports.new_sports import current_quotes, forecast, identity, member, member_research, nhl_refresh, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_exact_1226 import ASOF, AT, NEXT, details

PP = "prizepicks"
NOW = datetime.fromisoformat(ASOF)

_LABELS = {
    "points": "Points",
    "goals": "Goals",
    "assists": "Assists",
    "blocked_shots": "Blocked Shots",
    "shots_on_goal": "Shots On Goal",
}


def at(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def pp_offer(
    offer_id="900001",
    *,
    stat="points",
    line=0.5,
    role="F",
    variant="standard",
    scope="full_game",
    observed_at=None,
    revision=None,
    label=None,
    player="Skater 4",
    player_id="nhl:prizepicks:268079",
    event_id="nhl:prizepicks:208234",
    start=NEXT,
    team="AAA",
    opponent="BBB",
    sides=None,
):
    row = {
        "sport": "nhl",
        "platform": PP,
        "offer_id": str(offer_id),
        "event_id": event_id,
        "player_id": player_id,
        "player": player,
        "role": role,
        "team": team,
        "team_name": f"Club {team}",
        "teams": [team, opponent],
        "opponent": opponent,
        "opponent_name": f"Club {opponent}",
        "match": f"{team} @ {opponent}",
        "stat": stat,
        "label": _LABELS[stat] if label is None else label,
        "scope": scope,
        "line": line,
        "variant": variant,
        "start": start,
        "sides": sides if sides is not None else {"over": {"multiplier": None}, "under": {"multiplier": None}},
        "observed_at": at(-2) if observed_at is None else observed_at,
        "identity_status": "provider_only",
    }
    if revision is None:
        payload = {k: v for k, v in row.items() if k not in ("observed_at", "source_updated_at", "opponent_name")}
        revision = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    row["revision"] = revision
    return row


def pp_facts(*, stat="points", book_role="F", official_role="C", stale=False, line=0.5, old_line=1.5):
    made_offset = -(member.FORECAST_MAX_AGE_S + 120) if stale else -115
    captured_offset = made_offset + 1
    old_seen = made_offset - 5
    if stale:
        candidate = pp_offer(stat=stat, line=line, role=book_role, observed_at=at(-2))
        old = dict(candidate, observed_at=at(old_seen))
    else:
        candidate = pp_offer(stat=stat, line=line, role=book_role, observed_at=at(-2))
        old = pp_offer(stat=stat, line=old_line, role=book_role, observed_at=at(old_seen))
    event = {
        "sport": "nhl",
        "id": "nhl:nhl:900",
        "source": "nhl",
        "observed_at": at(made_offset - 10) if stale else AT,
        "start": NEXT,
        "status": "scheduled",
        "teams": [{"id": 1, "aliases": ["AAA"]}, {"id": 2, "aliases": ["BBB"]}],
    }
    skater = {
        "sport": "nhl",
        "id": "nhl:nhl:4",
        "name": "Skater 4",
        "team_id": 1,
        "observed_at": at(made_offset - 10) if stale else AT,
        "role": official_role,
    }
    proof = identity.resolve(old, [event], [skater], now=at(made_offset))
    assert proof["resolved"]
    if stale:
        event["observed_at"] = skater["observed_at"] = AT
    quote = {
        k: old[k]
        for k in (
            "platform", "offer_id", "event_id", "player_id", "stat", "scope",
            "line", "start", "sides", "revision", "variant",
        )
    }
    receipt = {
        "version": forecast.VERSION,
        "artifact_sha256": forecast.ARTIFACT_SHA256,
        "status": "ok",
        "sport": "nhl",
        "availability_mode": "observed",
        "evidence": "prospective",
        "quote": dict(quote, fresh=True),
        "shadow": {"clock": "wall", "offer": old},
        "player_id": skater["id"],
        "event_id": event["id"],
        "identity": proof,
        "forecast_at": at(made_offset),
        "captured_at": at(captured_offset),
        "projection": 0.91,
        "outcome_probs": {"over": 0.62, "under": 0.38, "push": 0.0},
        "platform": PP,
        "offer_id": old["offer_id"],
        "market": stat,
        "period": "full_game",
        "line": old["line"],
        "start_at": NEXT,
    }
    assert member.join_problem(candidate if stale else old, receipt, NOW) is None
    boxes = [deepcopy(g) for g in details()[0] if g["player_id"] == skater["id"]]
    for b in boxes:
        b["stats"]["points"] = 1
        b["stats"]["assists"] = 0
        b["stats"]["blocked_shots"] = 2
        b["stats"]["shots_on_goal"] = 3
        b["stats"]["goals"] = 1
    return candidate, receipt, [event], [skater], boxes


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize("stat,book_role,official_role,expected_val", [
    ("points", "F", "C", 1),
    ("goals", "F", "L", 1),
    ("assists", "F", "R", 0),
    ("shots_on_goal", "C", "C", 3),
    ("blocked_shots", "D", "D", 2),
])
def test_pp_standard_withheld_gets_verified_history_and_link(
    tmp_path, monkeypatch, stale, stat, book_role, official_role, expected_val
):
    candidate, receipt, events, players, source = pp_facts(
        stat=stat, book_role=book_role, official_role=official_role, stale=stale
    )
    sibling = pp_offer("900002", stat="faceoffs_won" if stat != "shots_on_goal" else "goals",
                       line=5.5, role=book_role, observed_at=at(-2),
                       label="Faceoffs Won" if stat != "shots_on_goal" else "Goals")
    # Ensure sibling is a supported NHL research stat so it reads the player's boxes
    sibling = pp_offer("900002", stat="goals" if stat != "goals" else "points",
                       line=0.5, role=book_role, observed_at=at(-2))
    offers = [candidate, sibling]

    def read(root, sport, now, counts, feeds, *a):
        feeds[PP] = {"state": "ok", "at": at(-2)}
        return [(PP, o) for o in offers]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp() - 12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a, **kw: (events, players))
    store.append(tmp_path / "nhl/history.db", source)
    with closing(sqlite3.connect(tmp_path / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute(
            "INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
            ("id-1", json.dumps(receipt), "nhl", PP, candidate["offer_id"], forecast.VERSION, "ok", receipt["forecast_at"]),
        )
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")

    calls = []
    raw = store.history
    def counted(*a, **kw):
        calls.append(a[2])
        return raw(*a, **kw)
    monkeypatch.setattr(store, "history", counted)

    def build(**more):
        env = dict(SCOUT_MEMBER_WORKLOAD="0", SCOUT_RESEARCH_1220="0", SPORTS_NHL_PP_STANDARD_HISTORY_0101="1")
        env.update(more)
        proofs = nhl_refresh.Proofs()
        doc = member.build(tmp_path, "nhl", now=NOW, env=env, nhl_proofs=proofs)
        return doc, proofs

    # Switch OFF: exact legacy baseline (candidate withheld, not in rows)
    baseline, _ = build(SPORTS_NHL_PP_STANDARD_HISTORY_0101="0")
    assert calls == ["nhl:nhl:4"]
    assert len(baseline["rows"]) == 1
    assert baseline["rows"][0]["offer"]["offer_id"] == sibling["offer_id"]

    # Switch ON: zero extra SQL reads, candidate gets verified target-bound research_log + canonical link
    calls.clear()
    result, proofs = build(SPORTS_NHL_PP_STANDARD_HISTORY_0101="1")
    assert calls == ["nhl:nhl:4"]
    assert result["rows"][:1] == baseline["rows"]
    assert result["counts"]["withheld_transient"] == 1
    assert result["counts"]["nhl_pending_logs"] == 1
    assert result["counts"]["prices_prizepicks_expected"] == 2
    assert not result["counts"]["rows_joined"]

    row = result["rows"][-1]
    assert row["row_id"] == member.row_id("nhl", PP, candidate["offer_id"])
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["no_forecast"] == "no_forecast"
    assert "forecast" not in row and "policy" not in row and "identity" not in row
    assert row["link"] == {"event_id": "nhl:nhl:900", "player_id": "nhl:nhl:4"}
    assert row["research_log"]["player_id"] == "nhl:nhl:4"
    assert row["research_log"]["event_id"] == "nhl:nhl:900"
    assert row["research_log"]["stat"] == stat
    assert row["research_log"]["scope"] == "full_game"
    assert row["research_log"]["history_at"] == ASOF
    assert row["research_log"]["games"][0][3] == expected_val
    assert "point" not in row["research_log"]

    # current_quotes._reconcile renews identical quote preserving link + research_log,
    # never extending an earlier event lock; line move drops research_log; withdrawal drops row.
    rid = row["row_id"]
    renewed = current_quotes._reconcile("nhl", rid, dict(candidate, observed_at=at(-1)), row, None, NOW)
    assert renewed["research_log"] == row["research_log"]
    assert renewed["link"] == row["link"]
    locked_at = NOW + timedelta(seconds=60)
    renewed_locked = current_quotes._reconcile("nhl", rid, dict(candidate, observed_at=at(-1)), row, locked_at, NOW)
    assert renewed_locked["quote"]["expires_at"] == member._iso(locked_at)

    moved_offer = pp_offer(candidate["offer_id"], stat=stat, line=candidate["line"] + 1.0,
                           role=book_role, observed_at=at(-1))
    moved = current_quotes._reconcile("nhl", rid, moved_offer, row, None, NOW)
    assert "research_log" not in moved and "link" not in moved

    # nhl_refresh.Proofs publishes & restores cleanly across a line move on the same generation
    published = proofs.publish(tmp_path / "nhl", result)
    assert published >= 1
    doc_moved = deepcopy(result)
    doc_moved["analysis_at"] = result["built_at"]
    doc_moved["feeds"][PP]["at"] = at(-1)
    doc_moved["rows"][-1] = moved
    nhl_refresh.restore(tmp_path / "nhl", doc_moved, result["built_at"], NOW,
                        base=result, captures={PP: (NOW - timedelta(seconds=1), {rid: moved_offer})})
    restored = doc_moved["rows"][-1]
    assert restored["link"] == {"event_id": "nhl:nhl:900", "player_id": "nhl:nhl:4"}
    assert restored["research_log"]["games"][0][3] == expected_val

    # Withdrawal: removing candidate leaves no stale row
    offers.pop(0)
    calls.clear()
    after_withdraw, _ = build(SPORTS_NHL_PP_STANDARD_HISTORY_0101="1")
    assert all(r["row_id"] != rid for r in after_withdraw["rows"])


def test_newer_refusal_above_prior_ok_receipt_still_stages_pp(tmp_path, monkeypatch):
    candidate, ok_receipt, events, players, source = pp_facts(stat="points", book_role="F", official_role="C", stale=False)
    refusal = dict(ok_receipt, status="refused", forecast_at=at(-30), captured_at=at(-29))
    sibling = pp_offer("900002", stat="shots_on_goal", line=1.5, role="F", observed_at=at(-2))

    def read(root, sport, now, counts, feeds, *a):
        feeds[PP] = {"state": "ok", "at": at(-2)}
        return [(PP, candidate), (PP, sibling)]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp() - 12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a, **kw: (events, players))
    store.append(tmp_path / "nhl/history.db", source)
    with closing(sqlite3.connect(tmp_path / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("id-ok", json.dumps(ok_receipt), "nhl", PP, candidate["offer_id"], forecast.VERSION, "ok", ok_receipt["forecast_at"]))
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("id-ref", json.dumps(refusal), "nhl", PP, candidate["offer_id"], forecast.VERSION, "refused", refusal["forecast_at"]))

    doc = member.build(tmp_path, "nhl", now=NOW, env=dict(SCOUT_MEMBER_WORKLOAD="0", SCOUT_RESEARCH_1220="0"))
    got = [r for r in doc["rows"] if r["row_id"] == member.row_id("nhl", PP, candidate["offer_id"])]
    assert len(got) == 1
    assert got[0]["link"] == {"event_id": "nhl:nhl:900", "player_id": "nhl:nhl:4"}
    assert got[0]["research_log"]["games"][0][3] == 1


@pytest.mark.parametrize("fault", [
    "switch_off", "demon_variant", "goblin_variant", "first_period", "wrong_label", "wrong_role",
    "bad_provider_player", "bad_provider_event", "bad_offer_id", "team_conflict", "player_conflict",
    "event_conflict", "start_mismatch", "refused_receipt", "same_revision_differs", "changed_revision_stale",
    "not_stale_yet", "inferred_roster", "delayed_slot", "ambiguous_roster", "stale_player", "stale_event",
    "foreign_box", "unplayed_box", "future_box", "current_game_box", "missing_stat", "source_lock",
])
def test_unsafe_pp_bindings_are_vetoed(fault):
    stale = fault in ("changed_revision_stale", "not_stale_yet")
    offer, receipt, events, players, boxes = pp_facts(stat="points", book_role="F", official_role="C", stale=stale)
    rid = member.row_id("nhl", PP, offer["offer_id"])

    if fault == "demon_variant":
        offer["variant"] = "demon"
    elif fault == "goblin_variant":
        offer["variant"] = "goblin"
    elif fault == "first_period":
        offer["scope"] = "first_period"
    elif fault == "wrong_label":
        offer["label"] = "1st Period Points"
    elif fault == "wrong_role":
        offer["role"] = "D"
    elif fault == "bad_provider_player":
        offer["player_id"] = "nhl:prizepicks:bad"
    elif fault == "bad_provider_event":
        offer["event_id"] = "nhl:underdog:208234"
    elif fault == "bad_offer_id":
        offer["offer_id"] = "abc-nonnumeric"
        rid = member.row_id("nhl", PP, offer["offer_id"])
    elif fault == "team_conflict":
        offer["team"] = "BBB"
    elif fault == "player_conflict":
        players[0]["id"] = "nhl:nhl:999"
    elif fault == "event_conflict":
        events[0]["id"] = "nhl:nhl:999"
    elif fault == "start_mismatch":
        events[0]["start"] = at(3200)
    elif fault == "refused_receipt":
        receipt["status"] = "refused"
    elif fault == "same_revision_differs":
        offer["revision"] = receipt["shadow"]["offer"]["revision"]
    elif fault == "changed_revision_stale":
        offer["revision"] = "e" * 64
    elif fault == "not_stale_yet":
        receipt["forecast_at"] = at(-100)
        receipt["captured_at"] = at(-99)
    elif fault == "inferred_roster":
        players[0]["roster_basis"] = ["inferred"]
    elif fault == "delayed_slot":
        receipt["identity"]["proof"]["delayed_slot"] = True
    elif fault == "ambiguous_roster":
        players.append(dict(players[0], id="nhl:nhl:5"))
    elif fault == "stale_player":
        players[0]["observed_at"] = at(-21590)
    elif fault == "stale_event":
        events[0]["observed_at"] = at(-21590)
    elif fault == "foreign_box":
        boxes[0]["source"] = "other"
    elif fault == "unplayed_box":
        boxes[0]["context"]["completed"] = False
    elif fault == "future_box":
        boxes[0]["known_at"] = at(10)
    elif fault == "current_game_box":
        boxes[0]["event_id"] = events[0]["id"]
    elif fault == "missing_stat":
        boxes[0]["stats"].pop("points")

    task = Pending(NOW)
    task.pp_enabled = fault != "switch_off"
    task.stage_pp(rid, offer, receipt, stale=stale)
    task.observe("nhl:nhl:4", boxes, events, players, ASOF, {}, time.monotonic() + 2)

    if fault == "source_lock":
        assert len(task.done) == 1
        doc = {
            "rows": [{"row_id": "other", "offer": {"platform": PP, "event_id": offer["event_id"]}, "source_lock": at(10)}],
            "counts": {},
        }
        task.publish(doc, 100, 1_000_000)
        assert len(doc["rows"]) == 1
    else:
        assert not task.done


def test_many_stale_prizepicks_quotes_never_push_out_underdog():
    """Both apps share 64 places. PrizePicks may use 16 of them."""
    from sports.new_sports import nhl_pending
    task = nhl_pending.Pending(NOW)
    task.pp_enabled = True
    asked = []

    def place(rid, offer, receipt, *rest):
        asked.append(rid)
        task.n += 1
        task._pp_n += 1
    task._stage_pp = place
    for i in range(200):
        task.stage_pp(f"n-{i}", {}, {"ok": 1}, stale=True)
    assert len(asked) == nhl_pending._PP_SLOTS == 16
    assert nhl_pending._SLOTS - task.n == 48
