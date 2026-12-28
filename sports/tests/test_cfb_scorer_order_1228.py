"""Optional scorer discovery cannot push established roster work out of a tight turn."""
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, member, member_research as mr, splits
from sports.tests.test_cfb_scorer_discovery_1228 import captured, fixed, NOW, run, START
from sports.tests.test_verified_splits_1213 import _base, ASOF


def test_optional_scorer_hint_is_not_part_of_an_event_or_binding(tmp_path):
    report, calls = run(tmp_path, captured())
    assert report["events"] == 2 and len(calls) == 5
    folder = tmp_path / "cfb"
    hints = set()
    current = discover.load(folder, NOW.isoformat(), hints)
    assert hints == {("cfb:prizepicks:123", START)}
    assert current == discover.load(folder, NOW.isoformat())
    assert all("scorer_tail" not in e for rows in current for e in rows)


@pytest.mark.parametrize("case", ["missing", "stale", "duplicate", "replaced", "malformed"])
def test_hints_follow_the_latest_official_calendar_only(tmp_path, case):
    run(tmp_path, captured())
    folder = tmp_path / "cfb"
    path = folder / "calendar/2027-01-02.json"
    doc = json.loads(path.read_text())
    later = NOW + timedelta(seconds=10)
    if case == "stale":
        later = NOW + timedelta(hours=7)
    else:
        doc.pop("scorer_tail")
        if case == "malformed":
            doc["scorer_tail"] = ["bad"]
        if case in ("duplicate", "replaced"):
            path = path.with_name("2027-01-01.json")
        if case == "replaced":
            doc["observed_at"] = later.isoformat()
            for event in doc["events"]:
                event["observed_at"] = later.isoformat()
        path.write_text(json.dumps(doc))
    hints = set()
    assert discover.load(folder, later.isoformat(), hints) == discover.load(folder, later.isoformat())
    assert hints == set()


@pytest.mark.parametrize("tight", [False, True])
def test_late_roster_never_displaces_regular_scorers(tmp_path, monkeypatch, tight):
    board = captured()
    _, calls = run(tmp_path, board)
    assert calls == ["scoreboard", "430", "431", "420", "421"]
    folder = tmp_path / "cfb"
    (folder / "history.db").touch()
    (folder / "splits").mkdir()
    (folder / "splits/history.db").touch()
    block = board["research_prices"]
    optional = [wire.unpack("cfb", block["seen"], raw[0]) for raw in block["other"]]
    # Both established rows sort after the new event by their provider ID.
    regular = [dict(o, event_id="cfb:prizepicks:99", player_id=f"cfb:prizepicks:99{i}",
                    offer_id=f"99{i}", team=team, opponent=opp, teams=["CCC", "DDD"],
                    match="CCC @ DDD", team_name=f"{team} Mascot",
                    opponent_name=f"{opp} University {opp} Mascot")
               for i,(o,team,opp) in enumerate(zip(optional, ("CCC","DDD"), ("DDD","CCC")))]

    def execute(offers, prices=True, disable=False):
        monkeypatch.setenv("SPORTS_CFB_SCORER_ROSTERS_1228", "0" if disable else "1")
        rows = [member._bare_row("cfb",wire.rid(o),o,NOW) for o in offers]
        originals = deepcopy([r["offer"] for r in rows])
        reads = []
        monkeypatch.setattr(mr, "time", SimpleNamespace(monotonic=lambda: len(reads) * .1))

        def read(path,sport,player,limit,*,as_of):
            assert as_of == NOW.isoformat() and limit == 40
            pid = player.split(":")[-1]
            reads.append((pid, path.parent.name))
            row = _base("cfb",pid,{"rec_td":1})
            if path.parent.name == "splits":
                row = splits._detail(row, {splits.ANYTIME:1}, ASOF)
                row["context"]["pp_td_proof"] = "espn.scorer.1"
            return [row]
        metrics = {}
        mr._attach(folder,"cfb",rows,NOW.isoformat(),100000,.35 if tight else 4.,read,
                   cfb_prices=prices,metrics=metrics)
        assert [r["offer"] for r in rows] == originals
        return {r["row_id"]:r["research_log"] for r in rows if r.get("research_log")}, reads

    established, old = execute(regular)
    assert len(established) == 2 and len(old) == 4
    mixed = [optional[1],regular[1],optional[0],regular[0]]
    logs, observed = execute(mixed)
    assert observed[:4] == old
    assert {k:logs[k] for k in established} == established
    assert len(logs) == (2 if tight else 4)
    assert len(observed) == 2 * len(logs)
    # Neither the primary queue nor the disabled path changes order.
    for alternate, disabled in [(False, False), (True, True)]:
        other, natural = execute(mixed, alternate, disabled)
        assert natural[0][0] == "421"
        if not tight:
            assert other == logs and sorted(natural) == sorted(observed)
