"""Real sharp-vs-model comparisons must never train on their own event or modify grades."""
import copy
import json
import sqlite3
from types import SimpleNamespace as Obj

import pytest

from sports.contracts import SideQuote
from sports.model import fwdrec
from sports.model import market_rivals as m

AT = "2026-12-15T10:00:00Z"
KICK = "2026-12-15T14:00:00Z"


def quote(book="underdog", **kw):
    data = dict(event_id="e0", player_id="p0", offer_id=book+"-a", league="nba", platform=book,
                stat="pts", line=25.5, scope="full_game", promotional=False, availability="open",
                rule_version=book+"-1", variant="balanced" if book=="underdog" else "main",
                sides=(SideQuote("over", True, "decimal", 1.91), SideQuote("under", True, "decimal", 1.91)),
                source_updated_at=None, observed_at=AT, known_at=AT, listed_start_utc=KICK, listed_time_kind="start")
    return Obj(**dict(data, **kw))


def pack(q, seen=None, updated=None):
    return (q.offer_id, q, seen, updated)


def base(**kw):
    return Obj(**dict(dict(model_version="sm-1", reason_codes=("statistical_only",), calibration_version="cal1"), **kw))


def row():
    return dict(version="sm1:abc",stat="pts",sport="nba", period="full_game",platform="underdog",variant="balanced",
                line=25.5,event="e0",player="p0",environment="production",first_observation=True,
                baseline=27.1,raw_baseline_over=0.58,issued=AT,start=KICK,baseline_at=AT,forecast_at=AT,
                baseline_forecast_id="f0",known=AT,offer_record_id="r0")


def trial(con, more=None):
    p = Obj(con=con,PREFIX="nmr1",forecast_at=AT,c={})
    return m.begin(p, {("e0","p0","pts"):[pack(quote("fanduel")),pack(quote("betrivers"))] + (more or [])})


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("SPORTS_MARKET_RIVALS","1")
    con = sqlite3.connect(":memory:")
    con.executescript(fwdrec.schema("nmr1"))
    con.executescript(fwdrec.SETTLE_SCHEMA)
    yield con
    con.close()


def test_unfitted_shows_fair_and_stats_only(db):
    t, r = trial(db), row()
    t.attach(r, quote(), base())
    data = r.pop("rivals")
    assert r == row()
    assert data["reason"] is None and data["estimates"] == {"statistical":.58,"market":.5}
    assert data["unavailable"]["market_residual"] == data["unavailable"]["hybrid"] == "warmup"
    assert data["prior"]["hybrid"] == [0,0]
    assert data["protocol"] == m._sha(json.loads(m.FILE.read_bytes()))
    assert t.stats["consensus"] == 1


@pytest.mark.parametrize("change", [dict(player_id="other"),dict(stat="ast"),dict(scope="first_half"),
    dict(event_id="other"),dict(line=26.5),dict(promotional=True),dict(availability="removed"),
    dict(variant="alternate"),dict(source_updated_at="2026-12-15T09:30:00Z"),
    dict(observed_at="2026-12-15T10:00:01Z"),dict(known_at="2026-12-15T10:00:01Z"),
    dict(rule_version=""),dict(listed_start_utc=AT),dict(sides=(SideQuote("over",True,"decimal",1.8),))])
def test_bad_terms_do_not_count_as_consensus(change):
    a = pack(quote("fanduel",**change))
    b = pack(quote("betrivers"))
    ref,*_ = m.quote_bundle(quote(), [a,b], AT,KICK)
    assert ref.p is None and ref.reason=="one_independent_price"


def test_same_family_undocumented_sitout_and_provider_age():
    old = "2026-12-15T09:25:00Z"
    for a in [pack(quote("bovada")),pack(quote("betrivers")),pack(quote("oddsapi:betrivers")),
              pack(quote("fanduel",observed_at=old,known_at=old,source_updated_at=old),AT),
              pack(quote("fanduel",observed_at=old,known_at=old),AT,old)]:
        ref,*_ = m.quote_bundle(quote(),[a,pack(quote("betrivers"))],AT,KICK)
        assert ref.p is None
    good = pack(quote("fanduel",observed_at=old,known_at=old,source_updated_at=old),AT,AT)
    ref,*_ = m.quote_bundle(quote(), [good,pack(quote("betrivers"))],AT,KICK)
    assert ref.p==.5


def test_no_second_market_blend_off_switch_or_late_forecast(db,monkeypatch):
    for o,z,mod in [(quote(),base(reason_codes=("statistical_only","pmf_cap:0.9")),{}),
                    (quote(),base(model_version="mi-1"),{}),(quote(),base(reason_codes=("market_only",)),{}),
                    (quote(),base(),dict(first_observation=False)),(quote(variant="ladder_rung"),base(),{}),
                    (quote(sides=(SideQuote("over",True),)),base(),{}),(quote(),base(),dict(issued=KICK))]:
        r = dict(row(),**mod)
        trial(db).attach(r,o,z)
        assert "rivals" not in r
    monkeypatch.setenv("SPORTS_MARKET_RIVALS","0")
    assert trial(db) is None


def completed(db,n=65):
    t,r = trial(db),row()
    t.attach(r,quote(),base())
    for i in range(n):
        x=copy.deepcopy(r)
        x.update(event="game"+str(i//3),player="p"+str(i),offer_record_id=str(i),baseline_forecast_id="f"+str(i),
                 raw_baseline_over=.51+(i%3)*.04)
        a=dict({k:x[k]for k in ("event","player","stat","line","version","baseline_forecast_id","issued")},
               status="played",actual=28 if i%4!=0 else 23,available="2026-12-15T16:30:00Z",sealed=AT,
               timing_unresolved=False,scheduled_start_changed=False)
        yield x,a


def test_no_same_day_future_or_tampered_outcome(db):
    x,a=next(completed(db,1))
    settled="2026-12-15T17:00:00Z"
    tomorrow=m._at("2026-12-16T00:00:00Z")
    assert m._previous(x,a,settled,tomorrow)
    assert not m._previous(x,a,settled,m._at(settled))
    for bad in [dict(scheduled_start_changed=True),dict(timing_unresolved=True),dict(status="void"),
                dict(actual=25.5),dict(sealed=KICK),dict(available=AT),dict(player="other"),dict(version="other")]:
        assert not m._previous(x,dict(a,**bad),settled,tomorrow)
    x["rivals"]["prices"][0][2]=.65
    assert not m._previous(x,a,settled,tomorrow)


def test_only_earlier_day_and_current_control_train_all_rivals(db):
    for i,(x,a) in enumerate(completed(db)):
        db.execute("INSERT INTO nmr1_rows(row_id,batch_id,seq,row_json) VALUES(?,?,?,?)",
                   (str(i),"one",i,json.dumps(x)))
        db.execute("INSERT INTO fwd_results VALUES(?,?,?,?,?,?,?,?)",
                   ("nmr1",str(i),x["event"],x["stat"],"2026-12-15T17:00:00Z","played",0,json.dumps(a)))
    assert not m._history(db,"nmr1","2026-12-15T00:00:00Z")
    t = trial(db)
    t.day = "2026-12-16T00:00:00Z"
    r = row()
    now="2026-12-16T01:00:00Z"
    nextgame="2026-12-16T03:00:00Z"
    r.update(forecast_at=now,issued=now,start=nextgame,baseline_at=now)
    same=dict(observed_at=now,known_at=now,listed_start_utc=nextgame)
    t.quotes[("e0","p0","pts")]=[pack(quote(k,**same)) for k in ("fanduel","betrivers")]
    t.attach(r,quote(**same),base())
    d=r["rivals"]
    assert d["prior"]["hybrid"]==[65,22]
    assert set(d["estimates"]) == {"statistical","market","hybrid","market_residual","calibrated","line_residual","empirical_line"}
    assert all(0<=p<=1 for p in d["estimates"].values())
    earlier=dict(r,version="sm1:different")
    earlier.pop("rivals")
    t.attach(earlier,quote(**same),base())
    assert earlier["rivals"]["unavailable"]["hybrid"]=="warmup"
