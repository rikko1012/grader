"""A second CFB price turn must still prove the offer, player and both source generations."""
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire, pp_final
from sports.new_sports import cfb_pp_facts as facts, member, member_research, nhl_sources, price_options, splits, store
from sports.tests.test_cfb_pp_history_1226 import ASOF, AT, EID, NEXT, PID, boxes, offer

NOW = datetime.fromisoformat(ASOF)


@pytest.fixture
def slate(tmp_path, monkeypatch):
    for key in ("SCOUT_PP_PERIOD_PRICES", "SCOUT_PP_LADDERS", "SCOUT_RESEARCH_1220", "SPORTS_CFB_WINDOW_REUSE",
                "SPORTS_CFB_LARGE_SLATE_1226", "SPORTS_CFB_GROUP_HISTORY_1217", "SPORTS_CFB_PP_FACTS_1228"):
        monkeypatch.setenv(key, "1")
    folder = tmp_path / "cfb"
    event = dict(sport="cfb", id=EID, source="espn", observed_at=AT, start=NEXT, status="scheduled",
                 teams=[dict(id="1", aliases=["AAA"]), dict(id="2", aliases=["BBB"])])
    player = dict(sport="cfb", id=PID, name="Example", team_id="1", observed_at=AT, role="WR")
    players, events = [player], [event]
    monkeypatch.setattr(member_research.discover, "load", lambda *args: (events, players))
    main = [dict(row, observed_at=AT) for row in boxes()[:8]]
    detail = [splits._detail(row, {"first_half:rec_yds": 12+n, splits.ANYTIME: n % 2}, AT)
              for n, row in enumerate(main)]
    for row in detail:
        row["context"]["pp_td_proof"] = "espn.scorer.1"
    store.append(folder / "history.db", main)
    store.append(folder / "splits" / "history.db", detail)
    return folder, events, players


def publish(slate, seconds=0, *, count=400, change=None, ladder=False, earlier=None, budget=3):
    folder, _, _ = slate
    now = NOW + timedelta(seconds=seconds)
    seen = (now - timedelta(seconds=1)).isoformat()
    doc = dict(sport="cfb", rows=[], counts={}, feeds={wire.PP:dict(state="ok", at=seen)})
    if earlier:
        doc["rows"].append(dict(offer=offer(stat="rush_yds", offer_id="109", observed_at=seen),
                                row_id="lock", source_lock=earlier))
    items = []
    # The unlinked tail reaches the large price path but can never supply a log.
    for index in range(count):
        fields = [{}, dict(scope="first_half", stat="rec_yds", label="Receiving Yards"),
                  dict(stat=pp_final.ANY, label="Anytime TDs")]
        attrs = fields[index] if index < 3 else dict(player="Unlisted", player_id=f"cfb:prizepicks:{3000+index}")
        attrs.update(offer_id=str(9000+index), observed_at=seen)
        if index < 3 and change:
            attrs.update(change)
        o = offer(**attrs)
        choices = [["demon", o["line"], 1]]
        if ladder:
            choices.append(["demon", 9.5, 1])
        items.append([wire.pack(o), [wire.seal(o, choices), choices], None])
    source = dict(platform=wire.PP, sport="cfb", seen=seen, main={}, other=items)
    price_options.attach(doc, {wire.PP: source}, now, member.MAX_BYTES, directory=folder, seconds=budget)
    written = doc.get("research_prices", {}).get(wire.PP, {}).get("other", [])
    assert len(written) == count
    assert all(v[:2] == original[:2] for v, original in zip(written, items))
    return doc["counts"], [wire.extra("cfb", seen, entry, now.timestamp())[0] for entry in written[:3]]


def test_unchanged_terminal_sources_skip_queries_but_recompute_each_offer(slate, monkeypatch):
    counts, previous = publish(slate)
    assert counts["cfb_pp_facts_kept"] == counts["cfb_pp_logs"] == 3
    path = slate[0] / facts.NAME
    assert path.stat().st_size <= facts.LIMIT
    assert all(t not in path.read_bytes() for t in (b"point", b"forecast", b"price", b"grade", b"projection"))
    monkeypatch.setattr(nhl_sources.Window, "single", lambda *a: pytest.fail("repeat source read"))
    import history_point
    calculate = history_point.estimate
    estimates = []
    def count(*args, **kw):
        estimates.append(kw.get("before"))
        return calculate(*args, **kw)
    monkeypatch.setattr(history_point, "estimate", count)
    # The two real receipts were 269 seconds apart.
    counts, after = publish(slate, 269)
    assert counts["cfb_pp_fact_hits"] == counts["cfb_pp_facts_kept"] == 3
    assert counts["cfb_pp_box_reads"] == counts["cfb_pp_detail_reads"] == 0
    assert len(estimates) == 3
    for row, old in zip(after, previous):
        assert row["research_log"] == old["research_log"]
        assert row["quote"]["evaluated_at"] != old["quote"]["evaluated_at"]
        assert set(row).isdisjoint({"forecast", "units", "grade", "policy", "join"})
    assert pp_final.checked(after[2]) == []


@pytest.mark.parametrize("kind", ("main", "splits"))
def test_new_wal_generation_rejects_old_games(slate, kind):
    assert publish(slate)[0]["cfb_pp_logs"] == 3
    path = (slate[0] if kind == "main" else slate[0] / "splits") / "history.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("DELETE FROM observations")
        db.commit()
        counts, rows = publish(slate, 60)
        assert counts["cfb_pp_fact_hits"] == counts["cfb_pp_logs"] == int(kind == "splits")
        assert all("research_log" not in row for row in rows[1:])


@pytest.mark.parametrize("future", ("start", "observed", "import"))
def test_input_not_readable_yet_cannot_freeze_a_history(slate, future):
    later = (NOW+timedelta(seconds=30)).isoformat()
    with closing(sqlite3.connect(slate[0] / "splits" / "history.db")) as db, db:
        if future == "import":
            db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE rowid=1", (later,))
        else:
            db.execute(f"UPDATE observations SET {future}=? WHERE rowid=1", (later,))
    counts, old = publish(slate)
    assert counts["cfb_pp_facts_kept"] == 1 and len(old[1]["research_log"]["games"]) == 7
    counts, current = publish(slate, 60)
    assert counts["cfb_pp_fact_hits"] == 1 and len(current[1]["research_log"]["games"]) == 8


@pytest.mark.parametrize("issue", ("offer", "revision", "price", "ladder", "role", "player", "duplicate",
                                   "missing", "team", "schedule", "before", "gap", "corrupt", "off", "window",
                                   "empty", "smaller", "new_lock", "expired", "no_budget"))
def test_no_reuse_across_changed_or_unavailable_offer(slate, monkeypatch, issue):
    folder, events, players = slate
    publish(slate)
    changes = {"offer": dict(player_id="cfb:prizepicks:777"), "revision": dict(revision="b"*64),
               "price": dict(line=2.5)}
    if issue == "role":
        players[0]["role"] = "TE"
    if issue == "player":
        players[0]["id"] = "cfb:espn:45"
    if issue == "duplicate":
        players.append(dict(players[0], id="cfb:espn:45"))
    if issue == "missing":
        players.clear()
    if issue == "team":
        players[0]["team_id"] = "2"
    if issue == "schedule":
        events[0]["start"] = wire.iso(wire.ts(NEXT)-30)
    if issue == "corrupt":
        (folder / facts.NAME).write_bytes(b"x"*64)
    if issue in ("off","window"):
        monkeypatch.setenv("SPORTS_CFB_PP_FACTS_1228" if issue == "off" else "SPORTS_CFB_WINDOW_REUSE", "0")
    if issue in ("empty", "smaller"):
        publish(slate, 10, count=0 if issue == "empty" else 2)
    if issue == "expired":
        players[0]["observed_at"] = (NOW-timedelta(hours=6)).isoformat()
    prior = wire.iso(NOW.timestamp()+120) if issue == "new_lock" else None
    counts, rows = publish(slate, {"before":-10, "gap":300}.get(issue, 35), change=changes.get(issue),
                           ladder=issue == "ladder", earlier=prior, budget=0 if issue == "no_budget" else 3)
    assert not counts.get("cfb_pp_fact_hits")
    if issue in ("team", "player", "missing", "duplicate", "expired", "no_budget"):
        assert all("research_log" not in r for r in rows)
    elif issue == "role":
        assert "research_log" not in rows[2]
    elif issue == "new_lock":
        assert all(r["quote"]["expires_at"] == prior for r in rows)
    else:
        assert all("research_log" in r for r in rows)


def test_disk_failure_keeps_fresh_logs(slate, monkeypatch):
    monkeypatch.setattr(facts, "_publish", lambda *a: (_ for _ in ()).throw(OSError("read only")))
    counts, rows = publish(slate)
    assert counts["cfb_pp_fact_errors"] == 1 and all("research_log" in r for r in rows)


@pytest.mark.parametrize("state", ("cold", "slow_flush", "nearly_done", "short", "disabled"))
def test_cold_price_turn_saves_verified_prefix_inside_original_budget(slate, monkeypatch, state):
    clock = [0.]
    timer = SimpleNamespace(monotonic=lambda: clock[0])
    for module in (member_research, facts, price_options):
        monkeypatch.setattr(module, "time", timer)
    resolve, flush, publish_games = member_research.identity.resolve, nhl_sources.Window.flush, facts._publish
    writes = []

    def timed(*args, **kwargs):
        clock[0] += {"nearly_done": .00745, "short": .002}.get(state, .010)
        return resolve(*args, **kwargs)

    def finish(window):
        if state == "slow_flush":
            clock[0] += .10
        return flush(window)

    def write(*args):
        writes.append(clock[0])
        return publish_games(*args)

    monkeypatch.setattr(member_research.identity, "resolve", timed)
    monkeypatch.setattr(nhl_sources.Window, "flush", finish)
    monkeypatch.setattr(facts, "_publish", write)
    if state == "disabled":
        monkeypatch.setenv("SPORTS_CFB_PP_FACTS_1228", "0")
    counts, rows = publish(slate, budget=.5 if state == "short" else 3)
    assert counts["cfb_pp_logs"] == 3
    assert all(r.get("research_log") for r in rows)
    if state in ("cold", "slow_flush"):
        assert 64 <= counts["cfb_pp_fact_reserve_ms"] <= 75
        assert 105 <= counts["cfb_pp_time_deferred"] <= 108
    else:
        assert "cfb_pp_fact_reserve_ms" not in counts
    if state in ("slow_flush", "short", "disabled"):
        assert not counts.get("cfb_pp_facts_kept") and writes == []
        return
    if state == "nearly_done":
        assert not counts.get("cfb_pp_time_deferred")
    assert counts["cfb_pp_facts_kept"] == 3 and len(writes) == 1 and writes[0] < 3
    monkeypatch.setattr(member_research.identity, "resolve", resolve)
    current, after = publish(slate, seconds=90)
    assert current["cfb_pp_fact_hits"] == 3
    assert [r["research_log"] for r in rows] == [r["research_log"] for r in after]


@pytest.mark.parametrize("scope", ("main", "detail"))
def test_interrupted_transaction_must_read_authoritative_history(slate, monkeypatch, scope):
    publish(slate)
    live = {}
    original, open_window = facts.Games._load, nhl_sources.open_window

    def window(path, *args):
        active = open_window(path, *args)
        live["detail" if path.parent.name == "splits" else "main"] = active
        return active

    def abort(cache):
        original(cache)
        assert cache.ready
        live[scope].con.rollback()

    monkeypatch.setattr(nhl_sources, "open_window", window)
    monkeypatch.setattr(facts.Games, "_load", abort)
    counts, rows = publish(slate, 30)
    assert counts["cfb_pp_fact_hits"] == int(scope == "detail")
    assert all("research_log" in row for row in rows)


def test_price_index_keeps_all_alias_collisions_and_original_age_checks(slate):
    from sports.new_sports import identity
    _, events, roster = slate
    one = roster[0]
    other = dict(one, id="cfb:espn:910", name="Other", aliases=["EX-Ample", "Example"])
    stale = dict(other, observed_at=(NOW - timedelta(hours=7)).isoformat())
    for players in ([one, other], [stale, one], [other, one], [other], [one, stale]):
        memo = {}
        for player in ("Example", "Other", "Unknown"):
            o = offer(player=player)
            assert identity.resolve(o, events, players, now=ASOF, memo=memo) == identity.resolve(
                o, events, players, now=ASOF)
        assert memo[identity._INDEX].cfb_slots <= 512
