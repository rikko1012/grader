"""Auto-build audit 2026-12-17, server items 4-6: the first build after a deploy, one CS2 match under two ids, the asked count and empty
batches in the review tools. Items 1-3: tests/test_generate_carry_1217.py. Synthetic boards; no network."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import autobuild_log
import matchid
import server
import slip_audit
import slip_quality as sq
import workspace_api
from tests.test_autobuild_stages import _Srv, _cs2_snap
from tests.test_autobuild_warm_1210 import cold, fx, gen  # noqa: F401  (fx is the fixture)
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_autobuild_stages import rec

# ---- 4: warm every default sport, and say how long builds take ---------------------------------------------------------------------


def test_the_boot_pass_warms_every_sport_ticked_by_default(fx, monkeypatch):  # noqa: F811
    built = []
    real = sq.pool
    monkeypatch.setattr(sq, "pool", lambda *a, **k: built.append(next(iter(k["feeds"]))) or real(*a, **k))
    stages = workspace_api.autobuild_warm_once(server, board_wait_s=0)
    assert {"pool", "pool_nba", "pool_nfl", "pool_lol"} <= set(stages) and {"cs2", "nba", "nfl"} <= set(built)
    built.clear()
    gen(fx, "generate?platform=prizepicks&type=power&slips=8&picks=2&sports=cs2,nba,nfl")
    assert not built                                                                # the member's first default build builds no pool


def test_the_warm_pass_waits_for_members_and_survives_a_sport_that_is_down(fx, monkeypatch):  # noqa: F811
    slept = []
    monkeypatch.setattr(workspace_api, "_GEN_NOW", [1])

    def sleep(s):
        slept.append(s)
        if len(slept) == 3:
            workspace_api._GEN_NOW[0] = 0
    real = workspace_api._slip_pool
    monkeypatch.setattr(workspace_api, "_slip_pool", lambda srv, sport, *a, **k: (_ for _ in ()).throw(RuntimeError("down")) if sport == "nba" else real(srv, sport, *a, **k))
    stages = workspace_api.autobuild_warm_once(server, board_wait_s=0, sleep=sleep)
    assert slept == [1, 1, 1] and workspace_api.AUTOBUILD_WARM["boot_done"] and "pool_nfl" in stages


def test_the_warm_pass_asks_again_until_a_sports_board_is_there(fx, monkeypatch):  # noqa: F811
    """Live 2026-12-17: after a restart the NBA / NFL / LoL boards answered None in 0.0 s, so one ask warmed nothing."""
    asked, slept = [], []
    real = workspace_api._slip_pool

    def pool(srv, sport, *a, **k):
        asked.append(sport)
        return None if (sport == "nba" and asked.count("nba") < 3) or sport == "lol" else real(srv, sport, *a, **k)
    monkeypatch.setattr(workspace_api, "_slip_pool", pool)
    workspace_api.autobuild_warm_once(server, board_wait_s=20, sleep=slept.append)
    assert asked.count("nba") == 3 and asked.count("nfl") == 1                     # kept asking, then moved on
    assert asked.count("lol") == 1 + 20 // workspace_api.AUTOBUILD_WARM_POLL_S      # never there: bounded, members not held up
    assert workspace_api.AUTOBUILD_WARM["boot_done"]


def test_generate_timings_name_settings_never_members(fx):  # noqa: F811
    workspace_api.GEN_TIMES.clear()
    gen(fx, user="u1")
    gen(fx, user="u2")
    t = workspace_api.gen_timings()
    assert [r["built"] for r in t["recent"]] == [True, False] and t["built"]["n"] == t["shared"]["n"] == 1 and t["failed"] == 0
    assert "u1" not in json.dumps(t) and set(t["recent"][0]) == {"at", "s", "built", "ok", "mode", "platform", "sports", "slips", "picks"}
    assert workspace_api._GEN_NOW[0] == 0


# ---- 5: one match, two ids ---------------------------------------------------------------------------------------------------------

T0 = datetime.now(timezone.utc) + timedelta(hours=3)


@pytest.fixture(autouse=True)
def names_only(monkeypatch):
    """Team identity from names and the maintained aliases; HLTV's tables count as loaded and are never read here."""
    monkeypatch.setattr(matchid, "ready", lambda: True)
    monkeypatch.setattr(matchid, "team_key", lambda name: None)
    matchid._IDENT.clear()
    yield
    matchid._IDENT.clear()


def test_a_build_before_the_hltv_tables_are_read_never_waits_for_them(monkeypatch):
    monkeypatch.setattr(matchid, "ready", lambda: False)
    monkeypatch.setattr(matchid, "same_team", lambda a, b: pytest.fail("would read HLTV"))
    rows = [_row("a", "hltv:1", "hltv-1", "p1", "ABT", "Famalicao"), _row("b", None, None, "p2", "Famalicao", "ABT")]
    assert len(set(_events(monkeypatch, rows)[1].values())) == 2


def _row(rid, match_id, slug, player, team, opp, start=T0, p=0.62, book="underdog"):
    r = rec("cs2", book=book, rid=rid, event=match_id or slug or "x", player=player, team=team, p=p, now=datetime.now(timezone.utc))
    # Supply the same private line proof as test_autobuild_stages._cs2_row.
    # These fixtures exercise event identity after the native leg check.
    x = {"match_id": match_id, "match_slug": slug, "team_name": team, "opp_name": opp, "matchup": f"{team} v {opp}", "start": start.isoformat(), "_rec": r,
         "p": p, "line": r["offer"]["line"], "graded_line": r["offer"]["line"], "graded_model": "test-version"}
    r["event"]["id"] = workspace_api.event_id(x)[0]
    return x


def _events(monkeypatch, rows):
    monkeypatch.setattr(workspace_api, "_sport_snap", lambda srv, s: _cs2_snap(rows, None))
    monkeypatch.setattr(workspace_api, "record_of", lambda x: x["_rec"])
    workspace_api._SLIP_POOL.clear()
    legs = workspace_api._slip_pool(_Srv(), "cs2", None)[0]
    workspace_api._SLIP_POOL.clear()
    return legs, {l["row_id"]: l["event"] for l in legs}


def test_a_row_without_a_slug_joins_its_match_by_teams_and_start(monkeypatch):
    rows = [_row("a", "hltv:2401226", "hltv-2401226", "p1", "Famalicão", "ABT Esports"), _row("b", None, None, "p2", "ABT", "Famalicao", T0 + timedelta(minutes=10))]
    assert workspace_api.event_id(rows[1])[0].startswith("row-")
    legs, ev = _events(monkeypatch, rows)
    assert set(ev.values()) == {"hltv:2401226"}
    b = sq.build(workspace_api._ranked(legs), {"platform": "underdog", "entry_type": "standard", "count": 2, "size": 2, "lines": "all"})
    assert b["slips"] == [] and b["shortage"]                                       # was: both teams of one match on a one-per-match slip
    assert next(l for l in legs if l["row_id"] == "b")["source_event"].startswith("row-")   # the page maps the leg back to its own row


def test_the_real_case_one_name_nobody_links(monkeypatch):
    """2026-12-16 15:30Z: Underdog's row said "ABT vs FC Famalicão Esports", a name no alias maps to HLTV's Famalicão, so it had no slug."""
    real = {"matchup": "ABT vs FC Famalicão Esports", "start": "2026-12-16T19:45:00Z"}
    assert workspace_api.event_id(real)[0] == "row-cfd67f927fac"                    # the id in the saved slips
    assert not matchid.same_team("FC Famalicão Esports", "Famalicão")
    a = _row("a", "hltv:2401226", "hltv-2401226", "p1", "Famalicão", "ABT Esports")
    b = _row("b", None, None, "p2", "ABT", "FC Famalicão Esports")
    b.update(team_name=None, opp_name=None, team="ABT", opponent="FC Famalicão Esports")
    legs, ev = _events(monkeypatch, [a, b])
    assert set(ev.values()) == {"hltv:2401226"}
    b["start"] = (T0 + timedelta(minutes=5)).isoformat()                            # one name only joins at the very same start
    b["_rec"]["event"]["id"] = workspace_api.event_id(b)[0]
    assert len(set(_events(monkeypatch, [a, b])[1].values())) == 2
    for x in (a, b):
        x["team_name"], x["start"] = "TBD", T0.isoformat()
    assert workspace_api._slugless_canon({1: a, 2: b}, {}) == {}                    # an unnamed team is nobody


@pytest.mark.parametrize("team,opp,minutes", [("Famalicao Academy", "ABT", 1), ("Famalicao", "ABT", 46), ("Famalica", "ABT", 1), ("Famalicao", "Other", 1), ("Famalicao Academy", "Other", 0)])
def test_another_squad_spelling_or_time_is_never_joined(monkeypatch, team, opp, minutes):
    rows = [_row("a", "hltv:2401226", "hltv-2401226", "p1", "ABT", "Famalicao"), _row("b", None, None, "p2", team, opp, T0 + timedelta(minutes=minutes))]
    assert len(set(_events(monkeypatch, rows)[1].values())) == 2


def test_two_possible_matches_are_left_alone_and_two_spellings_without_any_id_join(monkeypatch):
    rows = [_row("a", "hltv:1", "hltv-1", "p1", "ABT", "Famalicao"), _row("c", "hltv:2", "hltv-2", "p3", "ABT", "Famalicao", T0 + timedelta(minutes=30)),
            _row("b", None, None, "p2", "Famalicao", "ABT", T0 + timedelta(minutes=10))]
    assert _events(monkeypatch, rows)[1]["b"].startswith("row-")
    rows = [_row("a", None, None, "p1", "ABT", "Famalicao"), _row("b", None, None, "p2", "Famalicao", "ABT")]
    assert len(set(_events(monkeypatch, rows)[1].values())) == 1


# ---- 6: what was asked, and the batches that gave nothing ---------------------------------------------------------------------------

def test_the_audit_page_says_how_many_slips_were_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(slip_audit.picklog, "rows_for_matches", lambda slugs, cap=None: [])
    leg = {"sport": "cs2", "book": "underdog", "row_id": "r1", "side": "over", "line": 1.5, "rank_p": 0.6}
    p = tmp_path / "autobuild_log.jsonl"
    autobuild_log.record(p, "2026-12-17T00:00:00+00:00", {"count": 8}, [{"platform": "underdog", "legs": [leg, dict(leg, row_id="r2")]}])
    used = slip_audit.page("autobuild", n=2, paths={"autobuild": p})["slips"][0]["used"]
    assert used["asked"] == 8 and used["batch_size"] == 1


def test_an_empty_batch_is_logged_once_without_the_member(fx, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AUTOBUILD_LOG", "1")
    monkeypatch.setattr(workspace_api, "data_dir", lambda: tmp_path)
    autobuild_log._EMPTY.clear()
    path = "generate?platform=underdog&type=standard&slips=8&picks=6&sports=cs2&lines=standard&stats=cs2:nothing"
    for user in ("u-secret", "u-other"):
        server._RESULTS.clear()
        assert not gen(fx, path, user=user)["slips"]
    out = slip_audit.page("empty", paths={"empty": tmp_path / autobuild_log.EMPTY_NAME})
    assert len(out["rows"]) == 1 and out["next"] is None
    r = out["rows"][0]
    assert (r["asked"], r["n"], r["platform"], r["sports"]) == (8, 6, "underdog", ["cs2"]) and r["reason"]
    assert "u-secret" not in json.dumps(out) and set(r) == {"v", "at", "source", "mode", "platform", "entry_type", "asked", "n", "sports", "reason"}
