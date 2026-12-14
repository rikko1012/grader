"""Cache pressure must not replace a missing player's evidence with optional H2H."""

from types import SimpleNamespace
import time

from sports.new_sports import member_research, nhl_sources, nhl_window, store
from sports.tests.test_nhl_window_1213 import NOW, game


def test_ungraded_window_survives_later_optional_h2h(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    need = [f"nhl:nhl:{i}" for i in range(106)]
    optional = [f"nhl:nhl:{i}" for i in range(106, 179)]
    store.append(path, [game(pid, i) for pid in need + optional for i in range(4)])
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl(path, need, NOW, time.monotonic() + 4)
        for p in need + optional:
            assert len(read(path, "nhl", p, 40, as_of=NOW)) == 4
    assert path.with_name(".nhl-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT

    def missed(*a, **kw):
        raise AssertionError("optional matchup read evicted a required history")

    with monkeypatch.context() as m:
        m.setattr(nhl_window, "_read", missed)
        m.setattr(nhl_sources.Window, "single", missed)
        with store.history_batch(reuse_nhl=True) as read:
            read.prime_nhl(path, need, NOW, time.monotonic() + 4)
            for pid in need:
                assert read(path, "nhl", pid, 40, as_of=NOW) == store.history(path, "nhl", pid, 40, as_of=NOW)
    # A correction still has to invalidate the complete generation.
    store.append(path, [game(need[0], 0, 24, 0)])
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl(path, need, NOW, time.monotonic() + 4)
        assert read(path, "nhl", need[0], 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == 24


def test_only_uncovered_rows_can_use_the_cold_allowance(tmp_path, monkeypatch):
    from sports.tests.test_nhl_research_1213 import OFFER, EVENT
    from sports.tests.test_nhl_window_1213 import IDS

    path = tmp_path / "nhl"
    store.append(path / "history.db", [game(pid, i) for pid in IDS for i in range(4)])
    players = [
        dict(id=p, sport="nhl", name=f"Player Rink{i}", team_id=14, observed_at=NOW) for i, p in enumerate(IDS)
    ]
    rows = [
        dict(
            offer=dict(
                OFFER,
                player=x["name"],
                player_id=f"nhl:underdog:p{i}",
                line=1.5,
                stat="shots_on_goal",
                scope="full_game",
            ),
            link=dict(event_id=EVENT["id"], player_id=x["id"]),
        )
        for i, x in enumerate(players)
    ]
    rows[-1].update(forecast={"frozen": True}, identity=rows[-1]["link"])
    monkeypatch.setattr(member_research.discover, "load", lambda *a: ([dict(EVENT, observed_at=NOW)], players))
    # Emulate a slow cold read without waiting on a clock.
    clock = [0]
    monkeypatch.setattr(member_research, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def resolve(*a, **kw):
        clock[0] = 8
        return original(*a, **kw)

    original = member_research.identity.resolve
    monkeypatch.setattr(member_research.identity, "resolve", resolve)
    stats = {}
    assert member_research.attach(path, "nhl", rows, NOW, 500000, 50, metrics=stats) == 29
    assert stats == {"meetings_deferred": 1} and rows[-1]["forecast"] == {"frozen": True}
    clock[0] = 0
    stats = {}
    assert member_research.attach(path, "nhl", rows, NOW, 500000, 6, metrics=stats) == 1
    assert stats == {"history_time_deferred": 28, "meetings_deferred": 1}
