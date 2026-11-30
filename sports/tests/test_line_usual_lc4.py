"""lc-4 (owner 2026-11-29 round 4, NBA / NFL items 1, 3, 4, 7; sports/line_vs_usual.py): one-sided standard closings count
and record their sides (and the closings refused before lc-4 are re-read once), the closing comparison applies el-1 to every
unit under a new rule tag with a reason per excluded unit, late finals are found through a bounded revisit queue, and the
admin coverage counts players, keys and DISTINCT eligible prior games. Weight 0 throughout: nothing here reaches a side,
chance, letter, stake, settlement, record, forecast id or model tag."""
import json
import time

from sports import line_usual, line_vs_usual as lvu, store
from sports.contracts import SideQuote, Settlement
from sports.tests import helpers as h
from sports.tests.test_line_vs_usual import S2, BRUNSON, KAT, NOW, TONIGHT, _elig_ok, _t

FAR = 3600.0


def _q(n, lc):
    return lc.execute(n).fetchall()


# ------------------------------------------------------------------------------------- item 4: the revisit queue
def test_late_final_of_a_game_older_than_four_days_is_found_through_the_queue():
    """The review probe: a game more than ELIG_RECHECK_D (4) days old whose final revision was stored behind BOTH discovery
    cursors (its known time is older than the head overlap and the back cursor already walked past it). The lc-3
    refresh_open only looked at games inside 4 days; the queue re-reads it by event id and the game is read."""
    con = store.connect()
    st = _t(NOW, -24 * 5)
    eid = "nba:espn:probe"
    store.put(con, h.event(eid=eid, start=st, status="in_progress", observed_at=_t(st, 1), known_at=_t(st, 1)))
    store.put(con, h.offer(oid="probe:0", line=12.5, event_id=eid, observed_at=_t(st, -5)))
    con.commit()
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["events"] == 0                                          # not final: never read (el-1)
    q = lvu._latest_revisit(lc, "nba", [eid])[eid]
    assert (q["state"], q["attempts"], q["status"]) == ("queued", 0, "in_progress")
    back = lvu._cursor(lc, "nba", "back")
    assert back[2] and back[0] < _t(st, 3)                           # the back cursor is done and below the final's time
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
    con.commit()
    assert not hasattr(lvu, "ELIG_RECHECK_D")                        # lc-5: the 4-day window is gone (5 days old here)
    r = lvu.fill("nba", now=_t(NOW, 1), scon=con, lcon=lc)
    assert r["revisit"]["found"] == 1 and r["revisit"]["resolved"] == 1
    assert r["events"] == 1 and r["closings"] == 1
    assert lvu._latest_revisit(lc, "nba", [eid])[eid]["state"] == "resolved"
    assert lvu.revisit_summary(lc, "nba")["resolved"] == 1
    lc.close()
    con.close()


def test_undecided_games_back_off_are_bounded_per_pass_and_leave_with_an_abandoned_row(monkeypatch):
    monkeypatch.setattr(lvu, "REVISIT_PER_PASS", 2)
    monkeypatch.setattr(lvu, "REVISIT_MAX_D", 2.0)
    calls = []
    real = lvu._event_now
    monkeypatch.setattr(lvu, "_event_now", lambda scon, eid: (calls.append(eid), real(scon, eid))[1])
    con = store.connect()
    for i in range(3):
        st = _t(NOW, -20 - i)
        store.put(con, h.event(eid=f"nba:espn:pp{i}", start=st, status="postponed", observed_at=_t(st, -1),
                               known_at=_t(st, -1)))
    con.commit()
    lc = lvu.connect()
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)                  # discovered: 3 queued, due now
    assert r["revisit"]["due"] == 2 and r["revisit"]["checked"] == 2 and len(calls) == 2      # bounded per pass
    calls.clear()
    r = lvu.fill("nba", now=_t(NOW, 0.1), scon=con, lcon=lc)
    assert r["revisit"]["checked"] == 1 and len(calls) == 1          # the third; the first two wait out their backoff
    att = {e: q["attempts"] for e, q in lvu._latest_revisit(lc, "nba", [f"nba:espn:pp{i}" for i in range(3)]).items()}
    assert sorted(att.values()) == [1, 1, 1]                         # each checked once; backoff keeps them off for 0.5 h
    calls.clear()
    lvu.fill("nba", now=_t(NOW, 0.3), scon=con, lcon=lc)
    assert calls == []                                               # nothing due: no read at all (no history scan)
    nxt = [q["next_check_at"] for q in lvu._latest_revisit(lc, "nba", [f"nba:espn:pp{i}" for i in range(3)]).values()]
    assert all(n > _t(NOW, 0.3) for n in nxt)
    # 2 days after the start the games leave the queue explicitly, with their reason - never silently
    for hrs in (1, 3, 7, 15, 31, 32):
        lvu.fill("nba", now=_t(NOW, hrs), scon=con, lcon=lc)
    s = lvu.revisit_summary(lc, "nba")
    assert s["abandoned"] == 3 and s["queued"] == 0 and s["abandoned_reasons"] == {"not_final_after_2d": 3}
    rows = [tuple(r) for r in lc.execute("SELECT state, attempts FROM revisit WHERE event_id = 'nba:espn:pp0' ORDER BY id")]
    assert rows[0] == ("queued", 0) and rows[-1][0] == "abandoned" and [r[1] for r in rows[:-1]] == sorted(r[1] for r in rows[:-1])
    calls.clear()
    lvu.fill("nba", now=_t(NOW, 40), scon=con, lcon=lc)
    assert calls == []                                               # an abandoned game is never re-read
    try:
        lc.execute("DELETE FROM revisit")
        raise AssertionError("revisit must be append-only")
    except Exception as ex:                                          # noqa: BLE001
        assert "append-only" in str(ex)
    lc.close()
    con.close()


def test_games_discovered_before_the_queue_existed_are_seeded_once(monkeypatch):
    """A store from lc-3: fill_events already holds a not-final game older than 4 days and no queue row. The one-time
    seed (persisted cursor over fill_events ids) queues it; a later final is then found."""
    con = store.connect()
    st = _t(NOW, -24 * 6)
    eid = "nba:espn:seed"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
    store.put(con, h.offer(oid="seed:0", line=14.5, event_id=eid, observed_at=_t(st, -5)))
    con.commit()
    lc = lvu.connect()
    lc.execute("INSERT INTO fill_events (league, event_id, revision, start, start_source, status, known_at, seen_at) VALUES "
               "('nba', ?, 0, ?, 'espn', 'in_progress', ?, ?)", (eid, st, _t(st, 1), _t(st, 1)))
    head = _t(NOW, -1)
    for c in ("head", "back"):                                       # both cursors past the final (as an lc-3 store)
        lvu._save_cursor(lc, "nba", c, head if c == "head" else _t(NOW, -24 * 46), 0, c == "back", 0, NOW)
    lc.commit()
    assert lvu.seed_revisit(lc, "nba", NOW) == 1
    assert lvu._latest_revisit(lc, "nba", [eid])[eid]["state"] == "queued"
    assert lvu.seed_revisit(lc, "nba", NOW) == 0                     # done once
    r = lvu.fill("nba", now=_t(NOW, 1), scon=con, lcon=lc)
    assert r["revisit"]["found"] == 1 and r["events"] == 1 and r["closings"] == 1
    lc.close()
    con.close()


# --------------------------------------------------------------------------- item 1: one-sided closings refused before
def test_identities_refused_before_lc4_for_one_side_are_reread_once_and_comparison_waits(monkeypatch):
    con = store.connect()
    st = _t("2026-11-01T23:00:00Z", 0)
    eid = "nba:espn:old"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
    store.put(con, h.offer(oid="ud:o", platform="underdog", variant="balanced", line=21.5, event_id=eid, observed_at=_t(st, -3),
                           sides=(SideQuote("over", True), SideQuote("under", False))))
    store.put(con, h.offer(oid="ud:g", platform="underdog", variant="alternate", line=25.5, event_id=eid, observed_at=_t(st, -3),
                           sides=(SideQuote("over", True), SideQuote("under", False))))
    store.put(con, h.offer(oid="pp:promo", promotional=True, line=10.5, event_id=eid, observed_at=_t(st, -3)))
    con.commit()
    lc = lvu.connect()
    with lc:                                                         # the state an lc-3 read left behind
        lc.execute("INSERT INTO closings_done (league, event_id, start, offers, closings, done_at) VALUES ('nba',?,?,3,0,?)",
                   (eid, st, NOW))
        for oid, v, plat in (("ud:o", "balanced", "underdog"), ("ud:g", "alternate", "underdog"),
                             ("pp:promo", "standard", "prizepicks")):
            lc.execute("INSERT INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, scope, variant, reason, "
                       "filled_at) VALUES ('nba',?,?,?,?,'points','full_game',?,'alternate',?)", (plat, oid, eid, KAT, v, NOW))
    k = (KAT, "points", "full_game", "underdog", eid, 21.5)
    ev = {eid: ("rid", h.event(eid=eid, start=st), {})}
    lvu.write_side("nba", [(k, line_usual.block(21.5, {"usual": 15.0, "n": 4}, []))], ev, _t(st, -6), {k: ("f", "sm-1", "over")},
                   {k: {"offer_id": "ud:o", "offer_revision": 1, "offer_observed_at": _t(st, -6), "variant": "balanced"}})
    assert lvu.compare_done(lc, "nba", NOW) == 0                     # waits for the re-read of its refused identity
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["reread"]["read"] == 2 and r["reread"]["recovered"] == 1 and r["reread"]["done"]
    got = [tuple(x) for x in lc.execute("SELECT offer_id, line, sides_available FROM closings")]
    assert got == [("ud:o", 21.5, "over")]                           # the alternate and the promo stay refused
    assert r["compared"] == 1
    c = dict(lc.execute("SELECT rule, status, reason, closing, model_side, close_category FROM closing_cmp").fetchone())
    # lc-6 (owner 2026-11-30): a 'balanced' Underdog revision of 2026-11-01 (before the adapter marked one-listed lines
    # one_sided) offering one side cannot be told from a suspension: its side availability is not established, so the
    # unit is an uncertain historical comparison (was 'available' under lc-2), its closing line kept on the row
    assert c == {"rule": lvu.CMP_RULE, "status": "excluded", "reason": "sides_unverified", "closing": 21.5,
                 "model_side": "over", "close_category": lvu.UNVERIFIED}
    assert lvu.fill("nba", now=NOW, scon=con, lcon=lc)["reread"] == {"read": 0, "recovered": 0, "done": True}
    assert lc.execute("SELECT COUNT(*) FROM closings_miss").fetchone()[0] == 3        # the earlier rows stay
    lc.close()
    con.close()


def test_no_lu1_path_needs_both_prices_except_the_moneyline_win_chance():
    """Item 1 check: the usual line averages line values only; the one no-vig computation in lu-1 (the moneyline win chance
    behind favourite_more / underdog_more) needs both teams' prices and gives nothing without them."""
    assert lvu._win_prob({"home_ml": -150, "away_ml": None}, True) is None
    assert lvu._win_prob({"home_ml": None, "away_ml": 130}, False) is None
    assert abs(lvu._win_prob({"home_ml": -150, "away_ml": 130}, True) - 0.5798) < 1e-3


# ----------------------------------------------------------------------- item 3: closing comparison lc-2 exclusions
def _cmp_game(con, extra_stats=()):
    st = _t("2026-11-10T23:00:00Z", 0)
    eid = "nba:espn:c2"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
    for oid, pid, ln in (("pp:k", KAT, 20.5), ("pp:b", BRUNSON, 24.5), ("pp:v", BRUNSON, 6.5)):
        store.put(con, h.offer(oid=oid, line=ln, event_id=eid, player_id=pid, stat="assists" if oid == "pp:v" else "points",
                               observed_at=_t(st, -3)))
    store.put(con, h.stat(pid=KAT, part="pts", value=None, participation="did_not_play", observed_at=_t(st, 3), eid=eid))
    for side in ("over", "under"):
        store.put(con, Settlement(settlement_id=f"sv-{side}", platform="prizepicks", offer_id="pp:v", side=side, line=6.5,
                                  event_id=eid, player_id=BRUNSON, stat="assists", status="void", outcome=None,
                                  source_value=None, source="espn", source_ref=None, rule_version="test",
                                  settled_at=_t(st, 4), observed_at=_t(st, 4), known_at=_t(st, 4)))
    con.commit()
    ev = {eid: ("rid", h.event(eid=eid, start=st), {})}
    for pid, stat, ln, oid in ((KAT, "points", 20.5, "pp:k"), (BRUNSON, "points", 24.5, "pp:b"), (BRUNSON, "assists", 6.5, "pp:v"),
                               (KAT, "rebounds", 9.5, "pp:none")):
        k = (pid, stat, "full_game", "prizepicks", eid, ln)
        lvu.write_side("nba", [(k, line_usual.block(ln, {"usual": ln - 5, "n": 4}, []))], ev, _t(st, -6),
                       {k: ("f-" + oid, "sm-1", "over")},
                       {k: {"offer_id": oid, "offer_revision": 1, "offer_observed_at": _t(st, -6), "variant": "standard"}})
    return eid, st


def test_lc2_excludes_did_not_play_and_void_units_with_their_reason_and_keeps_lc1_rows():
    con = store.connect()
    eid, st = _cmp_game(con)
    lc = lvu.connect()
    with lc:                                                         # an lc-1 row written earlier: never touched
        lc.execute(f"INSERT INTO closing_cmp (rule, side_id, sport, key, event, line, start, status, reason, computed_at) "
                   f"VALUES ('lc-1', 1, 'nba', 'k', ?, 20.5, ?, 'available', NULL, ?)", (eid, st, NOW))
    before = [tuple(r) for r in lc.execute("SELECT * FROM closing_cmp WHERE rule = 'lc-1'")]
    r = lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    assert r["compared"] == 1
    got = {x["player_id"] + "|" + x["stat"]: dict(x) for x in lc.execute("SELECT * FROM closing_cmp WHERE rule = ?",
                                                                          (lvu.CMP_RULE,))}
    kat, br, void, none_ = (got[f"{KAT}|points"], got[f"{BRUNSON}|points"], got[f"{BRUNSON}|assists"], got[f"{KAT}|rebounds"])
    assert (kat["status"], kat["reason"], kat["base_status"]) == ("excluded", "did_not_play", "available")
    assert (none_["status"], none_["reason"], none_["base_status"], none_["base_reason"]) == \
        ("excluded", "did_not_play", "unavailable", "no_closing")    # did-not-play even with no closing of its offer
    assert (void["status"], void["reason"]) == ("excluded", "void_settlement")
    assert (br["status"], br["reason"], br["toward_side"]) == ("available", None, 0.0)
    assert [tuple(x) for x in lc.execute("SELECT * FROM closing_cmp WHERE rule = 'lc-1'")] == before
    lc.close()
    d = lvu.admin_summary(days=36500)["closing_comparison"]
    n = d["sports"]["nba"]
    assert d["rule"] == lvu.CMP_RULE and d["older_rules"] == {"lc-1": 1, "lc-2": 0}
    assert n["available"] == 1 and n["excluded"]["did_not_play"] == 2 and n["excluded"]["void_settlement"] == 1
    assert n["toward_side"]["n"] == 1                                # excluded units never enter movement
    con.close()


def test_a_later_el1_change_is_appended_and_the_frozen_rows_stay():
    con = store.connect()
    eid, st = _cmp_game(con)
    lc = lvu.connect()
    lvu.fill("nba", now=NOW, scon=con, lcon=lc)
    frozen = [tuple(r) for r in lc.execute("SELECT * FROM closing_cmp ORDER BY id")]
    store.put(con, h.event(eid=eid, start=st, status="cancelled", observed_at=_t(NOW, -0.2), known_at=_t(NOW, -0.2)))
    con.commit()
    lvu.fill("nba", now=_t(NOW, 0.1), scon=con, lcon=lc)             # the head cursor sees the cancellation
    assert [tuple(r) for r in lc.execute("SELECT * FROM closing_cmp ORDER BY id")] == frozen
    ex = {r["side_id"]: (r["excluded"], r["reason"]) for r in lc.execute("SELECT * FROM cmp_excl ORDER BY id")}
    assert set(ex.values()) == {(1, "cancelled")} and len(ex) == 4
    lc.close()
    n = lvu.admin_summary(days=36500)["closing_comparison"]["sports"]["nba"]
    assert n["available"] == 0 and n["excluded"]["cancelled"] == 4
    con.close()


# ------------------------------------------------------------------- item 7: distinct prior games, not stored rows
def _multi_game(con, i, gap_h=48):
    """One past final game with, for KAT points on PrizePicks: two offer ids, each with two revisions; plus Underdog
    (another book) and rebounds (another market) on the same game."""
    st = _t("2026-11-01T23:00:00Z", gap_h * i)
    eid = f"nba:espn:m{i}"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
    for oid, ln in ((f"pp:a{i}", 20.5), (f"pp:b{i}", 21.5)):
        for hb, d in ((-10, -1), (-3, 0)):
            store.put(con, h.offer(oid=oid, line=ln + d, event_id=eid, observed_at=_t(st, hb)))
    store.put(con, h.offer(oid=f"ud:{i}", platform="underdog", variant="balanced", line=20.5, event_id=eid,
                           observed_at=_t(st, -3)))
    store.put(con, h.offer(oid=f"reb:{i}", stat="rebounds", line=9.5, event_id=eid, observed_at=_t(st, -3)))
    con.commit()


def _pass(n_games):
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    rows = {"r": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                  "quotes": [{"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 21.0, "forecast_id": None},
                             {"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 21.5, "forecast_id": None}]}}
    p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {}, lambda x: x).load(rows)
    p.player(KAT, [])
    return p, p.finish()["coverage"]["by_platform"]["prizepicks"]


def test_revisions_books_and_markets_of_one_game_count_once_toward_the_three_game_minimum():
    con = store.connect()
    for i in range(2):
        _multi_game(con, i)
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 8      # 2 games x (2 PP offers + UD + rebounds)
    p, cov = _pass(2)
    assert p.keys == {}                                              # 4 PP points closings, 2 games: no usual line
    assert cov["prior_games"] == {"0": 0, "1": 0, "2": 1, "3+": 0} and cov["qualifying_lines"] == 0
    assert (cov["players"], cov["keys"], cov["lines"]) == (1, 1, 2)
    con.close()


def test_three_games_with_many_rows_each_qualify_as_three_prior_games():
    con = store.connect()
    for i in range(3):
        _multi_game(con, i)
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 12
    lc = lvu.connect(read_only=True)
    assert lc.execute("SELECT COUNT(*) FROM closings WHERE platform = 'prizepicks' AND stat = 'points'").fetchone()[0] == 6
    lc.close()
    p, cov = _pass(3)
    assert cov["prior_games"] == {"0": 0, "1": 0, "2": 0, "3+": 1} and cov["qualifying_lines"] == 2
    assert {v[0]["n"] for v in p.keys.values()} == {3}               # three games, not six PP rows
    con.close()


def test_admin_coverage_status_says_backfill_advancing_until_a_line_qualifies():
    con = store.connect()
    _multi_game(con, 0)
    lvu.fill("nba", now=NOW, scon=con)
    _pass(1)
    s = lvu.admin_summary(days=36500)["usual_line"]["coverage"]["nba"]
    assert s["latest"]["with_usual"] == 0
    assert s["status"] in ("backfill advancing; no qualifying card baselines yet",
                           "backfill complete; no qualifying card baselines yet")
    c = lvu.admin_summary(days=36500)["usual_line"]["closings"]["nba"]
    assert c["closings_by_sides"] == {"over,under": 4} and "revisit" in c and c["one_sided_reread"]["done"]
    con.close()


def test_flag_off_fill_writes_nothing_new(monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert lvu.fill("nba", now=NOW) == {"league": "nba", "on": False}
    assert not lvu.db_path().exists() or lvu.connect(read_only=True).execute(
        "SELECT COUNT(*) FROM revisit").fetchone()[0] == 0
    _ = time


# ----------------------------------------------------------------- item 1 through the real board build (world fixture)
from sports import snapshots  # noqa: E402
from sports.tests.test_line_vs_usual import _files, world  # noqa: E402,F401


def test_real_build_one_sided_line_is_compared_only_with_one_sided_priors_of_its_side(world, monkeypatch):
    """lc-6 (owner 2026-11-30; replaces the lc-4 assertion that this Over-only line got usual 20.5 / 'above' from the
    world's four TWO-SIDED Underdog closings - a category mix the owner ruled out). The Over-only current line is its
    own category: with only two-sided priors it has NO usual line and no card block (the lc-4 move is counted in the
    admin coverage as depended_on_category_mixing); once three verified Over-only closings of the key exist, its usual
    line is theirs alone. Its side row still never names the unoffered Under, and the feature stays weight 0."""
    store.put(world, h.offer(oid="ud:one", platform="underdog", variant="one_sided", line=24.5, event_id="nba:espn:tonight",
                             observed_at=_t(NOW, -1), listed_start_utc=TONIGHT, extras=(("line_type", "balanced"),),
                             sides=(SideQuote("over", True), SideQuote("under", False))))
    world.commit()
    monkeypatch.setattr(lvu, "forecast_of", lambda q, f: ("fc-" + str(q.get("line")), "sm-1", "under"))
    root = snapshots.snap_root() / "nba"
    snapshots.build(world, "nba", now=NOW, results=False)
    on = _files(root)
    pf = json.loads(on[f"players/{snapshots.safe_name(KAT)}.json"])
    ents = {(e["p"], e["b"]["line"]): e["b"] for e in pf["line_vs_usual"]}
    assert ("underdog", 24.5) not in ents and ("prizepicks", 26.5) in ents     # no two-sided priors behind it
    man = json.loads(on["manifest.json"])["line_usual"]["coverage"]["lc6"]["by_platform"]["underdog"]
    assert man["by_category"] == {lvu.TWO_SIDED: 1, lvu.ONE_OVER: 1}
    assert man["legacy_lc4"]["moved"] == 1 and man["legacy_lc4"]["moved_by_outcome"]["depended_on_category_mixing"] == 1
    assert man["verified"] == {"lines": 1, "moved": 0}                         # the two-sided 20.5 line, unmoved
    lc = lvu.connect()
    assert lc.execute("SELECT COUNT(*) FROM side WHERE platform = 'underdog' AND line = 24.5").fetchone()[0] == 0
    # three earlier Over-only games of the same key (verified: one_sided, Over offered at their closing revisions)
    evs = []
    with lc:
        for i, ln in enumerate((20.5, 21.5, 21.0)):
            st = _t("2026-11-10T23:00:00Z", 24 * i)
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES ('nba','underdog',?,?,'points',"
                       "'full_game','one_sided',?,?,?,?,1,?,'over')", (f"ud:o{i}", KAT, f"nba:espn:o{i}", st, ln, _t(st, -2), NOW))
            evs.append((f"nba:espn:o{i}", st))
        _elig_ok(lc, evs)
    lc.close()
    for p_ in root.rglob("*.json"):
        p_.unlink()
    snapshots.build(world, "nba", now=NOW, results=False)
    pf = json.loads(_files(root)[f"players/{snapshots.safe_name(KAT)}.json"])
    lc = lvu.connect()
    side = {(r["platform"], r["line"]): dict(r) for r in lc.execute("SELECT platform, line, usual, n, dir, sides_available, "
                                                                   "model_side, variant, line_category FROM side")}
    lc.close()
    s1 = side[("underdog", 24.5)]
    assert (s1["n"], s1["dir"], s1["sides_available"], s1["model_side"], s1["variant"], s1["line_category"]) == \
        (3, "above", "over", None, "one_sided", lvu.ONE_OVER)        # the unoffered Under is never logged as its side
    one = {(e["p"], e["b"]["line"]): e["b"] for e in pf["line_vs_usual"]}[("underdog", 24.5)]
    assert (one["usual"], one["n"], one["dir"]) == (s1["usual"], 3, "above") and 20.5 <= one["usual"] <= 21.5
    # the card block of a one-sided line compares lines only: it names no side, so the unoffered Under never appears
    assert not {"side", "pick", "over", "under", "p_over", "p_under", "lean", "sides"} & set(one)
    assert side[("underdog", 20.5)]["sides_available"] == "over,under" and side[("underdog", 20.5)]["model_side"] == "under"
    assert side[("underdog", 20.5)]["usual"] == 20.5 and side[("underdog", 20.5)]["line_category"] == lvu.TWO_SIDED
    assert side[("prizepicks", 26.5)]["sides_available"] == "over,under"
    on = _files(root)
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    for p_ in root.rglob("*.json"):
        p_.unlink()
    snapshots.build(world, "nba", now=NOW, results=False)
    off = _files(root)
    assert set(on) == set(off)
    for name in on:                                                  # weight 0: only the player key + manifest differ
        if name.startswith("players/"):
            a_, b_ = json.loads(on[name]), json.loads(off[name])
            a_.pop("line_vs_usual", None)
            assert json.dumps(a_, sort_keys=True) == json.dumps(b_, sort_keys=True)
        elif name != "manifest.json":
            assert on[name] == off[name], name


def test_a_game_read_only_partly_at_deploy_gets_its_refused_identities_reread():
    """A game mid-read at deploy: its refused identity is in closings_seen (the resumed read skips it) and closings_miss,
    with no closings_done row yet. The re-read covers it at the start its read uses (the latest discovered revision)."""
    con = store.connect()
    st = _t("2026-11-01T23:00:00Z", 0)
    eid = "nba:espn:mid"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, 3), known_at=_t(st, 3)))
    store.put(con, h.offer(oid="ud:m", platform="underdog", variant="balanced", line=19.5, event_id=eid, observed_at=_t(st, -3),
                           sides=(SideQuote("over", False), SideQuote("under", True))))
    con.commit()
    lc = lvu.connect()
    with lc:
        lc.execute("INSERT INTO fill_events (league, event_id, revision, start, start_source, status, known_at, seen_at) VALUES "
                   "('nba', ?, 1, ?, 'espn', 'final', ?, ?)", (eid, st, _t(st, 3), NOW))
        lc.execute("INSERT INTO closings_seen (league, event_id, source, source_key, at) VALUES ('nba', ?, 'underdog', 'ud:m', ?)",
                   (eid, NOW))
        lc.execute("INSERT INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, scope, variant, reason, "
                   "filled_at) VALUES ('nba','underdog','ud:m',?,?,'points','full_game','balanced','alternate',?)", (eid, KAT, NOW))
    r = lvu.reread_one_sided(con, lc, "nba", NOW, time.time() + 60)
    assert r == {"read": 1, "recovered": 1, "done": True}
    assert [tuple(x) for x in lc.execute("SELECT offer_id, line, sides_available, start FROM closings")] == \
        [("ud:m", 19.5, "under", st)]
    lc.close()
    con.close()
