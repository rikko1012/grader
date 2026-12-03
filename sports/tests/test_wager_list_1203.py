"""wl-1 (2026-12-03): a list-shaped allowed_wager_types reads like the string with the same meaning.
Found by the offered-side e2e tests (claude/offered-side-e2e-1203): expansion_offers.prizepicks raised TypeError on a list
(the whole soccer / tennis PrizePicks read failed) and adapters.pp_offers quarantined a standard NBA/NFL list line as
unknown while sports/lines.pp_parse read it as both sides."""
import pytest

from sports import adapters, expansion_offers


@pytest.mark.parametrize("mod", [adapters, expansion_offers])
@pytest.mark.parametrize("raw,want", [
    (None, None), ("over", "over"), ("under_or_over", "under_or_over"),
    (["over"], "over"), (["under"], "under"), (["over", "under"], "under_or_over"), (["Under", "Over"], "under_or_over"),
    (("over",), "over"), (["under_or_over"], "under_or_over"),
])
def test_known_shapes_map_to_the_string(mod, raw, want):
    assert mod._pp_wager(raw) == want


@pytest.mark.parametrize("mod", [adapters, expansion_offers])
@pytest.mark.parametrize("raw", [[], ["bogus"], ["over", "bogus"], {"over": 1}, 3])
def test_anything_else_is_an_unknown_string_never_a_list(mod, raw):
    out = mod._pp_wager(raw)
    assert isinstance(out, str) and out.startswith("unknown:")
    assert out not in (None, "over", "under", "under_or_over")
    hash(out)                                             # the dict lookup in expansion_offers can no longer raise
