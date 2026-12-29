"""A slow but productive CBB worker may finish current games, not renew proofs."""
from datetime import timedelta
import json
from uuid import UUID

import pytest

from sports.new_sports import cbb_pending, member, member_research, store
from sports.tests.test_cbb_pending_1228 import fixture
from sports.tests.test_current_quotes_1213 import clean, fx, put  # noqa: F401
from sports.tests.test_new_sports_shadow_1211 import game


@pytest.fixture
def slate(tmp_path):
    # One stale pending PP quote plus five ordinary markets for each of 80
    # other players. Real roster, identity, revision and SQLite selectors.
    stale = fixture(tmp_path, platform="prizepicks", stale=True)
    path = tmp_path / "cbb" / "rosters" / "58.json"
    roster = json.loads(path.read_bytes())
    boxes, offers = [], []
    for i in range(80):
        pid = str(60000 + i)
        name = "Taylor Player" + chr(97 + i // 26) + chr(97 + i % 26)
        roster["players"].append(dict(id="cbb:espn:" + pid, sport="cbb", team_id="58", name=name, role="G",
                                      observed_at=roster["observed_at"], context={"status": {"type": "active"}}))
        for j in range(6):
            boxes.append(dict(game(pid, j, sport="cbb", event=f"cbb:espn:{7155+j}"),
                              name=name, team="USF", opponent="ALA"))
        late = fx.iso(fx.NOW + timedelta(seconds=1))
        boxes.append(dict(boxes[-6], observed_at=late, known_at=late, stats=dict(boxes[-6]["stats"], pts=60)))
        book = "prizepicks" if i < 40 else "underdog"
        provider = pid if i < 40 else str(UUID(int=60000 + i))
        for stat in ("points", "rebounds", "assists", "threes", "pra"):
            oid = str(10000 + len(offers)) if i < 40 else str(UUID(int=100000 + len(offers)))
            offers.append(dict(stale, offer_id=oid, player=name, platform=book, event_id=f"cbb:{book}:234",
                               player_id=f"cbb:{book}:{provider}", stat=stat))
    member.write(path, roster)
    store.append(tmp_path / "cbb" / "history.db", boxes)
    put(tmp_path, [*offers[:200], stale], 0, "prizepicks", "cbb")
    put(tmp_path, offers[200:], 0, "underdog", "cbb")
    return tmp_path


class Clock:
    def __init__(self, patch, wall=7.05, cpu=2., after=120, pause=None):
        self.t = self.cpu = 0.
        self.proofs, self.reads = [], []
        self.wall, self.used, self.after = wall, cpu, after
        history = store.history

        def read(path, sport, pid, *args, **kwargs):
            self.reads.append(pid)
            result = history(path, sport, pid, *args, **kwargs)
            if pause and len(self.reads) == pause[0]:
                self.t += pause[1]
                self.cpu += pause[2]
            return result

        patch.setattr(store, "history", read)
        for mod in (member_research, cbb_pending):
            patch.setattr(mod, "time", self)
            patch.setattr(mod, "process_time", lambda: self.cpu)

    def monotonic(self):
        return self.t

    def observe(self, row, proof, at):
        self.proofs.append(row["row_id"])
        if len(self.proofs) == self.after:
            self.t, self.cpu = self.wall, self.used


def run(root, patch, *, enabled="1", deadline=42., seconds=60., **kw):
    with patch.context() as p:
        tick = Clock(p, **kw)
        env = dict(fx.on("cbb"), SPORTS_CBB_FORM_WAIT_1229=enabled, SCOUT_MEMBER_WORKLOAD="0")
        doc = member.build(root, "cbb", now=fx.NOW, env=env, clock=tick.monotonic, form_deadline=deadline,
                           budget_s=seconds, cbb_proofs=tick, college_proofs=tick)
        assert not doc["counts"].get("research_unavailable"), doc["counts"]
        assert doc["counts"]["cbb_box_reads"] == len(tick.reads) == len(set(tick.reads))
        return doc["rows"], doc["counts"], tick


@pytest.mark.parametrize("finish,added", [(7.1, 280), (10.1, 0)])
def test_pause_after_card_selection_cannot_renew_or_miss_cutoff(slate, monkeypatch, finish, added):
    select = member_research.research.card

    def delayed(*args, **kwargs):
        card = select(*args, **kwargs)
        clock = member_research.time
        if len(clock.reads) == 25 and clock.t < 7:
            clock.t = finish
        return card

    monkeypatch.setattr(member_research.research, "card", delayed)
    rows, counts, tick = run(slate, monkeypatch, wall=6.8)
    assert len(tick.proofs) == 120 and counts.get("cbb_wait_logs", 0) == added
    assert ("research_log" in rows[120]) == bool(added)
    assert counts["cbb_time_deferred"] == (0 if added else 281)


def test_same_reader_and_cutoff_no_extra_projections_or_renewals(slate, monkeypatch):
    fast, _, fast_tick = run(slate, monkeypatch, wall=.9, cpu=.1, enabled="0")
    classic, counts, tick = run(slate, monkeypatch, enabled="0")
    assert len(classic) == 400 and counts["research_logs"] == 120, counts
    assert counts["history_time_deferred"] == 280 and counts["cbb_pending_time_deferred"] == 1
    rows, counts, slow = run(slate, monkeypatch)
    assert len(rows) == len(fast) == counts["research_logs"] == 401, counts
    assert counts["cbb_wait_logs"] == 280 and counts["cbb_pending_finish_logs"] == 1
    assert counts["cbb_elapsed_ms"] == 7050 and counts["cbb_cpu_ms"] == 2000
    assert counts["cbb_cutoff_ms"] == 10000 and counts["cbb_time_deferred"] == 0
    assert slow.reads == fast_tick.reads and len(slow.reads) == 81
    assert slow.proofs == tick.proofs and len(slow.proofs) == 120 and len(fast_tick.proofs) == 401
    assert rows[:120] == classic[:120] and rows[-1] == fast[-1]
    assert sum(r["offer"]["platform"] == "underdog" and "research_log" in r for r in rows) == 200
    assert "point" in fast[120]["research_log"] and fast[120]["research_log"]["games"][0][-1] == 12
    for row, warm in zip(rows, fast):
        assert row["research_log"]["games"] == warm["research_log"]["games"]
        assert row["offer"] == warm["offer"] and row["quote"] == warm["quote"] and "forecast" not in row
    assert all("point" not in r["research_log"] and "meetings" not in r for r in rows[120:])
    assert rows[-1]["research_log"]["games"][0][-1] == 10
    assert rows[-1]["quote"]["missing_reason"] == "refresh_pending"


@pytest.mark.parametrize("params", [
    {"deadline": 36.}, {"deadline": None}, {"seconds": 7.}, {"wall": 10.}, {"cpu": 7.}, {"after": 1},
])
def test_no_progress_no_headroom_or_cpu_cap(slate, monkeypatch, params):
    rows, counts, tick = run(slate, monkeypatch, **params)
    n = params.get("after", 120)
    assert counts["research_logs"] == n and len(tick.proofs) == n
    assert counts["cbb_time_deferred"] == 401 - n and len(rows) == 400
    assert not counts.get("cbb_wait_logs") and not counts.get("cbb_pending_logs")


@pytest.mark.parametrize("pause", [(25, .5, .01), (25, .1, 5.)])
def test_partial_room_rechecked_after_sql(slate, monkeypatch, pause):
    rows, counts, tick = run(slate, monkeypatch, deadline=36.5, pause=pause)
    assert counts["cbb_cutoff_ms"] == 7500
    assert len(tick.reads) == 25 and counts["research_logs"] == 120
    assert len(rows) == 400 and counts["cbb_time_deferred"] == 281


@pytest.mark.parametrize("pause", [(81, .8, .75), (81, 3., .01), (81, .1, 5.)])
def test_pending_owns_no_new_cpu_or_future_renewal(slate, monkeypatch, pause):
    rows, counts, tick = run(slate, monkeypatch, pause=pause)
    assert len(rows) == counts["research_logs"] == 400
    assert counts["cbb_pending_time_deferred"] == 1 and not counts.get("cbb_pending_finish_logs")
    assert len(tick.proofs) == 120


def test_late_sql_starts_on_time_and_may_only_return_games(slate, monkeypatch):
    # The 25th athlete's read starts at 6.8s and finishes after seven.
    rows, counts, tick = run(slate, monkeypatch, wall=6.8, pause=(25, .5, .01))
    assert counts["cbb_wait_logs"] == 280 and len(tick.proofs) == 120
    assert rows[120]["research_log"]["games"][0][-1] == 12 and "point" not in rows[120]["research_log"]
    rows, counts, tick = run(slate, monkeypatch, wall=6.8, pause=(25, 3.2, .01))
    assert counts["cbb_time_deferred"] == 281 and len(tick.proofs) == 120
    assert len(tick.reads) == 25 and "research_log" not in rows[120]


def test_forecasts_alt_prices_and_conflicting_links_are_never_added(slate, monkeypatch):
    regular, _, _ = run(slate, monkeypatch, enabled="0")
    for r in regular:
        r.pop("research_log", None)
        r.pop("meetings", None)
    for change in ({"forecast": {"original": True}}, {"price_ladder_only": True}, {"_ladder_key": "x"}):
        with monkeypatch.context() as patch:
            clock = Clock(patch)
            rows = [dict(r) for r in regular]
            rows[-1].update(change)
            metrics = {}
            count = member_research.attach(slate / "cbb", "cbb", rows, fx.iso(fx.NOW), 900000, 60,
                                           metrics=metrics, form_deadline=42, college_proofs=clock)
            assert count == 120 and not metrics.get("cbb_wait_logs")
            assert all(rows[-1][k] == v for k, v in change.items())
    clock = Clock(monkeypatch)
    regular[-1]["link"] = {"player_id": "cbb:espn:777"}
    regular.append(dict(regular[0], forecast={"original": True}))
    metrics = {}
    count = member_research.attach(slate / "cbb", "cbb", regular, fx.iso(fx.NOW), 900000, 60,
                                   metrics=metrics, form_deadline=42, college_proofs=clock)
    assert count == 399 and "research_log" not in regular[-2]
    assert regular[-1]["forecast"] == {"original": True} and "meetings" not in regular[-1]
    assert metrics["meetings_deferred"] == 1
