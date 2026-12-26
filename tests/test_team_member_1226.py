"""The optional team display header checks consistency only. A valid cookie remains essential."""
from pathlib import Path
import pytest
import team_odds

from tests.test_research_account import env, get, handle  # noqa: F401
from tests.test_page_restart_1223 import cut, run, NODE


def test_display_header_cannot_authorize_or_cross_an_account_change(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    calls = []

    def local(srv, sport, *args):
        calls.append(sport)
        return 200, b'{"sport":"cs2","events":{}}'
    monkeypatch.setattr(team_odds, "shared", local)
    route = "team-odds?sport=cs2"
    owner = handle(env, "one")
    headers = {"X-Upgrade-Member": owner}
    assert get(env, route, user="one", headers=headers)[0] == 200
    assert get(env, route, user="two", headers=headers) == (409, {"error": "account_changed"})
    assert get(env, route, user=None, headers=headers)[0] != 200
    assert calls == ["cs2"]
    assert get(env, route, user="two")[0] == 200
    assert calls == ["cs2", "cs2"]


@pytest.mark.skipif(NODE is None, reason="node is needed")
def test_only_the_passive_display_get_sends_the_header(tmp_path):
    src=(Path(__file__).resolve().parents[1]/"web/upgrade.js").read_text(encoding="utf8")
    run("""
const SESSION={}, TOKEN='', API='', R={me:{member:'same-user'}};
const noteServerTime=()=>{}, serverNow=Date.now, received=[];
const fetch=async (path,opts)=>{
  received.push([path,opts.headers['X-Upgrade-Member'],opts.redirect]);
  return {ok:true,headers:{get:()=>null},json:async()=>({sport:'cs2',events:{}})};
};
""" + cut(src, "  async function apiOnce(", "  /* board-first-1222: the first read of the account") + """
(async()=>{
  const path='team-odds?sport=cs2';
  await apiOnce(path,undefined,false,true);
  await apiOnce(path);
  await apiOnce('market-edge?sport=cs2');
  assert.deepEqual(received,[[path,'same-user','error'],[path,undefined,undefined],
    ['market-edge?sport=cs2',undefined,undefined]]);
})();
""", tmp_path)
