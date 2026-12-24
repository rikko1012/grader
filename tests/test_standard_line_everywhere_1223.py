"""std-2 (owner, Dec 23 2026: "make sure we are grading off standard line for all sports not demons, goblins or alt lines"): the places that
read the model's untouched copy of a board, beside the board itself: alerts, the bell, the slip explanation, posts, the classic pages, the
card's book list, the arbitrage sheet, the public page, the Genie, a tracked pick. None prints, picks, counts, posts or shares a letter on
another line than the prop's standard one, or one that ignores a low payout; each with the switches at 0 is as it was."""
import json
import shutil
import subprocess
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import bell_feed
import distinct_api
import distinct_core
import every_track
import grade_every as g
import letter_containment as lc
import posts
import potd
import workspace_alerts
import workspace_api as wa
import workspace_books
import workspace_genie
import workspace_lol
import workspace_market_edge as me
from tests.test_grade_every_1223 import NOW, on  # noqa: F401
from tests.test_standard_line_1223 import at, defaults, own  # noqa: F401
from tests.test_posts_lc1 import add, db, row as post_row  # noqa: F401
from tests.test_workspace_all_sports import env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
OFF = ("SCOUT_STD_LINE", "SCOUT_LETTER_PAYS", "SCOUT_ONE_CHANCE")
STAKED = {"no_stake": None, "units_model": 1.0}


def prop(player="p1", first=1, sport="nba"):
    """A prop as the snapshots hold it: standard B+, a demon the model gives A+, and Underdog's line that pays 0.62x with an A+."""
    kw = {"sport": sport, "player": player}
    return [at(first, 6.5, scout=own(.62, "B+", **STAKED), **kw), at(first + 1, 9.5, kind="demon", scout=own(.81, "A+", **STAKED), **kw),
            at(first + 2, 6.5, "underdog", over=.62, under=1.3, scout=own(.80, "A+", **STAKED), **kw)]


def off(monkeypatch):
    for k in OFF:
        monkeypatch.setenv(k, "0")


# --------------------------------------------------------------------------------------------------------------------------- alerts
def alert_rows(monkeypatch, recs):
    body = json.dumps({"feeds": {"prizepicks": {"state": "ok"}, "underdog": {"state": "ok"}}, "records": recs}).encode()
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setattr(wa, "SPORTS", ("nba",))
    monkeypatch.setattr(wa, "_adapter", lambda sport: types.SimpleNamespace(snapshot=lambda *a: {"body": body}))
    return {r["offer"]["offer_id"]: r for r in workspace_alerts.live_rows(None)}


def test_an_alert_rule_never_matches_a_side_line_or_a_letter_before_its_payout(monkeypatch):
    rule = {"minGrade": "B+"}
    hit = lambda rows: {k for k, r in rows.items() if workspace_alerts.match(r, rule, [], list(rows.values()), NOW)}  # noqa: E731
    got = alert_rows(monkeypatch, prop())
    assert got["o1"]["scout"]["grade"] == "B+" and got["o2"]["scout"]["grade"] is None and got["o2"]["scout"]["hold"]
    assert got["o3"]["scout"]["grade"] == "Lean" and "o2" not in hit(got) and "o3" not in hit(got)
    off(monkeypatch)
    was = alert_rows(monkeypatch, prop())
    assert [r["scout"]["grade"] for r in was.values()] == ["B+", "A+", "A+"]


# ------------------------------------------------------------------------------------------------------------------------- the bell
def test_a_drop_counts_and_names_the_letters_members_read(monkeypatch, tmp_path):
    monkeypatch.setattr(bell_feed, "_WATCH", {"w": bell_feed.Watcher(drop_min=3)})
    monkeypatch.setattr(bell_feed, "push_on", lambda: True)
    pushed = []
    monkeypatch.setattr(bell_feed, "push_drop", lambda doc, recs, now: pushed.extend(recs))
    std, demon, low = prop()
    more = [at(n, 5.5, scout=own(.51, "Lean"), player=f"q{n}") for n in (20, 21)]
    units = lambda pp, ud: {("nba", "prizepicks"): (True, pp), ("nba", "underdog"): (True, ud)}  # noqa: E731
    assert bell_feed.pass_once(None, NOW, tmp_path, units([], [])) == []
    one, = bell_feed.pass_once(None, NOW + 60, tmp_path, units([std, demon, *more], [low]))
    assert (one["n"], one["graded"], one["bplus"]) == (4, 1, 1) and [b["key"] for b in one["best"]] == ["nba|prizepicks|o1"]
    assert "B+" in bell_feed.drop_text(one) and "A+" not in bell_feed.drop_text(one)
    assert {r["offer"]["offer_id"]: r["scout"]["grade"] for r in pushed}["o2"] is None


def test_a_demon_that_arrives_later_is_read_beside_its_standard_line():
    std, demon, low = prop()
    units = {("nba", "prizepicks"): (True, [std, demon]), ("nba", "underdog"): (True, [low])}
    new, = bell_feed.as_shown("nba", [demon], units)
    assert new["scout"]["hold"]["short"] == "Standard line 6.5" and new["scout"]["grade"] is None and demon["scout"]["grade"] == "A+"
    assert bell_feed.as_shown("nba", [std], units) == [std]


def test_a_drop_that_cannot_be_read_names_no_letter(monkeypatch):
    monkeypatch.setattr(g, "for_slips", lambda *a: 1 / 0)
    new, = bell_feed.as_shown("nba", prop()[:1], {})
    assert new["scout"]["grade"] is None


# --------------------------------------------------------------------------------------------------- slip explanation, pick events
def test_the_slip_explanation_prints_no_letter_on_a_side_line(monkeypatch):
    recs = prop()
    monkeypatch.setattr(workspace_books, "records", lambda srv, sport: (recs, {}))
    monkeypatch.setattr(distinct_api, "_BOARDS", {})
    board, _ = distinct_api.board(None, "nba")
    std, demon, low = (board.by_offer[(a, o)] for a, o in (("prizepicks", "o1"), ("prizepicks", "o2"), ("underdog", "o3")))
    assert [distinct_core.letter(r) for r in (std, demon, low)] == ["B+", None, None]
    assert distinct_core.read_text(demon) == "Over \u00b7 81.0%" and distinct_core.std_note(demon) == "Standard line 6.5"
    assert distinct_core.read_text(low).startswith("Lean Over") and distinct_core.std_note(low) is None
    assert distinct_api.board(None, "nba")[0] is board                 # still one index per board


# ---------------------------------------------------------------------------------------------------------- CS2 rows, posts, classic
def raw(n, line, grade="B+", p=.63, book="prizepicks", kind=None, side="More", higher=None, lower=None, units=1.0, **kw):
    start = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    return {"id": str(n), "book": book, "player_id": 7, "nick": "tester", "player": "tester", "match_slug": "m1", "match_id": "m1", "prop": "kills", "scope": "12",
            "line": line, "graded_line": line, "side": side, "p": p, "grade": grade, "model_grade": grade, "units": units, "units_model": units, "start": start,
            "odds_type": kind, "line_type": kind or "standard", "higher": higher, "lower": lower, "over_available": True, "under_available": True,
            "team_name": "Alpha", "opp_name": "Bravo", **kw}


def test_the_cs2_rows_whose_letter_members_do_not_read(monkeypatch):
    std, demon = raw(1, 30.5), raw(2, 36.5, "A+", .8, kind="demon")
    ud = [raw(3, 30.5, "A", .7, "underdog", higher=1.0, lower=1.0), raw(4, 24.5, "A+", .85, "underdog", higher=.6, lower=1.5)]
    assert set(wa.shown_letters([std, demon])) == {id(demon)} and set(wa.shown_letters(ud)) == {id(ud[1])}
    assert wa.shown_letters([std]) == {} and wa.shown_letters([]) == {} and wa.shown_letters(None) == {}
    low = raw(5, 30.5, "A+", .72, "underdog", higher=.85, lower=1.1, units=3.0)
    sc = wa.shown_letters([low])[id(low)]
    assert sc["grade"] != "A+" and not sc.get("std") and low["grade"] == "A+"
    off(monkeypatch)
    assert wa.shown_letters([std, demon, *ud, low]) == {}


def test_a_one_sided_line_reads_beside_the_other_apps_standard_line():
    """An Underdog "higher only" line at another number than PrizePicks' standard one: a side line, as on the main board."""
    std, only = raw(1, 30.5), raw(2, 26.5, "A", .7, "underdog", higher=1.0, under_available=False)
    assert wa.shown_letters([only]) == {} and wa.shown_letters([only], [std])[id(only)]["std"]["line"] == 30.5
    assert wa.shown_letters([only], [dict(only)]) == {}                # its own copy beside it says nothing new
    assert lc.cs2_board({"rows": [only]}, [std, only])["rows"][0]["grade"] == "LEAN"
    asked = []
    other = lambda: asked.append(1) or [std]  # noqa: E731
    assert wa.shown_letters([raw(9, 30.5)], other) == {} and not asked  # the other app is read only where it can matter
    assert wa.shown_letters([only], other)[id(only)]["std"]["line"] == 30.5 and asked == [1]
    demon, other = raw(8, 36.5, "A+", .8, kind="demon"), lambda: [raw(1, 30.5, book="underdog")]  # both sides shown, no standard line in its own app
    assert wa.shown_letters([demon], other)[id(demon)]["std"]["line"] == 30.5


def test_the_old_slip_studio_reads_one_shared_copy(monkeypatch):
    import server
    made = []
    doc = {"rows": [raw(1, 30.5), raw(2, 36.5, "A+", .8, kind="demon")], "version": "v"}
    monkeypatch.setattr(server, "_GB", {})
    monkeypatch.setattr(server, "_beside", lambda: [])
    monkeypatch.setattr(server, "board_payload", lambda book: made.append(book) or doc)
    monkeypatch.setattr(server, "_closing_observe", lambda *a: None)
    got = server.studio_board("prizepicks")
    assert [r["grade"] for r in got["rows"]] == ["B+", "LEAN"] and server.studio_board("prizepicks") is got and made == ["prizepicks"]
    assert server.graded_board("prizepicks") is doc                    # the main board and the logs keep the model's own rows


def test_the_softest_defenses_list_names_the_letters_on_the_board():
    import research_api
    std, demon, low = prop()
    got = research_api._as_read("nba", [("prizepicks", "o1", {}, std), ("prizepicks", "o2", {}, demon), ("underdog", "o3", {}, low)])
    assert [r[3]["scout"]["grade"] for r in got] == ["B+", None, "Lean"] and got[0][:3] == ("prizepicks", "o1", {})
    assert (ROOT / "research_api.py").read_text(encoding="utf-8").count("_as_read(") == 3


def test_a_post_is_never_drafted_from_a_side_line_or_a_letter_before_its_payout(db, monkeypatch):  # noqa: F811
    add(db, 1, "good", "kills", 27.5, "underdog", "More", 0.608, "B", 0.5)
    add(db, 2, "cheap", "kills", 27.5, "underdog", "More", 0.608, "B", 0.5)
    add(db, 3, "two", "kills", 21.5, "underdog", "More", 0.608, "B", 0.5)
    rows = [post_row(1, "good", "kills", 27.5, "underdog", "More", "B", 0.5, id="1", higher=1.0, lower=1.0, p=.608),
            post_row(2, "cheap", "kills", 27.5, "underdog", "More", "B", 0.5, id="2", higher=.7, lower=1.4, p=.608),
            post_row(3, "two", "kills", 21.5, "underdog", "More", "B", 0.5, id="3", higher=.98, lower=1.6, p=.608)]
    other = post_row(3, "two", "kills", 27.5, "underdog", "More", "LEAN", 0.0, id="4", higher=1.0, lower=1.0, p=.52)
    for r in rows + [other]:
        r.update(over_available=True, under_available=True)
    out = posts.drafts(rows, "underdog", db, lines=rows + [other])
    assert [d["player"] for d in out["drafts"]] == ["good"]
    why = {s["line"].split()[0]: s["why"] for s in out["skipped"]}
    assert "pays less than a standard pick" in why["cheap"] and "standard line, 27.5" in why["two"]
    off(monkeypatch)
    assert {d["player"] for d in posts.drafts(rows, "underdog", db)["drafts"]} == {"good", "cheap", "two"}


def test_the_classic_cs2_board_and_slip_studio_rows(monkeypatch):
    monkeypatch.setattr(lc, "state", lambda sport: {"contained": False, "stats": [], "source": "flag off"})
    std, demon, low = raw(1, 30.5), raw(2, 36.5, "A+", .8, kind="demon"), raw(5, 30.5, "A+", .72, "underdog", higher=.85, lower=1.1, units=3.0)
    doc = {"rows": [std, demon], "updated": 1}
    a, b = lc.cs2_board(doc)["rows"]
    assert a is std and (b["grade"], b["units"]) == ("LEAN", 0.0) and "standard line, 30.5" in b["stake_reason"] and b["p"] == .8
    c, = lc.cs2_rows([low])
    assert c["grade"] in lc.LETTERS and c["grade"] != "A+" and c["units"] <= 3.0
    assert doc["rows"][1]["grade"] == "A+"
    plain = {"rows": [std]}
    assert lc.cs2_board(plain) is plain                                # nothing to change: the same object
    off(monkeypatch)
    assert lc.cs2_board(doc) is doc


def test_the_classic_cs2_card_and_its_nearby_lines(monkeypatch):
    rows = [raw(1, 30.5), raw(2, 36.5, "A+", .8, kind="demon")]
    res = {"grade": {"prop": "kills", "scope": "12", "grade": "A+", "grade_less": "LEAN", "units": 3.0}, "player_block": {"player": {"nick": "Tester"}},
           "verdict": {"side": "More", "grade": "A+", "model_grade": "A+", "units": 3.0, "p": .8, "match_id": "m1"},
           "ladder": [{"line": n, "side": "More", "grade": "A", "model_grade": "A", "units": 1.0, "p": .7} for n in (29.5, 30.5, 31.5)]}
    side = lc.std_card(res, rows, 36.5, "demon", "prizepicks")
    assert side["verdict"]["grade"] == "LEAN" and side["verdict"]["units"] == 0.0 and side["verdict"]["p"] == .8 and side["grade"]["grade"] == "LEAN"
    main = lc.std_card(res, rows, 30.5, "standard", "prizepicks")
    assert main["verdict"] is res["verdict"] and [x["grade"] for x in main["ladder"]] == ["LEAN", "A", "LEAN"]
    assert lc.std_card(res, [], 30.5, "standard") == res               # a line no board lists: as before
    # each app by its own standard number, as on the board: Underdog's 28.5 stands beside PrizePicks' 30.5, and a promo is a standard line
    both = [*rows, raw(3, 28.5, "A", .66, "underdog", higher=1.0, lower=1.0)]
    grade = lambda *a: lc.std_card(res, both, *a)["verdict"]["grade"]  # noqa: E731
    assert (grade(28.5, "standard", "underdog"), grade(28.5, "standard", "prizepicks"), grade(30.5, "standard", "underdog")) == ("A+", "LEAN", "LEAN")
    assert (grade(28.5, "standard", None), grade(30.5, "standard", None), grade(33.5, "standard", None)) == ("A+", "A+", "LEAN")
    promo = [raw(1, 30.5, kind="promo")]
    assert lc.std_card(res, promo, 30.5, "standard", "prizepicks")["verdict"] is res["verdict"]
    off(monkeypatch)
    assert lc.std_card(res, rows, 36.5, "demon") is res


def lol_line(line, kind="Standard", app="prizepicks", grade="A", pay=None, **kw):
    return {"platform": app, "line_type": kind, "line": line, "grade": grade, "pick_side": "Over", "p_over": .7, "p_under": .3, "p_push": 0.0, "projection": 9.0,
            "sides": [{"side": "Over", "offered": True, "payout": pay}, {"side": "Under", "offered": True, "payout": pay and 1.3}], **kw}


def test_the_classic_lol_board(monkeypatch):
    who = {"player": "A", "team": "T1", "opponent": "GEN", "match": "GEN vs T1", "start": "2027-01-02T00:00:00Z", "stat": "kills", "stat_name": "Kills", "scope": "Maps 1-2",
           "units": 1.0, "units_model": 0.0, "stake_reason": "x", "best_of": 3, "event": "LCK", "pick_offered": True}
    rows = [dict(lol_line(5.5, grade="B"), key="a", **who), dict(lol_line(8.5, "Demon", grade="A+"), key="b", **who), dict(lol_line(5.5, app="underdog", grade="A+", pay=.6), key="c", **who)]
    table = [lol_line(5.5, app="PrizePicks", grade="B"), lol_line(8.5, "Demon", "PrizePicks", "A+")]
    slips = {"PrizePicks": {"recommended": [{"legs": [{"key": "a"}, {"key": "b"}]}, {"legs": [{"key": "a"}]}]}}
    body = json.dumps({"rows": rows, "match_tables": [{"markets": [{"player": "A", "team": "T1", "stat_name": "Kills", "scope": "Maps 1-2", "lines": table}]}],
                       "slips": slips}).encode()
    out = json.loads(workspace_lol.shown_board(body))
    a, b, c = out["rows"]
    assert a == json.loads(body)["rows"][0] and b["grade"] is None and b["units"] is None and b["p_over"] == .7 and "standard line, 5.5" in b["stake_reason"]
    assert c["grade"] not in lc.LETTERS
    assert [x["grade"] for x in out["match_tables"][0]["markets"][0]["lines"]] == ["B", None]
    assert out["slips"]["PrizePicks"]["recommended"] == [{"legs": [{"key": "a"}]}]
    same = json.dumps({"rows": rows[:1]}).encode()
    assert workspace_lol.shown_board(same) is same and workspace_lol.shown_board(None) is None
    off(monkeypatch)
    assert workspace_lol.shown_board(body) is body


def test_the_classic_lol_page_on_the_board_the_server_makes(env):  # noqa: F811
    """/api/lol/board over HTTP on rows of a real board: a graded line's copy as a demon three higher has no letter there."""
    import copy

    import server
    fx = env
    server._LOL_MEMBER.update(mtime=None, body=None)
    rows = json.loads(server.lol_member_board())["rows"]
    k = next(i for i, r in enumerate(fx.lol.rows) if r["platform"] == "prizepicks" and any(
        x["player"] == r["player"] and x["line"] == r["line"] and x["platform"] == "prizepicks" and x["grade"] in lc.LETTERS for x in rows))
    demon = copy.deepcopy(fx.lol.rows[k])
    demon.update(market_key=demon["market_key"].replace("|standard|", "|demon|"), odds_type="demon", line=demon["line"] + 3)
    demon["forecast"].update(line=demon["line"])
    fx.lol.rows.append(demon)
    fx.lol.write()
    server._LOL_MEMBER.update(mtime=None, body=None)
    raw_, body = json.loads(server.lol_member_board()), json.loads(workspace_lol.shown_board(server.lol_member_board()))
    pick = lambda d: [x for x in d["rows"] if x["player"] == demon["player"] and x["line"] == demon["line"] and x["line_type"] == "Demon"]  # noqa: E731
    assert len(pick(raw_)) == len(pick(body)) == 1 and pick(body)[0]["grade"] is None and pick(body)[0]["units"] is None
    assert len(raw_["rows"]) == len(body["rows"]) and [x["p_over"] for x in raw_["rows"]] == [x["p_over"] for x in body["rows"]]
    assert workspace_lol.shown_board(b"not json") == b"not json"


# ----------------------------------------------------------------------------------------------- the card's other books, the sheet
def test_a_book_list_row_names_the_standard_line(monkeypatch):
    std, demon, _low = prop()
    side, near = at(8, 9.5, "sleeper", "alternate", scout=own(.7, "A"), ask=None), at(9, 6.5, "sleeper", scout=own(.62, "B+"))
    fact = lambda r: me._fact(g.for_slips("nba", [std, demon, side, near])[r])  # noqa: E731
    assert "g" not in fact(2) and fact(2)["h"] == "Standard line 6.5" and fact(2)["st"] is True
    assert fact(3)["g"] == "B+" and "h" not in fact(3) and "st" not in fact(3)
    src = (ROOT / "workspace_market_edge.py").read_text(encoding="utf-8")
    assert "grade_every.for_slips(sport, " in src and "f.st?f.h:" in (ROOT / "web/upgrade-hub.js").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------------- the Genie, a tracked pick
def test_the_genie_and_the_receipt_say_the_same_as_the_board():
    g.reset()
    std, demon, _low = prop()
    b = json.dumps({"sport": "nba", "records": [std, demon], "feeds": {}}).encode()
    shown = {r["offer"]["offer_id"]: r for r in json.loads(g.board_body("nba", b))["records"]}
    assert workspace_genie._verdict(shown["o2"], "over") == "Graded at 6.5 \u00b7 B+"
    assert workspace_genie._read(shown["o2"], "over").startswith("Grader grades the standard line, 6.5.")
    assert workspace_genie._read(shown["o1"], "over") == "Grader's read is B+ Over" + (" \u00b7 Research grade." if "Research" in workspace_genie._read(shown["o1"], "over") else ".")
    pay = {"on_side": True, "scout_side": "over", "grade": "A+", "units": 1.0, "displayed_p": .81, "forecast_grade": "A+", "forecast_units": 1.0}
    got = g.receipt("nba", pay, demon)
    assert (got["grade"], got["units"], got["std"]) == (None, 0.0, {"line": 6.5, "grade": "B+", "text": "Graded at 6.5 \u00b7 B+"})
    assert got["forecast_grade"] == "A+" and "std" not in g.receipt("nba", dict(pay, grade="B+"), std)


def test_best_prop_goes_when_its_letter_does():
    std, demon, low = prop()
    for r in (std, low, demon):
        r["scout"]["featured"] = True
    a, b, c = g.for_slips("nba", [std, low, demon])
    assert "featured" not in c["scout"] and c["scout"]["std"]
    assert a is std and a["scout"]["featured"] and b["scout"]["grade"] == "Lean" and "featured" not in b["scout"] and low["scout"]["featured"]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_shared_picture_of_a_tracked_pick():
    src = (ROOT / "web/v3/distinct.js").read_text(encoding="utf-8")
    fn = src[src.index("  function shareFacts(r) {"):src.index("  function shareText(f) {")]
    code = ("var SIDE={over:'Over',under:'Under'},num=Number.isFinite,lineTxt=String;" + fn +
            "var base={on_side:true,scout_side:'over',side:'over',player:'P',line:9.5,forecast_grade:'A+',displayed_p:.8};"
            "console.log(JSON.stringify([{grade:null,std:{text:'Graded at 6.5 \u00b7 C'}},{grade:'B'},{grade:'Lean'},{grade:null},{}].map(x=>{var f=shareFacts(Object.assign({},base,x));return [f.read,f.letter]})))")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [["Graded at 6.5 \u00b7 C", None], ["B Over", "B"], ["Lean Over", "Lean"], ["Lean Over", "Lean"], ["A+ Over", "A+"]]


# ------------------------------------------------------------------------------------------------------ right already: held in place
def test_the_prop_of_the_day_reads_a_line_whose_letter_never_changes():
    """PrizePicks' own standard line at its standard payout: std-1 has nothing to change there."""
    std, demon, low = prop()
    assert potd.BOOK == "prizepicks" and g.for_slips("nba", [std, demon, low])[0] is std
    src = (ROOT / "potd.py").read_text(encoding="utf-8")
    assert "line_type" in src


def test_every_reader_goes_through_the_boards_own_functions():
    """No second rule: none of them decides by a line's name, number or payout itself."""
    for name in ("workspace_alerts.py", "bell_feed.py", "distinct_api.py", "landing_v3.py", "workspace_market_edge.py", "workspace_markets.py", "workspace_api.py", "workspace_lol.py"):
        assert "for_slips(" in (ROOT / name).read_text(encoding="utf-8"), name
    assert "shown_letters(" in (ROOT / "posts.py").read_text(encoding="utf-8") and "shown_letters(" in (ROOT / "letter_containment.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------ the check of Dec 24: seven places that leaked
def cs2_receipt(monkeypatch, x, body, srv=None):
    """The numbers a tracked CS2 pick keeps, by the steps post_track takes after its check."""
    snap = {"body": body, "index": {(x["book"], x["id"]): x}, "at": time.time(), "feeds": {}}
    monkeypatch.setattr(wa, "snapshot", lambda srv: snap)
    leg = {"sport": "cs2", "book": x["book"], "row_id": x["id"], "side": "over", "line": x["line"], "shown_p": x["p"]}
    res = {"ok": True, "problems": [], "current": {}, "_x": x, "_ev": {}, "_fc": {"id": "f", "pick_id": 1, "grade": x["grade"], "units": x["units"], "p_pick": x["p"]}}
    r = every_track.esport(srv, leg, res)
    own_ = lambda: wa._own_fields(x, leg, r, {})  # noqa: E731
    f = every_track.esport_fields(own_, leg, r, {}) if "_shown" in r else own_()
    return wa._frozen(srv, "cs2", f["payload"], wa._leg_record("cs2", x))


def test_a_tracked_cs2_pick_keeps_what_the_board_shows(monkeypatch):
    rows = [raw(1, 30.5), raw(2, 26.5, "A+", .82, kind="goblin", units=3.0), raw(3, 30.5, "A", .75, "underdog", higher=.62, lower=1.3, units=2.0)]
    body = json.dumps({"sport": "cs2", "records": [wa.record_of(x) for x in rows], "feeds": {}}).encode()
    g.reset()                                                          # nobody has read the board yet: the pick makes it first
    std, goblin, low = (cs2_receipt(monkeypatch, x, body) for x in rows)
    shown = [r["scout"] for r in json.loads(g.board_body("cs2", body))["records"]]
    assert (std["grade"], std["units"]) == ("B+", 1.0) == (shown[0]["grade"], shown[0]["units"])
    assert (goblin["grade"], goblin["units"], goblin["std"]["text"]) == (None, 0.0, "Graded at 30.5 \u00b7 B+") and shown[1]["grade"] is None
    assert (low["grade"], low["units"]) == (shown[2]["grade"], shown[2]["units"]) == ("Lean", .5)
    assert goblin["forecast_grade"] == "A+" and low["forecast_grade"] == "A"                     # the model's own letter stays beside it
    off(monkeypatch)
    g.reset()
    assert cs2_receipt(monkeypatch, rows[1], body)["grade"] == "A+"


def test_a_pick_tracked_while_its_standard_line_moves(monkeypatch):
    """The receipt stays as it is written: it is read from the board of now, not of a moment ago."""
    old, new = ([raw(1, n, "B+", .63, "underdog", higher=1.0, lower=1.0)] for n in (30.5, 31.5))
    body = lambda rows: json.dumps({"sport": "cs2", "records": [wa.record_of(x) for x in rows], "feeds": {}}).encode()  # noqa: E731
    g.reset()
    g.board_body("cs2", body(old), wait=True)
    assert g.member_row("cs2", wa.record_of(new[0]))["scout"]["std"]["line"] == 30.5            # Underdog's other number: only the next board can tell
    got = cs2_receipt(monkeypatch, new[0], body(new))
    assert (got["grade"], got["units"], "std" in got) == ("B+", 1.0, False)
    pp = [wa.record_of(raw(1, n)) for n in (30.5, 31.5)]                                         # PrizePicks calls the line standard itself
    g.reset()
    g.board_body("cs2", json.dumps({"records": pp[:1]}).encode(), wait=True)
    assert g.member_row("cs2", pp[1])["scout"]["grade"] == "B+"
    demon = wa.record_of(raw(2, 36.5, "A+", .8, kind="demon"))
    assert g.member_row("cs2", demon)["scout"]["grade"] is None
    odd = dict(pp[1], market={k: v for k, v in pp[1]["market"].items() if k != "line_type"})     # a row that does not say what it is: the board decides
    assert g.member_row("cs2", odd)["scout"]["grade"] is None


def card(line, rows, book=None, side="More", **kw):
    less = side == "Less"
    res = {"grade": {"prop": "kills", "scope": "12", "grade": "LEAN" if less else "A+", "grade_less": "A+" if less else "LEAN", "units": 0.0 if less else 3.0,
                     "units_less": 3.0 if less else 0.0, "units_free": 3.0}, "player_block": {"player": {"nick": "tester"}},
           "verdict": {"side": side, "p": .82, "grade": "A+", "model_grade": "A+", "units": 3.0, "match_id": "m1"},
           "ladder": [{"line": n, "side": side, "p": .82, "grade": "A+", "units": 3.0} for n in (line, line + 1)]}
    return res, lc.std_card(res, rows, line, "standard", book)


def test_the_classic_card_counts_a_low_payout_everywhere_on_it(monkeypatch):
    ud = lambda **kw: raw(3, 30.5, "A+", .82, "underdog", units=3.0, **kw)  # noqa: E731
    letter = lambda r, k="grade": (r["verdict"]["grade"], r["grade"][k], r["ladder"][0]["grade"])  # noqa: E731
    _, low = card(30.5, [ud(higher=.62, lower=1.3)], "underdog")
    assert letter(low) == ("LEAN",) * 3 and low["verdict"]["units"] <= .5 and low["grade"]["units"] <= .5 and low["ladder"][0]["units"] <= .5
    assert low["verdict"]["p"] == .82 and "units_free" not in low["grade"]
    _, some = card(30.5, [ud(higher=.85, lower=1.1)], "underdog")
    board = lc.cs2_board({"rows": [ud(higher=.85, lower=1.1)]})["rows"][0]["grade"]
    assert letter(some) == (board,) * 3 and board in lc.LETTERS and board != "A+" and some["grade"]["units"] == some["verdict"]["units"] < 3.0
    _, less = card(30.5, [raw(3, 30.5, "A+", .82, "underdog", side="Less", higher=1.3, lower=.62, units=3.0)], "underdog", "Less")
    assert letter(less, "grade_less") == ("LEAN",) * 3 and less["grade"]["units_less"] <= .5
    # the board's row already reads Lean (another grade a moment ago): the card's own letter still counts the payout
    _, late = card(30.5, [raw(3, 30.5, "LEAN", .55, "underdog", higher=.62, lower=1.3, units=.5)], "underdog")
    assert letter(late) == ("LEAN",) * 3
    # no app named, and PrizePicks pays that line in full: the letter stands
    res, both = card(30.5, [raw(1, 30.5), ud(higher=.62, lower=1.3)])
    assert both["verdict"] is res["verdict"] and both["grade"] is res["grade"] and both["ladder"][0]["grade"] == "A+"
    off(monkeypatch)
    res, was = card(30.5, [ud(higher=.62, lower=1.3)], "underdog")
    assert was is res


def test_no_letter_on_a_goblin_before_the_first_board_is_graded(monkeypatch):
    """After a restart: nothing says yet which line is the standard one, but the app calls this one a goblin itself."""
    import card_books
    import community_slips
    std, goblin = at(1, 6.5, scout=own(.62, "B+", **STAKED)), at(2, 4.5, kind="goblin", scout=own(.8, "A", **STAKED))
    g.reset()
    assert g.member_row("nba", std) is std and g.view(std)["scout"]["grade"] == "B+"
    for r in (g.member_row("nba", goblin), g.view(goblin)):
        assert r["scout"]["grade"] is None and r["scout"]["units"] is None and r["scout"]["p_side"] == .8 and r["scout"]["hold"]["code"] == "std_line"
    doc = {"record": goblin, "books": [{"platform": "prizepicks", "row_id": "o2", "line": 4.5, "line_type": "goblin", "grade": "A", "p_side": .8},
                                       {"platform": "prizepicks", "row_id": "o1", "line": 6.5, "line_type": "standard", "grade": "B+", "p_side": .62}]}
    got = json.loads(wa._held_card("nba", "prizepicks", "o2", (200, json.dumps(doc).encode()))[1])
    assert got["record"]["scout"]["grade"] is None and [q["grade"] for q in got["books"]] == [None, "B+"]
    assert [x.get("grade") for _, x in card_books._board("nba", [std, goblin], {})] == ["B+", None]
    assert "grade" not in (leg := community_slips._leg(goblin, "over")) and "units" not in leg
    off(monkeypatch)
    assert g.member_row("nba", goblin) is goblin and g.view(goblin)["scout"]["grade"] == "A"


def test_a_card_makes_the_first_board_once_for_everybody(monkeypatch):
    import threading
    recs = [at(1, 6.5, scout=own(.62, "B+", **STAKED), sport="nhl"), at(2, 4.5, kind="goblin", scout=own(.8, "A", **STAKED), sport="nhl")]
    snap, made, real = {"body": json.dumps({"sport": "nhl", "records": recs}).encode(), "index": {}}, [], g._make
    monkeypatch.setattr(wa, "_adapter", lambda sport: types.SimpleNamespace(snapshot=lambda *a: snap))
    monkeypatch.setattr(g, "_make", lambda *a: made.append(1) or time.sleep(.05) or real(*a))
    g.reset()
    seen = []

    def open_card():
        wa.std_ready(None, "nhl")
        seen.append(g.member_row("nhl", recs[1])["scout"]["hold"]["short"])
    ts = [threading.Thread(target=open_card) for _ in range(120)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert made == [1] and len(seen) == 120 and set(seen) == {"Graded at 6.5 \u00b7 " + g.member_row("nhl", recs[0])["scout"]["grade"]}
    was = g.mark("nhl")
    wa.std_ready(None, "nhl", newest=True)                             # the board is the one already graded: nothing is made again
    assert made == [1] and g.mark("nhl") == was
    asked = []
    monkeypatch.setattr(wa, "_adapter", lambda sport: asked.append(1) or 1 / 0)
    monkeypatch.setattr(wa, "_STD_FAILED", {})
    g.reset()
    for _ in range(5):
        wa.std_ready(None, "nhl")                                      # a board that cannot be read stops no card, and is not asked for by each
    assert g.mark("nhl") is None and asked == [1]


def test_a_promo_beside_the_standard_line_is_a_side_line(monkeypatch):
    letters = lambda rows: [r["scout"]["grade"] for r in json.loads(g.board_body("cs2", json.dumps({"records": [wa.record_of(x) for x in rows]}).encode(), wait=True))["records"]]  # noqa: E731
    std, promo = raw(1, 30.5), raw(2, 26.5, "A+", .82, kind="promo", units=3.0)
    assert letters([std, promo]) == ["B+", None] and set(wa.shown_letters([std, promo])) == {id(promo)}
    assert letters([promo]) == ["A+"] and wa.shown_letters([promo]) == {}                        # the only line PrizePicks has: its standard one, paying more
    assert letters([std, raw(2, 30.5, "B+", kind="promo")]) == ["B+", "B+"]                      # at the standard number
    assert wa.record_of(promo)["market"]["line_type"] == "standard" and "promo" not in wa.record_of(std)["market"]
    assert lc.std_card(card(26.5, [])[0], [std, promo], 26.5, "promo", "prizepicks")["verdict"]["grade"] == "LEAN"
    who = {"player": "A", "team": "T1", "opponent": "GEN", "match": "GEN vs T1", "start": "2027-01-02T00:00:00Z", "stat": "kills", "stat_name": "Kills", "scope": "Maps 1-2", "units": 3.0}
    body = json.dumps({"rows": [dict(lol_line(5.5, grade="B"), key="a", **who), dict(lol_line(2.5, "Promo", grade="A+"), key="b", **who)]}).encode()
    assert [x["grade"] for x in json.loads(workspace_lol.shown_board(body))["rows"]] == ["B", None]
    off(monkeypatch)
    assert letters([std, dict(promo)]) == ["B+", "A+"]


def test_a_lower_letter_brings_its_own_stake():
    who = {"player": "A", "team": "T1", "opponent": "GEN", "match": "GEN vs T1", "start": "2027-01-02T00:00:00Z", "stat": "kills", "stat_name": "Kills", "scope": "Maps 1-2",
           "stake_reason": "x"}
    page = lambda *rows: [(x["grade"], x["units"]) for x in json.loads(workspace_lol.shown_board(json.dumps({"rows": [dict(r, key=str(i), **who) for i, r in enumerate(rows)]}).encode()))["rows"]]  # noqa: E731
    assert page(lol_line(5.5, app="underdog", grade="A", pay=.62, units=2.0)) == [("Lean", .5)]
    assert page(lol_line(2.5, "Goblin", grade="A+", units=3.0)) == [(None, None)]      # one-1: no standard line anywhere = no letter, no stake
    assert page(lol_line(5.5, app="underdog", grade="A", pay=.62, units=0.0)) == [("Lean", 0.0)]  # never more than the page's own
    _std, _demon, low = prop()
    got = g.for_slips("nba", [low])[0]["scout"]
    assert (got["grade"], got["units"], got["paid_from"]) == ("Lean", .5, "A+") and "Lean carries 0.5U" in got["stake_reason"] and low["scout"]["units"] == 1.0
    assert json.loads(g.board_body("nba", json.dumps({"records": [low]}).encode(), wait=True))["records"][0]["scout"]["units"] == got["units"]


def test_a_ladder_only_a_price_list_has_carries_one_standard_line(monkeypatch):
    rungs = [at(n, x, "novig", "alternate", scout=own(p, "A", **STAKED), player="solo") for n, (x, p) in enumerate(((.5, .8), (1.5, .6), (2.5, .52)), 1)]
    for r in rungs:
        r["comparison_only"] = True
    base = json.dumps({"sport": "nba", "records": [at(9, 6.5)]}).encode()
    attached = base[:-1] + b',"novig_rows":' + json.dumps(rungs).encode() + b"}"

    def shown():
        g.reset()
        board = g.board_body("nba", base, wait=True)
        n = len(g._OUT["nba", None]["reads"])
        out = json.loads(g.tail_body("nba", board, attached, wait=True))["novig_rows"]
        assert len(g._OUT["nba", None]["reads"]) == n                  # the board's own reads are not added to
        return [r["scout"]["grade"] for r in out]
    got = shown()
    assert got[:2] == [None, None] and got[2]
    monkeypatch.setenv("SCOUT_STD_LINE", "0")
    assert all(shown())


def test_two_spellings_of_one_player_are_one_prop_for_every_reader(monkeypatch):
    a = at(1, 6.5, scout=own(.62, "B+", **STAKED), player="hill")
    b = at(2, 5.5, "underdog", over=1.0, under=None, scout=own(.8, "A", **STAKED), player="hilljr")
    a["player"].update(name="Dierre Hill", team="ORE")
    b["player"].update(name="Dierre Hill Jr.", team="ORE")
    b["offer"]["under"]["offered"] = False
    b["event"], a["event"] = dict(a["event"]), dict(a["event"], id="another id of the same game")
    board = json.loads(g.board_body("nba", json.dumps({"records": [a, b]}).encode(), wait=True))["records"]
    slips = g.for_slips("nba", [a, b])
    assert [r["scout"]["grade"] for r in board] == [r["scout"]["grade"] for r in slips] == ["B+", None]
    assert slips[1]["scout"]["std"]["line"] == 6.5
    monkeypatch.setitem(g.STATS, "errors", 0)
    monkeypatch.setattr(g, "person", lambda r: 1 / 0)                  # a row that cannot be read that way stands by its own key
    assert [r["scout"]["grade"] for r in g.for_slips("nba", prop())] == ["B+", None, "Lean"]


def test_a_tab_follows_a_moved_standard_line(monkeypatch):
    side = at(5, 4.5, "sleeper", "alternate", scout=own(.8, "A", **STAKED))
    tab = json.dumps({"records": [side]}).encode()
    body = lambda n: json.dumps({"records": [at(1, n, scout=own(.62, "B+", **STAKED))]}).encode()  # noqa: E731
    says = lambda: json.loads(g.board_body("nba", tab, "sleeper", wait=True))["records"][0]["scout"]["hold"]["short"]  # noqa: E731
    g.board_body("nba", body(6.5), wait=True)
    assert says() == "Graded at 6.5 \u00b7 B+"
    first = g.board_body("nba", tab, "sleeper", wait=True)
    g.board_body("nba", body(8.5), wait=True)
    g._OUT["nba", "sleeper"]["at"] -= g.TAB_STD_S + 1                  # at most once a minute for one tab
    assert says() == "Graded at 8.5 \u00b7 B+"
    now = g.board_body("nba", tab, "sleeper", wait=True)
    g.board_body("nba", body(8.5) + b" ", wait=True)                   # a new board with the same standard lines: the tab stays the same object
    g._OUT["nba", "sleeper"]["at"] -= g.TAB_STD_S + 1
    assert first is not now and g.board_body("nba", tab, "sleeper", wait=True) is now


def test_a_ladder_only_one_tab_has_reads_the_same_on_its_card_and_in_the_book_list():
    rungs = [at(n, x, "sleeper", "alternate", scout=own(p, "A", **STAKED), player="solo") for n, (x, p) in enumerate(((.5, .8), (2.5, .52)), 1)]
    g.board_body("nba", json.dumps({"records": [at(9, 6.5)]}).encode(), wait=True)
    assert [r["scout"]["grade"] is None for r in g.member_rows("nba", rungs)] == [True, False]
    g.board_body("nba", json.dumps({"records": rungs}).encode(), "sleeper", wait=True)
    assert [g.member_row("nba", r)["scout"]["grade"] is None for r in rungs] == [True, False]


def test_nothing_is_kept_and_a_full_board_is_quick():
    rows = [r for i in range(400) for r in (raw(i * 3, 30.5, player_id=i), raw(i * 3 + 1, 36.5, "A", .7, kind="demon", player_id=i), raw(i * 3 + 2, 24.5, "A", .7, kind="goblin", player_id=i))]
    t = time.perf_counter()
    assert len(wa.shown_letters(rows)) == 800
    assert time.perf_counter() - t < 3
