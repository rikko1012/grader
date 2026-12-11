"""lol.rss: a child's peak memory is its own (VmHWM), with safe fallbacks; shared by lol.cal and lol.lpf1_live."""
import subprocess
import sys

import pytest

from lol import cal, lpf1_live, rss


def test_both_children_use_the_one_shared_reader():
    assert cal.peak_rss_mb is rss.peak_rss_mb and lpf1_live.peak_rss_mb is rss.peak_rss_mb
    assert cal._linux_vmhwm_mb is rss.linux_vmhwm_mb


@pytest.mark.parametrize("text,want", [
    ("Name:\tpython\nVmPeak:\t 900000 kB\nVmHWM:\t   51200 kB\nVmRSS:\t 40000 kB\n", 50.0),   # kB -> MB
    ("VmHWM:\t 1048576 kB\n", 1024.0),
    ("Name:\tpython\nVmRSS:\t 40000 kB\n", None),                                               # no VmHWM line
    ("VmHWM:\t garbage kB\n", None),                                                            # malformed number
    ("VmHWM:\t 51200 MB\n", None),                                                              # unexpected unit: refuse
    ("VmHWM:\t 51200\n", None),                                                                 # no unit: refuse
])
def test_vmhwm_parsing_checks_units_and_refuses_bad_lines(tmp_path, text, want):
    p = tmp_path / "status"
    p.write_text(text)
    assert rss.linux_vmhwm_mb(str(p)) == want


def test_unavailable_proc_returns_none_and_falls_back_without_raising(tmp_path, monkeypatch):
    assert rss.linux_vmhwm_mb(str(tmp_path / "no-such-status")) is None
    monkeypatch.setattr(rss, "linux_vmhwm_mb", lambda *a, **k: None)
    v = rss.peak_rss_mb()                       # ru_maxrss (POSIX) or the Windows peak working set
    assert v is None or v > 0


def test_no_resource_module_falls_back_to_windows_or_none(monkeypatch):
    monkeypatch.setattr(rss, "linux_vmhwm_mb", lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "resource", None)       # import resource -> ImportError
    v = rss.peak_rss_mb()
    if sys.platform == "win32":
        assert v is not None and 1 < v < 100000
    else:
        assert v is None or v > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows peak working set")
def test_windows_reports_this_process_peak():
    v = rss.peak_rss_mb()
    assert v is not None and 1 < v < 100000


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux execve / high-water semantics")
def test_linux_child_does_not_inherit_a_big_parents_high_water():
    """A parent holding ~300 MB starts a small child: the child's VmHWM is its own (tens of MB), never the parent's."""
    ballast = bytearray(300 * 1024 * 1024)
    for i in range(0, len(ballast), 4096):      # touch every page so it is resident
        ballast[i] = 1
    code = "from lol.rss import peak_rss_mb; print(peak_rss_mb())"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True).stdout
    child = float(out.strip().splitlines()[-1])
    assert 1 < child < 150, child
    del ballast
