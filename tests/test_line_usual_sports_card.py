"""lu-1 pass-through on the esports side (workspace_sports): the NBA / NFL card copies the block Sports built into
doc["line_vs_usual"] from the player file it already reads - exact line only, hedge words re-checked, flag off = absent."""
import json

import line_usual
import workspace_sports as ws

BLOCK = {"version": "lu-1", "line": 26.5, "usual": 20.88, "n": 4, "gap": 5.62, "dir": "above", "basis": "prizepicks closing lines",
         "reasons": [{"code": "teammate_out", "text": "Jalen Brunson: Ruled out (ESPN injury report), listed 2026-11-19; played in "
                      "4 of the 4 games behind the usual line", "source": "ESPN injury report", "as_of": "2026-11-19T16:00:00Z",
                      "used": False}], "explained": True}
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
    # the wording is the shared core's (line_usual.headline, gender-neutral after the core change): pin the numbers only
    assert got["headline"] == line_usual.headline(BLOCK)
    assert got["headline"].startswith("Line 26.5 is 5.6 above") and "usual 20.9 (avg closing line, last 4)" in got["headline"]


def test_other_lines_platforms_and_alternates_get_nothing():
    p = _player([ENT])
    for change in ({"l": 25.5}, {"p": "underdog"}, {"e": "nba:espn:8"}, {"st": "rebounds"}, {"line_type": "goblin", "variant": "goblin"},
                   {"scope": "q1"}, {"line_type": "alternate", "variant": "alternate"}, {"line_type": "demon", "variant": "demon"}):
        assert ws.line_vs_usual(dict(X, **change), p) is None


def test_one_sided_standard_line_gets_its_block_and_no_side_is_named():
    """lc-4 (owner 2026-11-29 item 1): a standard line with one side offered is a standard line for the usual line; the
    block compares the line with the usual line only - no side, chance or pick field - so an unavailable side is never shown."""
    p = _player([ENT])
    for lt in ("over only", "under only"):
        got = ws.line_vs_usual(dict(X, line_type=lt, variant="one_sided"), p)
        assert got is not None and got["headline"] == line_usual.headline(BLOCK)
        assert not {"side", "pick", "over", "under", "p_over", "p_under", "chance", "lean"} & set(got)
        assert not any(w in got["headline"].lower() for w in ("over", "under", "more", "less", "higher", "lower"))


def test_hedge_reason_is_dropped_and_the_gap_stays(monkeypatch):
    bad = dict(BLOCK, reasons=[dict(BLOCK["reasons"][0], text="Brunson may sit")])
    got = ws.line_vs_usual(X, _player([dict(ENT, b=bad)]))
    assert got["reasons"] == [] and got["explained"] is False and got["headline"].startswith("Line 26.5 is 5.6 above")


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
    item = _lvu(card)
    assert st == 200 and item["headline"].startswith("Line 20.5 is 5 above")
    assert "usual 15.5 (avg closing line, last 4)" in item["headline"]
    # the card contract: card_grade_inputs.attach_line_vs_usual ran - the member-safe item (weight 0, no internal fields)
    import card_grade_inputs
    assert item == card_grade_inputs.line_vs_usual(ws.line_vs_usual(x, _player([ent])))
    assert item["weight"] == 0 and "explained" not in item and all("used" not in r for r in item["reasons"])
    assert sorted(calls) == ["/api/sports/history", "/api/sports/player"]                 # cards-1222: they leave together
    monkeypatch.setattr(ws, "_player", files(False))
    st, plain = ws.line_doc(object(), "nba", x["p"], "r1")
    assert "line_vs_usual" not in plain and "line_vs_usual" not in (plain.get("grade_inputs") or {})
    card.pop("line_vs_usual", None)
    if isinstance(card.get("grade_inputs"), dict):
        card["grade_inputs"].pop("line_vs_usual", None)
    assert card == plain


def _lvu(card):
    """The card contract keeps ONE member-safe copy: in grade_inputs when the doc has that block, else at the top level."""
    gi = card.get("grade_inputs") if isinstance(card.get("grade_inputs"), dict) else None
    if gi is not None:
        assert "line_vs_usual" not in card
        return gi["line_vs_usual"]
    return card["line_vs_usual"]


def _card_with(monkeypatch, b):
    from tests.workspace_other_fixture import nba_board
    doc, _ = nba_board()
    m = doc["markets"][0]
    rec, x = ws.record_of("nba", doc, m, m["q"][0], {})
    x["rec"] = json.dumps(rec, default=str, separators=(",", ":")).encode()
    ent = dict(ENT, p=x["p"], e=x["e"], stat=x["st"], b=dict(b, line=float(x["l"])))
    monkeypatch.setitem(ws._SNAP, "nba", {"index": {(x["p"], "r1"): x}, "props": {}})
    monkeypatch.setattr(ws, "_player", lambda srv, lg, pid, path: {"games": []} if path.endswith("history") else _player([ent]))
    return ws.line_doc(object(), "nba", x["p"], "r1")[1]


def test_line_doc_runs_the_card_guard_on_unregistered_or_wrong_way_reasons(monkeypatch):
    """attach_line_vs_usual on the real line_doc: a code outside line_usual.CODES, or one pointing the other way, is dropped
    by the Python guard (not only the browser's); the gap stays."""
    bad = dict(BLOCK, usual=15.5, gap=5.0, reasons=[
        {"code": "made_up", "text": "Something", "source": "x"},
        {"code": "form_down", "text": "Averaged 10 over the last 5 games", "source": "box scores"}])
    item = _lvu(_card_with(monkeypatch, bad))
    assert item["dir"] == "above" and "reasons" not in item and item["weight"] == 0


def test_line_doc_unmoved_block_is_not_on_the_card(monkeypatch):
    card = _card_with(monkeypatch, dict(BLOCK, usual=20.5, gap=0.0, dir=None, reasons=[], explained=None))
    assert "line_vs_usual" not in card and "line_vs_usual" not in (card.get("grade_inputs") or {})


def test_card_shows_the_block_only_beside_the_forecast_it_was_built_with():
    blk = dict(BLOCK)
    ent = {"p": "prizepicks", "e": "nba:espn:7", "stat": "points", "scope": "full_game", "f": "fc-1", "b": blk}
    x = {"p": "prizepicks", "e": "nba:espn:7", "st": "points", "scope": "full_game", "l": 26.5, "line_type": "standard",
         "fid": "fc-1"}
    assert ws.line_vs_usual(x, {"line_vs_usual": [ent]})["usual"] == BLOCK["usual"]
    assert ws.line_vs_usual(dict(x, fid="fc-2"), {"line_vs_usual": [ent]}) is None      # a newer forecast revision
    assert ws.line_vs_usual(dict(x, fid="fc-2"), {"line_vs_usual": [dict(ent, f=None)]}) is None   # built with no forecast
    assert ws.line_vs_usual(dict(x, fid=None), {"line_vs_usual": [ent]})["usual"] == BLOCK["usual"]  # card has no forecast id
    legacy = {k: v for k, v in ent.items() if k != "f"}                                  # a player file built before "f"
    assert ws.line_vs_usual(dict(x, fid="fc-2"), {"line_vs_usual": [legacy]})["usual"] == BLOCK["usual"]


def test_card_tie_on_a_real_board_row_uses_the_quote_forecast_id(monkeypatch):
    """record_of on a compact board row: x["fid"] is the quote's own forecast id ("f", the same id the player file's quote
    carries), so an entry built beside that forecast shows and one built beside another does not."""
    from tests.workspace_other_fixture import nba_board
    doc, _ = nba_board()
    m, qq = next((m, q) for m in doc["markets"] for q in m["q"] if q.get("f") and (doc.get("fc") or {}).get(q["f"]))
    rec, x = ws.record_of("nba", doc, m, qq, {})
    assert x["fid"] == qq["f"]
    ent = dict(ENT, p=x["p"], e=x["e"], stat=x["st"], scope=x["scope"], f=qq["f"], b=dict(BLOCK, line=float(x["l"])))
    assert ws.line_vs_usual(x, _player([ent])) is not None
    assert ws.line_vs_usual(x, _player([dict(ent, f="another-forecast")])) is None
