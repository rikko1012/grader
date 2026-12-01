"""os-3: 700 members at once on the boards whose bodies now carry scout.offer_fact - CS2, NBA and a tennis board with an Underdog
higher-only line the model expects to lose (LABELLED TEST FIXTURES, no network). No 5xx, one shared tennis board build per window
(the layer runs inside the cached build, never per request), every member reads the same non-actionable fact."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import whop_auth
import workspace_api
import workspace_expansion as adapter
import workspace_sports
from tests.test_expansion_main_board import source, forecast_fixture, forecast_key
from tests.test_workspace_all_sports import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_read_the_boards_with_offer_facts(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    for k in ("SCOUT_SIDE_FACTS", "SCOUT_ONESIDED_STAKE_RULE"):
        monkeypatch.delenv(k, raising=False)
    doc = source("tennis")
    offer = doc["offers"][0]
    old_key = adapter._key(offer)
    offer.update(platform="underdog", sides={"over": {}})
    doc["research"][adapter._key(offer)] = doc["research"].pop(old_key)     # the research key names the platform
    f = forecast_fixture(offer, doc["research"][adapter._key(offer)])
    f.update(side="over", p_over=0.1183653, p_under=0.8816347, p_side=0.1183653, grade="Lean")
    doc["forecasts"] = {forecast_key(offer): f}
    original = workspace_sports.call

    def call(srv, path, query=None, **kwargs):
        if path == "/api/sports/expansion/board":
            return doc, None
        return original(srv, path, query, **kwargs)
    monkeypatch.setattr(workspace_sports, "call", call)
    workspace_api.reset(); workspace_sports.reset(); adapter.reset()
    builds, lock, real = [0], threading.Lock(), adapter._build

    def counted(srv, sport):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(srv, sport)
    monkeypatch.setattr(adapter, "_build", counted)

    def member(i):
        out, facts = [], set()
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=90)
        h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"}
        try:
            for p in ("board?sport=tennis", "board?sport=cs2", "board?sport=nba"):
                c.request("GET", API + p, headers=h)
                r = c.getresponse(); raw = r.read(); out.append(r.status)
                if r.status == 200 and p.endswith("tennis"):
                    for x in json.loads(raw).get("records") or []:
                        fa = (x.get("scout") or {}).get("offer_fact")
                        if fa:
                            facts.add((fa["kind"], fa.get("label"), x["scout"].get("units")))
        finally:
            c.close()
        return out, facts
    t0 = time.time()
    codes, facts = [], set()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for out, fs in ex.map(member, range(700)):
            codes.extend(out)
            facts |= fs
    took = time.time() - t0
    assert codes.count(200) == len(codes), {c: codes.count(c) for c in set(codes)}
    assert builds[0] <= 2, builds
    assert facts == {("model_side_not_offered", "Model: Under 88.2% · only Over offered", None)}, facts
    assert took < 150, took
