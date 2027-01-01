import json
from datetime import datetime, timezone, timedelta
import pytest
import workspace_expansion as view


def make():
    t = datetime.now(timezone.utc).replace(microsecond=0)
    o = dict(sport="tennis", platform="underdog", variant="balanced", offer_id="123", revision="r1",
             event_id="tennis:underdog:34", player_id="tennis:underdog:20", player="Player", opponent="Rival",
             stat="games_won", scope="set1", label="Games won", match="Player vs Rival", line=4.5,
             observed_at=t.isoformat(), start=(t+timedelta(hours=30)).isoformat(), sides={"over":{}, "under":{}})
    names = ("platform", "event_id", "player_id", "player", "opponent", "start", "stat", "scope")
    aux = dict(as_of=t.isoformat(), schedule=(t+timedelta(hours=6)).isoformat(), bound={k:o[k] for k in names},
               games=[dict(event_id="a", date=(t-timedelta(days=2)).isoformat(), known_at=t.isoformat(),
                           source="365scores", value=0, opponent="Earlier rival")])
    return o, aux


def load(monkeypatch, o, aux, seen=False):
    s = "tennis"
    doc = {"sport": s, "offers": [o], "research": {view._key(o): dict(
        identity=None, games=[], scope="set1", schedule_history=aux)}, "sources": {"underdog": {"ok":True}}}
    monkeypatch.setattr(view, "_current_document", lambda *a, **k:(doc,False))
    monkeypatch.setattr(view, "_LINKED", {s: {("underdog","123")} if seen else set()})
    monkeypatch.setattr(view, "_SNAP", {})
    monkeypatch.setattr(view, "_WATCH", {})
    monkeypatch.setattr(view, "view_only_on", lambda:True)
    status, body = view._build(None, s)
    assert status == 200
    return json.loads(body)["records"][0]


@pytest.mark.parametrize("seen", [True,False])
def test_shift_shows_period_results_preserving_original_offer_with_no_bet(monkeypatch, seen):
    o,aux=make()
    row=load(monkeypatch, o,aux,seen)
    assert row["event"]["id"]==o["event_id"] and row["event"]["id_kind"]=="underdog"
    assert row["event"]["start_utc"]==o["start"]
    assert row["history"]["avg"]==0 and row["history"]["l10"]["n"]==1
    assert row["research_only"] and not row["slip_ok"]
    assert row["scout"]["hold"]["short"]=="Check start time"
    assert all(row["scout"].get(k) is None for k in ("side","projection","p_side","grade","units"))
    assert not row.get("point_estimate")
    status,doc=view.line_doc(None,"tennis","underdog",row["offer"]["offer_id"])
    assert status==200 and doc["forecast"] is None
    assert doc["history"]["scope"]=="set1"
    assert doc["history"]["series"][0]["opponent"]=="Earlier rival"
    assert not any(b.get("grade") for b in doc["books"])


@pytest.mark.parametrize("key", ["player", "opponent", "event_id", "player_id", "stat", "scope", "start",
                                 "stale","played","malformed","future","switch"])
def test_no_stale_research_or_rebinding(monkeypatch,key):
    o, aux=make()
    if key=="stale":aux["as_of"]="2023-01-01T00:00:00Z"
    elif key=="played":aux["schedule"]="2023-01-01T00:00:00Z"
    elif key=="malformed":aux["games"][0]["value"]="abc"
    elif key=="future":aux["games"][0]["known_at"]=o["start"]
    elif key=="switch":monkeypatch.setenv("SCOUT_TENNIS_SCHEDULE_HISTORY_1213","0")
    else:aux["bound"][key]="other"
    row=load(monkeypatch,o,aux)
    assert row["view_only"] and row["history"]["avg"] is None and not row["slip_ok"]
