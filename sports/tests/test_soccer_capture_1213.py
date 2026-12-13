import json
from contextlib import closing

from sports import expansion_learning as learn, store
from sports.contracts import Event, StatObservation, ContextSnapshot
from sports.expansion import isolated_database
from sports.expansion_history import atomic_json

AT = "2026-12-13T09:00:00Z"
START = "2026-12-13T09:45:00Z"
EID = "soccer:espn:eng.1:1:1"
P1, P2 = "soccer:player:espn:100", "soccer:player:espn:200"


def _slate(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    match = {
        "event_id": EID,
        "competition": "eng.1",
        "start": START,
        "participants": [
            {"id": "t1", "name": "Austria", "abbreviation": "AUT"},
            {"id": "t2", "name": "Bosnia", "abbreviation": "BIH"},
        ],
        "players": [
            {"id": P1, "name": "Test Player", "team_id": "t1"},
            {"id": P2, "name": "Team Mate", "team_id": "t1"},
        ],
    }
    offer = {
        "sport": "soccer",
        "team": "Austria",
        "teams": ["AUT", "BIH"],
        "start": START,
        "platform": "underdog",
        "revision": "rev1",
        "stat": "shots",
        "scope": "full_game",
        "line": 2.5,
        "observed_at": AT,
        "sides": {"over": {}, "under": {}},
    }
    root = tmp_path / "soccer"
    root.mkdir()
    atomic_json(
        root / "board.json",
        {
            "sport": "soccer",
            "offers": [{**offer, "offer_id": p["id"], "player": p["name"]} for p in match["players"]],
        },
    )
    atomic_json(root / "current-matches.json", [match])
    path = isolated_database(tmp_path, "eng.1")
    with closing(store.connect(path)) as db:
        rows = []
        for d in range(1, 8):
            t = f"2026-12-{d:02d}T12:00:00Z"
            known = f"2026-12-{d:02d}T18:00:00Z"
            game = f"soccer:espn:eng.1:2:{d}"
            rows.append(
                Event(
                    game,
                    "soccer",
                    2026,
                    "unknown",
                    "t1",
                    "t2",
                    t,
                    "espn",
                    status="final",
                    observed_at=known,
                    known_at=known,
                )
            )
            for pid in (P1, P2):
                rows.append(
                    StatObservation(
                        game,
                        "soccer",
                        pid,
                        "player",
                        "regulation",
                        "no",
                        "shots",
                        "count",
                        d,
                        "played",
                        "espn",
                        str(d),
                        True,
                        known,
                        known,
                    )
                )
        rows.append(
            Event(
                EID,
                "soccer",
                2026,
                "unknown",
                "t1",
                "t2",
                START,
                "espn",
                status="scheduled",
                observed_at=AT,
                known_at=AT,
            )
        )
        for pid in (P1, P2):
            rows.append(
                ContextSnapshot(
                    "soccer",
                    "starter",
                    pid,
                    EID,
                    "source_listed",
                    "yes" if pid == P1 else "no",
                    source="espn",
                    observed_at=AT,
                    known_at=AT,
                )
            )
        future = "2026-12-13T09:05:00Z"
        rows.append(
            ContextSnapshot(
                "soccer",
                "role",
                P1,
                EID,
                "source_listed",
                "yes",
                detail="fullback",
                source="espn",
                observed_at=future,
                known_at=future,
            )
        )
        assert not store.put_many(db, rows).get("quarantined", 0)
    return path


def test_soccer_uses_canonical_codec_and_saves_only_player_context(tmp_path, monkeypatch):
    _slate(tmp_path, monkeypatch)
    with closing(learn.connect("soccer")) as c:
        assert learn.capture(c, "soccer", AT, learn.time.monotonic() + 5)["saved"] == 2
        assert learn.capture(c, "soccer", AT, learn.time.monotonic() + 5)["saved"] == 0
        receipts = [json.loads(row[0]) for row in c.execute("SELECT payload FROM predictions")]
        assert len(receipts) == 2
        for r in receipts:
            assert r["baseline"] == 4 and not r["context_used_in_model"]
            assert not r["release_allowed"] and r["shadow_only"]
            (fact,) = r["context_records"]
            assert fact["payload"]["subject_id"] == r["identity"]["player_id"]
            assert fact["known_at"] == AT and fact["payload"]["context_kind"] == "starter"
            assert fact["payload"]["present"] == ("yes" if r["identity"]["player_id"] == P1 else "no")


def test_bad_first_record_does_not_block_valid_player(tmp_path, monkeypatch):
    path = _slate(tmp_path, monkeypatch)
    with closing(store.connect(path)) as db:
        db.execute("UPDATE records SET payload=? WHERE kind='context' AND player_id=?", (b"bad", P1))
        db.commit()
    with closing(learn.connect("soccer")) as c:
        result = learn.capture(c, "soccer", AT, learn.time.monotonic() + 5)
        assert result["saved"] == 1 and result["invalid_inputs"] == 1 and result["error"]
        assert (
            json.loads(c.execute("SELECT payload FROM predictions").fetchone()[0])["identity"]["player_id"]
            == P2
        )
