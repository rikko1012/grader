"""Current roster contradictions and revoked Underdog aliases cannot reach the next card."""
from contextlib import closing
import time

import pytest

import dota_history as history
import dota_identity as ids
import workspace_dota as app
from tests.test_dota_identity import fixture, state


@pytest.mark.parametrize("book,pid,handle,team,team_id,player,steam,official", [
    ("prizepicks", "355127", "Darklord^", "LEGION", 8324, 40098, 879017980, "DarkLord"),
    ("underdog", "b6ce54f4-4ae2-417d-a1fb-813e1a92bf03", "DarkLord^", "LEGION", 8324, 40098, 879017980, "DarkLord"),
    ("prizepicks", "362107", "xsvampire", "Frogs", 8368, 877, 326327879, "Danial"),
    ("prizepicks", "376351", "ChodΣX", "RISE", 8374, 40556, 332342615, "CodeX"),
])
def test_conflicting_handle_with_a_proven_account_holds_the_member_card(
    tmp_path, monkeypatch, book, pid, handle, team, team_id, player, steam, official
):
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path/"alias"))
    source = fixture(names=(team, "Other"))
    source["teams"][1] = team_id
    for p in source["players"][:5]:
        p["team_id"] = team_id
    person = source["players"][0]
    person.update(player_id=player, steam_id=steam, current_nickname=official, nickname=official)
    line = state(handle, team=team, opp="Other", pid=pid, platform=book, sid="line")
    key = book, pid
    with closing(ids.aliases_db()) as db:
        def check():
            return ids.resolve([line], [source], db)["line"]

        assert check()["tier"] == "roster_account"
        assert history.verified_aliases({key}) == {key: player}
        person["steam_id"] = None
        assert check()["reason"] == "roster_account_unverified"
        assert history.verified_aliases({key}) == {key: player}
        person["steam_id"] = steam
        source["players"][1]["nickname"] = handle
        assert check()["reason"] == "roster_account_disagrees"
        assert history.verified_aliases({key}) == {key: None}
        assert check()["reason"] == "alias_conflicted_or_revoked"
        assert db.execute("SELECT COUNT(*) FROM alias_events WHERE kind='player' AND event='conflict'").fetchone()[0] == 1


def test_first_underdog_recheck_never_serves_an_obsolete_alias(monkeypatch):
    monkeypatch.setattr(app, "_UD_HIST", dict(app._UD_HIST))
    monkeypatch.setattr(history, "alias_stamp", lambda: "new")
    alias = history.alias_key(("underdog", "u"))
    old = {alias: {"id": 77}, "safe": {"id": 88}, "old": {"id": 77}}
    rec = {"player": {"name": "old", "id": "ud-u"}}
    ordinary = {"player": {"name": "safe", "id": "ud-z"}}
    now = time.time()
    app._UD_HIST.update(saved=old, alias_stamp="old", busy=now, at=now, failed=0)
    saved, busy = app._ud_saved([rec, ordinary], "board", now)
    assert busy and history.entry_for(rec, saved) is None
    assert history.entry_for(ordinary, saved) == {"id": 88}
    assert app._UD_HIST["saved"][alias]["id"] == 77
    app._UD_HIST["alias_stamp"] = "new"
    assert history.entry_for(rec, app._ud_saved([rec], "board", now)[0])["id"] == 77
