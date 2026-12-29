"""A delayed college member build must not confer a grade or revive an expired quote."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import college_refresh as cr, member, splits, store
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401
from sports.tests.test_cbb_pending_1228 import fixture as basketball
from sports.tests.test_usage_trials_1214 import _fixture, stamp


def prepared(root, sport="cfb", platform="underdog", scope="full_game", *, age=120, role="RB"):
    directory = root / sport
    if sport == "cbb":
        o = basketball(root, platform=platform)
        # Separate clean line with no forecast or refusal in the receipt store.
        o.update(offer_id="555" if platform == "prizepicks" else "5eea159b-f176-43be-93a9-a720e58f402e")
    else:
        (events, players), doc, box = _fixture(root, sport)
        current = fx.NOW.isoformat()
        events[0].update(id="cfb:espn:900", start=fx.START.isoformat(), observed_at=current)
        players[0].update(role=role, observed_at=current)
        for kind, name, field, data in (("calendar", "today", "events", events), ("rosters", "11", "players", players)):
            member.write(directory/kind/(name+".json"), {"observed_at":current, field:data})
        o = doc["rows"][0]["offer"]
        ud = platform == "underdog"
        uid = "d511f085-853b-44d5-8578-7403c04d45f6" if ud else "12132"
        o.update(platform=platform, offer_id="5eea159b-f176-43be-93a9-a720e58f402e" if ud else "12131",
                 player_id="cfb:"+platform+":"+uid, event_id="cfb:"+platform+":420", role="RB",
                 match="AL @ RIV", team_name="Alabama", opponent_name="River", start=fx.START.isoformat(),
                 scope=scope, label={"full_game":"","q1":"1Q ","first_half":"1H "}[scope]+"Rush Yards",
                 sides={"over":{"multiplier":1.0 if ud else None}, "under":{"multiplier":1.0 if ud else None}})
        if scope != "full_game":
            facts = [splits._detail(box(i, v, -24*i+5), {scope+":rush_yds":i}, stamp(-24*i+5))
                     for i, v in enumerate((65,59,-1,43),1)]
            store.append(directory/"splits"/"history.db", facts)
    put(root, [o], 0, platform, sport)
    fx.source_ok(root, sport, at=fx.NOW-timedelta(seconds=age))
    return o


def run(root, offer, env=None):
    sport = offer["sport"]
    response = member.run(root, now=fx.NOW, env=env or fx.on(sport), sports=[sport])
    assert response["status"] == "ok", response
    return response["sports"][sport]["counts"]


def renew(root, offer, secs=240, env=None):
    sport = offer["sport"]
    put(root, [offer], secs, offer["platform"], sport)
    return read(root, secs+1, env or fx.on(sport), sport)


@pytest.mark.parametrize("sport,platform,scope", [
    ("cfb","underdog","full_game"), ("cfb","underdog","q1"), ("cfb","underdog","first_half"),
    ("cfb","prizepicks","full_game"), ("cbb","prizepicks","full_game"), ("cbb","underdog","full_game"),
])
def test_delayed_analysis_carries_completed_games_only(tmp_path, sport, platform, scope):
    import workspace_newsports as web

    o = prepared(tmp_path, sport, platform, scope)
    counts = run(tmp_path, o)
    assert counts["college_game_proofs"] == 1, counts
    origin = member.read_snapshot(tmp_path, sport, fx.NOW)
    stored, = origin["rows"]
    assert "forecast" not in stored
    raw = (tmp_path/sport/cr.NAME).read_bytes()
    assert len(raw) < cr.LIMIT and b'"games"' not in raw and o["player"].encode() not in raw
    doc = renew(tmp_path, o)
    row, = doc["rows"]
    disabled = read(tmp_path, 241, {**fx.on(sport), cr.SWITCH:"0"}, sport)["rows"][0]
    assert {k:v for k,v in row.items() if k != "research_log"} == disabled
    assert set(row) == {"offer","quote","no_forecast","row_id","research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["quote"]["expires_at"] == fx.iso(fx.NOW+timedelta(seconds=540))
    log = row["research_log"]
    assert set(log) <= set(cr.FIELDS) | {"history_at"}
    assert log["history_at"] == doc["analysis_at"] == origin["built_at"]
    assert log["games"] == stored["research_log"]["games"]
    assert bool(log.get("verified_splits")) == (scope != "full_game")
    rec = web._bare_record(row, sport)
    assert rec["history"]["l10"]["n"] == min(10,len(log["games"]))
    assert not rec["slip_ok"] and not rec["scout"]["grade"] and rec["scout"]["projection"] is None
    assert (tmp_path/sport/cr.NAME).read_bytes() == raw


@pytest.mark.parametrize("change", [
    {"role":"QB"}, {"team":"OLD"}, {"opponent":"OLD"}, {"teams":["RIV","AL"]}, {"player":"Other Runner"},
    {"team_name":"Old Club"}, {"opponent_name":"Old Opponent"}, {"line":41.5}, {"label":"Pass Yards"},
    {"scope":"q1"}, {"stat":"pass_yds"}, {"event_id":"cfb:underdog:222"}, {"revision":"c"*64},
    {"player_id":"cfb:underdog:3257bc17-382f-40d4-8502-9099ebfd509b"},
    {"offer_id":"e03f6101-0bd0-46e9-8f40-42030497dce1"}, {"sides":{"over":{"multiplier":1.5}}},
    {"start":"rescheduled"}, {"sides":{"over":{"multiplier":True},"under":{"multiplier":1.0}}},
])
def test_renewal_requires_the_same_player_fixture_period_and_terms(tmp_path, change):
    o = prepared(tmp_path)
    assert run(tmp_path,o)["college_game_proofs"] == 1
    if "start" in change:
        change = dict(start=fx.iso(fx.START+timedelta(seconds=1)))
    row, = renew(tmp_path,dict(o,**change))["rows"]
    assert "research_log" not in row and row["quote"]["missing_reason"] == "refresh_pending"


def test_complete_capture_and_fresh_quote_required(tmp_path):
    o = prepared(tmp_path)
    run(tmp_path,o)
    assert "research_log" in renew(tmp_path,o)["rows"][0]
    for batch in ([], [o, dict(o,line=3.5)]):
        put(tmp_path,batch,250,o["platform"],"cfb")
        assert read(tmp_path,251,fx.on("cfb"),"cfb")["rows"] == []
    put(tmp_path,[o],251,o["platform"],"cfb",inventory_rows=3)
    assert member.board(tmp_path,"cfb",fx.on("cfb"),fx.NOW+timedelta(seconds=252))[0] == 503
    put(tmp_path,[o],253,o["platform"],"cfb")
    assert member.board(tmp_path,"cfb",fx.on("cfb"),fx.NOW+timedelta(seconds=553))[0] == 503


@pytest.mark.parametrize("source", ["calendar", "rosters", "history.db", "history.db-wal",
                                    "publication", "index", "disabled", "reader", "unsupported"])
def test_renewed_cache_cannot_hide_revocation(tmp_path,monkeypatch,source):
    o = prepared(tmp_path)
    run(tmp_path,o)
    assert "research_log" in renew(tmp_path,o)["rows"][0]
    directory = tmp_path/"cfb"
    if source in ("calendar","rosters"):
        member.write(next((directory/source).glob("*.json")), {})
    elif source in ("history.db","history.db-wal"):
        (directory/source).touch()
        if source.endswith("-wal"):
            (directory/source).write_bytes(b"changed")
    elif source == "publication":
        p = directory/member.SNAPSHOT_NAME
        member.write(p, json.loads(p.read_text()))
    elif source == "index":
        (directory/cr.NAME).write_bytes(b"bad")
    elif source == "unsupported":
        monkeypatch.setattr(member,"VERSION","future")
    else:
        monkeypatch.setenv(cr.SWITCH if source == "disabled" else "SCOUT_RESEARCH_1220","0")
    assert "research_log" not in read(tmp_path,242,fx.on("cfb"),"cfb")["rows"][0]


@pytest.mark.parametrize("age,secs,expected", [
    (120, 540, True), (120, cr.LIFE-300, False), (120, cr.LIFE+1, False),
    (member.SOURCE_MAX_AGE_S-540,240,False), (member.SOURCE_MAX_AGE_S-541,240,True),
])
def test_another_price_observation_never_resets_history_lifetime(tmp_path, age, secs, expected):
    o = prepared(tmp_path,age=age)
    run(tmp_path,o)
    renew(tmp_path,o,191)
    assert ("research_log" in renew(tmp_path,o,secs)["rows"][0]) is expected


def test_old_roster_or_conflicting_position_cannot_be_promoted(tmp_path):
    o = prepared(tmp_path,role="WR")
    assert run(tmp_path,o)["college_game_proofs"] == 0
    assert "research_log" not in renew(tmp_path,o)["rows"][0]
    roster = tmp_path/"cfb"/"rosters"/"11.json"
    stale = fx.iso(fx.NOW-timedelta(seconds=member.SOURCE_MAX_AGE_S-450))
    data = json.loads(roster.read_text())
    data["observed_at"] = stale
    data["players"][0].update(observed_at=stale, role="RB")
    member.write(roster,data)
    put(tmp_path,[o],0,o["platform"],"cfb")
    assert run(tmp_path,o)["college_game_proofs"] == 1
    assert "research_log" not in renew(tmp_path,o)["rows"][0]


def test_proof_write_optional_and_same_analysis_unchanged(tmp_path,monkeypatch):
    from sports.new_sports import nhl_pp_facts
    o = prepared(tmp_path)
    env = fx.on("cfb")
    run(tmp_path,o,{**env,cr.SWITCH:"0"})
    previous = (tmp_path/"cfb"/member.SNAPSHOT_NAME).read_bytes()
    assert not (tmp_path/"cfb"/cr.NAME).exists()
    def full(*_):
        raise OSError("full")
    monkeypatch.setattr(nhl_pp_facts,"_publish",full)
    assert run(tmp_path,o)["college_game_proofs"] == 0
    assert (tmp_path/"cfb"/member.SNAPSHOT_NAME).read_bytes() == previous
    assert "research_log" not in renew(tmp_path,o)["rows"][0]


@pytest.mark.parametrize("bad",["later","duplicate","wrong source","different athlete","split","refusal","lock","replay"])
def test_bad_original_games_and_ineligible_rows_are_never_carried(tmp_path,bad):
    o = prepared(tmp_path)
    run(tmp_path,o)
    row, = member.read_snapshot(tmp_path,"cfb",fx.NOW)["rows"]
    log = row["research_log"]
    if bad=="later":
        log["games"][0][1]=fx.START.isoformat()
    elif bad=="duplicate":
        log["games"][1][0]=log["games"][0][0]
    elif bad=="wrong source":
        log["games"][0][0]="cfb:other:123"
    elif bad=="different athlete":
        row["link"]={"player_id":"cfb:espn:999"}
    elif bad=="split":
        log["verified_splits"]=True
    elif bad=="refusal":
        row["quote"]["missing_reason"]="forecast_not_ok"
    elif bad=="lock":
        row["source_lock"]=fx.START.isoformat()
    else:
        log["history_at"]=fx.NOW.isoformat()
    assert not cr._log(row,fx.NOW.timestamp())
    assert "research_log" not in renew(tmp_path,o)["rows"][0]
