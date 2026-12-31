"""Current full-game player pages on a Dec 30 sized regular hockey board."""
from collections import Counter
from contextlib import contextmanager
from time import monotonic
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_market as skater
from sports.new_sports import member, member_research as mr, nhl_board_pages as pages, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_middle_pages_1230 import build, coverage, facts, NOW, at, seal
from sports.tests.test_pp_nhl_period_research_1226 import offer


SWITCH = "SPORTS_NHL_STANDARD_PINS_1230"
MARKETS = ((skater.STAT, skater.TITLE, 12.5), ("minutes", "Time On Ice", 13.5),
           ("faceoffs_won", "Faceoffs Won", 9.5))


@pytest.fixture
def regular(tmp_path, monkeypatch):
    root = tmp_path / "nhl"
    ud, _, events, roster, _ = facts()
    games, packets = details()
    boxes, split, raw, people = [], [], [], []
    for i in range(155):
        pid, name = f"nhl:nhl:{1000+i}", f"Player {i}"
        people.append(dict(roster[0], id=pid, name=name))
        box = dict(games[0], player_id=pid, stats=dict(games[0]["stats"], plus_minus=1))
        boxes.append(box)
        part = packets[0]
        split.append(dict(part, player_id=pid, context=dict(part["context"], base=splits.binding(box)),
                          stats={**part["stats"], "full_game:faceoffs_won":10}))
        markets = MARKETS
        if 6 <= i < 24:
            # The 30 linked offers lost by 18 players in the sample.
            markets = tuple(m for j,m in enumerate(MARKETS) if (j == 0 and i < 21)
                            or (j == 1 and i < 14) or (j == 2 and i >= 20))
            if i < 8:
                markets += (("plus_minus", "Plus Minus", .5),)
            if i == 6:
                markets += (("power_play_points", "Power Play Points", .5),)
        if i >= 24:
            markets = (("first_goal_scorer", "First Goalscorer", .5), ("plus_minus", "Plus Minus", .5),
                       ("power_play_points", "Power Play Points", .5))
        for j,(stat,label,line) in enumerate(markets):
            if i >= 24:
                o = dict(ud, player=name, player_id=ud["player_id"].replace("aa000011", f"{i:08x}"),
                         stat=stat, label=label, line=line, offer_id=f"{i}-{j}", observed_at=at(-26))
                seal(o)
            else:
                o = dict(offer("goals"), player=name, player_id=f"nhl:prizepicks:{3100+i}", stat=stat,
                         label=label, line=line, offer_id=str(64000+10*i+j), variant="standard",
                         scope="full_game", sides={s:{"multiplier":None} for s in ("over","under")})
            row = member._bare_row("nhl", wire.rid(o), o, NOW)
            raw.append(dict(row, link=dict(event_id=events[0]["id"], player_id=pid)))
    for i in range(11):
        # Same name as a warm player is not a current official link.
        o = dict(raw[1]["offer"], player=people[i+12]["name"], player_id=f"nhl:prizepicks:{8000+i}",
                 line=14.5, offer_id=str(90000+i))
        raw.append(member._bare_row("nhl", wire.rid(o), o, NOW))
    assert len(raw) == 452
    raw.extend(dict(offer=dict(offer(), player=f"Rated {i}", offer_id=f"rated-{i}", scope="full_game",
                               variant="standard"), forecast={"untouched":True},
                    identity={"player_id":f"nhl:nhl:{20000+i}", "event_id":events[0]["id"]})
               for i in range(572))
    store.append(root/"history.db", boxes)
    store.append(root/"splits"/"history.db", split)
    monkeypatch.setattr(mr.discover, "load", lambda *a: (events, people))
    return root, raw, people


@pytest.mark.parametrize("touch", [False, True])
def test_short_interrupted_batch_cannot_hide_exact_current_standard_pages(regular, monkeypatch, touch):
    root, raw, people = regular
    assert len(raw) == 1024
    n, reference, _ = build(regular, 60)
    assert n == 452
    saved = {p:p.read_bytes() for p in (root/pages.NAME, root/"splits"/pages.NAME)}
    if touch:
        coverage(regular, 1)
    original, plan = store.history_batch, pages.Pages.plan
    cold = {p["id"] for p in people[:6]}

    def replay(enabled):
        for p, data in saved.items():
            p.write_bytes(data)
        start, elapsed, reads = monotonic(), [0.], []

        @contextmanager
        def delayed(**options):
            with original(**options) as get:
                def read(path, sport, pid, limit, *, as_of):
                    reads.append((path.parent.name, pid))
                    elapsed[0] += 1.62
                    return get(path, sport, pid, limit, as_of=as_of)
                def interrupted(path, ids, stamp, deadline):
                    assert len(ids) == 24 and set(ids[:6]) == cold
                    elapsed[0] += 1.85
                read.__dict__ = get.__dict__
                read.prime_nhl = interrupted
                yield read

        planned = set()

        def incomplete(self, players, end):
            planned.add(self.path)
            for pid in cold:
                self.slots.pop(pid, None)
            plan(self, players, end)

        with monkeypatch.context() as mp:
            mp.setenv(SWITCH, str(int(enabled)))
            mp.setattr(store, "history_batch", delayed)
            mp.setattr(mr, "time", SimpleNamespace(monotonic=lambda: start+elapsed[0]))
            mp.setattr(pages, "time", mr.time)
            mp.setattr(pages.Pages, "plan", incomplete)
            n, rows, metrics = build(regular, 60)
            assert planned == {root / "history.db", root / "splits" / "history.db"}
        return n, rows, metrics, reads, elapsed[0]

    old, before, prior, calls, wall = replay(False)
    new, current, after, now, elapsed = replay(True)
    assert new == old+30 and len(calls) == 12 and calls == now and wall == elapsed
    assert before[:18] == current[:18] and before[48:] == current[48:]
    assert all("research_log" not in r for r in before[18:48])
    assert current[18:48] == reference[18:48]
    assert all("link" not in r for r in current[441:452]) and current[441:452] == before[441:452]
    assert Counter(r["offer"]["stat"] for r in current[18:48]) == {
        skater.STAT:15, "minutes":8, "faceoffs_won":4, "plus_minus":2, "power_play_points":1}
    assert all(skater.checked(r) for r in current[18:48] if r["offer"]["stat"] == skater.STAT)
    for db in ("boxes", "splits"):
        key = "nhl_board_"+db+"_prime_skipped"
        assert prior[key] == after[key] == 131
    # A ready source page still cannot settle ambiguous or wrong-role identities.
    people[6]["role"] = "G"
    people.append(dict(people[7], id="nhl:nhl:70707"))
    _, refused, _, _, _ = replay(True)
    assert "research_log" not in refused[18] and "research_log" not in refused[22]


def test_schedule_hint_never_reads_renews_or_survives_the_source_pin(regular, monkeypatch):
    root, _, people = regular
    assert build(regular, 60)[0] == 452
    coverage(regular, 1)
    ids = [p["id"] for p in people]
    pid, path = ids[6], root/"history.db"
    plan = pages.Pages.plan

    def partial(self, players, end):
        for player in ids[:6]:
            self.slots.pop(player, None)
        plan(self, players, end)

    monkeypatch.setattr(pages.Pages, "plan", partial)
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl = lambda *a: None
        start = monotonic()
        # This test needs a pinned, partially planned page. Disk contention
        # must not skip the setup and accidentally test the cold path.
        monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: start))
        slate = pages.Slate(read, at(60), start+11)
        slate.prime(path, ids, start+2.8)
        page = slate.files[path]
        assert page.padded and pid not in slate.primed(path)
        sql = []
        page.source.con.set_trace_callback(sql.append)
        assert slate.padded_hint(path, pid) and not slate.padded_hint(path, ids[0])
        assert not slate.padded_hint(path, ids[-1])  # still in the original ready set
        stamp, mark, snapshot, frame = page.slots[pid]
        assert page.source.stamp != snapshot and page.source.marks[pid] == mark
        page.source.marks[pid] = [mark[0]+1, mark[1]+1, mark[2]]
        assert not slate.padded_hint(path, pid)  # even a correction with the same clock
        page.source.marks[pid] = mark
        page.slots[pid] = page.now-pages.LIFE, mark, snapshot, frame
        assert not slate.padded_hint(path, pid)
        page.slots[pid] = stamp, mark, snapshot, frame
        assert slate.padded_hint(path, pid)
        slate.left = 0
        assert not slate.padded_hint(path, pid) and not sql
        slate.left = .1
        page.source.con.rollback()
        assert not slate.padded_hint(path, pid)
