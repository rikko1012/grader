"""A phone's card prefetch, research and held lines share the real player.js loader."""
import pytest

from tests.test_team_retry_1226 import ENGINE, PLAYER, QUEUE, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

WARM = ENGINE + QUEUE + """
const ahead=({""" + cut(PLAYER, "    odds: function (sport)", "    /* CS2: the card's two club marks") + """
}).odds;
const nativeFetch=async()=>({ok:false}),cardsOn=()=>false,hmUrlOf=()=>null;
""" + cut(PLAYER, "  if (typeof nativeFetch === 'function') {", "  /* ---------------------------------------------------------------- HLTV per-map") + """
opened='';
const release=new Map(), asked=()=>calls.map(c=>c[0]);
reply=s=>new Promise(resolve=>release.set(s,resolve));
const finish=async s=>{release.get(s)(answer(s));await flush();};
"""


def test_phone_and_research_do_not_race_different_slates(tmp_path):
    run(WARM + """
(async()=>{
  const sports=['cs2','nba','nfl','soccer','lol','tennis'];
  [...sports,'dota','cod','nhl','cbb','cfb','mlb','wnba','valorant'].forEach(ahead);
  request(oddsPath('nba'),55000);request(oddsPath('tennis'),55000);
  // A line read is also triggered by taking a held card from a batch.
  for (const sp of sports) await window.fetch('/api/upgrade/line?sport='+sp+'&book=b&id=r');
  assert.deepEqual(asked(),['cs2']);
  for (let i=0;i<sports.length;i++){
    assert.deepEqual(asked(),sports.slice(0,i+1));
    await finish(sports[i]);
  }
  assert.deepEqual(asked(),sports);
  assert.equal(cache.get(oddsPath('nba')).data.sport,'nba');
  assert.equal(cache.get(oddsPath('tennis')).data.sport,'tennis');
  assert.equal(pending.size,0);
  sports.forEach(ahead);assert.deepEqual(asked(),sports);
})();
""", tmp_path)


def test_tapped_card_overtakes_the_wait_and_joins_queued_readers(tmp_path):
    run(WARM + """
(async()=>{
  ['cs2','soccer','nba','lol','nfl'].forEach(ahead);
  request(oddsPath('nba'),55000);
  opened='nba';toLoad('nba');toLoad('nba');
  assert.deepEqual(asked(),['cs2','nba']);
  opened='nfl';toLoad('nfl');
  assert.deepEqual(asked(),['cs2','nba']);
  await finish('nba');
  assert.deepEqual(asked(),['cs2','nba','nfl']);
  assert.equal(cache.get(oddsPath('nba')).data.sport,'nba');
  await finish('nfl');
  assert.equal(calls.length,3);
  await finish('cs2');await finish('soccer');await finish('lol');
  assert.deepEqual(asked(),['cs2','nba','nfl','soccer','lol']);
  assert.ok(teamOdds(row));
  await step(8000);assert.equal(teamOdds(row),null);
})();
""", tmp_path)


@pytest.mark.parametrize("change", [False, True], ids=["session-ended", "account-changed"])
def test_hidden_queued_and_late_calls_are_cleared_on_session_end(tmp_path, change):
    stop = cut(UP, "      SESSION.changed = true;", "      window.scoutCardsReady = false;") if change else "events['scout:session-ended']();"
    run(WARM + """
(async()=>{
  ['cs2','soccer','nba'].forEach(ahead);
  request(oddsPath('nba'),55000);
  document.hidden=true;await finish('cs2');assert.deepEqual(asked(),['cs2']);
  document.hidden=false;events.visibilitychange();
  assert.deepEqual(asked(),['cs2','soccer']);
  const SESSION={};
  document.dispatchEvent=e=>events[e.type](e);
  """ + stop + """
  assert.equal(V.teamPrices.paused(),true);
  await flush();
  assert.equal(pending.size,0);
  await finish('soccer');
  events.pageshow({persisted:true});events.online();await flush();
  assert.deepEqual(asked(),['cs2','soccer']);
  assert.equal(cache.has(oddsPath('nba')),false);
  assert.equal(V.teamPrices.get('soccer'),undefined);
})();
""", tmp_path)


def test_busy_queued_reader_uses_the_server_retry_time(tmp_path):
    run(WARM + """
(async()=>{
  ahead('cs2');request(oddsPath('nba'),55000);ahead('nfl');
  await finish('cs2');
  assert.deepEqual(asked(),['cs2','nba']);
  release.get('nba')(busy(17000));await flush();
  assert.equal(cache.get(oddsPath('nba')).error,true);
  assert.deepEqual(asked(),['cs2','nba','nfl']);
  await finish('nfl');opened='nba';toLoad('nba');await step(16999);
  assert.equal(calls.length,3);
  await step(1);
  assert.deepEqual(asked(),['cs2','nba','nfl','nba']);
  await finish('nba');assert.ok(teamOdds(row));
})();
""", tmp_path)
