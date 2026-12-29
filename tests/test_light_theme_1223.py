"""A phone set to light, with no theme picked in the app, must get every light rule a picked light theme gets. Without the copies the
phone board stood dark on a light page and the selected sport and view were white on white (seen live, Dec 23 2026)."""
import re
from pathlib import Path

import pytest

V3 = Path(__file__).resolve().parent.parent / "web" / "v3"
LIGHT = re.compile(r"""\[data-theme=(?:"light"|'light'|light)\]""")
SYSTEM_LIGHT = re.compile(r"@media\s*\(\s*prefers-color-scheme\s*:\s*light\s*\)")


def light_rules(text):
    # A sheet can have several system-light groups, followed by unrelated
    # breakpoints. Read whole rules, including declarations split over lines.
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    stack, picked, system = [], [], []
    for part, brace in re.findall(r"([^{}]*)([{}])", text):
        if brace == "{":
            stack.append(part.strip())
            continue
        selector = stack.pop()
        if selector.startswith("@"):
            continue
        declarations = " ".join(line.strip() for line in part.strip().splitlines())
        if LIGHT.search(selector):
            picked.append((LIGHT.sub(":not([data-theme])", selector), declarations))
        if any(SYSTEM_LIGHT.fullmatch(group) for group in stack):
            system.append((selector, declarations))
    assert not stack, stack
    # Community repeats several identical rules. Keep their last position in
    # the cascade. A different value in either copy must still fail.
    return picked, list(dict.fromkeys(reversed(system)))[::-1]


@pytest.mark.parametrize("name", ["cards-1223", "slips", "views", "account", "research-community"])
def test_every_light_rule_also_answers_the_phones_own_setting(name):
    text = (V3 / f"{name}.css").read_text(encoding="utf-8")
    picked, system = light_rules(text)
    assert picked and picked == system
