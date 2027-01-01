"""Real two-store worker reads. Reuse only exact, current, independently verified skaters."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from gradecore import new_sports_protocol as protocol
from offer_contracts import new_sports_prices as wire
from sports.new_sports import forecast, member, member_research as research, nhl_board_facts as facts
from sports.new_sports import identity, nhl_pending, nhl_refresh, splits, store
from sports.tests.test_nhl_pending_form_1226 import ASOF, NOW, at
from sports.tests.test_nhl_primed_first_1228 import slate


def seal(o):
    data = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
    data["identity_status"] = "provider_only"
    o["revision"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "1")
    monkeypatch.setenv("SPORTS_NHL_DEFERRED_CARRY_0101", "0")
    root, rows, boxes, details = slate(tmp_path, monkeypatch)
    for pid, group in details.items():
        group[0]["stats"]["first_period:shots_on_goal"] = 1
        group[0]["context"]["first_period"] = [240, 2, 6, "D"]
    store.append(root / "history.db", [r[0] for r in boxes.values()])
    store.append(root / "splits" / "history.db", [r[0] for r in details.values()])
    return root, rows


def run(source, seconds, *, mutate=None, publish=False, before_write=None, handoff=None):
    root, raw = source
    now = datetime.fromisoformat(at(seconds))
    seen = at(seconds - 2)
    pending = nhl_pending.Pending(now)
    proofs = pending.game_proofs = nhl_refresh.Proofs()
    feed = {"at": seen, "state": "ok"}
    proofs.board_source = (NOW.timestamp() - 12, feed)
    rows = []
    for n in range(4):
        for r in raw[:120]:
            o = dict(deepcopy(r["offer"]), offer_id=f"{n}-{r['offer']['offer_id']}", observed_at=seen)
            if n < 2 and o["stat"] == "plus_minus":
                o.update(stat="shots_on_goal", scope="first_period", label="1st Period Shots on Goal")
            seal(o)
            row = member._bare_row("nhl", wire.rid(o), o, now)
            row["link"] = r["link"].copy()
            for k, v in row["link"].items():
                proofs.links[k, o[k]] = v
            rows.append(row)
    rows.extend(deepcopy(raw[120:]) + deepcopy(raw[120:]))
    if mutate:
        mutate(rows, pending)
    before = deepcopy(rows)
    metrics = {}
    count = research.attach(root, "nhl", rows, at(seconds), 8_000_000, 30, metrics=metrics,
                            form_deadline=time.monotonic() + 30, pending_hockey=pending, nhl_handoff=handoff)
    assert rows[480:] == before[480:]
    assert count == sum("research_log" in r for r in rows)
    for original, row in zip(before[:480], rows[:480]):
        assert {k: v for k, v in row.items() if k not in ("research_log", "meetings", "sport_forecast")} == original
    if publish:
        doc = {"sport": "nhl", "version": member.VERSION, "schema": member.SCHEMA, "built_at": at(seconds),
               "model": {"version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256},
               "protocol": {"id": protocol.PROTOCOL, "sha256": protocol.PROTOCOL_SHA256},
               "source": {"last_success": at(-12)}, "feeds": {"underdog": feed}, "rows": rows}
        if before_write:
            before_write(doc)
        member.write(root / member.SNAPSHOT_NAME, doc)
        verified = json.loads((root / member.SNAPSHOT_NAME).read_bytes())
        assert proofs.publish(root, verified) > 0
    return rows, metrics, proofs


def test_identical_output_with_fresh_clocks_one_use_and_no_game_clock_extension(source, monkeypatch):
    root, _ = source
    cold, m, p = run(source, 0, publish=True)
    assert m["nhl_board_fact_candidates"] == 400, m
    assert (root / facts.NAME).stat().st_size <= facts.LIMIT
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "0")
    baseline, base_m, _ = run(source, 289)
    assert "nhl_board_fact_hits" not in base_m
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "1")
    warm, m, p = run(source, 289, publish=True)
    assert warm == baseline
    assert warm[0]["quote"] != cold[0]["quote"] and warm[0]["meetings"] == cold[0]["meetings"]
    assert m["nhl_board_fact_hits"] == len(p.board.used) == 400, m
    assert m["nhl_detail_reads"] == 0 < base_m["nhl_detail_reads"]
    assert not p.board.out
    _, records = json.loads((root / nhl_refresh.NAME).read_bytes()[32:])
    assert records[warm[0]["row_id"]][2] == NOW.timestamp() + facts.pages.LIFE
    again, m, _ = run(source, 300)
    assert m["nhl_board_fact_hits"] == 0 and again[0]["research_log"] == warm[0]["research_log"]


def test_a_slow_first_cold_read_cannot_displace_proved_splits_or_double_count_deferrals(source, monkeypatch):
    # Model only the injected cold read. Host scheduling must not consume
    # the separate page and board budgets while capturing or replaying facts.
    clock = SimpleNamespace(wall=time.monotonic())
    timer = SimpleNamespace(monotonic=lambda: clock.wall)
    for module in (facts.pages, facts, research):
        monkeypatch.setattr(module, "time", timer)
    _, initial, _ = run(source, 0, publish=True)
    assert initial["nhl_board_fact_candidates"] == 400
    real = facts.pages.Slate.read

    def slow(reader, path, pid):
        clock.wall += 25
        return real(reader, path, pid)

    monkeypatch.setattr(facts.pages.Slate, "read", slow)
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "0")
    clock.wall = time.monotonic()
    baseline, before, _ = run(source, 220)
    clock.wall = time.monotonic()
    monkeypatch.setenv("SPORTS_NHL_BOARD_FACTS_1229", "1")
    recovered, metrics, _ = run(source, 220)
    assert before["nhl_wall_deferred"] == 479
    assert metrics["nhl_board_fact_hits"] == 400
    assert metrics["history_time_deferred"] == metrics["nhl_wall_deferred"] == 79
    assert sum("research_log" not in r for r in recovered[:480]) == 79
    assert [r["offer"] for r in baseline] == [r["offer"] for r in recovered]


@pytest.mark.parametrize("enabled", [False, True])
def test_completed_primary_reads_keep_exact_period_facts_under_index_pressure(source, monkeypatch, enabled):
    pages = facts.pages
    monkeypatch.setenv("SPORTS_NHL_BOARD_MARKS_1229", str(int(enabled)))
    wall, checks = [time.monotonic()], []
    clock = SimpleNamespace(monotonic=lambda: wall[0])
    for module in (pages, facts, research):
        monkeypatch.setattr(module, "time", clock)
    original = pages.Pages.__init__

    def delay(sql):
        if sql.startswith("SELECT COUNT(*),MAX(rowid),MAX(observed) FROM observations"):
            checks.append(1)
            wall[0] += .1

    def watch(page, *args):
        original(page, *args)
        page.source.con.set_trace_callback(delay)

    monkeypatch.setattr(pages.Pages, "__init__", watch)
    first, metrics, _ = run(source, 0, publish=True, handoff={})
    assert len(checks) == (0 if enabled else 13)
    for kind in ("boxes", "splits"):
        assert metrics.get(f"nhl_board_{kind}_read_marks", 0) == (40 if enabled else 0)
    assert metrics["nhl_board_fact_candidates"] == (400 if enabled else 60)
    assert sum("research_log" in r for r in first) == 480
    # The next pass cannot afford even one additional skater. Only the
    # freshly verified and independently published period facts may appear.
    read = pages.Slate.read

    def stall(reader, path, pid):
        wall[0] += 25
        return read(reader, path, pid)

    monkeypatch.setattr(pages.Slate, "read", stall)
    wall[0] = time.monotonic()
    warm, stats, _ = run(source, 140, handoff={})
    assert stats["nhl_board_fact_hits"] == metrics["nhl_board_fact_candidates"]
    periods = [(a, b) for a, b in zip(first, warm)
               if b["offer"]["scope"] == "first_period" and "research_log" in b]
    assert len(periods) == (80 if enabled else 12)
    assert all(a["research_log"] == b["research_log"] and a["quote"] != b["quote"] for a, b in periods)


def test_new_quote_revision_side_status_and_pending_turn_cannot_take_old_games(source):
    run(source, 0, publish=True)
    omitted = set()

    def change(rows, pending):
        rows[0]["offer"]["line"] = 1.5
        rows[3]["offer"]["sides"]["under"]["multiplier"] = .9
        rows[6]["offer"]["role"] = "RW"
        rows[9]["offer"]["opponent_name"] = "A different opponent"
        rows[12]["offer"]["player_id"] = "nhl:underdog:01234567-1111-aaaa-bbbb-112233445566"
        rows[15]["offer"]["event_id"] = "nhl:underdog:99"
        for i in range(0, 18, 3):
            seal(rows[i]["offer"])
        rows[18]["offer"]["revision"] = "f" * 64
        rows[21]["quote"]["missing_reason"] = "refresh_pending"
        rows[24]["quote"]["fresh"] = False
        rows[27]["quote"]["expires_at"] = at(50)
        rows[30]["quote"]["evaluated_at"] = ASOF
        rows[33]["link"].pop("player_id")
        rows[36]["link"]["event_id"] = "nhl:nhl:404"
        rows[39]["source_lock"] = rows[39]["offer"]["start"]
        rows[42]["inferred_roster"] = True
        rows[45]["price_ladder_only"] = True
        rows[48]["no_forecast"] = "forecast_not_ok"
        rows[51]["offer"]["label"] = "Updated"
        pending.wait[rows[54]["link"]["player_id"]] = []
        pending.game_proofs.links["player_id", rows[57]["offer"]["player_id"]] = None
        omitted.update(rows[i]["row_id"] for i in range(0, 60, 3))

    rows, m, proofs = run(source, 60, mutate=change)
    assert not omitted.intersection(proofs.board.used)
    assert 0 < m["nhl_board_fact_hits"] < 400
    assert rows[0]["research_log"]["games"]  # normal fresh fallback still runs
    assert rows[21]["quote"]["missing_reason"] == "refresh_pending"
    assert "research_log" not in rows[36]


def test_original_clock_source_and_schema_must_still_be_valid(source, monkeypatch):
    root, _ = source
    _, _, p = run(source, 0, publish=True)
    stamp, feed = p.board_source

    def read(t=60, src=stamp, seen=58):
        return facts.Board(root, at(t), (src, dict(feed, at=at(seen)))).saved

    assert len(read()) == 400
    assert not read(0) and not read(-1)
    assert not read(src=stamp + .001) and not read(seen=-3)
    assert not read(t=facts.pages.LIFE - facts.WINDOW)
    for obj, field in [(forecast, "ARTIFACT_SHA256"), (member, "SCHEMA"),
                       (protocol, "PROTOCOL_SHA256"), (facts, "READER")]:
        with monkeypatch.context() as patch:
            patch.setattr(obj, field, "new")
            assert not read()
    cache = root / facts.NAME
    healthy = cache.read_bytes()
    cache.write_bytes(healthy[:-1])
    assert not read()
    cache.write_bytes(b"x" * (facts.LIMIT + 1))
    assert not read()
    cache.write_bytes(healthy)
    assert read()
    # No dependent worker proof follows this withdrawal. Even a later
    # identical listing must start from its ordinary source reads again.
    member.write(root / member.SNAPSHOT_NAME, {"rows": []})
    assert not read()
    _, m, _ = run(source, 60)
    assert m["nhl_board_fact_hits"] == 0


def test_both_live_pins_exact_official_proof_and_current_unique_roster_are_required(source):
    root, _ = source
    previous, _, p = run(source, 0, publish=True)
    current = at(80)
    feed = dict(p.board_source[1], at=at(78))
    board = facts.Board(root, current, (p.board_source[0], feed))
    events, players = research.discover.load(root, current)
    old = previous[0]
    o = dict(old["offer"], observed_at=at(78))
    row = member._bare_row("nhl", old["row_id"], o, datetime.fromisoformat(current))
    row["link"] = old["link"].copy()
    proof = identity.resolve(o, events, players, now=current)
    assert proof["resolved"]
    paths = root / "history.db", root / "splits" / "history.db"
    pid = proof["player_id"]
    ids = [x["id"] for x in players]

    with store.history_batch(reuse_nhl=True) as reader:
        pages = facts.pages.Slate(reader, current, time.monotonic() + 5)
        for path in paths:
            pages.prime(path, ids, time.monotonic() + 4)
        def lookup(who=proof, roster=players, calendar=events):
            return board.lookup(row, who, roster, calendar, p, pages, paths)

        assert lookup()[0][0]["value"] == old["research_log"]["games"][0][3]
        assert not facts._pins(pages, paths, pid, capture=True)  # planning is never an actual read
        assert lookup(roster=players[1:]) is None
        assert lookup(roster=players + [dict(players[0], id="nhl:nhl:789")]) is None
        assert lookup(roster=[dict(players[0], team_id=2)] + players[1:]) is None
        assert lookup(calendar=[dict(events[0], status="live")]) is None
        assert lookup(calendar=[dict(events[0], start=at(81))]) is None
        for change in ({"event_id":"nhl:nhl:404"}, {"player_id":"nhl:nhl:102"}, {"source":"other"},
                       {"team_id":2}, {"opponent_id":99}, {"role":"C"}, {"checked_at":ASOF}):
            assert lookup(dict(proof, **change)) is None
        for field, value in (("player_observed_at",at(-80)), ("event_observed_at",at(-80)),
                             ("roster_basis","recent"), ("delayed_slot",True)):
            assert lookup(dict(proof, proof=dict(proof["proof"], **{field:value}))) is None
        for path in paths:
            frame = pages.files[path]
            original = frame.slots[pid]
            frame.slots[pid] = (*original[:3], b"damaged")
            assert lookup() is None
            frame.slots[pid] = original
            assert lookup()
        pages.files[paths[0]].source.con.rollback()
        assert lookup() is None


@pytest.mark.parametrize("path", ["boxes", "splits"])
def test_a_source_change_requires_a_full_recheck_even_with_a_healthy_prior_receipt(source, path):
    root, raw = source
    original, _, _ = run(source, 0, publish=True)
    if path == "boxes":
        store.coverage(root / "history.db", "other", at(3), 1)
    else:
        db = root / "splits" / "history.db"
        player = raw[0]["link"]["player_id"]
        detail, = store.history(db, "nhl", player, 40, as_of=at(4))
        detail.pop("_revision")
        detail.update(observed_at=at(10), known_at=at(10))
        detail["stats"]["full_game:first_goal_scorer"] = 1
        store.append(db, [detail])
    changed, m, _ = run(source, 60)
    assert not m["nhl_board_fact_hits"]
    if path == "splits":
        assert original[0]["research_log"]["games"][0][3] == 0
        assert changed[0]["research_log"]["games"][0][3] == 1


def test_corrupt_or_future_games_are_not_visible():
    game = ["nhl:nhl:22", at(-80), 2, 1, at(-10), 2]
    def read(*games):
        return facts._unpack(list(games), "nhl:nhl:99", "first_goal_scorer", NOW.timestamp())

    assert read(game)
    assert not read(game, game)
    for n, value in [(0, "nhl:nhl:99"), (0, "nhl:underdog:1234"), (1, ASOF), (3, 2),
                     (3, -1), (3, True), (4, at(1)), (4, at(-90)), (5, {})]:
        changed = game.copy()
        changed[n] = value
        assert not read(changed)


def test_more_than_twenty_games_preserve_older_meetings_and_respect_the_file_budget(source, monkeypatch):
    root, raw = source
    extra, detail = [], []
    pid = raw[0]["link"]["player_id"]
    first, = store.history(root / "history.db", "nhl", pid, 40, as_of=ASOF)
    first.pop("_revision")
    for i in range(39):
        opp = 2 if i > 20 else 10
        b = dict(first, event_id=f"nhl:nhl:{2025020410-i}", start=at(-(i+2)*86400), opponent=opp,
                 context=dict(first["context"], opponent_id=opp))
        d = splits._detail(b, {"full_game:first_goal_scorer": i % 2, "full_game:power_play_points": 1}, ASOF)
        d["stats"]["first_period:shots_on_goal"] = 1
        d["context"]["first_period"] = [240, 2, 6, "D"]
        extra.append(b)
        detail.append(d)
    store.append(root / "history.db", extra)
    store.append(root / "splits" / "history.db", detail)
    monkeypatch.setattr(facts, "LIMIT", 64 * 1024)
    cold, _, _ = run(source, 0, publish=True)
    assert (root / facts.NAME).stat().st_size <= facts.LIMIT
    assert len(cold[0]["research_log"]["games"]) == 20 and len(cold[0]["meetings"]) == 10
    assert cold[0]["meetings"][-1] not in cold[0]["research_log"]["games"]
    warm, m, p = run(source, 60)
    assert 0 < m["nhl_board_fact_hits"] < 400
    assert cold[0]["row_id"] in p.board.used
    for name in ("research_log", "meetings"):
        assert warm[0][name] == cold[0][name]
    # A row served from the saved facts gets the projection a full read gives it.
    ours = [(c, w) for c, w in zip(cold, warm) if w.get("row_id") in p.board.used and "sport_forecast" in c]
    assert ours and all({k: v for k, v in w["sport_forecast"].items() if k != "at"} == {k: v for k, v in c["sport_forecast"].items() if k != "at"}
                        for c, w in ours)


def test_only_an_unchanged_successfully_published_row_can_seed_the_next_worker(source):
    root, _ = source
    removed = set()

    def withdraw(doc):
        rows = doc["rows"]
        removed.update(row["row_id"] for row in rows[:5])
        rows[0]["quote"]["missing_reason"] = "forecast_not_ok"
        rows[1].pop("research_log")
        rows[2]["source_lock"] = at(30)
        rows[3]["offer"]["line"] = 1.5
        seal(rows[3]["offer"])
        rows.pop(4)

    _, _, proofs = run(source, 0, publish=True, before_write=withdraw)
    saved = facts.Board(root, at(60), proofs.board_source).saved
    assert saved and not removed.intersection(saved)
    # An intervening ordinary proof replacement also breaks continuity.
    facts._publish(root / nhl_refresh.NAME, b"[]")
    assert not facts.Board(root, at(60), proofs.board_source).saved


def test_proved_rows_keep_their_first_read_time_and_still_return_after_a_price_change(source, monkeypatch):
    """With put-off rows carried, a proved row records when its games were really read."""
    monkeypatch.setenv("SPORTS_NHL_DEFERRED_CARRY_0101", "1")
    root, _ = source
    run(source, 0, publish=True)
    rows, m, p = run(source, 289, publish=True)
    assert m["nhl_board_fact_hits"] == len(p.board.used) == 400, m
    checked, records = json.loads((root / nhl_refresh.NAME).read_bytes()[32:])
    base = json.loads((root / member.SNAPSHOT_NAME).read_bytes())
    original = {r["row_id"]: r for r in base["rows"] if "row_id" in r}
    proved = [rid for rid in p.board.used if rid in records]
    assert len(proved) == 400
    full = 0
    for rid in proved:
        record = records[rid]
        assert len(record) == 8 and wire.ts(record[7]) == NOW.timestamp()
        assert record[2] <= NOW.timestamp() + nhl_refresh.LIFE
        assert "history_at" not in original[rid]["research_log"]
        if original[rid]["offer"]["scope"] != "full_game":
            continue    # a period row never returned this way
        full += 1
        assert nhl_refresh._fresh_origin(base, original[rid], record, wire.ts(checked), checked)
        # A log that names another read time never matches.
        other = deepcopy(original[rid])
        other["research_log"]["history_at"] = at(1)
        assert not nhl_refresh._fresh_origin(base, other, record, wire.ts(checked), checked)
    assert full >= 100
