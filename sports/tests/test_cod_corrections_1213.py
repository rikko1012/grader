"""A complete correction check does not pin new games or erase fresh results."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from contextlib import closing
import sqlite3
import pytest
import requests
from sports.new_sports import collect, store
from sports.tests.test_source_recovery_1213 import _cod, _row

START = datetime(2026,12,13,18,30,tzinfo=timezone.utc)


class Clock(datetime):
    at=START
    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz)


@pytest.fixture
def runner(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(collect, "datetime", Clock)
    monkeypatch.setattr(Clock, "at", START)
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    def load(k,at):
        return [dict(_row(i,m,k),observed_at=at,known_at=at)
                for i in range(8) for m in range(1,5)]
    monkeypatch.setattr(collect.history,"cod_match",load)
    def run(events,minutes=0,fail=None,headers=None,archive=False):
        Clock.at=START+timedelta(minutes=minutes)
        def fetch(k):
            calls.append(k)
            if fail and k==1:
                raise requests.HTTPError(response=SimpleNamespace(status_code=fail,headers=headers or {}))
            return k
        return collect.collect("cod",START.date(),tmp_path,4,SimpleNamespace(get=fetch),
                      target_list=[(ev["id"],ev) for ev in events],cursor_name="archive" if archive else None)
    return run,calls,tmp_path/"cod"


def stamps(directory):
    with closing(sqlite3.connect((directory/"history.db").as_uri()+"?mode=ro",uri=True)) as db:
        return list(db.execute("select revision,observed from observations where event='cod:breakingpoint:1' order by rowid")),db.execute(
            "select checked_at from coverage where source_event='1'").fetchone()


def test_verified_old_result_reduces_duplicate_reads(runner):
    run,calls,d=runner
    assert run([_cod()])["fetched"]==1
    before=stamps(d)
    assert len(before[0])==32
    second=run([_cod(),_cod(2)],59)
    assert calls==[1,2] and second["fetched"]==1 and second["reused_results"]==1
    assert second["cycle_complete"] and second["new_rows"]==32
    assert stamps(d)==before
    assert run([_cod()],60)["fetched"]==1
    assert calls==[1,2,1]


def test_new_or_changed_games_and_archive_not_skipped(runner,monkeypatch):
    run,calls,d=runner
    now=dict(_cod(),datetime=(START-timedelta(hours=2)).isoformat())
    run([now]);run([now],10)
    run([_cod()],12);run([_cod()],14,archive=True)
    run([dict(_cod(),team_1_score=1,team_2_score=3)],16)
    run([_cod()],19)
    monkeypatch.setenv("SCOUT_COD_RECHECK_1213","0")
    run([_cod()],21)
    assert calls==[1]*7


@pytest.mark.parametrize("code",[500,502,503,504])
def test_only_proven_old_correction_can_advance_after_provider_error(code,runner):
    run,calls,d=runner
    run([_cod()])
    before=stamps(d)
    r=run([_cod(),_cod(2)],65,fail=code)
    assert r["fetched"]==0 and not r["cycle_complete"]
    assert r["deferred_corrections"][0]["http"]==code
    assert r["deferred_corrections"][0]["event"]=="1"
    assert not r["errors"] and stamps(d)==before
    # Stop on a 5xx and defer other reads until the next scheduled rotation.
    assert calls==[1,1]
    r=run([_cod(),_cod(2)],80)
    assert calls==[1,1,2,1] and r["fetched"]==2 and r["cycle_complete"]
    assert stamps(d)[1]!=before[1]


@pytest.mark.parametrize("status,headers",[(403,{}),(429,{}),(503,{"Retry-After":"600"}),(500,{"Retry-After":"120"})])
def test_manual_or_explicit_provider_holds_always_apply(runner,status,headers):
    run,calls,d=runner
    run([_cod()])
    marker=d/"cursors"/"recent.json";before=marker.read_bytes()
    with pytest.raises(requests.HTTPError):run([_cod()],65,fail=status,headers=headers)
    assert before==marker.read_bytes()


def test_no_proof_no_exemption(runner):
    run,calls,d=runner
    with pytest.raises(requests.HTTPError):run([_cod()],fail=502)
    run([_cod()])
    with pytest.raises(requests.HTTPError):run([_cod()],361,fail=502)
    with pytest.raises(requests.HTTPError):run([dict(_cod(),team_1_score=1,team_2_score=3)],80,fail=502)
    with pytest.raises(requests.HTTPError):run([_cod()],-1,fail=502)
    with pytest.raises(requests.HTTPError):run([_cod()],65,fail=502,archive=True)
    store.coverage(d/"history.db",1,START.isoformat(),0)
    with pytest.raises(requests.HTTPError):run([_cod()],15,fail=502)


def test_incomplete_or_different_identity_never_serves_as_fresh(runner,monkeypatch):
    run,calls,d=runner
    run([_cod()])
    from sports.new_sports import cod_recovery
    monkeypatch.setattr(cod_recovery,"already_complete",lambda *args:False)
    with pytest.raises(requests.HTTPError):
        run([_cod()],10,fail=500)
    assert calls==[1,1]


def test_unavailable_detail_expires_even_after_repeated_outages(runner):
    run,_,d = runner
    run([_cod()])
    before = stamps(d)
    for when in [61,81,121,359]:
        assert run([_cod()],when,fail=503)["deferred_corrections"][0]["last_verified"]==before[1][0]
    with pytest.raises(requests.HTTPError):
        run([_cod()],360,fail=503)
    assert before==stamps(d)
