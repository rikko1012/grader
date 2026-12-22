"""sa-1221 self-audit (self_audit.py): each ported check fires on a crafted board, the hold hides letter / stake / side / chance on
the board body, the line card and the slip pool and clears on a clean audit, holds survive a restart, an unread board keeps its
holds, the kill switch SCOUT_SELF_AUDIT=0 returns every input object unchanged, and the grades-daily / model-forward guard."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import self_audit as sa

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
ISO = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SCOUT_SELF_AUDIT", raising=False)
    monkeypatch.delenv("SCOUT_SELF_AUDIT_X_RATIO", raising=False)
    monkeypatch.setattr(sa, "PAUSE_S", 0)
    sa.reset()
    yield
    sa.reset()


def rec(rid, *, sport="nba", p=None, side=None, po=None, pu=None, proj=10.0, line=20.5, grade=None, units=None, hold=None,
        withheld=False, book="prizepicks", player="P", stat="points", event="e1", over_price=None, under_price=None,
        line_type="standard", seen_at=ISO, dota=None, offer_fact=None):
    r = {"sport": sport, "event": {"id": event, "start_utc": "2026-12-22T01:00:00Z"},
         "player": {"id": player.lower(), "name": player}, "market": {"stat": stat, "period": "full_game", "line_type": line_type},
         "offer": {"platform": book, "offer_id": rid, "line": line, "seen_at": seen_at,
                   "over": {"offered": True, "price": over_price}, "under": {"offered": True, "price": under_price}},
         "scout": {"side": side, "p_side": p, "p_over": po, "p_under": pu, "p_push": None, "projection": proj, "grade": grade,
                   "units": units, "stake_reason": "Stake from the grade: A 1U." if units else None, "hold": hold,
                   "validation": {"kind": "research", "label": "Grader grade", "detail": "Grader grade."},
                   **({"chance_withheld": True} if withheld else {}), **({"offer_fact": offer_fact} if offer_fact else {})},
         "state": {"kind": "ok"}}
    if dota is not None:
        r["dota_estimate"] = dota
    return r


RATIO_UNDER = dict(p=0.91, side="under", po=0.09, pu=0.91, proj=5.0, line=12.5, grade="A", units=1)
SANITY_HOLD = {"label": "Model estimate", "short": "Projection far below line",
               "reason": "Held: the line is more than double the projection"}


def board(*recs):
    return {"index": {(r["offer"]["platform"], r["offer"]["offer_id"]): {"rec": json.dumps(r, separators=(",", ":")).encode()}
                      for r in recs}, "as_of": ISO,
            "body": json.dumps({"records": list(recs)}, separators=(",", ":")).encode()}


# ---------------------------------------------------------------------------------------------------------- the checks
def test_ratio_pick_under_and_over_flagged_and_held():
    r1 = rec("u1", **RATIO_UNDER)
    r2 = rec("o1", p=0.9, side="over", po=0.9, pu=0.1, proj=30.0, line=10.5, grade="B", units=0.5)
    res = sa.audit_records("nba", [r1, r2], ISO)
    assert set(res["holds"]) == {("prizepicks", "u1"), ("prizepicks", "o1")}
    assert res["counts"]["flag_picks"] == 2
    assert res["holds"][("prizepicks", "u1")]["hide_as"] == "ratio_low"
    assert res["holds"][("prizepicks", "o1")]["hide_as"] == "ratio_high"


def test_ratio_lean_flagged_and_line_under_one_ignored():
    lean = rec("l1", p=0.9, side="under", po=0.1, pu=0.9, proj=2.0, line=6.5, grade="Lean")
    tiny = rec("t1", p=0.95, side="under", po=0.05, pu=0.95, proj=0.1, line=0.5, grade="A", units=1)
    res = sa.audit_records("nfl", [lean, tiny], ISO)
    assert set(res["holds"]) == {("prizepicks", "l1")}
    assert res["counts"]["flag_lean"] == 1
    assert res["counts"]["displayed_extremes"] == 1            # the 0.5 line: report only (rule needs line >= 1)


def test_books_25_points_lower_flagged(monkeypatch):
    monkeypatch.setattr(sa, "_confirmed", lambda p, sport: True)
    pick = rec("b1", p=0.9, side="over", po=0.9, pu=0.1, proj=22.0, line=20.5, grade="A", units=1)
    book = rec("fd1", book="fanduel", over_price=2.2, under_price=1.7, proj=None)
    res = sa.audit_records("nba", [pick, book], ISO)
    assert set(res["holds"]) == {("prizepicks", "b1")}
    h = res["holds"][("prizepicks", "b1")]
    assert h["hide_as"] == "books" and "books 44%" in h["why"][0]


def test_books_stale_or_close_not_flagged(monkeypatch):
    monkeypatch.setattr(sa, "_confirmed", lambda p, sport: True)
    pick = rec("b1", p=0.9, side="over", po=0.9, pu=0.1, proj=22.0, line=20.5, grade="A", units=1)
    old = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale = rec("fd1", book="fanduel", over_price=2.2, under_price=1.7, proj=None, seen_at=old)
    assert not sa.audit_records("nba", [pick, stale], ISO)["holds"]
    near = rec("fd2", book="fanduel", over_price=1.15, under_price=6.0, proj=None)      # books ~84%: within 25 pts, above 65%
    assert not sa.audit_records("nba", [pick, near], ISO)["holds"]


def test_held_nba_nfl_row_printing_any_chance_is_held():
    held = rec("h1", po=0.4, pu=0.6, proj=3.0, line=12.5, hold=SANITY_HOLD)
    hub = rec("h2", po=0.4, pu=0.6, hold={"label": "Model estimate", "short": "No clear side",
                                          "reason": "The forecast does not give a clear direction at this line."})
    res = sa.audit_records("nfl", [held, hub], ISO)
    assert set(res["holds"]) == {("prizepicks", "h1")}
    assert res["counts"]["held_printing"] == 1
    assert not sa.audit_records("cs2", [held], ISO)["holds"]   # held_printing is NFL + NBA only (= extreme_check)


def test_withheld_leak_held():
    leak = rec("w1", po=0.55, pu=0.45, withheld=True, hold=SANITY_HOLD)
    text = rec("w2", withheld=True, hold=SANITY_HOLD,
               offer_fact={"kind": "model_side_not_offered", "label": "Model: Under 88%", "text": "Only Over offered"})
    clean = rec("w3", withheld=True, hold=SANITY_HOLD)
    res = sa.audit_records("soccer", [leak, text, clean], ISO)
    assert set(res["holds"]) == {("prizepicks", "w1"), ("prizepicks", "w2")}
    assert res["counts"]["withheld_leak"] == 2


def test_dota_estimate_flag_and_implied():
    d1 = rec("d1", sport="dota", proj=None, line=10.5, dota={"chances": {"over": 0.92, "under": 0.08}, "projection": 30.0})
    d2 = rec("d2", sport="dota", proj=None, line=12.5, dota={"chances": {"over": 0.1}, "projection": 4.0})
    d2["offer"]["under"]["offered"] = False
    ok = rec("d3", sport="dota", proj=None, line=10.5, dota={"chances": {"over": 0.9, "under": 0.1}, "projection": 12.0})
    res = sa.audit_records("dota", [d1, d2, ok], ISO)
    assert set(res["holds"]) == {("prizepicks", "d1"), ("prizepicks", "d2")}
    assert res["counts"]["dota_extremes"] == 1


def test_clean_rows_and_soccer_ratio_owner_call(monkeypatch):
    plain = rec("c1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0, grade="B", units=0.5)
    soc = rec("s1", sport="soccer", stat="shots", **RATIO_UNDER)
    assert not sa.audit_records("nba", [plain], ISO)["holds"]
    res = sa.audit_records("soccer", [soc], ISO)
    assert not res["holds"] and res["counts"]["x_ratio_report"] == 1          # RUNBOOK 3b known owner call: report only
    monkeypatch.setenv("SCOUT_SELF_AUDIT_X_RATIO", "1")
    assert set(sa.audit_records("soccer", [soc], ISO)["holds"]) == {("prizepicks", "s1")}


# ---------------------------------------------------------------------------------------------------------- the hold
def _shown(body, rid):
    return next(r for r in json.loads(body)["records"] if r["offer"]["offer_id"] == rid)


def test_run_holds_board_card_slips_then_clean_audit_releases():
    bad, good = rec("u1", **RATIO_UNDER), rec("g1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0, grade="B", units=0.5)
    snap = board(bad, good)
    e = sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    assert e["held"] == 1 and e["new_holds"] == [["nba", "prizepicks", "u1"]]
    out = sa.board_body("nba", snap["body"], snap)
    s = _shown(out, "u1")["scout"]
    assert s["grade"] is None and s["units"] is None and s["side"] is None and s["chance_withheld"] is True
    assert all(s.get(k) is None for k in sa.CHANCE_KEYS) and "%" not in json.dumps(s)
    assert s["hold"]["short"] == "Projection far below line"
    assert _shown(out, "g1") == good                           # every other row is byte-for-byte the same row
    assert sa.board_body("nba", snap["body"], snap) is out     # one held copy per body object
    no_index = sa.board_body("nba", bytes(snap["body"]), None) # fallback: one parse when the row bytes are not in the index
    assert _shown(no_index, "u1")["scout"]["grade"] is None and _shown(no_index, "g1") == good
    card = json.dumps({"record": bad, "detail": {"ladder": [{"line": 12.5, "p_over": 0.1, "p_under": 0.9}]},
                       "forecast": {"p_over": 0.09, "grade": "A"}}).encode()
    held_card = json.loads(sa.card_body("nba", "prizepicks", "u1", card))
    assert held_card["detail"]["ladder"] == [] and held_card["forecast"]["p_over"] is None
    assert held_card["record"]["scout"]["grade"] is None and held_card["record"]["scout"]["p_side"] is None
    other = json.dumps({"record": good}).encode()
    assert sa.card_body("nba", "prizepicks", "g1", other) is other
    legs = [{"book": "prizepicks", "row_id": "u1"}, {"book": "prizepicks", "row_id": "g1"}]
    assert sa.drop_legs("nba", legs) == [legs[1]]
    # re-audit of the RAW snapshot (not the held overlay): still flagged -> still held
    sa.run_once(None, now=NOW.timestamp() + 60, snapshots={"nba": snap})
    assert sa.held_key("nba", "prizepicks", "u1")
    # the row now reads clean -> released on this audit; every hook returns its input object again
    fixed = dict(bad, scout=dict(bad["scout"], projection=12.0))
    snap2 = board(fixed, good)
    e = sa.run_once(None, now=NOW.timestamp() + 120, snapshots={"nba": snap2})
    assert e["held"] == 0 and e["sports"]["nba"]["released"] == [["prizepicks", "u1"]]
    assert sa.board_body("nba", snap2["body"], snap2) is snap2["body"]
    assert sa.card_body("nba", "prizepicks", "u1", card) is card
    assert sa.drop_legs("nba", legs) is legs


def test_unread_board_keeps_holds_and_holds_survive_restart(tmp_path):
    snap = board(rec("u1", **RATIO_UNDER))
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    e = sa.run_once(None, now=NOW.timestamp() + 60, snapshots={"nba": None})
    assert e["unread"] == ["nba"] and not e["clean"] and sa.held_key("nba", "prizepicks", "u1")
    saved = json.loads((tmp_path / "self_audit.json").read_text(encoding="utf-8"))
    assert saved["holds"]["nba"][0]["key"] == ["prizepicks", "u1"]
    assert (tmp_path / "self_audit_log.jsonl").read_text(encoding="utf-8").count("\n") == 2
    sa.reset()                                                  # a restart: memory empty, the file stays
    assert sa.held_key("nba", "prizepicks", "u1")
    assert sa.status()["held"] == 1


def test_kill_switch_exact(tmp_path, monkeypatch):
    snap = board(rec("u1", **RATIO_UNDER))
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "0")
    body, legs, card = snap["body"], [{"book": "prizepicks", "row_id": "u1"}], b'{"x":1}'
    assert sa.board_body("nba", body, snap) is body
    assert sa.card_body("nba", "prizepicks", "u1", card) is card
    assert sa.drop_legs("nba", legs) is legs
    assert not sa.held_record("nba", rec("u1"))
    before = (tmp_path / "self_audit.json").read_bytes()
    assert sa.run_once(None, now=NOW.timestamp() + 60, snapshots={"nba": snap}) is None
    assert sa.tick(None, now=NOW.timestamp() + 99999, ops_reader=lambda s: 1 / 0) == "off"
    assert sa.start(None) is None
    assert sa.status() == {"enabled": False, "switch": "SCOUT_SELF_AUDIT=0"}
    assert (tmp_path / "self_audit.json").read_bytes() == before


def test_workspace_hooks_identity_without_holds_and_with_hold():
    import potd
    import workspace_api
    body, legs, got = b'{"records":[]}', [{"book": "prizepicks", "row_id": "u1"}], (200, b"{}")
    assert workspace_api._held_body("nba", body, None) is body
    assert workspace_api._held_card("nba", "prizepicks", "u1", got) is got
    assert workspace_api._held_legs("nba", legs) is legs
    r = rec("u1", **RATIO_UNDER)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(r)})
    assert workspace_api._held_legs("nba", legs) == []
    assert workspace_api._held_card("nba", "prizepicks", "u1", (200, json.dumps({"record": r}).encode()))[1] != b"{}"
    assert potd.BOOK == "prizepicks" and potd.exclusion("nba", r, NOW, NOW.date()) == "held"
    assert potd.exclusion("nba", rec("u2", **RATIO_UNDER), NOW, NOW.date()) != "held"


# ---------------------------------------------------------------------------------------------------------- the schedule
def _ops(**running):
    return {"scheduler": {"jobs": {"grades-daily": {"pid": running.get("gd")}, "model-forward": {"pid": running.get("mf")},
                                   "ingest-nba": {"pid": 4242}}}}


def test_scheduler_state_guard():
    assert sa.scheduler_state(_ops())[0] == "clear"
    assert sa.scheduler_state(_ops(gd=11)) == ("busy", "sports job running: grades-daily")
    assert sa.scheduler_state(_ops(mf=12))[0] == "busy"
    assert sa.scheduler_state(None)[0] == "unknown" and sa.scheduler_state({"scheduler": {}})[0] == "unknown"


def test_tick_never_runs_during_grades_daily_or_model_forward(monkeypatch):
    ran = []
    monkeypatch.setattr(sa, "run_once", lambda srv, now=None, ops=None: (ran.append(now), sa._STATE.update(last_run_at=now)))
    t0 = NOW.timestamp()
    sa._STATE["started_at"] = t0
    assert sa.tick(None, now=t0, ops_reader=lambda s: _ops()) == "wait"            # first run FIRST_S after the start
    t = t0 + sa.first_s()
    assert sa.tick(None, now=t, ops_reader=lambda s: _ops(mf=1)) == "busy" and not ran
    assert sa.tick(None, now=t + 10, ops_reader=lambda s: _ops()) == "wait"        # deferred DEFER_S
    t += sa.DEFER_S
    assert sa.tick(None, now=t, ops_reader=lambda s: _ops(gd=1)) == "busy" and not ran
    t += sa.DEFER_S
    assert sa.tick(None, now=t, ops_reader=lambda s: _ops()) == "ran" and ran == [t]
    assert sa.tick(None, now=t + sa.every_s() - 1, ops_reader=lambda s: _ops()) == "wait"
    assert sa.tick(None, now=t + sa.every_s(), ops_reader=lambda s: _ops()) == "ran"


def test_tick_unknown_state_bounded_then_runs(monkeypatch):
    ran = []
    monkeypatch.setattr(sa, "run_once", lambda srv, now=None, ops=None: (ran.append(now), sa._STATE.update(last_run_at=now)))
    t = NOW.timestamp()
    sa._STATE.update(started_at=t - sa.first_s())
    for _ in range(sa.UNKNOWN_MAX_DEFERS):
        assert sa.tick(None, now=t, ops_reader=lambda s: None) == "unknown"
        t += sa.DEFER_S
    assert sa.tick(None, now=t, ops_reader=lambda s: None) == "ran" and len(ran) == 1
    assert "unreadable" in sa._STATE["guard"]["note"]


def test_due_uses_saved_last_run():
    start = NOW.timestamp()
    assert sa.due(start, None, start) == start + sa.first_s()
    assert sa.due(start, start - 600, start) == start - 600 + sa.every_s()        # a restart does not restart the 3 h clock
    assert sa.due(start, start - 2 * sa.every_s(), start) == start + sa.first_s()  # overdue: soon after the warm start


def test_700_concurrent_board_reads_make_one_held_copy(monkeypatch):
    import threading
    snap = board(rec("u1", **RATIO_UNDER), *[rec(f"g{i}", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0) for i in range(200)])
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    calls, real = [], sa.hide
    monkeypatch.setattr(sa, "hide", lambda r, info=None: (calls.append(1), real(r, info))[1])
    body, outs, go = bytes(snap["body"]), [], threading.Barrier(700)

    def member():
        go.wait()
        outs.append(sa.board_body("nba", body, snap))
    ts = [threading.Thread(target=member) for _ in range(700)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(outs) == 700 and len({id(o) for o in outs}) == 1 and len(calls) == 1
    assert _shown(outs[0], "u1")["scout"]["p_side"] is None


def test_books_hold_kept_while_the_book_check_cannot_run(monkeypatch):
    monkeypatch.setattr(sa, "_confirmed", lambda p, sport: True)
    pick = rec("b1", p=0.9, side="over", po=0.9, pu=0.1, proj=22.0, line=20.5, grade="A", units=1)
    book = rec("fd1", book="fanduel", over_price=2.2, under_price=1.7, proj=None)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(pick, book)})
    assert sa.held_key("nba", "prizepicks", "b1")
    old = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale = rec("fd1", book="fanduel", over_price=2.2, under_price=1.7, proj=None, seen_at=old)
    e = sa.run_once(None, now=NOW.timestamp() + 60, snapshots={"nba": board(pick, stale)})
    assert sa.held_key("nba", "prizepicks", "b1") and "kept" in sa.holds_of("nba")[("prizepicks", "b1")]["why"][0]
    assert e["held"] == 1
    gone = dict(pick, scout=dict(pick["scout"], p_side=0.6, p_over=0.6, p_under=0.4))    # no longer prints >= 85%: released
    sa.run_once(None, now=NOW.timestamp() + 120, snapshots={"nba": board(gone, stale)})
    assert not sa.held_key("nba", "prizepicks", "b1")


def test_held_line_off_this_board_costs_no_parse(monkeypatch):
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(rec("u1", **RATIO_UNDER))})
    other = board(rec("g1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0))
    monkeypatch.setattr(sa.json, "loads", lambda *a, **k: 1 / 0)
    assert sa.board_body("nba", other["body"], other) is other["body"]


def test_sibling_card_drops_the_held_lines_rung():
    bad = rec("u1", **RATIO_UNDER)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(bad)})
    sib = rec("ud9", book="underdog", p=0.6, side="under", po=0.4, pu=0.6, proj=5.0, line=4.5)
    ladder = [{"line": 4.5, "p_over": 0.4, "p_under": 0.6}, {"line": 12.5, "p_over": 0.09, "p_under": 0.91}]
    card = json.dumps({"record": sib, "sports_card": {"detail": {"ladder": ladder}}}).encode()
    out = json.loads(sa.card_body("nba", "underdog", "ud9", card))
    assert out["sports_card"]["detail"]["ladder"] == [ladder[0]] and out["record"] == sib
    stranger = json.dumps({"record": rec("x1", player="Q"), "sports_card": {"detail": {"ladder": ladder}}}).encode()
    assert sa.card_body("nba", "prizepicks", "x1", stranger) is stranger


def test_bell_names_no_letter_or_chance_on_a_held_line():
    import bell_feed
    r = rec("u1", **RATIO_UNDER)
    assert bell_feed.compact(r)["grade"] == "A"
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(r)})
    c = bell_feed.compact(r)
    assert c["grade"] is None and c["p"] is None and c["side"] is None


def test_dota_health_reported_not_held():
    rows = [rec(f"k{i}", sport="dota", stat="Kills", proj=None, line=10.5) for i in range(12)]
    e = sa.run_once(None, now=NOW.timestamp(), snapshots={"dota": dict(board(*rows), feeds={"prizepicks": {"state": "failed"}})})
    fails = e["sports"]["dota"]["report"]["dota_fail"]
    assert any(f.startswith("feed_not_ok:prizepicks") for f in fails) and any(f.startswith("estimates_missing") for f in fails)
    assert e["held"] == 0


def test_records_of_every_index_shape(monkeypatch):
    import workspace_api
    r = rec("u1", **RATIO_UNDER)
    monkeypatch.setattr(workspace_api, "record_of", lambda x: x["_cs2"])
    shapes = {"nba": {"rec": json.dumps(r).encode()}, "soccer": {"rec": r}, "dota": r, "cs2": {"_cs2": r}}
    for sport, x in shapes.items():
        got = list(sa.records_of(sport, {"index": {("prizepicks", "u1"): x}}))
        assert got == [r], sport


def test_get_board_end_to_end_serves_the_held_body(monkeypatch):
    import workspace_api
    import workspace_listings
    bad, good = rec("u1", **RATIO_UNDER), rec("g1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0)
    snap = board(bad, good)
    mod = workspace_api._adapter("nba")
    monkeypatch.setattr(mod, "snapshot", lambda srv, sp: snap)
    monkeypatch.setattr(workspace_listings, "view", lambda srv, sp, s: None)
    monkeypatch.setattr(workspace_api, "_sport_q", lambda h, srv, q: q.get("sport"))
    monkeypatch.setattr(workspace_api, "_comparison_body", lambda h, sport, s, body: body)
    sent = []

    class H:
        def send_shared(self, key, status, body, keep=60):
            sent.append(body)

        def send(self, status, body, *a, **k):
            sent.append(body)
    workspace_api.get_board(H(), None, {"sport": "nba"}, "m", False, "n")
    assert sent[-1] is snap["body"]                            # no hold: the very same body object
    e = sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    assert e["held"] == 1
    workspace_api.get_board(H(), None, {"sport": "nba"}, "m", False, "n")
    s = _shown(sent[-1], "u1")["scout"]
    assert s["grade"] is None and s["p_side"] is None and _shown(sent[-1], "g1") == good


# ---------------------------------------------------------------------------------------------------------- review fixes
def test_sibling_card_books_table_names_no_held_chance():
    bad = rec("u1", **RATIO_UNDER)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(bad)})
    sib = rec("ud9", book="underdog", p=0.6, side="under", po=0.4, pu=0.6, proj=5.0, line=4.5)
    books = [{"platform": "prizepicks", "row_id": "u1", "line": 12.5, "scout_side": "under", "p_side": 0.91, "grade": "A"},
             {"platform": "underdog", "row_id": "ud9", "line": 4.5, "scout_side": "under", "p_side": 0.6, "grade": None}]
    # a nested record of ANOTHER prop of the same player comes after the card's own record: the card's prop is still its own
    other = rec("o7", book="underdog", stat="rebounds", line=12.5, p=0.6, side="over", po=0.6, pu=0.4)
    ladder = [{"line": 4.5, "p_over": 0.4, "p_under": 0.6}, {"line": 12.5, "p_over": 0.09, "p_under": 0.91}]
    card = json.dumps({"record": sib, "books": books, "strip": [other], "detail": {"ladder": ladder}}).encode()
    out = json.loads(sa.card_body("nba", "underdog", "ud9", card))
    assert out["books"][0]["p_side"] is None and out["books"][0]["grade"] is None and out["books"][0]["scout_side"] is None
    assert out["books"][1] == books[1] and out["record"] == sib and out["strip"] == [other]
    assert out["detail"]["ladder"] == [ladder[0]]


def test_card_name_gate_matches_unescaped_utf8_names():
    bad = rec("u1", player="Müller", **RATIO_UNDER)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(bad)})
    sib = rec("ud9", book="underdog", player="Müller", p=0.6, side="under", po=0.4, pu=0.6, proj=5.0, line=4.5)
    ladder = [{"line": 12.5, "p_over": 0.09, "p_under": 0.91}]
    card = json.dumps({"record": sib, "detail": {"ladder": ladder}}, ensure_ascii=False).encode("utf-8")
    assert json.loads(sa.card_body("nba", "underdog", "ud9", card))["detail"]["ladder"] == []


def test_shared_parsed_board_hides_held_lines_and_reparses_per_hold_change(monkeypatch):
    import workspace_books
    bad, good = rec("u1", **RATIO_UNDER), rec("g1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0)
    snap = board(bad, good)
    monkeypatch.setattr(workspace_books, "snap", lambda srv, sport: snap)
    workspace_books.reset()
    recs, _ = workspace_books.records(None, "nba")
    assert recs[0]["scout"]["p_side"] == 0.91
    assert workspace_books.records(None, "nba")[0] is recs          # cached per body
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": snap})
    held, _ = workspace_books.records(None, "nba")
    assert held is not recs and held[0]["scout"]["p_side"] is None and held[0]["scout"]["grade"] is None
    assert held[1] == good
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "0")
    off, _ = workspace_books.records(None, "nba")
    assert off[0]["scout"]["p_side"] == 0.91                       # switch off: the board as today
    workspace_books.reset()


def test_bell_uses_the_summarized_sport_when_the_record_names_none():
    import bell_feed
    r = rec("u1", **RATIO_UNDER)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(r)})
    r.pop("sport")
    assert bell_feed.compact(r, "nba")["p"] is None and bell_feed.compact(r, "nba")["grade"] is None


def test_board_at_read_from_the_body_head_when_the_snapshot_has_none():
    assert sa._body_board_at(b'{"version":"v","board_at":"2026-12-21T17:55:00Z","feeds":{}}') == "2026-12-21T17:55:00Z"
    assert sa._body_board_at(b'{"records":[]}') is None and sa._body_board_at(None) is None


def test_a_held_line_missing_from_a_read_keeps_its_hold_until_read_clean_or_aged():
    bad, good = rec("u1", **RATIO_UNDER), rec("g1", p=0.6, side="over", po=0.6, pu=0.4, proj=21.0)
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(bad, good)})
    e = sa.run_once(None, now=NOW.timestamp() + 3 * 3600, snapshots={"nba": board(good)})      # line off the board this read
    assert sa.held_key("nba", "prizepicks", "u1") and e["sports"]["nba"]["kept_absent"] == 1
    clean = dict(bad, scout=dict(bad["scout"], projection=11.0))
    sa.run_once(None, now=NOW.timestamp() + 6 * 3600, snapshots={"nba": board(clean, good)})  # back and read clean: released
    assert not sa.held_key("nba", "prizepicks", "u1")
    sa.run_once(None, now=NOW.timestamp() + 7 * 3600, snapshots={"nba": board(bad, good)})
    sa.run_once(None, now=NOW.timestamp() + 7 * 3600 + sa.ABSENT_KEEP_S + 1, snapshots={"nba": board(good)})
    assert not sa.held_key("nba", "prizepicks", "u1")                                          # gone a day: dropped


def test_held_card_drops_saved_raw_chance_and_parity():
    bad = dict(rec("u1", **RATIO_UNDER), parity={"ev": 0.12, "band": "A"})
    bad["scout"]["p_raw"] = 0.93
    sa.run_once(None, now=NOW.timestamp(), snapshots={"nba": board(bad)})
    card = json.dumps({"record": bad, "forecast": {"id": 1, "p_saved": 0.91}}).encode()
    out = json.loads(sa.card_body("nba", "prizepicks", "u1", card))
    assert out["forecast"]["p_saved"] is None and "parity" not in out["record"] and out["record"]["scout"].get("p_raw") is None
    body = sa.board_body("nba", board(bad)["body"], board(bad))
    r = json.loads(body)["records"][0]
    assert "parity" not in r and "p_raw" not in r["scout"]


def test_reworded_orig_side_label_is_reported_not_held():
    h = {"label": "Model estimate", "short": sa.ORIG_SIDE_SHORT, "reason": "Some new wording of the display-only note."}
    r = rec("n1", sport="nfl", po=0.55, pu=0.45, proj=20.0, line=19.5, hold=h)
    res = sa.audit_records("nfl", [r], ISO)
    assert not res["holds"] and res["counts"]["held_printing_unverified"] == 1


def test_card_checks_exact_snapshot_and_ladder_rules():
    hot = rec("hot", sport="nfl", **RATIO_UNDER)
    withheld = rec("held", line=11.5, withheld=True, hold=SANITY_HOLD)
    snap = board(hot, withheld)
    def reader(book, rid, *, snap):
        assert (book, rid) == ("prizepicks", "hot") and len(snap["index"]) == 2
        return 200, {"record": hot, "sports_card": {
            "forecast": {"reasons": ["outside_validated_population"]},
            "detail": {"ladder": [{"line": 7.5, "p_under": 0.5}]}}}
    checks = sa.card_checks("nfl", snap, [hot, withheld], reader)
    assert checks["read"] == 1 and checks["unread"] == 0
    assert checks["outside_validated_population"] == checks["ladder_leak"] == 1
    assert sa.card_checks("nfl", snap, [hot], reader, budget=0)["unread"] == 1
    assert sa.card_checks("nfl", snap, [hot], lambda *a, **kw: (404, {}))["failed"] == 1


def test_card_free_line_and_opened_held():
    held = rec("held", withheld=True)
    free = rec("free", p=0.6, side="over", po=0.6, pu=0.4, line=20.5)
    def reader(*a, **kw):
        return 200, {"record": held, "sports_card": {"detail": {"ladder": [{"line": 20.5, "p_over": 0.7}]}}}
    assert sa.card_checks("nba", {}, [held, free], reader)["ladder_leak"] == 1
    assert sa.card_checks("nba", {}, [held], reader, limit=0)["unread"] == 1


def test_service_and_capture_alerts_do_not_echo_raw_errors():
    cap = {"supervisor": {"running": True}, "status": {"last_pass": {"finished_at": ISO}}}
    memory = {"container_events": {"oom_kill": 0}}
    assert sa.health_checks(_ops(), cap, memory, NOW.timestamp()) == []
    ops = _ops()
    ops["scheduler"]["jobs"]["grades-daily"]["failures_in_a_row"] = 2
    ops["scheduler_alive"] = False
    cap["status"]["capture"] = {"last_error": "PRIVATE"}
    issues = sa.health_checks(ops, cap, {"container_events": {"oom_kill": 1}}, NOW.timestamp() + 5500)
    assert issues == sorted(["capture_last_error", "capture_stale", "container_oom_kills:1",
                             "sports_job_failed:grades-daily", "sports_scheduler_stopped"])
    assert "capture_unread" in sa.health_checks(None, None, {}, NOW.timestamp())

def test_tick_uses_one_ops_read_and_health_is_diagnostic(monkeypatch):
    import workspace_sports
    reads = []
    monkeypatch.setattr(sa, "SPORTS", ("nba",))
    monkeypatch.setattr(sa, "service_checks", lambda ops, now: [ops["test_issue"]])
    r = rec("unavailable", withheld=True)
    monkeypatch.setattr(sa, "snapshot_of", lambda srv, sport: (board(r), None))
    monkeypatch.setattr(workspace_sports, "line_doc", lambda *a, **kw: (404, {}))
    sa._STATE["next_at"] = NOW.timestamp()
    assert sa.tick(None, now=NOW.timestamp(), ops_reader=lambda srv: reads.append(1) or dict(_ops(), test_issue="warning")) == "ran"
    run = sa.status()["last"]
    assert reads == [1] and run["health"] == ["warning"] and run["cards"]["nba"]["failed"] == 1
    assert not run["clean"] and not run["held"]


def test_card_checks_prefers_unheld_and_retries_missing_detail():
    held = rec("held", withheld=True, line=10)
    unheld = rec("free", line=12, book="underdog")
    rows = [held, unheld]
    calls = []

    def reader(book, rid, *, snap):
        calls.append(rid)
        if rid == "free":
            return 200, {"record": unheld, "sports_card": {"forecast": {"reasons": []}}}
        return 200, {"record": held, "sports_card": {"detail": {"ladder": [{"line": 10, "p_over": 0.2}]}}}

    out = sa.card_checks("nba", board(*rows), rows, reader)
    assert calls == ["free", "held"]
    assert out["misses"] == {"missing_detail": 1}
    assert out["recovered"] == out["read"] == out["ladder_leak"] == 1
    assert out["failed"] == out["unread"] == 0
    bounded = sa.card_checks("nba", board(*rows), rows, reader, limit=1)
    assert bounded["attempts"] == bounded["unread"] == bounded["failed"] == 1


def test_explicit_no_forecast_cannot_expose_ladder_but_ovp_needs_reasons():
    held = rec("held", withheld=True)
    hot = rec("hot", sport="nfl", **RATIO_UNDER)
    for row, sport in ((held, "nba"), (hot, "nfl")):
        snap = board(row)
        snap["index"][sa.rkey(row)]["fid"] = None
        out = sa.card_checks(sport, snap, [row], lambda *a, **kw: pytest.fail("no ladder available"))
        assert out["read"] == out["attempts"] == 0
        assert out["no_ladder"] == int(sport == "nba")
        assert out["unread"] == int(sport == "nfl")


def test_empty_board_requires_matching_body_and_fresh_feed_and_keeps_holds():
    now = NOW.timestamp()
    sa.run_once(None, now=now, snapshots={"nba": board(rec("h", **RATIO_UNDER))})
    doc = {"sport": "nba", "records": [], "feeds": {"prizepicks": {"state": "ok", "at": ISO}}}
    def run():
        return sa.run_once(None, now=now + 10, snapshots={"nba": {"index": {}, "body": json.dumps(doc).encode()}})
    assert run()["sports"]["nba"]["state"] == "empty" and sa.held_key("nba", "prizepicks", "h")
    doc["coverage"] = {"current_offers": 3}
    assert run()["unread"] == ["nba"]
    doc["coverage"] = {}
    doc["feeds"]["prizepicks"]["state"] = "failed"
    assert run()["unread"] == ["nba"]
    doc["feeds"] = {}
    assert run()["unread"] == ["nba"]


def test_no_ladder_matches_real_card_builder_even_with_other_forecasts():
    import workspace_sports
    x = {"st": "points", "scope": "full_game", "fid": None}
    player = {"engine": {"label": "sample"}, "forecasts": {"other": {"reasons": []}},
              "details": {"other": {"ladder": [{"line": 7.5, "p_under": 0.7}]}}}
    card = workspace_sports.sports_card(x, dict(games=[{}]), player, "nba")
    assert card["detail"] is None and card["forecast"] is None
    x["fid"] = "other"
    assert workspace_sports.sports_card(x, dict(games=[{}]), player, "nba")["detail"]["ladder"]
