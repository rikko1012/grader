"""NBA display only. The current five and two Cissoko point estimates are
from the Dec 15 POR-DEN pre-tip captures. Prior raw lineup and archive clocks
are test fixtures. No live network or historical receipt writes.
"""
from contextlib import closing
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

import pregame_news as archive
from sports import nba_lineups, nba_rotation, nba_rotation_recheck, snapshots
from sports.model import fwd, fwdrec
from sports.tests.test_fwd1214 import hist  # noqa: F401

EVENT = "nba:espn:401910116"
TIP = "2026-12-16T04:00:00Z"
FIRST = "2026-12-16T03:37:40Z"
ISSUED = "2026-12-16T03:48:02Z"
NEXT = "2026-12-16T03:52:40Z"
CHECK = "2026-12-16T03:54:00Z"
PLAYER = "nba:player:espn:5081727"
OFFICIAL = [
    ("4279888", "1629630", "PG"), ("4431736", "1641739", "SF"),
    ("4683021", "1630166", "SG"), ("4703889", "1643257", "PF"), ("5105565", "1642270", "C"),
]


def lineup(current):
    entries = list(OFFICIAL)
    if not current:
        entries[3] = ("5081727", "1631321", "PF")
    source = "2026-12-16T03:45:00Z" if current else "2026-12-16T03:30:00Z"
    read = "2026-12-16T03:50:04Z" if current else "2026-12-16T03:37:39Z"
    modified = "2026-12-16T03:48:45Z" if current else "2026-12-16T03:33:00Z"
    roster = "2026-12-16T03:52:08Z" if current else FIRST
    return dict(day="20261215", game="0022600367", start=TIP, status=1,
                version=nba_lineups.KIND, platform=nba_lineups.PROVIDER,
                modified_at=modified, response_at=read, scraped_at=read,
                home=dict(id="22", abbr="POR", nba="1610612757",
                          starters=[dict(espn=e, nba=n, position=p, source_at=source, roster_at=roster)
                                    for e, n, p in entries]),
                away=dict(id="7", abbr="DEN", nba="1610612743"))


def write(db, at, payload):
    with closing(archive.connect(db)) as con, con:
        con.execute("""INSERT INTO news(sport, league, kind, scope, subject, event, observed_at, start_at, source,
                       content_hash, payload, version) VALUES('sports','nba',?,'event:nba:401910116',
                       ?,'401910116',?,?,?,?,?,'pgn-1')""",
                    (nba_lineups.KIND, EVENT, at, TIP, nba_lineups.PROVIDER, at, json.dumps(payload)))


def fixture(tmp_path, monkeypatch):
    db = tmp_path / "news.db"
    monkeypatch.setenv("SPORTS_NEWS_DB", str(db))
    for name in ("SPORTS_NBA_STARTERS_1215", "SPORTS_NBA_ROTATION", "SPORTS_NBA_ROTATION_STARTERS",
                 "SPORTS_NBA_ROTATION_RECHECK", "SPORTS_SHADOW_NMR1"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(nba_rotation, "now_utc", lambda: "2026-12-16T03:51:13Z")
    monkeypatch.setattr(snapshots, "_rss_mb", lambda: 120)
    monkeypatch.setattr(fwdrec, "_now", lambda: CHECK)
    monkeypatch.setattr(fwd, "open_history", lambda: pytest.fail("a withdrawal needs no box-history read"))
    event = SimpleNamespace(event_id=EVENT, status="scheduled", start_utc=TIP, league="nba",
                            known_at="2026-12-15T23:00:00Z",
                            home_team_id="nba:team:espn:22", away_team_id="nba:team:espn:7")
    board, rows = {}, {}
    for key, line, control, mean in [("points", 8.0, 7.060453, 8.235494), ("rebounds", 3.5, 3.467219, 3.832692)]:
        rid = "r-" + key
        board[key] = dict(league="nba", model_version="sm-1", scope="full_game", artifact_version=nba_rotation.BASE,
                          forecast_id=key, offer_record_id=rid, offer_snapshot_ids=[rid], input_snapshot_ids=[rid],
                          event_id=EVENT, player_id=PLAYER, stat=key, line=line, projection_mean=control,
                          sides_available=["over", "under"], forecast_at=ISSUED, p_over=.41, p_under=.59, p_push=0)
        point = dict(model=nba_rotation.MODELS[1], mean=mean, minutes=28.34, games=20, role="starter", out=0)
        rows[key] = [rid, EVENT, PLAYER, key, line, TIP, control, point,
                     dict(home=1, team="POR", opp="DEN", prev_started_utc=None),
                     [event.home_team_id, event.away_team_id]]
    src = tmp_path / "nba-rotation.json"
    nba_rotation.publish(rows, ISSUED, dest=src)
    original = src.read_bytes()

    def attach(at=CHECK):
        current = deepcopy(board)
        count = nba_rotation.attach(current, {EVENT: (None, event)}, at, src=src)
        assert count == sum("rotation" in r for r in current.values())
        assert src.read_bytes() == original
        return current
    return db, board, event, attach


def test_identity_and_verified_substitution_restore_both_native_points(tmp_path, monkeypatch):
    db, native, _, attach = fixture(tmp_path, monkeypatch)
    write(db, FIRST, lineup(False))
    initial = attach()
    assert [r["projection_mean"] for r in initial.values()] == [8.235494, 3.832692]
    write(db, NEXT, lineup(True))
    assert attach("2026-12-16T03:52:39Z") == initial
    assert attach() == native
    assert attach() == native
    assert initial["points"]["rotation"]["role"] == "starter"


@pytest.mark.parametrize("fault", ["unchanged", "incomplete", "withdrawal", "duplicate", "wrong_game", "wrong_team",
                                  "wrong_source", "stale", "earlier_source", "future_roster", "wrong_position",
                                  "missing_prior", "unavailable", "disabled", "limit", "tip", "moved_id",
                                  "renumbered", "int_id", "withdrawn_five", "status", "budget", "memory"])
def test_no_loss_of_a_valid_estimate_without_proof(tmp_path, monkeypatch, fault):
    db, native, event, attach = fixture(tmp_path, monkeypatch)
    if fault != "missing_prior":
        write(db, FIRST, lineup(False))
    current = lineup(True)
    five = current["home"]["starters"]
    if fault == "unchanged":
        five[3].update(espn="5081727", nba="1631321")
    if fault == "incomplete":
        five.pop()
    if fault == "withdrawal":
        current = dict(withdrawn=True)
    if fault == "duplicate":
        five[3]["espn"] = five[0]["espn"]
    if fault == "wrong_game":
        current["game"] = "0022600366"
    if fault == "wrong_team":
        current["home"]["nba"] = "1610612758"
    if fault == "wrong_source":
        current["platform"] = "other"
    if fault == "stale":
        five[0]["source_at"] = "2026-12-16T03:28:00Z"
    if fault == "earlier_source":
        five[3]["source_at"] = "2026-12-16T03:29:30Z"
    if fault == "future_roster":
        five[1]["roster_at"] = CHECK
    if fault == "wrong_position":
        five[0]["position"] = "PF"
    if fault == "unavailable":
        monkeypatch.setattr(fwdrec, "news_con", lambda:None)
    if fault == "disabled":
        monkeypatch.setenv("SPORTS_NBA_ROTATION_STARTERS", "0")
    if fault == "limit":
        monkeypatch.setattr(nba_rotation_recheck, "BUDGET_S", 0)
    if fault == "tip":
        monkeypatch.setattr(fwdrec, "_now", lambda:TIP)
    if fault == "moved_id":
        five[3]["nba"] = "1631321"
    if fault == "int_id":
        five[3]["nba"] = 1631321
    if fault == "renumbered":
        five[0]["nba"] = "1999999"
    if fault == "withdrawn_five":
        current["withdrawn"] = True
    if fault == "status":
        current["status"] = True
    if fault == "budget":
        monkeypatch.setattr(nba_rotation_recheck, "MAX_PLAYERS", 0)
    if fault == "memory":
        monkeypatch.setattr(snapshots, "_rss_mb", lambda: 391)
    write(db, NEXT, current)
    actual = attach()
    assert all(r["rotation"]["role"] == "starter" and r["projection_mean"] == r["rotation"]["mean"]
               and r["rotation"]["control"] == native[k]["projection_mean"] for k, r in actual.items())


def test_last_verified_five_does_not_transfer_an_old_point_to_a_new_line(tmp_path, monkeypatch):
    db, native, _, attach = fixture(tmp_path, monkeypatch)
    write(db, FIRST, lineup(False))
    final = lineup(True)
    final.update(modified_at="2026-12-16T03:59:08Z", scraped_at="2026-12-16T03:59:38Z",
                 response_at="2026-12-16T03:59:38Z")
    for p in final["home"]["starters"]:
        p["roster_at"] = "2026-12-16T03:59:39Z"
    write(db, "2026-12-16T03:59:40Z", final)
    # A later independent member quote was already at 7.5 with no old estimate.
    native["points"].update(line=7.5, projection_mean=None)
    now = "2026-12-16T03:59:55Z"
    monkeypatch.setattr(fwdrec, "_now", lambda: now)
    assert attach(now) == native


def test_forward_starter_and_saved_recheck_handle_new_five(tmp_path, monkeypatch, hist):
    from sports.tests import test_basketball_starter_refresh_1216 as refresh
    from sports.tests import test_fwd1214 as fx

    replay, db, event = refresh.fixture(tmp_path, monkeypatch, hist)
    folder = tmp_path / "nba_after"
    file = folder / "model" / "nba-rotation.json"
    sealed = file.read_bytes()
    forecasts = json.loads((folder / "snapshots/nba/forecasts.json").read_text())["forecasts"]
    original = deepcopy(forecasts)
    for f in forecasts.values():
        f["projection_mean"] = f.pop("rotation")["control"]
    fox = [k for k, f in forecasts.items() if f["player_id"].endswith(":" + fx.FOX)]
    assert len(fox) == 2 and all(original[k]["rotation"]["role"] == "starter" for k in fox)
    assert all(original[k]["rotation"]["starter_at"] == nba_lineups.iso(refresh.official.SEEN)
               for k in fox)
    with closing(archive.connect(db)) as con, con:
        payload = json.loads(con.execute("SELECT payload FROM news WHERE kind=?", (nba_lineups.KIND,)).fetchone()[0])
        payload.update(modified_at="2026-03-18T01:44:00Z", scraped_at="2026-03-18T01:44:59Z",
                       response_at="2026-03-18T01:44:59Z")
        outgoing = next(p for p in payload["away"]["starters"] if p["espn"] == fx.FOX)
        outgoing.update(espn=fx.VASSELL, nba="505", source_at="2026-03-18T01:43:00Z")
        con.execute("""INSERT INTO news(sport, league, kind, scope, subject, event, observed_at, start_at, source,
                       content_hash, payload, version) SELECT sport, league, kind, scope, subject, event,?, start_at, source,
                       'changed-five',?, version FROM news WHERE kind=?""",
                    ("2026-03-18T01:45:00Z", json.dumps(payload), nba_lineups.KIND))
    at = "2026-03-18T01:46:00Z"
    early = replay(at, at)
    by_player = {f["player_id"].split(":")[-1]: f["rotation"]["role"] for f, _ in early}
    assert by_player[fx.FOX] == "recent" and by_player[fx.VASSELL] == "starter"
    current = deepcopy(forecasts)
    n = nba_rotation.attach(current, {fx.EVN: (None, event)}, at, src=file)
    assert n == len(current) - len(fox)
    assert file.read_bytes() == sealed
    for key, f in current.items():
        if key in fox:
            assert f == forecasts[key]
        elif f["player_id"].endswith(":" + fx.VASSELL):
            assert f["rotation"]["role"] == "starter"
        else:
            assert f == original[key]
