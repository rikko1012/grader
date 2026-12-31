"""An already-started schedule must neither poison nor supply the next slate's PP history."""
from datetime import timedelta
import json

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, identity, member, member_research, store
from sports.tests.test_nhl_calendar_pair_1230 import at, refresh, second_day
from sports.tests.test_nhl_calendar_partial_1231 import lag
from sports.tests.test_nhl_calendar_window_1229 import (
    NOW, QUOTED, clock, details, fixture, item, offer, rows,
)

FLAG = "SPORTS_NHL_CALENDAR_ROLLOVER_1231"


def slate(tmp_path, monkeypatch, *, start=-60, age=600):
    monkeypatch.setenv(FLAG, "1")
    root, today, roster, earlier = fixture(tmp_path, monkeypatch)
    yesterday = second_day(today, roster, earlier).rename(
        today.with_name((NOW.date() - timedelta(days=1)).isoformat() + ".json"))
    doc = json.loads(yesterday.read_text())
    doc["events"][0]["start"] = at(start)
    yesterday.write_text(json.dumps(doc))
    refresh(yesterday, -age)
    return root, today, yesterday, roster


@pytest.mark.parametrize("slow", [False, True])
def test_previous_starts_never_supply_history_or_block_a_clock_only_pp_recheck(tmp_path, monkeypatch, slow):
    root, today, _, roster = slate(tmp_path, monkeypatch)
    original = today.read_bytes()
    monkeypatch.setattr(member, "source_success", lambda *_: NOW.timestamp() - 80)
    boxes, splits = details()
    store.append(root / "history.db", boxes)
    store.append(root / "splits" / "history.db", splits)
    standard = offer(scope="full_game", variant="standard", offer_id="8117", label="Shots on Goal")
    extras = [offer("goals", scope="full_game", offer_id="8140"), offer("goals", offer_id="8141")]
    panel = dict(sport="nhl", platform=wire.PP, seen=QUOTED, main={}, other=[item(o) for o in extras])
    source = dict(sport="nhl", platform=wire.PP, offers=[standard], built_at=QUOTED, research_prices=panel)
    (root / "offers.json").write_text(json.dumps(source))
    attach = member_research.attach

    def build(rewrite=True, enable=True, newer_roster=False):
        today.write_bytes(original)

        def exchange(*args, **kwargs):
            if rewrite and kwargs.get("nhl_prices"):
                refresh(today, 6)
                if newer_roster:
                    data = json.loads(roster.read_text())
                    data["observed_at"] = data["players"][0]["observed_at"] = at(5)
                    roster.write_text(json.dumps(data))
            return attach(*args, **kwargs)

        with monkeypatch.context() as m:
            lag(m, slow)
            m.setenv(FLAG, str(int(enable)))
            m.setattr(member_research, "attach", exchange)
            return member.build(tmp_path, "nhl", now=NOW)

    baseline = build(rewrite=False)
    disabled = build(enable=False)
    restored = build()
    newer = build(newer_roster=True)
    assert disabled["counts"]["nhl_pp_1p_attempted"] == 1
    assert disabled["counts"]["nhl_pp_facts_carried"] == 2
    assert restored["counts"]["nhl_pp_fact_hits"] == restored["counts"]["nhl_pp_sent_logs"] == 2
    assert baseline["rows"] == disabled["rows"] == restored["rows"] == newer["rows"]
    assert restored["research_prices"] == baseline["research_prices"]
    assert [r["research_log"]["event_id"] for r in rows(restored)] == ["nhl:nhl:900"] * 2
    assert all("forecast" not in r and r["offer"]["observed_at"] == QUOTED
               and r["quote"]["evaluated_at"] == NOW.isoformat() for r in rows(restored))
    assert rows(restored)[1]["period_until"] == NOW.timestamp() + wire.ANALYSIS_LIFE
    assert not any("research_log" in r for d in (disabled, newer) for r in rows(d))


def test_existing_ordinary_page_and_roster_are_unchanged_and_started_event_stays_locked(tmp_path, monkeypatch):
    root, today, _, _ = slate(tmp_path, monkeypatch)
    pages = discover.pin_nhl(root, NOW)
    before = discover.load(root, NOW.isoformat(), nhl_pages=pages)
    refresh(today)
    events, players = discover.load(root, NOW.isoformat(), nhl_pages=pages)
    assert (events, players) == before
    assert [e["observed_at"] for e in events] == [at(-600)] * 2
    # Even a provider listing a slightly later start cannot revive the prior game.
    live = offer(team="CCC", opponent="DDD", teams=["CCC", "DDD"], player="Other Player",
                 player_id="nhl:prizepicks:425", event_id="nhl:prizepicks:902", start=at(60))
    assert not identity.resolve(live, events, players, now=NOW.isoformat())["resolved"]
    assert member_research._nhl_earlier_start(live, events, NOW.isoformat()) == at(-60)


@pytest.mark.parametrize("fault", [
    "no_first_read", "at_cutoff", "during_build", "mixed", "prior_expired", "today_expired",
    "late_wall", "wrong_cutoff", "future", "clock_pair", "changed_prior", "changed_start",
    "changed_status", "live_prior", "final_prior", "same_club", "same_player", "same_alias",
    "same_event", "removed_prior", "withdrawn", "extra_slate",
])
def test_rollover_stays_closed_on_change_conflict_or_expiry(tmp_path, monkeypatch, fault):
    start = {"at_cutoff": 0, "during_build": 10}.get(fault, -60)
    root, today, prior, roster = slate(tmp_path, monkeypatch, start=start, age=21590 if fault == "prior_expired" else 600)
    if fault == "today_expired":
        refresh(today, -21590)
    data = json.loads(prior.read_text())
    event = data["events"][0]
    if fault == "mixed":
        data["events"].append(dict(event, id="nhl:nhl:998", start=at(600),
                                   teams=[dict(id=8, aliases=["EEE"]), dict(id=9, aliases=["FFF"])]))
    if fault == "same_club":
        event["teams"][0]["id"] = 1
    if fault == "same_alias":
        event["teams"][0]["aliases"].append("A A-A")
    if fault == "same_event":
        event["id"] = "nhl:nhl:900"
    if fault in ("live_prior", "final_prior"):
        event["status"] = fault.split("_")[0]
    prior.write_text(json.dumps(data))
    pages = discover.pin_nhl(root, NOW)
    if fault != "no_first_read":
        discover.load(root, NOW.isoformat(), nhl_pages=pages)
    refresh(today, 17 if fault == "future" else 6)
    if fault == "clock_pair":
        refresh(prior, 7)
    if fault == "changed_prior":
        refresh(prior, -1)
    if fault == "removed_prior":
        prior.unlink()
    if fault == "extra_slate":
        prior.with_name("third.json").write_bytes(prior.read_bytes())
    if fault == "withdrawn":
        replacement = today.read_bytes()
        today.unlink()
        discover.load(root, NOW.isoformat(), nhl_pages=pages)
        today.write_bytes(replacement)
    if fault in ("changed_start", "changed_status"):
        data = json.loads(today.read_text())
        if fault == "changed_start":
            data["events"][0]["start"] = at(7200)
        else:
            data["events"][0]["status"] = "live"
        today.write_text(json.dumps(data))
    if fault == "same_player":
        club = json.loads(roster.read_text())
        club["players"][0]["team_id"] = 3
        roster.with_name("3.json").write_text(json.dumps(club))
    if fault == "late_wall":
        clock(monkeypatch, 61)
    cutoff = at(1) if fault == "wrong_cutoff" else NOW.isoformat()
    assert discover.load(root, cutoff, nhl_pages=pages) == discover.load(root, cutoff)
    assert today not in pages
