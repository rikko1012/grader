"""A PP alternate is resolved and tallied again from this reader's current CBB source rows."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import cbb_sources as sources, college_refresh, member, member_research, price_options, store
from sports.tests.test_college_quote_history_1229 import prepared
from sports.tests.test_current_quotes_1213 import clean, fx  # noqa: F401
from sports.tests.test_new_sports_shadow_1211 import game

SWITCH = "SPORTS_CBB_PP_WINDOW_1229"


def _extra(offer):
    compact = wire.pack(offer)
    own = wire.unpack("cbb", offer["observed_at"], compact)
    choices = [["goblin", .5, 1], ["demon", 1.5, 1]]
    return [compact, [wire.seal(own, choices), choices], None]


@pytest.fixture
def board(tmp_path, monkeypatch, clean):
    for key in ("SPORTS_CBB_WINDOW_REUSE", "SCOUT_PP_LADDERS", SWITCH):
        monkeypatch.setenv(key, "1")
    src = prepared(tmp_path, "cbb", "prizepicks")
    d = tmp_path / "cbb"
    at = fx.iso(fx.NOW)
    path = d / "rosters" / "58.json"
    roster = json.loads(path.read_bytes())
    primary, prices, boxes = [], [], []
    for i in range(80):
        name = "Taylor Test" + chr(97+i//26) + chr(97+i%26)
        pid = str(900000+i)
        roster["players"].append(dict(roster["players"][0], id="cbb:espn:"+pid, aliases=[], name=name))
        player = dict(src, player=name, player_id="cbb:prizepicks:"+str(i+6000), observed_at=at)
        for j, stat in enumerate(("points", "rebounds", "assists", "threes", "pra")):
            offer = dict(player, offer_id=str(100000+5*i+j), stat=stat)
            primary.append(member._bare_row("cbb", wire.rid(offer), offer, fx.NOW))
        alt = dict(player, offer_id=str(900000+i), variant="goblin", stat="steals", label="Steals",
                   line=.5, sides={"over": {"multiplier": None}})
        prices.append(_extra(alt))
        for j in range(6):
            record = game(pid, j, sport="cbb", event=f"cbb:espn:{7000+j}", start=fx.NOW-timedelta(days=1+j))
            boxes.append(dict(record, name=name, team="USF", opponent="ALA",
                              stats=dict(record["stats"], stl=(i+j) % 4)))
    ts = fx.iso(fx.NOW + timedelta(seconds=1))
    boxes.append(dict(boxes[-6], observed_at=ts, known_at=ts, stats=dict(boxes[-6]["stats"], stl=8)))
    member.write(path, roster)
    store.append(d / "history.db", boxes)
    n = member_research.attach(d, "cbb", primary, at, member.MAX_BYTES, 7,
                               metrics={}, college_proofs=college_refresh.Proofs(d))
    assert n == len(primary)
    file = d / sources.NAME
    assert file.is_file()
    return SimpleNamespace(directory=d, primary=primary, prices=prices, at=at, artifact=file)


def _read(b, patch, enabled, *, delay=0, sec=0, room=member.MAX_BYTES, pending=(), seconds=6, counts=None):
    tick = SimpleNamespace(t=0., reads=0)
    tick.monotonic = lambda: tick.t
    source = store.source_archive.history_snapshot

    @contextmanager
    def trace(path):
        def seen(sql):
            if "FROM observations" in sql and "player=" in sql:
                tick.t += delay
                tick.reads += 1
        with source(path) as con:
            con.set_trace_callback(seen)
            yield con

    with patch.context() as mp:
        mp.setenv(SWITCH, str(int(enabled)))
        mp.setattr(store.source_archive, "history_snapshot", trace)
        mp.setattr(member_research, "time", tick)
        mp.setattr(price_options, "time", tick)
        mp.setattr(sources, "_publish", lambda *_: pytest.fail("the optional pass cannot replace a primary file"))
        block = dict(sport="cbb", platform=wire.PP, seen=b.at, main={}, other=deepcopy(b.prices))
        doc = dict(sport="cbb", rows=b.primary, feeds={wire.PP:dict(state="ok", at=b.at)})
        if counts is not None:
            doc["counts"] = counts
        now = fx.NOW+timedelta(seconds=sec)
        price_options.attach(doc, {wire.PP:block}, now, room, directory=b.directory, seconds=seconds,
                             cbb_pending=pending)
        assert block["other"] == b.prices
        return doc.get("research_prices", {}).get(wire.PP, {}).get("other", []), tick.reads


def test_window_diagnostics_distinguish_ordinary_reads_from_verified_reuse(board, monkeypatch):
    counts = {}
    result, _ = _read(board, monkeypatch, False, counts=counts)
    assert counts == {}
    assert _read(board, monkeypatch, True, counts=counts)[0] == result
    assert counts == {"cbb_pp_window_candidates": 80, "cbb_pp_window_reads": 80}
    board.artifact.unlink()
    fresh = {}
    assert _read(board, monkeypatch, True, counts=fresh)[0] == result
    assert fresh == {"cbb_pp_window_candidates": 80, "cbb_pp_window_reads": 0}


def test_delayed_source_uses_only_current_player_games_and_never_writes(board, monkeypatch):
    file = board.artifact
    before = file.read_bytes(), file.stat().st_mtime_ns
    old, count = _read(board, monkeypatch, False)
    assert count == len(old) == 80
    partial, reads = _read(board, monkeypatch, False, delay=.125)
    assert reads == 24 and not partial[-1][2]
    result, reads = _read(board, monkeypatch, True, delay=.125)
    assert reads == 0 and result == old and result[-1][2][3]["games"][0][3] == 3
    assert [row[:2] for row in result] == [row[:2] for row in partial]
    updated, reads = _read(board, monkeypatch, True, sec=1)
    assert not reads and updated[-1][2][3]["games"][0][3] == 8
    assert updated == _read(board, monkeypatch, False, sec=1)[0]
    decoded, _ = wire.extra("cbb", board.at, updated[-1], wire.ts(board.at)+1)
    assert decoded["price_ladder_only"] and not {"forecast", "policy"} & decoded.keys()
    assert decoded["offer"]["line"] == .5 and set(decoded["offer"]["sides"]) == {"over"}
    assert decoded["research_log"]["stat"] == "steals"
    assert decoded["research_log"]["player_id"] == "cbb:espn:900079"
    assert (file.read_bytes(), file.stat().st_mtime_ns) == before
    assert not _read(board, monkeypatch, True, sec=wire.LIFE)[0]


@pytest.mark.parametrize("issue", ["ambiguous", "moved", "withdrawn", "sides", "digest", "duplicate_player",
                                   "disabled", "missing", "corrupt", "writer", "bytes", "segment", "no_stamp", "old", "early_lock"])
def test_normal_declines_and_misses_are_authoritative(board, monkeypatch, issue):
    d = board.directory
    if issue in ("ambiguous", "duplicate_player"):
        path = d/"rosters"/"58.json"
        current = json.loads(path.read_bytes())
        last = current["players"][-1]
        current["players"].append(dict(last, id="cbb:espn:6666") if issue == "ambiguous"
                                   else dict(last, role="F", name="Other Person"))
        member.write(path, current)
    elif issue == "moved":
        path = d/"calendar"/"day.json"
        current = json.loads(path.read_bytes())
        current["events"][0]["start"] = fx.iso(fx.START+timedelta(days=1))
        member.write(path, current)
    elif issue == "withdrawn":
        board.prices.pop()
    elif issue == "sides":
        board.prices[-1][0][-1] = 3
    elif issue == "digest":
        board.prices[-1][1][0] = "0"*32
    elif issue == "disabled":
        monkeypatch.setenv("SPORTS_CBB_WINDOW_REUSE", "0")
    elif issue == "missing":
        board.artifact.unlink()
    elif issue == "corrupt":
        board.artifact.write_bytes(b"bad")
    elif issue == "segment":
        monkeypatch.setattr(store.source_archive, "FORCE_COPY", True)
    elif issue == "no_stamp":
        monkeypatch.setattr(sources.source, "_stamp", lambda path: None)
    elif issue == "old":
        monkeypatch.setattr(sources, "time", SimpleNamespace(time=lambda: board.artifact.stat().st_mtime+3600))
    elif issue == "early_lock":
        board.primary[0]["source_lock"] = board.at
    elif issue == "writer":
        db = d / "history.db"
        row = store.history(db, "cbb", "cbb:espn:900079", 1, as_of=board.at)[0]
        row.pop("_revision")
        stamp = fx.iso(fx.NOW + timedelta(seconds=2))
        row.update(observed_at=stamp, known_at=stamp, stats=dict(row["stats"], stl=5))
        store.append(db, [row])
    room = price_options._size(dict(sport="cbb", rows=board.primary, feeds={wire.PP:dict(state="ok", at=board.at)}))
    room = room+37000 if issue == "bytes" else member.MAX_BYTES
    sec = 2 if issue == "writer" else 0
    actual, reads = _read(board, monkeypatch, True, room=room, sec=sec)
    old, original = _read(board, monkeypatch, False, room=room, sec=sec)
    assert actual == old
    if issue in ("withdrawn", "sides", "digest"):
        assert len(actual) == 79
    if issue in ("ambiguous", "moved"):
        assert not actual[-1][2]
    if issue in ("disabled", "missing", "corrupt", "writer", "no_stamp", "old"):
        assert reads == original and reads > 0
    if issue == "early_lock":
        assert not actual
    if issue == "writer":
        assert actual[-1][2][3]["games"][0][3] == 5
    if issue == "bytes":
        assert len(actual) == 80 and 0 < sum(bool(x[2]) for x in actual) < 80


def test_pending_standards_and_comparisons_have_priority_even_at_one_byte_short(board, monkeypatch):
    from sports.new_sports import cbb_pending
    primary = board.primary
    waiting = cbb_pending.Pending(fx.NOW)
    waiting.done = deepcopy(primary[-3:])
    board.primary = primary[:-3]
    waiting.done[0]["offer"]["player"] = "Ren\u00e9"
    compare = dict(primary[0]["offer"], stat="double_double", label="Double-Double",
                   offer_id="1111111", variant="goblin", line=.5, sides={"over": {"multiplier": None}})
    board.prices.append(_extra(compare))

    def base():
        return dict(sport="cbb", rows=list(board.primary), feeds={wire.PP: dict(state="ok", at=board.at)})

    charge = sum(len(member._canon(row).encode()) + 1 for row in waiting.done)
    limit = member._size(base()) + wire.MAX_WIRE + 1024 + charge
    ordinary, reads = _read(board, monkeypatch, False, delay=.125)
    assert reads == 24 and len(ordinary) == 81 and ordinary[-1][2] is None
    for maximum, left, staged, faster in (
            (limit - 1, 6, waiting.done, False), (limit, 6, waiting.done, True),
            (limit, 5.99, waiting.done, False), (limit, 6, None, False)):
        rows, reads = _read(board, monkeypatch, True, delay=.125, room=maximum, pending=staged, seconds=left)
        assert [r[:2] for r in rows] == [r[:2] for r in ordinary]
        assert rows[-1] == ordinary[-1]
        if faster:
            assert reads == 0 and all(row[2] for row in rows[:-1])
        else:
            assert reads == 24 and rows == ordinary
        doc = base()
        doc.update(counts={}, research_prices={wire.PP: dict(other=rows)})
        waiting.publish(doc, member.MAX_ROWS, maximum)
        assert doc["rows"] == board.primary + waiting.done and member._size(doc) <= maximum

    # An actual near-full member board, where a few more histories could
    # have displaced pending rows, remains on the exact original path.
    packed = base()
    packed.update(counts={}, research_prices={wire.PP: dict(other=ordinary)})
    tight = member._size(packed) + 512 + charge
    rows, reads = _read(board, monkeypatch, True, delay=.125, room=tight, pending=waiting.done)
    assert reads == 24 and rows == ordinary
    waiting.publish(packed, member.MAX_ROWS, tight)
    assert packed["rows"] == board.primary + waiting.done and member._size(packed) <= tight
