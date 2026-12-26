"""Offline proof for publication metadata, old collectors and research byte reuse."""
from datetime import datetime
import json

import pytest

from sports.tests.test_expansion_ladder_handoff_1226 import (
    START, board, expansion_images, ladder, sent, source, stamp,
)


def test_second_slot_cache_invalidation_and_return_to_first(tmp_path, source, monkeypatch):
    from offer_contracts import expansion_reliability
    from sports import expansion_research

    class Clock:
        @staticmethod
        def now(tz):
            return datetime.fromtimestamp(START+190, tz)

    monkeypatch.setattr(board, "datetime", Clock)
    monkeypatch.setattr(expansion_research, "attach", lambda sport, data: dict(data))
    monkeypatch.setattr(expansion_images, "for_board", lambda *args, **kw: {})
    monkeypatch.setattr(expansion_reliability, "publication", lambda data: data)
    a = source(0, publish=True)
    b = source(124, publish=True)
    body = board.research_body("soccer", b)
    assert board.research_body("soccer", b) is body
    original = json.loads(body)
    assert original["pp_ladder"]["state"] == "read"
    assert original["pp_ladder"]["at"] == stamp(124)
    assert original["sources"]["prizepicks"]["ladder"]["prices"] == 8
    assert json.loads(board.research_body("soccer", a))["pp_ladder"]["at"] == stamp(0)
    before = board.research_body("soccer", b)
    alt = tmp_path / ladder.SECOND
    other = alt.rename(tmp_path/"suspended.fixture")
    missing = board.research_body("soccer", b)
    assert missing is not before
    assert json.loads(missing)["pp_ladder"]["state"] == "unmatched"
    other.rename(alt)
    assert board.research_body("soccer", b) == before
    c = source(150)
    assert board.research_body("soccer", b) == before
    assert json.loads(board.research_body("soccer", c))["pp_ladder"]["at"] == stamp(150)


def test_a_legacy_unsigned_source_keeps_its_only_matching_slot(tmp_path, source):
    a = source(0)
    p = a["sources"]["prizepicks"]
    p.pop("ladder")
    p["checked_at"] = p["checked_at"].replace("Z", "+00:00")
    (tmp_path/"board.json").write_text(json.dumps(a))
    before = sent(tmp_path, a, 5)
    b = source(124)
    assert sent(tmp_path, a, 198) == before
    assert sent(tmp_path, b, 198)["at"] == stamp(124)
    (tmp_path/ladder.FILE).rename(tmp_path/"gone.fixture")
    assert not sent(tmp_path, a, 198)


def test_no_room_for_prices_keeps_exact_counts_and_no_extra_cards(tmp_path, source, monkeypatch):
    d = source(0)
    monkeypatch.setattr(ladder, "MAX_APPEND", 350)
    limited = sent(tmp_path, d, 5)
    assert limited["state"] == "limited"
    assert not any(limited.get(k) for k in ("linked", "extra", "more"))
    counts = limited["counts"]
    assert counts["omitted_groups"] == 4 and counts["omitted_prices"] == 8
    assert not any(v for k, v in counts.items() if not k.startswith("omitted_"))


@pytest.mark.parametrize("reason", [dict(omitted_offers=1), dict(invalid_rows=dict(offers=1))])
def test_withheld_partial_snapshot_is_not_a_verified_loss(tmp_path, source, reason):
    d = source(0)
    d.update(reason)
    assert not sent(tmp_path, d, 5)


def test_exact_sidecar_is_ineligible_after_kickoff_even_if_source_is_fresh(tmp_path, source, monkeypatch):
    original = ladder.Capture.add
    def started(self, body, lid):
        original(self, body, lid)
        for fields, _ in self.groups.values():
            fields["start"] = stamp(5)
    monkeypatch.setattr(ladder.Capture, "add", started)
    d = source(0)
    assert d["sources"]["prizepicks"]["ladder"]["prices"] == 8
    marker = sent(tmp_path, d, 5)
    assert marker["state"] == "empty"
    assert not any(marker["counts"].values())


def test_an_oversize_or_unreadable_receipt_disallows_wrong_fallback(tmp_path, source, monkeypatch):
    a = source(0, publish=True)
    b = source(120)
    monkeypatch.setattr(ladder, "LIMIT", 300)
    assert sent(tmp_path, a, 121)["state"] == "unmatched"
    assert sent(tmp_path, b, 121)["state"] == "unmatched"
    c = source(125)
    assert c["sources"]["prizepicks"]["ladder"]["state"] == "unread"
    assert not sent(tmp_path, c, 126)
