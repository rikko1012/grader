"""C3 (2026-11-30): the Arbitrage page's own stake split (web/upgrade-hub.js mtSplit) is a copy of
workspace_price_slips.split_stakes. One case list is fed to both, so the amounts a member reads on a row are exactly what the
draft gives for the same budget (and a pair with no margin left after cent rounding shows no Generate button on both sides).
The JS functions are cut out of the real file and run in node, so a change to either copy fails here."""
import json
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from workspace_price_slips import split_stakes

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
HUB = Path(__file__).resolve().parents[1] / "web" / "upgrade-hub.js"

TOTALS = [1, 1.01, 2, 7.77, 13, 19.99, 50, 99.99, 100, 250, 333.33, 1000, 1000.37, 2500.5, 99999.99, 100000]
ODDS = [(2.06, 1.95), (2.08, 1.93), (2.08, 1.95), (2.5, 1.7), (1.93, 2.12), (2.001, 2.001), (2.05, 2.05), (3.1, 1.52),
        (1.909, 2.15), (2.0005, 2.0005), (1.01, 101.0), (2.2, 1.8), (1.95, 1.95)]


def _js_source():
    src = HUB.read_text(encoding="utf-8")
    milli = re.search(r"const mtMilli=.*?;\n", src)
    split = re.search(r"function mtSplit\(total,a,b\)\{.*?\n  \}\n", src, re.S)
    assert milli and split, "mtMilli / mtSplit not found in web/upgrade-hub.js"
    return milli.group(0) + split.group(0)


def _python(total, a, b):
    got = split_stakes(total, a, b)
    if got is None:
        return None
    (sa, sb), back = got
    c = Decimal(100)
    return [int(sa * c), int(sb * c), int(back * c)]


def test_page_split_equals_the_draft_split_for_every_case():
    cases = [(t, a, b) for t in TOTALS for a, b in ODDS]
    script = _js_source() + (
        "const cases=" + json.dumps(cases) + ";"
        "process.stdout.write(JSON.stringify(cases.map(([t,a,b])=>{const r=mtSplit(t,a,b);"
        "return r?[r.stakes[0],r.stakes[1],r.back]:null;})));")
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout
    js = json.loads(out)
    py = [_python(t, a, b) for t, a, b in cases]
    diff = [(c, j, p) for c, j, p in zip(cases, js, py) if j != p]
    assert not diff, diff[:5]
    # the cases cover both answers: real splits and "no margin at this stake"
    assert any(x is None for x in py) and sum(x is not None for x in py) > len(py) // 2
    # every split adds up to the entered budget to the cent
    for (t, a, b), x in zip(cases, py):
        if x is not None:
            assert x[0] + x[1] == int(Decimal(str(t)) * 100)
