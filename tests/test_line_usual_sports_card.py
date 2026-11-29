"""lu-1 pass-through on the esports side (workspace_sports): the NBA / NFL card copies the block Sports built into
doc["line_vs_usual"] from the player file it already reads - exact line only, hedge words re-checked, flag off = absent."""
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
                   {"scope": "q1"}):
        assert ws.line_vs_usual(dict(X, **change), p) is None


def test_hedge_reason_is_dropped_and_the_gap_stays(monkeypatch):
    bad = dict(BLOCK, reasons=[dict(BLOCK["reasons"][0], text="Brunson may sit")])
    got = ws.line_vs_usual(X, _player([dict(ENT, b=bad)]))
    assert got["reasons"] == [] and got["explained"] is False and got["headline"].startswith("Line 26.5 is 5.62 above")


def test_flag_off_no_block(monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    assert ws.line_vs_usual(X, _player([ENT])) is None
