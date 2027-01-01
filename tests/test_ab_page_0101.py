"""ab-page-0101: what the page lets Auto-build put on a slip is the server's own rule (slip_quality.price_zero), run in node on the same
rows the server test uses. Before, the page threw away slips the server had made and checked (live Jan 1: soccer, hockey, CBB: all of them)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import slip_quality as sq
from tests.test_ab_letters_0101 import PASS, STAY, SWITCH

SRC = (Path(__file__).resolve().parents[1] / "web" / "upgrade.js").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
NOW = 1893492000000                                                  # 2030-01-01T10:00Z


def row(scout, sport="soccer", offer=None, start="2030-01-01T12:00:00Z", **kw):
    o = dict({"platform": "prizepicks", "line": 1.5, "over": {"offered": True}, "under": {"offered": True}}, **(offer or {}))
    return dict({"sport": sport, "scout": scout, "offer": o, "market": {"stat": "shots", "period": "full_game", "line_type": "standard"},
                 "event": {"start_utc": start, "lock_utc": start, "status": "scheduled"}, "state": {"kind": "ok"}, "slip_ok": True}, **kw)


def run(rows, **features):
    def part(a, b):
        i = SRC.index(a)
        return SRC[i:SRC.index(b, i)]
    f = dict({"ga_guards": True, "every_track": True, "gen_all": True, "gen_board": True, "selection_price": True, "ab_letters": True,
              "new_sports": {"nhl": "NHL", "cbb": "CBB"}}, **features)
    code = ("const isNum=Number.isFinite,PLATFORMS={prizepicks:{slip:true},underdog:{slip:true}},serverNow=()=>%d;let R={me:{features:%s},boards:{}};\n" % (NOW, json.dumps(f))
            + part("  const isObj =", "\n") + "\n" + part("  const locks =", "  const startWord =") + part("  const slipOffer =", "  const printedSide =")
            + part("  const layerLeg =", "\n") + "\n" + part("  const gaGuards", "  function addRefusal")
            + "console.log(JSON.stringify(%s.map(r=>[priceZero(r),!genBlocked(r),!autoBlocked(r)])))" % json.dumps(rows))
    out = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("sport", ["soccer", "tennis", "nba", "nfl", "cs2", "nhl", "cbb"])
def test_the_page_takes_exactly_what_the_server_takes(monkeypatch, sport):
    monkeypatch.setenv(SWITCH, "1")
    for sc, got in zip(PASS + STAY, run([row(s, sport) for s in PASS + STAY])):
        assert got[0] is sq.price_zero(sc), sc
        if sc in PASS:
            assert got[1] and not got[2], sc                                  # a slip's own checks (autoBlocked) did not move
        else:
            assert got[1] is got[2], sc                                       # every other row: the answer it had before
            assert not got[1] or not sc.get("sizing"), sc


def test_a_letter_alone_opens_no_closed_or_started_line():
    past = "2030-01-01T09:00:00Z"
    bad = [row(PASS[0], start=past), *(row(PASS[0], offer={k: True}) for k in ("closed", "suspended", "locked", "promotional")),
           row(PASS[0], offer={"expires_at": past}), row(dict(PASS[0], stake_basis="board", stake_until=NOW / 1000 - 1)),
           row(dict(PASS[0], stake_basis="board")), row(dict(PASS[0], sizing=dict(PASS[0]["sizing"], version="other")))]
    assert [x[1] for x in run(bad)] == [False] * len(bad)


def test_a_board_stake_over_a_model_zero_is_a_leg_until_it_runs_out():
    sc = {"ga": "ga-1", "grade": "B", "side": "over", "units": .5, "units_model": 0, "stake_basis": "board", "stake_until": NOW / 1000 + 600}
    live, late = row(sc, "nhl"), row(dict(sc, stake_until=NOW / 1000 - 1), "nhl")
    assert [x[1] for x in run([live, late])] == [True, False]
    assert [x[1] for x in run([live, late], ab_letters=False)] == [False, False]


def test_switched_off_the_page_is_the_one_before():
    for got in run([row(s) for s in PASS + STAY], ab_letters=False):
        assert got[0] is False and got[1] is got[2]
