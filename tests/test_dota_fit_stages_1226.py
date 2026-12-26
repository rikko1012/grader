"""Only the private fit receipts carry these stage numbers. Never open a database or start a worker."""
import json
from collections import Counter

import pytest

import dota_capture as cap
import dota_forecast_worker as worker
import dota_projection
import dota_projection_fit
import dota_projection_job


class Killed(BaseException):
    pass


@pytest.fixture(autouse=True)
def local_fit(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv(cap.FLAG, "1")
    monkeypatch.setattr(worker, "admission", lambda _: {"allowed": True})
    monkeypatch.setattr(worker, "heavy_lock_path", lambda: tmp_path / "heavy")
    monkeypatch.setattr(worker, "try_lock", lambda _: 1)
    monkeypatch.setattr(worker, "unlock", lambda _: None)
    monkeypatch.setattr(worker, "rss_mb", lambda: (96.5, 141.2))
    monkeypatch.setattr(worker, "load_maps_cached", lambda **kw: ([{}, {}], "read", False))
    monkeypatch.setattr(dota_projection_job, "timed_maps", lambda maps: (maps, True))
    monkeypatch.setattr(dota_projection_job, "verified_share", lambda maps: 1)
    monkeypatch.setattr(dota_projection, "training_examples", lambda _: [{"facts": {}}] * 4)
    monkeypatch.setattr(dota_projection_fit, "evaluate", lambda *_: (
        {"id": "private-model"}, [], dict(train_series=2, test_series=1, boundary=0, metrics={})))
    monkeypatch.setattr(worker, "save_bundle", lambda *_: None)
    return tmp_path


def fit():
    return worker._fit({"errors": Counter()}, worker.fit_state(), "private-version", None, None)[0]


def attempts():
    return worker.admin_status()["status"].get("fit_attempts", [])


def test_phases_are_bounded_numeric_private_and_do_not_need_a_sampler(monkeypatch):
    assert not attempts()
    assert fit()["examples"] == 4
    record, = attempts()
    assert record["result"] == "ok"
    assert [s["stage"] for s in record["stages"]] == [
        "load_maps", "examples", "evaluate", "assemble", "save_bundle"]
    assert [s.get("rows") for s in record["stages"]][1:3] == [2, 4]
    assert all(s["peak_rss_mb"] == 141.2 and s["rss_mb"] == 96.5 for s in record["stages"])
    assert "private-" not in json.dumps(record)
    assert "fit_attempts" not in worker.fit_state()
    monkeypatch.setattr(worker, "rss_mb", lambda: (None, None))
    for _ in range(7):
        assert fit()
    history = attempts()
    assert len(history) == 6 and history[-1]["stages"][0]["rss_mb"] is None
    assert len(json.dumps(history)) < 16384
    monkeypatch.delenv(cap.FLAG)
    assert not attempts()


def test_in_flight_observation_survives_hard_stop_and_same_fit_watchdog_is_exact(monkeypatch):
    exits = []

    def killed(*_):
        running, = attempts()
        assert running["result"] == "running" and running["stages"][-1]["stage"] == "evaluate"
        worker.watch_once(rss=lambda: (480, 490), exit=exits.append)
        assert attempts()[-1]["last_sample"]["peak_rss_mb"] == 490
        worker.watch_once(rss=lambda: (629.7, 631.2), exit=exits.append)
        raise Killed()

    monkeypatch.setattr(dota_projection_fit, "evaluate", killed)
    with pytest.raises(Killed):
        fit()
    assert exits == [worker.WATCH_EXIT]
    assert worker.fit_state()["state"] == "running"
    assert worker._mark_fit_interrupted(f"pass_exit_{worker.WATCH_EXIT}")
    receipt, = attempts()
    assert receipt["result"] == "watchdog"
    assert receipt["last_sample"]["stage"] == "evaluate"
    assert receipt["last_sample"]["rss_mb"] == 629.7 and receipt["last_sample"]["peak_rss_mb"] == 631.2
    assert worker.fit_state()["failures"] == 1 and not worker._mark_fit_interrupted("interrupted")
    assert attempts() == [receipt]


@pytest.mark.parametrize("reason,result", [("interrupted", "interrupted"), ("pass_exit_-9", "exit"),
                                           ("pass_timeout_kill", "timeout")])
def test_old_watchdog_cannot_be_misattributed(reason, result, local_fit, monkeypatch):
    worker._write_json(local_fit / "pass_watch.json", dict(fit_started_at=1, rss_mb=670, fit_stage="examples"))

    def killed(*_):
        raise Killed()

    monkeypatch.setattr(dota_projection, "training_examples", killed)
    with pytest.raises(Killed):
        fit()
    assert worker._mark_fit_interrupted(reason)
    receipt, = attempts()
    assert receipt["result"] == result and receipt["stages"][-1]["stage"] == "examples"
    assert "670" not in json.dumps(receipt["stages"])
    assert receipt.get("last_sample", {}).get("rss_mb") != 670


def test_errors_and_refusals_keep_original_backoff_and_never_store_messages(monkeypatch):
    def fail(*_):
        raise ValueError("secret source name")

    monkeypatch.setattr(dota_projection, "training_examples", fail)
    assert fit() is None and worker.fit_state()["failures"] == 1
    receipt, = attempts()
    assert receipt["result"] == "error" and "secret" not in json.dumps(receipt)
    monkeypatch.setattr(worker, "admission", lambda _: {"allowed": False})
    assert fit() is None and attempts() == [receipt] and worker.fit_state()["failures"] == 1
    monkeypatch.setattr(worker, "admission", lambda _: {"allowed": True})
    monkeypatch.setattr(worker, "try_lock", lambda _: None)
    assert fit() is None and attempts() == [receipt]


def test_memory_error_still_propagates(monkeypatch):
    def out_of_memory(*_):
        raise MemoryError()

    monkeypatch.setattr(worker, "_guard", out_of_memory)
    with pytest.raises(MemoryError):
        fit()
    assert worker.fit_state()["failures"] == 1
    assert attempts()[-1]["result"] == "memory_error"


def test_bounded_untrusted_input_and_write_error_do_not_interfere(monkeypatch):
    path = worker.cache_dir() / "fit_progress.json"
    path.write_bytes(b"[" + b" " * 65536 + b"]")
    assert not attempts() and fit()
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc[-1]["secret"] = doc[-1]["stages"][0]["rss_mb"] = "private"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert "private" not in json.dumps(attempts())
    original = worker._write_json

    def broken(p, doc):
        if p.name in {"fit_progress.json", "fit_sample.json"}:
            raise OSError("private")
        return original(p, doc)

    monkeypatch.setattr(worker, "_write_json", broken)
    assert fit() and worker.fit_state()["state"] == "ok"
    assert not worker.watch_once(rss=lambda: (500, 510))
    assert "fit_started_at" not in json.dumps(worker.fit_state())


def test_watch_samples_only_new_bands_and_never_outside_a_fit(monkeypatch):
    writes = Counter()
    original = worker._write_json

    def tracked(p, doc):
        writes[p.name] += 1
        return original(p, doc)

    def generate(*_):
        for n in (list(range(1, 600)) + [599] * 500):
            assert not worker.watch_once(rss=lambda: (n, n))
        observed, = attempts()
        assert observed["last_sample"]["stage"] == "examples"
        assert observed["last_sample"]["elapsed_s"] >= 0
        return []

    monkeypatch.setattr(worker, "_write_json", tracked)
    monkeypatch.setattr(dota_projection, "training_examples", generate)
    assert not worker.watch_once(rss=lambda: (590, 590))
    assert fit()
    assert writes["fit_progress.json"] == 6 and writes["fit_sample.json"] == 9
    assert "fit_attempts" not in worker.status_doc(worker.Capture(), {"passes": 0})
    assert worker.watch_once(rss=lambda: (640, 650), exit=lambda _: None)
    assert "fit_started_at" not in worker._read_json(cap.journal_dir() / "pass_watch.json")
    assert attempts()[-1]["result"] == "ok"


def test_safe_diagnostics_on_legacy_marker_without_record(monkeypatch):
    worker._write_json(worker._fit_state_path(), {"state": "running", "started_at": 10, "failures": 4})
    assert worker._mark_fit_interrupted("interrupted")
    assert worker.fit_state()["failures"] == 5 and not attempts()
    assert fit()
    assert len(attempts()) == 1
    assert worker.fit_state()["failures"] == 0
