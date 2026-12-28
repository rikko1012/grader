"""Guard the full pre-change grading module separately from the three new exclusions."""
import hashlib
from pathlib import Path


def without_shared_leagues(raw):
    """Pin the Dec 28 import and its exact membership before replaying the original file."""
    from offer_contracts import expansion_context
    from sports import expansion_forecasts

    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    assert lines[16] == b"from offer_contracts.expansion_context import REGULATION_LEAGUES\n"
    leagues = expansion_context.REGULATION_LEAGUES
    assert expansion_forecasts.REGULATION_LEAGUES is leagues and type(leagues) is frozenset
    assert leagues == {'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'bra.1', 'por.1', 'sco.1', 'tur.1'}
    # Undo just the import and the three lines moved from ad7b55c03.
    del lines[16]
    lines[26:26] = [
        b"# These competitions do not use extra time in league fixtures. Knockout,\n",
        b"# playoff and international schedules are deliberately not inferred from names.\n",
        b"REGULATION_LEAGUES = {'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'bra.1', 'por.1', 'sco.1', 'tur.1'}\n",
    ]
    return b"".join(lines)


def without_soccer_turn(raw):
    """Verify the Dec 26 soccer publication rotation separately from every frozen formula."""
    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    edits = (
        (813, 824, b''),
        (825, 826, b''),
        (836, 845, b''),
        (846, 848,
         b'        # Component-model offers go after every count-model offer, so the budget never drops an existing grade.\n'
         b"        for offer in sorted(board['offers'],key=lambda x:(stats.model_of(x) is not None, x['start'])):\n"),
        (851, 851, b'            reached.add(offer_key(offer))\n'),
        (853, 854, b''),
        (877, 879, b''),
        (883, 883, b"    path = boards.root(sport)/'forecasts.json'\n"),
        (884, 888,
         b'    previous = {}\n'
         b'    try:\n'
         b'        if path.stat().st_size <= 4_000_000:\n'
         b"            old = json.loads(path.read_text(encoding='utf-8'))\n"
         b"            if old.get('sport') == sport and isinstance(old.get('forecasts'), dict):\n"
         b"                previous = old['forecasts']\n"
         b'    except (OSError, ValueError, AttributeError):\n'
         b'        previous = {}\n'),
    )
    changed = b"".join(b"".join(lines[i:j]) for i, j, _ in edits)
    assert hashlib.sha256(changed).hexdigest() == (
        "ca4f4e2aad6f6fc2c0230ef90358674a89ae661cd76a909974f8f4d2172c18ce")
    for i, j, original in reversed(edits):
        lines[i:j] = original.splitlines(keepends=True)
    return b"".join(lines)


def without_soccer_1221(raw):
    """Independently verify the eight reviewed soccer changes before checking the prior model."""
    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    # Zero-based slices of the reviewed file, paired with their exact pre-change bytes.
    edits = (
        (30, 32, b"                 'goals', 'assists', 'crosses', 'clearances', 'fouls', 'attempted_dribbles', 'shots_assisted'}\n"),
        (369, 371, b""),  # require recorded same-competition counts
        (430, 439, b""),  # verified period and product
        (441, 442, b"                # sg-scope: decided per fixture (expansion_scope): no extra time possible -> the line is the\n"
                   b"                # regulation total; extra time possible -> the platform rule (PrizePicks counts extra time: mixture\n"
                   b"                # model below; Underdog does not: regulation total). REGULATION_LEAGUES keep their unchanged path.\n"),
        (443, 444, b"                settle_as = expansion_scope.settlement(offer['platform'], scope_rule.get('extra_time'))\n"),
        (448, 449, b"                    if not isinstance(extra_time_p, (int, float)) or not 0 <= extra_time_p < 1:\n"),
        (714, 716, b""),  # save exact contract on new extra-time forecasts
        (1039, 1052, b""),  # block stale cached grades during rollout
    )
    changed = b"".join(b"".join(lines[start:end]) for start, end, _ in edits)
    assert hashlib.sha256(changed).hexdigest() == (
        "a55d5ab69cb4631bc6d4c65a7d492106636abe6078780b2e54f33ab02dfaa892")
    for start, end, prior in reversed(edits):
        lines[start:end] = prior.splitlines(keepends=True)
    old = b"".join(lines)
    assert hashlib.sha1(b"blob %d\x00" % len(old) + old).hexdigest() == "f63d468e64ad24f494158ab0b62b07c583c3ebaa"
    return old


def without_soccer_home(raw):
    """soccer-home-1 (2026-12-22): its two lines in make_forecast(), pinned byte for byte, then removed. Every check below still
    reads the module as it was reviewed before them."""
    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    assert [i for i, line in enumerate(lines) if b"soccer_home" in line or b"soccer-home-1" in line] == [692, 693]
    assert lines[692:694] == [
        b"    from . import soccer_home\n",
        b"    fitted = soccer_home.apply(fitted, offer, facts)     # soccer-home-1 (SOCCER_HOME_SIDE=1): home / away in the shots projection\n"]
    del lines[692:694]
    return b"".join(lines)


def without_tennis_sides(raw):
    """tennis-sides-1 (2026-12-17): its two calls in publish(), pinned byte for byte, then removed. Every check below still
    reads the module as it was reviewed before them."""
    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    marks = [i for i, line in enumerate(lines) if b"tennis-sides-1" in line]
    assert marks == [842, 895]
    calls = [lines[marks[0]:marks[0]+3], lines[marks[1]:marks[1]+2]]
    assert hashlib.sha256(b"".join(calls[0] + calls[1])).hexdigest() == (
        "cd5da1abfe967de46cad35f5e3a59f34da63a67050ec0aa5018cf65787535764")
    del lines[marks[1]:marks[1]+2], lines[marks[0]:marks[0]+3]
    return b"".join(lines)


def check_reviewed_schedule_guards(raw):
    raw = without_shared_leagues(raw)
    raw = without_tennis_sides(without_soccer_1221(without_soccer_home(without_soccer_turn(raw))))
    # The old model, the insertions, and the helper must ALL match. Keeping
    # the old digest here prevents moving a formula with an exclusion change.
    raw = raw.replace(b"\r\n", b"\n")
    lines = raw.splitlines(keepends=True)
    marks = [i - 1 for i, line in enumerate(lines) if b"from .tennis_schedule import conflict" in line]
    assert marks == [398, 867, 1022]
    guards = [b"".join(lines[i:i+n]) for i,n in zip(marks, (4,4,6))]
    assert hashlib.sha256(b"".join(guards)).hexdigest() == (
        "018a7c5ff1234d9ea120baa4ad0e789bd2c0974310328cfcac58b7c166968691")
    for block in guards:
        assert raw.count(block) == 1
        raw = raw.replace(block, b"")
    before = b"blob %d\x00" % len(raw) + raw
    assert hashlib.sha1(before).hexdigest() == "ee0b11cc6095209462b0c606bc99f5b9d7a292d1"


def test_old_model_and_new_holds_are_separately_frozen():
    import pytest
    folder = Path(__file__).resolve().parents[1] / "sports"
    data = (folder / "expansion_forecasts.py").read_bytes()
    check_reviewed_schedule_guards(data)
    # Negative controls. Even one changed comparison or line of code fails.
    for edited in (data.replace(b"import REGULATION_LEAGUES", b"import OTHER_LEAGUES"),
                   data.replace(b"for offer in (turn if turn else ordered)", b"for offer in ordered"),
                   data.replace(b"period_1_2_fouls_for", b"period_1_2_fouls_against"),
                   data.replace(b"eligible.discard(k)", b"pass"),
                   data.replace(b"if conflict(offer, facts)", b"if False"),
                   data.replace(b"if not conflict(", b"if True or not conflict("),
                   data.replace(b"if conflict(o, fact)", b"if False"),
                   data.replace(b"1-fitted['p_push']", b"1.0"),
                   data.replace(b"soccer_home.apply(fitted, offer, facts)", b"soccer_home.apply(fitted, {}, facts)"),
                   data.replace(b"tennis_sides.second_pass(fc, c, current,", b"tennis_sides.second_pass(fc, c, {},")):
        assert edited != data
        with pytest.raises(AssertionError):
            check_reviewed_schedule_guards(edited)
    helper = (folder / "tennis_schedule.py").read_bytes().replace(b"\r\n", b"\n")
    # current-draw-1 adds only a separate reason to decline. Keep the
    # original helper and every previously reviewed check pinned.
    guard = (b"    if offer.get(\"sport\") == \"tennis\" and (\"current_draw_link\" in facts or facts.get(\"draw_withdrawn\")):\n"
             b"        from .tennis_draw_links import conflicting\n"
             b"        if conflicting(offer, facts):\n"
             b"            return True\n")
    assert helper.count(guard) == 1
    assert guard + b'    return offer.get("sport") == "tennis" and (\n' in helper
    helper = helper.replace(guard, b"")
    assert hashlib.sha256(helper).hexdigest() == (
        "802526084c6440e414104ce0c2f00b693e01397f00c97185642b5cef94cebbf4")


def test_shared_league_change_still_fails_the_freeze(monkeypatch):
    import pytest
    from offer_contracts import expansion_context
    from sports import expansion_forecasts

    data = Path(expansion_forecasts.__file__).read_bytes()
    leagues = expansion_context.REGULATION_LEAGUES
    for changed in (leagues | {"uefa.champions"}, leagues - {"eng.1"}, set(leagues)):
        for module in (expansion_context, expansion_forecasts):
            monkeypatch.setattr(module, "REGULATION_LEAGUES", changed)
        with pytest.raises(AssertionError):
            check_reviewed_schedule_guards(data)


def test_schedule_exclusion_at_both_two_hour_boundaries(monkeypatch):
    from sports import tennis_schedule

    monkeypatch.setenv("SPORTS_TENNIS_SCHEDULE_HISTORY_1213", "1")
    offer = dict(sport="tennis", start="2026-12-28T12:00:00Z")
    for competition in ("atp_challenger", "wta125"):
        identity = dict(competition=competition)
        for when, blocked in (("09:59:59", True), ("10:00:00", False),
                              ("14:00:00", False), ("14:00:01", True)):
            facts = dict(identity=identity, event=dict(start=f"2026-12-28T{when}Z"))
            assert tennis_schedule.conflict(offer, facts) is blocked
            assert tennis_schedule.conflict(offer, dict(facts, schedule_history={}))
            assert tennis_schedule.conflict(offer, dict(facts, draw_withdrawn=True))
