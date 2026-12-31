"""A salary breakdown may describe real thresholds, never invent a market mean."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def examples():
    node = shutil.which("node")
    if not node:
        pytest.skip("Requires Node")
    script = r"""
    const assert = require('node:assert/strict'), D = require('./web/v3/desk-data.js'),
      M = require('./web/v3/dfs-market.js'), C = require('./web/v3/market-calc.js');
    assert.equal(globalThis.PGDfsMarket, M);
    const now = Date.parse('2030-02-01T00:00:00Z'), start = now + 3600000, result = {};
    const iso = n => new Date(n).toISOString();
    const rule = (family, opt = {}) => ({known:true, family, pickem:true, rule:'void:included', refund:true, ...opt});
    const cfg = {sport:'nba',now,maxAgeMs:1800000,fairMs:600000,maxVig:.10,books:{
      fanduel:rule('fanduel'),betrivers:rule('kambi'),unibet_au:rule('kambi',{compareOnly:true}),
      hardrockbet:rule('hardrockbet'), novig:rule('novig'), kalshi:rule('kalshi'), prizepicks:rule('prizepicks'),
      unknownfam:rule('unlisted'),unconfirmed:rule('other',{known:false}), nonrefund:rule('other',{refund:false}),
      reg:rule('other',{rule:'void:excluded'}), roster:rule('other',{rule:'active_roster:included'}),
      adjust:rule('other',{pickem:false})
    }};
    const side = price => ({price,offered:true});
    function row(line, p, book = 'fanduel', opt = {}) {
      const vig = opt.vig ?? 0, push = opt.push ?? 0;
      return {sport:'nba',state:{kind:'ok'},
        event:{id:'nba:espn:123', id_kind:'canonical',status:'scheduled',start_utc:iso(start),
          lock_utc:iso(start),teams:['SAS','CHA']},
        player:{id:'nba:player:espn:123',key:'nbaplayerespn123',team:'SAS',opponent:'CHA',name:'Test Guard',role:'PG'},
        market:{stat:'points',period:'full_game',stat_label:'Points',line_type:opt.variant||'standard'},
        offer:{line,platform:book,platform_label:book,offer_id:book + ':' + line,revision:'r1',seen_at:iso(now-(opt.age||100)),
          over:side(1/(p*(1+vig))),under:side(1/((1-p)*(1+vig)))},
        scout:{projection:opt.mean??12,side:'over',p_over:opt.over??.6*(1-push),p_under:opt.under??.4*(1-push),
          p_push:push,units:1,model_version:'test-v1'}};
    }
    const board = (records,c=cfg) => D.build({records},c);
    function view(data,c=cfg,at=now,profile=D.profiles(data)[0]) {
      const before=JSON.stringify([data,c,profile]),index=M.build(data,c);
      const value=index.forPlayer(profile,at);
      assert.equal(JSON.stringify([data,c,profile]),before);
      assert.deepEqual(index.forPlayer(profile,at),value);
      return value;
    }
    const priced = [row(9.5,.75,'fanduel',{vig:.06}),row(9.5,.39,'betrivers'),row(9.5,.51,'unibet_au')];
    const snapshot=board(priced);
    result.weights=view(snapshot)[0];
    const ref=C.consensus(snapshot.groups[0],cfg);
    result.reference={over:ref.over,under:ref.under,n:ref.n,until:ref.until};

    result.ladder=view(board([row(14.5,.08),row(7.5,.91),row(12.5,.40),row(9.5,.64),row(8.5,.8)]))[0];
    result.exact=view(board([row(30.5,.45),row(29.5,.52)]))[0];
    result.single=view(board([row(5.5,.62)]))[0];
    result.even=view(board([row(5.5,.50)]))[0];
    result.push=view(board([row(5,.6,'fanduel',{push:.2,over:.56,under:.24})]))[0];
    result.badPush=view(board([row(5.5,.4,'fanduel',{push:.2})]))[0];
    result.mixed=view(board([row(5,.55),row(5.5,.41)]))[0];
    result.noRefund=view(board([row(5,.45,'nonrefund')]));
    result.noRefundHalf=view(board([row(5.5,.45,'nonrefund')]));
    const underOnly=row(5.5,.46,'betrivers'), overOnly=row(5.5,.50);
    underOnly.offer.over.offered=false; overOnly.offer.under.offered=false;
    result.unpaired=view(board([underOnly,overOnly]));
    result.oneSource=view(board([row(5.5,.4,'betrivers'),row(5.5,.6,'unibet_au')]))[0];
    result.inverted=view(board([row(6.5,.52),row(5.5,.45)]))[0];
    result.masked=view(board([row(5.5,.50),row(5.5,.80,'betrivers'),row(6.5,.55),row(6.5,.25,'betrivers')]))[0];
    const other=['prizepicks','novig','kalshi','unknownfam','unconfirmed','notabook','reg','roster','adjust'];
    result.unknown=view(board(other.map(b=>row(5.5,.6,b))));
    for(const [id,opt] of Object.entries({underround:{vig:-.02},tooWide:{vig:.101},atExpiry:{age:600000},
      future:{age:-15},demon:{variant:'demon'},goblin:{variant:'goblin'}}))
      result[id]=view(board([row(5.5,.6,'fanduel',opt)]));
    result.grid=view(board([row(1.25,.65)]));
    result.negative=view(board([row(-.5,.65)]));
    const binary = row(2.5,.45);
    binary.market.stat='double_double';
    result.binary=view(board([binary]));
    const missing = board([row(5.5,.62)]);
    const stale = M.build(missing,cfg), profile = D.profiles(missing)[0];
    result.invalidTime=[null,0,now-1,now+599900,start].map(stamp=>stale.forPlayer(profile,stamp));
    result.notExpired=stale.forPlayer(profile,now+599899);
    const sameLine = board([row(5.5,.65,'fanduel',{age:599900}),row(5.5,.45,'betrivers')]),
      sameProfile = D.profiles(sameLine)[0], renew = M.build(sameLine,cfg);
    result.before=renew.forPlayer(sameProfile,now)[0];
    result.after=renew.forPlayer(sameProfile,now+100)[0];
    const locked=row(8.5,.60); locked.offer.lock_utc=iso(now+180);
    result.offerDeadline=view(board([locked]),cfg,now+180);
    const eventLocked=row(8.5,.60); eventLocked.event.lock_utc=iso(now+180);
    result.eventDeadline=view(board([eventLocked]),cfg,now+180);
    const pull=row(8.5,.60,'fanduel',{age:10}); pull.offer.withdrawn=true;
    result.withdrawn=view(board([row(8.5,.60),pull]));
    result.conflict=view(board([row(8.5,.60),row(8.5,.65)]));
    const pending={...cfg,receipts:{pending:true}};
    result.pending=view(board([row(5.5,.60)],pending),pending);

    // A roster ID is not interchangeable with a name. Verify exact
    // canonical joins even if several events share the same starting time.
    result.wrongProfile=[{event:'other'},{start:start+1},{pid:'another'},{player:'someone'},{name:'Test Guard Jr.'},
      {team:'CHA',opponent:'SAS'},{opponent:'MIL'},{ambiguous:true},{out:true},{sport:'nfl'}]
      .map(p=>stale.forPlayer({...profile,...p},now));
    result.alias=stale.forPlayer({...profile,team:'SA'},now);
    const secondary=row(7.5,.6),another=row(8.5,.6),reg=row(9.5,.6),combo=row(11.5,.6),provider=row(10.5,.6);
    secondary.event.id='nba:espn:224';
    another.player.id='nba:player:espn:456';
    reg.market.period='first_half';
    combo.market.stat='pp_combo_551';
    provider.event.id_kind='provider';
    result.foreign=view(board([row(5.5,.62),secondary,another,reg,combo,provider]),cfg,now,profile)[0];
    const changed=board([row(5.5,.62)]);
    changed.groups[0].quotes[0].row.player.id='nba:player:espn:456';
    result.corrupt=view(changed,cfg,now,profile);
    const refRow=row(5.5,.6), receipt={...cfg,receipts:{v:1,sport:'nba',groups:[
      {event:refRow.event.id,book:'hardrockbet',seen:now-5,rows:[
        [profile.pid,profile.player,'points','full_game',5.5,1.9,1.85,'main',start,now+1500]]}
    ]}};
    result.refreshed=view(board([refRow],receipt),receipt)[0];
    result.expiredReceipt=view(board([refRow],receipt),receipt,now+1500)[0];

    // Odds are independent of means. A model delta is an exact-line
    // conditional comparison only, never a substitute estimate.
    const primary = row(15.5,.62,'prizepicks',{age:1}), alt = row(16.5,.58,'fanduel',{variant:'alternate'});
    result.near=view(board([primary,alt,row(18.5,.49,'fanduel',{variant:'alternate'})]))[0];
    const exact=row(15.5,.54);
    primary.scout.donor_until=iso(now+200);
    const bound=board([primary,exact]), model=D.profiles(bound)[0];
    result.modelBefore=view(bound,cfg,now,model)[0];
    result.modelAfter=view(bound,cfg,now+200,model)[0];
    result.conflictingPid=view(bound,cfg,now,{...model,sourcePid:'nba:prizepicks:123'})[0];
    result.modelOther=view(board([row(15.5,.54,'fanduel',{mean:98,over:.32,under:.68})]))[0];
    result.badCfg=[{sport:'nfl'},{books:null},{fairMs:0},{maxVig:3},{maxVig:NaN}]
      .map(c=>M.build(missing,{...cfg,...c}).forPlayer(profile,now));
    console.log(JSON.stringify(result));
    """
    proc = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, timeout=45, text=True, encoding="utf8")
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_consensus_and_lineage(examples):
    a = examples["weights"]["nearest"]
    for key, value in examples["reference"].items():
        assert a[key] == pytest.approx(value)
    assert a["n"] == 2
    assert a["over"] == pytest.approx(.60)
    assert a["over"] + a["under"] == pytest.approx(1)
    sources = {q["book"]: q for q in a["sources"]}
    assert sources["fanduel"]["weight"] == .5
    assert sources["unibet_au"]["weight"] == sources["betrivers"]["weight"] == .25
    assert sources["unibet_au"]["compareOnly"]
    assert sources["fanduel"]["vig"] == pytest.approx(.06)
    assert sources["fanduel"]["priceOver"] == pytest.approx(1 / (.75 * 1.06))
    assert examples["oneSource"]["nearest"]["n"] == 1


def test_discrete_identification(examples):
    r = examples["ladder"]
    assert r["coherent"]
    assert r["q10"] == {"lo": 8, "hi": 8}
    assert r["median"] == {"lo": 10, "hi": 12}
    assert r["q90"] == {"lo": 13, "hi": 14}
    assert examples["exact"]["median"] == {"lo": 30, "hi": 30}
    assert examples["single"]["median"] == {"lo": 6, "hi": None}
    assert examples["even"]["median"] == {"lo": None, "hi": 5}
    assert {"mean", "points", "projection", "stake", "edge"}.isdisjoint(r)


def test_whole_line_refunds_are_conditional(examples):
    row = examples["push"]
    assert row["nearest"]["conditional"] is True
    assert row["comparison"]["modelOver"] == pytest.approx(.7)
    assert row["comparison"]["marketOver"] == pytest.approx(.6)
    assert row["comparison"]["delta"] == pytest.approx(.1)
    assert row["median"] == {"lo": None, "hi": None}
    assert examples["mixed"]["median"] == {"lo": None, "hi": 5}
    assert examples["badPush"]["comparison"] is None
    assert examples["noRefundHalf"][0]["nearest"]["conditional"] is False


@pytest.mark.parametrize("key", ["inverted", "masked"])
def test_incoherence_even_when_average_looks_ordered(examples, key):
    r = examples[key]
    assert not r["coherent"] and len(r["anchors"]) == 2 and r["comparison"] is None
    for k in ("median", "q10", "q90"):
        assert r[k] == {"lo": None, "hi": None}


@pytest.mark.parametrize("key", [
    "noRefund", "unpaired", "unknown", "underround", "tooWide", "atExpiry", "future", "demon", "goblin",
    "grid", "negative", "binary", "offerDeadline", "eventDeadline", "withdrawn", "conflict", "pending", "corrupt",
])
def test_do_not_value_invalidated_or_unsupported_quotes(examples, key):
    assert examples[key] == []


def test_exact_identity_and_clock(examples):
    for key in ("wrongProfile", "badCfg", "invalidTime"):
        assert all(v == [] for v in examples[key])
    assert len(examples["alias"]) == len(examples["notExpired"]) == 1
    assert [a["line"] for a in examples["foreign"]["anchors"]] == [5.5]


def test_age_rechecks_reweight_sources(examples):
    assert examples["before"]["nearest"]["n"] == 2
    assert examples["after"]["nearest"]["n"] == 1
    assert examples["after"]["nearest"]["over"] == pytest.approx(.45)
    assert examples["refreshed"]["nearest"]["n"] == 2
    assert examples["expiredReceipt"]["nearest"]["n"] == 1


def test_model_never_fills_missing_market_evidence(examples):
    assert examples["near"]["nearest"]["line"] == 16.5
    assert examples["near"]["comparison"] is None
    before = examples["modelBefore"]
    assert before["comparison"]["delta"] == pytest.approx(.06)
    assert before["until"] < before["nearest"]["until"]
    assert examples["modelAfter"]["comparison"] is None
    assert examples["conflictingPid"]["comparison"] is None
    assert examples["modelOther"]["comparison"]["delta"] == pytest.approx(-.22)
    assert examples["modelOther"]["anchors"] == before["anchors"]
