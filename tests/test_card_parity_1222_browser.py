"""Phone cards with one offered side, and cards with reference odds only, keep their research labels and every past result on file.

Since Dec 23 2026 the phone board draws its own card (web/upgrade-hub.js phoneCard, SCOUT_CARDS_1223): the past results are tiles, one
for each window that has games, and a card without any past result has no tile at all: no dash and no empty box."""
import json

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_iphone_welcome_member_browser import phone, settled  # noqa: F401
from tests.test_ui_next_draftkings_browser import dk  # noqa: F401
from tests.test_exchange_filters_1221_browser import choose

CARD = "#hub-rows tr.pg-card[data-record]"
# the parts of a card stand under each other over its full width, none over another, and nothing is cut at the side
STACKED = """row=>{
  const box=row.getBoundingClientRect(), parts=[...row.children].map(x=>x.getBoundingClientRect());
  const face=row.querySelector('.h-player').getBoundingClientRect(), side=row.querySelector('.pc-seal').getBoundingClientRect();
  return parts.every((x,i)=>x.width>row.clientWidth*.83&&x.left>=box.left&&x.right<=box.right+1&&(!i||parts[i-1].bottom<=x.top+1))
    &&face.bottom<=side.top+1;
}"""


def windows(history):
    """the windows of a record that have games; a longer one that only repeats the last (same counts) is not said twice"""
    out, last = [], None
    for w in ("l5", "l10", "l20", "h2h", "season"):
        t = (history or {}).get(w) or {}
        counts = tuple(t.get(k) or 0 for k in ("n", "over", "under", "push"))
        if not counts[0] or (w[0] == "l" and counts == last):
            continue
        last = counts if w[0] == "l" else last
        out.append((w, t))
    return out


def tiles(row):
    return row.locator(".h-c-hits .pc-w:visible").evaluate_all(
        "all=>all.map(x=>[[...x.classList].find(c=>/^pc-w-/.test(c)).slice(5),x.querySelector('.h-hit').innerText.trim()])")


def _one_side(route, *, past=False):
    response = route.fetch()
    data = response.json()
    record = data["records"][0]
    if not past:
        record["history"] = {}
    record["scout"].update(side=None, grade=None, units=0, p_side=None, hold={"label": "Over only"})
    record["offer"]["under"].update(offered=False)
    data["records"] = [record]
    route.fulfill(response=response, json=data, headers={k: v for k, v in response.headers.items()
                  if k.lower() not in ("etag", "content-length", "content-encoding")})
    return record


def one_sided(p):
    settled(p, "nba")
    row = p.locator(CARD).first
    assert row.locator(".h-direction-options").inner_text() == "Over only"
    info = row.locator(".h-add")
    assert info.inner_text().lower() == "info" and "research. Over only" in info.get_attribute("aria-label")
    assert row.evaluate(STACKED)
    no_h_scroll(p)
    assert not p.errors
    return row


@pytest.mark.parametrize("width", [320, 390, 430])
def test_iphone_one_side_no_history(phone, width):
    p = phone("/#/board?sport=nba", width=width,
              setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", lambda route: _one_side(route)))
    row = one_sided(p)
    assert row.locator(".h-c-hits, .h-hit").count() == 0 and "\u2014" not in row.inner_text()


@pytest.mark.parametrize("width", [320, 390, 430])
def test_iphone_one_side_keeps_every_past_window(phone, width):
    seen = []
    p = phone("/#/board?sport=nba", width=width,
              setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", lambda route: seen.append(_one_side(route, past=True))))
    row = one_sided(p)
    want = [[w, f"{t['over']}-{t['under']}"] for w, t in windows(seen[-1]["history"])]     # no side: Over-Under counts
    assert len(want) >= 2 and tiles(row) == want


@pytest.mark.parametrize("width", [320, 390])
def test_iphone_reference_odds_keep_prices_and_labels(phone, dk, width):
    answers = []
    p = phone("/#/board?sport=nba", width=width, setup=lambda page: page.on(
        "response", lambda r: answers.append(r) if "/api/upgrade/" in r.url and r.status == 200 else None))
    settled(p, "nba")
    choose(p, "draftkings")
    row = p.locator(CARD.replace("[data-record]", '[data-record*="draftkings"]') + ":has(.h-reported-odds)").first
    row.wait_for(state="visible")
    assert "side not supplied" in p.locator("#hub-board-section").inner_text().lower()
    assert "-" in row.locator(".h-reported-odds").inner_text().replace("−", "-")
    assert p.locator(".rx-book-list").evaluate("""button=>[...button.querySelectorAll('b,span')]
        .every(el=>getComputedStyle(el).color===getComputedStyle(button).color)""")
    records = {}
    for a in answers:
        try:
            doc = json.loads(a.body())
        except Exception:                                  # noqa: BLE001 - an answer the page itself dropped
            continue
        for r in (doc.get("records") or [] if isinstance(doc, dict) else []):
            records[f"{r['sport']}|{r['offer']['platform']}|{r['offer']['offer_id']}"] = r
    rec = records[row.get_attribute("data-record")]
    side = rec["scout"]["side"]
    assert side in ("over", "under")
    want = [[w, f"{t[side]}/{t['over'] + t['under']}"] for w, t in windows(rec["history"])]
    assert len(want) >= 2 and tiles(row) == want
    info = row.locator(".h-add")
    assert info.inner_text().lower() == "info" and "research" in info.get_attribute("aria-label")
    assert row.evaluate(STACKED)
    assert not p.errors
    no_h_scroll(p)
