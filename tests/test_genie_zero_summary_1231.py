"""When asked for a verdict, keep the pass and its factual basis together."""
from tests.test_genie_dialog import ask, line  # noqa: F401


def test_pass_uses_the_verified_projection_without_recommending_a_side(line):  # noqa: F811
    s = line["record"]["scout"]
    s.update(units=0, no_stake="price_pending", stake_reason="Check the entry payout. Stake 0U.",
             projection=40.1)
    reply = ask(line, "Should I take it?")["reply"]
    assert "pass" in reply[0].lower()
    assert "projection is 40.1" in " ".join(reply)
    assert s["stake_reason"] in reply
    assert "lean" not in " ".join(reply).lower()
    assert s["units"] == 0 and s["no_stake"] == "price_pending"


def test_pass_without_a_projection_keeps_the_stake_reason(line):  # noqa: F811
    s = line["record"]["scout"]
    s.update(units=0, projection=None, stake_reason="The entry price is missing.")
    said = ask(line, "Should I take it?")["said"]
    assert "no stake" in said and s["stake_reason"] in said and "projection is" not in said


def test_hold_still_precedes_a_numeric_projection(line):  # noqa: F811
    s = line["record"]["scout"]
    s.update(units=0, hold={"reason": "Check the current source."}, projection=98.7)
    said = ask(line, "Should I take it?")["said"]
    assert "projection is 98.7" not in said and "lean" not in said.lower()
