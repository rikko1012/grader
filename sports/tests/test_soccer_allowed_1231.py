"""What a team allowed, from archived and live rows alike, or no ranking at all (SOC-4, Dec 31). Made-up teams."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import time

import pytest

from sports import expansion_compact, expansion_history as history, research_catalog, role_publish, soccer_allowed as allowed
from sports import store as canonical
from sports.contracts import Event, StatObservation

AT = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
NOW = AT.timestamp()


def team(n):
    return f"soccer:team:espn:{n}"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def league(root, comp, rate, *, extra=()):
    """Team 1..4 play each other on 24 days, the last one 20 hours ago. Each side has a striker and a keeper."""
    matches, records = {}, []
    for i in range(24):
        start = AT - timedelta(days=4 * i, hours=20)
        home, away = [(1, 2), (3, 4), (1, 3), (2, 4), (1, 4), (2, 3)][i % 6]
        eid, stamp = f"soccer:espn:{comp}:{i + 1}:{i + 1}", iso(start + timedelta(hours=3))
        people = [dict(id=f"soccer:player:espn:{t}{k}", name=f"P{t}{k}", team_id=team(t)) for t in (home, away) for k in (1, 2)]
        matches[eid] = dict(event_id=eid, competition=comp, start=iso(start), status="final", players=people,
                            participants=[dict(id=team(t), name=f"Club {t}") for t in (home, away)])
        records.append(Event(eid, "soccer", 2026, "unknown", team(home), team(away), iso(start), "espn", status="final",
                             observed_at=stamp, known_at=stamp))
        scope, more = ("full_game", "yes") if i in extra else ("regulation", "no")
        for p in people:
            rival = away if p["team_id"] == team(home) else home
            for stat, value in (("shots", rate * rival + i % 2), ("saves", 3 * (p["id"][-1] == "2"))):
                records.append(StatObservation(eid, "soccer", p["id"], "player", scope, more, stat, "count", value, "played",
                                               "espn", str(i + 1), True, stamp, stamp))
    folder = root / "soccer" / comp
    folder.mkdir(parents=True)
    (folder / "matches.json").write_text(json.dumps(matches))
    with closing(canonical.connect(folder / "canonical.db")) as db:
        assert not canonical.put_many(db, records).get("quarantined")
    return folder


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "x"))
    monkeypatch.setattr(research_catalog.config, "DATA_DIR", tmp_path)
    return tmp_path / "x"


def index():
    return research_catalog.build("soccer", NOW, time.monotonic() + 300)


def archive(folder):
    out = expansion_compact.compact(folder / "canonical.db", 30, now=AT)
    assert out["rows"] and not out["error"], out


def test_archived_matches_count_like_live_ones_and_competitions_stay_apart(root):
    folders = [league(root, "eng.1", 1), league(root, "aus.1", 2, extra=(5,))]
    live = index()["defense"]
    assert {(r[9], r[1]) for r in live} == {("eng.1", "shots"), ("aus.1", "shots")} and len(live) == 8
    assert {r[10] for r in live} == {team(n) for n in (1, 2, 3, 4)}
    for folder in folders:
        archive(folder)
    before = index()
    assert before["players"] and not before["defense"]            # a few live days are no league
    assert allowed.update(300, NOW) == {"eng.1": 23, "aus.1": 23}  # the newest match is still live
    assert not allowed.pending()
    doc = index()
    assert doc["defense"] == live and doc["scope"] == "regulation"
    assert allowed.update(300, NOW + 60) == {}                     # nothing is read twice


def test_a_missing_match_or_too_few_boxes_rank_nobody(root):
    archive(league(root, "eng.1", 1))
    assert allowed.update(300, NOW) == {"eng.1": 23}
    file = allowed.folder() / "eng.1.json"
    full = json.loads(file.read_bytes())
    assert index()["defense"]
    gone = "soccer:espn:eng.1:9:9"
    file.write_text(json.dumps(dict(full, events={k: v for k, v in full["events"].items() if k != gone})))
    assert not index()["defense"]
    file.write_text(json.dumps(dict(full, events={k: dict(v, box=int(n > 8)) for n, (k, v) in enumerate(full["events"].items())})))
    assert not index()["defense"]
    file.write_text(json.dumps(dict(full, events={k: dict(v, start=v["start"] + (k == gone)) for k, v in full["events"].items()})))
    assert not index()["defense"]                                 # another kick-off: read again first
    assert allowed.update(300, NOW + 7 * 3600) == {"eng.1": 2}   # and the newest one, a day old by now
    assert index()["defense"]


def test_a_played_match_the_index_cannot_count_ranks_nobody(root):
    folder = league(root, "eng.1", 1)
    archive(folder)
    assert allowed.update(300, NOW) == {"eng.1": 23} and index()["defense"]
    file, eid = folder / "matches.json", "soccer:espn:eng.1:9:9"
    full = json.loads(file.read_text())
    later = iso(datetime.fromisoformat(full[eid]["start"].replace("Z", "+00:00")) + timedelta(hours=1))
    for change in (dict(status="scheduled"), dict(status="in_progress"), dict(start=later)):
        file.write_text(json.dumps(dict(full, **{eid: dict(full[eid], **change)})))
        doc = index()
        assert doc["players"] and not doc["defense"], change
    for change in (dict(status="unknown"), dict(status="scheduled", start=iso(AT - timedelta(days=2))),
                   dict(status="scheduled", start=iso(AT + timedelta(days=2)))):   # called off, or still on its way
        file.write_text(json.dumps(dict(full, **{"soccer:espn:eng.1:99:99": dict(full[eid], event_id="soccer:espn:eng.1:99:99", **change)})))
        assert index()["defense"], change


def test_a_team_without_most_of_its_own_boxes_is_not_ranked(root, monkeypatch):
    archive(league(root, "eng.1", 1))
    assert allowed.update(300, NOW) == {"eng.1": 23}
    monkeypatch.setattr("offer_contracts.research.MIN_TEAMS", 3)
    file = allowed.folder() / "eng.1.json"
    full = json.loads(file.read_bytes())
    assert {r[10] for r in index()["defense"]} == {team(n) for n in (1, 2, 3, 4)}
    gone = [k for k, v in full["events"].items() if team(4) in v["teams"]][:4]        # 20 of 24 boxes, 8 of 12 for Club 4
    events = {k: dict(v, box=0, allowed={}) if k in gone else v for k, v in full["events"].items()}
    file.write_text(json.dumps(dict(full, events=events)))
    assert {r[10] for r in index()["defense"]} == {team(n) for n in (1, 2, 3)}


def test_a_cut_turn_goes_on_where_it_stopped_and_the_switch_ends_it(root, monkeypatch):
    archive(league(root, "eng.1", 1))
    read, calls = allowed._read, []

    with monkeypatch.context() as m:
        def cut(*args):
            calls.append(len(args[1]))
            if len(calls) == 2:
                m.setattr(allowed.time, "monotonic", lambda: 1e12)
                raise TimeoutError
            return read(*args)
        m.setattr(allowed, "_read", cut)
        assert allowed.update(300, NOW) == {"eng.1": 1}
    assert allowed.pending() and not index()["defense"]
    assert allowed.update(300, NOW) == {"eng.1": 22} and index()["defense"]
    monkeypatch.setenv("SPORTS_SOCCER_ALLOWED_1231", "0")
    assert allowed.update(300, NOW) == {} and not allowed.pending() and not index()["defense"]


def test_the_published_line_names_the_opposing_team(tmp_path, monkeypatch):
    from sports import expansion_research as research
    from sports.tests.test_soccer_history_1203 import RNOW, SAS, _soccer_research_root
    root, offer = _soccer_research_root(tmp_path, monkeypatch, "ita.1")
    monkeypatch.setattr(research, "now_utc", lambda: RNOW)
    for _ in range(2):                                            # read, then carried
        research.publish("soccer")
        entry = research.saved("soccer")["players"][research.key(offer)]
        assert entry["identity"]["competition"] == "ita.1" and entry["opponent_id"] == SAS
    matches = json.loads((root / "current-matches.json").read_text())
    matches[0]["participants"][0]["id"] = "soccer:team:other:1"
    history.atomic_json(root / "current-matches.json", matches)
    research.publish("soccer", budget_s=0)                        # no proof any more: the id goes, the line stays
    assert "opponent_id" not in research.saved("soccer")["players"][research.key(offer)]


def test_the_step_runs_inside_the_role_turn_and_never_stops_it(monkeypatch):
    from sports import role_court
    monkeypatch.setattr(role_court, "build", lambda sport, seconds: (sport, seconds <= 20))
    given = []
    monkeypatch.setattr(allowed, "update", lambda s: given.append(s) or 1 / 0)
    assert role_publish._build("soccer", 20) == ("soccer", True) and given == [5]
    assert role_publish._build("tennis", 20) == ("tennis", True) and len(given) == 1


def test_the_opposing_team_is_the_matchs_own_id_or_nothing():
    match = dict(competition="eng.2", event_id="soccer:espn:eng.2:1:1",
                 participants=[dict(id=team(380), name="Wolverhampton Wanderers"), dict(id=team(332), name="Coventry City")],
                 players=[dict(id="soccer:player:espn:7", name="A B", team_id=team(332))])
    offer = dict(sport="soccer", platform="prizepicks", player="A B", team="Coventry City", teams=["Coventry City", "Wolves"])
    who = "soccer:player:espn:7"
    assert history.opponent_team(offer, match, who) == team(380)
    both = dict(match, players=match["players"] + [dict(id=who, name="A B", team_id=team(380))])
    named = dict(offer, team="Wolverhampton Wanderers", teams=["Coventry City", "Wolverhampton Wanderers"])
    for o, m, p in ((offer, None, who), (offer, both, who), (named, match, who), (offer, match, "soccer:player:espn:8"),
                    (offer, dict(match, participants=match["participants"][:1]), who)):
        assert history.opponent_team(o, m, p) is None
