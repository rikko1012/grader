"""mb-1 served basis (sb-1, Codex decision 2026-12-02): every surface records and checks the chance the board SHOWED.

Repros for the eight switch-on defects the independent review of 9cf3d99b confirmed (workflow wf_2075ba91-d06):
 1 hub index x kept the model chance -> hub check_leg / live_check refused the leg   (tests/test_mb1_hub_basis_1202.py)
 2 board / card Track sent the model chance -> picks.check refused it                (here: JS + server)
 3 hub Auto-build admitted 0U market rows the sports member pool holds                (tests/test_mb1_hub_basis_1202.py)
 4 sheet kept a snapshot mb-1 letter under the owner's kill switch                    (here)
 5 hub receipts froze the model chance beside the market letter                       (tests/test_mb1_hub_basis_1202.py)
 6 board 'Add to slip' showed the model chance labelled 'Grader chance'               (here: JS)
 7 a forecast-less mb-1 pick was recorded without the letter shown                    (here: JS + server)
 8 board / card Track refused on BOTH sides of a forecast-backed mb-1 row             (here: server)
A stale basis (the switch or the kill switch changed after the page was served) is refused with an explicit refresh."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sports import containment, grade_rules, picks, snapshots, store
from sports.slips import pool
from sports.tests import slip_world as w
from sports.tests.test_market_grade_mb1 import _pool_marks, _sheet_pf, con  # noqa: F401 - shared fixture / helpers

WEB = Path(__file__).resolve().parents[2] / "web" / "sports"
MARK = {"gr": "B", "ln": "over", "mb": "mb-1", "pl": 0.58, "pp": 0.05}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("SPORTS_MARKET_GRADE", "SPORTS_CONTAIN_NBA", "SPORTS_CONTAIN_NFL"):
        monkeypatch.delenv(k, raising=False)
    containment.reset_cache()
    yield
    containment.reset_cache()


# ------------------------------------------------------------------------------------------------------------ JS
@pytest.fixture(scope="module")
def js():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    r = subprocess.run(["node", str(Path(__file__).with_name("ui_mb1_basis_test.js")), str(WEB)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_board_leg_carries_the_shown_book_price_on_both_sides(js):     # defects 2, 6, 8
    o, u = js["over"], js["under"]
    assert (o["p_win"], round(o["p_loss"], 6), o["p_push"], o["chance_src"], o["research_grade"]) == (0.58, 0.4, 0.02, "mb-1", "B")
    assert (round(u["p_win"], 6), u["p_loss"], u["p_push"], u["chance_src"], u.get("research_grade")) == (0.4, 0.58, 0.02, "mb-1", None)


def test_forecast_less_market_leg_has_a_chance_and_its_letter(js):     # defect 7
    n = js["nofc"]
    assert n.get("forecast_id") is None and (n["p_win"], n["chance_src"], n["research_grade"]) == (0.58, "mb-1", "B")
    t = js["track_nofc"]
    assert t["forecast_id"] is None and t["basis"] == "mb-1" and t["grade"] == "B"
    assert t["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}


def test_track_item_sends_the_shown_basis(js):                         # defects 2, 8
    t = js["track_over"]
    assert (t["forecast_id"], t["basis"], t["grade"], t["surface"]) == ("fc1", "mb-1", "B", "board")
    assert t["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}
    u = js["track_under"]
    assert (u["basis"], u["grade"], u["surface"]) == ("mb-1", None, "card")
    assert u["shown"] == {"p_over": 0.58, "p_under": pytest.approx(0.4), "p_push": 0.02}


def test_model_leg_and_its_track_item_are_unchanged(js):
    m, t = js["model"], js["track_model"]
    assert "chance_src" not in m or m["chance_src"] is None
    assert (m["p_win"], m["p_loss"], m["research_grade"]) == (0.45, 0.55, "C")
    assert t == {"platform": "prizepicks", "record_id": "offer:prizepicks:9:r1:ef", "side": "over", "forecast_id": "fc9",
                 "shown": {"p_over": 0.45, "p_under": 0.55, "p_push": 0.0}, "grade": "C", "surface": "board"}


def test_slip_rows_label_the_book_price(js):                           # defect 6
    assert "Book price 58.0%" in js["row_board_mb"] and "Grader chance" not in js["row_board_mb"]
    assert "Grader chance 45.0%" in js["row_model"]


def test_copied_slip_items_carry_the_basis_only_on_market_legs(js):
    assert js["copied_mb"]["basis"] == "mb-1" and js["copied_mb"]["shown"]["p_over"] == 0.6
    assert "basis" not in js["copied_model"]


# --------------------------------------------------------------------------------------------------- server (pk-1)
def _item(leg, side=None, shown=None, basis="mb-1", fid=True, grade=None):
    side = side or leg["side"]
    item = {"platform": leg["platform"], "record_id": leg["record_id"], "side": side,
            "forecast_id": leg["forecast_id"] if fid else None, "surface": "board", "grade": grade, "shown": shown}
    if basis:
        item["basis"] = basis
    return item


def _mkt(pl=0.58, pp=0.05, ln="over"):
    o = 1.0 - pl - pp
    return {"p_over": pl if ln == "over" else o, "p_under": o if ln == "over" else pl, "p_push": pp}


def test_board_track_records_the_shown_book_price_on_the_market_side(con, monkeypatch):   # defects 2, 8
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B"), now=w.NOW)
    assert rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B" and "grade_not_recorded" not in rec
    assert {k: round(v, 4) for k, v in rec["displayed"].items()} == {"p_over": 0.58, "p_under": 0.37, "p_push": 0.05}
    assert rec["basis"] == {"rule": "mb-1", "ln": "over", "pl": 0.58, "pp": 0.05, "gr": "B"}


def test_board_track_on_the_other_side_records_the_shown_chance_without_a_letter(con, monkeypatch):   # defect 8
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], side="under", shown=_mkt()), now=w.NOW)
    assert rec["side"] == "under" and rec["displayed_source"] == "mb-1" and rec["grade_shown"] is None
    assert "grade_not_recorded" not in rec


def test_forecast_less_market_pick_keeps_its_letter(con, monkeypatch):   # defect 7
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B", fid=False), now=w.NOW)
    assert rec["forecast_id"] is None and rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B"
    assert "grade_not_recorded" not in rec


@pytest.mark.parametrize("case", ["switch_off", "kill_switch", "no_basis_sent", "different_price"])
def test_stale_basis_is_refused_with_refresh(con, monkeypatch, case):     # transition rule (B1)
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    item = _item(legs["barnes"], shown=_mkt(), grade="B")
    if case == "switch_off":
        monkeypatch.delenv("SPORTS_MARKET_GRADE")
    elif case == "kill_switch":
        monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
        containment.reset_cache()
    elif case == "no_basis_sent":            # a page served before the switch went on still shows the model chance
        item = _item(legs["barnes"], shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, basis=None, grade="B")
    else:
        item = _item(legs["barnes"], shown=_mkt(pl=0.61), grade="B")
    with pytest.raises(picks.Refused) as e:
        picks.check(con, item, now=w.NOW)
    assert e.value.code == "display_mismatch" and "refresh" in e.value.text.lower()


def test_flag_off_model_pick_is_todays_record(con, monkeypatch):
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    monkeypatch.delenv("SPORTS_MARKET_GRADE")
    b = legs["barnes"]
    rec = picks.check(con, _item(b, shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, basis=None), now=w.NOW)
    assert rec["displayed_source"] == "scout_forecast" and "basis" not in rec


# ------------------------------------------------------------------------------------------------------- sheets
def test_sheet_drops_a_snapshot_market_letter_under_the_kill_switch(monkeypatch):   # defect 4
    from sports import sheets
    ev = {"nba:e1": {"start_utc": "2099-01-01T00:00:00Z"}}
    pf = _sheet_pf()
    pf["markets"][0]["quotes"][0]["x"] = {"ln": "over", "pl": 0.63, "pp": 0.0, "gr": "A", "mb": "mb-1", "mz": 1, "v": "cf-2"}
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setenv("SPORTS_CONTAIN_NBA", "1")
    containment.reset_cache()
    m, _, _ = sheets.sheet_markets(pf, [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    assert not (m[0]["q"][0].get("x") or {}).get("mb")
    monkeypatch.delenv("SPORTS_CONTAIN_NBA")
    monkeypatch.delenv("SPORTS_MARKET_GRADE")                   # the switch went off: no stale market letter either
    containment.reset_cache()
    m, _, _ = sheets.sheet_markets(pf, [], "prizepicks", ev, "2026-10-23T21:00:00Z")
    assert not (m[0]["q"][0].get("x") or {}).get("mb")


# ================================================================ sb-1b: independent review wf_0250fece-354 of f549dfc5
@pytest.fixture(scope="module")
def cards():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    r = subprocess.run(["node", str(Path(__file__).with_name("ui_mb1_basis_cards_test.js")), str(WEB.parent)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_compare_card_shows_the_book_price_its_track_records(cards):          # review e2e 2
    for k in ("cmp_mb_fc", "cmp_mb_nofc"):
        c = cards[k]
        assert "Book price at 20.5 Over 58.0%" in c["text"] and "Grader chance at" not in c["text"]
        assert "No Grader chance" not in c["text"] and "B Over" in c["text"]
        assert c["track"]["shown"]["p_over"] == 0.58 and c["track"]["basis"] == "mb-1" and c["track"]["grade"] == "B"
        assert c["why"] == "Graded by the book price - no edge"
    m = cards["cmp_model"]
    assert "Grader chance at 20.5 Under 55.0%" in m["text"] and "Book price" not in m["text"] and "basis" not in m["track"]


def test_forecast_less_cards_draw_the_letter_and_book_price_they_track(cards):   # review e2e 3 / eight 2
    assert "B Over Book price 58" in cards["match_nf_mb"] and "Projection unavailable" in cards["match_nf_mb"]
    assert "B Over Book price 58" in cards["match_mb_nonf"]
    assert cards["match_nf_model"] == "Grader model Projection unavailable: This line appeared after the last forecast run"
    assert "A Under Book price 61" in cards["player_nofc_mb"]
    assert "Book price" not in cards["player_nofc_model"] and "Under" not in cards["player_nofc_model"].split("Line 7.5")[1]


def test_hub_record_cards_label_the_book_price(cards):                          # same class as defect 6
    for f in ("upgrade.js", "workspace.js"):
        assert cards["chance_word_" + f] == {"mb": "Book price", "model": "Forecast chance"}
        assert cards["chance_word_uses_" + f] == 0          # no hard-coded 'Forecast chance' left on the record card


def test_a_same_line_joined_forecast_does_not_block_a_market_row(con, monkeypatch):   # review e2e 1
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    _, f_ud = got["barnes"]
    rid_pp = store.put(con, w.offer("barnes", "TOR", 1, platform="prizepicks"))["record_id"]
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {rid_pp: MARK})
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    item = {"platform": "prizepicks", "record_id": rid_pp, "side": "over", "forecast_id": f_ud.forecast_id,
            "surface": "board", "grade": "B", "shown": _mkt(), "basis": "mb-1"}
    rec = picks.check(con, item, now=w.NOW)
    assert rec["forecast_id"] == f_ud.forecast_id and rec["forecast_via"] == "same_line"
    assert rec["displayed_source"] == "mb-1" and rec["grade_shown"] == "B" and rec["basis"]["pl"] == 0.58
    monkeypatch.delenv("SPORTS_MARKET_GRADE")             # a MODEL chance from another book's offer: refused, as on main
    model = dict(item, shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, grade=None)
    model.pop("basis")
    with pytest.raises(picks.Refused) as e:
        picks.check(con, model, now=w.NOW)
    assert e.value.code == "forecast_mismatch"
    # a forecast on another line stays refused on mb rows (only the linked-offer check is relaxed)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    o2 = w.offer("barnes", "TOR", 1, platform="prizepicks", line=21.5, oid="pp:barnes:points:21.5b")
    rid2 = store.put(con, o2)["record_id"]
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {rid2: MARK})
    with pytest.raises(picks.Refused) as e:
        picks.check(con, dict(item, record_id=rid2), now=w.NOW)
    assert e.value.code == "forecast_mismatch"


@pytest.mark.parametrize("fid", [True, False])
def test_nothing_shown_and_no_basis_on_a_market_row_is_refused(con, monkeypatch, fid):   # review e2e 4
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    item = _item(legs["barnes"], shown=None, basis=None, fid=fid)
    with pytest.raises(picks.Refused) as e:
        picks.check(con, item, now=w.NOW)
    assert e.value.code == "display_mismatch" and "refresh" in e.value.text.lower()


def _marks_file(root, pl):
    import os
    import time as _t
    p = root / "nba" / "grade_marks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"marks": {RID_LAG[0]: dict(MARK, pl=pl)}}), encoding="utf-8")
    t = _t.time() + (1 if pl > 0.6 else 0)
    os.utime(p, (t, t))                                    # a new mtime even on a coarse clock


RID_LAG = [None]


def test_the_page_newer_than_the_marks_cache_is_accepted(con, monkeypatch, tmp_path):   # review transition 1
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    rid, f = got["barnes"]
    RID_LAG[0] = rid
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    grade_rules._MARKS.clear()
    leg = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id}
    _marks_file(tmp_path, 0.58)
    assert picks.check(con, _item(leg, shown=_mkt(0.58), grade="B"), now=w.NOW)["basis"]["pl"] == 0.58   # primes the cache
    _marks_file(tmp_path, 0.61)                            # the next snapshot: the page now shows 0.61
    rec = picks.check(con, _item(leg, shown=_mkt(0.61), grade="B"), now=w.NOW)
    assert rec["basis"]["pl"] == 0.61 and rec["displayed"]["p_over"] == 0.61
    with pytest.raises(picks.Refused) as e:                # the page that still shows 0.58 is stale now: refresh
        picks.check(con, _item(leg, shown=_mkt(0.58), grade="B"), now=w.NOW)
    assert e.value.code == "display_mismatch"
    grade_rules._MARKS.clear()


def test_research_pool_market_leg_carries_no_model_stake_or_grade(con, monkeypatch):   # review e2e 5
    got = w.world(con, [("ok", "BOS", 3, "under", 0.60)])
    rid, _ = got["ok"]
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {rid: {"gr": "B", "ln": "over", "mb": "mb-1", "pl": 0.58,
                                                                "pp": 0.0, "mz": 1}})
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    p = pool.build(con, "nba", "underdog", now=w.NOW, policy="research")
    leg = next(l for l in p["legs"] if l["record_id"] == rid)
    assert (leg["side"], leg["p_win"], leg["chance_src"], leg["research_grade"]) == ("over", 0.58, "mb-1", "B")
    assert leg["grade"] is None and leg["stake_units"] == 0.0
    monkeypatch.delenv("SPORTS_MARKET_GRADE")
    off = next(l for l in pool.build(con, "nba", "underdog", now=w.NOW, policy="research")["legs"] if l["record_id"] == rid)
    assert (off["side"], off["grade"], off["stake_units"]) == ("under", "B", 1.0)


def test_leg_dict_has_no_chance_src_key_off_the_market():                         # flag-off parity DIFF
    from sports.slips.pool import LEG_FIELDS, Leg
    vals = {k: None for k in LEG_FIELDS}
    assert "chance_src" not in Leg(**vals).to_dict()
    assert Leg(**dict(vals, chance_src="mb-1")).to_dict()["chance_src"] == "mb-1"


# ---------------------------------------------------------------------------------------------- sb-1c (review wf_482d6a33-c01)
def test_a_stale_page_refusal_never_blocks_the_current_page_after_a_rewrite(con, monkeypatch, tmp_path):   # finding 2
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    rid, f = got["barnes"]
    RID_LAG[0] = rid
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    grade_rules._MARKS.clear()
    leg = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id}
    _marks_file(tmp_path, 0.58)
    picks.check(con, _item(leg, shown=_mkt(0.58), grade="B"), now=w.NOW)              # primes the cache
    with pytest.raises(picks.Refused):                                                 # an old page (0.50): re-check spent
        picks.check(con, _item(leg, shown=_mkt(0.50), grade="B"), now=w.NOW)
    _marks_file(tmp_path, 0.61)                                                        # the next build, within the second
    rec = picks.check(con, _item(leg, shown=_mkt(0.61), grade="B"), now=w.NOW)         # the CURRENT page: accepted at once
    assert rec["basis"]["pl"] == 0.61
    grade_rules._MARKS.clear()


def test_my_picks_and_aggregate_name_the_book_price_basis(con, monkeypatch, tmp_path):   # finding 3
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B", fid=False), now=w.NOW)
    assert rec["displayed_source"] == "mb-1" and not rec.get("validation_state")
    mh = picks.member_hash("m1")
    assert picks.spool(dict(rec, pick_id="pk-sb1c", member=mh, scratch=False, scratch_reason=None))
    picks.drain()
    pc = picks.connect(tmp_path / "p.db")
    assert picks.ingest(pc)["picks"] == 1
    v = picks.mine(pc, "m1")["picks"][0]
    assert v["validation_text"] == "Graded by the book price (0U)"
    agg = picks.aggregate(pc)
    assert set(agg["by"]["state"]) == {"book_price"}


def test_compare_side_table_marks_the_book_price(cards):                          # finding 4
    for k in ("cmp_mb_fc", "cmp_mb_nofc"):
        assert "58.0% book price" in cards[k]["side"] and "40.0% book price" in cards[k]["side"], cards[k]["side"]
    assert "book price" not in cards["cmp_model"]["side"] and "45.0%" in cards["cmp_model"]["side"]


def _count_stats(monkeypatch):
    import pathlib
    n = {"stat": 0, "read": 0}
    real_stat, real_read = pathlib.Path.stat, pathlib.Path.read_text

    def st(self, *a, **k):
        if self.name == "grade_marks.json":
            n["stat"] += 1
        return real_stat(self, *a, **k)

    def rd(self, *a, **k):
        if self.name == "grade_marks.json":
            n["read"] += 1
        return real_read(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "stat", st)
    monkeypatch.setattr(pathlib.Path, "read_text", rd)
    return n


def test_a_wave_of_stale_refusals_restats_the_marks_once(monkeypatch, tmp_path):   # delta review wf_64f07d83-4bf (herd)
    import threading
    RID_LAG[0] = "r-herd"
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")                                         # primed
    n = _count_stats(monkeypatch)
    g0 = grade_rules.marks_gen("nba")                                # every caller's check started here
    from sports.tests.bounded_threads import wave
    out = wave(lambda i: grade_rules.revalidate("nba", g0), 64, deadline_s=60)   # timed barrier, one deadline
    assert n == {"stat": 1, "read": 0} and out.count(True) == 1    # deterministic: same gen0 -> exactly one stat
    assert grade_rules.revalidate("nba", grade_rules.marks_gen("nba")) and n["stat"] == 2   # a check that began later: re-stat
    grade_rules._MARKS.clear()


def test_switch_off_refusals_never_touch_the_marks_file(con, monkeypatch, tmp_path):   # delta review (switch-off herd)
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    rid, f = got["barnes"]
    RID_LAG[0] = rid
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")
    n = _count_stats(monkeypatch)
    leg = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id}
    for _ in range(20):
        with pytest.raises(picks.Refused):
            picks.check(con, _item(leg, shown=_mkt(0.58), grade="B"), now=w.NOW)   # basis mb-1 sent, switch OFF
    grade_rules.letter_for("nba", rid, "over", "B")       # a model pick right after: the fresh cache still serves it
    assert n == {"stat": 0, "read": 0}
    grade_rules._MARKS.clear()


def test_700_concurrent_stale_checks_stat_the_marks_once_not_per_caller(con, monkeypatch, tmp_path):   # herd
    """Deterministic 700-caller regression: every caller has read its generation and been refused BEFORE any of them
    re-stats (a timed 700-party gate in front of revalidate), so the count does not depend on machine load.
    1cc11205 fails this (284 stats); the generation fix makes it exactly one stat, zero reads."""
    import threading
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    rid, f = got["barnes"]
    RID_LAG[0] = rid
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    grade_rules._MARKS.clear()
    monkeypatch.setattr(grade_rules, "MARKS_CHECK_S", 3600.0)   # the cache never expires mid-wave (load-independent)
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")
    n = _count_stats(monkeypatch)
    leg = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id}
    from sports.tests.bounded_threads import wave
    gate, real_reval = threading.Barrier(700), grade_rules.revalidate
    end = [0.0]

    def gated(*a, **k):                                  # all 700 refused + holding their generation, then all go
        gate.wait(timeout=max(0.0, end[0] - __import__("time").monotonic()))
        return real_reval(*a, **k)
    monkeypatch.setattr(grade_rules, "revalidate", gated)
    cons = [store.connect(store.db_path()) for _ in range(700)]   # check_same_thread=False in store.connect

    def run(i):
        try:
            picks.check(cons[i], _item(leg, shown=_mkt(0.50), grade="B"), now=w.NOW)
            return "ok"
        except picks.Refused as e:
            return e.code
    end[0] = __import__("time").monotonic() + 240
    try:
        codes = wave(run, 700, deadline_s=240)           # one wave, bounded; worker errors surface
    finally:
        for c in cons:
            c.close()
    print("700-wave stats", n)
    assert codes.count("display_mismatch") == 700 and n["read"] == 0
    assert n["stat"] == 1, n                             # 1cc11205: 284 (repro log sb1g/repro700_on_1cc11205.txt)
    grade_rules._MARKS.clear()


def test_sequential_stale_refusals_each_restat_once_never_read(con, monkeypatch, tmp_path):   # documents the limit
    """Callers that arrive one after another (not overlapping) each re-stat once: a later stale page cannot know the
    previous stat already covered it. This is an os.stat under the lock, never a file read while the build is
    unchanged. It explains the 280-stat wave seen under load on 5c2529cb (arrivals spread out). Owner of the
    rate decision: Codex (coordination 2026-12-02)."""
    got = w.world(con, [("barnes", "TOR", 1, "over", 0.56)])
    rid, f = got["barnes"]
    RID_LAG[0] = rid
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")
    n = _count_stats(monkeypatch)
    leg = {"platform": "underdog", "record_id": rid, "side": "over", "forecast_id": f.forecast_id}
    for _ in range(50):
        with pytest.raises(picks.Refused):
            picks.check(con, _item(leg, shown=_mkt(0.50), grade="B"), now=w.NOW)
    assert n == {"stat": 50, "read": 0}, n
    grade_rules._MARKS.clear()


def test_a_refusal_waits_for_a_reload_already_in_flight(monkeypatch, tmp_path):   # review wf_aa85ba96-7d4 (race)
    import json as _json
    import threading
    import time
    RID_LAG[0] = "r-race"
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")                                         # build1 cached, still fresh
    _marks_file(tmp_path, 0.61)                                      # build2 on disk before either check starts
    g0 = grade_rules.marks_gen("nba")
    gate, real_loads = threading.Event(), _json.loads

    def slow_loads(s, *a, **k):                                      # only thread A's parse is held
        if threading.current_thread().name == "A":
            gate.wait(5)
        return real_loads(s, *a, **k)
    monkeypatch.setattr(_json, "loads", slow_loads)
    got, errs = {}, []

    def a_run():
        try:
            grade_rules.revalidate("nba", g0)
        except BaseException as e:                                   # surfaced below, never swallowed
            errs.append(e)
    a = threading.Thread(target=a_run, name="A", daemon=True)
    a.start()
    for _ in range(500):                                             # A has bumped the generation and is parsing
        if grade_rules.marks_gen("nba") > g0:
            break
        time.sleep(0.002)

    def b():
        try:
            grade_rules.revalidate("nba", g0)
            got["pl"] = grade_rules.marks("nba")["r-race"]["pl"]
        except BaseException as e:
            errs.append(e)
    t = threading.Thread(target=b, name="B", daemon=True)
    t.start()
    time.sleep(0.2)
    gate.set()
    end = time.monotonic() + 10                                      # one shared deadline for both joins
    a.join(max(0.0, end - time.monotonic()))
    t.join(max(0.0, end - time.monotonic()))
    assert not a.is_alive() and not t.is_alive(), "in-flight reload threads still running at the deadline"
    assert not errs, errs
    assert got["pl"] == 0.61                                         # B judged build2, never the old cache
    grade_rules._MARKS.clear()


def _swap_marks_after_first_read(monkeypatch, first, then):
    """grade_rules.marks returns `first` on its first call and `then` afterwards: a build landing mid-check."""
    n = [0]

    def fake(lg):
        n[0] += 1
        return first if n[0] == 1 else then
    monkeypatch.setattr(grade_rules, "marks", fake)
    return n


@pytest.mark.parametrize("fid", [True, False])
@pytest.mark.parametrize("v3", [{"gr": "A", "ln": "over", "mb": "mb-1", "pl": 0.66, "pp": 0.05}, None,
                                {"gr": "B", "ln": "under", "mb": "mb-1", "pl": 0.58, "pp": 0.05}],
                         ids=["letter_moved", "mark_removed", "side_flipped"])
def test_a_build_landing_mid_check_keeps_the_letter_the_price_was_judged_with(con, monkeypatch, fid, v3):   # TOCTOU
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    leg = legs["barnes"]
    rid = leg["record_id"]
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    _swap_marks_after_first_read(monkeypatch, {rid: dict(MARK)}, {rid: v3} if v3 else {})
    rec = picks.check(con, _item(leg, shown=_mkt(), grade="B", fid=fid), now=w.NOW)
    assert rec["basis"]["gr"] == "B" and rec["grade_shown"] == "B" and "grade_not_recorded" not in rec


def test_a_mark_appearing_mid_check_never_swaps_a_model_rows_letter(con, monkeypatch):   # TOCTOU (reverse)
    rid, f0 = w.world(con, [("ok", "BOS", 3, "under", 0.60)])["ok"]
    leg = {"platform": "underdog", "record_id": rid, "side": "under", "forecast_id": f0.forecast_id}
    from sports import board_view
    monkeypatch.setattr(board_view, "scout_models", lambda: ("sm-1", "mi-1", f0.model_version))   # a lettered fixture
    monkeypatch.setenv("SPORTS_MARKET_GRADE", "1")
    monkeypatch.setattr(grade_rules, "marks", lambda lg: {})
    f = store.get(con, leg["forecast_id"])
    shown = {"p_over": f.p_over, "p_under": f.p_under, "p_push": f.p_push}
    side = leg["side"]
    base = picks.check(con, _item(leg, basis=None, shown=shown), now=w.NOW)   # the model basis, no mark
    letter = picks.research_grade(f, side, "nba", None, rid)
    assert letter is not None                                        # a lettered model row
    _swap_marks_after_first_read(monkeypatch, {}, {rid: dict(MARK, gr="C", ln=side)})   # a letter unlike the model's
    rec = picks.check(con, _item(leg, basis=None, shown=shown, grade=letter), now=w.NOW)
    assert rec["displayed_source"] == base["displayed_source"] and rec["grade_shown"] == letter
    assert "grade_not_recorded" not in rec


def test_a_reload_that_raises_never_advances_the_generation(monkeypatch, tmp_path):   # review wf_ce240e15-4c0
    import pathlib
    RID_LAG[0] = "r-raise"
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    grade_rules.marks("nba")
    _marks_file(tmp_path, 0.61)
    g0 = grade_rules.marks_gen("nba")
    real = pathlib.Path.read_text

    def boom(self, *a, **k):
        if self.name == "grade_marks.json":
            raise RecursionError("test")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", boom)
    with pytest.raises(RecursionError):
        grade_rules.revalidate("nba", g0)
    assert grade_rules.marks_gen("nba") == g0 and not grade_rules._MARKS_LOCK.locked()
    monkeypatch.setattr(pathlib.Path, "read_text", real)
    assert grade_rules.revalidate("nba", g0)                         # the waiting check re-stats itself
    assert grade_rules.marks("nba")["r-raise"]["pl"] == 0.61
    grade_rules._MARKS.clear()


# ----------------------------------------------------------------------------------- review wf_4ab14450-6cd (sb-1i)
def test_a_check_starting_mid_reload_still_restats(monkeypatch, tmp_path):   # gen bumped BEFORE the stat (mutant M20)
    """Single-threaded, deterministic: a check that starts while a reload is between its stat and its store (run inside
    json.loads, which _read_marks calls after the stat) must still re-stat when its page is refused."""
    import json as _json
    import os as _os
    import time as _time
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()

    def put(pl, bump):
        p = tmp_path / "nba" / "grade_marks.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_json.dumps({"marks": {"r-ord": {"gr": "B", "ln": "over", "mb": "mb-1", "pl": pl, "pp": 0.0}}}),
                     encoding="utf-8")
        t = _time.time() + bump
        _os.utime(p, (t, t))
    put(0.58, 0)
    grade_rules.marks("nba")                                         # build1 cached
    put(0.60, 1)                                                     # build2: the reload below stats this mtime
    real, seen = _json.loads, {}

    def loads(s, *a, **k):                                           # after the reload's stat, before its store
        if "gen0" not in seen and "r-ord" in s:
            put(0.61, 2)                                             # build3 lands; a check of its page starts now
            seen["gen0"] = grade_rules.marks_gen("nba")
        return real(s, *a, **k)
    monkeypatch.setattr(_json, "loads", loads)
    grade_rules.revalidate("nba", grade_rules.marks_gen("nba"))     # an earlier refusal's reload (stats build2)
    monkeypatch.setattr(_json, "loads", real)
    assert grade_rules.marks("nba")["r-ord"]["pl"] == 0.60
    grade_rules.revalidate("nba", seen["gen0"])                      # the build3 page was refused: it must re-stat
    assert grade_rules.marks("nba")["r-ord"]["pl"] == 0.61
    grade_rules._MARKS.clear()


def test_an_expired_cache_is_reloaded_once_by_concurrent_callers(monkeypatch, tmp_path):   # marks() lock (mutant M21)
    import json as _json
    import time as _time
    from sports.tests.bounded_threads import wave
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    grade_rules._MARKS.clear()
    _marks_file(tmp_path, 0.58)
    n = _count_stats(monkeypatch)
    real = _json.loads

    def slow(s, *a, **k):                                            # widen the parse so unlocked callers would overlap
        if "r-lag" in s or "marks" in s:
            _time.sleep(0.2)
        return real(s, *a, **k)
    monkeypatch.setattr(_json, "loads", slow)
    out = wave(lambda i: grade_rules.marks("nba"), 32, deadline_s=60)   # no cache at all: every caller needs a load
    assert n == {"stat": 1, "read": 1}, n
    assert all(o is out[0] for o in out)
    grade_rules._MARKS.clear()


def test_a_book_price_page_equal_to_the_model_chance_is_still_refused_when_the_basis_is_gone(con, monkeypatch):   # M29
    """The page named the book price (basis mb-1) but the row is no longer market-graded; the shown numbers happen to
    equal the model chance, so only the basis check can refuse it (otherwise recorded as a model pick it never was)."""
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    monkeypatch.delenv("SPORTS_MARKET_GRADE")
    item = _item(legs["barnes"], shown={"p_over": 0.56, "p_under": 0.44, "p_push": 0.0}, grade="B")   # = model chance
    with pytest.raises(picks.Refused) as e:
        picks.check(con, item, now=w.NOW)
    assert e.value.code == "display_mismatch" and "refresh" in e.value.text
    rec = picks.check(con, dict(item, basis=None), now=w.NOW)        # the same page as a model page: main's answer
    assert rec["displayed_source"] != "mb-1"


def test_an_mb1_record_never_carries_the_forecast_calibration_block(con, monkeypatch):
    legs, _ = _pool_marks(con, monkeypatch, MARK)
    monkeypatch.setattr(picks, "cal_quote", lambda *a: {"v": "cal-mi-1:test", "mode": "shrink", "raw": 0.56,
                                                         "po": 0.55, "pu": 0.45, "pp": 0.0})
    rec = picks.check(con, _item(legs["barnes"], shown=_mkt(), grade="B"), now=w.NOW)
    assert rec["displayed_source"] == "mb-1" and "calibration" not in rec
