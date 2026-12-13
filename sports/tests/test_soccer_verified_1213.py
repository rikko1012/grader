"""Replays for exact roster coverage. No offer can borrow the other club's identity."""

from sports import expansion_history as h
from sports import expansion_research as research

T = "2026-12-13T14:00:00Z"
A = "soccer:team:espn:359"
B = "soccer:team:espn:349"
P = "soccer:player:espn:203669"
M = dict(
    competition="eng.1",
    event_id="fixture",
    start=T,
    participants=[dict(id=A, name="Arsenal"), dict(id=B, name="Bournemouth")],
    players=[dict(team_id=A, id=P, name="Martin \u00d8degaard")],
)
OFFER = dict(
    sport="soccer",
    start=T,
    platform="underdog",
    competition_code="eng.1",
    team="Arsenal",
    teams=["Arsenal", "Bournemouth"],
    stat="shots",
    player="Martin Odegaard",
    player_id="soccer:underdog:049e5347-94b4-4565-a153-ca0346f0e0c2",
)


def test_no_prefix_or_cross_match_and_no_opponent_steal(monkeypatch):
    assert h.resolve(OFFER, [M]) == dict(event_id="fixture", player_id=P, competition="eng.1")
    for d in [
        dict(player_id="another"),
        dict(team="Bournemouth"),
        dict(platform="prizepicks"),
        dict(player="Martin"),
        dict(competition_code="fra.1"),
        dict(stat="goalie_saves_combo"),
        dict(start="2026-12-13T14:59:00Z"),
    ]:
        assert h.resolve(dict(OFFER, **d), [M]) is None
    for d in [dict(team_id=B), dict(id="other"), dict(name="X")]:
        assert h.resolve(OFFER, [dict(M, players=[dict(M["players"][0], **d)])]) is None
    assert (
        h.resolve(
            OFFER, [dict(M, players=M["players"] + [dict(team_id=A, id="other", name=OFFER["player"])])]
        )
        is None
    )
    assert h.resolve(OFFER, [M, dict(M, event_id="other")]) is None
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert h.resolve(OFFER, [M]) is None


def test_pp_exact_fixture_and_club_ids():
    y = dict(
        OFFER,
        platform="prizepicks",
        team="Bayer 04",
        teams=["Bayer 04", "Bremen"],
        competition_code="ger.1",
        player="Mark Flekken",
    )
    lever = "soccer:team:espn:131"
    game = dict(
        M,
        competition="ger.1",
        participants=[
            dict(id=lever, name="Bayer Leverkusen"),
            dict(id="soccer:team:espn:137", name="Werder Bremen", short_name="Bremen"),
        ],
        players=[
            dict(id="keeper", name="Mark Flekken", team_id=lever),
            dict(id="back", name="Arthur", team_id="soccer:team:espn:137"),
        ],
    )
    assert h.resolve(y, [game])["player_id"] == "keeper"
    assert h.resolve(dict(y, player="Arthur"), [game]) is None
    assert h.resolve(dict(y, teams=["Bayer", "Bremen"]), [game]) is None
    assert h.resolve(dict(y, teams=["Bayer 04", "Arsenal"]), [game]) is None


def test_priority_for_repair_retries_only_changes_that_now_match():
    f = dict(OFFER, stat="passes_attempted")
    unique = {"a": OFFER, "b": f, "c": dict(OFFER, player_id="other"), "d": OFFER, "e": OFFER}
    previous = {"a": {"identity": None}, "b": {}, "c": {}, "e": {"identity": {"event_id": "fixture"}}}
    resolve = research._resolver(h, "soccer", [M], {})
    result = research._recovered_members(unique, previous, set(unique), resolve)
    assert result == {"a", "b"}
    assert research._recovered_members(unique, previous, {"c", "d", "e"}, resolve) == set()


def test_old_squad_link_cannot_overrule_exact_opposing_roster():
    from sports import expansion_squads as squads

    k = squads.key("eng.1", A, "Arthur")
    offer = dict(OFFER, player="Arthur", player_id="soccer:underdog:other")
    m = dict(M, players=[dict(team_id=B, id="wrong", name="Arthur")])
    stale = {k: {"team_id": A, "player_id": "wrong", "name": "Arthur", "basis": "espn_past_roster"}}
    assert h.resolve(offer, [m], stale) is None
    assert h.resolve(offer, [dict(M, players=[])], stale)["player_id"] == "wrong"


def test_many_offers_for_one_team_do_not_multiply_roster_work(tmp_path, monkeypatch):
    from sports import expansion_board as b

    (tmp_path / "board.json").write_text("{}")
    monkeypatch.setattr(
        b, "read_board", lambda p: {"offers": [dict(OFFER, player_id=str(i)) for i in range(300)]}
    )
    m = dict(M, status="scheduled")
    slate = h.offered_team_slate({"eng.1": {"fixture": m}}, tmp_path)
    assert slate["eng.1:" + A]["matches"] == [m]
