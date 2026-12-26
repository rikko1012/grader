"""The same future lock cannot keep a cancelled fixture or expired quote in the member tools."""
from pathlib import Path
import json
import subprocess
import time
from types import SimpleNamespace

import pytest
import background_turn
import server
import workspace_api as api
import workspace_books as books
import workspace_ev as ev
import workspace_market_edge as edge
from tests.test_web_headroom_1226 import limits  # noqa: F401


def test_low_room_defers_only_new_ev_computation_and_allows_a_clean_retry(limits, monkeypatch):
    monkeypatch.setattr(background_turn, 'COLD_WAIT_S', 0)
    monkeypatch.setattr(server, "FAIL_KEEP", 0)
    calls = []
    key = ("ws_pickem_ev", "weights", "nba")
    fetch = lambda: (calls.append(1) or (200, b'real'))
    assert server.shared(key, fetch, ttl=30) == (200, b'real')
    limits["container_anon_mb"] = 3990
    assert server.shared(key, fetch, ttl=30) == (200, b'real')
    assert server.shared(key+('other',), fetch, ttl=30)[0] == 503
    assert calls == [1]
    assert not server._INFLIGHT
    limits["container_anon_mb"] = 1800
    assert server.shared(key+('other',), fetch, ttl=30) == (200, b'real')
    assert calls == [1,1]


@pytest.mark.parametrize("body,expected", [(b'{"error":"temporarily_busy"}','busy'),(b'{}','pickem_ev_unavailable')])
def test_only_memory_deferral_invites_read_only_retry(limits, monkeypatch, body, expected):
    h = SimpleNamespace(send=lambda st,doc:(st,doc))
    monkeypatch.setattr(api,"access",lambda *a:{"nba":True})
    monkeypatch.setattr(ev,"enabled",lambda:True)
    monkeypatch.setattr(ev,"shared",lambda *a:(503,body))
    assert api.get_pickem_ev(h,server,{},None,None,None)==(503,{"error":expected})


def test_early_close_clock_and_status_apply_to_both_board_and_edge(limits):
    now = int(time.time())
    future = books._iso(now+360)
    past = books._iso(now-1)
    cases = [({},False), ({"locked":True},True), ({"started":True},True), ({"lock_utc":past},True),
             ({"start_utc":past},True), ({"start_utc":"bad"},True), ({"lock_utc":"bad"},True)]
    cases += [({"status":s},s not in ("scheduled","pregame","upcoming",None))
              for s in ("scheduled","pregame","upcoming",None,"live","postponed","cancelled","started","final")]
    rows = [{"event":dict({"start_utc":future, "lock_utc":future}, **patch)} for patch, _ in cases]
    expected = [v for _,v in cases]
    assert [edge._started(r,now) for r in rows] == expected
    assert edge._started(dict(rows[0],offer={"expires_at":past}),now)
    source = Path('web/upgrade.js').read_text(encoding='utf8')
    start = source.index('  const started = ({event})')
    end = source.index('\n  };', start)
    js = 'const locks=new WeakMap(), serverNow=()=>'+str(now * 1000)+';\n'+source[start:end+5]
    js += '\nconst rows='+json.dumps(rows)+'; console.log(JSON.stringify(rows.map(started)));'
    js += "\nrows[0].event.start_utc="+json.dumps(past)+"; if(!started(rows[0]))throw Error('stale start');"
    assert json.loads(subprocess.check_output(["node","-e",js], text=True)) == expected
