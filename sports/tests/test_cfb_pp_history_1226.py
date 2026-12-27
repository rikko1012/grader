"""College PrizePicks ladder rows use their own scoped history and retain the original wire."""
from datetime import datetime, timedelta

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, price_options as prices, research, splits
from sports.tests.test_verified_splits_1213 import AT, ASOF, NEXT, START


def offer(**changes):
    return dict(dict(sport="cfb", platform="prizepicks", stat="rec_td", scope="full_game",
                     offer_id="23", event_id="cfb:prizepicks:8", player_id="cfb:prizepicks:3",
                     start=NEXT, player="Example", team="AAA", opponent="BBB", teams=["AAA", "BBB"],
                     line=.5, role="WR", variant="demon", label="Receiving TDs", sides={"over":{"multiplier": None}},
                     revision="a"*64, observed_at=ASOF), **changes)


PID, EID = "cfb:espn:3", "cfb:espn:900"
PROOF = dict(resolved=True, player_id=PID, event_id=EID, source="espn",
             team_id="1", opponent_id="2", role="WR", source_start=NEXT)


def boxes():
    rows = []
    for n in range(25):
        start = (datetime.fromisoformat(START) - timedelta(days=n)).isoformat()
        stats = {k: n % 3 for k in research.MARKETS["cfb"]}
        rows.append(dict(event_id=f"cfb:espn:{150-n}", start=start, known_at=AT, scope="full_game",
                         player_id=PID, sport="cfb", stats=stats, team="AAA", opponent="BBB",
                         source="espn", context={"opponent_id": "2", "completed": True}))
    return rows


def roster(path, monkeypatch):
    (path / "history.db").touch()
    event = dict(sport="cfb", id=EID, source="espn", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id="1", aliases=["AAA"]), dict(id="2", aliases=["BBB"])])
    player = dict(sport="cfb", id=PID, name="Example", team_id="1", observed_at=AT, role="WR")
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([event], [player]))


def test_every_supported_single_stat_matches_generic_card_with_corrections():
    rows = boxes()
    rows.extend([dict(rows[1], scope="first_half", stats={"rec_td": 92}),
                 dict(rows[0], event_id="cfb:espn:201", player_id="cfb:espn:7", stats={"rec_td": 90}),
                 dict(rows[1], known_at=NEXT, stats={"rec_td": 95}),
                 dict(rows[2], known_at=ASOF, stats={"rec_td": None, "rec": 4}),
                 dict(rows[3], start=NEXT, stats={"rec_td": 93}),
                 dict(rows[4], stats={"rec_td": False, "rec": -0.0})])
    read = research.price_reader("cfb")
    for stat, parts in research.MARKETS["cfb"].items():
        if len(parts) == 1:
            expected = research.card(rows, "cfb", PID, stat, .5, before=NEXT, known_by=ASOF, game_limit=120)["games"]
            assert prices._encode(read(rows, offer(stat=stat), PROOF, ASOF)) == prices._encode(expected)
    assert read(rows, offer(), PROOF, ASOF) != read(rows, offer(), PROOF, AT)
    assert not read(rows, offer(), dict(PROOF, player_id="cfb:espn:5"), ASOF)
    for bad in (dict(scope="first_half"), dict(platform="underdog"), dict(stat="pass_rush_yds"),
                dict(stat="pp_anytime_td"), dict(line=None), dict(sport="nhl")):
        with pytest.raises(ValueError):
            read(rows, offer(**bad), PROOF, ASOF)


def test_each_target_and_split_proved_before_reuse(tmp_path, monkeypatch):
    roster(tmp_path, monkeypatch)
    (tmp_path/"splits").mkdir()
    split = tmp_path / "splits" / "history.db"
    split.touch()
    samples = boxes()
    detail = [splits._detail(g, {"first_half:rec_yds": 48}, AT) for g in samples[:3]]
    detail[0]["context"]["base"] = "another player or revision"
    reads = []
    def history(path, sport, player, cap, *, as_of):
        reads.append((path, player, cap, as_of))
        return detail if path == split else samples
    def batch():
        return [dict(offer=o) for o in (offer(), offer(stat="rec"), offer(stat="pass_rush_yds"),
                    offer(stat="rec_yds", scope="first_half"), offer(team="CCC", teams=["CCC", "BBB"]),
                    offer(opponent="DDD", teams=["AAA", "DDD"]), offer(start="2025-12-14T21:00:00+00:00"))]
    ordinary, compact = batch(), batch()
    assert mr._attach(tmp_path, "cfb", ordinary, ASOF, 50000, 3., history) == 4
    assert ordinary[0]["meetings"]
    monkeypatch.setattr(mr, "_against", lambda *a: pytest.fail("unpublished opponent summary"))
    assert mr._attach(tmp_path, "cfb", compact, ASOF, 50000, 3., history, cfb_prices=True) == 4
    assert len(reads) == 4 and reads[:2] == reads[2:]
    assert [g[3] for g in compact[3]["research_log"]["games"]] == [48, 48]
    for before, after in zip(ordinary, compact):
        assert before.get("research_log") == after.get("research_log")
        assert not set(after).intersection({"meetings", "forecast", "join", "grade"})


def test_wire_only_counters_ignore_optional_faults_and_preserve_deadline(tmp_path, monkeypatch):
    roster(tmp_path, monkeypatch)
    o = offer()
    choices = [["demon", .5, 1]]
    bare = [wire.pack(o), [wire.seal(o, choices), choices], None]
    now = datetime.fromisoformat(ASOF)
    block = dict(seen=ASOF, platform="prizepicks", sport="cfb", other=[bare], main={})
    def attach(*a, **kw):
        assert kw.get("cfb_prices") is True
        assert 0 < a[-1] <= 3
        return mr._attach(*a, lambda *a, **k: boxes(), **kw)
    monkeypatch.setattr(mr, "attach", attach)
    def build(directory, seconds):
        doc = dict(sport="cfb", rows=[], counts={}, feeds={"prizepicks":{"state":"ok", "at":ASOF}})
        prices.attach(doc, {"prizepicks":block}, now, 100000, directory=directory, seconds=seconds)
        return doc["counts"], doc["research_prices"]["prizepicks"]["other"][0]
    counts, item = build(tmp_path, 12)
    assert counts["cfb_pp_candidates"] == counts["cfb_pp_logs"] == counts["cfb_pp_box_reads"] == 1
    unpacked, _ = wire.extra("cfb", ASOF, item, now.timestamp())
    assert len(unpacked["research_log"]["games"]) == 20
    assert set(unpacked).isdisjoint({"forecast", "join", "grade", "meetings"})
    counts, item = build(tmp_path, 0)
    assert counts["cfb_pp_time_deferred"] == 1 and item == bare
    assert build(None, 12) == ({}, bare)
    def fail(*a, **kw):
        raise OSError("unavailable")
    monkeypatch.setattr(mr, "attach", fail)
    counts, item = build(tmp_path, 12)
    assert counts["cfb_pp_unavailable"] == 1 and item == bare
