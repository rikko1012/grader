"""CFB history prefetch is optional. Every correction still comes from storage."""
from contextlib import closing, contextmanager
from datetime import timedelta
import sqlite3
import time

import pytest

from sports.new_sports import cfb_window as cw, nhl_sources, source_archive, store
from sports.tests.test_cfb_sources_1213 import NOW, make, iso, plain, slate, source

IDS = ["cfb:espn:" + str(i) for i in range(27)]


def prime(path, at=NOW, ids=IDS):
    return cw.prime(path, ids, iso(at), time.monotonic()+5)


@pytest.mark.parametrize("split", [True, False])
def test_clocks_rechecked_even_across_bulk_and_individual_reads(tmp_path, split, monkeypatch):
    p = source(tmp_path, split)
    future = NOW + timedelta(hours=4)
    store.append(p, [make("0", 0, 77, observed_at=iso(NOW), known_at=iso(NOW)),
                     make("1", 0, 65, observed_at=iso(future), known_at=iso(future))])
    with closing(sqlite3.connect(p)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE observed=?",
                   (iso(future), iso(NOW)))
    old, later = plain(p), plain(p, future)
    assert old != later and prime(p) == len(IDS)
    assert not prime(p)
    with monkeypatch.context() as m:
        def cold(*args, **kw):
            pytest.fail("unexpected cold history")
        m.setattr(store, "history", cold)
        m.setattr(nhl_sources.Window, "cache", cold)
        assert slate(p) == old
        assert slate(p, future) == later
    # A new correction in the WAL must invalidate the entire previous snapshot.
    with closing(sqlite3.connect(p)) as keep:
        keep.execute("SELECT 1 FROM observations LIMIT 1").fetchone()
        store.append(p, [make("2", 0, 82, observed_at=iso(NOW), known_at=iso(NOW))])
        assert slate(p) == plain(p) != old


def test_cap_interruption_rollback_and_segmented_source_keep_regular_reader(tmp_path, monkeypatch):
    p = source(tmp_path, False)
    expected = plain(p)
    assert prime(p, ids=IDS + ["nhl:espn:42"]) == 0
    assert cw.prime(p, IDS, iso(NOW), time.monotonic()-1) == 0
    with monkeypatch.context() as m:
        m.setenv("SPORTS_CFB_GROUP_HISTORY_1217","0")
        assert prime(p) == 0
    with monkeypatch.context() as m:
        m.setattr(cw.nhl_window, "MAX_OBSERVATIONS", 30)
        assert not prime(p)
    with monkeypatch.context() as m:
        @contextmanager
        def no_live_only(path):
            yield None
        m.setattr(source_archive, "history_snapshot", no_live_only)
        assert not prime(p)
    assert not p.with_name(".cfb-card-sources-v1.bin").exists()
    assert slate(p) == expected


def test_never_prime_failed_or_conflicting_identity(tmp_path, monkeypatch):
    p = source(tmp_path, False)
    p2 = source(tmp_path, True)
    rows = [dict(offer=dict(id=pid,scope="first_half",stat="rec_yds")) for pid in IDS]
    for i in range(1, 27):
        rows.append(dict(offer=rows[i]["offer"]))
    rows[0]["link"] = {"player_id":"cfb:espn:999"}
    seen=[]
    def resolve(o,*a,**kw):
        return dict(player_id=o["id"], resolved=o["id"] != IDS[1])
    monkeypatch.setattr(cw.identity, "resolve", resolve)
    called=cw.prime
    def watch(p,ids,*args):
        seen.append((p,set(ids)))
        return called(p,ids,*args)
    monkeypatch.setattr(cw,"prime",watch)
    counters={}
    cw.prepare(rows, [], [], iso(NOW), {}, p, p2, time.monotonic()+10, counters)
    assert seen == [(p,set(IDS[2:])), (p2,set(IDS[2:]))]
    assert counters == {"cfb_grouped_full":25, "cfb_grouped_splits":25}


def test_large_refresh_still_checks_every_offer_and_keeps_amounts(tmp_path, monkeypatch):
    from sports.new_sports import member_research
    from sports.tests.test_cfb_usage_1217 import build, stamp, enable_usage

    enable_usage(monkeypatch)
    info, _ = build(tmp_path, monkeypatch)
    offer = info["rows"][0]["offer"]
    def check():
        siblings = [dict(offer=dict(offer, offer_id=str(i), line=200 + i / 10)) for i in range(400)]
        siblings[-1]["link"] = {"player_id":"cfb:espn:someone_else"}
        n = member_research.attach(tmp_path/"cfb","cfb",siblings,stamp(0),4_000_000,12.)
        assert n == 399 and not siblings[-1].get("research_log")
        assert not any(r.get("forecast") or r.get("policy") for r in siblings)
        return [r["research_log"]["point"] for r in siblings[:-1]]

    with monkeypatch.context() as m:
        m.setenv("SPORTS_CFB_GROUP_HISTORY_1217","0")
        reference = check()
    expected = []
    def busy(*args):
        expected.append(1)
        raise sqlite3.OperationalError("not available")
    monkeypatch.setattr(cw, "prime", busy)
    assert check() == reference
    assert len(expected) == 1
