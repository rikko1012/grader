"""An independently refreshed VLR detail can validate a revised quote."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from sports.new_sports import (
    esports_discover,
    forecast,
    member,
    shadow,
    store,
    vlr_priority,
)

NOW = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
EARLY = "2026-12-16T18:00:00+00:00"
LATER = "2026-12-16T20:00:00+00:00"
PID = "valorant:vlr:400"
EID = "valorant:vlr:880"


def offer(at=NOW, start=EARLY):
    return {
        "sport": "valorant",
        "platform": "underdog",
        "event_id": "valorant:underdog:88",
        "player_id": "valorant:underdog:10",
        "team": "BLUE",
        "opponent": "ORG",
        "team_name": "Blue Club",
        "opponent_name": "Orange Club",
        "teams": ["BLUE", "ORG"],
        "player": "Player0",
        "stat": "kills",
        "scope": "maps1_3",
        "variant": "standard",
        "line": 42.5,
        "observed_at": at.isoformat(),
        "start": start,
        "offer_id": "blue-kills",
        "match": "BLUE vs ORG",
        "revision": "first" if start == EARLY else "second",
        "sides": {"over": {"multiplier": 1}},
    }


def inventory(root, entries, at=NOW):
    (root / "valorant").mkdir(exist_ok=True)
    board = {
        "built_at": at.isoformat(),
        "sport": "valorant",
        "platform": "underdog",
        "offers": entries,
        "inventory_v": 1,
        "received": len(entries),
        "inventory_rows": len(entries),
    }
    (root / "valorant" / "underdog-offers.json").write_text(json.dumps(board))


def catalog(root, at=NOW, start=EARLY):
    path = root / "valorant" / "upcoming"
    path.mkdir(parents=True, exist_ok=True)
    seen = at.isoformat()
    players = [
        {
            "id": f"valorant:vlr:{400 + i}",
            "sport": "valorant",
            "event_id": EID,
            "team_id": str(i // 5),
            "observed_at": seen,
            "name": f"Player{i}",
            "aliases": [],
        }
        for i in range(10)
    ]
    event = {
        "id": EID,
        "sport": "valorant",
        "source": "vlr",
        "status": "scheduled",
        "start": start,
        "teams": [
            {"id": "0", "aliases": ["Blue Club", "BLUE"]},
            {"id": "1", "aliases": ["Orange Club", "ORG"]},
        ],
        "observed_at": seen,
        "context": {"best_of": 5},
    }
    (path / "index.json").write_text(json.dumps({"ids": ["880"], "observed_at": seen}))
    (path / "880.json").write_text(json.dumps({"event": event, "players": players}))
    return event, players


def games(i, n, positions=(1, 2, 3)):
    ts = NOW - timedelta(days=n + 1)
    seen = (ts + timedelta(hours=4)).isoformat()
    return [
        {
            "sport": "valorant",
            "source": "vlr",
            "event_id": f"valorant:vlr:{n + 900}",
            "player_id": f"valorant:vlr:{i + 400}",
            "name": f"Player{i}",
            "team": "BLUE",
            "opponent": "RD",
            "scope": f"map{p}",
            "start": ts.isoformat(),
            "observed_at": seen,
            "known_at": seen,
            "context": {"map_position": p, "completed": True},
            "stats": {"kills": 12 + i % 5 + p, "deaths": 17, "assists": 4, "rounds": 22},
        }
        for p in positions
    ]


def prepare(root):
    inventory(root, [offer()])
    catalog(root)
    store.append(
        root / "valorant" / "history.db", [row for i in range(14) for n in range(6) for row in games(i, n)]
    )


def capture(root, at):
    # Measure the actual worker in a fresh interpreter. A single CI process also
    # holds allocations from thousands of unrelated model and archive checks.
    import subprocess
    import sys
    from pathlib import Path

    result = subprocess.run(
        [sys.executable, "-m", "sports.tests.test_vlr_refresh_1215", str(root), at.isoformat()],
        cwd=Path(__file__).resolve().parents[2],
        text=True,
        check=True,
        stdout=subprocess.PIPE,
        timeout=40,
    )
    report = json.loads(result.stdout)
    assert report["status"] == "ok", report
    return report["capture"]


def receipts(root):
    with closing(sqlite3.connect(root / forecast.DB_NAME)) as db:
        return [json.loads(x) for (x,) in db.execute("SELECT payload FROM forecasts ORDER BY rowid")]


def test_limit_exceeded_keeps_revised_valorant_offer_out_of_journal(tmp_path):
    prepare(tmp_path)
    report = shadow.run(
        tmp_path,
        env={shadow.ENV_FLAG: "1"},
        sports=["valorant"],
        now=NOW.isoformat(),
        rss=lambda: shadow.MAX_RSS_MB + 1,
    )
    assert report["status"] == "memory"
    assert not report["capture"].get("inserted:ok")
    assert capture(tmp_path, NOW) == {"inserted:ok": 1}
    assert len(receipts(tmp_path)) == 1


def test_revision_retries_immediately_but_only_after_vlr_agrees(tmp_path):
    prepare(tmp_path)
    assert capture(tmp_path, NOW) == {"inserted:ok": 1}
    first = receipts(tmp_path)[0]
    at = NOW + timedelta(seconds=15)
    changed = offer(at, LATER)
    inventory(tmp_path, [changed], at)
    assert capture(tmp_path, at) == {"identity:unverified_player_event_team": 1}
    assert receipts(tmp_path) == [first]
    at += timedelta(seconds=15)
    catalog(tmp_path, at, LATER)
    assert capture(tmp_path, at) == {"inserted:ok": 1}
    unchanged, second = receipts(tmp_path)
    assert unchanged == first
    assert second["quote_hash"] != first["quote_hash"]
    assert member.quote_matches(changed, second) and not member.quote_matches(changed, first)
    assert second["identity"]["source_start"] == second["start_at"] == LATER
    assert second["artifact_sha256"] == first["artifact_sha256"] == forecast.ARTIFACT_SHA256
    assert second["projection"] == first["projection"]
    assert second["member_visible"] is False and second["shadow"]["clock"] == "supplied"
    assert capture(tmp_path, at + timedelta(seconds=15)) == {"recent_capture": 1}


def test_pair_refresh_reserves_rotation_and_respects_budget(tmp_path, monkeypatch):
    inventory(tmp_path, [offer()])
    urls = []

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(esports_discover, "datetime", Frozen)

    class Client:
        def get(self, url):
            urls.append(url)
            if url.endswith("?all=1"):
                return "".join(
                    f'<a href="/{mid}/series" class="match-item">'
                    f'<span class="match-item-vs-team-name">{a}</span>'
                    f'<span class="match-item-vs-team-name">{b}</span></a>'
                    for mid, a, b in [
                        (1, "Other", "Club"),
                        (2, "Other", "Second"),
                        (3, "TBD", "Blue Club"),
                        (880, "ORANGE CLUB", "Blue Club"),
                    ]
                )
            return "<html></html>"  # No detail proof, so there must be no active fixture.

    stats = esports_discover.batch("valorant", NOW.date(), tmp_path, max_details=2, client=Client())
    assert stats["active_fixture_checks"] == 1
    assert len(urls) == 3 and urls[1].endswith("/880/series") and urls[2].endswith("/1/series")
    assert stats["pending_teams"] == ["3"]
    assert esports_discover.load(tmp_path / "valorant", NOW.isoformat()) == ([], [])


@pytest.mark.parametrize(
    "case",
    [
        "off",
        "stale",
        "expired",
        "other_sport",
        "unknown",
        "ambiguous",
        "other_platform",
        "other_pair",
        "small",
    ],
)
def test_never_priority_without_current_unique_pair_and_space(tmp_path, case, monkeypatch):
    entries = [offer()]
    pairs = {"880": ("blueclub", "orangeclub")}
    if case == "off":
        monkeypatch.setenv("SPORTS_VAL_ACTIVE_FIXTURES", "0")
    if case == "stale":
        entries[0]["observed_at"] = (NOW - timedelta(minutes=6)).isoformat()
    if case == "expired":
        entries[0]["start"] = NOW.isoformat()
    if case == "other_sport":
        entries[0]["sport"] = "cod"
    if case == "unknown":
        entries[0]["team_name"] = ""
    if case == "other_platform":
        entries[0]["platform"] = "prizepicks"
    if case == "other_pair":
        entries[0]["opponent_name"] = "Lions"
    if case == "ambiguous":
        pairs["881"] = pairs["880"]
    inventory(tmp_path, entries)
    assert not vlr_priority.offered_matches(
        tmp_path, list(pairs), pairs, NOW.isoformat(), 1 if case == "small" else 4
    )


if __name__ == "__main__":
    import sys
    from pathlib import Path

    print(
        json.dumps(
            shadow.run(
                Path(sys.argv[1]),
                env={shadow.ENV_FLAG: "1"},
                sports=["valorant"],
                now=sys.argv[2],
            )
        )
    )
