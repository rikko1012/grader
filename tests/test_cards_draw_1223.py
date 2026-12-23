"""The phone card's sheet (web/v3/cards-1223.css): a card is always drawn with its content, and the match text wraps. How it looks in a
browser: test_cards_1223_browser.py (a long match, a card drawn again)."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "web" / "v3" / "cards-1223.css").read_text(encoding="utf-8")


def test_a_card_is_never_left_undrawn():
    """content-visibility:auto drew a new or replaced card empty for a frame; a board page holds 40 players"""
    assert not re.search(r"content-visibility\s*:\s*(auto|hidden)", CSS)
    assert "tr.pg-card:not(#_#_#_#_#_),tr.pg-card:not(#_#_#_#_#_)>td.pc" in CSS and "{all:unset!important}" in CSS     # board.css sets it on every row


def test_the_match_text_may_shrink_and_wrap():
    rule = next(x for x in CSS.splitlines() if x.startswith("tr.pg-card:not(#_#_#_#_#_) .pc-l2 small>span{"))
    assert all(x in rule for x in ("white-space:normal!important", "flex:0 1 auto!important", "min-width:0!important")) and "nowrap" not in rule
