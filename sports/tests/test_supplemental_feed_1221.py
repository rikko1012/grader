import json
import time


def test_host_pacing_covers_all_direct_books():
    from sports import net

    for host in ("ap.offering-api.kambicdn.com", "www.bovada.lv", "services.bovada.lv", "api.hardrocksportsbook.com"):
        assert net._GAPS[host] >= 1.0


def test_unibet_au_supplemental_nhl_collection_and_panel(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from sports import config, net
    from sports.books import store, supplemental_leagues as job, unibet_au, worker

    for k in ("SPORTS_INGEST", "SCOUT_RESEARCH_1220", "SCOUT_BOOK_UNIBET_AU", "SPORTS_UNIBET_AU",
              "SCOUT_NEWSPORT_MEMBER_NHL"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SPORTS_SUPPLEMENTAL_BOOKS", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    open_book = store.connect
    monkeypatch.setattr(store, "connect", lambda: open_book(tmp_path / "books.db", dsn=""))

    t = int(time.time())
    nhl_dir = tmp_path / "new_sports" / "nhl"
    nhl_dir.mkdir(parents=True)
    (nhl_dir / "member-status.json").write_text(json.dumps({
        "schema": "ns-member-status-1", "sport": "nhl", "status": "written", "rows": 10,
        "built_at": datetime.fromtimestamp(t - 10, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }))
    ev = {
        "id": 99, "name": "Home vs Away", "start": datetime.fromtimestamp(t + 7200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "homeName": "North Stars", "awayName": "South Lights", "groupId": 11, "group": "NHL",
        "sport": "ICE_HOCKEY", "state": "NOT_STARTED",
        "path": [{"termKey": "ice_hockey"}, {"termKey": "nhl", "id": 11}],
    }
    mkt = {
        "id": 210, "eventId": 99, "tags": ["OFFERED_PREMATCH"],
        "closed": datetime.fromtimestamp(t + 200, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "criterion": {"label": "Shots on Goal by the Player - Including Overtime", "lifetime": "FULL_TIME_OVERTIME"},
        "betOfferType": {"name": "Player Occurrence Line"},
        "outcomes": [
            {"id": i, "betOfferId": 210, "participant": "Connor McDavid", "participantId": 4, "label": s,
             "type": "OT_" + s.upper(), "line": 3500, "odds": 1909, "oddsAmerican": -110,
             "changedDate": datetime.fromtimestamp(t - 17, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "OPEN"}
            for i, s in enumerate(["Over", "Under"], 1)
        ],
    }
    seen_urls = []

    def fake_get_json(url, params=None, **kw):
        seen_urls.append((url, params))
        if "/listView/" in url:
            return {"events": [{"event": ev, "betOffers": [mkt]}]}
        return {"events": [ev], "betOffers": [mkt]}

    monkeypatch.setattr(net, "get_json", fake_get_json)
    primary = {"nba": {"due": True, "books_other": {"providers": {"unibet_au": {"fetched": 1, "offers": 2}}}}}
    res = job.tick(worker.TimeBudget(seconds=60), primary)
    assert res["unibet_au"]["state"] == "checked"
    assert res["unibet_au"]["quotes"] == 1
    assert any(u.startswith(unibet_au.BASE) and p.get("market") == "AU" for u, p in seen_urls)
    panel = json.loads(job.panel("nhl", time.time()))
    assert len(panel["offers"]) == 1
    assert panel["offers"][0]["book"] == "unibet_au"
    assert panel["offers"][0]["player"] == "Connor McDavid"
    assert panel["offers"][0]["stat"] == "shots_on_goal"
