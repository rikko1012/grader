"""mlgames-1224: every NBA / NFL game the collector has a price for is listed. A game over 36 h away is read every 6 h, one closer every
30 min (sports/games/collect.py), so a flat 30 min limit hid 15 of 16 NFL games on 2026-12-24. The age of each price stays on its row."""
import copy
from datetime import timedelta

from tests.test_ui_v3_moneylines_states_browser import NOW, PHONE, open_page, payloads, section
from tests.test_upgrade_browser import browser, env  # noqa: F401 (fixtures)


def game(base, name, hours, read_min):
    g = copy.deepcopy(base)
    g.update(id="t:" + name, label=f"{name} Away at {name} Home", teams=[f"{name} Away", f"{name} Home"], pick=None,
             start=(NOW() + timedelta(hours=hours)).isoformat(), seen_at=(NOW() - timedelta(minutes=read_min)).isoformat())
    for q in g["quotes"]:
        q.pop("seen_at", None)
    return g


def test_each_game_stays_as_long_as_its_own_reading_step(browser, env, monkeypatch):  # noqa: F811
    docs = payloads()
    base = docs["nba"]["games"][0]
    docs["nba"]["games"] = [game(base, "Farread", 40, 300), game(base, "Farlost", 40, 420), game(base, "Nearread", 10, 39),
                            game(base, "Nearlost", 10, 80), game(base, "Crossing", 35.5, 350)]
    docs["nba"]["observed_at"] = NOW().isoformat()
    c, p, f = open_page(browser, env, monkeypatch, PHONE, docs=docs, clock=True)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        p.locator("[data-v3x-sport=nba]").click()
        nba = section(p, "NBA")
        text = nba.inner_text()
        assert [n for n in ("Farread", "Farlost", "Nearread", "Nearlost", "Crossing") if n in text] == ["Farread", "Nearread", "Crossing"], text
        assert "Read 5 h ago" in nba.locator(".v3x-ml", has_text="Farread").locator("tbody th small").first.inner_text()
        # the feed itself stopped: after 30 min without a new answer nothing is listed, however far away the game is
        f.mode["nba"] = 503
        p.clock.fast_forward(31 * 60 * 1000)
        p.clock.run_for(6000)
        p.wait_for_function("document.querySelectorAll('.v3x-division[aria-label=NBA] .v3x-ml').length === 0", timeout=5000)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_an_older_price_is_never_marked_best(browser, env, monkeypatch):  # noqa: F811
    docs = payloads()
    base = docs["nba"]["games"][0]
    q = copy.deepcopy(base["quotes"][0])
    q.update(kind="american", prices=[-150, 130])
    now, old = NOW().isoformat(), (NOW() - timedelta(hours=3)).isoformat()
    both = []
    for name, seen in (("Mixed", old), ("Current", now)):
        g = game(base, name, 60, 1)
        g["quotes"] = [{**q, "source": "Book A", "seen_at": now}, {**q, "source": "Book B", "prices": [-120, 105], "seen_at": seen}]
        both.append(g)
    docs["nba"].update(games=both, observed_at=now)
    c, p, f = open_page(browser, env, monkeypatch, PHONE, docs=docs)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        marks = {n: section(p, "NBA").locator(".v3x-ml", has_text=n + " Home").locator(".is-best").count() for n in ("Mixed", "Current")}
        rows = section(p, "NBA").locator(".v3x-ml", has_text="Mixed Home").locator("tbody tr").count()
        assert rows == 2 and marks == {"Mixed": 0, "Current": 2}, (rows, marks)
        assert not p.errors, p.errors
    finally:
        c.close()
