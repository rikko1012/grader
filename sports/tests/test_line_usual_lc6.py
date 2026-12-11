"""lc-6 (owner 2026-11-30, NBA / NFL; sports/line_vs_usual.py): line categories (two-sided standard / Over-only / Under-only /
unverified) for every closing and current line, a usual line from verified SAME-category priors only, side availability of
old closings established from their OWN stored offer revisions (appended, never inferred from the old filter), closing
comparisons that need the same category at grade and close plus a settlement-compatibility check, and the settlement-
correction robustness checks (interrupted passes, restart / resume, duplicate corrections, cache invalidation, exactly-once
consumers). Weight 0 throughout: nothing here reaches a side, chance, letter, stake, settlement, record, forecast id or model
tag."""
import sqlite3
import time
import types

import pytest

from sports import config, line_usual, line_vs_usual as lvu, settlement, store
from sports.contracts import Settlement, SideQuote
from sports.tests import helpers as h
from sports.tests.test_line_vs_usual import (BRUNSON, CMP_EV, KAT, NOW, S2, TONIGHT, _cmp_world, _elig_ok, _seed_prior, _t)

T2, O, U, UV = lvu.TWO_SIDED, lvu.ONE_OVER, lvu.ONE_UNDER, lvu.UNVERIFIED


# ------------------------------------------------------------------------------------------------ the category rule
def test_line_category_from_one_stored_record():
    c = lvu.line_category
    assert c("prizepicks", "standard", "over,under", NOW) == (T2, None)
    assert c("prizepicks", "standard", "over", NOW) == (O, None)          # PrizePicks lists its own sides (no suspension)
    assert c("prizepicks", "standard", "under", NOW) == (U, None)
    assert c("prizepicks", "standard", "", NOW) == (UV, "no_side_offered")
    assert c("prizepicks", "standard", None, NOW) == (UV, "sides_not_recorded")     # pre-lc-4 NULL: never assumed
    assert c("underdog", "balanced", None, NOW) == (UV, "sides_not_recorded")       # ... on either platform
    assert c("underdog", "one_sided", "over", NOW) == (O, None)
    assert c("underdog", "one_sided", "", NOW) == (UV, "one_sided_side_not_offered")
    # 'balanced' + one side offered: a suspension or a one-listed line stored before the adapter rule - ambiguous WHENEVER
    # it was stored (the record names no adapter version; the rule's deploy time is not recorded: no time inference)
    assert c("underdog", "balanced", "over", "2026-11-01T00:00:00Z") == (UV, "single_side_listing_unknown")
    assert c("underdog", "balanced", "over", "2026-11-28T00:00:00Z") == (UV, "single_side_listing_unknown")
    assert c("underdog", "balanced", "", "2026-11-28T00:00:00Z") == (UV, "no_side_offered")
    assert c("underdog", "balanced", "over,under", "2026-11-01T00:00:00Z") == (T2, None)
    assert c("prizepicks", "goblin", "over", NOW) == (UV, "not_a_pickem_line")
    q = {"variant": "standard", "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": False}]}
    assert lvu.quote_category("prizepicks", q, NOW) == (O, None)
    assert lvu.quote_category("prizepicks", {"variant": "standard"}, NOW) == (UV, "sides_not_recorded")


# ------------------------------------------------------------------------- side availability backfill (own revisions)
def _old_store(con):
    """Five read games whose closings are rewritten as a pre-lc-4 store wrote them (sides_available NULL), newest last:
    PrizePicks two-sided, PrizePicks Over-only, an early Underdog 'balanced' line offering one side at its close but
    both at an earlier revision of the same line, one offering one side only, and a closing whose revision is gone."""
    specs = [("pp:two", "prizepicks", "standard", [(-5, True, True)]),
             ("pp:over", "prizepicks", "standard", [(-5, True, False)]),
             ("ud:early", "underdog", "balanced", [(-10, True, True), (-3, True, False)]),
             ("ud:single", "underdog", "balanced", [(-3, True, False)]),
             ("pp:gone", "prizepicks", "standard", [(-5, True, True)])]
    for i, (oid, plat, var, revs) in enumerate(specs):
        st = _t("2026-11-01T23:00:00Z", 24 * i)
        eid = f"nba:espn:s{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
        for hb, ov, un in revs:
            store.put(con, h.offer(oid=oid, platform=plat, variant=var, line=21.5, event_id=eid, observed_at=_t(st, hb),
                                   sides=(SideQuote("over", ov), SideQuote("under", un))))
    con.commit()
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 5
    lc = lvu.connect()
    rows = [dict(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")]
    lc.close()
    lvu.db_path().unlink()
    lc = lvu.connect()
    with lc:
        for r in rows:
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       tuple(r[k] for k in ("league", "platform", "offer_id", "player_id", "stat", "scope", "variant",
                                            "event_id", "start", "line", "known_at")) +
                       (99 if r["offer_id"] == "pp:gone" else r["revision"], r["filled_at"]))
    return lc


def test_backfill_establishes_each_closing_from_its_own_revision_newest_first_and_resumes(monkeypatch):
    con = store.connect()
    lc = _old_store(con)
    frozen = [tuple(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")]
    real, calls = lvu._evidence_of, []

    def flaky(scon, r):
        calls.append(r["offer_id"])
        if len(calls) == 3:
            raise sqlite3.OperationalError("interrupted")        # the progress handler's deadline, inside a row's reads
        return real(scon, r)
    monkeypatch.setattr(lvu, "_evidence_of", flaky)
    r1 = lvu.sides_backfill(con, lc, "nba", NOW, time.time() + 60, page=2)
    assert r1["stopped"] and r1["read"] == 2 and not r1["back_done"]
    cur = lvu._cursor(lc, "nba", "sides_back")
    assert cur[0] == _t("2026-11-01T23:00:00Z", 72) and not cur[2]   # stopped after the 2nd newest: never past an unread row
    r2 = lvu.sides_backfill(con, lc, "nba", NOW, time.time() + 60, page=2)
    assert r2["back_done"] and r2["read"] == 3
    got = {r["offer_id"]: dict(r) for r in lc.execute("SELECT * FROM closings_sides ORDER BY id")}
    order = [r["offer_id"] for r in lc.execute("SELECT offer_id FROM closings_sides ORDER BY id")]
    assert order == ["pp:gone", "ud:single", "ud:early", "pp:over", "pp:two"]      # newest game first, each once
    assert calls == ["pp:gone", "ud:single", "ud:early", "ud:early", "pp:over", "pp:two"]   # the interrupted row re-read
    assert (got["pp:two"]["category"], got["pp:two"]["sides"], got["pp:two"]["evidence_field"]) == (T2, "over,under", "sides")
    assert (got["pp:over"]["category"], got["pp:over"]["sides"]) == (O, "over")
    e = got["ud:early"]
    assert (e["category"], e["sides"], e["evidence_field"], e["evidence_revision"]) == \
        (T2, "over,under", "sides@earlier_revision_same_line", 1)
    assert (got["ud:single"]["category"], got["ud:single"]["reason"]) == (UV, "single_side_listing_unknown")
    assert (got["pp:gone"]["category"], got["pp:gone"]["reason"], got["pp:gone"]["evidence_rid"]) == \
        (UV, "revision_not_found", None)
    assert all(got[k]["evidence_rid"] for k in ("pp:two", "pp:over", "ud:early", "ud:single"))
    assert [tuple(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")] == frozen       # never changed
    n = lc.execute("SELECT COUNT(*) FROM closings_sides").fetchone()[0]
    assert lvu.sides_backfill(con, lc, "nba", NOW, time.time() + 60)["read"] == 0 and \
        lc.execute("SELECT COUNT(*) FROM closings_sides").fetchone()[0] == n
    s = lvu.sides_summary(lc, "nba")
    assert s["by_platform"] == {"prizepicks": {T2: 1, O: 1, UV: 1}, "underdog": {T2: 1, UV: 1}}
    assert s["unverified_reasons"] == {"prizepicks": {"revision_not_found": 1},
                                       "underdog": {"single_side_listing_unknown": 1}} and s["backfill"]["back_done"]
    # a row stored later with its sides not established is covered by the forward cursor
    with lc:
        lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
                   "known_at, revision, filled_at, sides_available) SELECT league, platform, offer_id, player_id, stat, scope, "
                   "variant, 'nba:espn:late', start, line, known_at, revision, filled_at, NULL FROM closings WHERE offer_id = "
                   "'pp:over'")
    r3 = lvu.sides_backfill(con, lc, "nba", NOW, time.time() + 60)
    assert r3["read"] == 1 and r3["verified"] == 1
    lc.close()
    con.close()


def test_fill_runs_the_backfill_inside_its_budget_and_the_admin_route_shows_it():
    con = store.connect()
    lc = _old_store(con)
    r = lvu.fill("nba", now=_t(NOW, 1), scon=con, lcon=lc)
    assert r["sides"]["back_done"] and r["sides"]["read"] == 5
    lc.close()
    c = lvu.admin_summary(days=36500)["usual_line"]["closings"]["nba"]["line_category"]
    assert c["source"] == {"evidence": 5} and c["backfill"]["back_done"]
    con.close()


# ----------------------------------------------------------------------- the usual line: verified same category only
def _key_priors(lc, pid, stat, scope, platform, specs, base="2026-11-05T23:00:00Z", tag="x"):
    """closings rows written directly: specs = [(line, variant, sides_available)], one game each (el-1 eligible)."""
    evs = []
    with lc:
        for i, (ln, var, sa) in enumerate(specs):
            st = _t(base, 24 * i)
            eid = f"nba:espn:{tag}{i}"
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES ('nba',?,?,?,?,?,?,?,?,?,?,1,?,?)",
                       (platform, f"{platform[:2]}:{tag}{i}", pid, stat, scope, var, eid, st, ln, _t(st, -2), NOW, sa))
            evs.append((eid, st))
        _elig_ok(lc, evs)


def _board(rows):
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY, BRUNSON: h.NY}, {h.NY: {KAT, BRUNSON}}, {}, {}, {},
                      lambda x: x).load(rows)
    out = p.player(KAT, []) + p.player(BRUNSON, [])
    return p, out, p.finish()


ONE_OVER_Q = [{"side": "over", "offered": True}, {"side": "under", "offered": False}]


def test_measured_before_after_on_a_mixed_fixture():
    """The local measurement the owner asked for (the live numbers are the same fields on the deployed admin route,
    coverage.<sport>.latest.lc6): four lines the lc-4 rule called moved - one verified moved, two that moved only by
    mixing categories (an Over-only 1.5 period line against two-sided 5.5 priors, as the Underdog NFL period lines; a
    two-sided line whose lc-4 mean was pulled down by Over-only priors), one that moved only through closings whose sides
    are not established."""
    lc = lvu.connect()
    _key_priors(lc, KAT, "points", "full_game", "prizepicks", [(20.5, "standard", "over,under")] * 4, tag="a")
    _key_priors(lc, KAT, "rebounds", "q1", "underdog", [(5.5, "balanced", "over,under")] * 4, tag="b")
    _key_priors(lc, BRUNSON, "points", "full_game", "prizepicks", [(24.0, "standard", None)] * 4, tag="c")
    _key_priors(lc, BRUNSON, "assists", "full_game", "prizepicks",
                [(6.5, "standard", "over,under")] * 3 + [(1.5, "standard", "over")] * 2, tag="d")
    lc.close()
    q = lambda plat, var, line, sides=S2: {"platform": plat, "variant": var, "sides": sides, "line": line,   # noqa: E731
                                           "forecast_id": None}
    rows = {"a": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [q("prizepicks", "standard", 26.5)]},
            "b": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "rebounds", "scope": "q1",
                  "quotes": [q("underdog", "one_sided", 1.5, ONE_OVER_Q)]},
            "c": {"event_id": "nba:espn:tonight", "player_id": BRUNSON, "stat": "points", "scope": "full_game",
                  "quotes": [q("prizepicks", "standard", 30.5)]},
            "d": {"event_id": "nba:espn:tonight", "player_id": BRUNSON, "stat": "assists", "scope": "full_game",
                  "quotes": [q("prizepicks", "standard", 6.5)]}}
    p, out, fin = _board(rows)
    assert [(e["stat"], e["b"]["dir"]) for e in out] == [("points", "above")]     # the card: verified moves only
    pp, ud = fin["coverage"]["lc6"]["by_platform"]["prizepicks"], fin["coverage"]["lc6"]["by_platform"]["underdog"]
    assert pp["legacy_lc4"]["moved"] == 3 and ud["legacy_lc4"]["moved"] == 1
    assert pp["legacy_lc4"]["moved_by_outcome"] == {"verified_moved_same_dir": 1, "depended_on_unverified_priors": 1,
                                                    "depended_on_category_mixing": 1, "current_line_unverified": 0}
    assert ud["legacy_lc4"]["moved_by_outcome"]["depended_on_category_mixing"] == 1
    assert pp["verified"] == {"lines": 2, "moved": 1} and pp["uncertain"] == {"lines": 1, "moved": 1}
    assert ud["verified"] == {"lines": 0, "moved": 0} and ud["by_category"] == {O: 1}
    assert pp["prior_excluded"] == {"unverified_sides": 4, "category_mismatch": 2}
    assert ud["prior_excluded"] == {"category_mismatch": 4}
    sc = fin["coverage"]["lc6"]["by_platform_scope"]
    assert sc["underdog|q1"]["legacy_lc4"]["moved"] == 1 and sc["underdog|q1"]["verified"]["moved"] == 0
    assert fin["moved"] == 1 and fin["coverage"]["without_usual"]["no_history_source"] == 2   # b (no Over-only priors), c


def test_a_line_that_loses_its_usual_line_gets_a_withdrawn_row_and_admin_counts_it_apart():
    lc = lvu.connect()
    _key_priors(lc, KAT, "points", "full_game", "prizepicks", [(20.5, "standard", "over,under")] * 3, tag="w")
    lc.close()
    rows = {"a": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [{"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 26.5, "forecast_id": None}]}}
    _, out, fin = _board(rows)
    assert out and fin["side_rows"] == 1
    lc = lvu.connect()                                               # a correction voids one of the three prior games
    with lc:
        lc.execute("INSERT INTO closings_elig (rule, league, event_id, platform, offer_id, eligible, reason, checked_at) "
                   "VALUES (?, 'nba', 'nba:espn:w0', 'prizepicks', 'pr:w0', 0, 'void_settlement', ?)", (lvu.ELIG_RULE, NOW))
    lc.close()
    _, out, fin = _board(rows)
    assert out == [] and fin["side_rows"] == 1                       # the card shows no block; one withdrawn row
    _, _, fin = _board(rows)
    assert fin["side_rows"] == 0                                     # written once
    lc = lvu.connect(read_only=True)
    last = dict(lc.execute("SELECT * FROM side ORDER BY id DESC LIMIT 1").fetchone())
    lc.close()
    assert (last["usual"], last["n"], last["dir"], last["line_category"]) == (None, None, None, T2)
    u = lvu.admin_summary(days=36500)["usual_line"]["sports"]["nba"]
    assert (u["lines"], u["moved"], u["withdrawn"]) == (0, 0, 1)


# ----------------------------------------------------------------- closing comparison: same category at grade and close
def test_comparison_needs_the_same_verified_category_and_reports_uncertain_units_apart():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z"), ("pp:b", 25.5, "2026-11-20T22:30:00Z", "standard", "over"),
                         ("pp:c", 31.5, "2026-11-20T22:30:00Z", "standard", None)],
               side=[(26.5, NOW, "over", "pp:a"), (24.5, NOW, "over", "pp:b"), (30.5, NOW, "over", "pp:c")])
    lc = lvu.connect()
    assert lvu.compare_done(lc, "nba", "2026-11-21T06:00:00Z") == 1
    got = {r["line"]: dict(r) for r in lc.execute("SELECT * FROM closing_cmp")}
    lc.close()
    a, b, c = got[26.5], got[24.5], got[30.5]
    assert (a["status"], a["grade_category"], a["close_category"], a["toward_side"]) == ("available", T2, T2, 1.0)
    # two-sided at grade, Over-only at close: a category change, never a line move (its movement stays on the row only)
    assert (b["status"], b["reason"], b["detail"], b["movement"]) == ("excluded", "category_changed", f"{T2} -> {O}", 1.0)
    assert (c["status"], c["reason"], c["detail"], c["close_category"]) == ("excluded", "sides_unverified", "close", UV)
    d = lvu.admin_summary(days=36500)["closing_comparison"]["sports"]["nba"]
    assert d["available"] == 1 and d["toward_side"]["n"] == 1                       # the verified headline
    assert d["excluded"]["category_changed"] == 1 and d["excluded"]["sides_unverified"] == 1
    assert d["excluded_no_original_side"] == 0
    assert d["verified_comparisons"]["units"] == 1
    assert d["uncertain_historical"]["units"] == 1 and d["uncertain_historical"]["toward_side"]["mean"] == 1.0
    assert d["category_changed_detail"] == {f"{T2} -> {O}": 1}


def test_a_graded_quote_without_recorded_sides_is_read_from_its_own_stored_revision():
    from sports.tests.test_line_usual_lc4 import _cmp_game
    con = store.connect()
    eid, st = _cmp_game(con)                                         # its side rows carry no sides_available
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    r = dict(lc.execute("SELECT * FROM closing_cmp WHERE offer_id = 'pp:b'").fetchone())
    assert (r["status"], r["grade_category"], r["close_category"]) == ("available", T2, T2)
    import json
    assert json.loads(r["category_detail"])["grade"]["source"] == "offer_revision"
    lc.close()
    con.close()


def test_el1_exclusion_and_category_exclusion_stay_apart_when_el1_flips_back():
    """re_exclude recomputes el-1 only: a category exclusion is never undone by an el-1 change (and never counted as
    'no original side')."""
    _cmp_world(closings=[("pp:b", 25.5, "2026-11-20T22:30:00Z", "standard", "over")], side=[(24.5, NOW, "over", "pp:b")])
    lc = lvu.connect()
    lvu.compare_done(lc, "nba", "2026-11-21T06:00:00Z")
    with lc:
        lvu._append_elig(lc, [(lvu.ELIG_RULE, "nba", CMP_EV, "prizepicks", "pp:b", 0, "void_settlement", "final", None, None,
                               NOW)])
        lvu._append_elig(lc, [(lvu.ELIG_RULE, "nba", CMP_EV, "prizepicks", "pp:b", 1, None, "final", None, None, NOW)])
    ex = [(r["excluded"], r["reason"]) for r in lc.execute("SELECT * FROM cmp_excl ORDER BY id")]
    lc.close()
    assert ex == [(1, "void_settlement"), (0, None)]
    d = lvu.admin_summary(days=36500)["closing_comparison"]["sports"]["nba"]
    assert d["excluded"]["category_changed"] == 1 and d["excluded"]["void_settlement"] == 0 and d["available"] == 0


# ------------------------------------------------------------------------------- settlement compatibility check
def test_settlement_check_names_identity_and_status_problems():
    u = {"player_id": BRUNSON, "stat": "points", "event": "e1", "closing": 24.5}
    ok = {"player_id": BRUNSON, "stat": "points", "event_id": "e1", "status": "win", "line": 24.5}
    assert lvu.settlement_check(ok, u) == "compatible"
    assert lvu.settlement_check(dict(ok, line=25.5), u) == "compatible_other_line"
    assert lvu.settlement_check(dict(ok, player_id=KAT), u) == "player_mismatch"
    assert lvu.settlement_check(dict(ok, stat="assists"), u) == "stat_mismatch"
    assert lvu.settlement_check(dict(ok, event_id="e2"), u) == "event_mismatch"
    assert lvu.settlement_check(dict(ok, status="unresolved"), u) == "not_settled"
    assert lvu.settlement_check(dict(ok, status="void"), u) == "compatible"          # void handled by el-1 as before
    assert lvu.settlement_check(None, u) == "no_settlement"


# ------------------------------------------------------------------------- settlement corrections: robustness (a)-(e)
def _s(oid, side, status, value, at, eid, rule="test", line=24.5):
    outcome = None if value is None else ("over" if value > line else "under" if value < line else "push")
    return Settlement(settlement_id=f"s-{oid}-{side}-{status}-{value}-{rule}", platform="prizepicks", offer_id=oid, side=side,
                      line=line, event_id=eid, player_id=BRUNSON, stat="points", status=status, outcome=outcome,
                      source_value=value, source="espn", source_ref=None, rule_version=rule, settled_at=at, observed_at=at,
                      known_at=at)


def _units_world(con, n=3):
    """n read games, each with one PrizePicks Brunson points line graded Over at 24.5 (a side row before the start), its
    closing, a box score and a winning Over settlement."""
    games = []
    for i in range(n):
        st = _t("2026-11-10T23:00:00Z", 24 * i)
        eid, oid = f"nba:espn:u{i}", f"pp:u{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
        store.put(con, h.offer(oid=oid, line=24.5, event_id=eid, player_id=BRUNSON, observed_at=_t(st, -3)))
        store.put(con, h.stat(pid=BRUNSON, part="pts", value=27.0, observed_at=_t(st, 3), eid=eid))
        settlement.record(con, [_s(oid, s, "win" if s == "over" else "loss", 27.0, _t(st, 4), eid) for s in ("over", "under")])
        games.append((eid, st, oid))
    con.commit()
    for eid, st, oid in games:
        k = (BRUNSON, "points", "full_game", "prizepicks", eid, 24.5)
        lvu.write_side("nba", [(k, line_usual.block(24.5, {"usual": 19.5, "n": 4}, []))], {eid: ("rid", h.event(eid=eid, start=st), {})},
                       _t(st, -6), {k: (f"f-{oid}", "sm-1", "over")},
                       {k: {"offer_id": oid, "offer_revision": 1, "offer_observed_at": _t(st, -6), "variant": "standard",
                            "sides_available": "over,under"}})
    return games


CORR_AT = _t(NOW, 24)


def _correct(con, games):
    """The corrections, stored 10+ days after the games: u0 void, u1 a new box value (Over loses), u2 a new revision whose
    result is IDENTICAL (a rule_version bump: a duplicate correction)."""
    (e0, _, o0), (e1, _, o1), (e2, _, o2) = games
    settlement.record(con, [_s(o0, s, "void", None, CORR_AT, e0) for s in ("over", "under")])
    settlement.record(con, [_s(o1, "over", "loss", 20.0, CORR_AT, e1), _s(o1, "under", "win", 20.0, CORR_AT, e1)])
    settlement.record(con, [_s(o2, "over", "win", 27.0, CORR_AT, e2, rule="test-2"),
                            _s(o2, "under", "loss", 27.0, CORR_AT, e2, rule="test-2")])
    con.commit()


def _outputs(lc):
    q = lambda sql: sorted(tuple(r) for r in lc.execute(sql))     # noqa: E731
    return {"elig": q("SELECT event_id, platform, offer_id, eligible, reason FROM closings_elig"),
            "excl": q("SELECT side_id, excluded, reason FROM cmp_excl"),
            "res": q("SELECT side_id, settlement_status, source_value, outcome_at_grade, status_at_grade, settlement_check, "
                     "settlement_revision FROM cmp_result"),
            "cmp": q("SELECT side_id, rule, status, reason FROM closing_cmp")}


def _scenario(monkeypatch, tmp_path, name, interrupt=None):
    """One isolated world (its own data dir): read + compare, then the corrections, then reconciliation passes of one
    revision per page. interrupt: None, 'exception' (the 2nd re-check raises the SQLite interrupt after its el-1 rows were
    committed), or 'deadline' (the pass's deadline passes after the 1st re-check). After an interruption the connections
    are closed and the next passes run on fresh ones (a restarted process: only the persisted cursors carry over)."""
    d = tmp_path / name
    d.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", d)
    con = store.connect()
    games = _units_world(con)
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["compared"] == 3
    _correct(con, games)
    now = _t(NOW, 25)
    info = {}
    if interrupt == "exception":
        real, n = lvu.record_results, []

        def flaky(*a, **k):
            n.append(1)
            if len(n) == 2:
                raise sqlite3.OperationalError("interrupted")
            return real(*a, **k)
        monkeypatch.setattr(lvu, "record_results", flaky)
        with pytest.raises(sqlite3.OperationalError):
            lvu.reconcile(con, lc, "nba", now, page=1, pages=50)
        monkeypatch.setattr(lvu, "record_results", real)
        info["cursor"] = lvu._cursor(lc, "nba", "recon_settlement")
    elif interrupt == "deadline":
        clock = {"t": time.time()}
        real_checked = lvu.checked

        def tick(*a, **k):
            out = real_checked(*a, **k)
            clock["t"] += 3600.0                                 # the slice is over after this re-check
            return out
        monkeypatch.setattr(lvu, "checked", tick)
        monkeypatch.setattr(lvu, "time", types.SimpleNamespace(time=lambda: clock["t"]))
        r = lvu.reconcile(con, lc, "nba", now, deadline=clock["t"] + 1, page=1, pages=50)
        monkeypatch.setattr(lvu, "time", time)
        monkeypatch.setattr(lvu, "checked", real_checked)
        assert r["stopped"] == "deadline" and r["checked"] == 1
        info["cursor"] = lvu._cursor(lc, "nba", "recon_settlement")
    if interrupt:                                                    # restart: fresh connections, persisted cursors only
        lc.close()
        con.close()
        con, lc = store.connect(), lvu.connect()
    for _ in range(4):
        r = lvu.reconcile(con, lc, "nba", now, page=1, pages=50)
    assert r["checked"] == 0 and r["caught_up"] == {"settlement": True, "stat": True}
    info["checks"] = sorted(tuple(x) for x in lc.execute("SELECT event_id, trigger, COUNT(*) FROM elig_recon WHERE trigger "
                                                         "IN ('settlement', 'stat') GROUP BY event_id, trigger"))
    info["games"] = games
    out = _outputs(lc)
    lc.close()
    con.close()
    return out, info


@pytest.mark.parametrize("interrupt", ["exception", "deadline"])
def test_interrupted_reconcile_never_passes_an_unchecked_revision_and_resumes_to_the_same_result(monkeypatch, tmp_path,
                                                                                                interrupt):
    """(a) + (b): a pass stopped mid-page (an exception inside a re-check after its el-1 rows were committed, or the
    deadline) leaves the cursor before the first revision whose game was not fully re-checked; a restarted process (fresh
    connections, persisted cursors only) finishes the work and every table ends EXACTLY as after an uninterrupted run -
    nothing appended twice, nothing lost."""
    want, _ = _scenario(monkeypatch, tmp_path, "straight")
    got, info = _scenario(monkeypatch, tmp_path, interrupt, interrupt)
    assert got == want
    (e0, _, _), (e1, _, _), _ = info["games"]
    con = store.connect()
    first_e1 = con.execute("SELECT MIN(rid) FROM records WHERE kind = 'settlement' AND event_id = ? AND known_at = ?",
                           (e1, CORR_AT)).fetchone()[0]
    con.close()
    assert info["cursor"][1] < first_e1                              # never past the unchecked game's revision
    # each corrected game re-checked once by the settlement cursor (the interrupted check was not logged, so it ran again)
    assert [c for c in info["checks"] if c[1] == "settlement"] == [(f"nba:espn:u{i}", "settlement", 1) for i in range(3)]


def test_duplicate_corrections_are_appended_once(monkeypatch, tmp_path):
    """(c): the same corrected revision seen twice (a second re-check of a game, a stat revision of the same game) and a
    new revision with identical content (rule_version bump) append nothing; result_corrected counts real changes only."""
    out, _ = _scenario(monkeypatch, tmp_path, "dup")
    con, lc = store.connect(), lvu.connect()
    side = {r["event"]: r["side_id"] for r in lc.execute("SELECT side_id, event FROM closing_cmp WHERE rule = ?",
                                                         (lvu.CMP_RULE,))}
    per = {e: lc.execute("SELECT COUNT(*) FROM cmp_result WHERE side_id = ?", (s,)).fetchone()[0] for e, s in side.items()}
    assert per == {"nba:espn:u0": 2, "nba:espn:u1": 2, "nba:espn:u2": 1}      # u2's revision 2 has the same content
    before = _outputs(lc)
    for eid in side:                                                  # the same revisions seen again
        lvu.checked(con, lc, "nba", eid, _t(NOW, 26), "settlement")
    store.put(con, h.stat(pid=KAT, part="pts", value=3.0, observed_at=_t(NOW, 26), eid="nba:espn:u0"))
    con.commit()
    r = lvu.reconcile(con, lc, "nba", _t(NOW, 27))
    assert r["checked"] == 1 and r["corrections"] == 0
    assert _outputs(lc) == before
    lc.close()
    con.close()
    rc = lvu.admin_summary(days=36500)["closing_comparison"]["results"]["nba"]
    assert rc["result_corrected"] == 2 and rc["with_settlement"] == 3


class _Req:
    def __init__(self, **q):
        self.query = q


def test_admin_cache_shows_a_correction_on_the_next_read_and_the_board_on_its_next_pass(monkeypatch):
    """(d): the admin report (cached 300 s) carries the store's correction generation in its key, so the read after a
    correction is fresh without waiting for the TTL; a repeat read with nothing new is the cached object. The board's
    usual line (prior closings through el-1) reflects a correction on its next pass: a side row is appended, the earlier
    one stays."""
    from sports import api_line_usual, web
    from datetime import datetime, timezone
    class FixtureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = datetime.fromisoformat(_t(NOW, 27).replace("Z", "+00:00"))
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)
    # The cache test's November fixtures must not age out of its 30-day window as CI's date advances.
    monkeypatch.setattr(lvu, "datetime", FixtureClock)
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(web, "_FLIGHTS", {})
    con = store.connect()
    games = _units_world(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    a1 = api_line_usual.admin(_Req())[1]
    assert api_line_usual.admin(_Req())[1] is a1                     # cached
    assert a1["closing_comparison"]["results"]["nba"]["result_corrected"] == 0
    _correct(con, games)
    lvu.reconcile(con, lc, "nba", _t(NOW, 25))
    a2 = api_line_usual.admin(_Req())[1]
    assert a2 is not a1 and a2["closing_comparison"]["results"]["nba"]["result_corrected"] == 2
    assert [k for k in web._CACHE if k[0] == "admin_line_usual"] == [("admin_line_usual", 50, 30, None, lvu.generation())]
    assert a2["closing_comparison"]["sports"]["nba"]["excluded"]["void_settlement"] == 1
    lc.close()
    con.close()


def test_board_usual_line_reflects_a_void_correction_of_a_prior_game_on_its_next_pass():
    con = store.connect()
    evs = _seed_prior(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    rows = {"a": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [{"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 26.5, "forecast_id": None}]}}
    _, out, _ = _board(rows)
    assert out[0]["b"]["n"] == 4
    eid0 = evs[0][0]
    settlement.record(con, [Settlement(settlement_id=f"v-{s}", platform="prizepicks", offer_id="pp:0", side=s, line=20.5,
                                       event_id=eid0, player_id=KAT, stat="points", status="void", outcome=None,
                                       source_value=None, source="espn", source_ref=None, rule_version="test",
                                       settled_at=CORR_AT, observed_at=CORR_AT, known_at=CORR_AT) for s in ("over", "under")])
    con.commit()
    r = lvu.reconcile(con, lc, "nba", _t(NOW, 25))
    assert r["appended"]["closings_elig"] == 1
    _, out, fin = _board(rows)
    assert out[0]["b"]["n"] == 3 and fin["side_rows"] == 1 and fin["coverage"]["prior_excluded"]["void_settlement"] == 1
    ns = [x[0] for x in lc.execute("SELECT n FROM side ORDER BY id")]
    assert ns == [4, 3]                                              # appended; the earlier row stays
    lc.close()
    con.close()


def test_every_consumer_counts_a_corrected_unit_once_and_keeps_its_earlier_revisions(monkeypatch, tmp_path):
    """(e): after the corrections - closing_summary (the admin comparison) counts each unit once by its effective state;
    result_counts and cmp_units read the LATEST result (earlier rows in result_history); elig_counts counts the void line
    once; the board's el-1 filter reads the latest row per key. (The model / shadow scorecards' exactly-once rule for a
    corrected settlement is sports/model/learning.py, frozen here; it is covered by sports/tests/test_settlepost_1120.py.)"""
    _scenario(monkeypatch, tmp_path, "consumers")
    lc = lvu.connect(read_only=True)
    units = {u["event"]: u for u in lvu.cmp_units(lc, "2026-01-01T00:00:00Z", limit=100)}
    el = lvu.elig_counts(lc, "nba")
    flt = lvu.eligible_filter(lvu._latest_elig(lc, "nba"))
    lc.close()
    assert len(units) == 3
    u0, u1, u2 = units["nba:espn:u0"], units["nba:espn:u1"], units["nba:espn:u2"]
    assert (u0["result"]["settlement_status"], u0["effective_status"], u0["effective_reason"]) == ("void", "excluded",
                                                                                                  "void_settlement")
    assert [x["settlement_status"] for x in u0["result_history"]] == ["win"]
    assert (u1["result"]["status_at_grade"], u1["result"]["source_value"]) == ("loss", 20.0)
    assert [x["status_at_grade"] for x in u1["result_history"]] == ["win"]
    assert u2["result_history"] == [] and u2["result"]["settlement_revision"] == 1
    assert el["lines_excluded"] == {"void_settlement": 1}
    assert flt({"event": "nba:espn:u0", "start": _t("2026-11-10T23:00:00Z", 0), "platform": "prizepicks",
                "offer_id": "pp:u0"}) == "void_settlement"
    d = lvu.admin_summary(days=36500)["closing_comparison"]["sports"]["nba"]
    assert d["available"] + sum(d["excluded"].values()) + sum(d["unavailable"].values()) == 3   # each unit once
    assert d["available"] == 2 and d["excluded"]["void_settlement"] == 1


def test_an_existing_lc2_store_is_recompared_under_lc6_once_bounded_and_its_lc2_rows_stay(monkeypatch, tmp_path):
    """Upgrade path (a store the deployed lc-2 build wrote): its lc-2 closing_cmp / cmp_result / cmp_excl rows of the same
    side ids stay exactly as written and are reported apart (older_rules); lc-6 compares every read game again under its
    own tag, at most max_events games per pass (newest first), each unit once; every consumer (closing_summary, the results
    counts, cmp_units) counts each unit ONCE, by its lc-6 rows only."""
    d = tmp_path / "upgrade"
    d.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", d)
    con = store.connect()
    games = _units_world(con)
    lc = lvu.connect()
    monkeypatch.setattr(lvu, "CMP_RULE", "lc-2")
    monkeypatch.setattr(lvu, "CMP_OLD_RULES", ("lc-1",))
    assert lvu.fill("nba", now=NOW, scon=con, lcon=lc)["compared"] == 3
    _correct(con, games)
    lvu.reconcile(con, lc, "nba", _t(NOW, 25))
    q = lambda t: sorted(tuple(r) for r in lc.execute(f"SELECT * FROM {t} WHERE rule = 'lc-2'"))   # noqa: E731
    old = {t: q(t) for t in ("closing_cmp", "cmp_result", "cmp_excl")}
    assert len(old["closing_cmp"]) == 3 and len(old["cmp_result"]) == 5 and len(old["cmp_excl"]) == 1
    monkeypatch.setattr(lvu, "CMP_RULE", "lc-6")
    monkeypatch.setattr(lvu, "CMP_OLD_RULES", ("lc-1", "lc-2"))
    now = _t(NOW, 26)
    got = [lvu.compare_done(lc, "nba", now, max_events=1, scon=con) for _ in range(4)]
    assert got == [1, 1, 1, 0]                                       # bounded per pass, then nothing left
    order = [r[0] for r in lc.execute("SELECT event FROM closing_cmp WHERE rule = 'lc-6' ORDER BY id")]
    assert order == ["nba:espn:u2", "nba:espn:u1", "nba:espn:u0"]    # newest game first
    assert {t: q(t) for t in old} == old                             # lc-2 rows untouched
    per = dict(lc.execute("SELECT c.event, COUNT(*) FROM cmp_result r JOIN closing_cmp c ON c.side_id = r.side_id AND "
                          "c.rule = r.rule WHERE r.rule = 'lc-6' GROUP BY c.event").fetchall())
    assert per == {"nba:espn:u0": 1, "nba:espn:u1": 1, "nba:espn:u2": 1}   # the corrected result, read once
    lvu.reconcile(con, lc, "nba", _t(NOW, 27))
    assert lc.execute("SELECT COUNT(*) FROM cmp_result WHERE rule = 'lc-6'").fetchone()[0] == 3     # nothing twice
    units = {u["event"]: u for u in lvu.cmp_units(lc, "2026-01-01T00:00:00Z", limit=100)}
    lc.close()
    con.close()
    assert len(units) == 3 and units["nba:espn:u0"]["effective_reason"] == "void_settlement"
    adm = lvu.admin_summary(days=36500)["closing_comparison"]
    d6 = adm["sports"]["nba"]
    assert d6["available"] + sum(d6["excluded"].values()) + sum(d6["unavailable"].values()) == 3     # each unit once
    assert adm["older_rules"] == {"lc-1": 0, "lc-2": 3} and adm["results"]["nba"]["with_settlement"] == 3


# ------------------------------------------------------------------ NFL Underdog: verified vs unverified / mixed moves
NFL_QB, NFL_RB, NFL_WR, NFL_TE = (f"nfl:player:espn:test{i}" for i in range(1, 5))     # TEST FIXTURE ids


def _nfl_priors(lc, pid, stat, scope, specs, tag):
    evs = []
    with lc:
        for i, (ln, var, sa) in enumerate(specs):
            st = _t("2026-10-25T17:00:00Z", 24 * 7 * i // 4 + 24 * i)
            eid = f"nfl:espn:{tag}{i}"
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES ('nfl','underdog',?,?,?,?,?,?,?,?,?,1,?,?)",
                       (f"ud:{tag}{i}", pid, stat, scope, var, eid, st, ln, _t(st, -2), NOW, sa))
            evs.append((eid, st))
        lc.executemany("INSERT INTO closings_elig (rule, league, event_id, platform, offer_id, eligible, reason, event_status, "
                       "real_start, checked_at) VALUES (?, 'nfl', ?, '', '', 1, NULL, 'final', ?, ?)",
                       [(lvu.ELIG_RULE, e, st, NOW) for e, st in evs])


def test_nfl_underdog_moved_lines_split_into_verified_and_unverified_or_mixed_on_a_fixture():
    """The measurement the orchestrator asked for, on a LOCAL FIXTURE shaped like the NFL Underdog board of 2026-11-29
    (the live numbers are the same fields on the deployed admin route: usual_line.coverage.nfl.latest.lc6.by_platform.
    underdog.legacy_lc4.moved_by_outcome, .verified, .uncertain, .prior_excluded, .prior_unverified_reasons, and per
    period in .by_platform_scope['underdog|<scope>']). Six lines the lc-4 rule called moved:
      verified (2): a two-sided passing-yards line against two-sided priors; an Over-only receptions line against
        Over-only priors;
      unverified priors (2): a two-sided line whose priors were stored before lc-4 (sides NULL); one whose priors are
        'balanced' records offering one side (a suspension or a one-listed line - the record cannot tell);
      category mixing (2): an Over-only first-quarter line against two-sided first-quarter priors; a two-sided line whose
        lc-4 usual line needed two Over-only priors.
    Only the two verified lines keep a card block."""
    lc = lvu.connect()
    two, nul, bal1, one = ("balanced", "over,under"), ("balanced", None), ("balanced", "over"), ("one_sided", "over")
    _nfl_priors(lc, NFL_QB, "pass_yds", "full_game", [(230.5,) + two] * 4, "qb")
    _nfl_priors(lc, NFL_TE, "receptions", "full_game", [(3.5,) + one] * 3, "te")
    _nfl_priors(lc, NFL_WR, "receptions", "full_game", [(4.5,) + nul] * 4, "wr")
    _nfl_priors(lc, NFL_WR, "rec_yds", "full_game", [(60.5,) + bal1] * 4, "wy")
    _nfl_priors(lc, NFL_RB, "rush_yds", "q1", [(15.5,) + two] * 4, "rq")
    _nfl_priors(lc, NFL_RB, "rush_att", "full_game", [(14.5,) + two] * 2 + [(14.5,) + one] * 2, "ra")
    lc.close()
    q = lambda line, sides=S2, var="balanced": {"platform": "underdog", "variant": var, "sides": sides, "line": line,  # noqa: E731
                                                 "forecast_id": None}
    ev_id = "nfl:espn:sunday"
    rows = {"qb": (NFL_QB, "pass_yds", "full_game", q(255.5)), "te": (NFL_TE, "receptions", "full_game", q(4.5, ONE_OVER_Q, "one_sided")),
            "wr": (NFL_WR, "receptions", "full_game", q(6.5)), "wy": (NFL_WR, "rec_yds", "full_game", q(80.5)),
            "rq": (NFL_RB, "rush_yds", "q1", q(1.5, ONE_OVER_Q, "one_sided")), "ra": (NFL_RB, "rush_att", "full_game", q(18.5))}
    rows = {k: {"event_id": ev_id, "player_id": p, "stat": s, "scope": sc, "quotes": [qq]} for k, (p, s, sc, qq) in rows.items()}
    ev = h.event(eid=ev_id, start=TONIGHT)
    ev = {ev_id: ("rid", ev.__class__(**{**ev.__dict__, "league": "nfl"}), {})}
    players = (NFL_QB, NFL_RB, NFL_WR, NFL_TE)
    p = lvu.BoardPass("nfl", NOW, ev, {}, {x: h.NY for x in players}, {h.NY: set(players)}, {}, {}, {}, lambda x: x).load(rows)
    out = [e for x in players for e in p.player(x, [])]
    fin = p.finish()
    ud = fin["coverage"]["lc6"]["by_platform"]["underdog"]
    by = ud["legacy_lc4"]["moved_by_outcome"]
    assert ud["legacy_lc4"]["moved"] == 6
    assert by == {"verified_moved_same_dir": 2, "depended_on_unverified_priors": 2, "depended_on_category_mixing": 2,
                  "current_line_unverified": 0}
    assert ud["verified"] == {"lines": 2, "moved": 2} and ud["uncertain"] == {"lines": 2, "moved": 2}
    assert ud["prior_excluded"] == {"unverified_sides": 8, "category_mismatch": 6}
    assert ud["prior_unverified_reasons"] == {"sides_not_recorded": 4, "single_side_listing_unknown": 4}
    assert fin["coverage"]["lc6"]["by_platform_scope"]["underdog|q1"]["legacy_lc4"]["moved_by_outcome"][
        "depended_on_category_mixing"] == 1
    assert sorted((e["stat"], e["b"]["dir"]) for e in out) == [("pass_yds", "above"), ("receptions", "above")]
    share = by["verified_moved_same_dir"] / ud["legacy_lc4"]["moved"]
    assert round(share, 3) == 0.333                                  # fixture share, NOT a live measurement
