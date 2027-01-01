"""keep-0101: PrizePicks' alternate lines stay through a busy moment of the sports service, never past their own clock."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest
import workspace_expansion as view
import workspace_expansion_ladder as ladder
from tests.test_expansion_ladder_1226 import data  # noqa: F401


@pytest.fixture
def busy(data, monkeypatch):  # noqa: F811
    doc, now, build = data
    monkeypatch.delenv("SCOUT_EXP_KEEP_0101", raising=False)
    full, board = build()
    smaller = {k: deepcopy(doc[k]) for k in ("sport", "sources", "offers")}

    def run(seconds):
        monkeypatch.setattr(view.time, "time", lambda: now + seconds)
        monkeypatch.setattr(view, "_current_document", lambda *a, **k: (smaller, True))
        return build()
    return run, smaller, full, board, now


def alternates(board):
    return [r for r in board["records"] if r.get("price_ladder_only")]


def test_the_same_alternates_and_their_search_stay(busy):
    run, _, full, board, now = busy
    assert len(alternates(board)) == 1
    for s in (20, 60, 95):
        snap, out = run(s)
        assert alternates(out) == alternates(board) and out["coverage"]["ladder_more"] == 3
        assert snap["quote_only"] and snap["kept_from"] == now and snap["price_due"] <= full["price_due"]
        rid = alternates(out)[0]["offer"]["offer_id"]
        assert ("prizepicks", rid) not in snap["index"] and view.line_doc(None, "soccer", "prizepicks", rid, snap)[0] == 200
        assert ladder.page(snap)["total"] == 3


def test_they_leave_at_their_own_deadline(busy):
    run, *_ = busy
    assert not alternates(run(101)[1])                       # the verified kickoff of this match is at +100 s


@pytest.mark.parametrize("change", ["failed", "carried", "standard", "moved", "gone"])
def test_nothing_is_kept_against_what_the_answer_says(busy, change):
    run, smaller, *_ = busy
    source, offer = smaller["sources"]["prizepicks"], smaller["offers"][0]
    if change == "failed":
        source["ok"] = False
    elif change == "carried":
        source["carried"] = True
    elif change == "standard":                               # the second player now has an ordinary line on the same prop
        smaller["offers"].append(dict(offer, offer_id="7777", player_id="soccer:prizepicks:102", player="Second Player"))
    elif change == "moved":
        later = datetime.fromisoformat(offer["start"].replace("Z", "+00:00")) + timedelta(hours=1)
        smaller["offers"].append(dict(offer, offer_id="7778", player_id="soccer:prizepicks:900", player="Third Player",
                                      start=later.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")))
    else:
        offer["event_id"] = "soccer:prizepicks:25"
    assert not alternates(run(20)[1])


def test_switch_off_is_as_before(busy, monkeypatch):
    run, *_ = busy
    monkeypatch.setenv("SCOUT_EXP_KEEP_0101", "0")
    snap, out = run(20)
    assert not alternates(out) and not snap["ladder_pages"] and "kept_from" not in snap


def test_a_full_answer_takes_over_again(busy, data, monkeypatch):  # noqa: F811
    run, *_ = busy
    doc, now, build = data
    run(20)
    doc["pp_ladder"]["extra"] = []
    monkeypatch.setattr(view, "_current_document", lambda *a, **k: (doc, False))
    snap, out = build()
    assert not alternates(out) and "kept_from" not in snap and json.loads(snap["body"]) == out
