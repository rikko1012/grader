"""Inject the exact evidence before the active Genie dialogue selects a window."""
import re

import pytest

import genie_dialog
from tests.test_small_genie_1225_browser import (  # noqa: F401
    ask, card, engines, env, expansion, page_env, site,
)


@pytest.mark.parametrize("n", [12, 20, None])
def test_dialogue_evidence_reaches_the_answer(monkeypatch, site, n):  # noqa: F811
    real = genie_dialog.Turn.answer
    used = []

    def answer(turn, doc):
        assert doc["record"]["offer"]["line"] == 2.5
        used.append(turn.question)
        if n:
            values = ([4, 1, 5, 3, 2, 6, 3, 1, 4, 2, 3, 5] * 2)[:n]
            doc = dict(doc, history={"series": [{"value": x} for x in values],
                                     "tally": {"n": 10, "over": 6, "under": 4, "push": 0}})
        else:
            other = dict(platform="betrivers", platform_label="BetRivers", line=2.25,
                         line_type="standard", main=True, kind="sportsbook", price_kind="decimal",
                         over={"offered": True, "price": 1.91}, under={"offered": True, "price": 1.91})
            doc = dict(doc, books=[], market_books={}, extra_books=[other], card_lines=[other])
        return real(turn, doc)

    monkeypatch.setattr(genie_dialog.Turn, "answer", answer)
    p = site("/#/board?sport=nba")
    card(p)
    question = {12: "how often did it clear in the past 15 games",
                20: "how often did it clear in the last 30 games",
                None: "is there a better line elsewhere"}[n]
    said = ask(p, question, f"verified-window-{n}")
    assert used
    if n:
        matches = 8 if n == 12 else 13
        assert re.search(rf"{matches} of (?:the last )?{n}\b", said), said
        assert not re.search(r"of (?:the last )?(?:15|30)\b", said), said
    else:
        assert "2.25" in said and "BetRivers" in said, said
    assert not p.errors
