"""ml-1204 (sports/member_labels.py): no hedge / status labels on the sports member pages (owner 2026-10-16: "I never wanna see
that label or any other unsure label on my site"). Display only. The member-page string guard for web/sports/*.js, the sports
pages and the research hub (web/upgrade-hub.js), the same idea as tests/test_page_strings.py::
test_no_unsure_badges_or_notes_on_the_member_page for web/index.html. The rollback wording stays in the files, only inside
/* ml-1204 legacy */ ... /* /ml-1204 legacy */ blocks that run when SPORTS_MEMBER_LABELS_1204=0 - the guard strips those
blocks and every code comment, then no banned string may remain."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from sports import gateway, member_labels

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
SPORTS_WEB = WEB / "sports"

# the earlier banned list (tests/test_page_strings.py) + the labels the Dec 4 live browser check found
BANNED = ('"HLTV unreachable"', '"HLTV out of date"', "HLTV is missing his recent matches", '"Roster not confirmed"',
          '"Line not confirmed"', "Not usable now", "Research – not validated", "stale grade kept", "saved grade – not current",
          "research line – not verified", "couldn't check", "live data unavailable", "Unknown (no lineup data)",
          "lineup unclear", "– provisional", "Model: not validated yet",
          # Dec 4 (combined-1204 live check)
          "re-confirmed", "Not observed in the last", "Research only - not a return estimate", "not a return estimate",
          "(cmp-1)", "Forecast pending", "Status not confirmed", "Line type not confirmed", "Team not confirmed",
          '"Not confirmed"')
LEGACY = re.compile(r"/\* ml-1204 legacy \*/.*?/\* /ml-1204 legacy \*/", re.S)


def _member_code(text):
    """The text a member page can print: rollback blocks, /* */ comments and // line comments removed."""
    text = LEGACY.sub("", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|\s//[^`'\"\n]*$", "", text)


def _member_files():
    files = sorted(SPORTS_WEB.glob("*.js")) + sorted(SPORTS_WEB.glob("*.html")) + [WEB / "sports.html", WEB / "upgrade-hub.js"]
    assert len(files) > 20
    return files


@pytest.mark.parametrize("path", _member_files(), ids=lambda p: p.name)
def test_no_unsure_labels_on_the_sports_member_pages(path):
    code = _member_code(path.read_text(encoding="utf-8"))
    for bad in BANNED:
        assert bad not in code, (path.name, bad)
    # the internal Compare rule tag is built by concatenation, so a string scan alone cannot see it
    assert not re.search(r'" \("\s*\+\s*RULE\b', code), path.name


def test_rollback_text_only_runs_behind_the_flag():
    """Every legacy block sits in a file that reads the rollback switch, and each file names the module that owns it."""
    seen = 0
    for path in _member_files():
        text = path.read_text(encoding="utf-8")
        blocks = LEGACY.findall(text)
        if not blocks:
            continue
        seen += len(blocks)
        assert "oldLabels()" in text or "OLD_LABELS" in text, path.name
        assert text.count("/* ml-1204 legacy */") == text.count("/* /ml-1204 legacy */"), path.name
    assert seen >= 12


def test_server_rendered_sports_member_text_has_no_banned_label():
    """The server-side member wording the sports pages print verbatim (hold / sanity / price-age reasons)."""
    from sports import board_view
    texts = [board_view.PRICE_AGE_TEXT, board_view.GRADE_TAG] + [v for v in board_view.SANITY_TEXT.values() if isinstance(v, str)]
    for t in texts:
        for bad in BANNED:
            assert bad not in t, (t, bad)


def test_node_display_checks():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run([node, str(Path(__file__).resolve().parent / "ui_member_labels_1204_test.js"), str(SPORTS_WEB)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------------- the flag
def test_flag_default_on_and_either_name_rolls_back():
    assert member_labels.on({}) is True
    for name in member_labels.FLAGS:
        for v in ("0", "false", "OFF", " no "):
            assert member_labels.on({name: v}) is False, (name, v)
        assert member_labels.on({name: "1"}) is True


def _get(path):
    return gateway.handle_get(path, "", {}, member=lambda: None, allowed=lambda: True, admin=lambda: False, headers={})


def test_gateway_page_bytes_unchanged_when_on(monkeypatch):
    for k in member_labels.FLAGS:
        monkeypatch.delenv(k, raising=False)
    code, body, ctype, _ = _get("/sports")
    assert code == 200 and ctype.startswith("text/html")
    assert body == (WEB / "sports.html").read_bytes()
    assert b"data-ml" not in body
    code, js, _, _ = _get("/sports/app.js")
    assert code == 200 and js == (SPORTS_WEB / "app.js").read_bytes()


@pytest.mark.parametrize("flag", member_labels.FLAGS)
def test_gateway_marks_the_page_when_rolled_back(monkeypatch, flag):
    for k in member_labels.FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(flag, "0")
    code, body, _, _ = _get("/sports")
    assert code == 200 and body.count(b'<html data-ml="0" lang="en">') == 1
    assert body.replace(b' data-ml="0"', b"", 1) == (WEB / "sports.html").read_bytes()
    assert _get("/sports")[1] is body                                   # memoised: one copy for every member
    code, js, _, _ = _get("/sports/app.js")
    assert js == (SPORTS_WEB / "app.js").read_bytes()                  # scripts are never rewritten
    code, slips, _, _ = _get("/sports/slips.html")
    assert code == 200 and b'<html data-ml="0"' in slips


def test_mark_html_leaves_odd_bodies_alone():
    off = {"SPORTS_MEMBER_LABELS_1204": "0"}
    assert member_labels.mark_html(b"no html tag", off) == b"no html tag"
    assert member_labels.mark_html(b"<htmlx>", off) == b"<htmlx>"
    assert member_labels.mark_html("text", off) == "text"
    b = b"<!doctype html><html><body></body></html>"
    assert member_labels.mark_html(b, {}) is b
    assert member_labels.mark_html(b, off) == b'<!doctype html><html data-ml="0"><body></body></html>'
