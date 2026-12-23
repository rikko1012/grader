"""PrizePicks allowed_wager_types -> the sides a line offers. ONE rule for every sports PrizePicks reader (wl-1, 2026-12-03;
Codex decision 5): sports/adapters.pp_offers (NBA / NFL store), sports/lines.pp_parse (NBA / NFL lines archive) and
sports/expansion_offers.prizepicks (soccer / tennis), so the two NBA / NFL readers can never disagree again.

The field arrives as a string ('over', 'under', 'under_or_over') or a list (['over'], ['over', 'under']; CS2
prizepicks._wager_tokens reads both). Every 2026-11-20 raw body (9,442 projections, 13 files + the v3_images_1120 bodies)
and every saved repo fixture sends a string or no key - never null, a list, an unknown or a conflicting value.

  kind         'known'       : every token is 'over' / 'under' (a list, or a string split on '_or_' / ',')
               'absent'      : null or no field
               'unknown'     : no over / under token at all (an unknown token, '', an empty list, another type)
               'conflicting' : over / under mixed with anything else (['over', 'bogus'], 'over_or_bogus', ['under', None])
  unknown / conflicting -> NO SIDE on every variant, standard included (Codex decision 5: a value we cannot read never
               gets both sides invented for it). The reader quarantines the line: adapters.pp_offers through its quarantine
               records (reason unknown_wager_types / conflicting_wager_types), the other readers through quarantine()
               below (a per-process count + one log line per distinct value).
  standard     (absent or known) BOTH sides - the verified PrizePicks standard-line convention: owner 2026-10-18 +
               2026-12-01 "Not offered - yes it is offered" (the app takes Less on standard lines the feed marks 'over');
               f3777b6d; pinned in tests/test_feed_labels.py test_prizepicks_standard_line_offers_both_sides_whatever_the_
               feed_marks (None, 'over', ['over'], 'under_or_over' on a standard line -> both sides).
  goblin/demon the feed's sides when known (some ARE two-sided: pp_nba.json has 6 goblin / demon 'under_or_over' rows);
               absent -> More only, the convention for a field the feed did not send (2026-11-20 raw2 bodies - soccer /
               tennis / other leagues: 9,031 of 9,038 goblin / demon rows listed 'over', 7 sent nothing; the 2026-11-20
               v3_images_1120 NBA / NFL bodies: 119 + 18 of 9,774 goblin / demon rows sent nothing - the 136 of them
               adapters.pp_offers keeps are all on stats Scout does not map - while 1,077 listed 'under_or_over').
               adjusted_odds is NOT read: a standard line with adjusted_odds=true is two-sided here (CS2 / the LoL center
               read it as goblin / demon - owner-pending, SHAPES.md).
  other variant (an odds_type that is not standard / goblin / demon): the feed's sides when known, otherwise no side.
No project imports here: sports must not import CS2 / LoL modules (test_sports_isolation)."""
import os
import threading

KNOWN = ("over", "under")
ONE_SIDED = ("goblin", "demon")
UNREADABLE = ("unknown", "conflicting")
_ABSENT = object()


def is_combo(flag, name, team, away, home, stat):
    """Is this PrizePicks player record really several people? feeds-1223: its record 355177 ("Nikola Vučević", ORL, CHA @ ORL) carries
    combo = true, so his own points, rebounds and assists lines were filed as a combo of one: no player id, no results, no link to
    the other books' lines of the same number. A flagged record is one person when it has one name, one club, that club plays in this one
    game and the stat is not a "(Combo)". Real combos read "A + B" and "GSW/MEM". SPORTS_PP_ONE_PERSON=0: the flag decides, as before."""
    if not flag or os.environ.get("SPORTS_PP_ONE_PERSON", "1").strip().lower() in ("0", "false", "off", "no"):
        return bool(flag)
    texts = [str(x or "").strip() for x in (name, team, away, home)]
    who, club, away, home = texts
    return not (all(texts) and away != home and club in (away, home) and not any(c in who for c in "+/&,")
                and len(who.split()) >= 2 and "combo" not in str(stat or "").lower())


def classify(raw=_ABSENT):
    """-> ('known', frozenset of sides) | ('absent', None) | ('unknown', None) | ('conflicting', None). Call with no
    argument when the projection has no allowed_wager_types key."""
    if raw is _ABSENT or raw is None:
        return "absent", None
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return "unknown", None
    toks, bad = set(), False
    for x in items:
        if not isinstance(x, str):
            bad = True
            continue
        for t in x.lower().replace(",", "_or_").split("_or_"):
            t = t.strip()
            if t in KNOWN:
                toks.add(t)
            else:
                bad = True
    if bad or not toks:
        return ("conflicting" if toks else "unknown"), None
    return "known", frozenset(toks)


def sides(raw, variant):
    """The sides offered, ordered ('over', 'under'), or None = no side can be stated (leave the line out / quarantine it).
    variant: 'standard', 'goblin', 'demon' or anything else (unknown odds_type); the caller decides what its feed's
    missing odds_type means."""
    kind, toks = classify(raw)
    if kind in UNREADABLE:
        return None                                   # Codex decision 5: quarantined on every variant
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


def reason(kind):
    """The quarantine reason for an unreadable kind: 'unknown_wager_types' / 'conflicting_wager_types'."""
    return f"{kind}_wager_types"


QUARANTINED = {}                 # (reader, reason) -> lines quarantined since the process started
_LOGGED = set()
_LOCK = threading.Lock()


def quarantine(reader, kind, raw, key=None):
    """Count one quarantined line (no side) for a reader with no quarantine store of its own, and log the first line per
    distinct value (bounded, like prizepicks 'stat not graded'). Returns the reason."""
    why = reason(kind)
    shown = repr(raw)[:80]
    with _LOCK:
        QUARANTINED[(reader, why)] = QUARANTINED.get((reader, why), 0) + 1
        first = (reader, why, shown) not in _LOGGED and len(_LOGGED) < 200
        if first:
            _LOGGED.add((reader, why, shown))
    if first:
        print(f"[prizepicks] {reader}: line {key} quarantined ({why}), no side: allowed_wager_types={shown}", flush=True)
    return why
