"""A phone set to light, with no theme picked in the app, must get every light rule a picked light theme gets. Without the copies the
phone board stood dark on a light page and the selected sport and view were white on white (seen live, Dec 23 2026)."""
import re
from pathlib import Path

import pytest

V3 = Path(__file__).resolve().parent.parent / "web" / "v3"
LIGHT = re.compile(r'\[data-theme="?light"?\]')


@pytest.mark.parametrize("name", ["cards-1223", "slips", "views", "account", "research-community"])
def test_every_light_rule_also_answers_the_phones_own_setting(name):
    text = (V3 / f"{name}.css").read_text(encoding="utf-8")
    head, _, tail = text.rpartition("@media (prefers-color-scheme:light){")
    clean = lambda s: re.sub(r"\s*/\*.*?\*/", "", s).strip()
    want = [clean(LIGHT.sub(":not([data-theme])", x)) for x in head.splitlines() if LIGHT.search(x) and "{" in x]
    assert want and want == [x.strip() for x in tail.strip().removesuffix("}").strip().splitlines()]
