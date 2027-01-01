"""Worker identities can label a pending NHL offer, never authorize it (web half, no sports imports)."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_newsports as web
import workspace_nhl_reprice as reader
from offer_contracts import new_sports_prices as wire, nhl_reverified as proof

NOW = datetime(2026, 12, 17, 21, 4, tzinfo=timezone.utc)
EVENT, PLAYER = "nhl:nhl:900", "nhl:nhl:4"
UD = wire.UD


def at(offset):
    return (NOW + timedelta(seconds=offset)).isoformat()


def seal(offer):
    clean = {k: v for k, v in offer.items() if k not in ("observed_at", "revision", "source_updated_at", "opponent_name")}
    offer["revision"] = hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()
    return offer


def offer(which, **updates):
    o = dict(sport="nhl", platform="underdog", player_id="nhl:underdog:aa000011-04c9-11c7-ab34-131a6315a8bf",
             player="Sample Athlete", role="D", event_id="nhl:underdog:45", team="AAA", opponent="BBB",
             team_name="Home", opponent_name="Away", teams=["BBB", "AAA"], match="BBB @ AAA",
             variant="standard", stat="shots_on_goal", label="Shots on Goal", scope="full_game", start=at(4200),
             offer_id=which, revision=which[0] * 64, observed_at=at(-120 if which == "a" else -2),
             sides={"over": {"multiplier": 1}, "under": {"multiplier": .8}}, line=1.5 if which == "a" else 2.5)
    o.update(updates)
    return o


def pending(oid="a", **changes):
    o = seal(dict(offer(oid, observed_at=at(-2)), identity_status="provider_only", **changes))
    obs = datetime.fromisoformat(o["observed_at"])
    age_s = round((NOW - obs).total_seconds(), 3)
    expires = min(obs + timedelta(seconds=300), datetime.fromisoformat(o["start"])).isoformat()
    pub = {k: v for k, v in o.items() if k != "identity_status"}
    return dict(
        row_id=wire.rid(o),
        offer=pub,
        no_forecast="no_forecast",
        quote=dict(
            observed_at=o["observed_at"],
            evaluated_at=NOW.isoformat(),
            expires_at=expires,
            age_s=age_s,
            fresh=0 <= age_s <= 300,
            missing_reason="refresh_pending",
        ),
    )


def packet(row, event=EVENT, player=PLAYER, analysis=at(0), stop=None):
    stop = NOW.timestamp() + 1200 if stop is None else stop
    contents = [analysis, stop, event, player]
    stamp = wire.digest(["nhl-reprice-1", row["row_id"], row["offer"], *contents])
    return [stamp, *contents]


def history(row):
    o = row["offer"]
    return dict(player_id=PLAYER, event_id=EVENT, stat=o["stat"], scope=o["scope"],
                history_at=at(0), games=[["nhl:nhl:201", at(-86400), 3, 2]])


def resolved_proof(o):
    return dict(
        checked_at=at(0),
        event_id=EVENT,
        opponent_id=2,
        player_id=PLAYER,
        proof=dict(
            event_observed_at=at(-12),
            player_observed_at=at(-12),
            provider_event_id=o["event_id"],
            provider_player_id=o["player_id"],
        ),
        resolved=True,
        role=o["role"],
        source="nhl",
        source_start=o["start"],
        sport="nhl",
        team_id=1,
    )


@pytest.fixture
def slate(monkeypatch):
    for switch in (reader.SWITCH, "SCOUT_QUOTE_HISTORY", "SCOUT_RESEARCH_1220", "SCOUT_NS_CLOCK_1228",
                   "SCOUT_NEWSPORT_MEMBER_NHL", "SCOUT_GRADE_EVERY", "SCOUT_ZERO_UNSUPPORTED_HISTORY"):
        monkeypatch.setenv(switch, "1")
    clock = [NOW.timestamp() + 2]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(web, "_SNAP", {})
    row = pending()
    key = UD, row["row_id"]
    doc = dict(sport="nhl", schema=web.SCHEMA, rows=[row], source={"last_success": at(-12)},
               built_at=at(0), feeds={UD: dict(state="ok", at=at(-2))})
    receipts = doc[reader.FIELD] = {key[1]: packet(row)}
    calls = []

    def call(*args, **kwargs):
        calls.append(kwargs)
        return doc, "sample"

    def snap():
        assert web._build(None, "nhl")[0] == 200
        return web._SNAP["nhl"]

    monkeypatch.setattr(web.remote, "call", call)
    monkeypatch.setattr(web.remote, "same_on", lambda: True)
    return SimpleNamespace(row=row, key=key, doc=doc, receipts=receipts, snap=snap, clock=clock, calls=calls)


@pytest.mark.parametrize("with_log", [False, True])
@pytest.mark.parametrize("units", ["0", "1"])
def test_only_the_approved_identity_changes(slate, monkeypatch, with_log, units):
    s = slate
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    if with_log:
        s.row["research_log"] = history(s.row)
    original = deepcopy(s.doc)
    with monkeypatch.context() as mp:
        mp.setenv(reader.SWITCH, "0")
        before = s.snap()
    after = s.snap()
    assert s.doc == original and "etag" not in s.calls[-1]
    item = after["index"][s.key]
    assert item["row"] == original["rows"][0] and item["offer"] == s.row["offer"]
    plain, rec = before["index"][s.key]["rec"], item["rec"]
    expected = deepcopy(plain)
    expected["player"].update(id=PLAYER, key=PLAYER)
    expected["event"].update(id=EVENT, id_kind="canonical")
    expected["key"] = "|".join([EVENT, PLAYER, "shots_on_goal", "full_game", "1.5"])
    assert expected == rec == json.loads(after["body"])["records"][0]
    assert after["props"] == {(EVENT, PLAYER, "shots_on_goal", "full_game"): [s.key]}
    assert before["coverage"] == after["coverage"] and item["until"] == before["index"][s.key]["until"]
    assert after["primary_parity"]["counts"]["kept"] == 1
    assert reader.FIELD.encode() not in after["body"] and s.receipts[s.key[1]][0].encode() not in after["body"]
    assert web.price_state(before, *s.key) != web.price_state(after, *s.key)
    status, card = web.line_doc(None, "nhl", *s.key, after)
    assert status == 200 and card["record"] == rec and card["forecast"] is None
    assert card["books"][0]["key"] == rec["key"] and card["books"][0]["row_id"] == s.key[1]
    assert bool(card["history"]["series"]) is with_log
    old, new = [ge.view(x, now=s.clock[0]) for x in (plain, rec)]
    assert old["scout"] == new["scout"] and new["scout"]["units"] == 0
    assert new["research_only"] and not new["slip_ok"]
    monkeypatch.setattr(web, "snapshot", lambda *a: after)
    leg = dict(book=UD, side="over", row_id=s.key[1], line=1.5, rev=rec["offer"]["revision"])
    assert not web.check_leg(None, leg, "nhl", NOW + timedelta(seconds=2))["ok"]
    assert len(s.calls) == 2
    monkeypatch.setenv("SCOUT_QUOTE_HISTORY", "0")
    assert s.snap()["index"][s.key]["rec"] == plain and "etag" not in s.calls[-1]


@pytest.mark.parametrize("stat,label", [("goals", "Anytime Goalscorer"), ("points", "Points"),
                                         ("assists", "Assists"), ("blocked_shots", "Blocked Shots")])
def test_other_current_prices_also_need_their_own_packet(slate, stat, label):
    s = slate
    row = pending("b", stat=stat, label=label)
    s.doc["rows"].append(row)
    key = UD, row["row_id"]
    assert s.snap()["index"][key]["rec"]["event"]["id_kind"] == "provider"
    s.receipts[key[1]] = packet(row)
    assert s.snap()["index"][key]["rec"]["player"]["id"] == PLAYER


@pytest.mark.parametrize("case", [
    "missing", "digest", "huge", "wrong_player", "equal_ids", "different_clock", "short", "long", "bad_source",
    "future_source", "future_quote", "age", "old_feed", "feed_state", "price", "revision", "pending", "role",
    "inferred", "locked", "pair", "period", "label", "duplicate", "bad_sibling", "mixed_role", "conflict",
    "history", "bad_game", "wrong_history_at", "stale_games", "late", "second_packet", "two_players", "game",
    "bad_time", "extra_quote", "analysis_null"
])
def test_untrusted_or_conflicting_receipt_never_rekeys(slate, case):
    s = slate
    r, rid = s.row, s.key[1]
    if case == "missing": s.receipts.clear()
    if case == "digest": s.receipts[rid][0] = "f" * 32
    if case == "huge": s.receipts.update({str(i): [] for i in range(192)})
    if case == "wrong_player": s.receipts[rid] = packet(r, player="nhl:underdog:47")
    if case == "equal_ids": s.receipts[rid] = packet(r, player=EVENT)
    if case == "different_clock": s.receipts[rid] = packet(r, analysis=at(-1))
    if case == "short": s.receipts[rid] = packet(r, stop=wire.ts(r["quote"]["expires_at"]))
    if case == "long": s.receipts[rid] = packet(r, stop=NOW.timestamp() + 1201)
    if case == "bad_source": s.doc["source"]["last_success"] = at(-21500)
    if case == "future_source": s.doc["source"]["last_success"] = at(1)
    if case == "future_quote": r["quote"]["evaluated_at"] = at(5)
    if case == "age": r["quote"]["age_s"] = 5
    if case == "old_feed": s.doc["feeds"][UD]["at"] = at(-3)
    if case == "feed_state": s.doc["feeds"][UD]["state"] = "stale"
    if case == "price": r["offer"]["sides"]["over"]["multiplier"] = 1.1
    if case == "revision":
        r["offer"]["revision"] = "a" * 64
        s.receipts[rid] = packet(r)
    if case == "pending": r["quote"]["missing_reason"] = "quote_differs"
    if case == "inferred": r["inferred_roster"] = True
    if case == "locked": r["source_lock"] = at(200)
    if case == "pair": r["offer"]["pair"] = ["A", "B"]
    if case in ("period", "role", "label"):
        change = {"period": dict(scope="first_period"), "role": dict(role="G"), "label": dict(label="Points")}[case]
        r.update(pending(**change))
        s.receipts[rid] = packet(r)
    if case == "duplicate": s.doc["rows"].append(deepcopy(r))
    if case == "history": r["research_log"] = dict(history(r), event_id="nhl:nhl:333")
    if case == "bad_game": r["research_log"] = dict(history(r), games=[[EVENT, at(-200), 3, 2]])
    if case == "wrong_history_at": r["research_log"] = dict(history(r), history_at=at(-1))
    if case == "stale_games":
        s.doc.update(analysis_at=at(-181), source={"last_success": at(-190)})
        s.receipts[rid] = packet(r, analysis=at(-181), stop=NOW.timestamp() + 900)
        r["research_log"] = dict(history(r), history_at=at(-181))
    if case == "late": r["research_log"] = dict(history(r), late_roster_at=at(-1))
    if case == "analysis_null": s.doc["analysis_at"] = None
    if case == "bad_time": s.receipts[rid][2] = float("nan")
    if case == "extra_quote": r["quote"]["delayed"] = True
    if case in ("bad_sibling", "mixed_role", "conflict", "second_packet", "two_players", "game"):
        sibling = pending("b", stat="points", label="Points")
        s.doc["rows"].append(sibling)
        if case == "bad_sibling": sibling["offer"]["sides"] = {}
        if case == "mixed_role": sibling["offer"]["role"] = "LW"
        if case == "conflict": sibling["research_log"] = dict(history(sibling), player_id="nhl:nhl:8")
        if case == "second_packet": s.receipts[sibling["row_id"]] = packet(sibling, player="nhl:nhl:8")
        if case == "game": sibling["offer"]["start"] = at(5200)
        if case == "two_players":
            sibling["offer"].update(player="Another", player_id="nhl:underdog:bb000022-04c9-11c7-ab34-131a6315a8bf")
            sibling["link"] = dict(event_id=EVENT, player_id=PLAYER)
    item = s.snap()["index"][s.key]
    assert item["rec"]["event"]["id_kind"] == "provider"
    assert item["rec"]["player"]["id"] == r["offer"]["player_id"]
    assert "_reprice_ids" not in item and not item["rec"]["slip_ok"]


@pytest.mark.parametrize("conflict", [False, True])
def test_verified_history_expires_on_its_own_clock_even_on_pinned_card(slate, monkeypatch, conflict):
    s = slate
    monkeypatch.setenv(proof.SWITCH, "1")
    o = s.row["offer"]
    receipt = proof.issue(o, at(0), resolved_proof(o), history(s.row)["games"])
    assert receipt
    s.doc[proof.FIELD] = {s.key[1]: receipt}
    if conflict:
        s.receipts[s.key[1]] = packet(s.row, player="nhl:nhl:14")
    original = deepcopy(s.doc)
    snap = s.snap()
    record = snap["index"][s.key]["rec"]
    assert record["history"]["nhl_linked_games"]
    assert record["player"]["id"] == (o["player_id"] if conflict else PLAYER)
    assert s.doc == original
    until = snap["history_until"]
    assert until == NOW.timestamp() + 180 < wire.ts(s.row["quote"]["expires_at"])
    s.clock[0] = until - .1
    assert web.line_doc(None, "nhl", *s.key, snap)[1]["history"]["series"]
    prior_state = web.price_state(snap, *s.key)
    s.clock[0] = until
    retired = web._retire_periods(SimpleNamespace(shared=lambda *a, **kw: None))
    assert not retired["index"][s.key]["rec"]["history"]["l10"]
    for view in (snap, retired):
        status, card = web.line_doc(None, "nhl", *s.key, view)
        assert status == 200 and not card["history"]["series"]
        assert card["record"]["key"] == record["key"]
        assert card["record"]["player"] == record["player"]
        assert card["record"]["event"] == record["event"]
        assert card["record"]["offer"] == record["offer"]
        assert prior_state != web.price_state(view, *s.key)
    s.clock[0] = wire.ts(s.row["quote"]["expires_at"])
    assert web.line_doc(None, "nhl", *s.key, snap)[0] == 404
    assert web.line_doc(None, "nhl", *s.key, retired)[0] == 404


def test_unexpired_binding_after_new_observation_never_rolls_its_origin_forward(slate):
    s = slate
    s.doc.update(analysis_at=at(-200), source={"last_success": at(-204)})
    s.receipts[s.key[1]] = packet(s.row, analysis=at(-200), stop=NOW.timestamp() + 1000)
    assert s.snap()["index"][s.key]["rec"]["player"]["id"] == PLAYER
    s.receipts[s.key[1]] = packet(s.row, analysis=at(-200), stop=NOW.timestamp() + 1001)
    assert s.snap()["index"][s.key]["rec"]["player"]["id"] == s.row["offer"]["player_id"]


def test_equal_event_lock_still_removes_the_offer_on_that_tick(slate):
    s = slate
    s.row.update(pending(start=at(90)))
    stop = wire.ts(at(90))
    s.receipts[s.key[1]] = packet(s.row, stop=stop)
    snap = s.snap()
    assert snap["index"][s.key]["rec"]["player"]["id"] == PLAYER
    s.clock[0] = stop - .1
    assert web.line_doc(None, "nhl", *s.key, snap)[0] == 200
    s.clock[0] = stop
    assert web.line_doc(None, "nhl", *s.key, snap)[0] == 404
