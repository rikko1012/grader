"""Unconfirmed Valorant fixture: prior games only and no decision."""

from copy import deepcopy
import pytest
from sports.new_sports import facts, member, store, vlr_history as vh
from sports.new_sports.identity import instant

AT = "2026-12-14T17:00:00+00:00"
FIRST = "2026-12-10T15:00:00+00:00"
HISTORY = "2026-12-06T17:00:00+00:00"
PID = "valorant:vlr:21865"


def row(*, linked=False):
    o = dict(
        sport="valorant",
        player_id="valorant:underdog:cb968f9e-dfd0-49c1-8206-0d261fed10fa",
        offer_id="24",
        platform="underdog",
        stat="kills",
        scope="maps1_2",
        team="NVU",
        team_name="MISA Esports",
        opponent="GHS",
        opponent_name="GHOSTS",
        teams=["NVU", "GHS"],
        player="MERZ",
        event_id="valorant:underdog:295841",
        match="NVU @ GHS",
        observed_at=AT,
        start="2026-12-16T15:00:00+00:00",
        line=25.5,
        variant="standard",
        sides={"over": {"multiplier": 1.01}},
        revision="123",
    )
    r = member._bare_row("valorant", member.row_id("valorant", "underdog", "24"), o, instant(AT))
    if linked:
        r["link"] = {"event_id": "valorant:vlr:757659"}
    return r


def log(event=10, maps=(1, 2, 3), stamp=HISTORY):
    return [
        dict(
            sport="valorant",
            source="vlr",
            event_id=f"valorant:vlr:{event}",
            player_id=PID,
            name="MERZ",
            team="MISA",
            opponent="ZZ",
            start=stamp,
            observed_at=AT,
            known_at=AT,
            stats={"kills": 10 + m, "rounds": 21},
            scope=f"map{m}",
            context={"map_position": m, "completed": True},
        )
        for m in maps
    ]


@pytest.mark.parametrize("linked", [True, False])
def test_known_history_only_before_kickoff(tmp_path, linked):
    import workspace_newsports as ws

    d = tmp_path / "history.db"
    store.append(d, log() + log(11, (1, 3)) + log(12, (1, 2), "2026-12-14T10:00:00+00:00"))
    r = row(linked=linked)
    original = deepcopy(r)
    assert vh.attach(tmp_path, [r], AT, 30000, 2) == 1
    assert {k: v for k, v in r.items() if k != "research_log"} == original
    research = r["research_log"]
    assert research["games"] == [["valorant:vlr:10", HISTORY, "ZZ", 23]]
    assert research["player_id"] == PID and research["prior_only"] and "point" not in research
    assert ws._bare_problem(r, "valorant", instant(AT).timestamp()) is None
    record = ws._bare_record(r, "valorant")
    assert not record["slip_ok"] and record["research_only"]
    assert "Previous series only" in record["scout"]["hold"]["reason"]
    assert record["history"]["avg"] == 23 and len(ws._past_games(r, "valorant")) == 1
    assert not any(record["scout"].get(k) for k in ("p_side", "grade", "units", "projection", "side"))
    assert not record.get("point_estimate")
    assert not vh.attach(tmp_path, [r], AT, 30000, 2)


@pytest.mark.parametrize(
    "bad",
    [
        dict(player="Other"),
        dict(player_id="valorant:underdog:unknown"),
        dict(team_name="Other"),
        dict(start=AT),
        dict(observed_at=FIRST),
        dict(scope="maps1_3"),
        dict(platform="prizepicks"),
        dict(opponent_name="MISA Esports"),
        dict(variant="demon"),
    ],
)
def test_no_guess_when_identity_changed_or_scope_incomplete(tmp_path, bad):
    store.append(tmp_path / "history.db", log(maps=(1, 2)))
    r = row()
    r["offer"].update(bad)
    assert not vh.attach(tmp_path, [r], AT, 10000, 1)


def test_budget_rollback_prior_change_and_forecast_untouched(tmp_path, monkeypatch):
    store.append(tmp_path / "history.db", log())
    r = row()
    assert not vh.attach(tmp_path, [r], AT, 30, 1)
    assert not vh.attach(tmp_path, [r], AT, 2000, 0)
    assert not vh.attach(tmp_path, [dict(r, forecast={}), dict(r, link={"player_id": PID})], AT, 10000, 1)
    monkeypatch.setenv("SPORTS_VAL_PRIOR_ONLY", "0")
    assert not vh.attach(tmp_path, [r], AT, 10000, 1)
    monkeypatch.delenv("SPORTS_VAL_PRIOR_ONLY")
    store.append(tmp_path / "history.db", [dict(g, team="New") for g in log(14, stamp=FIRST)])
    assert not vh.attach(tmp_path, [r], AT, 10000, 1)


def test_unlisted_athlete_recovers_from_unique_previous_complete_roster(tmp_path):
    r = row()
    r["offer"]["player_id"] = "valorant:underdog:unlisted"
    store.append(tmp_path / "history.db", log())

    def add(eid, pid):
        game = {
            "id": eid,
            "sport": "valorant",
            "source": "vlr",
            "start": "2026-12-11T15:00:00+00:00",
            "teams": [
                dict(id="11", aliases=["Misa Esports"], history_tag="MISA"),
                dict(id="12", aliases=["ZZ"], history_tag="ZZ"),
            ],
        }
        players = [
            dict(
                id=pid if i == 0 else f"valorant:vlr:{i}",
                event_id=eid,
                sport="valorant",
                team_id="11" if i < 5 else "12",
                name="MERZ" if i == 0 else f"N{i}",
            )
            for i in range(10)
        ]
        for name, payload in (("event", game), ("roster", players)):
            facts.append(tmp_path, "valorant", name, eid, payload, FIRST)

    add("valorant:vlr:1", PID)
    assert vh.attach(tmp_path, [deepcopy(r)], AT, 2000, 1) == 1
    add("valorant:vlr:2", "valorant:vlr:909")
    assert not vh.attach(tmp_path, [r], AT, 2000, 1)
