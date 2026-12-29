"""Cold local portraits must never change a quote, discover an upstream source or cross rosters."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
from types import SimpleNamespace

import pytest

import img_cache as cache
import img_index as index
import img_newsports as photos
from tests.test_roster_portrait_generation_1229 import NOW, add, isolated, offer, publish, slate  # noqa: F401

CFB = "cfb"


def store(pid, age=15):
    url = add(CFB, pid)
    key = "p", CFB, "".join(pid.split(":")[1:])
    path = cache.path_of(key)
    os.utime(path, (NOW-age, NOW-age))
    return key, url


def cold(monkeypatch, *, linked=True, age=15, pictures=True):
    main = offer(CFB, 1, linked=True)
    other = offer(CFB, 2, linked=linked)
    first, pid = main["link"]["player_id"], other.get("link", other["offer"])["player_id"]
    key, url = store(pid, age)
    cache.reset()  # disk survived a process restart
    store(first)   # first page has only this file ready in memory
    assert not cache.in_memory(key)
    with monkeypatch.context() as request:
        request.setattr(cache, "ready", forbid)
        snap = publish(monkeypatch, CFB, [main, other], pictures=pictures)
    assert set(json.loads(snap["portrait_preview"])["p"]) == {first}
    return snap, first, pid, key, url


def forbid(*a, **kw):
    pytest.fail("No full list, registration, network access or profile lookup")


def guard(monkeypatch):
    for obj, name in ((cache, "register"), (cache, "enqueue"), (cache, "fetch_one"),
                      (photos.img_profiles, "lookup"), (index, "_snap"), (index, "build")):
        monkeypatch.setattr(obj, name, forbid)


def visible():
    # The member request never waits for a competing image build.
    with index._SPORT_LOCKS[CFB]:
        return json.loads(index.index(None, CFB))["p"]


@pytest.mark.parametrize("enabled", ["0", "1"])
def test_cfb_comparison_switch_keeps_current_portraits_and_rejects_old_roster(monkeypatch, slate, enabled):
    monkeypatch.setenv("SPORTS_CFB_PP_FANTASY_1229", enabled)
    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    _, url = store(pid)
    snap = publish(monkeypatch, CFB, [row])
    assert photos.published(CFB) is snap and visible()[pid][0] == url
    monkeypatch.setenv("SPORTS_CFB_PP_FANTASY_1229", "0" if enabled == "1" else "1")
    assert photos.published(CFB) == {} and not visible()
    updated = publish(monkeypatch, CFB, [row])
    assert photos.published(CFB) is updated and visible()[pid][0] == url


@pytest.mark.parametrize("other_ready", [False, True])
def test_first_reader_can_recover_from_zero_known_cfb_files(slate, monkeypatch, other_ready):
    guard(monkeypatch)
    linked, native = offer(CFB, 1, linked=True), offer(CFB, 2)
    ids = [linked["link"]["player_id"], native["offer"]["player_id"]]
    urls = {pid: store(pid)[1] for pid in ids}
    store("cfb:prizepicks:3")  # not part of this roster
    cache.reset()
    if other_ready:
        add("nhl", "nhl:nhl:501")
    with monkeypatch.context() as request:
        request.setattr(cache, "ready", forbid)
        snap = publish(monkeypatch, CFB, [linked, native])
        with index._SPORT_LOCKS[CFB]:
            assert index.index(None, CFB) is index.EMPTY
    index._warm_cfb_preview()
    assert visible() == {pid: [url, "", "AAA"] for pid, url in urls.items()}
    assert not index._COLD_CFB and not cache.status()["queued"] and not cache.status()["registered"]
    assert not cache.in_memory(("p", CFB, "prizepicks3"))
    publish(monkeypatch, CFB, [native], pictures=False)
    assert not visible() and photos.published(CFB) is not snap


@pytest.mark.parametrize("changed", ["same", "expired", "replaced"])
def test_empty_full_list_can_learn_a_current_first_page_without_a_version_bump(slate, monkeypatch, changed):
    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    key, url = store(pid)
    cache.reset()
    snap = publish(monkeypatch, CFB, [row])
    record = next(iter(snap["index"].values()))["rec"]
    with monkeypatch.context() as cold_read:
        cold_read.setattr(cache, "register", lambda *args: True)
        cold_read.setattr(cache, "ready", lambda key: None)
        # The route gives only this exact object a separate, revalidated cache entry.
        assert index.index(None, CFB, wait=True) is index.EMPTY
    before = cache.version()
    assert not cache.in_memory(key)
    assert index.first(None, CFB, [record], snap)["p"][pid][0] == url
    assert cache.version() == before
    guard(monkeypatch)
    monkeypatch.setattr(cache, "ready", forbid)
    assert index.index(None, CFB, wait=True) is index.EMPTY
    slate.now += index.MIN_REBUILD_S
    original = index._picture_list

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        if changed == "expired":
            slate.now += 160
        elif changed == "replaced":
            monkeypatch.setattr(index, "_picture_list", original)
            publish(monkeypatch, CFB, [offer(CFB, 2, linked=True)])
        return result

    monkeypatch.setattr(index, "_picture_list", delayed)
    out = index.index(None, CFB, wait=True)
    if changed == "same":
        assert json.loads(out)["p"] == {pid: [url, "", "AAA"]}
    else:
        assert out is index.EMPTY and index._MEMO[CFB][3] is index.EMPTY


@pytest.mark.parametrize("linked", [False, True])
def test_warmer_finds_the_current_local_key_before_first_full_list(slate, monkeypatch, linked):
    guard(monkeypatch)
    snap, first, pid, key, url = cold(monkeypatch, linked=linked)
    with monkeypatch.context() as request:
        request.setattr(cache, "ready", forbid)
        assert set(visible()) == {first}
    assert cache.STEPS.count(index._warm_cfb_preview) == 1
    body = snap["body"]
    index._warm_cfb_preview()
    assert cache.in_memory(key)
    with monkeypatch.context() as request:
        request.setattr(cache, "ready", forbid)
        assert set(visible()) == {first, pid} and visible()[pid][0] == url
        index._warm_cfb_preview()
    assert snap["body"] is body and not index._COLD_CFB and CFB not in index._MEMO
    assert not cache.status()["queued"] and not cache.status()["registered"]


@pytest.mark.parametrize("fault", ["withdrawn", "expired", "stale", "future", "missing", "retired", "done"])
def test_do_not_read_after_withdrawal_or_publish_stale_files(slate, monkeypatch, fault):
    guard(monkeypatch)
    age = cache.REFRESH_S if fault == "stale" else -1 if fault == "future" else 5
    snap, _, _, key, _ = cold(monkeypatch, linked=False, age=age, pictures=fault != "withdrawn")
    if fault == "expired": slate.now += 160
    if fault == "missing": cache.path_of(key).unlink()
    if fault == "retired": publish(monkeypatch, CFB, [offer(CFB, 1, linked=True)])
    if fault == "done": index._MEMO[CFB] = (0, (0, snap["portrait_gen"]), NOW, index.EMPTY)
    before = snap["portrait_preview"]
    monkeypatch.setattr(cache, "ready", forbid)
    index._warm_cfb_preview()
    assert snap["portrait_preview"] == before and not cache.in_memory(key)
    assert not index._COLD_CFB


def test_replacement_during_disk_read_never_gets_the_previous_preview(slate, monkeypatch):
    old, first, pid, _, _ = cold(monkeypatch)
    guard(monkeypatch)
    ready = cache.ready
    original = old["portrait_preview"]

    def replace(key):
        publish(monkeypatch, CFB, [offer(CFB, 1, linked=True), offer(CFB, 3, linked=True)])
        return ready(key)

    monkeypatch.setattr(cache, "ready", replace)
    index._warm_cfb_preview()
    assert photos.published(CFB) is not old and old["portrait_preview"] == original
    assert set(visible()) == {first} and pid not in visible()
    assert index._COLD_CFB[0] == photos.published(CFB)["portrait_gen"]


def test_limit_each_turn_and_do_no_work_after_full_build(slate, monkeypatch):
    guard(monkeypatch)
    cache.reset()
    store("cfb:espn:501")
    rows = [offer(CFB, i, linked=True) for i in range(1, 601)]
    publish(monkeypatch, CFB, rows)
    pending = index._COLD_CFB[1]
    assert len(pending) == 599
    assert pending[-1] == ("p", CFB, "espn502")
    index._warm_cfb_preview()
    assert 343 <= len(pending) < 599
    index._MEMO[CFB] = (0, (0, 0), NOW, index.EMPTY)
    monkeypatch.setattr(cache, "path_of", forbid)
    index._warm_cfb_preview()
    assert not index._COLD_CFB


@pytest.fixture
def request_list(slate, monkeypatch):
    import server
    import workspace_api

    monkeypatch.setenv("SCOUT_IMG_INDEX_BG", "1")
    monkeypatch.setenv("SCOUT_IMG_INDEX_BEHIND", "1")
    monkeypatch.setattr(cache, "fetch_one", forbid)
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "STATS", dict(server.STATS))
    monkeypatch.setattr(workspace_api, "access", lambda h, srv, q: {CFB: h.entitled})

    def get(*, member=True, entitled=True, upgrade=True, etag=None):
        h = server.Handler.__new__(server.Handler)
        h.path = "/img/index/cfb.json"
        h.headers = {"If-None-Match": etag} if etag else {}
        h._v3_on = lambda: True
        h.allowed = lambda: member
        h.entitled = entitled
        h._upgrade_on = lambda q: upgrade
        responses = []
        h._write_response = lambda code, data, ctype, headers: responses.append((code, data, headers))
        assert h._img_route(SimpleNamespace(path=h.path), {})
        assert len(responses) == 1
        return responses[0]

    return get


def drained():
    lock = index._SPORT_LOCKS[CFB]
    assert lock.acquire(timeout=3)
    lock.release()


@pytest.mark.parametrize("delayed", ["snapshot", "file"])
def test_member_request_never_waits_for_first_roster_or_file_read(request_list, monkeypatch, delayed):
    import workspace_newsports as board

    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    key, url = store(pid)
    cache.reset()
    started, resume = threading.Event(), threading.Event()
    callers = []

    def block():
        callers.append(threading.current_thread().name)
        started.set()
        assert resume.wait(4)

    if delayed == "snapshot":
        def snapshot(srv, sport):
            block()
            return publish(monkeypatch, sport, [row])
        monkeypatch.setattr(board, "snapshot", snapshot)
    else:
        publish(monkeypatch, CFB, [row])
        monkeypatch.setattr(board, "snapshot", forbid)
        path_of = cache.path_of

        def local_path(k):
            if k == key and not resume.is_set():
                block()
            return path_of(k)
        monkeypatch.setattr(cache, "path_of", local_path)

    with ThreadPoolExecutor(max_workers=6) as pool:
        try:
            first = pool.submit(request_list)
            assert started.wait(2)
            status, body, headers = first.result(timeout=1)
            assert status == 200 and headers == {"Cache-Control": "private, no-store"}
            assert json.loads(body) == dict(n={}, p={}, tn={}, warming=True)
            others = [pool.submit(request_list, etag="*") for _ in range(20)]
            assert all(f.result(timeout=1) == (status, body, headers) for f in others)
            assert index.index(None, CFB) is index.EMPTY
            assert index.index(None, CFB, wait=True) is index.EMPTY
            assert CFB not in index._MEMO
        finally:
            resume.set()
            drained()
    assert callers == ["img-index"]
    status, body, headers = request_list()
    assert status == 200 and "warming" not in json.loads(body)
    assert json.loads(body)["p"] == {pid: [url, "", "AAA"]}
    assert request_list(etag=headers["ETag"])[0] == 304
    assert index._board_token(index._MEMO[CFB]) == photos.published(CFB)["portrait_gen"]


@pytest.mark.parametrize("change", ["rebind", "expiry", "withdraw"])
def test_queued_cfb_result_cannot_cross_its_roster_or_deadline(request_list, slate, monkeypatch, change):
    import workspace_newsports as board

    row = offer(CFB, 1)
    pid = row["offer"]["player_id"]
    store(pid)
    cache.reset()
    publish(monkeypatch, CFB, [row])
    built, resume = threading.Event(), threading.Event()
    original = index.build

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        assert pid in json.loads(result[1])["p"]
        built.set()
        assert resume.wait(4)
        return result

    with monkeypatch.context() as worker:
        worker.setattr(index, "build", delayed)
        try:
            assert request_list()[1] is index.WARMING
            assert built.wait(2)
            if change == "rebind":
                linked = offer(CFB, 1, linked=True)
                official = linked["link"]["player_id"]
                url = store(official)[1]
                publish(monkeypatch, CFB, [linked])
                assert json.loads(request_list()[1])["p"] == {official: [url, "", "AAA"]}
            else:
                if change == "expiry":
                    slate.now += 150
                else:
                    board._SNAP[CFB]["index"].clear()
                assert request_list()[1] is index.EMPTY
        finally:
            resume.set()
            drained()
    assert CFB not in index._MEMO
    assert pid not in json.loads(index.index(None, CFB, wait=True))["p"]


def test_warming_requires_access_and_a_real_build(request_list, monkeypatch):
    monkeypatch.setattr(index, "_snap", forbid)
    monkeypatch.setattr(index, "build", forbid)
    with monkeypatch.context() as guard:
        guard.setattr(index, "index", forbid)
        assert request_list(member=False)[0] == 403
        assert request_list(entitled=False)[0] == 404
        assert request_list(upgrade=False)[0] == 404

    def unavailable(*a, **kw):
        raise RuntimeError("no thread available")

    monkeypatch.setattr(threading, "Thread", unavailable)
    assert request_list()[1] is index.EMPTY
    assert not index._SPORT_LOCKS[CFB].locked()
    assert CFB not in index._MEMO


def test_no_roster_throttles_misses_but_does_not_hide_the_next_publication(request_list, monkeypatch):
    attempts = []
    monkeypatch.setattr(index, "_snap", lambda *a: attempts.append(1))
    index._MEMO[CFB] = (1, (1, (), ()), NOW, b'{"p":{"legacy":["bad"]}}')
    assert request_list()[1] in (index.WARMING, index.EMPTY)
    drained()
    assert request_list()[1] is index.EMPTY
    assert attempts == [1]
    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    store(pid)
    publish(monkeypatch, CFB, [row])
    try:
        assert set(json.loads(request_list()[1])["p"]) == {pid}
    finally:
        drained()
    assert attempts == [1]


def test_worker_reuses_a_new_publication_and_can_retry_a_completed_empty_list(request_list, slate, monkeypatch):
    queued = []
    monkeypatch.setattr(threading, "Thread", lambda target, **kw: SimpleNamespace(start=lambda: queued.append(target)))
    monkeypatch.setattr(index, "_snap", forbid)
    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    assert request_list()[1] is index.WARMING
    snap = publish(monkeypatch, CFB, [row])
    queued.pop()()
    assert request_list()[1] is index.EMPTY and not queued
    assert index._board_token(index._MEMO[CFB]) == snap["portrait_gen"]
    url = store(pid)[1]
    slate.now += index.MIN_REBUILD_S
    assert request_list()[1] is index.WARMING
    queued.pop()()
    assert json.loads(request_list()[1])["p"] == {pid: [url, "", "AAA"]}
    assert not queued


@pytest.mark.parametrize("mode", ["default", "wait", "SCOUT_IMG_INDEX_BG", "SCOUT_IMG_INDEX_BEHIND"])
def test_non_http_and_rollback_keep_the_synchronous_first_read(request_list, mode, monkeypatch):
    row = offer(CFB, 1, linked=True)
    pid = row["link"]["player_id"]
    store(pid)
    cache.reset()
    publish(monkeypatch, CFB, [row])
    monkeypatch.setattr(threading, "Thread", forbid)
    if mode.startswith("SCOUT"):
        monkeypatch.setenv(mode, "0")
        response = request_list()[1]
    else:
        wait = mode == "wait"
        response = index.index(None, CFB, wait=wait, warming=wait)
    assert set(json.loads(response)["p"]) == {pid}
