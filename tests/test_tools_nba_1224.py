"""tools-new-1224 (owner, Dec 24 2026: "upgrade sheets etc also"): NBA / NFL Sheets, Compare and the player page open inside the board's page.
What needs no browser: the switch, what the board's first load grows by, the old addresses, the words. The pages: test_tools_nba_browser.py."""
import gzip
import re
from pathlib import Path

import pytest

import server
import ui_v3

V3 = Path(__file__).resolve().parents[1] / "web" / "v3"
MINE = ("tools-new.js", "sheets-tool.js", "compare-tool.js", "player-tool.js")


def _both(monkeypatch, make):
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    off = make()
    monkeypatch.delenv("SCOUT_TOOLS_NEW")
    return off, make()


def test_the_board_grows_by_less_than_two_kilobytes_and_only_while_it_is_on(monkeypatch):
    off, on = _both(monkeypatch, lambda: ui_v3.bundle("member.js") + ui_v3.bundle("member.css"))
    assert b"v3-tool-section" in on and b"v3-tool-section" not in off
    assert 0 < len(gzip.compress(on)) - len(gzip.compress(off)) <= 2048
    for name in ("sheets-tool.js", "compare-tool.js", "player-tool.js"):                     # asked for when one of them is opened
        assert (V3 / name).read_bytes().replace(b"\r\n", b"\n")[:80] not in on.replace(b"\r\n", b"\n")


def test_the_tools_have_a_file_of_their_own():
    assert ui_v3.ROUTE.match("/v3/nba-tools.js") and ui_v3.ROUTE.match("/v3/nba-tools.css")
    js, css = ui_v3.bundle("nba-tools.js"), ui_v3.bundle("nba-tools.css")
    for word in (b"SportsSheets", b"SportsCompare", b"SportsWithout", b"T.sheets = ", b"T.compare = ", b"T.player = "):
        assert word in js, word
    rules = [r.strip() for r in re.sub(rb"/\*.*?\*/", b"", css, flags=re.S).decode().splitlines() if "{" in r and not r.strip().startswith("@")]
    assert rules and all("#v3-tool-section" in r for r in rules) and ":has(" not in css.decode()
    assert not re.search(r"gradient|backdrop-filter|text-shadow", css.decode())


def test_the_old_addresses_are_led_on_only_while_it_is_on(monkeypatch):
    page = b"<html><head></head><body><main></main></body></html>"
    off, on = _both(monkeypatch, lambda: server.upgrade_page(page, "sports"))
    assert server.TOOLS_NEW_HEAD["sports"] in on and server.TOOLS_NEW_HEAD["sports"] not in off
    assert rb"^#\/(sheets|compare|player)(?:\/([^?]*))?(?:\?(.*))?$" in server.TOOLS_NEW_HEAD["sports"]


@pytest.mark.parametrize("name", MINE)
def test_the_words(name):
    src = re.sub(r"/\*.*?\*/", "", (V3 / name).read_text(encoding="utf-8"), flags=re.S)
    shown = re.sub(r"\.replace\(/[^\n]*?/g?i?,", "", src)                                    # what an answer's own words are changed from
    assert not re.search(r"hit rate|accura|profit|\bwin rate|track record|unconfirmed line|not validated yet", shown, re.I)
    assert not re.search(r"[>'\"`\s](he|she|his|her|him)[\s<.,]", shown)
    assert "—'" not in shown and not re.search("[\U0001F300-\U0001FAFF]", shown)
