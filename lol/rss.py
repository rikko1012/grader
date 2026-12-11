"""Peak resident memory of THIS process, for child-process status lines (lc-1 autofit, lpf-1 predict).

Linux reads VmHWM from /proc/self/status: it belongs to the current address space, which execve replaces. ru_maxrss is NOT used
first on Linux because it survives execve - the kernel folds the replaced address space's high-water mark into it, and a
vfork/posix_spawn child's replaced address space is the PARENT's, so a child of a big parent would report the parent's peak.
Fallbacks: ru_maxrss (other POSIX; Linux only when /proc is unavailable), then the Windows peak working set. Status only:
no admission or kill decision reads this value."""


def linux_vmhwm_mb(path="/proc/self/status"):
    """VmHWM from /proc/self/status in MB, or None when absent or unreadable (not Linux)."""
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    parts = line.split()
                    if len(parts) >= 3 and parts[2].lower() == "kb":
                        return round(int(parts[1]) / 1024, 1)
                    return None
    except (OSError, ValueError):
        return None
    return None


def peak_rss_mb():
    """This process's peak resident memory (MB): VmHWM on Linux, ru_maxrss on other POSIX, PeakWorkingSetSize on Windows.

    Linux: ru_maxrss survives execve - the kernel folds the replaced address space's high-water mark into it, and a
    vfork/posix_spawn child's replaced address space is the PARENT's. A child started by a big parent (the worker, a long
    pytest run) would report the parent's peak, not its own. VmHWM belongs to the new address space, so it is the child's."""
    hwm = linux_vmhwm_mb()
    if hwm is not None:
        return hwm
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / (1024 * 1024 if __import__("sys").platform == "darwin" else 1024), 1)
    except Exception:                                    # noqa: BLE001
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        f = k32.K32GetProcessMemoryInfo
        f.argtypes, f.restype = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD], wintypes.BOOL
        if f(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return round(c.PeakWorkingSetSize / 1e6 / 1.048576, 1)
    except Exception:                                    # noqa: BLE001
        pass
    return None
