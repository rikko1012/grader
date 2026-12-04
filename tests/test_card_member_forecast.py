"""ar-1130 (scout W9): the soccer / tennis member line doc (workspace_expansion.line_doc) carries only the forecast fields a member
page reads (workspace_expansion.MEMBER_FORECAST). The published forecast's admin text (grade_reason, stake_reason, grade_policy,
letter_basis), identity and distribution stay in the store and the logs. The stored forecast, its id, the board record and every
number the card prints are unchanged. Fixture data, no network."""
import copy
import json

import workspace_expansion as adapter
from tests.test_expansion_main_board import expansion, _zero_game_forecast  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

ADMIN = ("grade_reason", "stake_reason", "grade_policy", "letter_basis", "identity", "distribution", "offer_revision", "thin_model", "units")


def test_member_forecast_keeps_only_the_allow_list():
    f = {"id": "f1", "made_at": "2026-11-30T00:00:00Z", "model_version": "exp-1", "sample": 7, "side": "over", "line": 11.5,
         "p_side": 0.61, "projection": 12.4, "range80": [8, 17], "grade": "B", "grade_reason": "admin text", "stake_reason": "x",
         "grade_policy": "gp-1", "letter_basis": "chance", "identity": {"player_id": "p"}, "distribution": [[0, 0.1]]}
    out = adapter.member_forecast(f)
    assert set(out) == set(adapter.MEMBER_FORECAST)
    assert not set(ADMIN) & set(out)
    assert out["sample"] == 7 and out["side"] == "over" and out["line"] == 11.5      # what the card's Model sample reads
    assert "grade_reason" in f                                                         # the caller's dict is never edited
    assert adapter.member_forecast(None) is None and adapter.member_forecast({}) == {}


def test_soccer_line_doc_sends_no_admin_text(expansion, monkeypatch):  # noqa: F811
    monkeypatch.setenv("EXPANSION_ELIG_DISPLAY", "0")      # elig-1d rollback: a lettered 0-game soccer fixture predates thin-3 / elig-1
    monkeypatch.setenv("EXPANSION_ELIG_ZERO_STAKE", "0")   # (held twin: tests/test_expansion_elig_1204_web.py board-vs-card test)
    import server
    adapter.reset()
    offer, f = _zero_game_forecast(expansion["soccer"])
    f.update(grade_reason="walk-forward detail for admin", grade_policy="gp-x")
    stored = copy.deepcopy(f)
    snap = adapter.snapshot(server, "soccer")
    r = next(x for x in json.loads(snap["body"])["records"] if x["player"]["name"] == "Unsupported Player")
    st, card = adapter.line_doc(server, "soccer", "prizepicks", r["offer"]["offer_id"])
    assert st == 200
    fc = card["forecast"]
    assert set(fc) <= set(adapter.MEMBER_FORECAST), set(fc) - set(adapter.MEMBER_FORECAST)
    assert not set(ADMIN) & set(fc)
    assert "walk-forward detail" not in json.dumps(card)
    assert fc["id"] == "thin-fixture" and fc["grade"] == "A" and fc["sample"] == 0 and fc["side"] == "under"
    assert card["record"] == r                                                          # the board record is untouched
    assert expansion["soccer"]["forecasts"][next(iter(expansion["soccer"]["forecasts"]))] == stored   # the stored forecast too
