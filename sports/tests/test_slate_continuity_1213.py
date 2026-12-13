"""Match real source coverage without relaxing proof of player, game or kickoff."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from sports import expansion_history as history, expansion_research as research
from sports.new_sports import discover, identity, split_collect, store, splits
from sports.tests.test_verified_splits_1213 import _cfb, ASOF, AT, NEXT
from sports.tests.test_expansion_research import _fair_setup


def test_sibling_resolution_caches_only_exact_soccer_identity(monkeypatch):
    reached = []
    base = dict(
        platform="underdog",
        sport="soccer",
        player_id="p",
        player="Player A",
        event_id="fixture",
        team="Liverpool",
        teams=["Liverpool", "Team B"],
        stat="shots",
        scope="full_game",
        start=NEXT,
    )

    def match(o, candidates, links):
        reached.append(o)
        assert candidates == [{"start": NEXT}]
        return {"player_id": "p", "competition": "eng.1", "event_id": "e"} if o == base else None

    monkeypatch.setattr(history, "resolve", match)
    use = research._resolver(history, "soccer", [{"start": NEXT}], {})
    a = use(base)
    a["player_id"] = "bad"
    assert use(dict(base, stat="goals", line=0.5, scope="first_half"))["player_id"] == "p"
    assert use(dict(base, stat="goalie_saves_combo")) is None
    assert len(reached) == 1
    for k, v in dict(
        team="Other",
        team_names=["Other"],
        start=NEXT.replace("21:", "20:"),
        player="Player B",
        player_id="q",
        event_id="two",
        teams=["Liverpool", "Other"],
        team_aliases=[["XXX"], []],
        competition_code="esp.1",
        platform="prizepicks",
    ).items():
        assert use(dict(base, **{k: v})) is None
        assert reached[-1][k] == v
    renewed = research._resolver(history, "soccer", [{"start": NEXT}], {})
    n = len(reached)
    assert renewed(base) and len(reached) == n + 1
    assert history.normalized(["A", "B"]) == "a b"
    assert history.normalized("L\u00f3pez") == history.normalized("Lopez")


def test_missing_markets_and_timeout_never_hidden_by_parked_entries(tmp_path, monkeypatch):
    offers, order = _fair_setup(tmp_path, monkeypatch, 5, 3)
    for o in offers:
        o.update(variant="standard", start="2099-01-01T12:00:00Z")
    a = research.publish("soccer", budget_s=4)
    assert (a["member_markets"], a["deferred_by_time"], a["member_missing"]) == (8, 4, 4)
    assert a["member_unlinked"] == 4 and not a["member_with_games"]
    assert not a["member_errors"]
    first = set(order)
    order.clear()
    b = research.publish("soccer", budget_s=4)
    assert len(first) == len(order) == 4 and first.isdisjoint(order)
    assert b["deferred_by_time"] == 4 and b["member_missing"] == 0
    assert b["member_markets"] == b["member_unlinked"] == 8
    del offers[:4]
    c = research.publish("soccer", budget_s=4)
    assert c["markets"] == 8 and c["member_markets"] == 4 and c["member_missing"] == 0


def test_complete_player_page_reused_by_components_only_at_same_cutoff_and_revision(monkeypatch):
    memo = research._SoccerStore(history, "file", (9,))
    monkeypatch.setattr(history, "_EVENTS_ON", [True])
    monkeypatch.setattr(history, "_PLAYER_ROWS", {("file", (9,), "p", AT): {"goals": [{"stat": "goals"}]}})
    monkeypatch.setattr(history.store, "_latest_rows", lambda *a, **k: ["db"])

    def query(asof=AT, limit=2000, reader=memo, stat="goals", pid="p"):
        return reader._latest_rows(None, "stat", "player_id=? AND stat=?", [pid, stat], asof, limit)

    assert query() == [{"stat": "goals"}] and not query(stat="shots")
    assert history.research_stats("file", (9,), "p", AT) == ["goals"]
    for x in [
        query(asof=NEXT),
        query(limit=2),
        query(pid="p2"),
        query(reader=research._SoccerStore(history, "file", (10,))),
        query(reader=research._SoccerStore(history, "other", (9,))),
    ]:
        assert x == ["db"]
    history._EVENTS_ON[0] = False
    assert query() == ["db"]


@pytest.mark.parametrize(
    "sport,source,team,book,player,book_player,pid",
    [
        ("cfb", "espn", "CONN", "CONN", "Ky Wilson", "Flash Wilson", "5300740"),
        ("cfb", "espn", "CONN", "CONN", "JD Willoughby", "Jediyah Willoughby Willoughby", "5125750"),
        ("cfb", "espn", "TEX", "TEX", "Jermaine Bishop Jr.", "Jermaine Bishop", "5161011"),
        ("cbb", "espn", "HOU", "HOU", "Corey Hadnot II", "Corey Hadnot", "5177707"),
        ("nhl", "nhl", "TBL", "TB", "Example Player", "Example Player", "123"),
    ],
)
def test_verified_aliases_refuse_ambiguity_or_wrong_id(sport, source, team, book, player, book_player, pid):
    tid = "14" if sport == "nhl" else "41"
    event = dict(
        id=f"{sport}:{source}:9",
        sport=sport,
        source=source,
        observed_at=AT,
        start=NEXT,
        status="scheduled",
        teams=[dict(id=tid, aliases=[team]), dict(id="77", aliases=["B"])],
    )
    p = dict(id=f"{sport}:{source}:{pid}", name=player, sport=sport, team_id=tid, observed_at=AT)
    o = dict(
        platform="prizepicks",
        event_id="provider-event",
        player_id="provider-player",
        sport=sport,
        start=NEXT,
        player=book_player,
        team=book,
        opponent="B",
        teams=[book, "B"],
    )

    def result(ps):
        return identity.resolve(o, [event], ps, now=ASOF, memo={})

    assert result([p])["player_id"] == p["id"]
    other = dict(p, id=f"{sport}:{source}:9876", name=book_player)
    assert result([p, other])["reason"] == "ambiguous_identity"
    if sport == "nhl":
        event["teams"][0]["id"] = "15"
        assert not result([dict(p, team_id="15")])["resolved"]
    else:
        assert not result([dict(p, id=other["id"])])["resolved"]
        assert not result([dict(p, name="Not this player")])["resolved"]


def test_capped_college_roster_reopens_before_expiry_and_resumes(tmp_path):
    directory = tmp_path / "cfb"
    rosters = directory / "rosters"
    rosters.mkdir(parents=True)
    stamp = datetime.now(timezone.utc) + timedelta(days=3)
    day = stamp.date() - timedelta(days=1)
    start = stamp.isoformat()

    def save(file, obj):
        file.write_text(json.dumps(obj))

    save(directory / "offers.json", dict(offers=[dict(start=start, team="T1")]))
    save(directory / "entities-progress.json", dict(date=str(day), done_teams=["1", "2"]))
    for team in ("1", "2"):
        save(rosters / (team + ".json"), dict(players=[{}] * 100))

    class Client:
        def get(self, url):
            if "scoreboard?" in url:
                c = dict(
                    id="31",
                    date=start,
                    status={"type": {"state": "pre"}},
                    competitors=[{"team": {"id": i, "abbreviation": "T" + i}} for i in ("1", "2")],
                )
                return json.dumps(dict(events=[dict(competitions=[c])]))
            assert url.endswith("/roster?limit=500")
            team = url.split("/")[-2]
            athletes = [dict(id=1000 * int(team) + i, displayName=f"Player {i}") for i in range(114)]
            return json.dumps(dict(team={"id": team}, athletes=[{"items": athletes}]))

    def call():
        return discover.batch("cfb", day, tmp_path, max_details=1, client=Client())

    assert not call()["cycle_complete"]
    assert call()["cycle_complete"]
    for team in ("1", "2"):
        r = json.loads((rosters / (team + ".json")).read_text())
        assert r["requested_limit"] == 500 and len(r["players"]) == 114


def test_prior_football_log_rechecked_once_without_replacing_its_source(tmp_path):
    a, b, rows = _cfb()
    folder = tmp_path / "cfb"
    path = folder / "history.db"
    store.append(path, rows)
    before = path.read_bytes()
    progress = folder / "splits" / "progress.json"
    progress.parent.mkdir(exist_ok=True)
    progress.write_text(
        json.dumps(
            {
                rows[0]["event_id"]: {
                    "revision": AT,
                    "next": 9999999999,
                    "verified": 2,
                    "reason": None,
                    "checked": AT,
                }
            }
        )
    )

    class Client:
        def get(self, url):
            return json.dumps(b if "/plays" in url else a)

    def run():
        return split_collect.batch(
            "cfb", None, tmp_path, client=Client(), clock=lambda: datetime.fromisoformat(ASOF)
        )

    assert run()["new_rows"] == 2
    assert run()["pages"] == 0
    assert path.read_bytes() == before
    stored = store.history(progress.parent / "history.db", "cfb", rows[0]["player_id"])
    assert stored[0]["scope"] == splits.SCOPE and stored[0]["stats"]["full_game:longest_completion"] == 13


def test_extra_time_only_when_current_markets_missing_and_upkeep_protected():
    prior = dict(research={"member_missing": 100})
    budget = history.research_budget
    assert budget("soccer", prior, 95) == 30
    assert budget("soccer", prior, history.UPKEEP_S + 33) == 23
    assert budget("soccer", prior, history.UPKEEP_S) == 15
    assert budget("tennis", prior, 95) == 15
    assert budget("soccer", dict(research={"offers": 2020, "markets": 1500}), 95) == 30
    prior["research"].update(offers=2020, markets=1500, member_missing=0)
    assert budget("soccer", prior, 95) == 15


def test_review_evidence_reused_but_each_baseline_keeps_its_own_cap():
    from sports import expansion_learning as learn
    reviews = [(100, ix, AT) for ix in range(200)]
    low = learn._adjustment(reviews, 1.0)
    high = learn._adjustment(reviews, 20.0)
    assert low["shift"] == .2 and high["shift"] == 4
    assert low["review_ids"] == high["review_ids"] == list(range(200))
    assert learn._adjustment([], 10)["shift"] == 0
