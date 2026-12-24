"""mlgames-1224: every NBA / NFL game the collector has a price for is listed. A game over 36 h away is read every 6 h, one closer every
30 min (sports/games/collect.py), so a flat 30 min limit hid 15 of 16 NFL games on 2026-12-24. A price too old to be current is shown as an older quote with its age."""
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


def test_every_game_is_listed_and_only_a_recent_price_is_current(browser, env, monkeypatch):  # noqa: F811
    docs = payloads()
    base = docs["nba"]["games"][0]
    q = {**copy.deepcopy(base["quotes"][0]), "kind": "american"}
    q.pop("seen_at", None)
    pair = [{**q, "source": "Book A", "prices": [-150, 130]}, {**q, "source": "Book B", "prices": [-170, 145]}]
    docs["nba"].update(observed_at=NOW().isoformat(), games=[
        {**game(base, n, h, m), "quotes": copy.deepcopy(pair)}
        for n, h, m in (("Nearread", 10, 39), ("Nearold", 11, 80), ("Farnew", 40, 5), ("Farread", 41, 300), ("Gone", 42, 25 * 60))])
    c, p, f = open_page(browser, env, monkeypatch, PHONE, docs=docs, clock=True)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        p.locator("[data-v3x-sport=nba]").click()
        got = section(p, "NBA").locator(".v3x-ml").evaluate_all(
            "cs => cs.map(c => [c.querySelector('h3').textContent.split(' ')[0], c.classList.contains('is-older'),"
            " c.querySelectorAll('td.is-best').length, c.querySelectorAll('.v3x-ml-vs').length, c.querySelector('tbody th small').textContent])")
        assert [g[:4] for g in got] == [["Nearread", False, 2, 1], ["Nearold", True, 0, 0], ["Farnew", False, 2, 1], ["Farread", True, 0, 0]], got
        assert "Read 39 min ago" in got[0][4] and "Older quote · read 5 h ago" in got[3][4], got
        assert "4 games with prices" in p.locator(".v3x-ml-count").inner_text()
        assert section(p, "NBA").locator("h2 small").inner_text().endswith("· 4 · 2 older")
        # the feed itself stopped: after 30 min without a new answer no price is current, the games stay with their age
        f.mode["nba"] = 503
        p.clock.fast_forward(31 * 60 * 1000)
        p.clock.run_for(6000)
        p.wait_for_function("document.querySelectorAll('.v3x-division[aria-label=NBA] .v3x-ml').length === 4 &&"
                            " document.querySelectorAll('.v3x-division[aria-label=NBA] .v3x-ml:not(.is-older)').length === 0", timeout=5000)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_soccer_prices_still_leave_after_five_minutes(browser, env, monkeypatch):  # noqa: F811
    from tests.test_ui_v3_moneylines_states_browser import expansion_doc
    docs = payloads()
    docs["soccer"], _ = expansion_doc("soccer")
    for g in docs["soccer"]["games"]:
        g["start"] = (NOW() + timedelta(hours=10)).isoformat()
    first = docs["soccer"]["games"][0]
    first["seen_at"] = (NOW() - timedelta(minutes=9)).isoformat()
    for q in first["quotes"]:
        q["seen_at"] = first["seen_at"]
    c, p, f = open_page(browser, env, monkeypatch, PHONE, docs=docs)
    try:
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        p.locator("[data-v3x-sport=soccer]").click()
        assert section(p, "Soccer").locator(".v3x-ml").count() == len(docs["soccer"]["games"]) - 1
        assert not p.errors, p.errors
    finally:
        c.close()
