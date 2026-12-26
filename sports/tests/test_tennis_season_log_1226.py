"""Tour rollover and the separate player-card research lane."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json

from sports import expansion_history as history, expansion_research as research, expansion_tennis as tennis
from sports.contracts import utc


def test_calendar_after_rollover_retains_final_tournaments_inside_existing_budget(tmp_path):
    now = datetime.now(timezone.utc)
    past = now - timedelta(days=42)
    calls = []

    def get(url, params):
        calls.append((url, params))
        tour = url.split("/")[3]
        assert tour in ("wta", "atp")
        if url.endswith("/seasons"):
            return [dict(id=31, api_uri=f"/{tour}/seasons/31", start_date=past.date().isoformat(),
                         end_date=(now - timedelta(days=20)).date().isoformat())]
        if url.endswith("/events") and params:
            assert params == {"season_id": 31}
            row = dict(id=50, league={"slug":tour}, season={"id":31}, start_date=format_datetime(past),
                       end_date=format_datetime(past + timedelta(days=5)), match_type="Men's Singles")
            return [row, dict(row, id=51, league={"slug":"other"}), dict(row, id=52, season={"id":42}),
                    dict(row, id=53, match_type="Doubles"), dict(row, id=54, end_date=format_datetime(now+timedelta(days=20)))]
        return []

    catalogs = {t: {"a": dict(start=utc(past), status="final", set_scores={"1":[6,6], "2":[2,4]})}
                for t in ("atp", "wta")}
    for n in (1, 2, 2):
        assert tennis.collect_details(catalogs, get, lambda *a: None, tmp_path) == []
        data = json.loads((tmp_path/"serve-history-state.json").read_text(encoding="utf8"))
        assert len(data["tournaments"]) == n
        assert set(data["tournaments"]) <= {"atp:50", "wta:50"}
        assert sum(url.endswith("/seasons") for url, params in calls) == n
    assert len(calls) == 8


def test_season_cannot_be_inferred_or_mixed():
    base = dict(id=10, start_date="2025-11-15", end_date="2026-12-05", api_uri="/atp/seasons/10")
    for rows in ([dict(base, api_uri="/wta/seasons/10")], [base, base], [dict(base, end_date="2024-12-05")],
                 [dict(base, end_date="2027-01-01")], [dict(base, end_date="bad")], []):
        def get(url, params):
            assert url.endswith("/seasons") and not params
            return rows
        assert not tennis._last_season("atp", get, "2026-09-17", "2026-12-26")


def test_store_requires_the_reviewed_id_name_and_final_score(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc)
    at = lambda seconds: utc(now + timedelta(seconds=seconds))
    offer = dict(sport="tennis", platform="prizepicks", variant="standard", player="Iga Swiatek",
                 team="Iga Swiatek", opponent="Mirra Andreeva", role="Player", label="Break Points Won",
                 scope="full_game", stat="breakpoints_won", event_id="tennis:prizepicks:23",
                 player_id="tennis:prizepicks:201377", start=at(600), observed_at=at(-4))
    player = "wta:player:espn:3730"
    rival = "wta:player:espn:1000"
    eid = "wta:espn:wta:77:88"
    row = dict(event_id=eid, date=at(-86400), known_at=at(-82200), source="thescore", value=0)
    match = dict(event_id=eid, competition="wta", start=row["date"], status="final",
                 set_scores={player:[6,6], rival:[1,0]}, participants=[
                     {"id":player, "name":offer["player"]}, {"id":rival, "name":"Other Player"}])

    def games(path, signature, target, stat, scope, before):
        assert (target, stat, scope, before) == (player, "breakpoints_won", "full_game", at(0))
        return [row]
    monkeypatch.setattr(history, "history_games", games)
    monkeypatch.setattr(history, "_file_signature", lambda p: "token")
    def read(o=offer, m=match):
        return research._tennis_player_log(o, lambda _:tmp_path/"canonical.db", {"wta":{eid:m}}, None, at(0))

    assert read()["games"] == [dict(row, opponent="Other Player")]
    for change in (dict(player_id="tennis:prizepicks:4"), dict(start=at(-1)), dict(observed_at=at(10)),
                   dict(observed_at=at(-300)), dict(stat="aces"), dict(variant="goblin")):
        assert not read(o=dict(offer, **change))
    for change in (dict(set_scores={}), dict(status="retired"), dict(start=at(-72455)),
                   dict(participants=[dict(id=player, name="Other"), match["participants"][1]])):
        assert not read(m=dict(match, **change))
