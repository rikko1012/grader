"""Real board quote, member adapter and slip admission boundaries, without network."""
from datetime import timedelta

import pytest
import grade_every
import workspace_sports as ws
from sports import board_view, snapshots
from sports.model import astra, chance_cap
from sports.slips import pool
from sports.tests import slip_world as w


def test_cap_only_changes_conditional_chance():
    on = {"SPORTS_CHANCE_CAP": "1"}
    prior = dict(po=.072, pu=.008, pp=.92, v="pc-1:x", raw=[.06,.02,.92], calfb="test")
    capped = chance_cap.apply_to_view("nba", "steals", .06, .02, .92, prior, env=on)
    assert capped["pp"] == .92 and capped["po"] == pytest.approx(.068)
    assert capped["pu"] == pytest.approx(.012)
    assert capped["raw"] == prior["raw"] and capped["calfb"] == "test" and prior["po"] == .072
    assert chance_cap.apply_to_view("nba","blocks",.2,.1,.7,env=on) is None
    assert chance_cap.apply_to_view("nba","blocks",.9,.1,.7,env=on) is None
    assert chance_cap.apply_to_view("nba","blocks",float("nan"),.1,0,env=on) is None


def _quote(stat="points", platform="underdog"):
    o = w.offer(1, "H1", 1, stat=stat, platform=platform)
    q = snapshots.offer_view("offer:1", o, {"revision":1})
    m = {"k": f"{o.event_id}|p1|{stat}|full_game", "e": o.event_id,
         "pid": o.player_id, "n":"Sample Player", "st":stat, "cap":"research_only"}
    return o, q, m


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
def test_same_clock_controls_sports_web_and_pool(monkeypatch, platform):
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","1")
    o, q, m = _quote(platform=platform)
    at = w.NOW + timedelta(minutes=5)
    signal = dict(ln="over", gr="A", u=1)
    q.update(x=signal, forecast_id="fc1")
    compact = snapshots.compact_quote(q)
    assert compact["source_ttl"] == 600
    doc = {"fc":{"fc1":{"m":"sm-1","po":.7,"pu":.3,"pp":0,"mu":22}}}
    for age in (599, 600, 601, -1):
        clock = at + timedelta(seconds=age-600)
        now = clock.isoformat().replace("+00:00","Z")
        held = age < 0 or age >= 600
        x, code = board_view.price_age_hold("nba",signal,platform,w.OBS,now)
        assert (code == "price_old") == held
        row, due = ws.price_age_hub("nba", compact, clock)
        rec, _ = ws.record_of("nba",doc,m,row,{})
        assert rec["offer"]["expires_at"] == "2026-10-23T20:10:00Z"
        if held:
            assert x["wh"] and not rec["scout"]["grade"] and not rec["scout"]["units"]
        else:
            assert due == at.timestamp()
        why, _ = pool._early("offer:1",o,platform,{o.event_id:w.ev(1)}, {},clock,now)
        assert bool(why) == held
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","0")
    assert "source_ttl" not in snapshots.compact_quote(q)
    assert board_view.price_age_hold("nba",signal,platform,w.OBS,at.isoformat()) == (signal,None)


@pytest.mark.parametrize("units", ["0", "1"])
def test_existing_research_reaches_member_without_view_or_funding(monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL",units)
    monkeypatch.setenv("SCOUT_GRADE_EVERY","1")
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS","1")
    o, q, m = _quote("pra")
    row = dict(key=m["k"], event_id=o.event_id, player_id=o.player_id, quotes=[q],
               scope="full_game", stat="pra", capability="research_only")
    games = [dict(event_id=str(i), start_utc=f"2026-10-0{i}T00:00:00Z",
                  participation="played",values={"pra":20+i}) for i in (3,2,1)]
    view = board_view.player_rows([row],games)[m["k"]]
    astra.attach_research("nba",row,view,w.NOW)
    rec, _ = ws.record_of("nba",{},m,snapshots.compact_quote(q),{})
    assert rec["point_estimate"] == view["point"]
    assert rec["research_only"] and rec["slip_ok"] is False
    assert rec["scout"]["p_side"] is None and rec["scout"]["units"] == 0
    shown = grade_every.view(rec, now=w.NOW.timestamp())
    assert shown["scout"]["units"] == 0 and not shown["slip_ok"]
    why, _ = pool._early("offer:1",o,o.platform,{o.event_id:w.ev(1)}, {},w.NOW,w.NOW.isoformat())
    assert "not gradable" in why
    for bad in (dict(promotional=True),dict(scope="first_half"),dict(sides=[]),
                dict(forecast_id="x"),dict(x={"b":"av_out"}),dict(availability="closed")):
        other = dict(q, **bad)
        other.pop("astra_point",None)
        astra.attach_research("nba",dict(row,quotes=[other]),view,w.NOW)
        assert "astra_point" not in other



@pytest.mark.parametrize("cached",[True,False])
def test_forward_only_reads_current_confirmed_quotes(monkeypatch,cached):
    from types import SimpleNamespace
    from sports.model import forward
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","1")
    monkeypatch.setattr(forward,"now_utc",lambda: "2026-10-23T20:10:00Z")
    db = object()
    seen = {"expired":w.OBS, "renewed":"2026-10-23T20:09:00Z", "future":"2026-10-23T20:11:00Z"}
    o = w.offer(1,"H1",1)
    window = SimpleNamespace(db=db,league="nba",read=lambda *a:[(rid,o) for rid in seen],
                             times=lambda rid:(seen[rid],None)) if cached else None
    monkeypatch.setattr(snapshots,"_slate_offers",lambda *a:[(rid,o,{"last_seen_at":at}) for rid,at in seen.items()])
    def current():
        return [k for k,_ in forward._slate_offers(db,"nba",[o.event_id],window=window)]
    assert current() == ["renewed"]
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","0")
    assert current() == list(seen)
