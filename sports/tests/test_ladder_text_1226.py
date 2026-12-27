"""Keep the exact controls, whitespace and length policy for every ladder field."""
import pytest
from history_point import ladders


@pytest.mark.parametrize("value", [
    None, 7, False, [], {}, "", "a" * 161, "a" * 160, " 1", "1\t", "a|b", "a\rb", "a\nb", "a\0b",
    "D’Andre Swift", "J.K. Scott", "O'Connor", "FG Made", "Q1 Pass Attempts", "x|", "x\u00a0", "a\tb",
])
def test_ladder_text_equivalence(value):
    expected = (isinstance(value, str) and 0 < len(value) <= 160 and value.strip() == value
                and not any(c in value for c in "\n\r\0|"))
    assert ladders._text(value) is expected
