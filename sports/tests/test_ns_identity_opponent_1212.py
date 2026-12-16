"""ns-refusals-1212: CBB "No forecast" - the provider abbreviation of the OPPONENT often differs from ESPN's (PP / UD 'IND',
ESPN 'IU'; 'BAMA' vs 'ALA'). The opponent side was proven only by that abbreviation, so every player facing such a team was
refused (identity:unverified_player_event_team), however exactly his own team and name matched. The providers also give the
opponent's exact full label (UD full_team_names_title, PP market + nickname of the players it lists in that game); an exact
alias match on it now proves the opponent. Nothing fuzzy: a near name, a wrong team or a missing label still refuses."""
import copy
import json
from pathlib import Path

from sports.new_sports import entities, identity, offers, underdog

FIX = Path(__file__).parent / "fixtures" / "new_sports_1210"
AT = "2026-12-12T12:00:00+00:00"
START = "2026-12-12T17:00:00+00:00"


def espn_event(home=("2", "IU", "Indiana Hoosiers", "Hoosiers", "Indiana"), away=("1", "UCF", "UCF Knights", "Knights", "UCF")):
    def team(t):
        return {"id": t[0], "abbreviation": t[1], "displayName": t[2], "name": t[3], "location": t[4]}
    raw = {"events": [{"id": "401", "date": START, "status": {"type": {"name": "STATUS_SCHEDULED", "state": "pre"}},
                       "competitions": [{"id": "401", "date": START, "competitors": [{"homeAway": "home", "team": team(home)},
                                                         {"homeAway": "away", "team": team(away)}]}]}]}
    return entities.schedule(raw, "cbb", AT)


def player(pid, name, team_id):
    return {"id": f"cbb:espn:{pid}", "sport": "cbb", "team_id": team_id, "name": name, "aliases": [], "observed_at": AT}


def ud_offer(**kw):
    o = {"sport": "cbb", "platform": "underdog", "offer_id": "u1", "event_id": "cbb:underdog:9", "player_id": "cbb:underdog:p",
         "player": "Kay Knight", "team": "UCF", "team_name": "UCF Knights", "teams": ["UCF", "IND"], "opponent": "IND",
         "opponent_name": "Indiana Hoosiers", "start": START}
    o.update(kw)
    return o


def test_espn_fixture_event_parses():
    ev = espn_event()
    assert len(ev) == 1 and [t["aliases"] for t in ev[0]["teams"]][0][0] in ("IU", "UCF")


def test_opponent_with_a_different_abbreviation_is_proven_by_its_exact_full_label():
    """FAILS on old code: UCF player vs Indiana ('IND' at the book, 'IU' at ESPN) was refused."""
    ev, pl = espn_event(), [player(7, "Kay Knight", "1")]
    proof = identity.resolve(ud_offer(), ev, pl, now=AT)
    assert proof["resolved"] and proof["team_id"] == "1" and proof["opponent_id"] == "2", proof
    assert identity.resolve(ud_offer(opponent_name="Indiana"), ev, pl, now=AT)["resolved"]          # ESPN location, exact


def test_refusals_are_not_weakened():
    ev, pl = espn_event(), [player(7, "Kay Knight", "1")]
    for bad in (dict(opponent_name=None), dict(opponent_name="Indiana State Sycamores"), dict(opponent_name="Indiana Hoosier"),
                dict(opponent_name="UCF Knights"),                       # the player's own team is not his opponent
                dict(player="Kay Knights"), dict(team="FLA", team_name="Florida Gators"),
                dict(start="2026-12-12T18:00:00+00:00")):
        assert not identity.resolve(ud_offer(**bad), ev, pl, now=AT)["resolved"], bad
    # a book abbreviation that is another scheduled team's exact alias contradicts the name: refused
    third = espn_event(home=("3", "IND", "Indianapolis Jaguars", "Jaguars", "IUPUI"), away=("4", "XX", "X Y", "Y", "X"))
    third[0]["id"] = "cbb:espn:402"
    assert not identity.resolve(ud_offer(), ev + third, pl, now=AT)["resolved"]
    # pro leagues keep the abbreviation proof only
    nhl = [dict(e, sport="nhl", id="nhl:espn:401") for e in ev]
    assert not identity.resolve(ud_offer(sport="nhl"), nhl, [dict(pl[0], sport="nhl", id="nhl:espn:7")], now=AT)["resolved"]
    # the old abbreviation proof is unchanged where the abbreviations agree
    ok = ud_offer(teams=["UCF", "IU"], opponent="IU", opponent_name=None)
    assert identity.resolve(ok, ev, pl, now=AT)["resolved"]
    # a stale roster or two exact matches still refuse
    assert not identity.resolve(ud_offer(), ev, [dict(pl[0], observed_at="2026-12-11T12:00:00+00:00")], now=AT)["resolved"]
    two = identity.resolve(ud_offer(), ev, pl + [player(8, "Kay Knight", "1")], now=AT)
    assert two == {"resolved": False, "reason": "ambiguous_identity"}


def test_underdog_rows_carry_the_opponent_full_name_without_changing_the_revision():
    body = json.loads((FIX / "ud_cbb.json").read_text())
    rows = underdog.parse(body, "cbb", "2026-12-11T04:00:00+00:00")["offers"]
    row = rows[0]
    assert row["team"] == "GONZ" and row["team_name"] == "Gonzaga Bulldogs" and row["opponent_name"] == "Creighton Bluejays"
    import hashlib
    # Pin all quote revisions produced by b1a03cce5 before the extra roster
    # evidence. Neither a team label nor a uniform number changes the price.
    assert hashlib.sha256(''.join(r['revision'] for r in rows).encode()).hexdigest() == (
        "70b8be52fd7b68f32458e2ee4e5af9f0705be43c16943f57b13a30f886c04154")
    old = hashlib.sha256(json.dumps({k: v for k, v in row.items() if k not in ("observed_at", "source_updated_at", "opponent_name", "cbb_number", "revision")},
                                    sort_keys=True).encode()).hexdigest()
    assert row["revision"] == old                                       # no quote re-queued by the new field
    nofull = copy.deepcopy(body)
    for g in nofull["games"]:
        g["full_team_names_title"] = None
    assert all("opponent_name" not in r for r in underdog.parse(nofull, "cbb", "2026-12-11T04:00:00+00:00")["offers"])


def pp_body(*opponents):
    """The real PP CBB fixture (Grand Canyon players, game 203827 GC @ MEM) plus one projection per given opponent player."""
    body = json.loads((FIX / "pp_cbb.json").read_text())
    base = body["data"][0]
    gc = next(x for x in body["included"] if x["type"] == "new_player" and str(x["id"]) == base["relationships"]["new_player"]["data"]["id"])
    for n, (market, nick) in enumerate(opponents):
        pid = f"9{n}"
        body["included"].append({"type": "new_player", "id": pid, "attributes": {
            **gc["attributes"], "team": "MEM", "market": market, "team_name": nick, "name": f"Opp {n}", "display_name": f"Opp {n}"}})
        proj = copy.deepcopy(base)
        proj["id"] = f"88{n}"
        proj["attributes"]["description"] = "GC"
        proj["relationships"]["new_player"]["data"]["id"] = pid
        body["data"].append(proj)
    return body


def test_prizepicks_rows_carry_the_opponent_label_from_the_same_game():
    """FAILS on old code (no opponent_name)."""
    rows = offers.prizepicks(pp_body(("Memphis", "Tigers")), "cbb", "2026-12-10T00:00:00+00:00")["offers"]
    gc = [r for r in rows if r["team"] == "GC"]
    mem = [r for r in rows if r["team"] == "MEM"]
    assert gc and mem
    assert {r.get("opponent_name") for r in gc} == {"Memphis Tigers"}
    assert {r.get("opponent_name") for r in mem} == {"Grand Canyon Lopes"}
    plain = offers.prizepicks(pp_body(), "cbb", "2026-12-10T00:00:00+00:00")["offers"]       # one team listed: no label
    assert plain and all("opponent_name" not in r for r in plain)


def test_prizepicks_conflicting_labels_name_nobody():
    rows = offers.prizepicks(pp_body(("Memphis", "Tigers"), ("Other Place", "Tigers")), "cbb", "2026-12-10T00:00:00+00:00")["offers"]
    assert all("opponent_name" not in r for r in rows if r["team"] == "GC")


def test_prizepicks_revision_ignores_the_label():
    a = {r["offer_id"]: r["revision"] for r in offers.prizepicks(pp_body(), "cbb", "2026-12-10T00:00:00+00:00")["offers"]}
    b = {r["offer_id"]: r["revision"] for r in offers.prizepicks(pp_body(("Memphis", "Tigers")), "cbb", "2026-12-10T00:00:00+00:00")["offers"]}
    assert a and all(b[k] == v for k, v in a.items())
