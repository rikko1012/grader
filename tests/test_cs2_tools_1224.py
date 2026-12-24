"""tools-new-1224 (owner, Dec 24 2026: "upgrade sheets etc also"): the CS2 prop grader, slate and match research as sections of the board's page.
What needs no browser: the switch, the files, the old addresses, the words."""
import gzip
import re
from pathlib import Path

import pytest

import scout_flags
import server
import ui_v3

WEB = Path(server.WEB if hasattr(server, "WEB") else Path(server.__file__).parent / "web")
JS, CSS = (WEB / "v3" / "cs2-tools.js").read_text(encoding="utf-8"), (WEB / "v3" / "cs2-tools.css").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("SCOUT_TOOLS_NEW", raising=False)


def test_one_switch_on_by_default(monkeypatch):
    assert "SCOUT_TOOLS_NEW" in {s.name for s in scout_flags.SWITCHES} and ui_v3.tools_new_on()
    for off in ("0", "false", "off", "no"):
        monkeypatch.setenv("SCOUT_TOOLS_NEW", off)
        assert not ui_v3.tools_new_on()


def test_the_board_loads_only_the_door(monkeypatch):
    def size(name):
        return len(gzip.compress(ui_v3.bundle(name), 6))
    on = size("member.js") + size("member.css")
    assert b"cs2-tools" in ui_v3.bundle("member.js") and b"c2-form" not in ui_v3.bundle("member.js")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    assert b"tools-new.js" not in ui_v3.bundle("member.js") and 0 < on - size("member.js") - size("member.css") < 2048
    for name, kind in (("cs2-tools.js", "javascript"), ("cs2-tools.css", "css")):
        body, ctype = ui_v3.route("/v3/" + name)[:2]
        assert body and kind in ctype


def test_the_old_address_moves_first_only_with_the_switch():
    head = server.TOOLS_NEW_HEAD["cs2"]
    assert b"data-ui-v3" in head and b"q.has('slip')" in head and b"/#/tools?" in head


def test_the_files_keep_the_house_rules():
    text = " ".join(re.findall(r"'(?:[^'\\\n]|\\.)*'|`[^`]*`", JS))
    assert not re.search(r"\bhit[ -]rate|\bno bet\b|\bcoming soon\b|\bbeta\b|\baccuracy\b|\bprofit\b|\b(?:his|her|he|she)\b", text, re.I)
    assert ":has(" not in CSS and "gradient" not in CSS and "position:fixed" not in CSS
    assert not re.search(r"font(?:-size)?:[^;}]*?(?<![\d.])(?:[0-9]|10)(?:\.\d+)?px", CSS)
    flat = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    while re.search(r"\([^()]*\)", flat):
        flat = re.sub(r"\([^()]*\)", "", flat)
    for rule in re.findall(r"(?:^|[{}])\s*([^@{}\s][^{}]*)\{", flat):               # nothing outside these sections can change
        assert rule.strip() == "to" or all("#v3-tool-section" in x for x in rule.split(",")), rule
    assert "/api/grade?" in JS and "method:" not in JS and "sport=cs2" not in JS     # reads only; the address never switches the member's board


def test_a_line_says_when_it_is_new_and_only_for_an_hour():
    """"New in the last hour" of match research: the time comes with the line, and nothing else of the record changes."""
    from datetime import datetime, timedelta, timezone

    import workspace_api
    from tests.test_audit_board_ui_1106 import row
    now = datetime.now(timezone.utc)
    base = row("33333333-0000-4000-8000-000000000009", "underdog", "b", "Halcyon", "Norrland", 20.5, "More", 0.6, 952, (now + timedelta(hours=3)).isoformat())
    base.pop("first_seen", None)
    plain = workspace_api.record_of(base)
    ago = lambda m: (now - timedelta(minutes=m)).isoformat(timespec="seconds")  # noqa: E731
    new = workspace_api.record_of(dict(base, first_seen=ago(20)))
    assert new["offer"].pop("new_at") == ago(20) and new == plain
    for x in (ago(61), ago(-5), None, "", "soon", 0):
        assert workspace_api.record_of(dict(base, first_seen=x)) == plain
