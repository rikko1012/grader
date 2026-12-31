"""Player cards fit their sport (audit Dec 31, 2026): the page's own functions, run in node with made-up players."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "tests" / "test_sport_cards_1231.js"
CASES = re.findall(r"^  (?:async )?(\w+)\(\) \{$", JS.read_text(encoding="utf-8"), re.M)
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytest.mark.parametrize("case", CASES)
def test_card(case):
    r = subprocess.run(["node", str(JS), case], capture_output=True, encoding="utf-8", cwd=ROOT, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-1500:]
