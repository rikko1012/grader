"""The NBA stats pass may reuse a binding, never a quote, player resolution or game."""
from collections import Counter
import json

from history_point import offer_stats
from sports import listed, listed_research as research
from sports.tests.test_listing_continuity_1213 import NOW, PP, UD, base, line, send  # noqa: F401


def _schedule(root):
    points = line("points")
    changed = list(points)
    changed[0], changed[11:14] = "new-price", [13.5, True, None]
    other = line("rebounds")
    other[0] = "second-stat"
    unknown = line("points")
    unknown[0], unknown[4] = "unmatched", "Someone Else"
    send(root, PP, NOW, [points, other, unknown])
    send(root, UD, NOW, [changed])
    # Keep a football pass active, even with the same spelling and fixture.
    listed.write(root, "nfl", UD, dict(v=1, league="nfl", book=UD, at=NOW, rows=[line("rush_yds")]))


def test_one_bounded_lookup_per_worker_pass_and_identical_output(base, monkeypatch):
    root, _ = base
    uncached = root.parent / "uncached"
    uncached.mkdir()
    for directory in (root, uncached):
        _schedule(directory)
    monkeypatch.setenv("SPORTS_NBA_LATE_FORM", "1")
    original = research.binding
    calls = Counter()

    def counted(league, row):
        calls[league, tuple(row[1:11])] += 1
        return original(league, row)

    monkeypatch.setattr(research, "binding", counted)
    result = research.run(root, NOW)
    assert result["nba"] > 0
    first = ("nba", tuple(line("points")[1:11]))
    assert calls[first] == 1
    assert all(n == 1 for n in calls.values()) and {lg for lg, _ in calls} == {"nba", "nfl"}
    # The lookup cannot outlive one run, even if the final file stays current.
    assert research.run(root, NOW + 1)["nba"] == "current"
    assert calls[first] == 2
    monkeypatch.setattr(research, "_pass_bindings", lambda: original)
    assert research.run(uncached, NOW) == result
    for lg in ("nba", "nfl"):
        for suffix in ("stats.json", "keys.v1"):
            name = f"listed-{lg}-{suffix}"
            assert (root / name).read_bytes() == (uncached / name).read_bytes()
    data = json.loads((root / "listed-nba-stats.json").read_bytes())
    assert {row[0] for row in data["series"].values()} == {"77"}
    assert original("nba", line("points")) in data["series"]


def test_native_nba_identity_and_archived_types_share_only_their_own_bytes(monkeypatch):
    calls = []
    original = research.binding

    def counted(league, row):
        calls.append(league)
        return original(league, row)

    monkeypatch.setattr(research, "binding", counted)
    monkeypatch.setattr(research, "FANOUT", 2)
    lookup = research._pass_bindings()
    source = line(offer_stats.PP_NBA)
    source[9] = "Fantasy Score"
    k = lookup("nba", source)
    assert k == original("nba", source)
    assert lookup("nfl", source) == original("nfl", source) != k
    fresh = list(source)
    fresh[11:14] = [17.5, None, True]
    assert lookup("nba", fresh) == k
    assert calls == ["nba", "nfl"]
    archived = list(source)
    archived[3] = offer_stats.ArchivedAthlete(offer_stats.athlete_tag(source[3]))
    assert lookup("nba", archived) == original("nba", archived) == k
    # The capacity is shared, so the third distinct input evicts the oldest.
    assert lookup("nfl", source) == original("nfl", source)
    assert calls == ["nba", "nfl", "nba", "nfl"]
    for i in range(1, 11):
        changed = list(source)
        changed[i] += 1 if i == 1 else "x"
        assert lookup("nba", changed) == original("nba", changed) != k
    source[1] = float(source[1])
    assert lookup("nba", source) == original("nba", source)
    source[3] = []
    assert lookup("nba", source) == original("nba", source)


def test_memo_does_not_authorize_a_new_player_or_extend_a_prior_clock(base):
    root, db = base
    send(root, PP, NOW, [line("points")])
    assert research.run(root, NOW)["nba"] == 1
    db.execute("UPDATE sports_game_players SET athlete_id='78' WHERE event_id='2'")
    db.commit()
    send(root, PP, NOW + 600, [line("points")])
    assert research.run(root, NOW + 600)["nba"] == 0
    assert json.loads((root / "listed-nba-stats.json").read_bytes())["series"] == {}
