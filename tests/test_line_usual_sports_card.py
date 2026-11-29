"""lu-1 pass-through on the esports side (workspace_sports): the NBA / NFL card copies the block Sports built into
doc["line_vs_usual"] from the player file it already reads - exact line only, hedge words re-checked, flag off = absent."""
import json

import line_usual
import workspace_sports as ws

BLOCK = {"version": "lu-1", "line": 26.5, "usual": 20.88, "n": 4, "gap": 5.62, "dir": "above", "basis": "prizepicks closing lines",
         "reasons": [{"code": "teammate_out", "text": "Jalen Brunson: Ruled out (ESPN injury report), listed 2026-11-19; he played in "
                      "4 of the 4 games behind the usual line", "source": "ESPN injury report", "as_of": "2026-11-19T16:00:00Z",
                      "used": True}], "explained": True}
ENT = {"p": "prizepicks", "e": "nba:espn:7", "stat": "points", "scope": "full_game", "b": BLOCK}
X = {"p": "prizepicks", "e": "nba:espn:7", "st": "points", "scope": "full_game", "l": 26.5, "line_type": "standard",
     "variant": "standard"}


def _player(ents):
    return ws.trim({"factors": {}, "markets": [], "forecasts": {}, "forecast_detail": {}, "line_vs_usual": ents}, "nba")


def test_trim_keeps_the_block_only_when_sports_sent_one():
    assert _player([ENT])["line_vs_usual"] == [ENT]
    assert "line_vs_usual" not in ws.trim({"factors": {}, "markets": []}, "nba")      # flag off on Sports: same trimmed doc


def test_card_block_is_the_exact_line_plus_headline():
    got = ws.line_vs_usual(X, _player([ENT]))
    assert {k: v for k, v in got.items() if k != "headline"} == BLOCK
    assert got["headline"] == line_usual.headline(BLOCK) == "Line 26.5 is 5.62 above his usual 20.88 (avg closing line, last 4)"


def test_other_lines_platforms_and_alternates_get_nothing():
    p = _player([ENT])
    for change in ({"l": 25.5}, {"p": "underdog"}, {"e": "nba:espn:8"}, {"st": "rebounds"}, {"line_type": "goblin", "variant": "goblin"},
                   {"scope": "q1"}, {"line_type": "over only", "variant": "one_sided"}):
        assert ws.line_vs_usual(dict(X, **change), p) is None


def test_hedge_reason_is_dropped_and_the_gap_stays(monkeypatch):
    bad = dict(BLOCK, reasons=[dict(BLOCK["reasons"][0], text="Brunson may sit")])
    got = ws.line_vs_usual(X, _player([dict(ENT, b=bad)]))
    assert got["reasons"] == [] and got["explained"] is False and got["headline"].startswith("Line 26.5 is 5.62 above")


def test_flag_off_no_block(monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert ws.line_vs_usual(X, _player([ENT])) is None


def test_line_doc_end_to_end_on_a_real_board_row(monkeypatch):
    """The card's own record (record_of on a compact board row as Sports serves it) finds the block through the same two shared
    player-file reads as before, and the rest of the doc is unchanged."""
    from tests.workspace_other_fixture import nba_board
    doc, _ = nba_board()
    m = doc["markets"][0]
    rec, x = ws.record_of("nba", doc, m, m["q"][0], {})
    x["rec"] = json.dumps(rec, default=str, separators=(",", ":")).encode()      # as _build stores it
    ent = dict(ENT, p=x["p"], e=x["e"], stat=x["st"], b=dict(BLOCK, line=float(x["l"]), gap=round(float(x["l"]) - 15.5, 2), usual=15.5))
    monkeypatch.setitem(ws._SNAP, "nba", {"index": {(x["p"], "r1"): x}, "props": {}})
    calls = []

    def files(with_lu):
        def read(srv, lg, pid, path):
            calls.append(path)
            if path.endswith("history"):
                return {"games": []}
            return _player([ent]) if with_lu else _player([])
        return read
    monkeypatch.setattr(ws, "_player", files(True))
    st, card = ws.line_doc(object(), "nba", x["p"], "r1")
    assert st == 200 and card["line_vs_usual"]["headline"] == "Line 20.5 is 5 above his usual 15.5 (avg closing line, last 4)"
    assert calls == ["/api/sports/history", "/api/sports/player"]
    monkeypatch.setattr(ws, "_player", files(False))
    st, plain = ws.line_doc(object(), "nba", x["p"], "r1")
    assert "line_vs_usual" not in plain
    card.pop("line_vs_usual")
    assert card == plain
