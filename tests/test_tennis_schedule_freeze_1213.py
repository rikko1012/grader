"""Guard the full pre-change grading module separately from the three new exclusions."""
import hashlib
from pathlib import Path


def check_reviewed_schedule_guards(raw):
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
    for edited in (data.replace(b"if conflict(offer, facts)", b"if False"),
                   data.replace(b"1-fitted['p_push']", b"1.0")):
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
