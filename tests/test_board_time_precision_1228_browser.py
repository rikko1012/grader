"""A market published within the reply's HTTP second should appear without a second request."""
from datetime import datetime, timezone
from email.utils import formatdate
import json
import math
import re

import pytest

import server
import whop_auth
from tests.test_board_first_1222 import API, SAVED, chromium, site  # noqa: F401
from tests.test_workspace_all_sports import env  # noqa: F401


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_newly_seen_batch_appears_by_clock_alone(chromium, site, monkeypatch, sport):
    src = SAVED / f"board_{sport}.json"
    if not src.exists():
        pytest.skip("local replay data absent")
    doc = json.loads(src.read_bytes())
    me = json.loads((SAVED / "me.json").read_bytes())
    now = math.floor(max(datetime.fromisoformat(r["offer"]["seen_at"]).timestamp() for r in doc["records"]))
    # Replay the unmodified batch if its newest observation has milliseconds.
    # A whole-second fixture needs one additional clock edge for this test.
    selected = [r for r in doc["records"] if r.get("inventory_only") and r["inventory_until"] > now + 60]
    if not selected:
        pytest.skip("no timed inventory on this recording")
    if not any(0.1 < datetime.fromisoformat(r["offer"]["seen_at"]).timestamp() - now < 1 for r in selected):
        selected[0]["offer"]["seen_at"] = datetime.fromtimestamp(now+.48,timezone.utc).isoformat()
    ctx = chromium.new_context(viewport={"width":390, "height":844}, locale="en-US")
    url=f"http://127.0.0.1:{site.port}"
    ctx.add_cookies([{"name":whop_auth.COOKIE, "value":"good-m1", "url":url}])
    ctx.route("https://**/*",lambda r:r.abort())
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self,t=None:formatdate(now,usegmt=True))
    seen = []
    def reply(route):
        path = route.request.url[len(url+API):].split("&")[0]
        if path=="me":
            return route.fulfill(json=me)
        if path=="board?sport="+sport:
            seen.append(path)
            return route.fulfill(json=doc, headers={"Date":formatdate(now,usegmt=True)})
        if path.startswith("board-first"):
            return route.fulfill(json={"sport":sport, "first":None})
        if path.startswith(("board","state")):
            return route.fallback()
        return route.fulfill(status=404,json={"error":"not found"})
    ctx.route(url+API+"**",reply)
    p=ctx.new_page()
    try:
        p.clock.set_fixed_time(now)
        p.goto(url+"/#/board?sport="+sport)
        p.wait_for_function("document.querySelector('#hub-count')?.textContent.includes('lines')",timeout=20000)
        initial=p.locator("#hub-count").text_content()
        p.clock.set_fixed_time(now+1.2)
        p.wait_for_function("prev=>document.querySelector('#hub-count').textContent!==prev",arg=initial,timeout=5000)
        after=p.locator("#hub-count").text_content()
        number=lambda s: int(re.search(r'([\d,]+) lines',s).group(1).replace(",",""))
        print(sport,initial,after,'board reads',len(seen))
        assert number(after)>number(initial)
        assert len(seen)==1
    finally:
        ctx.close()
