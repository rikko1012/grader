"""Player context changes must reach the board, cached card and slip check."""
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

import grade_every
from offer_contracts import expansion_context as ctx
import workspace_expansion as view


@pytest.fixture
def fixture(monkeypatch):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED",
                 "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE", "EXPANSION_OPEN", "GRADE_ALL_OPEN"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    for attr in ("_LINKED", "_SNAP", "_WATCH", "_TAG"):
        monkeypatch.setattr(view, attr, {})
    now = datetime.now(timezone.utc)

    def at(delta):
        return (now + timedelta(seconds=delta)).isoformat()

    def make(sport, app="prizepicks", scope="full_game"):
        soccer = sport == "soccer"
        stat = "shots" if soccer else "games_won"
        native = f"{sport}:{app}:"
        o = dict(sport=sport, platform=app, player_id=native+"1", event_id=native+"77", player="Player",
                 offer_id="listed", revision="r1", stat=stat, label=stat, scope=scope, line=2.5,
                 start=at(1800), observed_at=at(-5), opponent="Rival", match="Scheduled match",
                 role="Forward" if soccer else "", team="Home" if soccer else "",
                 variant="standard" if app=="prizepicks" else "balanced", sides={"over": {}, "under": {}})
        ident = dict(event_id=sport+":event:1", player_id=sport+":player:1", competition="eng.1" if soccer else "atp")
        facts = dict(identity=ident, scope="regulation" if soccer and scope=="full_game" else scope,
                     games=[dict(event_id=str(i), value=i%6, date=at(-86400*(i+1)), known_at=at(-86400*i-2),
                                 opponent="Earlier rival", source="espn") for i in range(10)],
                     event=dict(event_id=ident["event_id"], start=o["start"], status="scheduled"),
                     fixture_binding=ctx.binding(o), checked_at=at(-6), context={})
        if soccer:
            facts["context_rows"] = [dict(label="Starting lineup", value="Listed substitute", group="Match",
                                          source="espn", starter="no", event_id=ident["event_id"],
                                          player_id=ident["player_id"], known_at=at(-30))]
        else:
            facts.update(context=dict(surface="Hard", surface_known_at=at(-200)),
                         format_rule=dict(best_of=3, basis="atp_non_major_best_of_three", known_at=at(-180)))
        f = dict(id="forecast", identity=ident, offer_id=o["offer_id"], offer_revision=o["revision"],
                 sport=sport, platform=app, scope=scope, stat=stat, start=o["start"], sample=10, made_at=at(-10),
                 model_version="fixture", side="over", p_side=.6, p_over=.6, p_under=.4, p_push=0, line=o["line"],
                 grade="B", projection=3.1, range80=[0, 5], grade_reason=[], stake_reason="No stake assigned.",
                 context_used={} if soccer else {"best_of": 3, "surface": "Hard"})
        key = hashlib.sha256(json.dumps([sport, app, o["offer_id"], o["revision"]],
                                        separators=(",", ":")).encode()).hexdigest()
        doc = dict(sport=sport, offers=[o], research={view._key(o): facts}, research_at=at(-4), built_at=at(-2),
                   forecasts={key:f}, forecasts_at=at(-3), sources={app:dict(ok=True, checked_at=at(-5))})
        monkeypatch.setattr(view, "_current_document", lambda *a, **k: (doc, False))
        monkeypatch.setattr(view, "snapshot", lambda srv, name: view._SNAP.get(name))

        def board():
            code, body = view._build(None, sport)
            assert code == 200
            return json.loads(body)["records"]

        return doc, o, facts, f, board

    return make, at, now


@pytest.mark.parametrize("platform,scope", [("prizepicks","full_game"), ("underdog","full_game"),
                                             ("underdog","first_half")])
def test_confirmed_bench_cannot_reopen_a_forecast_via_card_fallback_or_slip(fixture, platform, scope):
    make, at, now = fixture
    doc, o, facts, f, board = make("soccer", platform, scope)
    assert not view._forecast(o, facts, doc["forecasts"])
    row, = board()
    rid = row["offer"]["offer_id"]
    status, card = view.line_doc(None, "soccer", platform, rid)
    assert status == 200 and card["forecast"] is None
    assert len(card["history"]["series"]) == 10
    lineup, = [x for x in card["context"]["rows"] if x["label"] == "Starting lineup"]
    assert lineup["value"] == "Listed substitute" and not set(lineup) & {"event_id", "player_id", "starter"}
    for record in (row, card["record"], grade_every.view(row)):
        assert record["view_only"] and not record["slip_ok"] and not record.get("point_estimate")
        assert record["scout"]["hold"]["code"] == "av_not_starting"
        assert not any(record["scout"].get(x) for x in ("p_side","projection","grade","side","units","ap"))
    leg = dict(book=platform, side="over", row_id=rid, rev=o["revision"], line=o["line"])
    check = view.check_leg(None, leg, "soccer", now + timedelta(seconds=1))
    assert not check["ok"] and not check["current"]["forecast_id"]
    facts["context_rows"][0].update(starter="yes", value="Confirmed starter")
    assert board()[0]["scout"]["grade"] == "B"


@pytest.mark.parametrize("change", ["later", "other_player", "other_event", "other_source", "conflicting",
                                    "other_scope", "unknown"])
def test_never_infer_a_substitute_from_ambiguous_or_inapplicable_evidence(fixture, change):
    make, at, now = fixture
    _, o, facts, _, _ = make("soccer", "underdog", "second_half" if change=="other_scope" else "full_game")
    r = facts["context_rows"][0]
    if change == "conflicting":
        facts["context_rows"].append(dict(r, starter="yes"))
    else:
        r.update({"later":dict(known_at=at(10)), "other_player":dict(player_id="another"),
                  "other_event":dict(event_id="other"), "other_source":dict(source="roster"),
                  "unknown":dict(starter="unknown")}.get(change, {}))
    assert not ctx.substitute(o, facts, now.timestamp())


def test_verified_tennis_format_and_surface_are_identical_on_board_and_card(fixture):
    make, at, now = fixture
    doc, o, facts, f, board = make("tennis")
    row, = board()
    assert row["event"]["best_of"] == 3 and row["scout"]["grade"] == "B"
    status, card = view.line_doc(None, "tennis", "prizepicks", row["offer"]["offer_id"])
    assert status == 200
    fmt = [x["value"] for x in card["context"]["rows"] if x["label"]=="Match format"]
    assert fmt == ["Best of 3 sets"] * 2
    facts["context"].update(best_of=5, format_known_at=at(-1))
    changed, = board()
    assert changed["event"]["best_of"] == 5 and changed["scout"]["grade"] is None
    assert not view._forecast(o, facts, doc["forecasts"])


@pytest.mark.parametrize("change", ["opponent", "surface", "future_surface", "wrong_rule", "future_rule",
                                    "naive_rule", "publication_before_issue", "naive_publication",
                                    "nan", "bool", "changed_event"])
def test_wrong_or_late_evidence_never_reissues_a_saved_forecast(fixture, change):
    make, at, _ = fixture
    doc, o, facts, f, board = make("tennis")
    if change == "opponent":
        o["opponent"] = "Replacement"
    elif change == "surface":
        facts["context"]["surface"] = "Clay"
    elif change == "future_surface":
        facts["context"]["surface_known_at"] = at(-1)
    elif change == "wrong_rule":
        facts["format_rule"]["basis"] = "wta_singles_best_of_three"
    elif change in ("future_rule", "naive_rule"):
        facts["format_rule"]["known_at"] = at(-1) if change=="future_rule" else at(-100)[:-6]
    elif change in ("publication_before_issue", "naive_publication"):
        doc["forecasts_at"] = at(-20) if change=="publication_before_issue" else at(-3)[:-6]
    elif change == "nan":
        f["p_side"] = float("nan")
    elif change == "bool":
        f["p_push"] = False
    elif change == "changed_event":
        facts["event"]["event_id"] = "other"
    assert view._forecast(o, facts, doc["forecasts"], doc["forecasts_at"]) is None


@pytest.mark.parametrize("sport", ["tennis", "soccer"])
def test_earlier_canonical_start_closes_card_and_rebuilt_board(fixture, monkeypatch, sport):
    make, at, now = fixture
    doc, o, facts, f, board = make(sport)
    facts["event"]["start"] = at(20)
    row, = board()
    assert row["event"]["lock_utc"] == at(20)
    monkeypatch.setattr(view.time, "time", lambda: now.timestamp() + 21)
    assert view.line_doc(None, sport, o["platform"], row["offer"]["offer_id"])[0] == 404
    assert not board()


@pytest.mark.parametrize("status", ["postponed", "in_progress", "final", None])
def test_tennis_canonical_status_cannot_leak_an_active_record(fixture, status):
    make, at, now = fixture
    doc, o, facts, f, board = make("tennis")
    assert board()
    facts["event"]["status"] = status
    assert not board() and not view._SNAP["tennis"]["index"]
