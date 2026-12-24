"""tools-new-1224, the two halves joined (NBA / NFL Sheets, Compare, player page; CS2 prop grader, slate, match research): one base of colours and
controls, one switch, and no address of an old page left for a member. What needs no browser; the pages: test_tools_new_1224_browser.py."""
import gzip
import re

import pytest

import server
import ui_v3

PAGE = b"<html><head></head><body><main></main></body></html>"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.delenv("SCOUT_TOOLS_NEW", raising=False)


def test_both_halves_begin_with_the_same_base():
    base = (ui_v3.V3 / "tools-base.css").read_bytes()
    for name in ("nba-tools.css", "cs2-tools.css"):
        assert ui_v3.BUNDLES[name][0] == "tools-base.css" and base in ui_v3.bundle(name)
        assert ui_v3.route("/v3/" + name)[1].startswith("text/css")
    assert base not in ui_v3.bundle("member.css")                                             # never with the board
    css = re.sub(r"/\*.*?\*/", "", base.decode(), flags=re.S)
    assert ":has(" not in css and "gradient" not in css and "position:fixed" not in css
    assert all("#v3-tool-section" in r for r in css.splitlines() if "{" in r and not r.startswith("@"))


def test_neither_half_reaches_into_the_other():
    """both stay loaded once both were opened: a bare element rule of one would change the other's page"""
    for name, own in (("sheets-tool.css", ".vt"), ("cs2-tools.css", "c2")):
        css = re.sub(r"/\*.*?\*/", "", (ui_v3.V3 / name).read_text(encoding="utf-8"), flags=re.S)
        for rule in re.findall(r"(?:^|[{}])\s*([^@{}\s][^{}]*)\{", re.sub(r"url\([^)]*\)", "", css)):
            for part in re.split(r"#v3-tool-section(?=[ .:>])", rule)[1:]:
                assert own in part, (name, rule[:140])


@pytest.mark.parametrize("name, on_it", [("cs2", True), ("record", True), ("sports", True), ("landing", False)])
def test_a_page_without_the_board_knows_the_switch(monkeypatch, name, on_it):
    assert (b"data-tools-new" in ui_v3.page(PAGE, name)) == on_it
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    assert b"data-tools-new" not in ui_v3.page(PAGE, name)                                    # the kept copy follows the switch


def test_the_boards_first_load_grows_by_less_than_two_kilobytes(monkeypatch):
    """both halves together: scripts, styles and the page itself, switch on against off (each file as it is sent)"""
    page = (ui_v3.V3.parent / "index.html").read_bytes()

    def load():
        server._UPGRADE_MEMO.clear()
        return sum(len(gzip.compress(b, 6)) for b in (ui_v3.bundle("member.js"), ui_v3.bundle("member.css"), server.upgrade_page(page, "cs2")))
    on = load()
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    assert 0 < on - load() <= 2048 - 770                                                      # 770: the links in the hub and the More sheet, there either way
