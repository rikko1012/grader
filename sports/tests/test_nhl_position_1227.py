"""A different forward position can explain form but cannot price or authorize a pick."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import sqlite3
import time

import pytest

from offer_contracts import nhl_position as wire
from sports.new_sports import forecast, identity, member, member_research, nhl_position, nhl_sources, splits, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, UD, at, details, facts


def seal(offer):
    clean = {k: v for k, v in offer.items() if k not in ("observed_at", "revision", "source_updated_at", "opponent_name")}
    offer["revision"] = hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()
    return offer


def fixture(tmp_path, monkeypatch, book="LW", official="C"):
    o, receipt, events, players, boxes = facts()
    player = players[0]
    player["role"] = official
    full = seal(dict(o, role=book, line=1.5, stat="shots_on_goal", label="Shots on Goal", identity_status="provider_only"))
    period = seal(dict(full, offer_id="b", scope="first_period", label="1st Period Shots on Goal", line=.5,
                       sides={"over": dict(full["sides"]["over"])}))
    proof = identity.resolve(full, events, players, now=at(-115))
    quoted = {k: full[k] for k in receipt["quote"] if k != "fresh"}
    receipt.update(shadow={"offer": full, "clock": "wall"}, identity=proof, quote=dict(quoted, fresh=True),
                   market=full["stat"])
    assert member.join_problem(full, receipt, NOW) is None
    split = [g for g in details()[1] if g["player_id"] == player["id"]]
    boxes[0]["context"]["position"] = official
    split[0]["context"]["base"] = splits.binding(boxes[0])
    split[0]["context"]["first_period"][3] = official
    base = tmp_path/"nhl/history.db"
    detail = tmp_path/"nhl/splits/history.db"
    # A normal skater's exact period opens the two pinned stores.
    second = seal(dict(period, offer_id="c", role="D", player="Skater 3",
                       player_id=period["player_id"].replace("aa000011", "bb000022")))
    players.append(dict(player, id="nhl:nhl:3", role="D", name="Skater 3"))
    store.append(base, boxes + [r for r in details()[0] if r["player_id"] == "nhl:nhl:3"])
    store.append(detail, split + [r for r in details()[1] if r["player_id"] == "nhl:nhl:3"])

    def read(root, sport, now, counts, feeds, *args):
        feeds[UD] = {"state": "ok", "at": at(-2)}
        return [(UD, item) for item in [full, period, second]]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *args: NOW.timestamp() - 12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    with closing(sqlite3.connect(tmp_path/forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("nsf-" + "f"*32, json.dumps(receipt), "nhl", UD, "a", forecast.VERSION, "ok", at(-115)))
    return events, players, proof, base, detail


def build(tmp_path, *, on="1"):
    return member.build(tmp_path, "nhl", now=NOW,
                        env=dict(SCOUT_RESEARCH_1220="0", SCOUT_MEMBER_WORKLOAD="0", SPORTS_NHL_POSITION_FORM_1227=on))


def _denied(*args, **kw):
    pytest.fail("position history must never issue a new read")


def warm(tmp_path, monkeypatch, *, book="LW", official="C"):
    events, players, proof, base, detail = fixture(tmp_path, monkeypatch, book=book, official=official)
    pid = players[0]["id"]
    with store.history_batch(reuse_nhl=True) as read:
        assert read(base, "nhl", pid, 40, as_of=ASOF)
        assert read(detail, "nhl", pid, 40, as_of=ASOF)
    raw = nhl_position.stage

    def guard(*args, **kwargs):
        with monkeypatch.context() as m:
            m.setattr(nhl_sources.Window, "single", _denied)
            m.setattr(store, "history", _denied)
            m.setattr(store.source_archive, "history_snapshot", _denied)
            return raw(*args, **kwargs)

    monkeypatch.setattr(nhl_position, "stage", guard)
    return events, players, proof, base, detail


@pytest.mark.parametrize("book,official", [("LW", "C"), ("RW", "C"), ("C", "R"), ("C", "L")])
def test_matching_forward_period_keeps_box_separate_and_preserves_terms(tmp_path, monkeypatch, book, official):
    warm(tmp_path, monkeypatch, book=book, official=official)
    off = build(tmp_path, on="0")
    doc = build(tmp_path)
    main, row, _ = doc["rows"]
    assert "nhl_position_form" in row, (doc["counts"], row.keys())
    games, end = wire.checked(row, main, NOW.timestamp())
    assert games["games"] == [["nhl:nhl:2025020412", "2025-12-10T21:00:00+00:00", 2, 1]]
    assert end == NOW.timestamp()+180
    assert not wire.checked(row, main, end)
    assert not ({"forecast", "research_log", "policy", "history", "join"} & row.keys())
    assert doc["counts"]["nhl_position_forms"] == 1
    row.pop("nhl_position_form")
    assert doc["rows"] == off["rows"]


@pytest.mark.parametrize("case", ["changed_club", "ambiguous", "duplicate", "wrong_start", "started", "price",
                                  "provider", "lock", "future", "clock", "proof", "defender", "goalie",
                                  "opposite", "missing", "wrong_link", "wrong_stat", "two_sides", "no_role"])
def test_either_proof_must_identify_the_same_forward(tmp_path, monkeypatch, case):
    events, players, prior, _, _ = warm(tmp_path, monkeypatch)
    main, row, _ = build(tmp_path, on="0")["rows"]
    proof = identity.resolve(row["offer"], events, players, now=ASOF)
    assert nhl_position._target(row, proof, (main, prior), players, events, ASOF)
    if case == "changed_club": players[0]["team_id"] = 3
    if case == "ambiguous": players.append(deepcopy(players[0]))
    if case == "duplicate": events.append(deepcopy(events[0]))
    if case == "wrong_start": proof["source_start"] = at(10)
    if case == "started": events[0]["status"] = "live"
    if case == "price": row["offer"]["sides"]["over"]["multiplier"] = .86
    if case == "provider": proof["proof"]["provider_player_id"] = "nhl:underdog:bad"
    if case == "lock": main["source_lock"] = at(5)
    if case == "future": proof["proof"]["event_observed_at"] = at(1)
    if case == "clock": proof["proof"]["player_observed_at"] = at(-21420)
    if case == "proof": prior["proof"]["event_observed_at"] = at(-1)
    if case == "defender": prior["role"] = proof["role"] = players[0]["role"] = "D"
    if case == "goalie": prior["role"] = proof["role"] = players[0]["role"] = "G"
    if case == "opposite": proof["opponent_id"] = proof["team_id"]
    if case == "missing": row["quote"]["missing_reason"] = "refresh_pending"
    if case == "wrong_link": row["link"]["event_id"] = "nhl:nhl:10"
    if case == "wrong_stat": row["offer"]["stat"] = "goals"
    if case == "two_sides": row["offer"]["sides"]["under"] = {"multiplier": .98}
    if case == "no_role": row["offer"]["role"] = ""
    assert not nhl_position._target(row, proof, (main, prior), players, events, ASOF)


@pytest.mark.parametrize("case", ["unknown", "cold", "duplicate", "clock", "small", "expired", "revision", "misbound",
                                  "later", "void", "cutoff", "empty", "repeated", "conflict", "busy"])
def test_never_open_a_new_window_make_up_zero_or_replace_better_data(tmp_path, monkeypatch, case):
    events, players, prior, base, detail = warm(tmp_path, monkeypatch)
    doc = build(tmp_path, on="0")
    main, row, _ = doc["rows"]
    pid = prior["player_id"]
    proof = identity.resolve(row["offer"], events, players, now=ASOF)
    queue = Pending(NOW)
    queue.position_links = {main["row_id"]: prior}
    before = deepcopy(doc["rows"])
    end = time.monotonic() + (-1 if case == "expired" else 1)
    if case == "busy":
        queue.remaining = 0
    if case == "clock":
        proof["checked_at"] = at(1)
    with store.history_batch(reuse_nhl=True) as read:
        if case != "unknown":
            read(base, "nhl", pid, 40, as_of=ASOF)
        if case != "cold":
            read(detail, "nhl", pid, 40, as_of=ASOF)
        peek = read.warm_nhl

        def change(path, player, **kw):
            result = peek(path, player, **kw)
            if path == detail and result:
                if case == "misbound": result[0]["context"]["base"] = "0"*64
                if case == "later": result[0]["known_at"] = at(1)
                if case == "void": result[0]["context"]["first_period"][0] = 0
                if case == "cutoff": result[0]["start"] = at(1)
                if case == "repeated": result += deepcopy(result)
                if case == "empty": return []
                if case == "conflict": result[0]["opponent"] = 10
                if case == "revision": result[0]["context"]["first_period"][1] += 1
            return result

        read.warm_nhl = change
        anchors = [main, main] if case == "duplicate" else [main]
        nhl_position.stage(anchors, [(row, proof)], queue, players, events, read, base, detail, ASOF, end)
    assert bool(queue.position_forms) == (case == "small")
    queue.publish(doc, 100, 100 if case == "small" else 100000)
    assert doc["rows"] == before


def test_reconcile_cannot_extend_original_cutoff_or_move_a_history(tmp_path, monkeypatch):
    from sports.new_sports import current_quotes
    warm(tmp_path, monkeypatch)
    main, row, _ = build(tmp_path)["rows"]
    later = NOW.timestamp()+95
    from datetime import timedelta
    def renew(r):
        return current_quotes._reconcile("nhl", r["row_id"], dict(r["offer"], observed_at=at(93)),
                                         r, None, NOW+timedelta(seconds=95))
    old = wire.checked(row, main, later)
    assert old
    assert wire.checked(renew(row), renew(main), later) == old
    assert not wire.checked(renew(row), renew(main), NOW.timestamp()+180)
    for key in ("role", "stat", "revision", "player_id", "event_id", "offer_id", "team", "player", "start"):
        for which in (0, 1):
            pair = deepcopy([row, main])
            pair[which]["offer"][key] = "different"
            assert not wire.checked(*pair, later)
    for bad in (None, 1, [], {}, "bad", [1, [[]]], [1, []], [1, None]):
        assert not wire.checked(dict(row, nhl_position_form=bad), main, later)
    altered = deepcopy(row)
    altered["nhl_position_form"][1][-1][0][-1] += 1
    assert not wire.checked(altered, main, later)
