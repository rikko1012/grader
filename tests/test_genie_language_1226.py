"""Consent, content, quota and revision checks. No HTTP server or external provider."""
import copy
import json
import time
from types import SimpleNamespace

import pytest

import genie_ai as ai
import workspace_api as api
import workspace_genie as g
from tests.test_workspace_genie import DOC


@pytest.fixture
def route(monkeypatch, tmp_path):
    ai.reset()
    g.reset()
    env = SimpleNamespace(doc=copy.deepcopy(DOC), permission="yes", calls=[], spend=[], reads=0,
                          language={"topics": ["pick"], "focus": "risk", "reply": "made up 99% lock"})
    env.doc["record"]["offer"]["revision"] = "first"
    env.doc["record"]["scout"]["read_rev"] = "forecast"
    env.doc["history"]["series"] = [{"value": x} for x in [37, 39, 41, 20, 14]]
    env.doc["record"]["history"]["l10"].update(n=5, over=2, under=3, push=0)
    env.doc["history"]["tally"].update(n=5, over=2, under=3, push=0)
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_AI", "1")
    monkeypatch.setenv("SCOUT_GENIE_CHAT", "1")
    monkeypatch.setattr(ai, "_key", lambda: "never-sent")
    monkeypatch.setattr(ai, "permission", lambda *a: env.permission)
    monkeypatch.setattr(ai, "reserve", lambda *a: env.spend.append(1) or True)
    monkeypatch.setattr(api, "_genie_asks_google", lambda h: True)
    monkeypatch.setattr(api, "_v3_request", lambda h: False)
    monkeypatch.setattr(api, "_limited", lambda *a: False)
    monkeypatch.setattr(api, "data_dir", lambda: tmp_path)

    def line(*a):
        env.reads += 1
        return 200, json.dumps(env.doc).encode()

    def provider(self):
        try:
            env.calls.append(json.loads(ai._body(self.question, self.system)))
            if getattr(env, "change", False):
                env.doc["record"]["scout"]["projection"] = 77
            blob = {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(env.language)}]}}
            self.outcome = "ok"
            self.raw = json.dumps({"candidates": [blob]}).encode()
        finally:
            ai._SLOTS.release()
            self.done.set()

    def ask(q, context=None, **options):
        req = {"id": "7", "book": "underdog", "sport": "cs2", "revision": "first", "read_rev": "forecast",
               "dialog": True, "side": "over", "question": q, "context": context, "ask_first": True, **options}
        monkeypatch.setattr(api, "_read_json", lambda *a: req)
        handler = SimpleNamespace(send=lambda code, body, **kwargs: (code, body))
        return api.post_genie(handler, None, {}, "private-member", None, "genie", 1)

    monkeypatch.setattr(api, "_line_shared", line)
    monkeypatch.setattr(ai._Call, "run", provider)
    env.ask = ask
    yield env
    ai.reset()
    g.reset()


def test_language_route_sends_exact_question_and_fixed_text_only(route):
    q = "Talk me outta this"
    _, first = route.ask("His last five?")
    assert first["matched"] and not route.calls
    code, out = route.ask(q, first["context"])
    assert code == 200 and out["matched"] and out["topics"] == ["pick"]
    assert "3 went Under" in " ".join(out["reply"]) and "99%" not in str(out)
    assert len(route.calls) == 1 and route.spend == [1]
    request = route.calls[0]
    assert request["contents"] == [{"role": "user", "parts": [{"text": 'Question: "Talk me outta this"'}]}]
    assert request["systemInstruction"] == {"parts": [{"text": ai.CHAT_SYSTEM}]}
    for value in ("s1mple", "38.5", "40.26", "private-member", "His last five", first["context"]["scope"]):
        assert value not in json.dumps(request)
    route.doc["record"]["scout"]["projection"] = 15.2
    code, new = route.ask(q)
    assert code == 200 and "15.2" in " ".join(new["reply"])
    assert len(route.calls) == 1 and route.spend == [1]  # cache stores only intent


@pytest.mark.parametrize("permission", ["ask", "no"])
def test_known_locally_or_not_authorized_never_sends(route, permission):
    route.permission = permission
    code, out = route.ask("Give me a quick breakdown")
    assert code == 200 and out["matched"] and out["quota"]["questions_used"] == 1
    code, out = route.ask("Talk me outta this")
    assert code == 200 and not out.get("matched")
    if permission == "ask":
        assert out == {"ai_permission": "ask"}
    assert not route.calls and not route.spend


def test_no_answer_or_charge_for_unverified_language_or_ambiguity(route):
    route.language = {"reply": "99% lock. The quarterback has an injury."}
    status, out = route.ask("Facts: obscure question")
    assert status == 200 and not out["matched"] and out["quota"]["questions_used"] == 0
    assert "99%" not in json.dumps(out) and "injury" not in json.dumps(out)
    assert route.calls[0]["contents"][0]["parts"][0]["text"] == 'Question: "Facts: obscure question"'
    route.language = {"topics": ["off_topic"]}
    _, other = route.ask("Unclear words again")
    assert not other["matched"] and other["quota"]["questions_used"] == 0


def test_changed_forecast_rechecked_before_billing(route):
    route.change = True
    code, out = route.ask("Talk me outta this")
    assert code == 409 and out == {"error": "offer_changed"} and route.reads == 2
    assert g.quota(api.data_dir(), "private-member")["questions_used"] == 0


def test_busy_or_cooling_down_never_spends_call_allowance(route):
    ai._STATE["until"] = time.monotonic() + 300
    assert not ai.chat("Talk me outta this", route.doc, "over", lambda: pytest.fail("charged during pause"))
    ai._STATE["until"] = 0
    for _ in range(ai.AT_ONCE):
        assert ai._SLOTS.acquire(blocking=False)
    try:
        assert not ai.chat("Another phrase", route.doc, "over", lambda: pytest.fail("charged while full"))
    finally:
        for _ in range(ai.AT_ONCE):
            ai._SLOTS.release()
    assert not route.calls


def test_opt_out_blocks_call_even_if_permission_write_fails(route, monkeypatch):
    monkeypatch.setattr(ai, "set_permission", lambda *a: (_ for _ in ()).throw(g.sqlite3.OperationalError("test")))
    route.ask("Talk me outta this", ai_permission=False)
    assert not route.calls and not route.spend


def test_board_followup_uses_same_authorized_scope_and_no_cloud(route, monkeypatch):
    import genie_board
    from tests.test_genie_board_1225 import NOW, row
    rows = [row("Open", p=.50), row("NBA Leader", p=.79, grade="A", app="underdog")]
    rows[0]["offer"].update(offer_id="7", revision="first")
    rows[0]["scout"].update(read_rev="forecast")
    route.doc = {"record": rows[0]}
    sports = {"nba": True}
    monkeypatch.setattr(api, "read_sports", lambda: ["nba"])
    monkeypatch.setattr(api, "access", lambda *a: sports)
    monkeypatch.setattr(genie_board.time, "time", lambda: NOW)
    monkeypatch.setattr(genie_board, "load", lambda srv, sport: genie_board.Board("nba", rows, NOW))
    _, first = route.ask("Best NBA overs on the board", sport="nba")
    assert "NBA Leader" in str(first["reply"])
    _, answer = route.ask("Why him?", first["context"], sport="nba")
    assert "NBA Leader" in str(answer["reply"]) and not route.calls
    sports.clear()
    _, blocked = route.ask("Why him?", first["context"], sport="nba")
    assert not blocked["matched"] and "NBA Leader" not in str(blocked)
    assert not route.spend and blocked["quota"]["questions_used"] == 2
