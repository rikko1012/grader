"""audit-1215 #74: a spooled history packet that cannot be READ at drain time (an I/O error on the disk) stays queued
and is retried next run - only content that fails to decode becomes a terminal 'rejected'. No network; test fixtures
only."""
import json
from pathlib import Path

from sports import existing_history_handoff as hh
from sports.tests.test_existing_history_handoff import NOW, Harness, _body


def test_74_a_read_error_at_drain_leaves_the_packet_queued_not_rejected(tmp_path, monkeypatch):
    h = Harness(tmp_path)
    body = hh.pack("tennis", "tennis", "atp", _body(tmp_path))
    hh.flush(body, h.dir("tennis"))
    queued = h.dir("tennis") / "pending" / (body["id"] + ".json")
    assert queued.exists()
    real = Path.read_bytes

    def flaky(self, *a, **k):
        if self == queued:
            raise OSError(5, "Input/output error")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_bytes", flaky)
    out = hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)
    assert out["rejected"] == 0 and out["errors"] == 1 and out["last_error_type"] == "OSError"   # main: rejected 1
    assert queued.exists() and hh.status(body["id"], "tennis", h.dir("tennis"))["state"] != "rejected"
    monkeypatch.setattr(Path, "read_bytes", real)
    assert hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)["applied"] == 1      # retried, applied
    assert hh.status(body["id"], "tennis", h.dir("tennis"))["state"] == "applied"


def test_74_a_corrupt_spool_file_is_still_rejected(tmp_path):
    h = Harness(tmp_path)
    body = hh.pack("tennis", "tennis", "atp", _body(tmp_path))
    pending = h.dir("tennis") / "pending"
    pending.mkdir(parents=True)
    (pending / (body["id"] + ".json")).write_text(json.dumps({"id": body["id"], "packet": body["packet"][:-8] + "AAAAAAAA"}))
    assert hh.drain("tennis", h.dir("tennis"), expansion_root=h.exp, now=NOW)["rejected"] == 1
    assert hh.status(body["id"], "tennis", h.dir("tennis"))["state"] == "rejected"
