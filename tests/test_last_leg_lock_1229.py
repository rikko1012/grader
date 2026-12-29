"""A second RPC or link calculation can cross the first leg's provider clock."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

import workspace_api as api
import workspace_listings as wl
import workspace_sports as ws
from tests.test_confirmed_multiplier_1229 import fixture


def local_checks(monkeypatch):
    monkeypatch.setattr(api, "store", lambda: SimpleNamespace(tracked_for=lambda *a: []))
    monkeypatch.setattr(api, "_gate", lambda *a: {})


@pytest.mark.parametrize("league", ["nba", "nfl"])
@pytest.mark.parametrize("delay", [1, 2, 3])
@pytest.mark.parametrize("canonical_only", [False, True])
@pytest.mark.parametrize("explicit_replay_clock", [False, True])
def test_later_underdog_check_cannot_extend_the_first_native_lock(monkeypatch, league, delay, canonical_only, explicit_replay_clock):
    p = fixture(monkeypatch, league)
    local_checks(monkeypatch)
    clock = [p.now]
    monkeypatch.setattr(ws.time, "time", lambda: clock[0])
    monkeypatch.setattr(p.srv, "PP_OPEN_LINK", True, raising=False)
    monkeypatch.setattr(p.srv, "pplink", SimpleNamespace(UD_HOME="test"), raising=False)
    second = ws.row_id_of(p.book, "ud:offer2")
    row = dict(p.x, rid=second, r="ud:offer2", oid="offer2", e=f"{league}:espn:2",
               team="DEN", name="Player 2", pkey="player2", ud="second")
    row["rev"] = ws.offer_rev(dict(p.quote, r=row["r"]))
    other = json.loads(row["rec"])
    other["offer"].update(offer_id=second, revision=row["rev"])
    other["event"]["id"] = row["e"]
    other["player"].update(key=row["pkey"], name=row["name"], team=row["team"])
    row["rec"] = json.dumps(other).encode()
    p.snap["index"][p.book, second] = row
    p.x["ud"] = "first"
    early = wl._iso(p.now + 2)
    p.old["event"]["lock_utc"] = p.old["offer"]["expires_at"] = early
    if canonical_only:
        assert "lock_utc" not in p.x
        p.x["start"] = p.old["event"]["start_utc"] = early
    else:
        p.x["lock_utc"] = early
    p.x["rec"] = json.dumps(p.old).encode()
    legs = [dict(p.leg, id="first"), dict(p.leg, id="second", row_id=second, rev=row["rev"])]
    checked = []

    def verify(srv, lg, x, side):
        checked.append(x["rid"])
        if x["rid"] == second:
            clock[0] += delay
        return {"ok": True}

    monkeypatch.setattr(ws, "live_check", verify)
    when = datetime.fromtimestamp(p.now, timezone.utc) if explicit_replay_clock else None
    result = api.run_check(p.srv, "member", legs, {}, now=when)
    assert checked == [p.x["rid"], second]
    entry = result["entries"][p.book]
    assert result["legs"]["second"]["ok"] and entry["rule_ok"]
    if delay < 2:
        assert result["legs"]["first"]["ok"] and entry["trackable"]
        assert entry["open"]["legs"] == ["first", "second"]
    else:
        assert not result["legs"]["first"]["ok"]
        assert [issue["code"] for issue in result["legs"]["first"]["problems"]] == ["locked"]
        assert result["fails"] == [1, 0, 0, 0, 0]
        assert not entry["trackable"] and not entry["ok"]
        assert "open" not in entry and not entry["ev"]["available"]


@pytest.mark.parametrize("sport", api.SLIP_SPORTS + api.NEW_SPORTS)
@pytest.mark.parametrize("during", ["next_leg", "other_link"])
@pytest.mark.parametrize("source", ["lock_utc", "start_utc", "expires_at"])
def test_only_affected_entry_expires_in_mixed_draft(monkeypatch, during, source, sport):
    local_checks(monkeypatch)
    monkeypatch.setattr(api, "snapshot", lambda *_: {"at": t})
    t = 1_800_000_000
    clock = [t]
    monkeypatch.setattr(api.time, "time", lambda: clock[0])
    legs = [dict(id=str(i), book=book, sport="nba", side="over", line=8.5, row_id=str(i))
            for i, book in enumerate(("prizepicks", "prizepicks", "underdog", "underdog"))]
    legs[0]["sport"] = sport
    calls = []

    def check(srv, leg, *args, **kwargs):
        if leg["id"] == "2" and during == "next_leg":
            clock[0] += 2
        current = dict(start_utc=wl._iso(t + 1800), lock_utc=wl._iso(t + 1800))
        offer = {}
        if leg["id"] == "0":
            (offer if source == "expires_at" else current)[source] = wl._iso(t + 2)
        return dict(ok=True, problems=[], current=current, _every={}, _x={"offer": offer},
                    _rule=dict(sport=leg["sport"], book=leg["book"], team="T"+leg["id"],
                               nick="N"+leg["id"], side="over", event=leg["id"]), _ev={})

    def link(srv, platform, *args):
        calls.append(platform)
        if platform == "underdog" and during == "other_link":
            clock[0] += 2
        return {"url": platform}

    monkeypatch.setattr(api, "_check_one", check)
    monkeypatch.setattr(api, "_open_link", link)
    monkeypatch.setattr(api, "slip_header_v2_on", lambda *_: True)
    monkeypatch.setattr(api, "_slip_header_v2", lambda *a: {"status": "old"})
    monkeypatch.setattr(api.rules, "ev_status", lambda *a: {"available": False})
    result = api.run_check(None, "member", legs, {}, datetime.fromtimestamp(t, timezone.utc), automated={"0"})
    pp, ud = (result["entries"][key] for key in ("prizepicks", "underdog"))
    assert not pp["trackable"] and not pp["ok"] and pp["rule_ok"]
    assert "open" not in pp and "slip_header" not in pp and not pp["ev"]["available"]
    assert not result["legs"]["0"]["ok"]
    assert sum(result["fails"]) == 1 and all(result["legs"][i]["ok"] for i in ("1", "2", "3"))
    assert ud["trackable"] and ud["open"]["url"] == "underdog" and ud["slip_header"]
    assert ("prizepicks" in calls) == (during == "other_link")


@pytest.mark.parametrize("sport", api.SLIP_SPORTS + api.NEW_SPORTS)
@pytest.mark.parametrize("raw", [True, False])
def test_successful_check_cannot_stay_fresh_past_server_deadline(monkeypatch, sport, raw):
    local_checks(monkeypatch)
    t = 1_800_000_000
    monkeypatch.setattr(api, "snapshot", lambda *_: {"at": t})
    monkeypatch.setattr(api.time, "time", lambda: t)
    legs = [dict(id=str(i), book="prizepicks", sport=sport, side="over", line=6.5, row_id=str(i),
                 start_utc=wl._iso(t - 100)) for i in (1, 2)]  # Untrusted draft clocks are ignored.

    def check(srv, leg, *args, **kwargs):
        current = dict(start_utc=wl._iso(t+500), lock_utc=wl._iso(t+70))
        event = {"start_utc":wl._iso(t+500)}
        row = {"event":event,"offer":{"expires_at":wl._iso(t+45)}}
        if raw and sport == 'cs2':
            extra = {"_x":{"start":current["start_utc"], "match_start":wl._iso(t+45)}}
        elif raw:
            extra = {"_x":{"rec":json.dumps(row).encode()}}
        else:
            extra = {"_every":{}, "_x":row}
        return dict(ok=True, problems=[], current=current, **extra,
                    _rule=dict(sport=sport, book=leg["book"], team="T"+leg["id"],
                               nick="N"+leg["id"], side="over", event=leg["id"]), _ev={})

    monkeypatch.setattr(api, "_check_one", check)
    monkeypatch.setattr(api, "_open_link", lambda *args: {"url":"ok"})
    monkeypatch.setattr(api, "slip_header_v2_on", lambda *_: False)
    monkeypatch.setattr(api.rules, "ev_status", lambda *a: {"available":False})
    checked = api.run_check(None, "member", legs, {}, datetime.fromtimestamp(t, timezone.utc))
    assert checked['entries']['prizepicks']['ok'] and checked['ttl_s'] == 45
