"""Only immutable strings are shared, and only within a single JSON decode."""
import gc
import json
import os
import weakref
from datetime import datetime, timedelta, timezone

import pytest

from sports import api_newsports, board_strings, web
from sports.new_sports import current_quotes, member

SWITCH = "SPORTS_COMPACT_BOARD_STRINGS_1229"
STAMP = "2026-12-28T15:17:22.008234+00:00"


def test_duplicate_text_in_nested_lists_and_maps_is_local_to_one_decode(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    refs = []
    real = board_strings._Strings

    def new():
        pool = real()
        refs.append(weakref.ref(pool))
        return pool

    monkeypatch.setattr(board_strings, "_Strings", new)
    values = [STAMP, ["Café", "Cafe\u0301", STAMP, 0, -0.0, 0.004, True, False, None]]
    original = {"z": {"stamp": STAMP}, "a": [values, values], "map": {"name": "Café"}}
    text = json.dumps(original, ensure_ascii=False).encode()
    doc = board_strings.loads(text)
    other = board_strings.loads(text)
    assert json.dumps(doc, ensure_ascii=False).encode() == text
    assert doc["z"]["stamp"] is doc["a"][0][0] is doc["a"][1][1][2]
    assert doc["map"]["name"] is doc["a"][0][1][0]
    assert doc["a"][0][1][0] != doc["a"][0][1][1]
    assert doc["a"][0] is not doc["a"][1]
    assert doc["a"][0][0] is not other["a"][0][0]
    doc["a"][0][1].clear()
    assert doc["a"][1] == values and other == original
    gc.collect()
    assert len(refs) == 2 and all(ref() is None for ref in refs)


def test_reuses_existing_containers_and_bounds_the_table_even_inside_one_array():
    pool = board_strings._Strings()
    array = [str(i) + STAMP for i in range(board_strings._LIMIT * 2 + 7)]
    value = "z" * 129
    obj = {"data": array, "long": value}
    assert pool(obj) is obj and obj["data"] is array
    assert len(pool.values) == 7 and value not in pool.values
    assert all(x == str(i) + STAMP for i, x in enumerate(array))
    nested = value
    for _ in range(40):
        nested = [nested]
    assert pool({"deep": nested})["deep"] is nested


@pytest.mark.parametrize("body", ['{"repeated":"one","repeated":"two"}', '{"wrong":[1,}', b'{"x":"\xff"}'])
def test_decoder_behavior_matches_json(body):
    try:
        expected = json.loads(body)
    except ValueError as exc:
        with pytest.raises(type(exc)):
            board_strings.loads(body)
    else:
        assert board_strings.loads(body) == expected


def test_uncached_worker_and_rollback_keep_original_decoder(tmp_path, monkeypatch):
    monkeypatch.setattr(member, "_READ", {})
    now = datetime.now(timezone.utc)
    doc = dict(schema=member.SCHEMA, sport="nhl", feeds={}, rows=[], built_at=now.isoformat())
    member.write(tmp_path / "nhl" / member.SNAPSHOT_NAME, doc)
    monkeypatch.setattr(board_strings, "_Strings", lambda: pytest.fail("unexpected shared decode"))
    monkeypatch.setenv(SWITCH, "1")
    assert member.read_snapshot(tmp_path, "nhl", now, cache=False) == doc
    assert not member._READ
    monkeypatch.setenv(SWITCH, "0")
    assert member.read_snapshot(tmp_path, "nhl", now) == doc


def test_route_reuses_the_same_file_only_and_never_renews_its_deadline(tmp_path, monkeypatch):
    from sports.tests import test_new_sports_member_1211 as fixture

    fixture.clock()
    sport = "wnba"
    path = "/api/sports/newsports/board"
    source = tmp_path / sport / member.SNAPSHOT_NAME
    for key, val in fixture.on(sport).items():
        monkeypatch.setenv(key, val)
    monkeypatch.setitem(web.ROUTES, path, ("sports.api_newsports:board", web.MEMBER, ("GET",)))
    monkeypatch.setattr(api_newsports, "_root", lambda: tmp_path)
    monkeypatch.setattr(current_quotes, "_CACHE", {})
    monkeypatch.setattr(member, "_READ", {})
    monkeypatch.setattr(member, "_BOARD", {})
    offer = fixture.offer()
    fixture.offers_file(tmp_path, sport, [offer])
    fixture.put(tmp_path, fixture.receipt(offer))
    base = member.build(tmp_path, sport, env=fixture.on(sport))
    assert "forecast" in base["rows"][0]
    member.write(source, base)
    original = source.read_bytes()

    def serve(role=web.MEMBER):
        return web.dispatch(web.Request(path=path, query={"sport": sport}, role=role))

    monkeypatch.setenv(SWITCH, "0")
    expected = serve()
    assert expected[0] == 200 and serve(None)[0] == 401
    member._READ.clear()
    member._BOARD.clear()
    current_quotes._CACHE.clear()
    monkeypatch.setenv(SWITCH, "1")
    actual = serve()
    assert actual == expected and serve()[1] is actual[1]
    assert source.read_bytes() == original
    old = source.stat()
    replacement = source.with_suffix(".new")
    changed = original.replace(b"Player o1", b"Player o2")
    assert changed != original and len(changed) == len(original)
    replacement.write_bytes(changed)
    os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
    replacement.replace(source)
    assert b"Player o2" in serve()[1] and b"Player o1" in actual[1]
    expired = member._instant(base["built_at"]) + timedelta(seconds=member.SNAPSHOT_MAX_AGE_S + 1)
    assert member.read_snapshot(tmp_path, sport, expired) is None
    source.write_bytes(b"{")
    assert member.read_snapshot(tmp_path, sport) is None
