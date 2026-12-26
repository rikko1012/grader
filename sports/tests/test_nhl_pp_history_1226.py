"""Same capture, same identities, only compact alternate histories."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, price_options as prices, research
from sports.tests.test_verified_splits_1213 import AT, ASOF, NEXT, START


def offer(**changes):
    return dict(dict(sport="nhl", platform="prizepicks", stat="goals", scope="full_game",
                     offer_id="23", event_id="nhl:prizepicks:8", player_id="nhl:prizepicks:3",
                     start=NEXT, player="Example", team="AAA", opponent="BBB", teams=["AAA", "BBB"],
                     line=.5, role="D", variant="demon", label="Goals", sides={"over":{"multiplier": None}},
                     revision="a"*64, observed_at=ASOF), **changes)


PROOF = dict(resolved=True, player_id="nhl:nhl:3", event_id="nhl:nhl:900", source="nhl",
             team_id=1, opponent_id=2, role="D", source_start=NEXT)


def boxes():
    rows = []
    for n in range(40):
        start = (datetime.fromisoformat(START) - timedelta(days=n)).isoformat()
        stats = {k: n % 3 for k in [*research.MARKETS["nhl"], "minutes"]}
        rows.append(dict(event_id=f"nhl:nhl:{150-n}", start=start, known_at=AT, scope="full_game",
                         player_id=PROOF["player_id"], sport="nhl", stats=stats, opponent="BBB",
                         context={"opponent_id": 2}))
    rows.extend([dict(rows[1], scope="first_period", stats={"goals": 92}),
                 dict(rows[0], event_id="nhl:nhl:201", player_id="nhl:nhl:7", stats={"goals": 90}),
                 dict(rows[1], known_at=NEXT, stats={"goals": 95}),
                 dict(rows[2], known_at=ASOF, stats={"goals": None, "assists": 4}),
                 dict(rows[3], start=NEXT, stats={"goals": 93}),
                 dict(rows[4], stats={"goals": False, "assists": -0.0})])
    return rows


def test_same_games_as_full_card_after_corrections_and_time_checks(monkeypatch):
    rows, read = boxes(), research.nhl_price_reader()
    real = research._revisions
    checks = []
    expected = {stat:research.card(rows, "nhl", PROOF["player_id"], stat, .5, before=NEXT,
                                   known_by=ASOF, game_limit=120)["games"]
                for stat in [*research.MARKETS["nhl"], "minutes"]}
    monkeypatch.setattr(research, "_revisions", lambda *a: checks.append(1) or real(*a))
    for stat, games in expected.items():
        assert prices._encode(read(rows, offer(stat=stat), PROOF, ASOF)) == prices._encode(games)
    assert len(checks) == 1
    assert not read(rows, offer(), dict(PROOF, player_id="nhl:nhl:888"), ASOF)
    for o in (offer(), offer(team="CCC"), offer(role="C"), offer(start="2025-12-13T21:00:00+00:00")):
        read(rows, o, PROOF, ASOF)
    assert len(checks) == 6
    assert read(rows, offer(), PROOF, AT) != expected["goals"]
    assert read([], offer(), PROOF, AT) == []
    for bad in [dict(scope="first_period"), dict(platform="underdog"), dict(stat="power_play_points"),
                dict(line=None), dict(sport="cfb")]:
        with pytest.raises(ValueError):
            read(rows, offer(**bad), PROOF, ASOF)


def roster(tmp_path, monkeypatch):
    (tmp_path/"history.db").touch()
    event = dict(sport="nhl", id=PROOF["event_id"], source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(sport="nhl", id=PROOF["player_id"], name="Example", team_id=1, observed_at=AT, role="D")
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([event], [player]))


def test_no_extra_reads_or_transfer_from_mismatched_team(tmp_path, monkeypatch):
    roster(tmp_path, monkeypatch)
    reads = []
    def history(path, sport, player, cap, *, as_of):
        reads.append((player, cap, as_of))
        return boxes()
    def rows():
        return [dict(offer=o) for o in [offer(), offer(stat="assists"),
                                       offer(team="CCC", teams=["CCC","BBB"]),
                                       offer(opponent="DDD", teams=["AAA","DDD"]),
                                       offer(start="2025-12-14T21:00:00+00:00")]]
    full, compact = rows(), rows()
    assert mr._attach(tmp_path, "nhl", full, ASOF, 50000, 3., history) == 2
    assert full[0]["meetings"]
    monkeypatch.setattr(mr, "_against", lambda *a: pytest.fail("unpublished H2H"))
    assert mr._attach(tmp_path, "nhl", compact, ASOF, 50000, 3., history, nhl_prices=True) == 2
    assert reads == [(PROOF["player_id"], 40, ASOF)] * 2
    for before, after in zip(full, compact):
        assert before.get("research_log") == after.get("research_log")
        assert not set(after).intersection({"meetings", "forecast", "join", "grade"})


def test_worker_only_counts_partition_current_offers_and_keep_deadline(tmp_path, monkeypatch):
    roster(tmp_path, monkeypatch)
    o = offer()
    choices = [["demon", .5, 1]]
    bare = [wire.pack(o), [wire.seal(o, choices), choices], None]
    now = datetime.fromisoformat(ASOF)
    block = dict(seen=ASOF, platform="prizepicks", sport="nhl", other=[bare], main={})
    def attach(*a, **kw):
        assert kw.get("nhl_prices") is True
        assert 0 < a[-1] <= 3
        return mr._attach(*a, lambda *a, **k: boxes(), **kw)
    monkeypatch.setattr(mr, "attach", attach)
    def build(directory, seconds):
        doc = dict(sport="nhl", rows=[], counts={}, feeds={"prizepicks":{"state":"ok", "at":ASOF}})
        prices.attach(doc, {"prizepicks":block}, now, 100000, directory=directory, seconds=seconds)
        return doc["counts"], doc["research_prices"]["prizepicks"]["other"][0]
    counts, item = build(tmp_path, 12)
    assert counts["nhl_pp_candidates"] == counts["nhl_pp_logs"] == 1
    unpacked, _ = wire.extra("nhl", ASOF, item, now.timestamp())
    assert len(unpacked["research_log"]["games"]) == 20
    assert set(unpacked).isdisjoint({"forecast", "join", "grade", "meetings"})
    counts, item = build(tmp_path, 0)
    assert counts["nhl_pp_time_deferred"] == 1 and item == bare
    assert build(None, 12) == ({}, bare)
    assert prices._size({"ő": ["👋", 4.5, item], "b": None}) == len(prices._encode({"ő": ["👋", 4.5, item], "b": None}))
