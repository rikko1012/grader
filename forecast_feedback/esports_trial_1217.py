"""Registration and independent opt-outs for the three private 17 December trials."""

import hashlib
import json
import os
from pathlib import Path

from . import opportunity as op

FILE = Path(__file__).with_name("esports_1217.json")
PROTOCOL = "84f70ae26e32c63208d768a953233b1cab5c86babb225df9eef70dd961468f3f"
body = FILE.read_bytes().replace(b"\r\n", b"\n")
plan = json.loads(body)
if hashlib.sha256(body).hexdigest() != PROTOCOL or plan["parent"] != op.PROTOCOL or plan["release"] is not False:
    raise ValueError("esports trial registration mismatch")
START = op.ts(plan["registered"])


def enabled(sport):
    return op.on(sport) and os.getenv(f"SCOUT_{sport.upper()}_MATCHUP_1217", "1") == "1"


def version(sport, name, *files):
    return op.version(sport + "-" + name, FILE, __file__, op.__file__, *files)
