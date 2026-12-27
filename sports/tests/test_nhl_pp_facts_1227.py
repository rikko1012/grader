"""Refresh continuity requires identical terminal facts and a new current identity proof."""
from contextlib import closing
from datetime import timedelta
import sqlite3

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research, nhl_pp_facts as facts, nhl_pp_keep, nhl_sources, store
from sports.tests.nhl_period_case import details
from sports.tests.test_pp_nhl_period_research_1226 import NOW, offer, setup, rows, attach


@pytest.fixture(autouse=True, params=["0", "1"], ids=["files", "skater"])
def rule(request, monkeypatch):
    """Every guard of the first refresh rule also holds when each skater's own rows are compared."""
    monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", request.param)
    return nhl_pp_keep.Kept if request.param == "1" else facts.Facts


@pytest.fixture
def db(tmp_path, monkeypatch):
    for name in ("SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES",
                 "SPORTS_NHL_WINDOW_REUSE", "SPORTS_NHL_LARGE_SLATE_1217", "SPORTS_NHL_PP_FACTS_1227"):
        monkeypatch.setenv(name, "1")
    folder = tmp_path / "nhl"
    setup(folder, monkeypatch)
    return folder


def publish(db, delta=0, count=5, **kw):
    now = NOW + timedelta(seconds=delta)
    seen = wire.iso(now.timestamp()-1)
    offers = [offer("goals", scope="full_game", label="Goals", offer_id="8000")]
    offers.extend(offer(k) for k in nhl_period.LABELS)
    doc = attach(db, [dict(o, observed_at=seen) for o in offers[:count]], now=now, **kw)
    return doc, rows(doc, now)


def blocked(*args, **kw):
    raise AssertionError("an optional player query ran after all finished results were proved")


def test_later_verified_publication_without_player_reads(db, monkeypatch):
    first, old = publish(db)
    assert first["counts"]["nhl_pp_facts_kept"] == len(old) == 5
    games = [r["research_log"]["games"] for r in old]
    path = db / facts.NAME
    assert path.stat().st_size < facts.LIMIT
    blob = path.read_bytes()
    for forbidden in (b'"point"', b'"quote"', b'"price"', b'"forecast"', b'"stake"', b'"grade"', b'"sides"'):
        assert forbidden not in blob
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    for seconds in (162, 321, 480):
        doc, current = publish(db, seconds)
        assert doc["counts"]["nhl_pp_fact_hits"] == 5
        assert doc["counts"]["nhl_pp_1p_fact_hits"] == 4
        assert doc["counts"]["nhl_pp_facts_kept"] == 5
        assert [r["research_log"]["games"] for r in current] == games
        assert all("forecast" not in r and "units" not in r for r in current)
        for row in current[1:]:
            checked = wire.iso(NOW.timestamp() + seconds)
            assert nhl_period.checked(row["offer"], row["research_log"], checked)
            assert row["period_until"] == wire.ts(checked) + wire.ANALYSIS_LIFE
            assert "point" not in row["research_log"]
        # A single clock expiry cannot be reset by an ordinary price read.
        price = doc["research_prices"][wire.PP]
        envelope = price["other"][1]
        assert "research_log" not in wire.extra("nhl", price["seen"], envelope, row["period_until"])[0]
        assert not wire.extra("nhl", price["seen"], envelope, wire.ts(price["seen"]) + wire.LIFE)


@pytest.mark.parametrize("fault", ["revision", "role", "id", "missing", "duplicate", "team",
                                   "late", "old", "shift", "off", "price", "truncated", "origin"])
def test_changed_terms_or_loss_of_binding_never_use_old_period(db, monkeypatch, fault, rule):
    _, old = publish(db)
    assert old[1]["research_log"]["games"]
    events, players = member_research.discover.load()
    now = NOW + timedelta(seconds=40)
    new = dict(old[1]["offer"], observed_at=wire.iso(now.timestamp()-1))
    if fault == "revision":
        new["revision"] = "b"*64
    elif fault == "price":
        new["line"] = 1.0
    elif fault == "role":
        players[0]["role"] = "C"
    elif fault == "id":
        players[0]["id"] = "nhl:nhl:92"
    elif fault == "missing":
        players.clear()
    elif fault == "duplicate":
        players.append(dict(players[0], id="nhl:nhl:92"))
    elif fault == "team":
        players[0]["team_id"] = 2
    elif fault == "late":
        now += timedelta(seconds=nhl_pp_keep.LIFE if rule is nhl_pp_keep.Kept else wire.LIFE)
        new["observed_at"] = wire.iso(now.timestamp()-1)
    elif fault == "old":
        now = NOW - timedelta(seconds=5)
        new["observed_at"] = wire.iso(now.timestamp()-1)
    elif fault == "shift":
        events[0]["start"] = wire.iso(wire.ts(new["start"])-60)
    elif fault == "off":
        monkeypatch.setenv("SPORTS_NHL_PP_FACTS_1227", "0")
    elif fault == "origin":
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    elif fault == "truncated":
        (db / facts.NAME).write_bytes(b"x"*33)
    doc = attach(db, [new], now=now)
    assert not doc["counts"].get("nhl_pp_fact_hits")
    row, = rows(doc, now)
    if fault in ("role", "id", "team", "missing", "duplicate", "shift"):
        assert "research_log" not in row
    if fault == "shift":
        assert row["source_lock"] == events[0]["start"]


def test_withdrawal_and_reappearance_need_original_reader(db):
    publish(db)
    _, prices = publish(db, 60, count=2)
    assert len(prices) == 2
    doc, current = publish(db, 120)
    assert doc["counts"]["nhl_pp_fact_hits"] == 2
    assert len(current) == 5


@pytest.mark.parametrize("target", ["base", "splits"])
def test_wal_commit_invalidates_even_with_open_writer(db, target):
    publish(db)
    path = (db if target == "base" else db/"splits")/"history.db"
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("SELECT * FROM observations").fetchone()
        con.execute("DELETE FROM observations WHERE player='nhl:nhl:4'")
        con.commit()
        doc, current = publish(db, 20)
        assert doc["counts"]["nhl_pp_fact_hits"] == (0 if target == "base" else 1)
        assert all("research_log" not in r for r in current[1:])


@pytest.mark.parametrize("pending", ["start", "observed", "import"])
def test_future_input_already_in_same_database_must_be_reranked(db, pending):
    path = db/"splits"/"history.db"
    later = wire.iso(NOW.timestamp()+10)
    with closing(sqlite3.connect(path)) as con, con:
        if pending == "import":
            con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            con.execute("INSERT INTO import_availability SELECT revision, ? FROM observations", (later,))
        else:
            con.execute("UPDATE observations SET "+pending+"=?", (later,))
    initial, old = publish(db)
    assert initial["counts"]["nhl_pp_facts_kept"] == 1
    assert "research_log" not in old[1]
    final, fresh = publish(db, 40)
    assert final["counts"]["nhl_pp_1p_fact_hits"] == 0
    assert fresh[1]["research_log"]["games"]


def test_future_unavailable_correction_does_not_freeze_prior_games(db):
    boxes, _ = details()
    changed = boxes[0]
    later = wire.iso(NOW.timestamp()+30)
    changed.update(observed_at=later, known_at=later)
    changed["stats"]["minutes"] += 2
    store.append(db/"history.db", [changed])
    doc, old = publish(db)
    assert old[1]["research_log"]["games"] and not doc["counts"]["nhl_pp_facts_kept"]
    final, current = publish(db, 50)
    assert not final["counts"].get("nhl_pp_fact_hits")
    assert all("research_log" not in r for r in current[1:])


def test_tight_disk_or_memo_write_failure_does_not_lose_active_logs(db, monkeypatch, rule):
    monkeypatch.setattr(facts.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 0}))
    first, old = publish(db)
    assert not (db / facts.NAME).exists() and not first["counts"]["nhl_pp_facts_kept"]
    assert len(old) == 5 and all(r["research_log"] for r in old)
    def fail(*args):
        raise OSError()
    monkeypatch.setattr(rule, "save", fail)
    final, current = publish(db, 30)
    assert final["counts"]["nhl_pp_fact_errors"] == 1
    assert all(r["research_log"] for r in current)


@pytest.mark.parametrize("change", ["empty", "different", "moved"])
def test_complete_withdrawal_breaks_the_previous_slate(db, monkeypatch, change):
    from sports.new_sports import member, price_options
    publish(db)
    later = NOW + timedelta(seconds=12)
    seen = wire.iso(later.timestamp())
    if change == "empty":
        doc = dict(sport="nhl", rows=[], counts={}, feeds={wire.PP:dict(state="ok", at=seen)})
        block = dict(sport="nhl", platform=wire.PP, seen=seen, main={}, other=[])
        price_options.attach(doc, {wire.PP:block}, later, member.MAX_BYTES, directory=db, seconds=3)
    else:
        if change == "different":
            gone = offer("goals", player="Different Person", observed_at=seen)
        else:
            gone = offer("assists", start=wire.iso(wire.ts(offer()["start"])+400), observed_at=seen)
        current = attach(db, [gone], now=later)
        assert current["counts"]["nhl_pp_facts_kept"] == 0
    doc, now = publish(db, 40)
    assert doc["counts"]["nhl_pp_fact_hits"] == 0
    assert all(r["research_log"] for r in now)


@pytest.mark.parametrize("end", ["base", "splits"])
def test_aborted_transaction_during_replay_returns_to_regular_selection(db, monkeypatch, end, rule):
    publish(db)
    real = nhl_sources.open_window
    target = db/"history.db" if end == "base" else db/"splits"/"history.db"
    live = {}
    def bind(path, before, con):
        if path == target:
            live["con"] = con
        return real(path, before, con)
    original = rule._load
    def interrupt(self):
        original(self)
        assert self.ready
        live["con"].rollback()
    monkeypatch.setattr(nhl_sources, "open_window", bind)
    monkeypatch.setattr(rule, "_load", interrupt)
    doc, fresh = publish(db, 30)
    assert doc["counts"]["nhl_pp_fact_hits"] == (1 if end == "splits" else 0)
    assert all(r["research_log"] for r in fresh)


def test_empty_prices_at_read_only_renewal_do_not_write_worker_memo(db):
    from sports.new_sports import member, price_options
    first, _ = publish(db)
    history = (db / facts.NAME).read_bytes()
    stamp = wire.iso(NOW.timestamp()+60)
    current = dict(sport="nhl", rows=[], feeds={wire.PP:dict(state="ok", at=stamp)})
    block = dict(sport="nhl", platform=wire.PP, seen=stamp, main={}, other=[])
    price_options.attach(current, {wire.PP:block}, NOW+timedelta(seconds=60),
                         member.MAX_BYTES, previous=first)
    assert "research_prices" not in current
    assert (db / facts.NAME).read_bytes() == history
