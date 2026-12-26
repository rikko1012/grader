"""The last aggregation step cannot reinstate a stale stake after its source expired."""
import json
import threading
import time
from types import SimpleNamespace

import board_first
import grade_every as ge
import server
import workspace_api as api


def test_all_first_pages_retire_only_after_a_new_hold(monkeypatch):
    expires = time.time() + 60
    latest = {"raw": b'{"stake":1}', "same": (), "have": (), "hold_rev": 1, "until": expires}
    monkeypatch.setattr(board_first, "_ALL", {})
    monkeypatch.setattr(board_first, "get", lambda srv, sport: latest)
    def all_pages():
        return board_first.get_all(server, ("cs2",))[0]
    initial = all_pages()
    latest = dict(latest, raw=b'{"stake":2}')
    assert all_pages() is initial
    latest = dict(latest, raw=b'{"stake":0}', hold_rev=2)
    assert json.loads(all_pages()["raw"])["packs"]["cs2"]["stake"] == 0


def test_attached_price_copy_cannot_replace_a_newly_held_base(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.delenv("SCOUT_GRADE_EVERY_WAIT", raising=False)
    monkeypatch.setattr(api, "_comparison_body", lambda h, sport, snap, base: base[:-1]+b',"comparison_rows":[]}')
    monkeypatch.setattr(ge, "threading", SimpleNamespace(Lock=threading.Lock,
                                                         Thread=lambda **kw: SimpleNamespace(start=lambda: None)))
    ge.reset()
    def shown(units, revision):
        base = json.dumps({"records": [{"scout": {"units": units}}]}).encode()
        result = api._priced_body(None, "cs2", {"hold_rev": revision}, base)
        return json.loads(result)["records"][0]["scout"]["units"]
    try:
        assert shown(1, 1) == 1
        assert shown(2, 1) == 1
        assert shown(0, 2) == 0
    finally:
        ge.reset()
