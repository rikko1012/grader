"""ar-r2 integration glue (2026-11-30). The journey branch's session-ended error and the EV branch's callers met only in the merge:
upgrade-ev.js (ready-slip actions, generated EV drafts) and the hub's price-check dialog print e.doc.error before e.message, so a
session that ended must print the member sentence there too, never the code 'session_ended' and never 'api 401'."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
WEB = Path(__file__).resolve().parent.parent / "web"
SRC = (WEB / "upgrade.js").read_text(encoding="utf-8")


def _slice():
    a = SRC.index("  class ApiError extends Error")
    b = SRC.index("\n", a)
    c = SRC.index("  const SESSION = {")
    d = SRC.index("  function sessionCheck()")
    return SRC[a:b] + "\n" + SRC[c:d]


@pytest.mark.parametrize("signed_in", [False, True])
def test_session_error_prints_the_sentence_wherever_a_caller_reads_it(signed_in):
    js = _slice() + """
SESSION.ended = { signedIn: %s };
const e = sessionError();
const ev = (e && (e.doc && e.doc.error || e.message)) || 'fallback';            // upgrade-ev.js ready-slip catch
const draft = e.doc?.error || e.message || 'fallback';                            // upgrade-ev.js draft / upgrade-hub.js price check
console.log(JSON.stringify({ msg: e.message, ev, draft, status: e.status, code: e.doc.code }));
""" % ("true" if signed_in else "false")
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    want = "Your Whop membership no longer includes Grader." if signed_in else "Your sign-in has ended."
    assert got["msg"].startswith(want) and got["ev"] == got["msg"] and got["draft"] == got["msg"], got
    assert got["status"] == 401 and got["code"] == "session_ended", got


def test_ev_callers_still_read_doc_error_then_message():
    """The callers this glue serves: if one stops reading e.doc.error first, the sentence above is still what it prints (e.message)."""
    ev = (WEB / "upgrade-ev.js").read_text(encoding="utf-8")
    hub = (WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    assert re.search(r"e\.doc && e\.doc\.error \|\| e\.message", ev)
    assert "e.doc?.error||e.message" in ev and "e.doc?.error||e.message" in hub


def test_auto_build_slip_answer_names_an_ended_sign_in():
    hub = (WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    body = hub[hub.index("function slipAnswer(i,e)"):hub.index("async function useGenerated(id)")]
    assert "e.doc.code==='session_ended'" in body and "e.message" in body
