"""The schedule alone is never evidence of a pregame forecast."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from sports import store
from sports.model import fwdrec, pregame_witness as witness
from sports.tests.test_fwd1214 import LEAGUES, _event

BEFORE = "2026-03-18T01:00:00Z"
SEAL = "2026-03-18T01:32:00Z"
POLL = "2026-03-18T01:53:00Z"
SAVED = "2026-03-18T01:55:00Z"
LIVE = "2026-03-18T02:03:00Z"
WRONG = "2026-03-18T02:04:00Z"
FINAL = "2026-03-18T04:40:00Z"


@pytest.mark.parametrize("alteration", ("none","no_proof","late","after_seal","different_start","off","wrong_revision"))
def test_conflict_preserves_only_real_earlier_observations(tmp_path, monkeypatch, alteration):
    league = LEAGUES["nba"]
    key = league["ev"]
    with store.opened(tmp_path/"canonical.db") as scon, closing(sqlite3.connect(":memory:")) as con:
        rec = SimpleNamespace(scon=scon, con=con, PREFIX="nmr1", SPORT="nba")
        _event(scon, league,"nba","scheduled", BEFORE)
        _event(scon, league,"nba","scheduled", POLL)
        events = {key:store.revisions(scon,"event","espn",key)[-1][1]}
        if alteration != "no_proof":
            witness.capture(rec,events,SAVED)
            witness.capture(rec,events,SAVED)
            assert con.execute("SELECT COUNT(*) FROM fwd_pregame_clock").fetchone()[0] == 1
        _event(scon,league,"nba","in_progress", LIVE)
        _event(scon,league,"nba","scheduled", WRONG)
        _event(scon,league,"nba","final", FINAL)
        if alteration == "off":
            monkeypatch.setenv("SPORTS_FORWARD_CLOCK_WITNESS","0")
        if alteration == "late":
            con.execute("UPDATE fwd_pregame_clock SET saved=?", (LIVE,))
        if alteration == "different_start":
            con.execute("UPDATE fwd_pregame_clock SET start=?", (SEAL,))
        if alteration == "wrong_revision":
            con.execute("UPDATE fwd_pregame_clock SET rid='wrong'")
        facts = fwdrec._event_facts(scon,key)
        assert fwdrec._timing(facts,SEAL,SEAL)[-1] == "sightings_inconsistent"
        fixed = witness.recover(scon,con,key,facts)
        actual, unresolved, why = fwdrec._timing(fixed,SEAL,SAVED if alteration=="after_seal" else SEAL)
        assert facts == fwdrec._event_facts(scon,key)  # canonical source untouched
        if alteration == "none":
            assert not unresolved and why is None
            assert actual["not_started_seen_at"] == POLL
            source = actual["not_started_source"]
            assert source["checkpoint_at"] == SAVED and source["conflicting_last_seen_at"] == WRONG
        else:
            assert unresolved and why in ("sightings_inconsistent", "not_started_sighting_before_seal")
