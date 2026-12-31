"""PC-02 (cards audit, Dec 31, 2026): one college player listed by two apps is one card, where the research log proved both app ids are
the same official athlete for this very game. Never by name. Record key, player id and offer joins stay the app's own. Made-up players."""
import json
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import board_first
import card_books
import player_research
import supplemental_quotes
import workspace_market_edge as wme
import workspace_newsports as wn

NOW = datetime.now(timezone.utc).replace(microsecond=0)
GAME, HIM, OTHER = "cfb:espn:900000001", "cfb:espn:9100001", "cfb:espn:9100002"
ROOT = Path(__file__).resolve().parent.parent


def bare(app, pid, athlete, name="Tate Example", stat="rush_yards", line=55.5, event=GAME, link=True, **log):
    o = {"sport": "cfb", "platform": app, "offer_id": f"cfb:{app}:o-{pid}-{stat}", "event_id": f"cfb:{app}:e1", "player_id": f"cfb:{app}:{pid}",
         "player": name, "team": "NEB", "opponent": "IOWA", "role": "RB", "match": "NEB @ IOWA", "stat": stat, "scope": "full_game",
         "variant": "standard", "line": line, "start": (NOW + timedelta(hours=4)).isoformat(), "observed_at": NOW.isoformat(),
         "revision": f"{pid}-r", "sides": {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}}
    row = {"row_id": f"n-{app}-{pid}-{stat}", "offer": o, "no_forecast": "no_forecast",
           "quote": {"evaluated_at": NOW.isoformat(), "missing_reason": "forecast_not_ok"}}
    if link:
        row["link"] = {"event_id": GAME}
    if athlete:
        row["research_log"] = {"player_id": athlete, "event_id": event, "stat": stat, "scope": "full_game", **log,
                               "games": [[f"cfb:espn:8{i}", (NOW - timedelta(days=7 * (i + 1))).isoformat(), "ILL", 40 + i] for i in range(6)]}
    return wn._bare_record(row, "cfb")


def official(rec, athlete):
    """The same prop as a row with a forecast: its own ids are the official ones."""
    r = json.loads(json.dumps(rec))
    r["player"].pop("group", None)
    r["player"].update(id=athlete, key=athlete)
    r["offer"]["offer_id"] += "-f"
    return r


def test_two_apps_ids_of_one_proved_athlete_are_one_prop():
    pp, ud = bare("prizepicks", "11", HIM), bare("underdog", "u-7", HIM, line=57.5)
    own = official(bare("prizepicks", "11", HIM, line=54.5), HIM)
    assert pp["player"]["group"] == ud["player"]["group"] == HIM and "group" not in own["player"]
    assert wme.prop_key(pp) == wme.prop_key(ud) == wme.prop_key(own) == f"{GAME}|{HIM}|rush_yards|full_game"
    # nothing that joins an offer, a star or a saved pick moved
    assert pp["player"]["id"] == pp["player"]["key"] == "cfb:prizepicks:11" and pp["key"].split("|")[1] == "cfb:prizepicks:11"
    assert player_research.identity(pp)["player"] == "cfb:prizepicks:11"
    feeds = {"feeds": {a: {"state": "ok"} for a in ("prizepicks", "underdog")}}
    got = card_books.collect(None, "cfb", [pp, ud, own], feeds, time.time())
    assert list(got) == [wme.prop_key(own)]
    assert {(x["book"], x["line"]) for x in got[wme.prop_key(pp)]} == {("prizepicks", 55.5), ("underdog", 57.5), ("prizepicks", 54.5)}


@pytest.mark.parametrize("why", ["two people", "no log", "another game", "no canonical game", "prior roster", "partner", "start", "late"])
def test_without_the_proof_two_ids_stay_two_players(why):
    a = bare("prizepicks", "11", HIM)
    b = {"two people": lambda: bare("underdog", "u-7", OTHER), "no log": lambda: bare("underdog", "u-7", None),
         "another game": lambda: bare("underdog", "u-7", HIM, event="cfb:espn:900000002"),
         "no canonical game": lambda: bare("underdog", "u-7", HIM, link=False),
         "prior roster": lambda: bare("underdog", "u-7", HIM, prior_only=True),
         "partner": lambda: bare("underdog", "u-7", HIM, participants=[HIM, OTHER]),
         "start": lambda: bare("underdog", "u-7", HIM, schedule_difference=NOW.isoformat()),
         "late": lambda: bare("underdog", "u-7", HIM, late_roster_at=NOW.isoformat())}[why]()
    assert a["player"]["name"] == b["player"]["name"] and wme.prop_key(a) != wme.prop_key(b)


def test_a_price_only_row_keeps_the_group_of_the_player_it_was_matched_to():
    src = Path(supplemental_quotes.__file__).read_text(encoding="utf8")
    assert re.search(r'"player": select\(p, "[^"]*\bgroup"\)', src)


def test_the_first_page_and_the_page_group_the_same_rows():
    rows = [bare("prizepicks", "11", HIM), bare("underdog", "u-7", HIM, line=57.5), bare("underdog", "u-7", HIM, stat="rec_yards", line=12.5),
            bare("underdog", "u-9", OTHER, line=20.5)]
    body = json.dumps({"sport": "cfb", "records": rows}).encode()
    lines = [x for x in board_first._scan("cfb", body, time.time())[1].values()]
    _, players, _, groups, _, _ = board_first._choose(lines, False)
    assert {p: len(v) for p, v in groups.items()} == {(GAME, HIM): 3, (GAME, OTHER): 1} and set(players) == set(groups)
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    js = (ROOT / "web" / "upgrade-lines.js").read_text(encoding="utf8").replace("export ", "")
    js += "\nconst rows=JSON.parse(require('fs').readFileSync(0,'utf8'));const g=groupProps(rows,rows,false);" \
          "console.log(JSON.stringify([g.map(x=>[x.key,x.total,x.books]),groupPlayers(g).map(p=>[p.key,p.props.length])]))"
    out = subprocess.run([node, "-e", js], input=json.dumps(rows), capture_output=True, text=True, encoding="utf8", timeout=60)
    assert out.returncode == 0, out.stderr[-600:]
    props, people = json.loads(out.stdout)
    assert [f"cfb|{wme.prop_key(rows[0])}", 2, 2] in props and [f"cfb|{GAME}|{HIM}", 2] in people and len(people) == 2


def test_the_card_the_strip_and_the_lines_block_use_the_one_key():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf8")
    for name in ("boardPlayerKey", "propKeyOf", "cardWho"):
        assert re.search(rf"const {name}\s*=\s*r\s*=>\s*\[[^\]]*playerId\(r\)", hub), name
    assert "x.player.key===r.player.key" not in hub[hub.index("function marketStrip"):hub.index("const cardWho")]
    assert "r.player.group || r.player.key" in (ROOT / "web/v3/book-lines.js").read_text(encoding="utf8")
