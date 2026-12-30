"""NBA special-market clocks require exact, same-response provider evidence."""
from copy import deepcopy

import pytest

from sports import listed
from sports.tests.test_pp_fixture_locks_1229 import TIP, publish, slate
from sports.tests.test_pp_period_evidence_1226 import switches  # noqa: F401


def sheet(label="Dunks", day=0):
    doc, _ = slate()
    single, person, fixture = doc["data"][-3], doc["included"][-3], doc["included"][-1]
    doc["included"].pop(-2)  # Reuse the existing Full duration, id 11.
    doc["included"].remove(person)
    doc["included"].remove(fixture)
    del doc["data"][-3:]
    stat_ids = {"Points":"19", "Rebounds":"22", "Dunks":"385", "Offensive Rebounds":"403"}
    for name, sid in stat_ids.items():
        doc["included"].append({"type":"stat_type", "id":sid, "attributes":{"name":name}})
    games, players, quotes = [], [], []
    for i, (away, home) in enumerate((("WAS", "TOR"), ("NYK", "UTA"), ("HOU", "GSW"))):
        start = TIP + i * 3600 + (86400 * day if i == 0 else 0)
        external = "NBA_game_scheduled" + str(i)
        g = deepcopy(fixture)
        g["id"] = str(207900+i)
        ga = g["attributes"]
        ga.update(status="scheduled", external_game_id=external, start_time=listed.iso(start))
        ga["metadata"].update(game_id=external, status="scheduled")
        teams = ga["metadata"]["game_info"]["teams"]
        teams["away"]["abbreviation"], teams["home"]["abbreviation"] = away, home
        p = deepcopy(person)
        p["id"] = str(1000+i)
        p["attributes"].update(name=("First Forward","Second Center","Third Guard")[i],
                               team=home, ppid="NBA_player_central"+str(i))
        games.append(ga)
        players.append(p["attributes"])
        doc["included"].extend([p,g])
        labels = ["Points","Rebounds",label] if i < 2 else [label]
        for j, name in enumerate(labels):
            q = deepcopy(single)
            q["id"] = str(1887000+i*10+j)
            sid = stat_ids[name]
            for field, rid in (("new_player",p["id"]), ("game",g["id"]), ("duration","11"), ("stat_type",sid)):
                q["relationships"][field] = {"data":{"type":field, "id":rid}}
            q["attributes"].update(stat_type=name, stat_display_name=name, game_id=external,
                group_key=f"{p['id']}-{sid}-{external}-11-false", allowed_wager_types=None,
                description=away, start_time=listed.iso(start + (600 if name==label else 0)),
                line_score=1.5 + i)
            quotes.append(q)
            doc["data"].append(q)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, games, players, quotes


@pytest.mark.parametrize("label", ["Offensive Rebounds", "Dunks"])
@pytest.mark.parametrize("reverse", [True, False])
def test_solo_quote_keeps_own_terms_and_earliest_lock(tmp_path, label, reverse):
    doc, _, _, quotes = sheet(label)
    if reverse:
        doc["data"].reverse()
        doc["included"].reverse()
    key = quotes[-1]["id"]
    lock = TIP + 7200
    status, table = publish(tmp_path, doc, TIP - 5)
    assert status["expected"] == status["same"] == 7
    row, = [q for q in table["rows"] if q[0] == key]
    assert row[:8] == [key, lock, "207902", "1002", "Third Guard", "GSW", "HOU", "G"]
    assert row[9:] == [label, "full_game", 3.5, True, True, 0]
    for now in (lock, lock+1, lock+599, lock+601):
        status, table = publish(tmp_path, doc, now)
        assert not table["rows"] and not status["expected"] and not status["missing"]


@pytest.mark.parametrize("case", [
    "off", "single_off", "early_off", "prior_day", "missing_witness", "single_base", "same_identity",
    "one_game_twice", "wrong_opponent", "wrong_market", "broken_group", "duplicate_stat", "missing_stat",
    "one_sided", "flagged", "witness_link", "wrong_player", "wrong_team", "late_by_one", "different_offset",
    "wrong_game", "started", "one_witness_started", "duplicate_line", "promo", "discount", "wrong_status",
    "bad_basis", "combo", "duplicate_player", "duplicate_game", "expired", "flash", "untyped", "other_stat"
])
def test_isolated_market_is_fail_closed(tmp_path, monkeypatch, case):
    doc, games, players, quotes = sheet(day=int(case=="prior_day"))
    target = quotes[-1]
    attrs = target["attributes"]
    sid = next(x for x in doc["included"] if x["type"] == "stat_type" and x["id"] == "385")
    if case=="off":
        monkeypatch.setenv("SPORTS_PP_NBA_MARKET_TIP_1230","0")
    elif case=="single_off":
        monkeypatch.setenv("SPORTS_PP_NBA_SINGLE_TIP","0")
    elif case=="early_off":
        monkeypatch.setenv("SPORTS_PP_EARLY_NBA_1227","0")
    elif case=="missing_witness":
        doc["data"].remove(quotes[2])
    elif case=="single_base":
        doc["data"].remove(quotes[1])
    elif case=="same_identity":
        players[0]["ppid"] = players[1]["ppid"]
    elif case=="one_game_twice":
        other = games[0]["external_game_id"]
        games[1]["external_game_id"] = games[1]["metadata"]["game_id"] = other
        for q in quotes[3:6]:
            a = q["attributes"]
            a["group_key"] = a["group_key"].replace(a["game_id"], other)
            a["game_id"] = other
    elif case=="wrong_opponent":
        attrs["description"] = "GSW"
    elif case=="wrong_market":
        sid["attributes"]["name"] = "Blocks"
    elif case=="broken_group":
        attrs["group_key"] += "0"
    elif case=="duplicate_stat":
        doc["included"].append(deepcopy(sid))
    elif case=="missing_stat":
        doc["included"].remove(sid)
    elif case=="one_sided":
        attrs["allowed_wager_types"] = "over"
    elif case=="flagged":
        players[2]["combo"] = True
    elif case=="witness_link":
        quotes[2]["relationships"]["stat_type"]["data"]["id"] = "403"
    elif case=="wrong_player":
        players[2]["ppid"] = players[0]["ppid"]
    elif case=="wrong_team":
        players[2]["team"] = "SAS"
    elif case=="late_by_one":
        attrs["start_time"] = listed.iso(TIP+7801)
    elif case=="different_offset":
        attrs["start_time"] = "2026-12-29T04:10:00+01:00"
    elif case=="wrong_game":
        attrs["game_id"] = games[0]["external_game_id"]
    elif case=="started":
        games[2]["metadata"]["timing"] = {"started_at":listed.iso(TIP)}
    elif case=="one_witness_started":
        games[0]["metadata"]["timing"] = {"started_at":listed.iso(TIP)}
    elif case=="duplicate_line":
        doc["data"].append(dict(deepcopy(target), id="99911178"))
    elif case=="promo":
        attrs["is_promo"] = True
    elif case=="discount":
        attrs["discount"] = 0.5
    elif case=="wrong_status":
        games[2]["metadata"]["status"] = "closed"
    elif case=="bad_basis":
        quotes[1]["attributes"]["group_key"] = None
    elif case=="combo":
        attrs["event_type"] = "combo"
    elif case=="duplicate_player":
        players[2]["name"] = players[1]["name"]
    elif case=="duplicate_game":
        duplicate = next(x for x in doc["included"] if x["type"]=="game" and x["id"]=="207902")
        doc["included"].append(deepcopy(duplicate))
    elif case=="expired":
        attrs["end_time"] = listed.iso(TIP - 20)
    elif case=="flash":
        attrs["flash_sale_line_score"] = 0.5
    elif case=="untyped":
        target["relationships"].pop("stat_type")
    elif case=="other_stat":
        attrs.update(stat_type="Offensive Rebounds", stat_display_name="Offensive Rebounds")
        attrs["group_key"] = attrs["group_key"].replace("-385-", "-403-")
        target["relationships"]["stat_type"]["data"]["id"] = "403"
    doc["meta"]["total_count"] = len(doc["data"])
    _, table = publish(tmp_path, doc, TIP-5)
    assert not any(q[0] in (target["id"], "99911178") for q in table["rows"])
