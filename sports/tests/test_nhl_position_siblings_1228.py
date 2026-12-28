"""Already-read NHL splits can outlive a cold compressed page for one board only."""
from copy import deepcopy
import time
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_position as wire
from sports.new_sports import member, nhl_position, nhl_sources, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_position_1227 import NOW, UD, at, build, fixture, seal


def slate(tmp_path, monkeypatch, order, fault=None):
    # The existing store can answer a normal single read even when the raw
    # page exceeds a cache bound. Make both cold peeks deterministic.
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_FACTS_1227", "1")
    monkeypatch.setattr(nhl_sources.Window, "cache", lambda *a, **kw: None)
    append = store.append

    def insert(path, rows):
        g = rows[0]
        if g["scope"] == "full_game":
            if fault == "defender":
                g["context"]["position"] = "D"
            if fault == "goalie":
                g["context"]["role"] = "goalie"
        else:
            # Distinguish period shots from both siblings' value of one.
            g["stats"]["first_period:shots_on_goal"] = 2
            if fault == "defender":
                g["context"]["first_period"][3] = "D"
            if fault == "void":
                g["context"]["first_period"][0] = 0
            if fault == "base":
                g["context"]["base"] = "0" * 64
            if fault == "future":
                g["known_at"] = g["observed_at"] = at(1)
            if fault == "player":
                g["player_id"] = "nhl:nhl:42"
            if fault == "event":
                g["event_id"] = "nhl:nhl:2025020413"
        return append(path, rows)

    monkeypatch.setattr(store, "append", insert)
    events, players, _, _, _ = fixture(tmp_path, monkeypatch)
    read_offers = member.read_offers

    def offers(*args):
        (_, main), (_, period), _ = read_offers(*args)
        first = seal(dict(main, stat="first_goal_scorer", offer_id="f", label="First Goal Scorer", line=.5))
        points = seal(dict(main, stat="power_play_points", offer_id="p", label="Power Play Points", line=.5))
        if fault == "different_provider":
            first = seal(dict(first, player_id=first["player_id"].replace("aa000011", "cc000033")))
        if fault == "different_start":
            first = seal(dict(first, start=at(360)))
        if fault == "different_role":
            first = seal(dict(first, role="RW"))
        choices = {"F": first, "P": points, "S": period}
        return [(UD, main)] + [(UD, choices[c]) for c in order]

    monkeypatch.setattr(member, "read_offers", offers)
    if fault == "ambiguous":
        players.append(deepcopy(players[0]))
    if fault == "live":
        events[0]["status"] = "live"
    if fault == "no_view":
        monkeypatch.setenv("SPORTS_NHL_PP_FACTS_1227", "0")
    reads = []
    raw = nhl_sources.Window.single

    def count(view, pid, cutoff):
        reads.append((view.source.parent.name, pid))
        return raw(view, pid, cutoff)

    monkeypatch.setattr(nhl_sources.Window, "single", count)
    return reads


@pytest.mark.parametrize("order", ["FS", "SF", "PS", "SP", "FSP", "FPS", "SFP"])
def test_lost_warm_page_uses_the_paired_sibling_in_either_order(tmp_path, monkeypatch, order):
    reads = slate(tmp_path, monkeypatch, order)
    before = build(tmp_path, on="0")
    baseline = list(reads)
    reads.clear()
    doc = build(tmp_path)
    assert reads == baseline == [("nhl", "nhl:nhl:4"), ("splits", "nhl:nhl:4")]
    main = doc["rows"][0]
    row = next(r for r in doc["rows"] if r["offer"]["scope"] == "first_period")
    assert "nhl_position_form" in row
    log, stop = wire.checked(row, main, NOW.timestamp())
    assert log["games"] == [["nhl:nhl:2025020412", "2025-12-10T21:00:00+00:00", 2, 2]]
    assert not wire.checked(row, main, stop) and stop == NOW.timestamp() + 180
    assert not set(row).intersection({"research_log", "forecast", "history", "join", "policy"})
    assert doc["counts"]["nhl_position_forms"] == 1
    assert all(r["research_log"]["games"][0][-1] == 1 for r in doc["rows"][1:] if r is not row)
    row.pop("nhl_position_form")
    assert doc["rows"] == before["rows"]


@pytest.mark.parametrize("fault", ["defender", "goalie", "void", "base", "future", "player", "event",
                                    "different_provider", "different_start", "different_role", "ambiguous",
                                    "live", "no_view", "box_closed", "split_closed", "expired", "id", "budget"])
def test_unverified_or_interrupted_pairs_cannot_authorize_form(tmp_path, monkeypatch, fault):
    slate(tmp_path, monkeypatch, "FS", fault)
    stage = nhl_position.stage

    def change(rows, candidates, pending, players, events, history, path, split_path, at, end, *args, **kwargs):
        if fault in ("box_closed", "split_closed"):
            history.nhl_fact_source(path if fault == "box_closed" else split_path, at)[3].rollback()
        elif fault == "expired":
            candidates[0][0]["quote"]["expires_at"] = at
        elif fault == "id":
            candidates[0][0]["link"]["player_id"] = "nhl:nhl:42"
        elif fault == "budget":
            pending.remaining = 0
        return stage(rows, candidates, pending, players, events, history, path, split_path, at, end, *args, **kwargs)

    monkeypatch.setattr(nhl_position, "stage", change)
    doc = build(tmp_path)
    assert not doc["counts"].get("research_unavailable")
    assert not doc["counts"].get("nhl_position_forms")
    assert all("nhl_position_form" not in r for r in doc["rows"])


def test_only_eligible_forward_mismatches_take_one_of_sixteen_slots(tmp_path, monkeypatch):
    slate(tmp_path, monkeypatch, "SP")
    _, period, _ = build(tmp_path, on="0")["rows"]
    pending = Pending(NOW)
    pending.position_links = {}
    rows = []
    for i in range(40):
        row = deepcopy(period)
        row["offer"]["player_id"] = f"book-{i}"
        row["link"]["player_id"] = f"nhl:nhl:{i+1}"
        pending.position_links[i] = dict(row["link"], role="L" if i < 10 else "C")
        if 10 <= i < 20:
            row["offer"]["line"] = 1.5
        rows.append(row)

    def denied(*args, **kwargs):
        pytest.fail("planning cannot open a view")

    planner = nhl_position.Siblings(rows, pending, SimpleNamespace(nhl_fact_source=denied), None, None,
                                    at(0), time.monotonic() + 1)
    assert [v["offer"]["player_id"] for v in planner.wanted.values()] == [f"book-{i}" for i in range(20, 36)]
    assert not planner.ready


def test_paired_counts_cannot_displace_a_sibling_or_survive_the_next_build(tmp_path, monkeypatch):
    slate(tmp_path, monkeypatch, "FS")
    publish = Pending.publish

    def full(queue, doc, max_rows, max_bytes):
        assert queue.position_forms
        publish(queue, doc, max_rows, len(member._canon(doc).encode()) + 550)

    with monkeypatch.context() as m:
        m.setattr(Pending, "publish", full)
        limited = build(tmp_path)
    assert limited["rows"] == build(tmp_path, on="0")["rows"]
    assert build(tmp_path)["counts"]["nhl_position_forms"] == 1
    read = member.read_offers
    monkeypatch.setattr(member, "read_offers", lambda *args: [r for r in read(*args) if r[1]["offer_id"] != "f"])
    next_doc = build(tmp_path)
    assert len(next_doc["rows"]) == 2
    assert "nhl_position_form" not in next_doc["rows"][1]
