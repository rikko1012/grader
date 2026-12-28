"""ap-1 (grade_every): every line a member can take carries a grade and a stake; everything that picks keeps the model's own.
Owner 2026-12-23: "we need to have every single player prop available with a model grade and stake"."""
import copy
import gc
import json
import threading
import time
import weakref

import pytest

import grade_every as g

NOW = 1_798_000_000.0
START = "2027-01-02T00:00:00Z"


def row(n=1, *, sport="nba", app="underdog", line=10.5, over=1.0, under=1.0, stat="points", player="p1", period="full_game", lt="standard",
        scout=None, history=None, market=None, state="ok", **kw):
    side = lambda v: {"offered": v is not None, "payout": v if app == "underdog" else None, "price": None if app in ("underdog", "prizepicks") else v}
    sc = {"side": None, "grade": None, "units": None, "p_side": None, "p_over": None, "p_under": None, "projection": None, "stake_reason": None,
          "hold": {"label": "No grade", "short": "Stat not graded", "reason": "x"}, "validation": {"detail": "x"}}
    sc.update(scout or {})
    return dict({"key": f"{sport}.{player}.{stat}", "sport": sport, "event": {"id": "e1", "status": "scheduled", "start_utc": START, "lock_utc": START},
                 "player": {"key": player, "name": player, "team": "T"}, "market": {"stat": stat, "stat_label": stat, "period": period, "line_type": lt},
                 "offer": {"platform": app, "platform_label": app.title(), "offer_id": f"o{n}", "line": line, "over": side(over), "under": side(under)},
                 "state": {"kind": state, "reason": None}, "scout": sc, "history": history or {}, "market_chance": market}, **kw)


def hist(over, under, avg):
    return {"l20": {"over": over, "under": under, "n": over + under}, "avg": avg}


def body(*rows, **extra):
    return json.dumps(dict({"sport": "nba", "records": list(rows), "feeds": {}}, **extra), separators=(",", ":")).encode()


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    yield
    g.reset()


def read(b):
    return {r["offer"]["offer_id"]: r for r in json.loads(b)["records"]}


OPEN = [row(1), row(2, player="p2", history=hist(15, 5, 14.0)), row(3, player="p3", over=1.4, under=.7),
        row(4, player="p4", under=None, line=.5, stat="goals", over=3.2), row(5, player="p5", app="prizepicks", market={"p_over": .6, "p_under": .4, "sources": 3}),
        row(6, player="p6", app="prizepicks", under=None, lt="demon", history=hist(3, 17, 8.0)), row(7, player="p7", app="fanduel", over=1.6, under=2.3),
        row(8, player="p8", app="polymarket", over=.4, under=.99), row(9, player="p9", stat="pp_new stat", history={"trend": [3.0], "l5": {"over": 2, "under": 1, "n": 3}}),
        row(10, player="p10", scout={"p_over": .7, "p_under": .3, "hold": {"short": "No clear side"}}),
        row(11, player="p11", sport="soccer", under=None, line=.5, scout={"side": "over", "grade": "Lean", "p_side": .118, "p_over": .118, "p_under": .882, "hold": None,
            "offer_fact": {"actionable": False, "model_side": "under", "model_p": .882}}),
        row(12, player="p12", scout={"side": "over", "grade": "A", "units": 0.0, "p_side": .64, "p_over": .64, "p_under": .36, "hold": None}),
        row(13, player="p13", sport="cs2", scout={"side": "under", "grade": None, "units": 0.0, "p_side": .52, "p_over": .48, "p_under": .52, "hold": None})]


def test_grades_require_evidence_for_the_side():
    prior_errors = g.STATS["errors"]  # cumulative across tests, including the malformed-input cases
    out = read(g.board_body("nba", body(*OPEN)))
    assert len(out) == len(OPEN) and g.STATS["errors"] == prior_errors
    for r in out.values():
        s = r["scout"]
        if r["offer"]["offer_id"] in ("o1", "o8"):  # no player evidence, unusable exchange quote
            assert s["p_side"] is s["side"] is s["grade"] is None
            assert s["units"] == 0 and r["research_only"] and not r["slip_ok"]
            continue
        if r["offer"]["offer_id"] == "o6":                      # one-1: a demon of a prop without a standard line shows its chance only
            assert s["grade"] is None and s["units"] is None and 0 < s["p_side"] < 1 and s["hold"]
            continue
        assert s["side"] in ("over", "under") and r["offer"][s["side"]]["offered"], r["offer"]["offer_id"]
        if r["offer"]["offer_id"] == "o11":
            assert s["offer_fact"]["actionable"] is False and s["units"] == 0 and s["grade"] is None
            assert not r["slip_ok"]
            continue
        assert 0 < s["p_side"] < 1 and s["units"] > 0 and not s.get("hold") and s["stake_reason"]
        assert s["grade"] or r["sport"] == "cs2"
        assert s["p_side"] >= .5 or s["grade"] == "D"
    assert out["o12"]["scout"]["grade"] == "A" and out["o12"]["scout"]["units"] == 1.0 and out["o12"]["scout"]["units_model"] == 0.0
    assert out["o13"]["scout"]["units"] == .5 and out["o13"]["scout"]["grade"] is None          # CS2 prints its own Lean wording


def test_generic_one_sided_grade_cannot_replace_a_soccer_unavailable_side():
    out = read(g.board_body("nba", body(*OPEN)))
    ordinary = out["o4"]["scout"]
    assert (ordinary["side"], ordinary["grade"], ordinary["units"]) == ("over", "D", .1)
    assert "offers Over only; Under is the likelier side" in ordinary["validation"]["detail"]
    assert "offer_fact" not in ordinary
    soccer = out["o11"]["scout"]
    assert (soccer["side"], soccer["grade"], soccer["units"]) == ("over", None, 0)
    assert soccer["p_side"] == pytest.approx(.118)
    assert soccer["offer_fact"] == {"actionable":False, "model_side":"under", "model_p":.882}


def test_the_models_own_stake_is_never_changed():
    mine = row(1, scout={"side": "over", "grade": "B", "units": .5, "p_side": .57, "p_over": .57, "p_under": .43, "hold": None, "stake_reason": "keep"})
    b = body(mine)
    assert g.board_body("nba", b) is b
    out = g.board_body("nba", body(mine, row(2, player="p2")))
    assert json.dumps(mine, separators=(",", ":")).encode() in out                               # byte for byte


@pytest.mark.parametrize("fact", [
    dict(scout={"hold": {"short": "Ruled out", "code": "av_out"}}), dict(scout={"hold": {"short": "Check start time"}}),
    dict(event={"id": "e1", "status": "started", "start_utc": START}), dict(event={"id": "e1", "status": "scheduled", "start_utc": "2020-01-01T00:00:00Z"})])
def test_facts_are_never_graded(fact):
    b = body(row(1, **fact))
    assert g.board_body("nba", b) is b


def test_a_line_with_no_side_to_take_is_left_out_of_the_board_only():
    none = row(1, app="polymarket", over=None, under=None)
    for rows in ((none, row(2)), (row(2), none), (row(2), none, row(3, player="p3"))):
        out = read(g.board_body("nba", body(*rows)))
        assert "o1" not in out and "o2" in out
        g.reset()
    assert json.loads(g.board_body("nba", body(none)))["records"] == []
    g.board_body("nba", body(row(2)))
    assert "o1" in read(g.board_body("nba", body(none, row(3)), "fanduel"))                       # another app's tab keeps its own rows


def test_two_apps_never_show_opposite_sides_of_one_line():
    a = row(1, app="prizepicks", history=hist(12, 8, 11.4))
    b_ = row(2, app="underdog", history={}, scout={"projection": 9.1})
    c = row(3, app="fanduel", over=1.9, under=1.9)
    d = row(4, app="underdog", under=None, history=hist(20, 0, 30.0), over=1.0)
    out = read(g.board_body("nba", body(a, b_, c, d)))
    ps = {round(r["scout"]["p_over"], 6) for r in out.values()}
    assert len(ps) == 1, ps
    far = read(g.board_body("nba", body(a, b_, row(5, app="betrivers", over=2.4, under=1.55, line=14.5))))
    assert far["o5"]["scout"]["p_over"] < far["o1"]["scout"]["p_over"]                            # the same prop at a higher line


def test_a_long_payout_never_raises_a_letter_and_shrinks_the_stake():
    assert g.letter("nba", .56, 1.0) == g.letter("nba", .56, 3.0) == "B"
    assert g.letter("nba", .70, .6) == "Lean" and g.letter("nba", .70, None) == "Lean"
    assert g.letter("soccer", .49, 5.0) == "D"
    assert [g.stake("soccer", "A", r) for r in (1.0, 1.6, 3.5)] == [2.0, .25, .1]
    assert g.stake("nba", "Lean") == .5 and g.stake("nba", "D") == .1


def test_new_nba_letters_from_prices_stop_at_b():
    r = row(1, app="prizepicks", market={"p_over": .75, "p_under": .25, "sources": 4})
    s = read(g.board_body("nba", body(r)))["o1"]["scout"]
    assert s["grade"] == "B" and .58 < s["p_side"] < .60 and s["ap"] == "books"
    own = row(2, over=.65, under=1.5)                                                            # the app prices the side itself: its real chance
    assert read(g.board_body("nba", body(own)))["o2"]["scout"]["p_side"] > .62


def test_a_new_grade_is_marked_so_nothing_picks_it():
    s = read(g.board_body("nba", body(row(1))))["o1"]
    assert s["scout"]["ga"] == "ga-1" and s["scout"]["units_model"] == 0.0 and s["slip_ok"] is False and s["research_only"] is True
    assert "manual_track" not in s


def test_the_input_is_never_changed():
    for r in OPEN:
        keep = copy.deepcopy(r)
        g.view(r, None, NOW)
        assert r == keep


def test_switch_off_returns_the_same_objects(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    b, rec, pay = body(*OPEN), row(1), {"on_side": True, "scout_side": "over", "grade": "A", "units": 0}
    assert g.board_body("nba", b) is b and g.tail_body("nba", b, b + b" ") == b + b" " and g.card_body("nba", "underdog", "o1", b) is b
    assert g.member_row("nba", rec) is rec and g.receipt("nba", pay) is pay and g.mark("nba") is None
    monkeypatch.delenv("SCOUT_GRADE_EVERY")
    assert g.board_body("nba", b) is b                                                            # tests and scripts: off unless asked


def test_a_reset_forgets_the_copy_a_background_pass_was_still_to_make(monkeypatch):
    """The next board is graded behind the readers: a pass that starts after a reset must not bring the forgotten board back."""
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "0")
    late = []

    class Later:
        def __init__(self, target, **k):
            late.append(target)

        def start(self):
            pass
    g.board_body("nba", body(row(1)))
    monkeypatch.setattr(g.threading, "Thread", Later)
    g.board_body("nba", body(row(1), row(2, player="p2")))              # served from the last copy; the next one is still to be made
    assert len(late) == 1
    g.reset()
    late[0]()
    b3 = body(row(3))
    assert set(read(g.board_body("nba", b3))) == {"o3"}


def test_the_off_switch_set_on_render_reaches_the_real_server():
    """The browser fixtures set every default switch to 1 themselves; the server only fills in what the environment leaves out."""
    import server
    off, unset = {"SCOUT_GRADE_EVERY": "0"}, {}
    server.apply_default_flags(off)
    server.apply_default_flags(unset)
    assert off["SCOUT_GRADE_EVERY"] == "0" and unset["SCOUT_GRADE_EVERY"] == "1"


def test_a_new_workspace_never_serves_the_board_of_the_one_before(monkeypatch):
    """Members keep the last board while the next is made; after workspace_api.reset (each browser test) there is no last board."""
    import workspace_api
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "0")
    b1, b2 = body(row(1)), body(row(1), row(2, player="p2"))
    g.board_body("nba", b1)
    workspace_api.reset()
    assert set(read(g.board_body("nba", b2))) == {"o1", "o2"}


def test_one_copy_per_board_and_the_last_one_while_the_next_is_made(monkeypatch):
    b1, b2 = body(row(1)), body(row(1), row(2, player="p2"))
    first = g.board_body("nba", b1)
    assert g.board_body("nba", b1) is first and g.STATS["built"] >= 1
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "0")
    gate, real = threading.Event(), g.build
    monkeypatch.setattr(g, "build", lambda *a, **k: (gate.wait(5), real(*a, **k))[1])
    assert g.board_body("nba", b2) is first                                                       # nobody waits
    assert g.board_body("nba", b2) is first
    gate.set()
    for _ in range(200):
        if g._OUT["nba", None]["src"] is b2:
            break
        threading.Event().wait(.02)
    assert len(read(g.board_body("nba", b2))) == 2
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    b3 = body(row(3))
    g._OUT["nba", None]["next_at"] = NOW - g.SERVE_OLD_S - 1                                      # too old: made before it is served
    assert set(read(g.board_body("nba", b3))) == {"o3"}


def test_opened_cards_never_keep_old_boards_in_memory():
    """Dec 23: every opened card kept the 20 MB board it was made from; 200 cards from changing boards took the site down."""
    class Board(bytes):                                       # bytes take no weak reference, something they carry does
        pass

    class Tag:
        pass
    alive, marks = [], []
    for n in range(12):
        b = Board(body(row(1, line=20.5 + n)))
        b.tag = Tag()
        alive.append(weakref.ref(b.tag))
        g.board_body("nba", b, wait=True)
        card = json.dumps({"record": row(1, line=20.5 + n), "books": []}).encode()
        assert g.card_body("nba", "underdog", f"o{n}", card) != card
        marks.append(g.mark("nba"))
        del b
    gc.collect()
    assert sum(r() is not None for r in alive) == 1           # the board of now, and no other
    assert len(set(marks)) == 12 and all(isinstance(m, int) for m in marks)
    assert len(g._CARDS) == 12


def test_a_body_it_cannot_read_goes_out_as_it_was(monkeypatch):
    for b in (b"", b"{}", b'{"records":[{"a":', b"\xff\xfe"):
        assert g.board_body("nba", b) is b
    odd = row(1)
    odd["offer"]["line"] = "x"
    weird = row(2, scout={"p_over": "a", "projection": "b"}, history=[1, 2])
    out = read(g.board_body("nba", body(odd, weird, row(3, history=hist(15, 5, 14.0)))))
    assert len(out) == 3 and out["o3"]["scout"]["grade"]


def test_the_card_shows_what_the_board_shows():
    a, b_ = row(1, app="prizepicks"), row(2, app="fanduel", over=1.55, under=2.4)
    board = read(g.board_body("nba", body(a, b_)))
    doc = {"record": a, "books": [{"platform": "fanduel", "row_id": "o2", "p_side": None, "grade": None, "scout_side": None}], "history": {"series": []}}
    raw = json.dumps(doc).encode()
    out = g.card_body("nba", "prizepicks", "o1", raw)
    card = json.loads(out)
    keys = ("side", "grade", "units", "p_side", "p_over", "ap")
    assert [card["record"]["scout"][k] for k in keys] == [board["o1"]["scout"][k] for k in keys]
    assert card["books"][0]["grade"] == board["o2"]["scout"]["grade"] and card["books"][0]["scout_side"] == "over"
    assert g.card_body("nba", "prizepicks", "o1", raw) is out                                     # one copy per card body
    assert g.card_body("nba", "x", "y", b"{}") == b"{}" and g.card_body("nba", "x", "y", b"nope") == b"nope"


def test_price_only_rows_carry_the_boards_grade():
    base = body(row(1, market={"p_over": .62, "p_under": .38, "sources": 2}, app="prizepicks"))
    a = g.board_body("nba", base)
    nv = row(9, app="novig", over=None, under=None, exchange_only=True, comparison_only=True, scout={"hold": {"short": "View only"}})
    nv["offer"].update(over={"offered": True, "ask": .7}, under={"offered": True, "ask": .8})
    att = a[:-1] + b',"novig_rows":' + json.dumps([nv, nv]).encode() + b',"comparison_rows":[]}'
    out = json.loads(g.tail_body("nba", a, att))
    s = out["novig_rows"][0]["scout"]
    assert (s["side"], s["grade"], s["p_side"]) == ("over", "Lean", out["records"][0]["scout"]["p_side"])
    assert s["units"] == 0 and s["no_stake"] == "price_old" and out["novig_rows"][0]["slip_ok"] is False
    assert len(out["novig_rows"]) == 2 and out["comparison_rows"] == []
    assert out["records"] == json.loads(a)["records"]
    assert g.tail_body("nba", a, a) is a


def test_a_tracked_pick_keeps_the_stake_the_member_saw():
    p = {"on_side": True, "scout_side": "over", "grade": "A", "units": 0, "stake_reason": "Stakes remain 0."}
    out = g.receipt("nba", p)
    assert out["units"] == 1.0 and out["units_model"] == 0 and "1U" in out["stake_reason"] and p["units"] == 0
    for same in (dict(p, on_side=False), dict(p, units=2.0), dict(p, scout_side=None), None):
        assert g.receipt("nba", same) is same


def test_every_answer_members_read_goes_through_it(monkeypatch):
    import workspace_api as api
    seen = {}

    class H:
        headers = {}

        def send_shared(self, key, st, b, **k):
            seen["body"] = b

        def send(self, st, b, *a, **k):
            seen["body"] = b
    first = row(1, history=hist(15, 5, 14.0))
    b = body(first, row(2, player="p2", app="prizepicks", history=hist(6, 14, 8.0)))
    snap = {"body": b, "index": {}, "feeds": {}}
    monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: "nhl")
    monkeypatch.setattr(api, "_adapter", lambda s: type("A", (), {"snapshot": staticmethod(lambda srv, sp: snap)}))
    monkeypatch.setattr(api, "_comparison_body", lambda h, sport, s, bb: bb)
    api.get_board(H(), None, {}, "m", None, "n")
    assert all(r["scout"]["grade"] and r["scout"]["units"] for r in json.loads(seen["body"])["records"])
    assert snap["body"] is b                                                                      # what Auto-build and alerts read is untouched
    assert json.loads(api._member_tab("nhl", "fanduel", 200, b))["records"][0]["scout"]["grade"]
    assert api._member_tab("nhl", "fanduel", 503, b) is b
    st, card = api._held_card("nhl", "underdog", "o1", (200, json.dumps({"record": first}).encode()))
    assert json.loads(card)["record"]["scout"]["units"] > 0
    got = (404, b"{}")
    assert api._held_card("nhl", "underdog", "o1", got) is got


def test_the_break_even_follows_the_side_now_shown(monkeypatch):
    monkeypatch.setenv("SCOUT_PARITY_EDGE", "1")
    s = read(g.board_body("nba", body(row(1, history=hist(15, 5, 14.0)), row(2, player="p2", over=1.4, under=.7))))
    assert .5 < s["o1"]["parity"]["be"] < .6 and "ev" not in {k for k, v in s["o1"]["parity"].items() if v is not None}
    assert (s["o2"].get("parity") or {}).get("be") != s["o1"]["parity"]["be"]                     # a 0.7x side has its own number or none


def test_estimated_gaps_rank_after_primary_positive_gaps_and_cannot_inherit_ev():
    import board_first
    r = row(scout={"ap": "form", "ga": g.MARK, "side": "under", "p_side": .56})
    r["parity"] = {"be": .54, "ev": .12}
    s, o = r["scout"], r["offer"]
    v, rated = board_first._edge(r, s, o, False, True, .54)
    assert v == pytest.approx(2) and rated == 0
    assert board_first._edge_tier({}, 1) < board_first._edge_tier(s, v) < board_first._edge_tier({}, -1)
    assert board_first._edge_tier(s, -1) < board_first._edge_tier({"no_stake": True}, 5)
    for source in ("payout", "share", "usual"):
        assert board_first._edge(r, dict(s, ap=source), o, False, True, .54) == (None, 0)
    assert board_first._edge(r, s, o, True, True, .54) == (None, 0)
    o["under"]["payout"] = .8
    assert board_first._edge(r, s, o, False, True, .54) == (None, 0)


def test_the_page_opens_the_card_for_these_lines_and_names_d():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "web"
    hub, tour = (root / "upgrade-hub.js").read_text(encoding="utf-8"), (root / "v3" / "tour.js").read_text(encoding="utf-8")
    assert "!!r.scout?.ap&&!r.extra" in hub and "if(r.exchange_only&&!s.ap)" in hub and "D 0.1U" in hub
    assert "ev = f.grade_every === true" in tour and "['D', " in tour


def test_speed_on_a_full_board():
    rows = [row(i, player=f"p{i % 900}", line=5.5 + i % 9, over=1.1, under=.9, history=hist(9, 11, 9.0)) for i in range(4000)]
    b = body(*rows)
    t = time.perf_counter()
    out = g.board_body("nba", b)
    assert time.perf_counter() - t < 4 and len(json.loads(out)["records"]) == 4000


# ------------------------------------------------------------------------------------------------------------------------- ap-2
def dk(n, kind="milestone", over=-150, **kw):
    """ESPN's DraftKings line: no offered side, the American odds beside it."""
    r = row(n, app="draftkings", over=None, under=None, **kw)
    prices = [over, 120] if kind == "line" else [over]
    r["offer"].update(reported_prices=prices, reference_kind=kind, price_side_known=kind == "milestone", price_over=over if kind == "milestone" else None,
                      price_under=None)
    return dict(r, extra={"platform": "draftkings", "view_only": True, "reference_only": True, "price_comparable": False})


def test_draftkings_lines_are_graded_and_their_offer_is_sent_unchanged():
    rows = [dk(1, line=9.5, history=hist(14, 6, 12.0)), dk(2, "line", player="p2", over=-125, history=hist(4, 16, 8.0)),
            dk(3, player="p3", over=250, history=hist(3, 17, 7.0))]
    src = copy.deepcopy(rows)
    for book in (None, "draftkings"):
        out = read(g.board_body("nba", body(*rows), book))
        assert len(out) == 3
        for r, was in zip((out["o1"], out["o2"], out["o3"]), src):
            s = r["scout"]
            assert s["side"] in g.SIDES and s["grade"] and s["units"] > 0 and r["extra"]["graded"] and r["extra"]["reference_only"]
            assert r["offer"] == was["offer"] and r["slip_ok"] is False
        assert out["o1"]["scout"]["side"] == "over" and out["o2"]["scout"]["side"] == "under"
        assert out["o3"]["scout"]["side"] == "over" and out["o3"]["scout"]["grade"] == "D"     # "13+" has no Under to take


def test_a_draftkings_line_the_board_knows_keeps_the_boards_side():
    base = row(1, app="prizepicks", market={"p_over": .42, "p_under": .58, "sources": 3})
    g.board_body("nba", body(base))
    s = read(g.board_body("nba", body(dk(2, "line", over=-140)), "draftkings"))["o2"]["scout"]
    assert s["side"] == "under"


@pytest.mark.parametrize("rows", [
    [row(1, line=1.5, stat="threes", app="prizepicks", history=hist(9, 11, 1.7))],                                      # an average over a low line
    [row(1, line=20.5, app="fanduel", over=1.95, under=1.85, history=hist(12, 8, 24.0)), row(2, line=22.5, app="prizepicks")],   # prices against our number
    [row(1, line=5.5, stat="assists", app="prizepicks", market={"p_over": .56, "p_under": .44, "sources": 4}, scout={"projection": 5.1})],
    [row(1, line=.5, stat="rec_yds", sport="nfl", app="fanduel", over=2.4, under=1.55, history=hist(3, 10, 2.0))],
    [row(1, line=3.5, stat="rebounds", sport="cbb", app="prizepicks", scout={"p_over": .598, "p_under": .402, "projection": 3.41, "hold": {"short": "Models differ"}})]])
def test_the_projection_is_on_the_side_of_the_pick(rows):
    out = read(g.board_body(rows[0]["sport"], body(*rows)))
    seen = set()
    for r in out.values():
        s, line = r["scout"], r["offer"]["line"]
        assert s["projection"] >= 0
        assert round(s["projection"], 1) == line or (s["projection"] > line) == (s["side"] == "over"), (line, s["side"], s["projection"])
        seen.add(s["projection"])
    assert len(seen) == 1                                    # one number per prop


def test_a_price_near_even_leaves_the_side_to_the_projection():
    near = row(1, line=20.5, app="prizepicks", market={"p_over": .507, "p_under": .493, "sources": 3}, history=hist(4, 16, 14.0))
    far = row(2, player="p2", line=20.5, app="prizepicks", market={"p_over": .56, "p_under": .44, "sources": 3}, history=hist(4, 16, 14.0))
    out = read(g.board_body("nba", body(near, far)))
    assert out["o1"]["scout"]["side"] == "under" and .5 <= out["o1"]["scout"]["p_side"] < .52
    assert out["o2"]["scout"]["side"] == "over"


def test_models_that_differ_stay_a_lean():
    r = row(1, sport="cbb", line=3.5, stat="rebounds", app="prizepicks",
            scout={"p_over": .60, "p_under": .40, "projection": 3.41, "hold": {"short": "Models differ"}})
    s = read(g.board_body("cbb", body(r)))["o1"]["scout"]
    assert s["grade"] == "Lean" and s["p_side"] < .55


@pytest.mark.parametrize("text", [
    "Grader grade. Stakes remain 0.", "No stake: the market prices this side at least as highly.", "Decided results only (pushes return). No stake."])
def test_no_card_says_no_stake_beside_a_stake(text):
    own = row(1, scout={"side": "over", "grade": "Lean", "units": 0.0, "p_side": .53, "p_over": .53, "p_under": .47, "hold": None,
                        "validation": {"kind": "k", "label": "l", "detail": text}})
    s = read(g.board_body("nba", body(own)))["o1"]["scout"]
    assert s["units"] > 0 and "stake" not in s["validation"]["detail"].lower() and s["validation"]["detail"].startswith("Our model")
    keep = copy.deepcopy(own)
    keep["scout"]["units"] = 1.0
    assert read(g.board_body("nba", body(keep)))["o1"]["scout"]["validation"]["detail"] == text      # its own stake, its own words


def test_one_player_under_two_spellings_shares_the_numbers():
    a = row(1, sport="cfb", player="cfb:pp:1", app="prizepicks", stat="rush_yds", line=40.5, history=hist(5, 15, 25.0))
    b = row(2, sport="cfb", player="cfb:ud:9", stat="rush_yds", line=40.5)
    c = row(3, sport="cfb", player="cfb:ud:7", stat="rush_yds", line=40.5)
    a["player"]["name"], b["player"]["name"], c["player"]["name"] = "Dierre Hill Jr.", "Dierre Hill", "Dierre Hill"
    b["event"] = dict(b["event"], id="other-id")
    c["player"]["team"] = "OTHER"
    out = read(g.board_body("cfb", body(a, b, c)))
    assert out["o1"]["scout"]["projection"] == out["o2"]["scout"]["projection"] and out["o2"]["scout"]["ap"] == "form"
    assert out["o3"]["scout"]["ap"] == "usual"               # another team: another player
    assert g._name("nba", "Chris Anderson Jr.") == g._name("nba", "Christian Anderson")


def test_a_half_a_quarter_and_two_players_get_a_projection():
    full = row(1, sport="nfl", stat="rush_yds", line=60.5, app="prizepicks", history=hist(10, 10, 62.0))
    half = row(2, sport="nfl", stat="rush_yds", line=28.5, app="prizepicks", period="first_half")
    mate = row(3, sport="nfl", stat="rush_yds", line=40.5, app="prizepicks", player="p3", history=hist(9, 11, 41.0))
    duo = row(4, sport="nfl", stat="pp_combo_x", line=99.5, app="prizepicks", player="duo")
    duo["player"]["name"], duo["player"]["team"], duo["market"]["stat_label"] = "p1 + p3", "T/T2", "Rush Yards (Combo)"
    mate["player"]["team"] = "T2"
    out = read(g.board_body("nfl", body(full, half, mate, duo)))
    assert 25 < out["o2"]["scout"]["projection"] < 35 and out["o2"]["scout"]["ap"] == "form"
    assert abs(out["o4"]["scout"]["projection"] - 103) < 1 and out["o4"]["scout"]["side"] == "over"


def test_the_page_prints_a_draftkings_grade_and_stake():
    hub = open("web/upgrade-hub.js", encoding="utf-8").read()
    line = next(x for x in hub.splitlines() if x.strip().startswith("const notOffered="))
    assert "!!r.extra.graded&&!r.extra.reference_only" in line
