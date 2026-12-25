"""genie-ask: a request typed on the board or in Auto-build. Our own rules read it first and free; Google only when a name of theirs is on no
board, after Allow, and never with anything but the typed words. The reader is a stand-in here (its own tests: test_workspace_genie_ask.py)."""
import json
import sys
import types

import pytest

import genie_ai
import ui_v3
import workspace_api
import workspace_genie as genie
from tests.genie_stub import Stub, http_bytes, said, wait_free
from tests.test_workspace_api import ADMIN, API, call, env, post  # noqa: F401  (env is the shared HTTP fixture)

RULES = {"command": {"sports": ["nba"], "side": "under"}, "names": [{"text": "lakrs", "out": True}], "unknown": []}
TEXT = "nba unders no lakrs"
GOOD = {"command": {"sports": ["nba"], "side": "under", "min_grade": "B"}, "names": [{"text": "lakrs", "out": True}]}


@pytest.fixture
def web(env, monkeypatch):  # noqa: F811
    env.stub = Stub().install(monkeypatch)
    genie.reset()
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    env.rules, env.read = json.loads(json.dumps(RULES)), []

    def read(text, surface):
        env.read.append((text, surface))
        return env.rules
    monkeypatch.setitem(sys.modules, "workspace_genie_ask", types.SimpleNamespace(
        read=read, system_for=lambda surface: f"FIXED {surface}", from_google=lambda d, surface: d if d.get("command") else genie_ai.OFF if d.get("off") else None))
    env.google = lambda doc: setattr(env.stub, "reply", lambda c, r: c.sendall(http_bytes(said(json.dumps(doc)))))
    env.google(GOOD)
    env.ask = lambda text=TEXT, surface="board", user="u1", headers=None, **extra: post(env, "genie-ask", dict({"surface": surface, "text": text}, **extra), user=user, **({"headers": headers} if headers else {}))
    env.allow = lambda user="u1": genie_ai.set_permission(workspace_api.data_dir(), workspace_api.member_key(f"whop:{user}"), True)
    env.used = lambda user="u1": genie.quota(workspace_api.data_dir(), workspace_api.member_key(f"whop:{user}"))["questions_used"]
    yield env
    env.stub.close()
    wait_free()
    genie_ai.reset()
    genie.reset()


def test_our_rules_answer_first_free_and_without_a_panel(web):
    web.allow()
    for extra in ({}, {"names_ok": True}, {"ask_first": True}, {"names_ok": True, "ask_first": True}):
        assert web.ask(**extra) == (200, dict(RULES, by="rules", ai_permission="yes"))
    assert web.ask(surface="build", user="u2")[1]["ai_permission"] == "ask" and web.read[-1] == (TEXT, "build")
    web.rules = {"command": {"side": "over"}, "names": [], "unknown": []}
    assert web.ask(names_ok=False, ask_first=True, user="u2")[1]["by"] == "rules"              # nothing in it is unsure
    assert not web.stub.requests and web.used() == web.used("u2") == 0


def test_a_name_on_no_board_asks_for_permission_then_google_and_costs_one_question(web):
    again = {"names_ok": False, "ask_first": True}
    assert web.ask(**again) == (200, {"ai_permission": "ask"}) and not web.stub.requests
    assert web.ask(names_ok=False) == (200, dict(RULES, by="rules", ai_permission="ask"))      # a page that cannot show the panel
    st, out = web.ask(names_ok=False, ai_permission=True)
    assert (st, out) == (200, dict(GOOD, unknown=[], by="google", ai_permission="yes")) and web.used() == 1
    req = web.stub.requests[0]["body"]
    assert req["systemInstruction"] == {"parts": [{"text": "FIXED board"}]} and req["contents"] == [{"role": "user", "parts": [{"text": f'Question: "{TEXT}"'}]}]
    assert web.ask(user="u2", names_ok=False, ai_permission=False)[1] == dict(RULES, by="rules", ai_permission="no")
    assert web.ask(user="u2", **again)[1]["by"] == "rules" and len(web.stub.requests) == 1     # "no" is asked once
    web.ask(surface="build", **again)
    assert len(web.stub.requests) == 2                                                         # each surface has its own reading


@pytest.mark.parametrize("doc", [{"nothing": 1}, {"off": True}, {"command": {"side": "over"}, "names": [{"text": "He is hurt", "out": False}]},
                                 {"command": {"side": "over"}, "names": [{"text": "lakers", "out": True}]}, {"command": {"side": "over"}, "names": ["x"]},
                                 dict(GOOD, unknown=["He is hurt"]), {"command": {"side": "under"}, "names": []}, {"command": {"side": "under"}, "names": [{"text": "lakrs", "out": False}]}])
def test_no_word_of_google_comes_through_and_the_rules_answer_stands(web, doc):
    web.allow()
    web.google(doc)
    assert web.ask(names_ok=False) == (200, dict(RULES, by="rules", ai_permission="yes")) and len(web.stub.requests) == 1 and web.used() == 0


def test_the_words_google_could_not_read_are_passed_on(web):
    web.allow()
    web.google(dict(GOOD, unknown=["nba"]))
    assert web.ask(names_ok=False)[1] == dict(GOOD, unknown=["nba"], by="google", ai_permission="yes")


@pytest.mark.parametrize("text, surface, doc, want", [
    ("nba unders b or better no lakrs", "board", {"command": {"sports": ["nba"], "side": "over"}, "names": [{"text": "lakrs", "out": True}]}, None),          # turned round
    ("4 pick nba slip on underdog no la lakrs", "build", {"command": {"sports": ["nba"], "picks": 4}, "names": [{"text": "lakrs", "out": True}]},              # left out: kept
     {"command": {"sports": ["nba"], "picks": 4, "slips": 1, "book": "underdog"}, "names": [{"text": "lakrs", "out": True}], "unknown": []}),
    ("nba overs nfl unders zzgr", "board", {"command": {"sports": ["nba", "nfl"], "side": "over"}, "names": [{"text": "zzgr"}]},                               # refused by us stays so
     {"command": {"sports": ["nba", "nfl"]}, "names": [{"text": "zzgr", "out": False}], "unknown": ["overs", "unders"]}),
    ("nba overs knickz", "board", {"command": {"sports": ["nba"], "side": "over"}}, {"command": {"sports": ["nba"], "side": "over"}, "names": [], "unknown": ["knickz"]}),
    ("overs vs lakrs", "board", {"command": {"side": "over"}, "names": [{"text": "lakrs"}]}, {"command": {"side": "over"}, "names": [{"text": "lakrs", "out": False, "vs": True}], "unknown": []})])
def test_what_our_rules_read_for_certain_stands_whatever_google_says(web, monkeypatch, text, surface, doc, want):
    monkeypatch.delitem(sys.modules, "workspace_genie_ask")
    web.allow()
    rules = web.ask(text, surface)[1]
    web.google(doc)
    st, out = web.ask(text, surface, names_ok=False)
    assert st == 200 and len(web.stub.requests) == 1
    assert out == (dict(want, by="google", ai_permission="yes") if want else rules), out


def test_a_word_no_control_does_is_no_question_for_google(web, monkeypatch):
    monkeypatch.delitem(sys.modules, "workspace_genie_ask")
    st, out = web.ask("map 1 kills", names_ok=False, ask_first=True)
    assert st == 200 and out["by"] == "rules" and out["unknown"] == ["map", "1"] and not web.stub.requests


def test_a_reply_of_google_through_the_real_reader(web, monkeypatch):
    monkeypatch.delitem(sys.modules, "workspace_genie_ask")
    pytest.importorskip("workspace_genie_ask")
    web.allow()
    web.google(dict(GOOD, unknown=[]))
    st, out = web.ask(names_ok=False)
    assert st == 200 and out == dict(GOOD, unknown=[], by="google", ai_permission="yes")


def test_every_failure_is_the_rules_answer(web, monkeypatch):
    web.allow()
    web.stub.reply = lambda c, r: c.sendall(http_bytes(b"{}", 500))
    assert web.ask(names_ok=False)[1]["by"] == "rules"
    monkeypatch.setattr(genie_ai, "choose", lambda *a, **k: 1 / 0)
    assert web.ask(names_ok=False)[1]["by"] == "rules" and web.used() == 0


def test_no_question_left_is_the_rules_answer_and_no_call(web, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE_DAILY", "1")
    web.allow()
    assert web.ask(names_ok=False)[1]["by"] == "google" and web.used() == 1
    assert web.ask("overs no lakrs", names_ok=False)[1]["by"] == "rules" and len(web.stub.requests) == 1
    genie.reserve(workspace_api.data_dir(), workspace_api.member_key("whop:u2"))
    assert web.ask(user="u2", names_ok=False, ask_first=True)[1]["by"] == "rules"               # nothing left: no panel either


def test_a_permission_taken_back_stops_the_call(web, monkeypatch):
    web.allow()
    real = genie_ai.choose

    def late(*a, **k):
        genie_ai.set_permission(workspace_api.data_dir(), workspace_api.member_key("whop:u1"), False)
        return real(*a, **k)
    monkeypatch.setattr(genie_ai, "choose", late)
    assert web.ask(names_ok=False)[1]["by"] == "rules" and not web.stub.requests


@pytest.mark.parametrize("surface, text", [("board", "best tennis unders"), ("board", "nba points overs B or better"), ("board", "knicks threes on prizepicks"),
                                           ("board", "what starts in the next hour"), ("build", "build me a 4-pick NBA slip on Underdog, no Lakers"),
                                           ("build", "3 leg flex, tennis and nba, unders only"), ("build", "safest 2 pick")])
def test_the_owners_examples_need_no_google_with_the_real_reader(web, monkeypatch, surface, text):
    monkeypatch.delitem(sys.modules, "workspace_genie_ask")
    pytest.importorskip("workspace_genie_ask")
    st, out = web.ask(text, surface, ask_first=True)
    assert st == 200 and out["by"] == "rules" and out["command"] and out["unknown"] == [], out
    assert [(x["text"], bool(x.get("out"))) for x in out["names"]] == [(n, o) for n, o in (("knicks", False), ("lakers", True)) if n in text.lower()], out
    web.google({"command": {}, "names": []})
    web.allow("u3")
    st, out = web.ask("zzgrmpf", surface, user="u3", names_ok=False)                  # its fixed text and its reading of a reply run through the route
    assert st == 200 and out["by"] == "rules" and len(web.stub.requests) == 1


def test_the_same_guards_as_a_question(web, monkeypatch):
    assert web.ask(user=None)[0] in (401, 403) and web.ask("x" * 301)[0] == 413 and web.ask("x" * 300)[0] == 200
    for bad in ({"surface": "slip"}, {"surface": None}, {"text": "  "}, {"text": 7}, {"ai_permission": "yes"}):
        assert post(web, "genie-ask", {"surface": "board", "text": TEXT, **bad})[0] == 400, bad
    assert web.ask(pad="x" * 5000)[0] == 413
    assert web.ask(names_ok=False, headers={"X-Load-Test": ADMIN})[0] == 200
    assert web.ask(headers={"X-Load-Test": ADMIN, "X-Test-Member": "smoke1"}) == (403, {"error": "not in the test namespace"})
    assert not web.stub.requests
    monkeypatch.setattr(workspace_api, "GENIE_ASK_PER_MIN", 2)
    assert [web.ask(user="u9")[0] for _ in range(3)] == [200, 200, 429]


def test_without_google_the_answer_has_no_permission_word(web, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    assert web.ask(names_ok=False, ask_first=True) == (200, dict(RULES, by="rules"))


def test_the_launch_part_is_on_and_off_is_the_unknown_route(web, monkeypatch):
    assert "genieall" in ui_v3.launch_parts().split()
    unknown = post(web, "no-such-route", {"surface": "board", "text": TEXT})
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")
    assert web.ask() == unknown and call(web, "GET", API + "genie-ask")[0] == 404
    monkeypatch.delenv("SCOUT_LAUNCH_OFF")
    assert call(web, "GET", API + "genie-ask")[0] == 404
    monkeypatch.setenv("SCOUT_GENIE", "0")
    assert web.ask() == unknown
