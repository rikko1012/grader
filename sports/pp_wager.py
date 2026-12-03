"""PrizePicks allowed_wager_types -> the sides a line offers. ONE rule for every sports PrizePicks reader (wl-1, 2026-12-03):
sports/adapters.pp_offers (NBA / NFL store), sports/lines.pp_parse (NBA / NFL lines archive) and
sports/expansion_offers.prizepicks (soccer / tennis), so the two NBA / NFL readers can never disagree again.

The field arrives as a string ('over', 'under', 'under_or_over') or a list (['over'], ['over', 'under']; CS2
prizepicks._wager_tokens reads both). Every 2026-11-20 raw body (9,442 projections, 13 files) and every saved repo fixture
sends a string or nothing - the list shape is read the same way so a format switch cannot break a whole read.

  shape        'known'        : every token is 'over' / 'under' (a list, or a string split on '_or_' / ',')
               'absent'       : null or no field
               'unrecognised' : anything else (an unknown token, an empty list, another type)
  standard     BOTH sides whatever the field says (owner 2026-10-18 + 2026-12-01 "Not offered - yes it is offered": the app
               takes Less on standard lines the feed marks 'over'; a provider convention, not a guess)
  goblin/demon the feed's sides when known (some ARE two-sided: pp_nba.json has 6 goblin / demon 'under_or_over' rows);
               absent -> More only, the convention for a field the feed did not send (2026-11-20 raw2 bodies - soccer /
               tennis / other leagues: 9,031 of 9,038 goblin / demon rows listed 'over', 7 sent nothing; the 2026-11-20
               v3_images_1120 NBA / NFL bodies: 119 + 18 of 9,774 goblin / demon rows sent nothing - the 136 of them
               adapters.pp_offers keeps are all on stats Scout does not map - while 1,077 listed 'under_or_over');
               unrecognised -> no side (the line is left out /
               quarantined, never given a side). adjusted_odds is NOT read: a standard line with adjusted_odds=true is
               two-sided here (CS2 / the LoL center read it as goblin / demon - owner-pending, SHAPES.md).
  other variant (an odds_type that is not standard / goblin / demon): the feed's sides when known, otherwise no side.
No module imports here: sports must not import CS2 / LoL modules (test_sports_isolation)."""

KNOWN = ("over", "under")
ONE_SIDED = ("goblin", "demon")
_ABSENT = object()


def classify(raw=_ABSENT):
    """-> ('known', frozenset of sides) | ('absent', None) | ('unrecognised', None). Call with no argument when the
    projection has no allowed_wager_types key."""
    if raw is _ABSENT or raw is None:
        return "absent", None
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return "unrecognised", None
    toks = set()
    for x in items:
        if not isinstance(x, str):
            return "unrecognised", None
        parts = [t.strip() for t in x.lower().replace(",", "_or_").split("_or_")]
        if not parts or any(t not in KNOWN for t in parts):
            return "unrecognised", None
        toks.update(parts)
    return ("known", frozenset(toks)) if toks else ("unrecognised", None)


def sides(raw, variant):
    """The sides offered, ordered ('over', 'under'), or None = no side can be stated (leave the line out / quarantine it).
    variant: 'standard', 'goblin', 'demon' or anything else (unknown odds_type); the caller decides what its feed's
    missing odds_type means."""
    kind, toks = classify(raw)
    if variant == "standard":
        return KNOWN
    if kind == "known":
        return tuple(s for s in KNOWN if s in toks)
    if kind == "absent" and variant in ONE_SIDED:
        return ("over",)
    return None


def from_attributes(a, variant):
    """sides() for a projection's attributes dict (absent key and null read alike)."""
    return sides(a["allowed_wager_types"] if "allowed_wager_types" in a else None, variant)
