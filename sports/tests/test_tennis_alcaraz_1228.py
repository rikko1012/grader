"""A manually reviewed player link supplies history only. No new event link."""
import pytest
from offer_contracts import tennis_player_log as log
from sports import expansion_history as history, expansion_research as worker


def current(**change):
    # PP 18556737, 2026-12-28. Deliberately tourless.
    o = dict(sport="tennis", platform="prizepicks", variant="standard", role="Player",
             event_id="tennis:prizepicks:213500", player_id="tennis:prizepicks:201284",
             player="Carlos Alcaraz", team="Carlos Alcaraz", opponent="Lorenzo Musetti",
             stat="games_won", label="Total Games Won", scope="full_game", tour=None,
             observed_at="2026-12-28T01:30:24.868333Z", start="2026-12-28T16:35:00Z")
    return dict(o, **change)


def test_exact_player_rechecks_completed_final(monkeypatch, tmp_path):
    # PP 205118 listed the reciprocal singles pair at 13:00 UTC. ESPN
    # competition 187509 lists that same pair and the final at 13:10 UTC.
    player, other = "atp:player:espn:3782", "atp:player:espn:2383"
    event = "atp:espn:atp:339-2026:187509"
    now = "2026-12-28T01:31:45Z"
    match = dict(competition="atp", event_id=event, status="final", source_status="STATUS_FINAL",
                 start="2026-11-18T13:10:00Z", set_scores={player:[6,6], other:[2,4]},
                 participants=[dict(id=player, name="Carlos Alcaraz"), dict(id=other, name="Daniil Medvedev")])
    def games(path, signature, pid, stat, scope, before):
        assert (pid,stat,scope,before) == (player,"games_won","full_game",now)
        return [dict(event_id=event, date="2026-11-18T13:10:00Z", source="espn", value=12.0,
                     known_at="2026-11-18T18:14:33Z")]
    monkeypatch.setattr(history, "_file_signature", lambda _: ())
    monkeypatch.setattr(history, "history_games", games)
    def read(m):
        return worker._tennis_player_log(current(), lambda _:tmp_path/"canonical.db", {"atp":{event:m}}, None, now)
    block = read(match)
    assert block and block["athlete"] == player and "identity" not in block
    assert block["games"][0]["opponent"] == "Daniil Medvedev" and block["games"][0]["value"] == 12
    assert not read(dict(match, status="scheduled"))
    assert not read(dict(match, start="2026-11-18T13:00:00Z"))
    assert not read(dict(match, participants=[dict(id=player, name="Lorenzo Musetti"), match["participants"][1]]))


@pytest.mark.parametrize("change", [
    dict(player_id="tennis:prizepicks:201386"), dict(player="Lorenzo Musetti", team="Lorenzo Musetti"),
    dict(variant="demon"), dict(variant="goblin"), dict(scope="set1"), dict(tour="wta"),
    dict(competition="ATP Challenger"), dict(competition="ITF"), dict(opponent="Alcaraz / Musetti"),
    dict(team="Daniil Medvedev"), dict(stat="breakpoints_won"), dict(platform="underdog")])
def test_no_other_identity_or_terms(change):
    assert log.athlete(current()) == "atp:player:espn:3782"
    assert log.athlete(current(**change)) is None
