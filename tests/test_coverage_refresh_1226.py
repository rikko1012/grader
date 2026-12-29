"""The member audit must be able to check boards even while nobody is looking."""
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest

import grade_every as grade
import self_audit
import league_ready as ready
import member_coverage as audit
import workspace_dota as dota
import workspace_expansion as expansion
import workspace_newsports as news
from tests.test_league_ready_1223 import site
from tests.test_member_watch_1226 import NOW, pack, sample


def test_only_the_post_publication_hook_can_read_display_grades_in_dota():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(dota))
    hooks = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name == "_publish_for_coverage"]
    assert len(hooks) == 1
    calls = [node.func.attr for node in ast.walk(hooks[0]) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
             and node.func.value.id == "grade_every"]
    assert sorted(calls) == ["board_body", "enabled"]
    tree.body.remove(hooks[0])
    assert "grade_every" not in ast.unparse(tree)
    assert ast.unparse(tree).count("_publish_for_coverage(") == 1


@pytest.fixture
def board(monkeypatch):
    for flag in ("SCOUT_MEMBER_COVERAGE", "SCOUT_DOTA_MEMBER_WARM", "SCOUT_GRADE_EVERY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(grade.time, "time", lambda: NOW)
    monkeypatch.setattr(grade, "_OUT", {})
    monkeypatch.setattr(audit, "_CACHED", {})
    monkeypatch.setattr(self_audit, "_CACHE", {})
    monkeypatch.setattr(self_audit, "holds_of", lambda s: {})
    raw = pack(sample("dota"), sport="dota")
    snap = {"body":raw, "index":{("prizepicks","r1"):object()}, "at":NOW}
    monkeypatch.setattr(dota, "_SNAP", snap)
    monkeypatch.setattr(dota, "_SHORT", [False])
    monkeypatch.setattr(dota, "_build", lambda: (200,raw))
    return raw


def test_dota_publishes_the_exact_member_generation_without_a_visitor(board):
    assert audit._observe("dota", NOW, grade)["state"] == "waiting"
    assert dota._build_shared() == (200, board)
    assert grade._OUT[("dota",None)]["src"] is board
    r = audit._observe("dota", NOW, grade)
    assert r["state"] == "read" and r["index_checked"]
    assert r["counts"]["listed"] == 1 and not r["counts"].get("not_indexed")


def test_dota_publishes_after_holds_and_preserves_short_ttl(board, monkeypatch):
    masked = pack(sport="dota")
    monkeypatch.setattr(self_audit, "board_body", lambda sport, data, snap: masked)
    def make():
        dota._SHORT[0] = True
        return (200, board)
    monkeypatch.setattr(dota, "_build", make)
    assert dota._build_shared() == (200,board,dota.SHORT_KEEP)
    assert grade._OUT[("dota",None)]["src"] is masked


@pytest.mark.parametrize("case", ["disabled", "off", "error", "moved", "moved_during_hold", "failure"])
def test_dota_cannot_publish_a_stale_receipt_or_lose_the_raw_response(board, monkeypatch, case, caplog):
    if case == "disabled":
        monkeypatch.setenv("SCOUT_MEMBER_COVERAGE", "0")
    if case == "off":
        monkeypatch.setenv("SCOUT_DOTA_MEMBER_WARM", "0")
    if case == "error":
        monkeypatch.setattr(dota, "_build", lambda: (503,board))
    if case == "moved":
        monkeypatch.setattr(dota, "_SNAP", {"body":b"next"})
    if case == "moved_during_hold":
        def move(*args):
            monkeypatch.setattr(dota, "_SNAP", {"body":b"next"})
            return board
        monkeypatch.setattr(self_audit, "board_body", move)
    if case == "failure":
        def fail(*a, **kw):
            raise RuntimeError("private detail")
        monkeypatch.setattr(grade, "board_body", fail)
    assert dota._build_shared() == (503 if case == "error" else 200,board)
    assert ("dota",None) not in grade._OUT
    assert "private detail" not in caplog.text
    if case == "failure":
        assert "RuntimeError" in caplog.text


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_compressed_and_worker_cache_change_at_the_earliest_price_expiry(site, sport, monkeypatch):
    site["put"](sport)
    monkeypatch.setattr(ready, "_slot", lambda sport: news._SNAP[sport])
    now = site["now"][0]
    snap = news._SNAP[sport]
    snap.update(price_due=now+25)
    item = site["get"](sport)
    assert item["hard"] == item["until"] == now+25
    assert ready._next(sport,now) <= now+25
    assert ready._why_not(sport,item,now+25) == "document too old"
    assert not ready._late_ok(sport,item,"document too old",now+25)
    site["now"][0] += 25
    site["put"](sport, n=2)
    assert site["get"](sport)["etag"] != item["etag"]


@pytest.mark.parametrize("start, lock, age, left", [(95,80,290,10),(95,5,290,5),(2,5,290,2)])
def test_first_deadline_includes_observation_start_and_lock(start,lock,age,left):
    def at(delta):
        return datetime.fromtimestamp(NOW+delta, timezone.utc).isoformat()
    o = dict(start=at(start), observed_at=at(-age), platform="prizepicks", offer_id="a")
    assert expansion._quote_deadline([o], {("prizepicks","a"):(None,at(lock))}) == NOW+left
    assert expansion._quote_deadline([], {}) == float("inf")


@pytest.mark.parametrize("fresh", [True, False])
def test_unchanged_cache_key_cannot_keep_expired_prices(monkeypatch, fresh):
    sport = "tennis"
    calls = []
    src = {"tennis": {"at": NOW-5, "ua": expansion.units_all.key(), "price_due": NOW}}
    monkeypatch.setattr(expansion, "_SNAP", src)
    monkeypatch.setattr(expansion.time, "time", lambda: NOW)
    def shared(key, fn, ttl, *, stale):
        calls.append((key, ttl, stale))
        if fresh:
            src["tennis"] = dict(src["tennis"], at=NOW, price_due=NOW+60)
    result = expansion.snapshot(SimpleNamespace(shared=shared), sport)
    # Expired prices join a single replacement under the original shared key.
    # No stale result or previous TTL can carry the expired price through.
    assert calls == [(("ws_expansion", sport, expansion.units_all.key()), 0, 0)]
    assert result is (src[sport] if fresh else None)
