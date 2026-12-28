"""A current soccer group can be absent from board['offers'] after the provider cap."""
import hashlib
import json
from datetime import datetime
from copy import deepcopy

import pytest

from sports import expansion_ladder as ladder, expansion_board as boards
from sports import expansion_research as research, soccer_ladder_history as front
from sports.expansion_history import atomic_json
from sports.tests.test_soccer_history_1203 import _soccer_research_root, RNOW


NOW = datetime.fromisoformat(RNOW).timestamp()


def rung(fields, number=281, kind="demon"):
    native = str(number)
    o = dict(fields, variant=kind, offer_id=native, line=1.5, sides={"over":{"multiplier":None}},
             identity_status="provider_only", forecast=None)
    rev = hashlib.sha256(json.dumps(o, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    return [kind, 1.5, 1, native, rev]


@pytest.fixture
def slate(tmp_path, monkeypatch):
    root, primary = _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    primary.update(offer_id="7722", player_id="soccer:prizepicks:779", event_id="soccer:prizepicks:321",
                   label="Assists", stat="assists", role="Defender", match="Sassuolo vs Juventus")
    fields = {k:v for k,v in primary.items() if k not in (
        "variant", "observed_at", "offer_id", "revision", "line", "sides")}
    fields.update(stat="shots", label="Shots")
    raw = dict(sport="soccer", observed_at=RNOW,
               groups=[[fields, [rung(fields), rung(fields, 282, "goblin")]]])
    atomic_json(root / ladder.FILE, raw)
    src = dict(ok=True, combined=True, checked_at=RNOW, ladder=ladder._receipt(raw))
    board = dict(sport="soccer", built_at=RNOW, offers=[primary], sources={"prizepicks":src})
    monkeypatch.setattr(boards, "board", lambda _: (200, board))
    monkeypatch.setattr(research, "now_utc", lambda: RNOW)
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "1")
    return root, fields, raw, board


def test_exact_worker_uses_local_history_and_never_changes_primary_quotes(slate):
    root, fields, raw, board = slate
    before = deepcopy(board)
    k = research.key(fields)
    for i in range(2):
        result = research.publish("soccer", results_at=RNOW)
        assert result["member_markets"] == result["offers"] == 1
        assert result["ladder_candidates"] == result["ladder_with_history"] == 1
        assert result["ladder_missing"] == 0 and board == before
        data = research.attach("soccer", board)
        assert k not in data["research"] and k not in data.get("forecasts", {})
        msg = ladder.append(b"{}", root, "soccer", data, NOW)
        page = json.loads(msg)["pp_ladder"]
        assert page["extra"] == [[fields, [rung(fields)]]]
        q = page["alternate_history"][k]
        assert [g["value"] for g in q["games"]] == [0,1,1,2,0,1]
        assert q["point"]["n"] == 6 and "forecast" not in q
        assert q["identity"]["competition"] == "ita.1"
        assert "stats" not in q and "stats_complete" not in q
        assert "scope_rule" not in q
        assert (root / "research.json").stat().st_size < research.READ_LIMIT


@pytest.mark.parametrize("case", ["provider_time", "revision", "wrong_label", "carried", "moved", "corrupt",
                                 "expired", "already_retained", "swapped_names", "delay", "drop", "goblin"])
def test_candidate_rejects_old_or_invalid_capture(slate, case):
    root, fields, raw, board = slate
    src, native, clock = board["sources"]["prizepicks"], {}, NOW
    r = raw["groups"][0][1][0]
    if case == "provider_time": raw["observed_at"] = "2026-12-03T16:59:59Z"
    if case == "revision": r[1] = 1.75
    if case == "carried": src["carried"] = True
    if case == "expired": clock += 300
    if case == "delay": clock -= 1
    if case == "already_retained": native[research.key(fields)] = "another binding"
    if case == "swapped_names": fields["player"] = "Someone Else"
    if case == "drop": src["ladder"]["groups"] += 1
    if case == "moved": fields["start"] = "2026-12-03T20:01:00Z"
    if case == "goblin": r[:] = rung(fields, kind="goblin")
    if case == "wrong_label":
        fields["label"] = "Assists"
        r[:] = rung(fields)
    atomic_json(root / ladder.FILE, raw)
    if case == "corrupt": (root / ladder.FILE).write_bytes(b"{")
    assert front.candidates(root, board, {}, native, clock) == {}


def test_optional_bytes_cannot_evict_an_offer_or_survive_a_publication_change(slate, monkeypatch):
    root, fields, raw, board = slate
    research.publish("soccer", results_at=RNOW)
    data = research.attach("soccer", board)
    msg = ladder.append(b"{}", root, "soccer", data, NOW)
    page = json.loads(msg)["pp_ladder"]
    assert page.pop("alternate_history")
    wire = json.dumps(page, separators=(",", ":")).encode()
    for room, doc, clock in [(len(wire)+300, data, NOW), (4_000_000, data, NOW+600),
                             (4_000_000, dict(data, research_at="new"), NOW)]:
        assert front.append(wire, room, page, doc, clock) == wire
    fields.update(team="Opponent")
    assert front.append(wire, 4_000_000, raw_as_page(fields), data, NOW) == wire
    monkeypatch.setattr(ladder, "MAX_APPEND", len(wire))
    assert json.loads(ladder.append(b"{}", root, "soccer", data, NOW))["pp_ladder"] == page


def raw_as_page(fields):
    return {"extra":[[fields, [rung(fields)]]]}
