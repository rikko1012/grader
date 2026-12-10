"""lu-1 on NBA / NFL (sports/line_vs_usual.py): closings index, usual line + reasons in the player file, side store, admin route.
Weight 0: a build with the feature on writes the same board / forecasts / view / marks / sanity files as with it off."""
import json
import re
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports import availability, line_usual, line_vs_usual as lvu, snapshots, store
from sports.contracts import Membership, Player, SideQuote, Team
from sports.tests import helpers as h

ROOT = Path(__file__).resolve().parents[2]
KAT = "nba:player:espn:3134907"
BRUNSON = "nba:player:espn:3934672"
NOW = "2026-11-20T18:00:00Z"
TONIGHT = "2026-11-20T23:00:00Z"


S2 = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]   # lc-6: a board quote lists its sides


def _t(base, hours):
    return (datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------------------ parity
def test_core_is_the_esports_line_usual_word_for_word():
    """sports never imports an esports module, so it keeps an identical copy of line_usual.py."""
    assert (ROOT / "sports" / "line_usual.py").read_bytes() == (ROOT / "line_usual.py").read_bytes()


def test_hedge_words_match_the_card():
    src = (ROOT / "card_grade_inputs.py").read_text(encoding="utf-8")
    m = re.search(r'^HEDGE = re\.compile\(r"(.+)", re\.I\)$', src, re.M)
    assert m and m.group(1) == lvu.HEDGE.pattern and lvu.HEDGE.flags & re.I


# ----------------------------------------------------------------------------------------------------- closings index
def _rows(*revs):
    """revs: (line, known_at, late)"""
    return [{"rid": i + 1, "revision": i + 1, "line": ln, "known_at": t, "late": late} for i, (ln, t, late) in enumerate(revs)]


def test_closing_is_the_last_non_late_revision_before_the_start():
    st = "2026-11-10T00:00:00Z"
    rows = _rows((20.5, _t(st, -8), 0), (21.5, _t(st, -2), 0), (25.5, _t(st, -1), 1))   # a late revision never closes
    c = lvu.closing_of(rows, st)
    assert c["line"] == 21.5 and c["revision"] == 2


def test_no_closing_when_a_different_line_shows_after_the_start_or_the_first_came_after_it():
    st = "2026-11-10T00:00:00Z"
    assert lvu.closing_of(_rows((20.5, _t(st, -8), 0), (24.5, _t(st, 1), 0)), st) is None
    assert lvu.closing_of(_rows((20.5, _t(st, 1), 0)), st) is None


def _discovered(con, now=NOW):
    """lc-3: run discovery to the end (head, then the back cursor) outside any fill budget, so a test of the read / stall
    rules starts with its games already discovered (as every pass after the first one does in production)."""
    import time as _time
    lc = lvu.connect()
    lvu.discover(con, lc, "nba", now, _time.time() + 60, "head")
    while not lvu.discover(con, lc, "nba", now, _time.time() + 60, "back")["done"]:
        pass
    lc.close()


def _elig_ok(lc, events):
    """el-1 eligible event rows for closings a test writes directly (fill writes them from the canonical event record)."""
    lc.executemany("INSERT INTO closings_elig (rule, league, event_id, platform, offer_id, eligible, reason, event_status, "
                   "real_start, checked_at) VALUES (?, 'nba', ?, '', '', 1, NULL, 'final', ?, ?)",
                   [(lvu.ELIG_RULE, e, st, NOW) for e, st in events])


def _seed_prior(con, n=4, lines=(20.5, 21.5, 20.5, 21.0), platform="prizepicks", variant="standard", pid=KAT, oid_pre="pp",
                stat="points"):
    """n past games (final), each with an offer whose revisions end before the start."""
    out = []
    for i in range(n):
        st = _t("2026-11-01T23:00:00Z", 48 * i)
        eid = f"nba:espn:9{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
        store.put(con, h.offer(oid=f"{oid_pre}:{i}", platform=platform, variant=variant, line=lines[i] - 1, event_id=eid,
                               player_id=pid, stat=stat, observed_at=_t(st, -10)))
        store.put(con, h.offer(oid=f"{oid_pre}:{i}", platform=platform, variant=variant, line=lines[i], event_id=eid,
                               player_id=pid, stat=stat, observed_at=_t(st, -3)))
        out.append((eid, st))
    con.commit()
    return out


def test_fill_writes_standard_closings_only_and_resumes():
    con = store.connect()
    evs = _seed_prior(con)
    # alternates on the same games: goblin, Kalshi rung, promotional - never a usual line
    for i, (eid, st) in enumerate(evs):
        store.put(con, h.offer(oid=f"gob:{i}", variant="goblin", line=15.5, event_id=eid, observed_at=_t(st, -5),
                               sides=(SideQuote("over", True), SideQuote("under", False))))
        store.put(con, h.offer(oid=f"promo:{i}", promotional=True, line=10.5, event_id=eid, observed_at=_t(st, -5)))
        store.put(con, h.kalshi_rung(19.5, 0.5, 0.55, oid=f"kalshi:K{i}", event_id=eid, observed_at=_t(st, -5)))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["events"] == 4 and r["closings"] == 4
    lcon = lvu.connect()
    got = [dict(x) for x in lcon.execute("SELECT offer_id, line, variant, start FROM closings ORDER BY start")]
    assert [g["line"] for g in got] == [20.5, 21.5, 20.5, 21.0] and {g["variant"] for g in got} == {"standard"}
    assert lvu.fill("nba", now=NOW, scon=con)["events"] == 0          # done events are not read again
    with pytest.raises(Exception):                                       # append-only
        lcon.execute("UPDATE closings SET line = 1")
    lcon.close()
    con.close()


def test_fill_skips_games_that_have_not_settled_and_stops_at_its_budget():
    con = store.connect()
    _seed_prior(con)
    store.put(con, h.event(eid="nba:espn:recent", start=_t(NOW, -1), status="in_progress"))
    con.commit()
    r = lvu.fill("nba", now=NOW, scon=con, budget_s=-1)               # lc-3: discovery is inside the budget too
    assert r["events"] == 0 and r["stopped"]                            # nothing fits: the next pass resumes
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["events"] == 4 and r["pending"] == 0 and not r["stopped"]  # the 1-h-old game is not pending
    lcon = lvu.connect()
    assert not lcon.execute("SELECT 1 FROM closings_done WHERE event_id = 'nba:espn:recent'").fetchone()
    lcon.close()
    con.close()


def _ud_event(con, i, revs):
    """One past Underdog game whose offer ud:x<i> has these revisions: [(line, hours before start, over offered, under offered)]."""
    st = _t("2026-11-01T23:00:00Z", 48 * i)
    eid = f"nba:espn:8{i}"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
    for ln, hb, ov, un in revs:
        store.put(con, h.offer(oid=f"ud:x{i}", platform="underdog", variant="balanced", line=ln, event_id=eid,
                               observed_at=_t(st, -hb), sides=(SideQuote("over", ov), SideQuote("under", un))))
    con.commit()
    return eid


def test_fill_underdog_one_sided_standard_closing_counts_and_records_its_sides():
    """lc-4 (owner 2026-11-29 item 1): a verified standard Underdog closing counts whichever sides it offered - an old
    'balanced' row offered one side at the close, a two-sided line whose sides were suspended at the lock, and a row the
    adapter stored one_sided (a balanced line, one side listed). The sides offered at the closing revision are recorded;
    alternates stay out."""
    con = store.connect()
    one = _ud_event(con, 0, [(20.5, 10, True, True), (21.5, 5, True, False), (21.5, 2, True, False)])
    lock = _ud_event(con, 1, [(21.5, 10, True, True), (21.5, 1, False, False)])
    st = _t("2026-11-01T23:00:00Z", 96)
    eid = "nba:espn:82"
    store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
    store.put(con, h.offer(oid="ud:x2", platform="underdog", variant="one_sided", line=22.5, event_id=eid,
                           observed_at=_t(st, -3), sides=(SideQuote("over", True), SideQuote("under", False)),
                           extras=(("line_type", "balanced"),)))
    store.put(con, h.offer(oid="ud:alt", platform="underdog", variant="alternate", line=25.5, event_id=eid,
                           observed_at=_t(st, -3), sides=(SideQuote("over", True), SideQuote("under", False))))
    con.commit()
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 3
    lcon = lvu.connect()
    got = {r[0]: (r[1], r[2], r[3]) for r in lcon.execute("SELECT event_id, line, variant, sides_available FROM closings")}
    miss = {r[0]: r[1] for r in lcon.execute("SELECT offer_id, reason FROM closings_miss")}
    lcon.close()
    # the lock case offered no side at its closing revision: its sides come from the earlier revision at the same line
    assert got == {one: (21.5, "balanced", "over"), lock: (21.5, "balanced", "over,under"), eid: (22.5, "one_sided", "over")}
    assert miss == {"ud:alt": "alternate"}
    con.close()


def test_one_sided_closings_feed_usual_only_for_their_own_category_and_one_game_counts_once():
    """lc-6 (owner 2026-11-30; replaces the lc-4 assertion that a one-sided closing counted toward a two-sided line's
    usual line): a two-sided current line reads only two-sided prior closings, an Over-only line only Over-only ones; the
    frozen core still counts a one_sided row (passed as its platform's standard family). One game with two two-sided
    closings counts once. A balanced Underdog row offering one side (u2: a suspension or a one-listed line, the record
    cannot tell) is unverified - preserved, in no usual line of either category."""
    lc = lvu.connect()
    rows = [("u0", "nba:espn:a0", -100, 20.5, "balanced", "over,under"), ("u1", "nba:espn:a1", -80, 21.5, "one_sided", "over"),
            ("u2", "nba:espn:a2", -60, 22.5, "balanced", "under"), ("u2b", "nba:espn:a2", -60, 30.5, "one_sided", "over"),
            ("u2c", "nba:espn:a2", -60, 22.0, "balanced", "over,under"), ("u3", "nba:espn:a3", -40, 21.0, "balanced", "over,under"),
            ("u4", "nba:espn:a4", -30, 29.5, "one_sided", "over")]
    with lc:
        for oid, e, hb, ln, v, sa in rows:
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, "
                       "line, known_at, revision, filled_at, sides_available) VALUES ('nba','underdog',?,?,'points',"
                       "'full_game',?,?,?,?,?,1,?,?)", (oid, KAT, v, e, _t(NOW, hb), ln, _t(NOW, hb - 1), NOW, sa))
        _elig_ok(lc, [(e, _t(NOW, hb)) for _, e, hb, *_ in rows])
    flt = lvu.eligible_filter(lvu._latest_elig(lc, "nba"))
    ex = {}
    prior = lvu.prior_rows(lc, KAT, "points", "full_game", "underdog", NOW, flt, ex, category=lvu.TWO_SIDED)
    u = line_usual.usual(prior, current_event="nba:espn:tonight", now=NOW)
    assert u["n"] == 3 and lvu.prior_event_count(prior, "nba:espn:tonight", NOW) == 3
    assert 30.5 not in u["lines"] and 21.5 not in u["lines"] and 29.5 not in u["lines"]
    assert 22.5 not in u["lines"] and ex == {"category_mismatch": 3, "unverified_sides": 1}
    ex1 = {}
    one = lvu.prior_rows(lc, KAT, "points", "full_game", "underdog", NOW, flt, ex1, category=lvu.ONE_OVER)
    assert sorted(p["line"] for p in one) == [21.5, 29.5, 30.5] and ex1 == {"category_mismatch": 3, "unverified_sides": 1}
    assert line_usual.usual(one, current_event="nba:espn:tonight", now=NOW)["lines"] == [21.5, 30.5, 29.5]
    assert lvu.prior_rows(lc, KAT, "points", "full_game", "underdog", NOW, flt, category=lvu.ONE_UNDER) == []
    lc.close()


def _slow(monkeypatch, slow_eid, sleep_s):
    import time as _time
    real = lvu._fill_event

    def fill_event(scon, lcon, league, eid, start, now, deadline):
        if eid == slow_eid:
            _time.sleep(sleep_s)
            return None                                          # the deadline stopped it inside its own reads
        return real(scon, lcon, league, eid, start, now, deadline)
    monkeypatch.setattr(lvu, "_fill_event", fill_event)


def test_fill_skips_an_event_that_stalls_every_pass_after_max_tries(monkeypatch):
    """One slow event never stalls the older ones: after MAX_TRIES passes in which it was the first event and used most of
    its slice without finishing, it is marked done (skipped = 1, counted) and the next pass reads the events behind it."""
    monkeypatch.setattr(lvu, "MIN_TRY_S", 0.05)
    con = store.connect()
    evs = _seed_prior(con)
    _discovered(con)
    slow = max(evs, key=lambda x: x[1])[0]                       # newest first in the fill order
    _slow(monkeypatch, slow, 0.12)
    for i in range(lvu.MAX_TRIES - 1):
        r = lvu.fill("nba", now=NOW, scon=con, budget_s=0.2)
        assert r["stopped"] and r["events"] == 0 and r["skipped"] == 0
    r = lvu.fill("nba", now=NOW, scon=con, budget_s=0.2)
    assert r["skipped"] == 1 and r["events"] == 0
    r = lvu.fill("nba", now=NOW, scon=con)
    assert r["events"] == 3 and r["closings"] == 3 and not r["stopped"]
    lcon = lvu.connect()
    assert lcon.execute("SELECT skipped FROM closings_done WHERE event_id = ?", (slow,)).fetchone()[0] == 1
    assert lcon.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == lvu.MAX_TRIES
    with pytest.raises(Exception):
        lcon.execute("DELETE FROM closings_tries")
    lcon.close()
    assert lvu.admin_summary(days=36500)["usual_line"]["closings"]["nba"]["events_skipped"] == 1
    con.close()


def test_fill_a_quick_stop_or_a_tiny_budget_is_never_an_attempt(monkeypatch):
    """A first event stopped before it used TRY_SHARE of the slice (the listing or the clock took it), or any stop under a
    slice shorter than MIN_TRY_S (a manual --budget 1), never counts: a healthy event is never skipped."""
    con = store.connect()
    evs = _seed_prior(con)
    first = max(evs, key=lambda x: x[1])[0]
    _slow(monkeypatch, first, 0.0)
    for _ in range(lvu.MAX_TRIES + 1):
        assert lvu.fill("nba", now=NOW, scon=con, budget_s=1)["skipped"] == 0           # under MIN_TRY_S
        assert lvu.fill("nba", now=NOW, scon=con, budget_s=60)["skipped"] == 0          # stopped at once: not its own time
    lcon = lvu.connect()
    assert lcon.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == 0
    lcon.close()
    con.close()


def test_fill_a_later_event_cut_by_the_deadline_is_not_an_attempt(monkeypatch):
    """Only the pass's FIRST event counts an attempt: an event reached after others used the slice is never skipped."""
    monkeypatch.setattr(lvu, "MIN_TRY_S", 0.0)
    con = store.connect()
    evs = _seed_prior(con)
    _discovered(con)
    order = sorted(evs, key=lambda x: x[1], reverse=True)
    _slow(monkeypatch, order[1][0], 0.12)
    r = lvu.fill("nba", now=NOW, scon=con, budget_s=0.2)
    assert r["events"] == 1 and r["stopped"]
    lcon = lvu.connect()
    assert lcon.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == 0
    lcon.close()
    con.close()


def _many_offers(con, n_events=2, per_event=12):
    """n_events past games, each with per_event standard PrizePicks offers (distinct players)."""
    evs = []
    for i in range(n_events):
        st = _t("2026-11-01T23:00:00Z", 48 * i)
        eid = f"nba:espn:7{i}"
        store.put(con, h.event(eid=eid, start=st, status="final", observed_at=_t(st, -30), known_at=_t(st, -30)))
        for j in range(per_event):
            store.put(con, h.offer(oid=f"m{i}:{j}", line=10.5 + j, event_id=eid, player_id=f"nba:p{j}", observed_at=_t(st, -3)))
        evs.append((eid, st))
    con.commit()
    return evs


def test_lf2_a_slow_event_resumes_where_it_stopped_and_is_never_skipped_while_it_progresses(monkeypatch):
    """lf-2 (prod 2026-11-29: the first pass spent its whole slice inside one event and wrote nothing): each pass reads a
    few identities of the event, keeps them (closings_seen, committed every SEEN_COMMIT), and the next pass resumes after
    them - so an event bigger than one slice completes over passes and is never counted as a stalled attempt."""
    import time as _time
    monkeypatch.setattr(lvu, "MIN_TRY_S", 0.0)
    monkeypatch.setattr(lvu, "SEEN_COMMIT", 2)
    real = lvu._fill_identity
    calls = []

    def slow_identity(*a, **k):                          # each identity read takes 30 ms
        calls.append(a[7])
        _time.sleep(0.03)
        return real(*a, **k)
    monkeypatch.setattr(lvu, "_fill_identity", slow_identity)
    con = store.connect()
    evs = _many_offers(con, n_events=1, per_event=12)
    passes, total = 0, None
    while passes < 20:
        passes += 1
        r = lvu.fill("nba", now=NOW, scon=con, budget_s=0.12)
        assert r["skipped"] == 0
        if r["events"] == 1:
            total = r["closings"]
            break
        assert r["stopped"]                              # lc-3: a pass may end in discovery before it reaches the event
        if "stopped_event" in r:
            assert r["stopped_event"]["event_id"] == evs[0][0] and r["stopped_event"]["progress"] >= 1
    assert total == 12 and passes > 1                    # finished over several passes
    assert len(calls) == len(set(calls)) == 12           # every identity read exactly once across the passes
    lcon = lvu.connect()
    assert lcon.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == 0
    assert lcon.execute("SELECT COUNT(*) FROM closings_seen").fetchone()[0] == 12
    with pytest.raises(Exception):
        lcon.execute("DELETE FROM closings_seen")        # append-only
    lcon.close()
    con.close()


def test_lf2_a_pass_that_reads_nothing_still_counts_an_attempt(monkeypatch):
    """The stall rule stays for a truly stuck event: no identity read in a pass that used its slice -> an attempt."""
    monkeypatch.setattr(lvu, "MIN_TRY_S", 0.05)
    con = store.connect()
    evs = _seed_prior(con)
    _discovered(con)
    slow = max(evs, key=lambda x: x[1])[0]
    import time as _time

    def stuck(scon, lcon, league, eid, start, now, deadline):
        if eid == slow:
            _time.sleep(0.12)
            return {"stopped": True, "progress": 0}
        return None
    monkeypatch.setattr(lvu, "_fill_event", stuck)
    r = lvu.fill("nba", now=NOW, scon=con, budget_s=0.2)
    assert r["stopped"] and r["stopped_event"] == {"event_id": slow, "progress": 0}
    lcon = lvu.connect()
    assert lcon.execute("SELECT COUNT(*) FROM closings_tries").fetchone()[0] == 1
    lcon.close()
    con.close()


def test_lf2_fill_summary_reaches_the_settle_post_stages():
    from sports import worker
    c = worker._closings_counters({"nba": {"events": 0, "closings": 0, "idents_read": 7, "stopped": True, "listing_s": 1.2,
                                           "stopped_event": {"event_id": "e", "progress": 7}, "junk": "x" * 9999}})
    assert c == {"nba": {"events": 0, "closings": 0, "idents_read": 7, "stopped": True, "listing_s": 1.2,
                         "stopped_event": {"event_id": "e", "progress": 7}}}
    assert worker._closings_counters({"error": "boom"}) == {"error": "boom"} and worker._closings_counters(None) is None


def test_flag_off_fill_does_nothing(monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert lvu.fill("nba", now=NOW) == {"league": "nba", "on": False}
    assert not lvu.db_path().exists()


# -------------------------------------------------------------------------------------------------- usual + reasons
def test_usual_events_are_exactly_the_games_behind_usual():
    prior = [{"event": f"e{i}", "start": f"2026-10-{i + 1:02d}T10:00:00Z", "line": 10.0 + i, "seen": "x", "line_type": "standard"}
             for i in range(14)] + [{"event": "cur", "start": "2026-10-20T10:00:00Z", "line": 30.0, "line_type": "standard"}]
    u = line_usual.usual(prior, "cur", NOW)
    evs = lvu.usual_events(prior, "cur", NOW)
    assert len(evs) == u["n"] == 10 and evs[0] == "e4" and evs[-1] == "e13"


class FakeGames:
    def __init__(self, rows=(), played=None, games=None, pc=None):
        self.rows, self._played, self._games, self._pc = list(rows), played or {}, games or {}, pc or {}

    def player_rows(self, pid, before, limit=40):
        return [r for r in self.rows if r["start"] < before]

    def played(self, athletes, events):
        return self._played

    def game(self, e):
        return self._games.get(e)

    def pickcenter(self, e, cut):
        r = self._pc.get(e)
        return r if r and r["observed_at"] <= cut else None

    def close(self):
        pass


def _pass(inj=None, desig=None, gs=None):
    ev = h.event(eid="nba:espn:tonight", start=TONIGHT)            # NY @ BOS
    p = lvu.BoardPass("nba", NOW, {"nba:espn:tonight": ("rid", ev, {})}, {}, {KAT: h.NY, BRUNSON: h.NY},
                      {h.NY: {KAT, BRUNSON}}, inj or {}, desig or {}, {}, lambda x: "Jalen Brunson")
    prior_starts = {f"nba:espn:9{i}": _t("2026-11-01T23:00:00Z", 48 * i) for i in range(4)}
    u = {"usual": 21.0, "n": 4, "lines": [20.5, 21.5, 20.5, 21.5]}
    p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)] = (u, list(prior_starts), prior_starts)
    p.gs = gs or FakeGames()
    return p


def _inj(observed_at, status="out"):
    return types.SimpleNamespace(present="yes", status=status, as_of="2026-11-19T15:00:00Z", observed_at=observed_at)


DESIG = {"fantasy_status": "OUT", "espn_date": "2026-11-19T15:00:00Z", "return_date": "2026-11-25"}


def _mate_played():
    return {("3934672", f"9{i}"): 1 for i in range(4)}


def test_teammate_ruled_out_who_played_in_those_games_is_a_reason():
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.played_idx = p.gs.played(None, None)
    out = p.player(KAT, [])
    b = out[0]["b"]
    assert b["dir"] == "above" and b["explained"] is True
    r = b["reasons"][0]
    assert r["code"] == "teammate_out" and "Jalen Brunson" in r["text"] and "4 of the 4 games" in r["text"]
    assert not lvu.HEDGE.search(r["text"])


def test_tp1_nfl_teammate_out_counts_only_offensive_skill_positions_and_names_the_position():
    """tp-1 (live 2026-11-30: a QB rushing line was 'explained' by a ruled-out safety): for NFL props, which are all offense,
    only a ruled-out QB / RB / FB / WR / TE teammate is a reason; a defensive, special-teams or unknown-position teammate never is."""
    for pos, want in (("S", False), ("CB", False), ("K", False), (None, False), ("", False), ("WR", True), ("te", True)):
        p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
        p.league, p.position = "nfl", (lambda _pid, pos=pos: pos)
        p.played_idx = p.gs.played(None, None)
        rs = [r for r in p.player(KAT, [])[0]["b"]["reasons"] if r["code"] == "teammate_out"]
        assert bool(rs) is want, pos
        if want:
            assert f"({pos.upper()})" in rs[0]["text"]


def test_tp1_nba_teammate_out_keeps_any_rotation_player_and_shows_a_known_position():
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.position = lambda _pid: "PG"
    p.played_idx = p.gs.played(None, None)
    r = p.player(KAT, [])[0]["b"]["reasons"][0]
    assert r["code"] == "teammate_out" and "Jalen Brunson (PG)" in r["text"]


def test_leakage_an_injury_first_seen_after_the_start_or_the_build_is_ignored():
    for seen in (_t(TONIGHT, 1), _t(NOW, 1)):
        p = _pass({BRUNSON: _inj(seen)}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
        p.played_idx = p.gs.played(None, None)
        b = p.player(KAT, [])[0]["b"]
        assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False


def test_questionable_or_undesignated_teammates_are_never_a_reason():
    for inj, desig in ((_inj("2026-11-19T16:00:00Z", "questionable"), DESIG),
                       (_inj("2026-11-19T16:00:00Z"), {"fantasy_status": "QUESTIONABLE", "espn_date": DESIG["espn_date"],
                                                       "return_date": "2026-11-25"})):
        p = _pass({BRUNSON: inj}, {BRUNSON: desig}, FakeGames(played=_mate_played()))
        p.played_idx = p.gs.played(None, None)
        assert p.player(KAT, [])[0]["b"]["reasons"] == []


def test_teammate_who_did_not_play_in_those_games_is_not_a_reason():
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG},
              FakeGames(played={("3934672", "90"): 1, ("3934672", "91"): 0}))
    p.played_idx = p.gs.played(None, None)
    assert p.player(KAT, [])[0]["b"]["reasons"] == []


def _games(mins, pts, n=8):
    """His box scores before tonight, newest first: 3 recent games with no line, then the 4 usual-line games (nba:espn:90..93),
    then older ones."""
    out = []
    for i in range(n):
        if i < 3:
            eid, st = f"nba:espn:r{i}", _t("2026-11-14T23:00:00Z", -48 * i)
        elif i < 7:
            eid, st = f"nba:espn:9{6 - i}", _t("2026-11-01T23:00:00Z", 48 * (6 - i))
        else:
            eid, st = f"nba:espn:8{i}", _t("2026-10-20T23:00:00Z", -48 * i)
        out.append({"event_id": eid, "start_utc": st, "participation": "played", "parts": {"min": mins[i], "fga": 15,
                    "fta": 4, "tov": 2}, "values": {"points": pts[i]}, "team": {"team_id": h.NY}})
    return out


def test_minutes_and_form_reasons_compare_recent_games_with_those_games():
    p = _pass()
    games = _games([38, 38, 38, 24, 24, 24, 24, 24], [30, 29, 31, 28, 20, 20, 20, 20])
    b = p.player(KAT, games)[0]["b"]
    codes = [r["code"] for r in b["reasons"]]
    assert "form_up" in codes and "minutes_up" in codes
    mu = next(r for r in b["reasons"] if r["code"] == "minutes_up")
    assert mu["text"] == "38 minutes a game over the last 3 vs 24 in the games behind the usual line"
    assert all(r["used"] is False for r in b["reasons"])                 # no lu-1 fact is proven a live-model input


def test_reason_texts_are_gender_neutral_and_never_used():
    """Member text never says his / her / he / she in a generic template; every reason is used = False."""
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.played_idx = p.gs.played(None, None)
    games = _games([38, 38, 38, 24, 24, 24, 24, 24], [30, 29, 31, 28, 20, 20, 20, 20])
    b = p.player(KAT, games)[0]["b"]
    assert len(b["reasons"]) >= 3
    for r in b["reasons"]:
        assert not re.search(r"\b(his|her|he|she|him)\b", r["text"], re.I), r["text"]
        assert r["used"] is False
    src = (ROOT / "sports" / "line_vs_usual.py").read_text(encoding="utf-8")
    assert "USED" not in src.split("def _facts", 1)[1].split("def finish", 1)[0]


def test_box_scores_after_the_build_never_feed_a_fact():
    """form / minutes / usage use only games that started before the build and whose final stats were observed by it: a
    game whose box score was observed after the build is not one of 'the last 3'."""
    p = _pass()
    games = _games([38, 38, 38, 24, 24, 24, 24, 24], [30, 29, 31, 28, 20, 20, 20, 20])
    for g in games[:3]:
        g["observed_at"] = _t(NOW, 2)                                    # seen after this build: not known at grade time
    b = p.player(KAT, games)[0]["b"]
    assert not {r["code"] for r in b["reasons"]} & {"minutes_up", "usage_up", "form_up"}
    for g in games:
        g["observed_at"] = _t(g["start_utc"], 3)
    assert {"minutes_up", "form_up"} <= {r["code"] for r in p.player(KAT, games)[0]["b"]["reasons"]}


def test_game_store_rows_are_completed_games_only(tmp_path):
    """role_up reads the game store's starter flags of COMPLETED games only: a game in progress never counts."""
    from sports.games import store as game_store
    gs = lvu.GameStore("nba")
    gs.db = game_store.connect(path=tmp_path / "games.db", dsn="")
    for i, done in enumerate((1, 1, 0)):
        st = _t(NOW, -48 * (3 - i)) if done else _t(NOW, -1)
        gs.db.execute("INSERT INTO sports_game_games (league, event_id, start, completed) VALUES (?,?,?,?)",
                      ("nba", f"g{i}", st, done))
        gs.db.execute("INSERT INTO sports_game_players (league, event_id, athlete_id, team_id, starter, played) "
                      "VALUES (?,?,?,?,?,?)", ("nba", f"g{i}", "3134907", "18", 1, 1))
    gs.db.commit()
    assert [r["event"] for r in gs.player_rows(KAT, NOW)] == ["g1", "g0"]
    gs.close()


def test_reasons_pointing_the_other_way_are_dropped():
    p = _pass()
    b = p.player(KAT, _games([24] * 8, [10] * 8))[0]["b"]          # form_down on a line above usual: not a reason
    assert b["dir"] == "above" and b["reasons"] == []


def test_pace_and_favourite_from_pickcenter_as_of_each_start():
    games = {f"9{i}": {"home_id": "18", "away_id": "2", "start": _t("2026-11-01T23:00:00Z", 48 * i)} for i in range(4)}
    pc = {f"9{i}": {"total": 220.0, "home_ml": 110, "away_ml": -130, "observed_at": _t(games[f"9{i}"]["start"], -2),
                    "provider": "DraftKings"} for i in range(4)}
    pc["tonight"] = {"total": 234.5, "home_ml": 200, "away_ml": -250, "observed_at": _t(NOW, -1), "provider": "DraftKings"}
    rows = [{"event": f"9{i}", "start": games[f"9{i}"]["start"], "starter": 1, "played": 1, "team": "18"} for i in range(4)]
    p = _pass(gs=FakeGames(rows=rows, games=games, pc=pc))
    b = p.player(KAT, [])[0]["b"]
    codes = {r["code"]: r["text"] for r in b["reasons"]}
    assert codes["pace_up"] == "Game total 234.5 on 2026-11-20 (DraftKings) vs 220 median in the 4 games behind the usual line"
    assert codes["favourite_more"].startswith("Team win chance 68.2% on 2026-11-20 (moneyline, DraftKings) vs 45.7% median in the 4 games behind")


def test_a_pickcenter_row_seen_after_a_past_start_is_never_used():
    games = {f"9{i}": {"home_id": "18", "away_id": "2", "start": _t("2026-11-01T23:00:00Z", 48 * i)} for i in range(4)}
    pc = {f"9{i}": {"total": 220.0, "home_ml": 110, "away_ml": -130, "observed_at": _t(games[f"9{i}"]["start"], 1),
                    "provider": "DraftKings"} for i in range(4)}                  # each seen after its game started
    pc["tonight"] = {"total": 234.5, "home_ml": 200, "away_ml": -250, "observed_at": _t(NOW, -1), "provider": "DraftKings"}
    rows = [{"event": f"9{i}", "start": games[f"9{i}"]["start"], "starter": 1, "played": 1, "team": "18"} for i in range(4)]
    p = _pass(gs=FakeGames(rows=rows, games=games, pc=pc))
    assert not {r["code"] for r in p.player(KAT, [])[0]["b"]["reasons"]} & {"pace_up", "favourite_more"}


def test_slate_repriced_from_peers():
    p = _pass()
    p.peers[("nba:espn:tonight", "prizepicks")] = {**{f"x{i}": [0.12] for i in range(5)}, KAT: [0.26]}
    b = p.player(KAT, [])[0]["b"]
    assert [r["code"] for r in b["reasons"]] == ["slate_repriced"] and "5 other players" in b["reasons"][0]["text"]


def test_slate_peers_count_players_not_lines():
    """One teammate with four moved lines is one peer: below SLATE_MIN_PEERS, no slate reason."""
    p = _pass()
    p.peers[("nba:espn:tonight", "prizepicks")] = {"x1": [0.2, 0.3, 0.25, 0.4], "x2": [0.2], KAT: [0.26]}
    assert p.player(KAT, [])[0]["b"]["reasons"] == []


def test_facts_only_for_his_next_game():
    """A later game on the slate (NFL looks 8 days ahead) shows its gap with no recency / injury facts."""
    p = _pass({BRUNSON: _inj("2026-11-19T16:00:00Z")}, {BRUNSON: DESIG}, FakeGames(played=_mate_played()))
    p.played_idx = p.gs.played(None, None)
    later = h.event(eid="nba:espn:later", start="2026-11-22T23:00:00Z")
    p.events["nba:espn:later"] = ("rid", later, {})
    u, evs, starts = p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)]
    p.keys[(KAT, "points", "full_game", "prizepicks", "nba:espn:later", 26.5)] = (u, evs, starts)
    got = {e["e"]: e["b"] for e in p.player(KAT, [])}
    assert [r["code"] for r in got["nba:espn:tonight"]["reasons"]] == ["teammate_out"]
    assert got["nba:espn:later"]["dir"] == "above" and got["nba:espn:later"]["reasons"] == []


def test_a_team_change_alone_never_explains_a_move():
    """team_changed is not emitted: a trade has no direction of its own here, so it never marks a move explained."""
    p = _pass()
    games = _games([24] * 8, [21] * 8)
    for g in games[3:7]:
        g["team"] = {"team_id": h.BOS}                                  # the games behind the usual line were for another team
    b = p.player(KAT, games)[0]["b"]
    assert b["dir"] == "above" and b["reasons"] == [] and b["explained"] is False


# --------------------------------------------------------------------------------------------------------- side store
def test_side_store_inserts_on_change_only():
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    k = (KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)
    u = {"usual": 21.0, "n": 4}
    b1 = line_usual.block(26.5, u, [])
    b2 = line_usual.block(26.5, u, [{"code": "form_up", "text": "Averaged 30 over his last 5", "source": "box"}])
    still = line_usual.block(21.5, u, [])
    k2 = k[:5] + (21.5,)
    fcs = {k: ("fc-1", "sm-1", "over")}
    assert lvu.write_side("nba", [(k, b1), (k2, still)], ev, NOW, fcs) == 2  # every line with a usual line, moved or not
    assert lvu.write_side("nba", [(k, b1), (k2, still)], ev, NOW, fcs) == 0
    assert lvu.write_side("nba", [(k, b2)], ev, NOW) == 1
    lcon = lvu.connect()
    rows = [dict(r) for r in lcon.execute("SELECT key, dir, explained, codes, start, at, forecast_id, model_version, model_side "
                                          "FROM side ORDER BY id")]
    assert rows[0] == {"key": f"prizepicks|{KAT}|points|full_game", "dir": "above", "explained": 0, "codes": "",
                       "start": TONIGHT, "at": NOW, "forecast_id": "fc-1", "model_version": "sm-1", "model_side": "over"}
    assert rows[1]["dir"] is None and rows[1]["explained"] is None
    assert rows[2]["codes"] == "form_up" and rows[2]["explained"] == 1
    with pytest.raises(Exception):
        lcon.execute("DELETE FROM side")
    with pytest.raises(Exception):
        lcon.execute("UPDATE side SET dir = NULL")
    lcon.close()
    s = lvu.admin_summary(days=36500)                                  # latest row per (sport, key, event, line): 26.5 is explained now
    assert s["usual_line"]["sports"]["nba"]["lines"] == 2 and s["usual_line"]["sports"]["nba"]["moved"] == 1 and s["usual_line"]["sports"]["nba"]["rows"] == 3
    assert s["usual_line"]["sports"]["nba"]["unexplained_rate"] == 0.0 and s["usual_line"]["latest_unexplained"] == []
    assert s["usual_line"]["sports"]["nba"]["codes"] == {"form_up": 1}


EV1 = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
K1 = (KAT, "points", "full_game", "prizepicks", "nba:espn:tonight", 26.5)
FORM = [{"code": "form_up", "text": "Averaged 30 over the last 5 games", "source": "box scores"}]


def _side_rows():
    lcon = lvu.connect()
    try:
        return [dict(r) for r in lcon.execute("SELECT dir, codes, usual, n, gap, explained, start, at FROM side ORDER BY id")]
    finally:
        lcon.close()


def test_side_store_a_b_a_writes_three_rows_and_the_latest_equals_the_card():
    """The shared rule compares with the LATEST row, not with all history: A -> B -> A is three rows."""
    u = {"usual": 21.0, "n": 4}
    a, b = line_usual.block(26.5, u, FORM), line_usual.block(26.5, u, [])
    for i, blk in enumerate((a, b, a)):
        assert lvu.write_side("nba", [(K1, blk)], EV1, _t(NOW, i)) == 1
    assert lvu.write_side("nba", [(K1, a)], EV1, _t(NOW, 3)) == 0             # same as the latest row: nothing
    rows = _side_rows()
    assert [(r["codes"], r["explained"]) for r in rows] == [("form_up", 1), ("", 0), ("form_up", 1)]
    assert rows[-1]["at"] == _t(NOW, 2) and rows[-1]["start"] == TONIGHT
    s = lvu.admin_summary(days=36500)
    assert s["usual_line"]["sports"]["nba"]["explained"] == 1 and s["usual_line"]["sports"]["nba"]["unexplained"] == 0
    assert s["usual_line"]["sports"]["nba"]["unexplained_rate"] == 0.0


def test_side_store_moved_then_unmoved_gets_a_dir_null_row():
    moved = line_usual.block(26.5, {"usual": 21.0, "n": 4}, [])
    unmoved = line_usual.block(26.5, {"usual": 26.0, "n": 5}, [])                # the usual line caught up
    assert unmoved["dir"] is None
    assert lvu.write_side("nba", [(K1, moved)], EV1, NOW) == 1
    assert lvu.write_side("nba", [(K1, unmoved)], EV1, _t(NOW, 1)) == 1
    rows = _side_rows()
    assert rows[-1]["dir"] is None and rows[-1]["explained"] is None and rows[-1]["usual"] == 26.0
    s = lvu.admin_summary(days=36500)
    assert s["usual_line"]["sports"]["nba"]["moved"] == 0 and s["usual_line"]["latest_unexplained"] == []


def test_side_store_usual_n_or_gap_change_with_the_same_dir_and_codes_is_a_row():
    u1, u2 = {"usual": 21.0, "n": 4}, {"usual": 21.5, "n": 5}                    # a new prior closing landed
    assert lvu.write_side("nba", [(K1, line_usual.block(26.5, u1, []))], EV1, NOW) == 1
    assert lvu.write_side("nba", [(K1, line_usual.block(26.5, u2, []))], EV1, _t(NOW, 1)) == 1
    rows = _side_rows()
    assert [(r["usual"], r["n"], r["gap"]) for r in rows] == [(21.0, 4, 5.5), (21.5, 5, 5.0)]


def test_side_rows_carry_the_attached_forecast_from_the_build(monkeypatch):
    """forecast_of: the quote's attached forecast id, its model version and its board lean (results_public.lean_side)."""
    fc = {"f1": {"p_over": 0.58, "p_under": 0.42, "projection_mean": 28.0, "line": 26.5, "model_version": "sm-1"}}
    assert lvu.forecast_of({"forecast_id": "f1"}, fc) == ("f1", "sm-1", "over")
    assert lvu.forecast_of({"forecast_id": None}, fc) == (None, None, None)
    assert lvu.forecast_of({"forecast_id": "gone"}, fc) == ("gone", None, None)


def test_admin_route_is_admin_only():
    from sports import web
    assert web.ROUTES["/api/sports/admin/line_usual"][1] == web.ADMIN


# ------------------------------------------------------------------------------------------------- build integration
@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(snapshots, "now_utc", lambda: "2026-11-20T18:00:05Z")
    con = store.connect()
    for t in h.NBA_TEAMS:
        store.put(con, Team(team_id=f"nba:team:espn:{t['id']}", league="nba", abbr=t["abbr"], name=t["name"],
                            observed_at=h.T0, known_at=h.T0))
    for pid, name in ((KAT, "Karl-Anthony Towns"), (BRUNSON, "Jalen Brunson")):
        store.put(con, Player(player_id=pid, league="nba", name=name, position="C", status="active", observed_at=h.T0,
                              known_at=h.T0))
        store.put(con, Membership(player_id=pid, team_id=h.NY, valid_from="2026-07-01T00:00:00Z", source="espn",
                                  observed_at=h.T0, known_at=h.T0))
    _seed_prior(con)
    _seed_prior(con, platform="underdog", variant="balanced", oid_pre="ud", lines=(20.5, 20.5, 20.5, 20.5))
    store.put(con, h.event(eid="nba:espn:tonight", start=TONIGHT, observed_at=_t(NOW, -5), known_at=_t(NOW, -5)))
    store.put(con, h.offer(oid="pp:t", line=26.5, event_id="nba:espn:tonight", observed_at=_t(NOW, -1), listed_start_utc=TONIGHT))
    store.put(con, h.offer(oid="ud:t", platform="underdog", variant="balanced", line=20.5, event_id="nba:espn:tonight",
                           observed_at=_t(NOW, -1), listed_start_utc=TONIGHT))
    store.put(con, h.offer(oid="pp:g", variant="goblin", line=22.5, event_id="nba:espn:tonight", observed_at=_t(NOW, -1),
                           sides=(SideQuote("over", True), SideQuote("under", False)), listed_start_utc=TONIGHT))
    con.commit()
    assert lvu.fill("nba", now=NOW, scon=con)["closings"] == 8
    yield con
    con.close()


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*.json"))}


def test_build_puts_the_block_in_the_player_file_and_changes_nothing_else(world, monkeypatch, tmp_path):
    root = snapshots.snap_root() / "nba"
    snapshots.build(world, "nba", now=NOW, results=False)
    on = _files(root)
    pf = json.loads(on[f"players/{snapshots.safe_name(KAT)}.json"])
    ents = {(e["p"], e["b"]["line"]): e for e in pf["line_vs_usual"]}
    # moved lines only in the member player file: the unmoved Underdog 20.5 (usual 20.5) and the goblin line are absent
    assert set(ents) == {("prizepicks", 26.5)}
    pp = ents[("prizepicks", 26.5)]["b"]
    assert pp["usual"] == 20.88 and pp["n"] == 4 and pp["dir"] == "above"
    assert all(r["used"] is False for r in pp["reasons"])
    man = json.loads(on["manifest.json"])["line_usual"]
    assert man["with_usual"] == 2 and man["moved"] == 1 and man["side_rows"] == 2
    lc = lvu.connect()
    side = {r["platform"]: dict(r) for r in lc.execute("SELECT platform, dir, usual, start, at FROM side")}
    lc.close()
    assert set(side) == {"prizepicks", "underdog"}                         # the side store still logs every line
    assert side["underdog"]["dir"] is None and side["underdog"]["usual"] == 20.5 and side["prizepicks"]["start"] == TONIGHT
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    for p in root.rglob("*.json"):
        p.unlink()
    snapshots.build(world, "nba", now=NOW, results=False)
    off = _files(root)
    assert set(on) == set(off)
    for name in on:                                                     # weight 0: only the player file + manifest differ
        if name.startswith("players/"):
            a, b = json.loads(on[name]), json.loads(off[name])
            a.pop("line_vs_usual", None)
            assert a == b and "line_vs_usual" not in b
            assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        elif name == "manifest.json":
            a, b = json.loads(on[name]), json.loads(off[name])
            assert "line_usual" not in b
            for x in ("line_usual", "build_s", "build_rss_mb", "build_stage_s", "player_context"):   # timings
                a.pop(x, None), b.pop(x, None)
            assert a == b
        else:
            assert on[name] == off[name], name
    assert lvu.connect().execute("SELECT COUNT(*) FROM side").fetchone()[0] == 2   # off: no side row


def test_flag_off_player_file_is_byte_identical_to_a_build_without_closings(world, monkeypatch):
    """Off = today's output: the player file bytes equal a build where lu-1 had nothing to say."""
    root = snapshots.snap_root() / "nba"
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    snapshots.build(world, "nba", now=NOW, results=False)
    off = _files(root)
    lvu.db_path().unlink()
    for x in ("-wal", "-shm"):
        Path(str(lvu.db_path()) + x).unlink(missing_ok=True)
    monkeypatch.delenv("SCOUT_LINE_USUAL")
    snapshots.build(world, "nba", now=NOW, results=False)
    on_empty = _files(root)
    for name in off:
        if name.startswith("players/"):
            assert off[name] == on_empty[name], name


def test_settle_post_runs_the_bounded_closings_step(monkeypatch):
    import time
    from sports import worker
    from sports.model import learning
    monkeypatch.setattr(learning, "on_settled", lambda con, deadline=None: {})
    monkeypatch.setattr(lvu, "fill", lambda lg, _f=lvu.fill, **k: _f(lg, now=NOW, **k))
    con = store.connect()
    _seed_prior(con)
    out = worker._post_settle(["nba"], con, [], time.time(), "settle_post_stages.json", budget_s=600, ledger=False)
    assert out["line_closings"]["nba"]["closings"] == 4
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert "line_closings" not in worker._post_settle(["nba"], con, [], time.time(), "settle_post_stages.json", budget_s=600,
                                                      ledger=False)
    con.close()


def test_closings_slice_is_bounded_with_and_without_a_job_budget(monkeypatch):
    """settle-post (--budget-s) gives CLOSINGS_SHARE of its budget, at most CLOSINGS_BUDGET_S; a manual `settle` without
    --no-post (no budget) gives CLOSINGS_MANUAL_S in total, split over the NBA / NFL leagues asked for."""
    from sports import worker
    got = []
    monkeypatch.setattr(lvu, "fill", lambda lg, budget_s=None, scon=None: got.append((lg, budget_s)) or {})
    for budget, leagues, want in ((600, ["nba"], 120.0), (100, ["nba", "nfl"], 10.0), (None, ["nba", "nfl"], 15.0),
                                  (None, ["nba", "wnba"], 30.0), (10_000, ["nba"], worker.CLOSINGS_BUDGET_S)):
        got.clear()
        worker._line_closings(leagues, None, {}, budget)
        assert got and all(b == want for _, b in got), (budget, leagues, got)
    assert worker.CLOSINGS_MANUAL_S <= worker.CLOSINGS_BUDGET_S


def test_board_pass_side_rows_carry_the_quote_forecast_and_its_lean(world):
    """load(markets_rows, forecasts) -> player() -> finish(): the stored side row of a line carries the forecast attached to
    that quote at this pass, its model version and its board lean (results_public.lean_side); a quote with none, NULLs."""
    ev = h.event(eid="nba:espn:tonight", start=TONIGHT)
    rows = {"k": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game", "quotes": [
        {"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 26.5, "forecast_id": "fc-pp"},
        {"platform": "underdog", "variant": "balanced", "sides": S2, "line": 20.5, "forecast_id": None}]}}
    fcs = {"fc-pp": {"p_over": 0.41, "p_under": 0.59, "projection_mean": 24.0, "line": 26.5, "model_version": "sm-1"}}
    p = lvu.BoardPass("nba", NOW, {"nba:espn:tonight": ("rid", ev, {})}, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {},
                      lambda x: x).load(rows, fcs)
    assert [e["p"] for e in p.player(KAT, [])] == ["prizepicks"]              # moved lines only in the player file
    assert p.finish()["side_rows"] == 2
    lc = lvu.connect()
    got = {r["platform"]: (r["forecast_id"], r["model_version"], r["model_side"], r["dir"])
           for r in lc.execute("SELECT platform, forecast_id, model_version, model_side, dir FROM side")}
    lc.close()
    assert got == {"prizepicks": ("fc-pp", "sm-1", "under", "above"), "underdog": (None, None, None, None)}



# --------------------------------------------------------------------------- forecast revision + offer identity (2026-11-29)
def test_board_pass_side_rows_store_the_graded_offer_id_revision_and_observed_time(world):
    """The unit of record (PREREG_LX2_AMEND1 #3): the side row keeps the graded quote's own offer id, revision, observed
    time and variant next to the forecast id / original side; the player file entry names the forecast it was built beside."""
    ev = h.event(eid="nba:espn:tonight", start=TONIGHT)
    rows = {"k": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game", "quotes": [
        {"platform": "prizepicks", "variant": "standard", "sides": S2, "line": 26.5, "forecast_id": "fc-pp", "offer_id": "pp:t",
         "revision": 3, "observed_at": _t(NOW, -1)}]}}
    fcs = {"fc-pp": {"p_over": 0.41, "p_under": 0.59, "projection_mean": 24.0, "line": 26.5, "model_version": "sm-1",
                     "forecast_at": _t(NOW, -2), "for_revision": 3}}
    p = lvu.BoardPass("nba", NOW, {"nba:espn:tonight": ("rid", ev, {})}, {}, {KAT: h.NY}, {h.NY: {KAT}}, {}, {}, {},
                      lambda x: x).load(rows, fcs)
    ent = p.player(KAT, [])[0]
    assert ent["f"] == "fc-pp"
    p.finish()
    lc = lvu.connect()
    r = dict(lc.execute("SELECT * FROM side").fetchone())
    f = dict(lc.execute("SELECT * FROM side_fc").fetchone())
    lc.close()
    assert (r["forecast_id"], r["model_side"], r["offer_id"], r["offer_revision"], r["offer_observed_at"], r["variant"]) == \
        ("fc-pp", "under", "pp:t", 3, _t(NOW, -1), "standard")
    assert (f["forecast_id"], f["model_side"], f["forecast_at"], f["for_revision"], f["offer_revision"]) == \
        ("fc-pp", "under", _t(NOW, -2), 3, 3)


def test_a_later_forecast_revision_is_appended_and_never_rewrites_the_original_side():
    """The six-field side rule ignores forecast fields (shared rule, unchanged): a new forecast revision that flips the side on
    an unchanged state appends a side_fc row; the earlier side row keeps the side its own revision chose."""
    b = line_usual.block(26.5, {"usual": 21.0, "n": 4}, [])
    off1 = {"offer_id": "pp:t", "offer_revision": 1, "offer_observed_at": _t(NOW, -3), "variant": "standard"}
    off2 = dict(off1, offer_revision=2, offer_observed_at=_t(NOW, -1))
    assert lvu.write_side("nba", [(K1, b)], EV1, NOW, {K1: ("fc-1", "sm-1", "over")}, {K1: off1}) == 1
    assert lvu.write_side("nba", [(K1, b)], EV1, _t(NOW, 1), {K1: ("fc-1", "sm-1", "over")}, {K1: off1}) == 0
    assert lvu.write_side("nba", [(K1, b)], EV1, _t(NOW, 2), {K1: ("fc-2", "sm-1", "under")}, {K1: off2}) == 0
    lc = lvu.connect()
    side = [dict(r) for r in lc.execute("SELECT forecast_id, model_side, offer_revision FROM side ORDER BY id")]
    fc = [dict(r) for r in lc.execute("SELECT forecast_id, model_side, offer_revision, at FROM side_fc ORDER BY id")]
    with pytest.raises(Exception):
        lc.execute("UPDATE side_fc SET model_side = 'over'")
    lc.close()
    assert side == [{"forecast_id": "fc-1", "model_side": "over", "offer_revision": 1}]
    assert [(x["forecast_id"], x["model_side"], x["offer_revision"]) for x in fc] == [("fc-1", "over", 1), ("fc-2", "under", 2)]


def test_every_reason_is_context_with_no_recorded_contribution():
    p = _pass()
    games = _games([36] * 3 + [28] * 5, [30] * 8)
    for e in p.player(KAT, games):
        assert all(r["used"] is False for r in e["b"]["reasons"])
    lvu.connect().close()
    assert "weight 0" in lvu.admin_summary(days=36500)["usual_line"]["reasons_role"]


# ------------------------------------------------------------------------------------------------- closing comparison
CMP_EV = "nba:espn:cmp"
CMP_START = "2026-11-20T23:00:00Z"


def _cmp_world(closings=(), misses=(), side=(), start=CMP_START, skipped=0, elig=True):
    """closings: (offer_id, line, known_at[, variant]); misses: (offer_id, reason[, variant]); side: (line, at, model_side,
    offer_id)."""
    lc = lvu.connect()
    with lc:
        for c in closings:
            oid, line, kt = c[:3]
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
                       "known_at, revision, filled_at, sides_available) VALUES ('nba','prizepicks',?,?,'points','full_game',"
                       "?,?,?,?,?,4,?,?)", (oid, KAT, c[3] if len(c) > 3 else "standard", CMP_EV, start, line, kt, NOW,
                                            c[4] if len(c) > 4 else "over,under"))     # lc-6: sides recorded (two-sided)
        for m in misses:
            lc.execute("INSERT INTO closings_miss (league, platform, offer_id, event_id, player_id, stat, scope, variant, reason, "
                       "filled_at) VALUES ('nba','prizepicks',?,?,?,'points','full_game',?,?,?)",
                       (m[0], CMP_EV, KAT, m[2] if len(m) > 2 else "standard", m[1], NOW))
        lc.execute("INSERT INTO closings_done (league, event_id, start, offers, closings, done_at, skipped) VALUES "
                   "('nba',?,?,1,1,?,?)", (CMP_EV, start, NOW, skipped))
        if elig:                                     # lc-4: the game's el-1 row (final, real start = the read start)
            _elig_ok(lc, [(CMP_EV, start)])
    lc.close()
    ev = {CMP_EV: ("rid", h.event(eid=CMP_EV, start=CMP_START), {})}
    for line, at, ms, oid in side:
        k = (KAT, "points", "full_game", "prizepicks", CMP_EV, line)
        b = line_usual.block(line, {"usual": line - 5, "n": 4}, [])
        lvu.write_side("nba", [(k, b)], ev, at, {k: ("fc-" + str(line), "sm-1", ms)},
                       {k: {"offer_id": oid, "offer_revision": 2, "offer_observed_at": at, "variant": "standard",
                            "sides_available": "over,under"}})


def _cmp():
    lc = lvu.connect()
    try:
        assert lvu.compare_done(lc, "nba", "2026-11-21T06:00:00Z") == 1
        return {r["line"]: dict(r) for r in lc.execute("SELECT * FROM closing_cmp")}
    finally:
        lc.close()


def test_toward_side_is_movement_for_over_and_minus_movement_for_under():
    assert lvu.toward("over", 1.0) == 1.0 and lvu.toward("over", -1.0) == -1.0
    assert lvu.toward("under", 1.0) == -1.0 and lvu.toward("under", -1.0) == 1.0
    assert lvu.toward("over", 0.0) == 0.0 and lvu.toward(None, 1.0) is None


def test_closing_of_the_same_offer_gives_movement_relative_to_the_original_side():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z"), ("pp:b", 24.5, "2026-11-20T22:30:00Z"),
                         ("pp:c", 30.5, "2026-11-20T22:30:00Z")],
               side=[(26.5, NOW, "over", "pp:a"), (25.5, NOW, "under", "pp:b"), (30.5, NOW, "under", "pp:c")])
    got = _cmp()
    a, b, c = got[26.5], got[25.5], got[30.5]
    assert (a["status"], a["closing"], a["movement"], a["toward_side"], a["model_side"]) == ("available", 27.5, 1.0, 1.0, "over")
    assert (b["status"], b["movement"], b["toward_side"]) == ("available", -1.0, 1.0)      # Under, line fell: toward Under
    assert (c["status"], c["movement"], c["toward_side"]) == ("available", 0.0, 0.0)       # a real 0, not unavailable
    assert a["graded_at"] == NOW and a["offer_revision"] == 2 and a["closing_known_at"] == "2026-11-20T22:30:00Z"
    assert a["forecast_id"] == "fc-26.5" and a["rule"] == lvu.CMP_RULE


def test_missing_closing_is_unavailable_never_zero_and_carries_its_reason():
    _cmp_world(closings=[("pp:other", 26.5, "2026-11-20T22:30:00Z")],
               misses=[("pp:alt", "alternate", "goblin"), ("pp:late", "post_lock_only"), ("pp:vu", "variant_unknown", None)],
               side=[(20.5, NOW, "over", "pp:alt"), (21.5, NOW, "over", "pp:late"), (22.5, NOW, "over", "pp:vu"),
                     (23.5, NOW, "over", "pp:none"), (26.5, NOW, "over", "pp:x")])
    got = _cmp()
    assert {ln: (r["status"], r["reason"]) for ln, r in got.items()} == {
        20.5: ("unavailable", "alternate_only"), 21.5: ("unavailable", "post_lock_only"),
        22.5: ("unavailable", "variant_unknown"), 23.5: ("unavailable", "no_closing"), 26.5: ("unavailable", "no_closing")}
    assert got[26.5]["detail"] == "other_offer_only"           # another offer id on the same key is never borrowed
    assert all(r["movement"] is None and r["toward_side"] is None for r in got.values())


def test_a_closing_seen_after_the_start_is_never_used():
    _cmp_world(closings=[("pp:a", 28.5, "2026-11-20T23:05:00Z")], side=[(26.5, NOW, "over", "pp:a")])
    r = _cmp()[26.5]
    assert (r["status"], r["reason"], r["closing"]) == ("unavailable", "post_lock_only", None)


def test_delayed_start_uses_the_real_start_and_post_lock_grades_are_not_the_unit():
    """closings_done carries the real (delayed) start: a grade written after the listed start but before the real start
    counts; a line graded only after the real start is unavailable (graded_after_lock)."""
    real = "2026-11-21T01:00:00Z"
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-21T00:30:00Z")], start=real,
               side=[(26.5, "2026-11-20T23:30:00Z", "over", "pp:a"), (29.5, "2026-11-21T01:10:00Z", "over", "pp:z")])
    got = _cmp()
    assert (got[26.5]["status"], got[26.5]["movement"], got[26.5]["start"]) == ("available", 1.0, real)
    assert (got[29.5]["status"], got[29.5]["reason"]) == ("unavailable", "graded_after_lock")


def test_the_latest_pre_start_row_of_a_line_is_the_unit_and_its_side_is_never_switched():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z")])
    k = (KAT, "points", "full_game", "prizepicks", CMP_EV, 26.5)
    ev = {CMP_EV: ("rid", h.event(eid=CMP_EV, start=CMP_START), {})}
    off = {"offer_id": "pp:a", "offer_revision": 1, "offer_observed_at": NOW, "variant": "standard"}
    lvu.write_side("nba", [(k, line_usual.block(26.5, {"usual": 21.0, "n": 4}, []))], ev, NOW, {k: ("f1", "sm-1", "over")},
                   {k: off})
    # a later state change (a new prior closing) at 21:00, beside a forecast revision whose side flipped
    lvu.write_side("nba", [(k, line_usual.block(26.5, {"usual": 21.5, "n": 5}, []))], ev, "2026-11-20T21:00:00Z",
                   {k: ("f2", "sm-1", "under")}, {k: off})
    r = _cmp()[26.5]
    assert (r["forecast_id"], r["model_side"], r["toward_side"], r["graded_at"]) == ("f2", "under", -1.0, "2026-11-20T21:00:00Z")
    assert (r["fc_revisions"], r["fc_sides"]) == (2, "over,under")
    lc = lvu.connect()
    first = dict(lc.execute("SELECT model_side FROM side ORDER BY id LIMIT 1").fetchone())
    lc.close()
    assert first == {"model_side": "over"}                    # the earlier row keeps the side its own revision chose


def test_no_original_side_is_excluded_and_counted_apart_and_rows_are_frozen():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z")], side=[(26.5, NOW, None, "pp:a")])
    r = _cmp()[26.5]
    assert (r["status"], r["reason"], r["movement"]) == ("excluded", "no_original_side", None)
    lc = lvu.connect()
    assert lvu.compare_done(lc, "nba", "2026-11-21T07:00:00Z") == 0            # written once: frozen
    with pytest.raises(Exception):
        lc.execute("UPDATE closing_cmp SET status = 'available'")
    with pytest.raises(Exception):
        lc.execute("DELETE FROM closing_cmp")
    lc.close()
    d = lvu.admin_summary(days=36500)["closing_comparison"]["sports"]["nba"]
    assert d["excluded_no_original_side"] == 1 and d["available"] == 0 and d["toward_side"]["n"] == 0


def test_skipped_event_is_no_closing():
    _cmp_world(side=[(26.5, NOW, "over", "pp:a")], skipped=1)
    r = _cmp()[26.5]
    assert (r["status"], r["reason"], r["detail"]) == ("unavailable", "no_closing", "event_skipped")


def test_admin_comparison_counts_unavailable_apart_with_the_exact_label():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z")],
               side=[(26.5, NOW, "over", "pp:a"), (23.5, NOW, "over", "pp:none")])
    _cmp()
    # a logged line of a game not started yet and one of a started game whose closings are not read yet
    more = {"nba:espn:fut": ("rid", h.event(eid="nba:espn:fut", start="2099-01-01T00:00:00Z"), {}),
            "nba:espn:pend": ("rid", h.event(eid="nba:espn:pend", start="2026-11-21T00:00:00Z"), {})}
    for e in more:
        k = (KAT, "points", "full_game", "prizepicks", e, 26.5)
        lvu.write_side("nba", [(k, line_usual.block(26.5, {"usual": 21.0, "n": 4}, []))], more, NOW, {k: ("f", "sm-1", "over")})
    s = lvu.admin_summary(days=36500)["closing_comparison"]
    assert s["label"] == "line movement after the grade, relative to the original side"
    d = s["sports"]["nba"]
    assert d["available"] == 1 and d["unavailable"]["no_closing"] == 1
    assert d["event_not_started"] == 1 and d["pending_fill"] == 1
    assert d["toward_side"] == {"n": 1, "mean": 1.0, "median": 1.0, "toward": 1, "zero": 0, "away": 0}
    assert d["by_dir_explained"] == {"above|unexplained": d["toward_side"]}
    assert d["by_original_side"] == {"over": d["toward_side"]}


def test_no_returns_or_accuracy_wording_in_the_admin_report():
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z")], side=[(26.5, NOW, "over", "pp:a")])
    _cmp()
    body = json.dumps(lvu.admin_summary(days=36500)).lower()
    for w in ("profit", "roi", "edge", "beat", "clv", "accuracy", "value", "winning", "+ev"):
        assert w not in body, w


def test_admin_report_is_cached_at_least_five_minutes():
    from sports import api_line_usual
    assert api_line_usual.CACHE_S >= 300


def test_fill_records_why_an_offer_has_no_closing_and_compares_its_read_events():
    """fill: a goblin identity -> 'alternate', an offer first stored after the start -> 'post_lock_only'; the standard
    closings are written exactly as before; then the same pass compares the read event's logged lines."""
    con = store.connect()
    evs = _seed_prior(con, n=3)
    eid, st = evs[-1]
    store.put(con, h.offer(oid="gob:x", variant="goblin", line=15.5, event_id=eid, observed_at=_t(st, -5),
                           sides=(SideQuote("over", True), SideQuote("under", False))))
    store.put(con, h.offer(oid="late:x", line=30.5, event_id=eid, stat="rebounds", observed_at=_t(st, 1)))
    con.commit()
    ev = {eid: ("rid", h.event(eid=eid, start=st), {})}
    k = (KAT, "points", "full_game", "prizepicks", eid, 20.0)
    lvu.write_side("nba", [(k, line_usual.block(20.0, {"usual": 15.0, "n": 4}, []))], ev, _t(st, -6), {k: ("f", "sm-1", "under")},
                   {k: {"offer_id": f"pp:{len(evs) - 1}", "offer_revision": 1, "offer_observed_at": _t(st, -10),
                        "variant": "standard"}})
    r = lvu.fill("nba", now=NOW, scon=con)
    con.close()
    assert r["closings"] == 3 and r["compared"] == 1
    lc = lvu.connect()
    miss = {m["offer_id"]: m["reason"] for m in lc.execute("SELECT offer_id, reason FROM closings_miss")}
    cmp_ = dict(lc.execute("SELECT status, closing, movement, toward_side FROM closing_cmp").fetchone())
    lc.close()
    assert miss == {"gob:x": "alternate", "late:x": "post_lock_only"}
    assert cmp_ == {"status": "available", "closing": 20.5, "movement": 0.5, "toward_side": -0.5}


# --------------------------------------------------------------------------------------------------------------- coverage
def test_coverage_per_pass_splits_lines_without_a_usual_line_by_reason(world):
    ev = {"nba:espn:tonight": ("rid", h.event(eid="nba:espn:tonight", start=TONIGHT), {})}
    both = [{"side": "over", "offered": True}, {"side": "under", "offered": True}]
    none_ = [{"side": "over", "offered": False}, {"side": "under", "offered": False}]

    def q(line, **kw):
        return dict({"platform": "prizepicks", "variant": "standard", "line": line, "forecast_id": None, "sides": both}, **kw)
    kalshi = {"platform": "kalshi", "variant": "ladder_rung", "line": 20.5}
    rows = {
        "pts": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "full_game",
                "quotes": [q(26.5), q(26.5), q(None), q(22.5, variant="one_sided"), kalshi],
                "alternates": [q(18.5, variant="goblin")], "promotional": [q(10.5, promotional=True)]},
        "q1": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "points", "scope": "q1", "quotes": [q(6.5)]},
        "reb": {"event_id": "nba:espn:tonight", "player_id": KAT, "stat": "rebounds", "scope": "full_game", "quotes": [q(9.5)]},
        "few": {"event_id": "nba:espn:tonight", "player_id": BRUNSON, "stat": "points", "scope": "full_game",
                "quotes": [q(25.5)]},
        "nos": {"event_id": "nba:espn:tonight", "player_id": BRUNSON, "stat": "assists", "scope": "full_game",
                "quotes": [q(6.5, sides=none_)]},
        "unk": {"event_id": "nba:espn:gone", "player_id": KAT, "stat": "points", "scope": "full_game", "quotes": [q(26.5)]},
    }
    lc = lvu.connect()
    with lc:                                                         # Brunson: 2 prior closings only
        for i in range(2):
            lc.execute("INSERT INTO closings (league, platform, offer_id, player_id, stat, scope, variant, event_id, start, line, "
                       "known_at, revision, filled_at, sides_available) VALUES ('nba','prizepicks',?,?,'points','full_game',"
                       "'standard',?,?,24.5,?,1,?,'over,under')",
                       (f"b{i}", BRUNSON, f"nba:espn:b{i}", _t(NOW, -100 - i), _t(NOW, -101 - i), NOW))
        _elig_ok(lc, [(f"nba:espn:b{i}", _t(NOW, -100 - i)) for i in range(2)])
    lc.close()

    def run():
        p = lvu.BoardPass("nba", NOW, ev, {}, {KAT: h.NY, BRUNSON: h.NY}, {h.NY: {KAT, BRUNSON}}, {}, {}, {},
                          lambda x: x).load(rows)
        p.player(KAT, [])
        p.player(BRUNSON, [])
        return p.finish()["coverage"]
    cov = run()
    # lc-4 (owner item 1): the one_sided PrizePicks standard line (22.5) is a standard line with its usual line (20.88,
    # not moved), no longer "alternate"
    assert cov["standard_lines"] == 8 and cov["with_usual"] == 2 and cov["above"] == 1 and cov["unexplained"] == 1
    # lc-3: the q1 line is a period line with no closings yet (no_history_source), never "unsupported"
    assert cov["without_usual"] == {"fewer_than_3_events": 1, "alternate_line": 2, "unsupported_period": 0,
                                    "no_history_source": 2, "identity_unresolved": 1, "stale_or_missing_price": 2,
                                    "sides_unverified": 0}
    # lc-4 (owner item 7): unique players / keys, DISTINCT eligible prior games per key, qualifying and moved lines
    assert cov["by_platform"] == {"prizepicks": {"players": 2, "keys": 5, "prior_games": {"0": 3, "1": 0, "2": 1, "3+": 1},
                                                 "lines": 6, "qualifying_lines": 2, "moved_lines": 1}}
    assert cov["period_lines"] == {"standard": 1, "with_usual": 0, "without_usual": 1}
    assert cov["lines_seen"] == 10
    assert run() == cov
    s = lvu.admin_summary(days=36500)["usual_line"]["coverage"]["nba"]
    assert s["latest"]["standard_lines"] == 8 and s["history"] == []           # same counts: one row, not two
    assert s["status"].startswith("2 standard lines with a usual line")


def test_real_path_build_then_fill_joins_the_graded_quote_to_its_own_closing(world, monkeypatch):
    """Through the real path: the board build logs the line with the quote's own offer id (offer_view), fill reads the game
    after it started and the comparison joins that row to the closing of the SAME offer (records_meta source / source_key)."""
    monkeypatch.setattr(lvu, "forecast_of", lambda q, f: ("fc-real", "sm-1", "under"))
    snapshots.build(world, "nba", now=NOW, results=False)
    lc = lvu.connect()
    side = {r["platform"]: dict(r) for r in lc.execute("SELECT platform, offer_id, offer_revision, offer_observed_at FROM side")}
    lc.close()
    assert side["prizepicks"]["offer_id"] == "pp:t" and side["prizepicks"]["offer_revision"] == 1
    assert side["underdog"]["offer_id"] == "ud:t"
    store.put(world, h.event(eid="nba:espn:tonight", start=TONIGHT, status="final", observed_at=_t(TONIGHT, 3),
                             known_at=_t(TONIGHT, 3)))
    world.commit()
    r = lvu.fill("nba", now=_t(TONIGHT, 4), scon=world)
    assert r["compared"] == 1
    lc = lvu.connect()
    got = {x["platform"]: dict(x) for x in lc.execute("SELECT * FROM closing_cmp")}
    lc.close()
    pp = got["prizepicks"]
    assert (pp["status"], pp["closing_offer_id"], pp["closing"], pp["movement"], pp["toward_side"], pp["model_side"]) == \
        ("available", "pp:t", 26.5, 0.0, 0.0, "under")
    assert got["underdog"]["status"] == "available" and got["underdog"]["closing_offer_id"] == "ud:t"


def test_comparison_has_a_reserved_slice_when_the_reads_use_the_whole_budget(monkeypatch):
    """A pass whose event reads stop at the deadline still compares the events read by earlier passes (reserved slice first)."""
    _cmp_world(closings=[("pp:a", 27.5, "2026-11-20T22:30:00Z")], side=[(26.5, NOW, "over", "pp:a")])
    con = store.connect()
    _seed_prior(con)
    monkeypatch.setattr(lvu, "_fill_event", lambda *a, **k: None)          # every read is cut by the deadline
    r = lvu.fill("nba", now="2026-11-21T06:00:00Z", scon=con, budget_s=30)
    con.close()
    assert r["stopped"] and r["events"] == 0 and r["compared"] == 1


def test_a_store_made_before_the_new_columns_reads_and_migrates_without_touching_rows(tmp_path, monkeypatch):
    """fe2c9988 schema (side without offer_id / offer_revision / offer_observed_at / variant, no side_fc / closing_cmp /
    closings_miss / coverage): the read-only admin read works, connect() adds the columns by ADD COLUMN and the old row
    is byte-for-byte the same."""
    import sqlite3
    db = tmp_path / "old_line_usual.db"
    monkeypatch.setenv("SCOUT_LINE_USUAL_DB", str(db))
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE closings (id INTEGER PRIMARY KEY, league TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
          player_id TEXT NOT NULL, stat TEXT NOT NULL, scope TEXT NOT NULL, variant TEXT, event_id TEXT NOT NULL,
          start TEXT NOT NULL, line REAL NOT NULL, known_at TEXT NOT NULL, revision INTEGER NOT NULL, filled_at TEXT NOT NULL,
          UNIQUE (platform, offer_id, event_id));
        CREATE TABLE closings_done (league TEXT NOT NULL, event_id TEXT NOT NULL, start TEXT NOT NULL, offers INTEGER NOT NULL,
          closings INTEGER NOT NULL, done_at TEXT NOT NULL, skipped INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (league, event_id));
        CREATE TABLE side (id INTEGER PRIMARY KEY, version TEXT NOT NULL, sport TEXT NOT NULL, key TEXT NOT NULL,
          event TEXT NOT NULL, start TEXT, platform TEXT, player_id TEXT, stat TEXT, scope TEXT, line REAL NOT NULL, usual REAL,
          n INTEGER, gap REAL, dir TEXT, explained INTEGER, codes TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, forecast_id TEXT,
          model_version TEXT, model_side TEXT);
        INSERT INTO side (version, sport, key, event, start, platform, player_id, stat, scope, line, usual, n, gap, dir,
          explained, codes, at, forecast_id, model_version, model_side) VALUES ('lu-1', 'nba', 'k', 'nba:espn:1',
          '2099-01-01T00:00:00Z', 'prizepicks', 'p', 'points', 'full_game', 26.5, 21.0, 4, 5.5, 'above', 0, '',
          '2026-11-29T00:00:00Z', 'f1', 'sm-1', 'over');
    """)
    con.commit()
    before = con.execute("SELECT * FROM side").fetchall()
    con.close()
    s = lvu.admin_summary(days=36500)
    assert s["usual_line"]["sports"]["nba"]["moved"] == 1 and s["usual_line"]["latest_unexplained"][0]["offer_id"] is None
    assert s["closing_comparison"]["sports"] == {}                      # no comparison table yet: nothing claimed
    lc = lvu.connect()
    cols = {r[1] for r in lc.execute("PRAGMA table_info(side)")}
    after = lc.execute("SELECT id, version, sport, key, event, start, platform, player_id, stat, scope, line, usual, n, gap, "
                       "dir, explained, codes, at, forecast_id, model_version, model_side FROM side").fetchall()
    new = lc.execute("SELECT offer_id, offer_revision, offer_observed_at, variant FROM side").fetchone()
    lc.close()
    assert {"offer_id", "offer_revision", "offer_observed_at", "variant"} <= cols
    assert [tuple(r) for r in after] == [tuple(r) for r in before] and tuple(new) == (None, None, None, None)
