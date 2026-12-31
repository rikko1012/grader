"""The source collector rewrites a roster between the base and ladder reads."""
from datetime import timedelta
import json
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member, member_research, store
from sports.tests.test_nhl_calendar_window_1229 import (
    NOW, QUOTED, clock, details, fixture, item, offer, rows,
)

SWITCH = "SPORTS_NHL_PP_ROSTER_CONFIRM_1231"


def setup_pair(tmp_path, monkeypatch, age=600):
    root, day, roster, before = fixture(tmp_path, monkeypatch, age)
    source = json.loads(roster.read_text())
    source["team"] = json.loads(day.read_text())["events"][0]["teams"][0]
    source["players"][0].update(aliases=[], context={"shoots_catches": "L", "jersey": 7})
    roster.write_text(json.dumps(source))
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 80)
    boxes, splits = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", splits)
    standard = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    extras = [offer("goals", scope="full_game", offer_id="8140"), offer("goals", offer_id="8141")]
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(o) for o in extras])
    doc = dict(sport="nhl", platform=wire.PP, offers=[standard], built_at=QUOTED, research_prices=panel)
    (root / "offers.json").write_text(json.dumps(doc))
    return root, day, roster, source


def advance(source, delay=11):
    doc = json.loads(json.dumps(source))
    doc["observed_at"] = (NOW + timedelta(seconds=delay)).isoformat()
    for p in doc["players"]:
        p["observed_at"] = doc["observed_at"]
    return doc


def publish(tmp_path, monkeypatch, change=None, enabled=True, age=600, setup=setup_pair):
    root, day, roster, source = setup(tmp_path, monkeypatch, age)
    original = member_research.attach
    def load(*args, **kwargs):
        if kwargs.get("nhl_prices") and change is not None:
            change(day, roster, advance(source))
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setenv(SWITCH, str(int(enabled)))
        patch.setattr(member_research, "attach", load)
        return member.build(tmp_path, "nhl", now=NOW)


def test_roster_poll_between_reads_keeps_only_the_original_facts(tmp_path, monkeypatch):
    update = lambda _day, path, value: path.write_text(json.dumps(value))
    reference = publish(tmp_path / "ordinary", monkeypatch)
    disabled = publish(tmp_path / "prior", monkeypatch, update, False)
    fixed = publish(tmp_path / "active", monkeypatch, update)
    assert reference["rows"] == disabled["rows"] == fixed["rows"]
    assert len([r for r in rows(reference) if r.get("research_log")]) == 2
    assert not any(r.get("research_log") for r in rows(disabled))
    assert fixed["research_prices"] == reference["research_prices"]
    assert fixed["counts"]["nhl_pp_rosters_confirmed"] == 1
    assert not any("roster" in key for key in fixed["research_prices"])


@pytest.mark.parametrize("reason", [
    "alias", "role", "team", "mixed", "missing", "new player", "duplicate", "future",
    "truncated", "jersey", "different game", "different club", "withdrawn", "outside", "stale", "ages out",
    "calendar conflict", "repeated entry", "oversized transfer", "malformed calendar",
])
def test_clock_confirmation_cannot_introduce_new_facts(tmp_path, monkeypatch, reason):
    def change(day, path, doc):
        player = doc["players"][0]
        if reason == "alias":
            player["aliases"].append("Another skater")
        elif reason == "role":
            player["role"] = "L"
        elif reason == "team":
            player["team_id"] = 2
        elif reason == "mixed":
            player["observed_at"] = (NOW + timedelta(seconds=6)).isoformat()
        elif reason == "missing":
            doc["players"].clear()
        elif reason == "new player":
            doc["players"].append(dict(player, id="nhl:nhl:81", name="New skater"))
        elif reason == "duplicate":
            doc["players"].append(player)
        elif reason == "future":
            doc = advance(doc, 30)
        elif reason == "truncated":
            return path.write_text("{")
        elif reason == "jersey":
            player["context"]["jersey"] = 99
        elif reason == "different game":
            swapped = json.loads(day.read_text())
            swapped["events"][0]["id"] = "nhl:nhl:901"
            day.write_text(json.dumps(swapped))
        elif reason == "different club":
            doc["team"]["aliases"].append("Something else")
        elif reason == "calendar conflict":
            other = json.loads(day.read_text())
            other["observed_at"] = doc["observed_at"]
            other["events"][0].update(status="cancelled", observed_at=doc["observed_at"])
            day.with_name("2099-01-01.json").write_text(json.dumps(other))
        elif reason == "repeated entry":
            return path.write_text(json.dumps(doc).replace('"role": "D"', '"role": "C", "role": "D"'))
        elif reason == "malformed calendar":
            later = json.loads(day.read_text())
            later["observed_at"] = later["events"][0]["observed_at"] = doc["observed_at"]
            day.write_text(json.dumps(later).replace('"status": "scheduled"', '"status": "cancelled","status": "scheduled"'))
        elif reason == "oversized transfer":
            transfer = json.loads(json.dumps(doc))
            transfer["players"][0]["team_id"] = transfer["team"]["id"] = 2
            path.with_name("2.json").write_text(json.dumps(transfer) + (" " * 32769))
        elif reason == "withdrawn":
            return path.unlink()
        elif reason == "outside":
            clock(monkeypatch, 61)
        path.write_text(json.dumps(doc))
    result = publish(tmp_path, monkeypatch, change, age={"stale": 21700, "ages out": 21590}.get(reason, 600))
    assert not any(r.get("research_log") for r in rows(result))
    assert not result["counts"].get("nhl_pp_rosters_confirmed")
    assert not result["counts"].get("history_read_errors")


@pytest.mark.parametrize("case", ("boolean", "number", "alias", "expiry", "expired sibling", "duplicate", "foreign"))
def test_observing_the_same_invalid_club_twice_cannot_create_a_player(tmp_path, monkeypatch, case):
    def malformed(*args):
        root, day, path, source = setup_pair(*args)
        player = source["players"][0]
        if case in ("expiry", "expired sibling"):
            packet = json.loads(day.read_text())
            if case == "expired sibling":
                later = json.loads(day.read_text())
                later["events"][0].update(id="nhl:nhl:902", start=(NOW + timedelta(days=1)).isoformat())
                day.with_name((NOW.date() + timedelta(days=1)).isoformat() + ".json").write_text(json.dumps(later))
            packet["observed_at"] = packet["events"][0]["observed_at"] = (NOW - timedelta(seconds=21595)).isoformat()
            day.write_text(json.dumps(packet))
        elif case == "duplicate":
            source["players"].append(dict(player))
        elif case == "alias":
            player["aliases"] = [["Fixture Player"]]
        elif case == "foreign":
            player["source"] = "unknown"
        else:
            player["team_id"] = True if case == "boolean" else 1.0
        path.write_text(json.dumps(source))
        return root, day, path, source

    result = publish(tmp_path, monkeypatch, lambda _day, path, doc: path.write_text(json.dumps(doc)), setup=malformed)
    assert not any(r.get("research_log") for r in rows(result))
    assert not result["counts"].get("nhl_pp_rosters_confirmed")
