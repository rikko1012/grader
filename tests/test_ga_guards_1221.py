"""ga-guards-1221: live QA of #499 (ga-1 letters only).

(1) a ga row never alerts, in ANY alert mode (minimum grade, side, 'all', watched, moved, soon, different lines);
(2) NBA / NFL ga rows carry slip_ok False + research_only True (as NHL / CBB), plus manual_track True; check_leg refuses a ga leg
    on an AUTOMATED path (POTD / generated) even with the flags missing, and keeps #499's manual tracking (0U, no EV);
(3) a ga row's units read 0, never null (display / record layer only);
(4) a lettered side the app does not offer is never actionable.
Each behaviour has its env rollback. No sports or lol import here (test isolation)."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 18, tzinfo=timezone.utc)
GA_ENVS = ("SCOUT_GA_ALERT_GUARD", "SCOUT_GA_ROW_FLAGS", "SCOUT_GA_UNITS0", "SCOUT_GA_AUTO_REFUSE", "SCOUT_GA_CLIENT_GUARD")
X_OPEN = {"ga": "ga-1", "ga0": {"b": "thin", "v": "sg-2"}, "gp": "sports-gp-1", "gr": "A", "ln": "over", "n": 0, "n4": "n4s-1",
          "pbasis": "incl_push", "pl": 0.66, "v": "cf-2"}          # = tests/test_grade_all_1221.X_OPEN (sports quote, thin gate opened)
PLAIN = {k: v for k, v in X_OPEN.items() if k not in ("ga", "ga0")}
ALERT_MODES = [{}, {"minGrade": "all"}, {"minGrade": "B-"}, {"side": "over"}, {"side": "all", "sport": "nba"}, {"book": "prizepicks"},
               {"soonOnly": False, "q": ""}, {"watched": True}, {"stat": "nba|rebounds"}, {"game": "nba|ev1"}]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in GA_ENVS:
        monkeypatch.delenv(k, raising=False)
    for k in ("GRADE_ALL_OPEN", "CS2_SEL1"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")


def _ws_doc(x, offered=(1, 1)):
    fc = {"f1": {"po": 0.66, "pu": 0.34, "pp": 0.0, "mu": 9.0, "m": "sm-1", "at": "2026-12-21T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-22T00:30:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|rebounds|full_game", "st": "rebounds", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": 7.5, "at": {}}}
    q = {"r": "r1", "p": "prizepicks", "l": 7.5, "o": list(offered), "t": "2026-12-21T17:55:00Z", "f": "f1", "g": 1, "x": x}
    return {"fc": fc, "events": ev, "stats": {"rebounds": "Rebounds"}}, m, q


def _rec(x=X_OPEN, offered=(1, 1), lg="nba"):
    import workspace_sports as ws
    return ws.record_of(lg, *_ws_doc(x, offered), {})


def _no_flags(rec):
    """The live QA shape: an NBA ga row whose slip_ok / research_only keys are MISSING (not False)."""
    rec = json.loads(json.dumps(rec))
    for k in ("slip_ok", "research_only", "manual_track"):
        rec.pop(k, None)
    return rec


# ------------------------------------------------------------------------------------------------ (1) alerts, every mode

@pytest.mark.parametrize("mode", ALERT_MODES)
@pytest.mark.parametrize("shape", ["flags", "no_flags", "ga_only"])
def test_ga_row_never_alerts_in_any_mode(mode, shape):
    import workspace_alerts as wa
    rec, _ = _rec()
    if shape != "flags":
        rec = _no_flags(rec)
    if shape == "ga_only":
        rec["scout"].pop("no_stake", None)
    watch = {"nba|" + rec["player"]["key"]}
    assert not wa.match(rec, mode, watch, [rec], NOW.timestamp())


def test_alert_guard_rollback_restores_the_old_modes(monkeypatch):
    import workspace_alerts as wa
    rec = _no_flags(_rec()[0])
    monkeypatch.setenv("SCOUT_GA_ALERT_GUARD", "0")
    assert wa.match(rec, {}, set(), [rec], NOW.timestamp())                     # 'all' matched a ga row before
    assert wa.match(rec, {"side": "over"}, set(), [rec], NOW.timestamp())       # so did a side-only rule
    assert not wa.match(rec, {"minGrade": "B-"}, set(), [rec], NOW.timestamp())  # #499's minimum-grade refusal stays


def test_alert_predicate_research_only_and_staked_new_sport_letter():
    import workspace_alerts as wa
    plain, _ = _rec(PLAIN)
    assert not wa.ga_row(plain) and wa.match(plain, {}, set(), [plain], NOW.timestamp())          # a released letter still alerts
    assert wa.match(plain, {"minGrade": "B-"}, set(), [plain], NOW.timestamp())
    research = dict(plain, research_only=True, slip_ok=False)                                      # view-only research row
    assert wa.ga_row(research) and not wa.match(research, {}, set(), [research], NOW.timestamp())
    staked = dict(plain, research_only=True, slip_ok=True)                                         # a new-sport staked letter
    assert not wa.ga_row(staked) and wa.match(staked, {}, set(), [staked], NOW.timestamp())
    zero = json.loads(json.dumps(plain))
    zero["scout"]["no_stake"] = "grade_only"                                                       # grade-only 0U letter
    assert wa.ga_row(zero) and not wa.match(zero, {"side": "over"}, set(), [zero], NOW.timestamp())


@pytest.mark.parametrize("filters", [{"sport": "cs2", "book": "underdog"}, {"sport": "cs2", "side": "over"}, {"sport": "cs2", "minGrade": "B-"}])
@pytest.mark.parametrize("ga_kind", ["ga", "grade_only", "research_only"])
def test_background_push_tick_and_preview_send_nothing_for_ga_rows(tmp_path, monkeypatch, filters, ga_kind):
    """The Whop push path (tick -> _scan -> match) and its dry run (preview): a new revision of a ga row is never sent, in any
    saved-filter mode; the same row without the ga facts is sent (control)."""
    import workspace_alerts as a
    from tests.test_workspace_alerts import row, setup
    state, sent, send = setup(tmp_path, monkeypatch)
    state["prefs"]["researchHub"]["alerts"][0]["filters"] = filters

    def ga(rev):
        r = row(rev)
        r["scout"].update(grade="A", side="over")
        if ga_kind == "ga":
            r["scout"]["ga"] = "ga-1"
        elif ga_kind == "grade_only":
            r["scout"]["no_stake"] = "grade_only"
        else:
            r.update(research_only=True, slip_ok=False)
        return r
    a.tick(tmp_path, lambda m: state, [ga("1")], lambda u: True, send, now=1000)
    a.tick(tmp_path, lambda m: state, [ga("2")], lambda u: True, send, now=2000)
    assert sent == []
    assert not a.preview(tmp_path, lambda m: state, [ga("3")], now=3000)["payloads"][0]["would_send"]
    monkeypatch.setenv("SCOUT_GA_ALERT_GUARD", "0")
    if "minGrade" not in filters:                      # rollback: the old 'all' / side modes sent it
        a.tick(tmp_path, lambda m: state, [ga("4")], lambda u: True, send, now=9000)
        assert len(sent) == 1


# ------------------------------------------------------------------------------------------------ (2) flags + automated refusal

def test_nba_nfl_ga_rows_carry_flags_and_manual_track(monkeypatch):
    for lg in ("nba", "nfl"):
        rec, x = _rec(lg=lg)
        assert rec["scout"]["ga"] == "ga-1"
        assert rec["slip_ok"] is False and rec["research_only"] is True and rec["manual_track"] is True
        assert x["ga"] == "ga-1"
    plain, _ = _rec(PLAIN)
    assert not {"slip_ok", "research_only", "manual_track"} & set(plain)            # a released letter: unchanged
    on, x_on = _rec()
    monkeypatch.setenv("SCOUT_GA_ROW_FLAGS", "0")
    off, x_off = _rec()
    assert not {"slip_ok", "research_only", "manual_track"} & set(off)
    # grade, side, chances, revisions untouched by the flags
    assert on["scout"] == off["scout"] and on["offer"] == off["offer"] and x_on["read_rev"] == x_off["read_rev"]


def _leg_snap(rec, x, side="over"):
    x = dict(x, rec=json.dumps(rec))
    leg = dict(id="l1", sport="nba", book="prizepicks", side=side, row_id=x["rid"], rev=x["rev"], line=x["l"], read_rev=x["read_rev"],
               shown_p=.66 if side == "over" else .34)
    snap = {"index": {(leg["book"], leg["row_id"]): x}, "at": NOW.timestamp(), "feeds": {leg["book"]: {"state": "ok"}}}
    return leg, snap


@pytest.mark.parametrize("strip", ["none", "flags", "x_mark"])
def test_check_leg_refuses_ga_on_automated_paths_only(strip, monkeypatch):
    monkeypatch.setattr("time.time", NOW.timestamp)  # Freeze the replay through the return of the RPC.
    import workspace_sports as ws
    rec, x = _rec()
    if strip != "none":
        rec = _no_flags(rec)                         # live QA: flags missing
    if strip == "x_mark":
        x = {k: v for k, v in x.items() if k != "ga"}   # and no index mark: the record's scout.ga still decides
    leg, snap = _leg_snap(rec, x)
    with patch.object(ws, "snapshot", return_value=snap), patch.object(ws, "live_check", return_value={"ok": True}):
        auto = ws.check_leg(None, leg, "nba", NOW, automated=True)
        assert not auto["ok"] and [p["code"] for p in auto["problems"]] == ["not_gradable"]
        assert auto["problems"][0]["text"] == ws.GA_AUTO_TEXT
        manual = ws.check_leg(None, leg, "nba", NOW)             # #499: the member's own tracking, 0U and no EV
        assert manual["ok"]
        assert manual["_ev"]["p"] is None
        assert ws.payload(snap["index"][(leg["book"], leg["row_id"])], leg, manual, {})["forecast_units"] == 0


def test_check_leg_automated_rollback_and_plain_letter(monkeypatch):
    monkeypatch.setattr("time.time", NOW.timestamp)
    import workspace_sports as ws
    rec, x = _rec()
    leg, snap = _leg_snap(rec, x)
    with patch.object(ws, "snapshot", return_value=snap), patch.object(ws, "live_check", return_value={"ok": True}):
        monkeypatch.setenv("SCOUT_GA_AUTO_REFUSE", "0")
        assert ws.check_leg(None, leg, "nba", NOW, automated=True)["ok"]
    plain, xp = _rec(PLAIN)
    leg, snap = _leg_snap(plain, xp)
    monkeypatch.delenv("SCOUT_GA_AUTO_REFUSE")
    with patch.object(ws, "snapshot", return_value=snap), patch.object(ws, "live_check", return_value={"ok": True}):
        res = ws.check_leg(None, leg, "nba", NOW, automated=True)
        assert res["ok"] and res["_ev"]["p"] == .66               # a released letter is still a leg


def test_check_one_and_potd_pass_automated():
    import potd
    import workspace_api as api
    import workspace_sports as ws
    seen = []

    def fake(srv, l, lg, now, **kw):
        seen.append(kw)
        return {"ok": False, "problems": [{"check": 2, "code": "not_gradable", "text": ws.GA_AUTO_TEXT}], "current": None}
    leg = {"id": "potd", "sport": "nba", "book": "prizepicks", "row_id": "r1", "side": "over", "line": 7.5}
    with patch.object(ws, "check_leg", side_effect=fake):
        api._check_one(None, leg, None, {}, NOW, None)                       # post_track / post_recheck: manual
        api._check_one(None, leg, None, {}, NOW, None, automated=True)
        rec, _ = _rec()
        state, res, _ = potd.verify(None, "nba", rec, NOW)
    assert seen == [{}, {"automated": True}, {"automated": True}]
    assert state == "no"                                                     # a lasting reason: the next candidate is checked
    run = (ROOT / "workspace_api.py").read_text(encoding="utf-8")
    assert "results[l[\"id\"]] = _check_one(srv, l, snap, feeds, now, allowed)\n" in run      # run_check (track) stays manual


def test_automated_pools_and_potd_refuse_ga_with_flags_missing():
    """Auto-build (Top picks and every mode, Build around this), Slip Studio, Build from this view and EV slips all draw legs from
    workspace_api._slip_pool -> slip_quality.pool -> exclusion; POTD from potd.exclusion then check_leg(automated=True)."""
    import potd
    import slip_quality
    import units_all
    rec = _no_flags(_rec()[0])
    plain = _rec(PLAIN)[0]
    assert slip_quality.exclusion(rec, NOW, None, True) == "no_stake"
    legs, why = slip_quality.pool([rec, plain], now=NOW, research_ok=True)
    assert [l["row_id"] for l in legs] == [str(plain["offer"]["offer_id"])] and why.get("no_stake") == 1
    src = (ROOT / "workspace_api.py").read_text(encoding="utf-8")
    assert "sq.pool(recs, feeds={sport: snap.get(\"feeds\") or {}}, research_ok=True, table=table, by_book=per" in src
    assert potd.exclusion("nba", rec, NOW, "2026-12-21") is not None
    assert not units_all.approved(rec["scout"])


@pytest.mark.parametrize("grade,fair", [("A", None), ("C", None), ("A", 0.48)])
def test_the_reserve_of_an_empty_build_never_takes_a_ga_leg(grade, fair):
    """The reserve (cbf4d867e) relaxes the C letter and the books' chance for a build that would be empty, never the ga mark."""
    import slip_quality
    def shaped(rec):
        rec = json.loads(json.dumps(rec))
        rec["scout"]["grade"] = grade
        if fair is not None:
            rec["market_chance"] = {"p_over": fair, "p_under": 1 - fair}
        return rec
    ga, plain = shaped(_no_flags(_rec()[0])), shaped(_rec(PLAIN)[0])
    spare = []
    legs, why = slip_quality.pool([ga], now=NOW, research_ok=True, reserve=spare)
    assert (legs, spare, why) == ([], [], {"no_stake": 1})
    assert slip_quality.exclusion(ga, NOW, None, True, relaxed=True) == "no_stake"
    legs, _ = slip_quality.pool([plain], now=NOW, research_ok=True, reserve=spare)
    assert len(legs) + len(spare) == 1                      # the same line without the mark is a leg, or a reserve leg


def test_a_line_graded_for_display_never_becomes_an_automatic_pick(monkeypatch):
    """ap-1 (f7c8bda4d) puts a letter and a stake on lines the model held. That copy is for reading: its new letters carry the ga
    mark every picker refuses, and no module that picks reads the copy at all."""
    import ast
    import grade_every
    import potd
    import slip_quality
    import workspace_alerts
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    held = _rec(PLAIN)[0]
    held["scout"].update(side=None, grade=None, p_side=None, units=0, hold={"label": "Held", "reason": "held"})
    shown = grade_every.view(held, now=NOW.timestamp())
    assert shown["scout"]["units"] > 0 and shown["scout"]["ga"]                                    # the member sees a stake
    assert slip_quality.exclusion(shown, NOW, None, True) == "no_stake"
    assert slip_quality.exclusion(shown, NOW, None, True, relaxed=True) == "no_stake"
    assert potd.exclusion("nba", shown, NOW, "2026-12-21") is not None
    assert not workspace_alerts.match(shown, {}, set(), [shown], NOW.timestamp())
    readers = {p.name for p in ROOT.glob("*.py") if "grade_every" in p.read_text(encoding="utf-8")
               and any(isinstance(n, (ast.Import, ast.ImportFrom)) and "grade_every" in ast.unparse(n) or
                       isinstance(n, ast.Constant) and n.value == "grade_every" for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))))}
    watch = ast.parse((ROOT / "publication_watch.py").read_text(encoding="utf-8"))
    assert {n.attr for n in ast.walk(watch) if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name) and n.value.id == "grade_every"} == {"enabled", "empty"}
    assert readers <= {"publication_watch.py", "server.py", "workspace_api.py", "workspace_ready.py", "book_tabs.py", "card_books.py",
                       # what members read (a shared slip, the side a market edge belongs to), the kept copies of it, one line of page text
                       "community_slips.py", "workspace_market_edge.py", "workspace_market_research.py",
                       # cards-1222: the finished copies of the cards members open
                       "card_ready.py",
                       # et-1: the slip check and receipt of a member's own pick, and (gen-1) of a pick they generated in a newer sport
                       "units_all.py",                       # everystake-0101: the size the page prints, for one sentence of the assistant (as_printed)
                       "cs2_personal.py",                    # cs2-personal-1231: that same check for a member's own 0U CS2 pick
                       "every_track.py", "league_ready.py", "spent.py", "landing_multi2.py",
                       # gen-1, on purpose: slips a member generates in the newer sports, and the check of those picks. Pick of the day,
                       # alerts and the default batches above still read the models' own grades
                       "gen_sports.py", "workspace_newsports.py",
                       # Dota warms only the held member copy after publication. Its raw source and
                       # slip paths must remain independent of grades for display (asserted below).
                       "workspace_dota.py",
                       # std-1 (for_slips, which only takes letters away): alerts, the bell, the slip explanation, the classic pages, the
                       # sheet, the public page and the softest-defenses list read the same letters as the board; never a new one
                       "workspace_alerts.py", "bell_feed.py", "distinct_api.py", "letter_containment.py", "workspace_lol.py", "workspace_markets.py",
                       "landing_v3.py", "research_api.py",
                       # Owner-only checks of the finished board. Neither reader builds a board or selects a pick.
                       "cs2_line_watch.py", "member_coverage.py",
                       # nowait-1231: takes the picks off rows of a finished member board whose source line left. It selects and grades nothing
                       "board_nowait.py",
                       # cut-1231: takes lines and picks off a finished board of a league (_without_donor, _donor_until), never adds one
                       "league_cut.py",
                       # handoff-0101: asks only when a finished hockey answer ends (cache_limits, origin) before a restart carries it over
                       "board_handoff.py",
                       # G8c (boot-boards-0101): rebuilds first display board after a web restart (board_body only, never selects picks)
                       "boot_boards.py",
                       # 2026-12-25: Ask Genie names a board's props with the letters members read on it; it picks and saves nothing
                       "genie_board.py",
                       # Exact form evidence and held alternate lines are member displays.
                       "form_projection.py", "workspace_ladders.py", "workspace_expansion.py",
                       "workspace_sports.py",
                       # Player grouping uses only name normalization. The NFL
                       # listing reads only form, quote and eligibility inputs.
                       "workspace_listings.py", "nfl_listing_prices.py"}, readers
    for name, allowed in (
        ("form_projection.py", {"letter"}),
        ("workspace_ladders.py", {"bind_offered"}),
        # The shortcut reads expiry and verifies single-player identity. No selection from display grades.
        ("workspace_sports.py", {"_donor_until"}),
        ("workspace_expansion.py", {"enabled", "bind_offered"}),
        ("workspace_listings.py", {"_name"}),
        ("nfl_listing_prices.py", {"_num", "_side", "SIDES", "_binding_offer", "_form",
                                   "closed", "_donor_until", "Read", "_own_price", "_logit"}),
    ):
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                   for a in n.names if a.name == "grade_every"}
        uses = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "grade_every"
                for a in n.names}
        uses.update(n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                    and isinstance(n.value, ast.Name) and n.value.id in aliases | {"grade_every"})
        if name == "workspace_sports.py":
            # A pair refresh can validate only a single-player shortcut. Keep every reference confined there.
            owner, = (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "current_line")
            refs = {node for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name) and node.value.id in aliases | {"grade_every"}}
            assert refs <= set(ast.walk(owner))
            assert {node.func for node in ast.walk(owner) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func in refs} == refs
            allowed |= {"_person_id", "_name"}
        if name == "nfl_listing_prices.py":
            # The NBA first-quarter ceiling checks the existing full-game
            # projection, owner and timestamp. Only the parent check may do it.
            extra = {"graded", "_epoch", "_own"}
            owners = [node for node in ast.walk(tree)
                      if isinstance(node, ast.FunctionDef) and node.name == "_parent"]
            assert len(owners) == 1
            helpers = {node for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                       and isinstance(node.value, ast.Name) and node.value.id in aliases | {"grade_every"}
                       and node.attr in extra}
            assert {node.attr for node in helpers} == extra
            assert helpers <= set(ast.walk(owners[0]))
            allowed |= extra
        assert uses == allowed, (name, uses)
    tree = ast.parse((ROOT / "workspace_api.py").read_text(encoding="utf-8"))
    users = {f.name for f in tree.body if isinstance(f, ast.FunctionDef)
             and any(isinstance(n, ast.Name) and n.id in ("grade_every", "_member_body", "_league_board") for n in ast.walk(f))}
    # board (its small first page too: _first_board), tab and card answers, the /me switch, and the stake a pressed Track keeps beside the model's own
    # std-1: _slip_pool_of only takes letters away (a side line, a side that pays less); it never adds one. gen-1: _pool_matches reads the
    # number of the board's grades, so a pool never outlives them. std-2: _frozen is post_track's own step; std_ready only makes the
    # board's copy before the first card or tracked pick reads it
    # _ready_board now obtains the snapshot only. The shared assembly step
    # applies the same two calls to a snapshot already held by the NHL repair.
    assert users == {"_member_tab", "get_board", "_league_board", "_priced_body", "_member_body", "_held_card", "get_me", "_slip_pool_of", "_pool_matches", "_assemble_ready_board",
                     "shown_letters", "_frozen", "std_ready", "_standard_grade", "_first_board",
                     "_line_answer", "_member_player_card",    # member detail only, bounded below
                     "get_market_more",                        # read-only, unstaked pregame alternate groups
                     "_expansion_model_hold",                  # only vetoes a held soccer or tennis letter
                     "_reviewed_nfl_groups",                  # finds one player's rows in the reviewed board; grades nothing
                     "_recommendation_scout",                  # a withdrawn or unpriced item can only be removed
                     "_gen_publication", "_gen_batch",          # Recheck the same grade revision at slip publication and on subsequent reads.
                     "_board_mark",                            # gen-2: the number of the graded board a pool was built from
                     "_lag_note", "_lag_pool",                 # ab-lag-0101: that same number, kept beside the last finished pool (bounded below)
                     "_scan_pool",                             # _slip_pool_of's steps for the few lines a ready-slip scan can use (bounded below)
                     "_one_and_own"}, users                    # one-1: the leg check's two chances of one line; it picks and letters nothing
    # A private regrade can only answer a detail, research or Genie request.
    # The separate card_ready.prepare caller uses the background path.
    functions = {f.name: f for f in tree.body if isinstance(f, ast.FunctionDef)}
    for name in ("_lag_note", "_lag_pool"):             # the last finished pool reads the number of the board's grades and nothing else
        assert {n.attr for n in ast.walk(functions[name]) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                and n.value.id == "grade_every"} == {"mark"}, name
    assert {n.attr for n in ast.walk(functions["_scan_pool"]) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "grade_every"} == {"for_few"}
    assert {n.attr for n in ast.walk(functions["_assemble_ready_board"])
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "grade_every"} == {"board_body", "tail_body"}
    # A cancelled card may only warm the standard board using existing
    # snapshots. It must not pick, stake, or read a new source.
    assert {n.attr for n in ast.walk(functions["_standard_grade"])
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "grade_every"} == {"CardCheck", "board_body"}
    for helper, callers in {
        "_standard_grade": {"std_ready"},
        "_member_player_card": {"_finish_line"},
        "_finish_line": {"_line_answer", "_line_once"},
        "_line_once": {"_line_answer"},
        "_line_answer": {"_line_shared", "_finish_line"},
        "_line_shared": {"get_line", "get_player_research", "post_genie"},
    }.items():
        assert {name for name, f in functions.items() if any(isinstance(n, ast.Name) and n.id == helper
                                                             for n in ast.walk(f))} == callers
    # A primary renewal may discard the unpinned answer and retry the ordinary
    # read. Only a fresh foreground request may request the player shortcut.
    finish = functions["_finish_line"]
    retry = [n for n in ast.walk(finish) if isinstance(n, ast.If)
             and ast.unparse(n.test) == "ready is _CARD_RENEWED"]
    assert len(retry) == 1 and len(retry[0].body) == 1
    assert ast.unparse(retry[0].body[0]) == "return after_read() or _line_answer(srv, sport, book, rid)"
    assert sum(isinstance(n, ast.Name) and n.id == "_line_answer" for n in ast.walk(finish)) == 1
    guard = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "_recommendation_scout")
    hold = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "_expansion_model_hold")
    page = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "get_market_more")
    research = ast.parse((ROOT / "workspace_market_research.py").read_text(encoding="utf-8"))
    caches = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in ("_gen_publication", "_gen_batch")]
    for scope, expected in (*((fn, {"mark"}) for fn in caches), (guard, {"closed", "member_row"}), (hold, {"member_row"}), (page, {"member_row"}),
                            (functions["_line_answer"], {"regrading"}),
                            (functions["_member_player_card"], {"regrading", "current_player_card"}),
                            (research, {"closed", "_fantasy", "_listed"})):
        assert {n.attr for n in ast.walk(scope) if isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Name) and n.value.id == "grade_every"} == expected


def test_monitors_only_compare_the_finished_member_copy(monkeypatch):
    """The diagnostic readers can't grade, pick, or edit the shared board. Missing copies stay missing."""
    from copy import deepcopy
    import sys
    from types import MappingProxyType, SimpleNamespace

    import cs2_line_watch as watch
    import member_coverage as coverage
    from tests.test_member_coverage_audit_1226 import NOW as at, offer, packet, snap

    row = offer()
    raw = packet(row)
    row["scout"].update(units=0, units_model=0, ga="ga-1")
    final = packet(row)
    source = snap(raw)
    built = {"src": raw, "body": final, "id": 44, "at": at - 1}
    before = deepcopy((source, built))
    data = {}
    reader = SimpleNamespace(enabled=lambda: True, empty=lambda _: False, _OUT=MappingProxyType(data))
    monkeypatch.setitem(sys.modules, "grade_every", reader)
    monkeypatch.setattr(coverage, "SPORTS", ("cs2",))
    monkeypatch.setattr(coverage, "_snap", lambda sport: source)
    monkeypatch.setattr(coverage, "_CACHED", {})
    monkeypatch.setattr(coverage, "_LAST", {})

    assert watch._member(source) is None
    assert coverage.collect(at)["cs2"]["state"] == "waiting"
    data[("cs2", None)] = built
    assert watch._member(source) == {("underdog", "alpha"): row}
    measured = coverage.collect(at)["cs2"]
    assert measured["state"] == "read" and measured["build"] == 44
    assert (source, built) == before and list(data) == [("cs2", None)]


# ------------------------------------------------------------------------------------------------ (3) units 0, (4) unoffered side

def test_ga_units_zero_on_an_unoffered_side_and_rollback(monkeypatch):
    rec, _ = _rec(offered=(0, 1))                          # Grader's side (Over) is not offered: the QA "Maxey Under" shape
    s = rec["scout"]
    assert s["grade"] == "A" and s["side"] == "over"       # the letter / side are the model's, unchanged
    assert s["units"] == 0 and s["units"] is not None and s["units_model"] == 0
    assert s["offer_fact"]["actionable"] is False
    monkeypatch.setenv("SCOUT_GA_UNITS0", "0")
    assert _rec(offered=(0, 1))[0]["scout"]["units"] is None    # rollback: as #499
    monkeypatch.delenv("SCOUT_GA_UNITS0")
    plain, _ = _rec(PLAIN, offered=(0, 1))
    assert plain["scout"]["units"] is None                 # a non-ga row is not touched


def test_ga_units_never_rewrite_a_receipt_payload():
    """A receipt is frozen from the record at track time; a tracked ga pick still says 0 forecast units and no EV price."""
    import workspace_sports as ws
    rec, x = _rec()
    leg, snap = _leg_snap(rec, x)
    with patch.object(ws, "snapshot", return_value=snap), patch.object(ws, "live_check", return_value={"ok": True}):
        res = ws.check_leg(None, leg, "nba", NOW)
    pay = ws.payload(snap["index"][(leg["book"], leg["row_id"])], leg, res, {})
    assert pay["forecast_units"] == 0 and pay["units"] == 0
    import inspect
    body = inspect.getsource(ws.ga_guard_record)
    assert "picklog" not in body and "store" not in body and "receipt" not in body.split('"""')[-1]


@pytest.mark.parametrize("ga", [True, False])
def test_unoffered_side_is_never_actionable(ga):
    import potd
    import slip_quality
    import workspace_alerts as wa
    import workspace_sports as ws
    rec, x = _rec(X_OPEN if ga else PLAIN, offered=(0, 1))
    assert rec["scout"]["grade"] and rec["scout"]["side"] == "over" and rec["offer"]["over"]["offered"] is False
    assert not wa.actionable(rec)
    assert not wa.match(rec, {"minGrade": "B-"}, set(), [rec], NOW.timestamp())
    assert not wa.match(rec, {"side": "over"}, set(), [rec], NOW.timestamp())
    assert slip_quality.exclusion(rec, NOW, None, True) in ("no_stake", "side")
    assert potd.exclusion("nba", rec, NOW, "2026-12-21") is not None
    leg, snap = _leg_snap(rec, x, side="over")
    with patch.object(ws, "snapshot", return_value=snap), patch.object(ws, "live_check", return_value={"ok": True}):
        for automated in (False, True):
            res = ws.check_leg(None, leg, "nba", NOW, automated=automated)
            assert not res["ok"] and "side" in [p["code"] for p in res["problems"]]


# ------------------------------------------------------------------------------------------------ client (node)

NODE = shutil.which("node")
UPG = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")


def _client(features, recs):
    start, end = UPG.index("  const gaGuards"), UPG.index("  /* Facts about one leg")
    b0 = UPG.index("  const buildable = ")
    b1 = UPG.index("  function legWithheld", b0)
    layer = next(l for l in UPG.splitlines() if l.startswith("  const layerLeg = "))      # et-1: false here, features.every_track is not on
    harness = ("const R={me:{features:%s},boards:{}};const T={legs:[]};const MAX_LEGS=6;const started=()=>false;const startWord=()=>'';"
               "const when=()=>'';const slipOffer=()=>true;const oneSided=()=>false;const oneSidedNote=()=>'';const held=()=>false;"
               "const cap=s=>s;\n%s\n%s\n%s\n"
               "console.log(JSON.stringify(%s.map(r=>({ga:gaRow(r),blocked:gaBlocked(r),add:addRefusal(r,'over'),build:buildable(r)}))));"
               ) % (json.dumps(features), layer, UPG[start:end], UPG[b0:b1], json.dumps(recs))
    out = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _js_rec(rec):
    return {k: rec[k] for k in ("sport", "scout", "offer", "event", "player", "market") if k in rec} | \
        {k: rec[k] for k in ("slip_ok", "research_only", "manual_track") if k in rec}


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_client_ga_is_never_automatable_and_manual_add_stays():
    with_flags = _js_rec(_rec()[0])
    no_flags = _js_rec(_no_flags(_rec()[0]))
    nhl = dict(with_flags, sport="nhl")
    nhl.pop("manual_track")
    plain = _js_rec(_rec(PLAIN)[0])
    on = _client({"ga_guards": True}, [with_flags, no_flags, nhl, plain])
    assert [r["ga"] for r in on] == [True, True, True, False]
    assert [r["blocked"] for r in on] == [True, True, True, False]
    assert [r["build"] for r in on][:3] == [False, False, False]        # Build around this: never a ga row
    assert on[0]["add"] is None and on[1]["add"] is None                # NBA manual Add: tracked at 0U, no EV (#499)
    assert on[2]["add"] == "Model grade only. This line is excluded from slips."      # NHL / CBB: as #499
    assert on[3]["add"] is None
    off = _client({}, [with_flags, no_flags, nhl])                      # rollback SCOUT_GA_CLIENT_GUARD=0 on its own
    assert [r["blocked"] for r in off] == [False, False, False]
    assert off[0]["add"] is None and off[1]["add"] is None              # manual Add still open (#499), no second rollback needed
    assert off[2]["add"] == "Model grade only. This line is excluded from slips."
    # SCOUT_GA_ROW_FLAGS=0 alone: no manual_track and no flags -> the NBA row is #499's exactly (Add open, slip_ok missing)
    assert _client({"ga_guards": True}, [no_flags])[0]["add"] is None


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_every_line_grades_open_the_members_own_add_and_nothing_automated():
    """et-1: with features.every_track a line that layer staked can be added by hand; the pickers and alerts still refuse it."""
    rec = _js_rec(_rec()[0])
    rec["scout"] = dict(rec["scout"], ga="ga-1", ap="ap-2", units=0.5)
    rec["offer"] = dict(rec["offer"], platform="prizepicks")
    rec.pop("manual_track", None)
    rec.update(slip_ok=False, research_only=True)
    nhl = dict(rec, sport="nhl")
    for r in _client({"ga_guards": True, "every_track": True}, [rec, nhl]):
        assert r["add"] is None and r["blocked"] and not r["build"], r
    assert _client({"ga_guards": True}, [nhl])[0]["add"] == "Model grade only. This line is excluded from slips."      # rollback SCOUT_EVERY_TRACK=0


def test_client_automated_and_alert_paths_read_the_guard():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    build = (ROOT / "web" / "v3" / "research-build.js").read_text(encoding="utf-8")
    bell = (ROOT / "web" / "v3" / "bell.js").read_text(encoding="utf-8")
    assert re.search(r"function checkAlerts\(\) \{[^}]*C\.gaBlocked\(r\)", hub)
    assert "ga:r=>!!(C.gaBlocked&&C.gaBlocked(r))" in hub
    # Manual tracking stays open. A one-sided estimate or recent form stays
    # read-only, including when the other app offers the same number.
    decision = hub.split("function decisionHtml(r) {", 1)[1].split("\n  }", 1)[0]
    assert "const contract=contractLife(r.offer.platform);" in decision
    assert "const eligible=!contractLife(r.offer.platform)&&" in decision
    assert "const otherOk=!contractLife(r.offer.platform)&&" in decision
    assert "const viewOnly=!!contract||r.research_only&&!r.slip_ok&&r.manual_track!==true&&!layerLeg(r)&&!C.personal0u?.(r)&&!(against&&notOffered(r));" in decision
    assert '${offered||formRead||viewOnly?`<div class="h-dec-act h-dec-view">' in decision
    assert "</small></div>`:against?againstHtml():offFact(r)?" in decision
    # A missing side allows only the matched offer on another app. It must
    # never make the unavailable side actionable on this card.
    missing = decision.split("const againstHtml=()=>notOffered(r)", 1)[1].split("\n      :`", 1)[0]
    assert "altBtn(r,'h-dec-add h-dec-alt-add')" in missing and 'data-hub="detail-add"' not in missing
    assert "const a=offeredAlt(r);if(!a)return '';" in hub
    # gen-1: the newer sports' board grades may be generated (C.autoBlocked); every other automated leg reads gaBlocked, with the switch off all do
    assert "const blocked=r=>(r.slip_ok===false&&!newer(r)&&!C.boardGen?.(r)&&!C.priceZero?.(r))||!!(C.genBlocked||C.autoBlocked||C.gaBlocked)?.(r);" in build and "||blocked(r)||" in build
    assert 'const adviceBlocked = (r) => ["cs2_history", "missing_history", "pair_research", "unmatched_forecast", "model_zero"].includes(r?.scout?.no_stake) || !!(r?.scout?.sizing && r.scout.no_stake) || (gaBlocked(r) && !(newerGen(r) && layerLeg(r)) && !boardGen(r));' in UPG
    assert 'const autoBlocked = (r) => adviceBlocked(r) || (R.me?.features?.selection_price === true && r?.scout?.stake_basis === "board" && r.scout.units_model === 0);' in UPG
    assert "R.me?.features?.gen_all === true && !!R.me.features.new_sports?.[r && r.sport]" in UPG
    assert bell.count("(H.ga && H.ga(r))") == 3          # saved-view notices, starred players, board-drop matches / best
    assert "gaRow, gaBlocked, autoBlocked, genBlocked, priceZero, checkGenerated" in UPG


def test_me_feature_and_rollback(monkeypatch):
    import workspace_api as api
    assert api.ga_client_guard_on()
    monkeypatch.setenv("SCOUT_GA_CLIENT_GUARD", "0")
    assert not api.ga_client_guard_on()
    src = (ROOT / "workspace_api.py").read_text(encoding="utf-8")
    assert '**({"ga_guards": True} if ga_client_guard_on() else {})' in src


def test_board_drop_best_never_names_a_ga_row_and_rollback(monkeypatch):
    import bell_feed
    ga = _rec()[0]
    plain = json.loads(json.dumps(_rec(PLAIN)[0]))
    plain["offer"]["offer_id"] = "other"
    for r in (ga, plain):
        assert bell_feed.letter(r) and bell_feed.chance(r) is not None
    doc = bell_feed.summarize("nba", "prizepicks", [ga, plain], NOW.timestamp())
    assert [b["key"] for b in doc["best"]] == [bell_feed.row_key(plain)]
    assert doc["n"] == 2 and doc["graded"] == 2 and bell_feed.row_key(ga) in doc["keys"]       # counts / keys unchanged
    only = bell_feed.summarize("nba", "prizepicks", [_no_flags(ga)], NOW.timestamp())             # flags missing: scout.ga
    assert only["best"] == []
    monkeypatch.setenv("SCOUT_GA_ALERT_GUARD", "0")
    back = bell_feed.summarize("nba", "prizepicks", [ga, plain], NOW.timestamp())
    assert {b["key"] for b in back["best"]} == {bell_feed.row_key(ga), bell_feed.row_key(plain)}


@pytest.mark.parametrize("grade_only", [True, False])
def test_polymarket_unavailable_under_cannot_be_recommended(grade_only):
    import workspace_sports as ws
    import workspace_alerts as wa
    import bell_feed
    import slip_quality
    import potd
    doc, market, quote = _ws_doc(dict(X_OPEN if grade_only else PLAIN, ln="under"), (1, 0))
    doc["fc"]["f1"].update(po=.34, pu=.66)
    quote["p"] = "polymarket"
    row, idx = ws.record_of("nba", doc, market, quote, {})
    assert row["scout"]["side"] == "under" and row["offer"]["under"]["offered"] is False
    assert not wa.actionable(row)
    assert not wa.match(row, {"side": "under"}, set(), [row], NOW.timestamp())
    assert slip_quality.exclusion(row, NOW, None, True)
    assert potd.exclusion("nba", row, NOW, "2026-12-21")
    assert not bell_feed.summarize("nba", "polymarket", [row], NOW.timestamp())["best"]
    if grade_only:
        assert row["scout"]["units"] == row["scout"]["units_model"] == 0
    leg, snap = _leg_snap(row, idx, "under")
    leg["book"] = "polymarket"
    snap["index"][("polymarket", idx["rid"])] = snap["index"].pop(("prizepicks", idx["rid"]))
    snap["feeds"]["polymarket"] = {"state": "ok"}
    with patch.object(ws, "snapshot", return_value=snap):
        for auto in (True, False):
            check = ws.check_leg(None, leg, "nba", NOW, automated=auto)
            # Polymarket is comparison-only, rejected before any per-side slip validation.
            assert not check["ok"] and check["problems"][0]["code"] == "gone"
            assert "shown for comparison" in check["problems"][0]["text"]


def test_bell_downgrade_evicts_earlier_best():
    import bell_feed as bell
    prior = bell.summarize("nba", "prizepicks", [_rec(PLAIN)[0]], NOW.timestamp())
    assert prior["best"]
    assert not bell.summarize("nba", "prizepicks", iter([_rec()[0]]), NOW.timestamp(), prior)["best"]


@pytest.mark.parametrize("mode,expected", [(True, [True, True]), (["a"], [True, False]), (False, [False, False])])
def test_generated_recheck_selects_current_legs(mode, expected):
    import workspace_api as api
    from unittest.mock import Mock
    srv, h = Mock(), Mock()
    legs = [dict(_leg_snap(*_rec())[0], id=i, book=book) for i, book in zip("ab", ("prizepicks", "underdog"))]
    data = dict(legs=legs, idem="valid", automated=mode)
    seen = []

    def check(*args, automated=False):
        seen.append(automated)
        return {}

    with patch.object(api, "_read_json", return_value=data), patch.object(api, "_limited", return_value=False), \
            patch.object(api, "access", return_value=None), patch.object(api, "store"), \
            patch.object(api, "_check_one", side_effect=check), patch.object(api, "_dup_checks", side_effect=LookupError):
        api.post_recheck(h, srv, {}, "member", None, None, 1)
        assert seen == expected
        for bad in ([], ["bad"], ["a", "a"], [{}], "true"):
            data["automated"] = bad
            api.post_recheck(h, srv, {}, "member", None, None, 1)
            assert h.send.call_args.args[0] == 400
        assert seen == expected

def test_generated_recheck_observes_new_audit_hold():
    import workspace_api as api
    import self_audit
    leg, _ = _leg_snap(*_rec(PLAIN))
    with patch.object(self_audit, "held_key", return_value=True) as held:
        result = api._check_one(None, leg, None, {}, NOW, None, automated=True)
    held.assert_called_once_with("nba", leg["book"], leg["row_id"])
    assert not result["ok"] and result["problems"][0]["code"] == "not_gradable"
