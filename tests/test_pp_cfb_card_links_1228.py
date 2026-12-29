"""Synthetic CFB fixtures. No network, customer records or historical IDs."""
from copy import deepcopy
from unittest.mock import patch

import workspace_newsports as ns


SEEN = "2026-01-01T10:00:00+00:00"
NOW = ns._ts(SEEN)
EVENT = "cfb:espn:1"
PLAYER = "cfb:espn:2"


def _entry(alt=False):
    offer = dict(sport="cfb", platform="prizepicks", event_id="cfb:prizepicks:3", player_id="cfb:prizepicks:4",
                 offer_id="6" if alt else "5", start="2026-01-01T14:00:00+00:00", observed_at=SEEN,
                 variant="goblin" if alt else "standard", stat="rec" if alt else "rec_yds", scope="full_game",
                 revision="a"*64, line=2.5, player="Fixture Player", team="ABC", opponent="XYZ",
                 teams=["ABC","XYZ"], label="Receiving")
    link = dict(event_id=EVENT)
    if alt:
        link["player_id"] = PLAYER
    pid = PLAYER if alt else offer["player_id"]
    row = dict(offer=offer, no_forecast="stat_not_graded", quote=dict(expires_at="2026-01-01T10:03:00+00:00"),
               link=link, research_log=dict(player_id=PLAYER, event_id=EVENT, stat=offer["stat"], scope="full_game"))
    rec = dict(event=dict(id=EVENT, start_utc=offer["start"]), history=dict(l5=dict(n=5)), slip_ok=False,
               price_ladder_only=alt, player=dict(name=offer["player"], team="ABC", opponent="XYZ", key=pid, id=pid))
    return dict(offer=offer, row=row, rec=rec)


def _pair(entries, now=NOW):
    index = {("prizepicks", str(i)): row for i, row in enumerate(entries)}
    with patch.object(ns.prices, "enabled", return_value=True):
        ns._cfb_card_pairs(index, dict(state="ok", at=SEEN), now)


def test_same_provider_and_two_canonical_receipts_only_change_card_hints():
    entries = [_entry(), _entry(True)]
    orig = deepcopy(entries)
    _pair(entries)
    a, b = [entry["rec"].pop("pp_card_pair") for entry in entries]
    assert a[0] == b[0] and a[1] == PLAYER and b[1] == "cfb:prizepicks:4"
    assert a[2] == b[2] == int(1000*(NOW+180))
    assert entries == orig


def test_no_name_fallback_or_ambiguous_identity():
    for path, value in [
        (("offer", "event_id"), "cfb:prizepicks:7"), (("offer", "player_id"), "cfb:prizepicks:9"),
        (("offer", "team"), "DEF"), (("offer", "start"), "2026-01-01T14:01:00+00:00"),
        (("row","research_log","player_id"), "cfb:espn:12"), (("row","research_log","event_id"), "cfb:espn:11"),
        (("row","research_log","scope"), "first_half"), (("row","research_log"), None),
        (("row","link","player_id"), "cfb:espn:12"), (("rec","slip_ok"), True),
        (("offer","observed_at"), "2026-01-01T09:59:59+00:00")
    ]:
        entries = [_entry(), _entry(True)]
        node = entries[1]
        for field in path[:-1]:
            node = node[field]
        node[path[-1]] = value
        _pair(entries)
        assert all("pp_card_pair" not in ent["rec"] for ent in entries), path


def test_second_provider_id_veto_and_expiry():
    entries = [_entry(), _entry(True), _entry(True)]
    entries[2]["offer"].update(player_id="cfb:prizepicks:888",offer_id="8")
    _pair(entries)
    assert all("pp_card_pair" not in ent["rec"] for ent in entries)
    _pair(entries[:2], NOW+180)
    assert all("pp_card_pair" not in ent["rec"] for ent in entries)



def test_card_proof_does_not_change_identity_and_expires():
    import shutil
    import subprocess
    from pathlib import Path
    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the JS player proof")
    src = (Path(__file__).resolve().parents[1]/"web"/"v3"/"player.js").read_text(encoding="utf-8")
    excerpt = src[src.index("  function lineEnd(r, now)"):src.index("  function sameQuote(a,b)")]
    assert "function pairedCard" in excerpt
    test = """
const assert=require('node:assert/strict'), num=Number.isFinite;
const t=Date.parse('2026-01-01T10:00:00Z');
function entry(alt){
  const id=alt?'cfb:espn:2':'cfb:prizepicks:4';
  return {sport:'cfb', player:{name:'Test',id,key:id,team:'ABC',opponent:'XYZ'},
    event:{id:'cfb:espn:1',start_utc:'2026-01-01T14:00:00Z'},
    market:{stat:alt?'rec':'rec_yds',period:'full_game',line_type:alt?'demon':'standard'},
    state:{kind:'ok'},view_only:true,research_only:true,price_ladder_only:alt,slip_ok:false,
    offer:{platform:'prizepicks',line:2.5,offer_id:alt?'a':'b',revision:'r',over:{offered:true},
           seen_at:new Date(t).toISOString(),expires_at:new Date(t+180000).toISOString()},
    pp_card_pair:['a'.repeat(32),alt?'cfb:prizepicks:4':'cfb:espn:2',t+30000]};
}
const a=entry(false), b=entry(true);
assert(!samePlayer(a,b));
assert(pairedCard(a,b,t)&&pairedCard(b,a,t));
assert(!pairedCard(a,b,t+30000));
for(const change of [q=>q.pp_card_pair[0]='b'.repeat(32),q=>q.pp_card_pair[1]='cfb:prizepicks:5',
    q=>q.player.id='cfb:espn:3',q=>q.player.key='cfb:espn:3',q=>q.offer.open=false,
    q=>q.slip_ok=true,q=>q.offer.platform='underdog',q=>q.event.id='cfb:espn:9',
    q=>q.event.start_utc='2026-01-01T14:01:00Z',q=>q.player.team='DET',q=>q.player.opponent='AAA',
    q=>q.event.lock_utc=new Date(t).toISOString(),q=>q.offer.seen_at=new Date(t-1).toISOString()]){
  const c=entry(true);change(c);assert(!pairedCard(a,c,t));
}
"""
    subprocess.run([node, "-"], input=excerpt+test, text=True, encoding="utf-8", check=True)
