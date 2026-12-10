"""qa-1210 tools fixes (owner 2026-12-10: "make sure the site isn't bugged ... a half-done app is unacceptable"): the unit-level checks.
Browser checks: tests/test_qa_tools_1210_browser.py; HEAD at 700: tests/test_head_route_load700.py; POTD next time at 700:
tests/test_potd_load700.py."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import potd
import workspace_game_books as wgb

WEB = Path(__file__).resolve().parents[1] / "web"


def _store(first=None, picks=None):
    with potd._LOCK:
        potd._STORE.update(loaded=True, doc={"v": 1, "picks": picks or {}, "first": first or {}, "lost": None})


def test_next_pick_time_is_two_hours_before_the_next_open_days_first_start():
    potd.reset()
    now = datetime.now(timezone.utc)
    today = potd.ct_day(now)
    tomorrow = (datetime.fromisoformat(today) + timedelta(days=1)).date()
    first = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 19, 0, tzinfo=potd._tz()).astimezone(timezone.utc)
    _store(first={"nba": {tomorrow.isoformat(): first.isoformat()}})
    d = potd.sport_doc("nba", False, now)
    assert d["today"] is None and d["next_pick_at"] == (first - timedelta(hours=2)).isoformat(timespec="seconds").replace("+00:00", "Z")
    assert "next_pick_at" not in potd.sport_doc("nfl", False, now)          # nothing recorded: no time (the page states the rule)
    potd.reset()


def test_no_next_time_once_the_window_is_open_or_a_pick_is_on_screen():
    potd.reset()
    now = datetime.now(timezone.utc)
    today = potd.ct_day(now)
    tomorrow = (datetime.fromisoformat(today) + timedelta(days=1)).date().isoformat()
    soon = now + timedelta(minutes=30)                                       # today's first match within 2 h: window open
    later = now + timedelta(days=1, hours=5)
    _store(first={"nba": {today: soon.isoformat(), tomorrow: later.isoformat()}})
    assert "next_pick_at" not in potd.sport_doc("nba", False, now)          # never a time that has passed, never the day after
    pick = {"day": today, "sport": "nba", "player": "x", "start_utc": soon.isoformat()}
    _store(first={"nba": {tomorrow: later.isoformat()}}, picks={"nba": [pick]})
    d = potd.sport_doc("nba", False, now)
    assert d["today"]["player"] == "x" and "next_pick_at" not in d
    potd.reset()


def test_the_member_store_is_never_written_by_a_read(monkeypatch):
    potd.reset()
    now = datetime.now(timezone.utc)
    _store(first={"nba": {potd.ct_day(now + timedelta(days=1)): (now + timedelta(days=1)).isoformat()}})
    monkeypatch.setattr(potd, "_save", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a read wrote the store")))
    potd.sport_doc("nba", False, now)
    potd.reset()


def test_jurisdiction_note_is_not_shown_to_members():
    assert wgb.place("US (feed does not identify state)") == "US"
    assert wgb.place("US-OH") == "US-OH" and wgb.place(None) == "US" and wgb.place("") == "US"
    js = (WEB / "sports" / "expansion.js").read_text(encoding="utf-8")
    assert "${r.jurisdiction}`" not in js                                    # the raw value is never printed


def test_hub_strings():
    hub = (WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    ev = (WEB / "upgrade-ev.js").read_text(encoding="utf-8")
    # tools-10: never "1 slips"
    assert ">${n} slips</option>" not in hub and ">${n} slips</option>" not in ev and "+' slips generated below.'" not in ev
    # tools-15: the Record link writes #/record (the removed Results page's name never shows in the address bar)
    assert "record:'results'" not in hub
    # tools-1: one list of sports without a record, used by the Record list and its menu
    assert "const RECORD_SPORTS=['cs2','lol','nba','nfl'];" in hub and hub.count(".filter(hasRecord)") == 2   # rel-1210b: one list with health-4
    # tools-5 / tools-11: no fixed near-white title or fixed grey paragraph ink on the hub's empty states
    css = (WEB / "upgrade-hub.css").read_text(encoding="utf-8")
    assert not re.search(r"\.h-empty-title\{[^}]*color:#e8eef6", css) and ".scout-hub p{color:#a9b5c4}" not in css
    # tools-9: the POTD light accents also follow the OS light theme
    pd = (WEB / "upgrade-potd.js").read_text(encoding="utf-8")
    assert "@media (prefers-color-scheme: light){html:not([data-theme]) #potd-section{--pd-acc:#00799A}" in pd
    for banned in ("hit rate", "unconfirmed", "coming soon", "beta", "line moved"):
        assert banned not in re.sub(r"<[^>]+>", "", pd.split("function emptyHtml", 1)[1].split("function current", 1)[0]).lower(), banned
