"""every-line-1223, web side: PrizePicks' goblins and demons of the newer leagues are board rows with a side, a grade and a stake, on
the app tab and the card, and nothing about the other rows changes. The sports service is the real one over a tmp data root."""
import json
import threading
import time

import pytest

import grade_every
import workspace_alternates as wa
import workspace_api
import workspace_newsports as wn
import workspace_sports
from sports import api_newsports
from sports.new_sports import alternates
from tests.test_workspace_all_sports import API, env  # noqa: F401
from tests.test_workspace_api import call
from tests.test_workspace_newsports_1211 import SW, board, fresh, now, ns, offer, publish, recs  # noqa: F401


@pytest.fixture
def all_lines(ns, monkeypatch):
    """The board route as sports/web.py serves it, alternates included; every line graded."""
    inner = workspace_sports.call

    def stub(srv, path, query=None, **kw):
        doc, x = inner(srv, path, query, **kw)
        if path.endswith("newsports/board"):
            class Req:
                pass
            Req.query = dict(query or {})
            monkeypatch.setattr(api_newsports, "_root", lambda: ns.root)
            doc = json.loads(api_newsports._with_alternates(Req, Req.query["sport"], (200, json.dumps(doc).encode()))[1])
        return doc, x
    monkeypatch.setattr(workspace_sports, "call", stub)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    grade_every.reset()
    yield ns
    grade_every.reset()


def alt(o, oid, line, variant="demon", sides=("over",)):
    return dict(o, offer_id=oid, line=line, variant=variant, sides={s: {"multiplier": None} for s in sides}, revision="r" * 30 + oid)


def lay(fx, sport, rows):
    alternates._PANEL.clear()
    alternates.publish(fx.root / sport, sport, now().isoformat(), rows)


def test_goblins_and_demons_are_rows_with_a_side_a_grade_and_a_stake(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    before = recs(all_lines, "wnba")
    lay(all_lines, "wnba", [alt(o, "g", 9.5, "goblin"), alt(o, "d1", 19.5), alt(o, "d2", 29.5)])
    fresh(); grade_every.reset()
    rows = recs(all_lines, "wnba")
    assert len(rows) == len(before) + 3
    for k, r in before.items():
        assert rows[k]["scout"] == r["scout"] and rows[k]["market"] == r["market"]        # the other rows are what they were
    base = next(iter(before.values()))
    new = {r["offer"]["line"]: r for k, r in rows.items() if k not in before}
    assert {line: r["market"]["line_type"] for line, r in new.items()} == {9.5: "goblin", 19.5: "demon", 29.5: "demon"}
    for r in new.values():
        sc = r["scout"]
        assert (r["event"]["id"], r["player"]["key"]) == (base["event"]["id"], base["player"]["key"])    # one prop, one card
        assert sc["side"] == "over" and sc["grade"] in ("Lean", "D") and sc["units"] == {"Lean": .5, "D": .1}[sc["grade"]]
        assert r["slip_ok"] is False and not r["offer"]["under"]["offered"]
        assert r["history"]["l10"] and r["history"]["l10"]["n"] == base["history"]["l10"]["n"]
    chance = [new[x]["scout"]["p_side"] for x in (9.5, 19.5, 29.5)]
    assert chance == sorted(chance, reverse=True) and new[29.5]["scout"]["grade"] == "D"
    assert new[9.5]["history"]["l10"]["over"] >= new[29.5]["history"]["l10"]["over"]


def test_the_card_of_each_line_opens_and_shows_the_others(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    lay(all_lines, "wnba", [alt(o, "g", 9.5, "goblin"), alt(o, "d1", 19.5)])
    fresh(); grade_every.reset()
    rows = recs(all_lines, "wnba")
    for rid, r in rows.items():
        st, doc = call(all_lines, "GET", API + f"line?sport=wnba&book=prizepicks&id={rid}", user="u1")
        assert st == 200 and doc["record"]["offer"]["line"] == r["offer"]["line"]
        assert doc["record"]["scout"]["grade"] == r["scout"]["grade"] and doc["record"]["scout"]["units"] == r["scout"]["units"]
        assert {b["line"]: b["line_type"] for b in doc["books"]} == {9.5: "goblin", 14.5: "standard", 19.5: "demon"}
        assert doc["history"]["series"]


def test_a_prop_with_no_standard_line_uses_the_games_the_sports_service_found(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    event = next(iter(recs(all_lines, "wnba").values()))["event"]["id"]
    p = alt(dict(o, player_id="wnba:prizepicks:777", player="Other One", stat="rebounds", label="Rebounds"), "x", 8.5)
    q = alt(dict(o, player_id="wnba:prizepicks:778", player="Third One", stat="pp_1234567890abcdef", label="Dunks"), "y", 0.5, "goblin")
    lay(all_lines, "wnba", [p, q])
    games = [[f"wnba:espn:g{i}", f"2026-1{1 if i < 9 else 0}-{10 + i % 9}T00:00:00+00:00", "LVA", 7 + i % 4] for i in range(12)]
    log = {"player_id": "wnba:espn:42", "event_id": event, "stat": "rebounds", "scope": "full_game", "games": games}
    alternates._write(all_lines.root / "wnba" / alternates.LOGS,
                      {"schema": 1, "sport": "wnba", "logs": {alternates.prop_id(p): {"at": time.time(), "log": log}}})
    fresh(); grade_every.reset()
    rows = {r["player"]["name"]: r for r in recs(all_lines, "wnba").values()}
    r = rows["Other One"]
    assert r["player"]["key"] == "wnba:espn:42" and r["history"]["l10"]["n"] == 10 and r["scout"]["grade"] in ("Lean", "D")
    s = rows["Third One"]                                              # nothing known: the app's own words, still graded, no false zeros
    assert s["market"]["stat_label"] == "Dunks" and s["history"]["l10"] is None and s["scout"]["grade"] and s["scout"]["units"]


def test_never_a_slip_leg_and_gone_when_the_list_is_old_or_the_switch_is_off(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    lay(all_lines, "wnba", [alt(o, "d1", 19.5)])
    fresh(); grade_every.reset()
    rid = next(k for k, r in recs(all_lines, "wnba").items() if r["market"]["line_type"] == "demon")
    snap = wn._SNAP["wnba"]
    got = wn.check_leg(None, {"book": "prizepicks", "row_id": rid, "side": "over", "line": 19.5, "rev": "x"}, "wnba", now())
    assert got["ok"] is False
    entry = snap["index"][("prizepicks", rid)]
    assert isinstance(entry, dict) and set(entry) == {"rec", "row", "offer"} and entry.get("books") is None and entry
    assert wn._row_problem(entry["row"], "wnba", time.time()) is None
    assert wn._row_problem(entry["row"], "wnba", time.time() + 301) == "expired"
    doc = {"alternates": {"at": "2026-01-01T00:00:00+00:00", "props": [{"o": {}, "l": []}]}}
    assert wa.add("wnba", doc, [], {}, {})[0] == 0
    monkeypatch.setenv("SCOUT_PP_ALL_LINES", "0")
    fresh(); grade_every.reset()
    assert rid not in recs(all_lines, "wnba")


def test_700_readers_share_one_build(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    lay(all_lines, "wnba", [alt(o, f"d{i}", 15.5 + i) for i in range(40)])
    fresh(); grade_every.reset()
    built, real = [], wa.add
    monkeypatch.setattr(wa, "add", lambda *a, **k: built.append(1) or real(*a, **k))
    out, lock = [], threading.Lock()

    def one():
        for _ in range(30):
            st, b = board(all_lines, "wnba")
            with lock:
                out.append((st, len(b["records"])))
    ts = [threading.Thread(target=one) for _ in range(24)]          # more at once than the test server queues is refused on Windows
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(out) == 720 and set(out) == {(200, 41)} and len(built) <= 3


def test_an_unchanged_answer_is_not_built_or_graded_again_and_a_changed_or_expired_one_is(all_lines, monkeypatch):
    o = offer(oid="pts", line=14.5)
    publish(all_lines, monkeypatch, "wnba", [o])
    monkeypatch.setenv(SW["wnba"], "1")
    lay(all_lines, "wnba", [alt(o, "d1", 19.5)])
    fresh(); grade_every.reset()

    class Srv:
        shared = staticmethod(lambda k, f, ttl=0: f())
    a = wn.snapshot(Srv, "wnba"); body, at = a["body"], a["at"]
    b = wn.snapshot(Srv, "wnba")
    assert b is a and b["body"] is body and b["at"] >= at and len(a["stamp"]) == 24
    lay(all_lines, "wnba", [alt(o, "d1", 20.5)])                       # the app moved the line: a new board at once
    c = wn.snapshot(Srv, "wnba")
    assert c is not a and {x["rec"]["offer"]["line"] for x in c["index"].values()} == {14.5, 20.5}
    c["next_end"] = time.time() - 1                                    # one of its lines ran out: built again
    assert wn.snapshot(Srv, "wnba") is not c
