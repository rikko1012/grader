"""Cold local portraits must never change a quote, discover an upstream source or cross rosters."""
import json
import os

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
