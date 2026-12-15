"""Exercise the real serialized boundary without importing the web service into Sports."""

import json
import subprocess
import sys
from pathlib import Path


def web_record(sport, row, **fields):
    wire = json.dumps(dict(sport=sport, row=row, **fields), allow_nan=False)
    result = subprocess.run(
        [sys.executable, "-m", "tests.grade_contract_consumer_1215"],
        cwd=Path(__file__).resolve().parents[2],
        input=wire,
        text=True,
        check=True,
        stdout=subprocess.PIPE,
        timeout=30,
    )
    return json.loads(result.stdout)
