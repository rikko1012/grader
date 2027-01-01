"""Pregame alternate cards, expiration and bounded search through the paid board."""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace
import zlib

import pytest
import workspace_api as api
import workspace_expansion as view
import workspace_expansion_ladder as ladder
from offer_contracts import expansion_context


@pytest.fixture
def data(monkeypatch):
    now = datetime.now(timezone.utc)
    stamp = now.timestamp()
    monkeypatch.setattr(view.time, "time", lambda:stamp)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "1")
    monkeypatch.setenv("EXPANSION_VIEW_ONLY", "1")
    for key in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(view, key, {})

    def at(n):
        return (now + timedelta(seconds=n)).isoformat().replace("+00:00","Z")

    def group(num, stat="shots", name="Éva Key"):
        field = dict(sport="soccer", platform="prizepicks", event_id="soccer:prizepicks:24",
                     player_id=f"soccer:prizepicks:{num}", player=name, team="Home",
                     teams=["Away","Home"], match="Away · Home", role="Forward", stat=stat,
                     label={"shots":"Shots", "shots_on_target":"Shots On Target"}[stat],
                     scope="full_game", start=at(3600))
        def choice(delta, kind, value, bits):
            native = str(10 * num + delta)
            sides = {key:{"multiplier":None} for key, bit in (("over",1),("under",2)) if bit & bits}
            o = dict(field, offer_id=native, variant=kind, line=value, sides=sides,
                     identity_status="provider_only", forecast=None)
            digest = hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            return [kind, value, bits, native, digest]
        return [field, [choice(1,"goblin",1.5,1),choice(2,"demon",3.5,3)]]

    primary, rungs = group(101)
    base = dict(primary, offer_id="1010", variant="standard", line=2.5, revision="rev",
                sides={"over":{"multiplier":None},"under":{"multiplier":None}},
                observed_at=at(-2), identity_status="provider_only", forecast=None)
    extra = group(102, name="Second Player")
    more = [group(103),group(104,"shots_on_target","John"),group(105,"shots_on_target","Elena")]
    archive = b"".join(json.dumps(r).encode()+b"\n" for r in more)
    block = dict(at=at(-2), linked=[["1010", "rev",rungs]], extra=[extra],
                 more=base64.b64encode(zlib.compress(archive)).decode("ascii"))
    doc = dict(sport="soccer", offers=[base], research={}, built_at=at(-1), forecasts={},
               pp_ladder=block, sources={"prizepicks":dict(ok=True, combined=True, checked_at=block["at"])})
    for o in [base, extra[0], more[0][0]]:
        ident = dict(player_id="soccer:espn:"+o["player_id"].split(":")[-1],
                     event_id="soccer:espn:match", competition="eng.1")
        doc["research"][view._key(o)] = dict(identity=ident, scope="regulation",
            games=[dict(event_id=str(j), value=j, source="espn", date=at(-86400*(j+1)),
                        known_at=at(-83000*(j+1)), opponent="Other") for j in (1,2,3)],
            fixture_binding=expansion_context.binding(o), checked_at=at(-5), context={},
            event=dict(event_id=ident["event_id"], start=at(100), status="scheduled"))

    monkeypatch.setattr(view, "_current_document", lambda *args, **k:(doc,False))
    monkeypatch.setattr(view, "snapshot", lambda *_:view._SNAP["soccer"])

    def build():
        status, b = view._build(None, "soccer")
        assert status == 200
        return view._SNAP["soccer"], json.loads(b)
    return doc, stamp, build


def test_only_real_unchanged_standard_is_actionable_card_rechecks_each_line(data):
    doc, now, build = data
    snap, board = build()
    base, extra = board["records"]
    assert list(snap["index"]) == [("prizepicks", base["offer"]["offer_id"])]
    assert board["coverage"]["ladder_more"] == 3
    assert extra["price_ladder_only"] and extra["view_only"] and extra["research_only"]
    assert not extra["slip_ok"] and extra["scout"]["units"] == 0 and extra["ladder_size"] == 1
    assert extra["offer"]["over"]["offered"] and extra["offer"]["under"]["offered"]
    assert extra["market"]["line_type"] == "demon"
    assert not base.get("price_ladder_only") and base["ladder_size"] == 1
    srv = SimpleNamespace(shared=lambda key, fn, **kwargs:fn())
    for r in (base, extra, ladder.page(snap, player="eva")["records"][0]):
        rid = r["offer"]["offer_id"]
        code, parent = view.line_doc(None, "soccer", "prizepicks", rid, snap)
        assert code == 200
        assert len(parent["price_ladder"]) == 1
        for rung in parent["price_ladder"]:
            assert rung["line"] == 3.5 and rung["over"] and rung["under"]
            assert rung["line_type"] == "demon"
            assert "price" not in rung and "payout" not in rung
            assert datetime.fromisoformat(rung["expires_at"].replace("Z","+00:00")).timestamp() == now+100
            code, payload = api._line_for(srv, "soccer", "prizepicks", rung["offer_id"])
            card = json.loads(payload)
            shown = card["record"]
            assert code == 200 and shown["offer"]["line"] == rung["line"]
            assert not card["forecast"] and not shown["slip_ok"] and not shown["scout"]["grade"]
            assert shown["market"]["line_type"] == rung["line_type"]
            assert card["history"]["tally"]["over"] == 0
            if r is base:
                assert card["primary_offer_id"] == rid and card["primary_line"] == 2.5
            leg = dict(book="prizepicks", row_id=rung["offer_id"], side="over")
            out = view.check_leg(None, leg, "soccer", datetime.fromtimestamp(now,timezone.utc))
            assert not out["ok"] and not out["current"]


def test_paged_player_and_stat_filters_are_disjoint_and_expire(data,monkeypatch):
    doc, now, build = data
    snap, board = build()
    hit = ladder.page(snap, stat="Shots On Target", limit=1)
    assert hit["next_offset"] == 1 and hit["total"] == 2
    assert hit["markets"] == [dict(stat="shots", label="Shots"),
                              dict(stat="shots_on_target", label="Shots On Target")]
    rest = ladder.page(snap, stat="shots_on_target", offset=1, limit=1)
    assert rest["next_offset"] is None and hit["records"] != rest["records"]
    assert ladder.page(snap, stat="shots_on_target", player="JOH")["total"] == 1
    one, = ladder.page(snap, stat="shots", player="eva")["records"]
    rid = one["offer"]["offer_id"]
    assert not ladder.item(snap, "underdog", rid, now)
    assert not ladder.item(snap, "prizepicks", rid, now+100)
    monkeypatch.setattr(view.time,"time",lambda:now+100)
    assert ladder.page(snap)["total"] == 2
    assert ladder.page(snap)["markets"] == [dict(stat="shots_on_target", label="Shots On Target")]
    assert view.line_doc(None, "soccer","prizepicks",rid,snap)[0] == 404
    monkeypatch.setattr(view.time,"time",lambda:now+298)
    assert not ladder.page(snap)["total"]
    assert view.line_doc(None, "soccer","prizepicks",board["records"][1]["offer"]["offer_id"],snap)[0] == 404


def test_changed_offer_wrong_fixture_and_bad_extension_do_not_touch_standard(data,monkeypatch):
    doc, now, build = data
    original = deepcopy(doc)
    snap, first = build()
    old = first["records"][1]["offer"]["offer_id"]
    for mutation in ("old", "changed", "wrong_fields", "corrupt", "duplicate", "withdrawn", "clock"):
        doc.clear()
        doc.update(deepcopy(original))
        block = doc["pp_ladder"]
        if mutation == "old":
            doc["sources"]["prizepicks"]["ok"] = False
        elif mutation == "changed":
            block["linked"][0][1] = "withdrawn"
            block["extra"][0][1][0][1] = 2
        elif mutation == "wrong_fields":
            block["linked"][0][2][0][2] = 2  # a changed side cannot reuse the original revision
            block["extra"][0][0]["start"] = doc["built_at"]
        elif mutation == "corrupt":
            block.update(more="broken", extra=[], linked=[])
        elif mutation == "duplicate":
            block["extra"] = [[ladder._fields(doc["offers"][0]),block["linked"][0][2]]]
            block["linked"] = []
        elif mutation == "clock":
            block["at"] = doc["built_at"]
        else:
            doc.pop("pp_ladder")
        snap, board = build()
        assert len(board["records"]) == 1 and len(snap["index"]) == 1
        assert not board["records"][0].get("ladder_size")
        assert not ladder.item(snap,"prizepicks",old,now)
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER","0")
    assert not ladder.page(snap)["records"]


def test_soccer_goblins_cannot_be_addressed_from_cards_direct_ids_or_search(data):
    doc, now, build = data
    snap, board = build()
    for num in range(101, 106):
        rid = ladder._id(str(10*num + 1))
        assert rid not in snap["ladder_links"]
        assert not ladder.item(snap, "prizepicks", rid, now)
        assert view.line_doc(None, "soccer", "prizepicks", rid, snap)[0] == 404
    assert {q["market"]["line_type"] for q in ladder.page(snap)["records"]} == {"demon"}
    original, other = board["records"]
    assert original["market"]["line_type"] == "standard"
    assert other["offer"]["offer_id"] == ladder._id("1022")
    # A pre-release delivery containing only Goblins must not swallow
    # the ordinary line, allocate slots, or leave stale sibling links.
    block = doc["pp_ladder"]
    for group in block["extra"] + block["linked"]:
        group[-1].pop()
    more = [json.loads(line) for line in zlib.decompress(base64.b64decode(block["more"])).splitlines()]
    for group in more:
        group[-1].pop()
    block["more"] = base64.b64encode(zlib.compress(b"".join(json.dumps(g).encode()+b"\n" for g in more))).decode()
    current, updated = build()
    assert updated["records"] == [{k:v for k,v in original.items() if k != "ladder_size"}]
    assert not current["ladder_links"] and not ladder.page(current)["records"]
    assert not updated["coverage"].get("ladder_only") and not updated["coverage"].get("ladder_more")


def test_tennis_keeps_goblin_even_when_soccer_does_not(data):
    doc, now, _ = data
    fields, rungs = doc["pp_ladder"]["extra"][0]
    fields["sport"] = "tennis"
    kind, value, bits, native, _ = rungs[0]
    o = dict(fields, offer_id=native, variant=kind, line=value, sides={"over":{"multiplier":None}},
             identity_status="provider_only", forecast=None)
    rungs[0][-1] = hashlib.sha256(json.dumps(o,sort_keys=True,separators=(",", ":")).encode()).hexdigest()
    first, lines = ladder._read(fields, rungs[:1], now, doc["pp_ladder"]["at"], fields["start"], set())
    assert first["variant"] == "goblin" and lines[0]["line_type"] == "goblin"
