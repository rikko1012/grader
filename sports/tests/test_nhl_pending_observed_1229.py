"""A late repricing may use a box the current NHL pass has already read."""
import json
import time
from copy import deepcopy
from uuid import UUID

import pytest

from sports.new_sports import identity, member, research, shadow, store, underdog
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_exact_1226 import SOURCE
from sports.tests.test_nhl_pending_form_1226 import ASOF, NEXT, NOW, UD, at, facts


def _reprice(i):
    """Distinct skaters, official proofs and UD parser revisions. Only the payout moves."""
    _, receipt, events, players, boxes = facts()
    src = json.loads((SOURCE / "ud_nhl.json").read_bytes())
    game = 201600 + i // 8
    player = str(UUID(int=5000 + i))
    src["games"][0].update(id=game, scheduled_at=NEXT)
    src["players"][0].update(id=player, first_name="Skater", last_name=str(i), position_name="C")
    src["appearances"][0].update(player_id=player, match_id=game)
    line = src["over_under_lines"][0]
    line["over_under"]["appearance_stat"]["match_id"] = game
    line.update(id=str(UUID(int=10000 + i)), stat_value=2.5, updated_at=at(-121))
    for choice, option in enumerate(line["options"]):
        option.update(id=str(UUID(int=20000 + 2*i + choice)), over_under_line_id=line["id"])
    old, = underdog.parse(src, "nhl", at(-120))["offers"]
    line["options"][0]["payout_multiplier"] = 1.26
    line["updated_at"] = at(-3)
    current, = underdog.parse(src, "nhl", at(-2))["offers"]
    assert current["revision"] != old["revision"] and current["sides"] != old["sides"]
    assert current["line"] == old["line"] == 2.5
    events[0]["id"] = f"nhl:nhl:{game}"
    for team, key in zip(events[0]["teams"], ("team", "opponent")):
        team["aliases"] = [old[key]]
    pid = f"nhl:nhl:{100 + i}"
    players[0].update(id=pid, name=old["player"], role="C")
    boxes[0]["player_id"] = pid
    boxes[0]["context"]["position"] = "C"
    proof = identity.resolve(old, events, players, now=at(-115))
    assert proof["resolved"]
    receipt.update(offer_id=old["offer_id"], player_id=pid, event_id=events[0]["id"],
                   market=old["stat"], line=old["line"], identity=proof)
    receipt["quote"].update({k: old[k] for k in receipt["quote"] if k != "fresh"})
    receipt["shadow"]["offer"] = {k: old.get(k) for k in shadow.OFFER_KEYS}
    assert member.join_problem(receipt["shadow"]["offer"], receipt, NOW) is None
    return current, receipt, events, players, boxes


@pytest.fixture(scope="module")
def prefix():
    # Only the 65th skater has a box read in this pass.
    return [_reprice(i)[:2] for i in range(64)]


def _stage(task, offer, receipt):
    rid = member.row_id("nhl", UD, offer["offer_id"])
    task.stage(rid, offer, receipt)
    return rid


def _queue(prefix):
    task = Pending(NOW)
    for offer, receipt in prefix:
        _stage(task, offer, receipt)
    assert task.n == len(prefix) and len(task.wait) == len(prefix)
    assert not task.done
    return task


def _publish(task):
    doc = {"rows": [], "counts": {}}
    task.publish(doc, 200, 50_000)
    return doc


@pytest.mark.parametrize("busy", [False, True], ids=["ordinary", "64-unseen"])
def test_observed_late_skater_keeps_only_current_games(prefix, busy, monkeypatch):
    offer, receipt, events, players, boxes = _reprice(64)
    original = deepcopy(offer)
    pid = players[0]["id"]
    calls = []
    card = research.card

    def counted(*args, **kwargs):
        calls.append(args[2])
        return card(*args, **kwargs)

    def no_read(*args, **kwargs):
        pytest.fail("the already observed game must not trigger another history read")

    monkeypatch.setattr(research, "card", counted)
    monkeypatch.setattr(store, "history", no_read)
    monkeypatch.setattr(store, "history_batch", no_read)
    monkeypatch.setattr(store.source_archive, "history_snapshot", no_read)
    task = _queue(prefix if busy else [])
    rid = _stage(task, offer, receipt)
    end = time.monotonic() + 1
    task.observe(pid, boxes, events, players, ASOF, {}, end)
    task.observe(pid, boxes, events, players, ASOF, {}, end)
    doc = _publish(task)
    assert len(doc["rows"]) == 1, "an available skater box was lost behind unseen skaters"
    assert calls == [pid] and doc["counts"]["nhl_pending_logs"] == 1
    assert offer == original
    row, = doc["rows"]
    expected = member._bare_row("nhl", rid, original, NOW, pending=True)
    expected["research_log"] = {
        "event_id": events[0]["id"], "player_id": pid, "stat": "shots_on_goal",
        "scope": "full_game", "history_at": ASOF,
        "games": [[boxes[0]["event_id"], boxes[0]["start"], boxes[0]["opponent"], 2]],
    }
    assert row == expected  # no projection, chances, grade or stake from the old receipt
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["offer"]["sides"] == original["sides"] != receipt["quote"]["sides"]


@pytest.mark.parametrize("busy", [False, True], ids=["ordinary", "64-unseen"])
@pytest.mark.parametrize("fault", [
    "missing_proof", "role", "team", "revision", "old_revision", "expired",
    "stale_roster", "foreign_box", "missing_box", "unplayed", "future_result",
    "deadline", "spent", "no_observation",
])
def test_late_skater_must_pass_the_same_checks(prefix, busy, fault):
    offer, receipt, events, players, boxes = _reprice(64)
    if fault == "missing_proof":
        receipt.pop("identity")
    elif fault == "role":
        offer["role"] = "RW"
    elif fault == "team":
        offer["team"] = offer["opponent"]
    elif fault == "revision":
        offer["revision"] = receipt["quote"]["revision"]
    elif fault == "old_revision":
        receipt["quote"]["revision"] = "b" * 64
    elif fault == "expired":
        offer["observed_at"] = at(-member.QUOTE_MAX_AGE_S - 1)
    elif fault == "stale_roster":
        players[0]["observed_at"] = at(-member.SOURCE_MAX_AGE_S + 1)
    elif fault == "foreign_box":
        boxes[0]["player_id"] = "nhl:nhl:100"
    elif fault == "missing_box":
        boxes.clear()
    elif fault == "unplayed":
        boxes[0]["context"]["completed"] = False
    elif fault == "future_result":
        boxes[0]["known_at"] = at(1)
    task = _queue(prefix if busy else [])
    _stage(task, offer, receipt)
    if fault == "spent":
        task.remaining = 0
    end = time.monotonic() + (-1 if fault == "deadline" else 1)
    if fault != "no_observation":
        task.observe(players[0]["id"], boxes, events, players, ASOF, {}, end)
    assert not task.done
    assert _publish(task) == {"rows": [], "counts": {}}


def _observe(task, data):
    _, _, events, players, boxes = data
    task.observe(players[0]["id"], boxes, events, players, ASOF, {}, time.monotonic() + 1)


def test_later_work_never_requests_a_page_and_can_be_disabled(prefix):
    data = _reprice(64)
    for enabled in (False, True):
        task = _queue(prefix)
        task.observed_enabled = enabled
        _stage(task, *data[:2])
        assert len(task.wait) == task.n == 64 and data[3][0]["id"] not in task.wait
        _observe(task, data)
        assert bool(task.done) is enabled
        if not enabled:
            assert not task._checked and not task._later
            continue
        c = _publish(task)["counts"]
        assert c["nhl_pending_later_checked"] == c["nhl_pending_later_bound"] == 1
        assert c["nhl_pending_later_seen"] == c["nhl_pending_later_logs"] == 1


def test_primary_keeps_precedence_even_if_observed_last(prefix):
    data = _reprice(64)
    task = _queue(prefix)
    _stage(task, *data[:2])
    _observe(task, data)
    assert len(task.done) == 1
    _observe(task, _reprice(0))
    doc = {"rows": [], "counts": {}}
    task.publish(doc, 1, 10_000)
    assert [r["offer"]["offer_id"] for r in doc["rows"]] == [prefix[0][0]["offer_id"]]
    assert doc["counts"]["nhl_pending_later_logs"] == 0


def test_all_regular_slots_remain_when_all_their_pages_arrive(prefix, monkeypatch):
    from sports.new_sports import nhl_pending
    from types import SimpleNamespace
    # Hold this clock still to check the row bound independently of the time bound.
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: 0.))
    monkeypatch.setattr(nhl_pending, "perf_counter", lambda: 0.)
    task = _queue(prefix)
    for idx in range(64, 68):
        data = _reprice(idx)
        _stage(task, *data[:2])
        _observe(task, data)
    assert len(task.done) == 4
    for idx in range(64):
        _observe(task, _reprice(idx))
        assert len(task.done) <= 64
    assert [r["offer"]["offer_id"] for r in task.done] == [q[0]["offer_id"] for q in prefix]
    doc = {"rows": [], "counts": {}}
    task.publish(doc, 120, 1_000_000)
    assert len(doc["rows"]) == doc["counts"]["nhl_pending_logs"] == 64
    assert doc["counts"]["nhl_pending_later_logs"] == 0


def test_observed_candidate_uses_only_part_of_shared_budget(prefix, monkeypatch):
    from sports.new_sports import nhl_pending
    from types import SimpleNamespace
    task = _queue(prefix)
    data = _reprice(64)
    ticks = [0.]
    monkeypatch.setattr(nhl_pending, "time", SimpleNamespace(monotonic=lambda: ticks[0]))
    monkeypatch.setattr(nhl_pending, "perf_counter", lambda: ticks[0])
    original = research.card
    def slow(*a, **kw):
        ticks[0] += .019
        return original(*a, **kw)
    monkeypatch.setattr(research, "card", slow)
    _stage(task, *data[:2])
    _observe(task, data)
    assert not task.done and task._later_left <= 0
    assert task.remaining == pytest.approx(.080-.019)
    _stage(task, *data[:2])
    assert not task._later


@pytest.mark.parametrize("block", ["locked", "duplicate", "wire_limit"])
def test_protected_publication(prefix, block):
    task = _queue(prefix)
    data = _reprice(64)
    rid = _stage(task, *data[:2])
    _observe(task, data)
    assert len(task.done) == 1
    doc = {"rows": [], "counts": {}}
    if block == "locked":
        doc["rows"].append({"offer": data[0], "source_lock": at(5), "row_id": "other"})
    if block == "duplicate":
        doc["rows"].append({"offer": data[0], "row_id": rid})
    copy = deepcopy(doc)
    task.publish(doc, 100, 530 if block == "wire_limit" else 100_000)
    assert doc == copy


def test_member_build_reads_one_page_with_or_without_later_repricing(prefix, tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3
    from sports.new_sports import current_quotes, forecast, member_research
    import workspace_newsports as web

    current, prior, events, players, boxes = _reprice(64)
    all_quotes = [*prefix, (current, prior)]
    sibling = dict(current, offer_id=str(UUID(int=90000)), revision="b"*64,
                   stat="assists", label="Assists", line=.5)
    def read(*args):
        args[4][UD] = {"state": "ok", "at": at(-2)}
        return [(UD, q) for q, _ in all_quotes] + [(UD, sibling)]

    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    store.append(tmp_path/"nhl/history.db", boxes)
    with closing(sqlite3.connect(tmp_path/forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.executemany("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)", [
            (str(i),json.dumps(r),"nhl",UD,q["offer_id"],forecast.VERSION,"ok",at(-115))
            for i,(q,r) in enumerate(all_quotes)])
    original = store.history
    calls = []
    def counted(*args, **kw):
        calls.append(args[2])
        return original(*args, **kw)
    monkeypatch.setattr(store, "history", counted)

    def run(enabled):
        calls.clear()
        doc = member.build(tmp_path, "nhl", now=NOW, env=dict(SCOUT_MEMBER_WORKLOAD="0",
            SCOUT_RESEARCH_1220="0", SPORTS_NHL_PENDING_OBSERVED_1229=enabled))
        assert calls == [players[0]["id"]]
        return doc
    before = run("0")
    after = run("1")
    assert before["counts"]["withheld_transient"] == after["counts"]["withheld_transient"] == 65
    assert after["counts"]["nhl_pending_later_logs"] == 1
    assert after["rows"][:-1] == before["rows"]
    row = after["rows"][-1]
    assert row["offer"] == {k: current[k] for k in member.OFFER_KEYS if k in current}
    assert row["offer"]["sides"] != prior["quote"]["sides"]
    assert not web._bare_problem(row,"nhl",NOW.timestamp())
    shown = web._bare_record(row,"nhl")
    assert shown["history"]["l10"]["n"] and shown["research_only"] and not shown["slip_ok"]
    assert all(shown["scout"][k] is None for k in ("grade","units","projection","side","p_side"))
    moved = current_quotes._reconcile("nhl",row["row_id"],dict(current,line=3.5,revision="e"*64),row,None,NOW)
    assert "research_log" not in moved
