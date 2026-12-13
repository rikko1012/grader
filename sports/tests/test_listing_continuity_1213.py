"""A feed gap may withdraw prices but must not delete another app's final-game work."""

from contextlib import closing

import pytest

from sports import listed, listed_research as research, pp_slate
from sports.tests.test_period_inventory_1213 import NOW, game_db, read


@pytest.fixture()
def base(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SPORTS_RESEARCH_KEYS_1213", raising=False)
    root = tmp_path / "new_sports"
    root.mkdir()
    with closing(game_db(tmp_path / "games.db")) as db:
        yield root, db


def line(stat, scope="full_game"):
    return listed.make_row(
        "private-price-id", NOW + 5400, "fixture", "private-athlete-id", "One Player", "GSW", "SAS",
        "G", stat, stat.title(), scope, 36.125, 1.215, 0.895
    )


def send(root, book, t, rows):
    listed.write(root, "nba", book, dict(v=1, league="nba", book=book, at=t, rows=rows))


def run(root, t):
    research.run(root, at=t)
    return read(root, "nba", t)


PP, UD = "prizepicks", "underdog"
KEY = research.binding("nba", line("points"))


@pytest.mark.parametrize("present,missing", [(PP, UD), (UD, PP)])
@pytest.mark.parametrize("gap", ["empty", "absent", "aged", "partial"])
def test_price_gap_then_return_before_next_worker_cycle(base, present, missing, gap):
    root, _ = base
    send(root, present, NOW, [line("rebounds")])
    send(root, missing, NOW, [line("points")])
    a = run(root, NOW)
    prior = a["research"]["series"][KEY]
    then = NOW + (pp_slate.MAX_AGE + 1 if gap == "aged" else 45)
    send(root, present, then, [line("rebounds"), line("steals")])
    if gap == "absent":
        listed._path(root, "nba", missing).unlink()
    elif gap != "aged":
        send(root, missing, then, [] if gap == "empty" else [line("assists")])
    b = run(root, then)
    assert not any(r[8] == "points" for doc in b["books"] for r in doc["rows"])
    # The real refreshed quote arrives before another background pass.
    moved = line("points")
    moved[11] = 41.5
    send(root, missing, then + 1, [moved])
    c = read(root, "nba", then + 1)
    assert [r[11] for doc in c["books"] for r in doc["rows"] if r[8] == "points"] == [41.5]
    got = c["research"]["series"][KEY]
    assert got[0] == prior[0] and got[1][:3] == prior[1][:3]
    assert not set(research.binding("nba", line("points", p)) for p in ("q1", "first_half")) & set(
        c["research"]["series"]
    )
    files = [p for p in root.iterdir() if "keys" in p.name]
    assert len(files) == 1
    assert not any(word in files[0].read_text() for word in ("private-", "36.125", "1.215", "0.895"))


def test_older_inputs_never_refresh_their_own_age_and_conflicts_win(base):
    root, db = base
    send(root, PP, NOW, [line("points")])
    send(root, UD, NOW, [line("rebounds")])
    assert KEY in run(root, NOW)["research"]["series"]
    send(root, PP, NOW + 1, [])
    for offset in (778, 1556, 2334, research.CACHE_AGE):
        send(root, UD, NOW + offset, [line("rebounds")])
        proof = run(root, NOW + offset)["research"]
        assert (KEY in proof["series"]) == (offset < research.CACHE_AGE)
    send(root, PP, NOW + 2500, [line("points")])
    assert KEY in run(root, NOW + 2500)["research"]["series"]
    db.execute("UPDATE sports_game_players SET athlete_id='78' WHERE event_id='2'")
    db.commit()
    send(root, PP, NOW + 3200, [])
    send(root, UD, NOW + 3200, [line("rebounds")])
    assert KEY not in run(root, NOW + 3200)["research"]["series"]


def test_switch_off_and_corruption_preserve_primary_research(base, monkeypatch):
    root, _ = base
    send(root, PP, NOW, [line("points")])
    assert KEY in run(root, NOW)["research"]["series"]
    files = list(root.glob("*keys*"))
    assert files
    for fn in files:
        fn.write_bytes(b"{")
    send(root, UD, NOW + 601, [line("points")])
    assert KEY in run(root, NOW + 601)["research"]["series"]
    monkeypatch.setenv("SPORTS_RESEARCH_KEYS_1213", "0")
    send(root, PP, NOW + 602, [])
    send(root, UD, NOW + 602, [line("steals")])
    assert KEY not in run(root, NOW + 602)["research"]["series"]


def test_large_pass_cannot_wipe_previous_success_or_move_its_timestamp(base, monkeypatch):
    from pathlib import Path
    import json

    root, _ = base
    send(root, PP, NOW, [line("points")])
    proof = run(root, NOW)["research"]
    assert KEY in proof["series"]
    monkeypatch.setattr(research, "FANOUT", 1)
    send(root, PP, NOW + 605, [line("rebounds"), line("points")])
    assert run(root, NOW + 605)["research"] == proof
    report = json.loads(Path(root, "period-research.json").read_text())
    assert report["leagues"]["nba"]["state"] == "OverflowError"
    assert "One Player" not in str(report) and "private-" not in str(report)
    assert "research" not in read(root, "nba", NOW + research.CACHE_AGE)
