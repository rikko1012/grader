"""research-1220 Dota research data (research_dota): gamelog, split and role from the board refresh's own DLTV rows (no database
read), with the card's availability rule, and the tabs Dota cannot fill answer {"available": false, "reason"} (never a number)."""
import json
from datetime import datetime, timedelta, timezone

import research_dota as D
from tests.test_dota_cards import entry, ud_records


def _rec(kind=0):
    now = datetime.now(timezone.utc)
    recs = ud_records()
    return recs[kind], entry(now=now)


def test_gamelog_split_role_from_the_refresh_rows():
    rec, ent = _rec(0)
    stat, maps, market = D.market_of(rec)
    assert stat == "kills" and maps == [1, 2] and market == "kills:12"
    gl = D.gamelog(rec, ent)
    s = gl["series"]
    assert len(s) == 12 and s[0]["date"] >= s[-1]["date"] and gl["coverage"]["with_result"] == 0
    first = dict(zip(gl["game_fields"], s[0]["games"][0]))
    assert first["n"] == 1 and first["kills"] == 4 + 0 + 1 and first["role"] == "Carry"
    assert s[0]["values"]["kills:12"] == (4 + 1) + (4 + 2) and s[0]["values"]["kills:123"] == 5 + 6 + 7
    assert s[0]["values"]["fantasy:1"] == round(3 * 5 + 2 * 7 - 2 + 0.02 * 170, 2)
    assert "win_p" in gl["not_available"] and "hit rate" not in json.dumps(gl).lower()
    sp = D.split(rec, ent, {"last": "5", "result": "W", "tier": "S"})
    assert sp["n"] == 5 and sp["filters"] == {"last": "5"} and sp["split_chance"]["available"] is False
    ro = D.role(rec, ent)
    assert ro["role"] == "Carry" and ro["role_change"] is False and ro["games"] == 36 and ro["heroes"]


def test_fantasy_line_and_unavailable_tabs():
    rec, ent = _rec(1)
    stat, maps, market = D.market_of(rec)
    assert stat == "fantasy" and market == "fantasy:12"
    gl = D.gamelog(rec, ent)
    assert gl["series"][0]["values"]["fantasy:12"] is not None
    assert set(D.UNAVAILABLE) == {"defense", "form", "similar", "odds", "matchup", "maps"}


def test_only_rows_before_the_start_count():
    rec, ent = _rec(0)
    rec = json.loads(json.dumps(rec))
    rec["event"]["start_utc"] = (datetime.now(timezone.utc) - timedelta(days=5, hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    gl = D.gamelog(rec, ent)
    assert len(gl["series"]) == 12 - 4               # series ended 2..5 days ago are after this start


class _H:
    def __init__(self):
        self.out = None

    def send(self, status, body, headers=None):
        self.out = (status, json.loads(body) if isinstance(body, (bytes, bytearray)) else body)


def _route(monkeypatch, recs, ent, tab="gamelog", split=False, flag="1"):
    import server
    import research_api
    import research_cache
    import workspace_api as wa
    import workspace_dota as wd
    from tests.test_dota_cards import snapshot
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", flag)
    snap = snapshot(recs, ent)
    monkeypatch.setattr(wd, "snapshot", lambda srv, sport: snap)
    monkeypatch.setattr(wa, "_sport_q", lambda h, srv, q: q.get("sport"))
    server._RESULTS.clear()
    research_cache.clear()
    r = recs[0]
    q = {"sport": "dota", "book": r["offer"]["platform"], "id": r["offer"]["offer_id"], "tab": tab}
    h = _H()
    if split:
        research_api.get_split(h, server, dict(q, last="5"), "m-dota-test", False, "research-split")
    else:
        research_api.get_research(h, server, q, "m", False, "research")
    return h.out


def test_dota_routes_follow_the_card_gates(monkeypatch):
    now = datetime.now(timezone.utc)
    recs, ent = ud_records(), entry(now=now)
    st, doc = _route(monkeypatch, recs[:1], ent)
    assert st == 200 and doc["market"] == "kills:12" and len(doc["series"]) == 12
    st, doc = _route(monkeypatch, recs[:1], ent, split=True)
    assert st == 200 and doc["n"] == 5 and doc["split_chance"]["available"] is False
    st, doc = _route(monkeypatch, recs[:1], ent, tab="defense")
    assert st == 200 and doc["available"] is False
    st, doc = _route(monkeypatch, recs[:1], ent, flag="0")              # SCOUT_DOTA_CARD_DATA off: the card shows no history
    assert st == 200 and doc == {"sport": "dota", "available": False, "reason": D.NO_DATA}
    st, doc = _route(monkeypatch, recs[:1], None)                     # no DLTV identity
    assert st == 200 and doc["available"] is False
