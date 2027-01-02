"""Independent NHL period totals on a live Underdog skater, with and without a forecast sibling."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

import every_track
import grade_every
import slip_quality
import workspace_newsports as ws
from offer_contracts import nhl_position
from sports.new_sports import current_quotes, forecast, member, member_research, nhl_sources, splits, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_position_1227 import NOW, UD, at, build, fixture, seal


def slate(tmp_path, monkeypatch, linked=False, fault=None, *, shot_forecast=False):
    # The first-goalscorer count is one, whereas this player's official first-period shots are two.
    append = store.append

    def install(path, rows):
        game = rows[0]
        if game["scope"] != "full_game":
            game["stats"]["first_period:shots_on_goal"] = 2
            if fault == "void":
                game["context"]["first_period"][0] = 0
            if fault == "wrong_position":
                game["context"]["first_period"][3] = "D"
            if fault == "split_missing":
                game["stats"].pop("first_period:shots_on_goal")
        return append(path, rows)

    monkeypatch.setattr(store, "append", install)
    events, players, _, _, _ = fixture(tmp_path, monkeypatch, book="LW" if linked else "RW")
    prior = member.read_offers
    (_, full), (_, period), (_, other) = prior(None, None, None, None, {})
    first = seal(dict(period, scope="full_game", label="First Goalscorer", stat="first_goal_scorer", offer_id="f"))
    goals = seal(dict(period, scope="full_game", label="Anytime Goalscorer", stat="goals", offer_id="g"))
    assists = seal(dict(full, label="Assists", stat="assists", line=.5, offer_id="v"))
    offers = [first, goals, period, assists]
    with closing(sqlite3.connect(tmp_path / forecast.DB_NAME)) as con, con:
        if shot_forecast:
            offers.append(full)
        elif linked:
            receipt = json.loads(con.execute("SELECT payload FROM forecasts").fetchone()[0])
            receipt["shadow"]["offer"] = goals
            receipt["quote"].update({k: goals[k] for k in receipt["quote"] if k != "fresh"})
            receipt.update(offer_id="g", market="goals", line=.5)
            assert not member.join_problem(goals, receipt, NOW)
            con.execute("UPDATE forecasts SET payload=?, offer_id='g'", (json.dumps(receipt),))
        else:
            con.execute("DELETE FROM forecasts")
            offers.append(full)
    if fault == "same_id":
        players.append(dict(players[0]))
    if fault == "namesake":
        players.append(dict(players[0], id="nhl:nhl:1111"))
    if fault == "inferred":
        players[0]["roster_basis"] = "prior"
    if fault == "stale":
        players[0]["observed_at"] = at(-21601)
    if fault == "earlier":
        events[0]["start"] = at(200)
    if fault == "live":
        events[0]["status"] = "live"
    if fault == "duplicate":
        offers.append(seal(dict(period, offer_id="z")))
    if fault == "other_role":
        offers[0] = seal(dict(first, role="C"))
    if fault == "other_name":
        offers[3] = seal(dict(assists, player="Different"))
    if fault == "other_terms":
        assists["line"] += 1
    if fault == "other_sides":
        offers[2] = seal(dict(period, sides=full["sides"]))
    if fault == "no_scorer":
        offers.remove(first)
    if fault == "no_goals":
        offers.remove(goals)
    if fault == "deadline":
        offers.extend([other, seal(dict(other, offer_id="t", player_id=other["player_id"].replace("bb000022", "cc000033")))])

    def read(root, sport, now, counts, feeds, *args):
        feeds[UD] = {"state": "ok", "at": at(-2)}
        return [(UD, o) for o in offers]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(nhl_sources.Window, "cache", lambda *a, **kw: None)
    reads = []
    single = nhl_sources.Window.single

    def count(view, pid, cutoff):
        reads.append((view.source.parent.name, pid))
        return single(view, pid, cutoff)

    monkeypatch.setattr(nhl_sources.Window, "single", count)
    return reads


def target(doc):
    return next(r for r in doc["rows"] if r["offer"]["scope"] == "first_period")


@pytest.mark.parametrize("linked", [False, True])
def test_worker_reuses_only_current_source_pairs(tmp_path, monkeypatch, linked):
    monkeypatch.setenv("SCOUT_NHL_PEER_LIFE_0102", "0")
    reads = slate(tmp_path, monkeypatch, linked)
    off = build(tmp_path, on="0")
    original = list(reads)
    reads.clear()
    on = build(tmp_path)
    assert original == reads == [("nhl", "nhl:nhl:4"), ("splits", "nhl:nhl:4")]
    row = target(on)
    assert ("link" in row) == linked
    assert "nhl_position_form" in row, (on["counts"], [(q["offer"]["stat"], list(q)) for q in on["rows"]])
    log, stop = nhl_position.checked_split(row, on["rows"], on["feeds"][UD], NOW.timestamp())
    assert log["games"][0][-1] == 2
    assert stop == NOW.timestamp() + 180
    assert "nhl_peer" not in row and "forecast" not in row and "research_log" not in row
    row.pop("nhl_position_form")
    assert on["rows"] == off["rows"]


@pytest.mark.parametrize("linked, shot_forecast", [(False, False), (True, False), (True, True)])
def test_completed_group_survives_an_unrelated_later_timeout(tmp_path, monkeypatch, linked, shot_forecast):
    slate(tmp_path, monkeypatch, linked, "deadline", shot_forecast=shot_forecast)
    tick = [time.monotonic()]
    monkeypatch.setattr(member_research, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    games = splits.games

    def delay(sport, offer, proof, *args, **kwargs):
        if offer["player"] == "Skater 3":
            tick[0] += 500
        return games(sport, offer, proof, *args, **kwargs)

    monkeypatch.setattr(splits, "games", delay)
    doc = build(tmp_path)
    assert tick[0] > time.monotonic() + 400
    assert "nhl_position_form" in target(doc)
    assert doc["counts"]["nhl_position_forms"] == 1
    if shot_forecast:
        main = next(r for r in doc["rows"] if "forecast" in r)
        assert main["offer"]["stat"] == "shots_on_goal"
        log, stop = nhl_position.checked(target(doc), main, NOW.timestamp())
        assert log["games"][0][-1] == 2 and stop == NOW.timestamp() + 180


@pytest.mark.parametrize("fault", [None, "inferred", "wrong_proof", "closed", "empty_budget"])
def test_early_forecast_receipt_keeps_its_proof_and_cannot_publish_twice(tmp_path, monkeypatch, fault):
    from sports.new_sports import nhl_position as position

    reads = slate(tmp_path, monkeypatch, True, "deadline", shot_forecast=True)
    build(tmp_path, on="0")
    before = list(reads)
    reads.clear()
    early = position.Siblings.finish_anchors
    calls = []

    def check(self, rows, candidates, players, events, history, end):
        calls.append(1)
        main = next(r for r in rows if "forecast" in r)
        if fault == "inferred":
            main["inferred_roster"] = True
        if fault == "wrong_proof":
            main["identity"]["proof_sha256"] = "b"*64
        if fault == "closed":
            self.views(self.paths[1], self.at)[3].rollback()
        if fault == "empty_budget":
            self.pending.remaining = 0
        early(self, rows, candidates, players, events, history, end)

    monkeypatch.setattr(position.Siblings, "finish_anchors", check)
    doc = build(tmp_path)
    assert calls == [1] and not doc["counts"].get("research_unavailable")
    assert doc["counts"].get("nhl_position_forms", 0) == int(fault is None)
    assert ("nhl_position_form" in target(doc)) is (fault is None)
    if not fault:
        assert reads == before


@pytest.mark.parametrize("fault", ["same_id", "namesake", "inferred", "stale", "earlier", "live", "duplicate",
                                   "other_role", "other_name", "other_terms", "other_sides", "no_scorer", "no_goals",
                                   "wrong_position", "void", "split_missing", "closed", "busy", "full", "prior_only"])
def test_worker_never_accepts_ambiguous_or_expired_evidence(tmp_path, monkeypatch, fault):
    slate(tmp_path, monkeypatch, fault=fault)
    from sports.new_sports import nhl_position as position
    finish = position.Siblings.finish

    def altered(self, rows, candidates, players, events, end):
        if fault == "closed":
            for path in self.paths:
                self.views(path, self.at)[3].rollback()
        if fault == "busy":
            self.pending.remaining = 0
        if fault == "prior_only":
            next(r for r in rows if r["offer"]["stat"] == "assists")["research_log"]["prior_only"] = True
        return finish(self, rows, candidates, players, events, end)

    monkeypatch.setattr(position.Siblings, "finish", altered)
    if fault == "full":
        publish = Pending.publish

        def tiny(queue, doc, limit, size):
            assert queue.position_forms
            publish(queue, doc, limit, member._size(doc) + 512)

        monkeypatch.setattr(Pending, "publish", tiny)
    doc = build(tmp_path)
    assert "research_unavailable" not in doc["counts"]
    assert not any("nhl_position_form" in r or "nhl_peer" in r for r in doc["rows"])


@pytest.fixture
def board(tmp_path, monkeypatch):
    for name in ("SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_GEN_BOARD_LETTERS",
                 "SCOUT_ZERO_UNSUPPORTED", "SCOUT_NHL_POSITION_FORM_1227", "SLIP_QUALITY_V2"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(ws, "_SNAP", {})
    clock = [NOW.timestamp() + 1]
    monkeypatch.setattr(ws.time, "time", lambda: clock[0])

    def snapshot(doc):
        monkeypatch.setattr(ws.remote, "call", lambda *a, **kw: (doc, None))
        status, _ = ws._build(None, "nhl")
        assert status == 200
        return ws._SNAP["nhl"]

    return clock, snapshot


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("units", ["0", "1"])
def test_real_board_and_open_card_show_only_fresh_period_facts(board, tmp_path, monkeypatch, linked, units):
    monkeypatch.setenv("SCOUT_NHL_PEER_LIFE_0102", "0")
    clock, snap = board
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    slate(tmp_path, monkeypatch, linked)
    doc = build(tmp_path)
    key = UD, target(doc)["row_id"]
    with monkeypatch.context() as m:
        m.setenv("SCOUT_NHL_POSITION_FORM_1227", "0")
        off = snap(doc)
    doc["rows"].reverse()
    active = snap(doc)
    assert active["coverage"]["with_history"] == off["coverage"]["with_history"] + 1
    assert active["coverage"]["current_offers"] == off["coverage"]["current_offers"]
    assert {k for k, item in off["index"].items() if active["index"][k] != item} == {key}
    before = grade_every.view(off["index"][key]["rec"], now=clock[0])
    item = active["index"][key]
    stop = active["history_until"]
    assert stop == NOW.timestamp() + 180
    clock[0] = stop - .001
    status, card = ws.line_doc(None, "nhl", *key, active)
    assert status == 200 and card["forecast"] is None
    assert card["history"]["series"][0]["value"] == 2
    assert card["record"] == item["rec"]
    rec = grade_every.view(card["record"], now=clock[0])
    assert rec["history"]["nhl_position_reference"] and rec["history"]["l10"]["n"] == 1
    assert rec["scout"]["units"] == 0 and rec["research_only"] and rec["slip_ok"] is False
    for field in ("side", "grade", "ap", "p_side", "p_over", "p_under", "units", "no_stake", "projection"):
        assert rec["scout"].get(field) == before["scout"].get(field)
    assert not every_track.settle_of(rec, {"x": item}, "over")["kind"]
    reserve = []
    assert not slip_quality.pool([rec], now=clock[0], research_ok=True, reserve=reserve)[0]
    assert not reserve
    assert ws.price_state(active, *key)
    for clock[0] in (stop, stop + .001):
        assert not ws.price_state(active, *key)
        status, card = ws.line_doc(None, "nhl", *key, active)
        assert status == 200 and not card["history"]["series"] and not card["record"]["history"]["l10"]
        assert card["record"]["offer"] == rec["offer"]
    assert ws._retire_periods(None)["coverage"]["with_history"] == off["coverage"]["with_history"]


@pytest.mark.parametrize("fault", ["prior_only", "inferred", "lock", "other_event", "other_id", "other_start",
                                   "other_role", "other_sides", "old_quote", "future", "changed_proof", "duplicate",
                                   "withdrawn", "stale_feed", "missing_feed", "wrong_feed", "removed_link",
                                   "unsealed", "wrong_value", "wrong_game", "empty", "siblings_expired", "reused_id"])
def test_reader_rechecks_the_entire_native_group_before_deduplication(board, tmp_path, monkeypatch, fault):
    _, snap = board
    slate(tmp_path, monkeypatch, linked=True)
    doc = build(tmp_path)
    row = target(doc)
    first = next(r for r in doc["rows"] if r["offer"]["stat"] == "first_goal_scorer")
    side = next(r for r in doc["rows"] if r["offer"]["stat"] == "assists")
    main = next(r for r in doc["rows"] if "forecast" in r)
    form = row["nhl_position_form"]
    if fault == "prior_only": side["research_log"]["prior_only"] = True
    if fault == "inferred": main["inferred_roster"] = True
    if fault == "lock": side["source_lock"] = at(150)
    if fault == "other_event": first["research_log"]["event_id"] = "nhl:nhl:9999"
    if fault == "other_id": side["research_log"]["player_id"] = "nhl:nhl:44"
    if fault == "other_start": side["offer"]["start"] = at(300)
    if fault == "other_role": main["offer"]["role"] = "RW"
    if fault == "other_sides": first["offer"]["sides"]["over"]["multiplier"] = .67
    if fault == "old_quote": main["join"]["quote_observed_at"] = at(-45)
    if fault == "future": side["quote"]["evaluated_at"] = at(60)
    if fault == "changed_proof": main["identity"]["proof_sha256"] = "a"*64
    if fault == "duplicate": doc["rows"].append(deepcopy(first))
    if fault == "withdrawn": doc["rows"].remove(side)
    if fault == "stale_feed": doc["feeds"][UD]["state"] = "stale"
    if fault == "missing_feed": doc["feeds"].pop(UD)
    if fault == "wrong_feed": doc["feeds"][UD]["at"] = at(-1)
    if fault == "removed_link": row.pop("link")
    if fault == "unsealed": form[0] = "a"*32
    if fault == "wrong_value": form[1][-1][0][-1] = 1
    if fault == "wrong_game": form[1][-1][0][0] = row["link"]["event_id"]
    if fault == "empty": form[1][-1].clear()
    if fault == "siblings_expired": first["quote"]["expires_at"] = at(1)
    if fault == "reused_id":
        duplicate = deepcopy(main)
        duplicate["offer"]["player_id"] += "1"
        doc["rows"].append(duplicate)
    active = snap(doc)
    assert not active["index"][UD, row["row_id"]]["rec"]["history"]["l10"]


@pytest.mark.parametrize("on, end", [("0", 180), ("1", 298)])
@pytest.mark.parametrize("linked", [False, True])
def test_exact_quote_renewal_cannot_extend_original_evidence(tmp_path, monkeypatch, linked, on, end):
    monkeypatch.setenv("SCOUT_NHL_PEER_LIFE_0102", on)
    slate(tmp_path, monkeypatch, linked)
    doc = build(tmp_path)
    tick = NOW.timestamp() + 80
    renewed = [current_quotes._reconcile("nhl", r["row_id"], dict(r["offer"], observed_at=at(76)),
                                         r, None, NOW.fromtimestamp(tick, NOW.tzinfo)) for r in doc["rows"]]
    changed = dict(doc, rows=renewed)
    feed = dict(doc["feeds"][UD], at=at(76))
    get = lambda when: nhl_position.checked_split(target(changed), renewed, feed, when)
    assert get(tick)[1] == NOW.timestamp() + end
    assert not get(NOW.timestamp() + end)
    side = next(r for r in renewed if r["offer"]["stat"] == "assists")
    side["quote"]["expires_at"] = at(90)
    assert get(tick)[1] == NOW.timestamp() + 90
    assert not get(NOW.timestamp() + 90)
