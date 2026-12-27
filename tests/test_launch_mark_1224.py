"""launch-1225: data-launch on the member page names the parts that are on; waiting parts need the owner's yes (SCOUT_LAUNCH_ON)."""
import re

import pytest

import ui_v3

BODY = b"<!doctype html><html><head><title>x</title></head><body>hi</body></html>"


def marked(body=BODY, name="cs2"):
    m = re.search(rb"dataset\.launch='([a-z0-9 ]*)'", ui_v3.page(body, name))
    return m and m.group(1).decode().split()


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    monkeypatch.delenv("SCOUT_LAUNCH_ON", raising=False)
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)


def test_finished_parts_are_on_and_waiting_parts_are_off():
    assert marked() == sorted(ui_v3.LAUNCH)
    assert not set(ui_v3.LAUNCH) & set(ui_v3.LAUNCH_WAIT)
    assert {"calmedge", "evline", "evtop", "folding", "tour5", "why"} <= set(ui_v3.LAUNCH)     # owner, Dec 24: "Turn it all on"
    assert "store" in ui_v3.LAUNCH                                                             # the App Store page is up since Dec 27, 2026 (UTC)


def test_a_switch_changes_the_very_next_page(monkeypatch):
    marked()                                                      # the page is kept: the kept copy must not win
    monkeypatch.setenv("SCOUT_LAUNCH_ON", "when, facts")
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slide,why")
    got = marked()
    assert "when" in got and "facts" in got and "tour5" in got and "why" not in got and "slide" not in got and "crest" in got
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "all")
    assert marked() == []


def test_only_known_names_reach_the_page(monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_ON", "x';alert(1)//,nope")
    assert marked() == sorted(ui_v3.LAUNCH)


def test_the_landing_page_has_no_mark():
    assert marked(name="landing") is None
