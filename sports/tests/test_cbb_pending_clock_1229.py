"""Fresh CBB facts may finish after a cold read, inside both worker limits."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import cbb_pending, member, member_research, store
from sports.tests.test_cbb_pending_1228 import fixture
from sports.tests.test_cbb_refresh_1228 import opened, row_at
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401


class Clock:
    """Advance only during a real, snapshot-bounded history read."""
    def __init__(self, monkeypatch, wall=.83, cpu=.03):
        self.elapsed = self.cpu = self.reads = 0
        real = store.history

        def paused(*args, **kw):
            self.elapsed += wall
            self.cpu += cpu
            self.reads += 1
            return real(*args, **kw)

        monkeypatch.setattr(store, "history", paused)
        monkeypatch.setattr(member_research, "time", self)
        monkeypatch.setattr(cbb_pending, "time", self)
        monkeypatch.setattr(cbb_pending, "process_time", lambda: self.cpu)

    def monotonic(self):
        return self.elapsed


@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("stale", [True, False])
def test_stalled_first_read_recovers_exact_log_without_prior_result(tmp_path, monkeypatch, app, stale):
    o = fixture(tmp_path, platform=app, stale=stale)
    tick = Clock(monkeypatch)
    env = fx.on("cbb")
    report = member.run(tmp_path, sports=["cbb"], now=fx.NOW, clock=tick.monotonic, env=env)
    counts = report["sports"]["cbb"]["counts"]
    assert counts["cbb_pending_wait_logs"] == counts["cbb_pending_logs"] == tick.reads == 1
    assert counts["withheld_transient"] == 1 and not counts["rows_joined"]
    row, = read(tmp_path, env=env, sport="cbb")["rows"]
    assert set(row) == {"row_id", "no_forecast", "quote", "offer", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert [g[-1] for g in row["research_log"]["games"]] == list(range(10, 22))
    assert row["research_log"]["history_at"] == fx.iso(fx.NOW)
    # A later correction is read on the next worker run, never from a
    # previous generation. The quote's expiry and revision are independent.
    put(tmp_path, [o], 8, app, "cbb")
    member.run(tmp_path, sports=["cbb"], now=fx.NOW + timedelta(seconds=8), clock=tick.monotonic, env=env)
    updated, = read(tmp_path, 9, env, "cbb")["rows"]
    assert updated["research_log"]["games"][0][-1] == 60 and tick.reads == 2
    assert updated["offer"]["revision"] == row["offer"]["revision"] and "forecast" not in updated


@pytest.mark.parametrize("wall,cpu,seconds", [(7, .01, 60), (.83, .75, 60), (.83, .02, 1)])
def test_no_log_past_outer_clock_cpu_or_publication_reserve(tmp_path, monkeypatch, wall, cpu, seconds):
    fixture(tmp_path, stale=True)
    tick = Clock(monkeypatch, wall, cpu)
    doc = member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"), clock=tick.monotonic, budget_s=seconds)
    assert doc["counts"]["cbb_pending_time_deferred"] == tick.reads == 1
    assert not doc["rows"] and not doc["counts"].get("cbb_pending_wait_logs")


@pytest.mark.parametrize("change", ["team", "date", "league", "roster", "event"])
def test_no_reload_after_identity_or_schedule_change(tmp_path, monkeypatch, change):
    o = fixture(tmp_path, stale=True)
    env = fx.on("cbb")
    member.run(tmp_path, sports=["cbb"], now=fx.NOW, env=env)
    assert read(tmp_path, env=env, sport="cbb")["rows"][0]["research_log"]
    if change == "team":
        o.update(team="ALA", opponent="USF")
    elif change == "date":
        o.update(start=fx.iso(fx.START + timedelta(days=1)))
    elif change == "league":
        o.update(player_id=o["player_id"].replace("cbb:", "wnba:"))
    else:
        path = tmp_path / "cbb" / ("rosters/58.json" if change == "roster" else "calendar/day.json")
        data = json.loads(path.read_bytes())
        group = data["players" if change == "roster" else "events"]
        group.append(dict(group[0], id="cbb:espn:111"))
        member.write(path, data)
    put(tmp_path, [o], 8, "underdog", "cbb")
    tick = Clock(monkeypatch)
    member.run(tmp_path, sports=["cbb"], now=fx.NOW + timedelta(seconds=8), env=env, clock=tick.monotonic)
    after = read(tmp_path, 9, env, "cbb")
    assert not any("research_log" in row or "forecast" in row for row in after["rows"])
    assert tick.reads == 0


def test_future_renewal_does_not_consume_current_missing_log_allowance(tmp_path, monkeypatch):
    tick = Clock(monkeypatch, wall=0)
    collect = cbb_pending.Pending.collect

    def delayed(self, events, players, at, memo, prior_games, end, **kw):
        assert not self.wait and self.joined

        def pause(pid):
            tick.elapsed += .83  # The joined market may already have its page in the reader.
            return prior_games(pid)

        return collect(self, events, players, at, memo, pause, end, **kw)

    monkeypatch.setattr(cbb_pending.Pending, "collect", delayed)
    opened(tmp_path)
    assert tick.elapsed == .83 and "research_log" not in row_at(tmp_path, 45)
