"""The current offer file beats a delayed refresh without moving grades."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json

import pytest

import sports.tests.test_new_sports_member_1211 as fx
from sports.new_sports import current_quotes as cq, member, quotes


@pytest.fixture(autouse=True)
def clean():
    fx.clock()
    member._BOARD.clear()
    member._READ.clear()
    cq._CACHE.clear()
    yield
    member._BOARD.clear()
    member._READ.clear()
    cq._CACHE.clear()


def put(root, offers, secs=1, platform="prizepicks", sport="wnba", **kw):
    stamp = fx.iso(fx.NOW + timedelta(seconds=secs))
    path = root / sport / dict(member.SNAPSHOTS)[platform]
    parsed = {"offers": [dict(o, observed_at=stamp) for o in offers], "received": len(offers)}
    doc = quotes._inventory(sport, platform, stamp, parsed)
    member.write(path, dict(doc, **kw))
    return path


def read(root, secs=6, env=None, sport="wnba"):
    res, data = member.board(root, sport, now=fx.NOW+timedelta(seconds=secs), env=env or fx.on(sport))
    assert res == 200, (res, data)
    return json.loads(data)


def graded(root):
    o = fx.offer()
    fx.offers_file(root, "wnba", [o], built=fx.NOW)
    fx.put(root, fx.receipt(o, p_over=.72))
    env = fx.on("wnba", art=fx.artifact(root))
    assert member.run(root, now=fx.NOW, env=env, sports=["wnba"])["status"] == "ok"
    row = read(root, env=env)["rows"][0]
    assert row["policy"]["slip_ok"]
    q = {"side": "over", "id": row["row_id"], "line": o["line"], "rev": o["revision"]}
    return env, o, q, row


def test_cold_board_and_disabled_gates(tmp_path, monkeypatch):
    o = fx.offer()
    put(tmp_path, [o])
    assert member.board(tmp_path, "wnba", env={})[0] == 404
    assert member.board(tmp_path, "wnba", env=dict(fx.on("wnba"), SCOUT_NEWSPORT_CURRENT_QUOTES="0"))[0] == 503
    monkeypatch.setattr(member, "coverage", lambda *a: pytest.fail("request entered model"))
    doc = read(tmp_path)
    assert doc["analysis_at"] is None
    assert doc["counts"]["awaiting_analysis"] == 1
    assert set(doc["rows"][0]) == {"offer", "row_id", "quote", "no_forecast"}
    assert doc["rows"][0]["quote"]["missing_reason"] == "refresh_pending"
    now = fx.NOW + timedelta(seconds=182)
    assert member.board(tmp_path, "wnba", env=fx.on("wnba"), now=now)[0] == 503
    assert member.board(tmp_path, "cod", env=fx.on("cod"), now=now)[0] == 503


def test_new_exact_capture_advances_only_quote_clock(tmp_path):
    env, o, q, origin = graded(tmp_path)
    put(tmp_path, [o, fx.offer(oid="two")])
    doc = read(tmp_path, env=env)
    assert len(doc["rows"]) == 2
    row = next(r for r in doc["rows"] if r["row_id"] == q["id"])
    assert row["forecast"] == origin["forecast"] and row["policy"] == origin["policy"]
    assert row["join"]["forecast_confirmed_at"] == origin["join"]["forecast_confirmed_at"]
    assert row["join"]["source_checked_at"] == origin["join"]["source_checked_at"]
    assert row["join"]["quote_observed_at"] != origin["join"]["quote_observed_at"]
    assert member.validate(tmp_path, "wnba", q, env=env, now=fx.NOW+timedelta(seconds=6))[1]["ok"]
    assert fx.snap(tmp_path, "wnba")["rows"][0] == origin
    # Withdrawal is authoritative. No earlier price, letter or cached leg can survive.
    put(tmp_path, [], 10)
    assert read(tmp_path, 12, env)["rows"] == []
    assert member.validate(tmp_path, "wnba", q, env=env, now=fx.NOW+timedelta(seconds=12))[1]["problems"] == ["gone"]


@pytest.mark.parametrize("changes", [{"line": 17.5}, {"player_id": "wnba:pp:p2"}, {"scope": "first_half"},
                                     {"sides": {"under": {"multiplier": 1}}}, {"opponent": "New Opponent"},
                                     {"stat": "assists"}, {"team": "BBB"}, {"revision": "8"*64}])
def test_moved_quote_never_gets_old_letter_even_with_same_provider_id(tmp_path, changes):
    env, o, q, original = graded(tmp_path)
    put(tmp_path, [dict(o, **changes)])
    row = read(tmp_path, env=env)["rows"][0]
    assert row["row_id"] == q["id"] and row.get("forecast") is None and "policy" not in row
    status, checked = member.validate(tmp_path, "wnba", q, env=env, now=fx.NOW+timedelta(seconds=6))
    assert status == 200 and not checked["ok"] and "withheld" in checked["problems"]


def test_verified_earlier_lock_and_stale_analysis(tmp_path):
    env, o, q, original = graded(tmp_path)
    doc = fx.snap(tmp_path, "wnba")
    doc["rows"][0]["source_lock"] = fx.iso(fx.NOW + timedelta(seconds=3))
    member.write(tmp_path/"wnba"/member.SNAPSHOT_NAME, doc)
    put(tmp_path, [dict(o, line=2.5)])
    assert read(tmp_path, 4, env)["rows"] == []
    put(tmp_path, [dict(o, line=2.5), fx.offer(oid="other")], 220)
    new = read(tmp_path, 221, env)
    assert new["analysis_at"] is None and [r["offer"]["offer_id"] for r in new["rows"]] == ["other"]
    assert "forecast" not in new["rows"][0]


def test_expired_analysis_cannot_be_restamped_by_refresh(tmp_path):
    env, o, q, _ = graded(tmp_path)
    put(tmp_path, [o], 120)
    assert read(tmp_path, 121, env)["rows"][0]["policy"]["slip_ok"]
    assert "policy" not in read(tmp_path, 181, env)["rows"][0]
    assert not member.validate(tmp_path, "wnba", q, env=env, now=fx.NOW+timedelta(seconds=181))[1]["ok"]


def test_duplicate_and_malformed_rows_do_not_drop_other_book(tmp_path):
    dupe = fx.offer()
    put(tmp_path, [dupe, dict(dupe,line=1.5), fx.offer(oid="b",variant="demon"),
                   fx.offer(oid="c",event_id="cod:pp:g"), fx.offer(oid="d",line=None)])
    ud = fx.offer(oid="o1",platform="underdog")
    put(tmp_path, [ud,ud], platform="underdog")
    rows = read(tmp_path)["rows"]
    assert [(r["offer"]["platform"],r["offer"]["offer_id"]) for r in rows] == [("underdog","o1")]


def test_incomplete_input_never_becomes_empty_board(tmp_path):
    env, o, q, _ = graded(tmp_path)
    path = put(tmp_path, [], inventory_rows=99)
    assert read(tmp_path, env=env)["rows"][0]["row_id"] == q["id"]
    path.write_bytes(b'{"offers":[')
    assert read(tmp_path, env=env)["rows"][0]["row_id"] == q["id"]


def test_parallel_reads_make_one_view_per_version(tmp_path, monkeypatch):
    put(tmp_path, [fx.offer()])
    original = cq._combine
    calls = []
    def counted(*a):
        calls.append(1)
        return original(*a)
    monkeypatch.setattr(cq, "_combine", counted)
    with ThreadPoolExecutor(max_workers=12) as ex:
        docs = list(ex.map(lambda _: read(tmp_path),range(50)))
    assert len(calls)==1 and all(d==docs[0] for d in docs)
    put(tmp_path, [fx.offer(), fx.offer(oid="second")], secs=4)
    assert len(read(tmp_path)["rows"])==2 and len(calls)==2


@pytest.mark.parametrize("reason", ["withheld_transient", "not_examined_budget", "over_byte_cap"])
def test_complete_capture_same_age_fills_a_partial_publication(tmp_path, reason):
    env, o, q, good = graded(tmp_path)
    second = fx.offer(oid="two", line=13.5)
    put(tmp_path, [o, second], secs=0)
    source = fx.snap(tmp_path, "wnba")
    source["counts"][reason] = 1
    # Worker made the file *from this exact capture* but skipped the second offer.
    source["feeds"]["prizepicks"]["at"] = fx.iso(fx.NOW)
    member.write(tmp_path/"wnba"/member.SNAPSHOT_NAME, source)
    doc = read(tmp_path, env=env)
    assert len(doc["rows"]) == 2
    assert next(r for r in doc["rows"] if r["row_id"] == q["id"])["forecast"] == good["forecast"]
    pending = next(r for r in doc["rows"] if r["row_id"] != q["id"])
    assert pending["quote"]["missing_reason"] == "refresh_pending"
    assert not any(k in pending for k in ("forecast", "policy", "history"))
    # The rebuilt read is observed through validation, never available to place a slip.
    check = {**q, "id": pending["row_id"], "line": second["line"], "rev": second["revision"]}
    assert not member.validate(tmp_path, "wnba", check, env=env, now=fx.NOW+timedelta(seconds=6))[1]["ok"]
    put(tmp_path, [o], secs=8)
    assert len(read(tmp_path, 9, env)["rows"]) == 1


def test_partial_analysis_never_takes_an_older_quote(tmp_path):
    env, o, q, _ = graded(tmp_path)
    put(tmp_path, [fx.offer(oid="old")], secs=-5)
    doc = fx.snap(tmp_path, "wnba")
    doc["counts"]["withheld_transient"] = 1
    member.write(tmp_path/"wnba"/member.SNAPSHOT_NAME, doc)
    assert [r["row_id"] for r in read(tmp_path, env=env)["rows"]] == [q["id"]]
