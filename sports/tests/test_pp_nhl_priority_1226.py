"""PrizePicks NHL late period histories share raw reads without changing the first pass."""
from copy import deepcopy
from types import SimpleNamespace

from sports.new_sports import member_research as mr
from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_period_research_1226 import (
    ASOF, AT, NEXT, NOW, attach, enabled, offer, rows, setup,  # noqa: F401
)


def _entry(pid, stat="shots_on_goal", *, period=False, **changes):
    o = offer(stat if period else "shots_on_goal", player_id=f"nhl:prizepicks:{pid + (90000 if period else 10000)}",
              player=f"Player {pid}", scope="first_period" if period else "full_game")
    o.update(stat=stat, **changes)
    return dict(offer=o, **({"price_ladder_only": True} if period else {}))


def test_pp_raw_cache_bounded_with_or_without_reservations():
    for n in (0, 1, 48, 80):
        pinned = set()
        fetch, caches = mr._nhl_readers(object_for, 96, pinned, n)
        old = []
        for i in range(400):
            if i < n:
                pinned.add(i)
                old.append(fetch(i))
            fetch(i)
        assert sum(part.cache_info().maxsize for part in caches) == 96
        assert sum(part.cache_info().currsize for part in caches) <= 96
        assert all(fetch(i) is saved for i, saved in enumerate(old))
        next_pass, _ = mr._nhl_readers(object_for, 96, pinned, n)
        assert all(next_pass(i) is not saved for i, saved in enumerate(old))


def object_for(_):
    return object()


def test_pp_only_full_sequence_is_immutable_even_with_repeat_dates():
    full = [_entry(i, "power_play_points") for i in range(150)]
    full.extend(_entry(i, event_id="nhl:prizepicks:902") for i in range(25))
    late = [_entry(i, period=True) for i in reversed(range(150))]
    source = full + late
    before = deepcopy(source)
    ordered, keep = mr._pp_tail(source)
    assert ordered[:len(full)] == full
    assert sorted(map(id, source)) == sorted(map(id, ordered))
    assert len(keep) <= 80 and all(r["offer"]["player_id"] in keep for r in full[:25])
    assert source == before
    for extra in (dict(full[0], forecast={}), _entry(1, platform="underdog"),
                  _entry(1, role=None), _entry(0,player_id="nhl:prizepicks:999999")):
        mixed = [extra] + source
        assert mr._pp_tail(mixed) == (mixed, ())


def test_aliases_hint_the_same_page_but_do_not_change_a_single_offer():
    first = _entry(4, player="Rénee Example", team="NJD", role="F")
    second = _entry(4, "power_play_points", player="RENEE EXAMPLE", team="NJ", role="C")
    third = _entry(4, period=True, player="Renee Example", team="NJD", role="LW")
    original = deepcopy([first, second, third])
    ordered, keep = mr._pp_tail([first, second, third])
    assert keep == {first["offer"]["player_id"]} and third["offer"]["player_id"] not in keep
    assert ordered == original
    assert mr._pp_hint(second["offer"]) == mr._pp_hint(first["offer"]) == mr._pp_hint(third["offer"])


def test_pp_under_disk_pressure_real_join_full_first_and_no_history_reuse(tmp_path,monkeypatch):
    # 133 full-game page reads at 22.5 ms apiece leave 7.5 ms of the optional
    # three seconds. Returning to an early skater should need no additional reads.
    path = tmp_path / "nhl"
    (path/"splits").mkdir(parents=True)
    for folder in (path, path/"splits"):
        (folder/"history.db").touch()
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1,aliases=["AAA"]),dict(id=2,aliases=["BBB"])])
    players = [dict(sport="nhl", name=f"Player {i}", id=f"nhl:nhl:{i}", team_id=1,
                    observed_at=AT, role="D") for i in range(4,136)]
    monkeypatch.setattr(mr.discover, "load", lambda *args: ([event],players))
    monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226","1")
    base, split = details()
    full = [_entry(i,stat) for i in range(4,136) for stat in ("goals","assists","shots_on_goal")]
    full.insert(0,_entry(4,"power_play_points"))
    late = [_entry(4,stat,period=True) for stat in ("goals","assists","points","shots_on_goal")]
    # A different skater in the supplier's first period queue comes first by ID.
    cold = _entry(5,period=True,player_id="nhl:prizepicks:80005")
    # A colliding name cannot supply a proof when the team or game is wrong.
    wrong = _entry(4,period=True,opponent="WWW",teams=["AAA","WWW"])
    def run(*, old=False, blank=False, slow=False):
        calls=[]; now=[0.0]; metrics={}
        def read(filename,sport,pid,limit,*,as_of):
            assert limit==40 and as_of==ASOF
            is_split=filename.parent.name=="splits"
            calls.append((pid,is_split))
            if slow:
                now[0]+=.0225
            if blank or pid!="nhl:nhl:4":
                return []
            return split if is_split else base
        data=deepcopy([*late,wrong,cold,*full])
        with monkeypatch.context() as m:
            m.setattr(mr,"time",SimpleNamespace(monotonic=lambda:now[0]))
            if old:
                m.setattr(mr,"_pp_tail",lambda rows:(rows,()))
            mr._attach(path,"nhl",data,ASOF,1_000_000,3,read,metrics=metrics,nhl_prices=True)
        return data,calls,metrics
    fast, cold_reads, _ = run(old=True)
    current, hot_reads, _ = run()
    assert fast == current and len(hot_reads) < len(cold_reads)
    assert all("research_log" in row and row["research_log"]["scope"]=="first_period" for row in current[:4])
    assert all(not row.get("research_log") for row in current[4:6])
    baseline, old_reads, _ = run(old=True, slow=True)
    fresh, reads, metrics = run(slow=True)
    assert fresh[6:]==baseline[6:]==fast[6:]
    assert reads[:133] == old_reads[:133]
    assert not any(row.get("research_log") for row in baseline[:4])
    assert fresh[:4]==current[:4]
    assert metrics["nhl_1p_attempted"] >= 4
    assert not any(row.get("research_log") for row in run(blank=True)[0])


def test_period_attempts_are_separate_from_source_absence_and_timeout(tmp_path,monkeypatch):
    setup(tmp_path,monkeypatch)
    asks = [offer(), offer("goals"), offer("points")]
    ok = attach(tmp_path,asks)
    assert len(rows(ok,NOW))==3
    assert all(ok["counts"]["nhl_pp_1p_"+k]==3 for k in ("candidates","attempted","logs"))
    starved = attach(tmp_path,asks,seconds=0)
    assert len(rows(starved))==3
    assert starved["counts"]["nhl_pp_1p_time_deferred"]==3
    assert starved["counts"]["nhl_pp_1p_attempted"]==starved["counts"]["nhl_pp_1p_logs"]==0
    # Failed identity is attempted but never counted as a deferral.
    setup(tmp_path,monkeypatch,fault="role")
    rejected = attach(tmp_path,asks)
    assert rejected["counts"]["nhl_pp_1p_attempted"]==3 and rejected["counts"]["nhl_pp_1p_logs"]==0
    assert "nhl_pp_1p_time_deferred" not in rejected["counts"]
    assert all("research_log" not in r for r in rows(rejected))
