"""Required offer fields retain their character, whitespace and length rules."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.tests.test_pp_nhl_period_research_1226 import item, offer


@pytest.mark.parametrize("key", ("event_id", "player_id", "offer_id", "player", "team", "opponent",
                                 "label", "scope", "stat", "start"))
def test_required_price_fields_are_checked_at_both_wire_boundaries(key, monkeypatch):
    for flag in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(flag, "1")
    o = offer()
    assert wire.valid(o)
    now = wire.ts(o["observed_at"])
    assert wire.public(item(o)[1], o, now, now + 1)
    value = o[key]
    for bad in (None, 2, True, [], "", value + " ", " " + value, "\u00a0" + value, "a" * 161,
                *(value[:1] + c + value[1:] for c in ("\n", "\r", "\0"))):
        broken = dict(o, **{key:bad})
        assert not wire.valid(broken)
        assert wire.unpack("nhl", broken["observed_at"], wire.pack(broken)) is None
        assert not wire.public(item(broken)[1], broken, now, now + 1)


def test_allowed_unicode_and_exactly_160_characters_are_preserved():
    for value in ("A" * 160, "Mikaël", "J. T. Miller", "O’Reilly", "한글", "Points\tand shots"):
        row = offer(label=value)
        assert wire.valid(row)
        assert wire.unpack("nhl", row["observed_at"], wire.pack(row)) == row
