"""lu-1 core (line_usual.py): usual line, moved, reasons filter, slate re-pricing, member text."""
import re
import line_usual as lu

def P(ev, start, line, seen=None, lt="standard"):
    return {"event": ev, "start": start, "line": line, "seen": seen or start, "line_type": lt}

PRIOR = [P("e1", "2026-11-01T10:00Z", 18.5), P("e2", "2026-11-05T10:00Z", 18.5), P("e2", "2026-11-05T10:00Z", 19.5, "2026-11-05T11:00Z"),
         P("e3", "2026-11-09T10:00Z", 17.5), P("e4", "2026-11-12T10:00Z", 30.5, lt="demon"), P("cur", "2026-11-20T10:00Z", 22.5)]

def test_usual_dedupes_latest_per_event_drops_alternates_current_and_future():
    u = lu.usual(PRIOR, current_event="cur", now="2026-11-20T09:00Z")
    assert u["n"] == 3 and u["lines"] == [18.5, 19.5, 17.5] and u["usual"] == 18.5

def test_needs_three_events_and_caps_at_ten():
    assert lu.usual(PRIOR[:2]) is None
    many = [P(f"e{i}", f"2026-10-{i + 1:02d}T10:00Z", 10.0 + i) for i in range(15)]
    u = lu.usual(many)
    assert u["n"] == 10 and u["lines"][0] == 15.0

def test_moved_thresholds():
    u = {"usual": 18.5}
    assert lu.moved(21.5, u) == "above" and lu.moved(19.0, u) is None and lu.moved(16.5, u) == "below"
    assert lu.moved(2.5, {"usual": 1.5}) == "above"          # small lines: 1.0 absolute and >=10%
    assert lu.moved(None, u) is None and lu.moved(20, None) is None

def test_block_keeps_only_reasons_pointing_the_way_it_moved_and_drops_hedges():
    u = {"usual": 18.5, "n": 6}
    facts = [{"code": "favourite_more", "text": "Team win chance 72% vs 51% in those matches", "source": "Polymarket"},
             {"code": "opponent_stronger", "text": "Opponent ranked 8", "source": "HLTV"},            # points down: dropped
             {"code": "teammate_out", "text": "X may play", "source": "ESPN"},                        # hedge: dropped
             {"code": "nonsense", "text": "x"},                                                       # unregistered: dropped
             {"code": "favourite_more", "text": "dup", "source": "x"}]
    b = lu.block(21.5, u, facts, hedge=re.compile(r"\bmay\b"))
    assert b["dir"] == "above" and b["gap"] == 3.0 and b["explained"] is True
    assert [r["code"] for r in b["reasons"]] == ["favourite_more"] and b["reasons"][0]["used"] is False
    assert b["reasons"][0]["points"] == "up"                       # the kept reason says which way it points (the card re-checks it)

def test_unexplained_and_unmoved():
    u = {"usual": 18.5, "n": 6}
    b = lu.block(21.5, u, [])
    assert b["dir"] == "above" and b["explained"] is False and b["reasons"] == []
    b = lu.block(18.5, u, [{"code": "form_up", "text": "x"}])
    assert b["dir"] is None and b["explained"] is None and b["reasons"] == []
    assert lu.block(20, None) is None

def test_slate_repricing_needs_four_peers_moving_the_same_way():
    u = {"usual": 18.5, "n": 6}
    b = lu.block(21.5, u, [], peer_rel_gaps=[0.12, 0.10, 0.08, 0.2])
    assert [r["code"] for r in b["reasons"]] == ["slate_repriced"]
    assert lu.block(21.5, u, [], peer_rel_gaps=[0.12, 0.10, 0.08])["reasons"] == []
    assert lu.block(21.5, u, [], peer_rel_gaps=[0.0, -0.1, 0.01, 0.02])["reasons"] == []

def test_headline_and_side_row_are_definite_numbers():
    b = lu.block(21.5, {"usual": 18.5, "n": 6}, [])
    h = lu.headline(b)
    assert h == "Line 21.5 is 3 above usual 18.5 (avg closing line, last 6)"
    assert lu.headline(lu.block(15.5, {"usual": 18.5, "n": 6}, []), unit="kills") == "Line 15.5 is 3 kills below usual 18.5 (avg closing line, last 6)"
    for who in ("his", "Her", " he "):                              # gendered words never reach the sentence
        assert lu.headline(b, who=who) == h
    assert lu.headline(b, who="the") == "Line 21.5 is 3 above the usual 18.5 (avg closing line, last 6)"
    assert not re.search(r"\b(his|her|he|she|him)\b", h, re.I)
    from card_grade_inputs import HEDGE
    assert not HEDGE.search(h)
    row = lu.side_row("cs2", "p|kills|12|pp", "hltv:1", b, "2026-11-29T00:00Z")
    assert row["explained"] is False and row["codes"] == "" and row["version"] == "lu-1"

def test_codes_partition():
    assert set(lu.CODES) == lu.UP | lu.DOWN | lu.EITHER and not (lu.UP & lu.DOWN)


def test_the_three_copies_are_word_for_word_identical():
    """sports/ and lol/ import no root module, so each keeps a copy of line_usual.py: one definition everywhere."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    core = (root / "line_usual.py").read_bytes()
    assert (root / "sports" / "line_usual.py").read_bytes() == core
    assert (root / "lol" / "line_usual.py").read_bytes() == core
