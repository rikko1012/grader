"""lu-1 card contract for LoL, soccer and tennis (workspace_lol.py / workspace_expansion.py): the worker's "line vs usual" block
reaches the player card as doc["line_vs_usual"] (block + headline) only for the exact line it was computed at, never on the
board body, and SCOUT_LINE_USUAL=0 leaves every doc as it was. Real HTTP over server.Handler for LoL; every name is a TEST
FIXTURE. Also: the vendored copies of line_usual.py (sports/, lol/ - those packages import no root module) are byte-identical."""
import json
from pathlib import Path

import pytest

from tests.test_workspace_all_sports import env, fresh, get, recs  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
BLOCK = {"version": "lu-1", "line": 10.5, "usual": 8.83, "n": 3, "gap": 1.67, "dir": "above", "basis": "underdog standard closing lines, Maps 1-2",
         "reasons": [{"code": "format_longer", "text": "Best of 5 tonight (all 3 maps played); the last 3 lines behind the usual were set on best-of-3 series",
                      "source": "series format", "as_of": None, "used": False}], "explained": True,
         "headline": "Line 10.5 is 1.67 above his usual 8.83 (avg closing line, last 3)", "first": "2026-10-20", "last": "2026-11-05"}


def test_vendored_cores_are_byte_identical():
    core = (ROOT / "line_usual.py").read_bytes()
    assert (ROOT / "sports" / "line_usual.py").read_bytes() == core
    assert (ROOT / "lol" / "line_usual.py").read_bytes() == core


def _lvu(doc):
    """The card contract keeps ONE member-safe copy: grade_inputs when the doc has that block, else the doc; None when absent."""
    gi = doc.get("grade_inputs") if isinstance(doc.get("grade_inputs"), dict) else None
    if gi is not None:
        assert "line_vs_usual" not in doc
        return gi.get("line_vs_usual")
    return doc.get("line_vs_usual")


def _card(env):
    import server
    server._LOL_MEMBER.update(mtime=None, body=None)
    fresh()
    import workspace_lol
    workspace_lol.reset()
    st, board = get(env, "board?sport=lol")
    rec = {(r["player"]["name"], r["offer"]["platform"]): r for r in board["records"]}[("Harky", "underdog")]
    st2, doc = get(env, f"line?sport=lol&book=underdog&id={rec['offer']['offer_id']}")
    assert st == 200 and st2 == 200
    return board, doc


def test_lol_card_carries_the_block_and_the_board_body_does_not(env, monkeypatch):
    base_board, base_doc = _card(env)
    assert _lvu(base_doc) is None
    env.lol.rows[3]["line_vs_usual"] = BLOCK
    env.lol.write()
    board, doc = _card(env)
    import card_grade_inputs
    assert _lvu(doc) == card_grade_inputs.line_vs_usual(BLOCK) is not None
    strip = lambda b: [{k: v for k, v in r.items()} for r in b["records"]]
    assert "line_vs_usual" not in json.dumps(board) and strip(board) == strip(base_board)
    # a line that moved since the worker's cycle gets no block
    env.lol.rows[3]["line_vs_usual"] = dict(BLOCK, line=11.5)
    env.lol.write()
    assert _lvu(_card(env)[1]) is None
    # flag off: the card is as before
    env.lol.rows[3]["line_vs_usual"] = BLOCK
    env.lol.write()
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert _lvu(_card(env)[1]) is None


def test_expansion_card_carries_the_block_for_the_same_standard_line(monkeypatch):
    import workspace_expansion as ws
    from tests.test_expansion_main_board import source
    doc = source("soccer")
    o = doc["offers"][0]
    k = ws._key(o)
    blk = dict(BLOCK, line=o["line"], basis="prizepicks standard closing lines",
               headline=f"Line {o['line']:g} is 1.67 above the usual 8.83 (avg closing line, last 3)")
    monkeypatch.setattr(ws.remote, "call", lambda srv, path, query=None, **kw: (doc, None))

    def card():
        ws.reset()
        ws._build(None, "soccer")
        rid = ws._record(o, doc["research"][k])["offer"]["offer_id"]
        (book, r), = [x for x in ws._SNAP["soccer"]["index"] if x[1] == rid]
        return ws._SNAP["soccer"]["body"], ws.line_doc(None, "soccer", book, r)[1]

    body0, card0 = card()
    assert "line_vs_usual" not in card0
    doc["research_line_usual"] = {k: blk}
    body1, card1 = card()
    import card_grade_inputs
    assert card1["line_vs_usual"] == card_grade_inputs.line_vs_usual(blk) and body1 == body0
    doc["research_line_usual"] = {k: dict(blk, line=o["line"] + 1)}          # computed at another line: none
    assert "line_vs_usual" not in card()[1]
    doc["research_line_usual"] = {k: blk}
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert "line_vs_usual" not in card()[1]


# ------------------------------------------------------------------------------------------------ lu-2 (owner 2026-11-29)

def test_lol_card_shows_the_block_only_beside_the_forecast_revision_it_was_logged_with(env):
    row = env.lol.rows[3]
    fid = (row.get("forecast") or {}).get("id")
    assert fid is not None                          # the fixture row carries the board's forecast revision
    row["line_vs_usual"] = dict(BLOCK, forecast_id=fid)
    env.lol.write()
    assert _lvu(_card(env)[1]) is not None
    row["line_vs_usual"] = dict(BLOCK, forecast_id="another-revision")
    env.lol.write()
    assert _lvu(_card(env)[1]) is None


def test_expansion_card_shows_the_block_only_beside_the_forecast_revision_it_was_logged_with(monkeypatch):
    import workspace_expansion as ws
    from tests.test_expansion_main_board import forecast_fixture, forecast_key, source
    doc = source("soccer")
    o = doc["offers"][0]
    k = ws._key(o)
    doc["forecasts"] = {forecast_key(o): forecast_fixture(o, doc["research"][k])}
    doc.pop("forecasts_at", None)
    f = ws._forecast(o, doc["research"][k], doc["forecasts"])
    blk = dict(BLOCK, line=o["line"], basis="prizepicks standard closing lines",
               headline=f"Line {o['line']:g} is 1.67 above the usual 8.83 (avg closing line, last 3)")
    monkeypatch.setattr(ws.remote, "call", lambda srv, path, query=None, **kw: (doc, None))

    def card():
        ws.reset()
        ws._build(None, "soccer")
        rid = ws._record(o, doc["research"][k])["offer"]["offer_id"]
        (book, r), = [x for x in ws._SNAP["soccer"]["index"] if x[1] == rid]
        return ws.line_doc(None, "soccer", book, r)[1]

    assert f and f.get("id")                        # the fixture card has a published forecast revision
    doc["research_line_usual"] = {k: dict(blk, forecast_id=f["id"])}
    assert "line_vs_usual" in card()
    for other in ("another-revision", None):       # another revision, or a block logged when no forecast was on the board
        doc["research_line_usual"] = {k: dict(blk, forecast_id=other)}
        assert "line_vs_usual" not in card()

