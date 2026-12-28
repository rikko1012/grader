"""A restart may show an exact, still-valid, local portrait while live identity checks catch up."""
import json
import os
import time
from types import SimpleNamespace

import pytest

import img_cache as ic
import img_hltv as ih
import img_index as ix
import img_restart as restart
from tests.image_samples import solid

PID, TEAM = 8507, 11641
KEY = ("p", "cs2", str(PID))


def row(pid=PID, nick="stanislaw", team="Metizport", sport="cs2"):
    return {"sport": sport, "event": {"id": "hltv:2401319", "id_kind": "canonical"}, "player": {"id": pid, "name": nick, "team": team}}


def art(color="blue"):
    rgb = {"blue": (0, 0, 255), "green": (0, 128, 0)}[color]
    return solid(160, 160, rgb).webpsave_buffer()


def clear():
    ih.reset()
    ic.reset()
    ix.reset()


@pytest.fixture
def local(tmp_path, monkeypatch):
    import workspace_api

    monkeypatch.setenv("SCOUT_IMG_DIR", str(tmp_path / "img"))
    monkeypatch.setenv("SCOUT_IMG_HLTV", "1")
    monkeypatch.setenv("SCOUT_IMG_WARM", "1")
    monkeypatch.setenv("CS2_SOURCE", "hltv")
    monkeypatch.setattr(ih, "_connect", lambda: pytest.fail("unexpected database access"))
    monkeypatch.setattr(ic, "_http_get", lambda *_: pytest.fail("unexpected network access"))
    monkeypatch.setattr(ic, "start_warmer", lambda: None)  # run only the local step, on demand
    snap = {"body": json.dumps({"records": [row()]}).encode()}
    monkeypatch.setattr(workspace_api, "_SNAP", snap)
    monkeypatch.setattr(ix, "_snap", lambda *_: snap)
    clock = SimpleNamespace(now=time.time()+1)
    monkeypatch.setattr(restart, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    clear()
    yield clock, snap
    clear()


def verified(clock, player=PID, team=TEAM, club=TEAM):
    ih._IDENT["p", "stanislaw", "metizport"] = (player, team, clock.now + 90)
    ih._IDENT["t", "metizport"] = (club, club, clock.now + 45)


def persist(local):
    clock, _ = local
    assert ic._write(KEY, art())
    verified(clock)
    assert ix.warm_cs2(None)
    assert not restart._path().exists()
    restart.step()
    data = restart._path().read_bytes()
    assert b"https:" not in data and b"webp" not in data
    assert json.loads(data)["rows"][0][4] == clock.now + 45
    clear()
    return data


def picture():
    return (json.loads(ix.index(None, "cs2"))["p"].get(str(PID)) or [""])[0]


def test_only_warmer_restores_original_file_and_cannot_renew_its_expiry(local):
    clock, _ = local
    original = persist(local)
    assert not picture()
    assert ("p", "stanislaw", "metizport") in ih._WANT
    assert restart.step in ic.STEPS
    restart.step()
    assert not ih._IDENT and not ih._ART and not ic._SRC and not ic._QUEUE
    expected = ic.url_path(KEY, ic.ready(KEY)[0])
    assert picture() == expected
    assert restart._path().read_bytes() == original
    clock.now += 44
    assert picture() == expected
    clock.now += 1
    assert not picture()  # even if the last index was cached a millisecond ago


@pytest.mark.parametrize("bad", ["no_player", "no_club", "other_id", "other_team", "unknown", "expired", "missing_file"])
def test_persist_requires_ready_native_verified_player_and_club(local, bad):
    clock, _ = local
    assert ix.warm_cs2(None)
    if bad != "missing_file":
        assert ic._write(KEY, art())
    verified(clock, player=PID+1 if bad == "other_id" else PID, club=TEAM+1 if bad == "other_team" else TEAM)
    if bad == "no_player":
        ih._IDENT.pop(("p", "stanislaw", "metizport"))
    if bad == "no_club":
        ih._IDENT.pop(("t", "metizport"))
    if bad == "unknown":
        ih._IDENT["p", "stanislaw", "metizport"] = (None, TEAM, clock.now+100)
    if bad == "expired":
        clock.now += 46
    restart.step()
    assert not restart._path().exists()


@pytest.mark.parametrize("records", [
    [row(pid=PID+1)], [row(nick="other")], [row(team="Different")], [row(sport="nba")],
    [row(), row(team="Other")], [row(), row(pid=PID+1)], [row(), row(pid=PID+1, nick="stani-slaw")],
    [row(pid=True)], [row(pid="08507")],
])
def test_current_board_must_have_one_exact_identity(local, records):
    _, snap = local
    persist(local)
    snap["body"] = json.dumps({"records": records}).encode()
    ix.warm_cs2(None)
    restart.step()
    assert not json.loads(ix.build(None, "cs2")[1])["p"]


@pytest.mark.parametrize("fault", ["truncated", "checksum", "source", "duplicate", "expiry", "oversized", "file", "missing"])
def test_bad_data_cannot_establish_a_new_identity(local, fault):
    clock, _ = local
    data = json.loads(persist(local))
    if fault == "checksum":
        data["checksum"] = "0"*64
    elif fault == "source":
        data["source"] = "bo3"
    elif fault == "duplicate":
        data["rows"] *= 2
        data["checksum"] = restart._digest(data["rows"])
    elif fault == "expiry":
        data["rows"][0][4] = clock.now + ih.ID_TTL + 1
        data["checksum"] = restart._digest(data["rows"])
    elif fault == "file":
        path = ic.path_of(KEY)
        st = path.stat()
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif fault == "missing":
        ic.path_of(KEY).unlink()
    raw = json.dumps(data).encode()
    if fault == "truncated":
        raw = raw[:8]
    if fault == "oversized":
        raw += b" " * restart.MAX_BYTES
    restart._path().write_bytes(raw)
    assert ix.warm_cs2(None)
    restart.step()
    assert not picture()


@pytest.mark.parametrize("source", ["SCOUT_IMG_WARM", "SCOUT_IMG_HLTV", "CS2_SOURCE"])
def test_disabled_or_other_provider_never_bootstraps(local, monkeypatch, source):
    persist(local)
    monkeypatch.setenv(source, "bo3" if source == "CS2_SOURCE" else "0")
    assert not ix.warm_cs2(None)
    restart.step()
    assert not picture()


@pytest.mark.parametrize("fresh", ["player", "team", "negative", "shared"])
def test_live_disproof_wins_over_a_valid_saved_binding(local, fresh):
    clock, _ = local
    persist(local)
    assert ix.warm_cs2(None)
    restart.step()
    if fresh == "player":
        ih._IDENT["p", "stanislaw", "metizport"] = (PID+1, TEAM, clock.now+45)
    elif fresh == "team":
        ih._IDENT["t", "metizport"] = (TEAM+1, TEAM+1, clock.now+45)
    elif fresh == "negative":
        ih._IDENT["p", "stanislaw", "metizport"] = (None, None, clock.now+45)
    else:
        ih._ART["p", PID] = ((), clock.now+45)
    assert not restart.portraits(restart.observe([row()]))


def test_no_snapshot_does_not_fetch_and_request_never_touches_restart_disk(local, monkeypatch):
    _, snap = local
    monkeypatch.setattr(restart, "_path", lambda: pytest.fail("restart disk touched outside warmer"))
    body = snap.pop("body")
    assert not ix.warm_cs2(None)
    snap["body"] = b"bad"
    assert not ix.warm_cs2(None)
    snap["body"] = body
    assert ix.warm_cs2(None)
    assert not picture()


@pytest.mark.parametrize("fault", ["other_player", "team", "shared", "negative", "updated_team"])
def test_native_index_does_not_list_an_inconsistent_local_portrait(local, fault):
    clock, _ = local
    hid = PID + 1 if fault == "other_player" else PID
    verified(clock, player=hid)
    assert ic._write(("p", "cs2", str(hid)), art())
    if fault == "team":
        ih._IDENT["t", "metizport"] = (TEAM+1, TEAM+1, clock.now+45)
    if fault in ("shared", "negative"):
        ih._ART["p", hid] = ((), clock.now+45)
    if fault == "updated_team":
        ih._PTEAM[hid] = TEAM+1
    if fault == "shared":
        assert ic._write(("t", "cs2", str(TEAM)), art("green"))
    data = json.loads(ix.build(None, "cs2")[1])["p"]
    assert not (data.get(str(PID)) or [""])[0]
    if fault == "shared":
        assert data[str(PID)][1].startswith("/img/t/cs2/")


def test_separate_legacy_player_namespace_is_preserved(local, monkeypatch):
    clock, _ = local
    monkeypatch.setenv("CS2_SOURCE", "bo3")
    verified(clock, player=PID+1)
    assert ic._write(("p", "cs2", str(PID+1)), art())
    assert picture().startswith(f"/img/p/cs2/{PID+1}.webp")
    assert not restart.observe([row()])


def test_restart_rejects_animation_even_at_the_right_size(local):
    clock, _ = local
    pair = solid(160, 160, (255, 0, 0)).join(solid(160, 160, (0, 0, 255)), "vertical")
    assert ic._write(KEY, pair.webpsave_buffer(page_height=160))
    verified(clock)
    assert ix.warm_cs2(None)
    restart.step()
    assert not restart._ready
    assert not restart._path().exists() or not json.loads(restart._path().read_bytes())["rows"]


def test_replaced_file_is_dropped_by_the_next_warmer_step(local):
    clock, _ = local
    persist(local)
    assert ix.warm_cs2(None)
    restart.step()
    assert picture()
    ic.path_of(KEY).write_bytes(art("green"))
    clock.now += 11
    restart.step()
    assert not picture()


def test_warmer_work_is_bounded_and_writes_only_on_change(local, monkeypatch):
    clock, snap = local
    snap["body"] = json.dumps({"records": [row(), row(PID+1, "second")]}).encode()
    verified(clock)
    ih._IDENT["p", "second", "metizport"] = (PID+1, TEAM, clock.now+50)
    assert ic._write(KEY, art())
    assert ic._write(("p", "cs2", str(PID+1)), art("green"))
    monkeypatch.setattr(restart, "FILES_PER_STEP", 1)
    assert ix.warm_cs2(None)
    restart.step()
    assert not restart._path().exists()
    clock.now += 2
    restart.step()
    path = restart._path()
    assert len(json.loads(path.read_bytes())["rows"]) == 2
    monkeypatch.setattr(restart, "_save", lambda *_: pytest.fail("unchanged file rewritten"))
    clock.now += 31
    restart.step()


def test_board_load_seeds_future_players_before_a_member_snapshot_exists(local, monkeypatch):
    _, snap = local
    snap.clear()
    raw = dict(nick="stanislaw", team_name="Metizport", player_id=PID, match_start="2099-01-01T00:00:00Z")
    srv = SimpleNamespace(BOARD={"a": raw, "b": raw.copy(),
                                "past": dict(raw, nick="other", match_start="2000-01-01T00:00:00Z"),
                                "naive": dict(raw, nick="another", match_start="2099-01-02"),
                                "bad": dict(raw, nick="incorrect", match_start="bad")})
    assert ix.warm_cs2(srv)
    assert list(ih._WANT) == [("p", "stanislaw", "metizport"), ("t", "metizport")]
    assert not restart._path().exists() and not ih._IDENT
    ih._WANT.clear()
    snap.update(body=b'{"records":[]}')
    assert ix.warm_cs2(srv)
    assert list(ih._WANT) == [("p", "stanislaw", "metizport"), ("t", "metizport")]
    snap.update(body=json.dumps({"records": [row(PID+1, "newplayer")]}).encode())
    ih._WANT.clear()
    assert ix.warm_cs2(srv)
    assert ("p", "newplayer", "metizport") in ih._WANT and ("p", "stanislaw", "metizport") not in ih._WANT
    snap.clear()
    srv.BOARD = {i: raw for i in range(4097)}
    assert not ix.warm_cs2(srv)


@pytest.mark.parametrize("expired,wrong_id,has_file", [(True, False, False), (False, False, False),
                                                        (True, True, False), (True, False, True)])
def test_empty_art_hides_invalid_files_but_allows_missing_portrait_rediscovery(local, expired, wrong_id, has_file):
    clock, _ = local
    hid = PID + 1 if wrong_id else PID
    verified(clock, player=hid)
    ih._PTEAM[hid] = TEAM
    ih._ART["p", hid] = ((), time.time() + (-60 if expired else 60))
    if has_file:
        assert ic._write(KEY, art())
    assert not picture()
    if not has_file:
        assert (("p", hid) in ih._NEED) == (expired and not wrong_id)
