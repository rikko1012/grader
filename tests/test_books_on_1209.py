"""books-on-1209 (owner 2026-12-09: "Turn on all these we are partnered with all DFS & sports books").

Every keyless, unpaid sportsbook provider whose feed answered a plain honest request that day is ON by default on the running
server (server.DEFAULT_ON): DraftKings (ESPN-reported rows), Unibet AU, Bovada (all three already followed SCOUT_BOOK_FANDUEL
through their config default_flag) and Hard Rock Bet (new). PointsBet AU (its feed answered 403, Cloudflare) and The Odds
API (paid) stay off. Render "0" on a flag is its rollback; SCOUT_BOOK_HARDROCK=0 gives main's provider list and /me features
byte for byte. The sportsbooks / exchanges tried and refused the same day are config "blocked" entries with their evidence.
hardrock-1210: SCOUT_BOOK_HARDROCK left DEFAULT_ON (its API answered the sports service 403 on every read; its own tests are
tests/test_hardrock_off_1210.py); "1" on Render restores it, so the flag-state checks here set it explicitly."""
import json

import pytest

import book_providers as bp
import server

NEW = ("SCOUT_BOOK_DRAFTKINGS", "SCOUT_BOOK_UNIBET_AU", "SCOUT_BOOK_BOVADA")          # hardrock-1210: Hard Rock off again
MAIN_DEFAULT_ON = tuple(k for k in server.DEFAULT_ON if k not in NEW)
TRIED = {"thescore", "fanatics", "caesars", "betmgm", "bet365", "betfair", "novig", "prophetx", "sporttrade"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    import os
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k)
    bp.reset()
    yield
    bp.reset()


def _apply(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def _main_env(**over):
    env = dict(over)
    for k in MAIN_DEFAULT_ON:
        env.setdefault(k, "1")
    return env


def _new_env(**over):
    env = dict(over)
    server.apply_default_flags(env)
    return env


def test_the_keyless_sportsbooks_are_default_on_and_pointsbet_and_paid_feed_are_not():
    assert set(NEW) <= set(server.DEFAULT_ON)
    assert "SCOUT_BOOK_POINTSBET_AU" not in server.DEFAULT_ON and "SCOUT_BOOK_ODDSAPI" not in server.DEFAULT_ON
    assert "SCOUT_BOOK_HARDROCK" not in server.DEFAULT_ON                               # hardrock-1210
    for pid, flag in (("draftkings", "SCOUT_BOOK_DRAFTKINGS"), ("unibet_au", "SCOUT_BOOK_UNIBET_AU"),
                      ("bovada", "SCOUT_BOOK_BOVADA"), ("hardrockbet", "SCOUT_BOOK_HARDROCK")):
        p = bp.providers()[pid]
        assert p["flag"] == flag and p["kind"] == "sportsbook" and p["source"] in ("sports_service", "espn_reference")
    pa = bp.providers()["pointsbet_au"]
    assert "403" in pa["default_off"] and "Cloudflare" in pa["default_off"] and pa["source"] == "sports_service"


def test_running_server_turns_them_on_and_render_zero_turns_each_off(monkeypatch):
    _apply(monkeypatch, _new_env(SCOUT_BOOK_HARDROCK="1"))                         # Render "1" (books-on-1209's state)
    on = set(bp.enabled_ids())
    assert {"draftkings", "unibet_au", "bovada", "hardrockbet", "fanduel", "betrivers"} <= on
    assert "pointsbet_au" not in on and "oddsapi" not in on
    for flag, pid in (("SCOUT_BOOK_DRAFTKINGS", "draftkings"), ("SCOUT_BOOK_UNIBET_AU", "unibet_au"),
                      ("SCOUT_BOOK_BOVADA", "bovada"), ("SCOUT_BOOK_HARDROCK", "hardrockbet")):
        monkeypatch.setenv(flag, "0")
        assert pid not in bp.enabled_ids() and set(bp.enabled_ids()) == on - {pid}
        monkeypatch.setenv(flag, "1")


def test_hardrock_flag_zero_is_mains_providers_and_features_byte_for_byte(monkeypatch):
    _apply(monkeypatch, _main_env())
    main_ids, main_features = bp.enabled_ids(), json.dumps(bp.features(), sort_keys=True)
    main_health = json.dumps([{k: r.get(k) for k in ("id", "enabled", "state", "flag")} for r in bp.health(0)
                              if r["id"] not in TRIED], sort_keys=True)          # the config's new blocked rows aside
    import os
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k)
    _apply(monkeypatch, _new_env(SCOUT_BOOK_HARDROCK="0"))
    assert bp.enabled_ids() == main_ids
    assert json.dumps(bp.features(), sort_keys=True) == main_features
    new_health = json.dumps([{k: r.get(k) for k in ("id", "enabled", "state", "flag")} for r in bp.health(0)
                             if r["id"] not in TRIED], sort_keys=True)
    assert new_health == main_health
    # DraftKings / Unibet AU / Bovada were already on in main (they follow SCOUT_BOOK_FANDUEL): no change for them
    assert {"draftkings", "unibet_au", "bovada"} <= set(main_ids) and "hardrockbet" not in main_ids


def test_sportsbooks_tried_today_are_blocked_with_exact_status_and_evidence():
    b = bp.config()["blocked"]
    assert TRIED <= set(b)
    shorts = [p.get("short") for p in bp.providers().values()] + [x.get("short") for x in b.values()]
    labels = [x["label"] for x in b.values()]
    assert len(shorts) == len(set(shorts)) and len(labels) == len(set(labels))
    for pid in TRIED:
        x = b[pid]
        assert x["kind"] in ("sportsbook", "exchange") and x["status"] in ("blocked", "no_board"), pid
        assert x["checked_at"].startswith("2026-12-09") and x["reason"] and x["endpoints"], pid
        assert x["evidence"] == "cs2_scout_ops/logs/books_probe_1209/requests.jsonl" and pid not in bp.providers(), pid
        assert "key_live" not in json.dumps(x) and "Bearer " not in json.dumps(x)            # no client key copied in
    st = {pid: {e["status"] for e in b[pid]["endpoints"]} for pid in TRIED}
    assert 403 in st["thescore"] and 403 in st["fanatics"] and 403 in st["caesars"] and 403 in st["betmgm"]
    assert 403 in st["bet365"] and 403 in st["betfair"] and 404 in st["novig"]
    assert "ESPN BET" in b["thescore"]["reason"] and "robots.txt" in b["prophetx"]["reason"]
    rows = {r["id"]: r for r in bp.health(0)}
    assert all(rows[pid]["state"] == "blocked" and rows[pid]["flag"] is None for pid in TRIED)


def test_doc_no_longer_says_every_flag_default_off():
    doc = bp.config()["_doc"]
    assert "every flag default off" not in doc and "2026-12-09" in doc and "Turn on all these" in doc
