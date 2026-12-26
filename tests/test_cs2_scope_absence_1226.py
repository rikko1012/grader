"""Offline participation evidence only. Never score a substitute as the selected athlete."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest
import hltv
import picklog
import cs2_result_identity as identity
from tests.test_cs2_result_identity_1214 import Fixture, START, missing


class Final(Fixture):
    def __init__(self, *, maps=3, entered=(), secondary=False, bracket=False):
        super().__init__()
        self.game = [(START.date(), "Open", "North", "South", *{1: (0, 1, "bo1"), 2: (0, 2, "bo3"), 3: (1, 2, "bo3")}[maps])]
        self.maps = self.maps[:maps]
        self.overview, self.details = self.overview[:10 * maps], self.details[:10 * maps]
        self.scores = self.scores[:2 * maps]
        if maps == 3:
            self.scores[2] = (1, 11, "North", 13)
            self.scores[3] = (1, 22, "South", 7)
            self.scores[4] = (5, 11, "North", 8)
            self.scores[5] = (5, 22, "South", 13)
        self.bracket = bracket
        self.map_label = "Dust 2"
        self.prior_day = START.date() - timedelta(days=1)
        self.completed = START - timedelta(days=1)
        for n in entered:
            i = (n - 1) * 10
            m, t, _, _, k = self.overview[i]
            s, _, _, _, h = self.details[i]
            self.overview[i] = (m, t, 1099, "J", k)
            self.details[i] = (s, t, 1099, k, h)
        self.secondary = []
        if secondary:
            self.maps = [(n, m, s, 0) for n, m, s, _ in self.maps]
            self.secondary, self.details = self.details, []

    def execute(self, sql, args):
        assert sql.strip().startswith("SELECT")
        if "SELECT min(ps.teamid)" in sql:
            assert "hist.date<mo.date" in sql and "hist.date>=mo.date-60" in sql
            assert "AND mo.forfeited_maps=0" in sql and "q.status='done'" in sql
            team_id = 11 if self.team and args == (1099, "J", "North", 821) else None
            self.reply = [(*game, team_id) for game in self.game]
        elif "FROM map_headshots" in sql:
            assert args == ([m[2] for m in self.maps], 821)
            assert "h.matchid=%s" in sql and "ps.playerid=h.playerid" in sql and "ps.sideid=0" in sql
            self.reply = self.secondary
        elif "SELECT name FROM maps" in sql:
            assert args == (self.maps[0][1],)
            self.reply = [(self.map_label,)]
        elif "FROM map_player_stats" in sql:
            assert args == ([m[2] for m in self.maps], 821)
            self.reply = self.details
        elif "SELECT 1 FROM match_overview" in sql:
            self.reply = [(1,)]
        elif "mo.event=%s" in sql:
            assert self.bracket
            super().execute(sql, args)
            assert args[2] == START.date() + timedelta(days=1)
            self.reply = [(*v, self.prior_day, self.completed) for v in self.reply]
        else:
            super().execute(sql, args)


def proof(data, **change):
    return identity.scoped_absence(data, missing(**change), 821)


@pytest.mark.parametrize("secondary", [False, True])
def test_only_the_selected_maps_count_for_a_mid_match_substitution(secondary):
    data = Final(entered=(2, 3), secondary=secondary)
    answer = proof(data)
    assert answer["action"] == "void" and answer["verified"] is True
    assert answer["maps_absent"] == [1] and answer["maps_played"] == [2, 3]
    assert answer["rule"] == "player_missed_map_in_scope"
    other = proof(data, book="prizepicks")
    assert other["action"] == "pending" and other["verified"] is False
    assert proof(data, book=None) is None
    assert identity.missed_series(data, missing(), 821) is None


def test_one_map_and_two_map_full_absences_need_both_rosters():
    one = proof(Final(maps=1, secondary=True), scope="1")
    assert one["action"] == "void" and one["maps_absent"] == [1]
    two = proof(Final(maps=2, secondary=True))
    assert two["action"] == "void" and two["maps_absent"] == [1, 2]
    assert proof(Final(maps=1), scope="12") is None
    assert proof(Final(maps=1, entered=(1,)), scope="1") is None
    assert proof(Final(entered=(1, 2))) is None


def test_placeholder_opponent_requires_exact_earlier_qualifier():
    data = Final(bracket=True)
    opts = {"opponent": "East/South winner"}
    answer = proof(data, **opts)
    assert answer["action"] == "void" and answer["qualifier"] == 820
    for prior in ([], data.prior * 2, [(820, "East", "South", 2, 0, "bo3")], [(821, "South", "East", 2, 0, "bo3")]):
        data.prior = prior
        assert proof(data, **opts) is None


def test_same_day_bracket_requires_a_final_before_the_listed_match():
    data = Final(bracket=True)
    data.prior_day = START.date()
    data.completed = START - timedelta(minutes=21)
    opts = {"opponent": "East/South winner"}
    assert proof(data, **opts)["qualifier"] == 820
    for bad in (None, START, START + timedelta(seconds=1), START.replace(tzinfo=None), START - timedelta(days=1)):
        data.completed = bad
        assert proof(data, **opts) is None
    data.completed = START - timedelta(minutes=21)
    for start in ("invalid", START.date().isoformat(), (START + timedelta(days=1)).isoformat()):
        assert proof(data, match_start=start, **opts) is None
    data.prior *= 2
    assert proof(data, **opts) is None


def test_map_code_requires_a_complete_single_map_matching_both_round_scores():
    data = Final(maps=1, secondary=True)
    data.game = [(*data.game[0][:4], 17, 19, "d2")]
    data.scores = [(4, 11, "North", 17), (4, 22, "South", 19)]
    assert proof(data, scope="1")["maps_absent"] == [1]
    assert proof(data) is None
    data.map_label = "Mirage"
    assert proof(data, scope="1") is None
    data.map_label = "Dust 2"
    for x, y in [(15, 19), (19, 17), (17, 18), (13, 12), (15, 16), (13, 4), (16, 11)]:
        data.game = [(*data.game[0][:4], x, y, "d2")]
        assert proof(data, scope="1") is None
    data.game = [(*data.game[0][:4], 17, 19, "d2")]
    data.team = []
    assert proof(data, scope="1") is None


@pytest.mark.parametrize("score,complete", [
    ((13, 11), True), ((13, 12), False), ((16, 12), True), ((16, 15), False),
    ((19, 15), True), ((19, 17), True), ((18, 16), False), ((14, 10), False),
])
def test_final_score_shape(score, complete):
    assert identity._complete_score(*score) == complete


def test_corrupt_identity_or_bare_scores_cannot_prove_absence():
    data = Final(maps=2, secondary=True)
    row = missing()
    del row["scope"]
    assert identity.scoped_absence(data, row, 821) is None
    data.secondary = [(*r[:4], 0) for r in data.secondary]
    assert proof(data) is None



@pytest.mark.parametrize("change", [
    {"player_id": 1001}, {"slug": "other"}, {"match_slug": "hltv-123"}, {"status": "settled"},
    {"team": "Other"}, {"opponent": "South substitutes"}, {"match_start": "2024-01-01"},
    {"book": "unknown"}, {"scope": "123"}, {"prop": "other"},
])
def test_missing_or_mismatched_direct_keys_are_not_repaired(change):
    assert proof(Final(), **change) is None


@pytest.mark.parametrize("case", ["prior", "duplicate", "other_team", "near_name", "one_bad_kill", "incomplete",
                                   "partial", "missing_round", "no_final", "mixed_partial", "wrong_hs", "same_nick"])
def test_incomplete_or_conflicting_appearances_are_not_absences(case):
    d = Final(entered=(2, 3), secondary=True)
    if case == "prior":
        d.team = []
    elif case == "duplicate":
        d.secondary[1] = d.secondary[0]
    elif case == "other_team":
        d.overview[10] = (1, 22, 1099, "J", 7)
    elif case == "near_name":
        d.overview[10] = (1, 11, 1099, "J2", 7)
    elif case == "one_bad_kill":
        d.secondary[0] = (101, 11, 1001, 11, 6)
    elif case == "incomplete":
        d.secondary.pop()
    elif case == "partial":
        d.maps[0] = (1, 4, 101, 17)
    elif case == "missing_round":
        d.maps.pop()
    elif case == "no_final":
        d.game = []
    elif case == "mixed_partial":
        d.details = [d.secondary[0]]
    elif case == "wrong_hs":
        d.secondary[0] = (101, 11, 1001, 10, 11)
    else:
        d.overview[0] = (4, 11, 1001, "j", 10)
    assert proof(d) is None


def wire(monkeypatch, fixture, ids=(1099,)):
    saved = {}
    monkeypatch.setattr(hltv, "_connect", lambda: fixture)
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: {"found": False})
    monkeypatch.setattr(hltv, "_series_rows", lambda *a, **kw: [])
    monkeypatch.setattr(hltv, "opponent_rows", lambda *a: ([], None))
    monkeypatch.setattr(picklog, "_player_identity", lambda *a: (list(ids), False))
    monkeypatch.setattr(picklog, "_rename_roster_ok", lambda *a: True)
    monkeypatch.setattr(picklog, "schedule_obs", lambda *a: [])
    monkeypatch.setattr(picklog, "_save_obs", lambda *a: None)
    monkeypatch.setattr(picklog, "_save_result", lambda key, detail: saved.update(detail))
    monkeypatch.setattr(picklog, "_hltv_start_evidence", lambda *a: (START, START, "fixture"))
    monkeypatch.setattr(picklog, "_set_result", lambda r, u, now: u)
    return lambda row: picklog._settle_one(None, None, row, START + timedelta(days=4)), saved


@pytest.mark.parametrize("maps,entered,changes", [
    (3, (2, 3), {"prop": "hs"}), (3, (2, 3), {"prop": "kills"}), (2, (), {"prop": "kills"}),
    (2, (), {"prop": "hs"}), (3, (), {"opponent": "East/South winner"}), (1, (), {"scope": "1"}),
])
def test_open_direct_selections_follow_the_existing_timing_and_outcome_path(monkeypatch, maps, entered, changes):
    data = Final(maps=maps, entered=entered, secondary=True, bracket=True)
    run, saved = wire(monkeypatch, data)
    row = missing(**changes)
    before = deepcopy(row)
    assert run(row) == ("void", None, None, None)
    assert row == before and saved["dnp"]["verified"] is True and saved["schedule"]
    assert saved["dnp"]["player_id"] == 1099 and saved["dnp"]["match"] == 821
    monkeypatch.setattr(picklog, "_hltv_start_evidence", lambda *a: (None, None, "unknown"))
    assert run(row) is None and saved["rule_pending"]["rule"] == "reschedule"


def test_unpublished_partial_rule_is_preserved_with_exact_evidence(monkeypatch):
    run, saved = wire(monkeypatch, Final(entered=(2, 3)))
    assert run(missing(book="prizepicks")) is None
    assert saved["rule_pending"]["rule"] == "player_missed_map_in_scope"
    assert saved["rule_pending"]["platform"] == "prizepicks"


def test_never_supersede_a_prior_hold_or_cross_an_ambiguous_player(monkeypatch):
    run, saved = wire(monkeypatch, Final(maps=1, secondary=True), ids=(1099, 1100))
    assert run(missing(scope="1")) is None and not saved
    run, saved = wire(monkeypatch, Final(entered=(2, 3)))
    note = {"rule_pending": {"rule": "forfeit_in_scope", "platform": "underdog"}}
    assert run(missing(result=json.dumps(note))) is None and not saved
    monkeypatch.setenv("CS2_SCOPE_ABSENCE_1226", "0")
    assert run(missing()) is None and not saved


@pytest.mark.parametrize("line", [11.5, 12.5])
def test_no_prior_team_on_the_single_map_stays_open_past_the_age_clock(monkeypatch, line):
    data = Final(maps=1, secondary=True)
    data.game = [(*data.game[0][:4], 17, 19, "d2")]
    data.scores = [(4, 11, "North", 17), (4, 22, "South", 19)]
    data.team = []
    _, saved = wire(monkeypatch, data)
    row = missing(scope="1", line=line)
    assert picklog.scope_result(row)["status"] == "wait"
    expired = START + timedelta(days=picklog.VOID_AFTER_D + 60)
    assert picklog._settle_one(None, None, row, expired) is None
    assert not saved
