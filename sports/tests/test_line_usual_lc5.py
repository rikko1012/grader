"""lc-5 (owner 2026-11-30, NBA / NFL; sports/line_vs_usual.py): late settlement / box-score corrections at any age are picked
up by a bounded, resumable reconciliation cursor and APPENDED (closings_elig / cmp_excl / cmp_result, never updated); each
closing-comparison unit's admin record carries the saved closing line, the line at grade, the original side, the actual
result, the exclusion and every appended correction; the identity audit checks every closing behind a moved line. Weight 0
throughout: nothing here reaches a side, chance, letter, stake, settlement, record, forecast id or model tag."""
import pytest

from sports import line_usual, line_vs_usual as lvu, settlement, store
from sports.contracts import Settlement
from sports.tests import helpers as h
from sports.tests.test_line_usual_lc4 import _cmp_game
from sports.tests.test_line_vs_usual import S2, BRUNSON, KAT, NOW, TONIGHT, _elig_ok, _seed_prior, _t


def _sett(oid, side, status, value, at, line=24.5, pid=BRUNSON, stat="points", eid="nba:espn:c2"):
    outcome = None if value is None else ("over" if value > line else "under" if value < line else "push")
    return Settlement(settlement_id=f"s-{oid}-{side}-{status}-{value}", platform="prizepicks", offer_id=oid, side=side,
                      line=line, event_id=eid, player_id=pid, stat=stat, status=status, outcome=outcome, source_value=value,
                      source="espn", source_ref=None, rule_version="test", settled_at=at, observed_at=at, known_at=at)


def _counts(lc):
    return {t: lc.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("closings_elig", "cmp_excl", "cmp_result")}


def _game_with_result(con):
    eid, st = _cmp_game(con)
    settlement.record(con, [_sett("pp:b", "over", "win", 27.0, _t(st, 4)), _sett("pp:b", "under", "loss", 27.0, _t(st, 4))])
    con.commit()
    return eid, st


# ---------------------------------------------------------------------------- item 1: late corrections, bounded cursor
def test_a_settlement_correction_ten_days_after_the_game_is_picked_up_once_and_appended():
    con = store.connect()
    eid, st = _game_with_result(con)
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["events"] == 1 and r["compared"] == 1
    frozen = [tuple(x) for x in lc.execute("SELECT * FROM closing_cmp ORDER BY id")]
    elig0 = [tuple(x) for x in lc.execute("SELECT * FROM closings_elig ORDER BY id")]
    res0 = [tuple(x) for x in lc.execute("SELECT * FROM cmp_result ORDER BY id")]
    br = lc.execute("SELECT side_id FROM closing_cmp WHERE rule = ? AND offer_id = 'pp:b'", (lvu.CMP_RULE,)).fetchone()[0]
    first = lc.execute("SELECT * FROM cmp_result WHERE side_id = ?", (br,)).fetchone()
    assert (first["settlement_status"], first["source_value"], first["outcome_at_grade"], first["status_at_grade"]) == \
        ("win", 27.0, "over", "win")
    # the correction: stored 10.8 days after the game's start - far outside the old 4-day re-check window
    corr_at = _t(NOW, 24)
    settlement.record(con, [_sett("pp:b", "over", "void", None, corr_at), _sett("pp:b", "under", "void", None, corr_at)])
    con.commit()
    r = lvu.fill("nba", now=_t(NOW, 25), scon=con, lcon=lc)
    rc = r["eligibility"]["reconcile"]
    assert rc["checked"] == 1 and rc["corrections"] == 1
    assert rc["appended"] == {"closings_elig": 1, "cmp_excl": 1, "cmp_result": 1} and rc["results_changed"] == 1
    # appended, never rewritten: every earlier row is still there unchanged
    assert [tuple(x) for x in lc.execute("SELECT * FROM closing_cmp ORDER BY id")] == frozen
    assert [tuple(x) for x in lc.execute("SELECT * FROM closings_elig ORDER BY id")][:len(elig0)] == elig0
    assert [tuple(x) for x in lc.execute("SELECT * FROM cmp_result ORDER BY id")][:len(res0)] == res0
    ln = lc.execute("SELECT * FROM closings_elig WHERE offer_id = 'pp:b' ORDER BY id DESC").fetchone()
    assert (ln["eligible"], ln["reason"]) == (0, "void_settlement")
    ex = lc.execute("SELECT * FROM cmp_excl WHERE side_id = ?", (br,)).fetchone()
    assert (ex["excluded"], ex["reason"]) == (1, "void_settlement")
    last = lc.execute("SELECT * FROM cmp_result WHERE side_id = ? ORDER BY id DESC", (br,)).fetchone()
    assert (last["settlement_status"], last["status_at_grade"], last["settlement_revision"]) == ("void", "void", 2)
    # picked up ONCE: the next passes read nothing new for this game and append nothing
    before = _counts(lc)
    for i in range(2):
        r = lvu.fill("nba", now=_t(NOW, 26 + i), scon=con, lcon=lc)
        assert r["eligibility"]["reconcile"]["checked"] == 0
    assert _counts(lc) == before
    lc.close()
    con.close()


def test_an_unchanged_recheck_appends_nothing():
    con = store.connect()
    eid, st = _game_with_result(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    before = _counts(lc)
    # a new box-score revision of the game that changes nothing el-1 or any unit reads (another player's stat)
    store.put(con, h.stat(pid="nba:player:espn:999", part="pts", value=3.0, observed_at=_t(NOW, 24), eid=eid))
    con.commit()
    r = lvu.fill("nba", now=_t(NOW, 25), scon=con, lcon=lc)
    rc = r["eligibility"]["reconcile"]
    assert rc["read"]["stat"] >= 1 and rc["checked"] == 1             # the game IS re-checked ...
    assert rc["corrections"] == 0 and rc["appended"] == {"closings_elig": 0, "cmp_excl": 0, "cmp_result": 0}
    assert _counts(lc) == before                                       # ... and nothing is appended
    log = lc.execute("SELECT * FROM elig_recon WHERE trigger = 'stat' ORDER BY id DESC").fetchone()
    assert log["event_id"] == eid and (log["elig_rows"], log["cmp_rows"], log["result_rows"]) == (0, 0, 0)
    lc.close()
    con.close()


def _read_games(con, lc, n):
    """n read games (closings_done) with their el-1 event rows, each with an Over and an Under settlement revision."""
    games = []
    for i in range(n):
        st = _t("2026-10-20T23:00:00Z", 24 * i)
        eid = f"nba:espn:r{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
        settlement.record(con, [_sett(f"pp:r{i}", s, "win" if s == "over" else "loss", 30.0, _t(NOW, -5 + i * 0.1), eid=eid)
                                for s in ("over", "under")])
        games.append((eid, st))
    con.commit()
    lc.executemany("INSERT INTO closings_done (league, event_id, start, offers, closings, done_at) VALUES ('nba', ?, ?, 0, 0, ?)",
                   [(e, s, NOW) for e, s in games])
    _elig_ok(lc, games)
    lc.commit()
    return games


def test_the_reconciliation_pass_stays_bounded_and_the_cursor_resumes():
    con = store.connect()
    lc = lvu.connect()
    games = _read_games(con, lc, 5)
    passes = []
    for i in range(6):
        r = lvu.reconcile(con, lc, "nba", NOW, max_events=2, page=3, pages=2)
        passes.append(r)
        assert r["checked"] <= 2                                       # games re-checked per pass
        assert r["read"]["settlement"] <= 6                            # revisions read per kind per pass
        if r["caught_up"].get("settlement"):
            break
    assert [p["checked"] for p in passes[:3]] == [2, 2, 1]
    assert passes[0]["stopped"] == "max_events" and not passes[0]["caught_up"]["settlement"]
    # every game re-checked exactly once across the passes: the cursor resumed, never restarted
    got = [r[0] for r in lc.execute("SELECT event_id FROM elig_recon WHERE trigger = 'settlement' ORDER BY id")]
    assert sorted(got) == sorted(e for e, _ in games) and len(got) == len(set(got))
    cur = lvu._cursor(lc, "nba", "recon_settlement")
    assert cur[2] == 1                                                 # caught up
    assert all(p["appended"] == {"closings_elig": 0, "cmp_excl": 0, "cmp_result": 0} for p in passes)
    hist = [tuple(r) for r in lc.execute("SELECT known_at, rid FROM fill_cursor WHERE cursor = 'recon_settlement' ORDER BY id")]
    assert hist == sorted(hist)                                        # the cursor only moves forward (append-only rows)
    n = lc.execute("SELECT COUNT(*) FROM recon_pass").fetchone()[0]
    assert n == len(passes)
    r = lvu.reconcile(con, lc, "nba", NOW, max_events=2, page=3, pages=2)
    assert r["checked"] == 0 and r["read"]["settlement"] == 0
    s = lvu.reconcile_summary(lc, "nba")
    assert s["cursors"]["settlement"]["caught_up"] and s["by_trigger"]["settlement"]["checks"] == 5
    lc.close()
    con.close()


def test_a_revision_of_an_unread_game_or_one_inside_the_lag_waits():
    con = store.connect()
    lc = lvu.connect()
    st = _t(NOW, -30)
    store.put(con, h.event(eid="nba:espn:u1", start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
    settlement.record(con, [_sett("pp:u", "over", "win", 30.0, _t(NOW, -1), eid="nba:espn:u1")])   # game not read
    _read_games(con, lc, 1)
    r = lvu.reconcile(con, lc, "nba", NOW)
    assert r["checked"] == 1                                           # r0 only: u1 is not a read game
    assert lc.execute("SELECT COUNT(*) FROM elig_recon WHERE event_id = 'nba:espn:u1'").fetchone()[0] == 0
    settlement.record(con, [_sett("pp:r0", "over", "void", None, _t(NOW, -0.05), eid="nba:espn:r0")])  # known 3 min ago
    con.commit()
    r = lvu.reconcile(con, lc, "nba", NOW)
    assert r["checked"] == 0 and r["read"]["settlement"] == 0         # inside the RECON_LAG_M lag: waits
    r = lvu.reconcile(con, lc, "nba", _t(NOW, 1))                     # past the lag: read and the game re-checked
    assert r["checked"] == 1 and r["read"]["settlement"] == 1
    lc.close()
    con.close()


def test_settle_post_stages_carry_the_reconciliation_counts():
    from sports import worker
    lc = {"nba": {"eligibility": {"checked": 0, "rows": 0, "reconcile": {"checked": 1, "corrections": 1}}}}
    assert worker._closings_counters(lc)["nba"]["eligibility"]["reconcile"] == {"checked": 1, "corrections": 1}


# ------------------------------------------------------------------- item 3: each unit's admin record after the game
def test_unit_records_expose_closing_line_result_exclusion_and_appended_corrections():
    con = store.connect()
    eid, st = _game_with_result(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    settlement.record(con, [_sett("pp:b", "over", "loss", 22.0, _t(NOW, 24)), _sett("pp:b", "under", "win", 22.0, _t(NOW, 24))])
    con.commit()
    lvu.fill("nba", now=_t(NOW, 25), scon=con, lcon=lc)
    lc.close()
    d = lvu.admin_summary(days=36500)
    units = {(u["player_id"], u["stat"]): u for u in d["closing_comparison"]["units"]}
    assert len(units) == 4
    br = units[(BRUNSON, "points")]
    assert (br["line_at_grade"], br["original_side"], br["closing_line"], br["effective_status"]) == \
        (24.5, "over", 24.5, "available")
    assert (br["result"]["source_value"], br["result"]["settlement_status"], br["result"]["status_at_grade"],
            br["result"]["outcome_at_grade"], br["result"]["settlement_revision"]) == (22.0, "loss", "loss", "under", 2)
    assert [x["source_value"] for x in br["result_history"]] == [27.0]   # the earlier result is kept, not overwritten
    assert br["el1_event"]["eligible"] == 1 and br["exclusion_corrections"] == []
    kat = units[(KAT, "points")]
    assert (kat["effective_status"], kat["effective_reason"], kat["base_status"]) == ("excluded", "did_not_play", "available")
    assert kat["result"]["reason"] == "no_settlement" and kat["result"]["participation"] == "did_not_play"
    void = units[(BRUNSON, "assists")]
    assert void["effective_reason"] == "void_settlement" and void["el1_line"]["evidence"]["settlements"] == ["void", "void"]
    assert d["closing_comparison"]["results"]["nba"] == {"with_settlement": 2, "no_settlement": 2, "not_recorded_yet": 0,
                                                        "result_corrected": 1}
    one = lvu.admin_summary(days=36500, event=eid)["closing_comparison"]["units"]
    assert {u["event"] for u in one} == {eid} and len(one) == 4
    rc = d["usual_line"]["closings"]["nba"]["reconcile"]
    assert rc["by_trigger"]["settlement"]["results_changed"] == 1
    assert rc["latest_corrections"][0]["days_after_start"] >= 10
    con.close()


def test_a_later_exclusion_correction_is_listed_on_the_unit():
    con = store.connect()
    eid, st = _game_with_result(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    store.put(con, h.event(eid=eid, start=st, status="cancelled", observed_at=_t(NOW, -0.2), known_at=_t(NOW, -0.2)))
    con.commit()
    lvu.fill("nba", now=_t(NOW, 0.1), scon=con, lcon=lc)
    lc.close()
    br = {(u["player_id"], u["stat"]): u for u in lvu.admin_summary(days=36500)["closing_comparison"]["units"]}[(BRUNSON, "points")]
    assert br["status"] == "available"                                 # the frozen row as written
    assert (br["effective_status"], br["effective_reason"]) == ("excluded", "cancelled")
    assert [(x["excluded"], x["reason"]) for x in br["exclusion_corrections"]] == [(1, "cancelled")]
    con.close()


def test_unit_result_scores_the_unit_at_its_own_line_and_keeps_void():
    sides = {"over": {"status": "win", "source_value": 25.0, "line": 23.5, "settlement_id": "x", "_revision": 1}}
    r = lvu.unit_result(sides, "over", 25.5, {"played"})
    assert (r["outcome_at_grade"], r["status_at_grade"], r["settlement_status"]) == ("under", "loss", "win")
    r = lvu.unit_result(sides, "under", 25.0, {"played"})
    assert (r["status_at_grade"], r["reason"]) == ("push", "other_side_settlement")
    r = lvu.unit_result({"over": {"status": "void", "source_value": None, "line": 23.5}}, "over", 23.5, {"did_not_play"})
    assert (r["status_at_grade"], r["outcome_at_grade"], r["participation"]) == ("void", None, "did_not_play")
    assert lvu.unit_result(None, "over", 1.5, None)["reason"] == "no_settlement"


# --------------------------------------------------------------------------- item 2: moved-line identity audit
def _moved_tonight(con, tonight_line=25.5):
    _seed_prior(con)
    for i in range(4):                                                 # the same player's other market in the same games
        st = _t("2026-11-01T23:00:00Z", 48 * i)
        store.put(con, h.offer(oid=f"reb:{i}", stat="rebounds", line=9.5, event_id=f"nba:espn:9{i}", observed_at=_t(st, -3)))
    con.commit()
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 8
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    rows = {"r": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [{"platform": "prizepicks", "variant": "standard", "sides": S2, "line": tonight_line, "forecast_id": None,
                              "offer_id": "pp:tonight"}]}}
    p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {}, lambda x: x).load(rows)
    p.player(KAT, [])
    p.finish()


def test_identity_audit_finds_every_prior_of_a_moved_line_on_the_same_identity():
    con = store.connect()
    _moved_tonight(con)
    lc = lvu.connect(read_only=True)
    a = lvu.identity_audit(lc, NOW)["nba"]
    lc.close()
    assert (a["lines"], a["moved"], a["audited"]) == (1, 1, 1)
    c = a["checks"]
    assert c["prior_closings"] == 4 and c["missing_prior_games"] == 0 and c["usual_recomputed_equal"] == 1
    assert c["key_mismatch"] == c["offer_platform_mismatch"] == c["prior_variant_not_standard"] == 0
    assert c["other_identities_same_games"] == 4                       # rebounds closings exist and were kept apart
    assert a["verified_same_category"]["still_moved_same_dir"] == 1 and a["mismatch_examples"] == []
    ex = a["examples"][0]
    assert {(q["platform"], q["player_id"], q["stat"], q["scope"]) for q in ex["priors"]} == \
        {("prizepicks", KAT, "points", "full_game")}
    assert a["drivers"]["prizepicks|points|full_game"]["moved"] == 1
    con.close()


def test_identity_audit_reports_a_mixed_prior_and_one_sided_lines_apart():
    con = store.connect()
    _moved_tonight(con)
    lc = lvu.connect()
    ev0 = lc.execute("SELECT event_id, start FROM closings WHERE stat = 'points' ORDER BY start LIMIT 1").fetchone()
    with lc:                                                           # a second closing of the key in one prior game: an
        lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
                   "known_at, revision, filled_at, sides_available) VALUES ('nba', 'prizepicks', 'ud:wrong', ?, 'points', "
                   "'full_game', 'standard', ?, ?, 30.5, ?, 1, ?, 'over')", (KAT, ev0[0], ev0[1], _t(ev0[1], -2), NOW))
    a = lvu.identity_audit(lc, NOW)["nba"]
    lc.close()
    c = a["checks"]
    assert c["offer_platform_mismatch"] == 1 and c["multi_closing_games"] == 1 and c["one_sided_priors"] == 1
    assert c["lines_with_one_sided_prior"] == 1
    assert a["mismatch_examples"][0]["mismatch"] == ["offer_platform"]
    # the board's input path drops the one-sided row of a game that also has a two-sided closing: recompute still equal
    assert c["usual_recomputed_equal"] == 1 and c["usual_recomputed_differs"] == 0
    con.close()


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
def test_identity_audit_pre_lc4_rows_without_recorded_sides(platform):
    """lc-6 (owner 2026-11-30; replaces the r5-review assertion that a pre-lc-4 Underdog NULL row is two-sided because
    the old gate required both sides): a closing recorded before lc-4 (sides_available NULL) is UNVERIFIED on every
    platform - left out of the verified usual line, the moved-line headline and its denominator - until its OWN stored
    offer revision establishes its sides (sides_backfill appends closings_sides with the evidence rid). Before the
    backfill the line is an uncertain historical comparison; after it, a verified one. Closings rows never change."""
    import time as _time
    con = store.connect()
    if platform == "underdog":
        _seed_prior(con, platform="underdog", variant="balanced", oid_pre="ud")
    else:
        _seed_prior(con)
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 4
    lc = lvu.connect()
    rows = [dict(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")]
    lc.close()
    assert {r["platform"] for r in rows} == {platform}
    lvu.db_path().unlink()                                             # the same closings as a pre-lc-4 store wrote them
    lc = lvu.connect()
    with lc:
        for r in rows:
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       tuple(r[k] for k in ("league", "platform", "offer_id", "player_id", "stat", "scope", "variant",
                                            "event_id", "start", "line", "known_at", "revision", "filled_at")))
        _elig_ok(lc, [(r["event_id"], r["start"]) for r in rows])
    frozen = [tuple(r) for r in lc.execute("SELECT * FROM closings ORDER BY id")]
    lc.close()
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    rows_ = {"r": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                   "quotes": [{"platform": platform, "variant": "balanced" if platform == "underdog" else "standard",
                               "sides": S2, "line": 25.5, "forecast_id": None}]}}

    def board():
        p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {}, lambda x: x).load(rows_)
        out = p.player(KAT, [])
        return out, p.finish()["coverage"]["lc6"]["by_platform"][platform]
    out, m = board()
    assert out == []                                                   # no card block from unverified priors
    assert m["verified"] == {"lines": 0, "moved": 0} and m["uncertain"] == {"lines": 1, "moved": 1}
    assert m["legacy_lc4"]["moved"] == 1 and m["legacy_lc4"]["moved_by_outcome"]["depended_on_unverified_priors"] == 1
    assert m["prior_excluded"] == {"unverified_sides": 4} and m["prior_unverified_reasons"] == {"sides_not_recorded": 4}
    lc = lvu.connect()
    r = lvu.sides_backfill(con, lc, "nba", NOW, _time.time() + 60)
    assert (r["read"], r["verified"], r["unverified"], r["appended"]) == (4, 4, 0, 4) and r["back_done"]
    ev_rows = [dict(x) for x in lc.execute("SELECT * FROM closings_sides ORDER BY id")]
    assert {(x["category"], x["sides"], x["evidence_field"]) for x in ev_rows} == {(lvu.TWO_SIDED, "over,under", "sides")}
    assert all(x["evidence_rid"] for x in ev_rows)
    assert [tuple(x) for x in lc.execute("SELECT * FROM closings ORDER BY id")] == frozen      # never changed
    assert lvu.sides_backfill(con, lc, "nba", NOW, _time.time() + 60)["appended"] == 0       # established once
    lc.close()
    out, m = board()
    assert [e["b"]["dir"] for e in out] == ["above"]
    assert m["verified"] == {"lines": 1, "moved": 1} and m["uncertain"] == {"lines": 0, "moved": 0}
    assert m["legacy_lc4"]["moved_by_outcome"]["verified_moved_same_dir"] == 1
    lc = lvu.connect(read_only=True)
    a = lvu.identity_audit(lc, NOW)["nba"]
    lc.close()
    c, t = a["checks"], a["verified_same_category"]
    assert (c["prior_sides_not_recorded"], c["prior_sides_unverified"], c["one_sided_priors"]) == (4, 0, 0)
    assert c["usual_recomputed_equal"] == 1 and a["moved"] == 1 and t["still_moved_same_dir"] == 1
    assert {q["category"] for q in a["examples"][0]["priors"]} == {lvu.TWO_SIDED}
    con.close()


def test_review_pp_one_sided_line_reads_standard_with_the_flag_off(monkeypatch):
    """The pre-lc-4 gate's premise, checked: with SPORTS_PP_ONESIDED off an Over-only PrizePicks standard line reads
    'standard' (it passed the old closing gate), with it on 'one_sided' (it did not). lc-6: the line category never reads
    the flag - a PrizePicks line's listed sides are its category either way - and a NULL row is unverified on both
    platforms (no inference from the old gate)."""
    from sports import capabilities
    d = {"platform": "prizepicks", "variant": "standard",
         "sides": [{"side": "over", "offered": True}, {"side": "under", "offered": False}]}
    for flag in ("0", "1"):
        monkeypatch.setenv("SPORTS_PP_ONESIDED", flag)
        assert capabilities.variant_of(d) == ("standard" if flag == "0" else "one_sided")
        assert lvu.line_category("prizepicks", capabilities.variant_of(d), lvu.sides_available(d), NOW) == (lvu.ONE_OVER, None)
    assert lvu._sides_unverified({"platform": "prizepicks", "variant": "standard", "sides_available": None})
    assert lvu._sides_unverified({"platform": "underdog", "variant": "balanced", "sides_available": None})
    assert not lvu._sides_unverified({"platform": "prizepicks", "variant": "standard", "sides_available": "over,under"})


def test_two_sided_only_recompute_is_display_and_never_changes_the_side_rows():
    con = store.connect()
    _moved_tonight(con)
    lc = lvu.connect(read_only=True)
    side = [tuple(r) for r in lc.execute("SELECT * FROM side ORDER BY id")]
    lvu.identity_audit(lc, NOW)
    assert [tuple(r) for r in lc.execute("SELECT * FROM side ORDER BY id")] == side
    lc.close()
    assert line_usual.moved(25.5, {"usual": 20.875}) == "above"
    con.close()
