"""A cold PP pass must not strand already-pinned NHL players behind slow disk reads."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member, member_research as mr, nhl_pp_keep, nhl_sources, nhl_window
from sports.new_sports import price_options, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import db  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, START, item, offer, rows


def _slate(db, monkeypatch):
    # 153 skaters play within the hour (594 full + 286 first periods).
    # 270 play later (786 + 418). Provider rows arrive by market, not skater.
    events, roster = mr.discover.load()
    soon = wire.iso(NOW.timestamp() + 720)
    events.append(dict(events[0], id="nhl:nhl:901", start=soon))
    monkeypatch.setattr(mr.discover, "load", lambda *args: (events, roster))
    boxes, facts = details()
    base, extra, offers, players, owner = [], [], [], [], {}
    for i in range(423):
        pid = f"nhl:nhl:{4000+i}"
        name = "Roster Player" + chr(65 + i // 26) + chr(65 + i % 26)
        players.append(pid)
        roster.append(dict(roster[0], id=pid, name=name, team_id=2 if i == 101 else 1))
        if i == 102:
            roster.append(dict(roster[-1], id="nhl:nhl:9999"))
        # Alternate the scorer and the assisting skater to expose borrowed values.
        box, split = dict(boxes[i % 2], player_id=pid), facts[i % 2]
        base.append(box)
        extra.append(dict(split, player_id=pid, context=dict(split["context"], base=splits.binding(box))))
        full = (4 if i < 135 else 3) if i < 153 else (3 if i < 399 else 2)
        first = 2 if i < 133 or 153 <= i < 301 else 1
        lines = [dict(offer("goals", scope="full_game"), stat=k, label=k.replace("_", " ").title())
                 for k in ("goals", "assists", "shots_on_goal", "power_play_points")[:full]]
        lines += [offer(k) for k in ("shots_on_goal", "goals")[:first]]
        for j, line in enumerate(lines):
            if i < 153:
                line.update(start=soon, event_id="nhl:prizepicks:902")
            # A separate provider ID for the period must still prove its identity.
            line.update(player=name, player_id=f"nhl:prizepicks:{(3000 if j < full else 9000)+i}",
                        offer_id=str(20000 + 10 * i + j))
            owner[line["offer_id"]] = i
            offers.append(line)
    store.append(db / "history.db", base)
    store.append(db / "splits" / "history.db", extra)
    return sorted(offers, key=lambda o: (o["scope"], o["stat"])), players, owner


@pytest.mark.parametrize("enabled", [False, True], ids=["old_order", "paired"])
def test_three_cold_passes_use_the_primary_pages_for_each_exact_market(db, monkeypatch, enabled):
    monkeypatch.setenv("SPORTS_NHL_PP_COLD_PAIRS_1231", str(int(enabled)))
    for flag in ("SPORTS_NHL_PP_KEEP_1227", "SPORTS_NHL_SHARED_PAGES_1226", "SPORTS_NHL_PP_BATCH_1226",
                 "SPORTS_NHL_PP_RESIDENT_1227", "SPORTS_NHL_PP_TURNS_1230", "SPORTS_NHL_PP_WINDOW_1229"):
        monkeypatch.setenv(flag, "1")
    offers, players, owner = _slate(db, monkeypatch)
    held = players[25:153]
    required = {key for key, i in owner.items() if players[i] in held and i not in (101, 102)}
    assert len(required) == 718
    first = {key for key, i in owner.items() if i == 0}
    tick, misses, traces = [0.0], [], []
    clock = SimpleNamespace(monotonic=lambda: tick[0])
    single, lookup = nhl_sources.Window.single, nhl_pp_keep.Kept.lookup

    def timed(self, pid, cutoff):
        if pid not in self.players:
            assert tick[0] < 3.
            misses.append(pid)
            tick[0] += .100
        return single(self, pid, cutoff)

    def stalled(window, group, cutoff, deadline):
        # Even eight such cold reads cannot finish within the 240 ms batch.
        assert len(group) >= 8 and deadline - tick[0] <= .241
        tick[0] = deadline
        return {}

    def checked(self, *args, **kwargs):
        tick[0] += .0002
        cpu[0] += .0002
        return lookup(self, *args, **kwargs)

    cpu = [0.]
    monkeypatch.setattr(mr, "process_time", lambda: cpu[0])
    for mod in (mr, nhl_pp_keep, price_options, nhl_window):
        monkeypatch.setattr(mod, "time", clock)
    monkeypatch.setattr(nhl_window, "pp_batch", stalled)
    monkeypatch.setattr(nhl_sources.Window, "single", timed)
    monkeypatch.setattr(nhl_pp_keep.Kept, "lookup", checked)
    previous = set()
    for elapsed in (0, 90, 180):
        now = NOW + timedelta(seconds=elapsed)
        at, seen = member._iso(now), wire.iso(now.timestamp() - 1)
        pages = {}
        with store.history_batch(reuse_nhl=True) as read:
            read.collect_nhl_splits(db / "splits" / "history.db", at)
            for path in (db / "history.db", db / "splits" / "history.db"):
                read.prime_nhl(path, held, at, tick[0] + 5)
            read.bind_nhl(pages, at, False)
        assert len(pages) == 2 and all(set(p[2]) == set(held) for p in pages.values())
        block = dict(sport="nhl", platform=wire.PP, seen=seen, main={},
                     other=[item(dict(o, observed_at=seen)) for o in offers])
        doc = dict(sport="nhl", rows=[], counts={}, feeds={wire.PP: dict(at=seen, state="ok")})
        tick[0] = 0.
        misses.clear()
        price_options.attach(doc, {wire.PP: block}, now, member.MAX_BYTES, directory=db,
                             seconds=3, nhl_handoff=pages)
        c = doc["counts"]
        assert not pages and c["nhl_pp_candidates"] == 2084 and c["nhl_pp_1p_candidates"] == 704
        assert tick[0] <= 3.101 and len(misses) <= 30 and not set(held).intersection(misses)
        assert c["nhl_pp_fact_hits"] == len(previous)
        assert len(price_options._encode(doc["research_prices"])) <= wire.MAX_WIRE
        shown = rows(doc, now)
        assert [r["offer"]["offer_id"] for r in shown] == [o["offer_id"] for o in offers]
        current = set()
        for row in shown:
            o = row["offer"]
            i = owner[o["offer_id"]]
            assert not {"forecast", "units"}.intersection(row)
            if row.get("research_log"):
                assert i not in (101, 102)  # Wrong team and ambiguous roster alias, both resident.
                assert row["link"] == dict(player_id=players[i], event_id="nhl:nhl:901" if i < 153 else "nhl:nhl:900")
                log = row["research_log"]
                assert (log["stat"], log["scope"]) == (o["stat"], o["scope"])
                scorer = 1 - i % 2
                if o["scope"] == "first_period":
                    assert nhl_period.checked(o, log, at) and "point" not in log
                    value = scorer
                else:
                    value = {"goals": scorer, "assists": 1 - scorer, "shots_on_goal": 2 * scorer,
                             "power_play_points": 1}[o["stat"]]
                assert log["games"] == [["nhl:nhl:2025020412", START, 2, value]]
                current.add(o["offer_id"])
        assert len(current) == c["nhl_pp_sent_logs"]
        assert first <= current and len(current) > len(previous)
        traces.append((len(current), c["nhl_pp_1p_sent_logs"], c["nhl_pp_fact_hits"],
                       c.get("nhl_pp_reused_box", 0), c.get("nhl_pp_reused_detail", 0),
                       len(misses), len(required - current), len(previous - current)))
        previous = current
    # Total, periods, saved hits, handoff box/split counts, cold reads, missing primary lines, dropped.
    if not enabled:
        assert traces[0] == (87, 28, 0, 0, 0, 30, 718, 0), str(traces)
        assert all(missing == dropped == 0 for *_, missing, dropped in traces[1:]), str(traces)
        return
    assert all(missing == dropped == 0 for *_, missing, dropped in traces), str(traces)
    assert traces[0][3:5] == (126, 126), str(traces)
