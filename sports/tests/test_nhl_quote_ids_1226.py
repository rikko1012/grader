"""An active replacement quote can retain results only from a retired exact NHL market."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import current_quotes as cq, member


NOW = datetime(2026, 12, 17, 21, 4, tzinfo=timezone.utc)


def at(offset):
    return (NOW + timedelta(seconds=offset)).isoformat()


def offer(which, **updates):
    o = dict(sport="nhl", platform="underdog", player_id="nhl:underdog:aa000011-04c9-11c7-ab34-131a6315a8bf",
             player="Sample Athlete", role="D", event_id="nhl:underdog:45", team="AAA", opponent="BBB",
             team_name="Home", opponent_name="Away", teams=["BBB", "AAA"], match="BBB @ AAA",
             variant="standard", stat="shots_on_goal", label="Shots on Goal", scope="full_game", start=at(4200),
             offer_id=which, revision=which[0]*64, observed_at=at(-120 if which=="a" else -2),
             sides={"over": {"multiplier": 1}, "under": {"multiplier": .8}}, line=1.5 if which=="a" else 2.5)
    o.update(updates)
    return o


def pending(key, **updates):
    return member._bare_row("nhl", member.row_id("nhl", "underdog", key), offer(key, **updates), NOW, pending=True)


def prior(graded=True, key="a"):
    old = member._bare_row("nhl", member.row_id("nhl","underdog",key), offer(key, observed_at=at(-120), line=1.5),
                           NOW-timedelta(seconds=90))
    link = {"event_id":"nhl:nhl:120", "player_id":"nhl:nhl:55"}
    games = [dict(event_id="nhl:nhl:"+str(i), start=at(-(120 - i)*86400), value=i % 4) for i in range(119,99,-1)]
    if graded:
        old.pop("no_forecast")
        old.pop("quote")
        old.update(forecast={"id":"receipt", "projection":3, "p_over":.85},
                   join=dict(quote_fresh=True, quote_observed_at=at(-120), source_checked_at=at(-333),
                             forecast_confirmed_at=at(-323), offer_revision=old["offer"]["revision"],
                             forecast_receipt_id="receipt", evaluated_at=at(-90), expires_at=at(180)),
                   history={"games":games, "avg":9}, policy={"grade":"A", "slip_ok":True},
                   identity=dict(link, source="nhl", checked_at=at(-330), proof_sha256="3"*64))
    else:
        old.update(link=link, research_log=dict(link, scope="full_game", stat="shots_on_goal",
                                               games=[[g["event_id"], g["start"], 11, g["value"]] for g in games],
                                               point={"projection":3,"model":"history-p1"}))
    return old


def restore(older, current, **counts):
    doc = {"counts":counts, "rows":current}
    before = deepcopy(older)
    cq._restore("nhl", doc, {r["row_id"]: r for r in older}, NOW)
    assert older == before
    return doc


@pytest.mark.parametrize("graded", [True,False])
def test_relisted_only_copies_the_exact_completed_games(graded):
    old, row = prior(graded), pending("b")
    doc = restore([old], [row])
    assert set(row) == {"offer","quote","row_id","no_forecast","research_log"}
    assert set(row["research_log"]) == {"player_id","event_id","stat","scope","history_at","games"}
    assert row["research_log"]["history_at"] == at(-90)
    assert [g[3] for g in row["research_log"]["games"]] == [3,2,1,0]*5
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["offer"]["revision"] == "b"*64 and row["offer"]["line"] == 2.5
    assert doc["counts"]["pending_history"] == 1
    assert not member._validate_bare(row, dict(rev="b"*64,line=2.5), "over", NOW)["ok"]


@pytest.mark.parametrize("field,value", [
    ("line",1.5), ("revision","a"*64), ("role","G"), ("team","CCC"), ("player","Another"),
    ("label","Points"), ("team_name","Abc"), ("opponent","XYZ"), ("opponent_name","Z"),
    ("match","AAA @ BBB"), ("teams",["AAA","BBB"]), ("stat","points"), ("scope","first_period"),
    ("variant","goblin"), ("player_id","nhl:underdog:other"), ("event_id","nhl:underdog:456"),
    ("start",at(4300)), ("observed_at",at(-120)), ("observed_at",at(20)),
    ("platform","prizepicks"), ("sport","wnba"),
])
def test_changed_or_ambiguous_player_event_stat_never_relists(field, value):
    row = pending("b", **{field:value})
    restore([prior()], [row])
    assert not row.get("research_log")


@pytest.mark.parametrize("issue", [
    "old_sibling", "new_sibling", "old_still_active", "reused", "wrong_id", "source_expired", "missing_identity",
    "source_lock", "expired", "manual", "old_ungraded", "unverified_source", "relation", "malformed_log",
    "bad_old_time", "wrong_game", "budget", "cap", "inherited_lock",
])
def test_two_sided_match_and_all_original_timers_still_apply(issue,monkeypatch):
    row, old = pending("b"), prior(issue not in ("old_ungraded", "relation"))
    past, fresh = [old], [row]
    if issue == "old_sibling":
        past.append(prior(key="c"))
    elif issue == "new_sibling":
        fresh.append(pending("d"))
    elif issue == "old_still_active":
        fresh.append(old)
    elif issue == "reused":
        past.append(prior(key="b"))
        past[-1]["offer"]["event_id"] = "nhl:underdog:888"
    elif issue == "wrong_id":
        row["row_id"] = "n-"+"0"*24
    elif issue == "source_expired":
        old["identity"]["checked_at"] = at(-member.SOURCE_MAX_AGE_S)
    elif issue == "missing_identity":
        old.pop("identity")
    elif issue == "source_lock":
        old["source_lock"] = at(3200)
    elif issue == "expired":
        old["join"]["expires_at"] = at(0)
    elif issue == "manual":
        old["inferred_roster"] = True
    elif issue == "old_ungraded":
        old.pop("link")
    elif issue == "unverified_source":
        old["identity"]["source"] = "espn"
    elif issue == "relation":
        old["link"]["player_id"] = "nhl:nhl:999"
    elif issue == "malformed_log":
        old["history"]["games"][0]["event_id"] = "nhl:underdog:999"
    elif issue == "bad_old_time":
        old["join"]["quote_observed_at"] = at(-122)
    elif issue == "wrong_game":
        old["history"]["games"][0]["event_id"] = old["identity"]["event_id"]
    elif issue == "budget":
        monkeypatch.setattr(member,"MAX_BYTES",340)
    elif issue == "inherited_lock":
        row["source_lock"] = at(3800)
    restore(past, fresh, over_row_cap=int(issue=="cap"))
    assert not row.get("research_log")
