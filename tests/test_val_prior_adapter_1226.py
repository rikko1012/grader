"""History for an unconfirmed matchup stays visible without driving the research grade."""
from copy import deepcopy
from datetime import datetime

import pytest

import grade_every as ge
import workspace_newsports as ws
from tests.test_grade_every_1223 import body, read

AT = "2026-12-14T17:00:00+00:00"


def _prior(linked, one_side, kills):
    sides = {"over": {"multiplier": 1.01}}
    if not one_side:
        sides["under"] = {"multiplier": 1.0}
    offer = dict(sport="valorant", platform="underdog", offer_id="24", player="Player",
                 player_id="valorant:underdog:player", team="AAA", opponent="BBB", teams=["AAA", "BBB"],
                 event_id="valorant:underdog:fixture", stat="kills", scope="maps1_2", line=25.5,
                 variant="standard", revision="1", start="2026-12-15T15:00:00+00:00", observed_at=AT, sides=sides)
    link = {"event_id": "valorant:vlr:999"} if linked else {}
    games = [[f"valorant:vlr:{100+i}", f"2026-12-{10-i:02}T15:00:00+00:00", "ZZ", kills] for i in range(6)]
    log = dict(prior_only=True, player_id="valorant:vlr:123", event_id=link.get("event_id", offer["event_id"]),
               scope="maps1_2", stat="kills", games=games, pregame_at=AT)
    return dict(offer=offer, link=link, research_log=log, no_forecast="no_forecast", row_id="ud-24",
                quote={"evaluated_at": AT})


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("one_side", [False, True])
def test_underdog_prior_only_survives_board_adapter(monkeypatch, linked, one_side):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    monkeypatch.setattr(ge.time, "time", lambda: datetime.fromisoformat(AT).timestamp())
    decisions = []
    try:
        for kills in (22, 40):
            raw = _prior(linked, one_side, kills)
            before = deepcopy(raw)
            rec = ws._bare_record(raw, "valorant")
            assert raw == before
            assert rec["history"].get("prior_only") is True
            assert rec["history"]["avg"] == kills and rec["history"]["l10"]["n"] == 6
            assert ge._form(rec) is None
            ge.reset()
            shown = read(ge.board_body("valorant", body(rec, sport="valorant")))["ud-24"]
            scout = shown["scout"]
            assert shown["research_only"] and not shown["slip_ok"]
            assert scout["units"] == 0 and "Player history only" in scout["stake_reason"]
            decisions.append(tuple(scout.get(k) for k in ("grade", "projection", "side", "p_side", "ap")))
    finally:
        ge.reset()
    assert decisions[0] == decisions[1]


def test_confirmed_history_keeps_form_input():
    row = _prior(True, False, 22)
    row["link"]["player_id"] = row["research_log"]["player_id"]
    del row["research_log"]["prior_only"]
    rec = ws._bare_record(row, "valorant")
    assert not rec["history"].get("prior_only")
    assert ge._form(rec) == (22.0, 6, 0)
